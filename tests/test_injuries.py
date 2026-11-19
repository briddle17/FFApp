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


def test_healthy_or_questionable_players_with_news_are_not_timed_out():
    # ESPN lists healthy players with notes; a phrase like "rest of the season" or a placeholder return date
    # must not mark them out for the year.
    season_end = pd.Timestamp("2027-01-10", tz="UTC")
    for d in ("", "QUESTIONABLE"):
        row = {"designation": d, "season_out": True, "return_date": "2027-02-15", "body": "Knee - ACL"}
        p, src = I.out_probs(row, 0, 5, MODEL, season_end, NOW)
        assert src == "healthy" and (p == 0).all()


def test_live_rulings_this_week_and_stale_inactives():
    # Game-day rulings from the live feed sit a player this week; an inactive from last week's game does not.
    info = {"hall": {"designation": "INACTIVE", "date": "2026-11-01T16:32Z"},
            "scratch": {"designation": "INACTIVE", "date": "2026-10-26T16:00Z"},
            "brown": {"designation": "OUT", "date": "2026-11-01T15:00Z"},
            "long": {"designation": "OUT", "date": "2026-10-20T15:00Z"},
            "ir": {"designation": "IR-R"}, "dbt": {"designation": "DOUBTFUL"}, "q": {"designation": "QUESTIONABLE"}}
    av = I.Availability([8], {}, {}, np.array([1.0]), {}, info=info)
    live = av.live_status(pd.Timestamp("2026-10-28", tz="UTC"))
    assert live == {"hall": "Inactive", "brown": "Out", "long": "Out", "ir": "IR", "dbt": "Doubtful"}
    assert "scratch" in av.live_status()


# ---------------------------------------------------------------------------- starting QB

def _qb_world():
    from ffproj.live import assign_starting_qbs
    # Team T: weeks 1-3 played. "star" started weeks 1-2, got hurt (Out week 3), "backup" started week 3.
    teams = pd.DataFrame([{"season": 2026, "week": w, "game_id": f"g{w}", "team": "T", "played": w <= 3,
                           "qb_id": {1: "star", 2: "star", 3: "star", 4: "star", 5: None}[w]} for w in range(1, 6)])
    # The schedule lists "star" for week 3, but the box score says the backup threw.
    players = pd.DataFrame([{"player_id": q, "position": "QB", "season": 2026, "week": w, "game_id": f"g{w}",
                             "team": "T", "pass_att": a}
                            for w, q, a in [(1, "star", 35), (1, "backup", 0), (2, "star", 33), (3, "backup", 30)]])
    return assign_starting_qbs, teams, players


def test_starter_out_promotes_the_qb_who_has_been_playing():
    assign, teams, players = _qb_world()
    target = pd.DataFrame([{"player_id": "backup", "position": "QB", "team": "T", "game_id": "g4"},
                           {"player_id": "third", "position": "QB", "team": "T", "game_id": "g4"}])
    out = assign(teams, players, target, 2026, 4, injured={("star", 3), ("star", 4)})
    assert out.set_index("week").qb_id[4] == "backup"     # listed star is out
    assert out.set_index("week").qb_id[1] == "star"       # other weeks untouched


def test_blank_future_listing_returns_the_job_to_an_injured_starter_but_not_a_benched_one():
    assign, teams, players = _qb_world()
    target = pd.DataFrame([{"player_id": "star", "position": "QB", "team": "T", "game_id": "g5"},
                           {"player_id": "backup", "position": "QB", "team": "T", "game_id": "g5"}])
    # star missed week 3 hurt -> he is back as the starter when healthy
    assert assign(teams, players, target, 2026, 5, injured={("star", 3)}).set_index("week").qb_id[5] == "star"
    # star missed week 3 healthy -> benched: the backup keeps the job
    assert assign(teams, players, target, 2026, 5, injured=set()).set_index("week").qb_id[5] == "backup"


def test_flip_qbs_removes_a_healthy_primary_and_restores_an_injured_one():
    from ffproj.live import flip_qbs
    _, teams, players = _qb_world()
    row = lambda q: {"player_id": q, "name": q, "position": "QB", "team": "T", "opp": "U", "game_id": "g5"}  # noqa: E731
    target = pd.DataFrame([row("star"), row("backup")]).assign(season=2026, week=5)
    alt, info = flip_qbs(teams, players, target, target.iloc[:0], pd.Series(dtype=float), 2026, 5, {("star", 3)})
    assert info == {"T": ("star", True)} and list(alt.player_id) == ["backup"]
    # The primary is sitting hurt: the flipped game puts him back.
    alt, info = flip_qbs(teams, players, target.iloc[1:], target.iloc[:1], pd.Series(dtype=float), 2026, 5,
                         {("star", 3)})
    assert info == {"T": ("star", False)} and set(alt.player_id) == {"star", "backup"}


# ---------------------------------------------------------------------------- QB changes in the simulation

WEEKS = (3, 4, 5, 6, 7, 8)


def _qb_avail(p_out=None):
    return I.Availability(list(WEEKS), p_out or {}, {"QB": 0.06}, np.array(MODEL["curves"]["new"]),
                          {"s_qb": "QB", "b_qb": "QB"})


def _qb_projs(starter_in=True):
    # Starter 20 / backup 0.5 when the starter plays; backup 15 when he does not.
    s, b = (20.0, 0.5) if starter_in else (0.0, 15.0)
    sa, ba = (0.0, 15.0) if starter_in else (20.0, 0.5)
    rows = [{"player_id": "s_qb", "name": "s", "position": "QB", "proj": s, "proj_alt": sa, "team": "PHI"},
            {"player_id": "b_qb", "name": "b", "position": "QB", "proj": b, "proj_alt": ba, "team": "PHI"}]
    return {w: _proj(rows).assign(game_id="g", qb1="s_qb", qb1_starts=starter_in,
                                  p10=lambda d: d.proj * 0.6, p90=lambda d: d.proj * 1.4) for w in WEEKS}


def _vm_prop():
    vm = _vm()
    vm.sd_coef["QB"] = [0.0, 0.3]  # spread proportional to the projection: no zero-floor bias on 0.5-point weeks
    return vm


def test_backup_qb_scores_like_a_starter_in_simulated_weeks_the_starter_misses():
    # Only the backup is rostered; the (unrostered) starter's injuries still decide his weeks.
    lg = _league(["QB"], _team("a", [("b_qb", "QB", "QB")]))
    projs, av = _qb_projs(), _qb_avail()
    sc = Scorer(lg, projs, avail=av)
    assert "s_qb" in sc.idx
    q = av.healthy_curve("QB", len(WEEKS))
    want = q * 0.5 + (1 - q) * 15.0                     # P(starter plays) x 0.5 + P(he misses) x 15
    b = sc.idx["b_qb"]
    assert sc.pts[b, 1:] == pytest.approx(want[1:])
    ws = WeekSim(sc, projs, _vm_prop(), 20000, seed=2)
    scores, exp = ws.team(lg.teams["a"].roster)
    for j, w in enumerate(WEEKS[1:], start=1):
        miss = 1 - ws.avail[:, sc.idx["s_qb"], j].mean()          # this run's simulated starter absences
        assert miss == pytest.approx(1 - q[j], abs=0.02)
        assert exp[w] == pytest.approx((1 - miss) * 0.5 + miss * 15.0, abs=0.15)
        assert scores[w].mean() == pytest.approx((1 - miss) * 0.5 + miss * 15.0, abs=0.25)
    # Starter-level weeks exactly when the starter is out, not a blended number every week.
    j = len(WEEKS) - 1
    out = ~ws.avail[:, sc.idx["s_qb"], j]
    assert scores[WEEKS[j]][out].mean() > 12 and scores[WEEKS[j]][~out].mean() < 1


def test_injured_starter_back_early_takes_the_job_back_in_the_sim():
    lg = _league(["QB"], _team("a", [("b_qb", "QB", "QB")]))
    p_out = np.array([1.0, 1.0, 0.6, 0.3, 0.0, 0.0])
    projs, av = _qb_projs(starter_in=False), _qb_avail({"s_qb": p_out})
    sc = Scorer(lg, projs, avail=av)
    a = (1 - p_out) * av.healthy_curve("QB", len(WEEKS))   # P(starter plays)
    assert sc.pts[sc.idx["b_qb"], 1:] == pytest.approx((a * 0.5 + (1 - a) * 15.0)[1:])
    assert sc.pts[sc.idx["s_qb"], 1:] == pytest.approx((1 - p_out[1:]) * 20.0)
    # Player values use the same expectation.
    ex = I.expected_projs(projs, av)
    for j, w in enumerate(WEEKS[1:], start=1):
        v = ex[w].set_index("player_id").proj
        assert v["b_qb"] == pytest.approx(sc.pts[sc.idx["b_qb"], j])
        assert v["s_qb"] == pytest.approx(sc.pts[sc.idx["s_qb"], j])


# ---------------------------------------------------------------------------- chance to play, practice, inactives

PLAY = {"status": {"Questionable": [0.7, 900], "Doubtful": [0.01, 90]},
        "status_practice": {"Questionable|DNP": [0.5, 300], "Questionable|Full": [0.9, 300]},
        "pos_status": {"Questionable|QB": [0.4, 200]},
        "cells": {"Questionable|DNP|WR": [0.45, 100], "Questionable|Limited|QB": [0.35, 80]}}


def test_play_prob_falls_back_cell_to_practice_to_status_and_is_a_no_op_without_data():
    assert I.play_prob("Questionable", "DNP", "WR", PLAY) == 0.45
    assert I.play_prob("Questionable", "DNP", "TE", PLAY) == 0.5            # thin cell: status x practice
    assert I.play_prob("Questionable", "Limited", "WR", PLAY) == 0.7        # unseen practice: status
    assert I.play_prob("Questionable", None, "K", PLAY) == 0.7
    assert I.play_prob("QUESTIONABLE", "Full", "WR", PLAY) == 0.9           # ESPN's upper-case designation
    assert I.play_prob("Out", "DNP", "WR", PLAY) == 0.0 and I.play_prob("IR", None, "WR", PLAY) == 0.0
    assert I.play_prob("Questionable", "Full", "WR", {"status": {}}) is None and I.play_prob(None, None, None, PLAY) is None
    assert I.play_prob("Questionable", "Full", "WR", {}) is None           # no model artifact: no change
    # Quarterbacks have their own base rate between the cell and the all-position rates.
    assert I.play_prob("Questionable", "Limited", "QB", PLAY) == 0.35
    assert I.play_prob("Questionable", "Full", "QB", PLAY) == 0.4          # no QB|Full cell: QB base, not the 0.9 all-position rate


def test_qb_rates_are_their_own_and_recent_seasons_count_more():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
    import play_model as pm
    rows = [{"season": s, "week": 5, "gsis_id": f"{po}{s}{i}", "position": po, "status": "Questionable", "practice": "Limited",
             "played": float(i < k)} for po in ("QB", "WR") for s, k in ((2020, 8), (2025, 2)) for i in range(10)]
    df = pd.DataFrame(rows)
    old = pm.fit(df, qb_half_life=None, qb_own_base=False)
    new = pm.fit(df)
    assert old["cells"]["Questionable|Limited|QB"][0] == pytest.approx(old["cells"]["Questionable|Limited|WR"][0])
    assert new["cells"]["Questionable|Limited|WR"][0] == pytest.approx(old["cells"]["Questionable|Limited|WR"][0])   # others unchanged
    assert new["cells"]["Questionable|Limited|QB"][0] < old["cells"]["Questionable|Limited|QB"][0]            # recent QB sitting counts
    assert "Questionable|QB" in new["pos_status"]


def _pool_world(monkeypatch, model):
    from ffproj import live
    ros = pd.DataFrame([{"gsis_id": g, "week": 11, "status": "ACT", "team": "T", "position": "WR", "full_name": g,
                         "headshot_url": None, "espn_id": None, "sleeper_id": None} for g in ("q", "healthy", "out")])
    inj = pd.DataFrame([
        {"season": 2026, "season_type": "REG", "game_type": "REG", "week": 11, "gsis_id": "q", "report_status": "Questionable",
         "practice_status": "Did Not Participate In Practice"},
        {"season": 2026, "season_type": "REG", "game_type": "REG", "week": 11, "gsis_id": "out", "report_status": "Out",
         "practice_status": "Did Not Participate In Practice"}])
    monkeypatch.setattr(live, "load_roster_weekly", lambda s: ros)
    monkeypatch.setattr(live, "load_injuries", lambda s: inj)
    monkeypatch.setattr(I, "load_play_model", lambda: model)
    return live


def test_questionable_gets_a_chance_to_play_only_in_the_live_week_and_only_with_a_model(monkeypatch):
    live = _pool_world(monkeypatch, PLAY)
    pool = live.player_pool(2026, 11, pd.DataFrame(), live={}).set_index("player_id")
    assert pool.p_avail["q"] == 0.45 and pool.practice["q"] == "DNP"
    assert pool.p_avail["healthy"] == 1.0 and pool.p_avail["out"] == 1.0    # out stays an out (proj 0), not a discount
    assert live.player_pool(2026, 11, pd.DataFrame()).p_avail.eq(1.0).all()  # past / backtest weeks: untouched
    monkeypatch.setattr(I, "load_play_model", lambda: {})
    assert live.player_pool(2026, 11, pd.DataFrame(), live={}).p_avail.eq(1.0).all()


def test_a_questionable_player_scores_zero_in_the_other_draws_and_keeps_his_expected_value():
    vm = _vm(sd_wr=4.0)
    p = _proj([{"player_id": "q", "name": "q", "position": "WR", "proj": 6.0, "team": "A"},
               {"player_id": "h", "name": "h", "position": "WR", "proj": 6.0, "team": "B"}]).assign(
        game_id="g", p_avail=[0.5, 1.0])
    s = vm.simulate(p, n_sims=40000, seed=3, independent=True)
    assert s[:, 0].mean() == pytest.approx(6.0, abs=0.2)                    # expected value unchanged
    assert (s[:, 0] == 0).mean() == pytest.approx(0.5, abs=0.02)            # he sits half the time
    assert s[s[:, 0] > 0, 0].mean() == pytest.approx(12.0, abs=0.3)         # and scores like a 12 when he plays
    assert s[:, 1].mean() == pytest.approx(6.0, abs=0.2) and (s[:, 1] == 0).mean() < 0.1
    s2 = vm.simulate(p.drop(columns="p_avail"), n_sims=2000, seed=3, independent=True)
    assert (s2[:, 0] > 0).mean() > 0.8                                       # no column: unchanged behaviour


def test_expert_blend_compares_a_questionable_player_on_his_if_he_plays_number():
    from ffproj import ros
    proj = _proj([{"player_id": "q", "name": "q", "position": "WR", "proj": 7.5, "team": "A"},
                  {"player_id": "a", "name": "a", "position": "WR", "proj": 10.0, "team": "B"},
                  {"player_id": "b", "name": "b", "position": "WR", "proj": 5.0, "team": "C"}])
    ecr = pd.DataFrame({"player_id": ["q", "a", "b"], "pos_rank": [1, 2, 3]})
    plain = ros.blend_week(proj, ecr, 0.5)
    disc = ros.blend_week(proj.assign(p_avail=[0.5, 1.0, 1.0]), ecr, 0.5)
    f = lambda d: d.set_index("player_id").expert_factor  # noqa: E731
    # The experts rank him first. Priced at 7.5 (our 2nd best) they lift him; priced at 15 if he plays (our best) he
    # already sits where they put him, so the discount is not undone by the blend.
    assert f(plain)["q"] > 1.0 and f(disc)["q"] == pytest.approx(1.0)
    assert disc.set_index("player_id").proj["q"] == pytest.approx(7.5)


def test_practice_participation_from_blurbs_and_the_line():
    t = "Nolen (illness) didn't participate in Wednesday's practice, but was limited Thursday. He logged a full practice Friday."
    assert I.practice_from_text(t) == {"Wed": "DNP", "Thu": "Limited", "Fri": "Full"}
    assert I.practice_from_text("Baker was held out of Wednesday's practice for rest purposes.") == {"Wed": "DNP"}
    assert I.practice_from_text("Posted six tackles in a 34-6 loss on Sunday.") == {}
    assert I.practice_line({"Fri": "Full", "Wed": "DNP", "Thu": "Limited"}) == "DNP Wed · Limited Thu · Full Fri"
    assert I.practice_line({}) is None


def test_player_block_merges_espn_nflverse_and_the_practice_log(monkeypatch, tmp_path):
    monkeypatch.setattr(I, "CACHE_DIR", tmp_path)
    thu = datetime(2026, 11, 19, 15, tzinfo=timezone.utc)
    entries = [{"status": "Questionable", "date": "2026-11-19T02:00Z", "athlete": {"displayName": "S", "position": {"abbreviation": "WR"},
                "links": [{"href": "https://x/id/111/s"}]}, "shortComment": "Smith was limited in Wednesday's practice.",
                "longComment": "", "details": {"fantasyStatus": {"abbreviation": "QUESTIONABLE"}, "type": "Hamstring",
                                               "returnDate": "2026-11-22"}}]
    feed = I.parse_feed(entries, pd.DataFrame({"espn_id": ["111"], "gsis_id": ["g1"]}))
    inj = pd.DataFrame([{"gsis_id": "g1", "position": "WR", "report_status": "Questionable",
                         "practice_status": "Full Participation in Practice", "report_primary_injury": "Hamstring"},
                        {"gsis_id": "g2", "position": "RB", "report_status": "Out",
                         "practice_status": "Did Not Participate In Practice", "report_primary_injury": "Knee"}])
    b = I.player_blocks(["g1", "g2", "g3"], 2026, 12, feed, inj, thu, PLAY, {"g1": "WR"})
    assert set(b) == {"g1", "g2"}
    assert set(b["g1"]) == {"status_label", "detail", "body_part", "return_date", "news", "news_time", "practice", "p_play", "source"}
    assert b["g1"]["status_label"] == "Questionable" and b["g1"]["source"] == "ESPN"
    assert b["g1"]["practice"] == "Limited Wed · Full Thu"            # blurb gives Wednesday, nflverse the latest day
    assert b["g1"]["p_play"] == 0.9 and b["g1"]["return_date"] is None     # a Questionable return date is a placeholder
    assert b["g2"]["status_label"] == "Out" and b["g2"]["p_play"] == 0.0 and b["g2"]["source"] == "nflverse injury report"


def test_feed_cache_keeps_only_non_active_and_rostered_entries(tmp_path, monkeypatch):
    import conftest
    monkeypatch.setattr(I, "CACHE_DIR", tmp_path)
    assert [e["status"] for e in I.fetch_feed()] == ["Questionable"]
    assert len((tmp_path / "espn_injuries.json").read_text()) < 2000          # the recap text was not cached
    I.set_rostered(["222"])                                                   # a roster change forces a refetch
    assert {e["status"] for e in I.fetch_feed()} == {"Questionable", "Active"}
    assert I.feed_updated_at()
    assert conftest.ESPN_STUB["injuries"][0]["injuries"][1]["longComment"]   # the stub itself was not mutated


def test_game_day_inactive_means_out_and_the_feed_refreshes_every_four_minutes_around_kickoff(monkeypatch):
    # A stubbed ESPN entry whose designation is INACTIVE (real game-day behaviour still needs verifying on a Sunday).
    entries = [{"status": "Out", "date": "2026-11-22T16:30Z", "shortComment": "Inactive for Sunday.", "longComment": "",
                "athlete": {"displayName": "Hall", "position": {"abbreviation": "RB"}, "links": [{"href": "https://x/id/555/hall"}]},
                "details": {"fantasyStatus": {"abbreviation": "INACTIVE"}}}]
    rep = I.parse_feed(entries, pd.DataFrame({"espn_id": ["555"], "gsis_id": ["hall"]}))
    assert rep.designation.iloc[0] == "INACTIVE" and "INACTIVE" in I.OUT_NOW
    av = I.Availability([12], {}, {}, np.array([1.0]), {}, info={"hall": rep.iloc[0].to_dict()})
    assert av.live_status(pd.Timestamp("2026-11-20", tz="UTC")) == {"hall": "Inactive"}
    # Windows: 90 minutes before each kickoff through kickoff.
    k1, k2 = datetime(2026, 11, 22, 18, tzinfo=timezone.utc), datetime(2026, 11, 22, 21, 25, tzinfo=timezone.utc)
    I.set_windows({k1, k2})
    try:
        t = lambda h, m: datetime(2026, 11, 22, h, m, tzinfo=timezone.utc)  # noqa: E731
        assert not I.in_window(t(16, 29)) and I.in_window(t(16, 31)) and I.in_window(t(18, 0)) and not I.in_window(t(18, 1))
        assert I.seconds_to_next_window(t(15, 0)) == 90 * 60 and I.seconds_to_next_window(t(17, 0)) == 0
        assert I.seconds_to_next_window(t(18, 30)) == 85 * 60            # next window opens 19:55
        assert I.seconds_to_next_window(datetime(2026, 11, 23, tzinfo=timezone.utc)) is None
        # The feed's cache age follows the windows (everything that compares against FEED_TTL speeds up).
        monkeypatch.setattr(I, "in_window", lambda now=None: True)
        assert I.FEED_TTL < 300 and float(I.FEED_TTL) == I.LIVE_FEED_TTL
        monkeypatch.setattr(I, "in_window", lambda now=None: False)
        assert float(I.FEED_TTL) == I.BASE_FEED_TTL and not I.FEED_TTL < 300 and I.FEED_TTL > 300
    finally:
        I.set_windows(set())
