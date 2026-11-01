"""Live-mode backtest: re-run the *live* pipeline (roster pool, injury report, appearance rates) as it would
have looked before each past week, and score it against what happened.

The regular backtest only projects players who ended up with a stat line, so it cannot see problems in how
the live player pool is built (e.g. 53-man depth charts diluting real roles). This one can.

    python scripts/live_mode_backtest.py --season 2025 --weeks 3-18
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from ffproj.data import load_history  # noqa: E402
from ffproj.live import project_week  # noqa: E402
from ffproj.scoring import fantasy_points, preset  # noqa: E402

SKILL = ["QB", "RB", "WR", "TE"]



def as_of(players, teams, season, week):
    """History truncated before (season, week); that week's games look unplayed."""
    before = (players.season < season) | ((players.season == season) & (players.week < week))
    t = teams[(teams.season < season) | ((teams.season == season) & (teams.week <= week))].copy()
    wk = (t.season == season) & (t.week == week)
    keep = {"game_id", "season", "week", "game_type", "gameday", "total_line", "roof", "temp", "wind", "team",
            "opp", "margin_line", "is_home", "implied", "opp_implied", "qb_id", "played"}
    cols = [c for c in t.columns if c not in keep and t[c].dtype.kind in "fiu"]
    t.loc[wk, cols] = np.nan
    t.loc[wk, "played"] = False
    return players[before], t


def run(season, weeks, scoring_name="half"):
    players, teams, _ = load_history()
    s = preset(scoring_name)
    actual = players[players.season == season].copy()
    actual["actual_pts"] = fantasy_points(actual, s)
    rows = []
    for w in weeks:
        pl, tm = as_of(players, teams, season, w)
        p = project_week(pl, tm, season, w, s)
        p = p[p.position.isin(SKILL) & ~p.locked]
        a = actual[actual.week == w][["player_id", "actual_pts"]]
        m = p.merge(a, on="player_id", how="left")
        m["actual_pts"] = m.actual_pts.fillna(0.0)  # live: projected but did not play -> scored 0
        m["week"] = w
        rows.append(m)
        print(f"week {w}: {len(m)} projected", flush=True)
    return pd.concat(rows, ignore_index=True)


def report(df):
    rel = df[df.proj >= 5]
    out = []
    for pos, g in list(rel.groupby("position")) + [("ALL", rel)]:
        e = g.proj - g.actual_pts
        out.append({"position": pos, "n": len(g), "mae": e.abs().mean(), "bias": e.mean(),
                    "r": np.corrcoef(g.proj, g.actual_pts)[0, 1]})
    print(pd.DataFrame(out).round(3).to_string(index=False))
    df = df[df.position.isin(["RB", "WR", "TE"])].copy()
    df["tier"] = pd.qcut(df.tshare.rank(method="first"), 10, labels=False)
    g = df.groupby("tier").agg(tshare=("tshare", "mean"), proj=("proj", "mean"), actual=("actual_pts", "mean"))
    g["bias"] = g.proj - g.actual
    print("by projected target-share decile (RB/WR/TE):")
    print(g.round(3).to_string())


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--season", type=int, default=2025)
    ap.add_argument("--weeks", default="3-18")
    a = ap.parse_args()
    lo, hi = map(int, a.weeks.split("-"))
    res = run(a.season, range(lo, hi + 1))
    report(res)
    out = Path(__file__).resolve().parent.parent / "artifacts" / f"live_mode_{a.season}.parquet"
    res.to_parquet(out)
