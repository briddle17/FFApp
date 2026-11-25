"""/api/nba/matchup and /api/nba/waivers on the synthetic week (no network): shapes, the headline equal to /lockin's,
a timeline that only goes up, a clearly better free agent ranked first, locked players never offered as drops, and
the waiver / free-agent activation timing."""
import datetime as dt

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

import nba_fixtures as F
from api import state
from api.main import app
from api.routers import nba
from ffproj import settings
from ffproj.nba import calendar as cal
from ffproj.nba import lockin
from ffproj.nba import model as M
from ffproj.nba import service as S
from ffproj.nba import sleeper as sl
from ffproj.nba import waivers as WV

KEY = "sleeper:L1"
# free agents: Sleeper id -> (ESPN id, team, positions, points per game; fantasy points are half of it)
FAS = {"fa_star": ("a10", "BOS", ["PG", "SG"], 60.0), "fa_scrub": ("a11", "LAL", ["PG"], 6.0),
       "fa_late": ("a12", "BOS", ["SG"], 50.0)}


def tip(g):
    return cal.to_eastern(next(x for x in F.GAMES if x.game_id == g).tipoff).replace(tzinfo=None)


def build_projection(spec, n):
    """spec rows: (athlete id, game id, points, team, tipoff override or None)."""
    rows = pd.DataFrame({"athlete_id": [r[0] for r in spec], "game_id": [r[1] for r in spec],
                         "name": [r[0] for r in spec], "team": [r[3] for r in spec], "opp": "XXX", "home": True,
                         "tipoff": [pd.Timestamp(r[4] or tip(r[1])) for r in spec], "gno": 0, "p_play": 0.95,
                         "min_pred": 30.0, "pos": "G"})
    x = np.zeros((len(rows), n, len(M.STATS)), dtype=np.float32)
    x[..., M.S_IDX["pts"]] = np.array([r[2] for r in spec], dtype=np.float32)[:, None]
    return M.Projection(rows, x)


def this_week(n):
    spec = [("a1", "g_lal_thu", 24, "LAL", None), ("a4", "g_lal_thu", 24, "LAL", None),
            ("a5", "g_lal_thu", 24, "LAL", None), ("a2", "g_bos_wed", 24, "BOS", None),
            ("a2", "g_bos_fri", 24, "BOS", None), ("a3", "g_bos_wed", 24, "BOS", None),
            ("a3", "g_bos_fri", 24, "BOS", None)]
    for aid, team, _, pts in FAS.values():
        for g in (("g_lal_thu",) if team == "LAL" else ("g_bos_wed", "g_bos_fri")):
            spec.append((aid, g, pts, team, None))
    return build_projection(spec, n)


def ros_projection(n=50):
    d1, d2 = dt.datetime(2026, 11, 24, 19), dt.datetime(2026, 11, 26, 19)
    spec = []
    for aid, team, pts in (("a1", "LAL", 24), ("a2", "BOS", 24), ("a5", "LAL", 8), ("a10", "BOS", 60),
                           ("a11", "LAL", 6), ("a12", "BOS", 50)):
        spec += [(aid, "w6a", pts, team, d1), (aid, "w6b", pts, team, d2)]
    return build_projection(spec, n)


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "PATH", tmp_path / "user_settings.json")
    settings.save({"leagues": [{"platform": "sleeper", "league_id": "L1", "name": "Test League", "sport": "nba"}],
                   "default": KEY, "sleeper_username": "me"})
    monkeypatch.setenv("FFAPP_JOURNAL_DIR", str(tmp_path / "journal"))
    lg, hints = F.league()
    lg.bench_size = 1                                   # roster full: every add needs a drop
    lg.settings["waiver_clear_days"] = 2
    inp = F.inputs()
    extra = {k: {"full_name": k, "position": v[2][0], "fantasy_positions": v[2], "team": v[1], "active": True,
                 "injury_status": None} for k, v in FAS.items()}
    inp.meta = {**inp.meta, **extra}
    inp.mapping = {**inp.mapping, **{k: v[0] for k, v in FAS.items()}}
    monkeypatch.setattr(nba, "_inputs", lambda: inp)
    monkeypatch.setattr(nba, "_league", lambda key, week, ttl=300: lg)
    monkeypatch.setattr(S, "project_week", lambda i, week, n_sim=500, seed=0, **kw: this_week(n_sim))
    monkeypatch.setattr(S, "project_ros", lambda i, week, weeks=4, n_sim=200, **kw: ros_projection())
    monkeypatch.setattr(S, "drop_times", lambda league_id, week: {"fa_late": dt.datetime(2026, 11, 17, 12)})
    monkeypatch.setattr(sl, "trending_adds", lambda hours=24, limit=100: {"fa_star": 321})
    monkeypatch.setattr(S, "now_utc", lambda: F.NOW)
    monkeypatch.setattr(sl, "lock_hints", lambda league_id, week: hints)
    monkeypatch.setattr(S, "current", lambda now=None: {"season": 2026, "week": 5, "max_week": 25})
    state.clear()
    yield TestClient(app)
    state.clear()


def get(client, path, **kw):
    r = client.get(path, params={"league": KEY, "sims": 200, **kw})
    assert r.status_code == 200, r.text
    return r.json()


# ------------------------------------------------------------------------------------------------ matchup

def test_matchup_shape_and_headline_equals_lockin(client):
    m, l = get(client, "/api/nba/matchup"), get(client, "/api/nba/lockin")
    assert m["p_win"] == l["p_win"] and m["week"] == 5
    assert m["me"]["roster_id"] == "1" and m["opponent"]["roster_id"] == "2"
    for side in ("me", "opponent"):
        slots = m[side]["slots"]
        assert [s["slot"] for s in slots] == ["PG", "SG"]
        assert {s["state"] for s in slots} <= {"locked", "pending", "live", "open", "unknown", "empty"}
        assert all(s["banked"] is not None for s in slots)
        assert all(set(g["proj"]) == {"mean", "p10", "p90"} for s in slots for g in s["remaining_games"])
        assert set(m[side]["total"]) >= {"mean", "sd", "q05", "q95"}
    assert m["me"]["total"] == l["total"] and m["opponent"]["total"] == l["opp_total"]
    pend = m["opponent"]["pending"]
    assert pend and all(p["expected_action"] in ("LOCK", "WAIT") and p["v_next"] is not None for p in pend)
    assert {p["slot_index"] for p in pend} == {s["index"] for s in m["opponent"]["slots"] if s["base_call"]}


def test_timeline_is_monotone_and_ends_at_the_total(client):
    m = get(client, "/api/nba/matchup")
    tl = m["timeline"]
    assert [t["label"] for t in tl[:2]] == ["now", "start"] and tl[2]["date"] is not None
    for side in ("me", "opp"):
        means = [t[side]["banked_mean"] for t in tl[1:]]           # from the model's start on
        assert means == sorted(means), means
        left = [t[side]["games_left"]["starters"] for t in tl[1:]]
        assert left == sorted(left, reverse=True) and left[-1] == 0
    assert tl[-1]["me"]["banked_mean"] == pytest.approx(m["me"]["total"]["mean"], abs=0.1)
    assert tl[-1]["opp"]["banked_mean"] == pytest.approx(m["opponent"]["total"]["mean"], abs=0.1)
    assert all(0 <= t["p_ahead"] <= 1 for t in tl)


def test_opponent_view_mirrors_ours(client):
    a = get(client, "/api/nba/matchup")
    b = get(client, "/api/nba/matchup", roster="2")
    assert b["me"]["roster_id"] == "2"
    assert [s["state"] for s in a["opponent"]["slots"]] == [s["state"] for s in b["me"]["slots"]]


# ------------------------------------------------------------------------------------------------ waivers

def test_simulate_reproduces_the_advisor_plan(client):
    b = nba._bundle(KEY, None, 5, 200, "rollout")
    assert np.array_equal(lockin.simulate(b.me.state, 200, b.adv.decisions), b.adv.plan)


def test_waivers_rank_the_clearly_better_free_agent_first(client):
    w = get(client, "/api/nba/waivers")
    c = w["candidates"]
    assert c[0]["player"]["id"] == "fa_star" and c[0]["rank"] == 1
    assert c[0]["trending_adds"] == 321 and c[0]["value_points"] > 0
    ids = [x["player"]["id"] for x in c]
    assert ids.index("fa_star") < ids.index("fa_scrub")
    assert not {"p1", "p2", "p3", "p4", "p5"} & set(ids)                 # rostered somewhere in the league
    assert set(c[0]) >= {"games", "games_left", "proj_per_game", "this_week", "ros", "drops", "availability", "player"}
    assert c[0]["ros"]["weeks"][0]["week"] == 6 and c[0]["ros"]["points"] > 0
    assert w["rules"]["faab"] is None and w["me"]["roster_id"] == "1"
    assert w["baseline"]["p_win"] == pytest.approx(get(client, "/api/nba/lockin")["p_win"])


def test_locked_and_forfeiting_players_are_never_suggested_as_drops(client):
    client.post("/api/nba/lockin/lock", json={"league": KEY, "player_id": "p2", "game_date": "2026-11-16"})
    w = get(client, "/api/nba/waivers")
    refused = {x["player_id"]: x["reason"] for x in w["not_droppable"]}
    assert set(refused) == {"p1", "p2"} and "locked" in refused["p2"] and "forfeit" in refused["p1"]
    for cand in w["candidates"]:
        assert {d["player"]["id"] for d in cand["drops"]} == {"p5"}   # the only bench player
        assert cand["drops"][0]["reason"] and 1 <= len(cand["drops"]) <= 3


def test_activation_timing_is_respected(client):
    w = get(client, "/api/nba/waivers")
    by = {x["player"]["id"]: x for x in w["candidates"]}
    star, late, scrub = by["fa_star"], by["fa_late"], by["fa_scrub"]
    assert star["availability"]["state"] == "free_agent" and star["games_left"] == 2
    # dropped by a team Tue 12:00 -> on waivers 2 days -> first run Fri 03:09 -> only Friday's game counts
    assert late["availability"]["state"] == "waivers" and late["availability"]["active_from"] == "2026-11-20T03:09"
    assert [g["date"] for g in late["games"]] == ["2026-11-20"]
    # LAL tipped off Tue 7 pm and it is 11:30 pm: waivers until Wed 03:09, Thursday still counts
    assert scrub["availability"]["state"] == "waivers" and scrub["availability"]["active_from"] == "2026-11-18T03:09"
    for x in w["candidates"]:
        assert all(g["tip"] >= x["availability"]["active_from"] for g in x["games"])


def test_activation_function():
    d = dt.datetime
    tips = [d(2026, 11, 18, 19), d(2026, 11, 20, 19)]
    assert WV.activation("BOS", d(2026, 11, 18, 12), tips) == (d(2026, 11, 18, 12), None)      # before tipoff: instant
    act, why = WV.activation("BOS", d(2026, 11, 18, 20), tips)                                 # after: next 3:09 run
    assert act == d(2026, 11, 19, 3, 9) and why
    assert WV.activation("BOS", d(2026, 11, 19, 9), tips) == (d(2026, 11, 19, 9), None)        # next morning: free
    act, why = WV.activation("BOS", d(2026, 11, 19, 9), tips, d(2026, 11, 18, 22), 2)          # dropped by a team
    assert act == d(2026, 11, 21, 3, 9) and "dropped" in why


def test_lineup_value_respects_eligibility():
    slots = ("PG", "SG", "G", "UTIL")
    e = [WV.elig_row(("PG",), slots), WV.elig_row(("C",), slots), WV.elig_row(("C",), slots)]
    assert WV.lineup_value([10, 20, 30], e, slots) == 40          # the centers can only use UTIL: one scores


# ------------------------------------------------------------------- live games conditioned on the running line

def _full_game_samples(n=4000, seed=1):
    rng = np.random.default_rng(seed)
    x = np.zeros((n, len(M.STATS)), np.float32)
    S = M.S_IDX
    x[:, S["min"]] = rng.normal(32, 4, n).clip(8)
    x[:, S["fga"]] = rng.poisson(16, n)
    x[:, S["fgm"]] = rng.binomial(x[:, S["fga"]].astype(int), 0.47)
    x[:, S["tpm"]] = rng.binomial(x[:, S["fgm"]].astype(int), 0.3)
    x[:, S["fta"]] = rng.poisson(5, n)
    x[:, S["ftm"]] = rng.binomial(x[:, S["fta"]].astype(int), 0.8)
    x[:, S["pts"]] = 2 * (x[:, S["fgm"]] - x[:, S["tpm"]]) + 3 * x[:, S["tpm"]] + x[:, S["ftm"]]
    for k, lam in (("reb", 6), ("ast", 5), ("stl", 1.2), ("blk", 0.8), ("tov", 2.5)):
        x[:, S[k]] = rng.poisson(lam, n)
    return x


CUR = {"minutes": 20.0, "pts": 18.0, "reb": 9.0, "ast": 4.0, "stl": 1.0, "blk": 0.0, "tov": 2.0, "tpm": 2.0,
       "fgm": 7.0, "fga": 14.0, "ftm": 2.0, "fta": 3.0}


def test_live_partial_final_never_below_the_running_line():
    from ffproj.nba.week import condition_live
    x = _full_game_samples()
    for frac in (0.5, 0.2, 0.0, None):
        out = condition_live(x, CUR, frac)
        for k, v in CUR.items():
            col = out[:, M.S_IDX["min" if k == "minutes" else k]]
            assert (col >= v - 1e-6).all(), (k, frac)
    # nothing left: exactly the running line
    done = condition_live(x, CUR, 0.0)
    assert (done[:, M.S_IDX["pts"]] == 18).all() and (done[:, M.S_IDX["reb"]] == 9).all()
    # he played, so sims where the model had him out are not used
    x0 = x.copy()
    x0[:500] = 0
    assert (condition_live(x0, CUR, 0.5)[:, M.S_IDX["min"]] > 0).all()


def test_live_partial_conditional_mean_is_between_the_line_and_line_plus_full_game():
    from ffproj.nba.week import condition_live
    from ffproj.nba.scoring import NbaScoring, translate_scoring
    sc = translate_scoring(F.SS)
    x = _full_game_samples()
    full = float(M.fantasy(x, sc).mean())
    cur = np.zeros((1, len(M.STATS)), np.float32)
    for k, v in CUR.items():
        cur[0, M.S_IDX["min" if k == "minutes" else k]] = v
    now = float(M.fantasy(cur, sc)[0])
    got = float(M.fantasy(condition_live(x, CUR, 0.4), sc).mean())
    assert now < got < now + full
    assert got == pytest.approx(now + 0.4 * full, abs=1.5)         # thinning: E[final] = line + frac x E[full game]
    # a double-double within reach: 9 rebounds now, so the rest of the game makes it likely
    out = condition_live(x, CUR, 0.5)
    assert (out[:, M.S_IDX["reb"]] >= 10).mean() > 0.9


def test_espn_clock_fraction():
    from ffproj.nba import espn
    f = espn._frac_left
    assert f({"period": 1, "clock": 720.0}, "in") == pytest.approx(1.0)
    assert f({"period": 3, "clock": 360.0}, "in") == pytest.approx(0.375)
    assert f({"period": 4, "displayClock": "0:00"}, "in") == 0.0
    assert f({"period": 5, "clock": 150.0}, "in") == pytest.approx(150 / 2880)
    assert f({"period": 2, "clock": 1.0}, "post") is None and f({}, "in") is None


def test_keeper_value_protects_a_player_from_being_suggested(client, monkeypatch):
    # make the bench player the roster's best long-run value: protected, so nobody can be dropped
    def ros(i, week, weeks=4, n_sim=200, **kw):
        d1, d2 = dt.datetime(2026, 11, 24, 19), dt.datetime(2026, 11, 26, 19)
        spec = []
        for aid, team, pts in (("a1", "LAL", 4), ("a2", "BOS", 4), ("a5", "LAL", 40), ("a10", "BOS", 60)):
            spec += [(aid, "w6a", pts, team, d1), (aid, "w6b", pts, team, d2)]
        return build_projection(spec, n_sim)
    monkeypatch.setattr(S, "project_ros", ros)
    w = get(client, "/api/nba/waivers")
    prot = [x for x in w["not_droppable"] if x.get("protected")]
    assert [x["player_id"] for x in prot] == ["p5"] and "keeper value" in prot[0]["reason"]
    assert all(c["drops"] == [] for c in w["candidates"]) or not w["candidates"]
    assert w["me"]["claim_priority"] is None or "of" in w["me"]["claim_priority"]


def test_remove_lock_only_removes_what_it_is_told_to(tmp_path):
    from ffproj.nba import locks
    locks.record_lock(5, "PG:0", "p1", "2026-11-16", 10.0, root=tmp_path)
    locks.record_lock(5, "SG:1", "p2", "2026-11-16", 24.0, root=tmp_path)
    locks.record_lock(6, "PG:0", "p1", "2026-11-23", 9.0, root=tmp_path)
    with pytest.raises(ValueError):
        locks.remove_lock(5, root=tmp_path)                       # a bare call can never wipe the week
    assert locks.remove_lock(5, player_id="p9", root=tmp_path) == []
    assert locks.remove_lock(5, player_id="p2", game_date="2026-11-17", root=tmp_path) == []   # wrong game
    assert [r["player_id"] for r in locks.remove_lock(5, player_id="p2", root=tmp_path)] == ["p2"]
    assert sorted((r["week"], r["slot"]) for r in locks.load_locks(root=tmp_path)) == [(5, "PG:0"), (6, "PG:0")]
    assert [r["slot"] for r in locks.remove_lock(5, slot="PG:0", root=tmp_path)] == ["PG:0"]   # week 6 untouched
    assert len(locks.load_locks(root=tmp_path)) == 1
