"""Immutable model versions on disk, with their evidence in the database."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from functools import lru_cache
from pathlib import Path

import joblib

from ..clock import iso, now, real_now
from ..config import get_settings, load_yaml
from ..db import frame, insert, one, tx
from .features import Dataset
from .validate import Bundle, walk_forward


def dataset(con: sqlite3.Connection, before: str | None = None) -> Dataset:
    cut = before or "9999"
    seasons = load_yaml("models")["training"]["seasons_back"]
    first = one(con, "SELECT min(s) s FROM (SELECT DISTINCT season s FROM team_boxscores ORDER BY s DESC LIMIT ?)",
                (seasons,))["s"] or ""
    logs = frame(con, "SELECT * FROM player_boxscores WHERE played=1 AND game_date<? AND season>=?", (cut, first))
    tg = frame(con, "SELECT * FROM team_boxscores WHERE game_date<? AND season>=?", (cut, first))
    return Dataset(logs, tg, frame(con, "SELECT player_id, pos_group FROM players"))


def train(con: sqlite3.Connection, before: str | None = None, log=print) -> dict:
    """Validate, then promote only if every gate passes. A failed model is kept for the record, not used as valid."""
    ds = dataset(con, before)
    if ds.logs.empty:
        raise ValueError("No box scores yet. Run a backfill first.")
    kind = "synthetic" if get_settings().is_demo else "nba"
    version = f"{kind}-{real_now().strftime('%Y%m%d-%H%M%S')}"
    bundle = walk_forward(ds, load_yaml("models"), version, kind, log)
    d = get_settings().data_dir / "models"
    d.mkdir(exist_ok=True)
    path = d / f"{version}.joblib"
    joblib.dump(bundle, path, compress=3)
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    ok, why = bundle.gate_passed, bundle.report["gate"]["failures"]
    champ = one(con, "SELECT version, gate_passed, report_json FROM model_registry WHERE state='champion'")
    if ok and champ and champ["gate_passed"]:
        # Same final block or later data: the newcomer must not be clearly worse on its own test.
        old = json.loads(champ["report_json"])["scores"]["model"]["log_loss"]
        if bundle.report["scores"]["model"]["log_loss"] > old * 1.03:
            ok, why = False, ["Log loss is more than 3% worse than the current model's."]
    # An unvalidated first model still serves research previews; its lines stay blocked by the gate.
    promote = ok or champ is None or not champ["gate_passed"]
    with tx(con):
        if promote:
            con.execute("UPDATE model_registry SET state='retired' WHERE state='champion'")
        insert(con, "model_registry", {
            "version": version, "created_at": iso(real_now()), "variant": bundle.report["variant"], "dataset": kind,
            "state": "champion" if promote else "rejected", "gate_passed": int(bundle.gate_passed),
            "path": path.name, "sha256": sha, "report_json": json.dumps(bundle.report, default=float)})
        for seg, bs in {"All": bundle.report["buckets"], **bundle.report["segments"]}.items():
            insert(con, "calibration_metrics", [
                {"version": version, "segment": seg, "bucket": b["bucket"], "player_games": b["player_games"],
                 "mean_p": b["mean_p"], "observed": b["observed"], "ci_low": b["ci_low"], "ci_high": b["ci_high"],
                 "supported": int(b["supported"])} for b in bs])
        insert(con, "model_promotion_reviews", {
            "version": version, "decision": "promoted" if promote else "rejected",
            "reasons": json.dumps(why), "reviewed_at": iso(now())})
    return {"version": version, "gate_passed": bundle.gate_passed, "promoted": promote, "failures": why}


@lru_cache(maxsize=2)
def _load(path: Path, sha: str) -> Bundle:
    # joblib files can run code when opened, so only load the exact file this app wrote.
    if hashlib.sha256(path.read_bytes()).hexdigest() != sha:
        raise RuntimeError(f"{path.name} does not match its recorded checksum")
    return joblib.load(path)


def champion(con: sqlite3.Connection) -> Bundle | None:
    r = one(con, "SELECT path, sha256 FROM model_registry WHERE state='champion'")
    return _load(get_settings().data_dir / "models" / r["path"], r["sha256"]) if r else None


def rollback(con: sqlite3.Connection, version: str) -> None:
    if not one(con, "SELECT 1 x FROM model_registry WHERE version=? AND gate_passed=1", (version,)):
        raise ValueError("that version does not exist or never passed validation")
    with tx(con):
        con.execute("UPDATE model_registry SET state='retired' WHERE state='champion'")
        con.execute("UPDATE model_registry SET state='champion' WHERE version=?", (version,))
        insert(con, "model_promotion_reviews", {"version": version, "decision": "rollback", "reasons": "[]",
                                                "reviewed_at": iso(now())})
