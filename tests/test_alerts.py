from datetime import datetime, timezone

import pandas as pd

from ffproj import alerts as A

from test_optimizer import _league, _proj, _team

NOW = datetime(2026, 11, 1, 16, 0, tzinfo=timezone.utc)


def _setup(feed=None, **over):
    me = _team("a", [("wr1", "WR", "WR"), ("rb1", "RB", "RB"), ("wr2", "WR", "BENCH"), ("rb2", "RB", "BENCH"),
                     ("te1", "TE", "BENCH")])
    lg = _league(["WR", "RB"], me)
    rows = [{"player_id": "wr1", "name": "wr1", "position": "WR", "proj": 15.0, "team": "AAA"},
            {"player_id": "rb1", "name": "rb1", "position": "RB", "proj": 12.0, "team": "BBB"},
            {"player_id": "wr2", "name": "wr2", "position": "WR", "proj": 9.0, "team": "CCC"},
            {"player_id": "rb2", "name": "rb2", "position": "RB", "proj": 7.0, "team": "DDD"},
            {"player_id": "te1", "name": "te1", "position": "TE", "proj": 11.0, "team": "EEE"},
            {"player_id": "fa_wr", "name": "fa_wr", "position": "WR", "proj": 13.0, "team": "FFF"}]
    for i, r in enumerate(rows):
        r["game_id"] = f"g{i}"
        r.update(over.get(r["player_id"], {}))
    proj = _proj(rows)
    kick = {t: datetime(2026, 11, 1, 18, 0, tzinfo=timezone.utc) for t in ("AAA", "BBB", "CCC", "DDD", "EEE", "FFF")}
    return lg, proj, kick, feed or {}


def test_out_starter_gets_the_best_eligible_bench_swap_and_a_better_free_agent():
    lg, proj, kick, feed = _setup({"wr1": {"designation": "OUT", "body": "Ankle", "comment": "ruled out"}})
    al = A.team_alerts(lg, lg.teams["a"], proj, feed, kick, NOW)
    assert len(al) == 1
    a = al[0]
    assert a["level"] == "out" and a["player"]["name"] == "wr1" and a["source"] == "ESPN"
    assert a["bench"]["name"] == "wr2"          # the TE is not eligible for a WR slot
    assert a["free_agent"]["name"] == "fa_wr"   # 13 beats the bench's 9 by more than the margin
    assert a["minutes_to_kickoff"] == 120


def test_report_doubtful_bye_and_questionable_levels_and_locked_games_skipped():
    lg, proj, kick, feed = _setup({"rb1": {"designation": "QUESTIONABLE"}},
                                  wr1={"injury": "Doubtful"})
    levels = {a["player"]["name"]: a["level"] for a in A.team_alerts(lg, lg.teams["a"], proj, feed, kick, NOW)}
    assert levels == {"wr1": "doubtful", "rb1": "questionable"}
    # His game already started: nothing to fix, no alert.
    lg, proj, kick, feed = _setup({"wr1": {"designation": "OUT"}}, wr1={"locked": True})
    assert A.team_alerts(lg, lg.teams["a"], proj, feed, kick, NOW) == []
    # A starter on bye.
    lg, proj, kick, feed = _setup(None, rb1={"injury": "BYE", "game_id": None})
    al = A.team_alerts(lg, lg.teams["a"], proj, feed, kick, NOW)
    assert al[0]["status"] == "Bye" and al[0]["bench"]["name"] == "rb2"


def test_replacements_must_be_playable():
    # The only eligible bench WR is out too, and his game must not have started: no bench suggestion.
    lg, proj, kick, feed = _setup({"wr1": {"designation": "OUT"}, "wr2": {"designation": "INACTIVE"}})
    a = A.team_alerts(lg, lg.teams["a"], proj, feed, kick, NOW, free_agents=False)[0]
    assert a["bench"] is None and a["free_agent"] is None


def test_kickoffs_are_eastern_time():
    games = pd.DataFrame([{"season": 2026, "week": 8, "game_type": "REG", "gameday": "2026-11-01",
                           "gametime": "13:00", "home_team": "AAA", "away_team": "BBB"}])
    k = A.kickoffs(games, 2026, 8)
    assert k["AAA"] == datetime(2026, 11, 1, 18, 0, tzinfo=timezone.utc)  # 1pm EST (after DST ends)
    assert A.next_kickoff(k, NOW) == k["AAA"]
