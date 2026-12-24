"""Ticket construction: hard gates first, then a correlation-aware search over shared draws.

Games are simulated independently of each other, so the chance that every leg hits is the
product, across games, of the simulated chance that all of that game's legs hit together.
That is exact under the simulation and far steadier than counting rare full-ticket hits.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from ..domain import odds


@dataclass
class Leg:
    player_id: int
    game_id: str
    threshold: int
    p: float
    p_low: float
    p_high: float
    decimal: float | None
    american: int | None
    quote_id: int | None
    confidence: str
    reasons: list[str]
    p_best: float = 0.0   # under the most favourable availability scenario
    hits: list[np.ndarray] = field(repr=False, default_factory=list)  # one array of draws per scenario

    @property
    def ev(self) -> float | None:
        return None if self.decimal is None else odds.ev_conditional(self.p, self.decimal)


def calibrated_hits(pra: np.ndarray, tiebreak: np.ndarray, p: float) -> np.ndarray:
    """Which draws count as hits once the probability is recalibrated to p.

    Keeps each draw's rank, so dependence between players survives and the marginal is exactly p.
    """
    n = len(pra)
    k = int(round(p * n))
    out = np.zeros(n, bool)
    if k:
        out[np.argpartition(-(pra + tiebreak), k - 1)[:k]] = True
    return out


def profile_reasons(leg: Leg, floor: float, allowed_confidence: list[str]) -> list[str]:
    """Full-precision comparison. 0.70 passes a 0.70 floor and 0.699999 does not."""
    r = list(leg.reasons)
    if leg.p < floor:
        r.append("TEAMMATE_UNCERTAIN" if leg.p_best >= floor else "BELOW_FLOOR")
    if leg.confidence not in allowed_confidence:
        r.append("LOW_CONFIDENCE")
    return r


def _game_joint(legs: list[Leg], half: int | None = None) -> float:
    """All of one game's legs together, under the least favourable availability scenario."""
    worst = 1.0
    for s in range(max(len(x.hits) for x in legs)):
        both = np.logical_and.reduce([x.hits[min(s, len(x.hits) - 1)] for x in legs])
        n = len(both) // 2
        part = both if half is None else both[:n] if half == 0 else both[n:]
        worst = min(worst, float(part.mean()))
    return worst


def joint(legs: list[Leg], half: int | None = None) -> float:
    by_game: dict[str, list[Leg]] = {}
    for x in legs:
        by_game.setdefault(x.game_id, []).append(x)
    return math.prod(_game_joint(v, half) for v in by_game.values()) if legs else 0.0


def build(qualified: list[Leg], target: int, *, max_per_game: int, payout_weight: float, preferred: float,
          coverage_bonus: float, beam: int = 6) -> list[Leg]:
    """Beam search. Selection uses the first half of the draws; reporting uses the second."""

    def value(x: Leg) -> float:
        v = payout_weight * math.log(x.decimal) + 0.25 * math.log(max(x.p_low, 1e-3) / x.p)
        return v - (0.10 if x.p < preferred else 0.0)

    base = {id(x): value(x) for x in qualified}
    # A state is (score, legs, {game: running AND per scenario}, {game: joint}).
    states: list[tuple[float, tuple[Leg, ...], dict, dict]] = [(0.0, (), {}, {})]
    for _ in range(target):
        grown, seen = [], set()
        for score, legs, runs, jp in states:
            used, per_game = {x.player_id for x in legs}, {}
            for x in legs:
                per_game[x.game_id] = per_game.get(x.game_id, 0) + 1
            for x in qualified:
                if x.player_id in used or per_game.get(x.game_id, 0) >= max_per_game:
                    continue
                key = frozenset((y.player_id, y.threshold) for y in (*legs, x))
                if key in seen:
                    continue
                seen.add(key)
                n = len(x.hits[0]) // 2
                cur = runs.get(x.game_id)
                count = max(len(x.hits), len(cur) if cur else 1)
                new = [(x.hits[min(s, len(x.hits) - 1)][:n] if cur is None
                        else cur[min(s, len(cur) - 1)] & x.hits[min(s, len(x.hits) - 1)][:n]) for s in range(count)]
                p = max(min(float(h.mean()) for h in new), 1e-9)
                gain = math.log(p) - math.log(jp.get(x.game_id, 1.0)) + base[id(x)]
                if cur is None:
                    gain += coverage_bonus
                grown.append((score + gain, (*legs, x), {**runs, x.game_id: new}, {**jp, x.game_id: p}))
        if not grown:
            break
        grown.sort(key=lambda s: -s[0])
        states = grown[:beam]
    return list(states[0][1])


def unselected_reason(x: Leg, chosen: list[Leg], max_per_game: int, target: int) -> str:
    if any(c.player_id == x.player_id for c in chosen):
        return "NOT_CHOSEN_OTHER_LINE"
    if sum(c.game_id == x.game_id for c in chosen) >= max_per_game:
        return "NOT_CHOSEN_GAME_LIMIT"
    return "NOT_CHOSEN_TARGET_FILLED"


def phi_pairs(legs: list[Leg], top: int = 8) -> list[dict]:
    out = []
    for i, a in enumerate(legs):
        for b in legs[i + 1:]:
            if a.game_id == b.game_id:
                x, y = a.hits[0], b.hits[0]
                if 0 < x.mean() < 1 and 0 < y.mean() < 1:
                    out.append({"a": a.player_id, "b": b.player_id, "phi": float(np.corrcoef(x, y)[0, 1])})
    return sorted(out, key=lambda r: -abs(r["phi"]))[:top]


def summarise(legs: list[Leg]) -> dict:
    """Joint figures from the evaluation half of the draws, kept apart from the payout illustration."""
    if not legs:
        return {"p_joint": None}
    p = joint(legs, half=1)
    draws = len(legs[0].hits[0]) - len(legs[0].hits[0]) // 2
    by_game: dict[str, list[Leg]] = {}
    for x in legs:
        by_game.setdefault(x.game_id, []).append(x)
    rel = sum((1 - g) / (g * draws) for v in by_game.values() if (g := _game_joint(v, 1)) > 0)
    dependence = p / math.prod(x.p for x in legs)
    dec = [x.decimal for x in legs]
    return {
        "p_joint": p, "p_joint_sim_se": p * math.sqrt(rel),
        # Every leg at its own low or high end together: a deliberately wide range.
        "p_joint_low": min(1.0, math.prod(x.p_low for x in legs) * dependence),
        "p_joint_high": min(1.0, math.prod(x.p_high for x in legs) * dependence),
        "p_independent": math.prod(x.p for x in legs), "p_any_miss": 1 - p,
        "illustrative_decimal": math.prod(dec) if all(dec) else None,
        "games": len(by_game), "largest_game": max(len(v) for v in by_game.values()), "pairs": phi_pairs(legs)}


def review(legs: list[Leg], floor: float, target: int, max_per_game: int, tips: dict[str, str], as_of: str) -> list[str]:
    """Independent recheck before publishing. Recomputes from raw values and trusts nothing upstream."""
    bad = []
    if len({x.player_id for x in legs}) != len(legs):
        bad.append("The same player appears twice.")
    if len(legs) > target:
        bad.append("There are more legs than the target.")
    for x in legs:
        who = f"Player {x.player_id} {x.threshold}+"
        if not x.p >= floor:
            bad.append(f"{who} is below the floor.")
        if x.quote_id is None or x.american is None or not math.isclose(
                odds.american_to_decimal(x.american), x.decimal, rel_tol=1e-9):
            bad.append(f"{who} has no price, or its price does not convert correctly.")
        elif x.p * x.decimal - 1 < 0:
            bad.append(f"{who} has negative expected value.")
        if x.threshold % 5:
            bad.append(f"{who} is not a 5-point milestone.")
        if any(abs(h.mean() - x.p) > 0.02 for h in x.hits[:1]) and len(x.hits) == 1:
            bad.append(f"{who} does not match its simulated draws.")
        if x.reasons:
            bad.append(f"{who} still has open issues: {', '.join(x.reasons)}.")
        if tips.get(x.game_id) and tips[x.game_id] <= as_of:
            bad.append(f"{who} is in a game that has started.")
    if any(sum(x.game_id == g for x in legs) > max_per_game for g in {x.game_id for x in legs}):
        bad.append("One game has too many legs.")
    return bad
