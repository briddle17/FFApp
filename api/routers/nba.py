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
from ffproj.nba import data as D
from ffproj.nba import injuries as INJ
from ffproj.nba import locks as locks_mod
from ffproj.nba import model as M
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


def _league(key: str, week: int, ttl: float = 300) -> sl.NbaLeague:
    e = _entry(key)
    try:
        return state.cached(("league", "nba", key, week), ttl, lambda: sl.load_league(e["league_id"], week))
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


@router.get("/leagues/{key}")
def league(key: str, season: int | None = None, week: int | None = None):
    """The league this week: standings and each matchup's current score."""
    season, week = _when(season, week)
    lg = _league(key, week)
    mine = S.find_roster(lg, settings.load().get("sleeper_username"))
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
    return {"key": key, "name": lg.name, "platform": "sleeper", "season": season, "week": week,
            "scoring": lg.scoring.name, "unmapped": lg.scoring.unmapped, "lineup_slots": lg.slots,
            "my_team_id": mine, "teams": teams, "matchups": pairs}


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
    e = _entry(league)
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
    e = _entry(league)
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
    _entry(body.league)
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
    _entry(league)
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
