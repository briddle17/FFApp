"""Receipts: your decisions graded on what was known at kickoff, not on how the games went.

Each finished week, the lineup you started is compared with the model's best projected lineup from that
week's kickoff view (ffproj.history.kickoff_view: pre-game projections, known outs at 0, surprise scratches
kept at last week's projection), in three currencies:

* projected points left at kickoff (the process: what was knowable),
* win chance at kickoff against the opponent's actual starters, against the win-maximizing lineup the
  Optimizer would have given you (variance model, common random numbers),
* real points (what happened), kept apart from the grade.

Validated on 616 past team-weeks in 5 league-seasons (docs/DECISIONS.md, 2026-11-03): the model's lineup beat
what managers started by +1.25 real points a week (90% CI +0.49 to +2.06); the projected gap turns into a
real gap almost one for one (slope 0.95); the win chance at kickoff is calibrated (Brier 0.225 vs 0.250); and
the process gap is a stable trait of a manager (odd vs even weeks +0.73), unlike hindsight bench points.

Grades come from the win chance given up, with cut-offs at the research distribution: the median week gives up
1.7%, the worst tenth over 10%; over a season the median manager gives up 2.7% a week.

Pickups: the projected edge of the added player over the dropped one at his first playable week, against what
both scored over the next HORIZON weeks (validated: corr +0.59; the model picks the better player 75%).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .history import TeamWeek
from .optimizer import Lineup, _local_search, eligible, max_points

N_SIMS = 20000
HORIZON = 4               # weeks a pickup is judged over
BASELINE_SEASONS = 3      # earlier seasons of a league read for your baseline
GOOD_PROCESS = 0.02       # win chance given up at or under this is a good week (the research median is 1.7%)
WEEK_GRADES = ((0.005, "A"), (0.02, "B"), (0.05, "C"), (0.10, "D"))      # else "F"
SEASON_GRADES = ((0.015, "A"), (0.025, "B"), (0.04, "C"), (0.07, "D"))
VERDICTS = {
    "same": "You started the model's lineup",
    "good_win": "Right calls, paid off",
    "good_loss": "Right calls, bad luck",
    "poor_win": "Won despite the lineup",
    "poor_loss_cost": "The lineup cost you this one",
    "poor_loss": "Lost, and the lineup wasn't why",
}


def grade(given_up: float, cuts=WEEK_GRADES) -> str:
    for cut, g in cuts:
        if given_up <= cut:
            return g
    return "F"


def lineup_pool(pids: list[str], kv: pd.DataFrame, points: dict[str, float], meta: dict[str, dict]) -> pd.DataFrame:
    """Players as the model saw them at kickoff. `kv`: history.kickoff_view (gsis-indexed); `points`: platform
    id -> real points; `meta`: platform id -> {gsis, name, position}. A player with no row was known out."""
    rows = []
    for pid in pids:
        m = meta.get(pid) or {}
        g = m.get("gsis")
        r = kv.loc[g] if g is not None and g in kv.index else None
        team = None if r is None else r.team
        rows.append({"pid": pid, "player_id": g or f"unknown_{pid}", "name": m.get("name") or pid,
                     "position": m.get("position") or "?", "proj": 0.0 if r is None else float(r.proj),
                     "actual": float(points.get(pid, 0.0)), "team": team,
                     "game_id": None if r is None else (r.game_id or f"scratch_{team}"),
                     "late_scratch": False if r is None else bool(r.late_scratch), "immovable": False})
    df = pd.DataFrame(rows, columns=["pid", "player_id", "name", "position", "proj", "actual", "team", "game_id",
                                     "late_scratch", "immovable"])
    return df.assign(value=df.proj)


def _started(pool: pd.DataFrame, starters: list[str]) -> list[int]:
    row = {p: i for i, p in zip(pool.index, pool.pid)}
    return [row[s] for s in starters if s != "0" and s in row]


def _player(pool: pd.DataFrame, i: int) -> dict:
    r = pool.loc[i]
    return {"player_id": r.player_id, "platform_id": r.pid, "name": r["name"], "position": r.position,
            "proj": float(r.proj), "actual": float(r.actual), "late_scratch": bool(r.late_scratch)}


def calls(pool: pd.DataFrame, started: list[int], model: list[int], slots: list[str]) -> list[dict]:
    """Where your lineup and the model's differ, as "started A over B" pairs, biggest projected gap first.
    Same position pairs first; then any slot B could have filled (flex moves); an empty slot is a call too."""
    yours = [i for i in started if i not in model]
    theirs = [i for i in model if i not in started]
    pairs = []
    for same in (True, False):
        for a in list(yours):
            pos = pool.position[a]
            fit = [b for b in theirs if pool.position[b] == pos or (not same and any(
                eligible(s, pool.position[b]) and eligible(s, pos) for s in slots))]
            if fit:
                b = max(fit, key=lambda b: pool.proj[b])
                pairs.append((a, b))
                yours.remove(a)
                theirs.remove(b)
    pairs += [(a, None) for a in yours] + [(None, b) for b in theirs]
    out = []
    for a, b in pairs:
        sa = _player(pool, a) if a is not None else None
        sb = _player(pool, b) if b is not None else None
        proj_gap = (sb["proj"] if sb else 0.0) - (sa["proj"] if sa else 0.0)
        real_gap = (sb["actual"] if sb else 0.0) - (sa["actual"] if sa else 0.0)
        out.append({"started": sa, "over": sb, "proj_gap": proj_gap, "real_gap": real_gap,
                    "result": "paid_off" if real_gap < 0 else "cost" if real_gap > 0 else "even"})
    return sorted(out, key=lambda c: -c["proj_gap"])


def win_max(pool: pd.DataFrame, slots: list[str], start: list[int], mine: np.ndarray,
            theirs: np.ndarray) -> Lineup:
    """The win-maximizing lineup, the same search Today and the Optimizer run: start from the max-points
    lineup and take swaps that gain win probability on these simulations (common random numbers)."""
    def score(assign) -> Lineup:
        idx = [i for i in assign if i is not None]
        s = mine[:, idx].sum(axis=1)
        return Lineup(list(assign), float(pool.value[idx].sum()),
                      float((s > theirs).mean() + 0.5 * (s == theirs).mean()))
    return _local_search(pool, slots, score(start), score)


def grade_week(t: TeamWeek, opp: TeamWeek | None, slots: list[str], kv: pd.DataFrame, meta: dict[str, dict],
               vm, n_sims: int = N_SIMS, seed: int = 0, exclude: set[str] = frozenset()) -> dict:
    """One team-week. `exclude`: platform ids that could not be started (taxi squad)."""
    pool = lineup_pool([p for p in t.players if p not in exclude or p in t.starters], kv, t.points, meta)
    started = _started(pool, t.starters)
    assign = max_points(pool, slots)
    model = [i for i in assign if i is not None]
    best = [i for i in max_points(pool.assign(value=pool.actual), slots) if i is not None]
    # The platform's total can differ from the sum of player points (adjustments): carry the difference into
    # the model's and the hindsight totals so all three lineups are compared on the same footing.
    adj = t.total - float(pool.actual[started].sum())
    out = {"team_id": t.roster_id, "opponent": t.opponent,
           "proj_started": float(pool.proj[started].sum()), "proj_model": float(pool.proj[model].sum()),
           "act_started": t.total, "act_model": float(pool.actual[model].sum()) + adj,
           "act_best": float(pool.actual[best].sum()) + adj, "same_lineup": set(started) == set(model),
           "win_started": None, "win_model": None, "won": None, "opp_total": None,
           "calls": calls(pool, started, model, slots)}
    if opp is not None:
        opool = lineup_pool([s for s in opp.starters if s != "0"], kv, opp.points, meta)
        sims = vm.simulate(pd.concat([pool, opool], ignore_index=True), n_sims=n_sims, seed=seed)
        mine, theirs = sims[:, :len(pool)], sims[:, len(pool):].sum(axis=1)

        def win(idx):
            s = mine[:, idx].sum(axis=1)
            return float((s > theirs).mean() + 0.5 * (s == theirs).mean())
        # Graded against the win-maximizing lineup (what Today would have told you to start), not the
        # max-points one; with no opponent starters to beat the search has nothing to chase and the two agree.
        best_win = win_max(pool, slots, assign, mine, theirs).win if len(opool) else win(model)
        out.update(win_started=win(started), win_model=max(best_win, win(model)), opp_total=opp.total,
                   won=1.0 if t.total > opp.total else 0.5 if t.total == opp.total else 0.0)
    return out


def verdict(w: dict) -> dict:
    """The week in words, plus its grade. The grade only uses what was known at kickoff."""
    given = 0.0 if w["win_model"] is None else max(w["win_model"] - w["win_started"], 0.0)
    w = w | {"given_up": given, "grade": grade(given), "proj_gap": w["proj_model"] - w["proj_started"],
             "real_gap": w["act_model"] - w["act_started"], "bench": w["act_best"] - w["act_started"]}
    if w["same_lineup"]:
        key = "same"
    elif w["won"] is None:
        key = "good_win" if given <= GOOD_PROCESS else "poor_loss"
    elif given <= GOOD_PROCESS:
        key = "good_win" if w["won"] >= 0.5 else "good_loss"
    elif w["won"] >= 0.5:
        key = "poor_win"
    else:
        key = "poor_loss_cost" if w["opp_total"] is not None and w["act_model"] > w["opp_total"] else "poor_loss"
    return w | {"verdict": key, "verdict_text": VERDICTS[key]}


def season(weeks: list[dict]) -> dict:
    """A manager's season so far from verdict()-ed weeks."""
    if not weeks:
        return {"weeks": 0}
    g = np.array([w["given_up"] for w in weeks])
    won = [w["won"] for w in weeks if w["won"] is not None]
    beat = sum(1 for w in weeks if w["act_started"] > w["act_model"] + 1e-9)
    lost = sum(1 for w in weeks if w["act_started"] < w["act_model"] - 1e-9)
    flipped = sum(1 for w in weeks if w["verdict"] == "poor_loss_cost")
    return {"weeks": len(weeks), "given_up": float(g.mean()), "grade": grade(float(g.mean()), SEASON_GRADES),
            "proj_gap": float(np.mean([w["proj_gap"] for w in weeks])),
            "real_gap": float(np.mean([w["real_gap"] for w in weeks])),
            "bench": float(np.mean([w["bench"] for w in weeks])),
            "wins": sum(1 for x in won if x == 1.0), "losses": sum(1 for x in won if x == 0.0),
            "ties": sum(1 for x in won if x == 0.5),
            "vs_model": {"you": beat, "model": lost, "same": len(weeks) - beat - lost},
            "same_lineup": sum(1 for w in weeks if w["same_lineup"]), "losses_cost": flipped}


def league_table(by_team: dict[str, list[dict]], names: dict[str, str]) -> list[dict]:
    """Every manager's season, best process first (least win chance given up)."""
    rows = [season(ws) | {"team_id": t, "name": names.get(t, t)} for t, ws in by_team.items() if ws]
    rows.sort(key=lambda r: r["given_up"])
    for i, r in enumerate(rows, 1):
        r["rank"] = i
    return rows


def median_given_up(table: list[dict]) -> float | None:
    """The league's typical manager: median win chance given up a week."""
    return float(np.median([r["given_up"] for r in table])) if table else None


def baseline(seasons: list[dict]) -> dict | None:
    """Your earlier seasons (season() rows) pooled into one baseline, weighted by weeks played."""
    n = sum(s["weeks"] for s in seasons)
    if not n:
        return None
    avg = lambda k: float(sum(s[k] * s["weeks"] for s in seasons) / n)
    given = avg("given_up")
    return {"seasons": len(seasons), "weeks": n, "given_up": given, "grade": grade(given, SEASON_GRADES),
            "proj_gap": avg("proj_gap"), "real_gap": avg("real_gap")}


# ---------------------------------------------------------------------------- pickups

def pickups(adds: list[dict], kv_by_week: dict[int, pd.DataFrame], real, starts: dict[int, set[str]],
            last_week: int, meta: dict[str, dict]) -> list[dict]:
    """Your adds, judged. `adds`: {player, drop, week (first playable), bid, type}, platform ids; `real(pid,
    week)` -> real points or None; `starts`: week -> platform ids you started; `last_week`: last finished week."""
    out = []
    for a in adds:
        e = a["week"]
        if e > last_week:
            continue
        span = list(range(e, min(e + HORIZON - 1, last_week) + 1))
        kv = kv_by_week.get(e)

        def proj(pid):
            g = (meta.get(pid) or {}).get("gsis")
            return None if kv is None else float(kv.proj.get(g, 0.0)) if g else 0.0

        def total(pid):
            return float(sum(real(pid, w) or 0.0 for w in span)) if pid else 0.0
        def info(pid):
            m = meta.get(pid) or {}
            return None if not pid else {"platform_id": pid, "player_id": m.get("gsis"), "name": m.get("name") or pid,
                                         "position": m.get("position") or "?"}
        add_pts, drop_pts = total(a["player"]), total(a.get("drop"))
        started_pts = float(sum(real(a["player"], w) or 0.0 for w in span if a["player"] in starts.get(w, ())))
        pa, pd_ = proj(a["player"]), proj(a["drop"]) if a.get("drop") else 0.0
        edge_real = add_pts - drop_pts
        out.append({"player": info(a["player"]), "drop": info(a.get("drop")), "week": e, "type": a["type"],
                    "bid": a.get("bid"), "weeks": len(span), "complete": len(span) == HORIZON,
                    "proj_add": pa, "proj_drop": pd_, "edge_proj": None if pa is None else pa - (pd_ or 0.0),
                    "add_pts": add_pts, "drop_pts": drop_pts, "edge_real": edge_real, "started_pts": started_pts,
                    "starts": sum(1 for w in span if a["player"] in starts.get(w, ())),
                    "result": "paid_off" if edge_real > 0 else "cost" if edge_real < 0 else "even"})
    return sorted(out, key=lambda p: (-p["week"], -p["add_pts"]))
