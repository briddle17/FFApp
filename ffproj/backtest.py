"""Walk-forward backtesting, guarded hyperparameter tuning, and calibration reports.

Rules that keep this honest:
  * every feature is computed from games strictly before the one being predicted;
  * learned pieces (volume regressions, league priors, variance model) only see seasons before the
    evaluation window;
  * hyperparameters are tuned on TUNE_SEASONS and then judged once on HOLDOUT_SEASONS;
  * a parameter change is only kept if it beats the incumbent by a meaningful margin.
"""
from __future__ import annotations

import json
from dataclasses import replace

import numpy as np
import pandas as pd

from .config import ARTIFACT_DIR, HOLDOUT_SEASONS, TUNE_SEASONS
from .model import Engine, Params, actual_dst, ew_prior
from .scoring import fantasy_points, preset
from .variance import VarianceModel, matchup

SKILL = ["QB", "RB", "WR", "TE"]
EVAL_SCORING = preset("half")
RELEVANT_MIN = 5.0  # judge skill players where either model or baseline expects a real role


def backtest_frame(players, teams, params: Params, seasons, train_end: int, engine: Engine | None = None,
                   expanding: bool = True):
    """Projections vs actuals (half PPR) for every played player-game and D/ST game in `seasons`.

    `expanding` (default): the learned pieces are refit before every season s on everything through s - 1, so
    a four-season window is judged the way it would have been played rather than from one stale fit at its
    start. `train_end` is then only the fallback cutoff for `expanding=False` (one fit for the whole window).
    The returned `Fitted` is the last season's.
    """
    eng = engine or Engine(players, teams, params)
    seasons = sorted(seasons)
    preds, f = [], None
    for s in seasons:
        f = eng.fit(s - 1) if expanding else (f or eng.fit(train_end))
        in_season = lambda d, s=s: (d.season == s) & d.valid  # noqa: E731
        preds.append(eng.predict(f, mask_players=in_season, mask_teams=in_season))
    pred = pd.concat(preds, ignore_index=True)
    pred["proj"] = fantasy_points(pred, EVAL_SCORING, expected=True)
    act_p = players[players.season.isin(seasons)].copy()
    act_p["actual"] = fantasy_points(act_p, EVAL_SCORING)
    act_d = actual_dst(eng.tf[eng.tf.season.isin(seasons)])
    act_d["actual"] = fantasy_points(act_d, EVAL_SCORING)
    act = pd.concat([act_p[["player_id", "game_id", "actual"]], act_d[["player_id", "game_id", "actual"]]])
    bt = pred.merge(act, on=["player_id", "game_id"], how="inner")
    # Players with no history have no baseline (NaN). They are excluded from baseline comparisons rather
    # than filled with a mean of the evaluation window's own actuals (look-ahead that flattered the model).
    bt = bt.merge(baseline(players, eng, seasons), on=["player_id", "game_id"], how="left")
    return bt, f


def baseline(players, eng: Engine, seasons) -> pd.DataFrame:
    """Naive benchmark: the player's recency-weighted average fantasy points (what most people eyeball)."""
    pf = eng.pf[["player_id", "game_id", "season", "tt", "valid"]].copy()
    pts = players[["player_id", "game_id"]].copy()
    pts["fp"] = fantasy_points(players, EVAL_SCORING)
    pf = pf.merge(pts, on=["player_id", "game_id"], how="left")
    ew = ew_prior(pf, "player_id", "tt", ["fp"], 4.0, "valid")
    pf["baseline"] = ew.S_fp / ew.W.replace(0, np.nan)
    dst = eng.tf[["game_id", "team", "tt", "valid", "season"]].copy()
    dst["player_id"] = "DST_" + dst.team
    dst = dst.merge(actual_dst(eng.tf)[["player_id", "game_id"]].assign(
        fp=fantasy_points(actual_dst(eng.tf), EVAL_SCORING)), on=["player_id", "game_id"], how="left")
    ewd = ew_prior(dst, "player_id", "tt", ["fp"], 4.0, "valid")
    dst["baseline"] = ewd.S_fp / ewd.W.replace(0, np.nan)
    out = pd.concat([pf[["player_id", "game_id", "season", "baseline"]],
                     dst[["player_id", "game_id", "season", "baseline"]]])
    return out[out.season.isin(seasons)].drop(columns="season")


def relevant(bt: pd.DataFrame) -> pd.Series:
    skill = bt.position.isin(SKILL)
    return ~skill | (bt.proj >= RELEVANT_MIN) | (bt.baseline >= RELEVANT_MIN)


def metrics(bt: pd.DataFrame) -> pd.DataFrame:
    rows = []
    b = bt[relevant(bt)]
    for pos, g in list(b.groupby("position")) + [("ALL SKILL", b[b.position.isin(SKILL)])]:
        e = g.actual - g.proj
        h = g[g.baseline.notna()]  # model vs baseline is compared on the same rows only
        rows.append({
            "position": pos, "n": len(g),
            "mae": e.abs().mean(), "rmse": np.sqrt((e ** 2).mean()), "bias": -e.mean(),
            "r": np.corrcoef(g.proj, g.actual)[0, 1],
            "baseline_mae": (h.actual - h.baseline).abs().mean(), "baseline_r": np.corrcoef(h.baseline, h.actual)[0, 1],
            "mae_improvement_%": 100 * (1 - (h.actual - h.proj).abs().mean() / (h.actual - h.baseline).abs().mean()),
        })
    return pd.DataFrame(rows)


def objective(bt: pd.DataFrame, rows: set | None = None) -> float:
    """RMSE, not MAE: fantasy points are right-skewed, so MAE rewards projecting the median (systematically
    low). Matchup sums and win odds need unbiased means, which squared error targets.

    `rows` is a FIXED set of (player_id, game_id) to score every candidate on (see `reference_rows`). The
    row set must not depend on the candidate: filtering by the candidate's own `proj` lets it improve its
    score by pushing hard players out of the set, and filtering by the recent-average baseline selects
    players coming off hot stretches, which rewards short memory (both seen 2026-10-31).
    """
    b = bt[bt.position.isin(SKILL)]
    if rows is not None:
        b = b[pd.Series(list(zip(b.player_id, b.game_id)), index=b.index).isin(rows)]
    return float(np.sqrt(((b.actual - b.proj) ** 2).mean()))


def reference_rows(bt: pd.DataFrame) -> set:
    """Fantasy-relevant skill rows according to one reference model, held fixed while tuning."""
    r = bt[bt.position.isin(SKILL) & relevant(bt)]
    return set(zip(r.player_id, r.game_id))


# ---------------------------------------------------------------------------
# Tuning
# ---------------------------------------------------------------------------

SEARCH_SPACE = {
    # Recency: on a fixed row set 2.5-9 weeks of role memory perform alike and 20+ is worse, so the long end
    # is kept searchable but is not expected to win (see Params.share_halflife).
    "share_halflife": [2.5, 4.0, 6.0, 9.0, 13.0, 20.0, 30.0],
    "eff_halflife": [8.0, 16.0, 32.0],
    "offseason_gap": [2.0, 4.0, 8.0, 16.0],
    # QB efficiency shrinkage: the stacking experiment found QB projections too dispersed (slope 0.84).
    "k_ypa": [250.0, 600.0, 1500.0],
    "k_pass_td": [400.0, 1000.0, 2500.0],
    "k_int": [600.0, 1500.0],
    # Starting-QB context for history (tested: no gain at either level; kept searchable, off by default).
    "qb_context_weight": [1.0, 0.5],
    "qb_context_weight_team": [1.0, 0.5],
    "k_target_share": [35.0, 70.0, 140.0],
    "k_carry_share": [25.0, 45.0, 90.0],
    "td_env_exp": [0.5, 1.0, 1.5],
    "yd_env_exp": [0.0, 0.35, 0.7],
    "def_weight": [0.0, 0.25, 0.5],
    "share_cap": [True, False],
    "share_norm": [0.0, 0.5, 1.0],
}
MIN_REL_GAIN = 0.002  # a change must cut tuning RMSE by >= 0.2% to be adopted


def tune(players, teams, base: Params | None = None, passes: int = 2, log=print) -> tuple[Params, list]:
    p = base or Params()
    train_end = min(TUNE_SEASONS) - 1
    cache = {}
    ref_bt, _ = backtest_frame(players, teams, p, TUNE_SEASONS, train_end)
    rows = reference_rows(ref_bt)  # same rows for every candidate

    def score(params):
        key = tuple(sorted(params.to_dict().items()))
        if key not in cache:
            bt, _ = backtest_frame(players, teams, params, TUNE_SEASONS, train_end)
            cache[key] = objective(bt, rows)
        return cache[key]

    best = score(p)
    history = [{"step": "start", "rmse": best, **p.to_dict()}]
    log(f"start tune RMSE {best:.4f}")
    for ps in range(passes):
        changed = False
        for name, values in SEARCH_SPACE.items():
            for v in values:
                if v == getattr(p, name):
                    continue
                cand = replace(p, **{name: v})
                s = score(cand)
                if s < best * (1 - MIN_REL_GAIN):
                    log(f"  pass {ps + 1}: {name}={v} -> {s:.4f} (was {best:.4f})")
                    p, best, changed = cand, s, True
                    history.append({"step": f"{name}={v}", "rmse": s, **p.to_dict()})
        if not changed:
            break
    return p, history


# ---------------------------------------------------------------------------
# Calibration
# ---------------------------------------------------------------------------

def fit_walk_forward(bt_prior: pd.DataFrame, bt_eval: pd.DataFrame, **kw) -> dict:
    """One variance model per evaluation season, each fit only on strictly earlier seasons.

    The projections are already refit this way (`backtest_frame(expanding=True)`); fitting the spread once on
    the oldest seasons and then judging four later ones holds it to a standard production does not use, since
    `vm_prod` sees everything. It recovers part of the QB drift in 2023-2026 (see `run`).
    """
    out = {}
    for s in sorted(bt_eval.season.unique()):
        out[int(s)] = VarianceModel.fit(pd.concat([bt_prior, bt_eval[bt_eval.season < s]], ignore_index=True),
                                        **kw)
    return out


def interval_coverage(bt: pd.DataFrame, vm) -> pd.DataFrame:
    """`vm` is one VarianceModel, or a {season: VarianceModel} map from `fit_walk_forward`."""
    b = bt[relevant(bt)]
    parts = []
    for s, g in ([(None, b)] if isinstance(vm, VarianceModel) else list(b.groupby("season"))):
        m = vm if s is None else vm[int(s)]
        pos_arr = g.position.to_numpy()
        vol = m.vol_features(g)
        q = {lvl: m.quantile(g.proj, pos_arr, lvl, vol) for lvl in (0.1, 0.25, 0.75, 0.9)}
        a = g.actual.to_numpy()
        parts.append(pd.DataFrame({"position": pos_arr,
                                   "in_80%_band": (a >= q[0.1]) & (a <= q[0.9]),
                                   "in_50%_band": (a >= q[0.25]) & (a <= q[0.75]),
                                   "below_p10": a < q[0.1], "above_p90": a > q[0.9]}))
    f = pd.concat(parts, ignore_index=True)
    cols = ["in_80%_band", "in_50%_band", "below_p10", "above_p90"]
    rows = [{"position": pos, "n": len(g), **{c: float(g[c].mean()) for c in cols}}
            for pos, g in list(f.groupby("position")) + [("ALL", f)]]
    return pd.DataFrame(rows)


LINEUP = {"QB": 1, "RB": 2, "WR": 2, "TE": 1, "FLEX": 1, "K": 1, "DST": 1}


def synthetic_matchups(bt: pd.DataFrame, vm: VarianceModel, per_week: int = 40, seed: int = 7,
                       n_sims: int = 4000, stack: bool = False) -> pd.DataFrame:
    """Random but realistic lineups drawn from each week's startable players; returns predicted win % vs result.

    Also scores the 'ESPN-style' sd-sum formula from the thread and an independence assumption so the
    benefit of each modelling choice is visible.

    `stack`: every lineup's WR slots are filled from its own QB's team where the week allows it (the
    QB + WR1/WR2 build that makes same-game correlation matter most). Random lineups barely contain a stack,
    so they cannot tell a correlation model from an independent one; stacked ones can.
    """
    from scipy.stats import norm
    rng = np.random.default_rng(seed)
    rows = []
    pool_size = {"QB": 20, "RB": 40, "WR": 50, "TE": 20, "K": 24, "DST": 24}
    for (season, week), wk in bt.groupby(["season", "week"]):
        pools = {pos: wk[wk.position == pos].nlargest(n, "proj") for pos, n in pool_size.items()}
        if any(len(v) < 4 for v in pools.values()):
            continue
        for _ in range(per_week):
            lineups = []
            used = set()
            for _side in range(2):
                picks = []
                qb_team = None
                for pos, cnt in LINEUP.items():
                    src = pd.concat([pools["RB"], pools["WR"], pools["TE"]]) if pos == "FLEX" else pools[pos]
                    src = src[~src.player_id.isin(used)]
                    if stack and pos == "WR" and qb_team is not None:
                        own = src[src.team == qb_team].nlargest(cnt, "proj")
                        if len(own):  # as many of the QB's own receivers as the pool offers
                            picks.append(own)
                            used.update(own.player_id)
                            cnt -= len(own)
                            src = src[~src.player_id.isin(used)]
                        if cnt == 0:
                            continue
                    take = src.sample(cnt, random_state=int(rng.integers(1 << 30)))
                    used.update(take.player_id)
                    picks.append(take)
                    if pos == "QB":
                        qb_team = take.team.iat[0]
                lineups.append(pd.concat(picks, ignore_index=True))
            a, b = lineups
            res = matchup(vm, a, b, n_sims=n_sims, seed=int(rng.integers(1 << 30)))
            ind = matchup(vm, a, b, n_sims=n_sims, seed=int(rng.integers(1 << 30)), independent=True)
            # ESPN-style per the thread: sum of player SDs, sigma = sqrt((Ua^2+Ub^2)/2)
            sa = vm.sd(a.proj, a.position.to_numpy(), vm.vol_features(a)).sum()
            sb = vm.sd(b.proj, b.position.to_numpy(), vm.vol_features(b)).sum()
            espn = norm.cdf((a.proj.sum() - b.proj.sum()) / np.sqrt((sa ** 2 + sb ** 2) / 2))
            rows.append({"season": season, "week": week, "p_model": res["win_a"], "p_independent": ind["win_a"],
                         "p_espn_style": float(espn), "a_won": float(a.actual.sum() > b.actual.sum())})
    return pd.DataFrame(rows)


def win_calibration(sm: pd.DataFrame) -> dict:
    out = {}
    for col in ["p_model", "p_independent", "p_espn_style"]:
        p, y = sm[col].clip(1e-4, 1 - 1e-4), sm.a_won
        bins = pd.cut(p, [0, .1, .2, .3, .4, .5, .6, .7, .8, .9, 1.0])
        rel = sm.assign(bin=bins).groupby("bin", observed=True).agg(pred=(col, "mean"), actual=("a_won", "mean"),
                                                                   n=("a_won", "size"))
        out[col] = {"brier": float(((p - y) ** 2).mean()),
                    "log_loss": float(-(y * np.log(p) + (1 - y) * np.log(1 - p)).mean()),
                    "reliability": rel.reset_index().astype({"bin": str}).to_dict("records")}
    return out


# ---------------------------------------------------------------------------
# Full run: tune -> holdout report -> production artifacts
# ---------------------------------------------------------------------------

def run(players, teams, do_tune: bool = True, log=print) -> dict:
    ARTIFACT_DIR.mkdir(exist_ok=True)
    if do_tune:
        params, history = tune(players, teams, log=log)
    else:
        params, history = Params(), []
    log("tuned params: " + json.dumps(params.to_dict()))

    eng = Engine(players, teams, params)
    # Variance model for the holdout judged from tuning-period residuals only.
    bt_tune, _ = backtest_frame(players, teams, params, TUNE_SEASONS, min(TUNE_SEASONS) - 1, eng)
    vm_tune = VarianceModel.fit(bt_tune)
    bt_hold, _ = backtest_frame(players, teams, params, HOLDOUT_SEASONS, min(HOLDOUT_SEASONS) - 1, eng)
    m_tune, m_hold = metrics(bt_tune), metrics(bt_hold)
    # Walk-forward spread (each season judged by a fit that saw only earlier ones), plus the stricter
    # single-fit figure for comparison. QB and K still overshoot P90 under both: their 2023-2026 projections
    # run low (bias +0.71 / +0.48) and their standardized residuals are 7-12% wider than in the tune period,
    # and `fit` re-centres the residual shape so the projection stays the mean, which discards the bias.
    # Neither is a spread defect, so neither is patched here (see docs/EVALUATION.md).
    cov = interval_coverage(bt_hold, fit_walk_forward(bt_tune, bt_hold))
    cov_fixed = interval_coverage(bt_hold, vm_tune)
    log("holdout metrics:\n" + m_hold.round(3).to_string(index=False))
    log("holdout interval coverage (walk-forward):\n" + cov.round(3).to_string(index=False))
    log("holdout interval coverage (tune-only fit):\n" + cov_fixed.round(3).to_string(index=False))
    sm = synthetic_matchups(bt_hold, vm_tune)
    wc = win_calibration(sm)
    log("synthetic matchup Brier: " + ", ".join(f"{k}={v['brier']:.4f}" for k, v in wc.items()))

    # Production variance model: all backtested residuals.
    vm_prod = VarianceModel.fit(pd.concat([bt_tune, bt_hold]))
    by_season = bt_hold.groupby("season").apply(
        lambda g: pd.Series({
            "mae": (g.actual - g.proj)[relevant(g) & g.position.isin(SKILL) & g.baseline.notna()].abs().mean(),
            "baseline_mae": (g.actual - g.baseline)[relevant(g) & g.position.isin(SKILL)].abs().mean()}),
        include_groups=False).reset_index()
    report = {
        "params": params.to_dict(), "tuning_history": history,
        "tune_metrics": m_tune.to_dict("records"), "holdout_metrics": m_hold.to_dict("records"),
        "holdout_by_season": by_season.to_dict("records"),
        "holdout_coverage": cov.to_dict("records"),
        "holdout_coverage_fixed_fit": cov_fixed.to_dict("records"),
        "win_calibration": wc, "n_synthetic_matchups": len(sm),
        "correlations": {k: {"r": v, "n": vm_prod.corr_n.get(k)} for k, v in sorted(vm_prod.corr.items())},
        "tune_seasons": TUNE_SEASONS, "holdout_seasons": HOLDOUT_SEASONS,
    }
    (ARTIFACT_DIR / "params.json").write_text(json.dumps(params.to_dict(), indent=2))
    (ARTIFACT_DIR / "variance.json").write_text(json.dumps(vm_prod.to_dict()))
    (ARTIFACT_DIR / "backtest_report.json").write_text(json.dumps(report, indent=2, default=float))
    bt_hold.to_parquet(ARTIFACT_DIR / "holdout_predictions.parquet")
    return report
