"""League history: past weeks of a league as they stood, for grading decisions (Receipts) and reading the
waiver market (the FAAB advisor).

Validated in the research backtests (docs/DECISIONS.md, 2026-11-03): graded this way, the model's best lineup
at kickoff beat what managers started by +1.25 real points a week over 616 team-weeks, and the projected edge
of a pickup over his drop correlated +0.59 with the next four weeks.

Three things this module gets right that are easy to get wrong:

* What was known at kickoff (`kickoff_view`). Projections for a finished week are rebuilt from earlier games
  only (live.project_week), but they only have rows for players who played. A missing player was known out if
  his team had a bye, the Friday report listed him Out or Doubtful, or the NFL roster status had him on
  reserve, inactive (the game-day list, as the live lineup alerts use it), practice squad or cut: he projects
  0. Anyone else missing played the week before and was a surprise scratch: he keeps last week's projection,
  so neither the model nor the manager is credited with news nobody had. Without this the model "starts"
  players everyone knew were out and looks 2.4 points a week worse than managers.
* When a transaction counts (`effective_week`). Sleeper processes transaction week w's waivers on the Tuesday
  after week w's games, so a claim is made knowing week w and the player can first play in week w+1. A
  free-agent add counts from w+1 if it happened after week w's last game day, else from w.
* Who a team played (`team_weeks`): the matchup id pairs rosters each week.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd

ET = ZoneInfo("America/New_York")
OUT_REPORT = ("Out", "Doubtful")
OUT_ROSTER = ("RES", "INA", "DEV", "CUT", "RET")   # reserve (IR/PUP/NFI), inactive, practice squad, cut, retired


@dataclass
class TeamWeek:
    roster_id: str
    players: list[str]          # platform ids on the roster that week (starters and bench)
    starters: list[str]         # platform ids in lineup order ("0" = an empty slot)
    points: dict[str, float]    # platform id -> real points that week, league scoring
    total: float
    opponent: str | None = None


def team_weeks(matchups: list[dict]) -> dict[str, TeamWeek]:
    """One Sleeper week (GET /league/{id}/matchups/{week}) -> roster id -> TeamWeek. Empty if not played."""
    if not matchups or not any((m.get("points") or 0) > 0 for m in matchups):
        return {}
    out = {}
    for m in matchups:
        rid = str(m["roster_id"])
        out[rid] = TeamWeek(rid, list(m.get("players") or []), list(m.get("starters") or []),
                            {k: float(v or 0) for k, v in (m.get("players_points") or {}).items()},
                            float(m.get("custom_points") or m.get("points") or 0))
    pairs: dict = {}
    for m in matchups:
        if m.get("matchup_id") is not None:
            pairs.setdefault(m["matchup_id"], []).append(str(m["roster_id"]))
    for a_b in pairs.values():
        if len(a_b) == 2:
            out[a_b[0]].opponent, out[a_b[1]].opponent = a_b[1], a_b[0]
    return out


def last_game_day_ms(games: pd.DataFrame, season: int, week: int) -> float:
    """End of week `week`'s last game day (Eastern), in epoch milliseconds; +inf if the week has no games."""
    g = games[(games.season == season) & (games.week == week)]
    if g.empty:
        return float("inf")
    day = datetime.strptime(str(pd.to_datetime(g.gameday).max().date()), "%Y-%m-%d").replace(tzinfo=ET)
    return (day + timedelta(hours=23, minutes=59)).timestamp() * 1000


def effective_week(tx: dict, leg: int, season: int, games: pd.DataFrame) -> int:
    """First NFL week a transaction's player can play for his new team (see module docstring)."""
    if tx.get("type") == "waiver":
        return leg + 1
    return leg + 1 if (tx.get("created") or 0) > last_game_day_ms(games, season, leg) else leg


def known_out(injuries: pd.DataFrame, rosters: pd.DataFrame, week: int) -> set[str]:
    """gsis ids known not to play in `week`: the Friday report's Out / Doubtful and the NFL roster statuses
    in OUT_ROSTER. `injuries` / `rosters`: nflverse injuries and weekly rosters for the season."""
    out = set()
    if len(injuries):
        i = injuries[(injuries.week == week) & injuries.report_status.isin(OUT_REPORT)]
        out |= set(i.gsis_id.dropna())
    if len(rosters):
        r = rosters[(rosters.week == week) & rosters.status.isin(OUT_ROSTER)]
        out |= set(r.gsis_id.dropna())
    return out


def kickoff_view(proj: pd.DataFrame, prev: pd.DataFrame | None, out: set[str], playing: set[str]) -> pd.DataFrame:
    """What the model knew at kickoff of a finished week, indexed by player id: `proj` (pre-game), `position`,
    `team`, `game_id` and `late_scratch`. `proj` / `prev`: this week's and last week's projections (one row per
    player who played); `out`: known_out(); `playing`: NFL teams with a game this week."""
    cols = ["proj", "position", "team", "game_id"]
    now = proj[proj.game_id.notna()].drop_duplicates("player_id").set_index("player_id")[cols].assign(late_scratch=False)
    if prev is None or prev.empty:
        return now
    p = prev[prev.game_id.notna()].drop_duplicates("player_id").set_index("player_id")[cols]
    p = p.loc[p.index.difference(now.index)]
    p = p[p.team.isin(playing) & ~p.index.isin(out)]
    return pd.concat([now, p.assign(game_id=None, late_scratch=True)])
