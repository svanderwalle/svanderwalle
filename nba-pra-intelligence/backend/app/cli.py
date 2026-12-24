"""Command line. Run `python -m app.cli --help` from the backend folder."""
from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import date

from .clock import local_date
from .config import get_settings
from .db import session
from .orchestration.lock import Busy, job_lock


def show(x: object) -> None:
    print(json.dumps(x, indent=2, default=str))


def _day(s: str) -> str:
    return date.fromisoformat(s).isoformat()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="app.cli", description="NBA PRA research. Free data only. Places no bets.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def add(name: str, text: str) -> argparse.ArgumentParser:
        return sub.add_parser(name, help=text, description=text)

    add("doctor", "Test every data connection and report what really works").add_argument("--free-only", action="store_true")
    add("backfill", "Download past seasons (live mode, about two minutes)").add_argument("--seasons", type=int)
    for name, text in (("ingest", "Download stats and injuries without forecasting"), ("refresh", "Full refresh for one day")):
        p = add(name, text)
        p.add_argument("--date", type=_day)
        if name == "refresh":
            p.add_argument("--odds", action="store_true", help="also spend odds credits, within the budget")
            p.add_argument("--preview", action="store_true", help="never spend credits (the default)")
            p.add_argument("--offline", action="store_true", help="use stored data only")
        else:
            p.add_argument("--stats-only", action="store_true")
    p = add("odds-check", "Spend one credit to see which PRA lines one event really has")
    p.add_argument("--event-id")
    p.add_argument("--max-credits", type=int, default=0)
    p = add("train", "Validate walk-forward, then promote the model if it passes")
    p.add_argument("--rollback", metavar="VERSION")
    add("backtest", "Same as train: validation and training are one step").add_argument("--mode", default="walk-forward")
    add("audit", "Settle paper tickets and explain misses").add_argument("--date", type=_day)
    p = add("import-quotes", "Import a CSV of prices you observed")
    p.add_argument("file", type=argparse.FileType("r", encoding="utf-8"))
    add("demo", "Create the synthetic demo data")
    add("backup", "Copy the database")
    add("scheduler", "Run scheduled jobs until stopped")
    add("serve", "Start the web app")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")

    from . import demo, jobs, scheduler
    from .agents import pipeline
    from .modeling import registry
    from .orchestration.quota import QuotaRefused
    from .providers import nba_injuries, nba_stats, odds_api_free
    from .providers.base import ProviderError
    from .providers.manual import import_csv

    if a.cmd == "scheduler":
        scheduler.loop()
        return 0
    if a.cmd == "serve":
        import uvicorn

        s = get_settings()
        if s.is_demo:
            with job_lock():
                demo.seed()
        uvicorn.run("app.api.main:app", host=s.app_bind_host, port=s.app_port, access_log=False)
        return 0
    if get_settings().is_demo and a.cmd in ("backfill", "ingest", "odds-check", "doctor"):
        print("This command needs real providers. Set APP_MODE=live in .env.")
        return 2
    day = getattr(a, "date", None) or local_date().isoformat()
    try:
        if a.cmd == "doctor":
            with session() as con:
                res = [jobs.test_provider(con, n) for n in jobs.PROVIDERS]
            for r in res:
                print(f"{r['provider']:<14} {r['text']:<26} {r.get('error') or json.dumps(r['details'])}")
            return 0 if any(r["status"] == "ok" for r in res) else 1
        with job_lock(), session() as con:
            if a.cmd == "demo":
                demo.seed()
            elif a.cmd == "backfill":
                show(jobs.backfill(con, a.seasons))
            elif a.cmd == "ingest":
                show(nba_stats.ingest(con, date.fromisoformat(day)))
                if not a.stats_only:
                    show(nba_injuries.refresh(con))
            elif a.cmd == "refresh":
                r = pipeline.refresh(con, day, fetch=not a.offline, use_odds=a.odds and not a.preview)
                show(r)
                return 0 if r["published"] else 1
            elif a.cmd == "odds-check":
                evs = odds_api_free.events(con)
                links = odds_api_free.link_events(con, evs)
                if not a.event_id:
                    show([{"event_id": e["id"], "tip": e["commence_time"], "game": f"{e['away_team']} at {e['home_team']}",
                           "matched": e["id"] in links.values()} for e in evs])
                    print("Pick one with --event-id ID --max-credits 1")
                elif a.max_credits < 1:
                    print("This spends one credit. Add --max-credits 1 to approve it.")
                    return 2
                else:
                    gid = next((g for g, e in links.items() if e == a.event_id), None)
                    if gid is None:
                        print("That event does not match a stored game.")
                        return 2
                    show({"lines_stored": odds_api_free.fetch_pra(con, gid, a.event_id), "quota": jobs.quota(con)})
            elif a.cmd in ("train", "backtest"):
                if getattr(a, "rollback", None):
                    registry.rollback(con, a.rollback)
                else:
                    show(registry.train(con))
            elif a.cmd == "audit":
                show(pipeline.postgame(con, day) if a.date else jobs.postgame_all(con))
            elif a.cmd == "import-quotes":
                show(import_csv(con, a.file.read()))
            elif a.cmd == "backup":
                print(jobs.backup(con))
    except (ProviderError, QuotaRefused, Busy, ValueError) as e:
        print(f"Stopped: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
