"""NBA Sleeper layer: scoring, calendar, league assembly, lock store. Small recorded fixtures, no network."""
from datetime import date, datetime, timezone

import pandas as pd

from ffproj.nba import calendar as cal
from ffproj.nba import locks, scoring
from ffproj.nba import sleeper as sl

# The user's league scoring_settings as Sleeper returns them.
SS = {"ast": 1.0, "blk": 2.0, "bonus_pt_40p": 2.0, "bonus_pt_50p": 2.0, "dd": 1.0, "ff": -2.0, "pts": 0.5,
      "reb": 1.0, "stl": 2.0, "td": 2.0, "tf": -2.0, "to": -1.0, "tpm": 0.5}


def test_translate_scoring_maps_every_key():
    s = scoring.translate_scoring(SS)
    assert (s.pts, s.reb, s.tov, s.tpm, s.dd, s.td, s.bonus_40p, s.bonus_50p, s.ff, s.tf) == (
        0.5, 1, -1, 0.5, 1, 2, 2, 2, -2, -2)
    assert s.unmapped == []
    assert scoring.translate_scoring({"pts": 1, "weird_new_stat": 3, "zero_stat": 0}).unmapped == ["weird_new_stat=3"]


def test_score_line_cumulative_bonuses():
    s = scoring.translate_scoring(SS)
    # 25 + 10 + 10 + 2 - 3 + 2 = 46; dd 1 + td 2; 40p 2 + 50p 2; one technical -2
    line = {"pts": 50, "reb": 10, "ast": 10, "stl": 1, "blk": 0, "tov": 3, "tpm": 4, "tf": 1}
    assert scoring.score_line(line, s) == 51.0
    # double-double only, no bonus
    assert scoring.score_line({"pts": 20, "reb": 10, "ast": 2, "stl": 0, "blk": 0, "tov": 0, "tpm": 0}, s) == 23.0
    # explicit flags win over derivation
    assert scoring.score_line({"pts": 2, "dd": 1}, s) == 2.0


def test_score_line_dataframe():
    s = scoring.translate_scoring(SS)
    df = pd.DataFrame({"pts": [10, 41], "reb": [0, 0], "ast": [0, 0], "stl": [0, 0], "blk": [0, 0],
                       "tov": [0, 1], "tpm": [2, 0]})
    out = scoring.score_line(df, s)
    assert list(out) == [6.0, 20.5 - 1 + 2]


def test_week_calendar():
    assert cal.week_range(1) == (date(2026, 10, 20), date(2026, 10, 25))   # partial opening week
    assert cal.week_range(2) == (date(2026, 10, 26), date(2026, 11, 1))
    assert cal.week_range(5) == (date(2026, 11, 16), date(2026, 11, 22))
    assert cal.week_of(date(2026, 11, 18)) == 5
    assert cal.week_of(datetime(2026, 11, 2, 3, 30, tzinfo=timezone.utc)) == 2   # Sun 10:30pm ET


def test_team_codes():
    assert [cal.nba_team(c) for c in ("GS", "NO", "NY", "SA", "UTAH", "WSH", "lal", None)] == [
        "GSW", "NOP", "NYK", "SAS", "UTA", "WAS", "LAL", None]


def _event(i, iso, home, away):
    return {"id": i, "date": iso, "competitions": [{"status": {"type": {"name": "STATUS_SCHEDULED"}},
            "competitors": [{"homeAway": "home", "team": {"abbreviation": home}},
                            {"homeAway": "away", "team": {"abbreviation": away}}]}]}


def _schedule():
    ev = [_event("1", "2026-10-22T02:00Z", "LAL", "GS"),      # Wed Oct 21 10pm ET, week 1
          _event("2", "2026-11-02T03:30Z", "LAL", "UTAH"),    # Sun Nov 1 10:30pm ET, week 2
          _event("3", "2026-11-03T00:00Z", "LAL", "NY"),      # Mon Nov 2 7pm ET, week 3
          _event("4", "2026-11-04T00:00Z", "BOS", "LAL")]
    return cal.Schedule(cal.parse_team_schedule({"events": ev}))


def test_schedule_weeks_and_next_game():
    sch = _schedule()
    assert [g.game_id for g in sch.games_in_week("LAL", 1)] == ["1"]
    assert [g.game_id for g in sch.games_in_week("LAL", 2)] == ["2"]
    assert [g.game_id for g in sch.games_in_week("lal", 3)] == ["3", "4"]
    assert [g.game_id for g in sch.games_in_week("GS", 1)] == ["1"]          # code normalized to GSW
    assert sch.by_team["GSW"][0].away == "GSW" and sch.by_team["UTA"][0].away == "UTA"
    after = datetime(2026, 11, 2, 19, 0)                                       # naive = Eastern = tipoff of 3
    assert sch.next_game("LAL", after).game_id == "4"
    assert sch.next_game("LAL", datetime(2026, 11, 10, tzinfo=timezone.utc)) is None
    assert cal.games_in_week("LAL", 3, sch)[0].opponent("LAL") == "NYK"


LEAGUE = {"league_id": "9", "name": "Test", "season": "2026", "scoring_settings": SS,
          "roster_positions": ["PG", "SG", "G", "SF", "PF", "F", "C", "UTIL", "UTIL", "BN", "BN", "BN", "BN", "BN"],
          "settings": {"waiver_budget": 100, "reserve_slots": 1}}
ROSTERS = [{"roster_id": 1, "owner_id": "u1", "players": ["10", "11", "12"], "starters": ["10", "0"],
            "reserve": ["12"], "taxi": None,
            "settings": {"wins": 1, "losses": 3, "fpts": 929, "fpts_decimal": 5, "waiver_budget_used": 12,
                         "waiver_position": 7, "division": 1}},
           {"roster_id": 2, "owner_id": "u2", "players": [], "starters": [], "settings": {}}]
USERS = [{"user_id": "u1", "display_name": "alice", "metadata": {"team_name": "Team A"}},
         {"user_id": "u2", "display_name": "bob"}]
MATCHUPS = [{"roster_id": 1, "matchup_id": 1, "starters": ["10", "0"], "points": 12.5, "starters_points": [12.5, 0],
             "players_points": {"10": 12.5, "11": 3.0}, "players": ["10", "11", "12"]},
            {"roster_id": 2, "matchup_id": 1, "starters": [], "points": 0, "players": []}]
META = {"10": {"full_name": "Austin Reaves", "position": "SG", "fantasy_positions": ["PG", "SG"], "team": "LAL",
               "rotowire_id": 5334, "espn_id": None, "sportradar_id": "abc"},
        "11": {"full_name": "Bench Guy", "position": "C", "fantasy_positions": ["C"], "team": "NY"},
        "12": {"full_name": "Hurt Guy", "position": "PF", "fantasy_positions": ["PF"], "team": "GS",
               "injury_status": "Out"}}


def test_build_league():
    lg = sl.build_league(LEAGUE, ROSTERS, USERS, MATCHUPS, 4, META)
    assert lg.slots == ["PG", "SG", "G", "SF", "PF", "F", "C", "UTIL", "UTIL"]
    assert (lg.bench_size, lg.ir_slots, lg.faab_budget) == (5, 1, 100.0)
    a = lg.teams["1"]
    assert a.name == "Team A" and lg.teams["2"].name == "bob"
    assert (a.wins, a.losses, a.points_for, a.faab_left, a.waiver_position) == (1, 3, 929.05, 88.0, 7)
    spots = {s.player_id: s for s in a.roster}
    assert (spots["10"].slot, spots["10"].starter) == ("PG", True)
    assert spots["11"].slot == "BENCH" and spots["12"].slot == "IR"
    assert spots["11"].team == "NYK" and spots["12"].team == "GSW"
    assert spots["10"].ids == {"rotowire_id": 5334, "sportradar_id": "abc"}
    m = lg.matchups[0]
    assert (m.team_id, m.opponent_id, m.points, m.players_points["11"]) == ("1", "2", 12.5, 3.0)
    assert [t.team_id for t in sl.standings(lg)] == ["1", "2"]


def test_slot_eligibility():
    slots = LEAGUE["roster_positions"][:9]
    assert sl.eligible_slots(["PG", "SG"], slots) == ["PG", "SG", "G", "UTIL"]
    assert sl.eligible_slots(["SF"], slots) == ["SF", "F", "UTIL"]
    assert sl.eligible_slots(["C"], slots) == ["C", "UTIL"]


def test_substitution_times():
    lps = [{"player_id": "1", "settings": {"last_substituted_as_starter:regular:2026:4": 100,
                                           "last_substituted_as_starter:regular:2026:5": 200,
                                           "last_substituted_as_starter": 200}},
           {"player_id": "2", "settings": None}]
    assert sl.substitution_times(lps, 5) == {"1": 200}
    assert sl.name_key("Jabari Smith Jr.") == "jabari smith" and sl.name_key("Luka Dončić") == "luka doncic"


def test_lock_store(tmp_path):
    assert locks.load_locks(root=tmp_path) == []
    locks.record_lock(5, "PG", "1970", "2026-11-16", 44.5, root=tmp_path)
    locks.record_lock(5, "PG", "1970", "2026-11-16", 44.5, root=tmp_path)   # idempotent
    locks.record_lock(5, "SG", "2316", "2026-11-17", 20.0, root=tmp_path)
    assert len(locks.load_locks(5, root=tmp_path)) == 2
    try:
        locks.record_lock(5, "PG", "1747", "2026-11-17", 30.0, root=tmp_path)
        assert False, "locks are permanent"
    except ValueError:
        pass
    assert locks.load_locks(4, root=tmp_path) == []
