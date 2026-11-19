"""Both teams of a lock-in matchup side by side: slot states, banked points, the games each slot still has, the
week-total distributions and a day-by-day timeline of the race. Pure: it only re-reads a service.WeekBundle.

Everything here comes from the SAME simulation as /lockin's headline (lockin.advise): `adv.plan` is my week total
under the recommended plan, `adv.opp_sims` the opponent's under the base policy (lock a banked score iff it is at
least what he is worth if he plays on). The timeline records, inside that one simulation, the score each side
would have if the week ended after each game day (locked + pending scores, plus the last started game of free
players in leftover slots), so the last day equals the week total.

Timeline columns:
  banked_mean       expected score after that day (mean over sims) for each team
  p_ahead           P(my score > the opponent's after that day), ties counting half. This is "who leads", not the
                    win chance: P(win) averaged over every way the early days can go IS the final P(win), so the
                    honest per-day numbers are how often you lead and what leading does to the win chance:
  p_win_if_ahead / p_win_if_behind
                    P(I win the week | I lead / trail after that day), from the same sims.
"""
from __future__ import annotations

import numpy as np

from . import lockin
from .calendar import to_eastern
from .lockin import win_prob
from .week import _slot_rows

START_GAP = 2.0         # points: a smaller now / start gap is Monte Carlo noise and the start row is left out
MIN_COND = 20            # fewer sims than this in a branch: report null instead of noise


def _state(row: dict) -> str:
    """`_slot_rows` state, with "unknown" when the lock question is open (Sleeper's number could be a lock or a
    lag and the snapshot log cannot yet say)."""
    if row["state"] == "pending" and row.get("lock_question_applies"):
        return "unknown"
    return row["state"]


def _slot(row: dict, base_call: dict | None) -> dict:
    lg = row["locked_game"]
    games = [g for g in row["games"] if g["status"] in ("future", "live", "no_box")]
    banked = lg["points"] if lg else row["credited"]
    return {"index": row["index"], "slot": row["slot"], "player": row["player"], "state": _state(row),
            "banked": None if banked is None else round(float(banked), 1),
            "locked_game": lg, "remaining_games": games, "lock_question": row["lock_question"],
            "lock_question_applies": row["lock_question_applies"], "notes": row["notes"],
            "base_call": base_call}


def _games_by_day(tw: TeamWeek) -> dict:
    """{date: {"starters": n, "bench": n}} for games not yet played."""
    out = {}
    for pw in tw.players.values():
        for r in pw.games:
            if r.status != "future":
                continue
            d = out.setdefault(r.tip.date().isoformat(), {"starters": 0, "bench": 0})
            d["starters" if pw.slot_idx is not None else "bench"] += 1
    return out


def _timeline(b, n: int) -> list[dict]:
    adv = b.adv
    days = sorted(set(adv.banked_me) | set(adv.banked_opp))
    gm, go = _games_by_day(b.me), _games_by_day(b.opp)
    zero = {"starters": 0, "bench": 0}
    mine, theirs = np.full(n, float(b.me.banked)), np.full(n, float(b.opp.banked))
    out = [_row(None, "now", mine, theirs, zero, zero, _left(gm, None), _left(go, None),
                note="Sleeper's points right now")]
    # the model's starting point: games in progress counted at their sampled final score and any unsettled lock
    # treated as unlocked, so it can differ from Sleeper's number
    mine, theirs = adv.start_me, adv.start_opp
    if max(abs(float(mine.mean()) - b.me.banked), abs(float(theirs.mean()) - b.opp.banked)) > START_GAP:
        out.append(_row(None, "start", mine, theirs, zero, zero, _left(gm, None), _left(go, None),
                        note="the model's expectation before the next game day: games in progress played out from "
                             "their running line, unsettled locks treated as unlocked, so it can differ from Sleeper"))
    for d in days:
        mine = adv.banked_me.get(d, mine)           # a side with no game that day keeps its score
        theirs = adv.banked_opp.get(d, theirs)
        iso = d.isoformat()
        win = (adv.plan > adv.opp_sims) + 0.5 * (adv.plan == adv.opp_sims)
        out.append(_row(iso, f"{d:%a %b} {d.day}", mine, theirs, gm.get(iso, zero), go.get(iso, zero),
                        _left(gm, iso), _left(go, iso), win))
    return out


def _row(date, label, mine, theirs, gtm, gto, left_m, left_o, win=None, note=None) -> dict:
    ahead = mine > theirs
    r = {"date": date, "label": label,
         "me": {"banked_mean": round(float(mine.mean()), 1), "games_today": gtm, "games_left": left_m},
         "opp": {"banked_mean": round(float(theirs.mean()), 1), "games_today": gto, "games_left": left_o},
         "p_ahead": round(win_prob(mine, theirs), 4), "p_win_if_ahead": None, "p_win_if_behind": None}
    if win is not None:
        r["p_win_if_ahead"] = round(float(win[ahead].mean()), 4) if ahead.sum() >= MIN_COND else None
        r["p_win_if_behind"] = round(float(win[~ahead].mean()), 4) if (~ahead).sum() >= MIN_COND else None
    if note:
        r["note"] = note
    return r


def _left(by_day: dict, after: str | None) -> dict:
    """Games still to play after the end of day `after` (None = right now)."""
    s = sum(v["starters"] for k, v in by_day.items() if after is None or k > after)
    bn = sum(v["bench"] for k, v in by_day.items() if after is None or k > after)
    return {"starters": s, "bench": bn}


def _opp_pending(b) -> list[dict]:
    """The opponent's lockable players and what the base policy expects them to do."""
    by_pid = {pw.pid: pw for pw in b.opp.players.values()}
    out = []
    for c in lockin.base_calls(b.opp.state, b.samples.n):
        pw = by_pid[c["pid"]]
        dl = c["deadline"]
        if c["action"] == "LOCK":
            why = (f"banks {c['score']:.1f}: it is at least the {c['v_next']:.1f} he is worth if he plays on"
                   if dl else f"banks {c['score']:.1f}: he has no game left")
        else:
            why = f"lets {c['score']:.1f} go: he is worth {c['v_next']:.1f} if he plays on"
        out.append({"player_id": c["pid"], "name": pw.name, "slot": pw.slot, "slot_index": pw.slot_idx,
                    "score": round(c["score"], 1), "v_next": round(c["v_next"], 1), "expected_action": c["action"],
                    "deadline": None if dl is None else dl.isoformat(timespec="minutes"), "reason": why,
                    "lock_question_applies": pw.question is not None})
    return out


def matchup_report(b) -> dict:
    """The /matchup payload for a service.WeekBundle (docs/NBA_API.md)."""
    adv = b.adv
    n = len(adv.plan)
    pending = _opp_pending(b)
    call = {p["slot_index"]: p for p in pending}
    return {
        "league": b.league.name, "season": b.league.season, "week": b.week,
        "now": to_eastern(b.now).replace(tzinfo=None).isoformat(timespec="minutes"),
        "p_win": round(adv.p_win, 4), "policy": b.policy,
        "me": {"roster_id": b.me.team_id, "name": b.me.name, "banked": round(b.me.banked, 1),
               "total": {k: round(v, 1) for k, v in adv.total.items()},
               "slots": [_slot(r, None) for r in _slot_rows(b.me, b.league)],
               "games_left": _left(_games_by_day(b.me), None)},
        "opponent": {"roster_id": b.opp.team_id, "name": b.opp.name, "banked": round(b.opp.banked, 1),
                     "total": {k: round(v, 1) for k, v in adv.opp_total.items()},
                     "slots": [_slot(r, call.get(r["index"])) for r in _slot_rows(b.opp, b.league)],
                     "games_left": _left(_games_by_day(b.opp), None), "pending": pending},
        "timeline": _timeline(b, n),
        "warnings": list(dict.fromkeys(b.results.warnings + b.me.warnings + [f"opponent: {w}" for w in b.opp.warnings])),
        "freshness": {**b.freshness, "n_sim": n},
    }
