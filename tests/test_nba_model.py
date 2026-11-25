"""NBA model v2 pieces: market lines (parse, median, favourite), the per-game context (line vs team-rating
fallback), the blowout minutes shift and the shared pace factor."""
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
