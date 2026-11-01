"""Rest-of-season calibration: are ROS projections too spread out, and what linear fix holds up out of sample?

Uses the ROS backtest rows (scripts/ros_backtest.py): every expert-ranked player, seasons 2021-25, as-of weeks
4/6/8/10/12. The app's ROS number is the expert blend, so it is rebuilt here exactly as ros.expert_blend does
at the ROS level (the experts' k-th player gets our k-th highest total, then 50/50).

Fit per position, on rates per remaining week:  actual_rate = a + b * proj_rate   (b < 1 = shrink toward the
middle). Checked leave-one-season-out: fit on four seasons, score the fifth. Writes
artifacts/ros_calibration.json with coefficients fit on all seasons, plus the evaluation.
Usage: python scripts/ros_calibration.py
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np
import pandas as pd

from ffproj.config import ARTIFACT_DIR
from ffproj.ros import EXPERT_WEIGHT

pd.set_option("display.width", 200)
r = pd.read_parquet(ARTIFACT_DIR / "ros_backtest_rows.parquet")
r = r[r.ours_avg.notna() & r.actual.notna()].copy()
# Rates per remaining fantasy week (weeks asof+1 .. 17), not per game played: dividing by games played would
# reward exactly the players who got hurt.
r["weeks"] = 17 - r["asof"]


def blend(g: pd.DataFrame) -> pd.Series:
    ranked = np.sort(g.ours_avg.to_numpy())[::-1]
    k = g.pos_rank.rank(method="first").astype(int).to_numpy() - 1
    return (1 - EXPERT_WEIGHT) * g.ours_avg + EXPERT_WEIGHT * ranked[k]


r["proj"] = r.groupby(["season", "asof", "position"], group_keys=False).apply(blend)
r["x"], r["y"] = r.proj / r.weeks, r.actual / r.weeks
r["tier"] = r.groupby(["season", "asof", "position"]).proj.rank(ascending=False, method="first")
r["tierb"] = pd.cut(r.tier, [0, 6, 12, 24, 36, 60, 999], labels=["1-6", "7-12", "13-24", "25-36", "37-60", "61+"])


def fit(d: pd.DataFrame) -> tuple[float, float]:
    w = d.weeks.to_numpy(float)
    X = np.c_[np.ones(len(d)), d.x]
    a, b = np.linalg.lstsq(X * np.sqrt(w)[:, None], d.y * np.sqrt(w), rcond=None)[0]
    return float(a), float(b)


def apply(d: pd.DataFrame, coef: dict) -> pd.Series:
    a = d.position.map(lambda p: coef[p][0])
    b = d.position.map(lambda p: coef[p][1])
    return np.maximum(a + b * d.x, 0.0) * d.weeks


positions = sorted(r.position.unique())
# Leave one season out.
r["cal"] = np.nan
for s in sorted(r.season.unique()):
    train = r[r.season != s]
    coef = {p: fit(train[train.position == p]) for p in positions}
    m = r.season == s
    r.loc[m, "cal"] = apply(r[m], coef)


def report(d: pd.DataFrame) -> pd.Series:
    return pd.Series({"n": len(d), "bias_raw": (d.actual - d.proj).mean(), "bias_cal": (d.actual - d.cal).mean(),
                      "mae_raw": (d.actual - d.proj).abs().mean(), "mae_cal": (d.actual - d.cal).abs().mean()})


by_pos = r.groupby("position").apply(report)
by_tier = r[r.position.isin(["QB", "RB", "WR", "TE"])].groupby(["position", "tierb"], observed=True).apply(report)
by_season = r.groupby("season").apply(report)
overall = report(r)
print("Leave-one-season-out (ROS totals, points):")
print(by_pos.round(2).to_string())
print(by_tier.round(2).to_string())
print(by_season.round(2).to_string())
print(overall.round(3).to_string())

# Does the shrinkage depend on how far ahead we look?
print("\nslope b by as-of week (all seasons):")
print(pd.DataFrame({p: {w: round(fit(g[g.position == p])[1], 3) for w, g in r.groupby("asof")} for p in positions}))

# Which positions to apply: only those where the out-of-sample fit lowers ROS error AND does not hurt the
# cross-position ranking (flex and trade values depend on it). A plain level factor per position was also
# tried and made both worse: the average miss is mostly season-to-season scoring swings, not a stable lean.
from scipy.stats import spearmanr

def rho(col: str) -> float:
    sk = r[r.position.isin(["QB", "RB", "WR", "TE"])]
    return float(sk.groupby(["season", "asof"]).apply(lambda g: spearmanr(g[col], g.actual).statistic).mean())


decision = {}
for p in positions:
    m = r.position == p
    gain = float((r.actual[m] - r.proj[m]).abs().mean() - (r.actual[m] - r.cal[m]).abs().mean())
    col = f"only_{p}"
    r[col] = np.where(m, r.cal, r.proj)
    decision[p] = {"mae_gain": gain, "rho_raw": rho("proj"), "rho_with": rho(col) if p in ("QB", "RB", "WR", "TE") else None}
apply_pos = [p for p, d in decision.items() if d["mae_gain"] > 0.25 and (d["rho_with"] is None or d["rho_with"] >= d["rho_raw"])
             and p not in ("K", "DST")]
print("per-position decision:", {p: {k: round(v, 4) if v is not None else None for k, v in d.items()} for p, d in decision.items()})
print("apply:", apply_pos)

coef = {p: fit(r[r.position == p]) for p in positions}
print("\nfinal coefficients (actual per game = a + b x projected per game):",
      {p: (round(a, 3), round(b, 3)) for p, (a, b) in coef.items()})
out = {"coef": {p: {"a": a, "b": b} for p, (a, b) in coef.items()},
       "loso": {"overall": overall.to_dict(), "by_position": by_pos.reset_index().to_dict("records"),
                "by_season": by_season.reset_index().to_dict("records")},
       "seasons": sorted(int(x) for x in r["season"].unique()), "asof_weeks": sorted(int(w) for w in r["asof"].unique()),
       "expert_weight": EXPERT_WEIGHT, "apply": apply_pos, "decision": decision,
       # Fit domain: below this weekly projection the map is not applied (deep players were not in the sample).
       "x_min": {p: float(r[r.position == p].x.quantile(0.05)) for p in positions},
       # Above this the line is not extrapolated: the player loses the same points as at x_max, no more (the
       # few projections up there are elite players the straight-line fit would over-shrink).
       "x_max": {p: float(r[r.position == p].x.quantile(0.95)) for p in positions}}
(ARTIFACT_DIR / "ros_calibration.json").write_text(json.dumps(out, indent=1, default=float))
print("wrote", ARTIFACT_DIR / "ros_calibration.json")
