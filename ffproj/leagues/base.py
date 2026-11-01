from __future__ import annotations

import re
from dataclasses import dataclass, field

import pandas as pd

from ..data import load_player_ids
from ..scoring import Scoring

# Platform team codes -> nflverse codes
TEAM_FIX = {"LAR": "LA", "WSH": "WAS", "JAC": "JAX", "LVR": "LV", "OAK": "LV", "SD": "LAC", "STL": "LA"}


def nfl_team(code: str | None) -> str | None:
    if not code:
        return None
    code = code.upper()
    return TEAM_FIX.get(code, code)


@dataclass
class RosterSpot:
    platform_id: str
    name: str
    position: str
    slot: str           # QB, RB, WR, TE, FLEX, SUPERFLEX, K, DST, BENCH, IR ...
    starter: bool
    player_id: str | None = None  # nflverse gsis id, or DST_<team>


@dataclass
class LeagueTeam:
    team_id: str
    name: str
    owner: str = ""
    roster: list[RosterSpot] = field(default_factory=list)


@dataclass
class League:
    platform: str
    league_id: str
    name: str
    season: int
    scoring: Scoring
    teams: dict[str, LeagueTeam]
    matchups: list[tuple[str, str]]  # this week's (team_id_a, team_id_b)
    week: int
    lineup_slots: list[str] = field(default_factory=list)
    roster_size: int | None = None  # active roster spots (starters + bench, not IR/taxi); None = unknown

    def roster_frame(self) -> pd.DataFrame:
        rows = []
        for t in self.teams.values():
            for s in t.roster:
                rows.append({"team_id": t.team_id, "team_name": t.name, "platform_id": s.platform_id,
                             "player_id": s.player_id, "name": s.name, "position": s.position, "slot": s.slot,
                             "starter": s.starter})
        return pd.DataFrame(rows)


@dataclass
class SeasonInfo:
    """Everything needed to rebuild standings and simulate the rest of a league's season."""
    reg_season_end: int                      # last regular-season week
    playoff_teams: int
    playoff_rounds: list[list[int]]          # NFL weeks per playoff round, e.g. [[15], [16], [17]]
    # Completed weeks: one row per team per week (week, team_id, opp_id, points). opp_id None = no game.
    results: list[dict] = field(default_factory=list)
    # Per completed week and team, every rostered player's (position, points): feeds max possible points.
    week_points: dict[int, dict[str, list[tuple[str, float]]]] = field(default_factory=dict)
    schedule: dict[int, list[tuple[str, str]]] = field(default_factory=dict)  # current + future reg-season weeks
    median_game: bool = False                # extra W/L each week vs the league median score
    divisions: dict[str, int] = field(default_factory=dict)  # team_id -> division (empty = none)
    seeding: str = "record"                  # "record" (wins, then points for) or "points" (points for)


def id_map(column: str, pool: pd.DataFrame | None = None) -> dict[str, str]:
    """platform id -> gsis id, from the DynastyProcess crosswalk plus current nflverse rosters."""
    ids = load_player_ids()
    m = ids[[column, "gsis_id"]].dropna()
    out = dict(zip(m[column].astype(str).str.replace(r"\.0$", "", regex=True), m.gsis_id))
    if pool is not None and column in pool:
        p = pool[[column, "player_id"]].dropna()
        out.update(dict(zip(p[column].astype(str).str.replace(r"\.0$", "", regex=True), p.player_id)))
    return out


SUFFIX_RE = re.compile(r"\b(jr|sr|ii|iii|iv|v)\b")


def _name_key(name) -> str:
    s = re.sub(r"[^a-z ]", "", str(name or "").lower().replace("-", " "))
    return " ".join(SUFFIX_RE.sub("", s).split())


class NameMatcher:
    """Last-resort platform player -> gsis id by name, for players neither id crosswalk links yet (newly signed
    kickers, call-ups): name + team + position, else name + position. Only a unique match counts."""

    def __init__(self, pool: pd.DataFrame | None):
        self.by_team, self.by_pos = {}, {}
        if pool is None or not len(pool):
            return
        for pid, nm, team, pos in zip(pool.player_id, pool.name, pool.team, pool.position):
            k = _name_key(nm)
            for d, key in ((self.by_team, (k, team, pos)), (self.by_pos, (k, pos))):
                d[key] = pid if key not in d else None   # None marks an ambiguous name

    def __call__(self, name, team, position) -> str | None:
        k = _name_key(name)
        if not k:
            return None
        return self.by_team.get((k, team, position)) or self.by_pos.get((k, position))
