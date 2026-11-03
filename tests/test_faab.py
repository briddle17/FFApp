import pytest

from ffproj import faab as F
from ffproj.simcore import Scorer
from test_drops import _projs
from test_optimizer import _league, _team


def _rival(p_bid=1.0, wtp=10.0, left=50.0):
    return {"p_bid": p_bid, "wtp": wtp, "faab_left": left}


def _gains(me_ros, rivals_ros):
    """One candidate "x": my rest-of-season gain and each rival's (over a 10-week horizon)."""
    return {"x": {"me": me_ros} | rivals_ros}


NAMES = {"me": "Me", "r1": "Rival1", "r2": "Rival2"}


# ---------------------------------------------------------------- willingness / win chance

def test_willingness_zero_without_budget_or_gain():
    assert F.willingness(5.0, 0) == 0.0 and F.willingness(5.0, None) == 0.0
    assert F.willingness(0.0, 100) == 0.0 and F.willingness(-3.0, 100) == 0.0


def test_willingness_scales_with_gain_and_caps_at_budget():
    assert F.willingness(F.FULL_PPW / 4, 80) == pytest.approx(20.0)
    assert F.willingness(F.FULL_PPW * 3, 80) == pytest.approx(80.0)


def test_p_below_and_win_chance_are_monotone_in_the_bid():
    ps = [F.p_below(b, 10.0, 100.0) for b in range(0, 40)]
    assert all(a <= b + 1e-12 for a, b in zip(ps, ps[1:]))
    rivals = [_rival(0.8, 8.0), _rival(0.6, 15.0, 40.0)]
    ws = [F.win_chance(b, rivals) for b in range(0, 60)]
    assert all(a <= b + 1e-12 for a, b in zip(ws, ws[1:]))


def test_bid_above_a_rivals_budget_always_beats_him():
    assert F.p_below(21, 30.0, 20.0) == 1.0
    assert F.win_chance(21, [_rival(1.0, 30.0, 20.0)]) == 1.0


def test_no_rivals_wins_and_a_rival_who_never_bids_never_matters():
    assert F.win_chance(0, []) == 1.0
    assert F.win_chance(0, [_rival(p_bid=0.0)]) == 1.0
    assert F.win_chance(3, [_rival(p_bid=0.0, wtp=1000.0)]) == 1.0


def test_p_below_with_no_willingness():
    assert F.p_below(1, 0.0, 10.0) == 1.0 and F.p_below(0, 0.0, 10.0) == 0.0


# ---------------------------------------------------------------- advise

def test_no_rivals_who_would_start_him_means_the_minimum_bid():
    adv = F.advise(_gains(40.0, {"r1": 0.0}), "me", {"me": 100, "r1": 100}, 10, NAMES)["x"]
    assert adv["bid"] == {"low": 0, "fair": 0, "high": 0} and adv["win"]["fair"] == 1.0
    assert adv["no_need"] == 1 and not adv["capped"] and "minimum bid" in adv["why"]
    floor = F.advise(_gains(40.0, {"r1": 0.0}), "me", {"me": 100, "r1": 100}, 10, NAMES, min_bid=1)["x"]
    assert floor["bid"] == {"low": 1, "fair": 1, "high": 1}


def test_a_player_who_wouldnt_make_your_lineup_gets_the_floor_bid():
    g = _gains(0.5, {"r1": 80.0})  # 0.05 pts/week for me, a lot for r1
    adv = F.advise(g, "me", {"me": 100, "r1": 100}, 10, NAMES, min_bid=1)["x"]
    assert adv["bid"] == {"low": 1, "fair": 1, "high": 1}
    assert "wouldn't make your lineup" in adv["why"] and not adv["capped"]


def test_strong_rival_orders_bids_and_win_chances():
    g = _gains(150.0, {"r1": 150.0})
    habit = {"r1": {"activity": 1.0, "claims": 3.0}}
    adv = F.advise(g, "me", {"me": 100, "r1": 100}, 10, NAMES, habit=habit, rate=1.0)["x"]
    b, w = adv["bid"], adv["win"]
    assert 1 <= b["low"] <= b["fair"] <= b["high"] <= 100
    assert w["low"] <= w["fair"] <= w["high"]
    assert w["high"] >= F.WIN_HIGH or b["high"] == 100
    assert adv["rivals"][0]["name"] == "Rival1" and adv["rivals"][0]["threat"] in ("threat", "minor", "low_budget")


def test_round_bids_are_bumped_to_odd_when_the_budget_allows():
    assert F._odd(5, 100) == 6 and F._odd(10, 100) == 11
    assert F._odd(5, 5) == 5 and F._odd(7, 100) == 7 and F._odd(1, 100) == 1


def test_capped_when_he_is_worth_little_to_you_but_a_lot_to_rivals():
    g = _gains(5.0, {"r1": 200.0, "r2": 200.0})  # 0.5 pts/week for me: just above MIN_PPW
    habit = {t: {"activity": 1.0, "claims": 3.0} for t in ("r1", "r2")}
    adv = F.advise(g, "me", {"me": 100, "r1": 100, "r2": 100}, 10, NAMES, habit=habit, rate=1.0)["x"]
    assert adv["capped"] and adv["bid"]["fair"] <= adv["worth_to_you"]
    assert adv["bid"]["low"] <= adv["bid"]["fair"] and "most he's worth" in adv["why"]


def test_rivals_with_no_budget_count_as_no_need():
    g = _gains(100.0, {"r1": 100.0, "r2": 100.0})
    adv = F.advise(g, "me", {"me": 100, "r1": 0, "r2": None}, 10, NAMES)["x"]
    assert adv["no_need"] == 2 and adv["rivals"] == [] and adv["bid"]["fair"] == 0


# ---------------------------------------------------------------- habits / rival_rate

BIDS = [
    {"week": 1, "player_id": "p1", "sleeper_id": "s1", "team_id": "a", "bid": 5, "status": "complete"},
    {"week": 1, "player_id": "p1", "sleeper_id": "s1", "team_id": "b", "bid": 3, "status": "failed"},
    {"week": 1, "player_id": "p2", "sleeper_id": "s2", "team_id": "a", "bid": 2, "status": "complete"},
    {"week": 2, "player_id": None, "sleeper_id": "s3", "team_id": "a", "bid": 1, "status": "complete"},
    {"week": 5, "player_id": "p9", "sleeper_id": "s9", "team_id": "b", "bid": 9, "status": "complete"},  # future
]


def test_habits_from_history():
    h = F.habits(BIDS, ["a", "b", "c"], week=4)  # 3 past waiver weeks (1-3)
    assert h["a"]["activity"] == pytest.approx(2 / 3) and h["a"]["claims"] == pytest.approx(3 / 2)
    assert h["b"]["activity"] == pytest.approx(1 / 3) and h["b"]["claims"] == 1.0  # week-5 bid ignored
    assert h["c"] == {"activity": 0.0, "claims": F.CLAIMS_DEFAULT}


def test_habits_default_without_history():
    d = {"activity": F.ACTIVITY_DEFAULT, "claims": F.CLAIMS_DEFAULT}
    assert F.habits([], ["a"], 4) == {"a": d} and F.habits(BIDS, ["a"], 1) == {"a": d}


def test_rival_rate_counts_claims_beyond_the_winners():
    # 4 past claims on 3 distinct (week, player) pairs -> 1 extra claim over 3 players.
    assert F.rival_rate(BIDS, 4) == pytest.approx(1 / 3)
    assert F.rival_rate([], 4) == F.RIVAL_RATE_DEFAULT and F.rival_rate(BIDS, 1) == F.RIVAL_RATE_DEFAULT


# ---------------------------------------------------------------- worth

def test_worth_is_zero_where_he_would_sit_and_playoffs_weigh_more():
    a = _team("A", [("a_wr", "WR", "WR")])
    b = _team("B", [("b_wr", "WR", "WR")])
    lg = _league(["WR"], a, b)
    table = {"a_wr": ("WR", [4, 4, 4]), "b_wr": ("WR", [20, 20, 20]), "fa": ("WR", [10, 10, 10])}
    sc = Scorer(lg, _projs(table, weeks=(1, 2, 3)), extra_ids=["fa"])
    rosters = {"A": ["a_wr"], "B": ["b_wr"]}
    w = F.worth(sc, rosters, ["fa"], playoff_weeks=[3])["fa"]
    assert w["A"] == pytest.approx(6 * (1 + 1 + F.PLAYOFF_W))
    assert w["B"] == pytest.approx(0.0)
    assert F.worth(sc, rosters, ["fa"], playoff_weeks=[])["fa"]["A"] == pytest.approx(18.0)


def test_worth_skips_teams_that_already_own_him():
    a = _team("A", [("a_wr", "WR", "WR")])
    sc = Scorer(_league(["WR"], a), _projs({"a_wr": ("WR", [4, 4])}, weeks=(1, 2)))
    assert F.worth(sc, {"A": ["a_wr"]}, ["a_wr"], [])["a_wr"] == {}


# ---------------------------------------------------------------- history_summary

def test_history_summary():
    assert F.history_summary([], {}, 100) is None
    assert F.history_summary([{"status": "failed", "bid": 4, "team_id": "a"}], {}, 100) is None
    bids = [{"status": "complete", "bid": b, "team_id": "a"} for b in (1, 2, 3, 10, 20, 30)]
    bids += [{"status": "failed", "bid": 50, "team_id": "b"}, {"status": "complete", "bid": None, "team_id": "b"}]
    s = F.history_summary(bids, {"a": "Alpha"}, 100)
    assert s["n_won"] == 6 and s["n_lost"] == 1
    assert s["median"] == pytest.approx(6.5) and s["max"] == 30.0 and s["share_median"] == pytest.approx(0.065)
    assert [t["bid"] for t in s["top"]] == [30, 20, 10, 3, 2] and s["top"][0]["team"] == "Alpha"
    assert F.history_summary(bids, {}, None)["share_median"] is None
