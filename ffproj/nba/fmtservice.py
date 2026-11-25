"""Orchestration for the best-ball and categories formats (the lock-in equivalent is service.py). Like service.py this
is the only layer that loads data; the maths is in bestball.py and cats.py, the stat lines in lines.py.

`FmtBundle` is one computation of a Sleeper week for one roster (the router caches it, so every endpoint of a format
reads the same samples and their numbers agree), exactly the WeekBundle idea without locks.
"""
from __future__ import annotations

import datetime as dt
import time
from dataclasses import dataclass, field

import numpy as np

from . import bestball as BB
from . import calendar as cal
from . import injuries as INJ
from . import lines as LN
from . import model as M
from . import service as S
from . import sleeper as sl
from . import waivers as WV
from . import week as W
from .formats import BESTBALL, CATEGORIES, detect as detect_format

N_DROPS = 3
PRE_POOL = 60            # free agents scored cheaply (points over the horizon) before the exact lineup evaluation
MAX_CANDIDATES = 25      # evaluated exactly
ROS_WEEKS = WV.ROS_WEEKS


@dataclass
class FmtBundle:
    league: sl.NbaLeague
    fmt: dict
    week: int
    now: dt.datetime
    n: int
    me_id: str
    opp_id: str | None
    me: list                         # PLines of my roster (no IR / taxi)
    opp: list | None
    results: W.Results
    proj: M.Projection
    inputs: S.Inputs
    sts: dict
    freshness: dict
    warnings: list = field(default_factory=list)
    built_ts: float = field(default_factory=time.time)
    me_ghosts: list = field(default_factory=list)    # ESPN: past starters since dropped (finished games only)
    opp_ghosts: list = field(default_factory=list)

    @property
    def scoring(self):
        return self.league.scoring

    def urgent(self, now=None, window: float = 3600.0) -> bool:
        """A game of either roster is live / unresolved or tips within `window` seconds (same rule as WeekBundle)."""
        from .calendar import _aware
        limit = (now or S.now_utc()).timestamp() + window
        for team in (self.me, self.opp or []):
            for pl in team:
                for g in pl.games:
                    if g.status != "final" and _aware(g.tip).timestamp() <= limit:
                        return True
        return False


def resolve_format(league: sl.NbaLeague, entry: dict | None) -> dict:
    """The league's format with the saved entry's override applied (formats.detect on the stored settings)."""
    if league.platform == "espn":
        from . import espnleague
        return espnleague.detect(league.espn, entry) if (entry or {}).get("format") else league.format
    return detect_format(league.settings, None, entry) if (entry or {}).get("format") else league.format


def team_lines(team: sl.NbaTeam, league: sl.NbaLeague, inp: S.Inputs, week: int, now, results, proj, n: int,
               sts: dict, hoopr: dict, starters: set | None = None) -> list:
    """PLines for a roster's non-IR, non-taxi players. Chips follow the fresh injury status."""
    out = []
    for sp in team.roster:
        if sp.slot in ("IR", "TAXI"):
            continue
        aid = sp.ids.get("espn_id") or inp.mapping.get(sp.player_id)     # an ESPN league knows the athlete id itself
        pl = LN.build_line(sp.player_id, sp.name, sp.team, LN.positions_of(sp.positions or [sp.position]), aid,
                           sp.injury_status, sp.slot if sp.starter else None, week, now, inp.calendar, results,
                           hoopr, proj, n)
        st = sts.get(aid)
        if st is not None and st["source"] != "sleeper":
            pl.injury = INJ.legacy_tag(st) or None
        pl.injury_info = INJ.player_injury(st)
        out.append(pl)
    return out


def ghost_lines(team: sl.NbaTeam, league: sl.NbaLeague, inp: S.Inputs, week: int, now, results, proj, n: int,
                sts: dict, hoopr: dict) -> list:
    """PLines (finished games only, no slot) of players who started for an ESPN team on a past day of the week and are
    no longer on its roster: their points still count for that week, but they must never be advised on or dropped."""
    have = {sp.player_id for sp in team.roster if sp.slot not in ("IR", "TAXI")}     # (moved to IR since = a ghost too)
    out = []
    for sp in ((league.lineups or {}).get("ghosts") or {}).get(team.team_id, {}).values():
        if sp.player_id in have:
            continue
        aid = sp.ids.get("espn_id")
        pl = LN.build_line(sp.player_id, sp.name, sp.team, LN.positions_of(sp.positions or [sp.position]), aid, None,
                           None, week, now, inp.calendar, results, hoopr, proj, n)
        pl.games = [g for g in pl.games if g.status == "final"]
        out.append(pl)
    return out


def build_bundle(league_id: str, inp: S.Inputs, roster: str | None = None, week: int | None = None,
                 now: dt.datetime | None = None, n_sim: int = S.N_SIM, league: sl.NbaLeague | None = None,
                 proj: M.Projection | None = None, fetch=None, report: INJ.Report | None = None,
                 entry: dict | None = None, need_opp: bool = False) -> FmtBundle:
    """Both rosters' stat lines for the week. `need_opp` (categories) requires an opponent and builds their lines."""
    now = now or S.now_utc()
    league = league or sl.load_league(league_id, week)
    week = league.week
    rid = roster or league.my_team_id or S.find_roster(league, S.saved_username())
    if rid is None or rid not in league.teams:
        raise ValueError("no roster: pass roster=<roster_id>, save your Sleeper username, or (ESPN) save team_id with "
                         "the league")
    mine = next((m for m in league.matchups if m.team_id == rid), None)
    opp_id = mine.opponent_id if mine else None
    if need_opp and opp_id is None:
        raise ValueError(f"roster {rid} has no opponent in week {week}")
    kw = {} if fetch is None else {"fetch": fetch}
    results = W.load_results(inp.box, inp.calendar.week_games(week), now, league.scoring, **kw)
    try:
        proj = proj or S.project_week(inp, week, n_sim, report=report, now=now)
    except ValueError:
        proj = None                       # every game of the week already has a box score
    n = n_sim if proj is None else proj.samples.shape[1]
    sts = S.injury_statuses(inp, report, week, now)
    hoopr = LN.box_stats(inp.box, [g for g, s in results.source.items() if s == "hoopR"])
    me = team_lines(league.teams[rid], league, inp, week, now, results, proj, n, sts, hoopr)
    opp = team_lines(league.teams[opp_id], league, inp, week, now, results, proj, n, sts, hoopr) if opp_id else None
    me_g = ghost_lines(league.teams[rid], league, inp, week, now, results, proj, n, sts, hoopr)
    opp_g = ghost_lines(league.teams[opp_id], league, inp, week, now, results, proj, n, sts, hoopr) if opp_id else []
    unm = S.unmatched_players(league, inp)
    warn = list(results.warnings)
    if unm["rostered"]:
        warn.append(f"{unm['n_rostered']} rostered player(s) could not be matched to an ESPN player (no projection): "
                    f"{', '.join(unm['rostered'])}")
    fresh = {"box_through": str(inp.box["game_date"].max().date()), "model_fitted_on": inp.params.fitted_on,
             "n_sim": n, "loaded_seconds": {k: round(v, 2) for k, v in inp.timings.items()},
             "injury_updated_at": None if report is None else report.updated_at,
             "injury_stale": None if report is None else report.stale, "unmatched": unm}
    return FmtBundle(league, resolve_format(league, entry), week, now, n, rid, opp_id, me, opp, results, proj, inp,
                     sts, fresh, warn, me_ghosts=me_g, opp_ghosts=opp_g)


def known_lineups(b: FmtBundle, team_id: str, lines: list) -> dict:
    """{date: [indices into `lines` that START that day]} for the days an ESPN league tells us the lineup of: every
    past day of the week from ESPN's per-scoring-period rosters, today from the lineup set now, and (weekly-lineup
    leagues) every later day of the week = the lineup set now. Empty for a Sleeper league, which keeps no history.
    Days not in the result get the engine's assumed lineup."""
    lg = b.league
    if lg.platform != "espn":
        return {}
    ghosts = b.me_ghosts if team_id == b.me_id else b.opp_ghosts
    at = {pl.pid: i for i, pl in enumerate(list(lines) + list(ghosts))}
    out = {}
    for day, teams in (lg.lineups.get("history") or {}).items():
        if team_id in teams:
            out[day] = [at[p] for p in teams[team_id] if p in at]
    today = cal.to_eastern(b.now).date()
    now_set = [i for i, pl in enumerate(lines) if pl.slot]                      # (ghosts are never in it)
    lo, hi = cal.week_range(b.week)
    weekly = lg.lineups.get("lock") == "week"
    for k in range((hi - lo).days + 1):
        d = lo + dt.timedelta(days=k)
        if d not in out and (d == today or (weekly and d > today)):
            out[d] = now_set
    return out


def header(b: FmtBundle) -> dict:
    lg = b.league
    me = lg.teams[b.me_id]
    return {"league": lg.name, "season": lg.season, "week": b.week, "format": b.fmt,
            "now": cal.to_eastern(b.now).replace(tzinfo=None).isoformat(timespec="minutes"),
            "me": {"roster_id": b.me_id, "name": me.name},
            "opponent": None if b.opp_id is None else {"roster_id": b.opp_id, "name": lg.teams[b.opp_id].name},
            "warnings": b.warnings, "freshness": b.freshness, "unmatched": b.freshness.get("unmatched"),
            "injury_updated_at": b.freshness.get("injury_updated_at"),
            "injury_stale": b.freshness.get("injury_stale")}


# ------------------------------------------------------------------------------------------------ best ball

def period_of(b: FmtBundle) -> str:
    return b.fmt.get("period") if b.fmt.get("period") in ("week", "day") else "week"


def week_pool(b: FmtBundle, lines: list | None = None) -> BB.Pool:
    return BB.Pool(b.me if lines is None else lines, b.scoring, b.league.slots, period_of(b), b.n,
                   BB.dates_of_week(b.week))


def ros_lines(b: FmtBundle, ros_proj, week: int, base: list) -> list:
    """The same players' PLines for a future week (every game a projection)."""
    n = ros_proj.samples.shape[1]
    return [LN.build_line(pl.pid, pl.name, pl.team, pl.positions, pl.aid, pl.injury, pl.slot, week, b.now,
                          b.inputs.calendar, None, {}, ros_proj, n) for pl in base]


def ros_pools(b: FmtBundle, ros_proj, lines: list, weeks: list) -> list:
    if ros_proj is None:
        return []
    n = ros_proj.samples.shape[1]
    return [BB.Pool(ros_lines(b, ros_proj, w, lines), b.scoring, b.league.slots, period_of(b), n,
                    BB.dates_of_week(w)) for w in weeks]


def team_outlook(b: FmtBundle, ros_proj) -> dict:
    """/bestball/team: expected best-lineup total this week (range, by day, who counts) and the next weeks."""
    pool = week_pool(b)
    out = {**header(b), "period": period_of(b), "slots": list(b.league.slots), **BB.outlook(pool)}
    weeks = list(range(b.week + 1, b.week + 1 + ROS_WEEKS))
    nxt = []
    for w, p in zip(weeks, ros_pools(b, ros_proj, b.me, weeks)):
        tot, *_ = p.run(list(range(len(p.lines))))
        nxt.append({"week": w, "games": int(p.H.sum()), **{k: v for k, v in BB._summ(tot).items()
                                                          if k in ("mean", "p10", "p90")}})
    out["next_weeks"] = nxt
    done = [g for pl in b.me for g in pl.games if g.status == "final"]
    out["games_played"] = len(done)
    out["note"] = ("Best ball: the league takes your best valid lineup automatically, so nothing here asks you to "
                   "set or lock anything. Technicals and flagrant fouls are not projected.")
    return out


def free_agent_lines(b: FmtBundle, meta: dict, rostered: set, now_et: dt.datetime, tx_drops: dict, clear: int,
                     ros_proj, weeks: list) -> list:
    """Free agents with a projection as [{pid, info, aid, why, act, week: PLine, ros: [PLine per week]}]."""
    inp, out, tips = b.inputs, [], {}
    n0 = b.n
    if b.league.free_agents is not None:                  # ESPN: the league's own free-agent list
        meta = b.league.free_agents
    for pid, info in meta.items():
        if pid in rostered or not info.get("active") or not info.get("team"):
            continue
        aid = info.get("espn_id") or inp.mapping.get(pid)
        if aid is None:
            continue
        team = cal.nba_team(info.get("team"))
        if team not in tips:
            tips[team] = WV.schedule_tips(inp.calendar, team)
        if b.league.platform == "espn":
            until = info.get("waiver_until")
            act, why = ((until, f"on waivers until {until:%a %b %d} {until:%H:%M} ET")
                        if until and until > now_et else (now_et, None))
        else:
            act, why = WV.activation(team, now_et, tips[team], tx_drops.get(pid), clear)
        pos = LN.positions_of(info.get("fantasy_positions") or [info.get("position")])
        pl = LN.build_line(pid, info.get("full_name") or pid, team, pos, aid, b.sts.get(aid, {}).get("key") if b.sts.get(aid) else info.get("injury_status"),
                           None, b.week, b.now, inp.calendar, None, {}, b.proj, n0)
        pl.games = [g for g in pl.games if g.tip > act]       # only games after a claim could be activated count
        pl.injury_info = INJ.player_injury(b.sts.get(aid))
        rl = [LN.build_line(pid, pl.name, team, pos, aid, pl.injury, None, w, b.now, inp.calendar, None, {}, ros_proj,
                            ros_proj.samples.shape[1]) for w in weeks] if ros_proj is not None else []
        if not pl.games and not any(x.games for x in rl):
            continue
        out.append({"pid": pid, "info": info, "aid": aid, "why": why, "act": act, "week": pl, "ros": rl})
    return out


def bb_waivers(b: FmtBundle, ros_proj, tx_drops: dict, trending: dict) -> dict:
    """/bestball/waivers: free agents by the gain in the roster's expected best-lineup total (this week plus the next
    weeks), each with the cheapest drops. The same structure as the lock-in waivers (ffproj.nba.waivers)."""
    t0 = time.time()
    league, inp = b.league, b.inputs
    meta = S.overlay_meta(inp.meta, inp.mapping, b.sts)
    rostered = {s.player_id for t in league.teams.values() for s in t.roster}
    weeks = list(range(b.week + 1, b.week + 1 + ROS_WEEKS))
    now_et = cal.to_eastern(b.now).replace(tzinfo=None)
    clear = int(league.settings.get("waiver_clear_days") or 0)
    fa = free_agent_lines(b, meta, rostered, now_et, tx_drops, clear, ros_proj, weeks)
    mine = b.me
    nm = len(mine)

    def pts(pl):
        return sum(float(M.fantasy(np.asarray(g.stats, float).mean(0, keepdims=True), b.scoring)[0]) for g in pl.games)   # mean line: a cheap pre-score
    # cheap pre-score: expected points over the horizon from the lines (not lineup-aware)
    for c in fa:
        c["pts"] = pts(c["week"]) + sum(pts(x) for x in c["ros"])
    fa.sort(key=lambda c: -c["pts"])
    pool_fa = fa[:PRE_POOL]
    horizons = [(0, week_pool(b, mine + [c["week"] for c in pool_fa]))]
    ros_all = [BB.Pool([*ros_lines(b, ros_proj, w, mine), *[c["ros"][i] for c in pool_fa]], b.scoring, league.slots,
                       period_of(b), ros_proj.samples.shape[1], BB.dates_of_week(w))
               for i, w in enumerate(weeks)] if ros_proj is not None else []
    horizons += [(i + 1, p) for i, p in enumerate(ros_all)]
    mine_cols = list(range(nm))

    def value(cols_by_h):
        return [float(p.run(cols_by_h(p))[0].mean()) for _, p in horizons]

    base = value(lambda p: mine_cols)
    drop_base = {d: value(lambda p, d=d: [c for c in mine_cols if c != d]) for d in mine_cols}
    cost = {d: sum(base[i] - drop_base[d][i] for i in range(len(base))) for d in mine_cols}
    open_spot = nm < len(league.slots) + max(league.bench_size, 0)

    def add_value(k, drop=None):
        col = nm + k
        v = value(lambda p: [c for c in mine_cols if c != drop] + [col])
        return [v[i] - base[i] for i in range(len(v))]

    scored = []
    for k, c in enumerate(pool_fa):
        d_add = add_value(k)
        c["add"] = d_add
        scored.append((sum(d_add), k))
    scored.sort(reverse=True)
    short = [pool_fa[k] for _, k in scored[:MAX_CANDIDATES]]
    kidx = {id(c): i for i, c in enumerate(pool_fa)}
    cheap = sorted(mine_cols, key=lambda d: cost[d])[:N_DROPS]
    names = {i: pl for i, pl in enumerate(mine)}
    out = []
    for c in short:
        k = kidx[id(c)]
        options = [(None, c["add"])] if open_spot else []
        options += [(d, add_value(k, d)) for d in cheap]
        drops = []
        for d, v in options:
            pw = None if d is None else names[d]
            keep = 0.0 if d is None else cost[d]
            drops.append({"player": None if d is None else {"id": pw.pid, "name": pw.name, "team": pw.team,
                                                            "positions": list(pw.positions), "injury": pw.injury},
                          "this_week": {"d_exp_points": round(v[0], 1)},
                          "ros_points": round(sum(v[1:]), 1), "combined_points": round(sum(v), 1),
                          "keep_value": {"this_week_lineup": round(0.0 if d is None else base[0] - drop_base[d][0], 1),
                                         "ros_lineup": round(0.0 if d is None else sum(
                                             base[i] - drop_base[d][i] for i in range(1, len(base))), 1)},
                          "reason": _drop_reason(pw, v, keep)})
        drops.sort(key=lambda x: -x["combined_points"])
        best = drops[0]
        info, pl = c["info"], c["week"]
        gm = [{"date": g.tip.date().isoformat(), "tip": g.tip.isoformat(timespec="minutes"), "opp": g.opp,
               "proj": BB._summ(M.fantasy(np.asarray(g.stats, float), b.scoring))} for g in pl.games]
        out.append({
            "player": {"id": c["pid"], "name": pl.name, "team": pl.team, "positions": list(pl.positions),
                       "injury": info.get("injury_status"), "injury_note": info.get("injury_body_part"),
                       "injury_info": pl.injury_info},
            "availability": {"state": "waivers" if c["why"] else "free_agent",
                             "active_from": c["act"].isoformat(timespec="minutes"), "reason": c["why"]},
            "trending_adds": trending.get(c["pid"]), "games_left": len(pl.games), "games": gm,
            "proj_per_game": round(float(np.mean([M.fantasy(np.asarray(g.stats, float), b.scoring).mean()
                                                  for g in pl.games])), 1) if pl.games else None,
            "add_alone": {"this_week": round(c["add"][0], 1), "ros": round(sum(c["add"][1:]), 1)},
            "this_week": {"drop": best["player"] and best["player"]["id"], **best["this_week"]},
            "ros": {"points": round(sum(c["add"][1:]), 1), "delta_vs_best_drop": best["ros_points"],
                    "weeks": [{"week": w, "games": len(x.games),
                               "points": round(float(np.sum([M.fantasy(np.asarray(g.stats, float), b.scoring).mean()
                                                            for g in x.games])), 1)} for w, x in zip(weeks, c["ros"])]},
            "value_points": best["combined_points"], "drops": drops})
    out.sort(key=lambda x: -x["value_points"])
    for i, x in enumerate(out):
        x["rank"] = i + 1
    return {**header(b), "baseline": {"exp_points": round(base[0], 1), "next_weeks": [round(v, 1) for v in base[1:]]},
            "candidates": out, "not_droppable": [], "open_roster_spot": open_spot,
            "considered": len(fa), "simulated": len(pool_fa),
            "rules": {"waiver_type": league.settings.get("waiver_type"),
                      "waiver_clear_days": clear, "nightly_run": "03:09 ET",
                      "note": ("Values are the change in your roster's expected best-lineup total (points), this week "
                               "and the next weeks, with no locks or lineup to set. Many best-ball leagues disable "
                               "waivers and trades; this view is for leagues that allow them. No FAAB prices.")},
            "freshness": {**b.freshness, "waivers_seconds": round(time.time() - t0, 2)}}


def _drop_reason(pw, v, cost) -> str:
    if pw is None:
        return "open roster spot: nobody has to go"
    c = "nothing" if cost < 0.05 else f"about {cost:.1f} points"
    return (f"{pw.name} is among the cheapest cuts for this add: the swap changes your expected best-lineup total by "
            f"{v[0]:+.1f} this week and {sum(v[1:]):+.1f} over the next {ROS_WEEKS} weeks; cutting him alone costs "
            f"{c} of expected best-lineup points over that stretch.")


def bb_players(b: FmtBundle, ros_proj, tx_drops: dict, trending: dict, top: int = 40, waivers: dict | None = None) -> dict:
    """/bestball/players: my roster's value (what each player adds to the expected best lineup, i.e. what cutting him
    costs) and the best free agents by what each would add."""
    w = waivers or bb_waivers(b, ros_proj, tx_drops, trending)
    pool = week_pool(b)
    out = BB.outlook(pool)
    cols = list(range(len(b.me)))
    base = float(pool.run(cols)[0].mean())
    mine = []
    for k, pl in enumerate(b.me):
        row = next(p for p in out["players"] if p["id"] == pl.pid)
        loss = base - float(pool.run([c for c in cols if c != k])[0].mean())
        mine.append({**row, "value_this_week": round(loss, 1)})
    mine.sort(key=lambda x: -x["value_this_week"])
    free = [{"player": c["player"], "add_this_week": c["add_alone"]["this_week"], "add_ros": c["add_alone"]["ros"],
             "games_left": c["games_left"], "availability": c["availability"]} for c in w["candidates"][:top]]
    return {**header(b), "period": period_of(b), "roster": mine, "free_agents": free,
            "note": "value_this_week = expected best-lineup points your roster loses this week without him."}


def bb_board(b: FmtBundle, ros_proj, limit: int = 150) -> dict:
    """/bestball/board: every projected player by expected points over this week and the next weeks, with value over a
    replacement player and a draft-round estimate. VALUES ONLY: there is no expert-rank source for basketball, so no
    ADP or consensus rank is shown. Replacement = the player ranked (teams x starting slots) by points."""
    inp, league = b.inputs, b.league
    rev = {a: p for p, a in inp.mapping.items()}
    owner = {s.player_id: t.name for t in league.teams.values() for s in t.roster}
    pts: dict = {}
    for proj, tag in ((b.proj, "week"), (ros_proj, "next")):
        if proj is None:
            continue
        fp = proj.fantasy(b.scoring)
        for aid, idx in proj.rows.groupby("athlete_id").indices.items():
            if aid not in rev:
                continue
            d = pts.setdefault(aid, {"week": 0.0, "next": 0.0, "games_week": 0, "games_next": 0})
            d[tag] += float(fp[idx].mean(1).sum())
            d["games_" + tag] += len(idx)
    rows = []
    for aid, d in pts.items():
        pid = rev[aid]
        info = inp.meta.get(pid) or {}
        st = b.sts.get(aid)
        rows.append({"id": pid, "name": info.get("full_name"), "team": cal.nba_team(info.get("team")),
                     "positions": list(info.get("fantasy_positions") or []), "injury": INJ.legacy_tag(st) or None,
                     "injury_info": INJ.player_injury(st), "points": round(d["week"] + d["next"], 1),
                     "points_this_week": round(d["week"], 1), "points_next_weeks": round(d["next"], 1),
                     "games": d["games_week"] + d["games_next"], "rostered_by": owner.get(pid)})
    rows.sort(key=lambda r: -r["points"])
    teams = len(league.teams)
    k = min(len(rows) - 1, teams * len(league.slots)) if rows else 0
    repl = rows[k]["points"] if rows else 0.0
    for i, r in enumerate(rows):
        r["rank"], r["value_over_replacement"] = i + 1, round(r["points"] - repl, 1)
        r["round"] = i // max(teams, 1) + 1
    return {**header(b), "replacement_points": repl, "horizon_weeks": 1 + (ROS_WEEKS if ros_proj is not None else 0),
            "players": rows[:limit],
            "note": ("Values only: points are the model's expected fantasy points over the horizon with the league's "
                     "scoring; there is no expert-ranking source for basketball, so no ADP or consensus rank. "
                     "Round = overall rank / teams (a snake-draft estimate).")}
