import numpy as np
import pytest

from app.agents import tickets
from app.agents.tickets import Leg

CONF = ["high", "medium"]
OPT = {"max_per_game": 5, "payout_weight": 0.25, "preferred": 0.7, "coverage_bonus": 0.03}
N = 4000


def leg(pid=1, game="A", k=20, p=0.8, american=-200, reasons=(), conf="high", shared=None, **kw):
    rng = np.random.default_rng([pid, k])
    base = rng.normal(size=N) if shared is None else shared + 0.3 * np.random.default_rng(pid).normal(size=N)
    dec = 1 + (american / 100 if american > 0 else 100 / -american)
    return Leg(pid, game, k, p, p - 0.05, min(1, p + 0.05), dec, american, pid * 1000 + k, conf, list(reasons), p,
               [tickets.calibrated_hits(base, np.zeros(N), p)], **kw)


@pytest.mark.parametrize("p,floor,ok", [(0.70, 0.70, True), (0.699999, 0.70, False), (0.55, 0.55, True), (0.549999, 0.55, False),
                                        (0.60, 0.60, True), (0.5999999, 0.60, False)])
def test_floor_is_exact(p, floor, ok):
    assert (tickets.profile_reasons(leg(p=p), floor, CONF) == []) is ok


def test_uncertain_teammate_is_named():
    x = leg(p=0.65)
    x.p_best = 0.75
    assert tickets.profile_reasons(x, 0.70, CONF) == ["TEAMMATE_UNCERTAIN"]
    assert tickets.profile_reasons(leg(conf="low"), 0.70, CONF) == ["LOW_CONFIDENCE"]


def test_calibration_keeps_the_marginal_exactly():
    pra = np.random.default_rng(0).poisson(25, N)
    h = tickets.calibrated_hits(pra, np.random.default_rng(1).random(N), 0.73)
    assert h.mean() == 0.73 and pra[h].min() >= pra[~h].max()


def test_one_line_per_player_and_no_padding():
    pool = [leg(1, k=20), leg(1, k=25, p=0.72, american=-120), leg(2, "B"), leg(3, "C")]
    got = tickets.build(pool, 20, **OPT)
    assert len(got) == 3 and len({x.player_id for x in got}) == 3
    assert tickets.build([], 20, **OPT) == [] and tickets.summarise([]) == {"p_joint": None}


def test_target_and_game_limits():
    pool = [leg(i, "AB"[i % 2]) for i in range(1, 15)]
    got = tickets.build(pool, 20, **OPT)
    assert len(got) == 10 and all(sum(x.game_id == g for x in got) == 5 for g in "AB")
    assert len(tickets.build([leg(i, str(i)) for i in range(1, 25)], 20, **OPT)) == 20


def test_joint_probability():
    s = np.random.default_rng(5).normal(size=N)
    same = [leg(1, "A", shared=s), leg(2, "A", shared=s)]
    apart = [leg(1, "A"), leg(2, "B")]
    assert tickets.joint(same) > 0.70 > 0.64 == pytest.approx(tickets.joint(apart), abs=1e-9)
    r = tickets.summarise(same)
    assert r["p_independent"] == pytest.approx(0.64) and r["p_joint"] + r["p_any_miss"] == 1
    assert r["p_joint_low"] <= r["p_joint"] <= r["p_joint_high"] and r["pairs"][0]["phi"] > 0.4


def test_worst_scenario_decides():
    x = leg()
    x.hits.append(np.zeros(N, bool))
    assert tickets.joint([x]) == 0


def review(legs, floor=0.7, at="2026-01-15T20:00:00Z", tip="2026-01-16T00:00:00Z"):
    return tickets.review(legs, floor, 20, 5, dict.fromkeys("ABC", tip), at)


def test_review_passes_a_clean_ticket():
    assert review([leg(1), leg(2, "B")]) == []


@pytest.mark.parametrize("bad", [leg(p=0.69, american=-150), leg(p=0.8, american=-1000), leg(k=22), leg(reasons=["QUOTE_STALE"])])
def test_review_blocks(bad):
    assert review([bad])


def test_review_catches_tampering():
    x = leg()
    x.decimal = 9.0
    assert review([x]) and review([leg(1), leg(1, k=25)])
    assert review([leg()], tip="2026-01-15T19:00:00Z")
    y = leg()
    y.p = 0.95
    assert review([y])
