import pandas as pd

from ffproj import history as H

GAMES = pd.DataFrame({"season": [2025, 2025], "week": [3, 3], "gameday": ["2025-09-18", "2025-09-22"],
                      "home_team": ["BUF", "DAL"], "away_team": ["MIA", "ARI"]})


def test_team_weeks_pairs_opponents_and_skips_unplayed_weeks():
    ms = [{"roster_id": 1, "matchup_id": 7, "players": ["a", "b"], "starters": ["a"], "players_points": {"a": 10, "b": 3},
           "points": 10.0},
          {"roster_id": 2, "matchup_id": 7, "players": ["c"], "starters": ["c", "0"], "players_points": {"c": 8},
           "points": 8.0}]
    tw = H.team_weeks(ms)
    assert tw["1"].opponent == "2" and tw["2"].opponent == "1"
    assert tw["1"].points == {"a": 10.0, "b": 3.0} and tw["2"].starters == ["c", "0"] and tw["1"].total == 10.0
    assert H.team_weeks([{**m, "points": 0} for m in ms]) == {}


def test_waivers_count_from_the_next_week():
    """Sleeper runs leg w's waivers on the Tuesday after week w's games."""
    assert H.effective_week({"type": "waiver", "created": 0}, 3, 2025, GAMES) == 4


def test_free_agent_adds_count_by_timestamp():
    end = H.last_game_day_ms(GAMES, 2025, 3)          # end of Monday 2025-09-22, Eastern
    sunday = end - 30 * 3600 * 1000
    assert H.effective_week({"type": "free_agent", "created": sunday}, 3, 2025, GAMES) == 3
    assert H.effective_week({"type": "free_agent", "created": end + 60_000}, 3, 2025, GAMES) == 4
    assert H.last_game_day_ms(GAMES, 2025, 9) == float("inf")


def test_known_out_reads_the_report_and_roster_status():
    inj = pd.DataFrame({"week": [5, 5, 5, 6], "gsis_id": ["out", "q", "dbt", "later"],
                        "report_status": ["Out", "Questionable", "Doubtful", "Out"]})
    ro = pd.DataFrame({"week": [5, 5, 5], "gsis_id": ["ir", "act", "ina"], "status": ["RES", "ACT", "INA"]})
    assert H.known_out(inj, ro, 5) == {"out", "dbt", "ir", "ina"}
    assert H.known_out(pd.DataFrame(), pd.DataFrame(), 5) == set()


def _proj(rows):
    return pd.DataFrame(rows, columns=["player_id", "proj", "position", "team", "game_id"])


def test_kickoff_view_separates_known_absences_from_surprise_scratches():
    now = _proj([("plays", 12.0, "WR", "BUF", "g1")])
    prev = _proj([("plays", 11.0, "WR", "BUF", "g0"),
                  ("bye", 9.0, "RB", "KC", "g0"),          # his team has no game this week
                  ("ruled_out", 8.0, "TE", "BUF", "g0"),   # on the Friday report
                  ("scratch", 7.0, "WR", "DAL", "g0")])    # nobody knew
    v = H.kickoff_view(now, prev, out={"ruled_out"}, playing={"BUF", "DAL", "MIA", "ARI"})
    assert set(v.index) == {"plays", "scratch"}
    assert v.proj["plays"] == 12.0 and not v.late_scratch["plays"]
    assert v.proj["scratch"] == 7.0 and v.late_scratch["scratch"] and v.game_id["scratch"] is None
    assert list(H.kickoff_view(now, None, set(), set()).index) == ["plays"]
