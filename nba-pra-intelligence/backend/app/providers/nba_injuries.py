"""Official NBA injury report PDFs: discover links on the landing page, parse, keep every version."""
from __future__ import annotations

import hashlib
import io
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import urljoin, urlparse
from zoneinfo import ZoneInfo

import pdfplumber

from ..clock import iso, real_now
from ..config import get_settings
from ..db import insert, one, rows, tx
from .base import ProviderError, RateGate, http_get, policy, record_health, save_snapshot
from .identity import match_player, match_team, may_be_on_roster, squash

SOURCE = "nba_injuries"
ET = ZoneInfo("America/New_York")
_gate = RateGate(policy(SOURCE)["min_seconds_between_requests"])
STATUSES = {"out", "doubtful", "questionable", "probable", "available"}
COLUMNS = ["date", "time", "matchup", "team", "player", "status", "reason"]
HEADERS = {"date": ("Game", "Date"), "time": ("Game", "Time"), "matchup": ("Matchup",), "team": ("Team",),
           "player": ("Player", "Name"), "status": ("Current", "Status"), "reason": ("Reason",)}
STAMP = re.compile(r"Injury\s*Report:?\s*(\d{2}/\d{2}/\d{2,4})\s*(\d{1,2}:\d{2})\s*([AP]M)", re.I)
FOOTER = re.compile(r"Page\s*\d+\s*of\s*\d+$", re.I)


@dataclass
class Row:
    game_date: str
    team: str
    player: str | None
    designation: str
    reason: str
    problems: list[str] = field(default_factory=list)


@dataclass
class Report:
    reported_at: datetime
    rows: list[Row]


def _bounds(words: list[dict]) -> dict[str, float] | None:
    """Left edge of each column, read from the header row."""
    for w in words:
        if w["text"] != "Matchup":
            continue
        line = sorted((x for x in words if abs(x["top"] - w["top"]) < 4), key=lambda x: x["x0"])
        text = [x["text"] for x in line]
        out, pos = {}, 0
        for col in COLUMNS:
            want = HEADERS[col]
            for j in range(pos, len(text) - len(want) + 1):
                if tuple(text[j:j + len(want)]) == want or (len(want) == 2 and text[j] == "".join(want)):
                    out[col], pos = line[j]["x0"], j + 1
                    break
        if len(out) == len(COLUMNS):
            return out
    return None


def parse_pdf(body: bytes) -> Report:
    try:
        pdf = pdfplumber.open(io.BytesIO(body))
    except Exception as e:
        raise ProviderError("unexpected_response", f"not a readable PDF: {type(e).__name__}") from None
    out: list[Row] = []
    reported_at, edges = None, None
    carry = {"date": "", "matchup": "", "team": ""}
    with pdf:
        for page in pdf.pages:
            if reported_at is None and (m := STAMP.search(page.extract_text() or "")):
                fmt = "%m/%d/%Y" if len(m[1]) == 10 else "%m/%d/%y"
                reported_at = datetime.strptime(f"{m[1]} {m[2]} {m[3].upper()}", f"{fmt} %I:%M %p").replace(tzinfo=ET)
            words = page.extract_words(x_tolerance=1.5, y_tolerance=2)
            edges = _bounds(words) or edges
            if edges is None:
                continue
            header_top = next((w["top"] for w in words if w["text"] == "Matchup"), -1)
            # A footer sits under the team column, so reading it as a row would end the current team's list.
            footers = [x["top"] for x in page.extract_text_lines() if FOOTER.match(x["text"].strip())]
            lines: dict[float, dict[str, list[str]]] = {}
            for w in sorted(words, key=lambda w: (w["top"], w["x0"])):
                if w["top"] <= header_top + 3 or any(abs(w["top"] - f) < 3 for f in footers):
                    continue
                top = next((t for t in lines if abs(t - w["top"]) < 3), w["top"])
                col = max((c for c in COLUMNS if edges[c] <= w["x0"] + 3), key=lambda c: edges[c], default="date")
                lines.setdefault(top, {}).setdefault(col, []).append(w["text"])
            anchors: list[tuple[float, Row, list[tuple[float, str]]]] = []
            orphans: list[tuple[float, str]] = []
            for top, cells in sorted(lines.items()):
                txt = {c: " ".join(v) for c, v in cells.items()}
                if STAMP.search(" ".join(txt.values())):
                    continue
                if d := re.search(r"\d{2}/\d{2}/\d{4}", txt.get("date", "")):
                    carry["date"] = datetime.strptime(d[0], "%m/%d/%Y").date().isoformat()
                if "@" in txt.get("matchup", ""):
                    carry["matchup"] = txt["matchup"]
                if txt.get("team"):
                    carry["team"] = txt["team"]
                reason = txt.get("reason", "")
                status = squash(txt.get("status", ""))
                if "notyetsubmitted" in squash(" ".join(txt.values())):
                    out.append(Row(carry["date"], carry["team"], None, "not_submitted", ""))
                elif txt.get("player"):
                    row = Row(carry["date"], carry["team"], txt["player"], status, "")
                    if status not in STATUSES:
                        row.problems.append(f"unreadable status {txt.get('status', '')!r}")
                    anchors.append((top, row, [(top, reason)] if reason else []))
                elif reason:
                    orphans.append((top, reason))
            # Long reasons wrap above and below their player's line, so they join the nearest one.
            for top, text in orphans:
                if anchors:
                    min(anchors, key=lambda a: abs(a[0] - top))[2].append((top, text))
            for _, row, parts in anchors:
                row.reason = " ".join(t for _, t in sorted(parts))
                out.append(row)
    if reported_at is None or edges is None:
        raise ProviderError("unexpected_response", "the PDF does not look like an injury report")
    return Report(reported_at, out)


def discover(page_html: str, base_url: str) -> list[str]:
    """Report links published on the page itself, newest first. File names are never guessed."""
    hosts = policy(SOURCE)["allowed_pdf_hosts"]
    text = page_html.replace("\\u002F", "/").replace("\\/", "/")
    links = {urljoin(base_url, m) for m in
             re.findall(r"""["'(]([^"'()\s\\]*Injury-Report_[^"'()\s\\]+?\.pdf)""", text)}

    def when(u: str) -> datetime:
        m = re.search(r"_(\d{4}-\d{2}-\d{2})_(\d{2})(?:_(\d{2}))?([AP]M)", u)
        return datetime.strptime(f"{m[1]} {m[2]}:{m[3] or '00'} {m[4]}", "%Y-%m-%d %I:%M %p") if m else datetime.min

    return sorted((u for u in links if urlparse(u).hostname in hosts and u.startswith("https://")),
                  key=when, reverse=True)


def store(con: sqlite3.Connection, body: bytes, rep: Report, url: str | None, source: str = SOURCE) -> int:
    digest = hashlib.sha256(body).hexdigest()
    if one(con, "SELECT 1 x FROM injury_reports WHERE sha256=?", (digest,)):
        return 0
    at = iso(rep.reported_at)
    with tx(con):
        rid = con.execute("""INSERT INTO injury_reports(source_name,url,sha256,reported_at,ingested_at,row_count)
            VALUES(?,?,?,?,?,?)""", (source, url, digest, at, iso(real_now()), len(rep.rows))).lastrowid
        for r in rep.rows:
            team = match_team(con, r.team)
            pid = match_player(con, r.player, [team], source) if r.player and team else None
            # A name nobody on the roster shares (often a two-way player) cannot hide a rostered player's status.
            unplaced = r.player is not None and pid is None and (team is None or may_be_on_roster(con, r.player, team))
            bad = bool(r.problems) or team is None or not r.game_date or unplaced
            insert(con, "injuries", {
                "report_id": rid, "game_date": r.game_date, "team_id": team, "player_id": pid,
                "player_name_raw": r.player, "designation": r.designation if not r.problems else "questionable",
                "reason": r.reason, "reported_at": at, "needs_review": int(bad)})
    return len(rep.rows)


def refresh(con: sqlite3.Connection) -> dict:
    if not get_settings().nba_injury_report_enabled:
        raise ProviderError("disabled", "NBA_INJURY_REPORT_ENABLED is false")
    p, err = policy(SOURCE), None
    for page in p["landing_pages"]:
        try:
            links = discover(http_get(page, timeout=p["timeout_seconds"], gate=_gate).text, page)
        except ProviderError as e:
            err = e
            continue
        if links:
            break
    else:
        raise err or ProviderError("unexpected_response", "no report links on the landing pages")
    url = links[0]
    if known := one(con, "SELECT reported_at FROM injury_reports WHERE url=?", (url,)):
        record_health(con, SOURCE, "ok", source_as_of=known["reported_at"])
        return {"new_rows": 0, "url": url}
    body = http_get(url, timeout=p["timeout_seconds"], gate=_gate).content
    rep = parse_pdf(body)
    save_snapshot(con, SOURCE, "report", body, ".pdf", len(rep.rows))
    n = store(con, body, rep, url)
    review = one(con, "SELECT count(*) c FROM injuries i JOIN injury_reports r USING(report_id) "
                      "WHERE r.url=? AND needs_review=1", (url,))["c"]
    record_health(con, SOURCE, "ok", source_as_of=iso(rep.reported_at), details={"rows": n, "needs_review": review})
    return {"new_rows": n, "needs_review": review, "url": url}


def availability(con: sqlite3.Connection, game_date: str, team_ids: list[int], as_of: str) -> dict:
    """Latest known status per player, and per team whether a report covers it.

    A player missing from a submitted report counts as active. A team with no
    submitted report is unknown, which is never treated as healthy.
    """
    players: dict[int, dict] = {}
    teams: dict[int, dict] = {}
    for t in team_ids:
        rep = one(con, """SELECT max(i.reported_at) r FROM injuries i JOIN injury_reports j USING(report_id)
            WHERE i.team_id=? AND i.game_date=? AND i.reported_at<=? AND j.source_name<>'manual'""",
                  (t, game_date, as_of))["r"]
        batch = rows(con, """SELECT i.*, j.source_name FROM injuries i JOIN injury_reports j USING(report_id)
            WHERE i.team_id=? AND i.game_date=? AND i.reported_at=? AND j.source_name<>'manual'""",
                     (t, game_date, rep)) if rep else []
        submitted = bool(batch) and all(b["designation"] != "not_submitted" for b in batch)
        # A row whose team could not be read may belong to any team that day.
        lost = one(con, """SELECT count(*) n FROM injuries i JOIN injury_reports j USING(report_id) WHERE i.team_id IS NULL
            AND i.reported_at=? AND (i.game_date=? OR i.game_date='') AND j.source_name<>'manual'""", (rep, game_date))["n"]
        teams[t] = {"submitted": submitted, "reported_at": rep,
                    "unread_rows": sum(b["needs_review"] for b in batch) + lost}
        for b in batch:
            if b["player_id"]:
                players[b["player_id"]] = b
    # A newer manual entry replaces the report for that player only.
    for b in rows(con, """SELECT i.*, j.source_name FROM injuries i JOIN injury_reports j USING(report_id)
            WHERE j.source_name='manual' AND i.game_date=? AND i.reported_at<=? ORDER BY i.reported_at""",
                  (game_date, as_of)):
        cur = players.get(b["player_id"])
        if b["team_id"] in team_ids and (cur is None or b["reported_at"] >= cur["reported_at"]):
            players[b["player_id"]] = b
    return {"players": players, "teams": teams}
