"""Monotone recalibration of survival probabilities, with an uncertainty band."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

EPS = 1e-4


def logit(p: np.ndarray) -> np.ndarray:
    p = np.clip(p, EPS, 1 - EPS)
    return np.log(p / (1 - p))


def expit(x: np.ndarray) -> np.ndarray:
    return 1 / (1 + np.exp(-x))


@dataclass
class Calibrator:
    """p' = sigmoid(a + b * logit(p)) with b > 0.

    One increasing map for every threshold, so P(PRA >= K+5) can never exceed P(PRA >= K).
    """

    a: float = 0.0
    b: float = 1.0
    draws: np.ndarray | None = None  # bootstrap copies of (a, b), resampled by game date
    n: int = 0

    def __call__(self, p: np.ndarray) -> np.ndarray:
        p = np.asarray(p, float)
        return np.where(p <= 0, 0.0, np.where(p >= 1, 1.0, expit(self.a + self.b * logit(p))))

    def band(self, p: float, q: tuple[float, float] = (0.1, 0.9)) -> tuple[float, float]:
        if self.draws is None:
            v = float(self(p))
            return v, v
        x = expit(self.draws[:, 0] + self.draws[:, 1] * float(logit(np.array(p))))
        return float(np.quantile(x, q[0])), float(np.quantile(x, q[1]))


def _fit_ab(p: np.ndarray, y: np.ndarray, w: np.ndarray, start: tuple[float, float] = (0.0, 1.0)) -> tuple[float, float]:
    """Weighted two-parameter logistic regression by Newton's method."""
    x = np.column_stack([np.ones(len(p)), logit(p)])
    beta = np.array(start)
    for _ in range(50):
        mu = expit(x @ beta)
        step = np.linalg.solve((x * (w * mu * (1 - mu))[:, None]).T @ x + 1e-9 * np.eye(2), x.T @ (w * (y - mu)))
        beta = beta + step
        if np.abs(step).max() < 1e-8:
            break
    else:
        raise ValueError("the calibration fit did not converge")
    a, b = float(beta[0]), float(beta[1])
    if b <= 0.2:
        raise ValueError(f"calibration slope {b:.2f} is not usable; the forecasts carry no signal")
    return a, b


def fit(p: np.ndarray, y: np.ndarray, w: np.ndarray, clusters: np.ndarray, boot: int = 120, seed: int = 0) -> Calibrator:
    ok = (p > 0.01) & (p < 0.99)
    p, y, w, clusters = p[ok], y[ok], w[ok], clusters[ok]
    a, b = _fit_ab(p, y, w)
    rng = np.random.default_rng(seed)
    uniq, inv = np.unique(clusters, return_inverse=True)
    draws = []
    for _ in range(boot):
        times = np.bincount(rng.integers(0, len(uniq), len(uniq)), minlength=len(uniq))
        ww = w * times[inv]
        keep = ww > 0
        try:
            draws.append(_fit_ab(p[keep], y[keep], ww[keep], (a, b)))
        except ValueError:
            continue
    return Calibrator(a, b, np.array(draws) if draws else None, len(np.unique(clusters)))
