"""Injury model from history: how often fantasy-relevant players get hurt, and how long they stay out.

Data (nflverse, 2016-2025 regular seasons): weekly player stats (a game row = he played), the weekly injury
report (Out / Doubtful / Questionable + body part) and weekly roster status (RES = injured reserve).

Spells. A spell starts in a team game a fantasy-relevant player misses with an injury designation (Out,
Doubtful, IR, PUP) after playing the team's previous game. Its length is the number of team games missed in a
row (byes skipped). A spell still open at the end of the season is censored (we only know it lasted at least
that long), so return curves use Kaplan-Meier, not plain averages.
Fantasy-relevant: QB/RB/WR/TE averaging at least MIN_PPG half-PPR points in his games so far that season (at
least two games), i.e. the players fantasy managers roster.

Outputs (artifacts/injury_model.json):
  * hazard[pos]: chance a relevant player who played this week misses next week's game with a new injury;
  * curves[group]: S(k) = P(still out after k games), for groups status (Out, IR) x body part, shrunk toward
    the status-level curve when a group is small; "new" = every spell (the length of a fresh injury).
Validation: fit on 2016-2023, score 2024-2025 spells. For each spell and k = 1..8, predicted P(out > k) vs what
happened (Brier score and a calibration table), against the app's old rule (Out = back next week, IR = out for
the season), including spells already k0 games old (the conditional curve the app uses mid-injury).
IR curves use 2020+ only (IR_ERA).
Usage: python scripts/injury_model.py
"""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np
import pandas as pd

from ffproj.config import ARTIFACT_DIR
from ffproj.data import load_games, load_injuries, load_player_weeks, load_roster_weekly

SEASONS = list(range(2016, 2026))
TRAIN = [s for s in SEASONS if s <= 2023]
MIN_PPG = 7.0
MAX_K = 18
SHRINK = 30.0          # pseudo-spells pulling a body-part curve toward its status curve
SKILL = ["QB", "RB", "WR", "TE"]

BODY = [("hamstring", r"hamstring"), ("soft_tissue", r"calf|groin|quad|thigh|pectoral|achilles"),
        ("ankle", r"ankle"), ("knee", r"knee|acl|mcl|meniscus"), ("foot", r"foot|toe|heel"),
        ("concussion", r"concussion|head"), ("upper", r"shoulder|elbow|wrist|hand|finger|thumb|arm|forearm|collarbone|clavicle"),
        ("core", r"back|rib|chest|abdom|oblique|hip|neck|spine"), ("illness", r"illness|covid|personal|not injury")]


def body_group(text) -> str:
    t = str(text or "").lower()
    for name, pat in BODY:
        if re.search(pat, t):
            return name
    return "other"


def half_ppr(s: pd.DataFrame) -> pd.Series:
    f = lambda c: s[c].fillna(0) if c in s else 0  # noqa: E731
    return (0.04 * f("passing_yards") + 4 * f("passing_tds") - 2 * f("passing_interceptions")
            + 0.1 * (f("rushing_yards") + f("receiving_yards")) + 6 * (f("rushing_tds") + f("receiving_tds"))
            + 0.5 * f("receptions") - 2 * (f("rushing_fumbles_lost") + f("receiving_fumbles_lost")))


def build_spells() -> tuple[pd.DataFrame, pd.DataFrame]:
    """(spells, exposure) for all seasons. exposure: one row per relevant player-week that could start a spell."""
    games = load_games()
    games = games[(games.game_type == "REG") & games.season.isin(SEASONS)]
    sched = pd.concat([games[["season", "week", "home_team"]].rename(columns={"home_team": "team"}),
                       games[["season", "week", "away_team"]].rename(columns={"away_team": "team"})])
    team_weeks = sched.groupby(["season", "team"]).week.apply(sorted).to_dict()
    stats = load_player_weeks(SEASONS)
    stats = stats[(stats.season_type == "REG") & stats.position.isin(SKILL)].copy()
    stats["pts"] = half_ppr(stats)
    spells, exposure = [], []
    for season in SEASONS:
        inj = load_injuries(season)
        ros = load_roster_weekly(season)
        rep = {}
        if len(inj):
            inj = inj[inj.season_type == "REG"] if "season_type" in inj else inj
            for r in inj.itertuples():
                rep[(r.gsis_id, int(r.week))] = (r.report_status, r.report_primary_injury)
        res = set()
        if len(ros):
            rr = ros[ros.status.isin(["RES", "PUP"])]
            res = set(zip(rr.gsis_id, rr.week.astype(int)))
        st = stats[stats.season == season].sort_values("week")
        for pid, g in st.groupby("player_id"):
            pos = g.position.iloc[0]
            played = dict(zip(g.week.astype(int), g.pts))
            team = g.team.iloc[-1]
            weeks = team_weeks.get((season, team), [])
            if not weeks:
                continue
            first = int(g.week.min())
            seq = [w for w in weeks if w >= first]
            i = 0
            while i < len(seq) - 1:
                w, nxt = seq[i], seq[i + 1]
                prior = [played[x] for x in seq[:i + 1] if x in played]
                relevant = len(prior) >= 2 and np.mean(prior) >= MIN_PPG
                if w in played and relevant:
                    exposure.append((season, pid, pos, w))
                if w in played and nxt not in played and relevant:
                    status, part = rep.get((pid, nxt), (None, None))
                    if not part or body_group(part) == "other":
                        # IR players drop off the weekly report: take the body part from the nearest report.
                        for x in (w, nxt + 1, nxt + 2, w - 1):
                            q = rep.get((pid, x))
                            if q and q[1] and body_group(q[1]) != "other":
                                part = q[1]
                                break
                    on_ir = (pid, nxt) in res or any((pid, x) in res for x in seq[i + 1:i + 3])
                    if status in ("Out", "Doubtful") or on_ir:
                        # length: consecutive team games missed
                        j, k = i + 1, 0
                        while j < len(seq) and seq[j] not in played:
                            k += 1
                            j += 1
                        censored = j >= len(seq)
                        spells.append({"season": season, "player_id": pid, "position": pos, "week": nxt,
                                       "status": "IR" if on_ir else "Out", "body": body_group(part),
                                       "games": k, "censored": censored, "ppg": float(np.mean(prior))})
                        exposure[-1] = exposure[-1] + (True,) if exposure and exposure[-1][:4] == (season, pid, pos, w) else exposure[-1]
                        i = j - 1
                i += 1
    sp = pd.DataFrame(spells)
    ex = pd.DataFrame([e[:4] for e in exposure], columns=["season", "player_id", "position", "week"])
    starts = set(zip(sp.season, sp.player_id, sp.week))
    # exposure row at week w -> did a spell start at the team's next game?
    ex["hurt"] = False
    nxt = {}
    for (season, team), ws in team_weeks.items():
        for a, b in zip(ws, ws[1:]):
            nxt[(season, team, a)] = b
    team_of = stats.drop_duplicates(["season", "player_id", "week"]).set_index(["season", "player_id", "week"]).team
    ex["next_week"] = [nxt.get((s, team_of.get((s, p, w)), w)) for s, p, w in zip(ex.season, ex.player_id, ex.week)]
    ex["hurt"] = [(s, p, n) in starts for s, p, n in zip(ex.season, ex.player_id, ex.next_week)]
    return sp, ex


def km(d: pd.DataFrame, max_k: int = MAX_K) -> np.ndarray:
    """Kaplan-Meier S(k) = P(games missed > k), k = 0..max_k (S(0) = 1: every spell misses at least one game)."""
    S, s = [1.0], 1.0
    for k in range(1, max_k + 1):
        at_risk = (d.games >= k).sum()
        ended = ((d.games == k) & ~d.censored).sum()
        if at_risk > 0:
            s *= 1 - ended / at_risk
        S.append(s)
    return np.array(S)


IR_ERA = 2020  # IR returns were capped at 1-2 per team before 2020 (IR was mostly season-ending); since 2020
               # players routinely come back after the minimum stay, so older IR spells describe another rule set.


def fit_curves(sp: pd.DataFrame) -> dict:
    sp = sp[sp.season >= IR_ERA]
    curves = {"new": km(sp).tolist()}
    for status, g in sp.groupby("status"):
        base = km(g)
        curves[status] = base.tolist()
        for body, h in g.groupby("body"):
            w = len(h) / (len(h) + SHRINK)
            curves[f"{status}:{body}"] = (w * km(h) + (1 - w) * base).tolist()
    return curves


def curve(curves: dict, status: str, body: str) -> np.ndarray:
    return np.array(curves.get(f"{status}:{body}", curves.get(status, curves["new"])))


def predict(curves: dict, spells: pd.DataFrame) -> pd.DataFrame:
    """P(out > k | already out k0) for k0 = 0..3 (k0 = 0: at the start of the spell), k0 < k <= k0 + 8."""
    rows = []
    for r in spells.itertuples():
        S = curve(curves, r.status, r.body)
        for k0 in range(0, 4):
            if r.games <= k0:  # already back before k0 more games: not part of this conditional set
                break
            for k in range(k0 + 1, k0 + 9):
                if r.censored and r.games <= k:
                    break  # outcome unknown
                rows.append({"season": r.season, "k0": k0, "ahead": k - k0, "p": S[min(k, MAX_K)] / max(S[k0], 1e-9),
                             "old": 1.0 if r.status == "IR" else 0.0,  # old rule: IR = gone, Out = back next game
                             "y": float(r.games > k), "status": r.status})
    return pd.DataFrame(rows)


def _logit(p):
    p = np.clip(np.asarray(p, float), 1e-4, 1 - 1e-4)
    return np.log(p / (1 - p))


def calibrate(p, ab) -> np.ndarray:
    a, b = ab
    return 1 / (1 + np.exp(-(a + b * _logit(p))))


def fit_platt(rows: pd.DataFrame) -> tuple[float, float]:
    """Logistic recalibration y ~ a + b logit(p), from out-of-sample predictions."""
    from sklearn.linear_model import LogisticRegression
    m = LogisticRegression(C=1e6).fit(_logit(rows.p)[:, None], rows.y.astype(int))
    return float(m.intercept_[0]), float(m.coef_[0, 0])


def cross_fit(spells: pd.DataFrame) -> pd.DataFrame:
    """Leave-one-season-out predictions over the modern-era seasons in `spells` (the calibration's training data)."""
    out = []
    for s in sorted(spells[spells.season >= IR_ERA].season.unique()):
        out.append(predict(fit_curves(spells[spells.season != s]), spells[spells.season == s]))
    return pd.concat(out, ignore_index=True)


def summarize(e: pd.DataFrame, col: str) -> dict:
    e = e.assign(bin=pd.cut(e[col], [-0.01, 0.1, 0.3, 0.5, 0.7, 0.9, 1.01]))
    cal = e.groupby("bin", observed=True).agg(predicted=(col, "mean"), actual=("y", "mean"), n=("y", "size"))
    return {"brier": float(((e[col] - e.y) ** 2).mean()),
            "by_status": {s: float(((g[col] - g.y) ** 2).mean()) for s, g in e.groupby("status")},
            "by_ahead": {int(k): [round(float(g[col].mean()), 3), round(float(g.y.mean()), 3)] for k, g in e.groupby("ahead")},
            "calibration": [[round(float(a), 3), round(float(b), 3), int(n)] for a, b, n in
                            zip(cal.predicted, cal.actual, cal.n)]}


def evaluate(train: pd.DataFrame, test: pd.DataFrame) -> dict:
    ab = fit_platt(cross_fit(train))
    e = predict(fit_curves(train), test)
    e["p_cal"] = calibrate(e.p, ab)
    return {"n_spells": int(len(test)), "n_predictions": int(len(e)), "platt": ab,
            "old_rule": summarize(e, "old"), "curves": summarize(e, "p"), "curves_calibrated": summarize(e, "p_cal")}


def main():
    pd.set_option("display.width", 200)
    sp, ex = build_spells()
    print(f"{len(sp)} injury spells, {len(ex)} exposure weeks ({sp.censored.mean():.0%} censored at season end)")
    print(sp.groupby(["status", "body"]).games.agg(["size", "median"]).unstack(0).to_string())
    hz = ex.groupby("position").hurt.mean()
    hz_train = ex[ex.season.isin(TRAIN)].groupby("position").hurt.mean()
    hz_test = ex[~ex.season.isin(TRAIN)].groupby("position").hurt.mean()
    print("weekly new-injury chance by position (all / 2016-23 / 2024-25):")
    print(pd.DataFrame({"all": hz, "train": hz_train, "test": hz_test}).round(4).to_string())
    ev = evaluate(sp[sp.season.isin(TRAIN)], sp[~sp.season.isin(TRAIN)])
    print(f"held-out 2024-25 ({ev['n_spells']} spells, {ev['n_predictions']} predictions), Platt {ev['platt']}:")
    for name in ("old_rule", "curves", "curves_calibrated"):
        x = ev[name]
        print(f"  {name:18} Brier {x['brier']:.4f}  IR {x['by_status'].get('IR', 0):.4f}  Out {x['by_status'].get('Out', 0):.4f}")
        print(f"  {'':18} calibration [predicted, actual, n]: {x['calibration']}")
    print("  calibrated, by games ahead [predicted, actual]:", ev["curves_calibrated"]["by_ahead"])
    curves = fit_curves(sp)
    # A Platt recalibration (learned out of sample on 2020-23) made held-out 2024-25 worse (Brier 0.167 vs
    # 0.155): the eras differ enough that the correction does not transfer. The plain curves are used.
    print("median games missed by curve (S(k) < 0.5):",
          {k: int(np.argmax(np.array(v) < 0.5)) if min(v) < 0.5 else ">18" for k, v in curves.items() if ":" not in k})
    out = {"seasons": SEASONS, "min_ppg": MIN_PPG, "hazard": hz.round(5).to_dict(), "curves": curves, "platt": None,
           "n_spells": int(len(sp)), "groups": sp.groupby(["status", "body"]).size().rename("n").reset_index().to_dict("records"),
           "validation": ev}
    (ARTIFACT_DIR / "injury_model.json").write_text(json.dumps(out, indent=1, default=float))
    print("wrote", ARTIFACT_DIR / "injury_model.json")


if __name__ == "__main__":
    main()
