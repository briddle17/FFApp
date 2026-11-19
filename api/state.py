"""Process-wide caches. Every key includes the engine's code version so an update can never serve results
computed by older code (the failure mode the Streamlit app had)."""
from __future__ import annotations

import json
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

import numpy as np
import pandas as pd

from ffproj import changes, injuries, market, ros, usage as usage_mod
from ffproj.config import ARTIFACT_DIR, ROOT
from ffproj.data import (load_games, load_history, load_player_ids, load_player_weeks, load_roster_weekly,
                         load_snap_counts)
from ffproj.live import load_variance, player_pool, project_week
from ffproj.scoring import Scoring, preset

# ---------------------------------------------------------------------------- the cache
#
# Built to be safe under concurrent requests (the old one held ONE lock while computing, so a 25 s season context
# froze every other request, even warm hits; docs/DECISIONS.md "Cache: per-key single-flight + SWR"):
#   * the dict lock is held for microseconds, never while a build runs;
#   * each key has its own lock, so two requests for the same cold key compute it once and other keys never wait;
#   * stale-while-revalidate (`stale_for`): past its ttl an entry is still served, instantly, while ONE background
#     thread rebuilds it; only an entry older than ttl + stale_for makes a request wait for a build;
#   * bounded: an LRU cap per size class (heavy objects get a smaller one) plus an age sweep; the loaded history is
#     pinned (everything needs it).
_lock = threading.Lock()                                   # guards the dicts below, never held while building
_cache: "OrderedDict[tuple, tuple[float, float, Any]]" = OrderedDict()   # key -> (built at, expires at, value)
_slots: dict[tuple, list] = {}                             # key -> [RLock, waiters] while someone builds it
_refreshing: set[tuple] = set()                            # keys with a background rebuild in flight
_failed: dict[tuple, float] = {}                           # key -> when its background rebuild last failed
_epoch = 0                                                 # bumped by clear(): older builds must not store
_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="swr")
_stats = {"hits": 0, "stale": 0, "misses": 0, "evicted": 0}

MAX_ENTRIES = 600
MAX_HEAVY = 60
RETRY_AFTER = 30.0          # seconds before a failed background rebuild is tried again (the stale value keeps serving)
PINNED = frozenset({"history", "variance", "usage", "draft_info"})
HEAVY = frozenset({"season_ctx", "needs", "trade_find", "analysis", "receipts_past", "proj_blend"})
HEAVY_SUB = frozenset({("league", "nba", "bundle"), ("proj", "nba")})   # simulation samples live in these

_version: tuple[float, float] = (0.0, 0.0)


def code_version() -> float:
    """Newest mtime of the engine's code. Walking the tree on every cache call cost ~0.4 s a request, so the answer
    is reused for 2 seconds (an edit still invalidates every key within that)."""
    global _version
    now = time.time()
    if now - _version[0] > 2.0:
        _version = (now, max(f.stat().st_mtime for f in (ROOT / "ffproj").rglob("*.py")))
    return _version[1]


def _size_class(key: tuple) -> str:
    if key[0] in PINNED:
        return "pinned"
    if key[0] in HEAVY or tuple(key[:3]) in HEAVY_SUB or tuple(key[:2]) in HEAVY_SUB:
        return "heavy"
    return "normal"


def _store(fk: tuple, val: Any, ttl: float, stale_for: float, epoch: int) -> None:
    now = time.time()
    with _lock:
        if epoch != _epoch:
            return                      # clear() ran while this was building: the answer may be the old one
        _cache[fk] = (now, now + (ttl + stale_for if ttl > 0 else 600), val)
        _cache.move_to_end(fk)
        _evict_locked(fk, now)


def _evict_locked(fk: tuple, now: float) -> None:
    """Drop expired entries, then the least recently used ones of this key's size class above its cap."""
    cls = _size_class(fk)
    if cls == "pinned":
        return
    for k in [k for k, (_, exp, _) in _cache.items() if exp and exp < now and _size_class(k) != "pinned"]:
        _cache.pop(k, None)
        _stats["evicted"] += 1
    same = [k for k in _cache if _size_class(k) == cls]
    for k in same[: max(0, len(same) - (MAX_HEAVY if cls == "heavy" else MAX_ENTRIES))]:
        _cache.pop(k, None)
        _stats["evicted"] += 1


def _build(fk: tuple, ttl: float, stale_for: float, fn: Callable[[], Any]) -> Any:
    """Compute `fk` under its own lock (single-flight): whoever waited reuses the first builder's answer."""
    with _lock:
        slot = _slots.setdefault(fk, [threading.RLock(), 0])   # RLock: a build asking for its own key must not deadlock
        slot[1] += 1
        epoch = _epoch
    try:
        with slot[0]:
            with _lock:
                hit = _cache.get(fk)
            if hit and time.time() - hit[0] < ttl:
                return hit[2]                                    # finished while we waited
            _stats["misses"] += 1
            val = fn()                                           # outside the dict lock: other keys keep flowing
            _store(fk, val, ttl, stale_for, epoch)
            return val
    finally:
        with _lock:
            slot[1] -= 1
            if slot[1] == 0:
                _slots.pop(fk, None)


def _refresh(fk: tuple, ttl: float, stale_for: float, fn: Callable[[], Any]) -> None:
    """Rebuild a stale key on a worker thread (at most one per key). A failure keeps the stale value and retries
    after RETRY_AFTER seconds."""
    with _lock:
        if fk in _refreshing or time.time() - _failed.get(fk, 0.0) < RETRY_AFTER:
            return
        _refreshing.add(fk)

    def run():
        try:
            _build(fk, ttl, stale_for, fn)
            _failed.pop(fk, None)
        except Exception:
            _failed[fk] = time.time()
        finally:
            with _lock:
                _refreshing.discard(fk)
    try:
        _pool.submit(run)
    except RuntimeError:                # interpreter shutting down
        with _lock:
            _refreshing.discard(fk)


def cached(key: tuple, ttl: float, fn: Callable[[], Any], stale_for: float = 0.0,
           stale_ok: Callable[[Any, float], bool] | None = None) -> Any:
    """`fn()` memoised for `ttl` seconds under `key` (plus the engine's code version). With `stale_for`, an entry
    up to ttl + stale_for old is still returned immediately while a background thread rebuilds it; use it for the
    expensive keys, where a slightly old answer beats a 20 s wait. `stale_ok(value, age_seconds)` can veto a stale
    answer (return False and the caller waits for a fresh build): Lock-In and Today use it so a decision near a
    tipoff or during a live game never rests on a 15-minute-old answer."""
    fk = key + (code_version(),)
    now = time.time()
    with _lock:
        hit = _cache.get(fk)
        if hit and ttl > 0 and now - hit[0] < ttl:
            _cache.move_to_end(fk)
            _stats["hits"] += 1
            return hit[2]
        serve_stale = bool(hit and ttl > 0 and stale_for > 0 and now - hit[0] < ttl + stale_for)
    if serve_stale and stale_ok is not None:
        try:
            serve_stale = bool(stale_ok(hit[2], now - hit[0]))      # outside the lock: it may read the calendar
        except Exception:
            serve_stale = False
    if serve_stale:
        with _lock:
            _cache.move_to_end(fk)
            _stats["stale"] += 1
        _refresh(fk, ttl, stale_for, fn)
        return hit[2]
    return _build(fk, ttl, stale_for, fn)


def clear(prefix: str | tuple | None = None) -> None:
    """Drop cached entries: all, or those whose key starts with `prefix` (a namespace, or a tuple of leading parts)."""
    global _epoch
    pre = (prefix,) if isinstance(prefix, str) else prefix
    with _lock:
        _epoch += 1
        for k in [k for k in _cache if pre is None or tuple(k[:len(pre)]) == pre]:
            _cache.pop(k, None)
            _failed.pop(k, None)


def stats() -> dict:
    with _lock:
        return {"entries": len(_cache), **_stats, "refreshing": len(_refreshing)}


_fresh_at: dict[Any, float] = {}


def fresh_ok(name: Any, min_gap: float = 30.0) -> bool:
    """Throttle for `fresh=true` / Refresh: True (and starts the gap) if `name` was not forced within `min_gap`
    seconds. A burst of taps then costs one rebuild, not one each."""
    now = time.time()
    with _lock:
        if now - _fresh_at.get(name, 0.0) < min_gap:
            return False
        _fresh_at[name] = now
        return True


def history():
    return cached(("history",), 3600, load_history, stale_for=6 * 3600)


def variance():
    path = ARTIFACT_DIR / "variance.json"
    return cached(("variance", path.stat().st_mtime if path.exists() else 0), 10 ** 9, load_variance)


def usage(season: int) -> usage_mod.Usage:
    """Game-by-game roles (ffproj.usage) for this season and last, for role trends and the FAAB price model."""
    def build():
        players, _, _ = history()
        seasons = [season - 1, season]
        snaps = pd.concat([load_snap_counts(s) for s in seasons], ignore_index=True)
        rosters = pd.concat([load_roster_weekly(s) for s in seasons], ignore_index=True)
        return usage_mod.Usage(usage_mod.game_table(players[players.season.isin(seasons)], snaps, rosters))
    return cached(("usage", season), 3600, build, stale_for=6 * 3600)


def draft_info() -> dict[str, tuple[float | None, float | None]]:
    """gsis id -> (draft year, draft round), for rookie flags."""
    def build():
        ids = load_player_ids()[["gsis_id", "draft_year", "draft_round"]].dropna(subset=["gsis_id"])
        return {r.gsis_id: (pd.to_numeric(r.draft_year, errors="coerce"), pd.to_numeric(r.draft_round, errors="coerce"))
                for r in ids.drop_duplicates("gsis_id").itertuples()}
    return cached(("draft_info",), 86400, build)


def pool(season: int, week: int) -> pd.DataFrame:
    players, _, _ = history()
    return cached(("pool", season, week), 3600, lambda: player_pool(season, week, players), stale_for=6 * 3600)


def weekly_ecr(season: int, week: int):
    """This week's FantasyPros consensus, or None if the latest scrape is not for `week` (e.g. browsing a past
    or future week) or the source is unreachable."""
    def load():
        try:
            e = market.ecr_weekly()
        except Exception:
            return None
        _, teams, _ = history()
        s = teams[teams.season == season]
        days = pd.to_datetime(s[s.week == week].gameday)
        prev = pd.to_datetime(s[s.week == week - 1].gameday)
        scraped = pd.Timestamp(e.attrs["scrape_date"])
        # Weekly rankings are for the next games: taken after the previous week's last game, before this week's.
        start = prev.max() if len(prev) else days.min() - pd.Timedelta(days=10)
        return e if len(days) and start < scraped <= days.max() else None
    return cached(("weekly_ecr", season, week), 3600, load)


def current_week(season: int) -> int:
    from ffproj.data import next_week
    _, teams, _ = history()
    return next_week(teams, season)


def _week_start(season: int, week: int):
    """The day after last week's final game (UTC): injury rulings for this week's games come after it."""
    _, teams, _ = history()
    prev = pd.to_datetime(teams[(teams.season == season) & (teams.week == week - 1)].gameday)
    return (prev.max() + pd.Timedelta(days=1)).tz_localize("UTC") if len(prev) else None


def availability(season: int, week: int):
    """Injury outlook for every player over the rest of the season (ffproj.injuries), or None if it cannot be
    built (no model artifact). Refreshed with the ESPN feed every 15 minutes."""
    def build():
        from ffproj.leagues.sleeper import players_meta
        try:
            stats = load_player_weeks([season])
            stats = stats[stats.season_type == "REG"] if len(stats) else stats
            sleeper = players_meta()
        except Exception:
            stats, sleeper = pd.DataFrame(columns=["player_id", "week", "season"]), {}
        if not injuries.load_model():
            return None
        weeks = list(range(week, ros.LAST_WEEK + 1))
        return injuries.build(season, week, weeks, pool(season, week), stats, load_games(), load_player_ids(),
                              sleeper=sleeper)
    return cached(("availability", season, week), injuries.FEED_TTL, build, stale_for=3600)


def projections(season: int, week: int, scoring: Scoring, blend: bool = True) -> pd.DataFrame:
    """Weekly projections. `proj` is the expert blend (ros.blend_week) when this week's expert ranks are
    available; our model's own number is always in `model_proj`. This week's results are also snapshotted to
    the journal whenever they change (ffproj.changes). A future week sits injured players until
    their most likely return week (injuries.Availability.out_through); this week takes game-day rulings from
    the live injury feeds (Availability.live_status)."""
    players, teams, _ = history()
    key = json.dumps(scoring.to_dict(), sort_keys=True)
    now = current_week(season)
    out = live = None
    if week >= now:
        av = availability(season, now)
        if av is not None:
            out, live = (av.out_through(), None) if week > now else (None, av.live_status(_week_start(season, now)))
    tt = hash((tuple(sorted((out or {}).items())), tuple(sorted((live or {}).items()))))
    raw = cached(("proj", season, week, key, tt), 900,
                 lambda: project_week(players, teams, season, week, scoring, vm=variance(), out_through=out,
                                      live=live), stale_for=3600)
    if not blend:
        return raw

    def blended():
        out = ros.blend_week(raw, weekly_ecr(season, week))
        if week == now:  # this week's history, for "what changed" (ffproj.changes)
            try:
                changes.snapshot(season, week, scoring, out)
            except Exception:
                pass  # a full disk or locked file must not cost the user their projections
        return out
    return cached(("proj_blend", season, week, key, tt), 900, blended, stale_for=3600)


def scoring_from(name: str | None, league=None) -> Scoring:
    if league is not None:
        return league.scoring
    return preset(name or "Half PPR")


# ---------------------------------------------------------------------------- JSON helpers

def clean(v):
    """NaN/inf -> None and numpy scalars -> python, recursively."""
    if isinstance(v, dict):
        return {k: clean(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [clean(x) for x in v]
    if isinstance(v, (np.floating, float)):
        f = float(v)
        return None if not np.isfinite(f) else round(f, 3)
    if isinstance(v, np.integer):
        return int(v)
    if isinstance(v, np.bool_):
        return bool(v)
    if v is pd.NaT or (isinstance(v, float) and np.isnan(v)):
        return None
    return v


def records(df: pd.DataFrame, cols: list[str] | None = None) -> list[dict]:
    """DataFrame -> JSON-ready rows. pandas' native encoder handles NaN->null and numpy types ~10x faster
    than walking python objects."""
    if cols is not None:
        df = df[[c for c in cols if c in df]]
    return json.loads(df.to_json(orient="records", double_precision=3))
