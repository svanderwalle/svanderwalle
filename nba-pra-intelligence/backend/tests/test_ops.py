import importlib
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app import db, scheduler
from app.config import ROOT, get_settings, load_yaml
from app.domain.reasons import REASONS
from app.orchestration import dag
from app.orchestration.lock import Busy, job_lock
from app.providers.base import ProviderError


def test_every_worker_in_the_manifest_exists():
    m = load_yaml("agents")
    providers = set(load_yaml("provider_policies"))
    assert len(m["workers"]) == 16 and {"owner", "logging", "timeout"} <= set(m["defaults"])
    for w in m["workers"]:
        mod, fn = w["callable"].split(":")
        assert callable(getattr(importlib.import_module(mod), fn)), w["id"]
        assert set(w["providers"]) <= providers and (Path(__file__).parent / w["tests"]).exists(), w["id"]
        assert w["objective"] and w["inputs"] and w["outputs"] and w["guardrails"], w["id"]


def test_every_reason_code_has_words():
    for f in (ROOT / "backend/app/agents").glob("*.py"):
        for code in __import__("re").findall(r'"([A-Z]+(?:_[A-Z]+)+)"', f.read_text(encoding="utf-8")):
            assert code in REASONS, f"{code} in {f.name}"


def test_migration_runs_once(con):
    v = con.execute("PRAGMA user_version").fetchone()[0]
    db.migrate(con)
    assert v == con.execute("PRAGMA user_version").fetchone()[0] >= 1


def test_published_records_cannot_change(con):
    t = "2026-01-15T20:00:00Z"
    db.insert(con, "runs", {"run_id": "r", "kind": "t", "as_of": t, "state": "published", "created_at": t})
    db.insert(con, "forecasts", {"run_id": "r", "game_id": "g", "player_id": 101, "team_id": 1, "as_of": t, "availability": "active",
                                 "payload_json": "{}"})
    db.insert(con, "parlay_runs", {"parlay_id": "p", "run_id": "r", "profile": "conservative", "floor": 0.7, "as_of": t, "state": "ok",
                                   "target_count": 20, "actual_count": 0, "payload_json": "{}", "created_at": t})
    for sql in ("UPDATE forecasts SET pra_mean=99", "UPDATE parlay_runs SET p_joint=1"):
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            con.execute(sql)


def test_same_player_twice_on_a_ticket_is_impossible(con):
    test_published_records_cannot_change(con)
    x = {"parlay_id": "p", "game_id": "g", "player_id": 101, "p_hit": 0.8, "odds_american": -200}
    db.insert(con, "parlay_legs", x | {"seq": 1, "threshold": 20})
    with pytest.raises(sqlite3.IntegrityError):
        db.insert(con, "parlay_legs", x | {"seq": 2, "threshold": 25})


def test_failed_write_leaves_nothing(con):
    with pytest.raises(RuntimeError), db.tx(con):
        db.set_meta(con, "half", "done")
        raise RuntimeError
    assert db.get_meta(con, "half") is None


def test_dag(con):
    tries = []

    def flaky(_):
        tries.append(1)
        raise ProviderError("timeout", "slow")

    def boom(_):
        raise ValueError("bug")

    def stop(_):
        raise dag.Blocked("no data")

    s = dag.run(con, "r1", [dag.Task("a", lambda c: {"n": 1}), dag.Task("b", flaky, attempts=2), dag.Task("c", boom),
                            dag.Task("d", stop), dag.Task("e", lambda c: 1, needs=("b",)), dag.Task("f", lambda c: 1, after=("b",))], {})
    assert s == {"a": "PASSED", "b": "FAILED", "c": "FAILED", "d": "BLOCKED", "e": "BLOCKED", "f": "PASSED"} and len(tries) == 2
    rec = db.one(con, "SELECT * FROM task_runs WHERE task_id='b'")
    assert rec["attempt"] == 2 and rec["finished_at"]


def test_one_job_at_a_time():
    with job_lock(), pytest.raises(Busy), job_lock():
        pass
    with job_lock():
        pass


def at(h, m=0, day=15):
    return datetime(2026, 1, day, h, m, tzinfo=UTC)


def test_schedule(con):
    # Detroit is UTC-5 in January. The only game tips at 7 PM local.
    jobs = lambda t: [j for _, j in scheduler.due(con, t)]  # noqa: E731
    assert jobs(at(13, 59)) == [] and jobs(at(14)) == ["morning"]
    db.set_meta(con, f"job:{scheduler.due(con, at(14))[0][0]}", "done")
    assert jobs(at(14, 1)) == []                                    # tried once, not again
    assert "pregame" in jobs(at(22)) and "pretip" not in jobs(at(22))
    assert jobs(at(23, 45)) == ["afternoon", "pretip"] or "pretip" in jobs(at(23, 45))
    assert jobs(at(3, 0, 16)) == []
    assert "train" in [j for _, j in scheduler.due(con, at(10, 0, 20))]      # Tuesday 5 AM


def test_demo_and_live_never_share_files(setenv):
    a = setenv(APP_MODE="demo").db_path
    assert a != setenv(APP_MODE="live").db_path
    get_settings.cache_clear()


def test_live_mode_starts_empty(setenv):
    from app import demo
    setenv(APP_MODE="live")
    with pytest.raises(RuntimeError):
        demo.seed()
    with pytest.raises(SystemExit):
        setenv(APP_MODE="demo")
        scheduler.loop(once=True)
