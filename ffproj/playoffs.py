"""Playoff lens: your roster and trade targets seen through your league's playoff weeks only.

Rest-of-season values weigh week 10 like week 16; a title is decided in the playoff weeks. For each playoff
week this builds your best lineup (exact assignment, ffproj.optimizer.max_points), shades every player's week
against that position's starter level that week, flags core starters who are on bye or out in a round, and
ranks players on other rosters (and free agents) by how many points they add to your playoff-week lineups.

Weeks without a Vegas line yet are marked `lined: false`: their projections use the model's no-line
defaults, so treat them as softer.
"""
from __future__ import annotations

from collections import Counter

import numpy as np
import pandas as pd

from .leagues.base import League
from .matchups import lineup_frame
from .optimizer import eligible, max_points

TIERS = [(1.25, 1), (1.05, 2), (0.85, 3), (0.6, 4)]   # projection / position starter level -> tier (5 = worst)
CANDIDATES = 80      # trade/pickup targets screened (by raw playoff points) before the lineup test
MIN_GAIN = 1.0       # a target must add at least this many playoff-week lineup points


def round_names(rounds: list[list[int]]) -> dict[int, str]:
    """NFL week -> "Final" / "Semifinal" / "Quarterfinal" / "Round 1"; two-week rounds say which week."""
    names = ["Final", "Semifinal", "Quarterfinal"]
    out = {}
    for i, weeks in enumerate(reversed(rounds)):
        name = names[i] if i < len(names) else f"Round {len(rounds) - i}"
        for j, w in enumerate(weeks):
            out[w] = name if len(weeks) == 1 else f"{name} (week {j + 1} of {len(weeks)})"
    return out


def tier(proj: float, level: float) -> int:
    if not level or level <= 0:
        return 3
    r = proj / level
    return next((t for cut, t in TIERS if r >= cut), 5)


def starter_levels(proj: pd.DataFrame, slots: list[str], n_teams: int) -> dict[str, float]:
    """Each position's starter level this week: the projection of the last starter league-wide (QB12 in a
    12-team 1-QB league). Flex spots are not counted, so the level is a little high for RB/WR/TE."""
    out = {}
    for pos, n in Counter(s for s in slots if s in ("QB", "RB", "WR", "TE", "K", "DST")).items():
        p = proj[(proj.position == pos) & (proj.proj > 0)].proj.sort_values(ascending=False)
        out[pos] = float(p.iloc[min(len(p), n * n_teams) - 1]) if len(p) else 0.0
    return out


def _ready(r: pd.DataFrame) -> pd.DataFrame:
    r = r.reset_index(drop=True)
    r["immovable"] = r.locked.fillna(False).astype(bool) & r.actual.notna()
    r["value"] = np.where(r.immovable, r.actual.fillna(0.0), r.proj.fillna(0.0)).astype(float)
    return r


def _pool(team, proj: pd.DataFrame) -> pd.DataFrame:
    """Roster (IR included: he may be back by then), ready for max_points."""
    r = lineup_frame(team, proj, starters_only=False)
    return _ready(r[r.slot != "TAXI"])


def _plus(pool: pd.DataFrame, extra: pd.DataFrame) -> pd.DataFrame:
    """The pool with one outside player added to the bench."""
    add = extra[[c for c in pool.columns if c in extra]].assign(slot="ADD", starter=False, matched=True)
    return _ready(pd.concat([pool, add], ignore_index=True))


def _best(pool: pd.DataFrame, slots: list[str]) -> tuple[list, float]:
    assign = max_points(pool, slots)
    return assign, float(sum(pool.value[i] for i in assign if i is not None))


def lens(league: League, team_id: str, projs: dict[int, pd.DataFrame], rounds: list[list[int]],
         lined: dict[int, set[str]], values: pd.DataFrame | None = None) -> dict:
    """`projs`: week -> projections (injury-priced). `lined`: week -> teams whose game has a Vegas line."""
    team = league.teams[team_id]
    slots = [s for s in league.lineup_slots if s not in ("BENCH", "IR")]
    names = round_names(rounds)
    weeks = [w for r in rounds for w in r if w in projs]
    if not weeks:
        return {"weeks": [], "players": [], "lineups": [], "problems": [], "targets": [], "slots": slots}

    pools, bases, assigns, levels = {}, {}, {}, {}
    for w in weeks:
        pools[w] = _pool(team, projs[w])
        assigns[w], bases[w] = _best(pools[w], slots)
        levels[w] = starter_levels(projs[w], slots, len(league.teams))

    # Player x week grid.
    players = {}
    for w in weeks:
        pool, started = pools[w], set(i for i in assigns[w] if i is not None)
        for i, r in pool.iterrows():
            pid = r.player_id if isinstance(r.player_id, str) else f"unmatched:{r['name']}"
            row = players.setdefault(pid, {"player_id": pid, "name": r["name"], "position": r.position,
                                           "team": r.team if isinstance(r.team, str) else None, "slot": r.slot,
                                           "weeks": {}, "total": 0.0, "starts": 0})
            bye = not isinstance(r.opp, str) or r.injury == "BYE"
            proj = float(r.value)
            row["weeks"][str(w)] = {"proj": proj, "opp": None if bye else r.opp, "bye": bye,
                                    "injury": r.injury or "", "start": i in started,
                                    "lined": isinstance(r.team, str) and r.team in lined.get(w, set()),
                                    "tier": 5 if bye else tier(proj, levels[w].get(r.position, 0.0))}
            row["total"] += proj
            row["starts"] += int(i in started)
    grid = sorted(players.values(), key=lambda p: (-p["starts"], -p["total"]))

    # Problem spots: a core starter (starts in at least half the playoff weeks) who sits a playoff week out.
    problems = []
    core = [p for p in grid if p["starts"] * 2 >= len(weeks)]
    for p in core:
        usual = Counter()
        for w in weeks:
            for k, i in enumerate(assigns[w]):
                if i is not None and pools[w].player_id[i] == p["player_id"]:
                    usual[k] += 1
        for w in weeks:
            cell = p["weeks"][str(w)]
            if cell["start"] or not usual:
                continue
            why = "has a bye" if cell["bye"] else f"is projected out ({cell['injury']})" if cell["injury"] else \
                "projects too low to start"
            k = usual.most_common(1)[0][0]
            fill = assigns[w][k]
            fill_txt = "" if fill is None else (f" Your best fill-in that week is {pools[w].name[fill]} "
                                                f"({pools[w].value[fill]:.1f}).")
            problems.append({"week": w, "round": names[w], "player_id": p["player_id"], "name": p["name"],
                             "text": f"{p['name']} {why} in week {w}, your {names[w].lower()}.{fill_txt}"})

    # Targets: players elsewhere who add the most to your playoff-week lineups.
    mine = {s.player_id for s in team.roster if s.player_id}
    owner = {s.player_id: (t.team_id, t.name, s.platform_id) for t in league.teams.values() for s in t.roster
             if s.player_id}
    raw = pd.concat([projs[w][["player_id", "proj"]] for w in weeks]).groupby("player_id").proj.sum()
    raw = raw[~raw.index.isin(mine) & (raw > 0)].sort_values(ascending=False).head(CANDIDATES)
    targets = []
    for pid, total in raw.items():
        gain, by_week = 0.0, {}
        for w in weeks:
            extra = projs[w][projs[w].player_id == pid].drop_duplicates("player_id")
            if extra.empty:
                continue
            _, tot = _best(_plus(pools[w], extra), slots)
            by_week[str(w)] = round(tot - bases[w], 2)
            gain += tot - bases[w]
        if gain < MIN_GAIN:
            continue
        p = projs[weeks[0]][projs[weeks[0]].player_id == pid]
        p = p.iloc[0] if len(p) else projs[weeks[-1]][projs[weeks[-1]].player_id == pid].iloc[0]
        o = owner.get(pid)
        v = None if values is None else values[values.player_id == pid]
        targets.append({"player_id": pid, "name": p["name"], "position": p.position, "team": p.team,
                        "playoff_pts": float(total), "gain": gain, "gain_by_week": by_week,
                        "owner_id": o[0] if o else None, "owner": o[1] if o else None,
                        "platform_id": o[2] if o else None,
                        "market": None if v is None or v.empty else v.market.iloc[0],
                        "value": None if v is None or v.empty else v.value.iloc[0]})
    for t in targets:  # playoff points added per 1,000 of trade-market value (None: free agent / no market)
        t["per_1k"] = t["gain"] / (t["market"] / 1000) if t["market"] and t["market"] > 0 else None
    targets.sort(key=lambda t: -t["gain"])

    lineups = [{"week": w, "round": names[w], "total": bases[w], "lined": bool(lined.get(w)),
                "slots": [{"slot": s, "player_id": None if i is None else pools[w].player_id[i],
                           "name": None if i is None else pools[w].name[i],
                           "proj": None if i is None else float(pools[w].value[i])}
                          for s, i in zip(slots, assigns[w])]} for w in weeks]
    weakest = _weakest(lineups, levels, weeks)
    return {"weeks": [{"week": w, "round": names[w], "lined": bool(lined.get(w))} for w in weeks],
            "players": grid, "lineups": lineups, "problems": problems, "weakest": weakest,
            "targets": targets[:15], "slots": slots}


def _weakest(lineups, levels, weeks) -> dict | None:
    """The starting spot furthest below the league's starter level, on average over the playoff weeks."""
    gaps = {}
    for lu in lineups:
        for k, s in enumerate(lu["slots"]):
            lvl = levels[lu["week"]].get(s["slot"])
            if lvl is None or s["proj"] is None:
                continue
            gaps.setdefault((k, s["slot"]), []).append((s["proj"], lvl))
    if not gaps:
        return None
    (k, slot), xs = min(gaps.items(), key=lambda kv: np.mean([p - lv for p, lv in kv[1]]))
    avg, lvl = float(np.mean([p for p, _ in xs])), float(np.mean([lv for _, lv in xs]))
    return {"slot": slot, "avg": avg, "level": lvl} if avg < lvl else None
