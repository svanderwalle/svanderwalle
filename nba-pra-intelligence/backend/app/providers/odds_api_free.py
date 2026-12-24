"""The Odds API, free tier. Every credit-costing call goes through the quota ledger."""
from __future__ import annotations

import json
import sqlite3
from typing import Any

from ..clock import iso, now, parse, real_now
from ..config import get_settings, load_yaml
from ..db import insert, tx
from ..domain.odds import american_to_decimal, milestone_threshold
from ..orchestration import quota
from .base import ProviderError, http_get, policy, record_health, save_snapshot
from .identity import match_game, match_player, match_team

BASE = "https://api.the-odds-api.com/v4/sports/basketball_nba"
PRA_ALT = "player_points_rebounds_assists_alternate"
PRA_MAIN = "player_points_rebounds_assists"
GAME_MARKETS = {"h2h": "h2h", "spreads": "spread", "totals": "total"}


def _key() -> str:
    s = get_settings()
    if not s.odds_api_enabled:
        raise ProviderError("disabled", "ODDS_API_ENABLED is false")
    if not (k := s.odds_api_key.get_secret_value()):
        raise ProviderError("missing_key", "ODDS_API_KEY is empty")
    return k


def _paid_get(con: sqlite3.Connection, path: str, params: dict, cost: int) -> Any:
    key = _key()
    ledger = quota.reserve(con, path, params, cost)
    try:
        r = http_get(f"{BASE}{path}", params={**params, "apiKey": key}, timeout=policy("odds_api")["timeout_seconds"],
                     retries=0)  # A retry could be charged twice.
    except ProviderError as e:
        if e.status in ("invalid_key", "blocked", "throttled"):
            quota.release(con, ledger)
        raise
    quota.settle(con, ledger, r.headers)
    data = r.json()
    save_snapshot(con, "odds_api", path.strip("/").split("/")[-1], r.content, ".json")
    return data


def events(con: sqlite3.Connection) -> list[dict]:
    """Free of credits. Also the credential test."""
    r = http_get(f"{BASE}/events", params={"apiKey": _key()}, timeout=20)
    data = r.json()
    if not isinstance(data, list):
        raise ProviderError("unexpected_response", "events did not return a list")
    return data


def link_events(con: sqlite3.Connection, evs: list[dict]) -> dict[str, str]:
    """Canonical game ID to provider event ID. Unmatched events are left out, not guessed."""
    out = {}
    for e in evs:
        home, away = match_team(con, e["home_team"]), match_team(con, e["away_team"])
        gid = match_game(con, home, away, e["commence_time"]) if home and away else None
        if gid:
            out[gid] = e["id"]
    return out


def _quote_rows(con: sqlite3.Connection, game_id: str, event: dict) -> list[dict]:
    aliases = policy("odds_api")["book_aliases"]
    g = con.execute("SELECT home_team_id h, away_team_id a FROM games WHERE game_id=?", (game_id,)).fetchone()
    out, stamp = [], iso(real_now())
    for book in event.get("bookmakers", []):
        for m in book.get("markets", []):
            as_of = iso(parse(m.get("last_update") or book["last_update"]))
            for o in m.get("outcomes", []):
                base = {"source": "odds_api", "book_id": aliases.get(book["key"], book["key"]),
                        # The feed does not state a jurisdiction, so none is claimed.
                        "jurisdiction": None, "game_id": game_id, "player_id": None, "period": "full_game",
                        "line": o.get("point"), "line_operator": None, "threshold": None,
                        "odds_american": int(o["price"]), "odds_decimal": american_to_decimal(o["price"]),
                        "source_as_of": as_of, "ingested_at": stamp, "confirmed": 0, "note": None,
                        "raw_json": json.dumps(o)}
                if m["key"] in GAME_MARKETS:
                    team = match_team(con, o["name"])
                    side = {g["h"]: "home", g["a"]: "away"}.get(team, o["name"].lower())
                    out.append(base | {"market_type": GAME_MARKETS[m["key"]], "side": side})
                elif m["key"] in (PRA_ALT, PRA_MAIN) and o["name"].lower() == "over" and o.get("point") is not None:
                    pid = match_player(con, o["description"], [g["h"], g["a"]], "odds_api")
                    if pid is None:
                        continue
                    k, _ = milestone_threshold(o["point"], "gt")
                    out.append(base | {"market_type": "player_pra", "side": "over", "player_id": pid,
                                       "line_operator": "gt", "threshold": k})
    return out


def store_quotes(con: sqlite3.Connection, quotes: list[dict]) -> int:
    with tx(con):
        return insert(con, "market_quotes", quotes, "INSERT OR IGNORE")


def fetch_pra(con: sqlite3.Connection, game_id: str, event_id: str) -> int:
    data = _paid_get(con, f"/events/{event_id}/odds", {
        "bookmakers": get_settings().odds_preferred_book, "markets": PRA_ALT, "oddsFormat": "american"}, cost=1)
    return store_quotes(con, _quote_rows(con, game_id, data))


def fetch_game_lines(con: sqlite3.Connection, links: dict[str, str]) -> int:
    """All games in one request: one credit per market."""
    data = _paid_get(con, "/odds", {"bookmakers": get_settings().odds_preferred_book,
                                    "markets": "h2h,spreads,totals", "oddsFormat": "american"}, cost=3)
    by_event = {v: k for k, v in links.items()}
    q = [r for e in data if e["id"] in by_event for r in _quote_rows(con, by_event[e["id"]], e)]
    return store_quotes(con, q)


def refresh_slate(con: sqlite3.Connection, game_ids: list[str], *, automatic: bool) -> dict:
    """Spend what the budget allows, nearest tip first, skipping anything still fresh."""
    max_age = load_yaml("freshness")["quote_max_age_minutes"]
    links = {g: e for g, e in link_events(con, events(con)).items() if g in game_ids}
    order = [r[0] for r in con.execute(
        f"SELECT game_id FROM games WHERE game_id IN ({','.join('?' * len(links))}) ORDER BY tip_utc", list(links))]
    fresh = {r[0] for r in con.execute(
        "SELECT DISTINCT game_id FROM market_quotes WHERE market_type='player_pra' AND source='odds_api' "
        "AND (julianday(?)-julianday(ingested_at))*1440 < ?", (iso(now()), max_age))}
    q = quota.state(con)
    budget = q.spendable
    if automatic:
        day = (real_now() - parse(q.period + "T00:00:00Z" if len(q.period) == 10 else q.period)).days
        budget = min(budget, max(0, quota.daily_allowance(q, day) - quota.spent_today(con)))
    result = {"events_matched": len(links), "games": {}, "quotes": 0}
    # Player lines are what tickets need, so game lines wait until they are paid for.
    for gid in order:
        if gid in fresh:
            result["games"][gid] = "fresh"
        elif budget < 1:
            result["games"][gid] = "budget"
        else:
            n = fetch_pra(con, gid, links[gid])
            budget -= 1
            result["games"][gid] = "quoted" if n else "no_offers"
            result["quotes"] += n
    if order and budget >= 3:
        result["quotes"] += fetch_game_lines(con, links)
    if "budget" in result["games"].values():
        status = "quota_exhausted"
    else:
        status = "ok" if result["quotes"] or "fresh" in result["games"].values() else "no_offers"
    record_health(con, "odds_api", status, source_as_of=iso(real_now()), details=result)
    return result
