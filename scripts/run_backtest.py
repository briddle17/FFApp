"""Tune on TUNE_SEASONS, evaluate once on HOLDOUT_SEASONS, write artifacts/ for the app.

    python scripts/run_backtest.py            # tune + report
    python scripts/run_backtest.py --no-tune  # default params, just report
"""
import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ffproj import backtest
from ffproj.data import load_history


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-tune", action="store_true")
    ap.add_argument("--refresh", action="store_true", help="re-download current-season data")
    args = ap.parse_args()
    t0 = time.time()
    players, teams, _ = load_history(force=args.refresh)
    backtest.run(players, teams, do_tune=not args.no_tune, log=lambda s: print(s, flush=True))
    print(f"done in {time.time() - t0:.0f}s -> artifacts/")


if __name__ == "__main__":
    main()
