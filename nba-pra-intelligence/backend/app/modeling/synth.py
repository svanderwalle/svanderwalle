"""Synthetic league for demo mode and tests. Invented teams, invented players, invented results.

The generator has its own hidden talent, rotation and matchup effects, so the model has
something real to learn and the validation report means something, about this fake league only.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np
import pandas as pd

CITIES = ["Alder Bay", "Briar Falls", "Copper Ridge", "Dune Harbor", "Elk Prairie", "Fern Hollow", "Granite Point",
          "Hollow Pine", "Iron Creek", "Juniper Flats", "Kestrel Cove", "Larkspur", "Maple Junction", "North Quarry",
          "Otter Sound", "Pebble Coast"]
NAMES = ["Anchors", "Beacons", "Miners", "Gulls", "Bison", "Foxes", "Masons", "Owls", "Forge", "Hares", "Kites",
         "Larks", "Engines", "Drillers", "Otters", "Tides"]
FIRST = ["Arlo", "Bram", "Cael", "Dov", "Ezra", "Finn", "Gideon", "Hale", "Ivo", "Jory", "Kip", "Lorne", "Milo",
         "Nico", "Oren", "Pax", "Quill", "Rafe", "Soren", "Teo", "Ulric", "Vance", "Wes", "Xan", "Yuri", "Zeb"]
LAST = ["Ashdown", "Birchall", "Cresswick", "Dunmore", "Eastgate", "Fairlow", "Greaves", "Holloway", "Inglefield",
        "Jarrow", "Kettering", "Lockhart", "Merriwick", "Northcote", "Oakhurst", "Penhallow", "Quarrie", "Ravensby",
        "Stanmore", "Thornbury", "Underhill", "Vexley", "Wainscott", "Yarborough", "Zeller"]
SLATE = date(2026, 1, 15)


@dataclass
class League:
    teams: pd.DataFrame
    players: pd.DataFrame
    games: pd.DataFrame
    team_box: pd.DataFrame
    player_box: pd.DataFrame
    slate: pd.DataFrame
    truth: pd.DataFrame  # hidden per-player parameters, used only to price synthetic quotes and by tests


def make(seed: int = 7, n_teams: int = 16, season_games: tuple[int, int] = (76, 42), roster: int = 11) -> League:
    rng = np.random.default_rng(seed)
    teams = pd.DataFrame({"team_id": np.arange(n_teams) + 9001, "city": CITIES[:n_teams], "name": NAMES[:n_teams]})
    teams["abbr"] = [c.replace(" ", "")[:3].upper() for c in teams.city]
    pace, defense = rng.normal(1, 0.025, n_teams), rng.normal(0, 0.05, (n_teams, 3, 3))
    strength = rng.normal(0, 4.0, n_teams)
    combos = rng.permutation(len(FIRST) * len(LAST))
    recs = []
    base_min = np.array([35, 33.5, 32, 29, 26, 23, 20, 17, 13, 7, 4.5])[:roster]
    slots = np.array(["G", "F", "C", "G", "F", "G", "F", "C", "G", "F", "C"])[:roster]
    for ti in range(n_teams):
        for s in range(roster):
            j = combos[len(recs)]
            g = "GFC".index(slots[s])
            talent = np.exp(rng.normal([-0.20, -0.14, -0.28], [0.20, 0.20, 0.28])) * (1 + 0.015 * (base_min[s] - 20))
            rate = np.array([[0.50, 0.12, 0.19], [0.49, 0.20, 0.09], [0.46, 0.31, 0.08]])[g] * talent
            recs.append({"player_id": 700001 + len(recs), "display_name": f"{FIRST[j % 26]} {LAST[j // 26]}",
                         "team_id": 9001 + ti, "ti": ti, "pos_group": slots[s], "g": g, "min0": base_min[s] + rng.normal(0, 1.2),
                         "rp": rate[0], "rr": rate[1], "ra": rate[2]})
    pl = pd.DataFrame(recs)
    n_p = len(pl)
    role = np.zeros(n_p)              # slow drift in minutes role
    form = np.zeros((n_p, 3))         # slow drift in production
    injured_until = np.full(n_p, -1)
    T, D = pl.ti.to_numpy(), pl.g.to_numpy()
    base_rate = pl[["rp", "rr", "ra"]].to_numpy()

    games, tb, pb = [], [], []
    start = [date(2024, 10, 22), date(2025, 10, 21)]
    gid = 0
    for si, n_g in enumerate(season_games):
        season = ["2024-25", "2025-26"][si]
        day = start[si]
        played = 0
        while played < n_g:
            order = rng.permutation(n_teams)
            busy = order[: 2 * (n_teams * 9 // 40)] if rng.random() > 0.08 else order[:0]
            k = day.toordinal()
            role += rng.normal(0, 0.09, n_p)
            role *= 0.995
            form = form * 0.995 + rng.normal(0, 0.008, (n_p, 3))
            hurt = (injured_until < k) & (rng.random(n_p) < 0.0075)
            injured_until[hurt] = k + rng.geometric(1 / 10, hurt.sum())
            for a, b in zip(busy[::2], busy[1::2], strict=True):
                gid += 1
                _play(rng, f"D{gid:07d}", season, day, a, b, pl, T, D, role, form, base_rate, injured_until, k, pace,
                      defense, strength, games, tb, pb)
            played = min((sum(1 for g in games if g["season"] == season) * 2) / n_teams, n_g)
            day += timedelta(days=1)
            if si == 1 and day >= SLATE:
                break
    k = SLATE.toordinal()
    hurt = injured_until >= k
    truth = pl.assign(role=role, hurt=hurt, days_left=np.maximum(injured_until - k, 0),
                      **{f"form{j}": form[:, j] for j in range(3)}, pace=pace[T])
    pick = rng.permutation(n_teams)[: 2 * 6]
    slate = pd.DataFrame([{"game_id": f"D9{i:06d}", "season": "2025-26", "game_date": SLATE.isoformat(),
                           "home_team_id": 9001 + int(a), "away_team_id": 9001 + int(b)}
                          for i, (a, b) in enumerate(zip(pick[::2], pick[1::2], strict=True))])
    g = pd.DataFrame(games)
    return League(teams, pl[["player_id", "display_name", "team_id", "pos_group"]], g, pd.DataFrame(tb),
                  pd.DataFrame(pb), slate, truth)


def _play(rng, gid, season, day, a, b, pl, T, D, role, form, base_rate, injured_until, k, pace, defense, strength,
          games, tb, pb) -> None:
    margin = strength[a] - strength[b] + 2.4 + rng.normal(0, 12.5)
    ot = 1 if abs(margin) < 1.6 else 0
    blow = max(abs(margin) - 14, 0)
    env = pace[a] * pace[b] * np.exp(rng.normal(0, 0.035))
    iso = day.isoformat()
    games.append({"game_id": gid, "season": season, "game_date": iso, "home_team_id": 9001 + int(a),
                  "away_team_id": 9001 + int(b)})
    totals = {}
    for me, other, home in ((a, b, 1), (b, a, 0)):
        idx = np.flatnonzero(T == me)
        up = injured_until[idx] < k
        m0 = pl.min0.to_numpy()[idx] + role[idx]
        want = np.where(up, m0, 0)
        gap = m0[~up].sum()
        same = np.array([m0[(~up) & (D[idx] == D[i])].sum() for i in idx])
        weight = np.where(up, 0.4 + np.minimum(m0, 30) / 30, 0)
        want = want + np.where(up, 0.55 * gap * weight / weight.sum()
                               + 0.45 * same * weight / np.maximum([weight[D[idx] == D[i]].sum() for i in idx], 0.4), 0)
        want = want + up * rng.normal(0, 3.4, len(idx)) - up * np.where(m0 > 27, 0.32, -0.25) * blow
        exits = up & (rng.random(len(idx)) < 0.012)
        want = np.where(exits, want * rng.uniform(0.15, 0.6), want)
        want = np.where(want < 2.5, 0, want)
        target, cap = 240 + 25 * ot, 44 + 5 * ot
        for _ in range(6):
            want = np.clip(want + (target - want.sum()) * (want > 0) * (want < cap) * want
                           / max((want * (want < cap)).sum(), 1), 0, cap)
        rate = base_rate[idx] * np.exp(form[idx])
        used = (rate[:, 0] * want)
        boost = 1 + 0.45 * (rate[~up, 0] * m0[~up]).sum() / max(used.sum(), 1)
        team_noise = np.exp(rng.normal(0, 0.05, 3))
        mu = want[:, None] * rate * np.exp(defense[other, D[idx]]) * env * team_noise * (1 + 0.012 * home)
        mu[:, 0] *= boost
        z = rng.normal(size=(len(idx), 3)) * [0.27, 0.27, 0.32]
        z[:, 1] += 0.03 * z[:, 0]
        y = rng.poisson(mu * np.exp(z - 0.5 * np.array([0.27, 0.27, 0.32]) ** 2))
        fga = rng.poisson(np.maximum(y[:, 0] * 0.55 + want * 0.13, 0.05))
        fta, tov = rng.poisson(y[:, 0] * 0.2 + 0.05), rng.poisson(want * 0.055)
        oreb = rng.binomial(y[:, 1], 0.24)
        totals[me] = y[:, 0].sum()
        for i, q in enumerate(idx):
            if want[i] > 0:
                pb.append({"game_id": gid, "player_id": int(pl.player_id.iloc[q]), "team_id": 9001 + int(me),
                           "opp_team_id": 9001 + int(other), "season": season, "game_date": iso, "home": home,
                           "seconds": max(int(want[i] * 60), 1), "pts": int(y[i, 0]), "reb": int(y[i, 1]),
                           "ast": int(y[i, 2]), "fga": int(fga[i]), "fta": int(fta[i]), "tov": int(tov[i]),
                           "oreb": int(oreb[i])})
        tb.append({"game_id": gid, "team_id": 9001 + int(me), "opp_team_id": 9001 + int(other), "season": season,
                   "game_date": iso, "home": home, "minutes": float(target), "reb": int(y[:, 1].sum()),
                   "ast": int(y[:, 2].sum()), "fga": int(fga.sum()), "fta": int(fta.sum()), "oreb": int(oreb.sum()),
                   "tov": int(tov.sum()), "pts": 0})
    # The margin that drove the rotation is the one on the scoreboard.
    mean = sum(totals.values()) / 2
    m = int(round(margin)) or (1 if margin >= 0 else -1)
    tb[-2]["pts"], tb[-1]["pts"] = int(mean + m / 2), int(mean + m / 2) - m
