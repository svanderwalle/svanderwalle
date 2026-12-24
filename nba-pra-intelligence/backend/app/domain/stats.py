"""Descriptive statistics over completed games the player actually played."""
from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

import numpy as np

Z95 = 1.96


def parse_minutes(value: str | float | int | None) -> int:
    """Minutes in any provider format to whole seconds."""
    if value is None or value == "":
        return 0
    if isinstance(value, (int, float)):
        return 0 if math.isnan(value) else round(value * 60)
    s = value.strip()
    if s.startswith("PT"):
        m, _, sec = s[2:].rstrip("S").partition("M")
        return int(m or 0) * 60 + int(float(sec or 0))
    if ":" in s:
        m, sec = s.split(":")
        return int(float(m)) * 60 + int(float(sec))
    return round(float(s) * 60)


def wilson(hits: int, n: int, z: float = Z95) -> tuple[float, float] | None:
    if n == 0:
        return None
    p = hits / n
    d = 1 + z * z / n
    center = (p + z * z / (2 * n)) / d
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, center - half), min(1.0, center + half)


def shrunk_rate(hits: float, n: float, prior: float, k: float) -> float:
    return (hits + k * prior) / (n + k)


def hit_count(pra: Sequence[int], k: int) -> int:
    return int(sum(1 for x in pra if x >= k))


def hit_summary(pra: Sequence[int], k: int) -> dict[str, Any]:
    n = len(pra)
    h = hit_count(pra, k)
    ci = wilson(h, n)
    return {"hits": h, "n": n, "rate": h / n if n else None,
            "ci_low": ci[0] if ci else None, "ci_high": ci[1] if ci else None}


def window(pra: Sequence[int], minutes: Sequence[float]) -> dict[str, Any]:
    """Summary of one window. Arrays are oldest to newest and exclude games not played."""
    x, m = np.asarray(pra, float), np.asarray(minutes, float)
    n = len(x)
    if n == 0:
        return {"n": 0, "mean": None, "sd": None, "median": None, "p10": None, "p25": None, "p75": None,
                "min": None, "max": None, "minutes_mean": None, "minutes_sd": None, "per_minute": None}
    return {
        "n": n, "mean": x.mean(), "sd": x.std(ddof=1) if n > 1 else None, "median": np.median(x),
        "p10": np.quantile(x, 0.10), "p25": np.quantile(x, 0.25), "p75": np.quantile(x, 0.75),
        "min": x.min(), "max": x.max(), "minutes_mean": m.mean(),
        "minutes_sd": m.std(ddof=1) if n > 1 else None,
        "per_minute": x.sum() / m.sum() if m.sum() > 0 else None,
    }


def miss_profile(pra: Sequence[int], k: int, severe_margin: int = 5) -> dict[str, int]:
    return {"n": len(pra), "misses": sum(x < k for x in pra),
            "severe_misses": sum(x <= k - severe_margin for x in pra)}


def decompose_error(m_actual: float, m_pred: float, pra_actual: float, pra_pred: float) -> dict[str, float] | None:
    """Split the PRA error into minutes and per-minute parts. The two always sum to the total error."""
    if m_actual <= 0 or m_pred <= 0:
        return None
    rate_pred, rate_actual = pra_pred / m_pred, pra_actual / m_actual
    return {"minutes": (m_actual - m_pred) * rate_pred, "production": m_actual * (rate_actual - rate_pred),
            "total": pra_actual - pra_pred}
