"""Head-to-head POINTS matchup (ESPN leagues): my week total vs his, on the same simulations.

The week's score is the sum, over the days of the matchup, of the fantasy points of the players who START that day.
Which players start comes from ESPN where it is known (past days' lineups, the lineup set now; a weekly-lineup league
keeps it for the whole week, see fmtservice.known_lineups) and otherwise is the best valid lineup by expected points
that day (the same rule for both rosters). Final games count as the real box line scored with the league weights,
live games are conditioned on the running line (lines.py), future games are the model's samples; sim k is one
coherent world for both rosters, so P(win) = share of sims where my total beats his (a tie counts half).
"""
from __future__ import annotations

import numpy as np

from . import bestball as BB
from .fmtservice import FmtBundle, header, known_lineups


def _side(b: FmtBundle, real: list, team_id: str) -> dict:
    lines = list(real) + list(b.me_ghosts if team_id == b.me_id else b.opp_ghosts)    # + past starters since dropped
    pool = BB.Pool(lines, b.scoring, b.league.slots, "day", b.n, BB.dates_of_week(b.week))
    known = known_lineups(b, team_id, real)
    pos = [pl.positions for pl in lines]
    total = np.zeros(pool.n)
    days, used = [], np.zeros(len(lines), bool)
    for i, d in enumerate(pool.dates):
        D, has = pool.D[i], pool.H[i]
        if d in known:
            cols, src = [j for j in known[d] if has[j]], "espn"
        else:
            sel = BB.best_lineup(D.mean(0)[None, :], has, b.league.slots, pos)[0] if len(lines) else []
            cols, src = list(np.flatnonzero(sel)), "assumed"
        pts = D[:, cols].sum(1) if cols else np.zeros(pool.n)
        total += pts
        used[cols] = True
        days.append({"date": d.isoformat(), "mean": round(float(pts.mean()), 1), "lineup_source": src,
                     "players": [lines[j].name for j in cols]})
    return {"total": total, "days": days, "pool": pool, "used": used}


def points_matchup(b: FmtBundle) -> dict:
    """/points/matchup: both totals, the margin and P(win), by day, plus ESPN's own score so far."""
    me, opp = _side(b, b.me, b.me_id), _side(b, b.opp or [], b.opp_id)
    margin = me["total"] - opp["total"]
    p_tie = float(np.mean(np.abs(margin) < 1e-9))
    p_win = float(np.mean(margin > 1e-9)) + 0.5 * p_tie
    espn = {m.team_id: m.points for m in b.league.matchups}
    players = []
    for pl_side in (me,):
        for j, pl in enumerate(pl_side["pool"].lines[:len(b.me)]):
            sc = pl_side["pool"].D[:, :, j].sum(0)
            players.append({"id": pl.pid, "name": pl.name, "team": pl.team, "positions": list(pl.positions),
                            "slot": pl.slot, "injury": pl.injury, "games": int(pl_side["pool"].H[:, j].sum()),
                            "exp_points": round(float(sc.mean()), 1), "starts_some_day": bool(pl_side["used"][j])})
    return {**header(b), "summary": {"p_win": round(p_win, 4), "p_tie": round(p_tie, 4),
                                     "margin": BB._summ(margin), "mine": BB._summ(me["total"]),
                                     "opp": BB._summ(opp["total"])},
            "espn_score_now": {"mine": espn.get(b.me_id), "opp": espn.get(b.opp_id),
                               "platform": "ESPN" if getattr(b.league, "platform", "sleeper") == "espn" else "Sleeper"},
            "by_day": [{"date": a["date"], "mine": a["mean"], "opp": c["mean"], "my_lineup": a["lineup_source"],
                        "opp_lineup": c["lineup_source"]} for a, c in zip(me["days"], opp["days"])],
            "my_lineups": me["days"], "opp_lineups": opp["days"], "players": players,
            "assumptions": ["Past days and today use the lineups ESPN shows; days not set yet use the best valid lineup "
                            "by expected points for both rosters (a weekly-lineup league keeps today's lineup all "
                            "week).",
                            "Technicals and flagrant fouls are not projected."]}
