"""Trade calculator: what a trade does to both teams now and for the rest of the season.

Everything is lineup-aware: both rosters are re-optimized every remaining week before and after the trade,
so a 2-for-1 is judged by the starting lineups it produces, not by adding up player values (a stud you can
start beats two bench pieces). The before/after season simulations share random numbers (season.week_scores),
so the playoff / title odds deltas are the trade's effect, not noise.

Reported per team:
  * this week and next week: projected lineup points and win probability vs that week's opponent;
  * rest of season: projected starting-lineup points, regular season and playoff weeks separately;
  * season outcome: projected wins, playoff %, title %;
  * value: our ROS value and the trade market's (FantasyCalc) on each side of the deal.
A side that receives more players than it sends drops its least valuable bench players to stay legal (and its
least valuable starters too, if there is not enough bench to cut); a side
that sends more fills the open spots with the free agents who add the most to its lineup.
"""
from __future__ import annotations

import copy

import numpy as np
import pandas as pd

from .leagues.base import League
from .season import outcomes, season_weeks, week_scores
from .variance import VarianceModel

WIN_NOW_EDGE = 0.02      # this-week win prob gain that counts as "helps now"
TITLE_COST = 0.01        # title-odds loss that counts as "costs you later"


def apply_trade(league: League, a: str, b: str, a_gives: list[str], b_gives: list[str],
                values: pd.DataFrame | None = None) -> tuple[League, dict[str, list[str]]]:
    """Copy of `league` with the players swapped (platform ids). Returns (league, {team_id: dropped names})."""
    lg = copy.copy(league)
    lg.teams = dict(league.teams)
    ta, tb = copy.deepcopy(league.teams[a]), copy.deepcopy(league.teams[b])
    out_a = [s for s in ta.roster if s.platform_id in a_gives]
    out_b = [s for s in tb.roster if s.platform_id in b_gives]
    ta.roster = [s for s in ta.roster if s.platform_id not in a_gives]
    tb.roster = [s for s in tb.roster if s.platform_id not in b_gives]
    for s in out_a + out_b:
        s.slot, s.starter = "BENCH", False
    ta.roster += out_b
    tb.roster += out_a
    dropped = {}
    val = {} if values is None else dict(zip(values.player_id, values.value.fillna(0.0)))
    for t, incoming in ((ta, out_b), (tb, out_a)):
        active = [s for s in t.roster if s.slot not in ("IR", "TAXI")]
        extra = len(active) - league.roster_size if league.roster_size else 0
        if extra > 0:
            keep = {s.platform_id for s in incoming}
            droppable = [s for s in active if s.platform_id not in keep]
            cands = sorted([s for s in droppable if not s.starter],
                           key=lambda s: val.get(s.player_id, 0.0))[:extra]
            if len(cands) < extra:
                # Not enough bench to cut: the roster has to be legal, so the cheapest starters go too.
                cut = {s.platform_id for s in cands}
                rest = sorted([s for s in droppable if s.platform_id not in cut],
                              key=lambda s: val.get(s.player_id, 0.0))
                cands += rest[:extra - len(cands)]
            t.roster = [s for s in t.roster if s not in cands]
            dropped[t.team_id] = [s.name for s in cands]
    lg.teams[a], lg.teams[b] = ta, tb
    return lg, dropped


def _pick_up(league: League, after: League, projs: dict[int, pd.DataFrame], values: pd.DataFrame | None,
             teams: list[str], avail=None) -> dict[str, list[str]]:
    """A side that sends more players than it gets has open roster spots: fill them with the free agents who
    add the most to its lineup (in place on `after`, whose traded teams are copies). {team_id: names added}."""
    if values is None or not league.roster_size or "ros_pts" not in values:
        return {}
    from .trade_finder import Scorer, fill_open_spots, free_agents, open_spots
    if not any(open_spots(after.teams[t], after.roster_size) > open_spots(league.teams[t], league.roster_size)
               for t in teams):
        return {}
    fas = free_agents(league, values)
    if not fas:
        return {}
    sc = Scorer(league, projs, values, extra_ids=[f.player_id for f in fas], avail=avail)
    orig = {t: {s.player_id for s in tm.roster} for t, tm in league.teams.items()}
    locked = {sc.ids[i] for i in np.where(sc.locked0[:-1])[0]}
    return fill_open_spots(after, teams, sc, fas, locked, orig, league)


def _opponent(info, week: int, team: str) -> str | None:
    for x, y in info.schedule.get(week, []):
        if x == team:
            return y
        if y == team:
            return x
    return None


def _win(s: np.ndarray, i: int, j: int) -> float:
    return float((s[:, i] > s[:, j]).mean() + 0.5 * (s[:, i] == s[:, j]).mean())


def evaluate(league: League, info, base: pd.DataFrame, projs: dict[int, pd.DataFrame], vm: VarianceModel,
             me: str, partner: str, give: list[str], get: list[str], values: pd.DataFrame | None = None,
             n_sims: int = 5000, seed: int = 7, avail=None) -> dict:
    after, dropped = apply_trade(league, me, partner, give, get, values)
    added = _pick_up(league, after, projs, values, [me, partner], avail)
    ids = list(league.teams)
    idx = {t: i for i, t in enumerate(ids)}
    week0 = min(projs)
    reg, po = season_weeks(info)
    weeks = sorted(w for w in projs if w >= week0)

    # A traded player whose game this week is already over cannot score for his new team this week.
    p0 = projs[week0]
    locked = set(p0.player_id[p0.locked.fillna(False).astype(bool)])
    moved_in = {me: {s.player_id for s in league.teams[partner].roster if s.platform_id in get},
                partner: {s.player_id for s in league.teams[me].roster if s.platform_id in give}}
    for t in (me, partner):  # free-agent pickups are new arrivals too
        moved_in[t] |= {s.player_id for s in after.teams[t].roster if s.platform_id.startswith("fa:")}
    exclude = {week0: {t: ids_ & locked for t, ids_ in moved_in.items()}}
    (sb, sa), (pb, pa) = week_scores([league, after], projs, weeks, vm, n_sims, seed, exclude, avail)

    def team_view(t: str) -> dict:
        i = idx[t]
        rows = {}
        for label, w in (("this_week", week0), ("next_week", week0 + 1)):
            if w not in sb:
                continue
            opp = _opponent(info, w, t) if w <= info.reg_season_end else None
            rows[label] = {"week": w, "opponent": opp,
                           "proj_before": pb[w][t], "proj_after": pa[w][t],
                           "win_before": None if opp is None else _win(sb[w], i, idx[opp]),
                           "win_after": None if opp is None else _win(sa[w], i, idx[opp])}
        reg_w = [w for w in weeks if w in reg]
        po_w = [w for w in weeks if w in po]
        rows["ros"] = {"proj_before": sum(pb[w][t] for w in weeks), "proj_after": sum(pa[w][t] for w in weeks),
                       "reg_before": sum(pb[w][t] for w in reg_w), "reg_after": sum(pa[w][t] for w in reg_w),
                       "playoffs_before": sum(pb[w][t] for w in po_w),
                       "playoffs_after": sum(pa[w][t] for w in po_w),
                       "weekly": [{"week": w, "before": pb[w][t], "after": pa[w][t]} for w in weeks]}
        return rows

    ob = outcomes(league, info, base, sb, pb, n_sims)
    oa = outcomes(after, info, base, sa, pa, n_sims)
    keys = ("proj_wins", "playoff_pct", "champ_pct", "bye_pct")
    season = {t: {f"{k}_before": next(x[k] for x in ob["teams"] if x["team_id"] == t) for k in keys}
              | {f"{k}_after": next(x[k] for x in oa["teams"] if x["team_id"] == t) for k in keys}
              for t in (me, partner)}

    def side(team: str, pids: list[str]) -> dict:
        spots = [s for s in league.teams[team].roster if s.platform_id in pids]
        v = values.set_index("player_id") if values is not None else None
        players = []
        for s in spots:
            r = v.loc[s.player_id] if v is not None and s.player_id in v.index else None
            players.append({"platform_id": s.platform_id, "player_id": s.player_id, "name": s.name,
                            "position": s.position, "locked_this_week": s.player_id in locked,
                            "value": None if r is None else r.get("value"),
                            "market": None if r is None else r.get("market"),
                            "market_pts": None if r is None else r.get("market_pts"),
                            "ros_pts": None if r is None else r.get("ros_pts")})
        tot = lambda k: float(sum(p[k] or 0.0 for p in players))  # noqa: E731
        return {"players": players, "value": tot("value"), "market": tot("market"), "market_pts": tot("market_pts")}

    you_get, you_give = side(partner, get), side(me, give)
    mine, theirs = team_view(me), team_view(partner)
    acc = acceptance(league, after, projs, values, me, partner, give, get, avail)
    return {"me": me, "partner": partner, "you_get": you_get, "you_give": you_give, "dropped": dropped,
            "added": added,
            "teams": {me: mine | {"season": season[me]}, partner: theirs | {"season": season[partner]}},
            "acceptance": acc,
            "verdict": verdict(mine, theirs, season[me], season[partner], you_get, you_give,
                               acc[partner] if acc else None),
            "n_sims": n_sims}


def acceptance(league: League, after: League, projs, values, me: str, partner: str, give: list[str],
               get: list[str], avail=None) -> dict | None:
    """Each side's view of the deal, valued for its own roster (ffproj.team_needs): what it receives (on its
    roster after the trade) vs what it sends (before). ratio >= 1 means the side gains by its own needs."""
    if values is None or "market" not in values:
        return None
    from . import team_needs as TN
    from .simcore import Scorer
    sc = Scorer(league, projs, values, avail=avail)
    need = {t: TN.need_map(d) for t, d in TN.profile(league, sc, values).items()}
    mkt = dict(zip(values.player_id, values.market.fillna(0.0)))
    waiver = TN.waiver_levels(values)
    name = {s.player_id: s.name for t in league.teams.values() for s in t.roster}
    active = lambda spots: [s.player_id for s in spots if s.player_id and s.slot not in ("IR", "TAXI")]  # noqa: E731
    out = {}
    for t, sends, gets in ((me, give, get), (partner, get, give)):
        o, src = league.teams[t], league.teams[partner if t == me else me]
        s_ids = [s.player_id for s in o.roster if s.platform_id in sends and s.player_id]
        g_ids = [s.player_id for s in src.roster if s.platform_id in gets and s.player_id]
        before, aft = active(o.roster), active(after.teams[t].roster)
        vo = TN.team_value(sc, before, [x for x in before if x not in s_ids], s_ids, mkt, waiver,
                           needs=need[t]) if s_ids else None
        g_in = [x for x in g_ids if x in aft]
        vi = TN.team_value(sc, aft, [x for x in aft if x not in g_in], g_in, mkt, waiver,
                           needs=need[t]) if g_in else None
        v_in = TN.roster_package(vi["value"]) if vi else 0.0
        v_out = TN.roster_package(vo["value"]) if vo else 0.0
        side = lambda ids, v: [{"name": name.get(p), "role": lab, "fit": f}  # noqa: E731
                               for p, lab, f in zip(ids, v["label"], v["fit"])] if v else []
        out[t] = {"ratio": v_in / max(v_out, 1.0), "value_in": v_in, "value_out": v_out,
                  "gets": side(g_in, vi), "sends": side(s_ids, vo)}
    return out


def verdict(mine: dict, theirs: dict, s_me: dict, s_them: dict, you_get: dict, you_give: dict,
            acc: dict | None = None) -> dict:
    """Plain-language read of the numbers: now vs later for you, and whether they would likely say yes. With
    `acc` (the partner's side of `acceptance`) his yes is judged by value to his roster, as the finder does."""
    tw = mine.get("this_week", {})
    now = (tw.get("win_after") or 0) - (tw.get("win_before") or 0) if tw.get("win_before") is not None else None
    ros = mine["ros"]["proj_after"] - mine["ros"]["proj_before"]
    title = s_me["champ_pct_after"] - s_me["champ_pct_before"]
    po = s_me["playoff_pct_after"] - s_me["playoff_pct_before"]
    their_ros = theirs["ros"]["proj_after"] - theirs["ros"]["proj_before"]
    their_title = s_them["champ_pct_after"] - s_them["champ_pct_before"]
    flags = []
    if now is not None and now >= WIN_NOW_EDGE and title <= -TITLE_COST:
        flags.append("win_now_costs_later")
    if now is not None and now <= -WIN_NOW_EDGE and title >= TITLE_COST:
        flags.append("costs_now_helps_later")
    if title >= TITLE_COST and their_title >= TITLE_COST:
        flags.append("win_win")
    if title <= -TITLE_COST and now is not None and now <= 0:
        flags.append("bad_for_you")
    m_get, m_give = you_get["market"], you_give["market"]
    market_edge = (m_get - m_give) / max(m_get, m_give, 1.0)
    return {"this_week_win_delta": now, "ros_points_delta": ros, "playoff_delta": po, "title_delta": title,
            "partner_ros_points_delta": their_ros, "partner_title_delta": their_title,
            "market_edge": market_edge, "value_edge": you_get["value"] - you_give["value"], "flags": flags,
            "partner_likely": _likely(their_ros, their_title, market_edge, acc)}


def _likely(their_ros: float, their_title: float, market_edge: float, acc: dict | None) -> str:
    """yes / maybe / no for the partner. By value to his roster when known (the trade finder's test: he must
    get >= 0.9 x what he gives, and his lineup must not lose more than 15 ROS points); a deal about even for his
    roster (>= 0.95x) that also improves his own projected lineup and title odds is a yes. Else by market."""
    if acc is None:
        return ("yes" if their_ros > 0 or market_edge < -0.1 else
                "maybe" if their_ros > -15 and market_edge < 0.15 else "no")
    if their_ros <= -15:
        return "no"
    r = acc["ratio"]
    if r >= 1.05 or (r >= 0.95 and their_ros > 0 and their_title >= 0):
        return "yes"
    return "maybe" if r >= 0.9 else "no"
