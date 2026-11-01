from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest

from ffproj import injuries as I
from ffproj import season as S
from ffproj.simcore import Scorer, WeekSim

from test_optimizer import _league, _proj, _team, _vm

MODEL = {"hazard": {"RB": 0.05, "WR": 0.04}, "curves": {
    "new": [1.0, 0.6, 0.4, 0.25, 0.15, 0.1] + [0.05] * 13,
    "Out": [1.0, 0.5, 0.3, 0.2, 0.1, 0.05] + [0.0] * 13,
    "IR": [1.0, 0.95, 0.9, 0.85, 0.6, 0.4, 0.3, 0.2] + [0.1] * 11}}
NOW = datetime(2026, 11, 1, tzinfo=timezone.utc)


def test_timetables_read_from_news_text():
    assert I.timetable_from_text("He is expected to miss 4-6 weeks with a high-ankle sprain.")[
        "weeks_lo"] == 4
    t = I.timetable_from_text("Coach said he will be sidelined two to three weeks")
    assert (t["weeks_lo"], t["weeks_hi"]) == (2, 3)
    assert I.timetable_from_text("The team announced a season-ending knee injury")["season_out"]
    assert I.timetable_from_text("He will miss the rest of the season")["season_out"]
    assert I.timetable_from_text("Out for Sunday's game against the Bears")["weeks_lo"] is None


def test_outlook_rules_in_order_of_specificity():
    season_end = pd.Timestamp("2027-01-10", tz="UTC")
    # Season-ending: a torn ACL in the body-part detail.
    p, src = I.out_probs({"designation": "IR", "body": "Knee - ACL"}, 2, 6, MODEL, season_end, NOW)
    assert src == "season" and (p == 1).all()
    # Reported "2-3 weeks" two weeks... reported today: out this game and the next, back by game 3 or 4.
    p, src = I.out_probs({"designation": "OUT", "weeks_lo": 2, "weeks_hi": 3, "date": "2026-11-01T00:00Z"},
                         0, 6, MODEL, season_end, NOW)
    assert src == "reported" and p[0] == 1 and p[1] == 1 and p[5] == 0
    assert (np.diff(p) <= 0).all()
    # Designated to return: inside the 21-day window.
    p, src = I.out_probs({"designation": "IR-R"}, 6, 5, MODEL, season_end, NOW)
    assert src == "designated" and p[0] == 1 and p[3] == 0
    # Plain IR: the 4-game minimum, then the history curve.
    p, src = I.out_probs({"designation": "IR", "body": "Hamstring"}, 1, 6, MODEL, season_end, NOW)
    assert src == "ir_min" and (p[:3] == 1).all() and p[3] < 1
    # Out: history curve conditioned on games already missed.
    p0, _ = I.out_probs({"designation": "OUT", "body": "Ankle"}, 0, 4, MODEL, season_end, NOW)
    p2, _ = I.out_probs({"designation": "OUT", "body": "Ankle"}, 2, 4, MODEL, season_end, NOW)
    assert p0[0] == 1 and p0[1] == pytest.approx(0.5) and p2[1] == pytest.approx(0.2 / 0.3)
    # Questionable / healthy: nothing known.
    p, src = I.out_probs({"designation": "QUESTIONABLE"}, 0, 4, MODEL, season_end, NOW)
    assert src == "healthy" and (p == 0).all()


def _avail(p_out=None, weeks=(3, 4, 5, 6, 7, 8)):
    pos = {"a_rb": "RB", "a_rb2": "RB", "a_wr": "WR"}
    return I.Availability(list(weeks), p_out or {}, MODEL["hazard"], np.array(MODEL["curves"]["new"]), pos)


def test_draws_match_the_outlook_and_the_injury_rate():
    av = _avail({"a_rb": np.array([1.0, 0.6, 0.3, 0.0, 0.0, 0.0])})
    ids = ["a_rb", "a_wr"]
    a = av.draw(ids, np.ones((2, 6), bool), 20000, seed=1)
    back = a[:, 0, :].mean(axis=0)
    # P(available) for the known injury: 1 - outlook, minus a sliver of new-injury risk after he is back.
    assert back[1] == pytest.approx(0.4, abs=0.02) and back[2] == pytest.approx(0.7, abs=0.03)
    # A healthy player: availability follows the analytic healthy curve.
    assert a[:, 1, :].mean(axis=0) == pytest.approx(av.healthy_curve("WR", 6), abs=0.015)
    # Once out, out for at least that week; absences are contiguous runs.
    assert not a[:, 0, 0].any()
    assert a[:, 1, 0].all()  # this week is known: no new injuries in week 0


def _team_league():
    me = _team("a", [("a_rb", "RB", "RB"), ("a_rb2", "RB", "BENCH"), ("a_wr", "WR", "WR")])
    lg = _league(["RB", "WR"], me)
    projs = {w: _proj([{"player_id": "a_rb", "name": "a_rb", "position": "RB", "proj": 15.0},
                       {"player_id": "a_rb2", "name": "a_rb2", "position": "RB", "proj": 8.0},
                       {"player_id": "a_wr", "name": "a_wr", "position": "WR", "proj": 12.0}]).assign(
        p10=lambda d: d.proj * 0.5, p90=lambda d: d.proj * 1.5) for w in (3, 4, 5, 6, 7, 8)}
    return lg, projs


def test_healthy_players_keep_their_expected_points_and_depth_adds_value():
    lg, projs = _team_league()
    av = _avail()
    sc = Scorer(lg, projs, avail=av)
    # Expected (Scorer.pts) is unchanged for healthy players; the value when he plays is scaled up.
    assert sc.pts[sc.idx["a_wr"]] == pytest.approx(12.0)
    assert sc.play[sc.idx["a_wr"], 3] > 12.0
    ws = WeekSim(sc, projs, _vm(), 20000, seed=3)
    team = lg.teams["a"].roster
    scores, exp = ws.team(team)
    # The WR has no backup: his mean contribution is preserved (12 per week).
    wr_only = ws.team([s for s in team if s.player_id == "a_wr"])[1]
    assert all(wr_only[w] == pytest.approx(12.0, rel=0.03) for w in (4, 5, 6, 7, 8))
    # The RB slot has a backup: injuries to the starter are covered, so the team beats 15 + 12 a little.
    assert np.mean([exp[w] for w in (5, 6, 7, 8)]) > 27.0
    assert np.mean([scores[w].mean() for w in (5, 6, 7, 8)]) > 27.0


def test_known_injury_lowers_expected_points_and_projections_borrow_his_return_projection():
    lg, projs = _team_league()
    projs = {w: (p.assign(proj=np.where(p.player_id == "a_rb", 0.0, p.proj)) if w in (3, 4) else p)
             for w, p in projs.items()}  # projected to sit weeks 3-4
    av = _avail({"a_rb": np.array([1.0, 0.7, 0.3, 0.1, 0.0, 0.0])})
    sc = Scorer(lg, projs, avail=av)
    i = sc.idx["a_rb"]
    assert sc.healthy[i, 1] == pytest.approx(15.0)          # borrowed from his first week back
    assert sc.pts[i, 1] == pytest.approx(15.0 * 0.3)         # P(back) x healthy
    assert sc.pts[i, 2] == pytest.approx(15.0 * 0.7)
    out = I.expected_projs(projs, av)
    assert out[4].set_index("player_id").proj["a_rb"] == pytest.approx(15.0 * 0.3)
    assert out[3] is projs[3]


def test_null_trade_still_zero_with_injuries():
    lg, projs = _team_league()
    av = _avail({"a_rb": np.array([1.0, 0.5, 0.2, 0.0, 0.0, 0.0])})
    (s0, s1), (p0, p1) = S.week_scores([lg, lg], projs, sorted(projs), _vm(), 2000, 5, avail=av)
    for w in projs:
        assert np.array_equal(s0[w], s1[w]) and p0[w] == p1[w]
