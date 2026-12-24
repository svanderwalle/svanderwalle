import math

import pytest

from app.domain import odds, stats


@pytest.mark.parametrize("a,p", [(-1600, 16 / 17), (100, 0.5), (-100, 0.5), (150, 0.4), (-150, 0.6)])
def test_implied_probability(a, p):
    assert odds.implied(a) == pytest.approx(p, abs=1e-12)
    assert odds.decimal_to_american(odds.american_to_decimal(a)) == pytest.approx(100 if abs(a) == 100 else a)


def test_minus_1600_is_the_documented_figure():
    assert f"{odds.implied(-1600):.4%}" == "94.1176%"


@pytest.mark.parametrize("a", [0, 50, -99, math.inf, math.nan])
def test_invalid_american_prices_are_refused(a):
    with pytest.raises(ValueError):
        odds.american_to_decimal(a)


def test_spread_and_total_give_team_points():
    assert odds.implied_team_points(230, -8) == (119, 111)


def test_devig_needs_a_two_sided_market():
    q = odds.devig([odds.implied(-110), odds.implied(-110)])
    assert q == pytest.approx([0.5, 0.5])
    with pytest.raises(ValueError):
        odds.devig([0.6])


def test_expected_value():
    assert odds.ev_conditional(0.5, 2.0) == 0
    assert odds.ev_unconditional(0.9, 0.5, 2.2) == pytest.approx(0.9 * (0.5 * 1.2 - 0.5))
    assert odds.fair_american(0.75) == pytest.approx(-300)


def test_milestones():
    assert odds.milestone_threshold(20, "gte") == (20, False)      # 20+ wins at 20
    assert odds.milestone_threshold(19.5, "gt") == (20, False)     # the same bet
    assert odds.milestone_threshold(20.0, "gt") == (21, True)      # over 20 can push at 20
    assert odds.is_eligible_milestone(19.5, "gt") and odds.is_eligible_milestone(20, "gte")
    assert not odds.is_eligible_milestone(20.0, "gt")
    assert not odds.is_eligible_milestone(22, "gte")
    with pytest.raises(ValueError):
        odds.milestone_threshold(19.5, "gte")


@pytest.mark.parametrize("v,s", [("34:21", 2061), ("PT34M21.00S", 2061), ("PT00M04.00S", 4), (34, 2040), ("34.5", 2070),
                                 (None, 0), ("", 0), (math.nan, 0), ("PT", 0), ("58:00", 3480)])
def test_minutes(v, s):
    assert stats.parse_minutes(v) == s


def test_hits_count_the_exact_number():
    assert stats.hit_count([19, 20, 21], 20) == 2
    s = stats.hit_summary([], 20)
    assert s["n"] == 0 and s["rate"] is None and s["ci_low"] is None


def test_wilson():
    lo, hi = stats.wilson(8, 10)
    assert (lo, hi) == pytest.approx((0.4902, 0.9433), abs=1e-4)
    assert stats.wilson(0, 0) is None
    assert 0 <= stats.wilson(0, 5)[0] and stats.wilson(5, 5)[1] <= 1


def test_window():
    w = stats.window([10, 20, 30], [30, 30, 30])
    assert (w["n"], w["mean"], w["median"], w["sd"]) == (3, 20, 20, 10) and w["per_minute"] == pytest.approx(2 / 3)
    assert stats.window([], [])["mean"] is None and stats.window([12], [20])["sd"] is None


def test_misses():
    assert stats.miss_profile([25, 24, 20, 19], 25) == {"n": 4, "misses": 3, "severe_misses": 2}


def test_error_split_adds_up():
    d = stats.decompose_error(20, 34, 18, 32)
    assert d["minutes"] + d["production"] == pytest.approx(d["total"]) == pytest.approx(-14)
    assert stats.decompose_error(0, 34, 0, 32) is None
