"""SQLite in WAL mode: one writer at a time, readers never blocked.

Chosen over DuckDB because the web process and the scheduled jobs are separate
processes that both need the file open.
"""
from __future__ import annotations

import sqlite3
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pandas as pd

from .config import get_settings

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"


def connect(path: Path | None = None) -> sqlite3.Connection:
    con = sqlite3.connect(path or get_settings().db_path, timeout=30, isolation_level=None,
                          check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA foreign_keys=ON")
    return con


def migrate(con: sqlite3.Connection) -> None:
    done = con.execute("PRAGMA user_version").fetchone()[0]
    for f in sorted(MIGRATIONS.glob("*.sql")):
        n = int(f.name[:3])
        if n > done:
            con.executescript(f"BEGIN IMMEDIATE;\n{f.read_text(encoding='utf-8')}\nPRAGMA user_version={n};\nCOMMIT;")


@contextmanager
def tx(con: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """All-or-nothing write. Takes the write lock up front so reads inside are safe to act on."""
    if con.in_transaction:
        yield con
        return
    con.execute("BEGIN IMMEDIATE")
    try:
        yield con
    except BaseException:
        con.execute("ROLLBACK")
        raise
    con.execute("COMMIT")


@contextmanager
def session() -> Iterator[sqlite3.Connection]:
    con = connect()
    try:
        migrate(con)
        yield con
    finally:
        con.close()


def insert(con: sqlite3.Connection, table: str, rows: Mapping[str, Any] | Iterable[Mapping[str, Any]],
           mode: str = "INSERT") -> int:
    rows = [rows] if isinstance(rows, Mapping) else list(rows)
    if not rows:
        return 0
    cols = list(rows[0])
    sql = f"{mode} INTO {table}({','.join(cols)}) VALUES({','.join('?' * len(cols))})"
    return con.executemany(sql, [[r[c] for c in cols] for r in rows]).rowcount


def upsert(con: sqlite3.Connection, table: str, rows: Iterable[Mapping[str, Any]], key: list[str]) -> None:
    rows = list(rows)
    if not rows:
        return
    cols = list(rows[0])
    sets = ",".join(f"{c}=excluded.{c}" for c in cols if c not in key)
    sql = (f"INSERT INTO {table}({','.join(cols)}) VALUES({','.join('?' * len(cols))}) "
           f"ON CONFLICT({','.join(key)}) DO UPDATE SET {sets}")
    con.executemany(sql, [[r[c] for c in cols] for r in rows])


def rows(con: sqlite3.Connection, sql: str, args: Iterable[Any] = ()) -> list[dict[str, Any]]:
    return [dict(r) for r in con.execute(sql, tuple(args))]


def one(con: sqlite3.Connection, sql: str, args: Iterable[Any] = ()) -> dict[str, Any] | None:
    r = con.execute(sql, tuple(args)).fetchone()
    return dict(r) if r else None


def frame(con: sqlite3.Connection, sql: str, args: Iterable[Any] = ()) -> pd.DataFrame:
    cur = con.execute(sql, tuple(args))
    return pd.DataFrame(cur.fetchall(), columns=[c[0] for c in cur.description])


def get_meta(con: sqlite3.Connection, key: str) -> str | None:
    r = con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return r[0] if r else None


def set_meta(con: sqlite3.Connection, key: str, value: str) -> None:
    con.execute("INSERT INTO meta VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
