"""Sport registry: the extension point for adding sports.

Each sport declares what the UI needs to build its navigation and controls (positions, scoring presets,
supported features, the current season/week). The API mounts one router per sport under /api/<id>/ and the
web app builds its menus from GET /api/sports, so a new sport is: an engine package, a Sport entry here,
and a router in api/routers/.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Callable


@dataclass
class Sport:
    id: str
    name: str
    icon: str                      # lucide icon name used by the web app
    positions: list[str]
    lineup_positions: list[str]    # positions shown by default in projection tables
    scoring_presets: list[str]
    features: list[str]            # which pages this sport supports
    first_season: int
    current: Callable[[], dict] = field(repr=False, default=lambda: {})
    position_colors: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        d = asdict(self)
        d.pop("current")
        d.update(self.current())
        return d


_nfl_current_cache: dict = {}
NFL_CURRENT_TTL = 600      # seconds: the current week only changes when a new week's games land in nflverse


def _nfl_current() -> dict:
    """{season, week, max_week}. Every football request asks this (often twice), and the answer comes from the whole
    history (about 44 parquet reads, ~0.8 s), so it is kept for 10 minutes instead of rebuilt per call."""
    import time
    hit = _nfl_current_cache.get("cur")
    if hit and time.time() - hit[0] < NFL_CURRENT_TTL:
        return dict(hit[1])
    from .data import current_season, load_history, next_week
    season = current_season()
    _, teams, _ = load_history()
    cur = {"season": season, "week": next_week(teams, season), "max_week": 22}
    _nfl_current_cache["cur"] = (time.time(), cur)
    return dict(cur)


NFL = Sport(
    id="nfl", name="Football", icon="trophy",
    positions=["QB", "RB", "WR", "TE", "K", "DST"],
    lineup_positions=["QB", "RB", "WR", "TE"],
    scoring_presets=["Half PPR", "PPR", "Standard"],
    features=["today", "receipts", "projections", "players", "matchups", "optimizer", "duel", "changes", "waivers",
              "streaming", "analyzer", "playoffs", "values", "trade", "leagues", "model"],
    first_season=2016,
    current=_nfl_current,
    position_colors={"QB": "#f87171", "RB": "#34d399", "WR": "#60a5fa", "TE": "#fbbf24", "K": "#a78bfa",
                     "DST": "#94a3b8"},
)

def _nba_current() -> dict:
    from .nba.service import current
    return current()


NBA = Sport(
    id="nba", name="Basketball", icon="dribbble",   # the web app falls back to its default icon for names it lacks
    positions=["PG", "SG", "SF", "PF", "C"],
    lineup_positions=["PG", "SG", "SF", "PF", "C"],
    scoring_presets=["League"],
    features=["lockin", "nba_matchup", "projections", "players", "nba_waivers", "leagues", "bestball", "categories"],
    first_season=2019,
    current=_nba_current,
    position_colors={"PG": "#60a5fa", "SG": "#34d399", "SF": "#fbbf24", "PF": "#f87171", "C": "#a78bfa"},
)

SPORTS: dict[str, Sport] = {s.id: s for s in [NFL, NBA]}
