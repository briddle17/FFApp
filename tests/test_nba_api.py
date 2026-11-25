"""Basketball router + sport registry + model helpers, with monkeypatched loaders (no network)."""
import json

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

import nba_fixtures as F
from api import state
from api.main import app
from api.routers import nba
from ffproj import settings
from ffproj.nba import espn
from ffproj.nba import model as M
from ffproj.nba import service as S
from ffproj.nba import sleeper as sl

KEY = "sleeper:L1"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "PATH", tmp_path / "user_settings.json")
    settings.save({"leagues": [{"platform": "sleeper", "league_id": "L1", "name": "Test League", "sport": "nba"},
                               {"platform": "sleeper", "league_id": "FB", "name": "Football", "sport": "nfl"}],
                   "default": KEY, "sleeper_username": "me"})
    monkeypatch.setenv("FFAPP_JOURNAL_DIR", str(tmp_path / "journal"))
    lg, hints = F.league()
    inp = F.inputs()
    monkeypatch.setattr(nba, "_inputs", lambda: inp)
    monkeypatch.setattr(nba, "_league", lambda key, week, ttl=300: lg)
    monkeypatch.setattr(S, "project_week", lambda i, week, n_sim=500, seed=0, **kw: F.projection(n=n_sim))
    monkeypatch.setattr(S, "now_utc", lambda: F.NOW)
    monkeypatch.setattr(sl, "lock_hints", lambda league_id, week: hints)
    monkeypatch.setattr(S, "current", lambda now=None: {"season": 2026, "week": 5, "max_week": 25})
    state.clear()
    yield TestClient(app)
    state.clear()


def test_sport_registry_has_basketball(client):
    nbas = next(x for x in client.get("/api/sports").json() if x["id"] == "nba")
    assert nbas["name"] == "Basketball" and nbas["positions"] == ["PG", "SG", "SF", "PF", "C"]
    assert {"lockin", "projections", "players", "leagues"} <= set(nbas["features"])
    assert nbas["first_season"] == 2019 and nbas["week"] == 5 and set(nbas["position_colors"]) == set(nbas["positions"])


def test_nba_league_saves_and_nfl_ignores_it(client):
    r = client.post("/api/leagues", json={"platform": "sleeper", "league_id": "L2", "sport": "nba", "name": "Two"})
    assert r.status_code == 200 and {x["sport"] for x in r.json()["leagues"]} == {"nba", "nfl"}
    assert client.get("/api/nfl/leagues/sleeper:L1").status_code == 404      # football router refuses a nba league
    assert client.get("/api/nba/lockin", params={"league": "sleeper:FB"}).status_code == 404


def test_projections_contract(client):
    r = client.get("/api/nba/projections", params={"league": KEY}).json()
    assert r["week"] == 5 and r["scoring"] == "Test League" and r["players"]
    row = r["players"][0]
    for k in ("player_id", "name", "position", "team", "opp", "proj", "p10", "p50", "p90", "locked", "injury",
              "p_play", "pass_att", "rush_yds", "headshot", "games", "ev_lock"):
        assert k in row
    # p1's future game scores 24 points x 0.5 = 12.0 each; p2 is Questionable: still the same sample
    assert row["proj"] == pytest.approx(12.0) and row["pass_att"] is None
    assert client.get("/api/nba/projections", params={"scoring": "League"}).status_code == 200


def test_player_detail(client):
    d = client.get("/api/nba/players/p1", params={"league": KEY}).json()
    assert {"player", "breakdown", "game_log", "nba"} <= set(d)
    assert d["player"]["player_id"] == "p1" and d["nba"]["upcoming"][0]["opp"] == "MIA"
    assert client.get("/api/nba/players/nope").status_code == 404


def test_lockin_endpoint_default_roster_from_saved_username(client):
    r = client.get("/api/nba/lockin", params={"league": KEY, "sims": 200})
    assert r.status_code == 200
    d = r.json()
    assert d["me"]["roster_id"] == "1" and d["opponent"]["roster_id"] == "2" and d["week"] == 5
    assert 0 <= d["p_win"] <= 1 and d["slots"][0]["state"] == "pending"
    assert d["slots"][0]["lock_question_applies"] and d["slots"][0]["lock_question"] and "p2" in {r["player_id"] for r in d["recommendations"]}
    assert not any(isinstance(v, float) and np.isnan(v) for v in d["total"].values())
    json.dumps(d, allow_nan=False)                                         # JSON-safe
    # the other roster's view: p3/p4 vs p1/p2
    other = client.get("/api/nba/lockin", params={"league": KEY, "roster": "2", "sims": 200}).json()
    assert other["me"]["roster_id"] == "2" and other["opponent"]["roster_id"] == "1"
    assert client.get("/api/nba/lockin", params={"league": KEY, "roster": "99"}).status_code == 400


def test_record_manual_lock_changes_the_report(client):
    before = client.get("/api/nba/lockin", params={"league": KEY, "sims": 200}).json()
    assert before["slots"][1]["state"] == "pending"
    r = client.post("/api/nba/lockin/lock", json={"league": KEY, "player_id": "p2", "game_date": "2026-11-16"})
    assert r.status_code == 200 and r.json()["lock"]["points"] == 24.0 and r.json()["lock"]["slot"] == "SG:1"
    after = client.get("/api/nba/lockin", params={"league": KEY, "sims": 200}).json()
    assert after["slots"][1]["state"] == "locked" and after["slots"][1]["locked_game"]["source"] == "manual"
    assert "p2" not in [x["player_id"] for x in after["recommendations"]]
    # a second, different lock on the same slot conflicts; a non-starter is refused; the list endpoint shows it
    again = client.post("/api/nba/lockin/lock", json={"league": KEY, "player_id": "p2", "game_date": "2026-11-17",
                                                      "points": 5.0})
    assert again.status_code == 409
    assert client.post("/api/nba/lockin/lock", json={"league": KEY, "player_id": "p5", "game_date": "2026-11-16",
                                                     "points": 1}).status_code == 400
    assert len(client.get("/api/nba/lockin/locks").json()["locks"]) == 1


def test_undo_a_recorded_lock(client):
    client.post("/api/nba/lockin/lock", json={"league": KEY, "player_id": "p2", "game_date": "2026-11-16"})
    assert client.get("/api/nba/lockin", params={"league": KEY, "sims": 200}).json()["slots"][1]["state"] == "locked"
    r = client.delete("/api/nba/lockin/lock", params={"league": KEY, "player_id": "p2", "game_date": "2026-11-16"})
    assert r.status_code == 200 and r.json()["removed"][0]["points"] == 24.0
    back = client.get("/api/nba/lockin", params={"league": KEY, "sims": 200}).json()
    assert back["slots"][1]["state"] == "pending" and "p2" in [x["player_id"] for x in back["recommendations"]]
    assert client.get("/api/nba/lockin/locks").json()["locks"] == []
    # nothing left to undo: 404, and an unknown league is a 404 too
    assert client.delete("/api/nba/lockin/lock", params={"league": KEY, "player_id": "p2"}).status_code == 404
    assert client.delete("/api/nba/lockin/lock", params={"league": "sleeper:nope", "player_id": "p2"}).status_code == 404
    # it can be recorded again after an undo (the web app's "undo the undo")
    assert client.post("/api/nba/lockin/lock", json={"league": KEY, "player_id": "p2", "game_date": "2026-11-16"}).status_code == 200


def test_lockin_slots_carry_injury_info_and_lock_certainty(client):
    d = client.get("/api/nba/lockin", params={"league": KEY, "sims": 200}).json()
    assert all("injury_info" in s["player"] for s in d["slots"] if s["player"])
    assert all(s["lock_certainty"] in ("sure", "inferred", "unknown") for s in d["slots"])
    assert d["slots"][0]["lock_certainty"] == "unknown"          # the fixture's open "did you lock it?" question
    assert all(r["lock_certainty"] in ("sure", "inferred", "unknown") for r in d["recommendations"])
    assert all("frac_left" in g for s in d["slots"] for g in s["games"])
    assert "unmatched" in d and "injury_updated_at" in d


def test_league_and_lookup_shapes(client, monkeypatch):
    d = client.get(f"/api/nba/leagues/{KEY}").json()
    assert d["lineup_slots"] == ["PG", "SG"] and d["my_team_id"] == "1" and d["matchups"][0]["is_mine"]
    monkeypatch.setattr(sl, "_get", lambda path: {"user_id": "u1"} if path == "/user/me" else
                        [{"league_id": "L1", "name": "Test League"}])
    assert client.get("/api/nba/leagues/lookup", params={"username": "me"}).json()[0]["saved"] is True


def test_espn_summary_parser():
    payload = {"header": {"competitions": [{"status": {"type": {"state": "post", "completed": True}}}]},
               "boxscore": {"players": [{"team": {"abbreviation": "NY"}, "statistics": [{
                   "keys": ["minutes", "points", "fieldGoalsMade-fieldGoalsAttempted",
                            "threePointFieldGoalsMade-threePointFieldGoalsAttempted",
                            "freeThrowsMade-freeThrowsAttempted", "rebounds", "assists", "turnovers", "steals",
                            "blocks"],
                   "athletes": [{"athlete": {"id": "1", "displayName": "A"}, "starter": True, "didNotPlay": False,
                                 "stats": ["35", "20", "7-15", "2-5", "4-4", "8", "5", "2", "1", "0"]},
                                {"athlete": {"id": "2", "displayName": "B"}, "starter": False, "didNotPlay": True,
                                 "stats": []}]}]}]}}
    out = espn.parse_summary(payload)
    a, b = out["rows"]
    assert out["completed"] and a["team"] == "NYK" and a["pts"] == 20 and a["tpm"] == 2 and a["reb"] == 8
    assert not a["dnp"] and b["dnp"]


def test_upcoming_rows_and_absence():
    def row(aid, team, game, day, season=2027):
        return {"athlete_id": aid, "athlete_display_name": aid, "team_id": team, "team_abbreviation": f"T{team}",
                "game_id": game, "season": season, "season_type": 2, "game_date_time": pd.Timestamp(day, tz="America/New_York"),
                "game_date": pd.Timestamp(day), "played": True, "minutes": 20.0}
    # team 1 played games g1..g3; "ghost" only appeared in g1 (hurt since): carries 2 missed games
    box = pd.DataFrame([row("star", 1, "g1", "2026-11-01"), row("star", 1, "g2", "2026-11-03"),
                        row("star", 1, "g3", "2026-11-05"), row("ghost", 1, "g1", "2026-11-01"),
                        row("old", 1, "g0", "2025-04-01", season=2026)])
    sched = pd.DataFrame({"game_id": ["g4"], "season": [2027], "home_id": [1], "away_id": [2],
                          "game_date_time": [pd.Timestamp("2026-11-07", tz="America/New_York")],
                          "game_date": [pd.Timestamp("2026-11-07")]})
    up = M.upcoming_rows(box, sched, pd.Timestamp("2026-11-06", tz="America/New_York"),
                         pd.Timestamp("2026-11-09", tz="America/New_York"))
    assert sorted(up["athlete_id"]) == ["ghost", "star"] and set(up["game_id"]) == {"g4"}   # last season's player is gone
    assert up.set_index("athlete_id")["miss_extra"].to_dict() == {"star": 0.0, "ghost": 2.0}
    feats = pd.DataFrame({"miss_extra": [0.0, 2.0], "pe6": [0.9, 0.9], "pe20": [0.9, 0.9], "cm": [0.0, 0.0],
                          "sr": [5.0, 5.0], "m1": [30.0, 30.0], "b2b": [0.0, 1.0], "gs": [10.0, 10.0]})
    out = M.apply_absence(feats)
    assert out["cm"].tolist() == [0, 2] and out["miss_short"].tolist() == [0.0, 1.0] and out["pe6"].iloc[1] < out["pe6"].iloc[0]
    assert out["cm2"].tolist() == [0.0, 1.0]   # streak flags follow the fold


def test_lockin_and_matchup_do_not_write_the_points_log(client, tmp_path):
    """The background poller (ffproj.nba.pointsjob) is the log's only writer: opening the pages adds no rows."""
    log = tmp_path / "journal" / "nba_points_log.jsonl"
    for path in ("/api/nba/lockin", "/api/nba/matchup"):
        assert client.get(path, params={"league": KEY, "sims": 200}).status_code == 200
    assert not log.exists() or log.read_text(encoding="utf-8") == ""


def test_fresh_is_throttled_per_league(client, monkeypatch):
    state._fresh_at.clear()
    calls = []
    real = S.build_bundle
    monkeypatch.setattr(S, "build_bundle", lambda *a, **k: calls.append(1) or real(*a, **k))
    for _ in range(3):
        assert client.get("/api/nba/lockin", params={"league": KEY, "sims": 200, "fresh": "true"}).status_code == 200
    assert len(calls) == 1          # the 2nd and 3rd taps within 30 s reuse the first forced rebuild


def test_lockin_reports_its_age_and_matchup_too(client):
    for path in ("/api/nba/lockin", "/api/nba/matchup"):
        f = client.get(path, params={"league": KEY, "sims": 200}).json()["freshness"]
        assert f["age_seconds"] >= 0 and f["built_at"] and f["stale"] is False


def test_bundle_is_urgent_only_near_a_tipoff_or_live_game(client):
    import datetime as dt
    from api.routers import nba as R
    b = S.build_bundle("L1", F.inputs(), None, 5, now=F.NOW, n_sim=200, league=F.league()[0], hints=F.league()[1])
    games = [g for t in (b.me, b.opp) for pw in t.players.values() for g in pw.games if g.status != "final"]
    assert games, "fixture needs an unplayed game"
    first = min(R.cal._aware(g.tip) for g in games)
    assert not b.urgent(first - dt.timedelta(hours=3))
    assert b.urgent(first - dt.timedelta(minutes=30))   # a deadline within the hour
    assert b.urgent(first + dt.timedelta(minutes=30))   # live / unresolved


def test_stale_lockin_is_refused_when_urgent_and_allowed_otherwise(client, monkeypatch):
    class B:
        def __init__(self, urgent): self.u = urgent
        def urgent(self, now=None): return self.u
    assert nba._stale_ok(B(True), 100)            # young enough, urgent or not
    assert not nba._stale_ok(B(True), 600)        # old and a game is close: wait for a fresh build
    assert nba._stale_ok(B(False), 600)           # old but nothing close: serve it while it rebuilds
