"""NBA model v2 pieces: market lines (parse, median, favourite), the per-game context (line vs team-rating
fallback), the blowout minutes shift and the shared pace factor, the within-week availability Markov chain and the
teammate-out vacated-minutes features."""
import numpy as np
import pandas as pd

from ffproj.nba import model as M
from ffproj.nba import odds


def _params(blow=(-2.0, -1.0, -1.5, -0.5)):
    k = 1 + len(M.MIN_FEATS)
    beta = np.zeros(k + 4)
    beta[0] = 30.0
    beta[k:] = blow
    return M.Params(K=60.0, hl_rate=25.0, beta=beta, edges=M.MIN_EDGES, pools=[np.zeros(1)] * 6,
                    alpha={c: 0.05 for c in M.LATENT}, Cl=np.eye(len(M.LATENT)),
                    def_beta={c: 0.0 for c in M.LATENT}, hot=0.0, hot_sc=0.0)


def _item(name, details, total):
    return {"provider": {"name": name}, "details": details, "overUnder": total}


def test_parse_items_median_favourite_and_live_skipped():
    items = [_item("Caesars", "LAC -10.5", 225.0), _item("DraftKings", "LAC -9.5", 227.0),
             _item("ESPN Bet - Live Odds", "BOS -25.5", 256.5), _item("accuscore", "BOS -3", 200.0)]
    assert odds.parse_items(items, "LAC") == (10.0, 226.0)       # home favourite: positive home margin
    assert odds.parse_items(items, "BOS") == (-10.0, 226.0)      # home team is the underdog
    assert odds.parse_items(items, None) == (None, 226.0)        # no home team: total only
    assert odds.parse_items([], "LAC") == (None, None)


def test_game_context_line_overrides_team_ratings():
    rows = pd.DataFrame({"game_id": ["1", "1", "1", "2"], "home_away": ["home", "away", "home", "away"],
                         "t_pf": [115.0, 105.0, 115.0, 110.0], "t_pa": [108.0, 112.0, 108.0, 110.0],
                         "o_pf": [105.0, 115.0, 105.0, 110.0], "o_pa": [112.0, 108.0, 112.0, 110.0]})
    inv, hm, tot, side, g = M.game_context(rows)
    assert g == 2 and list(inv) == [0, 0, 0, 1] and list(side) == [1, -1, 1, -1]
    assert hm[0] > M.HFA and abs(hm[1] - M.HFA) < 1e-9 and tot[0] > 200      # strong home side, even game 2
    inv, hm, tot, side, g = M.game_context(rows, pd.DataFrame({"hm": [-6.0], "tot": [231.0]}, index=["1"]))
    assert hm[0] == -6.0 and tot[0] == 231.0 and abs(hm[1] - M.HFA) < 1e-9


def test_blow_delta_sits_starters_in_both_directions_and_not_in_close_games():
    P = _params()
    m1 = np.array([34.0, 14.0])
    mt = np.array([[0.0, 8.0, 25.0, -25.0]] * 2)
    d = M.blow_delta(m1, mt, P)
    assert (d[:, :2] == 0).all()                                  # inside 10 points nothing happens
    assert d[0, 2] < 0                                            # winners' starters lose minutes
    assert d[0, 3] < 0
    base = M.sim_minutes(np.array([30.0]), np.array([1.0]), P, 5, np.random.default_rng(0), None)
    shifted = M.sim_minutes(np.array([30.0]), np.array([1.0]), P, 5, np.random.default_rng(0), np.full((1, 5), -6.0))
    assert shifted.mean() < base.mean()


def test_pace_factor_moves_both_sides_together():
    P = _params()
    n, s = 2, 4000
    r = {c: np.full(n, 0.2) for c in M.LATENT}
    r.update({"p2": np.full(n, 0.5), "p3": np.full(n, 0.35), "pft": np.full(n, 0.8)})
    rng = np.random.default_rng(3)
    z = rng.standard_normal((1, s))
    pace = np.exp(0.3 * z)[np.zeros(n, int)]                       # both rows share the game's factor
    out = M.sample_parametric(r, np.full((n, s), 30.0), P, rng, pace)
    pts = out[..., M.S_IDX["pts"]]
    assert np.corrcoef(pts[0], pts[1])[0, 1] > 0.3
    ind = M.sample_parametric(r, np.full((n, s), 30.0), P, np.random.default_rng(4), None)
    assert abs(np.corrcoef(ind[0, :, 1], ind[1, :, 1])[0, 1]) < 0.1


def _gap_box():
    """Team 1 plays g1..g5; "a" has rows for g1, g2 and g5 only (g3, g4 unlisted); "b" played g1..g3 then vanished."""
    def row(aid, game, day, played=True):
        return {"athlete_id": aid, "athlete_display_name": aid, "team_id": "1", "team_abbreviation": "T1",
                "game_id": game, "season": 2026, "season_type": 2, "athlete_position_abbreviation": "G",
                "game_date_time": pd.Timestamp(day, tz="America/New_York"), "game_date": pd.Timestamp(day),
                "home_away": "home", "opponent_team_id": "2", "played": played, "did_not_play": not played,
                "minutes": 20.0 if played else np.nan, "points": 10.0 if played else np.nan,
                "starter": played}
    days = {"g1": "2026-01-01", "g2": "2026-01-03", "g3": "2026-01-05", "g4": "2026-01-07", "g5": "2026-01-09"}
    rows = [row("a", g, days[g]) for g in ("g1", "g2", "g5")] + [row("b", g, days[g]) for g in ("g1", "g2", "g3")]
    rows += [row("c", g, days[g]) for g in ("g4", "g5")]       # fills the team's game list
    box = pd.DataFrame(rows)
    for c in M.RAW.values():
        if c not in box:
            box[c] = np.where(box["played"], 3.0, np.nan)
    tg = pd.DataFrame({"game_id": list(days), "team_id": "1", "game_date_time": [pd.Timestamp(d, tz="America/New_York") for d in days.values()],
                       "game_date": [pd.Timestamp(d) for d in days.values()], "season": 2026, "opp_id": "2", "home": True, "rest_days": 1.0, "b2b": 0.0})
    return box, tg


def test_fill_absences_adds_unlisted_games_inside_a_stint_and_the_tail_only_on_request():
    from ffproj.nba import data as D
    box, tg = _gap_box()
    out = D.fill_absences(box, tg)
    a = out[out["athlete_id"] == "a"].set_index("game_id")
    assert sorted(a.index) == ["g1", "g2", "g3", "g4", "g5"] and a.loc[["g3", "g4"], "played"].eq(False).all()
    assert a.loc["g3", "did_not_play"] and np.isnan(a.loc["g3", "minutes"]) and a.loc["g3", "home_away"] == "home"
    assert sorted(out[out["athlete_id"] == "b"]["game_id"]) == ["g1", "g2", "g3"]      # no tail by default
    tail = D.fill_absences(box, tg, tail=30)
    b = tail[tail["athlete_id"] == "b"].set_index("game_id")
    assert sorted(b.index) == ["g1", "g2", "g3", "g4", "g5"] and not b.loc[["g4", "g5"], "played"].any()
    assert len(D.fill_absences(tail, tg, tail=30)) == len(tail)                         # idempotent: no duplicates
    assert out["played"].notna().all() and out.loc[box.index, "played"].eq(box["played"]).all()


def test_missed_unlisted_games_count_as_an_absence_streak_in_the_state():
    from ffproj.nba import data as D
    box, tg = _gap_box()
    df = M.build_state(box, tg)
    a = df[df["athlete_id"] == "a"].set_index("game_id")
    assert a.loc["g4", "cm"] == 1 and a.loc["g5", "cm"] == 2 and a.loc["g5", "cm2"] == 1.0   # g3, g4 missed before g5
    tail = M.build_state(box, tg, tail=30)
    assert tail[(tail["athlete_id"] == "b") & (tail["game_id"] == "g5")]["cm"].iloc[0] == 1
    p = M.p_play(df, M.Params(K=1.0, hl_rate=1.0, play_coef=np.zeros(len(M.PLAY_FEATS)), play_icpt=0.0))
    assert np.allclose(p, 0.5) and len(M.PLAY_FEATS) == len(set(M.PLAY_FEATS))


# ------------------------------------------------------------------ within-week availability persistence

def _week(pp, n_sim=40000, persist=0.6, seed=0):
    """One player's week of len(pp) games: (availability[games, sim], prev)."""
    pp = np.asarray(pp, dtype=float)
    prev = np.arange(len(pp)) - 1
    P = M.Params(K=60.0, hl_rate=25.0, persist=persist)
    return M.sim_play(pp, P, n_sim, np.random.default_rng(seed), prev), prev


def test_sim_play_keeps_each_game_marginal_and_makes_absences_persist():
    pp = [0.80, 0.70, 0.75, 0.60]
    play, _ = _week(pp)
    assert np.allclose(play.mean(1), pp, atol=0.01)                 # marginals survive the chain
    lag = [np.corrcoef(play[g - 1], play[g])[0, 1] for g in range(1, len(pp))]
    assert min(lag) > 0.3                                           # a player who sits keeps sitting
    # and the week's games-played spread widens: that is the whole point
    ind, _ = _week(pp, persist=0.0)
    assert play.sum(0).std() > 1.4 * ind.sum(0).std()
    assert abs(np.corrcoef(ind[0], ind[1])[0, 1]) < 0.03
    assert np.allclose(play.sum(0).mean(), ind.sum(0).mean(), atol=0.02)


def test_sim_play_respects_a_known_out_and_a_lock():
    play, _ = _week([0.6, 0.0, 0.9, 1.0])
    assert not play[1].any() and play[3].all()                      # p = 0 and p = 1 are never moved off
    assert abs(play[2].mean() - 0.9) < 0.01


def test_sim_play_and_fit_persistence_are_inverse_round_trips():
    """The moment estimator of fit_persistence recovers the rho the sampler was given (same formula, no frame)."""
    pp = np.array([0.8, 0.7, 0.75, 0.6])
    for rho in (0.25, 0.6):
        play, _ = _week(pp, n_sim=200000, persist=rho, seed=3)
        y, p = play.astype(float), pp[:, None]
        num = float(np.sum((y[1:] - p[1:]) * (y[:-1] - p[:-1])))
        den = float(np.sum(np.broadcast_to(p[:-1] * (1 - p[:-1]), y[:-1].shape)))
        assert abs(num / den - rho) < 0.02


def test_sim_play_is_independent_across_players():
    pp = np.full(4, 0.7)
    prev = np.array([-1, 0, -1, 2])                                 # two players, two games each
    P = M.Params(K=60.0, hl_rate=25.0, persist=0.6)
    play = M.sim_play(pp, P, 40000, np.random.default_rng(1), prev)
    assert np.corrcoef(play[0], play[1])[0, 1] > 0.3                # same player: linked
    assert abs(np.corrcoef(play[0], play[2])[0, 1]) < 0.03          # different players: not


def test_prev_game_links_a_players_games_in_tipoff_order():
    rows = pd.DataFrame({"athlete_id": ["a", "a", "b", "a"]}, index=[5, 6, 7, 8])
    assert list(M.prev_game(rows)) == [-1, 0, -1, 1]


# -------------------------------------------------------------- teammate-out vacated minutes and usage

def _team_frame(out):
    """Three teammates in one game: a 34-minute star, a 28-minute starter and a 10-minute reserve."""
    mins = np.array([34.0, 28.0, 10.0])
    return pd.DataFrame({"game_id": "g1", "team_id": "1", "athlete_id": ["star", "starter", "sub"],
                         "Sm1": mins, "Wm1": 1.0, "S_min": mins * 10, "S_fga": mins * 10 * 0.2,
                         "m1": mins, "played": ~np.asarray(out)})


def test_vacated_hands_a_sidelined_stars_minutes_to_his_teammates_and_never_to_himself():
    none = M.vacated(_team_frame([False, False, False]))
    assert (none["vac"] == 0).all() and (none["vac_fga"] == 0).all() and not none[M.VAC_FEATS].isna().any().any()
    out = M.vacated(_team_frame([True, False, False])).set_index("athlete_id")
    assert out.loc["star", "vac"] == 0.0                              # his own absence is not his own opportunity
    assert np.isclose(out.loc["starter", "vac"], 34.0 / M.VAC_SCALE)  # both of the others see the same 34 minutes
    assert np.isclose(out.loc["sub", "vac"], 34.0 / M.VAC_SCALE)      # come free; the ridge decides who absorbs it
    assert out.loc["sub", "vac_fga"] > 0 and not out[M.VAC_FEATS + ["vac_fga"]].isna().any().any()
    both = M.vacated(_team_frame([True, True, False])).set_index("athlete_id")
    assert np.isclose(both.loc["sub", "vac"], 62.0 / M.VAC_SCALE)     # two out: the sum of both averages


def test_vacated_minutes_raise_a_teammates_projected_minutes():
    P = _params()
    P.beta[1 + M.MIN_FEATS.index("vac")] = 0.4
    df = _team_frame([False, False, False])
    for c in M.MIN_FEATS:
        if c not in M.VAC_FEATS:
            df[c] = 0.0
    quiet = M.min_pred(M.vacated(df.copy()), P)
    df2 = df.copy()
    df2["played"] = [False, True, True]
    loud = M.min_pred(M.vacated(df2), P)
    assert loud[1] > quiet[1] + 1.0 and loud[2] > quiet[2] + 1.0      # the two left standing gain minutes
    assert loud[0] == quiet[0] and np.isfinite(loud).all()            # the absent star's own row is unchanged


def test_vacated_ignores_a_player_with_no_minutes_history():
    df = _team_frame([True, False, False])
    df.loc[0, ["Sm1", "Wm1", "S_min", "S_fga"]] = 0.0                 # the star has no state yet: vacates nothing
    out = M.vacated(df).set_index("athlete_id")
    assert (out["vac"] == 0).all() and not out["vac"].isna().any()
