import pytest

from ffproj import duel as D
from test_optimizer import _league, _proj, _team, _vm


def _setup(opp_proj):
    # QB fixed; a steady RB (sd 1) starts at FLEX, a volatile WR (sd 8) sits, almost the same projection.
    me = _team("me", [("qb", "QB", "QB"), ("rb", "RB", "FLEX"), ("wr", "WR", "BENCH"), ("wr3", "WR", "BENCH")])
    them = _team("them", [("oqb", "QB", "QB")])
    proj = _proj([{"player_id": "qb", "name": "Q Back", "position": "QB", "proj": 12.0},
                  {"player_id": "rb", "name": "Steady Runner", "position": "RB", "proj": 12.0},
                  {"player_id": "wr", "name": "Boom Catcher", "position": "WR", "proj": 11.5},
                  {"player_id": "wr3", "name": "Third Guy", "position": "WR", "proj": 3.0},
                  {"player_id": "oqb", "name": "Opp Back", "position": "QB", "proj": opp_proj},
                  {"player_id": "fa", "name": "Free Agent Jr.", "position": "WR", "proj": 9.0}])
    lg = _league(["QB", "FLEX"], me, them)
    return lg, me, them, proj


def test_underdog_takes_the_ceiling_and_says_why():
    lg, me, them, proj = _setup(35.0)
    res = D.duel(lg, me, proj, _vm(), ["rb", "wr"], opponent=them)
    v = res["verdict"]
    assert v["win"]["player_id"] == "wr" and v["points"]["player_id"] == "rb" and v["floor"]["player_id"] == "rb"
    assert not v["win"]["toss_up"] and "underdog" in v["win"]["reason"] and "Catcher" in v["win"]["reason"]
    assert res["slot"]["name"] == "FLEX" and res["goal"] == "win"


def test_favorite_takes_the_floor():
    lg, me, them, proj = _setup(10.0)
    v = D.duel(lg, me, proj, _vm(), ["rb", "wr"], opponent=them)["verdict"]
    assert v["win"]["player_id"] == "rb"


def test_head_to_head_and_histograms_share_the_draws():
    lg, me, them, proj = _setup(25.0)
    res = D.duel(lg, me, proj, _vm(), ["rb", "wr"], opponent=them)
    assert res["h2h"]["rb"]["wr"] + res["h2h"]["wr"]["rb"] == pytest.approx(1.0, abs=1e-3)
    assert len(res["hist"]["counts"]["rb"]) == len(res["hist"]["edges"]) - 1


def test_free_agent_candidate_and_no_opponent():
    lg, me, _, proj = _setup(20.0)
    res = D.duel(lg, me, proj, _vm(), ["rb", "fa"])
    fa = next(c for c in res["candidates"] if c["player_id"] == "fa")
    assert not fa["on_roster"] and fa["win"] is None and res["goal"] == "points" and "win" not in res["verdict"]
    assert res["verdict"]["points"]["player_id"] == "rb"


def test_two_starters_compete_and_the_open_spot_is_refilled():
    me = _team("me", [("wa", "WR", "WR"), ("wb", "WR", "FLEX"), ("wc", "WR", "BENCH")])
    proj = _proj([{"player_id": p, "name": p, "position": "WR", "proj": x}
                  for p, x in [("wa", 10.0), ("wb", 9.0), ("wc", 4.0)]])
    res = D.duel(_league(["WR", "FLEX"], me), me, proj, _vm(), ["wa", "wb"])
    assert all(c["fills"] == ["wc"] for c in res["candidates"])
    assert {c["player_id"]: c["team_proj"] for c in res["candidates"]} == {"wa": 14.0, "wb": 13.0}


def test_bad_requests_are_value_errors():
    lg, me, them, proj = _setup(20.0)
    with pytest.raises(ValueError, match="2 to 4"):
        D.duel(lg, me, proj, _vm(), ["rb"])
    with pytest.raises(ValueError, match="same lineup slot"):
        D.duel(lg, me, proj, _vm(), ["qb", "wr"])
    with pytest.raises(ValueError, match="projections"):
        D.duel(lg, me, proj, _vm(), ["rb", "nobody"])
