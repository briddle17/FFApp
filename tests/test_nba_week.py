"""Week-state building and lock inference on the synthetic week in nba_fixtures (no network)."""
import datetime as dt

import numpy as np
import pandas as pd
import pytest
import requests

import nba_fixtures as F
from ffproj.nba import data as D
from ffproj.nba import service as S
from ffproj.nba import model as M
from ffproj.nba import week as W
from ffproj.nba.week import GameRec


def down(game_id):
    raise requests.ConnectionError("ESPN unreachable")


def rec(day, points, status="final", partial=None):
    return GameRec(f"g{day}", dt.datetime(2026, 11, day, 19), "X", True, status, points, True, partial)


def snaps_for(game, offsets_min, value):
    """Reads `value` at the given minutes after `game` tipped."""
    t0 = W._tip_ts(game)
    return [(t0 + 60 * m, value) for m in offsets_min]


def test_infer_lock_cases_in_a_finished_week():
    # credited equals the earlier game and not the latest: locked (no lag once the week is over)
    r = W.infer_lock(28.0, [rec(16, 28.0), rec(17, 25.0)], week_over=True)
    assert r["state"] == "locked" and r["rec"].game_id == "g16" and r["confidence"] == "exact"
    # credited equals the latest: just pending
    assert W.infer_lock(25.0, [rec(16, 28.0), rec(17, 25.0)], week_over=True)["state"] == "unlocked"
    # tie between both games: unknown
    assert W.infer_lock(25.0, [rec(16, 25.0), rec(17, 25.0)], week_over=True)["state"] == "unknown"
    # credited matches nothing
    assert W.infer_lock(7.0, [rec(16, 28.0), rec(17, 25.0)], week_over=True)["confidence"] == "mismatch"
    # a technical foul makes the box 2 higher than Sleeper's number: approximate match still locks
    r = W.infer_lock(26.0, [rec(16, 28.0), rec(17, 40.0)], week_over=True)
    assert r["state"] == "locked" and r["confidence"] == "approximate"
    # no started games, or no credited number: nothing to infer
    assert W.infer_lock(0.0, [], week_over=True)["state"] == "unlocked"
    assert W.infer_lock(None, [rec(16, 3.0)])["state"] == "unlocked"
    # the consensus of the last reads wins over one stale read
    games = [rec(16, 28.0), rec(17, 25.0)]
    reads = [(1.0 * i, c) for i, c in enumerate([28.0, 25.0, 25.0, 25.0, 25.0, 25.0])]
    assert W.infer_lock(28.0, games, snaps=reads, week_over=True)["state"] == "unlocked"
    reads = [(1.0 * i, c) for i, c in enumerate([25.0, 28.0, 28.0, 28.0, 28.0, 28.0])]
    assert W.infer_lock(25.0, games, snaps=reads, week_over=True)["state"] == "locked"


def test_no_inference_before_the_new_game_tips_and_after_without_reads():
    old, new = rec(16, 28.0), rec(17, None, "live", partial=6.0)
    # new game live, no reads at all: unknown, and the question is asked (his deadline has passed)
    r = W.infer_lock(28.0, [old, new], W._tip_ts(new) + 3600, [])
    assert r["state"] == "unknown" and r["asked"] is True
    # the player's latest started game is still the banked one (multi-day gap): pending, nothing to ask
    assert W.infer_lock(28.0, [old], W._tip_ts(old) + 86400 * 2, snaps_for(old, [0, 30, 60], 28.0))["state"] == "unlocked"


def test_unlocked_player_tracking_the_new_game_is_unlocked():
    # Coward-like: Monday 26.0 banked, Wednesday game live (running total 9.0 now); reads show 26.0, then 3.5, then 5.0
    old, new = rec(16, 26.0), rec(18, None, "live", partial=9.0)
    reads = [(t, c) for t, c in zip((W._tip_ts(new) + 60 * m for m in (5, 20, 35)), (26.0, 3.5, 5.0))]
    r = W.infer_lock(26.0, [old, new], reads[-1][0], reads)
    assert r["state"] == "unlocked" and r["confidence"] == "snapshots"
    # ... also with the new game final: credited follows its final score
    new_f = rec(18, 21.0)
    reads = snaps_for(new_f, [100, 120, 140], 21.0)
    assert W.infer_lock(21.0, [old, new_f], reads[-1][0], reads)["state"] == "unlocked"


def test_live_flip_flopping_reads_are_unlocked():
    # the real Coward / Wiggins pattern: one fresh read (or many) among stale copies of the old score
    old, new = rec(16, 26.0), rec(18, None, "live", partial=15.0)
    coward = snaps_for(new, [6], 5.0) + snaps_for(new, [9, 12, 20, 30, 40, 50], 26.0)
    assert W.infer_lock(26.0, [old, new], coward[-1][0], sorted(coward))["state"] == "unlocked"
    wig = [(W._tip_ts(new) + 60 * m, c) for m, c in zip(range(5, 60, 5), [26, 2, 26, 3, 26, 5, 26, 6, 26, 9, 26])]
    assert W.infer_lock(26.0, [old, new], wig[-1][0], wig)["state"] == "unlocked"
    # no fresh read among 21 reads over 46 minutes (the real Fears pattern): locked
    fears = snaps_for(new, list(range(3, 52, 2)), 26.0)
    assert W.infer_lock(26.0, [old, new], fears[-1][0], fears)["state"] == "locked"


def test_consistent_old_score_during_the_new_game_is_a_lock():
    old, new = rec(16, 26.0), rec(18, None, "live", partial=14.0)
    reads = snaps_for(new, [5, 15, 25, 35, 45, 55], 26.0)
    r = W.infer_lock(26.0, [old, new], reads[-1][0], reads)
    assert r["state"] == "locked" and r["rec"].game_id == "g16" and r["confidence"] == "snapshots"
    # too few reads, or reads spanning too short a time: unknown
    assert W.infer_lock(26.0, [old, new], reads[-1][0], reads[:4])["state"] == "unknown"
    assert W.infer_lock(26.0, [old, new], reads[-1][0], snaps_for(new, [5, 8, 12, 15, 18, 21], 26.0))["state"] == "unknown"
    # the new game's points still close to the old score (can't separate them): unknown
    close = rec(18, None, "live", partial=25.0)
    assert W.infer_lock(26.0, [old, close], reads[-1][0], reads)["state"] == "unknown"


def test_flip_flop_stale_read_is_not_a_lock():
    # Clingan-like: reads show 23.0 (the new game) and then 28.0 (stale copy of the old score). Not locked.
    old, new = rec(16, 28.0), rec(17, 23.0)
    reads = snaps_for(new, [150, 165, 170], 23.0) + snaps_for(new, [210, 225], 28.0)
    r = W.infer_lock(28.0, [old, new], reads[-1][0], sorted(reads))
    assert r["state"] == "unlocked" and r["confidence"] == "snapshots"
    # a run of stale 28s is the lock pattern - but one fresh 23.0 read among them proves it is not a lock
    mixed = sorted(snaps_for(new, [150, 160, 175, 185, 195, 205], 28.0) + snaps_for(new, [165], 23.0))
    assert W.infer_lock(28.0, [old, new], mixed[-1][0], mixed)["state"] == "unlocked"


def finished_week(side="1", credited=None, subs=None):
    """The same week seen on Wed Nov 25: every game is over, hoopR has them all (a missing line = did not play)."""
    lg, hints = F.league(credited, subs)
    inp = F.inputs()
    now = F.utc(25, 12)
    res = W.load_results(inp.box, inp.calendar.week_games(5), now, lg.scoring, fetch=down)
    res.have |= {g.game_id for g in F.GAMES}
    res.missing.clear()
    smp = W.Samples(F.projection(), lg.scoring)
    m = next(x for x in lg.matchups if x.team_id == side)
    return W.build_team_week(lg.teams[side], m, lg, 5, now, inp.calendar, res, smp, F.AID, hints["substituted"],
                             None, smp.n)


def test_finished_week_earlier_game_match_is_a_lock():
    tw = finished_week("1")
    p1 = tw.players["p1"]
    assert p1.lock and p1.lock["source"] == "inferred" and p1.lock["game"] is p1.games[0]
    assert p1.lock["confidence"] == "exact" and tw.state.locks == {0: ("p1", 0)}


def build(side="1", credited=None, subs=None, results=None, manual=None, now=F.NOW):
    lg, hints = F.league(credited, subs)
    inp = F.inputs()
    res = results or W.load_results(inp.box, inp.calendar.week_games(5), now, lg.scoring, fetch=down)
    smp = W.Samples(F.projection(), lg.scoring)
    m = next(x for x in lg.matchups if x.team_id == side)
    return W.build_team_week(lg.teams[side], m, lg, 5, now, inp.calendar, res, smp, F.AID, hints["substituted"],
                             manual, smp.n), lg


def test_week_state_basics():
    tw, lg = build("1")
    p1, p2, p5 = (tw.players[p] for p in ("p1", "p2", "p5"))
    assert [g.status for g in p1.games] == ["final", "final", "future"]
    assert [g.points for g in p1.games[:2]] == [15.0, 10.0]
    assert p1.slot == "PG" and p2.slot == "SG" and p5.slot_idx is None
    assert [g.started for g in p5.games] == [False, False, False]          # bench: never started
    # p1: credited 15.0 = Monday's score, not Tuesday's, but Tuesday's game ended 3 hours ago: Sleeper may just be
    # lagging, and nothing has been logged: NOT a lock; his Tuesday game has tipped so the slot asks the user
    assert p1.lock is None and tw.state.locks == {} and "Did you lock Pat One" in p1.question
    # p2: Monday only, credited equals it -> pending (no lock)
    assert p2.lock is None
    assert not any("lock inferred" in w for w in tw.warnings)
    # engine inputs: bench player with a future game is included
    assert {p.pid for p in tw.state.players} == {"p1", "p2", "p5"}


def test_substitution_time_decides_started():
    tw, _ = build("2")                              # p4 moved into his slot Tuesday noon
    p4 = tw.players["p4"]
    assert [g.started for g in p4.games] == [False, True, False]
    assert p4.lock is None                          # credited 18.0 = Tuesday = latest started game
    tw2, _ = build("2", subs={})                    # no timestamps: everyone started all week
    assert [g.started for g in tw2.players["p4"].games] == [True, True, False]
    assert tw2.players["p4"].lock is None           # credited 18.0 is still the latest game: pending


def test_missing_substitution_data_warns():
    lg, _ = F.league()
    inp = F.inputs()
    res = W.load_results(inp.box, inp.calendar.week_games(5), F.NOW, lg.scoring, fetch=down)
    smp = W.Samples(F.projection(), lg.scoring)
    tw = W.build_team_week(lg.teams["1"], lg.matchups[0], lg, 5, F.NOW, inp.calendar, res, smp, F.AID, None, None, 200)
    assert any("substitution times unavailable" in w for w in tw.warnings)


def test_manual_lock_overrides_inference():
    # credited says p2 is merely pending; the user recorded a lock on Monday's game
    row = {"week": 5, "slot": "SG:1", "player_id": "p2", "game_date": "2026-11-16", "points": 24.0}
    tw, _ = build("1", manual=[row])
    p2 = tw.players["p2"]
    assert p2.lock["source"] == "manual" and tw.state.locks[1] == ("p2", 0)
    bad = {**row, "game_date": "2026-11-30"}
    tw, _ = build("1", manual=[bad])
    assert tw.players["p2"].lock is None and any("matches no game he started" in w for w in tw.warnings)


def test_credited_zero_means_played_from_the_bench():
    # Sleeper credits 0 although p4 has a Tuesday game and no timestamp: those games were not started
    tw, _ = build("2", credited={"p4": 0.0}, subs={})
    p4 = tw.players["p4"]
    assert not any(g.started for g in p4.games) and p4.lock is None
    assert any("credited 0" in n for n in p4.notes)


def test_box_lag_uses_espn_then_credited():
    inp = F.inputs()
    lg, _ = F.league()
    box = inp.box[inp.box["game_id"] != "g_lal_tue"]          # Tuesday's LAL game missing from hoopR
    espn_rows = {"state": "post", "completed": True, "rows": [
        {"athlete_id": "a1", "name": "x", "team": "LAL", "starter": True, "dnp": False, "minutes": 30.0, "pts": 20.0,
         "reb": 0, "ast": 0, "stl": 0, "blk": 0, "tov": 0, "tpm": 0, "fgm": 0, "fga": 0, "ftm": 0, "fta": 0}]}
    res = W.load_results(box, inp.calendar.week_games(5), F.NOW, lg.scoring, fetch=lambda g: espn_rows)
    assert res.source["g_lal_tue"] == "espn" and res.lines[("a1", "g_lal_tue")]["points"] == 10.0
    assert any("scored from ESPN" in w for w in res.warnings)
    # ESPN down too: the game is "no_box" (tipped off > 3.5h ago); the latest started game takes Sleeper's number
    res2 = W.load_results(box, inp.calendar.week_games(5), F.NOW, lg.scoring, fetch=down)
    assert "g_lal_tue" in res2.missing and any("box score missing" in w for w in res2.warnings)
    smp = W.Samples(F.projection(), lg.scoring)
    m = next(x for x in lg.matchups if x.team_id == "2")
    tw = W.build_team_week(lg.teams["2"], m, lg, 5, F.NOW, inp.calendar, res2, smp, F.AID,
                           {"p4": F.utc(17, 12).timestamp() * 1000}, None, 200)
    g = tw.players["p4"].games[1]
    assert g.status == "final" and g.points == 18.0           # credited 18.0 fills in the missing box
    assert any("no box score yet" in w for w in tw.warnings)


def test_recent_tipoff_without_box_is_live():
    inp = F.inputs()
    lg, hints = F.league()
    now = F.utc(17, 19) + dt.timedelta(minutes=40)        # Tuesday game on for 40 minutes
    box = inp.box[inp.box["game_id"] != "g_lal_tue"]
    res = W.load_results(box, inp.calendar.week_games(5), now, lg.scoring,
                         fetch=lambda g: {"state": "pre", "completed": False, "rows": []})
    smp = W.Samples(F.projection(), lg.scoring)
    tw = W.build_team_week(lg.teams["1"], lg.matchups[0], lg, 5, now, inp.calendar, res, smp, F.AID, {}, None, 200)
    assert tw.players["p1"].games[1].status == "live"


def test_report_shape_and_recommendation():
    tw, lg = build("1")
    opp, _ = build("2")
    inp = F.inputs()
    res = W.load_results(inp.box, inp.calendar.week_games(5), F.NOW, lg.scoring, fetch=down)
    rep = W.lockin_report(lg, tw, opp, 5, F.NOW, res, {"x": 1})
    assert 0 <= rep["p_win"] <= 1 and rep["me"]["roster_id"] == "1" and rep["opponent"]["roster_id"] == "2"
    assert [s["state"] for s in rep["slots"]] == ["pending", "pending"]
    assert rep["slots"][0]["locked_game"] is None and "Did you lock Pat One" in rep["slots"][0]["lock_question"]
    assert rep["slots"][1]["lock_question"] is None
    recs = {r["player_id"]: r for r in rep["recommendations"]}
    assert set(recs) == {"p1", "p2"}
    rec = [recs["p2"]]
    assert rec[0]["action"] in ("LOCK", "WAIT") and recs["p1"]["game"]["points"] == 10.0   # his latest game
    assert rec[0]["deadline"] == "2026-11-18T19:00" and rec[0]["game"]["points"] == 24.0
    assert {"p_win_lock", "p_win_wait", "ev_lock", "ev_wait", "v_next", "reason"} <= set(rec[0])
    assert rep["slots"][1]["games"][1]["proj"]["mean"] == pytest.approx(12.0)
    assert rep["lineup"]["day"] == "2026-11-18" and not any("lock inferred" in w for w in rep["warnings"])
    assert rep["bench"][0]["player"]["id"] == "p5"


def test_data_matching_and_injury_map():
    box = pd.DataFrame({"athlete_id": ["1", "2", "3", "4"],
                        "athlete_display_name": ["Karl-Anthony Towns", "Jaren Jackson Jr.", "Jaylin Williams",
                                                 "Jaylin Williams"],
                        "team_abbreviation": ["NY", "MEM", "OKC", "UTAH"],
                        "game_date_time": pd.to_datetime(["2026-11-01"] * 4)})
    sleeper = {"s1": {"full_name": "Karl-Anthony Towns", "team": "NYK"},
               "s2": {"full_name": "Jaren Jackson", "team": "MEM"},
               "s3": {"full_name": "Jaylin Williams", "team": "OKC"}, "s4": {"full_name": "Nobody", "team": None},
               "s5": {"full_name": "Jaylin Williams", "team": None}}
    m = D.match_sleeper_to_espn(box, sleeper, manual={"s4": "99"})
    assert m == {"s1": "1", "s2": "2", "s3": "3", "s4": "99"}      # namesake with no team left unmatched; manual wins
    assert D.injury_p_play("Out") == (0.0, False)                 # next game only
    assert D.injury_p_play("Questionable") == (0.55, False)
    assert D.injury_p_play("Doubtful")[0] == 0.10
    assert D.injury_p_play(None) == (None, False) and D.injury_p_play("Healthy") == (None, False)


def test_fantasy_points_from_samples():
    from ffproj.nba.scoring import translate_scoring
    s = translate_scoring(F.SS)
    x = np.zeros((2, 3, len(M.STATS)), dtype=np.float32)
    i = M.S_IDX
    x[0, 0, i["pts"]], x[0, 0, i["reb"]], x[0, 0, i["ast"]] = 50, 10, 10    # 25+10+10 + dd 1 + td 2 + 40p 2 + 50p 2
    x[1, 1, i["pts"]], x[1, 1, i["tov"]] = 41, 1
    fp = M.fantasy(x, s)
    assert fp[0, 0] == 52.0 and fp[1, 1] == 20.5 - 1 + 2 and fp[0, 1] == 0


def test_credited_game_he_supposedly_sat_out_is_trusted():
    # p4's timestamp says he sat out Monday, but Sleeper credits Monday's 8.0 (and his Tuesday game scored 18.0):
    # he did start Monday and the lock is on that game
    tw, _ = build("2", credited={"p4": 8.0})
    p4 = tw.players["p4"]
    assert [g.started for g in p4.games] == [True, True, False]
    assert any("treated as started" in n for n in p4.notes)
    assert p4.lock is None and "Did you lock Dan Four" in p4.question      # Tuesday ended hours ago: unsettled


def test_injury_out_is_next_game_only_unless_major():
    today = dt.date(2026, 11, 18)
    assert D.injury_p_play("Out", None, "Knee", "soreness", today) == (0.0, False)
    assert D.injury_p_play("Out", "2026-11-10", "Knee", None, today) == (0.0, False)      # 8 days: still short-term
    assert D.injury_p_play("Out", "2026-11-04", "Knee", None, today) == (0.0, True)       # 14 days: whole week
    assert D.injury_p_play("Out", None, "Foot", "Fracture", today) == (0.0, True)
    assert D.injury_p_play("Out", None, "Achilles Surgery", None, today) == (0.0, True)
    for st in ("IR", "Sus", "NA", "PUP", "DNR"):
        assert D.injury_p_play(st) == (0.0, True)
    assert D.injury_p_play("GTD")[1] is False and D.injury_p_play("DTD")[0] == 0.60


def test_overrides_split_next_game_and_whole_week():
    meta = {"s1": {"injury_status": "Out", "injury_body_part": "Ankle"},
            "s2": {"injury_status": "Out", "injury_body_part": "Knee Surgery"},
            "s3": {"injury_status": "Questionable"}}
    allg, first = S.injury_overrides(meta, {"s1": "A1", "s2": "A2", "s3": "A3"})
    assert allg == {"A2": 0.0} and first == {"A1": 0.0, "A3": 0.55}


def test_points_log_records_changes_and_loads_series(tmp_path):
    from ffproj.nba import pointslog as PL
    lg, _ = F.league()
    assert PL.record(5, lg.matchups, 1000.0, root=tmp_path) > 1                  # first poll: heartbeat + every player
    assert PL.record(5, lg.matchups, 1030.0, root=tmp_path, min_gap=60) == 0       # too soon
    assert PL.record(5, lg.matchups, 1060.0, root=tmp_path) == 1                  # nothing changed: heartbeat only
    lg2, _ = F.league(credited={"p1": 20.0})
    assert PL.record(5, lg2.matchups, 1120.0, root=tmp_path) == 2                 # heartbeat + p1's change
    s = PL.load(5, root=tmp_path)
    assert s[("1", "p1")] == [(1000.0, 15.0), (1060.0, 15.0), (1120.0, 20.0)]
    assert ("1", "p5") not in s or s[("1", "p5")] == []                           # bench: not a starter read
    assert PL.load(4, root=tmp_path) == {}


def test_snapshots_turn_a_pending_slot_into_a_lock():
    # p1: Monday 15.0 banked, Tuesday game final (10.0); reads over the last hour all still show 15.0 -> locked
    lg, hints = F.league()
    inp = F.inputs()
    res = W.load_results(inp.box, inp.calendar.week_games(5), F.NOW, lg.scoring, fetch=down)
    smp = W.Samples(F.projection(), lg.scoring)
    tue = W._tip_ts(GameRec("x", dt.datetime(2026, 11, 17, 19), "", True, "final"))
    snaplog = {("1", "p1"): [(tue + 60 * m, 15.0) for m in (30, 60, 90, 120, 150, 180)]}
    m = lg.matchups[0]
    tw = W.build_team_week(lg.teams["1"], m, lg, 5, F.NOW, inp.calendar, res, smp, F.AID, hints["substituted"], None,
                           smp.n, snaplog)
    p1 = tw.players["p1"]
    assert p1.lock and p1.lock["confidence"] == "snapshots" and p1.question is None
    assert tw.state.locks == {0: ("p1", 0)}
    # the same reads following the Tuesday score instead: not locked, no question
    snaplog = {("1", "p1"): [(tue + 60 * m_, 10.0) for m_ in (30, 60, 90, 120, 150, 180)]}
    tw = W.build_team_week(lg.teams["1"], m, lg, 5, F.NOW, inp.calendar, res, smp, F.AID, hints["substituted"], None,
                           smp.n, snaplog)
    assert tw.players["p1"].lock is None and tw.players["p1"].question is None
