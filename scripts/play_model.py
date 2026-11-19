"""Chance to play for Questionable / Doubtful players, fitted on nflverse history.

Data: the weekly injury report (nflverse keeps ONE row per player-week: the final report status plus the last
practice status of the week), weekly player stats (a stat line = he played) and the schedule.
Population: fantasy-relevant QB/RB/WR/TE (averaging MIN_PPG half-PPR in his games so far this season, at least
two games, as in scripts/injury_model.py) listed Questionable or Doubtful for a game his team played. K is left
out (too few rows). Relevance matters: a deep backup listed Questionable would not have played anyway, and the
projection engine already carries that in the appearance rate (live.appearance_rates).
Key: report status x last practice (DNP / Limited / Full) x position. Cell rates are shrunk toward the coarser
cell (status x practice, then status) with SHRINK pseudo-games, so a thin cell (Doubtful TE with full practice)
borrows from its neighbours instead of reporting 0/1.
Quarterbacks get their own base rate (status x QB, shrunk toward nothing: 0.52 in sample against 0.70 for the other
positions), their cells shrink toward it, and their games are weighted by recency (half-life QB_HALF_LIFE seasons):
the QB rate fell from about 0.75 in 2016-17 to 0.3 in 2024-26, a shift a model fitted on 2016-2023 cannot see.

Validation: fit on seasons <= TRAIN_END, score every later completed game. Brier score and a calibration table
against the app's old behaviour: Questionable treated as playing (p = 1), Doubtful treated as out (p = 0).
Output: artifacts/play_model.json (fit on everything) and research/play_model_validation.txt.
Usage: python scripts/play_model.py
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import numpy as np
import pandas as pd

from ffproj.config import ARTIFACT_DIR
from ffproj.data import current_season, load_injuries, load_player_weeks

FIRST = 2016
TRAIN_END = 2023
MIN_PPG = 7.0
SHRINK = 12.0
QB_HALF_LIFE = 2.0     # seasons: Questionable QBs sit more than any other position, and more every year (0.8 -> 0.3 play rate 2016 -> 2025)
SKILL = ["QB", "RB", "WR", "TE"]
STATUSES = ["Questionable", "Doubtful"]
PRACTICE = {"Did Not Participate In Practice": "DNP", "Limited Participation in Practice": "Limited",
            "Full Participation in Practice": "Full"}


def half_ppr(s: pd.DataFrame) -> pd.Series:
    f = lambda c: s[c].fillna(0) if c in s else 0  # noqa: E731
    return (0.04 * f("passing_yards") + 4 * f("passing_tds") - 2 * f("passing_interceptions")
            + 0.1 * (f("rushing_yards") + f("receiving_yards")) + 6 * (f("rushing_tds") + f("receiving_tds"))
            + 0.5 * f("receptions") - 2 * (f("rushing_fumbles_lost") + f("receiving_fumbles_lost")))


def build_rows(last: int) -> pd.DataFrame:
    """One row per relevant player listed Questionable / Doubtful: season, week, position, status, practice, played."""
    seasons = list(range(FIRST, last + 1))
    stats = load_player_weeks(seasons)
    stats = stats[(stats.season_type == "REG") & stats.position.isin(SKILL + ["FB"])].copy()
    stats["position"] = stats.position.replace({"FB": "RB"})
    stats["pts"] = half_ppr(stats)
    stats = stats.sort_values(["season", "week"])
    # Games his team has played (stat lines exist for the team that week): an injury row for a bye is not a miss.
    team_played = set(zip(stats.season, stats.week.astype(int), stats.team))
    # Relevance (below): mean points over his games earlier in the season, at least two of them.
    played = set(zip(stats.season, stats.player_id, stats.week.astype(int)))
    rows = []
    for s in seasons:
        inj = load_injuries(s)
        if not len(inj):
            continue
        inj = inj[(inj.season_type == "REG") if "season_type" in inj else (inj.game_type == "REG")]
        inj = inj[inj.report_status.isin(STATUSES) & inj.position.isin(SKILL + ["FB"])].copy()
        inj["position"] = inj.position.replace({"FB": "RB"})
        inj["week"] = inj.week.astype(int)
        done_weeks = set(stats.week[stats.season == s].astype(int))
        inj = inj[inj.week.isin(done_weeks)]
        inj = inj[[(s, w, t) in team_played for w, t in zip(inj.week, inj.team)]]
        rows.append(inj.assign(season=s))
    inj = pd.concat(rows, ignore_index=True)
    pts = stats.set_index(["season", "player_id", "week"]).pts
    out = []
    for r in inj.itertuples():
        ws = [w for (w) in range(1, r.week) if (r.season, r.gsis_id, w) in played]
        if len(ws) < 2:
            continue
        m = float(np.mean([pts[(r.season, r.gsis_id, w)] for w in ws]))
        if m < MIN_PPG:
            continue
        out.append({"season": r.season, "week": r.week, "gsis_id": r.gsis_id, "position": r.position,
                    "status": r.report_status, "practice": PRACTICE.get(r.practice_status, "Unknown"),
                    "played": float((r.season, r.gsis_id, r.week) in played)})
    return pd.DataFrame(out)


def fit(df: pd.DataFrame, shrink: float = SHRINK, qb_half_life: float | None = QB_HALF_LIFE, qb_own_base: bool = True) -> dict:
    """{"cells": {"status|practice|position": [rate, n]}, "pos_status": {"status|QB": ...}, "status_practice": ...,
    "status": ...}. Rates are shrunk toward the coarser cell; n is the number of games behind the cell. QB games are
    weighted 0.5 ** (seasons ago / qb_half_life) and QB cells shrink toward the QB base rate (qb_own_base) instead of
    the all-position status x practice rate."""
    model = {"shrink": shrink, "status": {}, "status_practice": {}, "pos_status": {}, "cells": {}}
    last = int(df.season.max())
    w = np.where((df.position == "QB") & bool(qb_half_life), 0.5 ** ((last - df.season) / (qb_half_life or 1.0)), 1.0)
    df = df.assign(w=w, pw=df.played * w)
    for st, g in df.groupby("status"):
        base = g.played.mean()
        model["status"][st] = [float(base), int(len(g))]
        qb = g[g.position == "QB"]
        qb_base = None
        if qb_own_base and len(qb):
            qb_base = float(qb.pw.sum() / qb.w.sum())
            model["pos_status"][f"{st}|QB"] = [qb_base, int(len(qb))]
        for pr, h in g.groupby("practice"):
            r = (h.played.sum() + shrink * base) / (len(h) + shrink)
            model["status_practice"][f"{st}|{pr}"] = [float(r), int(len(h))]
            for pos, k in h.groupby("position"):
                prior = qb_base if (pos == "QB" and qb_base is not None) else r
                c = (k.pw.sum() + shrink * prior) / (k.w.sum() + shrink)
                model["cells"][f"{st}|{pr}|{pos}"] = [float(c), int(len(k))]
    return model


def predict(model: dict, status, practice, position) -> float:
    for key, tab in ((f"{status}|{practice}|{position}", model["cells"]),
                     (f"{status}|{position}", model.get("pos_status", {})),
                     (f"{status}|{practice}", model["status_practice"]), (status, model["status"])):
        if key in tab:
            return tab[key][0]
    return float("nan")


def brier(p, y) -> float:
    return float(np.mean((np.asarray(p, float) - np.asarray(y, float)) ** 2))


def calibration(p, y, edges=(0, 0.1, 0.3, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0001)) -> str:
    p, y = np.asarray(p, float), np.asarray(y, float)
    lines = ["  predicted range     n   mean predicted   actual played"]
    for a, b in zip(edges[:-1], edges[1:]):
        m = (p >= a) & (p < b)
        if m.sum():
            lines.append(f"  {a:4.2f} - {min(b, 1):4.2f}   {m.sum():5d}   {p[m].mean():8.3f}        {y[m].mean():8.3f}")
    return "\n".join(lines)


def validate(df: pd.DataFrame) -> str:
    train, test = df[df.season <= TRAIN_END], df[df.season > TRAIN_END].copy()
    m = fit(train)
    test["p"] = [predict(m, s, pr, po) for s, pr, po in zip(test.status, test.practice, test.position)]
    test["p"] = test.p.fillna(test.status.map({k: v[0] for k, v in m["status"].items()}))
    test["old"] = np.where(test.status == "Questionable", 1.0, 0.0)
    out = [f"Train seasons {FIRST}-{TRAIN_END}: {len(train)} listed games; test seasons {TRAIN_END + 1}-"
           f"{int(df.season.max())}: {len(test)}", ""]
    for st in STATUSES:
        t = test[test.status == st]
        out += [f"{st}: n={len(t)}  actual play rate {t.played.mean():.3f}",
                f"  Brier  old behaviour (p={'1' if st == 'Questionable' else '0'}): {brier(t.old, t.played):.4f}"
                f"   fitted: {brier(t.p, t.played):.4f}",
                f"  Brier  status-level rate only: {brier(t.status.map({k: v[0] for k, v in m['status'].items()}), t.played):.4f}",
                f"  mean absolute error of the play rate by cell: "
                f"{t.groupby(['practice', 'position']).apply(lambda g: abs(g.p.mean() - g.played.mean())).mean():.3f}",
                calibration(t.p, t.played), ""]
    for season, t in test.groupby("season"):
        out.append(f"  {season}: n={len(t)}  Brier old {brier(t.old, t.played):.4f}  fitted {brier(t.p, t.played):.4f}")
    out += ["", "Questionable by last practice, test seasons (predicted vs actual):"]
    q = test[test.status == "Questionable"]
    for pr, g in q.groupby("practice"):
        out.append(f"  {pr:8s} n={len(g):4d}  predicted {g.p.mean():.3f}  actual {g.played.mean():.3f}")
    out += ["", "Questionable by position, test seasons:"]
    for po, g in q.groupby("position"):
        out.append(f"  {po:3s} n={len(g):4d}  predicted {g.p.mean():.3f}  actual {g.played.mean():.3f}")
    # Per position, before (one all-position rate per practice cell) and after (QB base rate + recency).
    m0 = fit(train, qb_half_life=None, qb_own_base=False)
    q = q.assign(p0=[predict(m0, s, pr, po) for s, pr, po in zip(q.status, q.practice, q.position)])
    out += ["", "Questionable by position, held-out seasons: n, predicted before / after the QB change, actual, Brier before / after:"]
    for po, g in list(q.groupby("position")) + [("all", q)]:
        out.append(f"  {po:3s} n={len(g):4d}  pred {g.p0.mean():.3f} -> {g.p.mean():.3f}  actual {g.played.mean():.3f}"
                   f"  Brier {brier(g.p0, g.played):.4f} -> {brier(g.p, g.played):.4f}")
    out += ["", "Same, in sample (fitted on everything, all seasons), Questionable:"]
    mall = fit(df)
    qa = df[df.status == "Questionable"]
    qa = qa.assign(p=[predict(mall, s, pr, po) for s, pr, po in zip(qa.status, qa.practice, qa.position)])
    for po, g in qa.groupby("position"):
        out.append(f"  {po:3s} n={len(g):4d}  predicted {g.p.mean():.3f}  actual {g.played.mean():.3f}")
    # Shrinkage sensitivity.
    out += ["", "Shrinkage sensitivity (Questionable Brier on test seasons):"]
    for k in (0.0, 4.0, 12.0, 30.0, 100.0):
        mk = fit(train, k)
        pk = [predict(mk, s, pr, po) for s, pr, po in zip(q.status, q.practice, q.position)]
        out.append(f"  shrink {k:5.1f}: {brier(np.nan_to_num(pk, nan=0.75), q.played):.4f}")
    return "\n".join(out)


def main() -> None:
    last = current_season()
    df = build_rows(last)
    print(f"{len(df)} relevant Questionable/Doubtful games, seasons {df.season.min()}-{df.season.max()}")
    text = validate(df)
    print(text)
    model = fit(df)
    model |= {"seasons": [int(df.season.min()), int(df.season.max())], "n": int(len(df)), "min_ppg": MIN_PPG}
    ARTIFACT_DIR.mkdir(exist_ok=True)
    (ARTIFACT_DIR / "play_model.json").write_text(json.dumps(model, indent=1), encoding="utf-8")
    res = ROOT / "research"
    res.mkdir(exist_ok=True)
    (res / "play_model_validation.txt").write_text(text, encoding="utf-8")
    print("\nfitted on all seasons:")
    for k, (r, n) in sorted(model["status_practice"].items()):
        print(f"  {k:24s} rate {r:.3f}  n={n}")


if __name__ == "__main__":
    main()
