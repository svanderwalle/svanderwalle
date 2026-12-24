"""Seeds the demo database: an invented league, invented prices, one evening's slate and a paper history."""
from __future__ import annotations

import sqlite3
import zlib
from datetime import datetime, timedelta

import joblib
import numpy as np
import pandas as pd
from scipy.stats import norm

from .agents import pipeline
from .clock import DEMO_NOW, iso, tz
from .config import get_settings
from .db import connect, get_meta, insert, migrate, set_meta, tx
from .domain.odds import american_to_decimal, decimal_to_american
from .modeling import registry, synth
from .providers.base import record_health

SEED_VERSION = "5"
PAPER_DAYS = 6


def tip(day: str, slot: int) -> str:
    local = datetime.fromisoformat(day).replace(hour=19, tzinfo=tz()) + timedelta(minutes=30 * slot)
    return iso(local)


def seed(log=print) -> None:
    if not get_settings().is_demo:
        raise RuntimeError("demo data can only be written in demo mode")
    con = connect()
    migrate(con)
    if get_meta(con, "seed_version") == SEED_VERSION:
        log("Demo data is ready.")
        return
    if con.execute("SELECT count(*) FROM games").fetchone()[0]:
        con.close()
        for f in get_settings().data_dir.glob("app.sqlite*"):  # demo directory only
            f.unlink()
        con = connect()
        migrate(con)
    log("Building the synthetic league...")
    lg = synth.make()
    past = sorted(lg.games.game_date.unique())
    paper = past[-PAPER_DAYS:]
    stamp = iso(DEMO_NOW)
    src = {"source_name": "synthetic", "ingested_at": stamp}
    with tx(con):
        insert(con, "teams", lg.teams.to_dict("records"))
        insert(con, "players", [{**r, "position": r["pos_group"], **src} for r in
                                lg.players[["player_id", "display_name", "pos_group"]].to_dict("records")])
        insert(con, "team_roster_history", [
            {"player_id": r.player_id, "team_id": r.team_id, "valid_from": past[0], "valid_to": None,
             "recorded_at": stamp, "source_name": "synthetic"} for r in lg.players.itertuples()])
        g = pd.concat([lg.games.assign(status="final"), lg.slate.assign(status="scheduled")])
        g["slot"] = g.groupby("game_date").cumcount()
        insert(con, "games", [
            {"game_id": r.game_id, "season": r.season, "season_type": "Regular Season", "game_date": r.game_date,
             "tip_utc": tip(r.game_date, r.slot), "home_team_id": r.home_team_id, "away_team_id": r.away_team_id,
             "status": r.status, "arena": "Synthetic Arena", "neutral": 0, **src} for r in g.itertuples()])
        insert(con, "team_boxscores", [{**r, **src} for r in lg.team_box.to_dict("records")])
        insert(con, "player_boxscores", [
            {**r, "seconds_exact": 1, "played": 1, **src} for r in lg.player_box.to_dict("records")])
    log("Validating and training on games before the paper period (under a minute)...")
    registry.train(con, before=paper[0], log=log)
    log("Replaying the last few slates as paper tickets...")
    today = lg.slate.game_date.iloc[0]
    when = {d: iso(datetime.fromisoformat(d).replace(hour=17, tzinfo=tz())) for d in paper} | {today: stamp}
    for day, as_of in when.items():
        _injuries(con, lg, day, as_of, tonight=day == today)
        _quotes(con, lg, day, as_of, tonight=day == today)
    joblib.Parallel(n_jobs=min(4, joblib.cpu_count()))(joblib.delayed(_run_day)(d, t, d != today) for d, t in when.items())
    for day in paper:
        pipeline.postgame(con, day)
    for name in ("nba_stats", "nba_injuries", "odds_api", "balldontlie", "manual"):
        record_health(con, name, "disabled" if name != "manual" else "ok", details={"demo": True})
    set_meta(con, "seed_version", SEED_VERSION)
    con.close()
    log("Demo data is ready.")


def _run_day(day: str, as_of: str, replay: bool) -> None:
    con = connect()
    try:
        out = pipeline.refresh(con, day, as_of=as_of, kind="replay" if replay else "refresh")
        if not out["published"]:
            raise RuntimeError(f"demo slate {day} failed: {out['tasks']}")
    finally:
        con.close()


def _injuries(con: sqlite3.Connection, lg: synth.League, day: str, as_of: str, tonight: bool = False) -> None:
    reported = iso(datetime.fromisoformat(as_of.replace("Z", "+00:00")) - timedelta(minutes=30))
    g = pd.concat([lg.games, lg.slate])
    teams = {*g[g.game_date == day].home_team_id, *g[g.game_date == day].away_team_id}
    out = []
    if tonight:
        t = lg.truth
        for r in t[t.hurt & t.team_id.isin(teams)].itertuples():
            out.append((r.team_id, r.player_id, "out", "Synthetic injury"))
        # Force the interesting cases onto the slate: a star out, one questionable, one probable, one team silent.
        fit = t[~t.hurt & t.team_id.isin(teams)].sort_values(["team_id", "min0"], ascending=[True, False])
        first = fit.groupby("team_id").nth(0).reset_index(drop=True)
        second = fit.groupby("team_id").nth(1).reset_index(drop=True)
        out += [(int(first.team_id[0]), int(first.player_id[0]), "out", "Synthetic injury: ankle"),
                (int(second.team_id[3]), int(second.player_id[3]), "questionable", "Synthetic injury: knee"),
                (int(first.team_id[6]), int(first.player_id[6]), "probable", "Synthetic illness")]
        silent = int(first.team_id.iloc[-1])
        out = [x for x in out if x[0] != silent] + [(silent, None, "not_submitted", "")]
    else:
        played = set(lg.player_box[lg.player_box.game_date == day].player_id)
        for r in lg.players[lg.players.team_id.isin(teams)].itertuples():
            if r.player_id not in played:
                out.append((r.team_id, r.player_id, "out", "Synthetic injury"))
    listed = {x[0] for x in out}
    out += [(int(t), None, "available", "") for t in teams - listed]  # a submitted report with nobody on it
    with tx(con):
        rid = con.execute("""INSERT INTO injury_reports(source_name,url,sha256,reported_at,ingested_at,row_count)
            VALUES('synthetic',NULL,?,?,?,?)""", (f"demo-{day}", reported, reported, len(out))).lastrowid
        insert(con, "injuries", [
            {"report_id": rid, "game_date": day, "team_id": int(t), "player_id": p and int(p), "player_name_raw": None,
             "designation": d, "reason": why, "reported_at": reported, "needs_review": 0} for t, p, d, why in out])


def _quotes(con: sqlite3.Connection, lg: synth.League, day: str, as_of: str, tonight: bool = False) -> None:
    """A pretend bookmaker: prices off recent averages, adds a margin and some error of its own."""
    rng = np.random.default_rng(zlib.crc32(day.encode()))
    g = pd.concat([lg.games, lg.slate])
    g = g[g.game_date == day]
    box = lg.player_box[lg.player_box.game_date < day].sort_values("game_date")
    box = box.assign(pra=box.pts + box.reb + box.ast)
    last = box.groupby("player_id").tail(20).groupby("player_id").pra.agg(["mean", "std", "count"])
    now = datetime.fromisoformat(as_of.replace("Z", "+00:00"))
    out = []

    def price(p: float, margin: float) -> int | None:
        if p < 0.01:
            return None
        d = 1 / min(p * (1 + margin), 0.985)
        a = decimal_to_american(d)
        a = int(round(a / 5) * 5)
        return None if abs(a) > 3000 else (100 if abs(a) < 100 else a)

    for i, r in enumerate(g.itertuples()):
        # Tonight, one game's prices are old, to show what staleness looks like.
        seen = iso(now - timedelta(minutes=55 if tonight and i == 4 else 4))
        base = {"source": "synthetic", "book_id": "demo_book", "jurisdiction": "DEMO", "game_id": r.game_id,
                "player_id": None, "period": "full_game", "line": None, "line_operator": None, "threshold": None,
                "source_as_of": seen, "ingested_at": as_of, "confirmed": 1, "note": None, "raw_json": None}
        spread = round(float(rng.normal(-2.4, 5)) * 2) / 2 or -1.0
        total = round(float(rng.normal(228, 6)) * 2) / 2
        pw = float(norm.cdf(-spread / 12.5))
        for mt, side, line, a in (("spread", "home", spread, -110), ("spread", "away", -spread, -110),
                                  ("total", "over", total, -110), ("total", "under", total, -110),
                                  ("h2h", "home", None, price(pw, 0.045)), ("h2h", "away", None, price(1 - pw, 0.045))):
            if a:
                out.append(base | {"market_type": mt, "side": side, "line": line, "odds_american": a,
                                   "odds_decimal": american_to_decimal(a)})
        for p in lg.players[lg.players.team_id.isin([r.home_team_id, r.away_team_id])].itertuples():
            if p.player_id not in last.index or last["count"][p.player_id] < 10 or last["mean"][p.player_id] < 14:
                continue
            if rng.random() < 0.06:  # some players simply have no market
                continue
            mu = last["mean"][p.player_id] * float(np.exp(rng.normal(0, 0.045)))
            sd = 0.9 * last["std"][p.player_id] + 0.8
            for k in range(10, 65, 5):
                a = price(float(1 - norm.cdf((k - 0.5 - mu) / sd)), 0.055)
                if a:
                    out.append(base | {"market_type": "player_pra", "side": "over", "player_id": p.player_id, "line": k,
                                       "line_operator": "gte", "threshold": k, "odds_american": a,
                                       "odds_decimal": american_to_decimal(a)})
    with tx(con):
        insert(con, "market_quotes", out)
