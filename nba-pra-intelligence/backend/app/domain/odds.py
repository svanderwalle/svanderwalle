"""Odds arithmetic and milestone semantics. Pure functions, no I/O."""
from __future__ import annotations

import math
from collections.abc import Sequence


def american_to_decimal(a: float) -> float:
    if not math.isfinite(a) or abs(a) < 100:
        raise ValueError(f"not a valid American price: {a}")
    return 1 + a / 100 if a > 0 else 1 + 100 / abs(a)


def implied(a: float) -> float:
    """Raw break-even probability. Includes the bookmaker's margin."""
    return 1 / american_to_decimal(a)


def fair_american(p: float) -> float | None:
    if not 0 < p < 1:
        return None
    return -100 * p / (1 - p) if p >= 0.5 else 100 * (1 - p) / p


def decimal_to_american(d: float) -> float:
    if d <= 1:
        raise ValueError("decimal odds must exceed 1")
    return (d - 1) * 100 if d >= 2 else -100 / (d - 1)


def devig(q: Sequence[float]) -> list[float]:
    """Proportional method. Needs every outcome of one market, never a lone milestone."""
    if len(q) < 2:
        raise ValueError("cannot remove margin from a one-sided market")
    return [x / sum(q) for x in q]


def ev_conditional(p_hit: float, decimal: float) -> float:
    """Expected return per unit if the player plays. Two outcomes, no push."""
    return p_hit * decimal - 1


def ev_unconditional(p_play: float, p_hit: float, decimal: float) -> float:
    """Only meaningful when the book's rules are verified to void non-participation."""
    return p_play * (p_hit * (decimal - 1) - (1 - p_hit))


def implied_team_points(total: float, home_spread: float) -> tuple[float, float]:
    return (total - home_spread) / 2, (total + home_spread) / 2


def milestone_threshold(line: float, operator: str) -> tuple[int, bool]:
    """Return (smallest PRA that wins, whether a push is possible).

    20+ is ('gte', 20) and over 19.5 is ('gt', 19.5): both win at 20.
    Over 20.0 is ('gt', 20): it wins at 21 and pushes at 20.
    """
    whole = float(line).is_integer()
    if operator == "gte":
        if not whole:
            raise ValueError("a milestone must be a whole number")
        return int(line), False
    if operator == "gt":
        return math.floor(line) + 1, whole
    raise ValueError(f"unknown operator {operator}")


def is_eligible_milestone(line: float, operator: str, increment: int = 5) -> bool:
    k, push = milestone_threshold(line, operator)
    return not push and k > 0 and k % increment == 0
