"""Owner-entered prices and availability. Always labelled manual."""
from __future__ import annotations

import csv
import hashlib
import io
import sqlite3
from datetime import timedelta
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from ..clock import iso, now, parse, real_now
from ..config import load_yaml
from ..db import insert, one, tx
from ..domain.odds import american_to_decimal, is_eligible_milestone, milestone_threshold


class ManualQuote(BaseModel):
    game_id: str
    player_id: int
    line: float = Field(gt=0, lt=150)
    operator: Literal["gte", "gt"] = "gte"
    odds_american: int
    observed_at: str
    sportsbook: str = "thescore_bet"
    jurisdiction: str = "US-MI"
    period: Literal["full_game"] = "full_game"
    confirmed: bool = False
    note: str | None = Field(None, max_length=300)

    @field_validator("odds_american")
    @classmethod
    def _price(cls, v: int) -> int:
        american_to_decimal(v)
        if abs(v) > 100000:
            raise ValueError("price out of range")
        return v

    @field_validator("observed_at")
    @classmethod
    def _time(cls, v: str) -> str:
        t = parse(v)
        if t > now() + timedelta(minutes=2):
            raise ValueError("the observed time is in the future")
        return iso(t)


class ManualAvailability(BaseModel):
    game_id: str
    player_id: int
    designation: Literal["out", "doubtful", "questionable", "probable", "available"]
    observed_at: str
    source_note: str = Field(min_length=3, max_length=300)

    _time = field_validator("observed_at")(ManualQuote._time.__func__)


def _check_player(con: sqlite3.Connection, game_id: str, player_id: int) -> dict:
    r = one(con, """SELECT g.*, r.team_id FROM games g JOIN team_roster_history r
        ON r.team_id IN (g.home_team_id, g.away_team_id) AND r.valid_to IS NULL
        WHERE g.game_id=? AND r.player_id=?""", (game_id, player_id))
    if r is None:
        raise ValueError("that player is not on either roster for this game")
    return r


def add_quote(con: sqlite3.Connection, q: ManualQuote) -> dict:
    g = _check_player(con, q.game_id, q.player_id)
    if g["tip_utc"] and parse(q.observed_at) >= parse(g["tip_utc"]):
        raise ValueError("the price was observed after tip-off")
    threshold, _ = milestone_threshold(q.line, q.operator)
    row = {"source": "manual", "book_id": q.sportsbook, "jurisdiction": q.jurisdiction, "game_id": q.game_id,
           "player_id": q.player_id, "market_type": "player_pra", "period": q.period, "side": "over",
           "line": q.line, "line_operator": q.operator, "threshold": threshold, "odds_american": q.odds_american,
           "odds_decimal": american_to_decimal(q.odds_american), "source_as_of": q.observed_at,
           "ingested_at": iso(now()), "confirmed": int(q.confirmed), "note": q.note, "raw_json": None}
    with tx(con):
        n = insert(con, "market_quotes", row, "INSERT OR IGNORE")
    step = load_yaml("profiles")["markets"]["milestone_increment"]
    return {"stored": bool(n), "threshold": threshold, "eligible_milestone": is_eligible_milestone(q.line, q.operator, step)}


CSV_FIELDS = ["game_id", "player_id", "line", "operator", "odds_american", "observed_at", "sportsbook",
              "jurisdiction", "note"]


def import_csv(con: sqlite3.Connection, text: str) -> dict:
    """Imported rows are stored unconfirmed. Each one needs a human tick before it can qualify."""
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    missing = set(CSV_FIELDS[:6]) - set(reader.fieldnames or [])
    if missing:
        raise ValueError(f"missing columns: {', '.join(sorted(missing))}")
    stored, errors = 0, []
    for i, r in enumerate(reader, start=2):
        if i > 5001:
            errors.append({"line": i, "error": "stopped at 5,000 rows"})
            break
        try:
            q = ManualQuote(**{k: v for k, v in r.items() if k in CSV_FIELDS and v}, confirmed=False)
            stored += add_quote(con, q)["stored"]
        except ValueError as e:
            errors.append({"line": i, "error": str(e).splitlines()[0] if "validation error" not in str(e)
                           else "; ".join(f"{x['loc'][0]}: {x['msg']}" for x in e.errors())})
    return {"stored": stored, "errors": errors}


def add_availability(con: sqlite3.Connection, a: ManualAvailability) -> None:
    g = _check_player(con, a.game_id, a.player_id)
    digest = hashlib.sha256(a.model_dump_json().encode()).hexdigest()
    with tx(con):
        if one(con, "SELECT 1 x FROM injury_reports WHERE sha256=?", (digest,)):
            return
        rid = con.execute("""INSERT INTO injury_reports(source_name,url,sha256,reported_at,ingested_at,row_count)
            VALUES('manual',NULL,?,?,?,1)""", (digest, a.observed_at, iso(real_now()))).lastrowid
        insert(con, "injuries", {"report_id": rid, "game_date": g["game_date"], "team_id": g["team_id"],
                                 "player_id": a.player_id, "player_name_raw": None, "designation": a.designation,
                                 "reason": f"Entered by you: {a.source_note}", "reported_at": a.observed_at,
                                 "needs_review": 0})


def confirm_quote(con: sqlite3.Connection, quote_id: int) -> bool:
    return con.execute("UPDATE market_quotes SET confirmed=1 WHERE quote_id=? AND source='manual'",
                       (quote_id,)).rowcount == 1


def coverage_check(con: sqlite3.Connection, quote_id: int, observed_american: int | None) -> dict:
    """Owner compares one feed price with the app. None means the app does not offer that line."""
    q = one(con, "SELECT * FROM market_quotes WHERE quote_id=? AND source='odds_api'", (quote_id,))
    if q is None:
        raise ValueError("only feed quotes can be checked")
    tol = load_yaml("profiles")["book_coverage"]["max_american_cents_difference"]

    def cents(a: int) -> float:  # -110 and +100 are 10 apart, not 210
        return a - 100 if a > 0 else a + 100

    ok = observed_american is not None and abs(cents(observed_american) - cents(q["odds_american"])) <= tol
    con.execute("""INSERT INTO book_coverage_checks(quote_id,observed_american,matched,checked_at) VALUES(?,?,?,?)
        ON CONFLICT(quote_id) DO UPDATE SET observed_american=excluded.observed_american,
        matched=excluded.matched, checked_at=excluded.checked_at""", (quote_id, observed_american, int(ok), iso(now())))
    return coverage_status(con)


def coverage_status(con: sqlite3.Connection) -> dict:
    r = one(con, "SELECT count(*) n, coalesce(sum(matched),0) m FROM book_coverage_checks")
    need = load_yaml("profiles")["book_coverage"]["min_matched_quotes"]
    # Every compared line has to agree. A mismatch means the feed is not the Michigan book.
    return {"checked": r["n"], "matched": r["m"], "needed": need, "verified": r["m"] >= need and r["m"] == r["n"]}
