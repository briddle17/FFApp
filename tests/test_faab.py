import numpy as np
import pandas as pd
import pytest
from sklearn.ensemble import HistGradientBoostingRegressor

from ffproj import faab as F
from ffproj.simcore import Scorer
from test_drops import _projs
from test_optimizer import _league, _team

NAMES = {"me": "Me", "r1": "Rival1", "r2": "Rival2"}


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


# ---------------------------------------------------------------- price model

def _fit(q, X, y):
    return HistGradientBoostingRegressor(loss="quantile", quantile=q, max_iter=15, max_leaf_nodes=6,
                                         min_samples_leaf=5, random_state=0).fit(X, y)


def test_exported_trees_predict_exactly_like_sklearn_including_missing_values():
    rng = np.random.default_rng(0)
    X = pd.DataFrame(rng.normal(size=(300, len(F.PRICE_FEATURES))), columns=F.PRICE_FEATURES)
    X.iloc[::7, 3] = np.nan                      # missing values must take the same branch
    y = np.log1p(np.abs(X.iloc[:, 0].fillna(0) * 3 + rng.normal(size=300)))
    model = {"features": F.PRICE_FEATURES, "quantiles": {}}
    fitted = {}
    for name, q in (("lo", 0.1), ("mid", 0.5), ("hi", 0.9)):
        fitted[name] = _fit(q, X, y)
        model["quantiles"][name] = F.export_trees(fitted[name])
    p = F.predict_price(X, model)
    for name, m in fitted.items():
        assert np.allclose(p[name], np.clip(np.expm1(m.predict(X)) / 100, 0, 1), atol=1e-12)
    # Columns are matched by name, not position.
    shuffled = F.predict_price(X[list(reversed(F.PRICE_FEATURES))], model)
    assert np.allclose(shuffled["mid"], p["mid"])


def test_predict_price_is_none_without_the_artifact(tmp_path):
    F._model.cache_clear()
    try:
        assert F._model(str(tmp_path / "missing.json")) is None
    finally:
        F._model.cache_clear()


def test_shipped_artifact_matches_the_feature_list():
    m = F._model()
    if m is None:
        pytest.skip("artifacts/faab_price.json not built (scripts/train_faab_price.py)")
    assert m["features"] == F.PRICE_FEATURES and set(m["quantiles"]) == {"lo", "mid", "hi"}
    X = F.feature_frame([F.player_features({"n_games": 6, "pts_rec": 12.0, "snap_rec": 0.7}, "RB", True, 3)
                         | F.league_features([], 9, 12, 100, "redraft", 0.5, 0.0, False)])
    p = F.predict_price(X)
    assert 0 <= p["lo"][0] <= p["mid"][0] <= p["hi"][0] <= 1


def test_league_features_use_only_earlier_winning_bids():
    bids = [{"week": 2, "bid": 10.0, "status": "complete"}, {"week": 3, "bid": 30.0, "status": "complete"},
            {"week": 3, "bid": 40.0, "status": "failed"}, {"week": 9, "bid": 90.0, "status": "complete"}]
    f = F.league_features(bids, 9, 10, 100, "dynasty", 1.0, 0.5, True)
    assert f["lg_n"] == 2 and f["lg_median"] == pytest.approx(0.2) and f["lg_spent"] == pytest.approx(40 / 1000)
    assert f["type_dynasty"] == 1 and f["type_redraft"] == 0 and f["superflex"] == 1 and f["te_prem"] == 0.5
    assert np.isnan(F.league_features([], 9, 10, 100, "redraft", 0, 0, False)["lg_median"])


def test_player_features_one_hot_position_and_default_draft_round():
    f = F.player_features({"pts_rec": 5.0, "team": "BUF", "unused": 1}, "TE", False, None)
    assert f["pos_TE"] == 1 and f["pos_RB"] == 0 and f["draft_round"] == 8 and f["pts_rec"] == 5.0
    assert "team" not in f and "unused" not in f


# ---------------------------------------------------------------- the advice

def test_advise_reports_worth_rivals_price_and_trend():
    gains = {"x": {"me": 20.0, "r1": 10.0, "r2": 0.5}}
    out = F.advise(gains, "me", {"me": 40, "r1": 60, "r2": 90}, 10, NAMES,
                   prices={"x": {"lo": 0.01, "mid": 0.05, "hi": 0.2}},
                   trends={"x": {"label": "Snap share", "from": 0.3, "to": 0.7}}, budget=100)["x"]
    assert out["gain_ppw"] == pytest.approx(2.0)
    assert [r["team_id"] for r in out["rivals"]] == ["r1"]        # r2 gains 0.05 a week: he'd bench him
    assert out["richer_rivals"] == 1
    assert out["price"]["mid"] == 5 and out["price"]["lo"] == 1 and out["price"]["hi"] == 20
    assert "2.0 lineup points a week" in out["why"] and "about $5" in out["why"] and "snap share 30% → 70%" in out["why"]


def test_advise_without_price_or_need():
    out = F.advise({"x": {"me": 1.0}}, "me", {"me": 10}, 10, NAMES)["x"]
    assert out["price"] is None and out["rivals"] == [] and "wouldn't make your lineup" in out["why"]
    free = F.advise({"x": {"me": 10.0}}, "me", {"me": 10}, 10, NAMES, prices={"x": {"lo": 0, "mid": 0, "hi": 0.04}},
                    budget=100)["x"]
    assert "usually go for $0" in free["why"] and "up to $4" in free["why"]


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


def test_history_by_position_counts_contested_claims():
    bids = [{"week": 3, "player_id": "rb1", "team_id": "a", "bid": 12.0, "status": "complete"},
            {"week": 3, "player_id": "rb1", "team_id": "b", "bid": 8.0, "status": "failed"},
            {"week": 4, "player_id": "rb2", "team_id": "a", "bid": 4.0, "status": "complete"},
            {"week": 4, "player_id": "wr1", "team_id": "b", "bid": 1.0, "status": "complete"}]
    s = F.history_summary(bids, {}, 100, {"rb1": "RB", "rb2": "RB", "wr1": "WR"})["by_position"]
    assert s["RB"] == {"n": 2, "median": 8.0, "max": 12.0, "contested": 0.5}
    assert s["WR"]["n"] == 1 and s["WR"]["contested"] == 0


def test_a_short_term_fill_in_is_not_called_useless():
    out = F.advise({"x": {"me": 1.0}}, "me", {"me": 10}, 10, NAMES, soon={"x": 1.2}, soon_weeks=2)["x"]
    assert out["soon_gain"] == 1.2 and "1.2 lineup points over the next 2 weeks, but little after that" in out["why"]
    assert "wouldn't make your lineup" in F.advise({"x": {"me": 1.0}}, "me", {"me": 10}, 10, NAMES, soon={"x": 0.0})["x"]["why"]
