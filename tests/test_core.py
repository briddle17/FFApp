import numpy as np
import pandas as pd

from ffproj.leagues import espn, sleeper
from ffproj.model import ew_prior
from ffproj.scoring import Scoring, expected_pa_points, fantasy_points, pa_points, preset
from ffproj.variance import PA_DIV_FLOOR, QGRID, VarianceModel, matchup


def test_ew_prior_matches_brute_force():
    rng = np.random.default_rng(0)
    df = pd.DataFrame({"k": list("aaaabbb"), "t": [1, 2, 4, 9, 3, 4, 30], "x": rng.normal(size=7),
                       "valid": [True, True, False, True, True, True, True]}).sort_values(["k", "t"])
    out = ew_prior(df, "k", "t", ["x"], halflife=3.0, valid="valid")
    for i, row in df.reset_index(drop=True).iterrows():
        prev = df[(df.k == row.k) & (df.t < row.t) & df.valid]
        w = 0.5 ** ((row.t - prev.t) / 3.0)
        assert np.isclose(out.S_x.iloc[i], (w * prev.x).sum())
        assert np.isclose(out.W.iloc[i], w.sum())


def test_scoring_presets():
    row = pd.DataFrame([{"position": "WR", "rec": 5, "rec_yds": 80, "rec_td": 1}])
    assert np.isclose(fantasy_points(row, preset("ppr"))[0], 5 + 8 + 6)
    assert np.isclose(fantasy_points(row, preset("half"))[0], 2.5 + 8 + 6)
    assert np.isclose(fantasy_points(row, preset("standard"))[0], 8 + 6)


def test_points_allowed_tiers():
    s = Scoring()
    assert list(pa_points(np.array([0, 3, 10, 20, 30, 40, 50]), s)) == [5, 4, 3, 0, -1, -3, -5]
    # expectation over a wide distribution sits between the tiers it spans
    e = expected_pa_points(np.array([21.0]), 10.0, s)[0]
    assert -1 < e < 3


def test_sleeper_scoring_translation():
    s = sleeper.translate_scoring({"pass_yd": 0.04, "pass_td": 6, "rec": 1, "rec_yd": 0.1, "bonus_rec_te": 0.5,
                                   "fgm_0_19": 3, "fgm_20_29": 3, "fgm_30_39": 3, "fgm_50p": 5,
                                   "pts_allow_0": 10, "pts_allow_35p": -4, "pass_fd": 0.5, "idp_tkl": 1})
    assert s.pass_td == 6 and s.rec == 1 and s.rec_bonus_te == 0.5 and s.fg_0_39 == 3 and s.fg_50p == 5
    assert s.pa_tiers[0] == (0, 10.0) and s.pa_tiers[-1] == (999, -4.0)
    assert any("pass_fd" in u for u in s.unmapped) and not any("idp" in u for u in s.unmapped)


def test_espn_scoring_translation():
    items = [{"statId": 3, "points": 0.04}, {"statId": 4, "points": 4}, {"statId": 53, "points": 1},
             {"statId": 42, "points": 0.1}, {"statId": 8, "points": 1},  # +1 per 25 passing yards
             {"statId": 89, "points": 5}, {"statId": 125, "points": -5}, {"statId": 94, "points": 6},
             {"statId": 17, "points": 2}]
    s = espn.translate_scoring(items)
    assert np.isclose(s.pass_yds, 0.04 + 1 / 25) and s.rec == 1 and s.dst_td == 6
    assert s.pa_tiers[0] == (0, 5.0) and s.pa_tiers[-1] == (999, -5.0)
    assert any("statId 17" in u for u in s.unmapped)


def _toy_vm():
    vm = VarianceModel()
    for p in ["QB", "WR"]:
        vm.sd_coef[p] = [3.0, 0.4]
        vm.zq[p] = np.quantile(np.random.default_rng(1).normal(size=20000), QGRID)
    vm.corr = {"QB-WR-same": 0.5}
    return vm


def test_matchup_symmetry_and_correlation():
    vm = _toy_vm()
    a = pd.DataFrame([{"player_id": "q1", "position": "QB", "team": "X", "game_id": "g1", "proj": 20.0}])
    b = pd.DataFrame([{"player_id": "q2", "position": "QB", "team": "Y", "game_id": "g2", "proj": 20.0}])
    assert abs(matchup(vm, a, b, n_sims=40000)["win_a"] - 0.5) < 0.02
    # QB + own WR stack has a wider total than QB + unrelated WR
    stack = pd.DataFrame([{"player_id": "q1", "position": "QB", "team": "X", "game_id": "g1", "proj": 20.0},
                          {"player_id": "w1", "position": "WR", "team": "X", "game_id": "g1", "proj": 15.0}])
    split = stack.assign(game_id=["g1", "g9"], team=["X", "Z"])
    s1 = vm.simulate(stack, 40000).sum(axis=1).std()
    s2 = vm.simulate(split, 40000).sum(axis=1).std()
    assert s1 > s2 * 1.05


def test_unknown_position_still_has_variance():
    # Regression: league rosters once arrived with position "?", which silently meant zero variance and
    # produced 100-0 matchup odds.
    vm = _toy_vm()
    df = pd.DataFrame([{"player_id": "x", "position": "?", "team": "X", "game_id": "g1", "proj": 12.0}])
    assert vm.simulate(df, 5000).std() > 2.0


def test_lineup_takes_position_and_name_from_projections():
    from ffproj.leagues.base import LeagueTeam, RosterSpot
    from ffproj.matchups import lineup_frame
    team = LeagueTeam("1", "T", roster=[RosterSpot("4984", "4984", "?", "QB", True, "00-1")])
    proj = pd.DataFrame([{"player_id": "00-1", "name": "Josh Allen", "position": "QB", "team": "BUF",
                          "opp": "BAL", "game_id": "g", "proj": 24.0, "p10": 13.0, "p90": 35.0,
                          "locked": False, "injury": ""}])
    row = lineup_frame(team, proj).iloc[0]
    assert row["name"] == "Josh Allen" and row["position"] == "QB" and row["matched"]


def test_realistic_lineup_margin_spread():
    # Ten independent starters per side should give a margin sd far above a single player's sd.
    vm = _toy_vm()
    side = lambda t: pd.DataFrame([{"player_id": f"{t}{i}", "position": "WR", "team": f"{t}{i}",
                                    "game_id": f"{t}g{i}", "proj": 12.0} for i in range(10)])
    res = matchup(vm, side("a"), side("b"), n_sims=20000)
    assert res["margin_sd"] > 20 and 0.4 < res["win_a"] < 0.6


def test_locked_players_score_their_actual_not_projection():
    vm = _toy_vm()
    df = pd.DataFrame([{"player_id": "q1", "position": "QB", "team": "X", "game_id": "g1", "proj": 21.5,
                        "actual": 9.4, "locked": True}])
    assert np.allclose(vm.simulate(df, 1000), 9.4)


def test_locked_players_have_no_variance():
    vm = _toy_vm()
    df = pd.DataFrame([{"player_id": "q1", "position": "QB", "team": "X", "game_id": "g1", "proj": 17.3,
                        "locked": True}])
    sims = vm.simulate(df, 1000)
    assert np.allclose(sims, 17.3)


def _synthetic_bt(n=6000, seed=3):
    """Low projections bust (often ~0), high ones are steady: the shape depends on the projection."""
    rng = np.random.default_rng(seed)
    proj = rng.uniform(4, 24, n)
    p = np.where(proj < 10, 0.35, 0.03)
    dud = rng.random(n) < p
    centre = (proj - 0.75 * p) / (1 - p)   # keeps proj the true mean, as the model assumes
    actual = np.where(dud, rng.uniform(0, 1.5, n), centre + rng.normal(0, 0.2 * proj + 1, n))
    return pd.DataFrame({"position": "WR", "proj": proj, "actual": actual, "game_id": "g",
                         "team": "T", "player_id": np.arange(n)})


def test_bucketed_quantiles_capture_projection_dependent_shape_and_roundtrip():
    import json
    bt = _synthetic_bt()
    vm = VarianceModel.fit(bt)
    low = vm.quantile(np.array([5.0]), ["WR"], 0.25)[0] / 5.0
    high = vm.quantile(np.array([22.0]), ["WR"], 0.25)[0] / 22.0
    assert low < high - 0.1   # low projections carry the big dud mass; a pooled shape would make these equal
    for lo, hi in [(4, 7), (20, 24)]:
        g = bt[(bt.proj >= lo) & (bt.proj <= hi)]
        q25 = vm.quantile(g.proj.to_numpy(), ["WR"] * len(g), 0.25)
        assert abs((g.actual.to_numpy() < q25).mean() - 0.25) < 0.08
    vm2 = VarianceModel.from_dict(json.loads(json.dumps(vm.to_dict())))
    assert np.allclose(vm2.quantile(np.array([7.0, 20.0]), ["WR", "WR"], 0.9),
                       vm.quantile(np.array([7.0, 20.0]), ["WR", "WR"], 0.9))
    old = vm.to_dict()
    old.pop("zq_b")   # pre-bucket artifact: falls back to the pooled shape
    assert VarianceModel.from_dict(old).quantile(np.array([7.0]), ["WR"], 0.5).shape == (1,)


def _volatile_bt(n=8000, seed=5):
    """Two kinds of WR at the same projection: one whose weeks swing twice as wide as the other's."""
    rng = np.random.default_rng(seed)
    proj = rng.uniform(5, 20, n)
    swingy = rng.random(n) < 0.5
    spread = np.where(swingy, 0.5, 0.25) * proj
    return pd.DataFrame({"position": "WR", "proj": proj, "actual": proj + rng.normal(0, spread),
                         # spread over games, or the pair-correlation self-merge is n^2 rows
                         "game_id": ["g%d" % (i // 8) for i in range(n)], "team": "T",
                         "player_id": np.arange(n),
                         # past_sd is what a player's own history would have reported about that swing
                         "past_sd": spread + rng.normal(0, 0.3, n)})


def test_player_volatility_widens_the_range_at_equal_projection():
    bt = _volatile_bt()
    vm = VarianceModel.fit(bt)
    assert vm.vol_coef["WR"][0] > 0
    # Same projection, different history: the volatile player must get the wider range.
    steady, volatile = np.array([[3.0]]), np.array([[9.0]])
    p, pos = np.array([12.0]), ["WR"]
    assert vm.sd(p, pos, volatile)[0] > vm.sd(p, pos, steady)[0] * 1.3
    assert vm.quantile(p, pos, 0.9, volatile)[0] > vm.quantile(p, pos, 0.9, steady)[0] + 1.0
    assert vm.quantile(p, pos, 0.1, volatile)[0] < vm.quantile(p, pos, 0.1, steady)[0] - 1.0
    # ... and that has to reach the simulator, which reads the column off the frame.
    row = {"player_id": "w1", "position": "WR", "team": "X", "game_id": "g1", "proj": 12.0}
    wide = vm.simulate(pd.DataFrame([{**row, "past_sd": 9.0}]), 20000, seed=1).std()
    tight = vm.simulate(pd.DataFrame([{**row, "past_sd": 3.0}]), 20000, seed=1).std()
    assert wide > tight * 1.3


def test_variance_model_works_without_the_volatility_columns():
    import json
    bt = _volatile_bt()
    vm = VarianceModel.fit(bt)
    plain = VarianceModel.fit(bt.drop(columns="past_sd"))
    assert plain.vol_cols == [] and not plain.vol_coef
    p, pos = np.array([12.0]), ["WR"]
    # A caller that passes no features at all, and a frame that carries none, both fall back to a + b * proj.
    assert vm.vol_features(pd.DataFrame([{"proj": 1.0}])) is None
    assert np.isclose(vm.sd(p, pos)[0], vm.sd(p, pos, np.array([[vm.vol_mean["WR"][0]]]))[0])
    row = pd.DataFrame([{"player_id": "w1", "position": "WR", "team": "X", "game_id": "g1", "proj": 12.0}])
    assert vm.simulate(row, 2000).std() > 1.0
    # A pre-volatility artifact has no vol_* keys at all.
    old = {k: v for k, v in vm.to_dict().items() if not k.startswith("vol_")}
    assert np.isclose(VarianceModel.from_dict(old).quantile(p, pos, 0.9)[0], plain.quantile(p, pos, 0.9)[0],
                      atol=0.5)


def test_questionable_player_uses_proj_full_and_never_blows_up():
    vm = _toy_vm()
    row = {"player_id": "w1", "position": "WR", "team": "X", "game_id": "g1", "p_avail": 0.05}
    # proj_full present: the 5% of draws where he plays are worth his if-he-plays projection, not 20x it.
    given = vm.simulate(pd.DataFrame([{**row, "proj": 0.6, "proj_full": 12.0}]), 40000, seed=2)[:, 0]
    assert 10.0 < given[given > 0].mean() < 15.0
    assert np.isclose(given.mean(), 0.6, atol=0.6)
    # Absent (or unusable), proj / p_avail is floored at PA_DIV_FLOOR so a 5% chance cannot imply 20x.
    for extra in ({}, {"proj_full": np.nan}, {"proj_full": 0.0}):
        sims = vm.simulate(pd.DataFrame([{**row, "proj": 0.6, **extra}]), 40000, seed=2)[:, 0]
        played = sims[sims > 0]
        assert played.mean() < 0.6 / PA_DIV_FLOOR + 4.0
        assert played.max() < 60.0
