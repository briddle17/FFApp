"""NBA orchestration: load everything (Sleeper, calendar, hoopR, fitted model), project a Sleeper week, build both
rosters' WeekStates and produce the lock-in report / player tables. The pure pieces live in model.py, week.py and
lockin.py; this file is the only one that touches the network, and the API router caches its results.
"""
from __future__ import annotations

import datetime as dt
import time
from dataclasses import dataclass, field

import numpy as np
import pandas as pd
import requests

from .. import settings as app_settings
from . import calendar as cal
from . import data as D
from . import injuries as INJ
from . import locks as locks_mod
from . import model as M
from . import pointslog
from . import sleeper as sl
from . import waivers as WV
from . import week as W
from .lockin import advise, backward_induction
from .scoring import NbaScoring

SEASON = 2026                    # Sleeper season string of the live NBA season (2026-27)
MAX_WEEK = 25                    # regular season weeks; playoffs from week 22 in the user's league (informational)
N_SIM = 500
USER_LEAGUE_SCORING = {"pts": 0.5, "reb": 1.0, "ast": 1.0, "stl": 2.0, "blk": 2.0, "to": -1.0, "tpm": 0.5, "dd": 1.0,
                       "td": 2.0, "bonus_pt_40p": 2.0, "bonus_pt_50p": 2.0, "ff": -2.0, "tf": -2.0}
PRESETS = {
    # Only verified scoring: the user's league (checked against Sleeper's players_points). Add stock presets
    # only once their numbers are checked against a real league, not from memory.
    "League": USER_LEAGUE_SCORING,
}


def preset(name: str | None) -> NbaScoring:
    key = name if name in PRESETS else "League"
    s = sl.translate_scoring(PRESETS[key])
    s.name = key
    return s


_week_cache: dict = {}


def current(now: dt.datetime | None = None) -> dict:
    """{season, week, max_week} for the sport registry. Sleeper's /state/nba week (cached 10 minutes, short
    timeout: GET /api/sports must stay fast); the calendar's own week when Sleeper is unreachable."""
    import time
    hit = _week_cache.get("week")
    if hit and time.time() - hit[0] < 600:
        week = hit[1]
    else:
        try:
            week = int(requests.get(sl.BASE + "/state/nba", timeout=5).json().get("week") or 1)
            _week_cache["week"] = (time.time(), week)
        except Exception:
            week = max(1, cal.week_of(now or dt.datetime.now(dt.timezone.utc)))
    return {"season": SEASON, "week": week, "max_week": MAX_WEEK}


@dataclass
class Inputs:
    """Everything loaded once and shared by the week builds (hoopR frames, fitted model, schedule, Sleeper meta)."""
    box: pd.DataFrame
    sched: pd.DataFrame                      # hoopR schedule (model)
    calendar: cal.Schedule                   # ESPN per-team schedule (week structure, tipoffs)
    params: M.Params
    priors: dict
    meta: dict                               # Sleeper /players/nba
    mapping: dict                            # sleeper id -> ESPN athlete id
    loaded_at: float = 0.0
    timings: dict = field(default_factory=dict)
    names: dict = field(default_factory=dict)   # injuries.name_index: official-report names -> ESPN ids


def load_inputs(force: bool = False) -> Inputs:
    import time
    t = {}
    t0 = time.time()
    cur = D.current_season()
    box = D.load_player_box(range(D.FIRST_SEASON, cur + 1), force)
    sched = D.load_schedule([cur - 1, cur], force)
    t["data"] = time.time() - t0
    t0 = time.time()
    params, priors = M.load_fit(cur, force, box, sched)
    t["fit"] = time.time() - t0
    t0 = time.time()
    calendar = cal.load_schedule(SEASON, force)
    meta = sl.players_meta()
    mapping = D.match_sleeper_to_espn(box[box["season"] == cur], meta)
    t["sleeper_calendar_match"] = time.time() - t0
    return Inputs(box, sched, calendar, params, priors, meta, mapping, time.time(), t,
                  INJ.name_index(box[box["season"] == cur]))


def injury_statuses(inp: Inputs, report: INJ.Report | None, week: int | None, now: dt.datetime | None = None,
                    week_end: dt.date | None = None) -> dict:
    """{ESPN athlete id: status dict} (ffproj.nba.injuries.statuses): the ESPN feed and the official report over
    Sleeper's daily copy. `week_end` defaults to the last day of `week` (what makes an "Out" major)."""
    if week_end is None and week is not None:
        week_end = cal.week_range(week)[1]
    return INJ.statuses(inp.meta, inp.mapping, report, now or now_utc(), inp.calendar, week_end,
                        INJ.resolver(inp.names) if inp.names else None)


def injury_overrides(meta: dict, mapping: dict, report: INJ.Report | None = None, now: dt.datetime | None = None,
                     schedule=None, week_end: dt.date | None = None, resolve=None,
                     sts: dict | None = None) -> tuple[dict, dict]:
    """(p_play for every game, p_play for the first game only), keyed by ESPN athlete id. From the ESPN feed and the
    official NBA report when `report` has them, Sleeper's injury_status otherwise (see ffproj.nba.injuries and
    ffproj.nba.data.injury_p_play). Pass `sts` to reuse statuses already computed."""
    if sts is None:
        sts = INJ.statuses(meta, mapping, report, now, schedule, week_end, resolve)
    everything, first = {}, {}
    for aid, st in sts.items():
        if st["p_play"] is not None and not str(aid).startswith("name:"):
            (everything if st["all_games"] else first)[aid] = st["p_play"]
    return everything, first


def overlay_meta(meta: dict, mapping: dict, sts: dict) -> dict:
    """A copy of Sleeper's player dictionary whose injury_status / injury_body_part follow `sts` (so the waiver and
    lock-in code that reads them sees the fresh ESPN / official status). Players with no status are untouched."""
    rev = {a: p for p, a in mapping.items()}
    out = dict(meta)
    for aid, st in sts.items():
        pid = rev.get(aid)
        if pid in out and st["source"] != "sleeper":
            out[pid] = {**out[pid], "injury_status": INJ.legacy_tag(st) or None, "injury_body_part": st.get("body_part")}
    return out


def week_window(week: int) -> tuple[pd.Timestamp, pd.Timestamp]:
    lo, hi = cal.week_range(week)
    return pd.Timestamp(lo), pd.Timestamp(hi + dt.timedelta(days=1))


def project_week(inp: Inputs, week: int, n_sim: int = N_SIM, seed: int = 0, report: INJ.Report | None = None,
                 now: dt.datetime | None = None) -> M.Projection:
    """Samples for every player's games this week that have no box score yet (future, live, or finished but not in
    hoopR). Injury news is injected through the P(play) overrides (ESPN feed + official report when `report` is
    given, Sleeper's daily copy otherwise), and a minutes restriction read from the news caps his first games."""
    lo, hi = week_window(week)
    sts = injury_statuses(inp, report, week, now)
    allg, first = injury_overrides(inp.meta, inp.mapping, sts=sts)
    proj = M.project_games(lo, hi, inp.box, inp.sched, inp.params, inp.priors, n_sim, seed, allg, first)
    caps = {a: st["minutes_cap"] for a, st in sts.items() if st.get("minutes_cap") and st["key"] not in ("Out", "IR")}
    if caps:
        INJ.apply_minutes_caps(proj, caps)
    return proj


def now_utc() -> dt.datetime:
    """Wall clock (one place, so tests can freeze it)."""
    return dt.datetime.now(dt.timezone.utc)


def find_roster(league: sl.NbaLeague, username: str | None) -> str | None:
    for tid, t in league.teams.items():
        if username and t.owner.lower() == username.lower():
            return tid
    return None


def unmatched_players(league: sl.NbaLeague, inp: Inputs) -> dict:
    """Sleeper players the ESPN id match missed (newly signed, two-way, a spelling the name key misses): they have no
    box history and no projection. {"rostered": names on any roster of the league, "free_agents": names of active,
    unrostered players with a team}. Add the id to ffproj.nba.data.MANUAL_IDS to fix one."""
    rostered = {sp.player_id for t in league.teams.values() for sp in t.roster}
    miss = sorted({sp.name for t in league.teams.values() for sp in t.roster
                   if sp.player_id not in inp.mapping and not sp.ids.get("espn_id")
                   and sp.slot not in ("IR", "TAXI")})
    fa = [] if league.platform == "espn" else sorted({i["full_name"] for p, i in inp.meta.items()      # team-defence entries (ids like "ATL") are not players
                 if p not in rostered and i.get("active") and i.get("team") and p not in inp.mapping
                 and i.get("full_name") and i.get("position") != "DEF"})
    return {"rostered": miss, "free_agents": fa, "n_rostered": len(miss), "n_free_agents": len(fa)}


def saved_username() -> str | None:
    return app_settings.load().get("sleeper_username")


@dataclass
class WeekBundle:
    """One computation of a Sleeper week for one roster: both WeekStates, the advisor's answer and the samples
    behind it. /lockin, /matchup and /waivers all read the SAME bundle (the router caches it), so their numbers
    cannot disagree."""
    league: sl.NbaLeague
    week: int
    now: dt.datetime
    me: W.TeamWeek
    opp: W.TeamWeek
    results: W.Results
    adv: object                       # lockin.Advice
    samples: W.Samples
    proj: M.Projection
    policy: str
    freshness: dict
    advise_seconds: float = 0.0
    built_ts: float = field(default_factory=time.time)   # wall clock of the build

    def urgent(self, now: dt.datetime | None = None, window: float = 3600.0) -> bool:
        """Is a decision close? True when any game of either roster is live or unresolved (tipped off, no final box
        score yet) or tips off within `window` seconds, i.e. a lock deadline is near. The router then refuses to serve
        a stale bundle (api/routers/nba.py), so advice near a tipoff is never a quarter-hour old."""
        from .calendar import _aware
        limit = (now or now_utc()).timestamp() + window
        for team in (self.me, self.opp):
            for pw in team.players.values():
                for g in pw.games:
                    if g.status != "final" and _aware(g.tip).timestamp() <= limit:
                        return True
        return False


def build_bundle(league_id: str, inp: Inputs, roster: str | None = None, week: int | None = None,
                 now: dt.datetime | None = None, n_sim: int = N_SIM, policy: str = "rollout",
                 league: sl.NbaLeague | None = None, hints: dict | None = None,
                 proj: M.Projection | None = None, fetch=None, report: INJ.Report | None = None) -> WeekBundle:
    """Both rosters' week states and the advisor result for `roster` (default: the saved Sleeper username's
    roster) against this week's opponent. Raises ValueError for an unknown roster / no opponent."""
    import time
    now = now or now_utc()
    league = league or sl.load_league(league_id, week)
    week = league.week
    rid = roster or find_roster(league, saved_username())
    if rid is None or rid not in league.teams:
        raise ValueError("no roster: pass roster=<roster_id> or save your Sleeper username in settings")
    mine = next((m for m in league.matchups if m.team_id == rid), None)
    if mine is None or mine.opponent_id is None:
        raise ValueError(f"roster {rid} has no opponent in week {week}")
    opp_m = next(m for m in league.matchups if m.team_id == mine.opponent_id)
    if hints is None:
        try:
            hints = sl.lock_hints(league_id, week)
        except Exception:
            hints = None
    substituted = None if hints is None else hints["substituted"]
    games = inp.calendar.week_games(week)
    kw = {} if fetch is None else {"fetch": fetch}
    results = W.load_results(inp.box, games, now, league.scoring, **kw)
    proj = proj or project_week(inp, week, n_sim, report=report, now=now)
    samples = W.Samples(proj, league.scoring)
    manual = locks_mod.load_locks(week)
    try:     # read-only: the background poller (ffproj.nba.pointsjob) is the log's only writer, so opening the page
        snaplog = pointslog.load(week)   # on several devices cannot add rows
    except OSError:
        snaplog = None
    me = W.build_team_week(league.teams[rid], mine, league, week, now, inp.calendar, results, samples, inp.mapping,
                           substituted, manual, samples.n, snaplog)
    opp = W.build_team_week(league.teams[mine.opponent_id], opp_m, league, week, now, inp.calendar, results, samples,
                            inp.mapping, substituted, None, samples.n, snaplog)
    if substituted is None:
        results.warnings.append("lock hints (Sleeper GraphQL) unavailable")
    sts = injury_statuses(inp, report, week, now)
    for tw in (me, opp):                           # chips follow the fresh status, not Sleeper's daily copy
        for pw in tw.players.values():
            st = sts.get(pw.aid)
            if st is not None and st["source"] != "sleeper":
                pw.injury = INJ.legacy_tag(st) or None
            pw.injury_info = INJ.player_injury(st)
    unm = unmatched_players(league, inp)
    if unm["rostered"]:
        results.warnings.append(f"{unm['n_rostered']} rostered player(s) could not be matched to an ESPN player "
                                f"(no projection): {', '.join(unm['rostered'])}")
    fresh = {"box_through": str(inp.box["game_date"].max().date()), "model_fitted_on": inp.params.fitted_on,
             "n_sim": samples.n, "loaded_seconds": {k: round(v, 2) for k, v in inp.timings.items()},
             "injury_updated_at": None if report is None else report.updated_at,
             "injury_stale": None if report is None else report.stale,
             "unmatched": unm}
    t0 = time.time()
    adv = advise(me.state, opp.state, policy=policy, names={pw.pid: pw.name for pw in me.players.values()})
    return WeekBundle(league, week, now, me, opp, results, adv, samples, proj, policy, fresh, time.time() - t0)


def build_lockin(league_id: str, inp: Inputs, roster: str | None = None, week: int | None = None,
                 now: dt.datetime | None = None, n_sim: int = N_SIM, policy: str = "rollout",
                 league: sl.NbaLeague | None = None, hints: dict | None = None,
                 proj: M.Projection | None = None, fetch=None, report: INJ.Report | None = None) -> dict:
    """The full advisor report (see `build_bundle`)."""
    return lockin_from(build_bundle(league_id, inp, roster, week, now, n_sim, policy, league, hints, proj, fetch,
                                    report))


def lockin_from(b: WeekBundle) -> dict:
    rep = W.lockin_report(b.league, b.me, b.opp, b.week, b.now, b.results, b.freshness, b.policy, b.adv)
    rep["freshness"]["advise_seconds"] = round(b.advise_seconds, 2)
    return rep


# ------------------------------------------------------------------------------------ projections / players

def player_table(inp: Inputs, proj: M.Projection, scoring: NbaScoring, week: int,
                 report: INJ.Report | None = None, now: dt.datetime | None = None) -> pd.DataFrame:
    """One row per Sleeper player with a projected game this week, in the column names of the NFL PlayerRow where
    they apply (null otherwise). `proj` = mean fantasy points of ONE game, averaged over his games not yet
    played; `ev_lock` = what a starter slot is worth to an optimal locker (backward induction over those games);
    p10 / p50 / p90 = quantiles of a single game pooled over those games. `injury` stays the short status code the
    web tables read; `injury_info` is the full object (ffproj.nba.injuries.player_injury) from the ESPN feed and
    official report, Sleeper's daily copy where they have nothing."""
    fp = proj.fantasy(scoring)
    rows = proj.rows
    rev = {a: s for s, a in inp.mapping.items()}
    sts = injury_statuses(inp, report, week, now)
    out = []
    for aid, idx in rows.groupby("athlete_id").indices.items():
        pid = rev.get(aid)
        if pid is None:
            continue
        info = inp.meta.get(pid) or {}
        idx = sorted(idx, key=lambda i: rows["tipoff"].iloc[i])
        x = fp[idx]
        first = rows.iloc[idx[0]]
        out.append({"player_id": pid, "name": info.get("full_name") or first["name"],
                    "position": info.get("position") or first["pos"], "team": cal.nba_team(info.get("team")) or first["team"],
                    "opp": first["opp"], "game_id": first["game_id"],
                    "headshot": f"https://a.espncdn.com/i/headshots/nba/players/full/{aid}.png",
                    "proj": float(x.mean()), "actual": None, "p10": float(np.quantile(x, 0.1)),
                    "p50": float(np.quantile(x, 0.5)), "p90": float(np.quantile(x, 0.9)), "locked": False,
                    "injury": INJ.legacy_tag(sts.get(aid)), "injury_info": INJ.player_injury(sts.get(aid)),
                    "p_play": float(rows["p_play"].iloc[idx].mean()),
                    "games": len(idx), "ev_lock": float(backward_induction(list(x))[0]),
                    "min": float(proj.samples[idx][..., M.S_IDX["min"]].mean()),
                    "low_data": False, "team_implied": None, "game_total": None})
    return pd.DataFrame(out).sort_values("proj", ascending=False).reset_index(drop=True) if out else pd.DataFrame(out)


def game_log(inp: Inputs, pid: str, scoring: NbaScoring, n: int = 15) -> list[dict]:
    """The player's last `n` played games (hoopR box) with fantasy points under `scoring`."""
    aid = inp.mapping.get(pid)
    if not aid:
        return []
    b = inp.box[(inp.box["athlete_id"] == aid) & inp.box["played"] & (inp.box["season_type"] == 2)]
    b = b.sort_values("game_date_time").tail(n)
    if b.empty:
        return []
    stats = pd.DataFrame({"pts": b["points"], "reb": b["rebounds"], "ast": b["assists"], "stl": b["steals"],
                          "blk": b["blocks"], "tov": b["turnovers"], "tpm": b["three_point_field_goals_made"]}
                         ).fillna(0).astype(float)
    from .scoring import score_line
    fp = score_line(stats, scoring)
    return [{"season": int(r.season), "week": cal.week_of(r.game_date.date()) if r.season == D.current_season() else None,
             "date": str(r.game_date.date()), "team": cal.nba_team(r.team_abbreviation), "opp": None,
             "points": float(p), "minutes": float(r.minutes), "pts": float(r.points), "reb": float(r.rebounds),
             "ast": float(r.assists), "stl": float(r.steals), "blk": float(r.blocks), "tov": float(r.turnovers),
             "tpm": float(r.three_point_field_goals_made)} for r, p in zip(b.itertuples(), fp)]


# ------------------------------------------------------------------------------------------------- waivers

ROS_SIMS = 200


def project_ros(inp: Inputs, week: int, weeks: int = WV.ROS_WEEKS, n_sim: int = ROS_SIMS,
                report: INJ.Report | None = None) -> M.Projection | None:
    """Samples for every game of the NEXT `weeks` weeks (rest-of-season value). Only major injuries carry over
    (Out-for-the-week statuses are about the next game, not three weeks out); "major" here means a return date after
    the end of next week."""
    sts = injury_statuses(inp, report, None, None, cal.week_range(week + 1)[1])
    allg, _ = injury_overrides(inp.meta, inp.mapping, sts=sts)
    lo, hi = week_window(week + 1)[0], week_window(week + weeks)[1]
    try:
        return M.project_games(lo, hi, inp.box, inp.sched, inp.params, inp.priors, n_sim, 1, allg, {})
    except ValueError:
        return None


def drop_times(league_id: str, week: int) -> dict:
    """{sleeper id: naive ET datetime of the league's latest drop of him} from this and last week's transactions."""
    try:
        raw = sl.last_drops(sl.transactions(league_id, [w for w in (week - 1, week) if w >= 1]))
    except Exception:
        return {}
    return {pid: cal.to_eastern(dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc)).replace(tzinfo=None)
            for pid, ms in raw.items()}


def build_waivers(b: WeekBundle, inp: Inputs, ros_proj: M.Projection | None, tx_drops: dict, trending: dict,
                  report: INJ.Report | None = None) -> dict:
    """The /waivers payload for a WeekBundle (see ffproj.nba.waivers)."""
    import time
    t0 = time.time()
    league = b.league
    rostered = {s.player_id for t in league.teams.values() for s in t.roster}
    ros = WV.weekly_ev(ros_proj, league.scoring, lambda t: cal.week_of(t.date())) if ros_proj is not None else {}
    clear = int(league.settings.get("waiver_clear_days") or 0)
    meta = overlay_meta(inp.meta, inp.mapping, injury_statuses(inp, report, b.week, b.now))
    res = WV.evaluate(b, meta, inp.mapping, inp.calendar, rostered, lambda t: cal.week_of(t.date()), ros,
                      tx_drops, trending, clear)
    sts = injury_statuses(inp, report, b.week, b.now)
    inv = {pid: aid for pid, aid in inp.mapping.items()}
    for c in res.get("candidates", []):          # plain-word status and news for the candidate (None = healthy)
        c["player"]["injury_info"] = INJ.player_injury(sts.get(inv.get(c["player"]["id"])))
    mine = league.teams[b.me.team_id]
    warn = list(b.me.warnings)
    if ros_proj is None:
        warn.append("no games scheduled in the next weeks: rest-of-season value is zero")
    return {"league": league.name, "season": league.season, "week": b.week,
            "now": cal.to_eastern(b.now).replace(tzinfo=None).isoformat(timespec="minutes"),
            "me": {"roster_id": b.me.team_id, "name": b.me.name, "waiver_position": mine.waiver_position,
                   "claim_priority": f"{mine.waiver_position} of {len(league.teams)} (1 = first claim)"
                   if mine.waiver_position else None},
            "rules": {"waiver_type": league.settings.get("waiver_type"),
                      "daily_waivers": bool(league.settings.get("daily_waivers")),
                      "waiver_clear_days": clear, "waiver_after_game_start": bool(league.settings.get("waiver_after_game_start")),
                      "nightly_run": "03:09 ET",
                      "waiver_type_note": ("Sleeper does not document waiver_type (docs.sleeper.com lists no values). Its "
                                           "transactions doc says a FAAB claim carries settings.waiver_bid; this league's "
                                           "waiver transactions carry only settings.seq, so it behaves as a priority "
                                           "(rolling) system, claim order = waiver_position; 0 = rolling, 1 = reverse "
                                           "standings, 2 = FAAB is the commonly reported mapping, unverified."),
                      "faab": None,
                      "note": ("Free agents are added instantly until their team's game tips off; after that, and for "
                               "players dropped in the last waiver_clear_days days, a claim runs at the next 3:09 am "
                               "ET waiver run and only later games count. FAAB prices are not estimated (no validated "
                               "price model for basketball yet).")},
            **res, "warnings": warn, "unmatched": b.freshness.get("unmatched"),
            "injury_updated_at": None if report is None else report.updated_at,
            "freshness": {**b.freshness, "waivers_seconds": round(time.time() - t0, 2),
                          "ros_sims": None if ros_proj is None else len(ros_proj.samples[0]) if len(ros_proj.samples) else 0}}
