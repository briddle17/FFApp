"""Pre-kickoff lineup alerts: a starter in your platform lineup who will not (or may not) play.

Sources, freshest first:
  * ESPN's injury feed (injuries.fetch_feed): status changes during the week and game-day inactives
    ("INACTIVE"), published about 90 minutes before each kickoff;
  * the app's own weekly projections: nflverse injury report and roster status (Out, Doubtful, IR), byes,
    and whether the game has already kicked off (locked: nothing to fix any more).
The lineup itself is re-read from Sleeper / ESPN at every check (api.alerts_job), so a swap you have already
made clears the alert.

Levels: "out" (Out, Inactive, IR / PUP / NFI, suspended, bye, not on an NFL roster), "doubtful", and
"questionable" (a heads-up: worth a pivot when his game is late and safer options remain).
Each alert suggests the best eligible bench player whose game has not started, and the best free agent when
he would be a real upgrade on the bench option.
"""
from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pandas as pd

from .leagues.base import League, LeagueTeam
from .optimizer import eligible

ET = ZoneInfo("America/New_York")
OUT_DESIGNATIONS = {"OUT", "INACTIVE", "IR", "IR-R", "PUP", "PUP-R", "NFI", "NFI-R", "SUSPENSION", "RESERVE-SUS"}
OUT_REPORT = {"Out", "IR", "Inactive", "PUP", "Sus"}
SKIP_SLOTS = {"BENCH", "IR", "TAXI"}
FA_MARGIN = 1.0     # a free agent is suggested only if he beats the best bench option by this many points


def kickoffs(games: pd.DataFrame, season: int, week: int) -> dict[str, datetime]:
    """team -> kickoff (UTC) for this week's regular-season games."""
    g = games[(games.season == season) & (games.week == week) & (games.game_type == "REG")]
    out = {}
    for r in g.itertuples():
        try:
            t = datetime.strptime(f"{r.gameday} {r.gametime or '13:00'}", "%Y-%m-%d %H:%M").replace(tzinfo=ET)
        except (TypeError, ValueError):
            continue
        for team in (r.home_team, r.away_team):
            out[team] = t.astimezone(timezone.utc)
    return out


def _status(pid: str, row: dict | None, feed: dict) -> tuple[str | None, str, str]:
    """(level, status label, source) for one player, or (None, ...) if nothing is wrong."""
    if row is None:
        return "out", "Not found", "projections"
    if row.get("injury") == "BYE":
        return "out", "Bye", "schedule"
    f = feed.get(pid)
    if f:
        d = (f.get("designation") or "").upper()
        if d in OUT_DESIGNATIONS:
            return "out", d.title() if d not in ("IR", "IR-R", "PUP-R", "NFI-R") else d, "ESPN"
        if d == "DOUBTFUL":
            return "doubtful", "Doubtful", "ESPN"
    inj = row.get("injury") if isinstance(row.get("injury"), str) else ""
    if inj in OUT_REPORT:
        return "out", inj, "injury report"
    if inj == "Doubtful":
        return "doubtful", "Doubtful", "injury report"
    if f and (f.get("designation") or "").upper() == "QUESTIONABLE" or inj == "Questionable":
        return "questionable", "Questionable", "ESPN" if f else "injury report"
    if not isinstance(row.get("game_id"), str) or not row.get("game_id"):
        return "out", "No game", "schedule"
    return None, "", ""


def _playable(row: dict | None, feed: dict, pid: str) -> bool:
    if row is None or row.get("locked") or row.get("injury") == "BYE" or not isinstance(row.get("game_id"), str):
        return False
    lvl, _, _ = _status(pid, row, feed)
    return lvl is None or lvl == "questionable"


def team_alerts(league: League, team: LeagueTeam, proj: pd.DataFrame, feed: dict, kick: dict[str, datetime],
                now: datetime | None = None, free_agents: bool = True) -> list[dict]:
    now = now or datetime.now(timezone.utc)
    p = proj.drop_duplicates("player_id").set_index("player_id")
    rows = {pid: r for pid, r in zip(p.index, p.to_dict("records"))}
    rostered = {s.player_id for t in league.teams.values() for s in t.roster if s.player_id}
    bench = [s for s in team.roster if not s.starter and s.slot == "BENCH"]
    out = []
    for s in team.roster:
        if not s.starter or s.slot in SKIP_SLOTS:
            continue
        row = rows.get(s.player_id)
        if row is not None and bool(row.get("locked")):
            continue  # his game has started: nothing to change
        level, label, source = _status(s.player_id, row, feed)
        if level is None:
            continue
        team_code = (row or {}).get("team")
        ko = kick.get(team_code)
        # Best eligible replacement whose game has not started.
        opts = [(b, rows.get(b.player_id)) for b in bench if eligible(s.slot, b.position)]
        opts = [(b, r) for b, r in opts if _playable(r, feed, b.player_id)]
        best = max(opts, key=lambda x: x[1].get("proj") or 0, default=None)
        fa = None
        if free_agents:
            pool = p[~p.index.isin(rostered)]
            pool = pool[pool.position.map(lambda x: eligible(s.slot, x)) & ~pool.locked.fillna(False).astype(bool)]
            pool = pool[pool.game_id.notna() & ~pool.injury.fillna("").isin(OUT_REPORT | {"Doubtful", "BYE"})]
            pool = pool[[(feed.get(i, {}).get("designation") or "").upper() not in OUT_DESIGNATIONS | {"DOUBTFUL"}
                         for i in pool.index]]
            if len(pool):
                top = pool.proj.idxmax()
                bench_pts = (best[1].get("proj") or 0) if best else 0.0
                if pool.proj[top] > bench_pts + FA_MARGIN:
                    fa = {"player_id": top, "name": pool.name[top], "position": pool.position[top],
                          "team": pool.team[top], "proj": float(pool.proj[top])}
        info = feed.get(s.player_id, {})
        out.append({
            "id": f"{league.platform}:{league.league_id}:{team.team_id}:{s.player_id}:{label}",
            "level": level, "status": label, "source": source,
            "player": {"player_id": s.player_id, "name": s.name, "position": s.position, "team": team_code,
                       "slot": s.slot, "proj": None if row is None else float(row.get("proj") or 0.0)},
            "detail": " ".join(x for x in (info.get("body"), info.get("comment")) if isinstance(x, str) and x)[:240] or None,
            "kickoff": ko.isoformat() if ko else None,
            "minutes_to_kickoff": None if ko is None else int((ko - now).total_seconds() // 60),
            "bench": None if best is None else {"player_id": best[0].player_id, "name": best[0].name,
                                                "position": best[0].position, "team": best[1].get("team"),
                                                "proj": float(best[1].get("proj") or 0.0)},
            "free_agent": fa,
        })
    order = {"out": 0, "doubtful": 1, "questionable": 2}
    return sorted(out, key=lambda a: (order[a["level"]], a["minutes_to_kickoff"] if a["minutes_to_kickoff"] is not None else 10 ** 6))


def feed_by_player(parsed: pd.DataFrame) -> dict:
    if parsed is None or not len(parsed) or "player_id" not in parsed:
        return {}
    d = parsed[parsed.player_id.notna()].drop_duplicates("player_id")
    return {r["player_id"]: r for r in d.to_dict("records")}


def next_kickoff(kick: dict[str, datetime], now: datetime | None = None) -> datetime | None:
    now = now or datetime.now(timezone.utc)
    later = [t for t in kick.values() if t > now]
    return min(later) if later else None
