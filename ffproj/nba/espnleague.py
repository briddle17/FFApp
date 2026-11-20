"""ESPN fantasy basketball ("fba") league sync -> the NbaLeague the NBA engines consume (the Sleeper twin is sleeper.py).

ESPN has what Sleeper lacks: head-to-head categories, head-to-head points and roto. Football already reads ESPN
(ffproj/leagues/espn.py); this is the same undocumented v3 API with the game segment `fba`:
    https://lm-api-reads.fantasy.espn.com/apis/v3/games/fba/seasons/<end year>/segments/0/leagues/<id>?view=...
A PUBLIC league answers with only its id; a private one also needs the `espn_s2` and `SWID` cookies (stored on the
saved league entry exactly like football). 401 = private, 404 = no such league or season, and a 403 with an HTML body
is the CDN refusing a burst of requests (see `fetch`: requests are spaced and a block is remembered).

What was verified on live public leagues (2026-11-19; docs/NBA_API.md "ESPN leagues" repeats it) and what was assumed:

VERIFIED
  * Season id = the END year (2026-27 = 2027); scoring period id = the day, period 1 = 2026-10-20 (the opening night):
    period 30 of league 238228 gave Tatum's 2026-11-18 line (24 pts, 2 FTA, 37 min) and it equals the hoopR box row.
  * Matchup periods are the same Monday-Sunday weeks the app uses: `scheduleSettings.matchupPeriods` is
    {"<period>": [<week>...]}, 1:[1] ... 20:[20], only playoff periods span two weeks ("21": [21, 22]). Period 5 =
    Mon 2026-11-16 .. Sun 11-22 = the app's week 5; the `currentMatchupPeriod` of two live leagues was 5 on 11-19.
  * ESPN player ids ARE the ESPN athlete ids of the hoopR box (165 of 169 players of league 238228 are in the 2026-27
    box; the four others have not played this season). No crosswalk, no name matching.
  * `proTeamId` = ESPN's site-API team id (BOS = 2 for Tatum); table below equals site.api.espn.com .../nba/teams.
  * Lineup slot ids: 0 PG 1 SG 2 SF 3 PF 4 C 5 G 6 F 7 SG/SF 8 G/F 9 PF/C 10 F/C 11 UTIL 12 BN 13 IR (14 unused).
    The eligibility of the combination slots was read from the `eligibleSlots` of 232 players in 3 leagues:
    SG/SF = SG or SF, G/F = PG SG SF or PF, PF/C = PF or C, F/C = SF PF or C (a player's positions are his
    eligibleSlots among 0..4; `defaultPositionId` 1..5 = PG SG SF PF C is his primary one).
  * Stat ids: 0 PTS 1 BLK 2 STL 3 AST 4 OREB 5 DREB 6 REB 9 PF 10 TF 11 TO 13 FGM 14 FGA 15 FTM 16 FTA 17 3PM 18 3PA
    19 FG% 20 FT% 37 DD 38 TD ... A points league's `scoringItems[].points` is SIGNED (turnovers -1) and
    `isReverseItem` only flags it: 627 of 627 game stat lines of league 173286 (season 2025) reproduce the stored
    `appliedTotal` exactly as sum(points * stat). In a categories league `isReverseItem` marks the lower-is-better
    category (turnovers) and `points` is 1. DD and TD are cumulative (a triple-double has stat 37 = 1 AND 38 = 1; 69
    games checked), the same as NbaScoring.
  * `scoringType` is "H2H_POINTS" (leagues 173286, 75405), "H2H_MOST_CATEGORIES" (238228, 78767). "H2H_CATEGORY" (each
    category counts as its own win) is the third known value (espn-api constants); a league of it was NOT seen.
  * Lineup history exists per scoring period (`mRoster` with `scoringPeriodId`). In 238228
    (`lineupLocktimeType` "INDIVIDUAL_FIRSTGAME_WEEKLY") the lineup is identical on every day of a matchup week
    (0 changes on days 24-27, 37 slot changes when week 5 began); in 78767 ("INDIVIDUAL_GAME") 45-73 starters change
    every day. So "WEEKLY" in the lock type = one lineup per week, "INDIVIDUAL_GAME" = a lineup per day.
  * Free agents: view `kona_player_info` with an `X-Fantasy-Filter` header (filterStatus FREEAGENT / WAIVERS); each row
    has `status` ("WAIVERS" + `waiverProcessDate` epoch ms, or "FREEAGENT").
  * Player `injuryStatus`: ACTIVE, OUT, DAY_TO_DAY (the only three seen in 500 rows).

ASSUMED (no league of it exists in the public sample): scoringType "ROTO" and "H2H_CATEGORY" spellings; that a
`lineupLocktimeType` without "WEEKLY" is daily; that a playoff period spanning two weeks needs both (only the
requested week is analysed, and the response says so); the waiver rules beyond `waiverProcessDate`.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import time

import requests

from ..config import CACHE_DIR
from . import calendar as cal
from . import sleeper as sl
from .formats import CATEGORIES, CATEGORY_INFO, LABELS, LOCKIN, POINTS, ROTO
from .scoring import NbaScoring

URL = "https://lm-api-reads.fantasy.espn.com/apis/v3/games/fba/seasons/{season}/segments/0/leagues/{league_id}"
CACHE = CACHE_DIR / "espn_fba"
MIN_GAP = 0.25                  # seconds between two network calls: ESPN's CDN blocks a burst for about 25 minutes
BLOCK_SECONDS = 600             # after a CDN block, do not ask again for this long
SETTINGS_TTL, LIVE_TTL, FA_TTL = 3600, 180, 600

LINEUP_SLOTS = {0: "PG", 1: "SG", 2: "SF", 3: "PF", 4: "C", 5: "G", 6: "F", 7: "SG/SF", 8: "G/F", 9: "PF/C",
                10: "F/C", 11: "UTIL", 12: "BN", 13: "IR"}
POSITIONS = {1: "PG", 2: "SG", 3: "SF", 4: "PF", 5: "C"}
PRO_TEAMS = {1: "ATL", 2: "BOS", 3: "NO", 4: "CHI", 5: "CLE", 6: "DAL", 7: "DEN", 8: "DET", 9: "GS", 10: "HOU",
             11: "IND", 12: "LAC", 13: "LAL", 14: "MIA", 15: "MIL", 16: "MIN", 17: "BKN", 18: "NY", 19: "ORL",
             20: "PHI", 21: "PHX", 22: "POR", 23: "SAC", 24: "SA", 25: "OKC", 26: "UTAH", 27: "WSH", 28: "TOR",
             29: "MEM", 30: "CHA"}
INJURY = {"OUT": "Out", "DAY_TO_DAY": "DTD", "QUESTIONABLE": "Questionable", "DOUBTFUL": "Doubtful",
          "PROBABLE": "Probable", "SUSPENSION": "Sus", "INJURY_RESERVE": "IR"}

# Points leagues: stat id -> NbaScoring field. Stats the model does not project (see NOT_PROJECTED) are mapped so the
# weight is not lost, and listed in `scoring.unmapped` so a response says they are ignored.
POINT_STATS = {0: "pts", 1: "blk", 2: "stl", 3: "ast", 4: "oreb", 5: "dreb", 6: "reb", 8: "ff", 9: "pf", 10: "tf",
               11: "tov", 13: "fgm", 14: "fga", 15: "ftm", 16: "fta", 17: "tpm", 18: "tpa", 23: "fgmi", 24: "ftmi",
               37: "dd", 38: "td", 39: "qd"}
NOT_PROJECTED = {"oreb", "dreb", "pf", "tpa", "ff", "tf"}
# Categories leagues: the stat ids our category engine knows (formats.CATEGORY_INFO keys). Others stay in the
# league's `unknown_categories` by name, never silently dropped.
CAT_STATS = {0: "pts", 1: "blk", 2: "stl", 3: "ast", 6: "reb", 11: "tov", 17: "tpm", 19: "fgpct", 20: "ftpct"}
STAT_NAMES = {0: "PTS", 1: "BLK", 2: "STL", 3: "AST", 4: "OREB", 5: "DREB", 6: "REB", 7: "EJ", 8: "FF", 9: "PF",
              10: "TF", 11: "TO", 12: "DQ", 13: "FGM", 14: "FGA", 15: "FTM", 16: "FTA", 17: "3PM", 18: "3PA",
              19: "FG%", 20: "FT%", 21: "3P%", 22: "AFG%", 23: "FGMI", 24: "FTMI", 25: "3PMI", 35: "A/TO",
              37: "DD", 38: "TD", 39: "QD", 40: "MIN", 41: "GS", 42: "GP"}


class EspnError(RuntimeError):
    """ESPN could not be read (private league, unknown league, CDN block, network)."""


# ------------------------------------------------------------------------------------------------ fetching

_net = {"last": 0.0, "blocked_until": 0.0}


def _cookies(espn_s2: str | None, swid: str | None):
    return {"espn_s2": espn_s2, "SWID": swid} if espn_s2 and swid else None


def _path(league_id, season, views, period, flt):
    key = json.dumps([str(league_id), season, sorted(views), period, flt], sort_keys=True)
    return CACHE / f"{league_id}_{season}_{'-'.join(sorted(views))[:40]}_{period or 0}_{hashlib.sha1(key.encode()).hexdigest()[:8]}.json"


def fetch(league_id: str, season: int, views, cookies=None, period: int | None = None, flt: dict | None = None,
          ttl: float = LIVE_TTL) -> dict:
    """One ESPN call, cached on disk (the app's data_cache pattern: fresh within `ttl` seconds, a stale copy is the
    fallback when ESPN is unreachable). `period` = scoringPeriodId, `flt` = the X-Fantasy-Filter header (free agents).
    Raises EspnError with a plain sentence for a private league, an unknown league or season, a CDN block."""
    views = list(views)
    path = _path(league_id, season, views, period, json.dumps(flt, sort_keys=True) if flt else None)
    stale = None
    if path.exists():
        if time.time() - path.stat().st_mtime < ttl:
            return json.loads(path.read_text(encoding="utf-8"))
        stale = path
    if time.time() < _net["blocked_until"]:
        if stale:
            return json.loads(stale.read_text(encoding="utf-8"))
        raise EspnError("ESPN is refusing requests from this network right now (403); it lifts after a while")
    gap = MIN_GAP - (time.time() - _net["last"])
    if gap > 0:
        time.sleep(gap)
    params = [("view", v) for v in views] + ([("scoringPeriodId", period)] if period else [])
    headers = {"X-Fantasy-Filter": json.dumps(flt)} if flt else {}
    try:
        r = requests.get(URL.format(season=season, league_id=league_id), params=params, headers=headers,
                         cookies=cookies, timeout=30)
    except requests.RequestException as err:
        if stale:
            return json.loads(stale.read_text(encoding="utf-8"))
        raise EspnError(f"could not reach ESPN: {err}")
    finally:
        _net["last"] = time.time()
    if r.status_code == 401:
        raise EspnError("this ESPN league is private: save its espn_s2 and SWID cookies with the league")
    if r.status_code == 403:
        _net["blocked_until"] = time.time() + BLOCK_SECONDS
        if stale:
            return json.loads(stale.read_text(encoding="utf-8"))
        raise EspnError("ESPN refused the request (403): too many requests from this network, or the cookies are wrong")
    if r.status_code == 404:
        raise EspnError(f"no ESPN basketball league {league_id} for the {season - 1}-{str(season)[2:]} season")
    if r.status_code >= 400:
        if stale:
            return json.loads(stale.read_text(encoding="utf-8"))
        raise EspnError(f"ESPN answered {r.status_code}")
    data = r.json()
    CACHE.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    tmp.replace(path)
    return data


def espn_season() -> int:
    """ESPN's season id (end year) of the live NBA season."""
    from . import data as D
    return D.current_season()


# ------------------------------------------------------------------------------------------------ settings

def parse_settings(d: dict) -> dict:
    """The mSettings (+ status) JSON -> the facts the engines and the API use."""
    s = d.get("settings") or {}
    sc, ro, sch, acq = (s.get(k) or {} for k in ("scoringSettings", "rosterSettings", "scheduleSettings",
                                                  "acquisitionSettings"))
    st = d.get("status") or {}
    periods = {int(k): [int(x) for x in v] for k, v in (sch.get("matchupPeriods") or {}).items()}
    lock = str(ro.get("lineupLocktimeType") or "")
    return {
        "name": s.get("name") or str(d.get("id", "")), "season": int(d.get("seasonId") or 0), "size": s.get("size"),
        "league_id": str(d.get("id", "")),
        "scoring_type": sc.get("scoringType"), "tie_rule": sc.get("matchupTieRule"),
        "items": [{"stat_id": int(i["statId"]), "points": float(i.get("points") or 0.0),
                   "reverse": bool(i.get("isReverseItem")),
                   **({"overrides": i["pointsOverrides"]} if i.get("pointsOverrides") else {})}
                  for i in sc.get("scoringItems") or []],
        "slot_counts": {int(k): int(v) for k, v in (ro.get("lineupSlotCounts") or {}).items() if int(v)},
        "lineup_lock": lock, "roster_lock": ro.get("rosterLocktimeType"),
        "matchup_periods": periods, "matchup_period_count": sch.get("matchupPeriodCount"),
        "playoff_teams": sch.get("playoffTeamCount"), "seeding": sch.get("playoffSeedingRule"),
        "acquisition": {"type": acq.get("acquisitionType"), "uses_budget": bool(acq.get("isUsingAcquisitionBudget")),
                        "budget": acq.get("acquisitionBudget"), "limit": acq.get("acquisitionLimit"),
                        "waiver_hours": acq.get("waiverHours"), "process_days": acq.get("waiverProcessDays") or [],
                        "process_hour": acq.get("waiverProcessHour"), "min_bid": acq.get("minimumBid")},
        "status": {"current_matchup_period": st.get("currentMatchupPeriod"),
                   "first_period": st.get("firstScoringPeriod"), "final_period": st.get("finalScoringPeriod"),
                   "latest_period": st.get("latestScoringPeriod"), "is_active": st.get("isActive"),
                   "drafted": (d.get("draftDetail") or {}).get("drafted"),
                   "scoring_period": d.get("scoringPeriodId")},
    }


def lineups_lock(info: dict) -> str:
    """"week" when the league sets ONE lineup per matchup week (lock type contains WEEKLY), else "day"."""
    return "week" if "WEEKLY" in str(info.get("lineup_lock") or "").upper() else "day"


def slot_names(info: dict) -> tuple[list[str], int, int]:
    """(starting slots in order, bench size, IR slots) from lineupSlotCounts."""
    starting, bench, ir = [], 0, 0
    for sid, n in sorted(info["slot_counts"].items()):
        name = LINEUP_SLOTS.get(sid)
        if name is None:
            continue
        if name == "BN":
            bench = n
        elif name == "IR":
            ir = n
        else:
            starting += [name] * n
    return starting, bench, ir


def translate_scoring(info: dict) -> NbaScoring:
    """A points league's scoringItems -> NbaScoring (signed `points` taken as is, see the module docstring). Stats
    the model cannot project, slot-specific overrides and stats we do not know land in `.unmapped`."""
    s = NbaScoring.blank("ESPN league")
    s.name = info.get("name") or "ESPN league"
    unmapped = []
    for it in info["items"]:
        sid, pts = it["stat_id"], it["points"]
        field = POINT_STATS.get(sid)
        if field is not None:
            setattr(s, field, getattr(s, field) + pts)
            if field in NOT_PROJECTED and pts:
                unmapped.append(f"{STAT_NAMES.get(sid, sid)}={pts:g} (not projected: counted as 0)")
        elif pts:
            unmapped.append(f"statId {sid} ({STAT_NAMES.get(sid, '?')})={pts:g}")
        if it.get("overrides"):
            unmapped.append(f"statId {sid} has slot-specific overrides {it['overrides']}")
    s.unmapped = unmapped
    return s


def categories_of(info: dict) -> tuple[list[str], list[str]]:
    """(our category keys in CATEGORY_INFO order, names of league categories we cannot run) for a categories league."""
    keys, bad = [], []
    for it in info["items"]:
        k = CAT_STATS.get(it["stat_id"])
        if k and k not in keys:
            keys.append(k)
        elif not k:
            bad.append(STAT_NAMES.get(it["stat_id"], f"statId {it['stat_id']}"))
    return [k for k in CATEGORY_INFO if k in keys], bad


def detect(info: dict, entry: dict | None = None) -> dict:
    """The league's format from ESPN's settings, in the shape formats.detect returns (plus `lineups`: "daily" or
    "weekly"). A saved override (`format`, `categories`) wins, exactly as for Sleeper leagues."""
    entry = entry or {}
    typ = str(info.get("scoring_type") or "")
    lock = lineups_lock(info)
    out = {"format": LOCKIN, "label": LABELS[LOCKIN], "source": "espn settings", "verified": False, "evidence": [],
           "period": "day" if lock == "day" else "week", "lineups": "daily" if lock == "day" else "weekly",
           "categories": [], "unknown_categories": [], "notes": [], "platform": "espn", "scoring_type": typ}
    out["evidence"].append(f"scoringSettings.scoringType = {typ or 'missing'}")
    out["evidence"].append(f"rosterSettings.lineupLocktimeType = {info.get('lineup_lock')} "
                           f"({'one lineup per week' if lock == 'week' else 'a lineup per day'})")
    seen = {"H2H_POINTS": POINTS, "H2H_MOST_CATEGORIES": CATEGORIES}       # read from real public leagues
    if typ in seen:
        fmt, out["verified"] = seen[typ], True
    elif typ == "H2H_CATEGORY":
        fmt = CATEGORIES
        out["notes"].append("H2H_CATEGORY (every category is its own win in the standings) is known from the espn-api "
                            "constants, not from a league seen here: handled like most-categories")
    elif typ == "ROTO":
        fmt = ROTO
        out["notes"].append("rotisserie is detected but has no engine yet: projections and waivers by points or "
                            "categories are available as what-ifs")
    else:
        fmt = POINTS if any(i["points"] not in (0.0, 1.0) for i in info.get("items", [])) else CATEGORIES
        out["notes"].append(f"unknown scoringType {typ!r}: guessed {fmt} from the scoring items")
    ov = str(entry.get("format") or "").lower()
    spec = entry.get("categories")
    if ov in (LOCKIN, "bestball", CATEGORIES):
        fmt, out["source"], out["verified"] = ov, "saved override", True
        out["evidence"].append(f"saved league entry says format={ov}")
        if entry.get("period") in ("week", "day"):
            out["period"] = entry["period"]
    out["format"], out["label"] = fmt, LABELS.get(fmt, fmt)
    if fmt == CATEGORIES:
        from .formats import normalize_categories
        keys, bad = categories_of(info)
        if spec:
            keys, bad2 = normalize_categories(spec)
            bad = bad + bad2
        if not keys:
            keys, bad = ["pts", "reb", "ast", "stl", "blk", "tpm", "fgpct", "ftpct", "tov"], bad + ["(none usable)"]
        out["categories"], out["unknown_categories"] = keys, bad
        if bad:
            out["notes"].append("categories the engine cannot run are ignored: " + ", ".join(bad))
    return out


# ------------------------------------------------------------------------------------------------ players / teams

def period_date(period: int) -> dt.date:
    """Scoring period -> the US Eastern calendar date (period 1 = the opening night; verified on period 30)."""
    return cal.SEASON_START + dt.timedelta(days=int(period) - 1)


def date_period(day: dt.date) -> int:
    return (day - cal.SEASON_START).days + 1


def period_for_week(info: dict, week: int) -> int | None:
    """The matchup period whose weeks include `week` (None when ESPN's schedule has no such week)."""
    for m, weeks in info["matchup_periods"].items():
        if week in weeks:
            return m
    return None


def week_periods(week: int) -> list[int]:
    lo, hi = cal.week_range(week)
    return [date_period(lo + dt.timedelta(days=i)) for i in range((hi - lo).days + 1)]


def espn_ids_to_sleeper(inp) -> dict:
    """{ESPN athlete id: Sleeper player id} from the Sleeper<->ESPN name match, preferring an active Sleeper entry. Used
    so an ESPN roster shares ids with the Sleeper player table (injury news, projections, trending adds)."""
    out = {}
    for sid, aid in (getattr(inp, "mapping", None) or {}).items():
        cur = out.get(aid)
        if cur is None or ((inp.meta.get(sid) or {}).get("active") and not (inp.meta.get(cur) or {}).get("active")):
            out[aid] = sid
    return out


def _positions(pl: dict) -> list[str]:
    slots = set(pl.get("eligibleSlots") or [])
    pos = [POSITIONS[i + 1] for i in range(5) if i in slots]
    return pos or ([POSITIONS[pl["defaultPositionId"]]] if pl.get("defaultPositionId") in POSITIONS else [])


def player_info(pl: dict) -> dict:
    """An ESPN player object -> the Sleeper-meta-like dict the engines read."""
    pos = _positions(pl)
    prim = POSITIONS.get(pl.get("defaultPositionId")) or (pos[0] if pos else "?")
    return {"full_name": pl.get("fullName") or " ".join(x for x in (pl.get("firstName"), pl.get("lastName")) if x),
            "position": prim, "fantasy_positions": pos, "team": cal.nba_team(PRO_TEAMS.get(pl.get("proTeamId"))),
            "active": pl.get("active", True) is not False, "espn_id": str(pl.get("id")),
            "injury_status": INJURY.get(str(pl.get("injuryStatus") or "").upper()),
            "injury_body_part": None}


def _spot(entry: dict, to_sleeper: dict) -> sl.NbaSpot:
    pl = entry["playerPoolEntry"]["player"]
    info = player_info(pl)
    aid = info["espn_id"]
    pid = to_sleeper.get(aid) or f"espn:{aid}"
    slot = LINEUP_SLOTS.get(entry.get("lineupSlotId"), "BENCH")
    slot = "BENCH" if slot == "BN" else slot
    return sl.NbaSpot(pid, info["full_name"], info["position"], info["fantasy_positions"], info["team"], slot,
                      slot not in ("BENCH", "IR"), info["injury_status"], {"espn_id": aid})


def _owner(team: dict, members: dict) -> tuple[str, list[str]]:
    ids = list(team.get("owners") or [])
    if team.get("primaryOwner") and team["primaryOwner"] not in ids:
        ids.insert(0, team["primaryOwner"])
    m = members.get(ids[0]) if ids else None
    name = (m or {}).get("displayName") or " ".join(x for x in ((m or {}).get("firstName"), (m or {}).get("lastName"))
                                                     if x)
    return name or "", ids


def build_teams(d: dict, info: dict, to_sleeper: dict) -> tuple[dict, dict]:
    """(teams {id: NbaTeam}, owner SWIDs {team id: [SWID]}) from a mTeam + mRoster payload."""
    members = {m["id"]: m for m in d.get("members") or []}
    acq = info["acquisition"]
    teams, owners = {}, {}
    for t in d.get("teams") or []:
        tid = str(t["id"])
        name = t.get("name") or f"{t.get('location', '')} {t.get('nickname', '')}".strip() or f"Team {tid}"
        owner, ids = _owner(t, members)
        owners[tid] = ids
        rec = ((t.get("record") or {}).get("overall")) or {}
        spent = (t.get("transactionCounter") or {}).get("acquisitionBudgetSpent")
        roster = [_spot(e, to_sleeper) for e in (t.get("roster") or {}).get("entries") or []]
        teams[tid] = sl.NbaTeam(tid, name, owner, roster, int(rec.get("wins") or 0), int(rec.get("losses") or 0),
                                int(rec.get("ties") or 0), float(rec.get("pointsFor") or 0.0),
                                float(rec.get("pointsAgainst") or 0.0), t.get("divisionId"),
                                None if not acq["uses_budget"] or acq["budget"] is None
                                else float(acq["budget"]) - float(spent or 0), t.get("waiverRank"))
    return teams, owners


def build_matchups(schedule: list[dict], period: int | None, teams: dict, cats: bool) -> list[sl.NbaMatchup]:
    """NbaMatchups of one matchup period. `points` is the score so far: points for a points league, categories won
    for a categories league (ESPN's cumulativeScore wins)."""
    out = []
    for m in schedule:
        if m.get("matchupPeriodId") != period or "home" not in m:
            continue
        sides = [m["home"]] + ([m["away"]] if "away" in m else [])
        for i, sd in enumerate(sides):
            tid = str(sd["teamId"])
            opp = str(sides[1 - i]["teamId"]) if len(sides) == 2 else None
            cs = sd.get("cumulativeScore") or {}
            pts = float(cs.get("wins") or 0) + 0.5 * float(cs.get("ties") or 0) if cats else float(sd.get("totalPoints") or 0)
            team = teams.get(tid)
            order = {n: j for j, n in enumerate(LINEUP_SLOTS.values())}
            starters = [] if team is None else [s.player_id for s in sorted(
                (s for s in team.roster if s.starter), key=lambda s: order.get(s.slot, 99))]
            out.append(sl.NbaMatchup(tid, opp, m.get("id"), starters, pts, [], {},
                                     [] if team is None else [s.player_id for s in team.roster]))
    return out


def my_team(entry: dict, teams: dict, owners: dict) -> str | None:
    """The owner's team: the saved `team_id`, else the team that the saved SWID cookie owns."""
    tid = str(entry.get("team_id") or "")
    if tid and tid in teams:
        return tid
    swid = (entry.get("swid") or "").strip().lower()
    if swid:
        for t, ids in owners.items():
            if swid in [x.lower() for x in ids]:
                return t
    return None


# ------------------------------------------------------------------------------------------------ free agents

def free_agent_filter(limit: int = 150) -> dict:
    return {"players": {"filterStatus": {"value": ["FREEAGENT", "WAIVERS"]}, "limit": limit,
                        "sortPercOwned": {"sortPriority": 1, "sortAsc": False}}}


def parse_free_agents(d: dict, to_sleeper: dict) -> dict:
    """kona_player_info JSON -> {player id: meta-like info}; `waiver_until` (naive ET) for players on waivers and
    `percent_owned` from ESPN's ownership block. Players already on a team (onTeamId != 0) are skipped."""
    out = {}
    for row in d.get("players") or []:
        if row.get("onTeamId"):
            continue
        pl = row.get("player") or {}
        info = player_info(pl)
        aid = info["espn_id"]
        pid = to_sleeper.get(aid) or f"espn:{aid}"
        wait = row.get("waiverProcessDate") if row.get("status") == "WAIVERS" else None
        info["waiver_until"] = None if not wait else cal.to_eastern(
            dt.datetime.fromtimestamp(wait / 1000, dt.timezone.utc)).replace(tzinfo=None)
        info["espn_status"] = row.get("status")
        info["percent_owned"] = (pl.get("ownership") or {}).get("percentOwned")
        out[pid] = info
    return out


# ------------------------------------------------------------------------------------------------ the league

def lineup_history(league_id, season, week, today_period, teams_ids, to_sleeper, cookies) -> tuple[dict, dict]:
    """(history, spots): history = {date: {team_id: {player id: slot}}} of the STARTERS on each day of `week` before today (a past day's lineup
    never changes: cached for good); spots = {team_id: {player id: NbaSpot}} of everyone who started on a past day
    (a player dropped since still scored for that team: the engines need his lines). For a weekly-lineup league this is the lineup each day of the week as it was
    locked; for a daily league it is what each manager actually started."""
    hist, ghosts = {}, {}
    for p in week_periods(week):
        if p >= today_period:
            break
        d = fetch(league_id, season, ["mRoster"], cookies, p, ttl=10 ** 9)
        day = {}
        for t in d.get("teams") or []:
            slots = {}
            for e in (t.get("roster") or {}).get("entries") or []:
                sp = _spot(e, to_sleeper)
                if sp.starter:
                    slots[sp.player_id] = sp.slot
                    ghosts.setdefault(str(t["id"]), {})[sp.player_id] = sp
            day[str(t["id"])] = slots
        hist[period_date(p)] = day
    return hist, ghosts


def load_league(entry: dict, week: int, inp, history: bool = True) -> sl.NbaLeague:
    """Sync one saved ESPN basketball league for the app's `week` (Monday-Sunday, the same weeks as Sleeper). `inp`
    = service.Inputs (its Sleeper<->ESPN match lets ESPN players share ids with the Sleeper player table).
    Raises EspnError."""
    lid, season = str(entry["league_id"]), espn_season()
    cookies = _cookies(entry.get("espn_s2"), entry.get("swid"))
    sd = fetch(lid, season, ["mSettings", "mStatus"], cookies, ttl=SETTINGS_TTL)
    info = parse_settings(sd)
    today_p = int(info["status"]["scoring_period"] or info["status"]["latest_period"] or date_period(
        cal.to_eastern(dt.datetime.now(dt.timezone.utc)).date()))
    wp = week_periods(week)
    roster_p = None if wp[0] <= today_p <= wp[-1] else (wp[-1] if wp[-1] < today_p else None)
    td = fetch(lid, season, ["mTeam", "mRoster"], cookies, roster_p, ttl=LIVE_TTL)
    sched = fetch(lid, season, ["mMatchupScore"], cookies, ttl=LIVE_TTL)
    to_sleeper = espn_ids_to_sleeper(inp)
    teams, owners = build_teams(td, info, to_sleeper)
    scoring_type = info["scoring_type"]
    cats = scoring_type != "H2H_POINTS"
    period = period_for_week(info, week)
    slots, bench, ir = slot_names(info)
    fmt = detect(info, entry)
    acq = info["acquisition"]
    hours = acq.get("waiver_hours") or 0
    settings = {"espn": info, "waiver_type": acq.get("type"), "waiver_clear_days": int(round(hours / 24)),
                "num_teams": info.get("size"), "scoring_type": scoring_type}
    hist, ghosts = lineup_history(lid, season, week, today_p, list(teams), to_sleeper, cookies) if history else ({}, {})
    lg = sl.NbaLeague(lid, info["name"], int(info["season"] or season) - 1, week, translate_scoring(info), slots, bench,
                      ir, teams, build_matchups(sched.get("schedule") or [], period, teams, cats), settings,
                      acq["budget"] if acq["uses_budget"] else None, fmt, "espn", my_team(entry, teams, owners), None,
                      {"lock": lineups_lock(info), "history": hist, "ghosts": ghosts}, info)
    if cats:
        lg.scoring.unmapped = []                       # a categories league has no point weights to be unmapped
    lg.espn["period"] = period
    lg.espn["span_weeks"] = [] if period is None else info["matchup_periods"].get(period, [])
    return lg


def load_free_agents(entry: dict, inp, limit: int = 150) -> dict:
    """The league's free agents (and players on waivers), most-owned first: {player id: info}."""
    cookies = _cookies(entry.get("espn_s2"), entry.get("swid"))
    d = fetch(str(entry["league_id"]), espn_season(), ["kona_player_info"], cookies, None, free_agent_filter(limit),
              ttl=FA_TTL)
    return parse_free_agents(d, espn_ids_to_sleeper(inp))


def summary(entry: dict, inp=None) -> dict:
    """What `GET /leagues/espn-lookup` returns: the league's name, scoring, format and teams, so the owner can pick
    their own team before saving."""
    lid, season = str(entry["league_id"]), espn_season()
    cookies = _cookies(entry.get("espn_s2"), entry.get("swid"))
    info = parse_settings(fetch(lid, season, ["mSettings", "mStatus"], cookies, ttl=SETTINGS_TTL))
    td = fetch(lid, season, ["mTeam"], cookies, ttl=LIVE_TTL)
    teams, owners = build_teams(td, info, {})
    fmt = detect(info, entry)
    return {"league_id": lid, "name": info["name"], "platform": "espn", "season": season, "size": info["size"],
            "scoring_type": info["scoring_type"], "format": fmt, "lineups": fmt["lineups"],
            "slots": slot_names(info)[0], "teams": [{"team_id": t.team_id, "name": t.name, "owner": t.owner,
                                                     "wins": t.wins, "losses": t.losses, "ties": t.ties,
                                                     "mine": my_team(entry, teams, owners) == t.team_id}
                                                    for t in teams.values()],
            "drafted": info["status"]["drafted"], "is_active": info["status"]["is_active"]}
