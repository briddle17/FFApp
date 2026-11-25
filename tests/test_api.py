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


def test_what_changed_contract_and_snapshot(client):
    client.get("/api/nfl/projections")                     # this week's projections are snapshotted
    r = client.get("/api/nfl/changes").json()
    assert r["n_snapshots"] >= 1 and r["tracking_since"] and isinstance(r["changes"], list)
    pid = client.get("/api/nfl/projections").json()["players"][0]["player_id"]
    assert len(client.get(f"/api/nfl/players/{pid}/history").json()["points"]) >= 1


def test_decisions_and_duel_contracts(client):
    assert isinstance(client.get("/api/nfl/decisions").json()["events"], list)
    assert client.get("/api/nfl/leagues/sleeper:0/duel?ids=a,b").status_code == 404


def test_playoffs_and_streaming_need_a_saved_league(client):
    assert client.get("/api/nfl/leagues/sleeper:0/playoffs").status_code == 404
    assert client.get("/api/nfl/leagues/sleeper:0/streaming").status_code == 404


def test_injury_info_is_additive_and_the_endpoints_say_when_injury_news_was_fetched(client):
    r = client.get("/api/nfl/projections").json()
    assert "injury_updated_at" in r
    assert all("injury" in p and "injury_info" in p for p in r["players"])      # the old label stays
    blocks = [p["injury_info"] for p in r["players"] if p["injury_info"]]
    keys = {"status_label", "detail", "body_part", "return_date", "news", "news_time", "practice", "p_play", "source"}
    assert all(set(b) == keys for b in blocks)
    d = client.get(f"/api/nfl/players/{r['players'][0]['player_id']}").json()
    assert "injury_updated_at" in d and "injury_info" in d["player"]


def test_injuries_endpoint_returns_only_the_blocks_the_projections_carry(client):
    full = client.get("/api/nfl/projections").json()
    small = client.get("/api/nfl/injuries").json()
    assert small["injury_updated_at"] == full["injury_updated_at"]
    projected = {p["player_id"]: p["injury_info"] for p in full["players"] if p["injury_info"]}
    assert projected and all(small["players"].get(k) == v for k, v in projected.items())    # it may hold a few more
    assert len(small["players"]) < len(full["players"])                                       # but never the table


def test_alert_check_sleeps_until_the_next_kickoff_window(monkeypatch):
    from datetime import datetime, timedelta, timezone

    from api import alerts_job
    from ffproj import injuries
    assert alerts_job.CHECK_FAST == 240 and alerts_job.NEAR_KICKOFF == 90 * 60
    now = datetime.now(timezone.utc)
    injuries.set_windows({now + timedelta(minutes=100)})     # window opens in 10 minutes
    try:
        wait = injuries.seconds_to_next_window(now)
        assert 590 < wait < 610 and not injuries.in_window(now)
        assert max(30, min(alerts_job.CHECK_SLOW, wait)) == pytest.approx(wait)   # check() wakes at the window start
    finally:
        injuries.set_windows(set())
