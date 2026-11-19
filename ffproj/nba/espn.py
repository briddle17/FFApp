"""ESPN single-game box score (public site API), the fallback when the daily hoopR release lags a game.

hoopR (ffproj.nba.data) is refreshed about once a day, so a game that finished tonight has no box score there
until tomorrow. ESPN's /summary?event=<id> has it minutes after the final buzzer (and partial totals while the
game is on), in the same ESPN ids the rest of the NBA code uses. Finished games never change, so they are cached
forever in data_cache/nba_espn_box/<id>.json; live and not-started games are never cached.
"""
from __future__ import annotations

import json

import requests

from ..config import CACHE_DIR
from .calendar import ESPN_BASE, nba_team

BOX_DIR = CACHE_DIR / "nba_espn_box"


def _pair(v: str | None) -> tuple[float, float]:
    """"5-12" -> (5, 12)."""
    try:
        a, b = str(v).split("-")
        return float(a), float(b)
    except (ValueError, TypeError):
        return 0.0, 0.0


def parse_summary(payload: dict) -> dict:
    """ESPN /summary JSON -> {"state": "pre" | "in" | "post", "completed": bool, "rows": [player lines]}.
    A line: athlete_id (str), name, team (Sleeper code), starter, dnp, minutes, pts, reb, ast, stl, blk, tov, tpm,
    fgm, fga, ftm, fta. Rows exist only once the game has started."""
    comp = ((payload.get("header") or {}).get("competitions") or [{}])[0]
    st = (comp.get("status") or {}).get("type") or {}
    rows = []
    for side in (payload.get("boxscore") or {}).get("players") or []:
        team = nba_team((side.get("team") or {}).get("abbreviation"))
        for blk in side.get("statistics") or []:
            keys = blk.get("keys") or []
            for a in blk.get("athletes") or []:
                vals = dict(zip(keys, a.get("stats") or []))
                dnp = bool(a.get("didNotPlay")) or not vals
                fgm, fga = _pair(vals.get("fieldGoalsMade-fieldGoalsAttempted"))
                tpm, _ = _pair(vals.get("threePointFieldGoalsMade-threePointFieldGoalsAttempted"))
                ftm, fta = _pair(vals.get("freeThrowsMade-freeThrowsAttempted"))

                def num(k):
                    try:
                        return float(vals.get(k) or 0)
                    except ValueError:
                        return 0.0
                minutes = num("minutes")
                rows.append({"athlete_id": str((a.get("athlete") or {}).get("id")),
                             "name": (a.get("athlete") or {}).get("displayName"), "team": team,
                             "starter": bool(a.get("starter")), "dnp": dnp or minutes <= 0, "minutes": minutes,
                             "pts": num("points"), "reb": num("rebounds"), "ast": num("assists"),
                             "stl": num("steals"), "blk": num("blocks"), "tov": num("turnovers"), "tpm": tpm,
                             "fgm": fgm, "fga": fga, "ftm": ftm, "fta": fta})
    return {"state": st.get("state", "pre"), "completed": bool(st.get("completed")), "rows": rows,
            "frac_left": _frac_left(comp.get("status") or {}, st.get("state"))}


def _frac_left(status: dict, state: str | None) -> float | None:
    """Share of a 48-minute game still to play from ESPN's period and clock (None when not in progress or the
    clock is missing). Overtime counts only the clock left in that period (5 minutes = 0.104 of a game)."""
    if state != "in":
        return None
    try:
        period = int(status.get("period"))
        clock = status.get("clock")
        if clock is None:
            m, sec = str(status.get("displayClock")).split(":")
            clock = int(m) * 60 + float(sec)
        clock = float(clock)
    except (TypeError, ValueError):
        return None
    left = (4 - period) * 720 + clock if period <= 4 else clock
    return max(0.0, min(1.0, left / 2880.0))


def fetch_box(game_id: str, force: bool = False) -> dict:
    """parse_summary of one game. Raises requests.RequestException when ESPN is unreachable."""
    path = BOX_DIR / f"{game_id}.json"
    if path.exists() and not force:
        return json.loads(path.read_text(encoding="utf-8"))
    r = requests.get(f"{ESPN_BASE}/summary", params={"event": game_id}, timeout=30)
    r.raise_for_status()
    out = parse_summary(r.json())
    if out["completed"]:
        BOX_DIR.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(out), encoding="utf-8")
        tmp.replace(path)
    return out
