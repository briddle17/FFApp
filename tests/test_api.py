"""API smoke/contract tests (local data only; league endpoints need the network and are covered manually)."""
import math

import pytest
from fastapi.testclient import TestClient

from api.main import app
from api.state import clean


@pytest.fixture(scope="module")
def client():
    return TestClient(app)


def test_sports_registry_drives_navigation(client):
    s = client.get("/api/sports").json()
    nfl = next(x for x in s if x["id"] == "nfl")
    assert {"season", "week", "features", "positions", "position_colors"} <= set(nfl)
    assert "projections" in nfl["features"]


def test_projections_contract(client):
    r = client.get("/api/nfl/projections").json()
    assert r["players"], "no players projected"
    row = r["players"][0]
    for k in ("player_id", "name", "position", "proj", "p10", "p90", "locked", "injury"):
        assert k in row
    # JSON must never carry NaN (browsers reject it)
    assert all(not (isinstance(v, float) and math.isnan(v)) for v in row.values())


def test_player_detail_and_404(client):
    pid = client.get("/api/nfl/projections").json()["players"][0]["player_id"]
    d = client.get(f"/api/nfl/players/{pid}").json()
    assert {"player", "breakdown", "game_log"} <= set(d)
    assert client.get("/api/nfl/players/not-a-player").status_code == 404


def test_unknown_league_is_404_not_500(client):
    assert client.get("/api/nfl/leagues/sleeper:0").status_code == 404


def test_custom_matchup(client):
    ps = client.get("/api/nfl/projections").json()["players"]
    a = [p["player_id"] for p in ps[:3]]
    b = [p["player_id"] for p in ps[3:6]]
    r = client.post("/api/nfl/matchup", json={"a": a, "b": b}).json()
    assert 0 <= r["win_a"] <= 1 and len(r["hist"]["a"]) == len(r["hist"]["edges"]) - 1


def test_clean_handles_numpy_and_nan():
    import numpy as np
    assert clean({"a": np.float64("nan"), "b": [np.int64(3), np.bool_(True)]}) == {"a": None, "b": [3, True]}
