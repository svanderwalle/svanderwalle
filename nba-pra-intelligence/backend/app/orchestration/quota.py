"""Transactional ledger that keeps The Odds API inside the free tier.

A credit is reserved before the request leaves and reconciled against the response
headers. A crashed request stays reserved, which errs towards spending less.
"""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from dataclasses import dataclass

from ..clock import iso, real_now
from ..config import get_settings
from ..db import get_meta, one, set_meta, tx

PROVIDER = "odds_api"


class QuotaRefused(Exception):
    pass


@dataclass(frozen=True)
class QuotaState:
    period: str
    cap: int
    reserve: int
    committed: int
    provider_remaining: int | None

    @property
    def spendable(self) -> int:
        """Credits still usable after the reserve, taking the stricter of our count and the provider's."""
        left = self.cap - self.committed
        if self.provider_remaining is not None:
            left = min(left, self.provider_remaining)
        return max(0, left - self.reserve)


def _period(con: sqlite3.Connection) -> str:
    """A period label that advances when the provider's own counter resets, not on the calendar."""
    p = get_meta(con, "odds_period")
    if not p:
        p = real_now().strftime("%Y-%m-%d")
        set_meta(con, "odds_period", p)
    return p


def state(con: sqlite3.Connection) -> QuotaState:
    s, period = get_settings(), _period(con)
    committed = one(con, """SELECT coalesce(sum(CASE state WHEN 'settled' THEN actual WHEN 'reserved' THEN reserved
        ELSE 0 END),0) AS c FROM provider_quota_ledger WHERE provider=? AND period_key=?""", (PROVIDER, period))["c"]
    last = one(con, """SELECT remaining_header AS r, id FROM provider_quota_ledger WHERE provider=? AND period_key=?
        AND remaining_header IS NOT NULL ORDER BY id DESC LIMIT 1""", (PROVIDER, period))
    remaining = None
    if last:
        pending = one(con, """SELECT coalesce(sum(reserved),0) AS p FROM provider_quota_ledger
            WHERE provider=? AND period_key=? AND state='reserved'""", (PROVIDER, period))["p"]
        remaining = max(0, last["r"] - pending)
    return QuotaState(period, s.odds_monthly_credit_cap, s.odds_reserved_credits, committed, remaining)


def daily_allowance(q: QuotaState, day_of_period: int, days: int = 30) -> int:
    """Even split of what is left over the days that are left. Guides automatic refreshes only."""
    return math.ceil(q.spendable / max(1, days - day_of_period))


def spent_today(con: sqlite3.Connection) -> int:
    return one(con, """SELECT coalesce(sum(coalesce(actual,reserved)),0) AS c FROM provider_quota_ledger
        WHERE provider=? AND state<>'released' AND substr(created_at,1,10)=?""",
               (PROVIDER, iso(real_now())[:10]))["c"]


def reserve(con: sqlite3.Connection, endpoint: str, params: dict, cost: int) -> int:
    clean = {k: v for k, v in params.items() if k.lower() != "apikey"}
    h = hashlib.sha256(json.dumps([endpoint, clean], sort_keys=True).encode()).hexdigest()[:16]
    with tx(con):
        q = state(con)
        if cost > q.spendable:
            raise QuotaRefused(
                f"This needs {cost} credit(s) and {q.spendable} can be spent "
                f"({q.committed} of {q.cap} used, {q.reserve} held back).")
        return con.execute("""INSERT INTO provider_quota_ledger(provider,period_key,endpoint,request_hash,
            reserved,state,created_at) VALUES(?,?,?,?,?,'reserved',?)""",
                           (PROVIDER, q.period, endpoint, h, cost, iso(real_now()))).lastrowid


def settle(con: sqlite3.Connection, ledger_id: int, headers: dict) -> None:
    def num(name: str) -> int | None:
        try:
            return int(float(headers[name]))
        except (KeyError, TypeError, ValueError):
            return None

    remaining, used, last = num("x-requests-remaining"), num("x-requests-used"), num("x-requests-last")
    with tx(con):
        prev = one(con, """SELECT used_header AS u FROM provider_quota_ledger WHERE provider=? AND period_key=?
            AND used_header IS NOT NULL ORDER BY id DESC LIMIT 1""", (PROVIDER, _period(con)))
        if prev and used is not None and used < prev["u"]:
            new = iso(real_now())  # The provider's counter went down, so its billing period rolled over.
            set_meta(con, "odds_period", new)
            con.execute("UPDATE provider_quota_ledger SET period_key=? WHERE id=?", (new, ledger_id))
        con.execute("""UPDATE provider_quota_ledger SET state='settled', actual=coalesce(?,reserved),
            remaining_header=?, used_header=?, settled_at=? WHERE id=?""",
                    (last, remaining, used, iso(real_now()), ledger_id))


def release(con: sqlite3.Connection, ledger_id: int) -> None:
    """Only for requests the provider rejected before charging (bad key, never connected)."""
    con.execute("UPDATE provider_quota_ledger SET state='released', settled_at=? WHERE id=?",
                (iso(real_now()), ledger_id))
