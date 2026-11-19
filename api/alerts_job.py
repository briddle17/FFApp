"""Background lineup-alert checks while the API server runs (ffproj.alerts does the work).

Cadence: every CHECK_SLOW seconds normally; every CHECK_FAST (4 min) from NEAR_KICKOFF (90 min) before each kickoff
through kickoff (inactives come out about 90 minutes before each game; ESPN's INACTIVE designation then counts as
out, ffproj.injuries.OUT_NOW). A check never sleeps past the start of the next kickoff window. The same windows
(injuries.set_windows) cut the feed's cache age to 4 minutes for everything else that reads it. Every check re-reads your lineups from Sleeper / ESPN
and refreshes the ESPN injury feed, so the page shows what is true now, and a fixed lineup clears its alert.
Each check also journals your lineup against the optimizer's (ffproj.journal, kind "lineup") when either
changed, so the last entry before a game's kickoff is the lineup you locked in. It also keeps each league's
season context (and drop advice) and Receipts warm, so those pages open fast. Set FFAPP_NO_ALERTS=1 to keep the poller off
(tests, offline work).
"""
from __future__ import annotations

import os
import threading
from datetime import datetime, timezone

from ffproj import alerts as A, injuries, journal, optimizer, settings, today as today_mod
from ffproj.data import load_games, load_player_ids

from . import state

CHECK_FAST = 240
CHECK_SLOW = 900
NEAR_KICKOFF = 90 * 60
LINEUP_TTL = 240     # seconds a synced lineup is trusted during a check

_lock = threading.Lock()
_latest: dict = {}
_stop = threading.Event()
_thread: threading.Thread | None = None


def check() -> dict:
    from .routers import nfl
    season, week = nfl._when(None, None)
    now = datetime.now(timezone.utc)
    kick = A.kickoffs(load_games(), season, week)
    nk = A.next_kickoff(kick, now)
    injuries.set_windows(set(kick.values()))
    near = injuries.in_window(now)
    errors, alerts, rostered = [], [], set()
    try:
        feed = injuries.fetch_feed(max_age=LINEUP_TTL if near else injuries.FEED_TTL)
        by_player = A.feed_by_player(injuries.parse_feed(feed, load_player_ids()))
    except Exception as err:  # the app's own injury data still works without ESPN
        by_player = {}
        errors.append(f"ESPN injury feed unavailable: {err}")
    for e in settings.load().get("leagues", []):
        if e.get("sport", "nfl") != "nfl":
            continue   # other sports' leagues (basketball) have their own engine and no pre-kickoff alerts
        key = settings.league_key(e)
        try:
            lg = nfl._league(key, season, week, ttl=LINEUP_TTL)
            me = optimizer.find_my_team(lg, settings.load().get("sleeper_username"))
            if me is None:
                continue
            proj = state.projections(season, week, lg.scoring)
            mine = {s.player_id for s in lg.teams[me].roster if s.player_id}
            rostered |= set(state.pool(season, week).query("player_id in @mine").espn_id.dropna())
            for a in A.team_alerts(lg, lg.teams[me], proj, by_player, kick, now):
                alerts.append(a | {"league_key": key, "league_name": lg.name, "team_name": lg.teams[me].name})
            try:
                record_lineup(lg, key, me, proj, season, week)
            except Exception as err:  # the journal must never cost you an alert
                errors.append(f"{e.get('name', key)}: lineup not journaled ({err})")
            try:  # keep the season context and Today warm, so Today, waivers, drops, values and playoffs open fast
                nfl._drop_advice(key, me, season, week)
                nfl.today(key, me, season, week, today_mod.N_SIMS)
            except Exception:
                pass
            warm_receipts(key, me, season, week)
        except Exception as err:
            errors.append(f"{e.get('name', key)}: {getattr(err, 'detail', err)}")
    if rostered:   # the feed cache keeps these players' entries even when ESPN lists them as Active
        injuries.set_rostered(rostered)
    wait = injuries.seconds_to_next_window(now)
    interval = CHECK_FAST if near else max(30, min(CHECK_SLOW, wait if wait is not None else CHECK_SLOW))
    res = {"checked_at": now.isoformat(), "season": season, "week": week, "alerts": alerts, "errors": errors,
           "next_kickoff": nk.isoformat() if nk else None, "interval": interval,
           "injury_updated_at": injuries.feed_updated_at(),
           "polling": _thread is not None and _thread.is_alive()}
    with _lock:
        _latest.clear()
        _latest.update(res)
    return res


def warm_receipts(key: str, team_id: str | None, season: int, week: int) -> None:
    """Grade finished weeks and earlier seasons ahead of time, so Receipts opens instantly. Graded weeks stay
    cached, so after the first run this only grades the week that just finished."""
    from .routers import nfl
    for fn in (nfl.receipts, nfl.receipts_baseline):
        try:
            fn(key, team_id, season, week)
        except Exception:
            pass  # ESPN leagues (not supported) and Sleeper outages: the page reports them itself


def warm_league(key: str) -> None:
    """A just-connected league: build its receipts in the background."""
    def run():
        from .routers import nfl
        season, week = nfl._when(None, None)
        warm_receipts(key, None, season, week)
    if not os.environ.get("FFAPP_NO_ALERTS"):
        threading.Thread(target=run, name=f"warm-{key}", daemon=True).start()


def record_lineup(lg, key: str, me: str, proj, season: int, week: int) -> dict | None:
    """Journal what is started vs what the optimizer recommends (the Optimizer page's numbers: same sims, seed)."""
    vm = state.variance()
    if vm is None:
        return None
    opp_id = optimizer.opponent_of(lg, me)
    res = optimizer.optimize(lg, lg.teams[me], proj, vm, lg.teams[opp_id] if opp_id else None)
    objective = "max_win" if opp_id else "max_points"
    pool, slots = res["pool"], res["slots"]

    def lineup(assign):
        return [{"slot": s, "player_id": None if i is None else pool.player_id[i],
                 "name": None if i is None else pool.name[i], "position": None if i is None else pool.position[i],
                 "proj": None if i is None else round(float(pool.value[i]), 2),
                 "injury": None if i is None else pool.injury[i]} for s, i in zip(slots, assign)]
    cur, best = res["current"], res[objective]
    data = state.clean({"team_name": lg.teams[me].name, "opponent_id": opp_id,
                        "opponent": lg.teams[opp_id].name if opp_id else None, "objective": objective,
                        "started": lineup(cur.assign), "recommended": lineup(best.assign),
                        "proj_started": cur.proj, "proj_recommended": best.proj,
                        "win_started": cur.win, "win_recommended": best.win,
                        "opponent_proj": res["opponent_proj"]})
    # A new entry when the lineup, the advice or the odds (to the point) move; not for simulation decimals.
    sig = journal.signature([[p["player_id"] for p in data["started"]], [p["player_id"] for p in data["recommended"]],
                             None if cur.win is None else round(cur.win, 2),
                             None if best.win is None else round(best.win, 2)])
    return journal.log("lineup", f"lineup:{key}:{me}:{season}:{week}", data, season=season, week=week,
                       league_key=key, team_id=me, sig=sig)


def latest(max_age: float) -> dict:
    """The last check if it is younger than `max_age` seconds, else a fresh one."""
    with _lock:
        last = dict(_latest)
    if last.get("checked_at"):
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(last["checked_at"])).total_seconds()
        if age < max_age:
            return last | {"polling": _thread is not None and _thread.is_alive()}
    return check()


def _loop() -> None:
    while not _stop.is_set():
        try:
            interval = check().get("interval", CHECK_SLOW)
        except Exception:
            interval = CHECK_SLOW
        _stop.wait(interval)


def start() -> None:
    global _thread
    if os.environ.get("FFAPP_NO_ALERTS") or (_thread is not None and _thread.is_alive()):
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="lineup-alerts", daemon=True)
    _thread.start()


def stop() -> None:
    _stop.set()
