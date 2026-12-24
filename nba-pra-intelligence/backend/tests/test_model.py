import numpy as np
import pandas as pd
import pytest

from app.modeling import calibrate, features, simulate, synth

NM = simulate.NoiseModel(margin_sd=13, ot_margin=1.2, resid_pool=np.random.default_rng(0).normal(size=4000), sd_knots=np.array([0, 40.0]),
                         sd_values=np.array([4, 5.0]), blowout=np.array([0.25, 0, -0.25]), noise_scale=1.0,
                         within=np.diag([0.04, 0.05, 0.06]), teammate=np.full((3, 3), -0.002), opponent=np.full((3, 3), 0.002))


@pytest.fixture(scope="module")
def game():
    m = np.array([36, 34, 32, 30, 28, 24, 20, 18, 12, 6.0])
    return simulate.GameInput(np.tile(m, 2), np.tile([0.6, 0.18, 0.12], (20, 1)), np.repeat([0, 1], 10), np.ones(20), 3.0)


@pytest.fixture(scope="module")
def draws(game):
    return simulate.simulate(game, NM, 6000, np.random.default_rng(3))


def test_minutes_add_up_and_stay_plausible(draws):
    _, m = draws
    for cols in (slice(0, 10), slice(10, 20)):
        total = m[:, cols].sum(1)
        assert np.all(np.minimum(abs(total - 240), abs(total - 265)) < 0.6)
    ot = m[:, :10].sum(1) > 250
    assert 0.02 < ot.mean() < 0.15 and m[~ot].max() <= 48.01 and m.max() <= 53.01 and m.min() >= 0


def test_ladder_never_rises(draws):
    y, m = draws
    s = simulate.survival(y.sum(2), m > 0)
    assert np.all(np.diff(s, axis=1) <= 1e-12) and s.min() >= 0 and np.allclose(s[:, 0], 1)
    c = calibrate.Calibrator(0.1, 0.9)(s)
    assert np.all(np.diff(c, axis=1) <= 1e-12) and c.min() >= 0 and c.max() <= 1


def test_same_seed_same_answer(game, draws):
    again = simulate.simulate(game, NM, 6000, np.random.default_rng(3))[0]
    other = simulate.simulate(game, NM, 6000, np.random.default_rng(4))[0]
    assert np.array_equal(draws[0], again) and not np.array_equal(draws[0], other)


def test_player_ruled_out_gets_nothing(game):
    g = simulate.GameInput(game.minutes, game.rate, game.team, np.where(np.arange(20) == 3, 0.0, 1.0), game.exp_margin)
    y, m = simulate.simulate(g, NM, 500, np.random.default_rng(0))
    assert m[:, 3].max() == 0 and y[:, 3].max() == 0


def test_calibrator_recovers_a_known_distortion():
    rng = np.random.default_rng(0)
    raw = rng.uniform(0.05, 0.95, 20000)
    y = (rng.random(20000) < calibrate.expit(-0.3 + 0.8 * calibrate.logit(raw))).astype(float)
    c = calibrate.fit(raw, y, np.ones(20000), rng.integers(0, 60, 20000), boot=20)
    assert (c.a, c.b) == pytest.approx((-0.3, 0.8), abs=0.05)
    lo, hi = c.band(0.7)
    assert lo <= float(c(0.7)) <= hi


@pytest.fixture(scope="module")
def league():
    lg = synth.make(n_teams=6, season_games=(24, 16))
    logs = lg.player_box.assign(played=1)
    return features.Dataset(logs, lg.team_box, lg.players[["player_id", "pos_group"]])


def test_no_future_information(league):
    """Features for a date must not change when later games are added, or when that day's results change."""
    dates = sorted(league.logs.game_date.unique())
    cut = dates[len(dates) * 2 // 3]
    full, _ = features.build(league)

    def upto(d, op):
        keep = op(d.game_date, cut)
        return d[keep]

    short, _ = features.build(features.Dataset(upto(league.logs, pd.Series.le), upto(league.team_games, pd.Series.le), league.players))
    tampered = league.logs.copy()
    late = tampered.game_date >= cut
    tampered.loc[late, ["pts", "reb", "ast"]] += 30
    changed, _ = features.build(features.Dataset(tampered, league.team_games, league.players))
    results = {"pts", "reb", "ast", "pra", "seconds", "min", "fga", "fta", "tov", "oreb", "pf", "minutes", "margin", "present"}
    key = ["game_id", "player_id"]
    cols = [c for c in full.columns if c not in results | set(key) and pd.api.types.is_numeric_dtype(full[c])
            and not c.startswith("post_")]  # post_* is the total after the game, shifted one game before use
    a = full[full.game_date == cut].set_index(key)[cols].sort_index()
    assert len(a) > 20 and len(cols) > 25
    for other in (short, changed):
        b = other[other.game_date == cut].set_index(key)[cols].sort_index()
        moved = [c for c in cols if not np.allclose(a[c].astype(float), b[c].astype(float), equal_nan=True)]
        assert moved == [], moved
        f, g = (x[x.game_date == cut].sort_values(key) for x in (full, other))
        for make in (lambda d: features.minutes_matrix(d, np.zeros(len(d))), *(lambda d, c=c: features.rate_matrix(d, c) for c in ("pts", "reb", "ast"))):
            np.testing.assert_allclose(make(f).to_numpy(), make(g).to_numpy())


def test_minutes_match_the_overtime_rule(league):
    t = league.team_games.groupby("game_id").minutes.first()
    assert set(t.unique()) <= {240.0, 265.0, 290.0}
