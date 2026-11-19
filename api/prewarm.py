"""Warm the caches at startup, so the first visitor does not pay for the season simulations (a cold Today took
~28 s, Lock-In 15-24 s). One background thread; for each saved league it builds what the slow pages need, then
repeats on a schedule (every REFRESH_FAST seconds on a game day, every REFRESH_SLOW otherwise). The repeat is
cheap: results still inside their ttl return at once, and expired ones (api.state `stale_for`) are served as they
are while a worker rebuilds them, so the pass never blocks a request and a request never waits for it.

FFAPP_NO_PREWARM=1 or FFAPP_NO_ALERTS=1 keeps it off (tests, offline work)."""
from __future__ import annotations

import datetime as dt
import os
import threading
import time

from ffproj import optimizer, settings, today as today_mod
from ffproj.data import load_games

from . import state

REFRESH_FAST = 600       # seconds between passes on a game day
REFRESH_SLOW = 3 * 3600
GAME_WINDOW = (-6 * 3600, 18 * 3600)   # a game this far before / after now makes it a game day

_stop = threading.Event()
_thread: threading.Thread | None = None
_last: dict = {}


def disabled() -> bool:
    return bool(os.environ.get("FFAPP_NO_PREWARM") or os.environ.get("FFAPP_NO_ALERTS"))


def _step(name: str, fn, report: dict) -> None:
    """Run one warm-up call and record how long it took; a failure (offline, an ESPN league) must not stop the rest."""
    t0 = time.time()
    try:
        fn()
        report[name] = round(time.time() - t0, 2)
    except Exception as err:
        report[name] = f"failed: {getattr(err, 'detail', err)}"


def warm_nfl(key: str, report: dict) -> None:
    """The expensive football pages for one league: the synced league, the season context (Trade, Analyzer,
    Playoffs, Values), Today, waivers, the optimizer and the league's matchups."""
    from .routers import nfl
    season, week = nfl._when(None, None)
    lg = nfl._league(key, season, week)
    me = optimizer.find_my_team(lg, settings.load().get("sleeper_username")) or next(iter(lg.teams))
    p = f"{key}:"
    _step(p + "projections", lambda: state.projections(season, week, lg.scoring), report)
    _step(p + "season_ctx", lambda: nfl._season_ctx(key, season, week), report)
    _step(p + "today", lambda: nfl.today(key, me, season, week, today_mod.N_SIMS), report)
    _step(p + "waivers", lambda: nfl.waivers(key, me, season, week, "auto"), report)
    _step(p + "optimizer", lambda: nfl.optimize(key, me, season, week), report)
    _step(p + "matchups", lambda: nfl.league(key, season, week, 20000), report)


def warm_nba(key: str, report: dict) -> None:
    """Basketball: the model inputs, this week's projection and the Lock-In week bundle (Matchup and Waivers read
    the same bundle)."""
    from .routers import nba
    _, week = nba._when(None, None)
    p = f"{key}:"
    _step(p + "inputs", nba._inputs, report)
    _step(p + "projection", lambda: nba._projection(week), report)
    _step(p + "bundle", lambda: nba._bundle(key, None, week, nba.S.N_SIM, "rollout"), report)


def warm_all() -> dict:
    """One pass over every saved league (football and basketball)."""
    report: dict = {}
    t0 = time.time()
    for e in settings.load().get("leagues", []):
        key = settings.league_key(e)
        if e.get("sport", "nfl") == "nba":
            if e.get("platform") == "sleeper":
                warm_nba(key, report)
        elif e.get("platform") == "sleeper":
            warm_nfl(key, report)      # ESPN leagues need cookies the page supplies; their pages build on demand
    report["seconds"] = round(time.time() - t0, 2)
    _last.clear()
    _last.update(report)
    return report


def game_day(now: dt.datetime | None = None) -> bool:
    """Is there an NFL or NBA game within the window around now? Decides how often the pass repeats."""
    now = now or dt.datetime.now(dt.timezone.utc)
    lo, hi = (now + dt.timedelta(seconds=s) for s in GAME_WINDOW)
    try:
        from ffproj import alerts as A
        from .routers import nfl
        season, week = nfl._when(None, None)
        if any(lo <= k <= hi for k in A.kickoffs(load_games(), season, week).values()):
            return True
    except Exception:
        pass
    try:
        from ffproj.nba import calendar as cal
        from ffproj.nba.service import current
        if any(lo <= g.tipoff <= hi for g in cal.load_schedule().week_games(current(now)["week"])):
            return True
    except Exception:
        pass
    return False


def _loop() -> None:
    while not _stop.is_set():
        try:
            warm_all()
        except Exception:
            pass
        _stop.wait(REFRESH_FAST if game_day() else REFRESH_SLOW)


def start() -> None:
    global _thread
    if disabled() or (_thread is not None and _thread.is_alive()):
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="prewarm", daemon=True)
    _thread.start()


def stop() -> None:
    _stop.set()


def last() -> dict:
    return dict(_last)
