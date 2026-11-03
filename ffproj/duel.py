"""Start/sit duel: which of 2-4 players to start in one lineup slot, judged by your matchup.

Each candidate gets the slot in turn. The other candidates sit, any other lineup spot they leave open is filled
from the bench at max projection, and the rest of the lineup stays as it is. Every scenario is scored on one
correlated simulation of the whole roster plus the opponent's starters (common random numbers, as in
ffproj.optimizer), so the gaps between scenarios are real rather than simulation noise, and the head-to-head
odds come from the same draws.

Three goals, each with its own pick:
    win     highest chance to win this week's matchup (the default when there is an opponent)
    points  highest projected lineup total
    floor   highest 10th-percentile lineup total (the safe choice)
The reason line says why the win-chance pick differs from the points pick: underdogs need ceiling,
favourites want floor, and teammates of your starters (or of your opponent's) move with them.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .leagues.base import League, LeagueTeam
from .matchups import lineup_frame
from .optimizer import _current, eligible, max_points, roster_pool
from .variance import VarianceModel

GOALS = ("win", "points", "floor")
MAX_CANDIDATES = 4
TOSS_UP_WIN = 0.005   # win-chance gap below which a call is a toss-up (also when under 2 standard errors)
TOSS_UP_PTS = 0.3     # points gap below which a points / floor call is a toss-up


def _with_outsiders(pool: pd.DataFrame, proj: pd.DataFrame, ids: list[str]) -> pd.DataFrame:
    """The roster pool plus any candidate not on the roster (a free agent), as a bench option."""
    extra = [i for i in ids if i not in set(pool.player_id)]
    rows = proj[proj.player_id.isin(extra)].drop_duplicates("player_id")
    if rows.empty:
        return pool
    rows = rows[[c for c in pool.columns if c in rows]].assign(slot="FA", starter=False, matched=True)
    rows["locked"] = rows.locked.fillna(False).astype(bool)
    rows["injury"] = rows.injury.fillna("").astype(str)
    rows["immovable"] = rows.locked & rows.actual.notna()
    rows["value"] = np.where(rows.immovable, rows.actual.fillna(0.0), rows.proj.fillna(0.0))
    return pd.concat([pool, rows], ignore_index=True)


def _pick_slot(pool, slots, current, cand, slot):
    fits = [k for k in range(len(slots))
            if all(eligible(slots[k], pool.position[c]) for c in cand)
            and (current[k] is None or current[k] in cand or not pool.immovable[current[k]])]
    if slot is not None:
        if slot not in fits:
            raise ValueError(f"not every player can play {slots[slot] if 0 <= slot < len(slots) else 'that slot'}")
        return slot, fits
    if not fits:
        raise ValueError("these players can't play the same lineup slot")
    held = [k for k in fits if current[k] in cand]
    if held:
        return held[0], fits
    # Nobody is starting yet: they compete for an empty slot, else the weakest eligible starter's slot.
    return min(fits, key=lambda k: -1.0 if current[k] is None else pool.value[current[k]]), fits


def _pct(x: float) -> str:
    return f"{x * 100:.0f}%"


def _short(name: str) -> str:
    """Last name for prose ("Walker", not "III"); D/ST keeps its full name."""
    if name.endswith("D/ST"):
        return name
    parts = [p for p in name.split(" ") if p.rstrip(".") not in ("Jr", "Sr", "II", "III", "IV", "V")]
    return parts[-1] if parts else name


def duel(league: League, team: LeagueTeam, proj: pd.DataFrame, vm: VarianceModel, ids: list[str],
         opponent: LeagueTeam | None = None, slot: int | None = None, n_sims: int = 20000, seed: int = 0) -> dict:
    ids = list(dict.fromkeys(ids))
    if not 2 <= len(ids) <= MAX_CANDIDATES:
        raise ValueError(f"pick 2 to {MAX_CANDIDATES} different players")
    slots = [s for s in league.lineup_slots if s not in ("BENCH", "IR")]
    pool = _with_outsiders(roster_pool(team, proj), proj, ids)
    missing = [i for i in ids if i not in set(pool.player_id)]
    if missing:
        raise ValueError(f"not in this week's projections: {', '.join(missing)}")
    cand = [int(pool.index[pool.player_id == i][0]) for i in ids]
    done = [pool.name[c] for c in cand if pool.immovable[c]]
    if done:
        raise ValueError(f"{', '.join(done)}: game already final, the lineup spot is locked")
    current = _current(pool, slots)
    k, fits = _pick_slot(pool, slots, current, set(cand), slot)

    # Scenario lineups: candidate c in slot k, the other candidates benched, their spots refilled from the bench.
    holes = {j for j, i in enumerate(current) if i in cand} | {k}
    fixed = {j: i for j, i in enumerate(current) if j not in holes and i is not None}
    assigns = {}
    for c in cand:
        sub = pool.copy()
        sub.loc[[x for x in cand if x != c], "immovable"] = True   # sitting candidates are off the table
        assigns[c] = max_points(sub, slots, fixed | {k: c})

    opp = lineup_frame(opponent, proj) if opponent is not None else None
    has_opp = opp is not None and len(opp) > 0
    sims = vm.simulate(pd.concat([pool, opp], ignore_index=True) if has_opp else pool, n_sims=n_sims, seed=seed)
    mine = sims[:, :len(pool)]
    opp_total = sims[:, len(pool):].sum(axis=1) if has_opp else None

    rows, wins_by = [], {}
    for c in cand:
        idx = [i for i in assigns[c] if i is not None]
        tot = mine[:, idx].sum(axis=1)
        won = None
        if has_opp:
            won = (tot > opp_total) + 0.5 * (tot == opp_total)
            wins_by[c] = won
        fills = [pool.name[i] for j, i in enumerate(assigns[c]) if j != k and j in holes and i is not None]
        rows.append({"player_id": pool.player_id[c], "name": pool.name[c], "position": pool.position[c],
                     "team": pool.team[c], "opp": pool.opp[c], "injury": pool.injury[c],
                     "proj": float(pool.proj[c]), "p10": float(np.percentile(mine[:, c], 10)),
                     "p90": float(np.percentile(mine[:, c], 90)), "on_roster": pool.slot[c] != "FA",
                     "starting": c in current, "win": None if won is None else float(won.mean()),
                     "team_proj": float(pool.value[idx].sum()), "team_p10": float(np.percentile(tot, 10)),
                     "team_p90": float(np.percentile(tot, 90)), "fills": fills,
                     "_lineup": idx})

    score = {"win": lambda r: r["win"], "points": lambda r: r["team_proj"], "floor": lambda r: r["team_p10"]}
    by_id = dict(zip(ids, cand))
    verdict = {}
    for goal in GOALS:
        if goal == "win" and not has_opp:
            continue
        ranked = sorted(rows, key=score[goal], reverse=True)
        b, r = ranked[0], ranked[1]
        gap = score[goal](b) - score[goal](r)
        if goal == "win":
            d = wins_by[by_id[b["player_id"]]] - wins_by[by_id[r["player_id"]]]
            se = float(d.std() / np.sqrt(len(d)))
            toss = gap < max(TOSS_UP_WIN, 2 * se)
        else:
            se, toss = None, gap < TOSS_UP_PTS
        verdict[goal] = {"player_id": b["player_id"], "runner_up": r["player_id"], "gap": gap, "se": se,
                         "toss_up": bool(toss)}
    pts_pick = verdict["points"]["player_id"]
    for goal, v in verdict.items():
        b = next(x for x in rows if x["player_id"] == v["player_id"])
        r = next(x for x in rows if x["player_id"] == v["runner_up"])
        v["reason"] = _reason(goal, v, b, r, pts_pick, pool, opp, cand, by_id)

    h2h = {a["player_id"]: {b["player_id"]: float((mine[:, by_id[a["player_id"]]] > mine[:, by_id[b["player_id"]]]).mean())
                            for b in rows if b is not a} for a in rows}
    cols = mine[:, cand]
    lo, hi = np.percentile(cols, [0.5, 99.5])
    edges = np.linspace(min(lo, 0.0), max(hi, 1.0), 31)
    hist = {"edges": edges.round(2).tolist(),
            "counts": {r["player_id"]: np.histogram(mine[:, by_id[r["player_id"]]], edges)[0].tolist() for r in rows}}
    for r in rows:
        r.pop("_lineup")
    return {"slot": {"index": k, "name": slots[k]},
            "slots": [{"index": j, "name": slots[j]} for j in fits],
            "opponent": opponent.name if opponent is not None else None,
            "goal": "win" if has_opp else "points", "candidates": rows, "verdict": verdict, "h2h": h2h,
            "hist": hist, "n_sims": n_sims}


def _reason(goal, v, b, r, pts_pick, pool, opp, cand, by_id) -> str:
    B, R = _short(b["name"]), _short(r["name"])
    if v["toss_up"]:
        unit = f"{v['gap'] * 100:.1f} points of win chance" if goal == "win" else f"{v['gap']:.1f} points"
        return f"Toss-up. {B} and {R} are within {unit} of each other, so either is a fine start."
    if goal == "points":
        return f"{B} projects {b['proj']:.1f}, {b['proj'] - r['proj']:.1f} more than {R}."
    if goal == "floor":
        return (f"{B} is the safer start: your lineup's bad-week score (10th percentile) is "
                f"{b['team_p10']:.1f} with him vs {r['team_p10']:.1f} with {R}.")
    if b["player_id"] == pts_pick:
        why = f"{B} projects the most ({b['proj']:.1f} vs {r['proj']:.1f}), and that holds up in this matchup."
    elif b["win"] < 0.5:
        why = (f"You're the underdog ({_pct(b['win'])} to win), so upside beats average: {B}'s big weeks are "
               f"bigger (90th percentile {b['p90']:.1f} vs {r['p90']:.1f}).")
    else:
        why = (f"You're favored ({_pct(b['win'])} to win), so a steady floor beats average: {B} is less likely "
               f"to sink you (10th percentile {b['p10']:.1f} vs {r['p10']:.1f}).")
    # Teammates move together: one of your starters (or your opponent's) on the same NFL team.
    ib, ir = by_id[b["player_id"]], by_id[r["player_id"]]
    mates_b = [pool.name[i] for i in pool.index if i not in cand and pool.team[i] == b["team"] and pool.starter[i]]
    mates_r = [pool.name[i] for i in pool.index if i not in cand and pool.team[i] == r["team"] and pool.starter[i]]
    opp_r = [] if opp is None or not len(opp) else list(opp.name[opp.team == r["team"]])
    opp_b = [] if opp is None or not len(opp) else list(opp.name[opp.team == b["team"]])
    if mates_b and not mates_r and pool.team[ib] != pool.team[ir]:
        why += f" He also stacks with your {mates_b[0]}: their good games tend to come together."
    elif opp_r and not opp_b:
        why += f" And your opponent starts {opp_r[0]} from {R}'s team, so {R}'s good games partly help them too."
    return why
