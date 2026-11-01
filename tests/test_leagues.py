import pandas as pd

from ffproj.leagues import base, espn, sleeper
from ffproj.matchups import lineup_frame


class FakeResp:
    def __init__(self, data, status=200):
        self._d, self.status_code = data, status

    def json(self):
        return self._d

    def raise_for_status(self):
        pass


def _ent(pid, name, pos, team, slot):
    return {"lineupSlotId": slot, "playerPoolEntry": {"player": {"id": pid, "fullName": name,
                                                                  "defaultPositionId": pos, "proTeamId": team}}}


ESPN_PAYLOAD = {
    "settings": {"name": "Fake ESPN",
                 "scoringSettings": {"scoringItems": [{"statId": 53, "points": 1.0}, {"statId": 3, "points": 0.04}]},
                 "rosterSettings": {"lineupSlotCounts": {"0": 1, "2": 2, "16": 1, "20": 6, "21": 1}}},
    "members": [{"id": "m1", "displayName": "alice"}],
    "teams": [
        {"id": 1, "name": "Team A", "owners": ["m1"], "roster": {"entries": [
            _ent(111, "Some QB", 1, 1, 0), _ent(-16014, "Rams D/ST", 16, 14, 16),
            _ent(-16028, "Commanders D/ST", 16, 28, 20), _ent(222, "Bench RB", 2, 12, 20),
            _ent(333, "IR WR", 3, 9, 21)]}},
        {"id": 2, "location": "Team", "nickname": "B", "roster": {"entries": []}},
    ],
    "schedule": [{"matchupPeriodId": 3, "home": {"teamId": 1}, "away": {"teamId": 2}},
                 {"matchupPeriodId": 4, "home": {"teamId": 2}, "away": {"teamId": 1}},
                 {"matchupPeriodId": 3, "home": {"teamId": 2}}],  # bye: no away
}


def test_espn_load_league(monkeypatch):
    monkeypatch.setattr(espn.requests, "get", lambda *a, **k: FakeResp(ESPN_PAYLOAD))
    monkeypatch.setattr(espn, "id_map", lambda col, pool=None: {"111": "00-0000111", "222": "00-0000222"})
    lg = espn.load_league("1", 2026, 3)
    assert lg.matchups == [("1", "2")] and lg.name == "Fake ESPN"
    assert lg.lineup_slots == ["QB", "RB", "RB", "DST"]
    assert lg.scoring.rec == 1.0 and abs(lg.scoring.pass_yds - 0.04) < 1e-9
    r = {s.platform_id: s for s in lg.teams["1"].roster}
    assert r["-16014"].player_id == "DST_LA" and r["-16028"].player_id == "DST_WAS"
    assert r["-16014"].starter and not r["-16028"].starter
    assert r["111"].player_id == "00-0000111" and r["111"].starter and r["111"].position == "QB"
    assert not r["222"].starter and r["222"].slot == "BENCH"
    assert r["333"].slot == "IR" and not r["333"].starter and r["333"].player_id is None
    assert lg.teams["2"].name == "Team B"


def test_espn_private_league_denied(monkeypatch):
    monkeypatch.setattr(espn.requests, "get", lambda *a, **k: FakeResp({}, 401))
    try:
        espn.load_league("1", 2026, 3)
    except PermissionError:
        return
    raise AssertionError("expected PermissionError")


SLEEPER = {
    "/league/L": {"name": "Fake Sleeper", "season": "2026", "roster_positions": ["QB", "RB", "FLEX", "DEF", "BN", "IR"],
                  "scoring_settings": {"rec": 1.0, "pass_yd": 0.04}},
    "/league/L/rosters": [
        {"roster_id": 1, "owner_id": "u1", "starters": ["10", "20", "0", "LAR"], "players": ["10", "20", "30", "40", "LAR", "WAS"],
         "reserve": ["40"]},
        {"roster_id": 2, "owner_id": "u2", "starters": [], "players": []}],
    "/league/L/users": [{"user_id": "u1", "display_name": "alice", "metadata": {"team_name": "Alpha"}},
                        {"user_id": "u2", "display_name": "bob"}],
    "/league/L/matchups/3": [{"roster_id": 1, "matchup_id": 7, "starters": ["10", "20", "0", "LAR"]},
                             {"roster_id": 2, "matchup_id": 7, "starters": []}],
}
META = {"10": {"full_name": "Qb One", "position": "QB", "gsis_id": "00-0000010"},
        "20": {"full_name": "Rb Two", "position": "RB", "gsis_id": None},
        "30": {"first_name": "Wr", "last_name": "Three", "position": "WR"},
        "40": {"full_name": "Injured Guy", "position": "TE"}}


def test_sleeper_load_league(monkeypatch):
    monkeypatch.setattr(sleeper, "_get", lambda path: SLEEPER[path])
    monkeypatch.setattr(sleeper, "players_meta", lambda: META)
    monkeypatch.setattr(sleeper, "id_map", lambda col, pool=None: {"20": "00-0000020"})
    lg = sleeper.load_league("L", 3)
    assert lg.matchups == [("1", "2")] and lg.lineup_slots == ["QB", "RB", "FLEX", "DST"]
    assert lg.teams["1"].name == "Alpha" and lg.teams["2"].name == "bob"
    r = {s.platform_id: s for s in lg.teams["1"].roster}
    assert r["10"].player_id == "00-0000010"          # falls back to Sleeper's own gsis_id
    assert r["20"].player_id == "00-0000020"          # crosswalk
    assert r["30"].name == "Wr Three" and r["30"].player_id is None and r["30"].slot == "BENCH"
    assert r["40"].slot == "IR" and not r["40"].starter
    assert r["LAR"].player_id == "DST_LA" and r["LAR"].starter and r["LAR"].slot == "DST"
    assert r["WAS"].player_id == "DST_WAS" and not r["WAS"].starter
    assert len(lg.teams["1"].roster) == 6


def test_id_map_strips_float_ids(monkeypatch):
    ids = pd.DataFrame({"sleeper_id": ["96.0", "7"], "gsis_id": ["g96", "g7"]})
    monkeypatch.setattr(base, "load_player_ids", lambda: ids)
    pool = pd.DataFrame({"sleeper_id": [12.0], "player_id": ["g12"]})
    m = base.id_map("sleeper_id", pool)
    assert m == {"96": "g96", "7": "g7", "12": "g12"}


def test_name_matcher_links_unmapped_players_only_when_unique():
    # A newly signed kicker neither crosswalk knows yet; two Mike Williamses at WR.
    pool = pd.DataFrame({"player_id": ["k1", "w1", "w2", "r1"],
                         "name": ["Drew Stevens", "Mike Williams", "Mike Williams", "Brian Robinson Jr."],
                         "team": ["WAS", "PIT", "NYJ", "SF"], "position": ["K", "WR", "WR", "RB"]})
    m = base.NameMatcher(pool)
    assert m("Drew Stevens", "WAS", "K") == "k1"
    assert m("Drew Stevens", None, "K") == "k1"          # no team: name + position, still unique
    assert m("Drew Stevens", "WAS", "WR") is None        # wrong position
    assert m("Mike Williams", "NYJ", "WR") == "w2"       # team breaks the tie
    assert m("Mike Williams", "DAL", "WR") is None       # ambiguous without a team match
    assert m("Brian Robinson", "SF", "RB") == "r1"       # suffixes and punctuation ignored


def test_lineup_frame_unmatched_reasons():
    team = base.LeagueTeam("1", "T", roster=[
        base.RosterSpot("1", "Hit", "QB", "QB", True, "a"), base.RosterSpot("2", "Gone", "RB", "BENCH", False, "zz"),
        base.RosterSpot("3", "NoId", "WR", "BENCH", False, None)])
    proj = pd.DataFrame({"player_id": ["a"], "name": ["Hit"], "position": ["QB"], "proj": [10.0], "locked": [False],
                         "injury": [""]})
    out = lineup_frame(team, proj, starters_only=False).set_index("name")
    assert out.loc["Hit", "matched"] and not out.loc["Gone", "matched"]
    assert out.loc["Gone", "injury"] == "not on NFL roster" and out.loc["NoId", "injury"] == "unknown id"
    assert out.loc["NoId", "position"] == "WR"
