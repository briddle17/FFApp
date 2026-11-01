"""Rest-of-season backtest: our ROS projections vs FantasyPros expert consensus vs a naive baseline.

For each holdout season and trade-deadline-ish week X:
  * our view is built from history truncated before week X (lines posted through X+1, rosters/IR as of X);
  * ECR is the FantasyPros ROS scrape taken during week X (Friday, after Thursday's game);
  * both are judged on actual PPR points over weeks X+1..17 (the window neither has seen).
Ranking quality is Spearman / Kendall within position among the players ECR ranks as relevant, which is
what a trade decision needs ("is A better than B the rest of the way?").

Usage: python scripts/ros_backtest.py [--quick]
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np
import pandas as pd
from scipy.stats import kendalltau, spearmanr

from ffproj import market, ros
from ffproj.config import ARTIFACT_DIR
from ffproj.data import load_history, load_roster_weekly
from ffproj.live import project_week
from ffproj.model import Params, actual_dst, team_features
from ffproj.scoring import fantasy_points, preset

PPR = preset("ppr")
SEASONS = [2021, 2022, 2023, 2024, 2025]
ASOF = [4, 6, 8, 10, 12]
TOP = {"QB": 24, "RB": 48, "WR": 60, "TE": 24, "K": 16, "DST": 16}
QUICK = "--quick" in sys.argv
RIDGE = next((float(a.split("=")[1]) for a in sys.argv if a.startswith("--ridge=")), None)
if RIDGE is not None:
    ros.RATING_RIDGE = RIDGE
TAG = "" if RIDGE is None else f"_ridge{RIDGE:g}"
if QUICK:
    SEASONS, ASOF = [2025], [8]

t0 = time.time()
players, teams, _ = load_history()
hist = market.ecr_history()
hist = hist.assign(d=pd.to_datetime(hist.scrape_date))
tf_all = team_features(teams, Params())
act_dst = actual_dst(tf_all)
print("loaded", round(time.time() - t0, 1), flush=True)


def actual_ros(season, first, last=ros.LAST_WEEK):
    p = players[(players.season == season) & players.week.between(first, last)]
    p = p.assign(pts=fantasy_points(p, PPR))[["player_id", "pts", "week"]]
    d = act_dst[act_dst.season == season] if "season" in act_dst else act_dst.merge(
        teams[["game_id", "season", "week"]].drop_duplicates("game_id"), on="game_id")
    d = d[(d.season == season) & d.week.between(first, last)]
    d = d.assign(pts=fantasy_points(d, PPR))[["player_id", "pts", "week"]]
    a = pd.concat([p, d])
    return a.groupby("player_id").agg(actual=("pts", "sum"), games=("week", "nunique"))


def ecr_asof(season, week):
    gd = pd.to_datetime(teams[(teams.season == season) & (teams.week == week)].gameday).min()
    snap = hist[(hist.d > gd) & (hist.d <= gd + pd.Timedelta(days=4))]
    if snap.empty:
        return None, None
    day = snap.d.min()
    return market.shape_ecr(snap[snap.d == day]), str(day.date())


def baseline_ppg(season, week):
    p = players[(players.season == season) & (players.week < week)]
    p = p.assign(pts=fantasy_points(p, PPR))
    return p.groupby("player_id").pts.mean()


def our_ros(season, week, fill: bool):
    pl, tm = ros.truncate(players, teams, season, week, lines_through=week + 1)
    if fill:
        tm = ros.fill_lines(tm, season)
    tot = None
    for w in range(week + 1, ros.LAST_WEEK + 1):
        pr = project_week(pl, tm, season, w, PPR, asof=week)
        s = pr.groupby("player_id").proj.sum()
        tot = s if tot is None else tot.add(s, fill_value=0)
    return tot


def ir_availability(season, week):
    """Of players on reserve/IR at week X, the share of weeks X+1..17 they were back on the active roster."""
    r = load_roster_weekly(season)
    on = set(r[(r.week == week) & (r.status == "RES")].gsis_id.dropna())
    later = r[r.gsis_id.isin(on) & r.week.between(week + 1, ros.LAST_WEEK)]
    act = later.assign(a=later.status.eq("ACT")).groupby("week").a.mean()
    return {"n": len(on), "by_weeks_ahead": {int(w - week): round(float(v), 3) for w, v in act.items()}}


rows, summary, ir = [], [], {}
for season in SEASONS:
    for X in ASOF:
        e, day = ecr_asof(season, X)
        if e is None:
            print("no ECR scrape for", season, X)
            continue
        a = actual_ros(season, X + 1)
        base = baseline_ppg(season, X)
        ours_avg = our_ros(season, X, fill=False)
        ours_fill = our_ros(season, X, fill=True)
        ir[f"{season}-{X}"] = ir_availability(season, X)
        df = e[["player_id", "name", "position", "pos_rank", "ovr_rank"]].copy()
        df["ours_avg"] = df.player_id.map(ours_avg).fillna(0.0)
        df["ours_fill"] = df.player_id.map(ours_fill).fillna(0.0)
        df["ppg"] = df.player_id.map(base)
        df = df.join(a, on="player_id")
        df["actual"] = df.actual.fillna(0.0)
        df["season"], df["asof"], df["ecr_date"] = season, X, day
        df = df[df.pos_rank <= df.position.map(TOP)]
        rows.append(df)
        for pos, g in df.groupby("position"):
            g = g.copy()
            g["blend"] = (g.ours_fill.rank(ascending=False) + g.pos_rank) / 2  # rank average
            rec = {"season": season, "asof": X, "position": pos, "n": len(g)}
            for name, score in [("ecr", -g.pos_rank), ("ours_avg", g.ours_avg), ("ours_fill", g.ours_fill),
                                ("ppg", g.ppg.fillna(0)), ("blend", -g.blend)]:
                rec[f"rho_{name}"] = spearmanr(score, g.actual).statistic
                rec[f"tau_{name}"] = kendalltau(score, g.actual).statistic
            summary.append(rec)
        print(season, X, day, "done", round(time.time() - t0, 1), flush=True)

S = pd.DataFrame(summary)
R = pd.concat(rows, ignore_index=True)
cols = [c for c in S.columns if c.startswith(("rho_", "tau_"))]
by_pos = S.groupby("position")[cols].mean().round(3)
overall = S[cols].mean().round(3)
print(by_pos.to_string())
print(overall.to_string())

# Calibration of our point totals (are we biased by position?) on the evaluated rows.
R["err_fill"] = R.ours_fill - R.actual
calib = R.groupby("position").agg(mean_ours=("ours_fill", "mean"), mean_actual=("actual", "mean"),
                                   mae=("err_fill", lambda e: e.abs().mean())).round(1)
print(calib.to_string())
print(json.dumps(ir, indent=1)[:2000])


def blend_table(R: pd.DataFrame, src: str = "ours_avg") -> pd.DataFrame:
    """The blend the app uses (ros.expert_factors): experts' position rank mapped onto our point totals, mixed
    with ours at weight w. Judged on rank correlation and absolute error vs actual ROS points."""
    out = []
    for (s, x, pos), g in R.groupby(["season", "asof", "position"]):
        srt = np.sort(g[src].to_numpy())[::-1]
        ecr_pts = srt[g.pos_rank.rank(method="first").astype(int).to_numpy() - 1]
        for wgt in (0.0, 0.3, 0.5, 0.7, 1.0):
            b = (1 - wgt) * g[src].to_numpy() + wgt * ecr_pts
            out.append({"season": s, "asof": x, "position": pos, "w_ecr": wgt,
                        "rho": spearmanr(b, g.actual).statistic, "mae": float(np.abs(b - g.actual).mean())})
    return pd.DataFrame(out)


B = blend_table(R)
blend_pos = B.groupby(["position", "w_ecr"])[["rho", "mae"]].mean().round(3).reset_index()
skill = B[B.position.isin(["QB", "RB", "WR", "TE"])].groupby("w_ecr")[["rho", "mae"]].mean().round(3).reset_index()
piv = B.pivot_table(index=["season", "asof", "position"], columns="w_ecr", values="rho")
blend = {"by_position": blend_pos.to_dict("records"), "skill": skill.to_dict("records"),
         "half_beats_ours": round(float((piv[0.5] > piv[0.0]).mean()), 3),
         "half_beats_experts": round(float((piv[0.5] > piv[1.0]).mean()), 3), "splits": int(len(piv))}
print(skill.to_string())

if not QUICK:
    ARTIFACT_DIR.mkdir(exist_ok=True)
    R.to_parquet(ARTIFACT_DIR / f"ros_backtest_rows{TAG}.parquet")
    (ARTIFACT_DIR / f"ros_backtest{TAG}.json").write_text(json.dumps({
        "seasons": SEASONS, "asof_weeks": ASOF, "top": TOP,
        "by_position": by_pos.reset_index().to_dict("records"), "overall": overall.to_dict(),
        "by_split": S.round(3).to_dict("records"), "calibration": calib.reset_index().to_dict("records"),
        "ir_availability": ir, "blend": blend}, indent=1))
print("total", round(time.time() - t0, 1))
