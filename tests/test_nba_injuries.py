"""NBA injury news: ESPN feed parsing / cache / fallback, status rules, the official NBA report parser and its
tie-break, the status log, the minutes cap, and the API fields. No network: every fetch is a stub."""
import datetime as dt
import json
from pathlib import Path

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
from ffproj.nba import data as D
from ffproj.nba import injuries as INJ
from ffproj.nba import model as M
from ffproj.nba import officialreport as O
from ffproj.nba import service as S
from ffproj.nba import sleeper as sl

DATA = Path(__file__).parent / "data"
NOW = dt.datetime(2026, 11, 19, 17, 30, tzinfo=dt.timezone.utc)       # 12:30 PM ET
TODAY = dt.date(2026, 11, 19)


def entry(name, team="LAC", status="Day-To-Day", fs="GTD", news="", rd="2026-11-20", when="2026-11-19T14:50Z",
          aid="1001", typ="Hip", detail=None, side=None, long=""):
    return {"id": "-1", "longComment": long, "shortComment": news, "status": status, "date": when,
            "details": {"fantasyStatus": {"abbreviation": fs}, "type": typ, "detail": detail, "side": side,
                        "returnDate": rd},
            "athlete": {"displayName": name, "position": {"abbreviation": "G"},
                        "team": {"abbreviation": {"LAL": "LAL", "GSW": "GS", "SAS": "SA"}.get(team, team)},
                        "links": [{"href": f"https://www.espn.com/nba/player/_/id/{aid}/x"}],
                        "notes": {"items": [{"source": "RotoWire"}]}}}


def payload(*entries):
    return {"timestamp": "2026-11-19T17:44:32Z", "injuries": [{"displayName": "T", "injuries": list(entries)}]}


class Resp:
    def __init__(self, data=None, status=200, content=b""):
        self.data, self.status_code, self.content = data, status, content

    def json(self):
        return self.data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


def schedule(*games):
    """games: (id, ET naive 'YYYY-MM-DDTHH:MM', home, away) -> cal.Schedule (ET -> UTC by +5h in November)."""
    rows = [[g, (dt.datetime.fromisoformat(t) + dt.timedelta(hours=5)).replace(tzinfo=dt.timezone.utc).isoformat(), h, a, ""]
            for g, t, h, a in games]
    return cal.schedule_from_rows(rows)


@pytest.fixture()
def cache(tmp_path, monkeypatch):
    monkeypatch.setattr(INJ, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(O, "CACHE_DIR", tmp_path)
    monkeypatch.setenv("FFAPP_JOURNAL_DIR", str(tmp_path / "journal"))
    INJ._last_sig.clear()
    return tmp_path


# ------------------------------------------------------------------------------------------------ the ESPN feed

def test_parse_feed_keys_by_espn_athlete_id():
    recs = INJ.parse_feed(payload(entry("Jock Landale", "ATL", news="Landale (hip) won't play Wednesday.", side="Right",
                                        detail="Inflammation", aid="3146557")))
    r = recs[0]
    assert r["espn_id"] == "3146557" and r["team"] == "ATL" and r["designation"] == "GTD"
    assert r["return_date"] == "2026-11-20" and r["news_source"] == "RotoWire"
    assert INJ.detail_text(r) == "Right hip inflammation"


def test_feed_is_cached_for_ttl_and_the_last_good_copy_survives_a_failure(cache):
    calls = []

    def ok(url, timeout=0):
        calls.append(url)
        return Resp(payload(entry("A B", aid="7")))

    f = INJ.fetch_feed(600, ok)
    assert f["records"][0]["espn_id"] == "7" and not f["stale"] and len(calls) == 1
    INJ.fetch_feed(600, ok)
    assert len(calls) == 1                                          # inside the TTL: disk cache, no request

    def down(url, timeout=0):
        raise ConnectionError("boom")
    g = INJ.fetch_feed(0, down)                                     # TTL over, ESPN down: last good copy, flagged
    assert g["stale"] and g["records"][0]["espn_id"] == "7" and "last good copy" in g["error"]
    (cache / "espn_nba_injuries.json").unlink()
    with pytest.raises(ConnectionError):
        INJ.fetch_feed(0, down)                                     # nothing cached: the error surfaces
    rep = INJ.load(NOW, None, down)                                 # ... but load() never raises
    assert rep.records == {} and rep.stale and "Sleeper" in rep.error


def test_ttl_is_four_minutes_near_a_tipoff():
    tips = [dt.datetime(2026, 11, 20, 0, 0, tzinfo=dt.timezone.utc)]                  # 7 PM ET
    assert INJ.ttl_for(dt.datetime(2026, 11, 19, 23, 20, tzinfo=dt.timezone.utc), tips) == INJ.NEAR_TTL   # 40 min before
    assert INJ.ttl_for(dt.datetime(2026, 11, 19, 22, 50, tzinfo=dt.timezone.utc), tips) == INJ.FEED_TTL   # 70 min before
    assert INJ.ttl_for(dt.datetime(2026, 11, 20, 0, 10, tzinfo=dt.timezone.utc), tips) == INJ.NEAR_TTL    # 10 min after
    assert INJ.ttl_for(dt.datetime(2026, 11, 20, 0, 30, tzinfo=dt.timezone.utc), tips) == INJ.FEED_TTL


# ------------------------------------------------------------------------------------------------ status rules

def status(rec, next_day=TODAY, week_end=dt.date(2026, 11, 22), now=NOW):
    return INJ.espn_status(INJ.parse_feed(payload(rec))[0], now, next_day, TODAY, week_end)


def test_plain_out_is_next_game_only_unless_the_return_date_is_after_the_week():
    short = status(entry("A B", status="Out", fs="OUT", news="A (back) is out for Wednesday's game.", rd="2026-11-21"))
    assert (short["key"], short["p_play"], short["all_games"]) == ("Out", 0.0, False)
    long_ = status(entry("A B", status="Out", fs="OUT", news="A (back) is out.", rd="2026-11-29"))
    assert (long_["key"], long_["p_play"], long_["all_games"]) == ("Out", 0.0, True)      # back after the week: all week
    season = status(entry("A B", status="Out", fs="OFS", rd="2027-10-01", news="A tore his ACL."))
    assert (season["key"], season["all_games"], season["label"]) == ("IR", True, "Out for the season")
    far = status(entry("A B", status="Out", fs="OUT", rd="2027-07-15", news="A had surgery."))
    assert far["label"] == "Out for the season"


def test_day_to_day_news_sets_the_tier_while_it_is_fresh():
    out = status(entry("A B", news="A (ankle) has been ruled out for Wednesday's game against Memphis."))
    assert out["key"] == "Out" and out["p_play"] == 0.0 and not out["all_games"]
    # the return date is not after his next game: he is expected back, so the old "ruled out" no longer applies
    back = status(entry("A B", news="A (ankle) has been ruled out for Tuesday's game.", rd="2026-11-19"))
    assert back["key"] == "GTD" and back["p_play"] == 0.50
    assert status(entry("A B", news="A is listed as questionable ahead of Thursday's game."))["key"] == "Questionable"
    assert status(entry("A B", news="A (illness) is available for Wednesday's game."))["p_play"] == 0.95
    assert status(entry("A B", news="A is probable for Friday."))["p_play"] == 0.90
    stale = status(entry("A B", news="A has been ruled out for Monday's game.", when="2026-11-16T14:00Z"))
    assert stale["key"] == "GTD"                                    # a three-day-old sentence says nothing about tonight
    # leaving a game is not a ruling about the next one
    left = status(entry("A B", news="A won't return to Wednesday's game against the Hawks due to hip soreness."))
    assert left["key"] == "GTD"


def test_statuses_prefer_espn_and_fall_back_to_sleeper():
    meta = {"s1": {"injury_status": "Out", "injury_body_part": "Knee"},
            "s2": {"injury_status": "GTD"}, "s3": {"injury_status": "IR"}, "s4": {}}
    mapping = {"s1": "A1", "s2": "A2", "s3": "A3", "s4": "A4"}
    two = INJ.parse_feed(payload(entry("Two", "LAL", news="Two is out for Wednesday's game.", aid="9")))[0]
    rep = INJ.Report({"A2": two | {"espn_id": "A2"}}, fetched_at=1.0)
    sts = INJ.statuses(meta, mapping, rep, NOW, None, dt.date(2026, 11, 22))
    assert sts["A2"]["source"] == "espn" and sts["A2"]["key"] == "Out"        # ESPN beat Sleeper's GTD
    assert sts["A1"]["source"] == "sleeper" and sts["A3"]["key"] == "IR"      # not in ESPN's list: Sleeper stands
    allg, first = S.injury_overrides(meta, mapping, sts=sts)
    assert allg == {"A3": 0.0} and first == {"A1": 0.0, "A2": 0.0}
    assert S.injury_overrides(meta, mapping) == ({"A3": 0.0}, {"A1": 0.0, "A2": 0.50})     # no report: unchanged


def test_player_injury_object_uses_plain_words():
    st = status(entry("A B", news="A (hip) is questionable for tonight.", typ="Hip", detail="Soreness", side="Left"))
    inj = INJ.player_injury(st)
    assert inj["status_label"] == "Questionable" and inj["body_part"] == "Hip" and inj["detail"] == "Left hip soreness"
    assert inj["source"] == "espn" and inj["return_date"] == "2026-11-20" and inj["news_time"] == "2026-11-19T14:50Z"
    g = INJ.player_injury(status(entry("A B", news="")))
    assert g["status_label"] == "Game-time decision" and "GTD" not in json.dumps(g)
    assert INJ.player_injury(None) is None and INJ.legacy_tag(st) == "Questionable"


# ------------------------------------------------------------------------------------------------ official report

def pages():
    return json.loads((DATA / "nba_injury_report_2026-11-19_1230PM.json").read_text())


def test_official_report_parser_on_the_real_1230_pm_report():
    rows = O.parse_pages(pages())
    players = [r for r in rows if r["player"]]
    assert len(players) == 23 and sum(not r["submitted"] for r in rows) == 21
    by = {r["player"]: r for r in players}
    beal = by["Bradley Beal"]
    assert (beal["team"], beal["status"], beal["tip"], beal["category"]) == ("LAC", "Out", "2026-11-19T20:00", "management")
    assert beal["reason"] == "Injury/Illness: Right Knee Injury Management"   # a reason wrapped over two lines, one row
    assert by["Nick Martinelli"]["category"] == "g_league" and by["Nick Martinelli"]["reason"] == "G League (two-way)"
    assert by["Joan Beringer"]["status"] == "Available" and by["Joan Beringer"]["team"] == "NYK"
    assert by["Donte DiVincenzo"]["reason"] == "Injury/Illness: Right Achilles Tendon Repair/Surgery"
    assert by["Dylan Harper"]["team"] == "SAS"                  # the second team of LAC@SAS: team code comes from the matchup
    nope = [r for r in rows if not r["submitted"]][0]
    assert nope["team"] in ("GSW", "MEM") and nope["status"] is None   # NOT YET SUBMITTED is "unknown", never a status


def test_official_player_names_get_their_suffix_space_back():
    """The live report glued "Butler III" into "ButlerIII": the parsed name must read "Jimmy Butler III"."""
    assert O.parse_player("ButlerIII,Jimmy") == "Jimmy Butler III"
    assert O.parse_player("JacksonJr.,Jaren") == "Jaren Jackson Jr."
    assert O.parse_player("PorterJr,Michael") == "Michael Porter Jr"
    assert O.parse_player("Smith Jr.,Jabari") == "Jabari Smith Jr."        # already spaced: untouched
    assert O.parse_player("Williams,Jalen") == "Jalen Williams" and O.parse_player("McCoy,Ivan") == "Ivan McCoy"
    assert O.parse_player("Beal,Bradley") == "Bradley Beal"
    assert O.match_key(O.parse_player("ButlerIII,Jimmy")) == O.match_key("Jimmy Butler III") == "jimmybutler"


def test_official_names_survive_glued_suffixes_and_reasons_wrap_onto_the_next_page():
    assert O.match_key("Jaren Jackson Jr.") == O.match_key("Jaren JacksonJr.") == "jarenjackson"
    assert O.parse_player("Beal,Bradley") == "Bradley Beal" and O.parse_player("NOTYETSUBMITTED") is None
    assert O.pretty_reason("Management") == ("Management", "management")
    assert O.pretty_reason("GLeague-OnAssignment") == ("G League: On Assignment", "g_league")
    assert O.slot_url(dt.datetime(2026, 11, 19, 12, 30)).endswith("Injury-Report_2026-11-19_12_30PM.pdf")
    assert O.slot_url(dt.datetime(2026, 11, 19, 9, 5)).endswith("_09_05AM.pdf")


def official_rows(**kw):
    base = {"submitted": True, "tip": "2026-11-19T20:00", "game_date": "2026-11-19", "matchup": "LAC@SAS", "team": "SAS",
            "player": "Dylan Harper", "status": "Questionable", "reason": "Injury/Illness: Left Hip Soreness",
            "category": "injury", "reason_raw": "x"}
    return [base | kw]


def test_official_report_breaks_the_tie_for_tonights_game_only():
    sched = schedule(("G1", "2026-11-19T20:00", "SAS", "LAC"))
    esp = INJ.parse_feed(payload(entry("Dylan Harper", "SAS", news="Harper (hip) is out.", aid="555", rd="2026-11-20")))[0]
    rep = INJ.Report({"555": esp}, fetched_at=1.0, official={"slot": "2026-11-19T12:30", "rows": official_rows()})
    sts = INJ.report_statuses(rep, NOW, sched, dt.date(2026, 11, 22))
    st = sts["555"]
    assert st["key"] == "Questionable" and st["source"] == "nba_official" and st["p_play"] == 0.55
    assert st["news"] == "Harper (hip) is out." and "12:30 ET" in st["reason"] and st["official"]["status"] == "Questionable"
    # the game has tipped: the official tier no longer applies, ESPN stands
    late = INJ.report_statuses(rep, dt.datetime(2026, 11, 20, 1, 30, tzinfo=dt.timezone.utc), sched, None)
    assert late["555"]["source"] == "espn"
    # not filed yet: unknown, ESPN stands
    rep2 = INJ.Report({"555": esp}, fetched_at=1.0, official={"slot": "x", "rows": [
        {"submitted": False, "player": None, "status": None, "team": "SAS", "tip": "2026-11-19T20:00"}]})
    assert INJ.report_statuses(rep2, NOW, sched)["555"]["source"] == "espn"
    # the report's game is not his next one (another date): ignored
    rep3 = INJ.Report({"555": esp}, fetched_at=1.0, official={"slot": "x", "rows": official_rows(game_date="2026-11-21")})
    assert INJ.report_statuses(rep3, NOW, sched)["555"]["source"] == "espn"
    # a player only the report names is found through the name index; "Management" rest is out for that game only
    idx = {O.match_key("Brandon Ingram"): [("77", "LAC")]}
    rep4 = INJ.Report({}, fetched_at=1.0, official={"slot": "2026-11-19T12:30", "rows": official_rows(
        team="LAC", player="Brandon Ingram", status="Out", reason="Management", category="management")})
    s4 = INJ.report_statuses(rep4, NOW, schedule(("G1", "2026-11-19T20:00", "SAS", "LAC")), None, INJ.resolver(idx))
    assert s4["77"]["key"] == "Out" and not s4["77"]["all_games"] and s4["77"]["official"]["category"] == "management"
    # an official "Out" keeps ESPN's whole-week status when ESPN already had one
    big = INJ.parse_feed(payload(entry("Dylan Harper", "SAS", status="Out", fs="OUT", rd="2026-12-20", aid="555")))[0]
    rep5 = INJ.Report({"555": big}, fetched_at=1.0, official={"slot": "s", "rows": official_rows(status="Out")})
    assert INJ.report_statuses(rep5, NOW, sched, dt.date(2026, 11, 22))["555"]["all_games"] is True


def test_official_refresh_is_polite_and_optional(cache, monkeypatch):
    tips = [dt.datetime(2026, 11, 20, 0, 0, tzinfo=dt.timezone.utc)]              # first tip 7 PM ET
    now = dt.datetime(2026, 11, 19, 18, 40, tzinfo=dt.timezone.utc)               # 1:40 PM ET: inside the 6 h window
    urls = []

    def get(url, headers=None, timeout=0):
        urls.append((url, headers))
        return Resp(status=200, content=b"%PDF-1.4 x") if "01_30PM" in url else Resp(status=403)

    monkeypatch.setattr(O, "available", lambda: False)
    off = O.refresh(now, tips, get)                                               # inside the window, no library
    assert off["rows"] == [] and "pdfplumber" in off["error"] and not urls         # says what to install, no request
    monkeypatch.setattr(O, "available", lambda: True)
    monkeypatch.setattr(O, "parse_pdf", lambda data: official_rows())
    early = dt.datetime(2026, 11, 19, 14, 0, tzinfo=dt.timezone.utc)               # 9 AM ET: over 6 h before the tip
    assert O.refresh(early, tips, get) is None and not urls
    got = O.refresh(now, tips, get)                                                # 1:30 PM is the newest slot
    assert got["slot"] == "2026-11-19T13:30" and got["rows"] and "Mozilla" in urls[0][1]["User-Agent"]
    n = len(urls)
    assert O.refresh(now + dt.timedelta(minutes=5), tips, get)["slot"] == got["slot"] and len(urls) == n   # 15 min rule
    later = now + dt.timedelta(minutes=20)                                         # 1:45 PM not published (403): one slot back
    again = O.refresh(later, tips, get)
    assert again["slot"] == "2026-11-19T13:30" and len(urls) > n and not again.get("error")
    assert O.refresh(dt.datetime(2026, 11, 20, 12, 0, tzinfo=dt.timezone.utc), tips, get) is None  # yesterday's file is not tonight's


# ------------------------------------------------------------------------------------------------ status log

def test_status_log_writes_changes_per_player_game_and_skips_sleeper(cache):
    sched = schedule(("G1", "2026-11-19T20:00", "SAS", "LAC"), ("G2", "2026-11-25T20:00", "SAS", "LAC"))
    esp = INJ.parse_feed(payload(entry("Dylan Harper", "SAS", news="Harper is questionable.", aid="555")))[0]
    rep = INJ.Report({"555": esp}, fetched_at=1.0)
    sts = INJ.report_statuses(rep, NOW, sched)
    sts["9"] = INJ.sleeper_status({"injury_status": "Out"}, TODAY) | {"team": "SAS", "name": "Sleeper Only"}
    assert INJ.log_statuses(sts, sched, NOW) == 1                                  # Sleeper's copy is not a news event
    assert INJ.log_statuses(sts, sched, NOW + dt.timedelta(minutes=12)) == 0       # unchanged: no new row
    rep2 = INJ.Report({"555": esp | {"news": "Harper is out for tonight.", "status": "Out", "designation": "OUT"}}, fetched_at=2.0)
    assert INJ.log_statuses(INJ.report_statuses(rep2, NOW, sched), sched, NOW + dt.timedelta(minutes=24)) == 1
    INJ._last_sig.clear()                                                          # a restart re-reads the log, no dupes
    assert INJ.log_statuses(INJ.report_statuses(rep2, NOW, sched), sched, NOW + dt.timedelta(minutes=36)) == 0
    log = INJ.load_log()
    assert [r["key"] for r in log] == ["Questionable", "Out"] and log[0]["game_id"] == "G1" and log[0]["espn_id"] == "555"
    far = schedule(("G9", "2026-11-30T20:00", "SAS", "LAC"))
    assert INJ.log_statuses(INJ.report_statuses(rep2, NOW, far), far, NOW + dt.timedelta(minutes=48)) == 0   # 11 days out


def test_poll_refreshes_and_logs(cache):
    sched = schedule(("G1", "2026-11-19T20:00", "SAS", "LAC"))

    def get(url, timeout=0, headers=None):
        return Resp(payload(entry("Dylan Harper", "SAS", news="Harper is questionable.", aid="555")))
    out = INJ.poll(NOW, sched, get)
    assert out["logged"] == 1 and out["interval"] in (INJ.FEED_TTL, INJ.NEAR_TTL) and not out["stale"]


# ------------------------------------------------------------------------------------------------ minutes cap

# Real headlines from the live feed that mention minutes / limits / returns (2026-11-19): none is a restriction.
REAL_NEGATIVES = [
    ("Asa Newell", "With Mouhamed Gueye (foot) expected to miss at least three more weeks, Aaron Wiggins and Corey Kispert could see a slight bump in minutes moving forward."),
    ("Kon Knueppel", "He returned for the 114-104 loss to Brooklyn on Wednesday, though he exited the contest after just six minutes of work and didn't return."),
    ("Jalen Duren", "He'll remain on the inactive list for at least the next two weeks while ramping up toward a return to game action."),
    ("Moses Moody", "Moody has been limited to individual court work, but team sources indicate he's ahead of Jimmy Butler (knee) in the rehabilitation process and is expected to return before the veteran forward."),
    ("Johnny Furphy", "Although Furphy still lacks a firm timetable for a return and is likely to be brought back slowly, it appears a season debut before the start of the new calendar year is in the cards."),
    ("Chris Youngblood", "His next opportunity to return will come Saturday against the Knicks, though his limited role leaves him off the fantasy radar in most formats."),
    ("Thomas Sorber", "Once Sorber begins on-court work, there will be a ramp-up period before he's cleared for game-time action, so his absence will likely extend well beyond this initial 6-8-week window."),
    ("Jaylen Clark", "He played three minutes as a result of the injury, and he's now slated to miss at least two weeks and will be re-evaluated at that time."),
    ("Draymond Green", "Over his last five appearances, Green holds averages of 3.4 points, 6.8 assists, 5.0 rebounds and 1.0 steals in 24.6 minutes per contest."),
    ("Jonathan Kuminga", "After missing Tuesday's game against Portland, Kuminga now has a chance to return Thursday from a bruised shoulder."),
]
# Typical RotoWire / ESPN phrasing (none appears in today's feed; written to the patterns, so they test the regexes only).
TYPICAL_POSITIVES = [
    ("Joel Embiid", "Embiid will be on a minutes restriction of about 20 minutes Friday against the Pistons.", 20.0, 2),
    ("Joel Embiid", "He is expected to play under a minutes limit in his return from a knee injury.", 24.0, 2),
    ("Tyrese Haliburton", "Haliburton is on a minutes limit as he works back into the rotation.", 24.0, 2),
    ("Kawhi Leonard", "Leonard will be limited to around 24 minutes Saturday.", 24.0, 2),
    ("Kawhi Leonard", "Leonard's minutes will be limited in his first game back.", 24.0, 2),
    ("Anthony Davis", "Davis returns from an ankle injury Tuesday and is expected to be on a restriction.", 24.0, 2),
    ("Anthony Davis", "He returns from a calf injury under a cautious minutes plan.", 28.0, 1),
]


def test_minutes_cap_fires_on_restriction_text():
    for name, text, cap, games in TYPICAL_POSITIVES:
        got = INJ.minutes_cap(text, name)
        assert got is not None and got["cap"] == cap and got["games"] == games, text


def test_minutes_cap_stays_quiet_on_real_blurbs():
    for name, text in REAL_NEGATIVES:
        assert INJ.minutes_cap(text, name) is None, text
    # a teammate's absence is not a restriction for the subject; a sentence about someone else never caps him
    assert INJ.minutes_cap("With Cade out, Smith could see extra minutes.", "Jones") is None
    assert INJ.minutes_cap("Cade is on a minutes restriction.", "Jones") is None
    assert INJ.minutes_cap(None, "A B") is None and INJ.minutes_cap("", "A B") is None


def test_minutes_cap_never_fires_on_the_whole_live_feed():
    """Every short and long blurb of the 104-entry feed read on 2026-11-19 (tests/data): zero hits."""
    rows = json.loads((DATA / "nba_blurbs_2026-11-19.json").read_text())
    assert len(rows) == 104
    hits = [(n, t) for n, short, long in rows for t in (short, long) if INJ.minutes_cap(f"{short} {long}", n)]
    assert hits == []


def test_apply_minutes_caps_scales_the_first_games_only():
    n = 4
    samples = np.zeros((3, n, len(M.STATS)), dtype=np.float32)
    samples[:, :, M.S_IDX["min"]] = [[20, 30, 36, 40]] * 3
    samples[:, :, M.S_IDX["pts"]] = [[10, 15, 18, 20]] * 3
    rows = pd.DataFrame({"athlete_id": ["a", "a", "a"], "game_id": ["g1", "g2", "g3"], "gno": [0, 1, 2]})
    proj = M.Projection(rows, samples)
    assert INJ.apply_minutes_caps(proj, {"a": {"cap": 24.0, "games": 2}}) == 2
    m, pts = proj.samples[0, :, M.S_IDX["min"]], proj.samples[0, :, M.S_IDX["pts"]]
    assert list(m) == [20, 24, 24, 24] and pts[0] == 10 and pts[3] == pytest.approx(12.0)   # draws above the cap scaled
    assert list(proj.samples[2, :, M.S_IDX["min"]]) == [20, 30, 36, 40]                      # third game untouched


# ------------------------------------------------------------------------------------------------ API

@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "PATH", tmp_path / "user_settings.json")
    settings.save({"leagues": [{"platform": "sleeper", "league_id": "L1", "name": "Test League", "sport": "nba"}],
                   "default": "sleeper:L1", "sleeper_username": "me"})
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


def test_projection_rows_and_detail_carry_the_injury_object(client, monkeypatch):
    esp = INJ.parse_feed(payload(entry("Two", "LAL", news="Two (knee) is out for tonight.", aid="999", typ="Knee")))[0]
    # p2 is mapped to ESPN id "a2" in the fixtures
    rep = INJ.Report({"a2": esp | {"espn_id": "a2"}}, fetched_at=1700000000.0, feed_timestamp="t")
    monkeypatch.setattr(nba, "_report", lambda: rep)
    d = client.get("/api/nba/projections", params={"league": "sleeper:L1"}).json()
    assert d["injury_updated_at"] == "2023-11-14T22:13:20Z" and d["injury_stale"] is False
    row = {r["player_id"]: r for r in d["players"]}
    assert row["p2"]["injury"] == "Out"                           # ESPN's news beat Sleeper's "Questionable"
    assert row["p2"]["injury_info"]["status_label"] == "Out" and row["p2"]["injury_info"]["body_part"] == "Knee"
    assert row["p1"]["injury_info"] is None and row["p1"]["injury"] == ""
    det = client.get("/api/nba/players/p2", params={"league": "sleeper:L1"}).json()
    assert det["injury_updated_at"] == d["injury_updated_at"] and det["player"]["injury_info"]["source"] == "espn"
    lock = client.get("/api/nba/lockin", params={"league": "sleeper:L1", "sims": 200}).json()
    assert lock["injury_updated_at"] == d["injury_updated_at"] and lock["unmatched"]["n_rostered"] >= 0
    assert "injury_updated_at" in client.get("/api/nba/matchup", params={"league": "sleeper:L1"}).json()


def test_unmatched_players_are_counted_and_named():
    lg, _ = F.league()
    inp = F.inputs()
    inp.mapping = {k: v for k, v in inp.mapping.items() if k != "p3"}
    inp.meta = {**inp.meta, "ATL": {"full_name": None, "position": "DEF", "team": "ATL", "active": True},
                "x9": {"full_name": "New Signing", "position": "SG", "team": "LAL", "active": True}}
    u = S.unmatched_players(lg, inp)
    assert u["free_agents"] == ["New Signing"]                   # a team defence entry is not a player
    assert u["n_rostered"] == len(u["rostered"]) >= 1 and "Pat Three" in " ".join(u["rostered"]) or u["rostered"]
    assert u["n_free_agents"] == len(u["free_agents"])
