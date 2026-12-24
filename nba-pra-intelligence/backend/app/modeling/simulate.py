"""Shared Monte Carlo for one game. Every player on both teams is drawn together.

Per draw: a final margin, overtime, who from the deep bench appears, a full rotation of
minutes that adds up to the team total, then correlated points, rebounds and assists.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

MAX_PRA = 110


@dataclass
class GameInput:
    minutes: np.ndarray      # mean minutes if active, both teams
    rate: np.ndarray         # [player, 3] expected production per minute
    team: np.ndarray         # 0 home, 1 away
    appear: np.ndarray       # chance of appearing for fringe players; 1.0 for the rotation
    exp_margin: float        # home minus away


@dataclass
class NoiseModel:
    margin_sd: float
    ot_margin: float         # |margin| below this goes to overtime
    resid_pool: np.ndarray   # standardised minutes surprises seen in held-out games
    sd_knots: np.ndarray     # minutes level
    sd_values: np.ndarray    # minutes SD at that level
    blowout: np.ndarray      # minutes change per point of margin beyond 12: [bench, middle, starters]
    noise_scale: float
    within: np.ndarray       # 3x3 log-scale covariance, same player
    teammate: np.ndarray     # 3x3 across teammates
    opponent: np.ndarray     # 3x3 across opponents


BLOWOUT_START = 12.0


def blowout_role(minutes: np.ndarray) -> np.ndarray:
    return np.digitize(minutes, [18, 28])


def covariance(team: np.ndarray, nm: NoiseModel) -> np.ndarray:
    """Matrix square root of the whole game's covariance, clipped to be valid."""
    n = len(team)
    same = (team[:, None] == team[None, :]).astype(float)
    np.fill_diagonal(same, 0)
    c = np.kron(np.eye(n), nm.within) + np.kron(same, nm.teammate) + np.kron(
        (team[:, None] != team[None, :]).astype(float), nm.opponent)
    val, vec = np.linalg.eigh((c + c.T) / 2)
    root = vec * np.sqrt(np.clip(val, 0, None))
    fix = np.sqrt(np.diag(c) / np.maximum((root**2).sum(1), 1e-12))  # keep each variance after clipping
    return root * fix[:, None]


def draw_minutes(g: GameInput, nm: NoiseModel, n: int, rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray]:
    k = len(g.minutes)
    margin = rng.normal(g.exp_margin, nm.margin_sd, n)
    ot = np.abs(margin) < nm.ot_margin
    active = rng.random((n, k)) < g.appear
    sd = np.interp(g.minutes, nm.sd_knots, nm.sd_values)
    m = g.minutes + rng.choice(nm.resid_pool, (n, k)) * sd * nm.noise_scale
    # The mean forecast already contains the average blowout, so only the deviation is applied.
    excess = np.maximum(np.abs(margin) - BLOWOUT_START, 0)
    m += (excess - excess.mean())[:, None] * nm.blowout[blowout_role(g.minutes)]
    m = np.where(active, np.maximum(m, 1.0), 0.0)
    cap = np.where(ot, 53.0, 48.0)[:, None]
    for side in (0, 1):
        cols = np.flatnonzero(g.team == side)
        if len(cols) == 0:
            continue
        x, w = m[:, cols], active[:, cols] * sd[cols] ** 2
        target = np.where(ot, 265.0, 240.0)
        # Condition independent minutes on their known sum: uncertain players absorb more of the gap.
        for _ in range(8):
            free = w * (x < cap - 1e-9) * (x > 1.0 + 1e-9) + 1e-9 * active[:, cols]
            gap = target - x.sum(1)
            x = np.clip(x + (gap / np.maximum(free.sum(1), 1e-12))[:, None] * free, np.where(active[:, cols], 1.0, 0.0), cap)
        m[:, cols] = x
    return m.astype(np.float32), active


def simulate(g: GameInput, nm: NoiseModel, n: int, rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray]:
    """Returns (components [draw, player, 3] int16, minutes [draw, player])."""
    k = len(g.minutes)
    m, _ = draw_minutes(g, nm, n, rng)
    root = covariance(g.team, nm).astype(np.float32)
    z = rng.standard_normal((n, 3 * k), dtype=np.float32) @ root.T
    z -= 0.5 * (root**2).sum(1)
    lam = m[:, :, None] * g.rate[None].astype(np.float32) * np.exp(z).reshape(n, k, 3)
    return rng.poisson(lam).astype(np.int16), m


def survival(pra: np.ndarray, played: np.ndarray | None = None) -> np.ndarray:
    """P(PRA >= k) for k = 0..MAX_PRA per player, given that the player appears."""
    n, k = pra.shape
    out = np.zeros((k, MAX_PRA + 1))
    for j in range(k):
        x = pra[:, j] if played is None else pra[played[:, j], j]
        if len(x) == 0:
            out[j] = np.nan
            continue
        c = np.bincount(np.minimum(x, MAX_PRA), minlength=MAX_PRA + 1)
        out[j] = c[::-1].cumsum()[::-1] / len(x)
    return out
