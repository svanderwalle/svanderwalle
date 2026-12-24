"""UTC in storage, local time only at the edges. Demo mode has a frozen clock."""
from __future__ import annotations

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from .config import get_settings

# The synthetic slate is always this evening, seen from mid-afternoon.
DEMO_NOW = datetime(2026, 1, 15, 20, 0, tzinfo=UTC)


def real_now() -> datetime:
    return datetime.now(UTC)


def now() -> datetime:
    return DEMO_NOW if get_settings().is_demo else real_now()


def iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        raise ValueError("naive datetime")
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse(ts: str) -> datetime:
    dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError(f"timestamp needs a timezone: {ts}")
    return dt.astimezone(UTC)


def tz() -> ZoneInfo:
    return ZoneInfo(get_settings().app_timezone)


def local_date(dt: datetime | None = None) -> date:
    return (dt or now()).astimezone(tz()).date()


def minutes_since(ts: str | None, at: datetime | None = None) -> float | None:
    return None if not ts else ((at or now()) - parse(ts)).total_seconds() / 60
