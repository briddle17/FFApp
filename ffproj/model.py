"""Top-down projection engine.

Vegas implied team points -> team volume (dropbacks / carries) -> player shares -> efficiency -> stat line.

Every feature is computed "as of" the row's game using only strictly earlier games, so the exact same code
path produces backtest predictions (rows for games already played) and live projections (rows for the
upcoming week). There is no separate live pipeline that could drift from what was validated.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

import numpy as np
import pandas as pd

from .data import game_time_index
from .scoring import fantasy_points, preset

# Fixed scoring for the player-volatility feature, so `past_sd` means the same thing in every league.
VOL_SCORING = preset("half")


@dataclass
class Params:
    # Recency: half-lives measured in weeks of "football time" (see data.game_time_index).
    share_halflife: float = 4.0     # role memory; 2.5-9 weeks perform alike on a fixed row set, 20 is worse
    eff_halflife: float = 16.0      # efficiency is noisy -> long memory
    team_halflife: float = 6.0
    offseason_gap: float = 8.0      # an offseason counts as this many extra weeks of decay
    # Shrinkage strength (pseudo-observations of the prior).
    k_target_share: float = 70.0    # in team pass attempts
    k_carry_share: float = 45.0     # in team carries
    k_qb_share: float = 60.0
    k_team_games: float = 3.0
    k_catch: float = 40.0           # targets
    k_ypt: float = 80.0
    k_rec_td: float = 200.0
    k_ypc: float = 100.0
    k_rush_td: float = 200.0
    k_cmp: float = 150.0            # pass attempts
    k_ypa: float = 600.0            # QB-only; chosen on tuning seasons after the starter-share fix
    k_pass_td: float = 1000.0
    k_int: float = 600.0
    k_fum: float = 400.0            # touches
    k_vol: float = 6.0              # played games of shrinkage for past_sd toward the positional mean
    k_def_games: float = 8.0        # opponent-vs-position factor
    k_fg_pct: float = 40.0
    # Game environment elasticities (implied points / league average).
    td_env_exp: float = 1.0
    yd_env_exp: float = 0.35
    def_weight: float = 0.25        # weight on the opponent-vs-position funnel (0 = Vegas only)
    share_cap: bool = True
    share_norm: float = 1.0         # 0 = never redistribute vacated volume, 1 = fully (tuned)
    qb_context_weight: float = 1.0  # player history: weight of past games with a different starting QB (1 = blind)
    qb_context_weight_team: float = 1.0  # same, for team volume/scoring history
    # Who absorbs the volume of a player who is not in the projection (see predict_players). Vacated carries go
    # to the other backs and vacated targets mostly to the same position room, not evenly across the offence.
    rb_vac_cap: float = 4.0         # max upward multiplier on RB carry share
    rb_cshare_cap: float = 0.85     # max carry share one back can be raised to
    pos_tgt_keep: float = 0.60      # fraction of a position group's target shortfall kept inside that group
    pos_tgt_cap: float = 3.0        # max upward multiplier, same-position target redistribution
    team_tgt_cap: float = 2.5       # max upward multiplier, team-wide pass-catcher spillover
    tshare_cap: float = 0.38        # max target share one pass catcher can be raised to

    def to_dict(self):
        return asdict(self)


@dataclass
class Fitted:
    """Quantities learned from training seasons only."""
    priors: dict = field(default_factory=dict)
    vol_coef: dict = field(default_factory=dict)
    league: dict = field(default_factory=dict)
    train_end: int = 0

    def to_dict(self):
        return {"priors": self.priors, "vol_coef": self.vol_coef, "league": self.league, "train_end": self.train_end}

    @classmethod
    def from_dict(cls, d):
        return cls(**d)


# ---------------------------------------------------------------------------
# Exponentially weighted "prior to this row" sums, fully vectorised.
# S_i = sum_{j < i, same key} x_j * 2^{-(t_i - t_j) / h}; W_i = same with x = 1 for played rows.
# ---------------------------------------------------------------------------

def ew_prior(df: pd.DataFrame, key: str, tcol: str, cols: list[str], halflife: float, valid: str):
    t = df[tcol].to_numpy(float)
    t0 = df.groupby(key)[tcol].transform("min").to_numpy(float)
    rel = (t - t0) / halflife
    up = np.exp2(rel)
    down = np.exp2(-rel)
    v = df[valid].to_numpy(bool)
    X = np.nan_to_num(df[cols].to_numpy(float)) * v[:, None]
    scaled = pd.DataFrame(np.column_stack([X, v.astype(float)]) * up[:, None], index=df.index)
    scaled[key] = df[key].to_numpy()
    incl = scaled.groupby(key).cumsum()
    excl = incl.to_numpy() - scaled.drop(columns=key).to_numpy()
    out = excl * down[:, None]
    res = pd.DataFrame(out[:, :-1], columns=[f"S_{c}" for c in cols], index=df.index)
    res["W"] = out[:, -1]
    return res


def ew_ctx(df: pd.DataFrame, key: str, tcol: str, cols: list[str], halflife: float, valid: str,
           lam: float, qbcol: str = "qb_id"):
    """Context-weighted ew_prior: past games played with a *different* starting QB than this row's game count
    with weight `lam` (1 = ignore context, 0 = only same-QB games).

    Implemented as S_same + lam * (S_all - S_same), where S_same comes from grouping by (key, QB). Rows whose
    QB is unknown fall back to S_all. Rows must be sorted by key then time (as for ew_prior).
    """
    full = ew_prior(df, key, tcol, cols, halflife, valid)
    if lam >= 1.0 or qbcol not in df:
        return full
    qb = df[qbcol]
    tmp = df[[tcol, valid] + cols].copy()
    tmp["_k"] = df[key].astype(str) + "|" + qb.fillna("NA").astype(str)
    same = ew_prior(tmp, "_k", tcol, cols, halflife, valid)
    known = qb.notna().to_numpy()[:, None]
    blended = np.where(known, same.to_numpy() + lam * (full.to_numpy() - same.to_numpy()), full.to_numpy())
    return pd.DataFrame(blended, columns=full.columns, index=full.index)


def _ols(X: np.ndarray, y: np.ndarray, ridge: float = 1e-3):
    X1 = np.column_stack([np.ones(len(X)), X])
    A = X1.T @ X1 + ridge * np.eye(X1.shape[1])
    return np.linalg.solve(A, X1.T @ y)


def _ols_pred(coef, X):
    return coef[0] + np.asarray(X) @ np.asarray(coef[1:])


# ---------------------------------------------------------------------------
# Team-level features (one row per team-game, including unplayed games)
# ---------------------------------------------------------------------------

TEAM_SUM_COLS = ["team_db", "team_att", "team_sacks", "team_car", "pts", "team_fga", "team_fgm", "team_pata",
                 "team_patm", "def_sacks", "def_interceptions", "fumble_recovery_opp", "dst_td", "def_safeties",
                 "opp_pts"]
OFF_GIVEAWAY_COLS = ["team_sacks", "passing_interceptions", "team_fum_lost"]


def team_features(teams: pd.DataFrame, p: Params) -> pd.DataFrame:
    t = teams.copy()
    t["dst_td"] = t.def_tds.fillna(0) + t.special_teams_tds.fillna(0)
    t["tt"] = game_time_index(t.season, t.week, p.offseason_gap)
    t["valid"] = t.played & t.team_db.notna()
    t = t.sort_values(["team", "tt"]).reset_index(drop=True)
    ew = ew_ctx(t, "team", "tt", TEAM_SUM_COLS, p.team_halflife, "valid", p.qb_context_weight_team)
    t = pd.concat([t, ew.add_prefix("tm_")], axis=1)
    # Opponent's offensive giveaways, as of this game (their own history, in their QB's context).
    opp_hist = t[["game_id", "team", "tm_W"]].copy()
    ew_off = ew_ctx(t, "team", "tt", OFF_GIVEAWAY_COLS, p.team_halflife, "valid", p.qb_context_weight_team)
    for c in OFF_GIVEAWAY_COLS:
        opp_hist[f"oh_S_{c}"] = ew_off[f"S_{c}"].to_numpy()
    opp_hist = opp_hist.rename(columns={"team": "opp", "tm_W": "oh_W"})
    t = t.merge(opp_hist, on=["game_id", "opp"], how="left")
    return t


def _shrunk_mean(S, W, k, prior):
    return (S + k * prior) / (W + k)


def team_volume_design(tf: pd.DataFrame, f: Fitted, p: Params) -> dict[str, np.ndarray]:
    lg = f.league
    W = tf.tm_W.to_numpy()
    k = p.k_team_games
    db = _shrunk_mean(tf.tm_S_team_db, W, k, lg["db"])
    car = _shrunk_mean(tf.tm_S_team_car, W, k, lg["car"])
    sack = _shrunk_mean(tf.tm_S_team_sacks, tf.tm_S_team_db, 60, lg["sack_rate"])
    pts = _shrunk_mean(tf.tm_S_pts, W, k, lg["pts"])
    implied = tf.implied.fillna(pts).to_numpy()
    margin = tf.margin_line.fillna(0).to_numpy()
    fga = _shrunk_mean(tf.tm_S_team_fga, W, k, lg["fga"])
    return dict(db=np.asarray(db), car=np.asarray(car), sack_rate=np.asarray(sack), implied=implied,
                margin=margin, fga=np.asarray(fga))


def train_mask(d: pd.DataFrame, train_end: int, before_week: int | None = None) -> pd.Series:
    """Rows a fit may learn from: whole seasons through `train_end`, or, with `before_week`, every game
    strictly before (`train_end` + 1 is not reached) week `before_week` of season `train_end`.

    `before_week` is what an in-season live projection needs: fitting on season `train_end` as a whole would
    let week 12's projection learn from weeks 12-18 of the same season.
    """
    if before_week is None:
        return d.season <= train_end
    return (d.season < train_end) | ((d.season == train_end) & (d.week < before_week))


def fit_team_models(tf: pd.DataFrame, train_end: int, p: Params, before_week: int | None = None) -> Fitted:
    tr = tf[train_mask(tf, train_end, before_week) & tf.valid & tf.total_line.notna()]
    f = Fitted(train_end=train_end)
    f.league = {
        "db": float(tr.team_db.mean()), "car": float(tr.team_car.mean()),
        "sack_rate": float(tr.team_sacks.sum() / tr.team_db.sum()), "pts": float(tr.pts.mean()),
        "implied": float(tr.implied.mean()), "fga": float(tr.team_fga.mean()),
        "fg_pct": float(tr.team_fgm.sum() / tr.team_fga.sum()),
        "pat_pct": float(tr.team_patm.sum() / tr.team_pata.sum()),
        "pa_sd": float((tr.opp_pts - tr.opp_implied).std()),
    }
    d = team_volume_design(tr, f, p)
    base = np.column_stack([d["implied"], d["margin"]])
    f.vol_coef["db"] = _ols(np.column_stack([d["db"], base]), tr.team_db.to_numpy()).tolist()
    f.vol_coef["car"] = _ols(np.column_stack([d["car"], base]), tr.team_car.to_numpy()).tolist()
    f.vol_coef["fga"] = _ols(np.column_stack([d["fga"], d["implied"]]), tr.team_fga.to_numpy()).tolist()
    f.vol_coef["pata"] = _ols(d["implied"][:, None], tr.team_pata.to_numpy()).tolist()
    # D/ST event models: own defensive rate + opponent's giveaway rate + opponent implied total.
    k = 6.0
    W = tr.tm_W.to_numpy()
    oW = tr.oh_W.to_numpy()
    for name, own, opp in [("sacks", "def_sacks", "team_sacks"), ("int", "def_interceptions", "passing_interceptions"),
                           ("fum", "fumble_recovery_opp", "team_fum_lost")]:
        y = tr[own].to_numpy(float)
        mu = float(np.nanmean(y))
        # The opponent's giveaway rate shrinks toward the league mean of *that* stat (e.g. fumbles lost is
        # not the same quantity as fumbles recovered).
        mu_opp = float(np.nanmean(tr[opp].to_numpy(float)))
        own_rate = _shrunk_mean(tr[f"tm_S_{own}"].to_numpy(), W, k, mu)
        opp_rate = _shrunk_mean(tr[f"oh_S_{opp}"].to_numpy(), oW, k, mu_opp)
        f.league[f"dst_{name}"] = mu
        f.league[f"dst_{name}_opp"] = mu_opp
        f.vol_coef[f"dst_{name}"] = _ols(np.column_stack([own_rate, opp_rate, tr.opp_implied]), y).tolist()
    f.league["dst_td"] = float(tr.dst_td.mean())
    f.league["dst_safety"] = float(tr.def_safeties.mean())
    # Rare D/ST events; tolerate team tables built before these columns existed.
    f.league["dst_ff"] = float(tr["def_fumbles_forced"].mean()) if "def_fumbles_forced" in tr else 0.0
    f.league["dst_blk"] = float(tr["def_blocks"].mean()) if "def_blocks" in tr else 0.0
    return f


def predict_team(tf: pd.DataFrame, f: Fitted, p: Params) -> pd.DataFrame:
    d = team_volume_design(tf, f, p)
    base = np.column_stack([d["implied"], d["margin"]])
    out = tf[["game_id", "team", "opp", "season", "week", "implied", "opp_implied", "margin_line", "total_line",
              "qb_id"]].copy()
    out["implied_eff"] = d["implied"]
    out["proj_db"] = np.clip(_ols_pred(f.vol_coef["db"], np.column_stack([d["db"], base])), 20, 60)
    out["proj_car"] = np.clip(_ols_pred(f.vol_coef["car"], np.column_stack([d["car"], base])), 12, 45)
    out["proj_att"] = out.proj_db * (1 - d["sack_rate"])
    out["proj_fga"] = np.clip(_ols_pred(f.vol_coef["fga"], np.column_stack([d["fga"], d["implied"]])), 0.5, 4.5)
    out["proj_pata"] = np.clip(_ols_pred(f.vol_coef["pata"], d["implied"][:, None]), 0.3, 5)
    out["env"] = np.clip(d["implied"] / f.league["implied"], 0.4, 1.8)
    return out


# ---------------------------------------------------------------------------
# Opponent-vs-position funnel (which position a defense gives its fantasy points up to)
# ---------------------------------------------------------------------------

# A funnel factor is a ratio of shares, so it lives close to 1; clip it so one lopsided month cannot double or
# halve a projection.
FUNNEL_LO, FUNNEL_HI = 0.70, 1.35


def defense_vs_position(players: pd.DataFrame, teams: pd.DataFrame, p: Params) -> pd.DataFrame:
    """Positional funnel: how a defense splits the fantasy points it allows, relative to the league.

    The raw "points allowed to RBs" factor mostly measures how good the offences a defense faced were, which
    Vegas already prices into the implied total; dividing each position's factor by the same defense's overall
    factor leaves the part that is about how the unit is built (a run-stuffing front funnels its points to the
    pass catchers, and the other way round).
    """
    pts = players.assign(fp=players.pass_yds * .04 + players.pass_td * 4 - players.pass_int * 2
                         + (players.rush_yds + players.rec_yds) * .1 + (players.rush_td + players.rec_td) * 6
                         + players.rec * .5)
    allowed = pts[pts.position.isin(["QB", "RB", "WR", "TE"])].pivot_table(
        index=["game_id", "opp"], columns="position", values="fp", aggfunc="sum", fill_value=0).reset_index()
    allowed = allowed.rename(columns={"opp": "team"})
    t = teams[["game_id", "team", "season", "week", "played"]].merge(allowed, on=["game_id", "team"], how="left")
    t["tt"] = game_time_index(t.season, t.week, p.offseason_gap)
    t["valid"] = t.played & t.QB.notna()
    pos = ["QB", "RB", "WR", "TE"]
    t["ALL"] = t[pos].sum(axis=1, min_count=1)
    cols = pos + ["ALL"]
    t = t.sort_values(["team", "tt"]).reset_index(drop=True)
    ew = ew_prior(t, "team", "tt", cols, p.team_halflife * 1.5, "valid")
    W = ew.W.to_numpy()
    out = t[["game_id", "team"]].rename(columns={"team": "opp"}).copy()
    fac = {}
    tt = t.tt.to_numpy()
    for c in cols:
        own = np.where(W > 0, ew[f"S_{c}"].to_numpy() / np.where(W > 0, W, 1.0), np.nan)
        # League baseline as of this game: the average of what the defenses playing this week had allowed
        # going in. A full-sample mean would let a past week's projection see the games that came after it.
        base = pd.Series(own).groupby(tt).transform("mean").to_numpy()
        m = _shrunk_mean(ew[f"S_{c}"].to_numpy(), W, p.k_def_games, np.nan_to_num(base))
        fac[c] = np.where(base > 0, m / np.where(base > 0, base, 1.0), 1.0)
    out["dvp_all"] = fac["ALL"]
    for c in pos:
        out[f"dvp_{c}"] = np.clip(fac[c] / np.where(fac["ALL"] > 0, fac["ALL"], 1.0), FUNNEL_LO, FUNNEL_HI)
    return out


# ---------------------------------------------------------------------------
# Player-level features
# ---------------------------------------------------------------------------

PLAYER_SHARE_COLS = ["targets", "rush_att", "pass_att", "sacks", "team_att", "team_car", "team_db"]
PLAYER_EFF_COLS = ["targets", "rec", "rec_yds", "rec_td", "rush_att", "rush_yds", "rush_td", "pass_att", "pass_cmp",
                   "pass_yds", "pass_td", "pass_int", "fum_lost", "touches", "fg_att", "fg_made", "pat_att",
                   "pat_made", "team_att", "team_car",
                   # First two moments of the player's own past fantasy points -> past_sd (see predict_players).
                   "fp_hist", "fp_hist2"]


def player_features(rows: pd.DataFrame, teams: pd.DataFrame, p: Params) -> pd.DataFrame:
    """`rows` = historical player-games plus (optional) target rows with NaN stats and played=False."""
    r = rows.merge(teams[["game_id", "team", "team_att", "team_car", "team_db", "qb_id"]].rename(
        columns={"qb_id": "game_qb"}), on=["game_id", "team"], how="left")
    r["touches"] = r.rush_att + r.rec + r.pass_att
    # Half-PPR points this player actually scored, and their square: the exponentially weighted sums of the
    # two (taken over strictly earlier games, like every other feature) give his own scoring volatility.
    r["fp_hist"] = fantasy_points(r, VOL_SCORING)
    r["fp_hist2"] = r.fp_hist ** 2
    r["tt"] = game_time_index(r.season, r.week, p.offseason_gap)
    r = r.sort_values(["player_id", "tt"]).reset_index(drop=True)
    r["valid"] = r.played & r.team_att.notna()
    lam = p.qb_context_weight
    sh = ew_ctx(r, "player_id", "tt", PLAYER_SHARE_COLS, p.share_halflife, "valid", lam, "game_qb")
    ef = ew_ctx(r, "player_id", "tt", PLAYER_EFF_COLS, p.eff_halflife, "valid", lam, "game_qb")
    # Career games seen so far (no decay) -> how established the player is.
    r["n_prior"] = r.groupby("player_id").valid.cumsum() - r.valid.astype(int)
    return pd.concat([r, sh.add_prefix("sh_"), ef.add_prefix("ef_")], axis=1)


RATE_SPECS = {
    # name: (numerator, denominator, k-param)
    "catch": ("rec", "targets", "k_catch"),
    "ypt": ("rec_yds", "targets", "k_ypt"),
    "rec_td": ("rec_td", "targets", "k_rec_td"),
    "ypc": ("rush_yds", "rush_att", "k_ypc"),
    "rush_td": ("rush_td", "rush_att", "k_rush_td"),
    "cmp": ("pass_cmp", "pass_att", "k_cmp"),
    "ypa": ("pass_yds", "pass_att", "k_ypa"),
    "pass_td": ("pass_td", "pass_att", "k_pass_td"),
    "int": ("pass_int", "pass_att", "k_int"),
    "fum": ("fum_lost", "touches", "k_fum"),
    "fg_pct": ("fg_made", "fg_att", "k_fg_pct"),
}
SHARE_SPECS = {
    "tshare": ("targets", "team_att", "k_target_share"),
    "cshare": ("rush_att", "team_car", "k_carry_share"),
    "qshare": ("pass_att", "team_att", "k_qb_share"),
}
# Share of a team's pass attempts that each pass-catching position normally draws as targets. Engine.fit
# replaces these with the training split's own numbers; they are the fallback for a Fitted that predates them.
POS_TSHARE = {"WR": 0.58, "TE": 0.20, "RB": 0.18}
CATCHERS = ("WR", "TE", "RB")


def fit_player_priors(pf: pd.DataFrame, train_end: int, before_week: int | None = None) -> dict:
    """League rates by position, plus 'newcomer' shares for players with almost no history."""
    tr = pf[train_mask(pf, train_end, before_week) & pf.valid]
    pri = {}
    for pos, g in tr.groupby("position"):
        d = {}
        for name, (num, den, _) in RATE_SPECS.items():
            tot = g[den].sum()
            d[name] = float(g[num].sum() / tot) if tot > 0 else 0.0
        new = g[g.n_prior < 2]
        for name, (num, den, _) in SHARE_SPECS.items():
            src = new if len(new) > 50 else g
            d[name] = float(src[num].sum() / src[den].sum())
        # Typical *within-player* scoring variance at this position: the target `past_sd` shrinks toward it.
        # Pooling each player's own variance (rather than the spread of all rows) keeps the between-player
        # differences in average scoring out of the prior.
        v = g.groupby("player_id").fp_hist.agg(["var", "count"])
        v = v[(v["count"] >= 4) & v["var"].notna()]
        d["fp_var"] = float((v["var"] * (v["count"] - 1)).sum() / (v["count"] - 1).sum()) if len(v) else \
            float(g.fp_hist.var())
        pri[pos] = d
    # Kicker distance mix of made field goals.
    k = tr[tr.position == "K"]
    made = k[["fg_made_0_39", "fg_made_40_49", "fg_made_50p"]].sum()
    pri["K"]["fg_mix"] = (made / made.sum()).tolist()
    # Starting QBs: what a listed starter's share looks like.
    q = tr[(tr.position == "QB") & (tr.pass_att >= 15)]
    # Means (sum/sum), not medians: the median starter throws 100% of attempts, which would force every
    # listed starter to 1.0 and over-project passing volume ~3.5%.
    pri["QB"]["starter_qshare"] = float(q.pass_att.sum() / q.team_att.sum())
    pri["QB"]["starter_cshare"] = float(q.rush_att.sum() / q.team_car.sum())
    return pri


def _rates(pf: pd.DataFrame, pri: dict, p: Params) -> pd.DataFrame:
    """Shrunk rates. Efficiency: long memory -> positional prior.
    Shares (two levels): recent share -> the player's own long-run share -> newcomer prior, so an established
    starter is anchored to his own role rather than dragged toward a depth player's."""
    out = pd.DataFrame(index=pf.index)
    pos = pf.position.to_numpy()

    def col(c):
        return pf[c].to_numpy() if c in pf else np.zeros(len(pf))

    for name, (num, den, kname) in RATE_SPECS.items():
        k = getattr(p, kname)
        prior = np.array([pri.get(x, {}).get(name, 0.0) for x in pos])
        out[name] = (col(f"ef_S_{num}") + k * prior) / (col(f"ef_S_{den}") + k)
    for name, (num, den, kname) in SHARE_SPECS.items():
        k = getattr(p, kname)
        prior = np.array([pri.get(x, {}).get(name, 0.0) for x in pos])
        num_long, den_long = (col("ef_S_pass_att"), col("ef_S_team_att")) if name == "qshare" else \
            (col(f"ef_S_{num}"), col(f"ef_S_{den}"))
        long = (num_long + k * prior) / (den_long + k)
        out[name] = (col(f"sh_S_{num}") + k * long) / (col(f"sh_S_{den}") + k)
    return out


def _two_level_share(pf: pd.DataFrame, name: str, prior: float, p: Params) -> np.ndarray:
    num, den, kname = SHARE_SPECS[name]
    k = getattr(p, kname)
    long = (pf[f"ef_S_{num}"].to_numpy() + k * prior) / (pf[f"ef_S_{den}"].to_numpy() + k)
    return (pf[f"sh_S_{num}"].to_numpy() + k * long) / (pf[f"sh_S_{den}"].to_numpy() + k)


def predict_players(pf: pd.DataFrame, tp: pd.DataFrame, dvp: pd.DataFrame | None, f: Fitted,
                    p: Params) -> pd.DataFrame:
    """Turn player feature rows into projected stat lines."""
    pri = f.priors
    x = pf.merge(tp.drop(columns=["season", "week"]), on=["game_id", "team"], how="left", suffixes=("", "_tm"))
    if "opp_tm" in x:
        x["opp"] = x["opp"].fillna(x.pop("opp_tm"))
    if dvp is not None and p.def_weight:
        x = x.merge(dvp, on=["game_id", "opp"], how="left")
    r = _rates(x, pri, p)
    pos = x.position.to_numpy()
    is_qb = pos == "QB"

    # Listed starting QB gets a starter's share; other QBs get a mop-up share.
    starter = is_qb & (x.player_id.to_numpy() == x.qb_id.astype(object).to_numpy())
    known_qb = x.qb_id.notna().to_numpy()
    qp = pri["QB"]
    if starter.any():
        # A starter's rushing role shrinks toward a typical *starter*, not toward a typical backup.
        r.loc[starter, "cshare"] = _two_level_share(x[starter], "cshare", qp["starter_cshare"], p)
        # Passing share: shrink toward a typical starter's, floored so a promoted backup (whose history is
        # mop-up duty) still gets a starter's workload.
        r.loc[starter, "qshare"] = np.clip(_two_level_share(x[starter], "qshare", qp["starter_qshare"], p),
                                           0.9, 1.0)
    backup = is_qb & known_qb & ~starter
    r.loc[backup, "qshare"] = np.minimum(r.loc[backup, "qshare"], 0.02)
    r.loc[backup, "cshare"] = r.loc[backup, "cshare"] * 0.1
    r.loc[~is_qb, "qshare"] = 0.0

    # Probability each player actually suits up. Backtest rows are players who did play (1.0); live rows carry
    # a recent-appearance rate so 53-man depth charts do not dilute real roles (see live.appearance_rates).
    w = x.p_play.fillna(1.0).to_numpy() if "p_play" in x else np.ones(len(x))
    w = np.where(starter, 1.0, w)
    # Chance a Questionable player is available at all (live rows). His own line stays the if-he-plays number
    # -- live.project_week discounts it afterwards -- but team totals only count him `avail` of the time, and he
    # is not eligible for a vacated-volume boost: nobody absorbs the volume of his own absence.
    avail = pd.to_numeric(x.p_avail, errors="coerce").fillna(1.0).to_numpy(float) if "p_avail" in x else \
        np.ones(len(x))
    w_team = w * avail
    boost_ok = avail >= 0.999

    # Team-wide consistency. Over 100% (double counting) is always scaled down; under the league norm
    # (volume vacated by players who are not playing) is redistributed with strength `share_norm`.
    # Sums are participation-weighted: a depth player who plays 1 game in 4 claims a quarter of his share.
    key = (x.game_id.astype(str) + "|" + x.team.astype(str)).to_numpy()
    lg = f.league
    tgt_norm, car_norm = lg.get("tgt_per_att", 0.95), lg.get("car_cover", 1.0)

    def team_sum(v):
        return pd.Series(v).groupby(key).transform("sum").to_numpy(float)

    # Over the norm is always double counting, at every position, including passing share.
    if p.share_cap:
        for col, norm in [("tshare", tgt_norm), ("cshare", car_norm), ("qshare", 1.0)]:
            tot = team_sum(r[col].to_numpy(float) * w_team)
            ratio = np.where(tot > 0, norm / np.where(tot > 0, tot, 1.0), 1.0)
            r[col] = r[col].to_numpy() * np.minimum(ratio, 1.0)
    # Passing share is never redistributed upward: a starter's missing ~3% is the chance he is hurt or benched
    # mid-game, not volume that someone else in the projection will absorb.

    # Vacated carries go to the backs behind the man who is out, not to the quarterback or the slot receiver.
    cs = r.cshare.to_numpy(float)
    tot_car = team_sum(cs * w_team)
    vac_car = car_norm - tot_car
    rb_ok = (pos == "RB") & boost_ok
    tot_rb = team_sum(cs * w_team * rb_ok)
    new = cs.copy()
    hit = (vac_car > 0) & (tot_rb > 0) & rb_ok
    up = np.minimum((tot_rb + vac_car) / np.where(tot_rb > 0, tot_rb, 1.0), p.rb_vac_cap) ** p.share_norm
    new[hit] = np.minimum(cs * up, np.maximum(cs, p.rb_cshare_cap))[hit]
    # No active back at all (a whole room ruled out): fall back to scaling the offence as a whole.
    none = (vac_car > 0) & (tot_rb <= 0) & boost_ok
    up = np.minimum(car_norm / np.where(tot_car > 0, tot_car, 1.0), 1.5) ** p.share_norm
    new[none] = (cs * up)[none]
    r["cshare"] = new

    # Vacated targets: each position room replenishes most of its own shortfall first (a WR1 out means more
    # work for the other receivers, not for the tight end), then whatever is still missing spills over.
    ts = r.tshare.to_numpy(float)
    catcher = np.isin(pos, CATCHERS) & boost_ok
    pos_norm = lg.get("pos_tshare", POS_TSHARE)
    vac_tgt = tgt_norm - team_sum(ts * w_team)
    want = {c: p.pos_tgt_keep * np.maximum(0.0, pos_norm.get(c, POS_TSHARE[c])
                                          - team_sum(ts * w_team * (pos == c))) for c in CATCHERS}
    total_want = sum(want.values())
    # Never hand out more than the team actually vacated.
    scale = np.where(total_want > 0, np.minimum(1.0, np.maximum(vac_tgt, 0.0)
                                                / np.where(total_want > 0, total_want, 1.0)), 0.0)
    new = ts.copy()
    ind_cap = np.maximum(ts, p.tshare_cap)
    for c in CATCHERS:
        grp = (pos == c) & catcher
        base = team_sum(ts * w_team * grp)
        hit = (vac_tgt > 0) & (base > 0) & grp
        up = np.minimum((base + want[c] * scale) / np.where(base > 0, base, 1.0), p.pos_tgt_cap) ** p.share_norm
        new[hit] = np.minimum(ts * up, ind_cap)[hit]
    left = tgt_norm - team_sum(new * w_team)
    base = team_sum(new * w_team * catcher)
    hit = (left > 0) & (base > 0) & catcher
    up = np.minimum((base + left) / np.where(base > 0, base, 1.0), p.team_tgt_cap) ** p.share_norm
    new[hit] = np.minimum(new * up, ind_cap)[hit]
    r["tshare"] = new

    envT = x.env.to_numpy() ** p.td_env_exp
    envY = x.env.to_numpy() ** p.yd_env_exp
    dfac = {c: np.ones(len(x)) for c in ["QB", "RB", "WR", "TE"]}
    if dvp is not None and p.def_weight:
        for c in dfac:
            dfac[c] = np.nan_to_num(x[f"dvp_{c}"].to_numpy(), nan=1.0) ** p.def_weight
    dpos = np.select([pos == c for c in dfac], [dfac[c] for c in dfac], 1.0)

    out = x[["player_id", "name", "position", "team", "opp", "season", "week", "game_id", "n_prior",
             "implied", "margin_line", "total_line"]].copy()
    att, car = x.proj_att.to_numpy(), x.proj_car.to_numpy()
    out["pass_att"] = att * r.qshare
    out["pass_cmp"] = out.pass_att * r.cmp
    out["pass_yds"] = out.pass_att * r.ypa * envY * dpos
    out["pass_td"] = out.pass_att * r.pass_td * envT * dpos
    out["pass_int"] = out.pass_att * r.int
    out["rush_att"] = car * r.cshare
    out["rush_yds"] = out.rush_att * r.ypc * envY * dpos
    out["rush_td"] = out.rush_att * r.rush_td * envT * dpos
    out["targets"] = att * r.tshare * (~is_qb)
    out["rec"] = out.targets * r.catch
    out["rec_yds"] = out.targets * r.ypt * envY * dpos
    out["rec_td"] = out.targets * r.rec_td * envT * dpos
    out["fum_lost"] = (out.rush_att + out.rec + out.pass_att) * r.fum
    for c in ["tshare", "cshare", "qshare"]:
        out[c] = r[c].to_numpy()

    # Kickers
    k = pos == "K"
    if k.any():
        fga = x.proj_fga.to_numpy() * k
        made = fga * r.fg_pct.to_numpy()
        mix = pri["K"]["fg_mix"]
        out["fg_att"] = fga
        out["fg_made"] = made
        out["fg_made_0_39"] = made * mix[0]
        out["fg_made_40_49"] = made * mix[1]
        out["fg_made_50p"] = made * mix[2]
        out["pat_att"] = x.proj_pata.to_numpy() * k
        out["pat_made"] = out.pat_att * f.league["pat_pct"]
        for c in ["pass_att", "pass_cmp", "pass_yds", "pass_td", "pass_int", "rush_att", "rush_yds", "rush_td",
                  "targets", "rec", "rec_yds", "rec_td", "fum_lost"]:
            out.loc[k, c] = 0.0
    out = out.fillna({c: 0.0 for c in out.columns if out[c].dtype.kind == "f" and c not in
                      ("implied", "margin_line", "total_line")})

    # --- spread features, for VarianceModel (see variance.VOL_COLS) ---------------------------------
    # Player scoring volatility, as of this game. Exponentially weighted SD of his own past half-PPR points
    # (strictly earlier played games only), shrunk toward the positional within-player variance with
    # `k_vol` pseudo-games, so a four-game sample does not claim a precise spread.
    nw = x.ef_W.to_numpy(float)
    m1 = x.ef_S_fp_hist.to_numpy(float) / np.where(nw > 0, nw, 1.0)
    m2 = x.ef_S_fp_hist2.to_numpy(float) / np.where(nw > 0, nw, 1.0)
    prior_var = np.array([pri.get(q, {}).get("fp_var", 36.0) for q in pos])
    out["past_sd"] = np.sqrt((nw * np.clip(m2 - m1 ** 2, 0.0, None) + p.k_vol * prior_var) / (nw + p.k_vol))
    # How much of the projection is touchdown points. A 12-point line made of yardage is a far steadier week
    # than the same line made of a touchdown: TDs are the lumpiest part of a stat line. Scaling by `w` cancels
    # in the ratio, so this is computed before expected value is taken.
    td_pts = out.pass_td.to_numpy() * VOL_SCORING.pass_td + \
        (out.rush_td.to_numpy() + out.rec_td.to_numpy()) * VOL_SCORING.rush_td
    out["td_share"] = np.clip(td_pts / np.maximum(fantasy_points(out, VOL_SCORING), 1.0), 0.0, 1.5)
    # Expected value = P(plays) x line-if-plays. Shares stay conditional on playing (what a manager reads).
    stat_cols = [c for c in COUNT_STATS if c in out]
    out[stat_cols] = out[stat_cols].to_numpy() * w[:, None]
    out["p_play"] = w
    return out


COUNT_STATS = ["pass_att", "pass_cmp", "pass_yds", "pass_td", "pass_int", "rush_att", "rush_yds", "rush_td",
               "targets", "rec", "rec_yds", "rec_td", "fum_lost", "fg_att", "fg_made", "fg_made_0_39",
               "fg_made_40_49", "fg_made_50p", "pat_att", "pat_made"]


def predict_dst(tf: pd.DataFrame, f: Fitted) -> pd.DataFrame:
    """D/ST projections. Points allowed = opponent's Vegas implied total."""
    k = 6.0
    W, oW = tf.tm_W.to_numpy(), tf.oh_W.to_numpy()
    out = tf[["game_id", "team", "opp", "season", "week", "implied", "margin_line", "total_line"]].copy()
    out["player_id"] = "DST_" + tf.team
    out["name"] = tf.team + " D/ST"
    out["position"] = "DST"
    out["n_prior"] = tf.tm_W
    opp_imp = tf.opp_implied.fillna(f.league["pts"]).to_numpy()
    for name, own, opp in [("sacks", "def_sacks", "team_sacks"), ("int", "def_interceptions", "passing_interceptions"),
                           ("fum", "fumble_recovery_opp", "team_fum_lost")]:
        mu = f.league[f"dst_{name}"]
        own_rate = _shrunk_mean(tf[f"tm_S_{own}"].to_numpy(), W, k, mu)
        opp_rate = _shrunk_mean(np.nan_to_num(tf[f"oh_S_{opp}"].to_numpy()), np.nan_to_num(oW), k,
                                f.league.get(f"dst_{name}_opp", mu))
        out[{"sacks": "dst_sacks", "int": "dst_int", "fum": "dst_fum_rec"}[name]] = np.clip(
            _ols_pred(f.vol_coef[f"dst_{name}"], np.column_stack([own_rate, opp_rate, opp_imp])), 0, None)
    turnovers = out.dst_int + out.dst_fum_rec
    lg_to = f.league["dst_int"] + f.league["dst_fum"]
    out["dst_td"] = f.league["dst_td"] * (turnovers / lg_to)
    out["dst_safety"] = f.league["dst_safety"]
    # Rare events: league rates (forced fumbles move with the turnover environment, blocks don't).
    out["dst_ff"] = f.league.get("dst_ff", 0.0) * (turnovers / lg_to)
    out["dst_blk"] = f.league.get("dst_blk", 0.0)
    out["points_allowed"] = opp_imp
    return out


ACTUAL_DST_COLS = {"def_sacks": "dst_sacks", "def_interceptions": "dst_int", "fumble_recovery_opp": "dst_fum_rec",
                   "dst_td": "dst_td", "def_safeties": "dst_safety", "def_fumbles_forced": "dst_ff",
                   "def_blocks": "dst_blk", "opp_pts": "points_allowed"}


def actual_dst(tf: pd.DataFrame) -> pd.DataFrame:
    a = tf[tf.valid].reindex(columns=["game_id", "team"] + list(ACTUAL_DST_COLS)).rename(columns=ACTUAL_DST_COLS)
    a["player_id"] = "DST_" + a.team
    a["position"] = "DST"
    return a.drop(columns="team")


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------

class Engine:
    """Holds features for one Params setting; fit/predict can then be repeated for different train cutoffs."""

    def __init__(self, players: pd.DataFrame, teams: pd.DataFrame, params: Params,
                 target_rows: pd.DataFrame | None = None):
        self.p = params
        hist = players.assign(played=True)
        rows = hist if target_rows is None else pd.concat([hist, target_rows.assign(played=False)],
                                                         ignore_index=True)
        self.tf = team_features(teams, params)
        self.pf = player_features(rows, teams, params)
        self.dvp = defense_vs_position(players, teams, params) if params.def_weight else None

    def fit(self, train_end: int, before_week: int | None = None) -> Fitted:
        """Learn from seasons through `train_end`; `before_week` additionally cuts season `train_end` off
        before that week (see `train_mask`), which is what an in-season projection must do."""
        f = fit_team_models(self.tf, train_end, self.p, before_week)
        f.priors = fit_player_priors(self.pf, train_end, before_week)
        # How much team volume the tracked players normally account for.
        tr = self.pf[train_mask(self.pf, train_end, before_week) & self.pf.valid
                     & self.pf.position.isin(["QB", "RB", "WR", "TE"])]
        tg = tr.drop_duplicates(["game_id", "team"])
        f.league["tgt_per_att"] = float(tr.targets.sum() / tg.team_att.sum())
        f.league["car_cover"] = float(tr.rush_att.sum() / tg.team_car.sum())
        # ... and how those targets split between the pass-catching positions, so vacated targets can be
        # replenished inside the room they came from (see predict_players).
        att = float(tg.team_att.sum())
        norms = {}
        for c, fallback in POS_TSHARE.items():
            got = float(tr.targets[tr.position == c].sum())
            norms[c] = got / att if att > 0 and got > 0 else fallback
        f.league["pos_tshare"] = norms
        return f

    def predict(self, f: Fitted, mask_players=None, mask_teams=None) -> pd.DataFrame:
        tf = self.tf if mask_teams is None else self.tf[mask_teams(self.tf)]
        pf = self.pf if mask_players is None else self.pf[mask_players(self.pf)]
        tp = predict_team(tf, f, self.p)
        pl = predict_players(pf, tp, self.dvp, f, self.p)
        dst = predict_dst(tf, f)
        return pd.concat([pl, dst], ignore_index=True)
