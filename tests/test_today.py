import numpy as np
import pytest

from ffproj import season as S
from ffproj import today as T
from ffproj.optimizer import optimize
from ffproj.leagues.base import RosterSpot
from test_optimizer import _league, _proj, _team, _vm
from test_season import _info


def _row(pid, pos, proj, **kw):
    return {"player_id": pid, "name": pid, "position": pos, "proj": proj, **kw}


def _opt(rows, mine, slots, opp_rows=None, n_sims=2000):
    """optimize() for team "me" (spots = [(id, pos, slot)]) against a fixed one-player opponent."""
    me = _team("me", mine)
    opp = _team("opp", [("o1", "WR", "WR")])
    proj = _proj(rows + [_row("o1", "WR", 12.0)])
    lg = _league(slots, me, opp)
    return optimize(lg, me, proj, _vm(), opponent=opp, n_sims=n_sims), lg, me


# ---------------------------------------------------------------- lineup moves

def test_out_and_bye_starters_are_tagged_as_injury_swaps():
    for status, text in (("Out", "is out"), ("BYE", "is on bye")):
        res, _, _ = _opt([_row("a", "WR", 0.0, injury=status), _row("b", "WR", 9.0)],
                         [("a", "WR", "WR"), ("b", "WR", "BENCH")], ["WR"])
        moves = T.lineup_moves(res, "max_points", "opp")
        assert len(moves) == 1
        m = moves[0]
        assert m["injury_swap"] and text in m["title"] and m["player"]["player_id"] == "b"
        assert m["id"] == "lineup:b:a" and m["kind"] == "lineup" and m["win_delta"] is not None


def test_ordinary_swap_is_not_an_injury_swap_and_has_win_delta():
    res, _, _ = _opt([_row("a", "WR", 5.0), _row("b", "WR", 15.0)],
                     [("a", "WR", "WR"), ("b", "WR", "BENCH")], ["WR"])
    (m,) = T.lineup_moves(res, "max_points", "opp")
    assert not m["injury_swap"] and m["title"] == "Start b over a"
    assert m["id"].startswith("lineup:") and m["points"] == pytest.approx(10.0) and m["win_delta"] > 0


def test_no_opponent_means_no_win_delta():
    me = _team("me", [("a", "WR", "WR"), ("b", "WR", "BENCH")])
    res = optimize(_league(["WR"], me), me, _proj([_row("a", "WR", 5.0), _row("b", "WR", 15.0)]), _vm())
    (m,) = T.lineup_moves(res, "max_points", None)
    assert m["win_delta"] is None and m["id"].startswith("lineup:")


def test_single_swap_scores_a_bench_for_starter_swap():
    res, _, _ = _opt([_row("a", "WR", 5.0), _row("b", "WR", 15.0)],
                     [("a", "WR", "WR"), ("b", "WR", "BENCH")], ["WR"])
    pool = res["pool"]
    a, b = (int(pool.index[pool.player_id == p][0]) for p in ("a", "b"))
    single = T._single_swap(res, b, a)
    assert single is not None and single.assign == [b]
    assert single.proj == pytest.approx(15.0) and single.win > res["current"].win


def test_single_swap_is_none_when_it_cannot_be_applied_alone():
    res, _, _ = _opt([_row("a", "WR", 5.0), _row("b", "WR", 15.0), _row("q", "QB", 20.0)],
                     [("a", "WR", "WR"), ("b", "WR", "BENCH"), ("q", "QB", "BENCH")], ["WR"])
    pool = res["pool"]
    a, q = (int(pool.index[pool.player_id == p][0]) for p in ("a", "q"))
    assert T._single_swap(res, q, a) is None       # a QB can't take the WR slot
    assert T._single_swap(res, q, None) is None    # no empty eligible slot to fill
    assert T._single_swap({**res, "score": None}, a, None) is None


# ---------------------------------------------------------------- with_add

def test_with_add_returns_a_copy_with_the_add_and_without_the_drop():
    me = _team("me", [("a", "WR", "WR"), ("b", "WR", "BENCH")])
    lg = _league(["WR"], me)
    new = T.with_add(lg, "me", "fa1", "Free Agent", "RB", "b")
    ids = [s.platform_id for s in new.teams["me"].roster]
    assert ids == ["a", "fa:fa1"]
    spot = new.teams["me"].roster[-1]
    assert spot.slot == "BENCH" and not spot.starter and spot.player_id == "fa1" and spot.position == "RB"
    assert [s.platform_id for s in lg.teams["me"].roster] == ["a", "b"]  # original untouched
    assert [s.platform_id for s in T.with_add(lg, "me", "fa1", "FA", "RB", None).teams["me"].roster] == \
        ["a", "b", "fa:fa1"]
    assert isinstance(spot, RosterSpot)


# ---------------------------------------------------------------- unit_for

def test_unit_is_win_with_a_reason_when_title_odds_cannot_be_priced_or_are_tiny():
    unit, why = T.unit_for(None)
    assert unit == "win" and "couldn't be simulated" in why
    unit, why = T.unit_for({"title": T.MIN_TITLE / 2, "leverage": 0.5})
    assert unit == "win" and "under 0.5%" in why


def test_unit_is_win_when_the_week_barely_matters():
    unit, why = T.unit_for({"title": 0.2, "leverage": T.MIN_LEVERAGE / 2})
    assert unit == "win" and "barely moves" in why and "Every team" not in why
    unit, why = T.unit_for({"title": 0.2, "leverage": 0.0}, playoff_teams=8, n_teams=8)
    assert unit == "win" and "Every team makes the playoffs" in why


def test_unit_is_title_otherwise():
    assert T.unit_for({"title": 0.2, "leverage": 0.1}, 6, 12) == ("title", None)


# ---------------------------------------------------------------- rank

def _lineup(mid, win, points=1.0):
    return {"id": mid, "kind": "lineup", "position": "WR", "win_delta": win, "points": points, "title": mid}


def _pickup(mid, pos="RB", points=1.0, **kw):
    return {"id": mid, "kind": "pickup", "position": pos, "points": points, "title": mid} | kw


def _priced(by_id, lev=0.1, title=0.2):
    return {"title": title, "leverage": lev, "by_id": by_id}


def _p(title, win, ros=10.0):
    return {"title_delta": title, "win_delta": win, "ros_points": ros}


def test_rank_drops_unpriced_roster_moves_and_scales_lineup_moves_by_leverage():
    priced = _priced({}, lev=0.1)
    out = T.rank([_lineup("l1", 0.05), _pickup("p1")], priced, "title")
    assert [m["id"] for m in out] == ["l1"]
    assert out[0]["title_delta"] == pytest.approx(0.005) and out[0]["value"] == pytest.approx(0.005)
    (m,) = T.rank([_lineup("l2", None)], priced, "title")
    assert m["title_delta"] is None and m["value"] == 0.0
    (m,) = T.rank([_lineup("l3", 0.05)], None, "win")
    assert m["title_delta"] is None and m["value"] == pytest.approx(0.05)


def test_rank_drops_small_roster_moves_in_the_title_unit_but_keeps_title_adders_in_the_win_unit():
    by_id = {"small": _p(T.MIN_TITLE_GAIN / 2, 0.05), "big": _p(0.01, 0.0, 22.0),
             "wk": _p(0.0, 0.05), "none": _p(0.0, 0.0)}
    moves = lambda: [_pickup("small", "WR"), _pickup("big", "TE"), _pickup("wk", "K"), _pickup("none", "QB")]
    title = T.rank(moves(), _priced(by_id), "title")
    assert [m["id"] for m in title] == ["big"] and title[0]["ros_points"] == 22.0
    win = T.rank(moves(), _priced(by_id), "win")
    # "big" has win_delta 0 but adds title odds, so it stays; "small"/"wk" help this week; "none" does nothing.
    assert [m["id"] for m in win] == ["small", "wk", "big"]  # sorted by win_delta desc, ties by title_delta


def test_same_position_roster_moves_collapse_into_one_lead_with_alternatives():
    by_id = {"r1": _p(0.02, 0.01), "r2": _p(0.03, 0.01), "r3": _p(0.01, 0.01), "t1": _p(0.015, 0.0)}
    mv = [_pickup("r1"), _pickup("r2", bid=5), _pickup("r3"), _pickup("t1", "TE")]
    out = T.rank(mv, _priced(by_id), "title")
    assert [m["id"] for m in out] == ["r2", "t1"]
    lead = out[0]
    assert [a["id"] for a in lead["alternatives"]] == ["r1", "r3"]
    assert out[1]["alternatives"] == []


def test_rank_sorts_by_value_descending_and_keeps_all_lineup_moves():
    priced = _priced({"p": _p(0.02, 0.0)}, lev=0.1)
    out = T.rank([_lineup("l_lo", 0.01), _lineup("l_hi", 0.5), _pickup("p")], priced, "title")
    assert [m["id"] for m in out] == ["l_hi", "p", "l_lo"]
    assert all(out[i]["value"] >= out[i + 1]["value"] for i in range(len(out) - 1))


# ---------------------------------------------------------------- done_moves

def _event(ts, *moves):
    return {"ts": ts, "data": {"moves": list(moves)}}


def test_done_moves_detects_started_players_and_new_pickups():
    team = _team("me", [("in_p", "WR", "WR"), ("bench_p", "WR", "BENCH"), ("won", "RB", "BENCH")])
    lineup_done = {"id": "lineup:in_p:old", "kind": "lineup", "title": "Start in_p", "player_id": "in_p",
                   "out_id": "old"}
    lineup_not = {"id": "lineup:bench_p:x", "kind": "lineup", "title": "Start bench_p", "player_id": "bench_p",
                  "out_id": "x"}
    still_out = {"id": "lineup:in_p:in_p", "kind": "lineup", "title": "t", "player_id": "in_p", "out_id": "in_p"}
    pick_done = {"id": "pickup:won", "kind": "pickup", "title": "Add won", "player_id": "won"}
    pick_not = {"id": "pickup:other", "kind": "pickup", "title": "Add other", "player_id": "other"}
    gone = {"id": "pickup:listed", "kind": "pickup", "title": "t", "player_id": "won"}
    ev = [_event("t1", lineup_done, lineup_not, still_out, pick_done, pick_not, gone)]
    out = T.done_moves(ev, {"pickup:listed"}, team)
    assert {m["id"] for m in out} == {"lineup:in_p:old", "pickup:won"}
    assert next(m for m in out if m["id"] == "pickup:won") == {
        "id": "pickup:won", "kind": "pickup", "title": "Add won", "at": "t1"}


def test_done_moves_lists_a_move_once_across_events():
    team = _team("me", [("won", "RB", "BENCH")])
    m = {"id": "pickup:won", "kind": "pickup", "title": "Add won", "player_id": "won"}
    out = T.done_moves([_event("t1", m), _event("t2", m)], set(), team)
    assert len(out) == 1 and out[0]["at"] == "t2"  # newest event first
    assert T.done_moves([], set(), team) == []


# ---------------------------------------------------------------- price_roster_moves (smoke)

def test_pricing_a_clearly_good_add_does_not_hurt_and_reports_every_add():
    # Four teams a-d (see test_season._four); "b" is us, with a 10-pt RB, and a free 25-pt RB is up for grabs.
    teams = [_team(t, [(f"{t}_rb", "RB", "RB"), (f"{t}_wr", "WR", "BENCH")]) for t in "abcd"]
    lg = _league(["RB"], teams[0], teams[1])
    lg.teams = {t.team_id: t for t in teams}
    lg.roster_size = 2
    rows = [_row(f"{t}_rb", "RB", 30.0 if t == "a" else 10.0) for t in "abcd"]
    rows += [_row(f"{t}_wr", "WR", 2.0) for t in "abcd"] + [_row("fa", "RB", 25.0)]
    projs = {w: _proj(rows) for w in (3, 4, 5)}
    info = _info()
    base = S.standings(lg, info)
    adds = [{"id": "pickup:fa", "player_id": "fa", "name": "fa", "position": "RB", "drop": "b_wr"}]
    out = T.price_roster_moves(lg, info, base, projs, _vm(), "b", "a", adds, n_sims=500)
    assert out["n_sims"] == 500 and 0.0 <= out["title"] <= 1.0 and 0.0 <= out["leverage"] <= 1.0
    p = out["by_id"]["pickup:fa"]
    assert set(p) >= {"title_delta", "win_delta", "playoff_delta", "ros_points"}
    assert p["title_delta"] > -0.05 and p["ros_points"] > 0
    assert np.isfinite(p["win_delta"]) and p["win_delta"] > -0.05


def test_today_stale_window_closes_near_kickoff(monkeypatch):
    import datetime as dt
    from api.routers import nfl
    ko = dt.datetime(2026, 11, 22, 18, 0, tzinfo=dt.timezone.utc)
    monkeypatch.setattr(nfl, "load_games", lambda: None)
    import ffproj.alerts as A
    monkeypatch.setattr(A, "kickoffs", lambda g, s, w: {"KC": ko})
    assert nfl._today_stale_ok(2026, 11, 100, now=ko)                                  # young: always fine
    assert not nfl._today_stale_ok(2026, 11, 3000, now=ko - dt.timedelta(minutes=30))  # kickoff within the hour
    assert not nfl._today_stale_ok(2026, 11, 3000, now=ko + dt.timedelta(hours=2))     # games on
    assert nfl._today_stale_ok(2026, 11, 3000, now=ko - dt.timedelta(hours=5))         # quiet: stale is fine
    assert nfl._today_stale_ok(2026, 11, 3000, now=ko + dt.timedelta(hours=6))
