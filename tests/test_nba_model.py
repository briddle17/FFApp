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
