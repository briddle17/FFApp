"""ESPN Fantasy (undocumented v3 API). Public leagues need only the league ID; private leagues also need the
`espn_s2` and `SWID` cookies from a logged-in browser session (DevTools -> Application -> Cookies)."""
from __future__ import annotations

import requests

from ..scoring import Scoring
from .base import League, LeagueTeam, NameMatcher, RosterSpot, SeasonInfo, id_map, nfl_team

URL = "https://lm-api-reads.fantasy.espn.com/apis/v3/games/ffl/seasons/{season}/segments/0/leagues/{league_id}"

# Stat ids, from the espn-api project's constants.
DIRECT = {0: "pass_att", 1: "pass_cmp", 2: "pass_inc", 3: "pass_yds", 4: "pass_td", 19: "pass_2pt",
          20: "pass_int", 23: "rush_att", 24: "rush_yds", 25: "rush_td", 26: "rush_2pt", 42: "rec_yds",
          43: "rec_td", 44: "rec_2pt", 53: "rec", 58: "targets", 72: "fum_lost",
          74: "fg_50p", 77: "fg_40_49", 80: "fg_0_39", 85: "fg_miss", 86: "pat_made", 88: "pat_miss",
          95: "dst_int", 96: "dst_fum_rec", 97: "dst_blk", 98: "dst_safety", 99: "dst_sack", 106: "dst_ff"}
DST_TD_IDS = {93, 94, 101, 102, 103, 104, 105}
PA_IDS = [(89, 0), (90, 6), (91, 13), (92, 17), (121, 21), (122, 27), (123, 34), (124, 45), (125, 999)]
# Per-N-yards variants (e.g. 1 pt every 25 passing yards) and other stats we do not project.
YARD_BUCKETS = {5: ("pass_yds", 5), 6: ("pass_yds", 10), 7: ("pass_yds", 20), 8: ("pass_yds", 25),
                27: ("rush_yds", 5), 28: ("rush_yds", 10), 29: ("rush_yds", 20), 30: ("rush_yds", 25),
                47: ("rec_yds", 5), 48: ("rec_yds", 10), 49: ("rec_yds", 20), 50: ("rec_yds", 25)}
SLOTS = {0: "QB", 2: "RB", 3: "RB/WR", 4: "WR", 5: "WR/TE", 6: "TE", 7: "SUPERFLEX", 16: "DST", 17: "K",
         20: "BENCH", 21: "IR", 23: "FLEX"}
POS = {1: "QB", 2: "RB", 3: "WR", 4: "TE", 5: "K", 16: "DST"}
PRO_TEAM = {1: "ATL", 2: "BUF", 3: "CHI", 4: "CIN", 5: "CLE", 6: "DAL", 7: "DEN", 8: "DET", 9: "GB", 10: "TEN",
            11: "IND", 12: "KC", 13: "LV", 14: "LAR", 15: "MIA", 16: "MIN", 17: "NE", 18: "NO", 19: "NYG",
            20: "NYJ", 21: "PHI", 22: "ARI", 23: "PIT", 24: "LAC", 25: "SF", 26: "SEA", 27: "TB", 28: "WSH",
            29: "CAR", 30: "JAX", 33: "BAL", 34: "HOU"}


def translate_scoring(items: list[dict]) -> Scoring:
    s = Scoring.blank("ESPN league")
    pa = {}
    td_vals = []
    unmapped = []
    for it in items:
        sid, pts = int(it["statId"]), float(it.get("points", 0))
        if sid in DIRECT:
            setattr(s, DIRECT[sid], pts)
        elif sid in YARD_BUCKETS:
            stat, per = YARD_BUCKETS[sid]
            setattr(s, stat, getattr(s, stat) + pts / per)
        elif sid in DST_TD_IDS:
            td_vals.append(pts)
        elif sid in dict(PA_IDS):
            pa[sid] = pts
        elif pts:
            unmapped.append(f"statId {sid}={pts}")
        if it.get("pointsOverrides"):
            unmapped.append(f"statId {sid} has slot-specific overrides {it['pointsOverrides']}")
    if td_vals:
        s.dst_td = max(td_vals)
    if pa:
        s.pa_tiers = [(hi, pa.get(sid, 0.0)) for sid, hi in PA_IDS]
    s.unmapped = unmapped
    return s


def _fetch(league_id: str, season: int, views, cookies, **extra) -> dict:
    params = [("view", v) for v in views] + list(extra.items())
    r = requests.get(URL.format(season=season, league_id=league_id), params=params, cookies=cookies, timeout=30)
    if r.status_code in (401, 403):
        raise PermissionError("ESPN refused access. Either the league ID/season is wrong, or the league is private "
                              "and needs the espn_s2 and SWID cookies.")
    r.raise_for_status()
    return r.json()


def _cookies(espn_s2, swid):
    return {"espn_s2": espn_s2, "SWID": swid} if espn_s2 and swid else None


def load_league(league_id: str, season: int, week: int, espn_s2: str | None = None, swid: str | None = None,
                pool=None) -> League:
    d = _fetch(league_id, season, ("mTeam", "mRoster", "mMatchup", "mSettings"), _cookies(espn_s2, swid),
               scoringPeriodId=week)
    ids = id_map("espn_id", pool)
    by_name = NameMatcher(pool)
    settings = d.get("settings", {})
    slot_counts = settings.get("rosterSettings", {}).get("lineupSlotCounts", {})
    lineup = [SLOTS.get(int(k), str(k)) for k, n in slot_counts.items() for _ in range(int(n))
              if int(k) not in (20, 21) and int(n)]
    members = {m["id"]: m for m in d.get("members", [])}
    teams = {}
    for t in d.get("teams", []):
        name = t.get("name") or f"{t.get('location', '')} {t.get('nickname', '')}".strip()
        owner_id = (t.get("owners") or [None])[0]
        owner = members.get(owner_id, {})
        roster = []
        for e in (t.get("roster") or {}).get("entries", []):
            pl = e["playerPoolEntry"]["player"]
            pid = str(pl["id"])
            pos = POS.get(pl.get("defaultPositionId"), "?")
            slot = SLOTS.get(e.get("lineupSlotId"), str(e.get("lineupSlotId")))
            starter = slot not in ("BENCH", "IR")
            if pos == "DST":
                code = nfl_team(PRO_TEAM.get(pl.get("proTeamId")))
                roster.append(RosterSpot(pid, f"{code} D/ST", "DST", slot, starter, f"DST_{code}"))
            else:
                name = pl.get("fullName", pid)
                gsis = ids.get(pid) or by_name(name, nfl_team(PRO_TEAM.get(pl.get("proTeamId"))), pos)
                roster.append(RosterSpot(pid, name, pos, slot, starter, gsis))
        teams[str(t["id"])] = LeagueTeam(str(t["id"]), name, owner.get("displayName", ""), roster)
    games = []
    for m in d.get("schedule", []):
        if m.get("matchupPeriodId") == week and "away" in m and "home" in m:
            games.append((str(m["home"]["teamId"]), str(m["away"]["teamId"])))
    return League("espn", league_id, settings.get("name", league_id), season,
                  translate_scoring(settings.get("scoringSettings", {}).get("scoringItems", [])), teams, games,
                  week, lineup, sum(int(n) for k, n in slot_counts.items() if int(k) != 21) or None)


SEED_RULES = {"TOTAL_POINTS_SCORED": "points"}


def _entry_points(entry: dict, period: int) -> float:
    """Actual points a roster entry scored in one scoring period."""
    pl = entry["playerPoolEntry"]["player"]
    for st in pl.get("stats") or []:
        if st.get("scoringPeriodId") == period and st.get("statSourceId") == 0 and st.get("statSplitTypeId") == 1:
            return float(st.get("appliedTotal") or 0.0)
    return float(entry["playerPoolEntry"].get("appliedStatTotal") or 0.0)


def parse_season(d: dict, week: int, rosters: dict[int, dict] | None = None) -> SeasonInfo:
    """`d`: league JSON with mSettings + mMatchupScore. `rosters`: {period: league JSON with mRoster} for
    completed weeks (optional; enables max possible points)."""
    ss = d.get("settings", {}).get("scheduleSettings", {})
    reg_end = int(ss.get("matchupPeriodCount") or 14)
    n_po = int(ss.get("playoffTeamCount") or 4)
    length = int(ss.get("playoffMatchupPeriodLength") or 1)
    n_rounds = max(1, (max(n_po, 2) - 1).bit_length())
    rounds = [list(range(reg_end + 1 + r * length, reg_end + 1 + (r + 1) * length)) for r in range(n_rounds)]
    info = SeasonInfo(reg_season_end=reg_end, playoff_teams=n_po, playoff_rounds=rounds,
                      seeding=SEED_RULES.get(ss.get("playoffSeedingRule"), "record"))
    divs = {str(t["id"]): int(t.get("divisionId") or 0) for t in d.get("teams", [])}
    if len(set(divs.values())) > 1:
        info.divisions = divs
    for m in d.get("schedule", []):
        w = m.get("matchupPeriodId")
        if w is None or w > reg_end or "home" not in m:
            continue
        home = str(m["home"]["teamId"])
        away = str(m["away"]["teamId"]) if "away" in m else None
        if w < week:
            info.results.append({"week": w, "team_id": home, "opp_id": away,
                                 "points": float(m["home"].get("totalPoints") or 0.0)})
            if away:
                info.results.append({"week": w, "team_id": away, "opp_id": home,
                                     "points": float(m["away"].get("totalPoints") or 0.0)})
        elif away:
            info.schedule.setdefault(w, []).append((home, away))
    for period, rd in (rosters or {}).items():
        info.week_points[period] = {
            str(t["id"]): [(POS.get(e["playerPoolEntry"]["player"].get("defaultPositionId"), "?"),
                            _entry_points(e, period)) for e in (t.get("roster") or {}).get("entries", [])]
            for t in rd.get("teams", [])}
    return info


def season_info(league_id: str, season: int, week: int, espn_s2: str | None = None,
                swid: str | None = None) -> SeasonInfo:
    cookies = _cookies(espn_s2, swid)
    d = _fetch(league_id, season, ("mSettings", "mTeam", "mMatchupScore"), cookies)
    rosters = {}
    for period in range(1, week):
        try:
            rosters[period] = _fetch(league_id, season, ("mRoster",), cookies, scoringPeriodId=period)
        except requests.RequestException:
            break  # max possible points is optional
    return parse_season(d, week, rosters)
