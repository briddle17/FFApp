"""Fast variance calibration check: cached tune/holdout backtest frames -> holdout interval coverage + Brier.

    python scripts/eval_variance.py [--rebuild]
Variance is fit on tune-period residuals only; the holdout is only scored.
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd

from ffproj import backtest
from ffproj.config import ARTIFACT_DIR, HOLDOUT_SEASONS, TUNE_SEASONS
from ffproj.data import load_history
from ffproj.model import Engine, Params
from ffproj.variance import VarianceModel

CACHE = ARTIFACT_DIR / "_eval_cache"


def frames(rebuild=False):
    t, h = CACHE / "tune.parquet", CACHE / "hold.parquet"
    if not rebuild and t.exists() and h.exists():
        return pd.read_parquet(t), pd.read_parquet(h)
    players, teams, _ = load_history()
    params = Params(**json.loads((ARTIFACT_DIR / "params.json").read_text()))
    eng = Engine(players, teams, params)
    bt_t, _ = backtest.backtest_frame(players, teams, params, TUNE_SEASONS, min(TUNE_SEASONS) - 1, eng)
    bt_h, _ = backtest.backtest_frame(players, teams, params, HOLDOUT_SEASONS, min(HOLDOUT_SEASONS) - 1, eng)
    CACHE.mkdir(exist_ok=True)
    bt_t.to_parquet(t)
    bt_h.to_parquet(h)
    return bt_t, bt_h


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rebuild", action="store_true")
    ap.add_argument("--no-brier", action="store_true")
    a = ap.parse_args()
    bt_t, bt_h = frames(a.rebuild)
    vm = VarianceModel.fit(bt_t)
    print(backtest.interval_coverage(bt_h, vm).round(3).to_string(index=False))
    if not a.no_brier:
        wc = backtest.win_calibration(backtest.synthetic_matchups(bt_h, vm))
        print({k: round(v["brier"], 4) for k, v in wc.items()})


if __name__ == "__main__":
    main()
