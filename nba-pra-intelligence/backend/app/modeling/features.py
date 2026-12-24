"""Point-in-time features. One code path serves history and tonight's slate.

Every value on a row uses only games that finished before that row's game. The one
exception is documented in the model card: for past games, which rotation players were
absent is taken from who played, because historical injury reports are not free.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

COMPONENTS = ["pts", "reb", "ast"]
HALF_LIVES = (5, 15, 50)
GROUPS = ["G", "F", "C"]
SHRINK_MINUTES = 120.0
OPP_HALF_LIFE = 15
TEAM_HALF_LIFE = 15
VACATED = ["min", "fga", "reb", "ast"]


@dataclass
class Dataset:
    """logs: played player-games. team_games: two rows per game. players: player_id, pos_group."""

    logs: pd.DataFrame
    team_games: pd.DataFrame
    players: pd.DataFrame


def decayed_sums(values: np.ndarray, groups: np.ndarray, half_life: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Decayed sums over a group's earlier rows, plus the same sums including the current row.

    Rows must be sorted by group then time. Column 0 of the weights is the decayed count.
    """
    n, k = values.shape
    d = 0.5 ** (1 / half_life)
    prior, post = np.zeros((n, k)), np.zeros((n, k))
    weight = np.zeros(n)
    s, w, last = np.zeros(k), 0.0, None
    for i in range(n):
        if groups[i] != last:
            s, w, last = np.zeros(k), 0.0, groups[i]
        prior[i], weight[i] = s, w
        v = values[i]
        if not np.isnan(v[0]):
            s = s * d + v
            w = w * d + 1
        post[i] = s
    return prior, post, weight


def _team_features(tg: pd.DataFrame) -> pd.DataFrame:
    t = tg.sort_values(["team_id", "game_date", "game_id"]).reset_index(drop=True)
    poss = t.fga - t.oreb + t.tov + 0.44 * t.fta
    opp = t[["game_id", "team_id"]].assign(opp_poss=poss).rename(columns={"team_id": "opp_team_id"})
    t = t.merge(opp, on=["game_id", "opp_team_id"], how="left", validate="one_to_one")
    game_poss = (poss + t.opp_poss) / 2
    t["pace48"] = 48 * game_poss / (t.minutes / 5)
    t["ortg"], t["drtg"] = 100 * t.pts / game_poss, 100 * t.opp_pts / game_poss
    t["margin"] = t.pts - t.opp_pts
    t["ot"] = ((t.minutes - 240) / 25).round().clip(lower=0)
    prior, _, w = decayed_sums(t[["pace48", "ortg", "drtg", "margin"]].to_numpy(float), t.team_id.to_numpy(),
                               TEAM_HALF_LIFE)
    # League level from earlier dates only, starting from typical modern values.
    cols = ["pace48", "ortg", "drtg"]
    by_day = t.groupby("game_date")[cols].agg(["sum", "count"])
    level = pd.DataFrame({c: (by_day[c]["sum"].cumsum().shift(1).fillna(0) + 100 * v)
                          / (by_day[c]["count"].cumsum().shift(1).fillna(0) + 100)
                          for c, v in zip(cols, (99.0, 113.0, 113.0), strict=True)}).reindex(t.game_date)
    league = np.column_stack([level.to_numpy(), np.zeros(len(t))])
    k = 4.0  # games of league average mixed in
    est = (prior + k * league) / (w[:, None] + k)
    for j, c in enumerate(["pace_prior", "ortg_prior", "drtg_prior", "net_prior"]):
        t[c] = est[:, j]
    dt = pd.to_datetime(t.game_date)
    g = t.groupby("team_id")
    gap = dt.groupby(t.team_id).diff().dt.days
    t["rest"] = gap.fillna(7).clip(1, 7)
    t["b2b"] = (gap == 1).astype(float)
    t["three_in_four"] = (dt.groupby(t.team_id).diff(2).dt.days <= 3).astype(float)
    t["four_in_six"] = (dt.groupby(t.team_id).diff(3).dt.days <= 5).astype(float)
    t["prev_ot"] = g.ot.shift(1).fillna(0).clip(upper=1)
    t["season_game"] = t.groupby(["team_id", "season"]).cumcount()
    t["slot"] = g.cumcount()
    other = t[["game_id", "team_id", "pace_prior", "net_prior", "rest", "drtg_prior", "ortg_prior"]].rename(
        columns={"team_id": "opp_team_id", "pace_prior": "opp_pace", "net_prior": "opp_net", "rest": "opp_rest",
                 "drtg_prior": "opp_drtg", "ortg_prior": "opp_ortg"})
    t = t.merge(other, on=["game_id", "opp_team_id"], how="left", validate="one_to_one")
    t["pace_factor"] = np.sqrt(t.pace_prior * t.opp_pace) / level.pace48.to_numpy()
    t["net_diff"] = t.net_prior - t.opp_net
    t["rest_diff"] = t.rest - t.opp_rest
    return t


def _opponent_allowance(p: pd.DataFrame) -> pd.DataFrame:
    """How much more or less each position group produces against a team than its own norms predict.

    1.10 means ten percent more than those same players usually manage in those minutes.
    """
    base = p.dropna(subset=["pts"])
    out = []
    for c in COMPONENTS:
        exp = (base[f"{c}_r50"] * base["min"]).rename("exp")
        g = pd.DataFrame({"def_team": base.opp_team_id, "game_id": base.game_id, "pos_group": base.pos_group,
                          "game_date": base.game_date, "y": base[c], "exp": exp})
        g = g.groupby(["def_team", "pos_group", "game_date", "game_id"], as_index=False)[["y", "exp"]].sum()
        g["c"] = c
        out.append(g)
    a = pd.concat(out, ignore_index=True)
    # Tonight's defenders need a row too, so their prior can be read off it.
    up = p[p.pts.isna()][["opp_team_id", "game_id", "game_date"]].drop_duplicates()
    if len(up):
        fill = up.merge(pd.DataFrame({"pos_group": GROUPS + ["U"]}), how="cross").merge(
            pd.DataFrame({"c": COMPONENTS}), how="cross").rename(columns={"opp_team_id": "def_team"})
        a = pd.concat([a, fill.assign(y=np.nan, exp=np.nan)], ignore_index=True)
    a = a.sort_values(["c", "pos_group", "def_team", "game_date", "game_id"]).reset_index(drop=True)
    key = a.groupby(["c", "pos_group", "def_team"], sort=False).ngroup().to_numpy()
    s, _, _ = decayed_sums(a[["y", "exp"]].to_numpy(float), key, OPP_HALF_LIFE)
    # Six average games of "no effect" mixed in.
    k = 6 * a.c.map({"pts": 37.0, "reb": 15.0, "ast": 8.5}).to_numpy()
    a["ratio"] = (s[:, 0] + k) / (s[:, 1] + k)
    wide = a.pivot_table(index=["def_team", "game_id", "pos_group"], columns="c", values="ratio").reset_index()
    return wide.rename(columns={"def_team": "opp_team_id", **{c: f"{c}_opp" for c in COMPONENTS}})


def _rotation(p: pd.DataFrame, t: pd.DataFrame) -> pd.DataFrame:
    """Minutes and usage left behind by absent rotation players, by team-game.

    Each absence is weighted by how many of the last ten team games the player appeared in.
    A long-absent player is already reflected in everyone else's recent numbers, so counting
    him again in full would double the effect. Returning players enter with the opposite sign.
    """
    n = len(p)
    out = {k: np.zeros(n) for k in ["share10", *(f"vac_{c}" for c in VACATED), "vac_same", "ret_min", "ret_same"]}
    onehot = {g: j for j, g in enumerate(GROUPS + ["U"])}
    pos_of = p.drop_duplicates("player_id").set_index("player_id").pos_group
    slots = t.set_index(["team_id", "game_id"]).slot
    p_slot = slots.reindex(pd.MultiIndex.from_frame(p[["team_id", "game_id"]])).to_numpy()
    count = t.groupby("team_id").size()
    for team, idx in p.groupby("team_id").indices.items():
        g_n = int(count[team])
        pid = p.player_id.to_numpy()[idx]
        uniq, col = np.unique(pid, return_inverse=True)
        row = p_slot[idx].astype(int)
        present = np.zeros((g_n, len(uniq)))
        present[row, col] = p.present.to_numpy()[idx]
        csum = np.vstack([np.zeros(len(uniq)), np.cumsum(present, 0)])
        lo = np.maximum(np.arange(g_n) - 10, 0)
        denom = np.maximum(np.arange(g_n) - lo, 1)[:, None]
        share = (csum[np.arange(g_n)] - csum[lo]) / denom
        pos = np.array([onehot[pos_of[u]] for u in uniq])
        eye = np.eye(4)[pos]
        est = {}
        for c in VACATED:
            prior, post = np.full((g_n, len(uniq)), np.nan), np.full((g_n, len(uniq)), np.nan)
            prior[row, col] = p[f"load_{c}"].to_numpy()[idx]
            post[row, col] = p[f"post_{c}"].to_numpy()[idx]
            carried = pd.DataFrame(post).ffill().shift(1).to_numpy()
            est[c] = np.nan_to_num(np.where(np.isnan(prior), carried, prior))
        gone = {c: (1 - present) * share * est[c] for c in VACATED}
        back = present * (1 - share) * est["min"]
        out["share10"][idx] = share[row, col]
        for c in VACATED:
            out[f"vac_{c}"][idx] = gone[c].sum(1)[row] - gone[c][row, col]
        out["vac_same"][idx] = (gone["min"] @ eye)[row, pos[col]] - gone["min"][row, col]
        out["ret_min"][idx] = back.sum(1)[row] - back[row, col]
        out["ret_same"][idx] = (back @ eye)[row, pos[col]] - back[row, col]
    return pd.DataFrame(out, index=p.index)


def build(ds: Dataset, upcoming_games: pd.DataFrame | None = None, upcoming_players: pd.DataFrame | None = None
          ) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Feature frames for players and team-games.

    upcoming_games: game_id, season, game_date, home_team_id, away_team_id.
    upcoming_players: game_id, player_id, team_id, present (0 when ruled out in this scenario).
    """
    tg = ds.team_games[["game_id", "team_id", "opp_team_id", "season", "game_date", "home", "minutes", "pts",
                        "fga", "fta", "oreb", "tov"]].copy()
    tg = tg.merge(tg[["game_id", "team_id", "pts"]].rename(columns={"team_id": "opp_team_id", "pts": "opp_pts"}),
                  on=["game_id", "opp_team_id"], how="inner", validate="one_to_one")
    logs = ds.logs[["game_id", "player_id", "team_id", "opp_team_id", "season", "game_date", "home", "seconds",
                    *COMPONENTS, "fga", "fta", "tov"]].copy()
    logs = logs[logs.seconds > 0].merge(tg[["game_id", "team_id"]], on=["game_id", "team_id"])
    logs["min"], logs["present"] = logs.seconds / 60, 1.0
    if upcoming_games is not None and len(upcoming_games):
        u = upcoming_games
        side = [u.rename(columns={a: "team_id", b: "opp_team_id"}).assign(home=h)
                for a, b, h in (("home_team_id", "away_team_id", 1), ("away_team_id", "home_team_id", 0))]
        sides = pd.concat(side)[["game_id", "season", "game_date", "team_id", "opp_team_id", "home"]]
        # A finished or in-progress row for the same game must never reach its own forecast.
        cutoff = u.game_date.min()
        tg, logs = tg[tg.game_date < cutoff], logs[logs.game_date < cutoff]
        tg = pd.concat([tg, sides], ignore_index=True)
        logs = pd.concat([logs, upcoming_players[["game_id", "player_id", "team_id", "present"]].merge(
            sides, on=["game_id", "team_id"])], ignore_index=True)
    t = _team_features(tg)
    p = logs.merge(ds.players[["player_id", "pos_group"]], on="player_id", how="left")
    p["pos_group"] = p.pos_group.fillna("U")
    p = p.sort_values(["player_id", "game_date", "game_id"]).reset_index(drop=True)
    pid = p.player_id.to_numpy()
    p["pra"] = p.pts + p.reb + p.ast

    raw = p[["min", *COMPONENTS, "fga"]].to_numpy(float)
    raw = np.column_stack([raw, raw[:, 0] ** 2, p.pra.to_numpy(float), p.pra.to_numpy(float) ** 2])
    # League rate per minute by position, from earlier dates only.
    day = p.groupby(["pos_group", "game_date"], as_index=False)[["min", *COMPONENTS, "fga"]].sum()
    cum = day.groupby("pos_group")[["min", *COMPONENTS, "fga"]].cumsum() - day[["min", *COMPONENTS, "fga"]]
    # Weak starting values so the first days have something to shrink to.
    start = {"pts": 0.47, "reb": 0.18, "ast": 0.11, "fga": 0.37}
    for c, r in start.items():
        day[f"{c}_lg"] = (cum[c] + 2000 * r) / (cum["min"] + 2000)
    p = p.merge(day[["pos_group", "game_date", *(f"{c}_lg" for c in start)]], on=["pos_group", "game_date"], how="left")
    for h in HALF_LIVES:
        s, post, w = decayed_sums(raw, pid, h)
        p[f"min_{h}"] = np.where(w > 0, s[:, 0] / np.maximum(w, 1e-9), np.nan)
        for j, c in enumerate(COMPONENTS, start=1):
            p[f"{c}_r{h}"] = (s[:, j] + SHRINK_MINUTES * p[f"{c}_lg"]) / (s[:, 0] + SHRINK_MINUTES)
        if h == 15:
            wm = np.maximum(w, 1e-9)
            p["min_sd"] = np.sqrt(np.maximum(s[:, 5] / wm - (s[:, 0] / wm) ** 2, 0))
            p["pra_sd"] = np.sqrt(np.maximum(s[:, 7] / wm - (s[:, 6] / wm) ** 2, 0))
            p["n_eff"] = w
            d = 0.5 ** (1 / h)
            w_post = np.where(np.isnan(raw[:, 0]), w, w * d + 1)
            wp = np.maximum(w_post, 1e-9)
            for j, c in ((0, "min"), (4, "fga"), (2, "reb"), (3, "ast")):
                p[f"load_{c}"] = np.where(w > 0, s[:, j] / wm, 0.0)
                p[f"post_{c}"] = post[:, j] / wp
    g = p.groupby("player_id")
    dt = pd.to_datetime(p.game_date)
    p["n_prior"] = g.cumcount()
    p["days_since"] = dt.groupby(p.player_id).diff().dt.days
    p["same_team"] = (g.team_id.shift(1) == p.team_id).astype(float)

    p = p.merge(t[["game_id", "team_id", "pace_factor", "net_diff", "rest", "b2b", "three_in_four", "four_in_six",
                   "prev_ot", "rest_diff", "season_game", "margin", "ot", "pace_prior", "opp_pace", "opp_drtg"]],
                on=["game_id", "team_id"], how="left", validate="many_to_one")
    p = pd.concat([p, _rotation(p, t)], axis=1)
    p = p.merge(_opponent_allowance(p), on=["opp_team_id", "game_id", "pos_group"], how="left",
                validate="many_to_one")
    for c in COMPONENTS:
        p[f"{c}_opp"] = p[f"{c}_opp"].fillna(1.0)
    p["min_rank"] = p.assign(x=p.load_min * p.present).groupby(["game_id", "team_id"]).x.rank(ascending=False)
    p["net_min"] = p.vac_min - p.ret_min
    p["net_same"] = p.vac_same - p.ret_same
    for gname in GROUPS:
        p[f"pos_{gname}"] = (p.pos_group == gname).astype(float)
    return p, t


MINUTES_X = ["min_5", "min_15", "min_50", "min_sd", "share10", "days_capped", "n_capped", "net_min", "net_same",
             "min_rank", "b2b", "four_in_six", "prev_ot", "home", "abs_margin", "exp_margin", "same_team",
             "pos_G", "pos_F", "pos_C"]


def minutes_matrix(p: pd.DataFrame, exp_margin: np.ndarray) -> pd.DataFrame:
    x = p.assign(days_capped=p.days_since.fillna(30).clip(upper=30), n_capped=p.n_prior.clip(upper=60),
                 abs_margin=np.abs(exp_margin), exp_margin=exp_margin)[MINUTES_X].astype(float)
    return x.fillna({"min_5": 12, "min_15": 12, "min_50": 12, "min_sd": 6}).fillna(0)


def rate_matrix(p: pd.DataFrame, c: str) -> pd.DataFrame:
    lg = p[f"{c}_lg"]
    return pd.DataFrame({
        "log_lg": np.log(lg), "r5": np.log(p[f"{c}_r5"] / lg), "r15": np.log(p[f"{c}_r15"] / lg),
        "r50": np.log(p[f"{c}_r50"] / lg), "opp": np.log(p[f"{c}_opp"]), "pace": np.log(p.pace_factor),
        "vac_usage": p.vac_fga / 20, "vac_own": p[f"vac_{c}" if c != "pts" else "vac_fga"] / 10,
        "vac_same": p.vac_same / 40, "home": p.home.astype(float), "b2b": p.b2b,
        "log_min": np.log(p.min_15.fillna(12).clip(lower=4) / 24),
        "pos_G": p.pos_G, "pos_C": p.pos_C}).astype(float)
