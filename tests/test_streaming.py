import numpy as np
import pandas as pd

from ffproj import streaming as S
from test_optimizer import _league, _team


def _projs(table):
    """table: player -> weekly points (None = bye). Every player is a D/ST on his own team."""
    out = {}
    for t, w in enumerate([9, 10, 11, 12]):
        rows = [{"player_id": p, "name": p, "position": "DST", "team": p, "opp": None if v[t] is None else "X",
                 "game_id": None if v[t] is None else f"g{p}", "proj": v[t] or 0.0, "injury": "BYE" if v[t] is None else "",
                 "locked": False, "actual": np.nan} for p, v in table.items()]
        out[w] = pd.DataFrame(rows)
    return out


TABLE = {"mine": [5, None, 5, 5], "early": [9, 9, 2, 2], "late": [2, 2, 9, 9]}


def _plan(cost):
    me = _team("me", [("mine", "DST", "DST")])
    lg = _league(["DST"], me)
    return S.plan(lg, "me", _projs(TABLE), "DST", [9, 10, 11, 12], {}, move_cost=cost)


def test_plan_switches_when_it_pays():
    res = _plan(S.COSTS["cheap"])
    assert [(s["name"], s["from_week"], s["to_week"]) for s in res["plan"]] == [("early", 9, 10), ("late", 11, 12)]
    assert res["moves"] == 2 and res["plan_pts"] == 36 and res["hold_pts"] == 15
    assert res["summary"].startswith("Add early for weeks 9–10, then switch to late")


def test_expensive_moves_mean_hold():
    res = _plan(20.0)
    assert res["moves"] == 0 and res["summary"].startswith("Keep mine")


def test_positions_follow_lineup_slots():
    me = _team("me", [])
    assert S.positions_for(_league(["QB", "RB", "TE", "FLEX", "K", "DST"], me)) == ["DST", "K", "TE", "QB"]
    assert S.positions_for(_league(["QB", "SUPERFLEX", "TE", "TE", "DST"], me)) == ["DST"]


def test_te_starter_is_kept_and_a_streamer_covers_his_bye():
    table = {"star": [12, None, 11, 11], "fill": [8, 8, 8, 8], "meh": [6, 6, 6, 6]}
    out = {}
    for t, w in enumerate([9, 10, 11, 12]):
        out[w] = pd.DataFrame([{"player_id": p, "name": p, "position": "TE", "team": p,
                                "opp": None if v[t] is None else "X", "game_id": None if v[t] is None else "g",
                                "proj": v[t] or 0.0, "injury": "BYE" if v[t] is None else "", "locked": False,
                                "actual": np.nan} for p, v in table.items()])
    me = _team("me", [("star", "TE", "TE")])
    res = S.plan(_league(["TE"], me), "me", out, "TE", [9, 10, 11, 12], {}, move_cost=S.COSTS["cheap"])
    assert res["mode"] == "keep" and res["moves"] == 1 and res["plan_pts"] == 42 and res["hold_pts"] == 34
    assert res["starts"] == {"9": "star", "10": "fill", "11": "star", "12": "star"}
    assert res["summary"] == "Keep star and add fill for week 10 (star's bye)."
