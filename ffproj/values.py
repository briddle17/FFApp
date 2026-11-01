"""Player values for one league: ours (rest-of-season points over replacement) and the trade market's.

Our value
  ROS points above the starter line, in *this* league's scoring and roster settings:
      value = sum over remaining weeks of max(proj_w - line_pos, 0)
  using the expert-blended ROS projections (ros.expert_blend; the blend was the most accurate ROS ranking in
  backtests). line_pos (starter_levels) is where starting jobs run out league-wide once every team's lineup,
  flex and superflex included, is filled with the best projected players; it is never below the waiver level
  (the best REPLACEMENT_DEPTH free agents). A bye or injury week is worth 0, and a week below the line is
  worth 0, not negative (you would bench him).
  The first version measured value over the waiver level. In superflex that made every backup QB a top
  "buy" (they beat the waiver wire comfortably but rarely start for anyone), so the starter line is the
  default; baseline="waiver" keeps the old view. Depth still matters in trades: the trade calculator
  re-optimizes real lineups every week, so bye and injury cover is counted there, team by team.

Market value
  FantasyCalc redraft trade values for this league's shape (teams, PPR, 1QB/superflex): what managers actually
  pay. Players FantasyCalc does not list fall back to the FantasyPros consensus put on FantasyCalc's scale by
  position rank (the experts' k-th RB gets FantasyCalc's k-th RB value). The expert number is also reported
  on its own, so the page can show where the experts and the trade market disagree.
  Market-implied points maps market value onto our scale by rank (the market's k-th most valuable player is
  assigned our k-th highest value), so gap = ours - market-implied is in ROS points: positive = the market
  underrates him (buy), negative = overrates him (sell).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .leagues.base import League
from .optimizer import ELIGIBLE

REPLACEMENT_DEPTH = 3     # replacement = average of the best N free agents at the position
SKILL = ["QB", "RB", "WR", "TE"]


def ros_long(projs: dict[int, pd.DataFrame]) -> pd.DataFrame:
    """Per player per remaining week: points still to come (a game already played this week counts 0)."""
    rows = []
    for w, p in projs.items():
        v = np.where(p.locked.fillna(False).astype(bool), 0.0, p.proj.fillna(0.0))
        rows.append(pd.DataFrame({"player_id": p.player_id, "week": w, "pts": v,
                                  "has_game": p.game_id.notna().to_numpy() if "game_id" in p else True}))
    return pd.concat(rows, ignore_index=True).drop_duplicates(["player_id", "week"])


def replacement_levels(long: pd.DataFrame, info: pd.DataFrame, rostered: set[str]) -> dict[str, float]:
    """Per position: per-game ROS projection of the typical top free agent."""
    g = long[long.has_game & (long.pts > 0)].groupby("player_id").pts.mean()
    fa = info[~info.player_id.isin(rostered)].assign(ppg=lambda d: d.player_id.map(g)).dropna(subset=["ppg"])
    out = {}
    for pos, x in fa.groupby("position"):
        out[pos] = float(x.ppg.nlargest(REPLACEMENT_DEPTH).mean())
    return out


def starter_levels(ppg: pd.Series, position: pd.Series, slots: list[str], n_teams: int) -> dict[str, float]:
    """Per position: the per-game level where league-wide starting jobs run out.

    Fill every team's lineup with the best projected players: dedicated slots (QB, RB, ...) first, then
    flex-type slots, narrowest eligibility first. The line is the midpoint of the last starter and the best
    player left over at the position, i.e. what a typical team plugs in when it loses a starter."""
    df = pd.DataFrame({"ppg": ppg, "position": position}).dropna().sort_values("ppg", ascending=False)
    started = set()
    single = [s for s in slots if len(ELIGIBLE.get(s, {s})) == 1]
    multi = sorted([s for s in slots if len(ELIGIBLE.get(s, {s})) > 1], key=lambda s: len(ELIGIBLE[s]))
    for s in single + multi:
        pos_ok = ELIGIBLE.get(s, {s})
        cand = df[df.position.isin(pos_ok) & ~df.index.isin(started)]
        started.update(cand.index[:n_teams if s in single else n_teams])
    out = {}
    for pos, g in df.groupby("position"):
        on = g[g.index.isin(started)].ppg
        off = g[~g.index.isin(started)].ppg
        if on.empty:
            continue
        out[pos] = float((on.iloc[-1] + (off.iloc[0] if len(off) else on.iloc[-1])) / 2)
    return out


def our_values(league: League, projs: dict[int, pd.DataFrame], playoff_weeks: list[int] | None = None,
               baseline: str = "starter") -> pd.DataFrame:
    long = ros_long(projs)
    first = next(iter(projs.values()))
    info = pd.concat([p[["player_id", "name", "position", "team", "injury"]].assign(_w=w)
                      for w, p in projs.items()]).sort_values("_w").drop_duplicates("player_id").drop(columns="_w")
    if "headshot" in first:
        info = info.merge(first[["player_id", "headshot"]].drop_duplicates("player_id"), on="player_id", how="left")
    rostered = {s.player_id for t in league.teams.values() for s in t.roster if s.player_id}
    waiver = replacement_levels(long, info, rostered)
    ppg = long[long.has_game & (long.pts > 0)].groupby("player_id").pts.mean()
    slots = [s for s in league.lineup_slots if s not in ("BENCH", "IR")]
    line = starter_levels(ppg, info.set_index("player_id").position.reindex(ppg.index), slots, len(league.teams))
    # Never below what the waiver wire offers (a starter can always be replaced by the best free agent).
    repl = waiver if baseline == "waiver" else {p: max(line.get(p, 0.0), waiver.get(p, 0.0))
                                                for p in set(line) | set(waiver)}
    long = long.merge(info[["player_id", "position"]], on="player_id")
    long["repl"] = long.position.map(repl).fillna(0.0)
    long["over"] = np.clip(long.pts - long.repl, 0.0, None)
    po = set(playoff_weeks or [])
    agg = long.groupby("player_id").agg(ros_pts=("pts", "sum"), value=("over", "sum"),
                                        games=("has_game", "sum"))
    agg["playoff_value"] = long[long.week.isin(po)].groupby("player_id").over.sum()
    agg["this_week"] = long[long.week == min(projs)].set_index("player_id").pts
    out = info.merge(agg, left_on="player_id", right_index=True, how="left")
    out["ros_ppg"] = out.ros_pts / out.games.replace(0, np.nan)
    out["replacement"] = out.position.map(repl)
    owner = {s.player_id: t.team_id for t in league.teams.values() for s in t.roster if s.player_id}
    out["owner"] = out.player_id.map(owner)
    out["value_rank"] = out.value.rank(ascending=False, method="first")
    out["pos_value_rank"] = out.groupby("position").value.rank(ascending=False, method="first")
    out.attrs["replacement"] = repl
    out.attrs["waiver"] = waiver
    return out


def _curve(fc: pd.DataFrame, pos: str) -> np.ndarray:
    """FantasyCalc values at each position rank (descending)."""
    return np.sort(fc[fc.position == pos].fc_value.to_numpy())[::-1]


def ecr_on_fc_scale(ecr: pd.DataFrame, fc: pd.DataFrame) -> pd.Series:
    """Expert position rank -> the FantasyCalc value of the player FantasyCalc ranks there. Ranks deeper than
    FantasyCalc's list decay geometrically from its last value."""
    out = {}
    for pos, g in ecr[ecr.position.isin(SKILL)].groupby("position"):
        c = _curve(fc, pos)
        if not len(c):
            continue
        tail = c[-1]
        for pid, r in zip(g.player_id, g.pos_rank):
            k = int(r) - 1
            out[pid] = float(c[k]) if k < len(c) else float(tail * 0.85 ** (k - len(c) + 1))
    return pd.Series(out, dtype=float)


def market_values(ours: pd.DataFrame, ecr: pd.DataFrame | None, fc: pd.DataFrame | None) -> pd.DataFrame:
    out = ours.copy()
    if fc is not None and len(fc):
        fcp = fc.rename(columns={"fc_position": "position"})
        out = out.merge(fc[["player_id", "fc_value", "fc_rank", "fc_trend"]], on="player_id", how="left")
    else:
        fcp = pd.DataFrame(columns=["player_id", "position", "fc_value"])
        out["fc_value"] = out["fc_rank"] = out["fc_trend"] = np.nan
    if ecr is not None and len(ecr):
        out = out.merge(ecr[["player_id", "pos_rank", "ovr_rank", "sd"]].rename(
            columns={"pos_rank": "ecr_pos_rank", "ovr_rank": "ecr_ovr_rank", "sd": "ecr_sd"}), on="player_id",
            how="left")
        out["ecr_value"] = out.player_id.map(ecr_on_fc_scale(ecr, fcp)) if len(fcp) else np.nan
    else:
        out["ecr_pos_rank"] = out["ecr_ovr_rank"] = out["ecr_sd"] = out["ecr_value"] = np.nan
    out["market"] = out.fc_value.fillna(out.ecr_value)
    out["market_src"] = np.where(out.fc_value.notna(), "fantasycalc", np.where(out.ecr_value.notna(), "experts", None))
    # Market value -> our points scale by rank, over players both sides price.
    m = out[out.market.notna() & out.position.isin(SKILL)]
    ranked = np.sort(m.value.fillna(0).to_numpy())[::-1]
    order = m.market.rank(ascending=False, method="first").astype(int) - 1
    out["market_pts"] = np.nan
    out.loc[m.index, "market_pts"] = ranked[order.to_numpy()]
    out["gap"] = out.value - out.market_pts
    out["market_rank"] = out.market.rank(ascending=False, method="first")
    out.attrs["replacement"] = ours.attrs.get("replacement")
    out.attrs["waiver"] = ours.attrs.get("waiver")
    return out


def compare(vals: pd.DataFrame) -> dict:
    """How the three views agree: rank correlations overall and per position, and average gaps."""
    from scipy.stats import spearmanr
    v = vals[vals.position.isin(SKILL)]
    pairs = [("ours", "value"), ("fantasycalc", "fc_value"), ("fantasypros", "ecr_value")]
    out = {"overall": {}, "by_position": {}}

    def corr(d, a, b):
        x = d[[a, b]].dropna()
        return None if len(x) < 8 else float(spearmanr(x[a], x[b]).statistic)
    for i, (na, a) in enumerate(pairs):
        for nb, b in pairs[i + 1:]:
            out["overall"][f"{na}~{nb}"] = corr(v[v.market.notna()], a, b)
    for pos, g in v[v.market.notna()].groupby("position"):
        out["by_position"][pos] = {f"{na}~{nb}": corr(g, a, b) for i, (na, a) in enumerate(pairs)
                                   for nb, b in pairs[i + 1:]}
        out["by_position"][pos]["mean_gap"] = float(g.gap.mean())
        out["by_position"][pos]["n"] = int(len(g))
    return out
