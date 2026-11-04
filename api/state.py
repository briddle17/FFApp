"""Process-wide caches. Every key includes the engine's code version so an update can never serve results
computed by older code (the failure mode the Streamlit app had)."""
from __future__ import annotations

import json
import threading
import time
from typing import Any, Callable

import numpy as np
import pandas as pd

from ffproj import changes, injuries, market, ros, usage as usage_mod
from ffproj.config import ARTIFACT_DIR, ROOT
from ffproj.data import (load_games, load_history, load_player_ids, load_player_weeks, load_roster_weekly,
                         load_snap_counts)
from ffproj.live import load_variance, player_pool, project_week
from ffproj.scoring import Scoring, preset

_lock = threading.RLock()
_cache: dict[tuple, tuple[float, Any]] = {}


def code_version() -> float:
    return max(f.stat().st_mtime for f in (ROOT / "ffproj").rglob("*.py"))


def cached(key: tuple, ttl: float, fn: Callable[[], Any]) -> Any:
    key = key + (code_version(),)
    now = time.time()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
        val = fn()
        _cache[key] = (now, val)
        return val


def clear(prefix: str | None = None) -> None:
    with _lock:
        for k in [k for k in _cache if prefix is None or k[0] == prefix]:
            _cache.pop(k, None)


def history():
    return cached(("history",), 3600, load_history)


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
    return cached(("usage", season), 3600, build)


def draft_info() -> dict[str, tuple[float | None, float | None]]:
    """gsis id -> (draft year, draft round), for rookie flags."""
    def build():
        ids = load_player_ids()[["gsis_id", "draft_year", "draft_round"]].dropna(subset=["gsis_id"])
        return {r.gsis_id: (pd.to_numeric(r.draft_year, errors="coerce"), pd.to_numeric(r.draft_round, errors="coerce"))
                for r in ids.drop_duplicates("gsis_id").itertuples()}
    return cached(("draft_info",), 86400, build)


def pool(season: int, week: int) -> pd.DataFrame:
    players, _, _ = history()
    return cached(("pool", season, week), 3600, lambda: player_pool(season, week, players))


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
    return cached(("availability", season, week), injuries.FEED_TTL, build)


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
                                      live=live))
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
    return cached(("proj_blend", season, week, key, tt), 900, blended)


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
