"""Walk-forward evaluation, promotion gates and the final trained bundle."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import joblib
import numpy as np
import pandas as pd
from scipy.stats import norm

from . import calibrate
from .features import Dataset, build
from .model import VARIANTS, PraModel, game_input
from .simulate import MAX_PRA, simulate, survival

LADDER = np.arange(10, 65, 5)
BUCKETS = [(0.50, 0.55), (0.55, 0.60), (0.60, 0.70), (0.70, 0.80), (0.80, 0.90), (0.90, 1.0)]


@dataclass
class Bundle:
    version: str
    model: PraModel
    alternate: PraModel       # the other variant, used only to measure model disagreement
    calibrator: calibrate.Calibrator
    report: dict[str, Any]

    @property
    def gate_passed(self) -> bool:
        return self.report["gate"]["passed"]

    def bucket_supported(self, p: float) -> bool:
        for b in self.report["buckets"]:
            if b["low"] <= p < b["high"] or (b["high"] == 1.0 and p == 1.0):
                return bool(b["supported"])
        return False


def bucket_name(lo: float, hi: float) -> str:
    return f"{lo:.0%}-{hi:.0%}"


def simulate_rows(m: PraModel, p: pd.DataFrame, draws: int, seed: int) -> dict[str, np.ndarray]:
    """Forecast every player-game in p with the same simulator that serves the live slate."""
    n = len(p)
    out = {"surv": np.zeros((n, MAX_PRA + 1), np.float32), "min_mean": np.zeros(n), "min_lo": np.zeros(n),
           "min_hi": np.zeros(n), "pra_mean": np.zeros(n)}
    mhat, rates, em = m.predict_minutes(p), m.predict_rates(p), m.expected_margin(p)
    home = p.home.to_numpy() == 1
    for k, idx in enumerate(p.groupby("game_id", sort=False).indices.values()):
        rng = np.random.default_rng([seed, k])
        h = idx[home[idx]]
        gi = game_input(p.iloc[idx], mhat[idx], rates[idx], float(em[h].mean()) if len(h) else float(-em[idx].mean()))
        y, mins = simulate(gi, m.noise, draws, rng)
        pra, played = y.sum(2), mins > 0
        out["surv"][idx] = survival(pra, played)
        w = np.maximum(played.sum(0), 1)
        out["min_mean"][idx], out["pra_mean"][idx] = mins.sum(0) / w, pra.sum(0) / w
        mm = np.where(played, mins, np.nan)
        lo, hi = np.nanquantile(mm, [0.1, 0.9], axis=0)
        out["min_lo"][idx], out["min_hi"][idx] = lo, hi
    return out


def _history(p: pd.DataFrame) -> dict[str, np.ndarray]:
    """Baseline probabilities on the ladder, from each player's earlier games."""
    n = len(p)
    out = {k: np.full((n, len(LADDER)), np.nan) for k in ("last_40", "last_10_20", "minutes_x_rate")}
    pra = p.pra.to_numpy(float)
    for idx in p.groupby("player_id").indices.values():
        hit = (pra[idx, None] >= LADDER).astype(float)
        c = np.vstack([np.zeros(len(LADDER)), np.cumsum(hit, 0)])
        i = np.arange(len(idx))

        def rate(w: int, c: np.ndarray = c, i: np.ndarray = i) -> np.ndarray:
            lo = np.maximum(i - w, 0)
            return (c[i] - c[lo] + 1) / ((i - lo)[:, None] + 2)

        out["last_40"][idx] = rate(40)
        out["last_10_20"][idx] = (rate(10) + rate(20)) / 2
    mu = (p.min_15 * (p.pts_r15 + p.reb_r15 + p.ast_r15)).to_numpy()
    sd = np.maximum(p.pra_sd.fillna(8).to_numpy(), 3)
    out["minutes_x_rate"] = 1 - norm.cdf((LADDER - 0.5 - mu[:, None]) / sd[:, None])
    return out


def _scores(p: np.ndarray, y: np.ndarray, w: np.ndarray) -> dict[str, float]:
    q = np.clip(p, 1e-4, 1 - 1e-4)
    b = np.clip((p * 10).astype(int), 0, 9)
    ece = sum(abs(np.average(p[b == i], weights=w[b == i]) - np.average(y[b == i], weights=w[b == i]))
              * w[b == i].sum() for i in range(10) if (b == i).any()) / w.sum()
    return {"brier": float(np.average((p - y) ** 2, weights=w)),
            "log_loss": float(-np.average(y * np.log(q) + (1 - y) * np.log(1 - q), weights=w)), "ece": float(ece)}


def _pairs(f: pd.DataFrame, surv: np.ndarray, base: dict[str, np.ndarray]) -> pd.DataFrame:
    """One row per player-game and milestone, weighted so each player-game counts once."""
    n, k = len(f), len(LADDER)
    d = {"row": np.repeat(np.arange(n), k), "K": np.tile(LADDER, n), "raw": surv[:, LADDER].ravel().astype(float),
         "y": (f.pra.to_numpy()[:, None] >= LADDER).astype(float).ravel(),
         "date": np.repeat(f.game_date.to_numpy(), k), "fold": np.repeat(f.fold.to_numpy(), k)}
    d.update({name: v.ravel() for name, v in base.items()})
    x = pd.DataFrame(d)
    x = x[(x.raw > 0.02) & (x.raw < 0.98)]
    return x.assign(w=1 / x.groupby("row").row.transform("size"))


def _buckets(x: pd.DataFrame, gates: dict, seed: int = 0) -> list[dict]:
    out, rng = [], np.random.default_rng(seed)
    for lo, hi in BUCKETS:
        b = x[(x.p >= lo) & (x.p < hi if hi < 1 else x.p <= 1)]
        # Several milestones of one player-game are one observation, so keep a single one at random.
        b = b.sample(frac=1, random_state=seed).drop_duplicates("row")
        n = len(b)
        r = {"low": lo, "high": hi, "bucket": bucket_name(lo, hi), "player_games": n, "mean_p": None,
             "observed": None, "ci_low": None, "ci_high": None, "supported": False}
        if n:
            g = b.groupby("date").agg(s=("y", "sum"), n=("y", "size"))
            pick = rng.integers(0, len(g), (500, len(g)))
            boot = g.s.to_numpy()[pick].sum(1) / g.n.to_numpy()[pick].sum(1)
            r |= {"mean_p": float(b.p.mean()), "observed": float(b.y.mean()),
                  "ci_low": float(np.quantile(boot, 0.025)), "ci_high": float(np.quantile(boot, 0.975))}
            r["supported"] = (n >= gates["min_bucket_player_games"]
                              and abs(r["mean_p"] - r["observed"]) <= gates["max_bucket_gap"])
        out.append(r)
    return out


def _crps(surv: np.ndarray, y: np.ndarray) -> float:
    k = np.arange(1, MAX_PRA + 1)
    return float((((1 - surv[:, 1:]) - (y[:, None] < k)) ** 2).sum(1).mean())


def folds_of(dates: np.ndarray, count: int, days: int) -> list[tuple[str, str]]:
    """Most recent blocks of game dates, oldest first."""
    out = []
    end = len(dates)
    while end > 0 and len(out) < count:
        start = max(0, end - days)
        out.append((dates[start], dates[end - 1]))
        end = start
    return out[::-1]


def _test_block(v: str, p: pd.DataFrame, t: pd.DataFrame, a: str, b: str, f: int, draws: int, seed: int
                ) -> tuple[pd.DataFrame, np.ndarray]:
    """Fit on everything before the block, forecast the block."""
    m = PraModel(v).fit(p[p.game_date < a], t[t.game_date < a], seed)
    te = p[(p.game_date >= a) & (p.game_date <= b)]
    s = simulate_rows(m, te, draws, seed + f)
    d = te.assign(fold=f, orig=te.index, **{k: s[k] for k in ("min_mean", "min_lo", "min_hi", "pra_mean")})
    return d, s["surv"]


def walk_forward(ds: Dataset, cfg: dict, version: str, dataset: str, log=print) -> Bundle:
    p, t = build(ds)
    tr, gates, seed = cfg["training"], cfg["gates"], cfg["simulation"]["seed"]
    draws = cfg["simulation"]["backtest_draws"]
    base_all = _history(p)
    blocks = [(a, b) for a, b in folds_of(np.sort(p.game_date.unique()), tr["folds"], tr["fold_days"])
              if (p.game_date < a).sum() >= tr["min_train_player_games"]]
    if len(blocks) < 3:
        raise ValueError("Not enough history to validate: at least three test blocks after the training minimum are needed.")
    results: dict[str, dict] = {}
    log(f"  {len(blocks)} test blocks x {len(VARIANTS)} model types, {blocks[0][0]} to {blocks[-1][1]}")
    workers = joblib.Parallel(n_jobs=min(joblib.cpu_count(), len(blocks) * len(VARIANTS)))
    done = workers(joblib.delayed(_test_block)(v, p, t, a, b, f, draws, seed)
                   for v in VARIANTS for f, (a, b) in enumerate(blocks))
    for i, v in enumerate(VARIANTS):
        parts, survs = zip(*done[i * len(blocks):(i + 1) * len(blocks)], strict=True)
        d, surv = pd.concat(parts, ignore_index=True), np.vstack(survs)
        # Score the players tickets are built from: each team's top four by forecast, with enough history.
        rank = d.groupby(["game_id", "team_id"]).pra_mean.rank(ascending=False)
        keep = ((rank <= 4) & (d.n_prior >= tr["min_history_games"])).to_numpy()
        d, surv = d[keep].reset_index(drop=True), surv[keep]
        x = _pairs(d, surv, {k: b[d.orig.to_numpy()] for k, b in base_all.items()})
        x["p"] = np.nan
        for f in range(1, len(blocks)):  # calibrate on earlier blocks only
            past, cur = x[x.fold < f], x.fold == f
            c = calibrate.fit(past.raw.to_numpy(), past.y.to_numpy(), past.w.to_numpy(), past.date.to_numpy(), boot=0)
            x.loc[cur, "p"] = c(x.loc[cur, "raw"].to_numpy())
        results[v] = {"d": d, "surv": surv, "x": x}

    last = len(blocks) - 1

    def loss(v: str, sel) -> float:
        x = results[v]["x"]
        x = x[sel(x)]
        return _scores(x.p.to_numpy(), x.y.to_numpy(), x.w.to_numpy())["log_loss"]

    # Choose the variant without looking at the final block.
    chosen = min(VARIANTS, key=lambda v: loss(v, lambda x: (x.fold >= 1) & (x.fold < last)))
    other = next(v for v in VARIANTS if v != chosen)
    r = results[chosen]
    d, surv, x = r["d"], r["surv"], r["x"]
    ev = x[x.fold >= 1]
    fin = x[x.fold == last]

    def table(q: pd.DataFrame) -> dict:
        cols = {"model": "p", "model_uncalibrated": "raw", "last_40_games": "last_40",
                "last_10_and_20": "last_10_20", "minutes_x_rate": "minutes_x_rate"}
        return {k: _scores(q[c].to_numpy(), q.y.to_numpy(), q.w.to_numpy()) for k, c in cols.items()}

    all_scores, final_scores = table(ev), table(fin)
    buckets = _buckets(ev, gates)
    info = d.assign(volatile=d.min_sd > 6, returning=d.days_since > 14)
    seg = {"Home": info.home == 1, "Away": info.home == 0, "Steady minutes": ~info.volatile,
           "Volatile minutes": info.volatile, "Back after 14+ days": info.returning}
    segments = {k: _buckets(ev[ev.row.isin(np.flatnonzero(s.to_numpy()))], gates) for k, s in seg.items()}
    for name, s in {"Milestones up to 20": ev.K <= 20, "Milestones 25 and 30": ev.K.isin([25, 30]),
                    "Milestones 35 and up": ev.K >= 35}.items():
        segments[name] = _buckets(ev[s], gates)
    e = (d.fold >= 1).to_numpy()
    y = d.pra.to_numpy(float)
    lo, hi = (surv > 0.9).sum(1) - 1, (surv > 0.1).sum(1) - 1
    point = {
        "pra_mae": float(np.abs(y - d.pra_mean)[e].mean()), "pra_rmse": float(np.sqrt(((y - d.pra_mean)[e] ** 2).mean())),
        "pra_mae_baseline": float(np.abs(y - d.min_15 * (d.pts_r15 + d.reb_r15 + d.ast_r15))[e].mean()),
        "minutes_mae": float(np.abs(d["min"] - d.min_mean)[e].mean()),
        "minutes_mae_baseline": float(np.abs(d["min"] - d.min_15)[e].mean()),
        "minutes_80_coverage": float(((d["min"] >= d.min_lo) & (d["min"] <= d.min_hi))[e].mean()),
        "pra_80_coverage": float(((y >= lo) & (y <= hi))[e].mean()), "crps": _crps(surv[e], y[e])}
    fails = []
    bases = ("last_40_games", "last_10_and_20", "minutes_x_rate")
    if gates["must_beat_baselines"]:
        for scope, s in (("all test blocks", all_scores), ("the final block", final_scores)):
            for b in bases:
                if s["model"]["brier"] >= s[b]["brier"] or s["model"]["log_loss"] >= s[b]["log_loss"]:
                    fails.append(f"Does not beat the {b.replace('_', ' ')} baseline on {scope}.")
    if all_scores["model"]["ece"] > gates["max_ece"]:
        fails.append(f"Calibration error {all_scores['model']['ece']:.3f} is above {gates['max_ece']}.")
    if not any(b["supported"] for b in buckets if b["low"] >= 0.55):
        fails.append("No probability range at or above 55% has enough well-calibrated evidence.")
    report = {
        "version": version, "dataset": dataset, "variant": chosen,
        "variant_log_loss": {v: loss(v, lambda x: (x.fold >= 1) & (x.fold < last)) for v in VARIANTS},
        "blocks": [{"from": a, "to": b, "role": "calibration only" if i == 0 else "final test" if i == last else "test"}
                   for i, (a, b) in enumerate(blocks)],
        "trained_rows": int(len(p)), "test_player_games": int(e.sum()), "scores": all_scores,
        "final_block_scores": final_scores, "point": point, "buckets": buckets, "segments": segments,
        "gate": {"passed": not fails, "failures": fails}}
    log("  fitting the final model on all games")
    cal = calibrate.fit(x.raw.to_numpy(), x.y.to_numpy(), x.w.to_numpy(), x.date.to_numpy(), seed=seed)
    report["calibration"] = {"a": cal.a, "b": cal.b}
    final = workers(joblib.delayed(PraModel(v).fit)(p, t, seed) for v in (chosen, other))
    return Bundle(version, final[0], final[1], cal, report)
