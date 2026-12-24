"""Forecast one slate: roster, availability scenarios, simulation, exact quotes, gates."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from ..clock import minutes_since, parse
from ..config import get_settings, load_yaml
from ..db import frame, one, rows
from ..domain import odds, stats
from ..modeling import features, registry
from ..modeling.model import game_input
from ..modeling.simulate import MAX_PRA, simulate, survival
from ..modeling.validate import Bundle
from ..providers.manual import coverage_status
from ..providers.nba_injuries import availability
from .tickets import Leg, calibrated_hits

UNRESOLVED = {"questionable", "doubtful"}
SPREAD_MAX_AGE_MINUTES = 360


@dataclass
class PlayerForecast:
    player_id: int
    game_id: str
    team_id: int
    status: str
    row: dict = field(repr=False)
    minutes: float | None = None
    minutes_range: tuple[float, float] | None = None
    components: list[float] | None = None
    pra: float | None = None
    raw: list[np.ndarray] = field(default_factory=list, repr=False)    # survival per scenario
    draws: list[np.ndarray] = field(default_factory=list, repr=False)  # PRA draws per scenario
    scenario_pra: dict[str, float] = field(default_factory=dict)
    disagreement: float = 0.0
    rank_all: int | None = None
    rank_eligible: int | None = None
    blocks: list[str] = field(default_factory=list)
    confidence: str = "low"
    confidence_notes: list[str] = field(default_factory=list)
    projected_if_active: bool = False


def reference_book() -> str:
    return "demo_book" if get_settings().is_demo else load_yaml("profiles")["markets"]["sportsbook"]


def load_slate(con: sqlite3.Connection, day: str, as_of: str) -> dict:
    games = frame(con, "SELECT * FROM games WHERE game_date=? AND status<>'postponed' ORDER BY tip_utc, game_id", (day,))
    teams = sorted({*games.home_team_id, *games.away_team_id}) if len(games) else []
    marks = ",".join("?" * len(teams))
    # Roster as recorded for that date, so a replay uses the team the player was on then.
    roster = frame(con, f"""SELECT r.player_id, r.team_id, p.display_name, p.pos_group FROM team_roster_history r
        JOIN players p USING(player_id) WHERE r.team_id IN ({marks}) AND r.valid_from<=?
        AND (r.valid_to IS NULL OR r.valid_to>?)""", [*teams, max(day, as_of[:10]), day]) if teams else pd.DataFrame()
    avail = availability(con, day, [int(t) for t in teams], as_of)
    return {"day": day, "as_of": as_of, "games": games, "roster": roster, "availability": avail}


def player_status(sl: dict, pid: int, team: int) -> tuple[str, dict | None]:
    listed = sl["availability"]["players"].get(pid)
    if listed:
        return listed["designation"], listed
    t = sl["availability"]["teams"][team]
    return ("active" if t["submitted"] and not t["unread_rows"] else "unknown"), None


def missing_box_scores(con: sqlite3.Connection, team: int, day: str) -> bool:
    """True when the team's previous scheduled game has no stored result."""
    r = one(con, """SELECT g.game_id, b.game_id AS box FROM games g LEFT JOIN team_boxscores b
        ON b.game_id=g.game_id AND b.team_id=? WHERE (g.home_team_id=? OR g.away_team_id=?) AND g.game_date<?
        AND g.status<>'postponed' ORDER BY g.game_date DESC, g.game_id DESC LIMIT 1""", (team, team, team, day))
    return r is None or r["box"] is None


def market_spread(con: sqlite3.Connection, gid: str, as_of: str) -> float | None:
    r = one(con, """SELECT line, source_as_of FROM market_quotes WHERE game_id=? AND market_type='spread' AND side='home'
        AND source_as_of<=? ORDER BY source_as_of DESC LIMIT 1""", (gid, as_of))
    return r["line"] if r and minutes_since(r["source_as_of"], parse(as_of)) <= SPREAD_MAX_AGE_MINUTES else None


def _features(ds: features.Dataset, sl: dict, absent: set[int]) -> pd.DataFrame:
    up = sl["roster"][["player_id", "team_id"]].copy()
    g = sl["games"]
    side = pd.concat([g[["game_id", "home_team_id"]].set_axis(["game_id", "team_id"], axis=1),
                      g[["game_id", "away_team_id"]].set_axis(["game_id", "team_id"], axis=1)])
    up = up.merge(side, on="team_id")
    up["present"] = (~up.player_id.isin(absent)).astype(float)
    p, _ = features.build(ds, g[["game_id", "season", "game_date", "home_team_id", "away_team_id"]], up)
    return p[p.pts.isna()].reset_index(drop=True)


def forecast(con: sqlite3.Connection, sl: dict, bundle: Bundle) -> dict[int, PlayerForecast]:
    if bundle.model.trained_through >= sl["day"]:
        raise ValueError(f"The model was trained through {bundle.model.trained_through}, which would leak into {sl['day']}.")
    cfg = load_yaml("models")
    n, seed = cfg["simulation"]["draws"], cfg["simulation"]["seed"]
    ds = registry.dataset(con, before=sl["day"])
    status = {int(r.player_id): player_status(sl, int(r.player_id), int(r.team_id)) for r in sl["roster"].itertuples()}
    by = {s: {p for p, (x, _) in status.items() if x == s} for s in ("out", "doubtful", "questionable")}

    # Named scenarios. The first is the headline; the others test what unresolved players would change.
    scenarios = {"listed": by["out"] | by["doubtful"]}
    if by["questionable"]:
        scenarios["questionable_sit"] = scenarios["listed"] | by["questionable"]
    if by["doubtful"]:
        scenarios["doubtful_play"] = by["out"]
    feats = {k: _features(ds, sl, a) for k, a in scenarios.items()}
    full = _features(ds, sl, set())
    m, alt = bundle.model, bundle.alternate

    spreads = {g: market_spread(con, g, sl["as_of"]) if cfg["use_market_spread"] else None for g in sl["games"].game_id}
    home_team = dict(zip(sl["games"].game_id, sl["games"].home_team_id, strict=True))
    env: dict[str, dict] = {}

    def margins(f: pd.DataFrame) -> np.ndarray:
        em = m.expected_margin(f)
        s = f.game_id.map(spreads).to_numpy(dtype=float)
        sign = np.where(f.home == 1, 1.0, -1.0)
        return np.where(np.isnan(s), em, -s * sign)

    out: dict[int, PlayerForecast] = {}
    em_full = margins(full)
    mf, rf = m.predict_minutes(full, em_full), m.predict_rates(full)
    for i, r in enumerate(full.to_dict("records")):
        pid = int(r["player_id"])
        f = PlayerForecast(pid, r["game_id"], int(r["team_id"]), status[pid][0], r)
        f.minutes, f.pra, f.projected_if_active = float(mf[i]), float(mf[i] * rf[i].sum()), True
        f.components = [float(x) for x in mf[i] * rf[i]]
        listed = f.status not in ("active", "unknown")
        if r["n_prior"] < cfg["training"]["min_history_games"]:
            f.blocks.append("INSUFFICIENT_HISTORY")
        if r["share10"] == 0 and not listed and not (r["days_since"] <= 14):
            f.blocks.append("NOT_IN_ROTATION")
        out[pid] = f

    for name, f in feats.items():
        em = margins(f)
        mh, rt = m.predict_minutes(f, em), m.predict_rates(f)
        ma = (alt.predict_minutes(f, em)[:, None] * alt.predict_rates(f)).sum(1)
        for gi, (gid, idx) in enumerate(f.groupby("game_id", sort=True).indices.items()):
            affected = {p for p in (by["questionable"] if name == "questionable_sit" else by["doubtful"])
                        if out[p].game_id == gid}
            if name != "listed" and not affected:
                continue
            keep = np.array([j for j in idx if f.present[j] == 1 and f.n_prior[j] > 0
                             and "NOT_IN_ROTATION" not in out[int(f.player_id[j])].blocks], int)
            if len(keep) < 10:
                continue
            g = f.iloc[keep]
            hm = float(em[keep][g.home.to_numpy() == 1].mean())
            # The same random stream in every scenario, so differences come from the scenario.
            y, mins = simulate(game_input(g, mh[keep], rt[keep], hm), m.noise, n, np.random.default_rng([seed, gi]))
            pra, played = y.sum(2), mins > 0
            surv = survival(pra, played)
            if name == "listed":
                margin = np.random.default_rng([seed, gi, 1]).normal(hm, m.noise.margin_sd, 20000)
                env[gid] = {"expected_home_margin": hm, "margin_source": "market" if spreads[gid] is not None else "team form",
                            "p_blowout": float((np.abs(margin) >= 15).mean()),
                            "pace": float(np.sqrt(g.pace_prior.iloc[0] * g.opp_pace.iloc[0])),
                            "home_team_id": int(home_team[gid])}
            for j, k in enumerate(keep):
                pf = out[int(f.player_id[k])]
                w = max(int(played[:, j].sum()), 1)
                mean = float(pra[:, j].sum() / w)
                pf.scenario_pra[name] = mean
                pf.raw.append(surv[j])
                pf.draws.append(np.minimum(pra[:, j], MAX_PRA).astype(np.uint8))
                if len(pf.raw) == 1:
                    pf.row = g.iloc[j].to_dict()
                    pf.projected_if_active = False
                    pf.minutes = float(mins[:, j].sum() / w)
                    lo, hi = np.quantile(mins[played[:, j], j], [0.1, 0.9])
                    pf.minutes_range = (float(lo), float(hi))
                    pf.components = [float(x) for x in y[:, j].sum(0) / w]
                    pf.pra, pf.disagreement = mean, abs(float(ma[k]) - mh[k] * rt[k].sum()) / max(mean, 1)
        del f
    _rank(out)
    _confidence(con, sl, out, cfg)
    sl["environment"], sl["status"], sl["scenarios"] = env, status, {k: sorted(v) for k, v in scenarios.items()}
    return out


def _rank(out: dict[int, PlayerForecast]) -> None:
    """Two rankings per team: everyone, and everyone who could still play."""
    for team in {f.team_id for f in out.values()}:
        mine = sorted((f for f in out.values() if f.team_id == team and not {"NOT_IN_ROTATION", "INSUFFICIENT_HISTORY"}
                       & set(f.blocks)), key=lambda f: -(f.pra or 0))
        for i, f in enumerate(mine, 1):
            f.rank_all = i
        for i, f in enumerate((x for x in mine if x.status != "out"), 1):
            f.rank_eligible = i


def _confidence(con: sqlite3.Connection, sl: dict, out: dict[int, PlayerForecast], cfg: dict) -> None:
    c, fresh = cfg["confidence"], load_yaml("freshness")
    at = parse(sl["as_of"])
    stale_team = {t: missing_box_scores(con, t, sl["day"]) for t in {f.team_id for f in out.values()}}
    for f in out.values():
        r, notes, level = f.row, [], 3

        def cap(n: int, why: str, notes: list[str] = notes) -> int:
            notes.append(why)
            return n

        if f.status == "out":
            f.blocks.append("OUT")
        elif f.status in UNRESOLVED:
            f.blocks.append("AVAILABILITY_UNRESOLVED")
        elif f.status == "unknown":
            f.blocks.append("AVAILABILITY_UNKNOWN")
        rep = sl["availability"]["teams"][f.team_id]["reported_at"]
        if rep and minutes_since(rep, at) > fresh["injury_report_max_age_minutes"]:
            f.blocks.append("INJURY_REPORT_STALE")
        if stale_team[f.team_id]:
            f.blocks.append("STATS_STALE")
        if f.status == "probable":
            level = min(level, cap(2, "Listed as probable"))
        if r["n_prior"] < c["min_games_medium"]:
            level = min(level, cap(1, f"Only {int(r['n_prior'])} earlier games"))
        elif r["n_prior"] < c["min_games_high"]:
            level = min(level, cap(2, f"{int(r['n_prior'])} earlier games"))
        sd = r["min_sd"]
        if sd > c["max_minutes_sd_medium"]:
            level = min(level, cap(1, f"Minutes swing by about {sd:.0f} a game"))
        elif sd > c["max_minutes_sd_high"]:
            level = min(level, cap(2, f"Minutes swing by about {sd:.0f} a game"))
        gap = r["days_since"]
        if gap and gap > c["max_absence_days_medium"]:
            level = min(level, cap(1, f"First game in {int(gap)} days"))
        elif gap and gap > 10:
            level = min(level, cap(2, f"First game in {int(gap)} days"))
        if not r["same_team"]:
            level = min(level, cap(1, "First game with this team"))
        if f.disagreement > 0.12:
            level = min(level, cap(2, f"The two models differ by {f.disagreement:.0%}"))
        if len(f.scenario_pra) > 1:
            v = list(f.scenario_pra.values())
            if max(v) - min(v) > 1.5:
                level = min(level, cap(2, "Depends on an uncertain teammate"))
        f.confidence = {3: "high", 2: "medium", 1: "low"}[level]
        f.confidence_notes = notes or ["Steady minutes and a full history"]


def current_quotes(con: sqlite3.Connection, day: str, as_of: str) -> dict[tuple[int, int], dict]:
    """Newest price per player and winning total from the reference book, as known at as_of."""
    q = rows(con, """SELECT q.* FROM market_quotes q JOIN games g USING(game_id) WHERE g.game_date=? AND
        q.market_type='player_pra' AND q.side='over' AND q.book_id=? AND q.source_as_of<=? AND q.period='full_game'
        AND (g.tip_utc IS NULL OR q.source_as_of < g.tip_utc)
        ORDER BY q.source_as_of, q.confirmed, q.quote_id""", (day, reference_book(), as_of))
    return {(r["player_id"], r["threshold"]): r for r in q}


def quote_blocks(q: dict | None, at: str, feed_verified: bool) -> list[str]:
    if q is None:
        return ["NO_QUOTE"]
    out = []
    if minutes_since(q["source_as_of"], parse(at)) > load_yaml("freshness")["quote_max_age_minutes"]:
        out.append("QUOTE_STALE")
    if not odds.is_eligible_milestone(q["line"], q["line_operator"], load_yaml("profiles")["markets"]["milestone_increment"]):
        out.append("NOT_A_MILESTONE")
    if q["source"] == "manual" and not q["confirmed"]:
        out.append("QUOTE_UNCONFIRMED")
    if q["source"] == "odds_api" and not feed_verified:
        out.append("BOOK_UNVERIFIED")
    return out


def probability_band(f: PlayerForecast, raw: np.ndarray, k: int, bundle: Bundle) -> tuple[float, float]:
    """Approximate 80% range for the probability itself.

    Moves the whole forecast by what a finite sample and model disagreement could hide, then
    adds calibration uncertainty. Simulation noise is negligible next to these.
    """
    se = (f.row["pra_sd"] or 8) / np.sqrt(max(f.row["n_eff"], 1)) / max(f.pra, 1)
    d = min(1.28 * float(np.hypot(se, f.disagreement / 2)), 0.35)
    grid = np.arange(MAX_PRA + 1)
    lo = float(np.interp(k / (1 - d), grid, raw))
    hi = float(np.interp(k / (1 + d), grid, raw))
    return bundle.calibrator.band(lo)[0], bundle.calibrator.band(hi)[1]


LADDER = range(5, 80, 5)


def ladder(f: PlayerForecast, bundle: Bundle) -> list[dict]:
    """Calibrated probability, range and evidence support for every 5-point milestone."""
    out = []
    for k in LADDER:
        if not f.raw:
            break
        ps = [float(bundle.calibrator(r[k])) for r in f.raw]
        w = int(np.argmin(ps))  # the least favourable availability scenario decides
        lo, hi = probability_band(f, f.raw[w], k, bundle)
        out.append({"k": k, "p": ps[w], "ps": ps, "raw": float(f.raw[w][k]), "low": min(lo, ps[w]),
                    "high": max(hi, *ps), "supported": bundle.bucket_supported(ps[w])})
    return out


def price_legs(con: sqlite3.Connection, day: str, at: str, players: list[dict], gate_passed: bool,
               draws: dict[int, list[np.ndarray]] | None = None, seed: int = 42) -> list[Leg]:
    """Join stored ladders to the prices known at `at`. Runs again whenever quotes or the clock move on."""
    top = load_yaml("profiles")["coverage"]["top_players_per_team"]
    floor_ev = load_yaml("profiles")["common"]["modeled_ev_floor"]
    widths = load_yaml("models")["confidence"]
    quotes = current_quotes(con, day, at)
    verified = coverage_status(con)["verified"]
    tips = {r["game_id"]: (r["tip_utc"], r["status"]) for r in
            rows(con, "SELECT game_id, tip_utc, status FROM games WHERE game_date=?", (day,))}
    legs: list[Leg] = []
    for f in players:
        d = (draws or {}).get(f["player_id"])
        tie = np.random.default_rng([seed, f["player_id"]]).random(len(d[0])) if d else None
        tip, state = tips[f["game_id"]]
        for x in f["ladder"]:
            q = quotes.get((f["player_id"], x["k"]))
            if q is None and x["p"] <= 0.02:
                continue
            why = list(f["blocks"])
            if f["rank_eligible"] is None or f["rank_eligible"] > top:
                why.append("NOT_TOP_FOUR")
            if tip <= at if tip else state in ("live", "final"):
                why.append("GAME_STARTED")
            if not gate_passed:
                why.append("MODEL_NOT_VALIDATED")
            elif not x["supported"]:
                why.append("RANGE_UNSUPPORTED")
            why += quote_blocks(q, at, verified)
            if q and odds.ev_conditional(x["p"], q["odds_decimal"]) < floor_ev:
                why.append("NEGATIVE_EV")
            conf, width = f["confidence"], x["high"] - x["low"]
            if width > widths["max_interval_width_medium"]:
                conf = "low"
            elif width > widths["max_interval_width_high"] and conf == "high":
                conf = "medium"
            legs.append(Leg(f["player_id"], f["game_id"], x["k"], x["p"], x["low"], x["high"],
                            q and q["odds_decimal"], q and q["odds_american"], q and q["quote_id"], conf, why,
                            max(x["ps"]),
                            [calibrated_hits(a, tie, p) for a, p in zip(d, x["ps"], strict=True)]
                            if d and not set(why) - {"NEGATIVE_EV"} else []))
    return legs


def history(con: sqlite3.Connection, pid: int, day: str) -> pd.DataFrame:
    h = frame(con, """SELECT b.*, t.abbr opp FROM player_boxscores b JOIN teams t ON t.team_id=b.opp_team_id
        WHERE player_id=? AND game_date<? AND played=1 ORDER BY game_date, game_id""", (pid, day))
    h["pra"], h["minutes"] = h.pts + h.reb + h.ast, h.seconds / 60
    return h


def windows(h: pd.DataFrame, season: str, opp: int) -> dict:
    cur = h[h.season == season]
    parts = {"season": cur, "l5": h.tail(5), "l10": h.tail(10), "l20": h.tail(20), "l40": h.tail(40),
             "h2h": h[h.opp_team_id == opp].tail(5)}
    return {k: stats.window(v.pra.to_numpy(), v.minutes.to_numpy()) for k, v in parts.items()}
