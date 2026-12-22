"""NBA Layer 1: per-GAME stat-line distribution for every player, sampleable and correlated. Validated in research
(walk-forward, 2022-23 to 2026-27: about 3.5-4 percent lower RMSE than the fair trailing-10 baseline; see
docs/METHODOLOGY.md "Basketball").

Pipeline for one player-game (everything is a function of games BEFORE it):
  1. pre-game state: exponentially weighted sums (per played game) of minutes and each counting stat, plus play /
     miss counters and team rest, built in ONE sequential pass with the state recorded BEFORE the row updates it.
  2. P(play): logistic on recent availability, minutes, starter share, back-to-back, current absence streak.
     `p_play_override` injects injury news (Sleeper injury_status, see ffproj.nba.data.injury_p_play).
  3. minutes | play: ridge on short / mid / long minute averages + role / rest / return flags; empirical residual
     pools by predicted-minutes bucket supply the noise (heteroscedastic, fat tails, blowouts).
  4. per-minute rates: own EWM rate shrunk toward a position prior (K = 60 pseudo-minutes; shooting percentages
     with 100 pseudo-attempts).
  5. sampler "P" (the recommended default; the research code also had a resampler "R" that under-covers tails):
     attempts / rebounds / ... ~ Poisson(rate * minutes * Gamma) with a Gaussian copula on the Gamma latents
     (reproduces the stat correlations to ~0.02), makes ~ Binomial(attempts, shrunk pct), and one shared
     lognormal "hot night" factor (sd 0.15) per game. Draw k of every (player, game) is an independent world.

Fitting needs the whole history (about a minute); `load_fit` caches the fitted parameters in data_cache/ so
startup does not pay for it, and projecting only needs the last two seasons of state.
Two things tie a week together rather than a single game: availability persists inside the week (a player who
sits Monday is likelier to sit Wednesday - a 2-state Markov step per game that keeps each game's marginal p_play,
`fit_persistence` / `sim_play`), and sidelined TEAMMATES hand their minutes and shot volume to whoever is left
(`vacated`, the VAC_FEATS of the minutes ridge and Params.vac_beta on the counting-stat rates).
Game context (docs/METHODOLOGY.md 14.6): an early-season term in the minutes / availability models (stale prior-
season minutes), per game and sim one shared margin and pace draw (starters' minutes in blowouts, both teams'
production) driven by the teams' scoring form, and the opponent's points allowed scaling each counting-stat rate.
Known limits: no tf / ff (technicals, flagrants) data; 40+/50+ tails are about +-20%; team totals are slightly
over-dispersed.
"""
from __future__ import annotations

import pickle
import time
from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from scipy.stats import gamma as gamma_dist
from scipy.stats import norm
from sklearn.linear_model import LogisticRegression

from ..config import CACHE_DIR
from . import data as D
from .calendar import nba_team
from .scoring import NbaScoring

# Sample layout (last axis of samples[row, sim, stat]).
STATS = ["min", "pts", "reb", "ast", "stl", "blk", "tov", "tpm", "fgm", "fga", "ftm", "fta"]
S_IDX = {s: i for i, s in enumerate(STATS)}

# columns of the rate state (EWM sums at the rate half-life); order matters
RATE_COLS = ["min", "fga", "fgm", "tpa", "tpm", "fta", "ftm", "reb", "ast", "stl", "blk", "tov"]
RAW = {"min": "minutes", "fga": "field_goals_attempted", "fgm": "field_goals_made",
       "tpa": "three_point_field_goals_attempted", "tpm": "three_point_field_goals_made",
       "fta": "free_throws_attempted", "ftm": "free_throws_made", "reb": "rebounds", "ast": "assists",
       "stl": "steals", "blk": "blocks", "tov": "turnovers"}
HL_MIN = (4.0, 12.0, 40.0)   # minutes averages, in played games
HL_START = 6.0
HL_PLAY = (6.0, 20.0)        # availability, in rostered games
LATENT = ["fga", "tpa", "fta", "reb", "ast", "stl", "blk", "tov"]   # copula dimensions
SCORING_VOL = ("fga", "tpa", "fta")
POS = {"G": "G", "PG": "G", "SG": "G", "F": "F", "SF": "F", "PF": "F", "C": "C"}
VAC_FEATS = ["vac", "vac_m"]      # minutes vacated by sidelined teammates (see `vacated`)
MIN_FEATS = (["m0", "m1", "m2", "st", "b2b", "rest2", "home", "miss_short", "miss_long", "back1", "back2",
              "early", "early_m"] + VAC_FEATS)
CM_FLAGS = ("cm1", "cm2", "cm3", "cm47", "cm8", "cm20")      # current absence streak: 1, 2, 3, 4-7, 8+, 20+ games
PLAY_FEATS = (["pe6", "pe20", "m1", "st", "b2b", "rest2", "lcm", "back1", "early"]
              + list(CM_FLAGS) + ["srl", "b2b_m", "b2b_ok", "late"]
              + [c + "_m" for c in CM_FLAGS] + [c + "_p" for c in CM_FLAGS])
LATE_GAMES = 65              # team games played: the stretch where stars sit (rest, tanking, nursing)
EARLY_TAU = 6.0              # team games; early = exp(-games played this season / tau), see build_state
BLOW_FEATS = ["bw", "bw_m", "bl", "bl_m"]   # blowout terms of the minutes model (realised margin in training)
MODEL_VER = 4                # bump when Params / feature layout changes: older cached fits are refitted
VAC_THRESH = 0.15            # live: a teammate at or below this P(play) counts as out for the vacated features
VAC_SCALE = 10.0             # vacated minutes / FGA enter the models in units of 10
VAC_USAGE = False            # the vacated-FGA multiplier on the counting-stat rates. OFF: the walk-forward
                             # (research/nba/upgrade_eval.py) rejected it - the extra volume is already in the
                             # minutes the vacated-minutes term adds, so it double counts (+0.46 fantasy points of
                             # bias, RMSE 7.98 -> 8.01). Kept as a switch so the experiment is reproducible.
WEEK0 = "2018-01-01"         # a Monday: the anchor of the Mon-Sun week numbering (see `week_no`)
HL_TEAM = 20.0               # half-life (team games) of the points-for / points-against form
SD_MARGIN = 13.4             # sd of (final margin - line); research/nba2/games.py (8,500 games, 2019-20..2026-27)
SD_PACE = 0.04               # sd of the shared per-game log production factor (loading 0.51 x sd(log total/line) 0.078)
HFA = 1.5                    # home edge (points) in the team-rating fallback for a missing line
MIN_EDGES = np.array([10, 16, 22, 28, 34])
K_PRIOR, HL_RATE = 60.0, 25.0
FIT_TTL_DAYS = 7             # refit weekly: coefficients barely move inside a week
STATE_SEASONS = 2            # seasons of history the projection-time state pass needs (current + previous)


# ---------------------------------------------------------------------------------------------- fantasy points

def fantasy(x: np.ndarray, s: NbaScoring) -> np.ndarray:
    """Fantasy points from samples[..., stat] under an NbaScoring (cumulative dd/td and 40p/50p bonuses; tf / ff
    have no data and are ignored). dd/td use pts, reb, ast, stl, blk at 10+."""
    c = {k: x[..., i].astype(np.float32) for k, i in S_IDX.items()}
    n10 = sum((c[k] >= 10).astype(np.int8) for k in ("pts", "reb", "ast", "stl", "blk"))
    pts = c["pts"]
    return (s.pts * pts + s.reb * c["reb"] + s.ast * c["ast"] + s.stl * c["stl"] + s.blk * c["blk"]
            + s.tov * c["tov"] + s.tpm * c["tpm"] + s.fgm * c["fgm"] + s.fga * c["fga"]
            + s.fgmi * (c["fga"] - c["fgm"]) + s.ftm * c["ftm"] + s.fta * c["fta"]
            + s.ftmi * (c["fta"] - c["ftm"]) + s.dd * (n10 >= 2) + s.td * (n10 >= 3) + s.qd * (n10 >= 4)
            + s.bonus_40p * (pts >= 40) + s.bonus_50p * (pts >= 50)).astype(np.float32)


def event_probs(x: np.ndarray) -> dict:
    """P(DD), P(TD), P(40+), P(50+) from samples[..., sim, stat]."""
    pts, reb, ast, stl, blk = (x[..., S_IDX[k]] for k in ("pts", "reb", "ast", "stl", "blk"))
    n10 = (pts >= 10).astype(np.int8) + (reb >= 10) + (ast >= 10) + (stl >= 10) + (blk >= 10)
    return {"dd": (n10 >= 2).mean(-1), "td": (n10 >= 3).mean(-1), "p40": (pts >= 40).mean(-1),
            "p50": (pts >= 50).mean(-1)}


# ------------------------------------------------------------------------------------------- state / features

def build_state(box: pd.DataFrame, tg: pd.DataFrame, hl_rate: float = HL_RATE, tail: int = 0) -> pd.DataFrame:
    """Sorted per-(player, game) frame with PRE-game features. Rows whose `played` is NaN are upcoming games: they
    get the player's latest state and schedule-derived rest, nothing else. Team games a player sat out WITHOUT a
    box row become DNP rows first (`D.fill_absences`; `tail` = fitting-time extension past his last row)."""
    df = D.fill_absences(box[box["season_type"] == 2], tg, tail).copy()
    t2 = tg.sort_values(["team_id", "game_date_time"]).copy()
    t2["gs"] = t2.groupby(["team_id", "season"]).cumcount().astype(float)     # team games already played this season
    df = df.merge(t2[["game_id", "team_id", "rest_days", "b2b", "home", "gs"]], on=["game_id", "team_id"], how="left")
    df = df.sort_values(["athlete_id", "game_date_time"]).reset_index(drop=True)
    df = team_form(df)
    n = len(df)
    known = df["played"].notna().to_numpy()
    played = df["played"].fillna(False).to_numpy().astype(bool)
    aid = df["athlete_id"].to_numpy()
    ssn = df["season"].to_numpy()
    start = df["starter"].fillna(False).to_numpy().astype(float)
    X = np.zeros((n, len(RATE_COLS)))
    for j, c in enumerate(RATE_COLS):
        X[:, j] = df[RAW[c]].fillna(0).to_numpy()
    nr = len(RATE_COLS)
    # state layout: rate sums (nr) + rate weight + minute sums at 3 half-lives (+3 weights) + starter sum + weight
    C = nr + 1 + 6 + 2
    dec = np.empty(C)
    dec[:nr + 1] = 0.5 ** (1 / hl_rate)
    for k, h in enumerate(HL_MIN):
        dec[nr + 1 + 2 * k: nr + 3 + 2 * k] = 0.5 ** (1 / h)
    dec[nr + 7: nr + 9] = 0.5 ** (1 / HL_START)
    F = np.zeros((n, C))          # pre-game state
    PF = np.zeros((n, 4))         # pe6, pe20, consecutive missed, consecutive played (cap)
    a6, a20 = 1 - 0.5 ** (1 / HL_PLAY[0]), 1 - 0.5 ** (1 / HL_PLAY[1])
    cur, cs = None, None
    S = np.zeros(C)
    pe6 = pe20 = 0.85
    cm, sr = 0, 5
    for i in range(n):
        if aid[i] != cur:
            cur, S, pe6, pe20, cs = aid[i], np.zeros(C), 0.85, 0.85, None
        if ssn[i] != cs:
            cs, cm, sr = ssn[i], 0, 5
        F[i] = S
        PF[i] = (pe6, pe20, cm, sr)
        if not known[i]:
            continue
        p = played[i]
        pe6 += a6 * (p - pe6)
        pe20 += a20 * (p - pe20)
        if p:
            x = np.empty(C)
            x[:nr] = X[i]
            x[nr] = 1.0
            m = X[i, 0]
            for k in range(3):
                x[nr + 1 + 2 * k] = m
                x[nr + 2 + 2 * k] = 1.0
            x[nr + 7] = start[i]
            x[nr + 8] = 1.0
            S = S * dec + x
            cm, sr = 0, min(sr + 1, 20)
        else:
            cm, sr = cm + 1, 0
    for j, c in enumerate(RATE_COLS):
        df["S_" + c] = F[:, j]
    df["W_rate"] = F[:, nr]
    for k, h in enumerate(HL_MIN):
        df[f"Sm{k}"] = F[:, nr + 1 + 2 * k]
        df[f"Wm{k}"] = F[:, nr + 2 + 2 * k]
    df["Ss"], df["Ws"] = F[:, nr + 7], F[:, nr + 8]
    df["pe6"], df["pe20"], df["cm"], df["sr"] = PF.T
    df["n_played"] = F[:, nr + 2 + 2 * 2]          # long-half-life weight ~ effective prior games
    df["pos"] = df["athlete_position_abbreviation"].map(POS).fillna("F")
    for k, cpc in enumerate((1.0, 2.0, 3.0)):     # pseudo-count shrink toward 12 minutes for no-history players
        df[f"m{k}"] = (df[f"Sm{k}"] + cpc * 12.0) / (df[f"Wm{k}"] + cpc)
    df["st"] = (df["Ss"] + 1.0 * 0.2) / (df["Ws"] + 1.0)
    df["rest2"] = (df["rest_days"] >= 2).astype(float)
    df["home"] = df["home"].astype(float)
    df["early"] = np.exp(-df["gs"].fillna(60.0) / EARLY_TAU)
    df["early_m"] = df["early"] * (df["m1"] - 24.0)
    df["wk"] = week_no(df["game_date"])
    derive_absence(df)
    vacated(df)
    df["bw_m"] = df["bw"] * (df["m1"] - 24.0) / 10.0
    df["bl_m"] = df["bl"] * (df["m1"] - 24.0) / 10.0
    return df


def week_no(dates) -> np.ndarray:
    """Monday-anchored week number of a date column: the fantasy week a game belongs to (WEEK0 is a Monday)."""
    d = pd.to_datetime(dates).dt.normalize()
    return ((d - pd.Timestamp(WEEK0)).dt.days // 7).to_numpy()


def vacated(df: pd.DataFrame, out: np.ndarray | None = None) -> pd.DataFrame:
    """In place: the volume a player's SIDELINED TEAMMATES leave behind in this team game.

    `vac` is the sum of those teammates' exponentially weighted minutes per game in units of VAC_SCALE (a minutes-
    model feature), `vac_m` the same crossed with the player's own minutes level, `vac_fga` their FGA per game in
    the same units (the counting-stat rate multiplier, see Params.vac_beta). Everything here is pre-game: a
    teammate's average comes from HIS state before this game, no realised stat of anyone's is read, and the player
    himself is always excluded from his own team's sum, so a row never sees its own availability. `out` is the
    sidelined mask, by default the rows that did not play (backtest); project_games passes p_play <= VAC_THRESH."""
    sm, wm = df["Sm1"].to_numpy(), df["Wm1"].to_numpy()
    mv = np.where(wm > 0, sm / np.maximum(wm, 1e-9), 0.0)        # EW minutes per played game, unshrunk: a player
    s_min = df["S_min"].to_numpy()                               # with no history vacates nothing
    fv = np.where(s_min > 0, df["S_fga"].to_numpy() / np.maximum(s_min, 1e-9), 0.0) * mv
    if out is None:
        out = (df["played"] == False).to_numpy()                 # noqa: E712
    o = np.asarray(out, dtype=float)
    key, uniq = pd.factorize(df["game_id"].astype(str) + "|" + df["team_id"].astype(str))
    n = len(uniq)
    df["vac"] = (np.bincount(key, weights=mv * o, minlength=n)[key] - mv * o) / VAC_SCALE
    df["vac_fga"] = (np.bincount(key, weights=fv * o, minlength=n)[key] - fv * o) / VAC_SCALE
    df["vac_m"] = df["vac"].to_numpy() * (df["m1"].to_numpy() - 24.0) / 10.0
    return df


def derive_absence(df: pd.DataFrame) -> pd.DataFrame:
    """In place: every column derived from the absence streak `cm`, the played streak `sr`, `pe20`, the minutes
    level and the schedule (b2b, games played). One function so build_state and apply_absence (live: games missed
    after the last box row) produce the same features. The streak enters as flags with a minutes and an
    availability interaction because a one-game absence, a stretch and a season-long one behave differently, and a
    rotation star out for a game is likelier to be back than a fringe player (research/pp)."""
    cm, sr = df["cm"].to_numpy(), df["sr"].to_numpy()
    mc = ((df["m1"] - 24.0) / 10.0).to_numpy()
    df["miss_short"] = ((cm >= 1) & (cm <= 3)).astype(float)
    df["miss_long"] = (cm >= 4).astype(float)
    df["back1"] = ((cm == 0) & (sr == 1)).astype(float)
    df["back2"] = ((cm == 0) & (sr == 2)).astype(float)
    df["lcm"] = np.log1p(cm)
    flags = {"cm1": cm == 1, "cm2": cm == 2, "cm3": cm == 3, "cm47": (cm >= 4) & (cm <= 7), "cm8": cm >= 8,
             "cm20": cm >= 20}
    for k, f in flags.items():
        f = f.astype(float)
        df[k], df[k + "_m"], df[k + "_p"] = f, f * mc, f * df["pe20"].to_numpy()
    df["srl"] = np.log1p(sr)
    df["b2b_m"] = df["b2b"].to_numpy() * mc
    df["b2b_ok"] = df["b2b"].to_numpy() * (cm == 0)
    df["late"] = (df["gs"].fillna(0.0).to_numpy() >= LATE_GAMES) * mc
    return df


def team_form(df: pd.DataFrame) -> pd.DataFrame:
    """Add team scoring form and the realised blowout terms to a (player, game) frame.

    t_pf / t_pa: the player's team's points for / against, exponentially weighted over its previous games (half-life
    HL_TEAM, carried across seasons); o_pf / o_pa the same for the opponent; lg the league average points per team
    game at that time; opp_def = log(o_pa / lg), > 0 against a leaky defence. All are as of BEFORE the game (an
    upcoming game gets the latest form). bw / bl: how far the team's final margin went past +10 / -10 in units of
    10 points (0 for games not played yet): training-only regressors of the minutes model, since a blowout
    sits the starters of BOTH teams."""
    pl = df[df["played"] == True]  # noqa: E712
    pf = pl.groupby(["game_id", "team_id"]).agg(pf=("points", "sum"), t=("game_date_time", "first")).reset_index()
    opp = pf[["game_id", "team_id", "pf"]].rename(columns={"team_id": "opp", "pf": "pa"})
    tg = pf.merge(opp, on="game_id")
    tg = tg[tg["team_id"] != tg["opp"]].sort_values(["team_id", "t"])
    g = tg.groupby("team_id")
    tg["pf_post"] = g["pf"].transform(lambda x: x.ewm(halflife=HL_TEAM, min_periods=3).mean())
    tg["pa_post"] = g["pa"].transform(lambda x: x.ewm(halflife=HL_TEAM, min_periods=3).mean())
    lg = tg.sort_values("t")[["t", "pf"]].copy()
    lg["lg"] = lg["pf"].ewm(halflife=900).mean()
    tg = tg.sort_values("t")
    key = df[["team_id", "opponent_team_id", "game_date_time"]].copy()
    key["i"] = np.arange(len(key))
    key = key.sort_values("game_date_time")
    for side, col in (("t", "team_id"), ("o", "opponent_team_id")):
        r = tg[["team_id", "t", "pf_post", "pa_post"]].rename(
            columns={"team_id": col, "pf_post": side + "_pf", "pa_post": side + "_pa"})
        key = pd.merge_asof(key, r, left_on="game_date_time", right_on="t", by=col, allow_exact_matches=False)
        key = key.drop(columns="t")
    key = pd.merge_asof(key, lg[["t", "lg"]], left_on="game_date_time", right_on="t", allow_exact_matches=False)
    key = key.sort_values("i")
    for c in ("t_pf", "t_pa", "o_pf", "o_pa", "lg"):
        df[c] = key[c].to_numpy()
    df["opp_def"] = np.log(df["o_pa"] / df["lg"]).fillna(0.0)
    mine = df[["game_id", "team_id"]].merge(tg[["game_id", "team_id", "pf", "pa"]], on=["game_id", "team_id"], how="left")
    mg = (mine["pf"] - mine["pa"]).to_numpy()
    df["bw"] = np.nan_to_num(np.maximum(mg - 10.0, 0.0) / 10.0)
    df["bl"] = np.nan_to_num(np.maximum(-mg - 10.0, 0.0) / 10.0)
    return df


def population(df: pd.DataFrame, min_games: float = 10.0, min_m: float = 12.0) -> pd.Series:
    """Fantasy-relevant rows knowable BEFORE the game: some history and a real rotation role."""
    return (df["n_played"] >= min_games * 0.5) & (df["m1"] >= min_m) & df["pos"].notna()


def priors_for(df: pd.DataFrame) -> dict:
    """{season: {pos: per-minute prior vector}} from STRICTLY earlier seasons (a first season falls back to
    itself)."""
    p = df[df["played"] == True]  # noqa: E712
    out = {}
    for s in sorted(df["season"].unique()):
        src = p[p["season"] < s]
        if src.empty:
            src = p[p["season"] == s]
        d = {}
        for pos, g in src.groupby("pos"):
            t = {c: g[RAW[c]].sum() for c in RATE_COLS}
            d[pos] = {c: t[c] / t["min"] for c in RATE_COLS if c != "min"}
            d[pos]["p2"] = (t["fgm"] - t["tpm"]) / max(t["fga"] - t["tpa"], 1)
            d[pos]["p3"] = t["tpm"] / max(t["tpa"], 1)
            d[pos]["pft"] = t["ftm"] / max(t["fta"], 1)
        out[int(s)] = d
    return out


def shrunk_rates(df: pd.DataFrame, priors: dict, K: float, A: float = 100.0) -> dict:
    """Per-minute rate for every row (arrays), shrunk toward the position prior with K pseudo-minutes; shooting
    percentages shrunk with A pseudo-attempts."""
    pr = {c: np.array([priors[int(s)][ps][c] for s, ps in zip(df["season"], df["pos"])])
          for c in ["fga", "tpa", "fta", "reb", "ast", "stl", "blk", "tov", "p2", "p3", "pft"]}
    out = {}
    Sm = df["S_min"].to_numpy()
    for c in ["fga", "tpa", "fta", "reb", "ast", "stl", "blk", "tov"]:
        out[c] = (df["S_" + c].to_numpy() + K * pr[c]) / (Sm + K)
    s2a = (df["S_fga"] - df["S_tpa"]).to_numpy()
    s2m = (df["S_fgm"] - df["S_tpm"]).to_numpy()
    out["p2"] = (s2m + A * pr["p2"]) / (s2a + A)
    out["p3"] = (df["S_tpm"].to_numpy() + A * pr["p3"]) / (df["S_tpa"].to_numpy() + A)
    out["pft"] = (df["S_ftm"].to_numpy() + A * pr["pft"]) / (df["S_fta"].to_numpy() + A)
    return out


# --------------------------------------------------------------------------------------------------- fitting

@dataclass
class Params:
    """Everything the sampler needs, as plain arrays (no sklearn object) so it pickles safely."""
    K: float
    hl_rate: float
    beta: np.ndarray = None           # minutes ridge coefficients (intercept first)
    edges: np.ndarray = None
    pools: list = field(default_factory=list)   # empirical minute residuals per predicted-minutes bucket
    play_coef: np.ndarray = None      # P(play) logistic
    play_icpt: float = 0.0
    alpha: dict = None                # Gamma dispersion per latent stat
    Cl: np.ndarray = None             # latent copula correlation
    hot: float = 0.15                 # sd of the per-player-game lognormal production factor (tail knob)
    hot_sc: float = 0.07              # same, for the shooting volume (fga / tpa / fta): the 40+ / 50+ tail knob
    nblow: int = len(BLOW_FEATS)      # trailing entries of `beta` that are blowout terms
    def_beta: dict = None             # per latent stat: log-rate slope on opp_def (opponent points allowed)
    vac_beta: dict = None             # per latent stat: log-rate slope on vac_fga (None = no usage redistribution)
    persist: float = 0.0              # within-week lag-1 absence persistence, see fit_persistence / sim_play
    fitted_on: str = ""               # last game date in the fitting data
    fitted_at: float = 0.0


FREEZE = ["pe6", "pe20", "m1", "st", "cm", "sr"]   # the state PLAY_FEATS reads; frozen per week by freeze_week


def freeze_week(df: pd.DataFrame) -> pd.DataFrame:
    """Copy of `df` with every state column of FREEZE replaced by its value at the player's FIRST game of the week.

    This is how the live projection sees a week: one state pass up to the window, then every game of the week is
    sampled from that same state (build_state never updates state on a row whose `played` is NaN). Schedule terms
    (b2b, rest, home, team games played) stay per game. Fitting the within-week persistence on anything else would
    measure a correlation the sampler cannot have."""
    out = df.copy()
    g = out.groupby(["athlete_id", "season", "wk"], sort=False)
    for c in FREEZE:
        out[c] = g[c].transform("first")
    out["early_m"] = out["early"] * (out["m1"] - 24.0)
    return derive_absence(out)


def fit_persistence(df: pd.DataFrame, coef: np.ndarray, icpt: float, train_seasons) -> float:
    """Within-week absence persistence rho: P(play | played the team's previous game that week) minus
    P(play | sat that one out), net of what the frozen-state P(play) already predicts.

    Estimated by moments on the complete team-game grid (fill_absences) of the TRAINING seasons only. Under the
    transition in `sim_play`, Cov(y_g, y_{g-1}) = rho * p_{g-1} * (1 - p_{g-1}), so
        rho = sum (y_g - p_g)(y_{g-1} - p_{g-1}) / sum p_{g-1}(1 - p_{g-1})
    over consecutive within-week pairs. Residuals, not raw rates: the streak flags of PLAY_FEATS already carry the
    persistence that is visible BEFORE the week, and rho is only the part the frozen state cannot see."""
    tr = df[df["season"].isin(train_seasons) & population(df) & df["played"].notna()]
    tr = tr.sort_values(["athlete_id", "game_date_time"])
    fz = freeze_week(tr)
    z = fz[PLAY_FEATS].to_numpy() @ coef + icpt
    p = 1 / (1 + np.exp(-z))
    y = fz["played"].to_numpy().astype(float)
    k = fz.groupby(["athlete_id", "season", "wk"], sort=False).cumcount().to_numpy()
    pair = k[1:] == k[:-1] + 1           # only inside one player-week: a new group restarts the counter at 0
    den = float(np.sum((p[:-1] * (1 - p[:-1]))[pair]))
    if den <= 0:
        return 0.0
    num = float(np.sum(((y[1:] - p[1:]) * (y[:-1] - p[:-1]))[pair]))
    return float(np.clip(num / den, 0.0, 1.0))


def fit(df: pd.DataFrame, priors: dict, train_seasons, K: float = K_PRIOR, hl_rate: float = HL_RATE,
        vac_usage: bool = VAC_USAGE) -> Params:
    """Fit on played / rostered rows of `train_seasons` only. `vac_usage` adds the (rejected, see VAC_USAGE)
    vacated-FGA slope to the counting-stat rates."""
    P = Params(K=K, hl_rate=hl_rate)
    tr = df[df["season"].isin(train_seasons) & population(df) & df["played"].notna()]
    lr = LogisticRegression(C=1.0, max_iter=500).fit(tr[PLAY_FEATS], tr["played"].astype(int))
    P.play_coef, P.play_icpt = lr.coef_[0].copy(), float(lr.intercept_[0])
    P.persist = fit_persistence(df, P.play_coef, P.play_icpt, train_seasons)
    pl = tr[tr["played"] == True]  # noqa: E712
    Xm = np.column_stack([np.ones(len(pl)), pl[MIN_FEATS + BLOW_FEATS].to_numpy()])
    y = pl["minutes"].to_numpy()
    P.beta = np.linalg.lstsq(Xm.T @ Xm + 1e-3 * np.eye(Xm.shape[1]), Xm.T @ y, rcond=None)[0]
    res = y - Xm @ P.beta
    P.edges = MIN_EDGES
    b = np.digitize(Xm @ P.beta, MIN_EDGES)   # the pools are the noise AROUND the blowout-aware prediction
    P.pools = [res[b == k] for k in range(len(MIN_EDGES) + 1)]
    # dispersion + residual correlation of the counting stats given ACTUAL minutes
    r = shrunk_rates(pl, priors, K)
    m = pl["minutes"].to_numpy()
    Z, v_lat = [], []
    P.alpha, P.def_beta = {}, {}
    P.vac_beta = {} if vac_usage else None
    # weighted slopes of actual / expected - 1 on the opponent's defence and (optionally) the vacated FGA
    xs = [np.ones(len(pl)), pl["opp_def"].to_numpy()] + ([pl["vac_fga"].to_numpy()] if vac_usage else [])
    for c in LATENT:
        mu = r[c] * m
        yv = pl[RAW[c]].to_numpy()
        Xd = np.column_stack(xs) * mu[:, None]
        cf = np.linalg.lstsq(Xd, yv - mu, rcond=None)[0]
        P.def_beta[c] = float(cf[1])
        if vac_usage:
            P.vac_beta[c] = float(cf[2])
        a = max(np.mean((yv - mu) ** 2 - mu) / np.mean(mu ** 2), 0.005)
        P.alpha[c] = a
        var = mu + a * mu ** 2
        Z.append((yv - mu) / np.sqrt(var))
        v_lat.append(np.mean(a * mu ** 2 / var))
    C = np.corrcoef(np.array(Z))
    v = np.array(v_lat)
    Cl = C / np.sqrt(np.outer(v, v))          # latent correlation needed to reproduce C after Poisson noise
    np.fill_diagonal(Cl, 1.0)
    Cl = np.clip(Cl, -0.97, 0.97)
    w, V = np.linalg.eigh(Cl)
    Cl = (V * np.clip(w, 1e-3, None)) @ V.T
    d = np.sqrt(np.diag(Cl))
    P.Cl = Cl / np.outer(d, d)
    return P


def fit_path(season: int):
    return CACHE_DIR / f"nba_model_{season}.pkl"


def load_fit(season: int | None = None, force: bool = False, box: pd.DataFrame | None = None,
             sched: pd.DataFrame | None = None) -> tuple[Params, dict]:
    """(Params, priors) for the live season, from data_cache/nba_model_<season>.pkl when it is under FIT_TTL_DAYS
    old, else refit on the full history (about a minute; pass `box` / `sched` to reuse already loaded frames)."""
    season = season or D.current_season()
    path = fit_path(season)
    if path.exists() and not force and (time.time() - path.stat().st_mtime) / 86400 < FIT_TTL_DAYS:
        try:
            with open(path, "rb") as f:
                blob = pickle.load(f)
            if blob.get("ver") == MODEL_VER:
                return blob["params"], blob["priors"]
        except Exception:
            pass   # unreadable / from an older class layout: refit below
    if box is None:
        box = D.load_player_box(range(D.FIRST_SEASON, season + 1))
    if sched is None:
        sched = D.load_schedule([season - 1, season])
    df = build_state(box, D.team_games(box, sched), tail=D.TAIL_GAMES)
    priors = priors_for(df)
    params = fit(df, priors, list(range(D.FIRST_SEASON + 1, season + 1)))
    params.fitted_on = str(box["game_date"].max().date())
    params.fitted_at = time.time()
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with open(tmp, "wb") as f:
        pickle.dump({"params": params, "priors": priors, "ver": MODEL_VER}, f)
    tmp.replace(path)
    return params, priors


# ------------------------------------------------------------------------------------------------ simulation

def p_play(df: pd.DataFrame, P: Params) -> np.ndarray:
    z = df[PLAY_FEATS].to_numpy() @ P.play_coef + P.play_icpt
    return 1 / (1 + np.exp(-z))


def min_pred(df: pd.DataFrame, P: Params) -> np.ndarray:
    """Minutes | play with no blowout (the blowout terms are added per simulated margin, see blow_delta)."""
    k = len(P.beta) - P.nblow
    return np.column_stack([np.ones(len(df)), df[MIN_FEATS].to_numpy()]) @ P.beta[:k]


def blow_delta(m1: np.ndarray, mt: np.ndarray, P: Params) -> np.ndarray:
    """Minutes shift [rows, sim] from the simulated final margin mt (the player's team perspective): winners and
    losers of a blowout both sit their starters, rotation players gain. Slope on (m1 - 24) / 10 per 10 points
    past a 10-point margin."""
    cw, cwm, cl, clm = P.beta[-P.nblow:]
    mc = ((m1 - 24.0) / 10.0)[:, None]
    bw = np.maximum(mt - 10.0, 0.0) / 10.0
    bl = np.maximum(-mt - 10.0, 0.0) / 10.0
    return (cw + cwm * mc) * bw + (cl + clm * mc) * bl


def prev_game(rows: pd.DataFrame) -> np.ndarray:
    """Row number of each player's PREVIOUS game in the window, -1 for his first one: the dependency `sim_play`
    walks. Correct as long as the frame is ordered by tipoff within a player, which build_state guarantees."""
    pos = pd.Series(np.arange(len(rows)), index=rows.index)
    return pos.groupby(rows["athlete_id"].to_numpy()).shift(1).fillna(-1).to_numpy().astype(int)


def sim_play(pp: np.ndarray, P: Params, n_sim: int, rng, prev: np.ndarray | None = None) -> np.ndarray:
    """available[rows, sim]. Independent Bernoulli(pp) without `prev`; with it (row -> the player's previous game
    in the window, from `prev_game`) each later game is a 2-state Markov step off that game's simulated draw:

        P(play | played it)  = p + (1 - q) * rho        P(play | sat it out) = p - q * rho

    with q the previous game's probability and rho = Params.persist. Both branches average back to p exactly, so
    every game keeps its MARGINAL p_play: an injury override, a known Out at 0.0 and a lock at 1.0 all survive
    (rho is clipped to the range that keeps the two branches inside [0, 1], which is 0 at p = 0 or p = 1). What
    changes is the joint: a player who sits Monday is likelier to sit Wednesday, which is what the week's
    games-played distribution was missing. Different players - and so different teams - stay independent."""
    u = rng.random((len(pp), n_sim))
    rho = float(P.persist or 0.0)
    if prev is None or rho <= 0 or not len(pp):
        return u < pp[:, None]
    out = np.zeros((len(pp), n_sim), dtype=bool)
    pv = np.where(prev >= 0, prev, 0)
    done = prev < 0
    out[done] = u[done] < pp[done, None]
    while not done.all():
        i = np.where(~done & done[pv])[0]
        if not len(i):
            break                      # unsorted input: whatever is left stays independent
        p, q = pp[i], pp[pv[i]]
        r = np.clip(np.minimum(rho, np.minimum((1 - p) / np.maximum(1 - q, 1e-12), p / np.maximum(q, 1e-12))), 0.0, 1.0)
        a, b = (p + (1 - q) * r)[:, None], (p - q * r)[:, None]
        out[i] = u[i] < np.where(out[pv[i]], a, b)
        done[i] = True
    if not done.all():
        out[~done] = u[~done] < pp[~done, None]
    return out


def sim_minutes(pred: np.ndarray, pp: np.ndarray, P: Params, n_sim: int, rng,
                delta: np.ndarray | None = None, prev: np.ndarray | None = None) -> np.ndarray:
    """minutes[rows, sim], 0 where he does not play. `delta` [rows, sim] shifts the prediction per world (blowouts),
    `prev` links a player's games within the week (see sim_play)."""
    n = len(pred)
    pk = pred[:, None] + (0.0 if delta is None else delta)
    pk = np.broadcast_to(pk, (n, n_sim))
    b = np.digitize(pk, P.edges)
    e = np.empty((n, n_sim))
    for k, pool in enumerate(P.pools):
        mk = b == k
        c = int(mk.sum())
        if c:
            e[mk] = rng.choice(pool, size=c)
    m = np.clip(np.round(pk + e), 1, 53)
    return np.where(sim_play(pp, P, n_sim, rng, prev), m, 0.0)


_GAMMA_GRID: dict = {}


def _gamma_inv(alpha: float):
    """Inverse CDF table of Gamma(shape=1/alpha, scale=alpha) (mean 1), 4096 knots, cached per alpha."""
    key = round(alpha, 3)
    if key not in _GAMMA_GRID:
        u = (np.arange(4096) + 0.5) / 4096
        _GAMMA_GRID[key] = (u, gamma_dist.ppf(u, 1 / alpha, scale=alpha))
    return _GAMMA_GRID[key]


def sample_parametric(r: dict, mins: np.ndarray, P: Params, rng, pace: np.ndarray | None = None) -> np.ndarray:
    """Sampler "P". r: rates for these rows; mins[rows, sim]; pace [rows, sim] the shared per-game production
    multiplier (None = independent games). Returns samples[rows, sim, stat]."""
    n, s = mins.shape
    L = np.linalg.cholesky(P.Cl)
    u = norm.cdf(rng.standard_normal((n, s, len(LATENT))) @ L.T)
    cnt = {}
    hot = np.exp(P.hot * rng.standard_normal((n, s)) - P.hot ** 2 / 2) if P.hot > 0 else 1.0
    hot_sc = hot
    if P.hot_sc != P.hot:   # scoring bursts get their own factor; corr with the shared one is what it is
        hot_sc = np.exp(P.hot_sc * rng.standard_normal((n, s)) - P.hot_sc ** 2 / 2)
    if pace is not None:
        hot, hot_sc = hot * pace, hot_sc * pace
    for j, c in enumerate(LATENT):
        ug, gv = _gamma_inv(P.alpha[c])
        g = np.interp(u[..., j], ug, gv)
        cnt[c] = rng.poisson(r[c][:, None] * mins * g * (hot_sc if c in SCORING_VOL else hot))
    fga = cnt["fga"]
    tpa = np.minimum(cnt["tpa"], fga)
    fta = cnt["fta"]
    m3 = rng.binomial(tpa, r["p3"][:, None])
    m2 = rng.binomial(fga - tpa, r["p2"][:, None])
    ftm = rng.binomial(fta, r["pft"][:, None])
    out = np.zeros((n, s, len(STATS)), dtype=np.float32)
    out[..., S_IDX["min"]] = mins
    out[..., S_IDX["pts"]] = 2 * m2 + 3 * m3 + ftm
    for k in ("reb", "ast", "stl", "blk", "tov"):
        out[..., S_IDX[k]] = cnt[k]
    out[..., S_IDX["tpm"]] = m3
    out[..., S_IDX["fgm"]] = m2 + m3
    out[..., S_IDX["fga"]] = fga
    out[..., S_IDX["ftm"]] = ftm
    out[..., S_IDX["fta"]] = fta
    return out


# ------------------------------------------------------------------------------------------ the game context

def game_context(rows: pd.DataFrame, lines: pd.DataFrame | None = None) -> tuple:
    """(game index per row, home-perspective expected margin per game, expected total per game, side per row).

    From the betting line (`lines`: index game_id, columns hm = home margin the market expects, tot) where there
    is one, else from the two teams' scoring form: each side scores the mean of its own points for and the
    opponent's points against; the home side gets HFA. Rows of one game share an index."""
    gid = rows["game_id"].astype(str).to_numpy()
    gids, inv = np.unique(gid, return_inverse=True)
    side = np.where(rows["home_away"].to_numpy() == "home", 1.0, -1.0)
    me = (rows["t_pf"].to_numpy() + rows["o_pa"].to_numpy()) / 2
    you = (rows["o_pf"].to_numpy() + rows["t_pa"].to_numpy()) / 2
    cnt = np.bincount(inv, minlength=len(gids))

    def mean_by_game(v):
        ok = np.isfinite(v)
        return np.bincount(inv, weights=np.where(ok, v, 0.0), minlength=len(gids)) / np.maximum(
            np.bincount(inv, weights=ok.astype(float), minlength=len(gids)), 1)
    hm = mean_by_game(side * (me - you)) + HFA
    tot = mean_by_game(me + you)
    if lines is not None and len(lines):
        ln = lines.reindex(gids)
        ok = ln["hm"].notna().to_numpy()
        hm = np.where(ok, ln["hm"].to_numpy(), hm)
        tot = np.where(ln["tot"].notna().to_numpy(), ln["tot"].to_numpy(), tot)
    return inv, np.nan_to_num(hm), tot, side, len(gids)


def simulate_rows(rows: pd.DataFrame, P: Params, priors: dict, n_sim: int, rng, pp: np.ndarray,
                  lines: pd.DataFrame | None = None, game: bool = True, defense: bool = True,
                  prev: np.ndarray | None = None) -> np.ndarray:
    """samples[rows, sim, stat] for state rows (all of a game's rows must be in one call: sim k of every player
    in a game shares that game's draws).

    game: draw one final margin (expected margin + SD_MARGIN noise) and one pace factor (lognormal, sd SD_PACE)
    per game and sim; the margin shifts starters' minutes, the pace factor scales both teams' production.
    defense: scale each counting stat's rate by exp(slope * opp_def), the opponent's recent points allowed.
    prev: links a player's games inside the window so his availability persists across them (see sim_play)."""
    pred = min_pred(rows, P)
    r = shrunk_rates(rows, priors, P.K)
    if defense and P.def_beta:
        od = rows["opp_def"].to_numpy()
        for c in LATENT:
            r[c] = r[c] * np.exp(P.def_beta[c] * od)
    if P.vac_beta:
        vf = rows["vac_fga"].to_numpy()
        for c in LATENT:
            r[c] = r[c] * np.exp(P.vac_beta[c] * vf)
    delta = pace = None
    if game:
        inv, hm, tot, side, G = game_context(rows, lines)
        margin = hm[:, None] + SD_MARGIN * rng.standard_normal((G, n_sim))
        delta = blow_delta(rows["m1"].to_numpy(), side[:, None] * margin[inv], P)
        pace = np.exp(SD_PACE * rng.standard_normal((G, n_sim)) - SD_PACE ** 2 / 2)[inv]
    mins = sim_minutes(pred, pp, P, n_sim, rng, delta, prev)
    return sample_parametric(r, mins, P, rng, pace)


# ------------------------------------------------------------------------------------------- the projection

@dataclass
class Projection:
    """Samples for every (player, game) with tipoff in the window and no box score yet.
    rows: athlete_id, game_id, team (Sleeper code), opp, tipoff (ET, naive), p_play (as used); row i of `samples`
    ([rows, sims, STATS]) belongs to rows.iloc[i]. Sim k is one coherent world across all rows."""
    rows: pd.DataFrame
    samples: np.ndarray
    index: dict = field(default_factory=dict)     # (athlete_id, game_id) -> row number

    def __post_init__(self):
        if not self.index:
            self.index = {(a, g): i for i, (a, g) in enumerate(zip(self.rows["athlete_id"], self.rows["game_id"]))}

    def fantasy(self, s: NbaScoring) -> np.ndarray:
        """[rows, sims] fantasy points."""
        return fantasy(self.samples, s)

    def row(self, athlete_id: str, game_id: str) -> int | None:
        return self.index.get((str(athlete_id), str(game_id)))


def upcoming_rows(box: pd.DataFrame, sched: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp,
                  window: int = 30) -> pd.DataFrame:
    """Roster rows (played = NaN) for every scheduled game with tipoff in [start, end) that has no box score.

    A player is on a team's roster if his LATEST box row of the live season (played or DNP) is for that team and
    he appeared within the team's last `window` games. The hoopR box lists only part of the inactive list, so a
    hurt player (LeBron, Reaves...) is often absent from the most recent box: he keeps his own last state, and
    the team games he missed since are carried in `miss_extra` (project_games turns them into an absence streak).
    Injury / trade news the box cannot know about is the caller's job (p_play_override)."""
    reg = box[box["season_type"] == 2]
    up = sched[(sched["game_date_time"] >= start) & (sched["game_date_time"] < end)
               & ~sched["game_id"].isin(set(reg["game_id"]))]
    season = up["season"].max() if len(up) else reg["season"].max()
    cur = reg[reg["season"] == season].sort_values("game_date_time")
    tgs = cur.drop_duplicates(["game_id", "team_id"])[["team_id", "game_id"]].copy()
    tgs["rank"] = tgs.groupby("team_id").cumcount()
    total = tgs.groupby("team_id")["rank"].max().rename("last_rank")
    roster = cur.groupby("athlete_id").tail(1).merge(tgs, on=["team_id", "game_id"]).merge(total, on="team_id")
    roster["miss_extra"] = (roster["last_rank"] - roster["rank"]).astype(float)
    roster = roster[roster["miss_extra"] <= window].drop(columns=["rank", "last_rank"])
    sides = pd.concat([
        pd.DataFrame({"team_id": up.home_id, "n_game_id": up.game_id, "n_season": up.season,
                      "n_dt": up.game_date_time, "n_date": up.game_date, "n_ha": "home", "n_opp": up.away_id}),
        pd.DataFrame({"team_id": up.away_id, "n_game_id": up.game_id, "n_season": up.season,
                      "n_dt": up.game_date_time, "n_date": up.game_date, "n_ha": "away", "n_opp": up.home_id})])
    r = roster.merge(sides, on="team_id")
    r["game_id"], r["season"], r["season_type"] = r["n_game_id"], r["n_season"], 2
    r["game_date_time"], r["game_date"], r["home_away"], r["opponent_team_id"] = r["n_dt"], r["n_date"], r["n_ha"], r["n_opp"]
    r = r.drop(columns=[c for c in r.columns if c.startswith("n_")])
    for c in ("played", "did_not_play", "starter", "minutes", "field_goals_made", "field_goals_attempted",
              "three_point_field_goals_made", "three_point_field_goals_attempted", "free_throws_made",
              "free_throws_attempted", "rebounds", "assists", "steals", "blocks", "turnovers", "fouls", "points"):
        r[c] = np.nan
    return r.reset_index(drop=True)


def apply_absence(rows: pd.DataFrame) -> pd.DataFrame:
    """Fold `miss_extra` (team games a player sat out that are not in his own box rows) into the absence features:
    the streak counter, the availability averages, and the flags derived from them."""
    k = rows["miss_extra"].fillna(0).to_numpy()
    if not k.any():
        return rows
    rows = rows.copy()
    a6, a20 = 1 - 0.5 ** (1 / HL_PLAY[0]), 1 - 0.5 ** (1 / HL_PLAY[1])
    rows["pe6"] = rows["pe6"] * (1 - a6) ** k
    rows["pe20"] = rows["pe20"] * (1 - a20) ** k
    cm = rows["cm"].to_numpy() + k
    rows["cm"] = cm
    rows["sr"] = np.where(k > 0, 0, rows["sr"])
    return derive_absence(rows)


def project_games(start, end, box: pd.DataFrame | None = None, sched: pd.DataFrame | None = None,
                  params: Params | None = None, priors: dict | None = None, n_sim: int = 500, seed: int = 0,
                  p_play_override: dict | None = None, first_game_only: dict | None = None,
                  force: bool = False, lines: pd.DataFrame | None = None, use_lines: bool = False) -> Projection:
    """Sample every player's stat line for each game with tipoff in [start, end) (ET) that has no box score yet.

    p_play_override: {athlete_id: p} applied to ALL of that player's games in the window (Out-like statuses);
    first_game_only: {athlete_id: p} applied to his first game in the window only (Questionable / Doubtful).
    The state pass only runs over the last STATE_SEASONS seasons (the learned parameters and the position priors
    come from the full-history fit in `load_fit`).

    The game factor (shared margin and pace per game, opponent defence) is driven by the two teams' scoring form.
    Market lines (`lines` frame, or `use_lines` to fetch them with ffproj.nba.odds) are supported but off by
    default: the backtest showed no gain over the team ratings (docs/METHODOLOGY.md 14.6) and they cost a network
    round trip."""
    cur = D.current_season()
    if box is None:
        box = D.load_player_box(range(D.FIRST_SEASON, cur + 1), force)
    if sched is None:
        sched = D.load_schedule([cur - 1, cur], force)
    if params is None:
        params, priors = load_fit(cur, force, box, sched)
    tz = "America/New_York"
    start, end = pd.Timestamp(start, tz=tz), pd.Timestamp(end, tz=tz)
    recent = box[box["season"] >= cur - STATE_SEASONS + 1]
    tg = D.team_games(recent, sched)
    up = upcoming_rows(recent, sched, start, end)
    if up.empty:
        raise ValueError("no upcoming games in window")
    df = build_state(pd.concat([recent, up], ignore_index=True), tg)
    rows = apply_absence(df[df["played"].isna()].copy())
    pp = p_play(rows, params)
    rows["gno"] = rows.groupby("athlete_id").cumcount()
    ov = rows["athlete_id"].map(p_play_override or {})
    pp = np.where(ov.notna(), ov.fillna(0).to_numpy(), pp)
    fo = rows["athlete_id"].map(first_game_only or {})
    pp = np.where(fo.notna() & (rows["gno"].to_numpy() == 0), fo.fillna(0).to_numpy(), pp)
    # the week's absentees are only known once the overrides are in: redo the vacated-volume features on them
    vacated(rows, out=pp <= VAC_THRESH)
    prev = prev_game(rows)
    rng = np.random.default_rng(seed)
    if lines is None and use_lines:
        try:
            from . import odds
            home = dict(zip(sched["game_id"].astype(str), sched["home_abbreviation"]))
            lines = odds.game_lines(rows["game_id"].unique(), home)
        except Exception:
            lines = None      # no market lines: game_context falls back to the team ratings
    samples = simulate_rows(rows, params, priors, n_sim, rng, pp, lines, prev=prev)
    opp_team = {}
    for sid, ab in zip(sched["home_id"], sched["home_abbreviation"]):
        opp_team[sid] = nba_team(ab)
    for sid, ab in zip(sched["away_id"], sched["away_abbreviation"]):
        opp_team[sid] = nba_team(ab)
    out = pd.DataFrame({"athlete_id": rows["athlete_id"].to_numpy(), "game_id": rows["game_id"].to_numpy(),
                        "name": rows["athlete_display_name"].to_numpy(),
                        "team": [nba_team(t) for t in rows["team_abbreviation"]],
                        "opp": [opp_team.get(o) for o in rows["opponent_team_id"]],
                        "home": rows["home_away"].eq("home").to_numpy(),
                        "tipoff": rows["game_date_time"].dt.tz_localize(None).to_numpy(),
                        "gno": rows["gno"].to_numpy(), "p_play": pp, "min_pred": min_pred(rows, params),
                        "pos": rows["athlete_position_abbreviation"].to_numpy()})
    return Projection(out, samples)
