"""NBA calendar: Sleeper week numbers -> dates, and the schedule (tipoff times) per team.

Weeks (checked against Sleeper's own game list for 2026 weeks 1-6, 296 of 296 games identical):
  * Sleeper weeks run Monday-Sunday in US Eastern time; a game belongs to the week of its ET calendar date.
  * Week 1 is partial: the season opened Tuesday 2026-10-20, so week 1 = Tue Oct 20 - Sun Oct 25 and week 2 is
    the first full Monday-Sunday week (Oct 26 - Nov 1). /state/nba "season_start_date" is that opening day.

Schedule source: ESPN's public per-team schedule (site.api.espn.com .../teams/<code>/schedule?season=2027), 30
small calls merged and cached on disk. The NBA's own file (cdn.nba.com/static/json/staticData/scheduleLeagueV2.json)
answers 403 Access Denied to a plain script client (it wants browser headers), so it is not used. ESPN's season
number is the END year of the season (2026-27 = 2027) and its team codes differ from Sleeper's.

Team codes (everything is normalized to Sleeper's NBA codes, which are the NBA tricodes):
    ESPN GS   -> GSW      ESPN NO   -> NOP      ESPN NY -> NYK      ESPN SA -> SAS
    ESPN UTAH -> UTA      ESPN WSH  -> WAS      the other 24 are identical (ATL BKN BOS CHA CHI CLE DAL DEN
    DET HOU IND LAC LAL MEM MIA MIL MIN OKC ORL PHI PHX POR SAC TOR). Common aliases (BRK, CHO, NOR, PHO,
    SAN, GOS, UTH) are accepted too.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import requests

from ..config import CACHE_DIR

SEASON_START = date(2026, 10, 20)        # Sleeper /state/nba season_start_date (opening night)
ESPN_BASE = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
SCHEDULE_TTL_HOURS = 12
SLEEPER_TEAMS = ("ATL", "BKN", "BOS", "CHA", "CHI", "CLE", "DAL", "DEN", "DET", "GSW", "HOU", "IND", "LAC", "LAL",
                 "MEM", "MIA", "MIL", "MIN", "NOP", "NYK", "OKC", "ORL", "PHI", "PHX", "POR", "SAC", "SAS", "TOR",
                 "UTA", "WAS")
# schedule source / alias code -> Sleeper code
TEAM_FIX = {"GS": "GSW", "NO": "NOP", "NY": "NYK", "SA": "SAS", "UTAH": "UTA", "WSH": "WAS",
            "BRK": "BKN", "CHO": "CHA", "NOR": "NOP", "PHO": "PHX", "GOS": "GSW", "UTH": "UTA", "SAN": "SAS"}
SLEEPER_TO_ESPN = {"GSW": "GS", "NOP": "NO", "NYK": "NY", "SAS": "SA", "UTA": "UTAH", "WAS": "WSH"}


def nba_team(code: str | None) -> str | None:
    """Any platform's NBA team code -> Sleeper's (see the module docstring). None / "" -> None."""
    if not code:
        return None
    code = code.upper()
    return TEAM_FIX.get(code, code)


# --- time zone ---------------------------------------------------------------------------------------------

def _nth_sunday(year: int, month: int, n: int) -> date:
    d = date(year, month, 1)
    d += timedelta(days=(6 - d.weekday()) % 7)      # first Sunday
    return d + timedelta(weeks=n - 1)


def to_eastern(ts: datetime) -> datetime:
    """An aware datetime -> US Eastern wall-clock time. Uses the OS time zone database when there is one
    (Windows Python ships without it unless `tzdata` is installed) and otherwise the US rule: DST runs from
    the 2nd Sunday of March 2:00 to the 1st Sunday of November 2:00 local."""
    try:
        return ts.astimezone(ZoneInfo("America/New_York"))
    except Exception:
        utc = ts.astimezone(timezone.utc)
        start = datetime.combine(_nth_sunday(utc.year, 3, 2), datetime.min.time(), timezone.utc) + timedelta(hours=7)
        end = datetime.combine(_nth_sunday(utc.year, 11, 1), datetime.min.time(), timezone.utc) + timedelta(hours=6)
        off = -4 if start <= utc < end else -5
        return utc.astimezone(timezone(timedelta(hours=off)))


def _aware(ts: datetime) -> datetime:
    """Naive datetimes are read as US Eastern (how a person types a tipoff)."""
    if ts.tzinfo is not None:
        return ts
    try:
        return ts.replace(tzinfo=ZoneInfo("America/New_York"))
    except Exception:
        probe = ts.replace(tzinfo=timezone.utc)
        return ts.replace(tzinfo=to_eastern(probe).tzinfo)


# --- weeks -------------------------------------------------------------------------------------------------

def week_range(week: int, season_start: date = SEASON_START) -> tuple[date, date]:
    """(first day, last day) of a Sleeper week. Week 1 starts on `season_start` (the opening day), every later
    week is Monday-Sunday."""
    monday = season_start - timedelta(days=season_start.weekday()) + timedelta(weeks=week - 1)
    return max(monday, season_start), monday + timedelta(days=6)


def week_of(day: date | datetime, season_start: date = SEASON_START) -> int:
    """The Sleeper week a US Eastern calendar date falls in (<= 0 before the season)."""
    if isinstance(day, datetime):
        day = to_eastern(_aware(day)).date()
    monday = season_start - timedelta(days=season_start.weekday())
    return (day - monday).days // 7 + 1


# --- schedule ----------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Game:
    game_id: str
    tipoff: datetime        # aware, UTC
    home: str               # Sleeper team codes
    away: str
    status: str = ""        # schedule source's status name, e.g. STATUS_SCHEDULED / STATUS_FINAL

    @property
    def day(self) -> date:
        """US Eastern calendar date of tipoff: what decides the Sleeper week."""
        return to_eastern(self.tipoff).date()

    def opponent(self, team: str) -> str:
        return self.away if team == self.home else self.home


class Schedule:
    """Every game of a season, indexed by team (Sleeper codes) and sorted by tipoff."""

    def __init__(self, games: list[Game], season_start: date = SEASON_START):
        self.season_start = season_start
        by_id = {g.game_id: g for g in games}
        self.games = sorted(by_id.values(), key=lambda g: (g.tipoff, g.game_id))
        self.by_team: dict[str, list[Game]] = {}
        for g in self.games:
            for t in (g.home, g.away):
                self.by_team.setdefault(t, []).append(g)

    def games_in_week(self, team: str, week: int) -> list[Game]:
        lo, hi = week_range(week, self.season_start)
        return [g for g in self.by_team.get(nba_team(team), []) if lo <= g.day <= hi]

    def next_game(self, team: str, after: datetime) -> Game | None:
        """First game of `team` that tips off strictly after `after` (naive = US Eastern)."""
        after = _aware(after)
        for g in self.by_team.get(nba_team(team), []):
            if g.tipoff > after:
                return g
        return None

    def week_games(self, week: int) -> list[Game]:
        lo, hi = week_range(week, self.season_start)
        return [g for g in self.games if lo <= g.day <= hi]


def parse_team_schedule(payload: dict) -> list[Game]:
    """ESPN's /teams/<code>/schedule JSON -> Games (codes normalized to Sleeper's)."""
    out = []
    for e in payload.get("events") or []:
        comp = (e.get("competitions") or [{}])[0]
        sides = {c.get("homeAway"): nba_team((c.get("team") or {}).get("abbreviation"))
                 for c in comp.get("competitors") or []}
        if not (sides.get("home") and sides.get("away") and e.get("date")):
            continue
        tip = datetime.fromisoformat(e["date"].replace("Z", "+00:00")).astimezone(timezone.utc)
        out.append(Game(str(e["id"]), tip, sides["home"], sides["away"],
                        ((comp.get("status") or {}).get("type") or {}).get("name", "")))
    return out


def _season_year(season: int) -> int:
    """Sleeper season 2026 = the 2026-27 NBA season = ESPN season 2027."""
    return int(season) + 1


def load_schedule(season: int = 2026, force: bool = False, season_start: date = SEASON_START) -> Schedule:
    """The season's schedule, cached in data_cache/nba_schedule_<season>.json for SCHEDULE_TTL_HOURS (tipoffs
    move and finished games flip to final, so it is not kept forever). Falls back to a stale cache if ESPN
    is unreachable."""
    path = CACHE_DIR / f"nba_schedule_{season}.json"
    fresh = path.exists() and (time.time() - path.stat().st_mtime) / 3600 < SCHEDULE_TTL_HOURS
    if force or not fresh:
        try:
            rows = []
            for team in SLEEPER_TEAMS:
                r = requests.get(f"{ESPN_BASE}/teams/{SLEEPER_TO_ESPN.get(team, team)}/schedule",
                                 params={"season": _season_year(season)}, timeout=30)
                r.raise_for_status()
                rows += [[g.game_id, g.tipoff.isoformat(), g.home, g.away, g.status]
                         for g in parse_team_schedule(r.json())]
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(rows))
            tmp.replace(path)
        except requests.RequestException:
            if not path.exists():
                raise
    return schedule_from_rows(json.loads(path.read_text()), season_start)


def schedule_from_rows(rows: list, season_start: date = SEASON_START) -> Schedule:
    return Schedule([Game(r[0], datetime.fromisoformat(r[1]), r[2], r[3], r[4] if len(r) > 4 else "")
                     for r in rows], season_start)


def games_in_week(team: str, week: int, schedule: Schedule | None = None) -> list[Game]:
    """`team`'s games in a Sleeper week, in tipoff order. `schedule` defaults to the cached season schedule."""
    return (schedule or load_schedule()).games_in_week(team, week)


def next_game(team: str, after: datetime, schedule: Schedule | None = None) -> Game | None:
    """`team`'s first game strictly after `after` (aware, or naive = US Eastern)."""
    return (schedule or load_schedule()).next_game(team, after)
