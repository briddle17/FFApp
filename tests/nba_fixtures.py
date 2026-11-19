"""A tiny synthetic NBA week for the week-state / lock-in / API tests (no network).

Week 5 (Mon Nov 16 - Sun Nov 22 2026), two real-looking clubs and four rosters' worth of players:
  LAL: Mon 16 (final), Tue 17 (final), Thu 19 (future)        BOS: Mon 16 (final), Wed 18, Fri 20 (future)
"Now" is Tue Nov 17 23:30 ET. League: slots PG, SG; scoring pts 0.5 (+ the usual bonuses), everything else 0 here.
Roster 1 ("me", username "me"): p1 PG (LAL), p2 SG (BOS), bench p5 (LAL).  Roster 2: p3 PG (BOS), p4 SG (LAL).
"""
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from ffproj.nba import calendar as cal
from ffproj.nba import model as M
from ffproj.nba import service as S
from ffproj.nba import sleeper as sl

SS = {"ast": 1.0, "blk": 2.0, "bonus_pt_40p": 2.0, "bonus_pt_50p": 2.0, "dd": 1.0, "ff": -2.0, "pts": 0.5,
      "reb": 1.0, "stl": 2.0, "td": 2.0, "tf": -2.0, "to": -1.0, "tpm": 0.5}


def utc(day, hour_et):
    """Nov `day` 2026 at `hour_et` Eastern (EST, UTC-5 after Nov 1) -> aware UTC."""
    return datetime(2026, 11, day, hour_et + 5, 0, tzinfo=timezone.utc) if hour_et + 5 < 24 else \
        datetime(2026, 11, day + 1, hour_et + 5 - 24, 0, tzinfo=timezone.utc)


NOW = utc(17, 23)                                   # Tue 11:00pm ET, after both Tuesday games' hoopR rows exist
GAMES = [cal.Game("g_lal_mon", utc(16, 19), "LAL", "BOS", "STATUS_FINAL"),
         cal.Game("g_lal_tue", utc(17, 19), "LAL", "BKN", "STATUS_FINAL"),
         cal.Game("g_lal_thu", utc(19, 19), "LAL", "MIA", "STATUS_SCHEDULED"),
         cal.Game("g_bos_wed", utc(18, 19), "BOS", "ATL", "STATUS_SCHEDULED"),
         cal.Game("g_bos_fri", utc(20, 19), "BOS", "NYK", "STATUS_SCHEDULED")]
# BOS's Monday game is the LAL game above (BOS is its away side).

META = {"p1": {"full_name": "Pat One", "position": "PG", "fantasy_positions": ["PG"], "team": "LAL"},
        "p2": {"full_name": "Sam Two", "position": "SG", "fantasy_positions": ["SG"], "team": "BOS",
               "injury_status": "Questionable"},
        "p3": {"full_name": "Tom Three", "position": "PG", "fantasy_positions": ["PG"], "team": "BOS"},
        "p4": {"full_name": "Dan Four", "position": "SG", "fantasy_positions": ["SG"], "team": "LAL"},
        "p5": {"full_name": "Bo Five", "position": "PG", "fantasy_positions": ["PG", "SG"], "team": "LAL"}}
AID = {"p1": "a1", "p2": "a2", "p3": "a3", "p4": "a4", "p5": "a5"}

# hoopR box rows (pts only): (athlete, game, points played)
BOX = [("a1", "g_lal_mon", 30), ("a1", "g_lal_tue", 20),      # p1: 15.0 then 10.0
       ("a2", "g_lal_mon", 44),                               # p2: 22 + 2 (40+) = 24.0
       ("a3", "g_lal_mon", 20),                               # p3: 10.0
       ("a4", "g_lal_mon", 16), ("a4", "g_lal_tue", 36),      # p4: 8.0 then 18.0
       ("a5", "g_lal_mon", 14), ("a5", "g_lal_tue", 14)]      # p5 (bench): 7.0, 7.0


def league(credited=None, subs=None, week=5):
    """(NbaLeague, substitution hints). `credited` overrides players_points: {pid: points}."""
    c = {"p1": 15.0, "p2": 24.0, "p3": 10.0, "p4": 18.0, "p5": 7.0}
    c.update(credited or {})
    lg = {"league_id": "L1", "name": "Test League", "season": "2026", "settings": {},
          "roster_positions": ["PG", "SG", "BN", "BN", "IR"], "scoring_settings": SS}
    rosters = [{"roster_id": 1, "owner_id": "u1", "players": ["p1", "p2", "p5"], "starters": ["p1", "p2"], "settings": {}},
               {"roster_id": 2, "owner_id": "u2", "players": ["p3", "p4"], "starters": ["p3", "p4"], "settings": {}}]
    users = [{"user_id": "u1", "display_name": "me"}, {"user_id": "u2", "display_name": "rival"}]
    rows = []
    for rid, mid, starters, players in ((1, 1, ["p1", "p2"], ["p1", "p2", "p5"]), (2, 1, ["p3", "p4"], ["p3", "p4"])):
        rows.append({"roster_id": rid, "matchup_id": mid, "starters": starters,
                     "starters_points": [c[p] for p in starters], "points": sum(c[p] for p in starters),
                     "players": players, "players_points": {p: c[p] for p in players}})
    # p4 was moved into his slot between Monday's and Tuesday's games: Monday was played from the bench
    subs = {"p4": int(utc(17, 12).timestamp() * 1000)} if subs is None else subs
    return sl.build_league(lg, rosters, users, rows, week, META), {"substituted": subs, "starters_games": {}}


def calendar():
    return cal.Schedule(GAMES)


def box_frame():
    rows = []
    for aid, gid, pts in BOX:
        g = next(x for x in GAMES if x.game_id == gid)
        rows.append({"athlete_id": aid, "game_id": gid, "played": True, "points": float(pts), "rebounds": 0.0,
                     "assists": 0.0, "steals": 0.0, "blocks": 0.0, "turnovers": 0.0,
                     "three_point_field_goals_made": 0.0, "game_date": pd.Timestamp(cal.to_eastern(g.tipoff).date()),
                     "game_date_time": pd.Timestamp(cal.to_eastern(g.tipoff).replace(tzinfo=None)),
                     "season": 2027, "season_type": 2, "minutes": 30.0, "team_abbreviation": "LAL",
                     "athlete_display_name": aid})
    return pd.DataFrame(rows)


def projection(pts=24.0, n=200):
    """Constant samples: every future game scores `pts` points (0.5 each = pts/2 fantasy points)."""
    spec = [("a1", "g_lal_thu"), ("a4", "g_lal_thu"), ("a5", "g_lal_thu"), ("a2", "g_bos_wed"), ("a2", "g_bos_fri"),
            ("a3", "g_bos_wed"), ("a3", "g_bos_fri")]
    tip = {g.game_id: cal.to_eastern(g.tipoff).replace(tzinfo=None) for g in GAMES}
    rows = pd.DataFrame({"athlete_id": [a for a, _ in spec], "game_id": [g for _, g in spec],
                         "name": [a for a, _ in spec], "team": ["LAL" if g.startswith("g_lal") else "BOS" for _, g in spec],
                         "opp": ["MIA" if g == "g_lal_thu" else "ATL" for _, g in spec],
                         "home": True, "tipoff": [tip[g] for _, g in spec], "gno": 0, "p_play": 0.95,
                         "min_pred": 30.0, "pos": "G"})
    x = np.zeros((len(rows), n, len(M.STATS)), dtype=np.float32)
    x[..., M.S_IDX["pts"]] = pts
    return M.Projection(rows, x)


def inputs():
    from types import SimpleNamespace
    return S.Inputs(box_frame(), None, calendar(), SimpleNamespace(fitted_on="2026-11-17"), {}, META, AID, 0.0, {})
