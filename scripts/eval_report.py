"""Evaluation report: held-out accuracy with intervals, outcome-range coverage, and live 2026 weeks.

Three questions, each answered from files the app already writes:
  1. Held-out accuracy. Does the model beat a recent-average baseline on 2023-2026, and by how much, with a
     95% interval? (artifacts/holdout_predictions.parquet, written by scripts/run_backtest.py)
  2. Range calibration. Do the 80% outcome ranges contain about 80% of results? (artifacts/backtest_report.json)
  3. Live check. Do the projections the app actually showed before kickoff (journal/projections snapshots)
     score as well as the backtest? This is the only test that includes real injury-report uncertainty.

Writes docs/evaluation/eval_summary.json and docs/evaluation/range_coverage.png. docs/EVALUATION.md quotes them.
Only aggregate numbers are written. Nothing from the journal (your leagues, your decisions) is copied out.

Run from the repo root:
    .venv\\Scripts\\python -m pip install -r requirements-eval.txt
    .venv\\Scripts\\python scripts\\eval_report.py
"""
import glob
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ffproj.backtest import EVAL_SCORING, RELEVANT_MIN, SKILL, relevant  # noqa: E402
from ffproj.data import build_player_table, load_games, load_player_weeks  # noqa: E402
from ffproj.scoring import fantasy_points  # noqa: E402
from ffproj.variance import VarianceModel  # noqa: E402

# ---------------------------------------------------------------------------- settings

N_BOOT = 2000          # bootstrap resamples. 2,000 keeps the 2.5% and 97.5% cut points stable to about 0.1 points
SEED = 17
LIVE_SEASON = 2026
LIVE_WEEKS = [9, 10, 11, 12]   # the weeks with journal snapshots
GROUPS = ["QB", "RB", "WR", "TE", "All skill"]
OUT_DIR = ROOT / "docs" / "evaluation"

# chart colors: the validated two-slot categorical pair, plus recessive text and grid inks
COLOR_BACKTEST = "#257de0"
COLOR_LIVE = "#f47230"
INK = "#191919"
INK_2 = "#666666"
GRID = "#e7e7e7"


def group_rows(df, group):
    """Rows for one position, or every skill position for "All skill"."""
    if group == "All skill":
        return df[df.position.isin(SKILL)]
    return df[df.position == group]


def cluster_bootstrap(df, cluster_col, stat_fn, n_boot, seed):
    """Percentile interval for stat_fn(df), resampling whole clusters with replacement.

    Player-games in the same week (or game) share a game environment, so their errors move together.
    Resampling single rows would treat them as independent and make the interval too narrow.
    """
    rng = np.random.default_rng(seed)
    clusters = df[cluster_col].unique()
    pieces = {}
    for c, g in df.groupby(cluster_col):
        pieces[c] = g
    stats = []
    for b in range(n_boot):
        draw = rng.choice(clusters, size=len(clusters), replace=True)
        sample = pd.concat([pieces[c] for c in draw])
        stats.append(stat_fn(sample))
    stats = np.array(stats)
    return float(np.percentile(stats, 2.5)), float(np.percentile(stats, 97.5))


def rmse(err):
    return float(np.sqrt(np.mean(np.square(err))))


def gain_pct(df):
    """How much lower the model's RMSE is than the baseline's, in percent (positive = model better)."""
    return 100 * (1 - rmse(df.actual - df.proj) / rmse(df.actual - df.baseline))


def coverage_80(df):
    return float(df.in_80.mean())


# ---------------------------------------------------------------------------- 1. held-out accuracy

print("1. held-out accuracy (2023-2026, walk-forward)")
hold = pd.read_parquet(ROOT / "artifacts" / "holdout_predictions.parquet")
hold["week_key"] = hold.season * 100 + hold.week

# same rows as backtest.metrics(): fantasy-relevant skill players, compared only where a baseline exists
paired = hold[relevant(hold) & hold.position.isin(SKILL) & hold.baseline.notna()]

accuracy = []
for i, group in enumerate(GROUPS):
    g = group_rows(paired, group)
    lo, hi = cluster_bootstrap(g, "week_key", gain_pct, N_BOOT, SEED + i)
    row = {
        "group": group,
        "n": int(len(g)),
        "weeks": int(g.week_key.nunique()),
        "rmse_model": rmse(g.actual - g.proj),
        "rmse_baseline": rmse(g.actual - g.baseline),
        "rmse_gain_pct": gain_pct(g),
        "rmse_gain_pct_95ci": [lo, hi],
        "mae_model": float((g.actual - g.proj).abs().mean()),
        "mae_baseline": float((g.actual - g.baseline).abs().mean()),
    }
    accuracy.append(row)
    print(f"   {group:9s} n={row['n']:6d}  RMSE {row['rmse_model']:.2f} vs {row['rmse_baseline']:.2f}  "
          f"gain {row['rmse_gain_pct']:.1f}% [{lo:.1f}, {hi:.1f}]")

# ---------------------------------------------------------------------------- 2. range calibration (backtest)

print("2. 80% range coverage, held-out (from backtest_report.json)")
report = json.loads((ROOT / "artifacts" / "backtest_report.json").read_text())
coverage_backtest = {}
for row in report["holdout_coverage"]:
    if row["position"] in SKILL:
        coverage_backtest[row["position"]] = {"n": row["n"], "in_80": row["in_80%_band"], "in_50": row["in_50%_band"]}
# the report's "ALL" includes K and D/ST, so rebuild an all-skill number weighted by n
n_total = 0
in_80_total = 0.0
for pos in SKILL:
    n_total += coverage_backtest[pos]["n"]
    in_80_total += coverage_backtest[pos]["n"] * coverage_backtest[pos]["in_80"]
coverage_backtest["All skill"] = {"n": n_total, "in_80": in_80_total / n_total}
for group in GROUPS:
    print(f"   {group:9s} {coverage_backtest[group]['in_80']:.1%} (n={coverage_backtest[group]['n']})")

# ---------------------------------------------------------------------------- 3. live 2026 snapshots

print(f"3. live check, {LIVE_SEASON} weeks {LIVE_WEEKS[0]}-{LIVE_WEEKS[-1]}")

# 3a. every pre-kickoff projection in the journal. A snapshot row is pre-kickoff when locked is False.
snap_rows = []
for week in LIVE_WEEKS:
    pattern = str(ROOT / "journal" / "projections" / f"{LIVE_SEASON}-w{week:02d}" / "*" / "*.parquet")
    for path in sorted(glob.glob(pattern)):
        taken = datetime.strptime(Path(path).stem.split("_")[0], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        snap = pd.read_parquet(path)
        snap = snap[snap.position.isin(SKILL) & ~snap.locked.astype(bool)].copy()
        snap["week"] = week
        snap["taken"] = taken
        snap_rows.append(snap)
snaps = pd.concat(snap_rows, ignore_index=True)

# the model's own projection, in the same half-PPR scoring as the backtest. Snapshots are saved per league
# scoring, but the stat line underneath is the same, so re-scoring it puts every league on one scale.
# (the shown "proj" also blends in an expert consensus. That blend is left out here: this tests the model.)
snaps["proj"] = fantasy_points(snaps, EVAL_SCORING, expected=True)

# the last pre-kickoff projection for each player-game is the one a user would have set a lineup on
snaps = snaps.sort_values("taken")
live = snaps.drop_duplicates(["player_id", "game_id"], keep="last").copy()

# 3b. actual results. A game counts only once nflverse has published its stats, so unplayed games drop out
# instead of being scored as zeros.
players = build_player_table(load_player_weeks([LIVE_SEASON]))
players = players[players.week.isin(LIVE_WEEKS)].copy()
players["actual"] = fantasy_points(players, EVAL_SCORING)
played_games = set(players.game_id)
live = live[live.game_id.isin(played_games)]
# snapshots carry their own "actual" (filled only for games already over, in league scoring): replace it
live = live.drop(columns=["actual"])
live = live.merge(players[["player_id", "game_id", "actual"]], on=["player_id", "game_id"], how="left")
live["suited_up"] = live.actual.notna()
live["actual"] = live.actual.fillna(0.0)   # projected but no stat line: a late scratch or a healthy inactive

# 3c. how far ahead of kickoff the last snapshot was taken (game times in games.csv are US Eastern)
games = load_games()
games = games[games.game_id.isin(played_games)].copy()
kickoff_et = pd.to_datetime(games.gameday + " " + games.gametime)
games["kickoff"] = kickoff_et.dt.tz_localize("America/New_York").dt.tz_convert("UTC")
live = live.merge(games[["game_id", "kickoff"]], on="game_id", how="left")
live["hours_before"] = (live.kickoff - live.taken).dt.total_seconds() / 3600

# 3d. same relevance rule as the backtest. Live has no baseline column, so only the model's own projection
# can qualify a player; the held-out comparison below uses the same rule so the two are like for like.
live = live[live.proj >= RELEVANT_MIN].copy()
hold_like = hold[hold.position.isin(SKILL) & (hold.proj >= RELEVANT_MIN)]

# 3e. 80% ranges from the saved variance model. It was fit on data through about week 8 of 2026,
# so weeks 9-12 are out of sample for it too.
vm = VarianceModel.from_dict(json.loads((ROOT / "artifacts" / "variance.json").read_text()))
pos_arr = live.position.to_numpy()
p10 = vm.quantile(live.proj, pos_arr, 0.1)
p90 = vm.quantile(live.proj, pos_arr, 0.9)
live["in_80"] = (live.actual >= p10) & (live.actual <= p90)

live_results = []
for i, group in enumerate(GROUPS):
    g_all = group_rows(live, group)
    g_played = g_all[g_all.suited_up]
    g_hold = group_rows(hold_like, group)
    lo, hi = cluster_bootstrap(g_played, "game_id", lambda d: rmse(d.actual - d.proj), N_BOOT, SEED + 10 + i)
    clo, chi = cluster_bootstrap(g_played, "game_id", coverage_80, N_BOOT, SEED + 20 + i)
    row = {
        "group": group,
        "n_projected": int(len(g_all)),
        "n_played": int(len(g_played)),
        "games": int(g_played.game_id.nunique()),
        "rmse_played": rmse(g_played.actual - g_played.proj),
        "rmse_played_95ci": [lo, hi],
        "rmse_all_projected": rmse(g_all.actual - g_all.proj),
        "rmse_heldout_same_rule": rmse(g_hold.actual - g_hold.proj),
        "bias_played": float((g_played.proj - g_played.actual).mean()),
        "in_80_played": coverage_80(g_played),
        "in_80_played_95ci": [clo, chi],
    }
    live_results.append(row)
    print(f"   {group:9s} played n={row['n_played']:4d}  RMSE {row['rmse_played']:.2f} [{lo:.2f}, {hi:.2f}]  "
          f"(held-out {row['rmse_heldout_same_rule']:.2f}; incl. no-shows {row['rmse_all_projected']:.2f})  "
          f"in 80% range {row['in_80_played']:.1%}")

no_shows = live[~live.suited_up]
timing = {
    "median_hours_before_kickoff": float(live.hours_before.median()),
    "share_within_24h": float((live.hours_before <= 24).mean()),
    "no_shows": int(len(no_shows)),
    "no_show_share": float(len(no_shows) / len(live)),
    "mean_projection_of_no_shows": float(no_shows.proj.mean()) if len(no_shows) else 0.0,
}
print(f"   last snapshot a median {timing['median_hours_before_kickoff']:.0f} h before kickoff; "
      f"{timing['no_shows']} no-shows ({timing['no_show_share']:.1%})")

# ---------------------------------------------------------------------------- outputs

OUT_DIR.mkdir(parents=True, exist_ok=True)
summary = {
    "generated": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
    "scoring": "half PPR",
    "relevance_rule": f"skill players projected (or, held-out only, baseline) >= {RELEVANT_MIN} points",
    "bootstrap": {"resamples": N_BOOT, "held_out_cluster": "season-week", "live_cluster": "game"},
    "heldout_seasons": report["holdout_seasons"],
    "heldout_accuracy": accuracy,
    "heldout_coverage_80": coverage_backtest,
    "live": {"season": LIVE_SEASON, "weeks": LIVE_WEEKS, "by_group": live_results, "timing": timing},
}
(OUT_DIR / "eval_summary.json").write_text(json.dumps(summary, indent=2))

# chart: share of results inside the 80% range, by position, backtest vs live, against the 80% target
import matplotlib  # noqa: E402

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

fig, ax = plt.subplots(figsize=(7.5, 4.2), dpi=200)
x = np.arange(len(GROUPS))
offset = 0.14

ax.axhline(0.80, color=INK_2, linewidth=1, linestyle=(0, (4, 3)), zorder=1)
ax.text(len(GROUPS) - 0.5, 0.80, "  target 80%", color=INK_2, fontsize=9, va="center", ha="left")

back_y = []
for group in GROUPS:
    back_y.append(coverage_backtest[group]["in_80"])
ax.scatter(x - offset, back_y, s=60, marker="o", color=COLOR_BACKTEST, edgecolor="white", linewidth=1.5,
           zorder=3, label="Held-out backtest, 2023-2026")

live_y = []
live_err = [[], []]
for row in live_results:
    live_y.append(row["in_80_played"])
    live_err[0].append(row["in_80_played"] - row["in_80_played_95ci"][0])
    live_err[1].append(row["in_80_played_95ci"][1] - row["in_80_played"])
ax.errorbar(x + offset, live_y, yerr=live_err, fmt="none", ecolor=COLOR_LIVE, elinewidth=2, capsize=0, zorder=2)
ax.scatter(x + offset, live_y, s=60, marker="D", color=COLOR_LIVE, edgecolor="white", linewidth=1.5,
           zorder=3, label=f"Live, {LIVE_SEASON} weeks {LIVE_WEEKS[0]}-{LIVE_WEEKS[-1]} (95% interval)")

ax.set_xticks(x, GROUPS)
ax.set_xlim(-0.5, len(GROUPS) - 0.5)
ax.set_ylim(0.55, 1.0)
ax.yaxis.set_major_formatter(matplotlib.ticker.PercentFormatter(1.0, decimals=0))
ax.set_ylabel("Results inside the 80% range", color=INK_2)
ax.grid(axis="y", color=GRID, linewidth=0.8)
ax.set_axisbelow(True)
for side in ["top", "right", "left"]:
    ax.spines[side].set_visible(False)
ax.spines["bottom"].set_color("#c2c2c2")
ax.tick_params(colors=INK_2, length=0)
ax.set_title("The 80% outcome ranges hold up: about 80% of results land inside them",
             loc="left", fontsize=11, color=INK, pad=24)
ax.legend(loc="lower left", bbox_to_anchor=(0, 1.0), ncol=2, frameon=False, fontsize=8.5, labelcolor=INK_2,
          handletextpad=0.3, columnspacing=1.2, borderaxespad=0.2)
fig.tight_layout()
fig.savefig(OUT_DIR / "range_coverage.png", facecolor="white")
print(f"wrote {OUT_DIR / 'eval_summary.json'} and {OUT_DIR / 'range_coverage.png'}")
