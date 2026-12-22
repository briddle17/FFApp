import numpy as np
import pandas as pd
import pytest

from ffproj import market, ros, season as S, trades as T, values as V
from ffproj.leagues import espn, sleeper
from ffproj.leagues.base import SeasonInfo

from test_optimizer import _league, _proj, _team, _vm


# ---------------------------------------------------------------------------- brackets & playoff weeks

def test_bracket_order_keeps_top_seeds_apart():
    assert S.bracket_order(8) == [1, 8, 4, 5, 2, 7, 3, 6]
    assert S.bracket_order(4) == [1, 4, 2, 3]


def test_sleeper_playoff_round_types():
    assert sleeper.playoff_rounds(15, 6, 0) == [[15], [16], [17]]
    assert sleeper.playoff_rounds(15, 4, 1) == [[15], [16, 17]]  # two-week championship
    assert sleeper.playoff_rounds(15, 4, 2) == [[15, 16], [17, 18]]


# ---------------------------------------------------------------------------- a 4-team league

def _four(proj_a=30.0):
    teams = [_team(t, [(f"{t}_rb", "RB", "RB"), (f"{t}_wr", "WR", "BENCH")]) for t in "abcd"]
    lg = _league(["RB"], teams[0], teams[1])
    lg.teams = {t.team_id: t for t in teams}
    lg.roster_size = 2
    rows = []
    for t in "abcd":
        rows.append({"player_id": f"{t}_rb", "name": f"{t}_rb", "position": "RB", "proj": proj_a if t == "a" else 10.0})
        rows.append({"player_id": f"{t}_wr", "name": f"{t}_wr", "position": "WR", "proj": 2.0})
    proj = _proj(rows)
    return lg, proj


def _info():
    # Weeks 1-2 played, 3-4 regular season to go, 2-team playoff in week 5.
    results = []
    for w, games in {1: [("a", 100, "b", 90), ("c", 80, "d", 70)], 2: [("a", 60, "c", 95), ("b", 85, "d", 75)]}.items():
        for x, px, y, py in games:
            results += [{"week": w, "team_id": x, "opp_id": y, "points": px},
                        {"week": w, "team_id": y, "opp_id": x, "points": py}]
    return SeasonInfo(reg_season_end=4, playoff_teams=2, playoff_rounds=[[5]], results=results,
                      week_points={1: {"a": [("RB", 100.0), ("WR", 50.0)]}},
                      schedule={3: [("a", "d"), ("b", "c")], 4: [("a", "b"), ("c", "d")]})


def test_standings_record_all_play_luck_and_max_pf():
    lg, _ = _four()
    st = S.standings(lg, _info())
    assert st.loc["a", ["wins", "losses"]].tolist() == [1, 1]
    assert st.loc["c", ["wins", "losses"]].tolist() == [2, 0]
    # Week 1 a=100 beats all three; week 2 a=60 beats nobody -> all-play 3-3, expected 1.0 wins.
    assert st.loc["a", ["ap_wins", "ap_losses"]].tolist() == [3, 3]
    assert st.loc["a", "exp_wins"] == pytest.approx(1.0)
    assert st.loc["a", "luck"] == pytest.approx(0.0)
    # c went 2-0 scoring 80 (3rd of 4) and 95 (1st): all-play 4-2, so 2/3 of a win was luck.
    assert st.loc["c", ["ap_wins", "ap_losses"]].tolist() == [4, 2]
    assert st.loc["c", "luck"] == pytest.approx(2 - 4 / 3)
    # Max PF: one RB slot, so the best lineup is the RB's 100 (the WR is not eligible).
    assert st.loc["a", "max_pf"] == pytest.approx(100.0)
    assert st.loc["a", "pf"] == 160 and st.loc["a", "pa"] == 185


def test_standings_luck_carries_an_uncertainty():
    lg, _ = _four()
    st = S.standings(lg, _info())
    # a's two weeks were a 100 (beats everyone: p = 1) and a 60 (beats nobody: p = 0): the schedule could not
    # have given it anything else, so its luck has no spread.
    assert st.loc["a", "luck_sd"] == pytest.approx(0.0) and st.loc["a", "luck_z"] == 0.0
    # c scored 3rd of 4 (p = 1/3) then 1st (p = 1): var = 2/9 + 0.
    assert st.loc["c", "luck_sd"] == pytest.approx(np.sqrt(2 / 9))
    assert st.loc["c", "luck_z"] == pytest.approx((2 - 4 / 3) / np.sqrt(2 / 9))
    # b was middling both weeks: var = 2/9 + 2/9.
    assert st.loc["b", "luck_sd"] == pytest.approx(np.sqrt(4 / 9))


def test_simulation_favours_the_strong_team_and_probabilities_add_up():
    lg, proj = _four(proj_a=30.0)
    info = _info()
    base = S.standings(lg, info)
    res = S.simulate(lg, info, {w: proj for w in (3, 4, 5)}, _vm(), base, n_sims=4000)
    t = {x["team_id"]: x for x in res["teams"]}
    assert t["a"]["proj_wins"] == pytest.approx(3.0, abs=0.01)  # 30 vs 10 with sd 1: never loses
    assert t["a"]["playoff_pct"] > 0.99 and t["a"]["champ_pct"] > 0.99
    assert sum(x["champ_pct"] for x in res["teams"]) == pytest.approx(1.0)
    assert sum(x["playoff_pct"] for x in res["teams"]) == pytest.approx(2.0)
    for x in res["teams"]:
        assert x["seed_dist"].sum() == pytest.approx(1.0)
    assert t["a"]["strength"] == pytest.approx(30.0)


def test_points_seeding_ignores_record():
    lg, proj = _four(proj_a=10.0)
    info = _info()
    info.seeding = "points"
    wins = np.array([[3.0, 0.0, 0.0, 0.0]])
    pf = np.array([[100.0, 300.0, 200.0, 0.0]])
    assert S._seed(wins, pf, info, list(lg.teams))[0].tolist() == [1, 2, 0, 3]
    info.seeding = "record"
    assert S._seed(wins, pf, info, list(lg.teams))[0].tolist() == [0, 1, 2, 3]
    info.divisions = {"a": 0, "b": 0, "c": 1, "d": 1}  # division winners first: a (div 0), c (div 1)
    assert S._seed(wins, pf, info, list(lg.teams))[0].tolist() == [0, 2, 1, 3]


# ---------------------------------------------------------------------------- trades

def test_null_trade_changes_nothing_and_star_swap_moves_points():
    lg, proj = _four(proj_a=30.0)
    info = _info()
    base = S.standings(lg, info)
    projs = {w: proj for w in (3, 4, 5)}
    null = T.evaluate(lg, info, base, projs, _vm(), "a", "b", [], [], n_sims=2000)
    assert null["verdict"]["ros_points_delta"] == 0 and null["verdict"]["title_delta"] == 0
    assert null["verdict"]["this_week_win_delta"] == 0
    res = T.evaluate(lg, info, base, projs, _vm(), "a", "b", ["a_rb"], ["b_rb"], n_sims=2000)
    # a gives its 30-pt RB for a 10-pt RB: -20 per remaining week, 3 weeks.
    assert res["verdict"]["ros_points_delta"] == pytest.approx(-60.0)
    assert res["verdict"]["partner_ros_points_delta"] == pytest.approx(60.0)
    assert res["teams"]["a"]["season"]["champ_pct_after"] < res["teams"]["a"]["season"]["champ_pct_before"]
    assert "bad_for_you" in res["verdict"]["flags"]


def test_two_for_one_forces_a_drop_of_the_least_valuable_bench_player():
    lg, _ = _four()
    vals = pd.DataFrame({"player_id": ["a_rb", "a_wr", "b_rb", "b_wr"], "value": [50.0, 1.0, 20.0, 5.0]})
    after, dropped = T.apply_trade(lg, "a", "b", ["a_rb"], ["b_rb", "b_wr"], vals)
    names = [s.name for s in after.teams["a"].roster]
    assert dropped == {"a": ["a_wr"]} and set(names) == {"b_rb", "b_wr"}
    assert lg.teams["a"].roster[0].name == "a_rb"  # the original league is untouched


def test_a_roster_with_no_bench_left_to_cut_drops_its_cheapest_starter():
    lg, _ = _four()
    vals = pd.DataFrame({"player_id": ["a_rb", "a_wr", "b_rb", "b_wr"], "value": [50.0, 1.0, 20.0, 5.0]})
    # a sends its only bench player and gets two back: nothing but the starter is left to drop.
    after, dropped = T.apply_trade(lg, "a", "b", ["a_wr"], ["b_rb", "b_wr"], vals)
    assert dropped == {"a": ["a_rb"]}
    assert [s.name for s in after.teams["a"].roster] == ["b_rb", "b_wr"]  # legal size, not 3


# ---------------------------------------------------------------------------- expert blend & values

def test_expert_blend_maps_expert_order_onto_our_points():
    ours = pd.Series({"a": 100.0, "b": 80.0, "c": 60.0, "z": 0.0})
    pos = pd.Series({"a": "RB", "b": "RB", "c": "RB", "z": "RB"})
    ecr = pd.DataFrame({"player_id": ["c", "a", "b"], "position": "RB", "pos_rank": [1, 2, 3]})
    f = ros.expert_factors(ours, pos, ecr, weight=0.5)
    # c: experts' #1 gets our #1 total (100) -> (60 + 100) / 2 = 80; a: (100 + 80) / 2; b: (80 + 60) / 2.
    assert f["c"] == pytest.approx(80 / 60) and f["a"] == pytest.approx(0.9) and f["b"] == pytest.approx(70 / 80)
    assert f["z"] == 1.0  # unranked / zero projection untouched


def test_weekly_blend_keeps_our_number_skips_dst_and_players_out():
    proj = pd.DataFrame({"player_id": ["a", "b", "out", "d1", "d2"], "position": ["RB", "RB", "RB", "DST", "DST"],
                         "proj": [20.0, 10.0, 0.0, 9.0, 5.0], "p10": [5.0, 2.0, 0.0, 1.0, 0.0]})
    ecr = pd.DataFrame({"player_id": ["out", "b", "a", "d2", "d1"], "position": ["RB", "RB", "RB", "DST", "DST"],
                        "pos_rank": [1, 2, 3, 1, 2]})
    out = ros.blend_week(proj, ecr).set_index("player_id")
    # "out" (projected 0) is left out of the mapping: experts order b > a, so b gets 20 and a gets 10.
    assert out.loc["b", "proj"] == pytest.approx(15.0) and out.loc["a", "proj"] == pytest.approx(15.0)
    assert out.loc["a", "model_proj"] == 20.0 and out.loc["a", "p10"] == pytest.approx(5.0 * 0.75)
    assert out.loc["out", "proj"] == 0.0 and out.loc["out", "expert_rank"] == 1
    assert out.loc["d1", "proj"] == 9.0  # D/ST stays on our model
    assert ros.blend_week(proj, None).proj.tolist() == proj.proj.tolist()


def test_value_is_points_over_free_agent_replacement_and_never_negative():
    me = _team("me", [("star", "RB", "RB"), ("meh", "RB", "BENCH")])
    lg = _league(["RB"], me)
    week = lambda star: _proj([  # noqa: E731
        {"player_id": "star", "name": "star", "position": "RB", "proj": star},
        {"player_id": "meh", "name": "meh", "position": "RB", "proj": 4.0},
        {"player_id": "fa1", "name": "fa1", "position": "RB", "proj": 6.0},
        {"player_id": "fa2", "name": "fa2", "position": "RB", "proj": 6.0},
        {"player_id": "fa3", "name": "fa3", "position": "RB", "proj": 6.0},
        {"player_id": "fa4", "name": "fa4", "position": "RB", "proj": 1.0},
    ])
    projs = {1: week(20.0), 2: week(16.0)}
    v = V.our_values(lg, projs, baseline="waiver").set_index("player_id")
    assert v.attrs["replacement"]["RB"] == pytest.approx(6.0)  # best 3 free agents
    assert v.loc["star", "value"] == pytest.approx((20 - 6) + (16 - 6))
    assert v.loc["meh", "value"] == 0.0  # below replacement every week: worth nothing, not negative
    assert v.loc["star", "owner"] == "me" and pd.isna(v.loc["fa1", "owner"])
    # Starter line: one team, one RB slot -> the star starts; line = midpoint of him (18 ppg) and the best
    # leftover RB (6 ppg) = 12. Depth that would never start is worth nothing.
    s = V.our_values(lg, projs).set_index("player_id")
    assert s.attrs["replacement"]["RB"] == pytest.approx(12.0)
    assert s.loc["star", "value"] == pytest.approx((20 - 12) + (16 - 12))
    assert s.loc["fa1", "value"] == 0.0


def test_starter_line_fills_flex_after_dedicated_slots():
    ppg = pd.Series({"q1": 20.0, "q2": 15.0, "r1": 14.0, "r2": 13.0, "w1": 12.0, "w2": 5.0})
    pos = pd.Series({"q1": "QB", "q2": "QB", "r1": "RB", "r2": "RB", "w1": "WR", "w2": "WR"})
    # Two teams: QB, RB, SUPERFLEX. Dedicated: q1, q2 (QB), r1, r2 (RB). Superflex x2: w1 (12) and w2 (5).
    line = V.starter_levels(ppg, pos, ["QB", "RB", "SUPERFLEX"], 2)
    assert line["QB"] == pytest.approx(15.0) and line["RB"] == pytest.approx(13.0)
    assert line["WR"] == pytest.approx(5.0)


def test_market_scale_mapping_and_gap_sign():
    fc = pd.DataFrame({"player_id": ["p1", "p2", "p3"], "fc_position": "RB", "fc_value": [9000.0, 5000.0, 1000.0],
                       "fc_rank": [1, 2, 3], "fc_trend": 0})
    ecr = pd.DataFrame({"player_id": ["p2", "p1", "p3", "p4"], "position": "RB", "pos_rank": [1, 2, 3, 4],
                        "ovr_rank": [1, 2, 3, 4], "sd": 1.0})
    # Experts' #1 (p2) gets FantasyCalc's #1 RB value; ranks past FantasyCalc's list decay from its last value.
    e = V.ecr_on_fc_scale(ecr, fc.rename(columns={"fc_position": "position"}))
    assert e["p2"] == 9000 and e["p1"] == 5000 and e["p4"] == pytest.approx(850.0)
    ours = pd.DataFrame({"player_id": ["p1", "p2", "p3", "p4"], "position": "RB", "value": [10.0, 50.0, 30.0, 5.0]})
    m = V.market_values(ours, ecr, fc).set_index("player_id")
    assert m.loc["p4", "market_src"] == "experts" and m.loc["p1", "market_src"] == "fantasycalc"
    # Market order p1 > p2 > p3 > p4 takes our sorted values 50, 30, 10, 5.
    assert m.loc["p1", "market_pts"] == 50 and m.loc["p1", "gap"] == -40  # market likes p1 far more: sell
    assert m.loc["p2", "gap"] == 20                                         # we like p2 more: buy


def test_fantasypros_defence_codes_map_to_nflverse():
    raw = pd.DataFrame({"page_type": ["redraft-dst", "redraft-dst"], "player": ["Tampa Bay", "Green Bay"],
                        "id": ["1", "2"], "pos": ["DST", "DST"], "tm": ["TBB", "GBP"], "ecr": [1.0, 2.0],
                        "sd": 0.5, "best": 1, "worst": 3})
    out = market.shape_ecr(raw)
    assert set(out.player_id) == {"DST_TB", "DST_GB"}


# ---------------------------------------------------------------------------- ESPN schedule parsing

def test_espn_parse_season():
    d = {"settings": {"scheduleSettings": {"matchupPeriodCount": 2, "playoffTeamCount": 2,
                                           "playoffMatchupPeriodLength": 2,
                                           "playoffSeedingRule": "TOTAL_POINTS_SCORED"}},
         "teams": [{"id": 1}, {"id": 2}],
         "schedule": [{"matchupPeriodId": 1, "home": {"teamId": 1, "totalPoints": 100.5},
                       "away": {"teamId": 2, "totalPoints": 90.0}},
                      {"matchupPeriodId": 2, "home": {"teamId": 2, "totalPoints": 0}, "away": {"teamId": 1}},
                      {"matchupPeriodId": 3, "home": {"teamId": 1}, "away": {"teamId": 2}}]}
    rosters = {1: {"teams": [{"id": 1, "roster": {"entries": [{"playerPoolEntry": {"player": {
        "defaultPositionId": 2, "stats": [{"scoringPeriodId": 1, "statSourceId": 0, "statSplitTypeId": 1,
                                           "appliedTotal": 12.5}]}}}]}}]}}
    info = espn.parse_season(d, week=2, rosters=rosters)
    assert info.reg_season_end == 2 and info.playoff_rounds == [[3, 4]] and info.seeding == "points"
    assert {(r["team_id"], r["points"]) for r in info.results} == {("1", 100.5), ("2", 90.0)}
    assert info.schedule == {2: [("2", "1")]}
    assert info.week_points[1]["1"] == [("RB", 12.5)]


# ---------------------------------------------------------------------------- backtest truncation

def test_truncate_hides_the_future():
    players = pd.DataFrame({"player_id": ["p"] * 3, "season": 2025, "week": [1, 2, 3]})
    teams = pd.DataFrame({"season": 2025, "week": [1, 2, 3, 4], "played": True, "pts": 20.0, "opp_pts": 17.0,
                          "team_att": 30.0, "def_sacks": 2.0, "qb_id": "q", "total_line": 44.0,
                          "margin_line": 3.0, "implied": 23.5, "opp_implied": 20.5})
    p, t = ros.truncate(players, teams, 2025, 3, lines_through=3)
    assert p.week.max() == 2
    later = t[t.week >= 3]
    assert not later.played.any() and later.pts.isna().all() and later.def_sacks.isna().all()
    assert later.qb_id.isna().all()
    assert t.loc[t.week == 3, "total_line"].notna().all() and t.loc[t.week == 4, "total_line"].isna().all()
    assert t.loc[t.week == 4, "opp_implied"].isna().all()


# ---------------------------------------------------------------------------- trade finder

def test_fast_lineup_scorer_matches_the_exact_optimizer():
    from ffproj import trade_finder as F
    rng = np.random.default_rng(3)
    slots = ["QB", "RB", "RB", "WR", "WR", "TE", "FLEX", "SUPERFLEX", "K"]
    for trial in range(30):
        pos = rng.choice(["QB", "RB", "WR", "TE", "K"], size=14, p=[0.15, 0.3, 0.35, 0.12, 0.08])
        spots = [(f"p{trial}_{i}", p, "BENCH") for i, p in enumerate(pos)]
        team = _team("a", spots)
        lg = _league(slots, team)
        proj = _proj([{"player_id": s[0], "name": s[0], "position": s[1], "proj": float(rng.uniform(0, 25))}
                      for s in spots])
        exact = S.week_lineups(lg, proj)["a"].value.sum()
        sc = F.Scorer(lg, {1: proj})
        fast, _ = sc.lineup(sc.rows([s[0] for s in spots]))
        assert fast[0] == pytest.approx(exact)


def _trade_league():
    # a: two good RBs, no WR. b: two good WRs, no RB. c: one of each. Slots: RB, WR.
    spec = {"a": [("a_rb1", "RB", 30), ("a_rb2", "RB", 25), ("a_wr", "WR", 2)],
            "b": [("b_wr1", "WR", 28), ("b_wr2", "WR", 24), ("b_rb", "RB", 3)],
            "c": [("c_rb", "RB", 20), ("c_wr", "WR", 20), ("c_wr2", "WR", 2)]}
    teams = [_team(t, [(pid, pos, "BENCH") for pid, pos, _ in sp]) for t, sp in spec.items()]
    lg = _league(["RB", "WR"], teams[0], teams[1])
    lg.teams = {t.team_id: t for t in teams}
    proj = _proj([{"player_id": pid, "name": pid, "position": pos, "proj": float(v)}
                  for sp in spec.values() for pid, pos, v in sp])
    market = {"a_rb1": 70, "a_rb2": 50, "a_wr": 1, "b_wr1": 60, "b_wr2": 48, "b_rb": 2, "c_rb": 40, "c_wr": 40,
              "c_wr2": 1}
    vals = pd.DataFrame({"player_id": list(market), "market": [float(x) for x in market.values()]})
    vals["value"] = vals.market
    info = SeasonInfo(reg_season_end=4, playoff_teams=2, playoff_rounds=[[5]],
                      schedule={3: [("a", "b")], 4: [("a", "c")]})
    return lg, {w: proj for w in (3, 4, 5)}, vals, info


def test_finder_finds_the_positional_swap_the_market_calls_fair():
    from ffproj import trade_finder as F
    lg, projs, vals, info = _trade_league()
    # b_wr1 would help more but the market says a_rb2 (50) is not enough for him (60).
    res = F.find(lg, info, projs, vals, "a", ["a_rb2"], mode="only", objectives={"ros": "want"})
    top = res["trades"][0]
    assert top["partner"] == "b" and [p["platform_id"] for p in top["get"]] == ["b_wr2"]
    assert top["me"]["ros"]["delta"] == pytest.approx(3 * 22.0)   # WR slot 2 -> 24, three weeks
    assert top["them"]["ros"]["delta"] == pytest.approx(3 * 22.0)  # RB 3 -> 25; the WR they send was on their bench
    assert top["win_win"]
    for t in res["trades"]:
        assert [p["platform_id"] for p in t["give"]] == ["a_rb2"]


def test_finder_says_whether_the_partner_would_accept():
    from ffproj import trade_finder as F
    lg, projs, vals, info = _trade_league()
    res = F.find(lg, info, projs, vals, "a", ["a_rb2"], mode="only", objectives={"ros": "want"})
    deals = {(t["partner"], tuple(p["platform_id"] for p in t["get"])): t for t in res["trades"]}
    # b has a 3-point RB: a starting RB for his bench WR fills his need and lifts his lineup.
    acc = deals[("b", ("b_wr2",))]["accept"]
    assert acc["likely"] == "yes" and acc["they_get"][0]["role"] == "starter" and acc["fills"] == ["RB"]
    assert acc["they_give"][0]["role"] == "bench"
    # c: the market calls a_rb2 (50) for c_wr (40) fair, but c would lose his only real WR (13 points a week):
    # the partner guard drops it.
    assert ("c", ("c_wr",)) not in deals
    assert all(t["accept"]["likely"] in ("yes", "maybe", "no") for t in res["trades"])
    res2 = F.find(lg, info, projs, vals, "a", ["a_rb2"], mode="only", objectives={"ros": "want"}, likely_only=True)
    assert all(t["accept"]["likely"] != "no" for t in res2["trades"])


def test_pickups_skip_a_second_kicker_or_defense():
    from ffproj import trade_finder as F
    from ffproj.leagues.base import RosterSpot
    me = _team("a", [("a_rb", "RB", "RB"), ("a_k", "K", "K")])
    lg = _league(["RB", "K"], me)
    p = _proj([{"player_id": "a_rb", "name": "a_rb", "position": "RB", "proj": 10.0},
               {"player_id": "a_k", "name": "a_k", "position": "K", "proj": 8.0},
               {"player_id": "fa_k", "name": "fa_k", "position": "K", "proj": 9.0},
               {"player_id": "fa_rb", "name": "fa_rb", "position": "RB", "proj": 6.0}])
    projs = {w: p.assign(injury=np.where((w == 4) & (p.player_id == "a_k"), "BYE", ""),
                         game_id=np.where((w == 4) & (p.player_id == "a_k"), None, p.game_id))
             for w in (3, 4, 5, 6, 7)}
    fas = [RosterSpot(f"fa:{x}", x, pos, "BENCH", False, x) for x, pos in (("fa_k", "K"), ("fa_rb", "RB"))]
    sc = F.Scorer(lg, projs, extra_ids=["fa_k", "fa_rb"])
    picks = F.best_pickups(sc, me.roster, 2, fas)
    # The free-agent kicker beats a_k and covers his bye, but nobody rosters two kickers; the RB adds nothing
    # (the RB slot is full) so the spots stay open.
    assert [x.player_id for x in picks] == []
    no_k = [s for s in me.roster if s.position != "K"]
    assert [x.player_id for x in F.best_pickups(sc, no_k, 1, fas)] == ["fa_k"]


def test_team_needs_profile_roles_needs_and_surplus():
    from ffproj import team_needs as TN
    from ffproj.simcore import Scorer
    lg, projs, vals, info = _trade_league()
    sc = Scorer(lg, projs, vals)
    prof = TN.profile(lg, sc, vals)
    b = {x["player_id"]: x for x in prof["b"]["players"]}
    assert b["b_wr1"]["role"] == "starter" and b["b_wr2"]["role"] == "bench"
    assert b["b_wr2"]["fit"] == pytest.approx(TN.BENCH_W)
    # b's WR1 is covered by his WR2 (28 -> 24): well below a lone starter's value to his team.
    assert b["b_wr1"]["replaceability"] == pytest.approx(4 / 28)
    assert prof["b"]["positions"]["RB"]["rank"] == 3 and prof["b"]["positions"]["WR"]["rank"] == 1
    assert prof["a"]["positions"]["WR"]["upgrade_ppw"] > prof["b"]["positions"]["WR"]["upgrade_ppw"]
    assert "b_wr2" in prof["b"]["surplus"]


def test_finder_package_mode_always_sends_the_marked_player_and_guards_partners():
    from ffproj import trade_finder as F
    lg, projs, vals, info = _trade_league()
    res = F.find(lg, info, projs, vals, "a", ["a_wr"], mode="package", max_give=2, objectives={"ros": "want"})
    assert res["trades"] and all("a_wr" in [p["platform_id"] for p in t["give"]] for t in res["trades"])
    for t in res["trades"]:
        assert t["them"]["ros"]["delta"] >= -15.0 - 1e-9
    strict = F.find(lg, info, projs, vals, "a", ["a_wr"], mode="package", max_give=2, partner_guard=0.0,
                    objectives={"ros": "want"})
    assert all(t["them"]["ros"]["delta"] >= 0 for t in strict["trades"])


def test_finder_scenarios_split_marked_players_across_partners():
    from ffproj import trade_finder as F
    lg, projs, vals, info = _trade_league()
    res = F.find(lg, info, projs, vals, "a", ["a_rb1", "a_rb2"], mode="only", objectives={"ros": "want"}, partner_guard=None)
    assert res["scenarios"]
    for s in res["scenarios"]:
        partners = [t["partner"] for t in s["trades"]]
        assert len(partners) == len(set(partners)) >= 2
        sent = sorted(p["platform_id"] for t in s["trades"] for p in t["give"])
        assert sent == ["a_rb1", "a_rb2"]


def test_package_value_charges_a_consolidation_premium():
    from ffproj import trade_finder as F
    assert F.package_value([50, 50]) < 100 and F.package_value([50, 50]) > 50
    assert F.package_value([80]) == pytest.approx(80)


def _sim_league():
    lg, projs, vals, info = _trade_league()
    for w in (3, 4, 5):  # some spread so the simulation has something to do
        projs[w] = projs[w].assign(p10=lambda d: d.proj * 0.5, p90=lambda d: d.proj * 1.5)
    info.results = []
    return lg, projs, vals, info, S.standings(lg, info)


def test_batch_simulation_matches_the_season_simulator():
    from ffproj import trade_finder as F
    lg, projs, vals, info, base = _sim_league()
    sc = F.Scorer(lg, projs, vals)
    after, _ = T.apply_trade(lg, "a", "b", ["a_rb2"], ["b_wr2"], vals)
    res = F.simulate_versions(sc, lg, info, base, projs, _vm(), [lg, after], [list(lg.teams), ["a", "b"]], 4000)
    ref = {t["team_id"]: t for t in S.simulate(lg, info, projs, _vm(), base, n_sims=4000)["teams"]}
    for t in lg.teams:
        assert res[0][t]["playoff_odds"] == pytest.approx(ref[t]["playoff_pct"], abs=0.03)
        assert res[0][t]["ros"] == pytest.approx(sum(ref[t]["weekly_proj"].values()))
        assert res[0][t]["floor"] <= res[0][t]["ros"] / 3 <= res[0][t]["ceiling"]
    # The positional swap helps a: more points, a higher floor, better odds.
    assert res[1]["a"]["ros"] - res[0]["a"]["ros"] == pytest.approx(66.0)
    assert res[1]["a"]["floor"] > res[0]["a"]["floor"]
    assert res[1]["a"]["playoff_odds"] >= res[0]["a"]["playoff_odds"]


def test_simulated_search_ranks_by_objective_and_honours_protect():
    from ffproj import trade_finder as F
    lg, projs, vals, info, base = _sim_league()
    res = F.find(lg, info, projs, vals, "a", ["a_rb2"], objectives={"champ_odds": "priority"}, base=base,
                 vm=_vm(), depth="quick")
    assert res["simulated"] >= 1 and res["trades"]
    top = res["trades"][0]
    assert top["me"]["champ_odds"]["delta"] is not None and top["me"]["playoff_odds"]["after"] <= 1.0
    # Score = weight x delta / unit, in "units".
    assert top["score"] == pytest.approx(F.WEIGHTS["priority"] * top["me"]["champ_odds"]["delta"] / F.UNITS["champ_odds"][0])
    prot = F.find(lg, info, projs, vals, "a", ["a_rb1", "a_rb2"], must_all=False,
                  objectives={"ros": "protect", "ceiling": "want"}, base=base, vm=_vm(), depth="quick",
                  partner_guard=None)
    assert all(t["me"]["ros"]["delta"] >= -F.UNITS["ros"][1] for t in prot["trades"])


def test_presets_and_levels():
    from ffproj import trade_finder as F
    assert F.levels_for(None, "win_now")["this_week"] == "priority"
    assert F.levels_for({"floor": "protect"}) == {"floor": "protect", "ros": "want"}  # something to maximize
    assert F.levels_for({"bogus": "want", "ros": "nope"}) == {"ros": "want"}


# ---------------------------------------------------------------------------- free-agent pickups, ROS calibration

def _four_with_fa():
    lg, proj = _four(proj_a=30.0)
    proj = pd.concat([proj, _proj([{"player_id": "fa_rb", "name": "fa_rb", "position": "RB", "proj": 15.0},
                                   {"player_id": "fa_k", "name": "fa_k", "position": "K", "proj": 9.0}])],
                     ignore_index=True)
    ids = list(proj.player_id)
    vals = pd.DataFrame({"player_id": ids, "name": ids, "position": list(proj.position),
                         "value": [0.0] * len(ids), "ros_pts": list(proj.proj * 3), "injury": ""})
    return lg, proj, vals


def test_sending_more_players_picks_up_the_best_free_agent():
    lg, proj, vals = _four_with_fa()
    info = _info()
    base = S.standings(lg, info)
    projs = {w: proj for w in (3, 4, 5)}
    # a sends both players for b's 10-pt RB: one spot opens, and the 15-pt free-agent RB beats the 10-pt RB.
    res = T.evaluate(lg, info, base, projs, _vm(), "a", "b", ["a_rb", "a_wr"], ["b_rb"], vals, n_sims=2000)
    assert res["added"] == {"a": ["fa_rb"]}
    assert res["verdict"]["ros_points_delta"] == pytest.approx(3 * (15.0 - 30.0))  # not 3 * (10 - 30)
    # A one-for-one opens nothing.
    even = T.evaluate(lg, info, base, projs, _vm(), "a", "b", ["a_rb"], ["b_rb"], vals, n_sims=2000)
    assert even["added"] == {}


def test_pickups_only_when_they_help_and_never_the_same_player_twice():
    from ffproj import trade_finder as F
    lg, proj, vals = _four_with_fa()
    fas = F.free_agents(lg, vals)
    assert {f.player_id for f in fas} == {"fa_rb", "fa_k"}
    sc = F.Scorer(lg, {3: proj}, vals, extra_ids=[f.player_id for f in fas])
    after, _ = T.apply_trade(lg, "a", "b", ["a_rb", "a_wr"], ["b_rb"], vals)
    after2, _ = T.apply_trade(after, "c", "d", ["c_rb", "c_wr"], ["d_rb"], vals)
    added = F.fill_open_spots(after2, ["a", "c"], sc, fas, set(), {t: set() for t in lg.teams}, lg)
    assert added == {"a": ["fa_rb"]}  # c gets nothing better than its RB; a kicker never starts (RB-only lineup)
    # A spot that was already empty before the trade is not filled (it is empty in the before version too).
    lg.teams["b"].roster = lg.teams["b"].roster[:1]
    after3, _ = T.apply_trade(lg, "a", "b", ["a_wr"], ["b_rb"], vals)
    assert F.fill_open_spots(after3, ["b"], sc, fas, set(), {t: set() for t in lg.teams}, lg) == {}


def test_ros_calibration_shrinks_later_weeks_only():
    rows = [{"player_id": "te1", "name": "te1", "position": "TE", "proj": 14.0},
            {"player_id": "te2", "name": "te2", "position": "TE", "proj": 6.0},
            {"player_id": "te0", "name": "te0", "position": "TE", "proj": 1.0},
            {"player_id": "wr", "name": "wr", "position": "WR", "proj": 14.0}]
    projs = {w: _proj(rows) for w in (8, 9)}
    cal = {"TE": {"a": 3.0, "b": 0.6, "x_min": 2.0, "x_max": 12.0}}
    out = ros.calibrate(projs, cal)
    assert out[8] is projs[8]  # this week untouched
    p = out[9].set_index("player_id").proj
    assert p["te1"] == pytest.approx(14.0 - (12.0 - (3.0 + 0.6 * 12.0)))  # above x_max: same cut as at x_max
    assert p["te2"] == pytest.approx(3.0 + 0.6 * 6.0)    # 6.6: the middle goes up
    assert p["te0"] == 1.0 and p["wr"] == 14.0            # outside the fitted range / other positions
    assert ros.calibrate(projs, {}) is projs
