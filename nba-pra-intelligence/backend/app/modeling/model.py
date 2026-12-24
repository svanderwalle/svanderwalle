"""Minutes and production models plus the noise structure the simulator needs."""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.linear_model import LinearRegression, PoissonRegressor, RidgeCV
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from .features import COMPONENTS, minutes_matrix, rate_matrix
from .simulate import BLOWOUT_START, GameInput, NoiseModel, blowout_role, draw_minutes

VARIANTS = ("linear", "boosted")
FRINGE_MINUTES = 14.0
HOLDOUT_SHARE = 0.2


def _psd(c: np.ndarray) -> np.ndarray:
    val, vec = np.linalg.eigh((c + c.T) / 2)
    return (vec * np.clip(val, 0, None)) @ vec.T


@dataclass
class PraModel:
    variant: str
    margin_model: LinearRegression = field(init=False)
    minutes_model: object = field(init=False)
    rate_models: dict = field(init=False)
    bias: np.ndarray = field(init=False)
    noise: NoiseModel = field(init=False)
    trained_through: str = field(init=False)
    n_rows: int = field(init=False)

    # Point forecasts ---------------------------------------------------
    def _fit_points(self, p: pd.DataFrame, t: pd.DataFrame) -> None:
        h = t[(t.home == 1) & t.margin.notna()]
        self.margin_model = LinearRegression().fit(h[["net_diff", "rest_diff"]].to_numpy(), h.margin)
        x = minutes_matrix(p, self.expected_margin(p))
        if self.variant == "linear":
            self.minutes_model = make_pipeline(StandardScaler(), RidgeCV(np.logspace(-1, 4, 11))).fit(x, p["min"])
        else:
            self.minutes_model = HistGradientBoostingRegressor(
                learning_rate=0.05, max_iter=250, max_leaf_nodes=15, min_samples_leaf=80, l2_regularization=5,
                random_state=0).fit(x, p["min"])
        self.rate_models = {}
        for c in COMPONENTS:
            x, y, w = rate_matrix(p, c), p[c] / p["min"], p["min"]
            if self.variant == "linear":
                m = make_pipeline(StandardScaler(), PoissonRegressor(alpha=1e-4, max_iter=500))
                m.fit(x, y, poissonregressor__sample_weight=w)
            else:
                m = HistGradientBoostingRegressor(
                    loss="poisson", learning_rate=0.04, max_iter=200, max_leaf_nodes=8, min_samples_leaf=300,
                    l2_regularization=20, random_state=0).fit(x, y, sample_weight=w)
            self.rate_models[c] = m

    def expected_margin(self, p: pd.DataFrame) -> np.ndarray:
        """Own team's expected margin, from team form only."""
        sign = np.where(p.home == 1, 1.0, -1.0)
        x = np.column_stack([p.net_diff.fillna(0) * sign, p.rest_diff.fillna(0) * sign])
        return self.margin_model.predict(x) * sign

    def predict_minutes(self, p: pd.DataFrame, exp_margin: np.ndarray | None = None) -> np.ndarray:
        em = self.expected_margin(p) if exp_margin is None else exp_margin
        return np.clip(self.minutes_model.predict(minutes_matrix(p, em)), 1.0, 43.0)

    def predict_rates(self, p: pd.DataFrame) -> np.ndarray:
        return np.column_stack([self.rate_models[c].predict(rate_matrix(p, c)) for c in COMPONENTS]) * getattr(
            self, "bias", np.ones(3))

    # Noise, learned on games the point models did not see --------------
    def fit(self, p: pd.DataFrame, t: pd.DataFrame, seed: int = 0) -> PraModel:
        p = p[p.pts.notna()]
        dates = np.sort(p.game_date.unique())
        cut = dates[int(len(dates) * (1 - HOLDOUT_SHARE))]
        early, late = p[p.game_date < cut], p[p.game_date >= cut]
        self._fit_points(early, t[t.game_date < cut])
        self._fit_noise(late, t[(t.game_date >= cut) & t.margin.notna()], t[t.margin.notna()], seed)
        noise_bias = self.bias
        self.bias = np.ones(3)
        self._fit_points(p, t)
        self.bias = noise_bias
        self.trained_through, self.n_rows = str(dates[-1]), len(p)
        return self

    def _fit_noise(self, h: pd.DataFrame, th: pd.DataFrame, t_all: pd.DataFrame, seed: int) -> None:
        self.bias = np.ones(3)
        em = self.expected_margin(h)
        mhat = self.predict_minutes(h, em)
        home = th[th.home == 1]
        pred = self.margin_model.predict(home[["net_diff", "rest_diff"]].to_numpy())
        margin_sd = float(np.std(home.margin - pred))
        ot_rate = float((t_all[t_all.home == 1].ot > 0).mean())
        # Pick the closeness cut-off that reproduces how often overtime really happens.
        r = np.random.default_rng(seed)
        sims = np.abs(r.normal(np.tile(pred, 50), margin_sd))
        ot_margin = float(np.quantile(sims, ot_rate)) if ot_rate > 0 else 0.0

        reg = (h.ot == 0).to_numpy()
        res = (h["min"].to_numpy() - mhat)[reg]
        mh, role = mhat[reg], blowout_role(mhat[reg])
        excess = np.maximum(h.margin.abs().to_numpy()[reg] - BLOWOUT_START, 0)
        slopes = np.zeros(3)
        for k in range(3):
            q = role == k
            if q.sum() > 200:
                e = excess[q] - excess[q].mean()
                slopes[k] = float((e * res[q]).sum() / max((e**2).sum(), 1))
                res[q] -= slopes[k] * e
        edges = np.unique(np.quantile(mh, np.linspace(0, 1, 9)))
        b = np.clip(np.digitize(mh, edges[1:-1]), 0, len(edges) - 2)
        knots = np.array([mh[b == i].mean() for i in range(len(edges) - 1)])
        sds = np.array([max(res[b == i].std(), 1.0) for i in range(len(edges) - 1)])
        pool = res / np.interp(mh, knots, sds)
        pool = np.clip((pool - pool.mean()) / pool.std(), -6, 6)

        rate = self.predict_rates(h)
        mu = rate * h["min"].to_numpy()[:, None]
        y = h[COMPONENTS].to_numpy(float)
        self.bias = y.sum(0) / mu.sum(0)
        mu = mu * self.bias
        e = y - mu
        w = (e.T @ e - np.diag(mu.sum(0))) / (mu.T @ mu)
        key = h.groupby(["game_id", "team_id"]).ngroup().to_numpy()
        n = key.max() + 1

        def totals(x: np.ndarray) -> np.ndarray:
            return np.column_stack([np.bincount(key, x[:, j], n) for j in range(3)])

        et, mt = totals(e), totals(mu)
        mate = (et.T @ et - e.T @ e) / (mt.T @ mt - mu.T @ mu)
        first = h.groupby(["game_id", "team_id"], as_index=False)[["home"]].first()
        a, z = np.flatnonzero(first.home == 1), np.flatnonzero(first.home == 0)
        both = np.intersect1d(first.game_id.to_numpy()[a], first.game_id.to_numpy()[z])
        ia = {g: i for g, i in zip(first.game_id.to_numpy()[a], a, strict=True)}
        iz = {g: i for g, i in zip(first.game_id.to_numpy()[z], z, strict=True)}
        A, Z = [ia[g] for g in both], [iz[g] for g in both]
        cross = et[A].T @ et[Z]
        opp = (cross + cross.T) / (mt[A].T @ mt[Z] + mt[Z].T @ mt[A])
        within = _psd(np.log1p(np.clip(w, -0.5, None)) + np.diag([1e-3] * 3))
        self.noise = NoiseModel(margin_sd, ot_margin, pool.astype(np.float32), knots, sds, slopes, 1.0, within,
                                np.log1p(np.clip((mate + mate.T) / 2, -0.05, 0.05)), np.log1p(np.clip(opp, -0.05, 0.05)))
        self.noise.noise_scale = self._tune_minutes_noise(h, mhat, em, seed)

    def _tune_minutes_noise(self, h: pd.DataFrame, mhat: np.ndarray, em: np.ndarray, seed: int) -> float:
        """Making minutes add up shrinks their spread. Rescale until 80% ranges cover 80% of held-out games."""
        games = h.assign(mhat=mhat, em=em).groupby("game_id", sort=False)
        keep = [g for _, g in games][-250:]
        best, best_gap = 1.0, 9.0
        for scale in (0.9, 1.0, 1.1, 1.2, 1.3, 1.45, 1.6):
            self.noise.noise_scale = scale
            r = np.random.default_rng(seed)
            inside = total = 0
            for g in keep:
                gi = game_input(g, g.mhat.to_numpy(), np.ones((len(g), 3)), float(g.em[g.home == 1].mean()))
                m, _ = draw_minutes(gi, self.noise, 200, r)
                q = g.mhat.to_numpy() >= 18
                if q.any():
                    lo, hi = np.quantile(m[:, q], [0.1, 0.9], axis=0)
                    act = g["min"].to_numpy()[q]
                    inside += ((act >= lo) & (act <= hi)).sum()
                    total += q.sum()
            gap = abs(inside / max(total, 1) - 0.8)
            if gap < best_gap:
                best, best_gap = scale, gap
        return best


def game_input(g: pd.DataFrame, mhat: np.ndarray, rates: np.ndarray, home_margin: float) -> GameInput:
    """Fringe players appear as often as they recently have; rotation players always do."""
    appear = np.where(mhat < FRINGE_MINUTES, np.clip(g.share10.to_numpy(), 0.05, 1.0), 1.0)
    return GameInput(mhat, rates, np.where(g.home.to_numpy() == 1, 0, 1), appear,
                     0.0 if np.isnan(home_margin) else home_margin)
