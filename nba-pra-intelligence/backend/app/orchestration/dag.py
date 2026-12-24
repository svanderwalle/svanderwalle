"""One small task runner: typed statuses, dependency blocking, bounded retry, everything logged."""
from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ..clock import iso, real_now
from ..db import upsert
from ..providers.base import ProviderError, redact

log = logging.getLogger("pipeline")


class Blocked(Exception):
    """The task cannot produce a trustworthy result. Not a crash."""


class Skipped(Exception):
    """Nothing to do, by configuration."""


@dataclass(frozen=True)
class Task:
    id: str
    fn: Callable[[dict], Any]
    needs: tuple[str, ...] = ()   # must have PASSED
    after: tuple[str, ...] = ()   # must have finished, whatever the outcome
    attempts: int = 1


def digest(x: Any) -> str:
    return hashlib.sha256(json.dumps(x, sort_keys=True, default=str).encode()).hexdigest()[:16]


def run(con: sqlite3.Connection, run_id: str, tasks: list[Task], ctx: dict) -> dict[str, str]:
    status: dict[str, str] = {}

    def record(t: Task, s: str, attempt: int, message: str = "", out: str | None = None, start: str = "") -> None:
        status[t.id] = s
        end = iso(real_now()) if s != "RUNNING" else None
        upsert(con, "task_runs", [{"run_id": run_id, "task_id": t.id, "attempt": attempt, "status": s,
                                   "message": message, "output_hash": out, "started_at": start, "finished_at": end}],
               ["run_id", "task_id"])

    for t in tasks:
        unknown = [d for d in (*t.needs, *t.after) if d not in status]
        if unknown:
            raise ValueError(f"{t.id} is listed before {unknown}")
        start = iso(real_now())
        if bad := [d for d in t.needs if status[d] != "PASSED"]:
            record(t, "BLOCKED", 0, f"waiting on {', '.join(bad)}", start=start)
            continue
        for attempt in range(1, t.attempts + 1):
            record(t, "RUNNING", attempt, start=start)
            try:
                out = t.fn(ctx)
            except Skipped as e:
                record(t, "SKIPPED", attempt, str(e), start=start)
            except Blocked as e:
                record(t, "BLOCKED", attempt, str(e), start=start)
            except ProviderError as e:
                retry = e.status in ("timeout", "unreachable")
                record(t, "SKIPPED" if e.status in ("disabled", "missing_key") else "FAILED", attempt,
                       f"{e.status}: {e}", start=start)
                if retry and attempt < t.attempts:
                    continue
            except Exception as e:
                log.exception("task %s failed", t.id)
                record(t, "FAILED", attempt, redact(repr(e)), start=start)
            else:
                record(t, "PASSED", attempt, json.dumps(out, default=str)[:500] if out else "", digest(out), start)
            break
        log.info("%-12s %s", t.id, status[t.id])
    return status
