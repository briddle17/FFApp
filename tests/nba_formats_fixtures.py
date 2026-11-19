"""A synthetic 6-team basketball week for the best-ball and categories tests (no network).

Week 5 (Mon Nov 16 - Sun Nov 22 2026). Six clubs, five players each: roster 1 ("me", username "me") and roster 2 hold
10 players each, 10 more are free agents. Slots PG SG SF PF C UTIL (+ 2 bench, 1 IR). "Now" is Tue Nov 17 23:00 ET:
Monday's and Tuesday's games are final (hoopR box), Wed-Sat are projections. Stat lines are drawn from archetypes
(guard / wing / big) with a fixed seed, so every test sees the same numbers.
"""
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import numpy as np
import pandas as pd

from ffproj.nba import calendar as cal
from ffproj.nba import model as M
from ffproj.nba import service as S
from ffproj.nba import sleeper as sl

SS = {"ast": 1.0, "blk": 2.0, "bonus_pt_40p": 2.0, "bonus_pt_50p": 2.0, "dd": 1.0, "ff": -2.0, "pts": 0.5,
      "reb": 1.0, "stl": 2.0, "td": 2.0, "tf": -2.0, "to": -1.0, "tpm": 0.5}
ARCH = {   # min pts reb ast stl blk tov tpm fga fg% fta ft%
    "G": (32, 22, 4, 7, 1.3, 0.3, 3.0, 2.8, 17, 0.45, 5, 0.85),
    "W": (30, 17, 6, 3, 1.0, 0.6, 1.8, 1.8, 13, 0.47, 3.5, 0.78),
    "B": (28, 14, 11, 2, 0.8, 1.8, 2.0, 0.3, 10, 0.58, 4.5, 0.65)}
TEAMS = ["LAL", "BOS", "NYK", "MIA", "ATL", "BKN"]
POS = [("PG", "G"), ("SG", "G"), ("SF", "W"), ("PF", "B"), ("C", "B")]   # position, archetype of a team's five players
SLOTS = ["PG", "SG", "SF", "PF", "C", "UTIL"]


def utc(day, hour_et):
    h = hour_et + 5
    return datetime(2026, 11, day, h, 0, tzinfo=timezone.utc) if h < 24 else datetime(2026, 11, day + 1, h - 24, 0,
                                                                                      tzinfo=timezone.utc)


NOW = utc(17, 23)
G = [("g1", 16, "LAL", "BOS"), ("g2", 16, "NYK", "MIA"), ("g3", 17, "ATL", "BKN"),
     ("g4", 18, "LAL", "NYK"), ("g5", 18, "BOS", "ATL"), ("g6", 18, "MIA", "BKN"),
     ("g7", 19, "LAL", "MIA"), ("g8", 19, "NYK", "BOS"), ("g9", 20, "ATL", "MIA"), ("g10", 20, "BKN", "LAL"),
     ("g11", 21, "NYK", "ATL"), ("g12", 21, "BOS", "BKN")]
FINAL = {"g1", "g2", "g3"}
# week 6 (rest of season for the waiver horizon): three games on each of two days
G6 = [("g13", 23, "LAL", "ATL"), ("g14", 23, "BOS", "MIA"), ("g15", 23, "NYK", "BKN"),
      ("g16", 25, "LAL", "BOS"), ("g17", 25, "NYK", "MIA"), ("g18", 25, "ATL", "BKN")]
GAMES = [cal.Game(i, utc(d, 19) if d < 30 else utc(d, 19), h, a, "STATUS_FINAL" if i in FINAL else "STATUS_SCHEDULED")
         for i, d, h, a in G + G6]
# players: pid "p<k>", aid "a<k>"; team t has players 5t..5t+4. rosters: me = teams 0,1; opp = teams 2,3; the rest free
PLAYERS = []
for t, team in enumerate(TEAMS):
    for k, (pos, arch) in enumerate(POS):
        i = 5 * t + k
        PLAYERS.append({"pid": f"p{i}", "aid": f"a{i}", "name": f"Player {i}", "team": team, "pos": pos, "arch": arch})
ME = [p["pid"] for p in PLAYERS[0:10]]
OPP = [p["pid"] for p in PLAYERS[10:20]]
FREE = [p["pid"] for p in PLAYERS[20:30]]
AID = {p["pid"]: p["aid"] for p in PLAYERS}
META = {p["pid"]: {"full_name": p["name"], "position": p["pos"], "fantasy_positions": [p["pos"]], "team": p["team"],
                   "active": True} for p in PLAYERS}


def _line(rng, arch, n, scale=1.0):
    """[n, 12] stat lines (M.STATS order) for one game of an archetype, n sims."""
    mn, pts, reb, ast, stl, blk, tov, tpm, fga, fgp, fta, ftp = ARCH[arch]
    minutes = np.clip(rng.normal(mn, 5, n), 0, 46)
    sc = minutes / mn
    out = np.zeros((n, len(M.STATS)))
    fgm_att = rng.poisson(fga * sc)
    fgm = rng.binomial(fgm_att, fgp)
    ft_att = rng.poisson(fta * sc)
    ftm = rng.binomial(ft_att, ftp)
    tpm_ = np.minimum(rng.poisson(tpm * sc), fgm)
    out[:, M.S_IDX["min"]] = minutes
    out[:, M.S_IDX["fga"]], out[:, M.S_IDX["fgm"]] = fgm_att, fgm
    out[:, M.S_IDX["fta"]], out[:, M.S_IDX["ftm"]] = ft_att, ftm
    out[:, M.S_IDX["tpm"]] = tpm_
    out[:, M.S_IDX["pts"]] = 2 * fgm + tpm_ + ftm
    for s, mu in (("reb", reb), ("ast", ast), ("stl", stl), ("blk", blk), ("tov", tov)):
        out[:, M.S_IDX[s]] = rng.poisson(mu * sc * scale)
    return out


def tip_et(g):
    return cal.to_eastern(g.tipoff).replace(tzinfo=None)


def box_frame():
    """hoopR rows: one past week of games for everybody (season means) plus this week's three finals."""
    rng = np.random.default_rng(7)
    rows = []

    def add(p, gid, when, line):
        rows.append({"athlete_id": p["aid"], "game_id": gid, "played": True, "minutes": line[0], "points": line[1],
                     "rebounds": line[2], "assists": line[3], "steals": line[4], "blocks": line[5],
                     "turnovers": line[6], "three_point_field_goals_made": line[7], "field_goals_made": line[8],
                     "field_goals_attempted": line[9], "free_throws_made": line[10],
                     "free_throws_attempted": line[11], "game_date": pd.Timestamp(when.date()),
                     "game_date_time": pd.Timestamp(when), "season": 2027, "season_type": 2,
                     "team_abbreviation": p["team"], "athlete_display_name": p["name"]})

    def vec(s):      # [12] STATS order -> box order
        i = M.S_IDX
        return [s[i["min"]], s[i["pts"]], s[i["reb"]], s[i["ast"]], s[i["stl"]], s[i["blk"]], s[i["tov"]],
                s[i["tpm"]], s[i["fgm"]], s[i["fga"]], s[i["ftm"]], s[i["fta"]]]
    for p in PLAYERS:
        for d in range(8):          # eight earlier games
            add(p, f"old{d}", datetime(2026, 11, 8 + d, 19), vec(_line(rng, p["arch"], 1)[0]))
    for gid in FINAL:
        g = next(x for x in GAMES if x.game_id == gid)
        for p in PLAYERS:
            if p["team"] in (g.home, g.away):
                add(p, gid, tip_et(g), vec(_line(rng, p["arch"], 1)[0]))
    return pd.DataFrame(rows)


def projection(n=300, seed=3, injured=(), week=5):
    """Samples for every player's games of `week` (5 = this week, 6 = the rest-of-season stand-in) without a box
    score. Sim k is one world: a shared per-game pace factor."""
    rng = np.random.default_rng(seed)
    weeks = {week} if isinstance(week, int) else set(week)
    spec, mats = [], []
    pace = {g.game_id: np.exp(0.04 * rng.standard_normal(n)) for g in GAMES}
    for g in GAMES:
        if g.game_id in FINAL or cal.week_of(tip_et(g).date()) not in weeks:
            continue
        for p in PLAYERS:
            if p["team"] not in (g.home, g.away):
                continue
            x = _line(rng, p["arch"], n)
            x[:, 1:] *= pace[g.game_id][:, None]
            if p["pid"] in injured:
                x[:] = 0.0
            spec.append((p, g))
            mats.append(x)
    rows = pd.DataFrame({"athlete_id": [p["aid"] for p, _ in spec], "game_id": [g.game_id for _, g in spec],
                         "name": [p["name"] for p, _ in spec], "team": [p["team"] for p, _ in spec],
                         "opp": [g.away if p["team"] == g.home else g.home for p, g in spec], "home": True,
                         "tipoff": [tip_et(g) for _, g in spec], "gno": 0, "p_play": 0.95, "min_pred": 30.0,
                         "pos": [p["pos"] for p, _ in spec]})
    return M.Projection(rows, np.stack(mats).astype(np.float32))


def league(settings=None, starters_me=None):
    """(NbaLeague) with `settings` merged into the league settings."""
    lg = {"league_id": "L1", "name": "Test League", "season": "2026", "settings": {"game_mode": 1, **(settings or {})},
          "roster_positions": SLOTS + ["BN", "BN", "IR"], "scoring_settings": SS}
    st_me = starters_me or ["p0", "p1", "p2", "p3", "p4", "p5"]
    rosters = [{"roster_id": 1, "owner_id": "u1", "players": ME, "starters": st_me, "settings": {}},
               {"roster_id": 2, "owner_id": "u2", "players": OPP, "starters": OPP[:6], "settings": {}}]
    users = [{"user_id": "u1", "display_name": "me"}, {"user_id": "u2", "display_name": "rival"}]
    rows = [{"roster_id": 1, "matchup_id": 1, "starters": st_me, "players": ME, "points": 0.0,
             "starters_points": [0.0] * 6, "players_points": {}},
            {"roster_id": 2, "matchup_id": 1, "starters": OPP[:6], "players": OPP, "points": 0.0,
             "starters_points": [0.0] * 6, "players_points": {}}]
    return sl.build_league(lg, rosters, users, rows, 5, META)


def inputs():
    return S.Inputs(box_frame(), None, cal.Schedule(GAMES), SimpleNamespace(fitted_on="2026-11-17"), {}, META, AID,
                    0.0, {})
