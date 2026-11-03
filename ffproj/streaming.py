"""Streaming planner: which D/ST, kicker, TE (or QB, in 1-QB leagues) to pick up, and for how long.

Streaming one week at a time wastes moves: a D/ST that is good this week and next beats two one-week picks.
For the next few weeks this takes your current player and the best free agents at the position, then finds
the sequence of holds that maximizes projected points minus a cost per move (a small dynamic program over
"who you hold each week"). The answer reads "add X now, hold through week N, then switch to Y".

D/ST and K are swapped in one roster spot. For TE and QB your starter is kept, and a streamer is added only
for the weeks he outscores him (a bye, a bad matchup): "Keep Loveland and add Okonkwo for week 10".

A player whose game this week is already final adds nothing this week. Weeks without a Vegas line yet use
the model's no-line defaults (`lined: false`), so later weeks of a plan are softer than the first.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .leagues.base import League
from .playoffs import starter_levels, tier

POSITIONS = ("DST", "K", "TE", "QB")
CANDIDATES = 12     # free agents considered per position (by total over the window)
HORIZON = 4         # weeks planned
COSTS = {"free": 0.0, "cheap": 1.5, "precious": 4.0}   # points one move must be worth
KEEPERS = ("TE", "QB")   # positions where your own starter is kept and a streamer only covers weeks he loses


def positions_for(league: League) -> list[str]:
    """D/ST and K where the league starts them; TE where it starts exactly one (two-TE leagues hold theirs);
    QB only in 1-QB leagues (streaming a superflex QB is rare)."""
    slots = list(league.lineup_slots)
    out = [p for p in ("DST", "K") if p in slots]
    if slots.count("TE") == 1:
        out.append("TE")
    if "QB" in slots and not set(slots) & {"SUPERFLEX", "OP"}:
        out.append("QB")
    return out


def plan(league: League, team_id: str, projs: dict[int, pd.DataFrame], position: str, weeks: list[int],
         lined: dict[int, set[str]], move_cost: float = COSTS["cheap"],
         on_waivers: dict[str, float] | None = None) -> dict:
    team = league.teams[team_id]
    weeks = [w for w in weeks if w in projs][:HORIZON]
    rostered = {s.player_id for t in league.teams.values() for s in t.roster if s.player_id}
    mine_ids = [s.player_id for s in team.roster if s.player_id and s.position == position and s.slot != "IR"]

    slots = [s for s in league.lineup_slots if s not in ("BENCH", "IR")]
    levels = {w: starter_levels(projs[w], slots, len(league.teams)).get(position, 0.0) for w in weeks}

    def cell(pid: str, w: int, owned: bool) -> dict:
        p = projs[w][projs[w].player_id == pid]
        if p.empty:
            return {"proj": 0.0, "opp": None, "bye": True, "final": False, "tier": 5, "lined": False,
                    "opp_implied": None}
        r = p.iloc[0]
        bye = not isinstance(r.opp, str) or r.injury == "BYE"
        final = bool(r.get("locked")) and pd.notna(r.get("actual"))
        val = 0.0 if bye else float(r.actual if final and owned else 0.0 if final else r.proj)
        return {"proj": val, "opp": None if bye else r.opp, "bye": bye, "final": final,
                "tier": 5 if bye else tier(val, levels[w]),
                "lined": isinstance(r.team, str) and r.team in lined.get(w, set()),
                "opp_implied": None if position != "DST" or pd.isna(r.get("points_allowed")) else
                float(r.points_allowed)}

    def info(pid: str) -> dict:
        for w in weeks:
            p = projs[w][projs[w].player_id == pid]
            if len(p):
                r = p.iloc[0]
                return {"player_id": pid, "name": r["name"], "team": r.team, "injury": r.injury or "",
                        "headshot": r.get("headshot")}
        return {"player_id": pid, "name": pid, "team": None, "injury": "", "headshot": None}

    # Free agents at the position, best first over the window.
    pool = pd.concat([projs[w][projs[w].position == position][["player_id", "proj"]] for w in weeks])
    totals = pool.groupby("player_id").proj.sum()
    fas = [p for p in totals.sort_values(ascending=False).index if p not in rostered][:CANDIDATES]
    mine_tot = {p: totals.get(p, 0.0) for p in mine_ids}
    current = max(mine_tot, key=mine_tot.get) if mine_tot else None

    ids = ([current] if current else []) + fas
    rows = []
    for pid in ids:
        owned = pid == current
        cells = {str(w): cell(pid, w, owned) for w in weeks}
        rows.append(info(pid) | {"mine": owned, "weeks": cells, "total": sum(c["proj"] for c in cells.values()),
                                 "waivers_until": (on_waivers or {}).get(pid)})
    V = np.array([[r["weeks"][str(w)]["proj"] for w in weeks] for r in rows]) if rows else np.zeros((0, len(weeks)))

    # Two ways to stream. D/ST and K are commodities: one roster spot, swapped (state = who holds it).
    # A TE or QB you'd start anyway is kept: you add a streamer only for weeks he beats your guy, e.g. a bye
    # (state = which streamer, if any, sits next to him; a week counts the better of the two).
    T = len(weeks)
    keep = position in KEEPERS and current is not None
    if keep:
        states = [-1] + list(range(1, len(rows)))
        value = lambda st, t: V[0, t] if st < 0 else max(V[0, t], V[st, t])  # noqa: E731
        moved = lambda prev, st: st >= 0 and st != prev  # noqa: E731
        start = -1
    else:
        states = list(range(len(rows)))
        value = lambda st, t: V[st, t]  # noqa: E731
        moved = lambda prev, st: st != prev  # noqa: E731
        start = 0 if current else -1
    path = _best_path(states, value, lambda p_, s_: move_cost * moved(p_, s_), start, T)

    starts = {}
    for t, st in enumerate(path):
        plays = st if not keep or (st >= 0 and V[st, t] > V[0, t]) else 0
        starts[str(weeks[t])] = rows[plays]["player_id"] if plays >= 0 else None
    segments = []
    for t, st in enumerate(path):
        if st < 0:
            continue
        if segments and segments[-1]["index"] == st and segments[-1]["to_week"] == weeks[t - 1]:
            segments[-1]["to_week"] = weeks[t]
            segments[-1]["points"] += V[st, t]
        else:
            segments.append({"index": st, "player_id": rows[st]["player_id"], "name": rows[st]["name"],
                             "from_week": weeks[t], "to_week": weeks[t], "points": V[st, t],
                             "add": not rows[st]["mine"]})
    for seg in segments:
        seg.pop("index")
    moves = sum(1 for t, st in enumerate(path) if moved(path[t - 1] if t else start, st))
    plan_pts = float(sum(value(st, t) for t, st in enumerate(path)))
    hold_pts = float(V[0].sum()) if current else 0.0
    summary = _keep_summary(segments, rows[0], weeks) if keep else _summary(segments)
    return {"position": position, "mode": "keep" if keep else "swap",
            "weeks": [{"week": w, "lined": bool(lined.get(w))} for w in weeks], "current": current,
            "move_cost": move_cost, "rows": rows, "plan": segments, "starts": starts, "moves": moves,
            "plan_pts": plan_pts, "hold_pts": hold_pts, "gain": plan_pts - hold_pts,
            "net_gain": plan_pts - hold_pts - moves * move_cost, "summary": summary}


def _best_path(states: list[int], value, cost, start: int, T: int) -> list[int]:
    """Dynamic program: the state per week maximizing sum(value) - sum(cost of each change)."""
    if not states or not T:
        return []
    k = len(states)
    best = np.full((T, k), -np.inf)
    back = np.zeros((T, k), dtype=int)
    for j, st in enumerate(states):
        best[0, j] = value(st, 0) - cost(start, st)
    for t in range(1, T):
        for j, st in enumerate(states):
            cand = [best[t - 1, i] - cost(states[i], st) for i in range(k)]
            back[t, j] = int(np.argmax(cand))
            best[t, j] = cand[back[t, j]] + value(st, t)
    j = int(np.argmax(best[T - 1]))
    path = []
    for t in range(T - 1, -1, -1):
        path.append(states[j])
        j = back[t, j]
    return path[::-1]


def _span(s: dict) -> str:
    return f"week {s['from_week']}" if s["from_week"] == s["to_week"] else f"weeks {s['from_week']}–{s['to_week']}"


def _summary(segments: list[dict]) -> str:
    if not segments:
        return "No one at this position is projected over these weeks."
    if len(segments) == 1 and not segments[0]["add"]:
        return f"Keep {segments[0]['name']}: no free agent beats him by enough to be worth a move."
    parts = []
    for i, s in enumerate(segments):
        verb = ("Add" if i == 0 else "then switch to") if s["add"] else ("Keep" if i == 0 else "then go back to")
        parts.append(f"{verb} {s['name']} for {_span(s)}")
    return ", ".join(parts) + "."


def _keep_summary(segments: list[dict], cur: dict, weeks: list[int]) -> str:
    if not segments:
        return f"Keep {cur['name']}: no free agent beats him by enough to be worth a pickup."
    parts = []
    for i, s in enumerate(segments):
        byes = [w for w in weeks if s["from_week"] <= w <= s["to_week"] and cur["weeks"][str(w)]["bye"]]
        why = f" ({_short(cur['name'])}'s bye)" if byes else ""
        parts.append(f"{'add' if i == 0 else 'then'} {s['name']} for {_span(s)}{why}")
    return f"Keep {cur['name']} and " + ", ".join(parts) + "."


def _short(name: str) -> str:
    parts = [p for p in name.split(" ") if p.rstrip(".") not in ("Jr", "Sr", "II", "III", "IV", "V")]
    return parts[-1] if parts else name
