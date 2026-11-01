"""How much weight should the FantasyPros consensus get in our projections? ROS and weekly.

Blend definition (same as ros.expert_factors): within a position, the experts' k-th ranked player is given
our k-th highest projection; blended = (1 - w) * ours + w * that. w = 0 is our model, w = 1 the experts.

ROS part: uses artifacts/ros_backtest_rows.parquet (scripts/ros_backtest.py).
Weekly part: honest walk-forward weekly PPR projections (coefficients fit on earlier seasons, features from
earlier games, Vegas lines) vs the FantasyPros weekly ranking scraped that Friday, judged on actual PPR points.
Weekly rows are players who recorded a stat line (the engine's backtest population), so neither source is
credited for knowing who was inactive.

Checks for each: weight grid, by position, by season phase, leave-one-season-out choice of w, bootstrap
range of the best w, and pairwise accuracy (how often the source orders two similar players correctly).
Usage: python scripts/blend_analysis.py   (writes artifacts/blend_analysis.json)
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np
import pandas as pd
from scipy.stats import spearmanr

from ffproj import market
from ffproj.config import ARTIFACT_DIR
from ffproj.data import load_history
from ffproj.model import Engine, Params, actual_dst
from ffproj.scoring import fantasy_points, preset

W = np.round(np.arange(0, 1.01, 0.1), 2)
SKILL = ["QB", "RB", "WR", "TE"]
TOP = {"QB": 24, "RB": 48, "WR": 60, "TE": 24, "K": 16, "DST": 16}
WEEKLY_PAGES = {"weekly-qb": "QB", "weekly-rb": "RB", "weekly-wr": "WR", "weekly-te": "TE", "weekly-k": "K",
                "weekly-dst": "DST"}
rng = np.random.default_rng(0)
t0 = time.time()


def blend_grid(R: pd.DataFrame, keys: list[str], ours: str = "ours") -> pd.DataFrame:
    """One row per (split, w): rank correlation, MAE and close-pair accuracy of the blend vs actual."""
    out = []
    for k, g in R.groupby(keys):
        if len(g) < 6:
            continue
        o = g[ours].to_numpy(float)
        a = g.actual.to_numpy(float)
        srt = np.sort(o)[::-1]
        e = srt[g.pos_rank.rank(method="first").astype(int).to_numpy() - 1]
        # close pairs: players within 6 expert ranks of each other (the trades / start-sit calls that matter)
        r = g.pos_rank.to_numpy()
        i, j = np.triu_indices(len(g), 1)
        close = (np.abs(r[i] - r[j]) <= 6) & (a[i] != a[j])
        for w in W:
            b = (1 - w) * o + w * e
            pair = np.mean(np.sign(b[i][close] - b[j][close]) == np.sign(a[i][close] - a[j][close])) \
                if close.any() else np.nan
            out.append(dict(zip(keys, k if isinstance(k, tuple) else (k,))) |
                       {"w": w, "rho": spearmanr(b, a).statistic, "mae": float(np.abs(b - a).mean()),
                        "pair": pair, "n": len(g)})
    return pd.DataFrame(out)


def analyse(G: pd.DataFrame, label: str) -> dict:
    sk = G[G.position.isin(SKILL)]
    res = {"grid_skill": sk.groupby("w")[["rho", "mae", "pair"]].mean().round(4).reset_index().to_dict("records"),
           "grid_by_position": G.groupby(["position", "w"])[["rho", "mae"]].mean().round(4).reset_index()
           .to_dict("records")}
    best_pos = {}
    for pos, g in G.groupby("position"):
        m = g.groupby("w")[["rho", "mae"]].mean()
        best_pos[pos] = {"best_w_rho": float(m.rho.idxmax()), "best_w_mae": float(m.mae.idxmin()),
                         "rho_at_best": round(float(m.rho.max()), 4), "rho_at_0.5": round(float(m.rho.loc[0.5]), 4),
                         "rho_ours": round(float(m.rho.loc[0.0]), 4), "rho_experts": round(float(m.rho.loc[1.0]), 4)}
    res["best_by_position"] = best_pos
    # Phase of season (ROS: as-of week; weekly: week of season).
    ph = "asof" if "asof" in G else "week"
    phase = G.assign(phase=pd.cut(G[ph], [0, 6, 11, 22], labels=["early", "mid", "late"]))
    res["best_by_phase"] = {str(p): float(g[g.position.isin(SKILL)].groupby("w").rho.mean().idxmax())
                            for p, g in phase.groupby("phase", observed=True)}
    # Leave one season out: pick w (global skill, and per position) on the other seasons, score the held-out one.
    cv = []
    for s in sorted(G.season.unique()):
        tr, te = G[G.season != s], G[G.season == s]
        w_glob = tr[tr.position.isin(SKILL)].groupby("w").rho.mean().idxmax()
        w_pos = {p: g.groupby("w").rho.mean().idxmax() for p, g in tr.groupby("position")}
        t = te.groupby(["position", "w"]).rho.mean()
        sk_pos = [p for p in SKILL if p in te.position.unique()]
        cv.append({"season": int(s), "w_global": float(w_glob),
                   "rho_cv_global": float(np.mean([t[(p, w_glob)] for p in sk_pos])),
                   "rho_cv_per_position": float(np.mean([t[(p, w_pos[p])] for p in sk_pos])),
                   "rho_fixed_0.5": float(np.mean([t[(p, 0.5)] for p in sk_pos])),
                   "rho_ours": float(np.mean([t[(p, 0.0)] for p in sk_pos])),
                   "rho_experts": float(np.mean([t[(p, 1.0)] for p in sk_pos]))})
    res["loso"] = cv
    # Bootstrap the best skill-position w over splits.
    split_keys = [c for c in G.columns if c in ("season", "asof", "week", "position")]
    piv = sk.pivot_table(index=split_keys, columns="w", values="rho")
    best = [piv.iloc[rng.integers(0, len(piv), len(piv))].mean().idxmax() for _ in range(2000)]
    res["bootstrap_best_w"] = {"p5": float(np.percentile(best, 5)), "median": float(np.median(best)),
                               "p95": float(np.percentile(best, 95)),
                               "share": {str(k): round(v, 3) for k, v in pd.Series(best).value_counts(normalize=True)
                                         .sort_index().items()}}
    res["half_beats_ours"] = round(float((piv[0.5] > piv[0.0]).mean()), 3)
    res["half_beats_experts"] = round(float((piv[0.5] > piv[1.0]).mean()), 3)
    res["splits"] = int(len(piv))
    print(f"\n===== {label} =====")
    print(pd.DataFrame(res["grid_skill"]).to_string(index=False))
    print(pd.DataFrame(best_pos).T.to_string())
    print("by phase:", res["best_by_phase"])
    print(pd.DataFrame(cv).round(4).to_string(index=False))
    print("bootstrap best w:", res["bootstrap_best_w"])
    return res


# ---------------------------------------------------------------------------- ROS
R = pd.read_parquet(ARTIFACT_DIR / "ros_backtest_rows.parquet").rename(columns={"ours_avg": "ours"})
ros_res = analyse(blend_grid(R, ["season", "asof", "position"]), "REST OF SEASON (2021-25, as of wk 4-12)")

# ---------------------------------------------------------------------------- weekly
PPR = preset("ppr")
players, teams, _ = load_history()
eng = Engine(players, teams, Params())
seasons = [2021, 2022, 2023, 2024, 2025]
proj = []
for s in seasons:
    f = eng.fit(s - 1)
    p = eng.predict(f, mask_players=lambda d: (d.season == s) & d.valid, mask_teams=lambda d: (d.season == s) & d.valid)
    p["ours"] = fantasy_points(p, PPR, expected=True)
    proj.append(p[["player_id", "game_id", "season", "week", "position", "ours"]])
proj = pd.concat(proj)
act_p = players[players.season.isin(seasons)].assign(actual=lambda d: fantasy_points(d, PPR))
act_d = actual_dst(eng.tf[eng.tf.season.isin(seasons)])
act_d["actual"] = fantasy_points(act_d, PPR)
act = pd.concat([act_p[["player_id", "game_id", "actual"]], act_d[["player_id", "game_id", "actual"]]])
proj = proj.merge(act, on=["player_id", "game_id"])
print("weekly projections", len(proj), round(time.time() - t0, 1), flush=True)

hist = market.ecr_history.__wrapped__() if hasattr(market.ecr_history, "__wrapped__") else None
h = pd.read_parquet(Path(market.CACHE_DIR) / "db_fpecr.parquet")
h = h[h.page_type.isin(WEEKLY_PAGES)].assign(d=lambda x: pd.to_datetime(x.scrape_date))
gd = teams[teams.season.isin(seasons)].groupby(["season", "week"]).gameday.min().reset_index()
gd["gameday"] = pd.to_datetime(gd.gameday)
rows = []
for r in gd.itertuples():
    snap = h[(h.d > r.gameday) & (h.d <= r.gameday + pd.Timedelta(days=3))]
    if snap.empty:
        continue
    snap = snap[snap.d == snap.d.min()].copy()
    snap["position"] = snap.page_type.map(WEEKLY_PAGES)
    snap = market._key_ecr(snap)
    snap["pos_rank"] = snap.groupby("position").ecr.rank(method="first")
    snap = snap[snap.pos_rank <= snap.position.map(TOP)][["player_id", "position", "pos_rank"]]
    m = snap.merge(proj[(proj.season == r.season) & (proj.week == r.week)].drop(columns="position"),
                   on="player_id").drop_duplicates("player_id")
    rows.append(m.assign(season=r.season, week=r.week))
WK = pd.concat(rows, ignore_index=True)
print("weekly rows", len(WK), "weeks", WK.groupby(["season", "week"]).ngroups, round(time.time() - t0, 1), flush=True)
wk_res = analyse(blend_grid(WK, ["season", "week", "position"]), "WEEKLY (2021-25)")
wk_hold = analyse(blend_grid(WK[WK.season >= 2023], ["season", "week", "position"]),
                  "WEEKLY, model holdout seasons only (2023-25)")

ARTIFACT_DIR.mkdir(exist_ok=True)
(ARTIFACT_DIR / "blend_analysis.json").write_text(json.dumps(
    {"ros": ros_res, "weekly": wk_res, "weekly_holdout": wk_hold}, indent=1, default=float))
print("total", round(time.time() - t0, 1))
