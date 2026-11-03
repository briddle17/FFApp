import numpy as np
import pandas as pd

from ffproj import playoffs as P
from test_optimizer import _league, _team


def _week(w, rows):
    df = pd.DataFrame([{"player_id": p, "name": p, "position": pos, "team": f"T{p}", "opp": None if v is None else "X",
                        "game_id": None if v is None else f"g{p}", "proj": v or 0.0,
                        "injury": "BYE" if v is None else "", "locked": False, "actual": np.nan, "week": w}
                       for p, pos, v in rows])
    return df


def _projs(wr1_week16=None):
    out = {}
    for w in (15, 16, 17):
        out[w] = _week(w, [("wr1", "WR", wr1_week16 if w == 16 else 15.0), ("wr2", "WR", 6.0),
                           ("fa", "WR", 12.0), ("far", "WR", 3.0)])
    return out


def test_bye_in_a_round_is_a_problem_and_a_free_agent_fixes_it():
    me = _team("me", [("wr1", "WR", "WR"), ("wr2", "WR", "BENCH")])
    lg = _league(["WR"], me)
    res = P.lens(lg, "me", _projs(None), [[15], [16], [17]], {15: set(), 16: set(), 17: set()})
    assert [w["round"] for w in res["weeks"]] == ["Quarterfinal", "Semifinal", "Final"]
    [prob] = res["problems"]
    assert prob["week"] == 16 and "bye" in prob["text"] and "wr2 (6.0)" in prob["text"]
    top = res["targets"][0]
    assert top["player_id"] == "fa" and top["gain_by_week"] == {"15": 0.0, "16": 6.0, "17": 0.0} and top["owner"] is None
    wr1 = next(p for p in res["players"] if p["player_id"] == "wr1")
    assert wr1["weeks"]["16"]["bye"] and wr1["weeks"]["16"]["tier"] == 5 and wr1["starts"] == 2


def test_round_names_for_two_week_finals():
    names = P.round_names([[14], [15], [16, 17]])
    assert names[14] == "Quarterfinal" and names[17] == "Final (week 2 of 2)"
