"""Background poller for ffproj.nba.pointslog (same pattern as api/alerts_job.py; FFAPP_NO_ALERTS=1 keeps it off).

Every FAST seconds while any NBA game is on or tips off within the hour, else every SLOW seconds, it reads the
current-week matchups of each saved basketball Sleeper league and appends the changes to the snapshot log.
It also refreshes the injury feeds and logs pre-game statuses (ffproj.nba.injuries.poll), which sets the wait to the
injury cadence (12 min, 4 min near a tipoff) when that is shorter."""
from __future__ import annotations

import datetime as dt
import os
import threading
import time

from .. import settings
from . import calendar as cal
from . import pointslog
from . import sleeper as sl

FAST = 300
SLOW = 1800
_stop = threading.Event()
_thread: threading.Thread | None = None


def poll_once(now: dt.datetime | None = None) -> dict:
    """One poll of every saved basketball league. Returns {"interval": seconds until the next poll, "leagues": n}."""
    from .service import current
    now = now or dt.datetime.now(dt.timezone.utc)
    week = current(now)["week"]
    n = 0
    for e in settings.load().get("leagues", []):
        if e.get("sport", "nfl") != "nba" or e.get("platform") != "sleeper":
            continue
        try:
            pointslog.record(week, sl.week_matchups(e["league_id"], week), now.timestamp(), min_gap=30)
            n += 1
        except Exception:
            pass          # Sleeper hiccups: the next poll tries again
    wait = interval(now, week)
    try:    # injury news rides the same poller: refresh the feeds and log status changes (ffproj.nba.injuries)
        from . import injuries
        wait = min(wait, injuries.poll(now)["interval"])
    except Exception:
        pass          # ESPN / NBA hiccups: the next poll tries again
    return {"interval": wait, "leagues": n}


def interval(now: dt.datetime, week: int) -> int:
    try:
        games = cal.load_schedule().week_games(week)
    except Exception:
        return SLOW
    for g in games:
        if g.tipoff - dt.timedelta(hours=1) <= now <= g.tipoff + dt.timedelta(hours=3.5):
            return FAST
    return SLOW


def _loop() -> None:
    while not _stop.is_set():
        try:
            wait = poll_once()["interval"]
        except Exception:
            wait = SLOW
        _stop.wait(wait)


def start() -> None:
    global _thread
    if os.environ.get("FFAPP_NO_ALERTS") or (_thread is not None and _thread.is_alive()):
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="nba-points-log", daemon=True)
    _thread.start()


def stop() -> None:
    _stop.set()
