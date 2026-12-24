"""Long-running scheduler for an always-on machine. Survives restarts and catches up on missed jobs."""
from __future__ import annotations

import logging
import sqlite3
import time
from datetime import datetime, timedelta

from . import jobs
from .agents import pipeline
from .clock import iso, parse, real_now, tz
from .config import get_settings, load_yaml
from .db import get_meta, rows, session, set_meta
from .modeling import registry
from .orchestration.lock import Busy, job_lock

log = logging.getLogger("scheduler")
CATCH_UP = timedelta(hours=6)


def due(con: sqlite3.Connection, at: datetime) -> list[tuple[str, str]]:
    """(marker, job) pairs that should run now. A marker is stored once its job has been tried."""
    cfg, local = load_yaml("schedule"), at.astimezone(tz())
    day, out = local.date().isoformat(), []

    def when(hhmm: str) -> datetime:
        h, m = map(int, hhmm.split(":"))
        return local.replace(hour=h, minute=m, second=0, microsecond=0)

    for j in cfg["daily"]:
        if when(j["at"]) <= local < when(j["at"]) + CATCH_UP:
            out.append((f"{day}:{j['job']}", j["job"]))
    w = cfg["weekly_model"]
    if local.weekday() == w["weekday"] and when(w["at"]) <= local:
        out.append((f"{day}:train", "train"))
    tips = [parse(r["tip_utc"]) for r in rows(con, """SELECT DISTINCT tip_utc FROM games WHERE game_date=? AND
        status='scheduled' AND tip_utc IS NOT NULL""", (day,))]
    ahead = sorted(t for t in tips if t > at)
    if ahead:
        pre = cfg["pregame"]
        if ahead[0] - at <= timedelta(minutes=pre["final_minutes_before_tip"]):
            # One priced refresh per tip-off time. This is the only job that spends odds credits.
            out.append((f"{day}:tip:{iso(ahead[0])}", "pretip"))
        elif ahead[0] - at <= timedelta(hours=5):
            slot = int(at.timestamp() // (60 * pre["every_minutes"]))
            out.append((f"{day}:pregame:{slot}", "pregame"))
    return [(m, j) for m, j in out if get_meta(con, f"job:{m}") is None]


def run_job(con: sqlite3.Connection, job: str) -> object:
    day = real_now().astimezone(tz()).date().isoformat()
    if job == "morning":
        jobs.backup(con)
        return jobs.morning(con)
    if job in ("afternoon", "pregame"):
        return pipeline.refresh(con, day, kind=job)
    if job == "pretip":
        return pipeline.refresh(con, day, use_odds=True, automatic=True, kind=job)
    if job == "train":
        return registry.train(con, log=log.info)
    raise ValueError(job)


def loop(once: bool = False) -> None:
    if get_settings().is_demo:
        raise SystemExit("The scheduler only runs in live mode. Set APP_MODE=live.")
    with job_lock("scheduler"):
        log.info("scheduler started, timezone %s", get_settings().app_timezone)
        while True:
            with session() as con:
                for marker, job in due(con, real_now()):
                    try:
                        with job_lock():
                            log.info("%s: starting", job)
                            log.info("%s: %s", job, run_job(con, job))
                    except Busy:
                        log.info("%s: waiting for another job", job)
                        break  # no marker, so it is retried on the next pass
                    except Exception:
                        log.exception("%s failed", job)
                    set_meta(con, f"job:{marker}", iso(real_now()))
                set_meta(con, "scheduler_heartbeat", iso(real_now()))
                con.execute("DELETE FROM meta WHERE key LIKE 'job:%' AND value<?", (iso(real_now() - timedelta(days=10)),))
            if once:
                return
            time.sleep(30)
