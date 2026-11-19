"""Best ball and H2H categories: format detection, the category maths, the best-lineup engine, the bundle reports and
the API (synthetic league, no network). Fixture: tests/nba_formats_fixtures.py."""
import numpy as np
import pytest
from fastapi.testclient import TestClient

import nba_formats_fixtures as F
from api import state
from api.main import app
from api.routers import nba
from ffproj import settings
from ffproj.nba import bestball as BB
from ffproj.nba import catservice as CS
from ffproj.nba import cats as CT
from ffproj.nba import fmtservice as FS
from ffproj.nba import formats as FM
from ffproj.nba import service as S
from ffproj.nba import sleeper as sl

KEY = "sleeper:L1"
NOFETCH = lambda g: (_ for _ in ()).throw(RuntimeError("no network in tests"))
# settings of the owner's real lock-in league (verified live 2026-11-19)
REAL = {"game_mode": 1, "type": 0, "waiver_type": 0, "num_teams": 10, "playoff_week_start": 22}


def bundle(need_opp=True, entry=None, roster="1", n=300, **lg_kw):
    return FS.build_bundle("L1", F.inputs(), roster, 5, F.NOW, n, F.league(**lg_kw), F.projection(n=n), NOFETCH,
                           entry=entry, need_opp=need_opp)


# ----------------------------------------------------------------------------------------- format detection

def test_real_lockin_league_stays_lockin():
    d = FM.detect(REAL, {"sport": "nba", "scoring_settings": {"pts": 0.5}})
    assert d["format"] == "lockin" and d["verified"] and d["source"] == "sleeper settings"


def test_unknown_settings_default_to_lockin_unverified():
    d = FM.detect({}, {})
    assert d["format"] == "lockin" and not d["verified"] and d["notes"]


def test_best_ball_and_category_hints_and_override():
    assert FM.detect({"best_ball": 1, "game_mode": 1})["format"] == "bestball"
    assert FM.detect({"best_ball": 0, "game_mode": 1})["format"] == "lockin"
    c = FM.detect({"game_mode": 1}, {"settings": {}, "scoring_type": "h2h_categories"})
    assert c["format"] == "categories" and c["categories"] == FM.CATEGORY_SETS["9cat"] and c["notes"]
    c = FM.detect({"categories": ["pts", "reb", "3pm", "fg%", "dunks"]})
    assert c["categories"] == ["pts", "reb", "tpm", "fgpct"] and c["unknown_categories"] == ["dunks"]
    # a saved override beats the settings, including the owner's lock-in league
    o = FM.detect(REAL, None, {"format": "categories", "categories": "8cat"})
    assert o["format"] == "categories" and o["source"] == "saved override" and len(o["categories"]) == 8
    assert "tov" not in o["categories"]
    assert FM.detect(REAL, None, {"format": "bestball", "period": "day"})["period"] == "day"


def test_league_build_carries_detected_format():
    assert F.league().format["format"] == "lockin"
    assert F.league({"best_ball": 1}).format["format"] == "bestball"


# --------------------------------------------------------------------------------------- category maths

def totals(rows):
    """[n, 11] components from dicts like {"pts": 10, "fgm": 4, "fga": 9}."""
    t = np.zeros((len(rows), len(CT.COMP)))
    for i, r in enumerate(rows):
        for k, v in r.items():
            t[i, CT.CX[k]] = v
    return t


def test_percentages_use_summed_makes_and_attempts_not_averaged_percentages():
    # one player 1/1 (100%), another 3/9 (33%): the team percentage is 4/10, not (100 + 33) / 2
    keys = ["fgpct"]
    mine = CT.cat_matrix(totals([{"fgm": 1 + 3, "fga": 1 + 9}]), keys)
    assert mine[0, 0] == pytest.approx(0.4)
    theirs = CT.cat_matrix(totals([{"fgm": 5, "fga": 11}]), keys)        # 45.5%
    win, tie, loss = CT.compare(mine, theirs, keys)
    assert loss[0, 0] and not win[0, 0]             # the averaged-percentage mistake would call this a win
    # no attempts at all: 0 / 0 does not blow up
    assert CT.cat_matrix(totals([{}]), keys)[0, 0] == 0.0


def test_turnovers_lower_wins_and_ties_split():
    keys = ["pts", "tov"]
    me = CT.cat_matrix(totals([{"pts": 100, "tov": 10}, {"pts": 100, "tov": 12}]), keys)
    opp = CT.cat_matrix(totals([{"pts": 90, "tov": 12}, {"pts": 100, "tov": 12}]), keys)
    w, t, l = CT.compare(me, opp, keys)
    assert w[0].tolist() == [True, True] and t[1].tolist() == [True, True] and not l.any()
    ms = CT.matchup_stats(w, t, l)
    # sim 0: 2-0 win; sim 1: 0-0 tie (counts half)
    assert ms["p_win"] == pytest.approx(0.75) and ms["p_tie"] == pytest.approx(0.5)
    assert ms["exp_cats_won"] == pytest.approx((2 + 1) / 2)


def test_matchup_win_needs_more_categories():
    keys = ["pts", "reb", "ast"]
    me = np.array([[10, 10, 0.0]]), np.array([[5, 5, 9.0]])
    w, t, l = CT.compare(me[0], me[1], keys)
    assert CT.matchup_stats(w, t, l)["p_win"] == 1.0      # 2 categories to 1
    w, t, l = CT.compare(me[1], me[0], keys)
    assert CT.matchup_stats(w, t, l)["p_win"] == 0.0


# ------------------------------------------------------------------------------- best-lineup engine

def test_best_lineup_respects_slots_and_skips_players_without_a_game():
    pos = [("PG",), ("PG",), ("PG",), ("SG",), ("C",)]
    sc = np.array([[30.0, 20.0, 10.0, 5.0, 40.0]])
    has = np.array([True, True, True, True, False])      # the 40 has no game
    sel = BB.best_lineup(sc, has, ["PG", "SG", "UTIL"], pos)[0]
    # slots PG, SG, UTIL: best is PG 30 + SG 5 + UTIL 20
    assert sel.tolist() == [True, True, False, True, False]
    # a negative score is still placed when a slot would otherwise stay empty
    sel = BB.best_lineup(np.array([[-3.0]]), np.array([True]), ["PG"], [("PG",)])[0]
    assert sel.tolist() == [True]


def test_fast_best_lineup_matches_the_lock_in_matcher():
    """The Hall-condition selector must pick exactly what lockin's bipartite matcher picks (same totals)."""
    rng = np.random.default_rng(4)
    slots = ["PG", "SG", "G", "SF", "PF", "F", "C", "UTIL", "UTIL"]
    pos = [tuple(rng.choice(["PG", "SG", "SF", "PF", "C"], size=rng.integers(1, 3), replace=False)) for _ in range(13)]
    sc = rng.normal(15, 8, (200, 13))
    has = rng.random((200, 13)) < 0.8
    fast = BB.best_lineup(sc, has, slots, pos)
    sl_ = BB.slots_for(slots, pos)
    W = np.where(has, sc + BB.OFFSET, -np.inf)
    ref = sl_.select(W, has, np.full(200, (1 << len(slots)) - 1, np.int64)) >= 0
    assert np.allclose((sc * fast).sum(1), (sc * ref).sum(1))
    assert fast.sum(1).max() <= len(slots) and not (fast & ~has).any()


def test_best_ball_outlook_weekly_and_daily():
    b = bundle(need_opp=False)
    wk = BB.Pool(b.me, b.scoring, b.league.slots, "week", b.n, BB.dates_of_week(5))
    dy = BB.Pool(b.me, b.scoring, b.league.slots, "day", b.n, BB.dates_of_week(5))
    cols = list(range(len(b.me)))
    tw, td = wk.run(cols)[0], dy.run(cols)[0]
    assert tw.shape == (300,) and tw.mean() > 0
    assert td.mean() >= tw.mean() - 1e-9                       # a lineup per day can only do better than one a week
    out = BB.outlook(wk)
    assert out["total"]["p10"] <= out["total"]["mean"] <= out["total"]["p90"]
    assert sum(d["mean"] for d in out["by_day"]) == pytest.approx(out["total"]["mean"], abs=0.3)
    # Monday is final, but which players the weekly lineup keeps still varies by sim
    mon = next(d for d in out["by_day"] if d["date"] == "2026-11-16")
    assert mon["mean"] > 0 and mon["players_with_games"] == 10
    assert all(0 <= p["p_in_lineup"] <= 1 for p in out["players"])


def test_best_ball_marginal_value_adding_and_dropping():
    b = bundle(need_opp=False)
    star = F.PLAYERS[20]                                       # a free agent
    pool = BB.Pool(b.me + [FS.LN.build_line(star["pid"], "Star", star["team"], (star["pos"],), star["aid"], None, None,
                                            5, F.NOW, b.inputs.calendar, None, {}, b.proj, b.n)],
                   b.scoring, b.league.slots, "week", b.n, BB.dates_of_week(5))
    base_cols = list(range(len(b.me)))
    base = BB.expected_total(pool, base_cols)
    assert BB.expected_total(pool, base_cols + [len(b.me)]) >= base - 1e-9         # adding never hurts
    assert BB.expected_total(pool, base_cols[:-1]) <= base + 1e-9                  # dropping never helps
    costs = BB.drop_costs(pool, base)
    assert all(c >= -1e-9 for c in costs.values()) and max(costs.values()) > 0


# ----------------------------------------------------------------------------------- category reports

def test_cats_matchup_report_is_consistent():
    b = bundle()
    r = CS.cats_matchup(b)
    assert len(r["categories"]) == 9 and r["format"]["format"] == "lockin"
    for c in r["categories"]:
        assert c["p_win"] + c["p_loss"] == pytest.approx(1.0, abs=1e-3)
        assert c["mine"]["p10"] <= c["mine"]["mean"] <= c["mine"]["p90"] + 1e-9 or c["kind"] == "pct"
    s = r["summary"]
    assert 0 <= s["p_win"] <= 1 and s["exp_cats_won"] + s["exp_cats_lost"] == pytest.approx(9.0, abs=0.01)
    assert sum(s["cats_won_distribution"]) == pytest.approx(1.0, abs=1e-3)
    assert s["p_win"] == pytest.approx(s["p_win_strict"] + 0.5 * s["p_tie"], abs=1e-3)
    # finished games are banked: Monday and Tuesday are in and there are fewer games left than rostered games
    assert r["categories"][0]["banked"]["mine"] > 0 and s["games_left"]["mine"] < 40
    assert r["notes"] and "what-if" in r["notes"][0]          # this synthetic league is lock-in


def test_cats_matchup_is_symmetric_between_the_two_rosters():
    a, c = CS.cats_matchup(bundle(roster="1")), CS.cats_matchup(bundle(roster="2"))
    assert a["summary"]["p_win"] + c["summary"]["p_win"] == pytest.approx(1.0, abs=1e-9)
    for x, y in zip(a["categories"], c["categories"]):
        assert x["p_win"] + y["p_win"] == pytest.approx(1.0, abs=1e-9)


def test_eight_cat_set_drops_turnovers_and_follows_the_league():
    r = CS.cats_matchup(bundle(entry={"format": "categories", "categories": "8cat"}))
    assert [c["key"] for c in r["categories"]] == FM.CATEGORY_SETS["8cat"] and not r["notes"]
    assert r["summary"]["n_categories"] == 8
    r9 = CS.cats_matchup(bundle(entry={"format": "categories"}))
    assert r9["summary"]["n_categories"] == 9


def test_cats_lineup_is_valid_and_not_worse_than_default():
    b = bundle()
    r = CS.cats_lineup(b)
    assert r["date"] == "2026-11-18"                           # Wednesday: the next day with games to tip
    slots = [x["slot"] for x in r["lineup"]]
    assert len(slots) == len(set(slots)) or slots.count("UTIL") <= 1
    ids = [x["player"]["id"] for x in r["lineup"]]
    assert len(ids) == len(set(ids)) and all(i in F.ME for i in ids)
    assert r["change"]["vs_default_exp_cats_won"] >= -1e-9          # the search starts from a lineup and only improves
    for x in r["lineup"] + r["bench"]:
        assert x["player"]["tip"].startswith("2026-11-18")
    assert CS.cats_lineup(b, __import__("datetime").date(2026, 11, 22))["lineup"] == []     # Sunday: no games


def test_cats_lineup_injured_player_is_not_started():
    b = FS.build_bundle("L1", F.inputs(), "1", 5, F.NOW, 300, F.league(), F.projection(n=300, injured=("p0",)), NOFETCH,
                        need_opp=True)
    r = CS.cats_lineup(b)
    assert "p0" not in [x["player"]["id"] for x in r["lineup"]]


def test_cat_waivers_rank_by_expected_categories_and_find_a_better_player():
    b = bundle()
    r = CS.cat_waivers(b, {}, {})
    assert r["candidates"] and r["baseline"]["exp_cats_won"] > 0
    vals = [c["value_cats"] for c in r["candidates"]]
    assert vals == sorted(vals, reverse=True) and [c["rank"] for c in r["candidates"]] == list(range(1, len(vals) + 1))
    top = r["candidates"][0]
    assert top["drops"] and set(top["this_week"]["by_category"]) == set(FM.CATEGORY_SETS["9cat"])
    assert all(c["player"]["id"] in F.FREE for c in r["candidates"])
    # an actual improvement exists in this league (some free agent beats someone on the roster)
    assert vals[0] > 0


# ---------------------------------------------------------------------------- best ball reports

def test_bb_waivers_and_players():
    b = bundle(need_opp=False, entry={"format": "bestball"})
    ros = F.projection(n=120, seed=9, week=6)
    w = FS.bb_waivers(b, ros, {}, {})
    assert w["format"]["format"] == "bestball" and w["candidates"]
    vals = [c["value_points"] for c in w["candidates"]]
    assert vals == sorted(vals, reverse=True)
    assert all(c["player"]["id"] in F.FREE for c in w["candidates"])
    assert len(w["baseline"]["next_weeks"]) == FS.ROS_WEEKS
    p = FS.bb_players(b, ros, {}, {})
    assert len(p["roster"]) == 10 and all(x["value_this_week"] >= -1e-6 for x in p["roster"])
    assert p["free_agents"] and p["free_agents"][0]["add_this_week"] is not None
    team = FS.team_outlook(b, ros)
    assert team["next_weeks"][0]["week"] == 6 and team["next_weeks"][0]["games"] > 0
    board = FS.bb_board(b, ros)
    assert board["players"][0]["rank"] == 1 and "no expert" in board["note"]
    pts = [x["points"] for x in board["players"]]
    assert pts == sorted(pts, reverse=True)


# ----------------------------------------------------------------------------------------------- API

@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "PATH", tmp_path / "user_settings.json")
    settings.save({"leagues": [{"platform": "sleeper", "league_id": "L1", "name": "Test League", "sport": "nba"}],
                   "default": KEY, "sleeper_username": "me"})
    monkeypatch.setenv("FFAPP_JOURNAL_DIR", str(tmp_path / "journal"))
    lg = F.league()
    inp = F.inputs()
    monkeypatch.setattr(nba, "_inputs", lambda: inp)
    monkeypatch.setattr(nba, "_league", lambda key, week, ttl=300: lg)
    monkeypatch.setattr(S, "project_week", lambda i, week, n_sim=500, seed=0, **kw: F.projection(n=n_sim))
    monkeypatch.setattr(S, "project_ros", lambda i, week, **kw: F.projection(n=100, seed=9, week=6))
    monkeypatch.setattr(S, "drop_times", lambda league_id, week: {})
    monkeypatch.setattr(sl, "trending_adds", lambda *a, **k: {})
    monkeypatch.setattr(S, "now_utc", lambda: F.NOW)
    monkeypatch.setattr(S, "current", lambda now=None: {"season": 2026, "week": 5, "max_week": 25})
    monkeypatch.setattr(FS.W, "load_results", _no_net(FS.W.load_results))
    state.clear()
    yield TestClient(app)
    state.clear()


def _no_net(fn):
    return lambda box, games, now, scoring, fetch=None: fn(box, games, now, scoring, fetch=NOFETCH)


def test_api_format_and_formats(client):
    f = client.get("/api/nba/leagues/" + KEY + "/format").json()
    assert f["format"] == "lockin" and f["verified"] and f["override"] == {}
    assert client.get("/api/nba/leagues/" + KEY, params={"week": 5}).json()["format"]["format"] == "lockin"
    cat = client.get("/api/nba/formats").json()
    assert {x["id"] for x in cat["formats"]} == {"lockin", "bestball", "categories"}
    assert [c["short"] for c in cat["category_sets"]["9cat"]][-1] == "TO"
    r = client.put("/api/nba/leagues/" + KEY + "/format", json={"format": "categories", "categories": "8cat"})
    assert r.status_code == 200 and r.json()["format"] == "categories" and len(r.json()["categories"]) == 8
    assert r.json()["override"]["format"] == "categories"
    assert client.put("/api/nba/leagues/" + KEY + "/format", json={"format": "roto"}).status_code == 400
    assert client.put("/api/nba/leagues/" + KEY + "/format", json={"format": "categories",
                                                                   "categories": ["pts", "dunks"]}).status_code == 400
    r = client.put("/api/nba/leagues/" + KEY + "/format", json={"format": None})
    assert r.json()["format"] == "lockin" and r.json()["override"] == {}


def test_api_cats_endpoints(client):
    client.put("/api/nba/leagues/" + KEY + "/format", json={"format": "categories"})
    m = client.get("/api/nba/cats/matchup", params={"league": KEY, "sims": 200})
    assert m.status_code == 200
    d = m.json()
    assert d["format"]["format"] == "categories" and d["summary"]["n_categories"] == 9 and not d.get("notes")
    assert d["freshness"]["age_seconds"] is not None and "swing" in d
    m8 = client.get("/api/nba/cats/matchup", params={"league": KEY, "sims": 200, "categories": "8cat"}).json()
    assert m8["summary"]["n_categories"] == 8
    cu = client.get("/api/nba/cats/matchup", params={"league": KEY, "sims": 200,
                                                      "categories": "pts,reb,ast"}).json()
    assert [c["key"] for c in cu["categories"]] == ["pts", "reb", "ast"]
    ln = client.get("/api/nba/cats/lineup", params={"league": KEY, "sims": 200}).json()
    assert ln["date"] == "2026-11-18" and ln["lineup"] and "change" in ln
    assert client.get("/api/nba/cats/lineup", params={"league": KEY, "date": "nonsense"}).status_code == 400
    w = client.get("/api/nba/cats/waivers", params={"league": KEY, "sims": 200}).json()
    assert w["candidates"] and w["candidates"][0]["rank"] == 1
    assert client.get("/api/nba/cats/matchup", params={"league": "sleeper:nope"}).status_code == 404


def test_api_lockin_league_gets_a_what_if_note(client):
    d = client.get("/api/nba/cats/matchup", params={"league": KEY, "sims": 200}).json()
    assert "what-if" in " ".join(d["notes"])
    # and the lock-in endpoints are untouched
    assert client.get("/api/nba/lockin", params={"league": KEY, "sims": 200}).status_code in (200, 400, 502)


def test_api_best_ball_endpoints(client):
    client.put("/api/nba/leagues/" + KEY + "/format", json={"format": "bestball", "period": "day"})
    t = client.get("/api/nba/bestball/team", params={"league": KEY, "sims": 200}).json()
    assert t["format"]["format"] == "bestball" and t["period"] == "day" and t["total"]["mean"] > 0
    assert t["by_day"] and t["players"] and t["next_weeks"] and not t.get("notes")
    w = client.get("/api/nba/bestball/waivers", params={"league": KEY, "sims": 200}).json()
    assert w["candidates"] and "value_points" in w["candidates"][0]
    p = client.get("/api/nba/bestball/players", params={"league": KEY, "sims": 200}).json()
    assert p["roster"] and p["free_agents"]
    bd = client.get("/api/nba/bestball/board", params={"league": KEY, "sims": 200, "limit": 5}).json()
    assert len(bd["players"]) == 5 and bd["players"][0]["round"] == 1


def test_api_sports_lists_new_features(client):
    nbas = next(x for x in client.get("/api/sports").json() if x["id"] == "nba")
    assert {"bestball", "categories", "lockin"} <= set(nbas["features"])
