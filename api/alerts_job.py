"""Background lineup-alert checks while the API server runs (ffproj.alerts does the work).

Cadence: every CHECK_SLOW seconds normally; every CHECK_FAST seconds from NEAR_KICKOFF before the next kickoff
(inactives come out about 90 minutes before each game). Every check re-reads your lineups from Sleeper / ESPN
and refreshes the ESPN injury feed, so the page shows what is true now, and a fixed lineup clears its alert.
Set FFAPP_NO_ALERTS=1 to keep the poller off (tests, offline work).
"""
from __future__ import annotations

import os
import threading
from datetime import datetime, timezone

from ffproj import alerts as A, injuries, optimizer, settings
from ffproj.data import load_games, load_player_ids

from . import state

CHECK_FAST = 300
CHECK_SLOW = 900
NEAR_KICKOFF = 2 * 3600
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
    near = nk is not None and (nk - now).total_seconds() < NEAR_KICKOFF
    errors, alerts = [], []
    try:
        feed = injuries.fetch_feed(max_age=LINEUP_TTL if near else injuries.FEED_TTL)
        by_player = A.feed_by_player(injuries.parse_feed(feed, load_player_ids()))
    except Exception as err:  # the app's own injury data still works without ESPN
        by_player = {}
        errors.append(f"ESPN injury feed unavailable: {err}")
    for e in settings.load().get("leagues", []):
        key = settings.league_key(e)
        try:
            lg = nfl._league(key, season, week, ttl=LINEUP_TTL)
            me = optimizer.find_my_team(lg, settings.load().get("sleeper_username"))
            if me is None:
                continue
            proj = state.projections(season, week, lg.scoring)
            for a in A.team_alerts(lg, lg.teams[me], proj, by_player, kick, now):
                alerts.append(a | {"league_key": key, "league_name": lg.name, "team_name": lg.teams[me].name})
        except Exception as err:
            errors.append(f"{e.get('name', key)}: {getattr(err, 'detail', err)}")
    res = {"checked_at": now.isoformat(), "season": season, "week": week, "alerts": alerts, "errors": errors,
           "next_kickoff": nk.isoformat() if nk else None, "interval": CHECK_FAST if near else CHECK_SLOW,
           "polling": _thread is not None and _thread.is_alive()}
    with _lock:
        _latest.clear()
        _latest.update(res)
    return res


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
