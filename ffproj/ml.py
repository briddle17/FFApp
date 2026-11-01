"""Residual (stacking) correction on top of the structural projection.

Validated in scripts/ml_experiment.py: trained on 2019-2022 backtest frames, scored on 2023-2026.
Final = proj + HistGradientBoosting(actual - proj | legal pre-game features).

    model = fit(bt_train, val_season=2022)      # bt_train: backtest-style frame with `actual`
    bt["proj_ml"] = apply(model, bt)            # any frame with the same feature columns (no `actual` needed)
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor

from .backtest import relevant

POS = ["QB", "RB", "WR", "TE", "K", "DST"]
EXCLUDE = {"actual", "player_id", "game_id", "team", "opp", "season", "week", "position", "name",
           "player_name", "gsis_id", "game_date", "gameday"}
HGB_KW = dict(loss="squared_error", max_depth=3, max_leaf_nodes=8, min_samples_leaf=200, learning_rate=0.03,
              l2_regularization=10.0, random_state=0, early_stopping=False)


def feature_columns(df: pd.DataFrame) -> list[str]:
    return [c for c in df.columns if c not in EXCLUDE and pd.api.types.is_numeric_dtype(df[c])
            and not pd.api.types.is_bool_dtype(df[c]) and df[c].notna().any()]


def _design(df: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    X = df[cols].astype(float).copy()
    for p in POS:
        X["pos_" + p] = (df.position == p).astype(float).values
    X["week"] = df.week.astype(float).values
    return X


def fit(bt: pd.DataFrame, val_season: int | None = None, max_iter: int = 600) -> dict:
    """Fit on a backtest frame. Iteration count is chosen on `val_season` (default: last season in bt)."""
    bt = bt.reset_index(drop=True)
    cols = feature_columns(bt)
    X = _design(bt, cols)
    y = (bt.actual - bt.proj).values
    rows = relevant(bt).values
    val_season = val_season if val_season is not None else int(bt.season.max())
    va = rows & (bt.season == val_season).values
    tr = rows & (bt.season < val_season).values
    m = HistGradientBoostingRegressor(**HGB_KW, max_iter=max_iter).fit(X[tr], y[tr])
    curve = [np.mean((y[va] - p) ** 2) for p in m.staged_predict(X[va])]
    it = int(np.argmin(curve)) + 1
    if curve[it - 1] >= np.mean(y[va] ** 2):  # no validated gain: correction is zero
        return {"cols": cols, "model": None, "iters": 0}
    final = HistGradientBoostingRegressor(**HGB_KW, max_iter=it).fit(X[rows], y[rows])
    return {"cols": cols, "model": final, "iters": it}


def apply(model: dict, bt: pd.DataFrame) -> np.ndarray:
    """Corrected half-PPR projection (floored at 0 is the caller's choice; not applied here)."""
    if model["model"] is None:
        return bt.proj.values.copy()
    X = _design(bt.reset_index(drop=True), model["cols"])
    return bt.proj.values + model["model"].predict(X)
