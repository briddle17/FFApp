import pandas as pd

from ffproj import waivers as W

from test_optimizer import _league, _proj, _team

NO_HISTORY = pd.DataFrame(columns=["player_id", "season", "week", "position"])


def _setup(roster_size):
    # Lineup: RB, WR, DST. My DST slot is empty; my bench has a weak RB and a decent WR.
    me = _team("me", [("rb1", "RB", "RB"), ("wr1", "WR", "WR"), ("rb2", "RB", "BENCH"), ("wr2", "WR", "BENCH")])
    lg = _league(["RB", "WR", "DST"], me)
    lg.roster_size = roster_size
    proj = _proj([
        {"player_id": "rb1", "name": "rb1", "position": "RB", "proj": 15.0},
        {"player_id": "wr1", "name": "wr1", "position": "WR", "proj": 14.0},
        {"player_id": "rb2", "name": "rb2", "position": "RB", "proj": 2.0},
        {"player_id": "wr2", "name": "wr2", "position": "WR", "proj": 9.0},
        {"player_id": "fa_dst", "name": "fa_dst", "position": "DST", "proj": 7.0},
        {"player_id": "fa_wr", "name": "fa_wr", "position": "WR", "proj": 16.0},
        {"player_id": "fa_rb", "name": "fa_rb", "position": "RB", "proj": 5.0},
    ])
    return lg, me, proj


def test_gain_fills_empty_slot_and_upgrades_starters():
    lg, me, proj = _setup(roster_size=4)
    res = W.evaluate(lg, me, {1: proj}, NO_HISTORY, 2026)
    by = {p["player_id"]: p for p in res["players"]}
    assert res["players"][0]["player_id"] == "fa_dst"
    assert by["fa_dst"]["weeks"][1] == {**by["fa_dst"]["weeks"][1], "gain": 7.0, "slot": "DST", "bumps": "empty slot"}
    assert by["fa_wr"]["weeks"][1]["gain"] == 2.0 and by["fa_wr"]["weeks"][1]["bumps"] == "wr1"
    assert by["fa_rb"]["gain"] == 0.0  # better than my bench RB, but would never start
    assert "rb1" not in by  # rostered players are never listed


def test_full_roster_drops_the_cheapest_bench_player_only():
    lg, me, proj = _setup(roster_size=4)
    res = W.evaluate(lg, me, {1: proj}, NO_HISTORY, 2026)
    assert res["open_spots"] == 0 and res["drop"] == "rb2"  # bench, lowest value; never a starter
    assert res["drop_cost"] == {1: 0.0}


def test_open_spot_means_no_drop_and_drop_can_be_overridden():
    lg, me, proj = _setup(roster_size=5)
    assert W.evaluate(lg, me, {1: proj}, NO_HISTORY, 2026)["drop"] is None
    lg.roster_size = 4
    res = W.evaluate(lg, me, {1: proj}, NO_HISTORY, 2026, drop="wr1")  # cutting a starter costs lineup points
    assert res["drop"] == "wr1" and res["drop_cost"][1] == -5.0
    assert {p["player_id"]: p["gain"] for p in res["players"]}["fa_wr"] == 2.0  # replaces wr1 directly


def test_auto_drop_follows_the_drop_advisor_and_carries_its_reasons():
    lg, me, proj = _setup(roster_size=4)
    advice = [{"platform_id": "wr2", "droppable": True, "keep": 1.0, "lineup_ros": 1.0, "lineup_playoffs": 0.0,
               "trade_value": 0.0, "replacement": None, "why": "test reason."},
              {"platform_id": "rb2", "droppable": True, "keep": 2.0, "lineup_ros": 2.0, "lineup_playoffs": 0.0,
               "trade_value": 0.0, "replacement": None, "why": "other."}]
    res = W.evaluate(lg, me, {1: proj}, NO_HISTORY, 2026, advice=advice)
    assert res["drop"] == "wr2" and res["drop_basis"] == "season"
    assert next(r for r in res["roster"] if r["platform_id"] == "wr2")["why"] == "test reason."
    assert W.evaluate(lg, me, {1: proj}, NO_HISTORY, 2026)["drop_basis"] == "two_weeks"


def test_a_dst_pickup_drops_your_dst_not_a_player():
    me = _team("me", [("rb1", "RB", "RB"), ("dst1", "DST", "DST"), ("rb2", "RB", "BENCH")])
    lg = _league(["RB", "DST"], me)
    lg.roster_size = 3
    proj = _proj([
        {"player_id": "rb1", "name": "rb1", "position": "RB", "proj": 15.0},
        {"player_id": "dst1", "name": "dst1", "position": "DST", "proj": 4.0},
        {"player_id": "rb2", "name": "rb2", "position": "RB", "proj": 1.0},
        {"player_id": "fa_dst", "name": "fa_dst", "position": "DST", "proj": 9.0},
        {"player_id": "fa_rb", "name": "fa_rb", "position": "RB", "proj": 16.0},
    ])
    res = W.evaluate(lg, me, {1: proj}, NO_HISTORY, 2026)
    by = {p["player_id"]: p for p in res["players"]}
    assert res["drop"] == "rb2" and by["fa_rb"]["drop"] == "rb2"
    assert by["fa_dst"]["drop"] == "dst1" and by["fa_dst"]["gain"] == 5.0   # swaps D/ST for D/ST: +9 - 4
    # An open roster spot means nobody is dropped, D/ST or not.
    lg.roster_size = 4
    assert {p["player_id"]: p["drop"] for p in W.evaluate(lg, me, {1: proj}, NO_HISTORY, 2026)["players"]}["fa_dst"] is None


def test_drop_options_rank_the_top_three():
    lg, me, proj = _setup(roster_size=4)
    res = W.evaluate(lg, me, {1: proj}, NO_HISTORY, 2026)
    assert res["drop_options"][0] == res["drop"] == "rb2" and len(res["drop_options"]) == 3
    assert res["drop_options"][1] == "wr2"                           # the other bench player costs nothing now
    lg.roster_size = 5
    assert W.evaluate(lg, me, {1: proj}, NO_HISTORY, 2026)["drop_options"] == []   # an open spot: no drop
