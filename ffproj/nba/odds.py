"""NBA betting lines (spread, total) for the shared per-game factor of ffproj.nba.model.

Source: ESPN core API `.../events/{id}/competitions/{id}/odds`, one request per game, no key. The history goes
back at least to 2019-20 (checked 2026-11: 5,100+ of 5,150 games of 2022-23..2026-27 have a line), which is what
made the backtest in docs/METHODOLOGY.md 14.6 possible. Each game lists several books; we drop the in-play
("Live Odds") and accuscore entries and take the MEDIAN of the rest (older seasons have up to 17 books, the
current season usually ESPN BET and DraftKings). `details` ("LAC -10.5") names the favourite, which is more
reliable than the sign of `spread`, whose meaning flips between providers.

Lines move, so a cached entry is refetched after LINE_TTL_HOURS; a game with no line yet (too far out) is retried
after MISSING_TTL_HOURS. Everything fails soft: no network or no line means `game_lines` simply omits the game and
the model falls back to the two teams' scoring form.
"""
from __future__ import annotations

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd
import requests

from ..config import CACHE_DIR

URL = "https://sports.core.api.espn.com/v2/sports/basketball/leagues/nba/events/{g}/competitions/{g}/odds"
LINE_TTL_HOURS = 3.0
MISSING_TTL_HOURS = 6.0
WORKERS = 8
TIMEOUT = 10
BUDGET_SECONDS = 25            # total wall time one call may spend fetching; the rest falls back to team ratings
PATH = CACHE_DIR / "nba_odds.json"
_SKIP = re.compile(r"live|accuscore", re.I)


def parse_items(items: list, home_abbr: str | None = None) -> tuple[float | None, float | None]:
    """(home margin the market expects, total) from the odds items of one game; None where unknown. The margin
    needs `home_abbr` (ESPN abbreviation of the home team) to turn the favourite named in `details` into a home
    margin."""
    hms, tots = [], []
    for o in items or []:
        name = (o.get("provider") or {}).get("name", "")
        if _SKIP.search(name) or o.get("overUnder") is None:
            continue
        tots.append(float(o["overUnder"]))
        m = re.match(r"^(\S+)\s+([-+]?[\d.]+)$", (o.get("details") or "").strip())
        if m and home_abbr:
            pts = abs(float(m.group(2)))
            hms.append(pts if m.group(1) == home_abbr else -pts)
    tots = [t for t in tots if 150 <= t <= 300]
    return (float(np.median(hms)) if hms else None, float(np.median(tots)) if tots else None)


def _fetch_one(gid: str, home_abbr: str | None) -> dict | None:
    try:
        r = requests.get(URL.format(g=gid), timeout=TIMEOUT)
        if r.status_code == 404:
            return {"hm": None, "tot": None, "at": time.time()}
        r.raise_for_status()
        hm, tot = parse_items(r.json().get("items"), home_abbr)
        return {"hm": hm, "tot": tot, "at": time.time()}
    except (requests.RequestException, ValueError):
        return None


def _load() -> dict:
    try:
        return json.loads(PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save(cache: dict) -> None:
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(cache), encoding="utf-8")
        tmp.replace(PATH)
    except OSError:
        pass


def game_lines(game_ids, home_abbr: dict | None = None, force: bool = False) -> pd.DataFrame:
    """DataFrame indexed by game id (str) with columns hm (home margin) and tot, for the games that have a line.
    `home_abbr` {game id: ESPN abbreviation of the home team} is needed to read the favourite; project_games
    passes it from the schedule. Cached in data_cache/nba_odds.json."""
    home_abbr = home_abbr or {}
    ids = [str(g) for g in game_ids]
    cache = _load()
    now = time.time()
    todo = []
    for g in ids:
        e = cache.get(g)
        ttl = LINE_TTL_HOURS if e and e.get("hm") is not None else MISSING_TTL_HOURS
        if force or e is None or (now - e["at"]) / 3600 > ttl:
            todo.append(g)
    if todo:
        deadline = time.time() + BUDGET_SECONDS
        with ThreadPoolExecutor(WORKERS) as ex:
            futs = {g: ex.submit(_fetch_one, g, home_abbr.get(g)) for g in todo}
            for g, f in futs.items():
                try:
                    e = f.result(timeout=max(deadline - time.time(), 0.1))
                except Exception:
                    continue
                if e is not None:
                    cache[g] = e
        _save(cache)
    rows = {g: cache[g] for g in ids if g in cache and cache[g].get("hm") is not None}
    return pd.DataFrame({"hm": {g: e["hm"] for g, e in rows.items()},
                         "tot": {g: e["tot"] for g, e in rows.items()}}, dtype=float)
