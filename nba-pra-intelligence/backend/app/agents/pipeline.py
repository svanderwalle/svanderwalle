"""The daily flow: ingest, check, forecast, price, build tickets, review, publish."""
from __future__ import annotations

import json
import math
import sqlite3
import uuid
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np

from ..clock import iso, now, parse, real_now
from ..config import ROOT, get_settings, load_yaml
from ..db import insert, one, rows, tx
from ..domain import odds, stats
from ..domain.reasons import PREVIEW_OK
from ..modeling import registry
from ..modeling.simulate import MAX_PRA
from ..orchestration.dag import Blocked, Skipped, Task, digest, run
from ..orchestration.quota import QuotaRefused
from ..providers import balldontlie_free, nba_injuries, nba_stats, odds_api_free
from ..providers.base import ProviderError, record_health
from . import slate, tickets


def jsonable(x: Any) -> Any:
    if isinstance(x, dict):
        return {str(k): jsonable(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [jsonable(v) for v in x]
    if isinstance(x, np.generic):
        x = x.item()
    if isinstance(x, float) and not math.isfinite(x):
        return None
    return x


def config_hash() -> str:
    return digest({f.name: f.read_text(encoding="utf-8") for f in sorted((ROOT / "config").glob("*.yaml"))})


def draws_path(run_id: str) -> Path:
    return get_settings().data_dir / "draws" / f"{run_id}.npz"


# Workers ---------------------------------------------------------------

def _tracked(con: sqlite3.Connection, provider: str, fn, *a) -> Any:
    """Run a provider call and record what actually happened to it."""
    try:
        return fn(*a)
    except ProviderError as e:
        record_health(con, provider, e.status, error=None if e.status in ("disabled", "missing_key") else str(e))
        raise


def ingest_stats(ctx: dict) -> Any:
    if not ctx["fetch"]:
        raise Skipped("offline refresh")
    return _tracked(ctx["con"], "nba_stats", nba_stats.ingest, ctx["con"], date.fromisoformat(ctx["day"]))


def ingest_injuries(ctx: dict) -> Any:
    if not ctx["fetch"]:
        raise Skipped("offline refresh")
    return _tracked(ctx["con"], "nba_injuries", nba_injuries.refresh, ctx["con"])


def ingest_markets(ctx: dict) -> Any:
    con = ctx["con"]
    if not ctx["odds"]:
        raise Skipped("no credits requested for this run")
    ids = [r["game_id"] for r in rows(con, "SELECT game_id FROM games WHERE game_date=? AND status='scheduled' "
                                           "AND (tip_utc IS NULL OR tip_utc>?)", (ctx["day"], iso(now())))]
    if not ids:
        raise Skipped("no games left to price")
    try:
        return _tracked(con, "odds_api", lambda: odds_api_free.refresh_slate(con, ids, automatic=ctx["automatic"]))
    except QuotaRefused as e:
        record_health(con, "odds_api", "quota_exhausted", error=str(e))
        raise Blocked(str(e)) from None


def quality_check(ctx: dict) -> Any:
    """Reconcile box scores. Problems are recorded; unreconciled games do not stop the slate."""
    con = ctx["con"]
    issues = []
    for r in rows(con, """SELECT t.game_id, t.team_id, t.pts, t.minutes, sum(p.pts) pp, sum(p.seconds)/60.0 pm
            FROM team_boxscores t JOIN player_boxscores p USING(game_id, team_id) WHERE t.source_name<>'synthetic'
            GROUP BY t.game_id, t.team_id HAVING abs(pp-t.pts)>0 OR abs(pm-t.minutes)>6"""):
        issues.append(("box_mismatch", f"{r['game_id']} team {r['team_id']}: points {r['pp']} of {r['pts']}, "
                                       f"minutes {r['pm']:.0f} of {r['minutes']:.0f}"))
    known = {r["detail"] for r in rows(con, "SELECT detail FROM data_quality_events")}
    insert(con, "data_quality_events", [
        {"run_id": ctx["run_id"], "severity": "warning", "code": c, "detail": d, "created_at": iso(real_now())}
        for c, d in issues if d not in known])
    games = one(con, "SELECT count(*) n FROM games WHERE game_date=? AND status<>'postponed'", (ctx["day"],))["n"]
    if games == 0:
        raise Blocked(f"No games are scheduled on {ctx['day']}, or the schedule has not been downloaded.")
    return {"games": games, "box_issues": len(issues)}


def crosscheck_schedule(ctx: dict) -> Any:
    if not ctx["fetch"]:
        raise Skipped("offline refresh")
    con = ctx["con"]
    ours = [(r["h"], r["a"]) for r in rows(con, """SELECT h.abbr h, a.abbr a FROM games g JOIN teams h ON
        h.team_id=g.home_team_id JOIN teams a ON a.team_id=g.away_team_id WHERE game_date=?""", (ctx["day"],))]
    diff = _tracked(con, "balldontlie", balldontlie_free.schedule_mismatches, ours, ctx["day"])
    record_health(con, "balldontlie", "ok", details={"differences": diff})
    return {"differences": diff}


def roster_check(ctx: dict) -> Any:
    sl = slate.load_slate(ctx["con"], ctx["day"], ctx["as_of"])
    teams = {*sl["games"].home_team_id, *sl["games"].away_team_id}
    thin = [int(t) for t in teams if (sl["roster"].team_id == t).sum() < 8]
    if thin:
        raise Blocked(f"Rosters are missing or too small for teams {thin}.")
    ctx["slate"] = sl
    return {"games": len(sl["games"]), "players": len(sl["roster"]),
            "teams_without_report": sum(not t["submitted"] for t in sl["availability"]["teams"].values())}


def forecast_players(ctx: dict) -> Any:
    b = registry.champion(ctx["con"])
    if b is None:
        raise Blocked("No model has been trained yet. Run the training job after a backfill.")
    try:
        ctx["forecasts"] = slate.forecast(ctx["con"], ctx["slate"], b)
    except ValueError as e:
        raise Blocked(str(e)) from None
    ctx["bundle"] = b
    return {"simulated": sum(bool(f.raw) for f in ctx["forecasts"].values())}


def coverage_check(ctx: dict) -> Any:
    """Every team must show four ranked players. A gap is reported, never papered over."""
    fc, top = ctx["forecasts"], load_yaml("profiles")["coverage"]["top_players_per_team"]
    short = [t for t in {f.team_id for f in fc.values()}
             if sum(f.team_id == t and (f.rank_all or 99) <= top for f in fc.values()) < top]
    if short:
        insert(ctx["con"], "data_quality_events", {
            "run_id": ctx["run_id"], "severity": "error", "code": "coverage_gap",
            "detail": f"Teams {short} have fewer than {top} forecastable players", "created_at": iso(real_now())})
    return {"teams_short": short}


def publish_forecasts(ctx: dict) -> Any:
    con, sl, fc, b = ctx["con"], ctx["slate"], ctx["forecasts"], ctx["bundle"]
    names = dict(zip(sl["roster"].player_id, sl["roster"].display_name, strict=True))
    season = sl["games"].season.iloc[0]
    top = load_yaml("profiles")["coverage"]["top_players_per_team"]
    draws, out, snaps, audit = {}, [], [], []
    for f in fc.values():
        h = slate.history(con, f.player_id, sl["day"])
        opp = int(f.row["opp_team_id"])
        w = slate.windows(h, season, opp)
        lad = slate.ladder(f, b)
        surv = b.calibrator(f.raw[0]) if f.raw else None
        pmf = -np.diff(np.append(surv, 0.0)) if surv is not None else None
        listed = sl["status"][f.player_id][1]
        r = f.row
        base = r["min_15"]
        payload = {
            "name": names[f.player_id], "pos_group": r["pos_group"], "opp_team_id": opp, "home": int(r["home"]),
            "status": f.status, "status_reason": listed and listed["reason"], "status_at": listed and listed["reported_at"],
            "status_source": listed and listed["source_name"], "minutes": f.minutes, "minutes_range": f.minutes_range,
            "components": f.components, "pra": f.pra, "if_active": f.projected_if_active,
            "quantiles": {q: int((surv > 1 - q / 100).sum() - 1) for q in (10, 25, 50, 75, 90)} if surv is not None else None,
            "pmf": [round(float(x), 5) for x in pmf[:MAX_PRA]] if pmf is not None else None,
            "scenarios": f.scenario_pra, "blocks": f.blocks, "confidence": f.confidence,
            "confidence_notes": f.confidence_notes, "ladder": lad, "windows": w,
            "rank_eligible": f.rank_eligible, "rank_all": f.rank_all,
            "impact": {
                "minutes_vs_recent": f.minutes - base if base == base else None,
                "vacated_minutes": r["vac_min"], "vacated_same_position": r["vac_same"], "returning_minutes": r["ret_min"],
                "opponent_effect": {c: r[f"{c}_opp"] - 1 for c in ("pts", "reb", "ast")},
                "pace_effect": r["pace_factor"] - 1, "rest_days": r["rest"], "back_to_back": bool(r["b2b"]),
                "four_in_six": bool(r["four_in_six"]), "previous_overtime": bool(r["prev_ot"]),
                "days_since_last_game": r["days_since"], "share_of_last_10": r["share10"], "minutes_sd": r["min_sd"],
                "model_disagreement": f.disagreement}}
        out.append({"run_id": ctx["run_id"], "game_id": f.game_id, "player_id": f.player_id, "team_id": f.team_id,
                    "as_of": sl["as_of"], "model_version": b.version, "rank_all": f.rank_all,
                    "rank_eligible": f.rank_eligible, "availability": f.status, "confidence": f.confidence,
                    "minutes_mean": f.minutes, "pra_mean": f.pra, "payload_json": json.dumps(jsonable(payload))})
        snaps.append({"run_id": ctx["run_id"], "player_id": f.player_id, "game_id": f.game_id,
                      "features_json": json.dumps(jsonable(r))})
        state = ("not_eligible" if f.status == "out" else "not_in_rotation" if "NOT_IN_ROTATION" in f.blocks
                 else "no_history" if "INSUFFICIENT_HISTORY" in f.blocks
                 else "top_four" if (f.rank_eligible or 99) <= top else "outside_top_four")
        audit.append({"run_id": ctx["run_id"], "player_id": f.player_id, "status": state, "detail": ",".join(f.blocks)})
        if f.raw and (f.rank_eligible or 99) <= top:
            draws[str(f.player_id)] = np.stack(f.draws)
    p = draws_path(ctx["run_id"])
    p.parent.mkdir(exist_ok=True)
    np.savez(p, **draws)
    summary = {"environment": sl["environment"], "scenarios": sl["scenarios"], "config_hash": config_hash(),
               "teams": {str(k): v for k, v in sl["availability"]["teams"].items()}}
    with tx(con):
        insert(con, "forecasts", out)
        insert(con, "feature_snapshots", snaps)
        insert(con, "coverage_audit", audit)
        con.execute("UPDATE runs SET state='published', model_version=?, input_hash=?, summary_json=? WHERE run_id=?",
                    (b.version, digest([s["features_json"] for s in snaps]), json.dumps(jsonable(summary)), ctx["run_id"]))
    _prune_draws()
    return {"forecasts": len(out)}


def _prune_draws() -> None:
    keep = load_yaml("models")["simulation"]["keep_draw_runs"]
    files = sorted((get_settings().data_dir / "draws").glob("*.npz"), key=lambda f: f.stat().st_mtime)
    for f in files[:-keep]:
        f.unlink()


def build_tickets(ctx: dict) -> Any:
    legs = None
    out = {}
    for profile in load_yaml("profiles")["profiles"]:
        t = build_ticket(ctx["con"], ctx["run_id"], profile, at=ctx["as_of"], legs=legs)
        out[profile] = t["actual_count"]
    # The evaluation record of every line, as priced at publication.
    con = ctx["con"]
    insert(con, "leg_evaluations", [
        {"run_id": ctx["run_id"], "game_id": x.game_id, "player_id": x.player_id, "threshold": x.threshold,
         "quote_id": x.quote_id, "p_hit": x.p, "p_low": x.p_low, "p_high": x.p_high, "ev_conditional": x.ev,
         "confidence": x.confidence, "reasons_json": json.dumps(x.reasons)}
        for x in slate.price_legs(con, ctx["day"], ctx["as_of"], run_players(con, ctx["run_id"]),
                                  ctx["bundle"].gate_passed)])
    return out


TASKS = [
    Task("stats", ingest_stats, attempts=2),
    Task("schedule_check", crosscheck_schedule, after=("stats",)),
    Task("quality", quality_check, after=("stats",)),
    Task("injuries", ingest_injuries, after=("stats",), attempts=2),
    Task("roster", roster_check, needs=("quality",), after=("injuries",)),
    Task("forecast", forecast_players, needs=("roster",)),
    Task("coverage", coverage_check, needs=("forecast",)),
    Task("publish", publish_forecasts, needs=("forecast", "coverage")),
    Task("markets", ingest_markets, needs=("quality",)),
    Task("tickets", build_tickets, needs=("publish",), after=("markets",)),
]


def refresh(con: sqlite3.Connection, day: str, *, fetch: bool = True, use_odds: bool = False, automatic: bool = False,
            as_of: str | None = None, kind: str = "refresh") -> dict:
    run_id = f"{day.replace('-', '')}-{uuid.uuid4().hex[:8]}"
    ctx = {"con": con, "day": day, "run_id": run_id, "fetch": fetch and not get_settings().is_demo,
           "odds": use_odds and not get_settings().is_demo, "automatic": automatic, "as_of": as_of or iso(now())}
    insert(con, "runs", {"run_id": run_id, "kind": kind, "slate_date": day, "as_of": ctx["as_of"], "state": "running",
                         "created_at": iso(real_now())})
    if as_of is None and ctx["fetch"]:
        # Downloads take minutes. Inputs that arrive during this run belong to it.
        tasks = [*TASKS[:4], Task("clock", lambda c: c.update(as_of=iso(now())), after=("injuries",)), *TASKS[4:-1],
                 Task("clock_prices", lambda c: c.update(as_of=iso(now())), after=("markets",)), TASKS[-1]]
    else:
        tasks = TASKS
    status = run(con, run_id, tasks, ctx)
    if status["publish"] != "PASSED":
        con.execute("UPDATE runs SET state='blocked' WHERE run_id=?", (run_id,))
    return {"run_id": run_id, "tasks": status, "published": status["publish"] == "PASSED"}


# Tickets ---------------------------------------------------------------

def run_players(con: sqlite3.Connection, run_id: str) -> list[dict]:
    return [{**json.loads(r["payload_json"]), "player_id": r["player_id"], "game_id": r["game_id"],
             "team_id": r["team_id"], "forecast_id": r["forecast_id"]}
            for r in rows(con, "SELECT * FROM forecasts WHERE run_id=?", (run_id,))]


def latest_run(con: sqlite3.Connection, day: str) -> dict | None:
    return one(con, "SELECT * FROM runs WHERE slate_date=? AND state='published' ORDER BY as_of DESC, rowid DESC LIMIT 1", (day,))


def newer_availability(con: sqlite3.Connection, r: dict) -> bool:
    """Has a changed injury status reached the app since the run?

    Goes by arrival, not publication: a report published before the forecast can be downloaded after it.
    """
    before = {x["player_id"]: json.loads(x["payload_json"])["status"] for x in
              rows(con, "SELECT player_id, payload_json FROM forecasts WHERE run_id=?", (r["run_id"],))}
    if not one(con, "SELECT 1 x FROM injuries JOIN injury_reports USING(report_id) WHERE game_date=? AND ingested_at>=?",
               (r["slate_date"], r["created_at"])):
        return False
    sl = slate.load_slate(con, r["slate_date"], iso(now()))
    return any(slate.player_status(sl, int(p.player_id), int(p.team_id))[0] != before.get(int(p.player_id))
               for p in sl["roster"].itertuples())


def verdicts(legs: list[tickets.Leg], chosen: list[tickets.Leg], floor: float, conf: list[str], cap: int, target: int
             ) -> dict[int, dict]:
    """One plain answer per player: chosen, qualified but not chosen, or why not."""
    out: dict[int, dict] = {}
    picked = {(x.player_id, x.threshold) for x in chosen}
    by: dict[int, list[tickets.Leg]] = {}
    for x in legs:
        by.setdefault(x.player_id, []).append(x)
    for pid, xs in by.items():
        priced = [x for x in xs if x.quote_id is not None]
        why = {x.threshold: tickets.profile_reasons(x, floor, conf) for x in xs}
        if hit := next((x for x in xs if (pid, x.threshold) in picked), None):
            out[pid] = {"state": "selected", "threshold": hit.threshold, "reasons": []}
            continue
        ok = [x for x in priced if not why[x.threshold]]
        if ok:
            best = max(ok, key=lambda x: x.p)
            out[pid] = {"state": "qualified_not_chosen", "threshold": best.threshold,
                        "reasons": [tickets.unselected_reason(best, chosen, cap, target)]}
            continue
        # Explain with the line that came closest: a priced line if there is one.
        near = min(priced or xs, key=lambda x: (len(why[x.threshold]), abs(x.p - floor)))
        out[pid] = {"state": "no_quote" if not priced else "lines_fail", "threshold": near.threshold,
                    "reasons": why[near.threshold]}
    return out


def build_ticket(con: sqlite3.Connection, run_id: str, profile: str, *, floor: float | None = None,
                 target: int | None = None, at: str | None = None, bundle_american: int | None = None,
                 legs: list[tickets.Leg] | None = None) -> dict:
    cfg = load_yaml("profiles")
    pr, common = cfg["profiles"][profile], cfg["common"]
    floor = pr["min_hit_probability"] if floor is None else floor
    if floor not in pr["selectable_minimums"]:
        raise ValueError(f"the floor must be one of {pr['selectable_minimums']}")
    target = pr["target_legs"] if target is None else target
    if not 1 <= target <= pr["target_legs"]:
        raise ValueError(f"the target must be between 1 and {pr['target_legs']}")
    r = one(con, "SELECT * FROM runs WHERE run_id=? AND state='published'", (run_id,))
    if r is None:
        raise ValueError("that run does not exist or was not published")
    at = at or iso(now())
    model = one(con, "SELECT gate_passed FROM model_registry WHERE version=?", (r["model_version"],))
    path = draws_path(run_id)
    if not path.exists():
        raise ValueError("the simulated draws for this run have been cleared; refresh the slate first")
    with np.load(path) as z:
        draws = {int(k): list(z[k]) for k in z.files}
    players = {p["player_id"]: p for p in run_players(con, run_id)}
    legs = slate.price_legs(con, r["slate_date"], at, list(players.values()), bool(model["gate_passed"]), draws)
    why = {id(x): tickets.profile_reasons(x, floor, pr["allowed_confidence"]) for x in legs}
    pool = [x for x in legs if not why[id(x)] and x.quote_id is not None and x.hits]
    cap = common["max_legs_per_game"]
    chosen = tickets.build(pool, target, max_per_game=cap, payout_weight=pr["payout_weight"],
                           preferred=pr["preferred_probability_min"], coverage_bonus=common["matchup_coverage_bonus"])
    tips = {g["game_id"]: g["tip_utc"] for g in rows(con, "SELECT game_id, tip_utc FROM games WHERE game_date=?", (r["slate_date"],))}
    problems = tickets.review(chosen, floor, target, cap, tips, at)
    summary = tickets.summarise(chosen)
    if bundle_american is not None and chosen:
        d = odds.american_to_decimal(bundle_american)
        summary["bundle"] = {"american": bundle_american, "decimal": d, "break_even": 1 / d,
                             "ev_if_all_play": summary["p_joint"] * d - 1}
    # The highest milestone each remaining player still clears, for research only.
    taken, preview = {x.player_id for x in chosen}, {}
    for x in legs:
        if (x.player_id not in taken and why[id(x)] and set(why[id(x)]) <= PREVIEW_OK
                and (x.player_id not in preview or x.threshold > preview[x.player_id].threshold)):
            preview[x.player_id] = x
    preview = sorted(preview.values(), key=lambda x: -x.p)[:target]

    def view(x: tickets.Leg) -> dict:
        p = players[x.player_id]
        return {"player_id": x.player_id, "game_id": x.game_id, "threshold": x.threshold, "p": x.p, "p_low": x.p_low,
                "p_high": x.p_high, "american": x.american, "implied": 1 / x.decimal if x.decimal else None,
                "fair_american": odds.fair_american(x.p), "ev": x.ev, "confidence": x.confidence, "quote_id": x.quote_id,
                "reasons": why[id(x)], "name": p["name"], "team_id": p["team_id"], "opp_team_id": p["opp_team_id"],
                "status": p["status"], "minutes": p["minutes"], "minutes_range": p["minutes_range"], "pra": p["pra"],
                "quantiles": p["quantiles"], "minutes_vs_recent": p["impact"]["minutes_vs_recent"]}

    chosen.sort(key=lambda x: (tips[x.game_id] or "", x.game_id, -x.p))
    state = "blocked" if problems else "empty" if not chosen else "complete" if len(chosen) == target else "partial"
    payload = {
        "legs": [view(x) for x in chosen] if not problems else [], "summary": summary if not problems else {"p_joint": None},
        "preview": [view(x) for x in preview], "review": problems,
        "verdicts": verdicts(legs, chosen if not problems else [], floor, pr["allowed_confidence"], cap, target),
        "pool": {"lines": len(legs), "priced": sum(x.quote_id is not None for x in legs), "qualified_lines": len(pool),
                 "qualified_players": len({x.player_id for x in pool})},
        # Payout after a void depends on house rules nobody has verified yet.
        "p_no_loss": None, "settlement_verified": bool(cfg["settlement"]["verified"]),
        "lineage": {"run_id": run_id, "model_version": r["model_version"], "forecast_as_of": r["as_of"],
                    "config_hash": config_hash()}}
    row = {"parlay_id": uuid.uuid4().hex[:12], "run_id": run_id, "profile": profile, "floor": floor, "as_of": at,
           "state": state, "target_count": target, "actual_count": len(payload["legs"]),
           "p_joint": payload["summary"]["p_joint"], "payload_json": json.dumps(jsonable(payload)), "created_at": iso(real_now())}
    with tx(con):
        insert(con, "parlay_runs", row)
        insert(con, "parlay_legs", [
            {"parlay_id": row["parlay_id"], "seq": i, "game_id": x["game_id"], "player_id": x["player_id"],
             "threshold": x["threshold"], "p_hit": x["p"], "odds_american": x["american"], "quote_id": x["quote_id"]}
            for i, x in enumerate(payload["legs"], 1)])
    return row


# After the games -------------------------------------------------------

def postgame(con: sqlite3.Connection, day: str, *, fetch: bool = True) -> dict:
    """Collect finals, settle paper tickets, explain every forecast miss with evidence only."""
    out = {"finals": 0, "audited": 0, "settled": 0}
    if fetch and not get_settings().is_demo:
        for g in rows(con, "SELECT game_id FROM games WHERE game_date=? AND status<>'postponed'", (day,)):
            try:
                out["finals"] += bool(nba_stats.ingest_final_box(con, g["game_id"]))
            except ProviderError as e:
                record_health(con, "nba_stats", e.status, error=str(e))
                break
    rules = load_yaml("profiles")["settlement"]["rule_version"]
    # The last forecast made before each game tipped is the one held to account.
    fc = rows(con, """SELECT f.*, g.tip_utc FROM forecasts f JOIN games g USING(game_id) WHERE g.game_date=? AND
        (g.tip_utc IS NULL OR f.as_of<g.tip_utc) AND EXISTS(SELECT 1 FROM team_boxscores b WHERE b.game_id=f.game_id)
        AND f.forecast_id=(SELECT max(x.forecast_id) FROM forecasts x WHERE x.player_id=f.player_id
        AND x.game_id=f.game_id AND (g.tip_utc IS NULL OR x.as_of<g.tip_utc))
        AND NOT EXISTS(SELECT 1 FROM error_attribution e WHERE e.forecast_id=f.forecast_id)""", (day,))
    box = {(b["game_id"], b["player_id"]): b for b in rows(con, "SELECT * FROM player_boxscores WHERE game_date=?", (day,))}
    tb = {(b["game_id"], b["team_id"]): b for b in rows(con, "SELECT * FROM team_boxscores WHERE game_date=?", (day,))}
    stamp, audits = iso(real_now()), []
    for f in fc:
        p = json.loads(f["payload_json"])
        if p["if_active"] or p["quantiles"] is None:
            continue
        b = box.get((f["game_id"], f["player_id"]))
        t = tb[f["game_id"], f["team_id"]]
        margin = t["pts"] - tb[f["game_id"], t["opp_team_id"]]["pts"]
        ot = t["minutes"] > 250
        if b is None or not b["played"]:
            audits.append({"forecast_id": f["forecast_id"], "played": 0, "actual_minutes": 0, "actual_pra": None,
                           "minutes_contribution": None, "production_contribution": None, "category": "did_not_play",
                           "detail_json": json.dumps({"reason": b and b["dnp_reason"], "margin": margin}), "audited_at": stamp})
            continue
        pra, m = b["pts"] + b["reb"] + b["ast"], b["seconds"] / 60
        d = stats.decompose_error(m, f["minutes_mean"], pra, f["pra_mean"])
        inside = p["quantiles"]["10"] <= pra <= p["quantiles"]["90"]
        lo, hi = p["minutes_range"]
        if inside:
            cat = "within_range"
        elif lo <= m <= hi or abs(d["production"]) > abs(d["minutes"]):
            cat = "production"
        elif abs(margin) >= 20 and m < lo:
            cat = "minutes_lopsided_game"
        elif ot and m > hi:
            cat = "minutes_overtime"
        else:
            cat = "minutes_unexplained"  # no documented cause, so none is claimed
        audits.append({"forecast_id": f["forecast_id"], "played": 1, "actual_minutes": m, "actual_pra": pra,
                       "minutes_contribution": d["minutes"], "production_contribution": d["production"], "category": cat,
                       "detail_json": json.dumps({"margin": margin, "overtime": ot, "pts": b["pts"], "reb": b["reb"],
                                                  "ast": b["ast"]}), "audited_at": stamp})
    legs = rows(con, """SELECT l.* FROM parlay_legs l JOIN games g USING(game_id) WHERE g.game_date=? AND NOT EXISTS(
        SELECT 1 FROM settlements s WHERE s.parlay_id=l.parlay_id AND s.seq=l.seq)""", (day,))
    done = {g for g, _ in tb}
    settled = []
    for x in legs:
        if x["game_id"] not in done:
            continue
        b = box.get((x["game_id"], x["player_id"]))
        pra = b["pts"] + b["reb"] + b["ast"] if b and b["played"] else None
        settled.append({"parlay_id": x["parlay_id"], "seq": x["seq"], "rule_version": rules, "actual_pra": pra,
                        "result": "did_not_play" if pra is None else "hit" if pra >= x["threshold"] else "miss",
                        "settled_at": stamp})
    with tx(con):
        insert(con, "error_attribution", audits)
        insert(con, "settlements", settled)
    return {**out, "audited": len(audits), "settled": len(settled)}


def pending_postgame(con: sqlite3.Connection) -> list[str]:
    today = parse(iso(now())).date().isoformat()
    return [r["d"] for r in rows(con, """SELECT DISTINCT g.game_date d FROM forecasts f JOIN games g USING(game_id)
        WHERE g.game_date<? AND NOT EXISTS(SELECT 1 FROM error_attribution e JOIN forecasts x USING(forecast_id)
        WHERE x.game_id=g.game_id) ORDER BY d""", (today,))]
