import numpy as np
import pandas as pd

from ffproj import optimizer as O
from ffproj.leagues.base import League, LeagueTeam, RosterSpot
from ffproj.scoring import Scoring
from ffproj.variance import QGRID, VarianceModel


def _vm(sd_rb=1.0, sd_wr=8.0):
    vm = VarianceModel()
    z = np.quantile(np.random.default_rng(1).normal(size=20000), QGRID)
    for p, a in [("QB", 4.0), ("RB", sd_rb), ("WR", sd_wr), ("TE", 3.0)]:
        vm.sd_coef[p] = [a, 0.0]
        vm.zq[p] = z
    return vm


def _proj(rows):
    df = pd.DataFrame(rows)
    for c, v in [("opp", "X"), ("p10", 0.0), ("p90", 0.0), ("locked", False), ("injury", ""), ("actual", np.nan)]:
        if c not in df:
            df[c] = v
    df["game_id"] = df.get("game_id", pd.Series([f"g{i}" for i in range(len(df))]))
    df["team"] = df.get("team", pd.Series([f"T{i}" for i in range(len(df))]))
    return df


def _team(tid, spots):
    return LeagueTeam(tid, tid, roster=[RosterSpot(pid, pid, pos, slot, slot != "BENCH", pid)
                                        for pid, pos, slot in spots])


def _league(slots, a, b=None):
    teams = {a.team_id: a}
    if b:
        teams[b.team_id] = b
    return League("test", "1", "L", 2026, Scoring(), teams, [(a.team_id, b.team_id)] if b else [], 1, slots)


def test_max_points_fills_flex_exactly():
    # Greedy would put the RB (14) in RB and leave FLEX to the best leftover; exact must start 14, 13, 12.
    me = _team("me", [("rb1", "RB", "RB"), ("wr1", "WR", "BENCH"), ("wr2", "WR", "WR"), ("rb2", "RB", "BENCH")])
    proj = _proj([{"player_id": "rb1", "name": "rb1", "position": "RB", "proj": 14.0},
                  {"player_id": "wr1", "name": "wr1", "position": "WR", "proj": 13.0},
                  {"player_id": "wr2", "name": "wr2", "position": "WR", "proj": 5.0},
                  {"player_id": "rb2", "name": "rb2", "position": "RB", "proj": 12.0}])
    lg = _league(["RB", "WR", "FLEX"], me)
    res = O.optimize(lg, me, proj, _vm())
    names = {res["pool"].name[i] for i in res["max_points"].assign}
    assert names == {"rb1", "wr1", "rb2"} and np.isclose(res["max_points"].proj, 39.0)


def test_final_games_are_immovable():
    me = _team("me", [("qb1", "QB", "QB"), ("qb2", "QB", "BENCH")])
    proj = _proj([{"player_id": "qb1", "name": "qb1", "position": "QB", "proj": 15.0, "locked": True,
                   "actual": 6.0},
                  {"player_id": "qb2", "name": "qb2", "position": "QB", "proj": 25.0}])
    res = O.optimize(_league(["QB"], me), me, proj, _vm())
    assert res["pool"].name[res["max_points"].assign[0]] == "qb1"  # can't bench a finished game


def test_bye_player_gets_benched():
    me = _team("me", [("wr1", "WR", "WR"), ("wr2", "WR", "BENCH")])
    proj = _proj([{"player_id": "wr1", "name": "wr1", "position": "WR", "proj": 0.0, "locked": True,
                   "injury": "BYE"},
                  {"player_id": "wr2", "name": "wr2", "position": "WR", "proj": 7.0}])
    res = O.optimize(_league(["WR"], me), me, proj, _vm())
    assert res["pool"].name[res["max_points"].assign[0]] == "wr2"


def test_moves_pair_players_by_slot():
    # Regression: moves() once paired by points ("start the QB over the WR").
    me = _team("me", [("qb1", "QB", "QB"), ("wr1", "WR", "WR"), ("qb2", "QB", "BENCH"), ("wr2", "WR", "BENCH")])
    proj = _proj([{"player_id": "qb1", "name": "qb1", "position": "QB", "proj": 10.0},
                  {"player_id": "wr1", "name": "wr1", "position": "WR", "proj": 3.0},
                  {"player_id": "qb2", "name": "qb2", "position": "QB", "proj": 20.0},
                  {"player_id": "wr2", "name": "wr2", "position": "WR", "proj": 6.0}])
    res = O.optimize(_league(["QB", "WR"], me), me, proj, _vm())
    mv = O.moves(res, "max_points")
    assert any("qb2" in m and "over **qb1**" in m for m in mv)
    assert any("wr2" in m and "over **wr1**" in m for m in mv)


def test_underdog_prefers_variance():
    # Opponent projects far higher. A volatile WR (10 pts, sd 8) gives a better shot than a steady RB (11, sd 1).
    me = _team("me", [("rb", "RB", "FLEX"), ("wr", "WR", "BENCH")])
    opp = _team("opp", [("o1", "RB", "FLEX")])
    proj = _proj([{"player_id": "rb", "name": "rb", "position": "RB", "proj": 11.0},
                  {"player_id": "wr", "name": "wr", "position": "WR", "proj": 10.0},
                  {"player_id": "o1", "name": "o1", "position": "RB", "proj": 20.0}])
    lg = _league(["FLEX"], me, opp)
    res = O.optimize(lg, me, proj, _vm(), opponent=opp)
    pool = res["pool"]
    assert pool.name[res["max_points"].assign[0]] == "rb"
    assert pool.name[res["max_win"].assign[0]] == "wr"
    assert res["max_win"].win > res["max_points"].win + 0.05
