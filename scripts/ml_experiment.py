"""ML-layer experiment: does ML on top of the structural model help out of sample?

    python scripts/ml_experiment.py [--rebuild]
Frames are cached in artifacts/ml_cache/ so comparisons stay fixed while model.py changes.
Train on tune seasons only; 2022 is the validation season for early stopping; holdout scored once.
"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.inspection import permutation_importance
from sklearn.linear_model import LinearRegression

from ffproj import backtest
from ffproj.config import ARTIFACT_DIR, HOLDOUT_SEASONS, TUNE_SEASONS

CACHE = ARTIFACT_DIR / "ml_cache"
SKILL = backtest.SKILL
POS = ["QB", "RB", "WR", "TE", "K", "DST"]
EXCLUDE = {"actual", "player_id", "game_id", "team", "opp", "season", "week", "position", "name",
           "player_name", "gsis_id", "game_date", "gameday"}


def frames(rebuild=False):
    t, h = CACHE / "bt_tune.parquet", CACHE / "bt_hold.parquet"
    if not rebuild and t.exists() and h.exists():
        return pd.read_parquet(t), pd.read_parquet(h)
    from ffproj.data import load_history
    from ffproj.live import load_params
    players, teams, _ = load_history()
    params = load_params()
    CACHE.mkdir(parents=True, exist_ok=True)
    bt_t, _ = backtest.backtest_frame(players, teams, params, TUNE_SEASONS, min(TUNE_SEASONS) - 1)
    bt_h, _ = backtest.backtest_frame(players, teams, params, HOLDOUT_SEASONS, min(HOLDOUT_SEASONS) - 1)
    bt_t.to_parquet(t)
    bt_h.to_parquet(h)
    return bt_t, bt_h


def feature_cols(df):
    return [c for c in df.columns if c not in EXCLUDE and pd.api.types.is_numeric_dtype(df[c])
            and not pd.api.types.is_bool_dtype(df[c])]


def design(df, cols):
    X = df[cols].astype(float).copy()
    for p in POS:
        X["pos_" + p] = (df.position == p).astype(float)
    X["week"] = df.week.astype(float)
    return X


def metric_row(d, pred):
    e = d.actual.values - pred
    return dict(n=len(d), rmse=np.sqrt(np.mean(e ** 2)), mae=np.mean(np.abs(e)), bias=-np.mean(e),
                r=np.corrcoef(pred, d.actual)[0, 1])


HGB_KW = dict(loss="squared_error", max_depth=3, max_leaf_nodes=8, min_samples_leaf=200, learning_rate=0.03,
              l2_regularization=10.0, random_state=0, early_stopping=False)


def fit_hgb(y, Xtr_mask, Xva_mask, X, fit_rows):
    """Choose #iterations on the validation season, then refit on all tune rows with that count."""
    m = HistGradientBoostingRegressor(**HGB_KW, max_iter=600).fit(X[Xtr_mask], y[Xtr_mask])
    curve = [np.mean((y[Xva_mask] - p) ** 2) for p in m.staged_predict(X[Xva_mask])]
    it = int(np.argmin(curve)) + 1
    final = HistGradientBoostingRegressor(**HGB_KW, max_iter=it).fit(X[fit_rows], y[fit_rows])
    return final, it, curve


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rebuild", action="store_true")
    a = ap.parse_args()
    tune, hold = frames(a.rebuild)
    tune = tune.reset_index(drop=True)
    hold = hold.reset_index(drop=True)
    print(f"tune {tune.shape}, hold {hold.shape}")
    cols = [c for c in feature_cols(tune) if c in hold.columns and tune[c].notna().any()]
    print("features:", cols)
    Xt, Xh = design(tune, cols), design(hold, cols)
    fit_rows = backtest.relevant(tune).values
    last = max(TUNE_SEASONS)
    tr = fit_rows & (tune.season < last).values
    va = fit_rows & (tune.season == last).values
    preds = {"structural": hold.proj.values.copy(), "baseline": hold.baseline.values.copy()}

    resid = (tune.actual - tune.proj).values
    m_res, it_res, cv = fit_hgb(resid, tr, va, Xt, fit_rows)
    print(f"residual HGB: iters={it_res} (val mse {min(cv):.3f} vs zero-correction {np.mean(resid[va] ** 2):.3f})")
    preds["resid_hgb"] = hold.proj.values + m_res.predict(Xh)
    act = tune.actual.values
    m_dir, it_dir, _ = fit_hgb(act, tr, va, Xt, fit_rows)
    print(f"direct HGB: iters={it_dir}")
    preds["direct_hgb"] = m_dir.predict(Xh)

    lin = hold.proj.values.copy()
    for p in POS:
        mt = (tune.position == p).values & fit_rows
        mh = (hold.position == p).values
        if mt.sum() < 20 or not mh.any():
            continue
        lr = LinearRegression().fit(tune.loc[mt, ["proj"]], tune.actual[mt])
        lin[mh] = lr.predict(hold.loc[mh, ["proj"]])
        print(f"  OLS {p}: actual = {lr.intercept_:.3f} + {lr.coef_[0]:.3f}*proj")
    preds["ols_recal"] = lin

    bl = hold.proj.values.copy()
    for p in POS:
        mt = (tune.position == p).values & fit_rows
        mh = (hold.position == p).values
        d = (tune.baseline - tune.proj)[mt].values
        y = (tune.actual - tune.proj)[mt].values
        w = float(np.clip(np.sum(d * y) / np.sum(d * d), 0, 1))
        bl[mh] = hold.proj[mh] + w * (hold.baseline[mh] - hold.proj[mh])
        print(f"  blend {p}: w_baseline={w:.3f}")
    preds["blend_base"] = bl

    rel = backtest.relevant(hold).values
    sk = hold.position.isin(SKILL).values & rel
    methods = list(preds)
    print("\n=== Holdout, skill positions (relevant rows) ===")
    print(pd.DataFrame({m: metric_row(hold[sk], preds[m][sk]) for m in methods}).T.round(4).to_string())
    for p in POS:
        sel = (hold.position == p).values & rel
        print(f"\n--- {p} ---")
        print(pd.DataFrame({m: metric_row(hold[sel], preds[m][sel]) for m in methods}).T.round(4).to_string())
    seasons = sorted(hold.season.unique())
    print("\n=== RMSE by holdout season (skill) ===")
    ps = pd.DataFrame({m: {s: metric_row(hold[sk & (hold.season == s).values], preds[m][sk & (hold.season == s).values])["rmse"]
                           for s in seasons} for m in methods})
    print(ps.round(4).to_string())
    print("\nRMSE minus structural (negative = better):")
    print(ps.sub(ps.structural, axis=0).round(4).to_string())

    print("\n=== Block bootstrap (season,week), 1000 resamples: RMSE(method) - RMSE(structural), skill ===")
    rng = np.random.default_rng(42)
    codes, uniq = pd.factorize(hold.season.astype(str) + "_" + hold.week.astype(str))
    nb = len(uniq)
    idx = [np.where((codes == b) & sk)[0] for b in range(nb)]
    cnt = np.array([len(i) for i in idx])
    se = {m: np.array([np.sum((hold.actual.values[i] - preds[m][i]) ** 2) for i in idx]) for m in methods}
    boots = rng.integers(0, nb, size=(1000, nb))
    base = np.sqrt(se["structural"][boots].sum(1) / cnt[boots].sum(1))
    rows = []
    for m in methods:
        if m == "structural":
            continue
        d = np.sqrt(se[m][boots].sum(1) / cnt[boots].sum(1)) - base
        lo, hi = np.percentile(d, [2.5, 97.5])
        better = int((ps[m] < ps.structural).sum())
        rows.append(dict(method=m, diff=metric_row(hold[sk], preds[m][sk])["rmse"] - metric_row(hold[sk], preds["structural"][sk])["rmse"],
                         lo=lo, hi=hi, seasons_better=f"{better}/{len(seasons)}", PASS=bool(hi < 0 and better >= 3)))
    print(pd.DataFrame(rows).round(4).to_string(index=False))

    print("\n=== Permutation importance, residual HGB, 2022 validation (MSE increase) ===")
    imp = HistGradientBoostingRegressor(**HGB_KW, max_iter=it_res).fit(Xt[tr], resid[tr])
    pi = permutation_importance(imp, Xt[va], resid[va], scoring="neg_mean_squared_error", n_repeats=10, random_state=0)
    print(pd.Series(pi.importances_mean, index=Xt.columns).sort_values(ascending=False).head(15).round(5).to_string())


if __name__ == "__main__":
    main()
