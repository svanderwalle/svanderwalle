"""Read models for the web app. Everything here is assembled from stored, timestamped rows."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import sqlite3

from ..agents import pipeline, slate
from ..clock import iso, local_date, minutes_since, now, parse
from ..config import get_settings, load_yaml
from ..db import get_meta, one, rows
from ..domain import odds, stats
from ..domain.reasons import explain
from ..modeling.validate import BUCKETS, bucket_name
from ..providers.manual import coverage_status


def teams(con: sqlite3.Connection) -> dict[int, dict]:
    return {t["team_id"]: t for t in rows(con, "SELECT * FROM teams")}


def meta(con: sqlite3.Connection) -> dict:
    m = one(con, "SELECT version, gate_passed, dataset, created_at FROM model_registry WHERE state='champion'")
    p = load_yaml("profiles")
    beat = get_meta(con, "scheduler_heartbeat")
    return {"mode": get_settings().app_mode, "now": iso(now()), "today": local_date().isoformat(),
            "timezone": get_settings().app_timezone, "model": m,
            "profiles": {k: {"label": v["label"], "floor": v["min_hit_probability"], "floors": v["selectable_minimums"],
                             "preferred": v["preferred_probability_min"], "target": v["target_legs"]}
                         for k, v in p["profiles"].items()},
            "sportsbook": slate.reference_book(), "quote_max_age_minutes": load_yaml("freshness")["quote_max_age_minutes"],
            "scheduler_running": bool(beat) and minutes_since(beat, now()) < 5 if not get_settings().is_demo else False,
            "unconfirmed_quotes": one(con, "SELECT count(*) n FROM market_quotes WHERE source='manual' AND confirmed=0")["n"]}


def game_lines(con: sqlite3.Connection, day: str, at: str) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for q in rows(con, """SELECT q.* FROM market_quotes q JOIN games g USING(game_id) WHERE g.game_date=? AND
            q.market_type<>'player_pra' AND q.source_as_of<=? ORDER BY q.source_as_of""", (day, at)):
        out.setdefault(q["game_id"], {})[f"{q['market_type']}_{q['side']}"] = q
    res = {}
    for gid, m in out.items():
        r: dict = {"book": next(iter(m.values()))["book_id"], "as_of": max(q["source_as_of"] for q in m.values())}
        if s := m.get("spread_home"):
            r["home_spread"] = s["line"]
        if t := m.get("total_over"):
            r["total"] = t["line"]
        if "home_spread" in r and "total" in r:
            r["home_points"], r["away_points"] = odds.implied_team_points(r["total"], r["home_spread"])
        if (h := m.get("h2h_home")) and (a := m.get("h2h_away")):
            r["home_moneyline"], r["away_moneyline"] = h["odds_american"], a["odds_american"]
            r["home_win"] = odds.devig([1 / h["odds_decimal"], 1 / a["odds_decimal"]])[0]
        res[gid] = r
    return res


def latest_tickets(con: sqlite3.Connection, run_id: str) -> dict[str, dict]:
    out = {}
    for name, p in load_yaml("profiles")["profiles"].items():
        r = one(con, "SELECT * FROM parlay_runs WHERE run_id=? AND profile=? AND floor=? ORDER BY rowid DESC LIMIT 1",
                (run_id, name, p["min_hit_probability"]))
        if r:
            out[name] = r | {"payload": json.loads(r["payload_json"])}
    return out


def ticket_flags(con: sqlite3.Connection, run: dict, legs: list[dict]) -> dict:
    """What has changed since the ticket was built. The ticket itself is never edited."""
    at, max_age = now(), load_yaml("freshness")["quote_max_age_minutes"]
    ids = [x["quote_id"] for x in legs if x["quote_id"]]
    q = rows(con, f"SELECT source_as_of FROM market_quotes WHERE quote_id IN ({','.join('?' * len(ids))})", ids)
    ages = [minutes_since(x["source_as_of"], at) for x in q]
    started = {r["game_id"] for r in rows(con, "SELECT game_id FROM games WHERE game_date=? AND tip_utc<=?",
                                          (run["slate_date"], iso(at)))}
    return {"prices_expired": any(a > max_age for a in ages), "oldest_price_minutes": max(ages, default=None),
            "started_games": sorted({x["game_id"] for x in legs} & started),
            "availability_changed": pipeline.newer_availability(con, run)}


def leading(players: list[dict], top: int) -> set[int]:
    """Each team's top players who could play, plus anyone ruled out who would be among them if healthy.

    Forecasts for active players include the minutes an absent teammate leaves, so a ruled-out player is also
    compared on recent averages, where neither side has that boost.
    """
    keep = {f["player_id"] for f in players if (f["rank_eligible"] or 99) <= top}
    for f in players:
        if f["status"] == "out" and f["rank_all"]:
            mates = [x for x in players if x["team_id"] == f["team_id"] and x["rank_eligible"]]
            by_forecast = sum(x["rank_all"] < f["rank_all"] for x in mates)
            by_average = sum((x["windows"]["l20"]["mean"] or 0) > (f["windows"]["l20"]["mean"] or 0) for x in mates)
            if min(by_forecast, by_average) < top:
                keep.add(f["player_id"])
    return keep


def ticket_view(con: sqlite3.Connection, r: dict) -> dict:
    run = one(con, "SELECT * FROM runs WHERE run_id=?", (r["run_id"],))
    p = r.get("payload") or json.loads(r["payload_json"])
    t = teams(con)
    games = {g["game_id"]: g for g in rows(con, "SELECT * FROM games WHERE game_date=?", (run["slate_date"],))}
    names = {x["player_id"]: x["display_name"] for x in rows(con, """SELECT player_id, display_name FROM players
        JOIN forecasts USING(player_id) WHERE run_id=?""", (r["run_id"],))}
    fc = {f["player_id"]: f for f in pipeline.run_players(con, r["run_id"])}

    def leg(x: dict) -> dict:
        h = [g["pra"] for g in recent_games(con, x["player_id"], run["slate_date"])]
        w = fc[x["player_id"]]["windows"]
        vs = [g["pra"] for g in recent_games(con, x["player_id"], run["slate_date"], 5, x["opp_team_id"])]
        return x | {"team": t[x["team_id"]]["abbr"], "opp": t[x["opp_team_id"]]["abbr"],
                    "home": games[x["game_id"]]["home_team_id"] == x["team_id"], "tip_utc": games[x["game_id"]]["tip_utc"],
                    "reasons": explain(x["reasons"]), "l10": stats.hit_summary(h[-10:], x["threshold"]),
                    "l20": stats.hit_summary(h[-20:], x["threshold"]), "h2h": stats.hit_summary(vs, x["threshold"]),
                    "l10_mean": w["l10"]["mean"], "l20_mean": w["l20"]["mean"]}

    s = p["summary"]
    if s.get("pairs"):
        s["pairs"] = [q | {"a": names[q["a"]], "b": names[q["b"]]} for q in s["pairs"]]
    top = load_yaml("profiles")["coverage"]["top_players_per_team"]
    excluded, keep = [], leading(list(fc.values()), top)
    for f in fc.values():
        if f["player_id"] not in keep:
            continue
        v = p["verdicts"].get(str(f["player_id"])) or {"state": "not_eligible", "threshold": None, "reasons": f["blocks"]}
        if v["state"] != "selected":
            excluded.append({"player_id": f["player_id"], "name": f["name"], "team": t[f["team_id"]]["abbr"],
                             "game_id": f["game_id"], "pra": f["pra"], "state": v["state"], "threshold": v["threshold"],
                             "reasons": explain(v["reasons"])})
    excluded.sort(key=lambda x: -(x["pra"] or 0))
    settled = {x["seq"]: x for x in rows(con, "SELECT * FROM settlements WHERE parlay_id=?", (r["parlay_id"],))}
    legs = [leg(x) | {"result": settled.get(i)} for i, x in enumerate(p["legs"], 1)]
    return {"parlay_id": r["parlay_id"], "profile": r["profile"], "floor": r["floor"], "as_of": r["as_of"],
            "state": r["state"], "target": r["target_count"], "count": r["actual_count"], "slate_date": run["slate_date"],
            "legs": legs, "preview": [leg(x) for x in p["preview"]], "summary": s, "excluded": excluded,
            "review": p["review"], "pool": p["pool"], "p_no_loss": p["p_no_loss"],
            "settlement_verified": p["settlement_verified"], "lineage": p["lineage"], "flags": ticket_flags(con, run, p["legs"])}


def recent_games(con: sqlite3.Connection, pid: int, day: str, limit: int = 20, opp: int | None = None) -> list[dict]:
    """Played games before the slate, oldest first."""
    r = rows(con, f"""SELECT b.game_id, b.game_date, b.pts, b.reb, b.ast, b.pts+b.reb+b.ast pra, b.seconds/60.0 minutes,
        b.starter, b.home, b.season, b.team_id, b.opp_team_id, t.abbr opp, tb.minutes>250 overtime FROM player_boxscores b JOIN teams t
        ON t.team_id=b.opp_team_id LEFT JOIN team_boxscores tb ON tb.game_id=b.game_id AND tb.team_id=b.team_id
        WHERE b.player_id=? AND b.game_date<? AND b.played=1 {'AND b.opp_team_id=?' if opp else ''}
        ORDER BY b.game_date DESC, b.game_id DESC LIMIT ?""", (pid, day, *([opp] if opp else []), limit))
    return r[::-1]


def slate_view(con: sqlite3.Connection, day: str) -> dict:
    at = iso(now())
    t = teams(con)
    games = rows(con, "SELECT * FROM games WHERE game_date=? ORDER BY tip_utc, game_id", (day,))
    run = pipeline.latest_run(con, day)
    lines = game_lines(con, day, at)
    out = {"date": day, "now": at, "run": None, "games": [], "summary": {}}
    env, reports, players, tickets = {}, {}, [], {}
    if run:
        s = json.loads(run["summary_json"])
        env, reports = s["environment"], s["teams"]
        players = pipeline.run_players(con, run["run_id"])
        tickets = latest_tickets(con, run["run_id"])
        out["run"] = {"run_id": run["run_id"], "as_of": run["as_of"], "model_version": run["model_version"],
                      "availability_changed": pipeline.newer_availability(con, run)}
    last = one(con, "SELECT * FROM runs WHERE slate_date=? ORDER BY rowid DESC LIMIT 1", (day,))
    if last and last["state"] == "blocked":
        out["blocked"] = [x["message"] for x in rows(con, """SELECT message FROM task_runs WHERE run_id=? AND
            status IN ('BLOCKED','FAILED') AND message NOT LIKE 'waiting on%'""", (last["run_id"],))]
    top = load_yaml("profiles")["coverage"]["top_players_per_team"]
    prices = slate.current_quotes(con, day, at)
    priced = {k[0] for k in prices}

    def card(f: dict) -> dict:
        v = {}
        for name, tk in tickets.items():
            x = tk["payload"]["verdicts"].get(str(f["player_id"])) or {"state": "not_eligible", "threshold": None,
                                                                      "reasons": f["blocks"]}
            v[name] = {"state": x["state"], "threshold": x["threshold"], "reasons": explain(x["reasons"])}
        rec = recent_games(con, f["player_id"], day, 10) if (f["rank_all"] or 99) <= top + 4 or f["player_id"] in keep else []
        floor_line = max((x["k"] for x in f["ladder"] if x["p"] >= 0.70), default=None)
        return {"player_id": f["player_id"], "name": f["name"], "pos": f["pos_group"], "status": f["status"],
                "status_reason": f["status_reason"], "rank_all": f["rank_all"], "rank_eligible": f["rank_eligible"],
                "minutes": f["minutes"], "minutes_vs_recent": f["impact"]["minutes_vs_recent"], "pra": f["pra"],
                "quantiles": f["quantiles"], "if_active": f["if_active"], "confidence": f["confidence"],
                "l10": [{"pra": g["pra"], "date": g["game_date"], "opp": g["opp"]} for g in rec],
                "l10_mean": f["windows"]["l10"]["mean"], "season_mean": f["windows"]["season"]["mean"],
                "line_at_70": floor_line,
                "lines": [{"k": x["k"], "p": x["p"], "american": prices[f["player_id"], x["k"]]["odds_american"]}
                          for x in f["ladder"] if (f["player_id"], x["k"]) in prices],
                "priced": f["player_id"] in priced, "blocks": explain(f["blocks"]), "verdicts": v}

    keep = leading(players, top)
    by_team: dict[int, list] = {}
    for f in players:
        by_team.setdefault(f["team_id"], []).append(f)
    for g in games:
        sides = {}
        for side in ("away", "home"):
            tid = g[f"{side}_team_id"]
            mine = sorted(by_team.get(tid, []), key=lambda f: (f["rank_all"] or 99, -(f["pra"] or 0)))
            show = [f for f in mine if f["player_id"] in keep]
            rest = [f for f in mine if f not in show]
            sides[side] = {"team_id": tid, "abbr": t[tid]["abbr"], "name": f"{t[tid]['city']} {t[tid]['name']}".strip(),
                           "report": reports.get(str(tid)), "top": [card(f) for f in show], "rest": [card(f) for f in rest],
                           "counts": {"considered": len(mine), "forecast": sum(f["quantiles"] is not None for f in mine),
                                      "out": sum(f["status"] == "out" for f in mine)}}
        out["games"].append({"game_id": g["game_id"], "tip_utc": g["tip_utc"], "status": g["status"], "arena": g["arena"],
                             "neutral": bool(g["neutral"]), "started": bool(g["tip_utc"] and g["tip_utc"] <= at),
                             "lines": lines.get(g["game_id"]), "environment": env.get(g["game_id"]), **sides})
    eligible = [f for f in players if (f["rank_eligible"] or 99) <= top]
    out["summary"] = {
        "games": len(games), "players_considered": len(players),
        "players_forecast": sum(f["quantiles"] is not None for f in players),
        "unresolved": sum(f["status"] in ("questionable", "doubtful") for f in players),
        "out": sum(f["status"] == "out" for f in players),
        "teams_without_report": sum(not r["submitted"] for r in reports.values()),
        "top_four_priced": sum(f["player_id"] in priced for f in eligible), "top_four": len(eligible),
        "tickets": {k: {"count": x["actual_count"], "target": x["target_count"], "state": x["state"],
                        "p_joint": x["p_joint"]} for k, x in tickets.items()}}
    return out


def player_view(con: sqlite3.Connection, pid: int, game_id: str, run_id: str | None = None) -> dict | None:
    g = one(con, "SELECT * FROM games WHERE game_id=?", (game_id,))
    run = g and (one(con, "SELECT * FROM runs WHERE run_id=?", (run_id,)) if run_id else pipeline.latest_run(con, g["game_date"]))
    f = run and one(con, "SELECT * FROM forecasts WHERE run_id=? AND player_id=? AND game_id=?", (run["run_id"], pid, game_id))
    if not f:
        return None
    p = json.loads(f["payload_json"]) | {"player_id": pid, "game_id": game_id, "team_id": f["team_id"]}
    day, t = g["game_date"], teams(con)
    h = recent_games(con, pid, day, 200)
    pra = [x["pra"] for x in h]
    season = [x["pra"] for x in h if x["season"] == g["season"]]
    vs = recent_games(con, pid, day, 10, p["opp_team_id"])
    last20 = h[-20:]
    absences = rows(con, """SELECT b.game_date, o.abbr opp, x.dnp_reason reason FROM team_boxscores b JOIN teams o ON
        o.team_id=b.opp_team_id LEFT JOIN player_boxscores x ON x.game_id=b.game_id AND x.player_id=?
        WHERE b.team_id=? AND b.game_date>? AND b.game_date<? AND coalesce(x.played,0)=0 ORDER BY b.game_date""",
                    (pid, f["team_id"], last20[0]["game_date"] if last20 else day, day))
    gate = bool(one(con, "SELECT gate_passed g FROM model_registry WHERE version=?", (run["model_version"],))["g"])
    legs = slate.price_legs(con, day, iso(now()), [p], gate)
    quotes = slate.current_quotes(con, day, iso(now()))
    cfg = load_yaml("profiles")["profiles"]
    margin = load_yaml("models")["severe_miss_margin"]
    from ..agents.tickets import profile_reasons
    table = []
    for x in legs:
        q = quotes.get((pid, x.threshold))
        table.append({
            "threshold": x.threshold, "p": x.p, "p_low": x.p_low, "p_high": x.p_high, "confidence": x.confidence,
            "american": x.american, "implied": 1 / x.decimal if x.decimal else None, "ev": x.ev,
            "ev_low": x.p_low * x.decimal - 1 if x.decimal else None, "ev_high": x.p_high * x.decimal - 1 if x.decimal else None,
            "fair_american": odds.fair_american(x.p), "quote_source": q and q["source"], "quote_as_of": q and q["source_as_of"],
            "l10": stats.hit_summary(pra[-10:], x.threshold), "l20": stats.hit_summary(pra[-20:], x.threshold),
            "season": stats.hit_summary(season, x.threshold), "h2h": stats.hit_summary([v["pra"] for v in vs], x.threshold),
            "misses": {"l10": stats.miss_profile(pra[-10:], x.threshold, margin), "l20": stats.miss_profile(pra[-20:], x.threshold, margin),
                       "season": stats.miss_profile(season, x.threshold, margin)},
            "profiles": {k: explain(profile_reasons(x, c["min_hit_probability"], c["allowed_confidence"])) for k, c in cfg.items()}})
    mates = [{"player_id": m["player_id"], "name": m["name"], "status": m["status"], "minutes": m["minutes"],
              "reason": m["status_reason"], "same_team": m["team_id"] == f["team_id"]}
             for m in pipeline.run_players(con, run["run_id"]) if m["game_id"] == game_id and m["player_id"] != pid
             and m["status"] not in ("active", "unknown") and (m["minutes"] or 0) >= 10]
    return p | {
        "team": t[f["team_id"]]["abbr"], "opp": t[p["opp_team_id"]]["abbr"], "tip_utc": g["tip_utc"], "game_date": day,
        "season": g["season"], "as_of": run["as_of"], "model_version": run["model_version"], "gate_passed": gate,
        "blocks": explain(p["blocks"]), "last20": last20, "absences": absences, "h2h": vs, "table": table,
        "severe_margin": margin, "lowest": sorted(pra[-40:])[:5], "listed_players": mates}


def model_view(con: sqlite3.Connection) -> dict:
    r = one(con, "SELECT * FROM model_registry WHERE state='champion'")
    return {"champion": r and {"version": r["version"], "created_at": r["created_at"], "dataset": r["dataset"],
                               "gate_passed": bool(r["gate_passed"]), "report": json.loads(r["report_json"])},
            "gates": load_yaml("models")["gates"],
            "versions": rows(con, "SELECT version, created_at, variant, dataset, state, gate_passed FROM model_registry ORDER BY created_at DESC LIMIT 20")}


def quality_view(con: sqlite3.Connection) -> dict:
    from .. import jobs

    fresh = one(con, """SELECT (SELECT max(game_date) FROM player_boxscores) box_scores, (SELECT max(reported_at) FROM injury_reports) injuries,
        (SELECT max(source_as_of) FROM market_quotes WHERE market_type='player_pra') prices,
        (SELECT count(DISTINCT game_id) FROM team_boxscores) games, (SELECT count(*) FROM player_boxscores WHERE played=1) player_games""")
    last = one(con, "SELECT run_id, kind, slate_date, as_of, state FROM runs ORDER BY rowid DESC LIMIT 1")
    return {"providers": jobs.health(con), "quota": jobs.quota(con), "freshness": fresh, "coverage_check": coverage_status(con),
            "last_run": last and last | {"tasks": rows(con, "SELECT task_id, status, message, finished_at FROM task_runs WHERE run_id=? ORDER BY rowid", (last["run_id"],))},
            "events": rows(con, "SELECT severity, code, detail, created_at FROM data_quality_events ORDER BY id DESC LIMIT 30"),
            "identity_queue": rows(con, "SELECT id, provider, raw_value, created_at FROM identity_review_queue WHERE state='open' ORDER BY id DESC LIMIT 50"),
            "unconfirmed": quotes_view(con, "q.source='manual' AND q.confirmed=0"),
            "to_compare": quotes_view(con, """q.source='odds_api' AND q.market_type='player_pra' AND
                NOT EXISTS(SELECT 1 FROM book_coverage_checks c WHERE c.quote_id=q.quote_id)""", 15),
            "drift": jobs.drift(con)}


def quotes_view(con: sqlite3.Connection, where: str, limit: int = 100) -> list[dict]:
    return rows(con, f"""SELECT q.quote_id, q.game_id, q.source, q.book_id, q.threshold, q.line, q.line_operator, q.odds_american, q.source_as_of,
        q.confirmed, q.note, p.display_name name, q.player_id FROM market_quotes q LEFT JOIN players p USING(player_id)
        WHERE {where} ORDER BY q.source_as_of DESC, q.quote_id LIMIT {int(limit)}""")


def history_view(con: sqlite3.Connection) -> dict:
    """Paper results only. The last ticket built before the first tip of each slate is the one that counts."""
    official = rows(con, """SELECT p.*, r.slate_date FROM parlay_runs p JOIN runs r USING(run_id) WHERE p.rowid IN (
        SELECT max(x.rowid) FROM parlay_runs x JOIN runs y USING(run_id) WHERE x.as_of <
        coalesce((SELECT min(tip_utc) FROM games g WHERE g.game_date=y.slate_date), '9999') GROUP BY y.slate_date, x.profile)
        ORDER BY r.slate_date DESC, p.profile""")
    floors = {k: v["min_hit_probability"] for k, v in load_yaml("profiles")["profiles"].items()}
    tickets, flat = [], {k: {"legs": 0, "hits": 0, "net": 0.0, "expected": 0.0} for k in floors}
    for r in official:
        legs = rows(con, """SELECT l.*, s.result, s.actual_pra, p.display_name name FROM parlay_legs l JOIN players p USING(player_id)
            LEFT JOIN settlements s ON s.parlay_id=l.parlay_id AND s.seq=l.seq WHERE l.parlay_id=? ORDER BY l.seq""", (r["parlay_id"],))
        done = [x for x in legs if x["result"]]
        for x in done:
            if x["result"] != "did_not_play":
                a = flat[r["profile"]]
                a["legs"] += 1
                a["hits"] += x["result"] == "hit"
                a["expected"] += x["p_hit"]
                a["net"] += odds.american_to_decimal(x["odds_american"]) - 1 if x["result"] == "hit" else -1
        tickets.append({"parlay_id": r["parlay_id"], "slate_date": r["slate_date"], "profile": r["profile"], "count": len(legs),
                        "p_joint": r["p_joint"], "hits": sum(x["result"] == "hit" for x in done),
                        "misses": sum(x["result"] == "miss" for x in done), "did_not_play": sum(x["result"] == "did_not_play" for x in done),
                        "settled": bool(legs) and len(done) == len(legs), "legs": legs})
    # Reliability of published forecasts, measured as validation does: one milestone per player-game in each range,
    # picked by a fixed shuffle (always taking the lowest line would flatter the top range), near-certain lines left out.
    ev = sorted(rows(con, """SELECT l.p_hit p, (b.pts+b.reb+b.ast)>=l.threshold y, l.player_id||l.game_id k, l.leg_id FROM error_attribution e
        JOIN forecasts f USING(forecast_id) JOIN leg_evaluations l ON l.run_id=f.run_id AND l.player_id=f.player_id
        JOIN player_boxscores b ON b.game_id=f.game_id AND b.player_id=f.player_id WHERE e.played=1 AND f.rank_eligible<=4
        AND l.p_hit>0.02 AND l.p_hit<0.98"""), key=lambda x: hashlib.sha256(str(x["leg_id"]).encode()).digest())
    rel = []
    for lo, hi in BUCKETS:
        seen, b = set(), []
        for x in ev:
            if lo <= x["p"] < hi and x["k"] not in seen:
                seen.add(x["k"])
                b.append(x)
        n, k = len(b), sum(x["y"] for x in b)
        ci = stats.wilson(k, n)
        rel.append({"bucket": bucket_name(lo, hi), "low": lo, "high": hi, "n": n, "mean_p": sum(x["p"] for x in b) / n if n else None,
                    "observed": k / n if n else None, "ci_low": ci and ci[0], "ci_high": ci and ci[1]})
    misses = rows(con, """SELECT e.*, f.player_id, f.game_id, f.run_id, f.pra_mean, f.minutes_mean, f.confidence, f.availability,
        p.display_name name, g.game_date, t.abbr team FROM error_attribution e JOIN forecasts f USING(forecast_id)
        JOIN players p USING(player_id) JOIN games g USING(game_id) JOIN teams t ON t.team_id=f.team_id
        WHERE e.played=1 AND f.rank_eligible<=4 AND e.category<>'within_range' ORDER BY g.game_date DESC,
        abs(e.actual_pra-f.pra_mean) DESC LIMIT 40""")
    for m in misses:
        m["detail"] = json.loads(m.pop("detail_json"))
    return {"tickets": tickets, "flat": flat, "reliability": rel, "misses": misses,
            "categories": rows(con, "SELECT category, count(*) n FROM error_attribution e JOIN forecasts f USING(forecast_id) "
                                    "WHERE f.rank_eligible<=4 GROUP BY 1 ORDER BY 2 DESC")}


def export(con: sqlite3.Connection, r: dict, fmt: str) -> tuple[str, str]:
    v = ticket_view(con, r)
    head = [f"{'DEMO, SYNTHETIC DATA. ' if get_settings().is_demo else ''}Research only. Not a bet and not a guarantee.",
            f"Slate {v['slate_date']}, {v['profile']}, built {v['as_of']}, floor {v['floor']}, {v['count']} of {v['target']} legs",
            f"Forecast run {v['lineage']['run_id']} as of {v['lineage']['forecast_as_of']}, model {v['lineage']['model_version']}"]
    if fmt == "json":
        return json.dumps(v | {"notice": head[0]}, indent=2), "application/json"
    cols = ["name", "team", "opp", "threshold", "american", "p", "p_low", "p_high", "implied", "ev", "confidence", "minutes", "pra"]
    if fmt == "csv":
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerows([[f"# {h}"] for h in head])
        w.writerow(cols)
        # A leading = + - or @ in a text cell would run as a formula in a spreadsheet.
        w.writerows([[("'" + x[c]) if isinstance(x[c], str) and x[c][:1] in "=+-@" else x[c] for c in cols] for x in v["legs"]])
        return buf.getvalue(), "text/csv"
    pj = v["summary"].get("p_joint")
    lines = ["# PRA research ticket", "", *[f"> {h}" for h in head], "",
             f"All legs hit: {pj:.2%} (at least one misses: {1 - pj:.2%})" if pj is not None else "No qualified legs.", "",
             "| Player | Line | Price | Chance | Range | Breakeven | EV | Confidence |", "|---|---|---|---|---|---|---|---|"]
    lines += [f"| {x['name'].replace('|', '')} ({x['team']} v {x['opp']}) | {x['threshold']}+ | {x['american']:+d} | {x['p']:.1%} | "
              f"{x['p_low']:.0%} to {x['p_high']:.0%} | {x['implied']:.1%} | {x['ev']:+.1%} | {x['confidence']} |" for x in v["legs"]]
    return "\n".join(lines) + "\n", "text/markdown"


def parse_day(s: str | None) -> str:
    from datetime import date

    return date.fromisoformat(s).isoformat() if s else local_date(parse(iso(now()))).isoformat()
