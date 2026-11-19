"""Waiver wire for a lock-in league: free agents ranked for MY team, each with the drop that costs least.

Two horizons, kept apart on purpose:

  this week   change in P(win) and in expected week points from adding the candidate and dropping X, simulated
              with the lock-in engine on the SAME random numbers as the advisor (the candidate's games are the
              model's samples for the games he can still play; the dropped player leaves the week state; the pending
              lock decisions stay at the advisor's recommendation). Only games that tip off AFTER he can be
              activated count (`activation`).
  next weeks  each of the next ROS_WEEKS weeks a player is worth `ev_lock` = what a starting slot gets from him under
              optimal locking (backward induction over his games that week; a slot scores ONE game, so this is not
              mean x games). The roster's weekly value is the best lineup (max-weight slot assignment) of those
              values; the swap's value is the change in that lineup value. Labeled "points": there is NO price here
              (FAAB bids are an outcome claim that needs research/ validation first, see docs/DECISIONS.md).

Who can be dropped (`droppable`): not IR; no slot whose score would be lost: nobody who started a game this week
(his banked / lockable score would be forfeited, rule 6), nobody in a game that is on now (Sleeper locks him) and
nobody whose lock is unsettled. Players on the bench who have only played from the bench are free to go.

Timing rule (`activation`, derived from this league's 24 transactions, docs/METHODOLOGY.md 14.4): a free agent whose
team has not tipped off today is added instantly and counts for every game that tips off after the add. Once his
team's game has started (league setting waiver_after_game_start) he is on waivers until the next nightly run at
3:09 am ET, and a claim made now activates then, so only later games count. A player a team dropped in the last
waiver_clear_days days is on waivers the same way (inferred, not observed in this league's history).
"""
from __future__ import annotations

import datetime as dt

import numpy as np
from scipy.optimize import linear_sum_assignment

from . import lockin
from .calendar import to_eastern
from .lockin import DEFAULT_SLOTS, SLOT_ELIG, Game, Player, WeekState, backward_induction, win_prob

WAIVER_RUN = (3, 9)           # nightly waiver run, US Eastern (every processed claim in the league's history)
ROS_WEEKS = 4
MAX_CANDIDATES = 25           # simulated candidates (cheap pre-score picks them)
PRE_POOL = 80                 # candidates the cheap lineup pre-score looks at
N_DROPS = 3
PROTECT_TOL = 0.95          # ... within 5 percent of the value of the roster's 30th-percentile player counts as top
PROTECT_SHARE = 0.30        # keeper league: top share of my roster (by value once healthy) is never offered as a drop
POSITIONS = ("PG", "SG", "SF", "PF", "C")
EXPAND = {"G": ("PG", "SG"), "F": ("SF", "PF")}
BIG_NEG = -1e6


# ---------------------------------------------------------------------------------------------- timing

def next_run(t: dt.datetime) -> dt.datetime:
    """First nightly waiver run strictly after `t` (naive ET)."""
    c = t.replace(hour=WAIVER_RUN[0], minute=WAIVER_RUN[1], second=0, microsecond=0)
    return c if c > t else c + dt.timedelta(days=1)


def activation(team: str | None, now: dt.datetime, tips: list, dropped_at: dt.datetime | None = None,
               clear_days: int = 2) -> tuple[dt.datetime, str | None]:
    """(first moment games count for me, reason he is on waivers or None). All naive US Eastern. `tips`: his
    team's tipoffs (naive ET). A claim on a waiver player is processed at the nightly run, so he can be used
    from then on."""
    act, why = now, None
    started = [t for t in tips if t <= now]
    if started:
        r = next_run(started[-1])
        if r > now:
            act, why = r, (f"his team's game tipped off {lockin._when(started[-1])}: on waivers until the "
                           f"{WAIVER_RUN[0]}:{WAIVER_RUN[1]:02d} am run")
    if dropped_at is not None:
        r = next_run(dropped_at + dt.timedelta(days=clear_days))
        if r > now and r > act:
            act, why = r, f"dropped {lockin._when(dropped_at)}: on waivers for {clear_days} days"
    return act, why


# ---------------------------------------------------------------------------------------- lineup values

def elig_row(positions, slots) -> np.ndarray:
    pos = set(positions or POSITIONS)
    return np.array([name == "UTIL" or bool(pos & set(SLOT_ELIG.get(name, ()))) for name in slots])


def lineup_value(weights, elig: list, slots) -> float:
    """Max-weight assignment of players (weights, eligibility rows) to the starting slots; a slot may stay empty
    (zero) and negative weights are never used."""
    m = len(slots)
    if not len(weights):
        return 0.0
    w = np.maximum(np.asarray(weights, float), 0.0)
    E = np.array(elig).T                                        # [slots, players]
    W = np.concatenate([np.where(E, w[None, :], BIG_NEG), np.zeros((m, m))], axis=1)
    r, c = linear_sum_assignment(-W)
    return float(W[r, c].sum())


def weekly_ev(proj, scoring, week_of) -> dict:
    """{athlete_id: {week: (games, ev_lock, mean per game, ev_lock if healthy)}} from a model.Projection: ev_lock =
    value of one starting slot over that week's games (optimal locking); the last field uses only the sims in which
    he plays (P(play) = 1), i.e. what he is worth once he is back (keeper value of an injured player)."""
    from .model import S_IDX
    fp = proj.fantasy(scoring)
    played = proj.samples[..., S_IDX["min"]] > 0
    rows = proj.rows
    out = {}
    for aid, idx in rows.groupby("athlete_id").indices.items():
        by_week = {}
        for i in sorted(idx, key=lambda i: rows["tipoff"].iloc[i]):
            h = fp[i][played[i]] if played[i].sum() >= 5 else fp[i]
            by_week.setdefault(week_of(rows["tipoff"].iloc[i]), []).append((fp[i], h))
        out[aid] = {w: (len(x), float(backward_induction([a for a, _ in x])[0]),
                        float(np.mean([a.mean() for a, _ in x])), _healthy_ev([h for _, h in x]))
                    for w, x in by_week.items()}
    return out


def _healthy_ev(xs: list) -> float:
    """ev_lock over samples of different lengths (each game's played sims): resample to a common length."""
    m = min(len(x) for x in xs)
    return float(backward_induction([np.asarray(x)[:m] for x in xs])[0])


# ------------------------------------------------------------------------------------------- the report

def _band(x: np.ndarray) -> dict:
    return {"mean": round(float(x.mean()), 1), "p10": round(float(np.quantile(x, 0.1)), 1),
            "p90": round(float(np.quantile(x, 0.9)), 1)}


def _positions(raw) -> tuple:
    out = []
    for p in raw or []:
        out += list(EXPAND.get(p, (p,)))
    return tuple(dict.fromkeys(p for p in out if p in POSITIONS))


def droppable(me) -> tuple[list, list]:
    """(players I may drop, [{player, reason}] for the ones I may not) among my non-IR roster."""
    ok, no = [], []
    for pw in me.players.values():
        why = None
        if pw.lock:
            why = "locked: his banked game is this slot's score this week"
        elif pw.question:
            why = "his lock is unsettled (you may have locked him), so dropping could forfeit a banked game"
        elif any(r.status in ("live", "no_box") for r in pw.games) and pw.slot_idx is not None:
            why = "his game is in progress: Sleeper locks him until it ends"
        elif any(r.started for r in pw.games):
            why = ("he already played a game this week from a starting slot: dropping him would forfeit his "
                   "banked / lockable score (rule 6)")
        (no if why else ok).append(pw if not why else {"player_id": pw.pid, "name": pw.name, "reason": why})
    return ok, no


def evaluate(b, meta: dict, aid_of: dict, schedule, rostered: set, week_of, ros: dict, tx_drops: dict,
             trending: dict, clear_days: int = 2, max_candidates: int = MAX_CANDIDATES,
             n_drops: int = N_DROPS) -> dict:
    """Rank the free agents for `b.me` (a service.WeekBundle). `ros` = weekly_ev of the next weeks' projection (for
    my players and the candidates), `tx_drops` = {sleeper id: naive-ET datetime of the latest drop in the league}."""
    me, adv, week = b.me, b.adv, b.week
    slots = tuple(b.league.slots)
    now = me.state.now
    n = len(adv.plan)
    scoring = b.league.scoring
    fp = b.samples.fp
    rows = b.proj.rows
    by_aid = {}
    for i, (a, t) in enumerate(zip(rows["athlete_id"], rows["tipoff"])):
        by_aid.setdefault(a, []).append((t.to_pydatetime() if hasattr(t, "to_pydatetime") else t, i))
    for v in by_aid.values():
        v.sort()
    weeks = list(range(week + 1, week + 1 + ROS_WEEKS))

    # ---- my roster, per horizon
    mine = list(me.players.values())
    ok_drop, no_drop = droppable(me)
    # keeper league: never auto-suggest cutting someone whose rest-of-season value once healthy is in the top
    # PROTECT_SHARE of my roster (a long-term-injured star)
    healthy = {pw.pid: sum((ros.get(pw.aid) or {}).get(w, (0, 0.0, 0.0, 0.0))[3] for w in weeks) for pw in mine}
    ranked = sorted(healthy.values(), reverse=True)
    cut = ranked[max(0, int(np.ceil(PROTECT_SHARE * len(mine))) - 1)] if ranked else 0.0
    keep_pids = {pw.pid for pw in ok_drop if healthy[pw.pid] > 0 and healthy[pw.pid] >= PROTECT_TOL * cut}
    for pw in [p for p in ok_drop if p.pid in keep_pids]:
        sick = pw.injury in ("Out", "IR", "Sus", "PUP", "DNR", "NA")
        no_drop.append({"player_id": pw.pid, "name": pw.name, "protected": True,
                        "reason": ("protected (long-term injury, keeper value): " if sick else "protected (keeper "
                                   "value): ") + f"worth {healthy[pw.pid]:.0f} points over the next {ROS_WEEKS} weeks "
                                   f"once healthy, top {PROTECT_SHARE:.0%} of your roster"})
    ok_drop = [p for p in ok_drop if p.pid not in keep_pids]
    elig = {pw.pid: elig_row(pw.positions, slots) for pw in mine}

    def banked_or_ev(pw):
        fut = [r for r in pw.games if r.status == "future" and r.samples is not None]
        v = float(backward_induction([r.samples for r in fut])[0]) if fut else 0.0
        if pw.lock:
            return float(pw.lock["game"].points)
        st = [r for r in pw.games if r.started and r.status == "final"]
        return max(v, float(st[-1].points)) if st else v

    w_now = {pw.pid: banked_or_ev(pw) for pw in mine}
    w_ros = {pw.pid: [(ros.get(pw.aid) or {}).get(w, (0, 0.0, 0.0, 0.0))[1] for w in weeks] for pw in mine}

    def roster_value(horizon, add=None, drop=None):
        """Lineup value of the roster in horizon 0 (this week) or 1..ROS_WEEKS, with `add` = (weight vector
        [0..ROS_WEEKS], elig row) added and `drop` = pid removed."""
        w, e = [], []
        for pw in mine:
            if pw.pid == drop:
                continue
            w.append(w_now[pw.pid] if horizon == 0 else w_ros[pw.pid][horizon - 1])
            e.append(elig[pw.pid])
        if add is not None:
            w.append(add[0][horizon])
            e.append(add[1])
        return lineup_value(w, e, slots)

    base = [roster_value(h) for h in range(ROS_WEEKS + 1)]

    # ---- candidates
    cands, tips_cache = [], {}
    for pid, info in meta.items():
        if pid in rostered or not info.get("active") or not info.get("team"):
            continue
        aid = aid_of.get(pid)
        if aid is None:
            continue
        team = lockin_team(info.get("team"))
        if team not in tips_cache:
            tips_cache[team] = schedule_tips(schedule, team)
        act, why = activation(team, now, tips_cache[team], tx_drops.get(pid), clear_days)
        games = [(t, i) for t, i in by_aid.get(aid, []) if t > act]
        ev_now = float(backward_induction([fp[i] for _, i in games])[0]) if games else 0.0
        wk = [(ros.get(aid) or {}).get(w, (0, 0.0, 0.0, 0.0)) for w in weeks]
        wvec = [ev_now] + [x[1] for x in wk]
        if sum(wvec) <= 0:
            continue
        cands.append({"pid": pid, "aid": aid, "info": info, "act": act, "why": why, "games": games, "wk": wk,
                      "w": wvec, "elig": elig_row(_positions(info.get("fantasy_positions") or [info.get("position")]),
                                                  slots)})
    cands.sort(key=lambda c: -sum(c["w"]))
    pool = cands[:PRE_POOL]
    drop_ids = [pw.pid for pw in ok_drop]
    open_spot = len(mine) < len(slots) + max(b.league.bench_size, 0)
    base_drop = {d: [roster_value(h, drop=d) for h in range(ROS_WEEKS + 1)] for d in drop_ids}
    base_drop[None] = base

    def swap_value(c, d):
        add = (c["w"], c["elig"])
        v = [roster_value(h, add, d) - base[h] for h in range(ROS_WEEKS + 1)]
        return v[0], sum(v[1:])

    for c in pool:
        opts = [(d, *swap_value(c, d)) for d in drop_ids + ([None] if open_spot else [])]
        c["cheap"] = sorted(opts, key=lambda o: -(o[1] + o[2]))
        c["pre"] = c["cheap"][0][1] + c["cheap"][0][2] if opts else -1e9
    pool.sort(key=lambda c: -c["pre"])
    pool = [c for c in pool if c["games"] or c["pre"] > 0][:max_candidates]

    # ---- exact this-week simulation for the shortlist
    state = me.state
    dec = dict(adv.decisions)
    p0, m0 = win_prob(adv.plan, adv.opp_sims), float(adv.plan.mean())
    name_of = {pw.pid: pw for pw in mine}
    cache = {}

    # what each cut costs on its own (exact, this week), so a bench player who is the only cover for a slot is not
    # mistaken for a free drop by the cheap lineup score; also the value of adding someone and leaving him on the bench
    alone = {None: (0.0, 0.0)}
    for d in drop_ids:
        tot = lockin.simulate(WeekState([p for p in state.players if p.pid != d], state.now, state.locks, state.slots),
                              n, {k: v for k, v in dec.items() if k != d})
        alone[d] = (win_prob(tot, adv.opp_sims) - p0, float(tot.mean()) - m0)
    cost = {d: -alone[d][1] + sum(base[h] - base_drop[d][h] for h in range(1, ROS_WEEKS + 1)) for d in drop_ids}
    cheapest = sorted(drop_ids, key=lambda d: cost[d])[:2]

    def sim(c, d):
        key = (c["pid"], d)
        if key in cache:
            return cache[key]
        players = [p for p in state.players if p.pid != d]
        if c["games"]:
            players.append(Player(c["pid"], _positions(c["info"].get("fantasy_positions") or [c["info"].get("position")])
                                  or POSITIONS, [Game(t, "future", samples=np.asarray(fp[i], float)[:n])
                                                 for t, i in c["games"]]))
        tot = lockin.simulate(WeekState(players, state.now, state.locks, state.slots), n,
                              {k: v for k, v in dec.items() if k != d})
        res = (win_prob(tot, adv.opp_sims) - p0, float(tot.mean()) - m0)
        # the engine starts him by its greedy marginal-value rule, which can lose to simply leaving him on the
        # bench; a manager can do that, so the value of the add is never below "add him and bench him"
        cache[key] = (res + ("starts",)) if res[1] >= alone[d][1] else (*alone[d], "bench")
        return cache[key]

    out = []
    for c in pool:
        top = c["cheap"][:n_drops + 1]
        top += [o for o in c["cheap"] if o[0] in cheapest and o not in top]
        if not top:
            continue
        drops = []
        for d, _, _ in top:
            dp, dm, use = sim(c, d)
            ros_d = swap_value(c, d)[1]
            keep = base[0] - base_drop[d][0] if d else 0.0
            keep_ros = sum(base[h] - base_drop[d][h] for h in range(1, ROS_WEEKS + 1)) if d else 0.0
            pw = name_of.get(d)
            drops.append({"player": None if d is None else {"id": d, "name": pw.name, "team": pw.team,
                                                            "positions": list(pw.positions), "injury": pw.injury},
                          "this_week": {"d_p_win": round(dp, 4), "d_exp_points": round(dm, 1), "use": use},
                          "ros_points": round(ros_d, 1), "combined_points": round(dm + ros_d, 1),
                          "keep_value": {"this_week_lineup": round(keep, 1), "ros_lineup": round(keep_ros, 1)},
                          "reason": _drop_reason(pw, dm, ros_d, keep, keep_ros)})
        drops.sort(key=lambda x: (-x["combined_points"], x["keep_value"]["this_week_lineup"] + x["keep_value"]["ros_lineup"]))
        drops = drops[:n_drops]
        best = drops[0]
        info = c["info"]
        out.append({
            "player": {"id": c["pid"], "name": info.get("full_name"), "team": lockin_team(info.get("team")),
                       "positions": list(info.get("fantasy_positions") or []), "injury": info.get("injury_status"),
                       "injury_note": info.get("injury_body_part")},
            "availability": {"state": "waivers" if c["why"] else "free_agent",
                             "active_from": c["act"].isoformat(timespec="minutes"), "reason": c["why"]},
            "trending_adds": trending.get(c["pid"]),
            "games_left": len(c["games"]),
            "games": [{"date": t.date().isoformat(), "tip": t.isoformat(timespec="minutes"),
                       "opp": rows["opp"].iloc[i], "p_play": round(float(rows["p_play"].iloc[i]), 3),
                       "proj": _band(fp[i])} for t, i in c["games"]],
            "proj_per_game": round(float(np.mean([fp[i].mean() for _, i in c["games"]])), 1) if c["games"] else None,
            "ev_this_week": round(c["w"][0], 1),
            "this_week": {"drop": best["player"] and best["player"]["id"], **best["this_week"]},
            "ros": {"weeks": [{"week": w, "games": x[0], "ev_slot": round(x[1], 1), "per_game": round(x[2], 1)}
                              for w, x in zip(weeks, c["wk"])],
                    "points": round(sum(x[1] for x in c["wk"]), 1), "delta_vs_best_drop": best["ros_points"]},
            "value_points": best["combined_points"],
            "drops": drops})
    out.sort(key=lambda x: (-x["value_points"], -x["ros"]["points"]))
    for i, x in enumerate(out):
        x["rank"] = i + 1
    return {"baseline": {"p_win": round(p0, 4), "exp_points": round(m0, 1)}, "candidates": out,
            "not_droppable": no_drop, "open_roster_spot": open_spot,
            "considered": len(cands), "simulated": len(pool)}


def _drop_reason(pw, dm, ros, keep, keep_ros) -> str:
    if pw is None:
        return "open roster spot: nobody has to go"
    inj = (f" Note: he is listed {pw.injury}; his value counts only the games the model expects him to play, and a "
           "cut throws away whatever he would fetch in a trade (not priced)." if pw.injury and pw.injury not in (
               "Questionable", "Probable") else "")
    def cost(x: float) -> str:        # "loses about 0.0" reads like a computation error: say it plainly
        return "nothing" if x < 0.05 else f"about {x:.1f} points"
    if keep < 0.05 and keep_ros < 0.05:
        loses = "cutting him costs you nothing, this week or later"
    else:
        loses = f"cutting him costs you {cost(keep)} this week and {cost(keep_ros)} over {ROS_WEEKS} weeks"
    return (f"{pw.name} is the cheapest cut for this add: the swap is {dm:+.1f} expected points this week and "
            f"{ros:+.1f} over the next {ROS_WEEKS} weeks; {loses}." + inj)


def lockin_team(code):
    from .calendar import nba_team
    return nba_team(code)


def schedule_tips(schedule, team) -> list:
    """The team's tipoffs as naive US Eastern."""
    return [to_eastern(g.tipoff).replace(tzinfo=None) for g in schedule.by_team.get(team, [])]
