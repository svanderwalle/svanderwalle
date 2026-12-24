"""Name matching that refuses to guess. Anything ambiguous goes to a review queue."""
from __future__ import annotations

import re
import sqlite3
import unicodedata

from ..clock import iso, real_now
from ..db import insert, rows

SUFFIX = re.compile(r"\b(jr|sr|ii|iii|iv|v)$")
TEAM_ALIASES = {"losangelesclippers": "laclippers"}


def squash(s: str) -> str:
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    return re.sub(r"[^a-z0-9]", "", s)


def person_key(name: str, drop_suffix: bool = False) -> str:
    """'Last, First' and 'First Last' give the same key."""
    if "," in name:
        last, first = name.split(",", 1)
        name = f"{first} {last}"
    name = unicodedata.normalize("NFKD", name)
    name = "".join(c for c in name if not unicodedata.combining(c)).lower()
    name = re.sub(r"[^a-z0-9 ]", "", name).strip()
    if drop_suffix:
        name = SUFFIX.sub("", name).strip()
    return name.replace(" ", "")


def match_team(con: sqlite3.Connection, name: str) -> int | None:
    def plain(x: str) -> str:
        return TEAM_ALIASES.get(squash(x), squash(x))

    key = plain(name)
    hits = [t["team_id"] for t in rows(con, "SELECT * FROM teams")
            if key in (plain(t["city"] + t["name"]), squash(t["abbr"]))]
    return hits[0] if len(hits) == 1 else None


def match_player(con: sqlite3.Connection, name: str, team_ids: list[int], provider: str) -> int | None:
    marks = ",".join("?" * len(team_ids))
    pool = rows(con, f"""SELECT p.player_id, p.display_name FROM players p JOIN team_roster_history r
        USING(player_id) WHERE r.valid_to IS NULL AND r.team_id IN ({marks})""", team_ids)
    for drop in (False, True):
        hits = [p["player_id"] for p in pool if person_key(p["display_name"], drop) == person_key(name, drop)]
        if len(hits) == 1:
            return hits[0]
        if len(hits) > 1:
            break
    insert(con, "identity_review_queue", {
        "provider": provider, "kind": "player", "raw_value": name,
        "context": ",".join(map(str, sorted(team_ids))), "created_at": iso(real_now())}, "INSERT OR IGNORE")
    return None


def may_be_on_roster(con: sqlite3.Connection, name: str, team_id: int) -> bool:
    """Could an unmatched name be someone on this roster under another spelling? True if any name part is shared."""
    def parts(x: str) -> set[str]:
        return {squash(w) for w in re.split(r"[\s,\-]+", x)} - {"", "jr", "sr", "ii", "iii", "iv", "v"}

    roster = rows(con, """SELECT p.display_name FROM players p JOIN team_roster_history r USING(player_id)
        WHERE r.valid_to IS NULL AND r.team_id=?""", (team_id,))
    return not roster or any(parts(name) & parts(p["display_name"]) for p in roster)


def match_game(con: sqlite3.Connection, home_id: int, away_id: int, tip_iso: str) -> str | None:
    """Same teams, same venue order, tip within six hours."""
    hits = rows(con, """SELECT game_id FROM games WHERE home_team_id=? AND away_team_id=?
        AND abs(julianday(tip_utc)-julianday(?)) < 0.25""", (home_id, away_id, tip_iso))
    return hits[0]["game_id"] if len(hits) == 1 else None
