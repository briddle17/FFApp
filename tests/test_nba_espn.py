"""ESPN fantasy basketball leagues: settings, format detection, scoring, slots, the league object and the API.

Fixtures in tests/data/espn_fba are RECORDED responses of real public ESPN leagues (2026-11-19; trimmed, members and team
names anonymized): cats_weekly_* = league 238228 (H2H most categories, lineups weekly), cats_daily_settings = 78767
(H2H most categories, daily lineups, non-standard categories), points_* = 173286 (H2H points, season 2025). No network.
The engine part reuses the synthetic week of tests/nba_formats_fixtures.py, turned into an ESPN-flavoured league."""
import datetime as dt
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import nba_formats_fixtures as F
from api import state
from api.main import app
from api.routers import nba
from ffproj import settings
from ffproj.nba import calendar as cal
from ffproj.nba import espnleague as E
from ffproj.nba import fmtservice as FS
from ffproj.nba import lockin
from ffproj.nba import pointsservice as PS
from ffproj.nba import service as S
from ffproj.nba import sleeper as sl

DATA = Path(__file__).parent / "data" / "espn_fba"


def fx(name):
    return json.loads((DATA / name).read_text())


# ------------------------------------------------------------------------------------------- settings + format

def test_weekly_categories_league_is_detected_and_verified():
    info = E.parse_settings(fx("cats_weekly_settings.json"))
    f = E.detect(info)
    assert f["format"] == "categories" and f["verified"] and f["lineups"] == "weekly" and f["period"] == "week"
    assert f["categories"] == ["pts", "reb", "ast", "stl", "blk", "tpm", "fgpct", "ftpct", "tov"]
    assert not f["unknown_categories"] and any("H2H_MOST_CATEGORIES" in x for x in f["evidence"])
    assert info["status"]["current_matchup_period"] == 5 and info["acquisition"]["waiver_hours"] == 48


def test_daily_league_with_unsupported_categories_names_them():
    info = E.parse_settings(fx("cats_daily_settings.json"))
    f = E.detect(info)
    assert f["lineups"] == "daily" and f["categories"] == ["pts", "reb", "ast", "stl", "blk", "tpm"]
    assert f["unknown_categories"] == ["AFG%", "FGM", "FTM"] and "ignored" in " ".join(f["notes"])
    assert E.slot_names(info) == (["C", "C", "G", "G", "G", "F", "F", "F", "G/F", "F/C", "UTIL", "UTIL"], 6, 4)


def test_points_league_scoring_is_signed_and_reproduces_espns_applied_totals():
    info = E.parse_settings(fx("points_settings.json"))
    f = E.detect(info)
    assert f["format"] == "points" and f["verified"] and f["label"] == "Head-to-head points"
    s = E.translate_scoring(info)
    assert (s.pts, s.reb, s.ast, s.stl, s.blk) == (1, 1, 1, 1, 1) and (s.tov, s.fga, s.fta) == (-1, -1, -1)
    assert (s.fgm, s.ftm) == (1, 1) and not s.unmapped
    pts = {str(i["stat_id"]): i["points"] for i in info["items"]}
    for ln in fx("points_stat_lines.json"):
        calc = sum(pts.get(k, 0) * v for k, v in ln["stats"].items())
        assert calc == pytest.approx(ln["appliedTotal"], abs=0.01)      # the same sum ESPN stores
        mine = {"pts": ln["stats"]["0"], "blk": ln["stats"]["1"], "stl": ln["stats"]["2"], "ast": ln["stats"]["3"],
                "reb": ln["stats"]["6"], "tov": ln["stats"]["11"], "fgm": ln["stats"]["13"], "fga": ln["stats"]["14"],
                "ftm": ln["stats"]["15"], "fta": ln["stats"]["16"], "dd": 0, "td": 0}
        from ffproj.nba.scoring import score_line
        assert float(score_line(mine, s)) == pytest.approx(ln["appliedTotal"], abs=0.01)


def test_unknown_and_roto_types_and_override():
    info = E.parse_settings(fx("cats_weekly_settings.json"))
    assert E.detect({**info, "scoring_type": "ROTO"})["format"] == "roto"
    assert E.detect({**info, "scoring_type": "H2H_CATEGORY"})["notes"]
    d = E.detect(info, {"format": "bestball", "period": "day"})
    assert d["format"] == "bestball" and d["source"] == "saved override" and d["period"] == "day"
    o = E.detect(info, {"format": "categories", "categories": "8cat"})
    assert len(o["categories"]) == 8


def test_slot_eligibility_matches_the_recorded_players():
    """Every combination slot's position set must agree with the eligibleSlots of the 232 recorded players."""
    names = ["PG", "SG", "SF", "PF", "C"]
    seen = {}
    for sl_set in fx("eligible_slot_sets.json"):
        pos = {names[i] for i in range(5) if i in sl_set}
        for slot in sl_set:
            if slot in E.LINEUP_SLOTS and E.LINEUP_SLOTS[slot] not in ("BN", "IR"):
                # a player is eligible for a slot iff one of his positions is in the slot's set
                assert bool(pos & sl.SLOT_ELIGIBLE[E.LINEUP_SLOTS[slot]]), (sl_set, slot)
        for slot, name in E.LINEUP_SLOTS.items():
            if name in ("BN", "IR", "UTIL"):
                continue
            assert (slot in sl_set) == bool(pos & sl.SLOT_ELIGIBLE[name]), (sl_set, name)
            seen[name] = True
    assert set(seen) == {"PG", "SG", "SF", "PF", "C", "G", "F", "SG/SF", "G/F", "PF/C", "F/C"}
    assert set(lockin.SLOT_ELIG) >= set(seen)


def test_dates_and_weeks():
    assert E.period_date(30) == dt.date(2026, 11, 18) and E.date_period(dt.date(2026, 11, 16)) == 28
    assert E.week_periods(5) == list(range(28, 35)) and E.week_periods(1) == list(range(1, 7))
    info = E.parse_settings(fx("cats_weekly_settings.json"))
    assert E.period_for_week(info, 5) == 5 and E.period_for_week(info, 99) is None
    assert cal.nba_team(E.PRO_TEAMS[9]) == "GSW" and cal.nba_team(E.PRO_TEAMS[3]) == "NOP"
    assert len(E.PRO_TEAMS) == 30 and set(map(cal.nba_team, E.PRO_TEAMS.values())) == set(cal.SLEEPER_TEAMS)


# ------------------------------------------------------------------------------------------- the league object

def fake_fetch(past_extra=None):
    teams = fx("cats_weekly_teams.json")
    calls = []

    def fetch(league_id, season, views, cookies=None, period=None, flt=None, ttl=0):
        calls.append((tuple(views), period))
        if "mSettings" in views:
            return fx("cats_weekly_settings.json")
        if "mMatchupScore" in views:
            return fx("cats_weekly_schedule.json")
        if "kona_player_info" in views:
            return fx("free_agents.json")
        if period and past_extra:                      # a past day's roster: one starter who is gone now
            t = json.loads(json.dumps(teams))
            t["teams"][0]["roster"]["entries"].append(past_extra)
            return t
        return teams
    fetch.calls = calls
    return fetch


INP = SimpleNamespace(mapping={}, meta={})
ENTRY = {"platform": "espn", "league_id": "238228", "sport": "nba", "team_id": "2"}


def test_load_league_builds_the_nba_league(monkeypatch):
    f = fake_fetch()
    monkeypatch.setattr(E, "fetch", f)
    lg = E.load_league(ENTRY, 5, INP)
    assert lg.platform == "espn" and lg.week == 5 and lg.my_team_id == "2" and lg.format["format"] == "categories"
    assert lg.slots == ["PG", "SG", "SF", "PF", "C", "G", "F", "UTIL", "UTIL", "UTIL"]
    assert (lg.bench_size, lg.ir_slots) == (3, 2) and lg.faab_budget == 100.0
    assert lg.settings["waiver_clear_days"] == 2 and lg.lineups["lock"] == "week"
    t2 = lg.teams["2"]
    assert t2.name == "Team 2" and t2.owner == "owner1" and (t2.wins, t2.losses) == (1, 3)
    assert t2.faab_left == 100.0 - 21
    ids = [s.ids["espn_id"] for s in t2.roster]
    assert len(ids) == len(set(ids)) and all(s.player_id == "espn:" + s.ids["espn_id"] for s in t2.roster)
    assert {s.slot for s in t2.roster} <= {"PG", "SG", "SF", "PF", "C", "G", "F", "UTIL", "BENCH", "IR"}
    assert all(s.starter == (s.slot not in ("BENCH", "IR")) for s in t2.roster)
    jokic = next((s for s in t2.roster if s.team), None)
    assert jokic.team in cal.SLEEPER_TEAMS and jokic.positions
    m = {x.team_id: x for x in lg.matchups}
    assert m["2"].opponent_id == "6" and m["6"].opponent_id == "2" and m["2"].points == 4.0 + 0.5   # wins + half ties
    # past days of week 5 before today (period 31): 28, 29, 30
    assert sorted(lg.lineups["history"]) == [dt.date(2026, 11, 16), dt.date(2026, 11, 17), dt.date(2026, 11, 18)]
    assert [c[1] for c in f.calls if c[1]] == [28, 29, 30]


def test_my_team_is_found_by_swid_and_missing_for_a_stranger(monkeypatch):
    monkeypatch.setattr(E, "fetch", fake_fetch())
    mine = E.load_league({**ENTRY, "team_id": None, "swid": "{00000000-0000-0000-0000-000000000002}"}, 5, INP, False)
    assert mine.my_team_id == "6"
    assert E.load_league({**ENTRY, "team_id": None}, 5, INP, False).my_team_id is None


def test_players_share_sleeper_ids_when_matched(monkeypatch):
    monkeypatch.setattr(E, "fetch", fake_fetch())
    teams = fx("cats_weekly_teams.json")
    aid = str(teams["teams"][0]["roster"]["entries"][0]["playerId"])
    inp = SimpleNamespace(mapping={"S1": aid}, meta={"S1": {"active": True}})
    lg = E.load_league(ENTRY, 5, inp, False)
    spots = [s for s in lg.teams["2"].roster if s.ids["espn_id"] == aid]
    assert spots and spots[0].player_id == "S1"


def test_free_agents_and_waiver_dates():
    fa = E.parse_free_agents(fx("free_agents.json"), {})
    assert len(fa) == 6 and all(k.startswith("espn:") for k in fa)
    waiting = [v for v in fa.values() if v["espn_status"] == "WAIVERS"]
    assert len(waiting) == 5 and all(isinstance(v["waiver_until"], dt.datetime) for v in waiting)
    assert [v for v in fa.values() if v["espn_status"] == "FREEAGENT"][0]["waiver_until"] is None
    assert all(v["team"] in cal.SLEEPER_TEAMS and v["fantasy_positions"] for v in fa.values())


def test_fetch_caches_and_remembers_a_block(tmp_path, monkeypatch):
    monkeypatch.setattr(E, "CACHE", tmp_path)
    monkeypatch.setattr(E, "MIN_GAP", 0)
    monkeypatch.setitem(E._net, "blocked_until", 0.0)
    hits = []

    class R:
        def __init__(self, code, body=None):
            self.status_code, self._b, self.content = code, body or {}, b"x"

        def json(self):
            return self._b

    answers = [R(200, {"a": 1}), R(403)]
    monkeypatch.setattr(E.requests, "get", lambda *a, **k: hits.append(k) or answers.pop(0))
    assert E.fetch("1", 2027, ["mSettings"], ttl=60) == {"a": 1}
    assert E.fetch("1", 2027, ["mSettings"], ttl=60) == {"a": 1} and len(hits) == 1          # from disk
    with pytest.raises(E.EspnError, match="403"):
        E.fetch("1", 2027, ["mTeam"], ttl=60)
    with pytest.raises(E.EspnError, match="refusing"):                                         # no second call
        E.fetch("1", 2027, ["mRoster"], ttl=60)
    assert len(hits) == 2
    monkeypatch.setitem(E._net, "blocked_until", 0.0)


def test_private_and_unknown_leagues_raise_plain_errors(tmp_path, monkeypatch):
    monkeypatch.setattr(E, "CACHE", tmp_path)
    monkeypatch.setattr(E, "MIN_GAP", 0)
    monkeypatch.setitem(E._net, "blocked_until", 0.0)
    code = {"v": 401}
    monkeypatch.setattr(E.requests, "get", lambda *a, **k: SimpleNamespace(status_code=code["v"], content=b"", json=dict))
    with pytest.raises(E.EspnError, match="private"):
        E.fetch("1", 2027, ["mSettings"])
    code["v"] = 404
    with pytest.raises(E.EspnError, match="no ESPN basketball league"):
        E.fetch("2", 2027, ["mSettings"])


# ------------------------------------------------------------------------------------------- engines

def espn_league(lock="day", ghost=True):
    """The synthetic week as an ESPN league: real lineups for Mon-Tue, a ghost starter, free agents from ESPN's list."""
    lg = F.league()
    info = E.parse_settings(fx("cats_weekly_settings.json" if lock == "week" else "cats_daily_settings.json"))
    lg.platform, lg.my_team_id, lg.espn = "espn", "1", info
    lg.format = E.detect(info)
    lg.format["categories"] = list(F.league().format["categories"] or ["pts", "reb", "ast", "stl", "blk", "tpm", "fgpct", "ftpct", "tov"])
    for t in lg.teams.values():
        for sp in t.roster:
            sp.ids["espn_id"] = F.AID[sp.player_id]
    lg.free_agents = {pid: {"full_name": F.META[pid]["full_name"], "position": F.META[pid]["position"],
                            "fantasy_positions": [F.META[pid]["position"]], "team": F.META[pid]["team"],
                            "active": True, "espn_id": F.AID[pid], "waiver_until": None} for pid in F.FREE}
    me, opp = F.ME, F.OPP
    hist = {dt.date(2026, 11, 16): {"1": {p: "PG" for p in me[:6]}, "2": {p: "PG" for p in opp[:6]}},
            dt.date(2026, 11, 17): {"1": {p: "PG" for p in me[2:8]}, "2": {p: "PG" for p in opp[:6]}}}
    ghosts = {}
    if ghost:       # a free-agent-now player started for me on Tuesday (his ATL game was final)
        g = F.PLAYERS[20]
        hist[dt.date(2026, 11, 17)]["1"][g["pid"]] = "UTIL"
        ghosts = {"1": {g["pid"]: sl.NbaSpot(g["pid"], g["name"], g["pos"], [g["pos"]], g["team"], "UTIL", True, None,
                                              {"espn_id": g["aid"]})}}
        lg.free_agents.pop(g["pid"])
    lg.lineups = {"lock": lock, "history": hist, "ghosts": ghosts}
    return lg


def bundle(lock="day", **kw):
    lg = espn_league(lock, **kw)
    return FS.build_bundle("L1", F.inputs(), "1", 5, F.NOW, 200, lg, F.projection(n=200), lambda g: (_ for _ in ()).throw(
        RuntimeError("no network")), need_opp=True)


def test_known_lineups_cover_past_days_ghosts_today_and_weekly_rest():
    b = bundle("day")
    kl = FS.known_lineups(b, "1", b.me)
    assert dt.date(2026, 11, 16) in kl and dt.date(2026, 11, 17) in kl           # Mon, and Tue = "today" (NOW)
    assert dt.date(2026, 11, 18) not in kl                                    # a daily league: later days are assumed
    assert len(b.me_ghosts) == 1 and b.me_ghosts[0].name == "Player 20" and all(
        g.status == "final" for g in b.me_ghosts[0].games)
    assert any(i >= len(b.me) for i in kl[dt.date(2026, 11, 17)])             # the ghost is in Tuesday's lineup
    w = FS.known_lineups(bundle("week"), "1", b.me)
    assert dt.date(2026, 11, 22) in w and w[dt.date(2026, 11, 22)] == w[dt.date(2026, 11, 18)]
    assert FS.known_lineups(bundle("day", ghost=False), "2", b.opp)[dt.date(2026, 11, 16)]
    sleeper = FS.build_bundle("L1", F.inputs(), "1", 5, F.NOW, 100, F.league(), F.projection(n=100), lambda g: None,
                              need_opp=True)
    assert FS.known_lineups(sleeper, "1", sleeper.me) == {}


def test_ghost_never_is_a_lineup_candidate_or_a_drop():
    from ffproj.nba import catservice as CS
    b = bundle("day")
    st = CS.cat_state(b)
    assert st.me.n_real == len(b.me) and len(st.me.lines) == len(b.me) + 1
    for d in st.me.days:
        assert all(j < st.me.n_real for j in st.me.day_players(d))
    w = CS.cat_waivers(b, {}, {})
    assert all(c["drops"][0]["player"] is None or c["drops"][0]["player"]["name"] != "Player 20" for c in w["candidates"])
    assert "ESPN keeps each day's lineup" in CS.cats_matchup(b)["assumptions"][0]


def test_points_matchup_uses_actual_lineups_and_reports_p_win():
    b = bundle("day")
    r = PS.points_matchup(b)
    assert 0 <= r["summary"]["p_win"] <= 1 and r["summary"]["mine"]["mean"] > 0 and len(r["by_day"]) == 7
    src = {d["date"]: d["my_lineup"] for d in r["by_day"]}
    assert src["2026-11-16"] == "espn" and src["2026-11-17"] == "espn" and src["2026-11-20"] == "assumed"
    ghost = next(d for d in r["my_lineups"] if d["date"] == "2026-11-17")
    assert "Player 20" in ghost["players"]
    # the same maths with every lineup assumed (a Sleeper league) is never lower than my ESPN lineups (best lineup)
    assert r["summary"]["margin"]["sd"] > 0 and "assumptions" in r


def test_waiver_availability_follows_waiver_process_date():
    b = bundle("day")
    lg = b.league
    until = dt.datetime(2026, 11, 23, 12, 0)
    for v in list(lg.free_agents.values())[:3]:
        v["waiver_until"] = until
    from ffproj.nba import catservice as CS
    w = CS.cat_waivers(b, {}, {})
    states = {c["availability"]["state"] for c in w["candidates"]}
    assert states <= {"free_agent", "waivers"}
    for c in w["candidates"]:        # a player on waivers past the week's last game adds nothing this week
        assert c["availability"]["state"] == "free_agent" or c["games_left"] == 0


# ------------------------------------------------------------------------------------------------ API

KEY = "espn:L1"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "PATH", tmp_path / "user_settings.json")
    settings.save({"leagues": [{"platform": "espn", "league_id": "L1", "name": "ESPN test", "sport": "nba",
                                "team_id": "1"}], "default": KEY})
    monkeypatch.setenv("FFAPP_JOURNAL_DIR", str(tmp_path / "journal"))
    lg = espn_league("day")
    inp = F.inputs()
    monkeypatch.setattr(nba, "_inputs", lambda: inp)
    monkeypatch.setattr(nba, "_league", lambda key, week, ttl=300: lg)
    monkeypatch.setattr(S, "project_week", lambda i, week, n_sim=500, seed=0, **kw: F.projection(n=n_sim))
    monkeypatch.setattr(S, "project_ros", lambda i, week, **kw: F.projection(n=100, seed=9, week=6))
    monkeypatch.setattr(sl, "trending_adds", lambda *a, **k: {})
    monkeypatch.setattr(S, "now_utc", lambda: F.NOW)
    monkeypatch.setattr(S, "current", lambda now=None: {"season": 2026, "week": 5, "max_week": 25})
    orig = FS.W.load_results
    monkeypatch.setattr(FS.W, "load_results", lambda box, games, now, scoring, fetch=None: orig(
        box, games, now, scoring, fetch=lambda g: (_ for _ in ()).throw(RuntimeError("no network in tests"))))
    state.clear()
    yield TestClient(app)
    state.clear()



def test_api_lockin_endpoints_refuse_an_espn_league(client):
    for path in ("/api/nba/lockin", "/api/nba/matchup", "/api/nba/waivers"):
        r = client.get(path, params={"league": KEY})
        assert r.status_code == 400 and "Sleeper leagues only" in r.json()["detail"]
    r = client.post("/api/nba/lockin/lock", json={"league": KEY, "player_id": "p0", "game_date": "2026-11-17"})
    assert r.status_code == 400
    assert client.delete("/api/nba/lockin/lock", params={"league": KEY, "player_id": "p0"}).status_code == 400


def test_api_league_and_format(client):
    d = client.get("/api/nba/leagues/" + KEY, params={"week": 5}).json()
    assert d["platform"] == "espn" and d["my_team_id"] == "1" and d["format"]["lineups"] == "daily"
    f = client.get("/api/nba/leagues/" + KEY + "/format").json()
    assert f["format"] == "categories" and f["verified"] and f["detected"]["platform"] == "espn"
    r = client.put("/api/nba/leagues/" + KEY + "/format", json={"format": "bestball", "period": "day"})
    assert r.status_code == 200 and r.json()["format"] == "bestball" and r.json()["source"] == "saved override"


def test_api_cats_bestball_and_points_work_for_an_espn_league(client):
    m = client.get("/api/nba/cats/matchup", params={"league": KEY, "sims": 200})
    assert m.status_code == 200 and m.json()["summary"]["n_categories"] == 9 and m.json()["me"]["roster_id"] == "1"
    assert "ESPN keeps each day's lineup" in m.json()["assumptions"][0]
    assert client.get("/api/nba/cats/lineup", params={"league": KEY, "sims": 200}).status_code == 200
    w = client.get("/api/nba/cats/waivers", params={"league": KEY, "sims": 200}).json()
    assert w["candidates"] and w["candidates"][0]["availability"]["state"] == "free_agent"
    for path in ("team", "waivers", "players"):
        r = client.get("/api/nba/bestball/" + path, params={"league": KEY, "sims": 200})
        assert r.status_code == 200, (path, r.text[:200])
    assert "what-if" in " ".join(client.get("/api/nba/bestball/team", params={"league": KEY, "sims": 200}).json()["notes"])
    p = client.get("/api/nba/points/matchup", params={"league": KEY, "sims": 200})
    assert p.status_code == 200 and p.json()["summary"]["p_win"] > 0 and p.json()["by_day"]
    assert client.get("/api/nba/projections", params={"league": KEY, "week": 5}).status_code == 200


def test_api_lookup_add_and_pick_team(client, monkeypatch):
    monkeypatch.setattr(E, "fetch", fake_fetch())
    r = client.get("/api/nba/leagues/espn-lookup", params={"league_id": "238228"})
    d = r.json()
    assert r.status_code == 200 and d["scoring_type"] == "H2H_MOST_CATEGORIES" and d["format"]["format"] == "categories"
    assert [t["team_id"] for t in d["teams"]] == ["2", "6"] and d["saved"] is False and not any(t["mine"] for t in d["teams"])
    a = client.post("/api/leagues", json={"platform": "espn", "league_id": "238228", "name": "Cats", "sport": "nba",
                                          "team_id": "6"})
    assert a.status_code == 200
    saved = next(x for x in settings.load()["leagues"] if x["league_id"] == "238228")
    assert saved["team_id"] == "6" and saved["sport"] == "nba"
    assert client.get("/api/nba/leagues/espn-lookup", params={"league_id": "238228"}).json()["saved"] is True
    t = client.put("/api/nba/leagues/espn:238228/team", json={"team_id": "2"}).json()
    assert t["team_id"] == "2" and next(x for x in settings.load()["leagues"] if x["league_id"] == "238228")["team_id"] == "2"


def test_api_lookup_errors_are_plain(client, monkeypatch):
    def boom(*a, **k):
        raise E.EspnError("this ESPN league is private: save its espn_s2 and SWID cookies with the league")
    monkeypatch.setattr(E, "fetch", boom)
    r = client.get("/api/nba/leagues/espn-lookup", params={"league_id": "5"})
    assert r.status_code == 403 and "private" in r.json()["detail"]


def test_api_lookup_post_takes_the_cookies_in_the_body(client, monkeypatch):
    """The web app's lookup: same answer as the GET, but a login cookie never travels in a URL (access logs)."""
    seen = {}
    inner = fake_fetch()

    def spy(*a, **k):
        seen["args"] = (a, k)
        return inner(*a, **k)
    monkeypatch.setattr(E, "fetch", spy)
    r = client.post("/api/nba/leagues/espn-lookup", json={"league_id": "238228", "espn_s2": "S2", "swid": "{ABC}"})
    assert r.status_code == 200 and r.json()["format"]["format"] == "categories"
    assert "S2" in repr(seen["args"])        # reached ESPN's call, in the body-less cookie path
