"""Lineup optimizer.

Two objectives:
  * max projected points: exact assignment of players to slots (Hungarian algorithm), respecting slot
    eligibility; greedy filling gets FLEX/SUPERFLEX wrong;
  * max win probability vs this week's opponent: one joint, correlated simulation of the whole roster plus the
    opponent's starters, then local search over swaps starting from the max-points lineup. Every candidate
    lineup is scored on the *same* simulations (common random numbers), so comparisons are not noise-driven,
    and a swap must beat MIN_GAIN to be taken. Underdogs naturally drift toward volatile players, favourites
    toward safe ones.

Players whose game is already final are immovable (platforms lock them); bye/out/IR players can be benched.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy.optimize import linear_sum_assignment

from .leagues.base import League, LeagueTeam
from .matchups import lineup_frame
from .variance import VarianceModel

ELIGIBLE = {
    "QB": {"QB"}, "RB": {"RB"}, "WR": {"WR"}, "TE": {"TE"}, "K": {"K"}, "DST": {"DST"},
    "FLEX": {"RB", "WR", "TE"}, "RB/WR": {"RB", "WR"}, "WR/TE": {"WR", "TE"}, "RB/WR/TE": {"RB", "WR", "TE"},
    "SUPERFLEX": {"QB", "RB", "WR", "TE"}, "OP": {"QB", "RB", "WR", "TE"},
}
MIN_GAIN = 0.003  # win-probability improvement a swap must clear


def eligible(slot: str, pos: str) -> bool:
    return pos in ELIGIBLE.get(slot, {slot})


@dataclass
class Lineup:
    assign: list  # per slot: row index into the roster frame, or None (empty slot)
    proj: float
    win: float | None


def roster_pool(team: LeagueTeam, proj: pd.DataFrame) -> pd.DataFrame:
    """Every player who could be started (bench + starters, not IR), with values for optimizing."""
    r = lineup_frame(team, proj, starters_only=False)
    r = r[~r.slot.isin(["IR", "TAXI"])].reset_index(drop=True)  # taxi players cannot be started
    r["immovable"] = r.locked & r.actual.notna()
    r["value"] = _value(r)
    return r


def _value(r: pd.DataFrame) -> np.ndarray:
    """Points the player will contribute: the final score if his game is over, else the projection."""
    final = r.locked & r.actual.notna()
    return np.where(final, r.actual.fillna(0.0), r.proj.fillna(0.0))


def _current(pool: pd.DataFrame, slots: list[str]) -> list:
    """Map the platform's current starters onto slot positions (in lineup order)."""
    assign, used = [], set()
    for s in slots:
        cand = pool[(pool.slot == s) & pool.starter & ~pool.index.isin(used)]
        if len(cand):
            i = int(cand.index[0])
            used.add(i)
            assign.append(i)
        else:
            assign.append(None)
    return assign


def max_points(pool: pd.DataFrame, slots: list[str], fixed: dict[int, int] | None = None) -> list:
    """Exact max-projection assignment. `fixed` = {slot_idx: row} pinned (immovable players)."""
    fixed = fixed or {}
    free_slots = [k for k in range(len(slots)) if k not in fixed]
    taken = set(fixed.values())
    # Plain python lookups: this runs hundreds of times per waiver evaluation, and pandas scalar access dominates.
    value = dict(zip(pool.index, pool.value.to_numpy(dtype=float)))
    position = dict(zip(pool.index, pool.position))
    cand = [i for i, imm in zip(pool.index, pool.immovable.to_numpy(dtype=bool)) if i not in taken and not imm]
    assign = [fixed.get(k) for k in range(len(slots))]
    if not free_slots:
        return assign
    BIG = 1e6
    # columns: candidate players, then one "leave empty" column per slot (cost 0)
    cost = np.full((len(free_slots), len(cand) + len(free_slots)), 0.0)
    for a, k in enumerate(free_slots):
        for b, i in enumerate(cand):
            cost[a, b] = -value[i] if eligible(slots[k], position[i]) else BIG
    rows, cols = linear_sum_assignment(cost)
    for a, b in zip(rows, cols):
        if b < len(cand) and cost[a, b] < BIG:
            assign[free_slots[a]] = cand[b]
    return assign


def _fixed_from(pool: pd.DataFrame, current: list) -> dict[int, int]:
    return {k: i for k, i in enumerate(current) if i is not None and pool.immovable[i]}


def optimize(league: League, team: LeagueTeam, proj: pd.DataFrame, vm: VarianceModel,
             opponent: LeagueTeam | None = None, n_sims: int = 20000, seed: int = 0) -> dict:
    slots = [s for s in league.lineup_slots if s not in ("BENCH", "IR")]
    pool = roster_pool(team, proj)
    current = _current(pool, slots)
    fixed = _fixed_from(pool, current)
    best_pts = max_points(pool, slots, fixed)

    opp = lineup_frame(opponent, proj) if opponent is not None else None
    sims_pool = None
    if opp is not None and len(opp):
        sim_in = pd.concat([pool.assign(proj=pool.proj), opp], ignore_index=True)
        sims = vm.simulate(sim_in, n_sims=n_sims, seed=seed)
        sims_pool, opp_total = sims[:, :len(pool)], sims[:, len(pool):].sum(axis=1)

    def score(assign) -> Lineup:
        idx = [i for i in assign if i is not None]
        pts = float(pool.value[idx].sum())
        if sims_pool is None:
            return Lineup(list(assign), pts, None)
        tot = sims_pool[:, idx].sum(axis=1)
        return Lineup(list(assign), pts, float((tot > opp_total).mean() + 0.5 * (tot == opp_total).mean()))

    cur, pts_lineup = score(current), score(best_pts)
    win_lineup = pts_lineup
    if sims_pool is not None:
        win_lineup = _local_search(pool, slots, pts_lineup, score)
    opp_proj = float(_value(opp).sum()) if opp is not None and len(opp) else None
    # `score` rates any other assignment on the same simulations (Today prices single swaps with it).
    return {"slots": slots, "pool": pool, "current": cur, "max_points": pts_lineup, "max_win": win_lineup,
            "opponent": opp, "opponent_proj": opp_proj, "score": score}


def _local_search(pool, slots, start: Lineup, score) -> Lineup:
    best = start
    movable = [k for k in range(len(slots)) if best.assign[k] is None or not pool.immovable[best.assign[k]]]
    while True:
        improved = None
        for k in movable:
            for i in pool.index:
                if pool.immovable[i] or not eligible(slots[k], pool.position[i]) or best.assign[k] == i:
                    continue
                new = list(best.assign)
                if i in new:  # swap two starters' slots if both fit
                    k2 = new.index(i)
                    if new[k] is not None and not eligible(slots[k2], pool.position[new[k]]):
                        continue
                    new[k2] = new[k]
                new[k] = i
                cand = score(new)
                if cand.win > best.win + MIN_GAIN and (improved is None or cand.win > improved.win):
                    improved = cand
        if improved is None:
            return best
        best = improved


def lineup_table(res: dict, which: str) -> pd.DataFrame:
    pool, slots, lu = res["pool"], res["slots"], res[which]
    cur = res["current"].assign
    rows = []
    for k, (s, i) in enumerate(zip(slots, lu.assign)):
        if i is None:
            rows.append({"slot": s, "name": "(empty)"})
            continue
        p = pool.loc[i]
        rows.append({"slot": s, "name": p["name"], "pos": p.position, "team": p.team, "opp": p.opp,
                     "proj": p.proj, "actual": p.actual, "p10": p.p10, "p90": p.p90, "injury": p.injury,
                     "change": "" if i in cur else "IN"})
    return pd.DataFrame(rows)


def moves(res: dict, which: str) -> list[str]:
    """Human-readable 'start X over Y' list relative to the current lineup."""
    pool = res["pool"]
    out = []
    for a, b in move_pairs(res, which):
        if a is None:
            out.append(f"Bench **{pool.loc[b]['name']}**")
            continue
        pa = pool.loc[a]
        line = f"Start **{pa['name']}** ({pa.position}, {pa.proj:.1f})"
        if b is not None:
            pb = pool.loc[b]
            line += f" over **{pb['name']}** ({pb.position}, {pb.proj:.1f}{', ' + pb.injury if pb.injury else ''})"
        out.append(line)
    return out


def move_pairs(res: dict, which: str) -> list[tuple]:
    """(incoming row, outgoing row) pairs vs the current lineup; (None, row) = just bench that player."""
    pool, slots = res["pool"], res["slots"]
    cur_a, new_a = res["current"].assign, res[which].assign
    cur = {i for i in cur_a if i is not None}
    new = {i for i in new_a if i is not None}
    ins, outs = new - cur, cur - new
    # Pair each newcomer with whoever he displaces: first the old occupant of his slot, then (after slot
    # shuffles) the departing player whose position fits that slot, then anyone left.
    pairs, left_out = [], set(outs)
    for k, a in enumerate(new_a):
        if a in ins and cur_a[k] in left_out:
            pairs.append((a, cur_a[k]))
            left_out.discard(cur_a[k])
    paired = {a for a, _ in pairs}
    for k, a in enumerate(new_a):
        if a in ins and a not in paired:
            fit = [b for b in left_out if eligible(slots[k], pool.position[b])] or list(left_out)
            b = max(fit, key=lambda i: pool.value[i]) if fit else None
            pairs.append((a, b))
            left_out.discard(b)
    pairs = sorted(pairs, key=lambda ab: -pool.value[ab[0]])
    return pairs + [(None, b) for b in left_out]


def find_my_team(league: League, username: str | None) -> str | None:
    if not username:
        return None
    for tid, t in league.teams.items():
        if t.owner.lower() == username.lower():
            return tid
    return None


def opponent_of(league: League, team_id: str) -> str | None:
    for a, b in league.matchups:
        if a == team_id:
            return b
        if b == team_id:
            return a
    return None
