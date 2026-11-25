"""Orchestration for H2H categories: the category simulation of a FmtBundle (fmtservice.py) and the three reports
(matchup, daily lineup, waivers). The maths is in cats.py.
"""
from __future__ import annotations

import datetime as dt
import time
from dataclasses import dataclass

import numpy as np

from . import calendar as cal
from . import cats as CT
from . import lines as LN
from . import model as M
from . import service as S
from .fmtservice import FmtBundle, MAX_CANDIDATES, N_DROPS, PRE_POOL, free_agent_lines, header, known_lineups
from .formats import CATEGORIES, CATEGORY_SETS, category_defs, normalize_categories

_scale_cache: dict = {}


def _season(inp: S.Inputs) -> int:
    return int(inp.box["season"].max())


def scale_for(inp: S.Inputs) -> dict:
    key = (id(inp.box), len(inp.box))
    if key not in _scale_cache:
        _scale_cache.clear()
        _scale_cache[key] = LN.pool_scale(inp.box, _season(inp))
    return _scale_cache[key]


def cat_keys(b: FmtBundle, categories: str | list | None = None) -> list:
    """The categories in play: an explicit `categories` ("9cat" / "8cat" / list), else the league's, else 9-cat."""
    if categories:
        keys, _ = normalize_categories(categories)
        if keys:
            return keys
    return list(b.fmt.get("categories") or CATEGORY_SETS["9cat"])


@dataclass
class CatState:
    keys: list
    me: CT.Side
    opp: CT.Side
    cf: np.ndarray                   # equal-weight rank coefficients
    me_lineups: dict
    opp_lineups: dict
    me_tot: np.ndarray               # [n, 11] my week totals (finished games + projection)
    opp_tot: np.ndarray
    win: np.ndarray
    tie: np.ndarray
    loss: np.ndarray
    ms: dict
    rows: list
    means: dict


def cat_state(b: FmtBundle, categories=None) -> CatState:
    """The week's category simulation, computed once per bundle and category set."""
    key = ("cat", tuple(cat_keys(b, categories)))
    hit = b.__dict__.setdefault("_cat", {})
    if key in hit:
        return hit[key]
    keys = list(key[1])
    inp = b.inputs
    scale = scale_for(inp)
    aids = [pl.aid for pl in b.me + (b.opp or []) + b.me_ghosts + b.opp_ghosts if pl.aid]
    means = LN.season_means(inp.box, aids, _season(inp))
    me = CT.Side(b.me + b.me_ghosts, keys, scale, b.league.slots, means, b.n, len(b.me))
    opp = CT.Side((b.opp or []) + b.opp_ghosts, keys, scale, b.league.slots, means, b.n, len(b.opp or []))
    cf = CT.coef(keys, scale)
    ml, ol = me.default_lineups(cf), opp.default_lineups(cf)
    ml.update(known_lineups(b, b.me_id, b.me))                 # ESPN: the lineups that were really set
    ol.update(known_lineups(b, b.opp_id, b.opp or []))
    mt, ot = me.total(ml), opp.total(ol)
    mc, oc = CT.cat_matrix(mt, keys), CT.cat_matrix(ot, keys)
    win, tie, loss = CT.compare(mc, oc, keys)
    ms = CT.matchup_stats(win, tie, loss)
    rows = CT.cat_rows(mc, oc, keys, win, tie, loss, ms)
    st = CatState(keys, me, opp, cf, ml, ol, mt, ot, win, tie, loss, ms, rows, means)
    hit[key] = st
    return st


ASSUMPTIONS_ESPN = [
    "Lineups: ESPN keeps each day's lineup, so past days use the lineup that was really set (including the lineup set "
    "now for today). A league with one lineup per week keeps today's lineup for the rest of the week; a daily league "
    "uses the best valid lineup by season-to-date value for days not set yet.",
    "Percentages are made / attempts of the summed makes and attempts; turnovers win when lower; ties count half.",
]
ASSUMPTIONS = [
    "Lineups: Sleeper keeps no lineup history, so each game day's lineup is the best valid lineup by season-to-date "
    "category value among the players who had a game (never the day's own result). Future days use the same rule "
    "for the opponent and, unless you follow the daily lineup advice, for you.",
    "Percentages are made / attempts of the summed makes and attempts; turnovers win when lower; ties count half.",
    "Technicals and flagrants do not exist in categories. Injury news is in the projections (P(play), minutes caps).",
]


def _assume(b: FmtBundle) -> list:
    return ASSUMPTIONS_ESPN if b.league.platform == "espn" else ASSUMPTIONS


def _swing(rows: list) -> list:
    return [r["key"] for r in sorted(rows, key=lambda r: r["swing_rank"])[:3] if r["swing"]]


def cats_matchup(b: FmtBundle, categories=None) -> dict:
    """/cats/matchup: each category (mine vs his, win chance, leverage), the matchup win chance and the swing cats."""
    st = cat_state(b, categories)
    bm, bo = st.me.banked(st.me_lineups), st.opp.banked(st.opp_lineups)
    bmc, boc = CT.cat_matrix(bm[None, :], st.keys)[0], CT.cat_matrix(bo[None, :], st.keys)[0]
    for i, r in enumerate(st.rows):
        r["banked"] = {"mine": round(float(bmc[i]), 3 if r["kind"] == "pct" else 1),
                       "opp": round(float(boc[i]), 3 if r["kind"] == "pct" else 1)}
    dist = [round(float(np.mean(st.ms["cats_won"] == k)), 4) for k in range(len(st.keys) + 1)]

    def left(side):
        return sum(1 for pl in side.lines for g in pl.games if g.status != "final")
    notes = ([] if b.fmt["format"] == CATEGORIES else
             [f"this league is {b.fmt['label'].lower()}: the category numbers are a what-if"])
    notes += [n for n in b.fmt.get("notes") or [] if b.league.platform == "espn"]
    return {**header(b), "categories": st.rows, "category_defs": category_defs(st.keys),
            "summary": {"p_win": round(st.ms["p_win"], 4), "p_win_strict": round(st.ms["p_win_strict"], 4),
                        "p_tie": round(st.ms["p_tie"], 4), "exp_cats_won": round(st.ms["exp_cats_won"], 2),
                        "exp_cats_lost": round(st.ms["exp_cats_lost"], 2), "n_categories": len(st.keys),
                        "cats_won_distribution": dist,
                        "games_left": {"mine": left(st.me), "opp": left(st.opp)}},
            "swing": _swing(st.rows), "assumptions": _assume(b), "notes": notes}


def first_open_day(b: FmtBundle, st: CatState):
    today = cal.to_eastern(b.now).date()
    days = [d for d in st.me.days if d >= today and any(
        g.status != "final" and g.tip.date() == d for pl in b.me for g in pl.games)]
    return days[0] if days else None


def _player_card(st: CatState, j: int, day, rows: list) -> dict:
    pl = st.me.lines[j]
    idx = [i for i, g in enumerate(pl.games) if g.tip.date() == day]
    games = [pl.games[i] for i in idx]
    mc = np.sum([st.me.mc[j][i][2] for i in idx], axis=0) if games else None
    w = CT.need_weights(rows)
    z = {}
    if mc is not None:
        for k in st.keys:
            z[k] = float(CT.coef([k], st.me.scale, {k: 1.0}) @ mc)
    helps = [k for k, _ in sorted(z.items(), key=lambda kv: -kv[1] * w[kv[0]]) if z[k] > 0.15][:3]
    fut = bool(games) and games[0].status != "final"
    return {"id": pl.pid, "name": pl.name, "team": pl.team, "positions": list(pl.positions), "injury": pl.injury,
            "injury_info": pl.injury_info, "opp": games[0].opp if games else None,
            "tip": games[0].tip.isoformat(timespec="minutes") if games else None,
            "p_play": round(float((np.asarray(games[0].stats)[:, M.S_IDX["min"]] > 0).mean()), 3) if fut else None,
            "exp": None if mc is None else {s: round(float(mc[CT.CX[s]]), 2) for s in CT.COMP}, "helps": helps}


def cats_lineup(b: FmtBundle, day: dt.date | None = None, categories=None) -> dict:
    """/cats/lineup: who to start on `day` (default: the next day with a game still to tip) by category need."""
    st = cat_state(b, categories)
    day = day or first_open_day(b, st)
    if day is None:
        return {**header(b), "date": None, "lineup": [], "bench": [], "no_game": [], "assumptions": _assume(b),
                "note": "no games left this week"}
    me = st.me
    fixed = {j: pl.slot for j, pl in enumerate(me.lines) if pl.slot and any(
        g.tip.date() == day and g.status != "future" for g in pl.games)}
    adv = CT.advise_day(me, st.opp_tot, day, fixed, st.cf, st.keys, st.rows, st.me_lineups)
    assign = CT.slot_assignment(me, adv["lineup"], fixed)
    cur = [j for j, pl in enumerate(me.lines) if pl.slot and any(g.tip.date() == day for g in pl.games)]
    cur_score = adv["scorer"](cur) if cur else None
    order = lambda kv: b.league.slots.index(kv[1]) if kv[1] in b.league.slots else 99
    lineup = [{"slot": slot, "locked": j in fixed, "player": _player_card(st, j, day, st.rows),
               "in_current_lineup": me.lines[j].slot is not None}
              for j, slot in sorted(assign.items(), key=order)]
    bench = [{"player": _player_card(st, j, day, st.rows), "in_current_lineup": me.lines[j].slot is not None}
             for j in adv["candidates"] if j not in adv["lineup"]]
    no_game = [{"id": pl.pid, "name": pl.name, "slot": pl.slot} for j, pl in enumerate(me.lines)
               if j not in me.day_players(day)]
    return {**header(b), "date": day.isoformat(), "lineup": lineup, "bench": bench, "no_game": no_game,
            "change": {"exp_cats_won": round(adv["exp_cats_won"], 3), "p_win": round(adv["p_win"], 4),
                       "vs_default_exp_cats_won": round(adv["exp_cats_won"] - adv["default_exp_cats_won"], 3),
                       "vs_default_p_win": round(adv["p_win"] - adv["default_p_win"], 4),
                       "vs_current_exp_cats_won": None if cur_score is None else round(adv["exp_cats_won"] - cur_score[0], 3),
                       "vs_current_p_win": None if cur_score is None else round(adv["p_win"] - cur_score[1], 4)},
            "now_in_sleeper": [me.lines[j].name for j in cur],
            "category_need": {k: round(v, 3) for k, v in CT.need_weights(st.rows).items()},
            "swing": _swing(st.rows), "assumptions": _assume(b),
            "notes": (["this ESPN league sets one lineup per week (it locks at each player's first game of the week): "
                       "the advice is the lineup to have in place for the whole week, shown for this date"]
                      if b.league.lineups.get("lock") == "week" else [])}


def cat_waivers(b: FmtBundle, tx_drops: dict, trending: dict, categories=None) -> dict:
    """/cats/waivers: free agents by the change in expected categories won (and P(win the matchup)) this week."""
    from . import waivers as WV
    t0 = time.time()
    st = cat_state(b, categories)
    keys, inp, league = st.keys, b.inputs, b.league
    meta = S.overlay_meta(inp.meta, inp.mapping, b.sts)
    rostered = {s.player_id for t in league.teams.values() for s in t.roster}
    now_et = cal.to_eastern(b.now).replace(tzinfo=None)
    clear = int(league.settings.get("waiver_clear_days") or 0)
    fa = [c for c in free_agent_lines(b, meta, rostered, now_et, tx_drops, clear, None, []) if c["week"].games]
    cf_need = CT.coef(keys, st.me.scale, CT.need_weights(st.rows))
    pre = sorted(((sum(float(cf_need @ CT.comp(g.stats).mean(0)) for g in c["week"].games), i)
                  for i, c in enumerate(fa)), reverse=True)
    pool = [fa[i] for _, i in pre[:PRE_POOL]]
    means = LN.season_means(inp.box, [c["aid"] for c in pool], _season(inp))
    nm = len(b.me)
    side = CT.Side(list(b.me) + [c["week"] for c in pool], keys, st.me.scale, league.slots, {**st.means, **means}, b.n)
    cand_days = {g.tip.date() for c in pool for g in c["week"].games}
    my_open = {g.tip.date() for pl in b.me for g in pl.games if g.status != "final"}
    open_days = [d for d in side.days if d in my_open or d in cand_days]
    closed_tot = st.me.total({d: js for d, js in st.me_lineups.items() if d not in open_days})   # (ghosts count here)
    opp_cat = CT.cat_matrix(st.opp_tot, keys)

    def ev(allowed: set):
        lu = {d: side.select(d, st.cf, allowed=allowed) for d in open_days}
        w, ti, lo = CT.compare(CT.cat_matrix(closed_tot + side.total(lu), keys), opp_cat, keys)
        ms = CT.matchup_stats(w, ti, lo)
        return ms["exp_cats_won"], ms["p_win"], w + 0.5 * ti

    mine = set(range(nm))
    base = ev(mine)
    dc = {d: ev(mine - {d}) for d in mine}
    drop_cost = {d: (base[0] - r[0], base[1] - r[1]) for d, r in dc.items()}
    open_spot = nm < len(league.slots) + max(league.bench_size, 0)
    cheap = sorted(mine, key=lambda d: drop_cost[d][0])[:N_DROPS + 1]
    out = []
    for k, c in enumerate(pool):
        col = nm + k
        opts = ([(None, ev(mine | {col}))] if open_spot else []) + [(d, ev((mine - {d}) | {col})) for d in cheap]
        drops = []
        for d, r in opts:
            pw = None if d is None else b.me[d]
            drops.append({"player": None if d is None else {"id": pw.pid, "name": pw.name, "team": pw.team,
                                                            "positions": list(pw.positions), "injury": pw.injury},
                          "d_exp_cats_won": round(r[0] - base[0], 3), "d_p_win": round(r[1] - base[1], 4),
                          "by_category": {kk: round(float(r[2][:, i].mean() - base[2][:, i].mean()), 3)
                                          for i, kk in enumerate(keys)},
                          "keep_value": None if d is None else {"exp_cats_won": round(drop_cost[d][0], 3),
                                                                "p_win": round(drop_cost[d][1], 4)},
                          "reason": ("open roster spot: nobody has to go" if d is None else
                                     f"{pw.name} is among the cheapest cuts: cutting him alone costs "
                                     f"{max(drop_cost[d][0], 0):.2f} expected categories this week")})
        drops.sort(key=lambda x: (-x["d_exp_cats_won"], -x["d_p_win"]))
        best, pl, info = drops[0], c["week"], c["info"]
        out.append({"player": {"id": c["pid"], "name": pl.name, "team": pl.team, "positions": list(pl.positions),
                               "injury": info.get("injury_status"), "injury_note": info.get("injury_body_part"),
                               "injury_info": pl.injury_info},
                    "availability": {"state": "waivers" if c["why"] else "free_agent",
                                     "active_from": c["act"].isoformat(timespec="minutes"), "reason": c["why"]},
                    "trending_adds": trending.get(c["pid"]), "games_left": len(pl.games),
                    "games": [{"date": g.tip.date().isoformat(), "tip": g.tip.isoformat(timespec="minutes"),
                               "opp": g.opp} for g in pl.games],
                    "exp_per_game": {s: round(float(np.mean([CT.comp(g.stats).mean(0)[CT.CX[s]] for g in pl.games])), 2)
                                     for s in CT.COMP},
                    "this_week": {"drop": best["player"] and best["player"]["id"],
                                  "d_exp_cats_won": best["d_exp_cats_won"], "d_p_win": best["d_p_win"],
                                  "by_category": best["by_category"]},
                    "value_cats": best["d_exp_cats_won"], "drops": drops[:N_DROPS]})
    out.sort(key=lambda x: (-x["value_cats"], -x["this_week"]["d_p_win"]))
    out = out[:MAX_CANDIDATES]
    for i, x in enumerate(out):
        x["rank"] = i + 1
    return {**header(b), "category_defs": category_defs(keys),
            "baseline": {"exp_cats_won": round(base[0], 3), "p_win": round(base[1], 4)},
            "candidates": out, "open_roster_spot": open_spot, "considered": len(fa), "simulated": len(pool),
            "rules": {"waiver_clear_days": clear, "nightly_run": "03:09 ET",
                      "note": "Values are this week's change in expected categories won with default lineups. "
                              "Free agents count only for games that tip off after a claim could activate; "
                              "no FAAB prices."},
            "assumptions": _assume(b), "freshness": {**b.freshness, "waivers_seconds": round(time.time() - t0, 2)}}
