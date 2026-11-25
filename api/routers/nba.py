"""Basketball endpoints, mounted at /api/nba. Response shapes for projections / players mirror the NFL router's so
the existing web pages work (fields that do not apply are null); the lock-in advisor is new (docs/NBA_API.md)."""
from __future__ import annotations

import datetime as dt
import time

import numpy as np
import pandas as pd
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from ffproj import settings
from ffproj.nba import calendar as cal
from ffproj.nba import catservice as CS
from ffproj.nba import data as D
from ffproj.nba import espnleague as ESPN
from ffproj.nba import fmtservice as FS
from ffproj.nba import formats as FM
from ffproj.nba import injuries as INJ
from ffproj.nba import locks as locks_mod
from ffproj.nba import model as M
from ffproj.nba import pointsservice as PS
from ffproj.nba import service as S
from ffproj.nba import sleeper as sl
from ffproj.nba.matchup import matchup_report
from ffproj.sports import SPORTS

from .. import state

router = APIRouter(prefix="/api/nba")
SPORT = SPORTS["nba"]

# The NFL PlayerRow columns the web tables read; basketball fills the ones that apply and nulls the rest.
NFL_NULL = ["expert_rank", "model_proj", "team_implied", "game_total", "pass_att", "pass_cmp", "pass_yds", "pass_td",
            "pass_int", "rush_att", "rush_yds", "rush_td", "targets", "rec", "rec_yds", "rec_td", "fg_made",
            "pat_made", "dst_sacks", "dst_int", "dst_fum_rec", "points_allowed", "tshare", "cshare", "qshare"]
PLAYER_COLS = ["player_id", "name", "position", "team", "opp", "game_id", "headshot", "proj", "actual", "p10", "p50",
               "p90", "locked", "injury", "injury_info", "p_play", "low_data", "games", "ev_lock", "min"] + NFL_NULL


def _when(season: int | None, week: int | None) -> tuple[int, int]:
    cur = SPORT.current()
    return int(season or cur["season"]), int(week or cur["week"])


def _entry(key: str) -> dict:
    for x in settings.load()["leagues"]:
        if settings.league_key(x) == key:
            if x.get("sport", "nfl") != "nba":
                raise HTTPException(404, f"league {key} is not a basketball league")
            return x
    raise HTTPException(404, f"league {key} is not saved")


def _inputs() -> S.Inputs:
    try:
        return state.cached(("pool", "nba", "inputs"), 900, S.load_inputs, stale_for=6 * 3600)
    except Exception as err:
        raise HTTPException(502, f"could not load NBA data: {err}")


def _report() -> INJ.Report:
    """The injury sources (ESPN feed + official NBA report). Reads / refreshes the disk caches on their own TTL
    (12 min, 4 min near a tipoff), so this is cheap on every request; it never raises: with nothing at all the
    Report is empty and the model uses Sleeper's daily copy."""
    inp = _inputs()
    return state.cached(("pool", "nba", "injuries"), 60, lambda: INJ.load(S.now_utc(), inp.calendar))


def _injury_meta(rep: INJ.Report) -> dict:
    """The freshness fields every NBA response carries."""
    return {"injury_updated_at": rep.updated_at, "injury_stale": rep.stale,
            "injury_notes": ([rep.error] if rep.error else []) + list(rep.notes)}


def _sleeper_only(key: str) -> dict:
    """Lock-in is a Sleeper game mode (ESPN lineups lock per game or per week and nothing is chosen by the app), so the
    lock-in endpoints refuse an ESPN league with a plain 400."""
    e = _entry(key)
    if e["platform"] != "sleeper":
        raise HTTPException(400, "lock-in applies to Sleeper leagues only: an ESPN league has no lock-in. Use the "
                                 "/cats, /bestball or /points endpoints (docs/NBA_API.md, ESPN leagues)")
    return e


def _espn_league(e: dict, week: int) -> sl.NbaLeague:
    inp = _inputs()
    lg = ESPN.load_league(e, week, inp)
    try:
        lg.free_agents = ESPN.load_free_agents(e, inp)
    except ESPN.EspnError as err:        # keep the league: waivers fall back to the Sleeper player pool
        lg.settings["free_agents_error"] = str(err)
    return lg


def _league(key: str, week: int, ttl: float = 300) -> sl.NbaLeague:
    e = _entry(key)
    load = (lambda: _espn_league(e, week)) if e["platform"] == "espn" else (lambda: sl.load_league(e["league_id"], week))
    try:
        return state.cached(("league", "nba", key, week), ttl, load)
    except Exception as err:
        raise HTTPException(502, f"could not sync {e.get('name', key)}: {err}")


def _scoring(scoring: str | None, league: str | None, week: int):
    if league:
        lg = _league(league, week)
        return lg.scoring, lg.name
    s = S.preset(scoring)
    return s, s.name


def _projection(week: int, n_sim: int = S.N_SIM) -> M.Projection | None:
    """Samples for the week's unplayed games, or None when every game of the week already has a box score."""
    inp, rep = _inputs(), _report()

    def build():
        try:
            return S.project_week(inp, week, n_sim, report=rep)
        except ValueError:
            return None
    # The injury stamp is in the key: new injury news means a fresh projection, never a stale one.
    return state.cached(("proj", "nba", week, n_sim, rep.stamp), 900, build, stale_for=3600)


def _table(week: int, scoring, name: str) -> pd.DataFrame:
    proj = _projection(week)
    if proj is None:
        return pd.DataFrame(columns=PLAYER_COLS)
    key = hash(tuple(sorted((k, v) for k, v in vars(scoring).items() if isinstance(v, float))))
    rep = _report()
    df = state.cached(("proj", "nba", "table", week, key, rep.stamp), 900,
                      lambda: S.player_table(_inputs(), proj, scoring, week, rep))
    for c in PLAYER_COLS:
        if c not in df:
            df[c] = None
    return df


# ---------------------------------------------------------------------------- projections & players

@router.get("/projections")
def projections(season: int | None = None, week: int | None = None, scoring: str | None = None,
                league: str | None = None):
    season, week = _when(season, week)
    sc, name = _scoring(scoring, league, week)
    return {"season": season, "week": week, "scoring": name, **_injury_meta(_report()),
            "players": state.records(_table(week, sc, name), PLAYER_COLS)}


@router.get("/players/{player_id}")
def player(player_id: str, season: int | None = None, week: int | None = None, scoring: str | None = None,
           league: str | None = None):
    season, week = _when(season, week)
    sc, name = _scoring(scoring, league, week)
    t = _table(week, sc, name)
    row = t[t.player_id == player_id]
    if row.empty:
        raise HTTPException(404, "player not in this week's projections")
    inp, proj = _inputs(), _projection(week)
    aid = inp.mapping.get(player_id)
    ix = [i for i in range(len(proj.rows)) if proj.rows["athlete_id"].iloc[i] == aid]
    fp = proj.fantasy(sc)
    upcoming = [{"game_id": proj.rows["game_id"].iloc[i], "tipoff": str(proj.rows["tipoff"].iloc[i]),
                 "opp": proj.rows["opp"].iloc[i], "home": bool(proj.rows["home"].iloc[i]),
                 "p_play": float(proj.rows["p_play"].iloc[i]), "mean": float(fp[i].mean()),
                 "p10": float(np.quantile(fp[i], 0.1)), "p90": float(np.quantile(fp[i], 0.9)),
                 "events": {k: float(v) for k, v in M.event_probs(proj.samples[i]).items()}} for i in ix]
    r = row.iloc[0]
    nulls = {k: None for k in ("targets", "rush_att", "pass_att")}
    breakdown = {"team": {"implied": None, "game_total": None},
                 "role": {"target_share": None, "carry_share": None, "pass_share": None, "p_play": r["p_play"]},
                 "volume": nulls, "efficiency": {k: None for k in (
                     "catch_rate", "yards_per_target", "yards_per_carry", "yards_per_attempt", "rec_td_per_target",
                     "rush_td_per_carry", "pass_td_rate")}}
    nfl_keys = ["pass_att", "pass_yds", "pass_td", "pass_int", "rush_att", "rush_yds", "rush_td", "targets", "rec",
                "rec_yds", "rec_td"]
    log = [{**g, **{k: None for k in nfl_keys}} for g in S.game_log(inp, player_id, sc)]
    return {"season": season, "week": week, "scoring": name, **_injury_meta(_report()),
            "player": state.records(row, PLAYER_COLS)[0],
            "breakdown": breakdown, "game_log": state.clean(log),
            "nba": state.clean({"upcoming": upcoming, "ev_lock": r["ev_lock"], "games": r["games"]})}


@router.get("/players/{player_id}/history")
def player_history(player_id: str, season: int | None = None, week: int | None = None, scoring: str | None = None,
                   league: str | None = None):
    """No projection snapshots are kept for basketball yet: an empty history."""
    season, week = _when(season, week)
    return {"season": season, "week": week, "points": []}


# ---------------------------------------------------------------------------- leagues

@router.get("/leagues/lookup")
def lookup(username: str, season: int | None = None):
    season, _ = _when(season, None)
    try:
        user = sl._get(f"/user/{username}")
        if not user:
            raise ValueError(f"Sleeper user '{username}' not found")
        found = sl._get(f"/user/{user['user_id']}/leagues/nba/{season}") or []
    except ValueError as err:
        raise HTTPException(404, str(err))
    saved = {settings.league_key(x) for x in settings.load()["leagues"]}
    return [{"league_id": f["league_id"], "name": f["name"], "platform": "sleeper",
             "saved": f"sleeper:{f['league_id']}" in saved} for f in found]


class EspnLookupBody(BaseModel):
    league_id: str
    espn_s2: str | None = None
    swid: str | None = None


@router.post("/leagues/espn-lookup")
def espn_lookup_post(body: EspnLookupBody):
    """Same as the GET below, but the cookies travel in the body: a query string ends up in the server's access log,
    and the cookies are a login. The web app uses this one."""
    return espn_lookup(body.league_id, body.espn_s2, body.swid)


@router.get("/leagues/espn-lookup")
def espn_lookup(league_id: str, espn_s2: str | None = None, swid: str | None = None):
    """Look an ESPN basketball league up before saving it: name, scoring type, the format the app detected (and why)
    and the teams, so the caller can pick `team_id` (the owner's team). Public leagues need only the id; a private one
    also the espn_s2 and SWID cookies (used for this call only; saving the league stores them like football)."""
    entry = {"league_id": league_id, "espn_s2": espn_s2, "swid": swid}
    try:
        out = ESPN.summary(entry)
    except ESPN.EspnError as err:
        raise HTTPException(404 if "no ESPN" in str(err) else 403 if "private" in str(err) else 502, str(err))
    saved = {settings.league_key(x) for x in settings.load()["leagues"]}
    return {**out, "saved": f"espn:{league_id}" in saved}


class TeamBody(BaseModel):
    team_id: str | None = None


@router.put("/leagues/{key}/team")
def set_my_team(key: str, body: TeamBody):
    """Save which team is the owner's (an ESPN public league cannot tell us; a private one is found by its SWID)."""
    _entry(key)
    d = settings.load()
    for x in d["leagues"]:
        if settings.league_key(x) == key:
            x.pop("team_id", None)
            if body.team_id:
                x["team_id"] = str(body.team_id)
    settings.save(d)
    state.clear("league")
    return {"key": key, "team_id": body.team_id}


@router.get("/leagues/{key}")
def league(key: str, season: int | None = None, week: int | None = None):
    """The league this week: standings and each matchup's current score."""
    season, week = _when(season, week)
    lg = _league(key, week)
    mine = lg.my_team_id or S.find_roster(lg, settings.load().get("sleeper_username"))
    teams = [{"team_id": t.team_id, "name": t.name, "owner": t.owner, "wins": t.wins, "losses": t.losses,
              "ties": t.ties, "points_for": round(t.points_for, 1)} for t in sl.standings(lg)]
    pts = {m.team_id: m for m in lg.matchups}
    pairs = []
    for m in lg.matchups:
        if m.opponent_id and m.team_id < m.opponent_id:
            o = pts[m.opponent_id]
            pairs.append({"a": {"team_id": m.team_id, "name": lg.teams[m.team_id].name, "points": m.points},
                          "b": {"team_id": o.team_id, "name": lg.teams[o.team_id].name, "points": o.points},
                          "is_mine": mine in (m.team_id, o.team_id)})
    pairs.sort(key=lambda x: not x["is_mine"])
    return {"key": key, "name": lg.name, "platform": lg.platform, "season": season, "week": week,
            "scoring": lg.scoring.name, "unmapped": lg.scoring.unmapped, "lineup_slots": lg.slots,
            "my_team_id": mine, "teams": teams, "matchups": pairs,
            "format": FS.resolve_format(lg, _entry(key))}


# ---------------------------------------------------------------------------- lock-in advisor

URGENT_MAX_AGE = 180.0     # seconds: the oldest a bundle may be when a game is live or a tipoff is within an hour


def _stale_ok(b: S.WeekBundle, age: float) -> bool:
    """A stale bundle (past its 2 minute ttl) may be served while it rebuilds only when no decision is close."""
    return age <= URGENT_MAX_AGE or not b.urgent(S.now_utc())


def _aged(b: S.WeekBundle, rep: dict) -> dict:
    """The report plus how old its numbers are (the bundle is cached, so this is computed per response)."""
    age = round(time.time() - b.built_ts, 1)
    return {**rep, "freshness": {**rep.get("freshness", {}), "built_at": dt.datetime.fromtimestamp(
        b.built_ts, dt.timezone.utc).isoformat(), "age_seconds": age, "stale": age > 120}}


def _bundle(league: str, roster: str | None, week: int, sims: int, policy: str, fresh: bool = False) -> S.WeekBundle:
    """The week computed once per (league, roster, week, sims, policy): /lockin, /matchup and /waivers all read this
    same object, so their numbers agree (cached 2 minutes; a recorded lock changes the key)."""
    e = _sleeper_only(league)
    rep = _report()

    def build():
        inp = _inputs()
        lg = _league(league, week, ttl=0 if fresh else 120)   # inside: a background rebuild must re-sync Sleeper too
        try:
            return S.build_bundle(e["league_id"], inp, roster, week, n_sim=sims, policy=policy, league=lg, report=rep)
        except ValueError as err:
            raise HTTPException(400, str(err))
    key = ("league", "nba", "bundle", league, roster, week, sims, policy, len(locks_mod.load_locks(week)), rep.stamp)
    if fresh and state.fresh_ok(("nba", "fresh", league)):   # Refresh taps: one forced rebuild per 30 s per league
        state.clear(("league", "nba"))
    else:
        fresh = False
    return state.cached(key, 120, build, stale_for=900, stale_ok=_stale_ok)


def _with_injury(d: dict, b: S.WeekBundle) -> dict:
    """Add the injury-news freshness (from the bundle's own freshness block) to a response."""
    f = b.freshness
    d["injury_updated_at"], d["injury_stale"], d["unmatched"] = (f.get("injury_updated_at"), f.get("injury_stale"),
                                                                 f.get("unmatched"))
    return d


def _memo(b: S.WeekBundle, name: str, fn):
    """Render a bundle's JSON once (the bundle itself is cached by `_bundle`)."""
    out = b.__dict__.setdefault("_json", {})
    if name not in out:
        out[name] = fn()
    return out[name]


@router.get("/lockin")
def lockin(league: str, roster: str | None = None, week: int | None = None, sims: int = Query(S.N_SIM, ge=100, le=2000),
           policy: str = Query("rollout", pattern="^(rollout|ev|never|first)$"), fresh: bool = False):
    """Lock-in advice for `roster` (default: the roster of the saved Sleeper username) against this week's
    opponent: P(win), per-slot lock state, LOCK/WAIT calls with the numbers behind them, the recommended lineup for
    the next game day, upcoming games per player, and warnings about everything that was inferred or missing."""
    _, week = _when(None, week)
    b = _bundle(league, roster, week, sims, policy, fresh)
    return _aged(b, _memo(b, "lockin", lambda: _with_injury(state.clean(S.lockin_from(b)), b)))


@router.get("/matchup")
def matchup(league: str, roster: str | None = None, week: int | None = None,
            sims: int = Query(S.N_SIM, ge=100, le=2000), fresh: bool = False):
    """Both teams of this week's matchup side by side: slot states, banked scores, remaining games, week-total
    distributions, P(win) (the same number as /lockin's headline) and a by-day timeline."""
    _, week = _when(None, week)
    b = _bundle(league, roster, week, sims, "rollout", fresh)
    return _aged(b, _memo(b, "matchup", lambda: _with_injury(state.clean(matchup_report(b)), b)))


@router.get("/waivers")
def waivers(league: str, roster: str | None = None, week: int | None = None,
            sims: int = Query(S.N_SIM, ge=100, le=2000), fresh: bool = False):
    """Free agents ranked for this roster: this-week change in P(win) / expected points and a points-only
    rest-of-season value, with the three cheapest drops for each (docs/NBA_API.md). No FAAB prices."""
    e = _sleeper_only(league)
    _, week = _when(None, week)
    b = _bundle(league, roster, week, sims, "rollout", fresh)
    inp = _inputs()

    def build():
        rep = _report()
        ros = state.cached(("proj", "nba", "ros", week, rep.stamp), 900, lambda: S.project_ros(inp, week, report=rep))
        drops = state.cached(("league", "nba", "drops", league, week), 300, lambda: S.drop_times(e["league_id"], week))
        trend = state.cached(("league", "nba", "trending"), 300, sl.trending_adds)
        return state.clean(S.build_waivers(b, inp, ros, drops, trend, rep))
    return _aged(b, _memo(b, "waivers", build))


class LockIn(BaseModel):
    league: str
    player_id: str
    game_date: str                 # YYYY-MM-DD, US Eastern date of the game being locked
    week: int | None = None
    points: float | None = None    # defaults to the box score scored with the league scoring
    roster: str | None = None


@router.post("/lockin/lock")
def record_lock(body: LockIn):
    """Record a lock you made in Sleeper (it does not expose them). The slot is the player's current starting slot,
    stored as "<slot>:<index>" so the two UTIL slots stay distinct."""
    _sleeper_only(body.league)
    _, week = _when(None, body.week)
    lg = _league(body.league, week)
    rid = body.roster or S.find_roster(lg, S.saved_username())
    mine = next((m for m in lg.matchups if m.team_id == rid), None)
    if mine is None or body.player_id not in mine.starters:
        raise HTTPException(400, "that player is not in a starting slot of this roster this week")
    idx = mine.starters.index(body.player_id)
    pts = body.points
    if pts is None:
        inp = _inputs()
        rows = [g for g in S.game_log(inp, body.player_id, lg.scoring, 40) if g["date"] == body.game_date]
        if not rows:
            raise HTTPException(400, "no box score for that player and date yet: pass points explicitly")
        pts = rows[0]["points"]
    try:
        row = locks_mod.record_lock(week, f"{lg.slots[idx]}:{idx}", body.player_id, body.game_date, pts)
    except ValueError as err:
        raise HTTPException(409, str(err))
    state.clear("league")
    return {"ok": True, "lock": row}


@router.delete("/lockin/lock")
def undo_lock(league: str, player_id: str, game_date: str | None = None, week: int | None = None):
    """Undo a lock recorded by mistake (the "I already locked this" button). Removes this week's recorded lock for
    `player_id` (and `game_date` when given); the slot is advised on again from the next read. 404 when there is no
    such recorded lock: inferred locks are not stored, so there is nothing to undo for them. The response carries the
    removed row so the web app can offer "undo the undo"."""
    _sleeper_only(league)
    _, week = _when(None, week)
    gone = locks_mod.remove_lock(week, player_id=player_id, game_date=game_date)
    if not gone:
        raise HTTPException(404, "no recorded lock for that player this week")
    state.clear("league")
    return {"ok": True, "removed": gone}


@router.get("/lockin/locks")
def list_locks(week: int | None = None):
    _, week = _when(None, week)
    return {"week": week, "locks": locks_mod.load_locks(week)}


# ---------------------------------------------------------------------------- formats (best ball, categories)

@router.get("/formats")
def formats():
    """The formats the app can run and the category sets, for the league format chip and the page builders."""
    return {"formats": [{"id": f, "label": FM.LABELS[f]} for f in FM.FORMATS], "periods": list(FM.PERIODS),
            "category_sets": {k: FM.category_defs(v) for k, v in FM.CATEGORY_SETS.items()},
            "categories": FM.category_defs(list(FM.CATEGORY_INFO))}


class FormatBody(BaseModel):
    format: str | None = None           # "lockin" | "bestball" | "categories"; null / "auto" clears the override
    categories: str | list[str] | None = None
    period: str | None = None           # "week" | "day" (best ball)


@router.get("/leagues/{key}/format")
def league_format(key: str):
    """The league's format as the app will route it (a saved override wins over Sleeper's settings) and why."""
    e = _entry(key)
    lg = _league(key, _when(None, None)[1])
    return {"key": key, **FS.resolve_format(lg, e),
            "override": {k: e.get(k) for k in ("format", "categories", "period") if e.get(k) is not None},
            "detected": lg.format}


@router.put("/leagues/{key}/format")
def set_league_format(key: str, body: FormatBody):
    """Save (or clear) the format override on the league entry. Sleeper's NBA leagues are all lock-in today, so a best
    ball or categories league must be told here (docs/NBA_API.md "Formats")."""
    _entry(key)
    if body.format not in (None, "auto", *FM.FORMATS):
        raise HTTPException(400, f"format must be one of {', '.join(FM.FORMATS)} (or null)")
    if body.period not in (None, *FM.PERIODS):
        raise HTTPException(400, "period must be week or day")
    if body.categories:
        keys, bad = FM.normalize_categories(body.categories)
        if bad or not keys:
            raise HTTPException(400, f"unsupported categories: {', '.join(bad) or 'none usable'}")
    d = settings.load()
    for x in d["leagues"]:
        if settings.league_key(x) == key:
            for k in ("format", "categories", "period"):
                x.pop(k, None)
            if body.format not in (None, "auto"):
                x["format"] = body.format
                if body.categories:
                    x["categories"] = body.categories
                if body.period:
                    x["period"] = body.period
    settings.save(d)
    state.clear("league")
    return league_format(key)


def _fmt_bundle(league: str, roster: str | None, week: int, sims: int, need_opp: bool, fresh: bool = False):
    """The week's stat lines for a roster (best ball and categories), cached like `_bundle`."""
    e = _entry(league)
    rep = _report()

    def build():
        inp = _inputs()
        lg = _league(league, week, ttl=0 if fresh else 120)
        try:
            return FS.build_bundle(e["league_id"], inp, roster, week, n_sim=sims, league=lg, report=rep, entry=e,
                                   need_opp=need_opp)
        except ValueError as err:
            raise HTTPException(400, str(err))
    key = ("league", "nba", "fmtbundle", league, roster, week, sims, need_opp, e.get("format"), str(e.get("categories")),
           e.get("period"), rep.stamp)
    if fresh and state.fresh_ok(("nba", "fresh", league)):
        state.clear(("league", "nba"))
    return state.cached(key, 120, build, stale_for=900, stale_ok=_stale_ok)


def _mismatch(b, want: str, out: dict) -> dict:
    """Say so when a what-if is run on a league that plays another format."""
    if b.fmt["format"] != want:
        out = {**out, "notes": [*(out.get("notes") or []), f"this league is {b.fmt['label'].lower()}: these numbers "
                                f"are a what-if for the {FM.LABELS[want].lower()} format"]}
    return out


def _ros(week: int):
    inp, rep = _inputs(), _report()
    return state.cached(("proj", "nba", "ros", week, rep.stamp), 900, lambda: S.project_ros(inp, week, report=rep))


def _tx(league: str, week: int):
    e = _entry(league)
    if e["platform"] == "espn":          # no ESPN transaction feed read: waiver timing is the free agent's waiverProcessDate
        return {}, state.cached(("league", "nba", "trending"), 300, sl.trending_adds)
    return (state.cached(("league", "nba", "drops", league, week), 300, lambda: S.drop_times(e["league_id"], week)),
            state.cached(("league", "nba", "trending"), 300, sl.trending_adds))


def _cats(categories: str | None):
    return categories.split(",") if categories and "," in categories else categories


@router.get("/bestball/team")
def bestball_team(league: str, roster: str | None = None, week: int | None = None,
                  sims: int = Query(S.N_SIM, ge=100, le=2000), fresh: bool = False):
    """Best ball: expected best-lineup total this week (range, by day, who counts) and the next weeks."""
    _, week = _when(None, week)
    b = _fmt_bundle(league, roster, week, sims, False, fresh)
    return _aged(b, _memo(b, "bb_team", lambda: _mismatch(b, FM.BESTBALL, state.clean(
        FS.team_outlook(b, _ros(week))))))


def _bb_waivers(b, league: str, week: int) -> dict:
    """The best-ball waiver payload, rendered once per bundle (the players page reads the same one)."""
    def build():
        drops, trend = _tx(league, week)
        return _mismatch(b, FM.BESTBALL, state.clean(FS.bb_waivers(b, _ros(week), drops, trend)))
    return _memo(b, "bb_waivers", build)


@router.get("/bestball/waivers")
def bestball_waivers(league: str, roster: str | None = None, week: int | None = None,
                     sims: int = Query(S.N_SIM, ge=100, le=2000), fresh: bool = False):
    """Best ball: free agents by the gain in the roster's expected best-lineup total (this week + next weeks)."""
    _, week = _when(None, week)
    b = _fmt_bundle(league, roster, week, sims, False, fresh)
    return _aged(b, _bb_waivers(b, league, week))


@router.get("/bestball/players")
def bestball_players(league: str, roster: str | None = None, week: int | None = None,
                     sims: int = Query(S.N_SIM, ge=100, le=2000), fresh: bool = False):
    """Best ball player values: what each of my players adds to the best lineup, and the best free agents."""
    _, week = _when(None, week)
    b = _fmt_bundle(league, roster, week, sims, False, fresh)

    def build():
        w = _bb_waivers(b, league, week)
        return _mismatch(b, FM.BESTBALL, state.clean(FS.bb_players(b, _ros(week), {}, {}, waivers=w)))
    return _aged(b, _memo(b, "bb_players", build))


@router.get("/bestball/board")
def bestball_board(league: str, roster: str | None = None, week: int | None = None,
                   sims: int = Query(S.N_SIM, ge=100, le=2000), limit: int = Query(150, ge=1, le=600)):
    """Draft board (optional): every projected player by expected points, value over replacement, round estimate.
    Values only: there is no expert-ranking source for basketball."""
    _, week = _when(None, week)
    b = _fmt_bundle(league, roster, week, sims, False)
    return _aged(b, _memo(b, f"bb_board{limit}", lambda: state.clean(FS.bb_board(b, _ros(week), limit))))


@router.get("/cats/matchup")
def cats_matchup(league: str, roster: str | None = None, week: int | None = None, categories: str | None = None,
                 sims: int = Query(S.N_SIM, ge=100, le=2000), fresh: bool = False):
    """H2H categories: per category mine vs his with win chance and leverage, P(win the matchup), expected
    categories won and the swing categories. `categories`: "9cat", "8cat" or a comma list (default: the league's)."""
    _, week = _when(None, week)
    b = _fmt_bundle(league, roster, week, sims, True, fresh)
    return _aged(b, _memo(b, f"cats_matchup{categories}", lambda: _mismatch(
        b, FM.CATEGORIES, state.clean(CS.cats_matchup(b, _cats(categories))))))


@router.get("/cats/lineup")
def cats_lineup(league: str, roster: str | None = None, week: int | None = None, date: str | None = None,
                categories: str | None = None, sims: int = Query(S.N_SIM, ge=100, le=2000), fresh: bool = False):
    """Daily lineup advice: who to start on `date` (YYYY-MM-DD, default the next day with a game still to tip) by
    category need, and what it is worth against the default lineup and the lineup set in Sleeper now."""
    _, week = _when(None, week)
    b = _fmt_bundle(league, roster, week, sims, True, fresh)
    try:
        day = dt.date.fromisoformat(date) if date else None
    except ValueError:
        raise HTTPException(400, "date must be YYYY-MM-DD")
    return _aged(b, _memo(b, f"cats_lineup{date}{categories}", lambda: _mismatch(
        b, FM.CATEGORIES, state.clean(CS.cats_lineup(b, day, _cats(categories))))))


@router.get("/cats/waivers")
def cats_waivers(league: str, roster: str | None = None, week: int | None = None, categories: str | None = None,
                 sims: int = Query(S.N_SIM, ge=100, le=2000), fresh: bool = False):
    """H2H categories: free agents by this week's change in expected categories won (and P(win)), each with its
    cheapest drops and the per-category effect."""
    _, week = _when(None, week)
    b = _fmt_bundle(league, roster, week, sims, True, fresh)

    def build():
        drops, trend = _tx(league, week)
        return _mismatch(b, FM.CATEGORIES, state.clean(CS.cat_waivers(b, drops, trend, _cats(categories))))
    return _aged(b, _memo(b, f"cats_waivers{categories}", build))


# ---------------------------------------------------------------------------- head-to-head points (ESPN)

@router.get("/points/matchup")
def points_matchup(league: str, roster: str | None = None, week: int | None = None,
                   sims: int = Query(S.N_SIM, ge=100, le=2000), fresh: bool = False):
    """H2H points: my week total vs the opponent's on the same simulations (P(win), margin, by day), starting the
    lineups ESPN shows. Works on any league with an opponent; on another format it is a what-if (a note says so)."""
    _, week = _when(None, week)
    b = _fmt_bundle(league, roster, week, sims, True, fresh)
    return _aged(b, _memo(b, "points_matchup", lambda: _mismatch(b, FM.POINTS, state.clean(PS.points_matchup(b)))))
