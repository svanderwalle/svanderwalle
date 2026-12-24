"""Operations shared by the CLI, the web app and the scheduler."""
from __future__ import annotations

import sqlite3
from datetime import timedelta

from .agents import pipeline
from .clock import iso, local_date, now, real_now
from .config import get_settings, load_yaml
from .db import one, rows
from .modeling import registry
from .orchestration.quota import state as quota_state
from .providers import balldontlie_free, nba_injuries, nba_stats, odds_api_free
from .providers.base import STATUS_TEXT, ProviderError, record_health

PROVIDERS = ("nba_stats", "nba_injuries", "odds_api", "balldontlie")


def test_provider(con: sqlite3.Connection, name: str) -> dict:
    """Make the smallest real request that proves the provider works. Never costs a credit."""
    if get_settings().is_demo:
        return {"provider": name, "status": "disabled", "text": "Demo mode never contacts providers.", "details": None}
    try:
        if name == "nba_stats":
            details = nba_stats.test_connection(con)
        elif name == "nba_injuries":
            details = nba_injuries.refresh(con)
        elif name == "odds_api":
            details = {"upcoming_events": len(odds_api_free.events(con))}
        elif name == "balldontlie":
            details = {"teams": len(balldontlie_free.get("/v1/teams", max_pages=1))}
        else:
            raise KeyError(name)
        status, err = "ok", None
    except ProviderError as e:
        status, err, details = e.status, str(e), None
    record_health(con, name, status, error=err if status not in ("disabled", "missing_key") else None, details=details)
    return {"provider": name, "status": status, "text": STATUS_TEXT[status], "error": err, "details": details}


def backfill(con: sqlite3.Connection, seasons: int | None = None, log=print) -> dict:
    """Rosters, schedule and whole seasons of box scores. Seasons already stored are skipped."""
    cfg = load_yaml("models")["training"]
    cur = nba_stats.season_of(local_date())
    log(f"Rosters and schedule for {cur}")
    nba_stats.ingest_players(con, cur)
    nba_stats.ingest_schedule(con, cur)
    out, y = {}, int(cur[:4])
    for back in range(seasons or cfg["seasons_back"], -1, -1):
        s = f"{y - back}-{(y - back + 1) % 100:02d}"
        for st in cfg["season_types"]:
            have = one(con, """SELECT count(*) n FROM team_boxscores b JOIN games g USING(game_id)
                WHERE b.season=? AND g.season_type=?""", (s, st))["n"]
            if back > 0 and have > (2000 if st == "Regular Season" else 100):
                log(f"{s} {st}: already stored")
                continue
            if back == 0 and st == "Playoffs" and local_date().month not in (4, 5, 6):
                continue
            out[f"{s} {st}"] = nba_stats.ingest_logs(con, s, st)
            log(f"{s} {st}: {out[f'{s} {st}']} player games")
    record_health(con, "nba_stats", "ok", details=out)
    return out


def postgame_all(con: sqlite3.Connection, fetch: bool = True) -> dict:
    return {d: pipeline.postgame(con, d, fetch=fetch) for d in pipeline.pending_postgame(con)}


def morning(con: sqlite3.Connection) -> dict:
    out = pipeline.refresh(con, local_date().isoformat(), kind="morning")
    out["postgame"] = postgame_all(con)
    return out


def drift(con: sqlite3.Connection, days: int = 28) -> dict:
    """How the live forecasts have done lately, next to what validation promised."""
    since = (local_date() - timedelta(days=days)).isoformat()
    r = one(con, """SELECT count(*) n, avg(abs(e.actual_pra-f.pra_mean)) pra_mae, avg(e.actual_pra-f.pra_mean) pra_bias,
        avg(abs(e.actual_minutes-f.minutes_mean)) minutes_mae FROM error_attribution e JOIN forecasts f USING(forecast_id)
        JOIN games g USING(game_id) WHERE e.played=1 AND f.rank_eligible<=4 AND g.game_date>=?""", (since,))
    b = registry.champion(con)
    return {"days": days, **r, "expected_pra_mae": b and b.report["point"]["pra_mae"],
            "expected_minutes_mae": b and b.report["point"]["minutes_mae"]}


def backup(con: sqlite3.Connection, keep: int = 14) -> str:
    d = get_settings().data_dir / "backups"
    d.mkdir(exist_ok=True)
    path = d / f"app-{real_now().strftime('%Y%m%d-%H%M%S')}.sqlite"
    out = sqlite3.connect(path)
    with out:
        con.backup(out)
    out.close()
    for old in sorted(d.glob("app-*.sqlite"))[:-keep]:
        old.unlink()
    return str(path)


def health(con: sqlite3.Connection) -> list[dict]:
    from .providers.base import policy

    s = get_settings()
    known = {r["provider"]: r for r in rows(con, "SELECT * FROM source_health")}
    switches = {"nba_stats": s.nba_stats_enabled, "nba_injuries": s.nba_injury_report_enabled,
                "odds_api": s.odds_api_enabled, "balldontlie": s.balldontlie_enabled, "manual": s.manual_quotes_enabled}
    keys = {"odds_api": s.odds_api_key, "balldontlie": s.balldontlie_api_key}
    out = []
    for name, enabled in switches.items():
        p, h = policy(name), known.get(name, {})
        has_key = name not in keys or bool(keys[name].get_secret_value())
        status = ("disabled" if not enabled or (s.is_demo and name != "manual") else "missing_key" if not has_key
                  else "ok" if name == "manual" else h.get("status", "never_run"))
        # A key added since the last attempt has simply not been tried yet.
        if has_key and enabled and not s.is_demo and status in ("missing_key", "disabled"):
            status = "never_run"
        out.append({"provider": name, "label": p["label"], "enabled": enabled, "configured": has_key,
                    "key_required": p["key_required"], "status": status, "status_text": STATUS_TEXT[status],
                    "capabilities": p["capabilities"], "limitations": p["limitations"].strip(),
                    "last_success": h.get("last_success"), "last_attempt": h.get("last_attempt"),
                    "source_as_of": h.get("source_as_of"), "last_error": h.get("last_error"), "details": h.get("details")})
    return out


def quota(con: sqlite3.Connection) -> dict:
    q = quota_state(con)
    return {"cap": q.cap, "reserve": q.reserve, "used": q.committed, "spendable": q.spendable,
            "provider_remaining": q.provider_remaining, "period_started": q.period, "checked_at": iso(now())}
