"""NBA Stats through nba_api. League-wide pulls only, spaced out, never one request per player."""
from __future__ import annotations

import json
import sqlite3
from datetime import date
from typing import Any

import pandas as pd

from ..clock import iso, local_date, parse, real_now
from ..config import get_settings
from ..db import insert, one, rows, tx, upsert
from ..domain.stats import parse_minutes
from .base import ProviderError, RateGate, classify, policy, record_health, save_snapshot

SOURCE = "nba_stats"
_gate = RateGate(policy(SOURCE)["min_seconds_between_requests"])
REQUIRED_PLAYER = {"PLAYER_ID", "PLAYER_NAME", "TEAM_ID", "GAME_ID", "GAME_DATE", "MATCHUP",
                   "MIN", "PTS", "REB", "AST", "FGA", "FTA", "TOV", "OREB", "PF"}
REQUIRED_TEAM = {"TEAM_ID", "GAME_ID", "GAME_DATE", "MATCHUP", "MIN", "PTS", "REB", "AST", "FGA", "FTA", "OREB", "TOV"}


def season_of(d: date) -> str:
    y = d.year if d.month >= 8 else d.year - 1
    return f"{y}-{(y + 1) % 100:02d}"


def pos_group(position: str | None) -> str:
    return position[0].upper() if position and position[0].upper() in "GFC" else "U"


def _call(cls: Any, **kw: Any) -> Any:
    if not get_settings().nba_stats_enabled:
        raise ProviderError("disabled", "NBA_STATS_ENABLED is false")
    err: Exception | None = None
    for _ in range(2):
        _gate.wait()
        try:
            return cls(timeout=policy(SOURCE)["timeout_seconds"], **kw)
        except Exception as e:  # nba_api surfaces requests and JSON errors directly
            err = classify(e)
            if err.status not in ("timeout", "unreachable"):
                break
    raise err


def _table(con: sqlite3.Connection, resp: Any, name: str, kind: str, required: set[str]) -> pd.DataFrame:
    df = getattr(resp, name).get_data_frame()
    missing = required - set(df.columns)
    if missing:
        raise ProviderError("unexpected_response", f"{kind} is missing columns {sorted(missing)}")
    save_snapshot(con, SOURCE, kind, resp.get_json().encode(), ".json", len(df))
    return df


def ingest_players(con: sqlite3.Connection, season: str) -> int:
    from nba_api.stats.endpoints.playerindex import PlayerIndex

    df = _table(con, _call(PlayerIndex, season=season), "player_index", "players",
                {"PERSON_ID", "PLAYER_FIRST_NAME", "PLAYER_LAST_NAME", "TEAM_ID", "POSITION", "TEAM_CITY",
                 "TEAM_NAME", "TEAM_ABBREVIATION", "ROSTER_STATUS"})
    if len(df) < 300:
        raise ProviderError("unexpected_response", f"only {len(df)} players returned; keeping the previous roster")
    stamp, today = iso(real_now()), local_date(real_now()).isoformat()
    on_team = df[(df.TEAM_ID.fillna(0).astype(int) > 0) & (df.ROSTER_STATUS.fillna(0).astype(float) == 1)]
    with tx(con):
        upsert(con, "teams", [
            {"team_id": int(r.TEAM_ID), "abbr": r.TEAM_ABBREVIATION, "city": r.TEAM_CITY, "name": r.TEAM_NAME}
            for r in on_team.drop_duplicates("TEAM_ID").itertuples()], ["team_id"])
        upsert(con, "players", [
            {"player_id": int(r.PERSON_ID), "display_name": f"{r.PLAYER_FIRST_NAME} {r.PLAYER_LAST_NAME}".strip(),
             "position": r.POSITION, "pos_group": pos_group(r.POSITION), "source_name": SOURCE, "ingested_at": stamp}
            for r in df.itertuples()], ["player_id"])
        apply_rosters(con, {int(r.PERSON_ID): int(r.TEAM_ID) for r in on_team.itertuples()}, today, SOURCE)
    return len(on_team)


def apply_rosters(con: sqlite3.Connection, current: dict[int, int], today: str, source: str) -> None:
    """Close memberships that ended and open new ones, keeping history."""
    stamp = iso(real_now())
    old = {r["player_id"]: r for r in rows(con, "SELECT * FROM team_roster_history WHERE valid_to IS NULL")}
    for pid, r in old.items():
        if current.get(pid) != r["team_id"]:
            if r["valid_from"] == today:  # moved twice in a day: replace rather than keep a zero-length row
                con.execute("DELETE FROM team_roster_history WHERE player_id=? AND valid_from=?", (pid, today))
            else:
                con.execute("UPDATE team_roster_history SET valid_to=? WHERE player_id=? AND valid_to IS NULL",
                            (today, pid))
    insert(con, "team_roster_history", [
        {"player_id": p, "team_id": t, "valid_from": today, "valid_to": None, "recorded_at": stamp,
         "source_name": source} for p, t in current.items() if p not in old or old[p]["team_id"] != t],
           "INSERT OR REPLACE")


def ingest_schedule(con: sqlite3.Connection, season: str) -> int:
    from nba_api.stats.endpoints.scheduleleaguev2 import ScheduleLeagueV2

    df = _table(con, _call(ScheduleLeagueV2, season=season), "season_games", "schedule",
                {"gameId", "gameStatus", "gameDateTimeUTC", "homeTeam_teamId", "awayTeam_teamId", "postponedStatus"})
    known = {r[0] for r in con.execute("SELECT team_id FROM teams")}
    types = {"002": "Regular Season", "004": "Playoffs", "005": "PlayIn", "006": "Cup Final"}
    out, stamp = [], iso(real_now())
    for r in df.itertuples():
        gid = str(r.gameId).zfill(10)
        if gid[:3] not in types or r.homeTeam_teamId not in known or r.awayTeam_teamId not in known:
            continue
        tip = parse(str(r.gameDateTimeUTC))
        status = {1: "scheduled", 2: "live", 3: "final"}[int(r.gameStatus)]
        if str(r.postponedStatus) in ("P", "Y"):
            status = "postponed"
        out.append({"game_id": gid, "season": season, "season_type": types[gid[:3]],
                    "game_date": local_date(tip).isoformat(), "tip_utc": iso(tip),
                    "home_team_id": int(r.homeTeam_teamId), "away_team_id": int(r.awayTeam_teamId),
                    "status": status, "arena": getattr(r, "arenaName", None),
                    "neutral": int(bool(getattr(r, "isNeutral", False)) and str(r.isNeutral).lower() != "false"),
                    "source_name": SOURCE, "ingested_at": stamp})
    if not out:
        raise ProviderError("unexpected_response", "the schedule was empty; keeping the previous one")
    with tx(con):
        upsert(con, "games", out, ["game_id"])
    return len(out)


def ingest_logs(con: sqlite3.Connection, season: str, season_type: str = "Regular Season",
                date_from: str = "") -> int:
    """Every played player-game and team-game in the range. Rows here are games played, never absences."""
    from nba_api.stats.endpoints.leaguegamelog import LeagueGameLog

    mdY = f"{date_from[5:7]}/{date_from[8:10]}/{date_from[:4]}" if date_from else ""
    kw = {"season": season, "season_type_all_star": season_type, "date_from_nullable": mdY}
    team = _table(con, _call(LeagueGameLog, player_or_team_abbreviation="T", **kw), "league_game_log",
                  "team_logs", REQUIRED_TEAM)
    player = _table(con, _call(LeagueGameLog, player_or_team_abbreviation="P", **kw), "league_game_log",
                    "player_logs", REQUIRED_PLAYER)
    return store_logs(con, season, season_type, team, player)


def store_logs(con: sqlite3.Connection, season: str, season_type: str, team: pd.DataFrame,
               player: pd.DataFrame) -> int:
    team = team.dropna(subset=["PTS", "MIN", "FGA"])
    team = team[team.groupby("GAME_ID").TEAM_ID.transform("nunique") == 2]
    stamp = iso(real_now())
    opp, home = {}, {}
    for gid, g in team.groupby("GAME_ID"):
        a, b = g.TEAM_ID.astype(int)
        opp[gid, a], opp[gid, b] = b, a
        for r in g.itertuples():
            home[gid, int(r.TEAM_ID)] = int("@" not in r.MATCHUP)
    with tx(con):
        for r in team.drop_duplicates("TEAM_ID").itertuples():
            con.execute("INSERT OR IGNORE INTO teams VALUES(?,?,?,?)",
                        (int(r.TEAM_ID), r.TEAM_ABBREVIATION, "", r.TEAM_NAME))
        for r in player.drop_duplicates("PLAYER_ID").itertuples():
            con.execute("INSERT OR IGNORE INTO players VALUES(?,?,NULL,'U',?,?)",
                        (int(r.PLAYER_ID), r.PLAYER_NAME, SOURCE, stamp))
        upsert(con, "team_boxscores", [
            {"game_id": r.GAME_ID, "team_id": int(r.TEAM_ID), "opp_team_id": opp[r.GAME_ID, int(r.TEAM_ID)],
             "season": season, "game_date": str(r.GAME_DATE)[:10], "home": home[r.GAME_ID, int(r.TEAM_ID)],
             "minutes": float(r.MIN), "pts": int(r.PTS), "reb": int(r.REB), "ast": int(r.AST), "fga": int(r.FGA),
             "fta": int(r.FTA), "oreb": int(r.OREB), "tov": int(r.TOV), "source_name": SOURCE,
             "ingested_at": stamp} for r in team.itertuples()], ["game_id", "team_id"])
        for gid, g in team.groupby("GAME_ID"):
            ids = {home[gid, int(t)]: int(t) for t in g.TEAM_ID}
            if len(ids) == 2:
                con.execute("""INSERT INTO games VALUES(?,?,?,?,NULL,?,?,'final',NULL,0,?,?)
                    ON CONFLICT(game_id) DO UPDATE SET status='final'""",
                            (gid, season, season_type, str(g.GAME_DATE.iloc[0])[:10], ids[1], ids[0], SOURCE, stamp))
        n = 0
        for r in player.itertuples():
            key = (r.GAME_ID, int(r.TEAM_ID))
            secs = parse_minutes(r.MIN)
            if key not in opp or secs <= 0:
                continue
            n += store_box(con, {
                "game_id": r.GAME_ID, "player_id": int(r.PLAYER_ID), "team_id": key[1], "opp_team_id": opp[key],
                "season": season, "game_date": str(r.GAME_DATE)[:10], "home": home[key], "seconds": secs,
                "seconds_exact": 0, "played": 1, "starter": None, "pts": int(r.PTS), "reb": int(r.REB),
                "ast": int(r.AST), "fga": int(r.FGA), "fta": int(r.FTA), "tov": int(r.TOV), "oreb": int(r.OREB),
                "pf": int(r.PF), "dnp_reason": None})
    return n


STAT_FIELDS = ("pts", "reb", "ast", "fga", "fta", "tov", "oreb", "pf")


def store_box(con: sqlite3.Connection, row: dict) -> int:
    """Insert or correct one box score. Corrections are logged; exact minutes are never replaced by rounded ones."""
    old = one(con, "SELECT * FROM player_boxscores WHERE game_id=? AND player_id=?", (row["game_id"], row["player_id"]))
    stamp = iso(real_now())
    if old is None:
        insert(con, "player_boxscores", {**row, "version": 1, "source_name": SOURCE, "ingested_at": stamp})
        return 1
    new = {k: (v if v is not None else old[k]) for k, v in row.items()}
    if old["seconds_exact"] and not row["seconds_exact"] and abs(old["seconds"] - row["seconds"]) <= 60:
        new["seconds"], new["seconds_exact"] = old["seconds"], 1
    if all(new[k] == old[k] for k in new):
        return 0
    if any(new[k] != old[k] for k in STAT_FIELDS if old[k] is not None):
        insert(con, "box_corrections", {
            "game_id": row["game_id"], "player_id": row["player_id"],
            "old_json": json.dumps({k: old[k] for k in STAT_FIELDS}),
            "new_json": json.dumps({k: new[k] for k in STAT_FIELDS}), "corrected_at": stamp})
    upsert(con, "player_boxscores", [{**new, "version": old["version"] + 1, "source_name": SOURCE,
                                      "ingested_at": stamp}], ["game_id", "player_id"])
    return 1


def ingest_final_box(con: sqlite3.Connection, game_id: str) -> int:
    """Exact minutes, starters and did-not-play reasons for one finished game."""
    from nba_api.live.nba.endpoints.boxscore import BoxScore

    g = _call(BoxScore, game_id=game_id).get_dict()["game"]
    if int(g["gameStatus"]) != 3:
        return 0
    return store_final_box(con, g)


def store_final_box(con: sqlite3.Connection, g: dict) -> int:
    meta = one(con, "SELECT season, game_date FROM games WHERE game_id=?", (g["gameId"],))
    if meta is None:
        return 0
    n = 0
    with tx(con):
        for side, other in (("homeTeam", "awayTeam"), ("awayTeam", "homeTeam")):
            for p in g[side]["players"]:
                s = p["statistics"]
                secs = parse_minutes(s["minutes"])
                con.execute("INSERT OR IGNORE INTO players VALUES(?,?,NULL,'U',?,?)",
                            (p["personId"], p["name"], SOURCE, iso(real_now())))
                n += store_box(con, {
                    "game_id": g["gameId"], "player_id": p["personId"], "team_id": g[side]["teamId"],
                    "opp_team_id": g[other]["teamId"], "season": meta["season"], "game_date": meta["game_date"],
                    "home": int(side == "homeTeam"), "seconds": secs, "seconds_exact": 1, "played": int(secs > 0),
                    "starter": int(p["starter"] == "1"), "pts": s["points"], "reb": s["reboundsTotal"],
                    "ast": s["assists"], "fga": s["fieldGoalsAttempted"], "fta": s["freeThrowsAttempted"],
                    "tov": s["turnovers"], "oreb": s["reboundsOffensive"], "pf": s["foulsPersonal"],
                    "dnp_reason": p.get("notPlayingReason") or p.get("notPlayingDescription")})
        con.execute("UPDATE games SET status='final' WHERE game_id=?", (g["gameId"],))
    return n


def test_connection(con: sqlite3.Connection) -> dict:
    """The schema check from the specification, against a finished season."""
    from nba_api.stats.endpoints.leaguegamelog import LeagueGameLog

    df = _table(con, _call(LeagueGameLog, season="2025-26", player_or_team_abbreviation="P",
                           season_type_all_star="Playoffs"), "league_game_log", "probe", REQUIRED_PLAYER)
    if df.empty:
        raise ProviderError("unexpected_response", "no rows for a finished season")
    return {"rows": len(df)}


def ingest(con: sqlite3.Connection, day: date, incremental: bool = True) -> dict:
    """Daily pull: rosters, schedule and any games finished since the last pull."""
    season = season_of(day)
    out = {"rostered": ingest_players(con, season), "games": ingest_schedule(con, season)}
    last = one(con, "SELECT max(game_date) d FROM player_boxscores WHERE season=?", (season,))["d"]
    # Re-read the last three days so stat corrections are picked up.
    since = (pd.Timestamp(last) - pd.Timedelta(days=3)).date().isoformat() if incremental and last else ""
    out["box_scores"] = 0
    for st in ("Regular Season", "PlayIn", "Playoffs"):
        prefix = {"Regular Season": "002", "PlayIn": "005", "Playoffs": "004"}[st]
        if one(con, "SELECT 1 x FROM games WHERE substr(game_id,1,3)=? AND season=? AND game_date<=? AND "
                    "status<>'postponed' LIMIT 1", (prefix, season, day.isoformat())):
            out["box_scores"] += ingest_logs(con, season, st, since)
    newest = one(con, "SELECT max(game_date) d FROM player_boxscores")["d"]
    record_health(con, SOURCE, "ok", source_as_of=newest and newest + "T23:59:00Z", details=out)
    return out
