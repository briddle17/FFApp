"""Waiver wire: every player no team in the league rosters, valued against *your* lineup.

The headline number is lineup gain: how many projected points your best possible lineup gains if you add the
player (dropping someone when the roster is full), for each week that has Vegas lines. A good free agent who
would only sit on your bench is worth ~0 to you that week, which is exactly what this measures. Raw
projections, recent form and league-wide trending adds are reported next to it.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .leagues.base import League, LeagueTeam
from .optimizer import ELIGIBLE, _current, _fixed_from, max_points, roster_pool
from .scoring import Scoring, fantasy_points

FORM_GAMES = 3     # "recent form" = average of the last N games played this season
MIN_PROJ = 0.5     # free agents projected below this in every week (and not trending) are not worth listing
DROP_OPTIONS = 3   # ranked drop suggestions shown (the first is the one used)
SWAP_POSITIONS = ("DST", "K")  # adding one of these drops your weakest one, not a player at another position


def rostered_ids(league: League) -> set[str]:
    return {s.player_id for t in league.teams.values() for s in t.roster if s.player_id}


def recent_form(players: pd.DataFrame, season: int, scoring: Scoring, ids) -> pd.DataFrame:
    """Per player: average points over the last FORM_GAMES games, season points per game, games played."""
    h = players[(players.season == season) & players.player_id.isin(ids)]
    if h.empty:
        return pd.DataFrame(columns=["form", "season_ppg", "games"])
    h = h.assign(points=fantasy_points(h, scoring)).sort_values(["week"])
    g = h.groupby("player_id").points
    return pd.DataFrame({"form": h.groupby("player_id").tail(FORM_GAMES).groupby("player_id").points.mean(),
                         "season_ppg": g.mean(), "games": g.size()})


def _week_state(team: LeagueTeam, proj: pd.DataFrame, slots: list[str]) -> dict:
    pool = roster_pool(team, proj)
    fixed = _fixed_from(pool, _current(pool, slots))
    assign = max_points(pool, slots, fixed)
    return {"pool": pool, "fixed": fixed, "assign": assign, "total": _total(pool, assign)}


def _total(pool: pd.DataFrame, assign: list) -> float:
    idx = [i for i in assign if i is not None]
    return float(pool.value.loc[idx].sum()) if idx else 0.0


def _with(ws: dict, slots: list[str], add: dict | None, drop_idx: int | None) -> tuple[pd.DataFrame, list]:
    """Best lineup after dropping row `drop_idx` and adding the free agent `add` (as row index len(pool))."""
    pool = ws["pool"][["name", "position", "value", "immovable"]]
    fixed = dict(ws["fixed"])
    if drop_idx is not None:
        pool = pool.drop(index=drop_idx)
        fixed = {k: i for k, i in fixed.items() if i != drop_idx}
    if add is not None:
        pool = pd.concat([pool, pd.DataFrame([add], index=[len(ws["pool"])])])
    return pool, max_points(pool, slots, fixed)


def drop_scores(states: dict[int, dict], form: pd.DataFrame) -> pd.Series:
    """How much each rostered player is worth keeping: his best weekly value, or his season scoring rate if
    that is higher, so a starter who is out or on bye this week is not the suggested drop. (Used after lineup
    cost: a D/ST has no per-game history, so the only one on a roster is protected by its lineup cost.)"""
    any_ws = next(iter(states.values()))
    best = pd.concat([ws["pool"].value for ws in states.values()], axis=1).max(axis=1)
    ppg = any_ws["pool"].player_id.map(form.season_ppg).fillna(0.0)
    return np.maximum(best, ppg)


def evaluate(league: League, team: LeagueTeam, projs: dict[int, pd.DataFrame], players: pd.DataFrame,
             season: int, drop: str | None = "auto", trending: dict[str, int] | None = None,
             on_waivers: dict[str, float] | None = None, advice: list[dict] | None = None) -> dict:
    """Value every free agent for `team`. `projs` = {week: projections}, first week = the current one.
    `drop`: "auto" (suggest one when the roster is full), "none", or a platform id from the team's roster.
    `advice`: ffproj.drops.advise output; "auto" then drops its pick (rest of season, playoffs, trade value)
    instead of the two-week lineup-cost rule, and roster rows carry its numbers."""
    slots = [s for s in league.lineup_slots if s not in ("BENCH", "IR")]
    trending, on_waivers = trending or {}, on_waivers or {}
    weeks = list(projs)
    states = {w: _week_state(team, projs[w], slots) for w in weeks}
    pool0 = states[weeks[0]]["pool"]
    open_spots = None if league.roster_size is None else league.roster_size - len(pool0)

    taken = rostered_ids(league)
    usable = set().union(*(ELIGIBLE.get(s, {s}) for s in slots))
    cand = pd.concat([p.assign(week=w) for w, p in projs.items()])
    cand = cand[~cand.player_id.isin(taken) & cand.position.isin(usable)]
    form = recent_form(players, season, league.scoring, set(cand.player_id) | set(pool0.player_id.dropna()))

    keep = drop_scores(states, form)
    droppable = ~pool0.immovable.to_numpy()
    # Lineup points lost (over the projected weeks) if the player were cut with nobody added.
    cost = pd.Series({i: sum(states[w]["total"] - _total(*_with(states[w], slots, None, i)) for w in weeks)
                      for i in pool0.index[droppable]}, dtype=float)
    need = open_spots is None or open_spots <= 0
    # Drop candidates, best first: the drop advisor's order (rest of season), or without it the cheapest to lose
    # from the lineup now, then the least valuable to keep long-term.
    row_of = {pid: i for i, pid in zip(pool0.index, pool0.platform_id)}
    ranked = [row_of[a["platform_id"]] for a in advice or [] if a["droppable"] and a["platform_id"] in row_of]
    basis_season = bool(ranked)
    if not ranked:
        ranked = sorted(cost.index, key=lambda i: (round(cost[i], 1), keep[i]))
    options = [int(i) for i in ranked[:DROP_OPTIONS]] if need else []
    if drop == "auto":
        drop_idx = options[0] if options else None
    elif drop and drop != "none":
        hit = pool0.index[pool0.platform_id == drop]
        drop_idx = int(hit[0]) if len(hit) else None
    else:
        drop_idx = None
    # A D/ST or K pickup is a like-for-like swap: it drops your weakest one (cheapest to lose now, then least
    # worth keeping), whatever the table's drop is. Only when the drop is automatic and the roster is full.
    swap = {}
    if drop == "auto" and need:
        for pos in SWAP_POSITIONS:
            same = [i for i in cost.index if pool0.position[i] == pos]
            if same:
                swap[pos] = min(same, key=lambda i: (round(cost[i], 1), keep[i]))

    wide = cand.pivot_table(index="player_id", columns="week", values="proj", aggfunc="first")
    info = cand.drop_duplicates("player_id").set_index("player_id")
    keep_ids = wide.index[(wide.max(axis=1) >= MIN_PROJ) | wide.index.isin(list(trending))]

    # Dropping the same player is common to many candidates, so its cost is computed once per week and drop.
    base_after_drop = {(w, i): _total(*_with(states[w], slots, None, i)) for w in weeks
                       for i in {drop_idx, *swap.values()}}

    rows = []
    for pid in keep_ids:
        p = info.loc[pid]
        di = swap.get(p.position, drop_idx)
        out = {"player_id": pid, "name": p["name"], "position": p.position, "team": p.team,
               "headshot": p.get("headshot"), "injury": p.injury, "trending": trending.get(pid, 0),
               "status": "waivers" if pid in on_waivers else "free agent",
               "waivers_until": on_waivers.get(pid), "gain": 0.0, "weeks": {},
               "drop": None if di is None else pool0.platform_id[di]}
        for w in weeks:
            ws = states[w]
            r = projs[w][projs[w].player_id == pid]
            if r.empty:  # bye (or no game this week)
                out["weeks"][w] = {"proj": 0.0, "opp": None, "gain": round(base_after_drop[(w, di)] - ws["total"], 2),
                                   "slot": None, "bumps": None}
                out["gain"] += out["weeks"][w]["gain"]
                continue
            r = r.iloc[0]
            # A free agent whose game has already been played this week can no longer help you this week.
            value = 0.0 if bool(r.locked) else float(r.proj)
            add = {"name": p["name"], "position": p.position, "value": value, "immovable": False}
            pool, assign = _with(ws, slots, add, di)
            gain = _total(pool, assign) - ws["total"]
            new_i = len(ws["pool"])
            slot = slots[assign.index(new_i)] if new_i in assign else None
            gone = [i for i in ws["assign"] if i is not None and i not in assign]
            bumps = ws["pool"].name[gone[0]] if slot and gone else ("empty slot" if slot else None)
            out["weeks"][w] = {"proj": round(float(r.proj), 2), "p10": r.get("p10"), "p90": r.get("p90"),
                               "opp": r.opp, "locked": bool(r.locked), "gain": round(gain, 2), "slot": slot,
                               "bumps": bumps}
            out["gain"] += gain
        out["gain"] = round(out["gain"], 2)
        f = form.loc[pid] if pid in form.index else None
        out.update({"form": None if f is None else f.form, "season_ppg": None if f is None else f.season_ppg,
                    "games": 0 if f is None else int(f.games)})
        rows.append(out)
    rows.sort(key=lambda x: (-x["gain"], -max(v["proj"] for v in x["weeks"].values())))

    adv = {a["platform_id"]: a for a in advice or []}
    roster = []
    for i, r in pool0.iterrows():
        a = adv.get(r.platform_id, {})
        roster.append({"platform_id": r.platform_id, "player_id": r.player_id, "name": r["name"],
                       "position": r.position, "slot": r.slot, "keep_score": round(float(keep[i]), 2),
                       "droppable": bool(droppable[i]), "lineup_cost": round(float(cost.get(i, np.nan)), 2), "season_ppg": form.season_ppg.get(r.player_id),
                       "weeks": {w: round(float(states[w]["pool"].value[i]), 2) for w in weeks},
                       "starts": [w for w in weeks if i in states[w]["assign"]],
                       "keep": a.get("keep"), "lineup_ros": a.get("lineup_ros"),
                       "lineup_playoffs": a.get("lineup_playoffs"), "trade_value": a.get("trade_value"),
                       "replacement": a.get("replacement"), "why": a.get("why")})
    return {"weeks": weeks, "open_spots": open_spots, "drop_basis": "season" if basis_season else "two_weeks",
            "drop_options": [pool0.platform_id[i] for i in options],
            "drop": None if drop_idx is None else pool0.platform_id[drop_idx],
            "drop_cost": {w: round(base_after_drop[(w, drop_idx)] - states[w]["total"], 2) for w in weeks},
            "players": rows, "roster": roster}
