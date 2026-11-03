"""Drop advisor: who on your roster costs the least to cut, and why.

Each droppable player gets a keep value: the larger of

    lineup value  the projected points your best lineup loses over the rest of the season without him (and
                  nobody added), playoff weeks counting PLAYOFF_W times. Every week is optimized with the
                  injury-priced projections, so byes, injured players coming back, and depth behind fragile
                  starters are all counted.
    trade value   TRADE_W x his trade-market value in the same points scale (ffproj.values market_pts). A cut
                  throws away what he would fetch in a trade, and a trade is never certain, hence the discount.

The suggestion is the lowest keep value; ties go to the fewer raw rest-of-season points. Players whose game
is final this week can't be dropped (platforms lock them), and IR / taxi spots aren't roster spots.
The waiver wire (ffproj.waivers, drop="auto") and the streaming planner both use this order.
"""
from __future__ import annotations

import pandas as pd

from .leagues.base import League, LeagueTeam
from .optimizer import _current, _fixed_from, max_points, roster_pool

PLAYOFF_W = 1.5   # a playoff-week point counts this much more than a regular-season one
TRADE_W = 0.5     # share of trade-market value a player keeps when he'd only sit on your bench
NOW_WEEKS = 2     # "lineup cost now" = this week and next


def _total(pool: pd.DataFrame, assign: list) -> float:
    return float(sum(pool.value[i] for i in assign if i is not None))


def advise(league: League, team: LeagueTeam, projs: dict[int, pd.DataFrame], playoff_weeks: list[int],
           values: pd.DataFrame | None = None) -> list[dict]:
    """Every rostered player (not IR/taxi), cheapest to cut first, with the numbers behind it.
    `projs`: week -> injury-priced projections, first week = this week."""
    slots = [s for s in league.lineup_slots if s not in ("BENCH", "IR")]
    weeks = sorted(projs)
    po = set(playoff_weeks)
    pools = {w: roster_pool(team, projs[w]) for w in weeks}
    pool0 = pools[weeks[0]]
    droppable = ~pool0.immovable.to_numpy()
    by_pid = pool0.platform_id.tolist()

    cost = {pid: {} for pid in by_pid}
    raw = {pid: 0.0 for pid in by_pid}
    for w in weeks:
        pool = pools[w]
        fixed = _fixed_from(pool, _current(pool, slots)) if w == weeks[0] else {}
        base = _total(pool, max_points(pool, slots, fixed))
        for i, pid in zip(pool.index, pool.platform_id):
            raw[pid] = raw.get(pid, 0.0) + float(pool.value[i])
            if pool.immovable[i]:
                continue
            p2 = pool.drop(index=i)
            cost.setdefault(pid, {})[w] = base - _total(p2, max_points(p2, slots, {k: j for k, j in fixed.items()
                                                                                    if j != i}))

    market = {} if values is None or "market_pts" not in values else \
        values.drop_duplicates("player_id").set_index("player_id").market_pts.to_dict()
    best_fa = _best_free_agents(league, projs)
    out = []
    for i, r in pool0.iterrows():
        c = cost.get(r.platform_id, {})
        ros = sum(v * (PLAYOFF_W if w in po else 1.0) for w, v in c.items())
        now = sum(v for w, v in c.items() if w in weeks[:NOW_WEEKS])
        playoff = sum(v for w, v in c.items() if w in po)
        mk = market.get(r.player_id)
        mk = 0.0 if mk is None or pd.isna(mk) else float(mk)
        keep = max(ros, TRADE_W * mk)
        fa = best_fa.get(r.position)
        row = {"platform_id": r.platform_id, "player_id": r.player_id, "name": r["name"], "position": r.position,
               "slot": r.slot, "droppable": bool(droppable[i]), "keep": keep, "lineup_ros": ros,
               "lineup_now": now, "lineup_playoffs": playoff, "trade_value": mk, "ros_pts": raw[r.platform_id],
               "replacement": None if fa is None or fa[1] < raw[r.platform_id] else fa[0]}
        row["why"] = _why(row, bool(po & set(weeks)))
        out.append(row)
    out.sort(key=lambda x: (not x["droppable"], round(x["keep"], 1), x["ros_pts"]))
    return out


def _best_free_agents(league: League, projs: dict[int, pd.DataFrame]) -> dict[str, tuple[str, float]]:
    """position -> (name, rest-of-season points) of the best unrostered player there."""
    taken = {s.player_id for t in league.teams.values() for s in t.roster if s.player_id}
    long = pd.concat([p[["player_id", "name", "position", "proj"]] for p in projs.values()])
    long = long[~long.player_id.isin(taken)]
    tot = long.groupby(["player_id", "name", "position"], as_index=False).proj.sum()
    best = tot.sort_values("proj", ascending=False).drop_duplicates("position")
    return {r.position: (r["name"], float(r.proj)) for _, r in best.iterrows()}


def _why(r: dict, has_playoffs: bool) -> str:
    """One plain sentence on what cutting him costs."""
    if not r["droppable"]:
        return "His game is final this week, so the platform has him locked."
    if r["lineup_ros"] < 0.5:
        lineup = "He never makes your best lineup the rest of the way"
    elif r["lineup_now"] < 0.5:
        lineup = f"He's not in your lineup now but adds {r['lineup_ros']:.1f} weighted points later"
        if has_playoffs and r["lineup_playoffs"] >= 0.5:
            lineup += f" ({r['lineup_playoffs']:.1f} in the playoffs)"
    else:
        lineup = f"Losing him costs your lineup {r['lineup_ros']:.1f} weighted points the rest of the way"
    if TRADE_W * r["trade_value"] > r["lineup_ros"] + 0.5:
        trade = f"; trade him instead of cutting: the market values him at {r['trade_value']:.0f} points"
    elif r["trade_value"] < 1:
        trade = " and he has little trade value"
    else:
        trade = ""
    repl = f". A free agent ({r['replacement']}) projects as well" if r["replacement"] else ""
    return f"{lineup}{trade}{repl}."


def open_spots(league: League, team: LeagueTeam, proj: pd.DataFrame) -> int | None:
    """Free roster spots (None if the league doesn't say how big rosters are)."""
    if league.roster_size is None:
        return None
    return league.roster_size - len(roster_pool(team, proj))


def suggestion(advice: list[dict], exclude: set[str] = frozenset()) -> dict | None:
    """The cheapest droppable player, skipping platform ids in `exclude`."""
    return next((a for a in advice if a["droppable"] and a["platform_id"] not in exclude), None)

