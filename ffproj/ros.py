"""Rest-of-season (ROS) projections: the weekly engine run for every remaining week, blended with experts.

Weeks without posted Vegas lines use the team's own points per game (shrunk toward the league
average) as the implied total. Estimating those lines from team
ratings fit to the lines already posted (`fill_lines`) was tested in scripts/ros_backtest.py and did not
help (2021-25, weeks 4-12: skill-position ROS rank correlation 0.420 vs 0.427 without, QB clearly worse), so
it is kept only as a backtest variant.

The same backtest found that a 50/50 blend of our ROS points with the FantasyPros consensus beats either alone
(Spearman vs actual ROS points, skill positions: ours 0.427, experts 0.444, blend 0.458; lower MAE too; the
blend beat ours in 65% of season/week/position splits). `expert_blend` applies it: the experts contribute
only their *ordering* within a position (the k-th ranked RB gets our k-th highest RB total), so the points
scale stays this league's scoring. Weekly projections after the current week are scaled to the blended
total. The current week is blended with the experts' *weekly* ranks instead (`blend_week`): over 2021-25 the
weekly blend also beat both sources (rank corr 0.388 vs ours 0.368, experts 0.383; best weight 0.5-0.7, and
a weight chosen by leaving seasons out did no better than a fixed 0.5), except D/ST, where our model alone is
best. Our model's own number is kept as `model_proj`.

`truncate` rebuilds history exactly as it stood before a given week kicked off, which is what the ROS
backtest uses to compare these projections with expert rankings honestly.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

LAST_WEEK = 17        # fantasy seasons (playoffs included) end in NFL week 17
RATING_HALFLIFE = 6.0  # weeks; recent lines say more about a team than September's
RATING_RIDGE = 4.0     # pseudo-games pulling each rating toward league average
STAT_COLS_TEAM = ["pts", "opp_pts", "team_att", "team_sacks", "team_db", "team_car", "team_fga", "team_fgm",
                  "team_pata", "team_patm"]


def team_ratings(teams: pd.DataFrame, season: int, through_week: int | None = None) -> dict:
    """Fit offence/defence ratings to this season's posted implied totals (one row per team-game)."""
    t = teams[(teams.season == season) & teams.implied.notna()]
    if through_week is not None:
        t = t[t.week <= through_week]
    names = sorted(set(teams[teams.season == season].team) | set(teams[teams.season == season].opp))
    if t.empty:
        return {"mu": None, "home": 0.0, "off": {}, "def": {}}
    idx = {n: i for i, n in enumerate(names)}
    k = len(names)
    X = np.zeros((len(t), 2 * k + 2))
    X[:, 0] = 1.0
    X[np.arange(len(t)), 1 + t.team.map(idx).to_numpy()] = 1.0
    X[np.arange(len(t)), 1 + k + t.opp.map(idx).to_numpy()] = -1.0
    X[:, -1] = t.is_home.to_numpy(float) - 0.5
    y = t.implied.to_numpy(float)
    w = 2.0 ** (-(t.week.max() - t.week.to_numpy(float)) / RATING_HALFLIFE)
    # Ridge on the ratings only (not the intercept or home edge).
    pen = np.full(X.shape[1], RATING_RIDGE)
    pen[0] = pen[-1] = 1e-6
    A = (X * w[:, None]).T @ X + np.diag(pen)
    beta = np.linalg.solve(A, (X * w[:, None]).T @ y)
    return {"mu": float(beta[0]), "home": float(beta[-1]),
            "off": {n: float(beta[1 + i]) for n, i in idx.items()},
            "def": {n: float(beta[1 + k + i]) for n, i in idx.items()}}


def fill_lines(teams: pd.DataFrame, season: int, through_week: int | None = None) -> pd.DataFrame:
    """Copy of `teams` with estimated lines for this season's unplayed games that have none.
    Adds `lines_estimated` (True on filled rows)."""
    out = teams.copy()
    out["lines_estimated"] = False
    r = team_ratings(teams, season, through_week)
    if r["mu"] is None:
        return out
    m = (out.season == season) & ~out.played & out.implied.isna()
    if not m.any():
        return out
    t = out[m]
    h = (t.is_home.to_numpy(float) - 0.5) * r["home"]
    imp = r["mu"] + t.team.map(r["off"]).fillna(0).to_numpy() - t.opp.map(r["def"]).fillna(0).to_numpy() + h
    opp = r["mu"] + t.opp.map(r["off"]).fillna(0).to_numpy() - t.team.map(r["def"]).fillna(0).to_numpy() - h
    out.loc[m, "implied"] = imp
    out.loc[m, "opp_implied"] = opp
    out.loc[m, "total_line"] = imp + opp
    out.loc[m, "margin_line"] = imp - opp
    out.loc[m, "lines_estimated"] = True
    return out


def truncate(players: pd.DataFrame, teams: pd.DataFrame, season: int, week: int, lines_through: int | None = None):
    """History as it stood before `week` of `season` kicked off: later games unplayed and without stats, and
    lines only through `lines_through` (default `week`; books post about a week ahead)."""
    lines_through = week if lines_through is None else lines_through
    p = players[(players.season < season) | ((players.season == season) & (players.week < week))]
    t = teams[teams.season <= season].copy()
    later = (t.season == season) & (t.week >= week)
    t.loc[later, "played"] = False
    for c in STAT_COLS_TEAM + [c for c in t.columns if c.startswith(("def_", "opp_", "passing_", "rushing_",
                                                                       "receiving_", "sack_", "fumble_",
                                                                       "special_"))
                               and c not in ("opp_implied",)]:
        if c in t:
            t.loc[later, c] = np.nan
    t.loc[later, "qb_id"] = np.nan
    unposted = (t.season == season) & (t.week > lines_through)
    for c in ("total_line", "margin_line", "implied", "opp_implied"):
        t.loc[unposted, c] = np.nan
    return p.reset_index(drop=True), t.reset_index(drop=True)


def stack(projs: dict[int, pd.DataFrame], cols=("player_id", "name", "position", "team", "opp", "proj", "p10",
                                                 "p90", "actual", "locked", "injury")) -> pd.DataFrame:
    """{week: projections} -> one long frame with a `week` column."""
    return pd.concat([p[[c for c in cols if c in p]].assign(week=w) for w, p in projs.items()], ignore_index=True)


EXPERT_WEIGHT = 0.5
# Weekly: same 50/50 except D/ST, where our model beat the blend in 4 of 5 seasons and the experts ranked last
# in all 5 (scripts/blend_analysis.py).
WEEKLY_WEIGHTS = {"DST": 0.0}
FACTOR_RANGE = (0.33, 3.0)  # never let the blend more than triple or cut to a third a player's projection


def _weight(weight, pos: str) -> float:
    return weight.get(pos, EXPERT_WEIGHT) if isinstance(weight, dict) else float(weight)


def expert_factors(ours: pd.Series, position: pd.Series, ecr: pd.DataFrame, weight=EXPERT_WEIGHT) -> pd.Series:
    """Per player: blended projection / our projection. `ours` (index player_id), `ecr` has player_id and
    pos_rank. `weight`: expert weight, a number or {position: weight}. Within a position, the experts' k-th
    ranked player is given our k-th highest projection among the players both rank. Players the experts do not
    rank, or we project at 0 (out, bye), keep factor 1."""
    df = pd.DataFrame({"ours": ours, "position": position}).dropna()
    df = df[df.ours > 0].join(ecr.drop_duplicates("player_id").set_index("player_id")[["pos_rank"]], how="inner")
    out = pd.Series(1.0, index=ours.index)
    for pos, g in df.groupby("position"):
        w = _weight(weight, pos)
        srt = np.sort(g.ours.to_numpy())[::-1]
        k = g.pos_rank.rank(method="first").astype(int).to_numpy() - 1
        blended = (1 - w) * g.ours.to_numpy() + w * srt[k]
        out.loc[g.index] = np.clip(blended / g.ours.to_numpy(), *FACTOR_RANGE)
    return out


def _scale(p: pd.DataFrame, f: np.ndarray) -> pd.DataFrame:
    p = p.copy()
    if "model_proj" not in p:
        p["model_proj"] = p.proj
    for c in ("proj", "p10", "p50", "p90"):
        if c in p:
            p[c] = p[c] * f
    if "proj_alt" in p:
        # A QB's flipped number is a different role (backup <-> starter) from the one the experts ranked.
        p["proj_alt"] = p.proj_alt * np.where(p.position == "QB", 1.0, f)
    p["expert_factor"] = f
    return p


def blend_week(proj: pd.DataFrame, weekly_ecr: pd.DataFrame | None, weight=None) -> pd.DataFrame:
    """This week's projections blended with this week's expert ranks. Keeps our number as `model_proj` and
    the expert position rank as `expert_rank`. Players whose game is final keep their pre-game projection
    in the mapping but their real score is what counts."""
    weight = WEEKLY_WEIGHTS if weight is None else weight
    if weekly_ecr is None or weekly_ecr.empty:
        return proj.assign(model_proj=proj.proj, expert_rank=np.nan, expert_factor=1.0)
    ours = proj.drop_duplicates("player_id").set_index("player_id")
    # Experts rank a Questionable player as if he plays: compare on his if-he-plays number (proj / p_avail).
    pa = ours.p_avail.fillna(1.0).clip(lower=0.05) if "p_avail" in ours else 1.0
    fac = expert_factors(ours.proj / pa, ours.position, weekly_ecr, weight)
    out = _scale(proj, proj.player_id.map(fac).fillna(1.0).to_numpy())
    out["expert_rank"] = out.player_id.map(weekly_ecr.drop_duplicates("player_id").set_index("player_id").pos_rank)
    return out


def expert_blend(projs: dict[int, pd.DataFrame], ecr: pd.DataFrame | None, weight=EXPERT_WEIGHT):
    """Scale every week after the first in `projs` by the ROS expert factor. Returns (projs, factors)."""
    weeks = sorted(projs)
    if ecr is None or ecr.empty or len(weeks) < 2:
        return projs, pd.Series(dtype=float)
    later = stack({w: projs[w] for w in weeks[1:]})
    later = later[~later.locked.fillna(False).astype(bool)]
    ours = later.groupby("player_id").proj.sum()
    pos = later.drop_duplicates("player_id").set_index("player_id").position
    fac = expert_factors(ours, pos.reindex(ours.index), ecr, weight)
    out = {weeks[0]: projs[weeks[0]]}
    for w in weeks[1:]:
        out[w] = _scale(projs[w], projs[w].player_id.map(fac).fillna(1.0).to_numpy())
    return out, fac


# ---------------------------------------------------------------------------- ROS calibration

def load_calibration() -> dict:
    """artifacts/ros_calibration.json (scripts/ros_calibration.py); {} when missing."""
    import json

    from .config import ARTIFACT_DIR
    path = ARTIFACT_DIR / "ros_calibration.json"
    if not path.exists():
        return {}
    d = json.loads(path.read_text())
    return {p: d["coef"][p] | {"x_min": d.get("x_min", {}).get(p, 0.0), "x_max": d.get("x_max", {}).get(p)}
            for p in d.get("apply", []) if p in d["coef"]}


def calibrate(projs: dict[int, pd.DataFrame], cal: dict | None = None) -> dict[int, pd.DataFrame]:
    """Pull later-week projections toward the middle where the backtest says they are too spread out.

    Weekly projections are well calibrated, but over a rest-of-season horizon some positions spread too wide:
    the best are projected too high and the middle too low (injuries and role changes even things out). For
    each position in `cal` (only TE survived the out-of-sample test; see scripts/ros_calibration.py), a week
    with a game becomes a + b * proj for players inside the range the fit was made on (proj >= x_min); above
    x_max a player loses the same points as at x_max (no extrapolating the line onto elite outliers).
    The current week is untouched, as are byes, players ruled out and finished games."""
    cal = load_calibration() if cal is None else cal
    weeks = sorted(projs)
    if not cal or len(weeks) < 2:
        return projs
    out = {weeks[0]: projs[weeks[0]]}
    for w in weeks[1:]:
        p = projs[w]
        f = np.ones(len(p))
        for pos, c in cal.items():
            m = ((p.position == pos) & (p.proj >= max(c["x_min"], 1e-9)) & ~p.locked.fillna(False).astype(bool)).to_numpy()
            x = p.proj.to_numpy(float)
            new = np.maximum(c["a"] + c["b"] * x, 0.0)
            if c.get("x_max") is not None:
                top = x > c["x_max"]
                new[top] = x[top] - (c["x_max"] - (c["a"] + c["b"] * c["x_max"]))
            f[m] = new[m] / p.proj.to_numpy(float)[m]
        if np.any(f != 1.0):
            p = p.copy()
            for col in ("proj", "p10", "p50", "p90", "proj_alt"):
                if col in p:
                    p[col] = p[col] * f
            p["ros_calibration"] = f
        out[w] = p
    return out
