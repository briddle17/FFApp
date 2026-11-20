"""Sleeper NBA league sync (public read-only API, no auth): https://docs.sleeper.com

What we learned from the live league (see also ffproj.nba.scoring / calendar / locks):
  * /players/nba gives NO espn_id, yahoo_id or stats_id. The external ids it does carry are rotowire_id,
    sportradar_id (a UUID), fantasy_data_id, swish_id, oddsjam_id and kalshi_id (see EXTERNAL_IDS). Join to
    box scores by (normalized name, team) until a crosswalk exists.
  * Roster `starters` is ordered like the starting slots in `roster_positions` (PG, SG, G, SF, PF, F, C, UTIL,
    UTIL); IR players are in `reserve`, and "0" marks an empty slot.
  * matchups `players_points` is NOT a week sum in a lock-in league. It is ONE game per player: the locked game,
    else the latest game played while starting; bench players show their latest game. See `lock_hints` for
    the undocumented GraphQL fields that expose lock-related state.
"""
from __future__ import annotations

import json
import re
import time
import unicodedata
from dataclasses import dataclass, field

import requests

from ..config import CACHE_DIR
from .calendar import nba_team
from .formats import detect as detect_format
from .scoring import NbaScoring, translate_scoring

BASE = "https://api.sleeper.app/v1"
GRAPHQL = "https://sleeper.com/graphql"
META_TTL_HOURS = 24
META_FIELDS = ("full_name", "first_name", "last_name", "position", "fantasy_positions", "team", "active", "status",
               "injury_status", "injury_body_part", "injury_notes", "injury_start_date", "number", "age", "years_exp")
EXTERNAL_IDS = ("espn_id", "yahoo_id", "stats_id", "rotowire_id", "sportradar_id", "fantasy_data_id", "swish_id",
                "oddsjam_id", "kalshi_id")
NON_STARTING = ("BN", "IR", "TAXI")
# Starting slot -> positions that may fill it. Player position sets come from `fantasy_positions`.
SLOT_ELIGIBLE = {"PG": {"PG"}, "SG": {"SG"}, "SF": {"SF"}, "PF": {"PF"}, "C": {"C"},
                 "G": {"PG", "SG"}, "F": {"SF", "PF"}, "UTIL": {"PG", "SG", "SF", "PF", "C"},
                 # ESPN's combination slots (ffproj/nba/espnleague.py)
                 "SG/SF": {"SG", "SF"}, "G/F": {"PG", "SG", "SF", "PF"}, "PF/C": {"PF", "C"}, "F/C": {"SF", "PF", "C"}}


def _get(path: str):
    r = requests.get(BASE + path, timeout=30)
    r.raise_for_status()
    return r.json()


def _graphql(query: str):
    r = requests.post(GRAPHQL, json={"query": query}, timeout=30)
    r.raise_for_status()
    return r.json()


def name_key(name) -> str:
    """Join key for names across sources: ASCII, lower case, no punctuation or Jr/Sr/II suffixes."""
    s = unicodedata.normalize("NFKD", str(name or "")).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[.'`]", "", s.replace("-", " "))
    s = re.sub(r"\b(jr|sr|ii|iii|iv)\b", "", s)
    return " ".join(s.split())


def players_meta() -> dict:
    """Sleeper's NBA player dictionary (~2.5MB), cached on disk for a day (Sleeper asks for at most about one
    call a day). Keeps identity, positions, team, injury fields and every external id (EXTERNAL_IDS)."""
    path = CACHE_DIR / "sleeper_nba_players.json"
    fresh = path.exists() and (time.time() - path.stat().st_mtime) / 3600 < META_TTL_HOURS
    if not fresh:
        try:
            data = _get("/players/nba")
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            keep = META_FIELDS + EXTERNAL_IDS
            path.write_text(json.dumps({k: {f: v.get(f) for f in keep} for k, v in data.items()}),
                            encoding="utf-8")
        except requests.RequestException:
            if not path.exists():
                return {}
    return json.loads(path.read_text(encoding="utf-8"))


def external_ids(pid: str, meta: dict) -> dict:
    """The non-empty external ids Sleeper holds for one player, e.g. {"rotowire_id": 4396, ...}."""
    info = meta.get(pid) or {}
    return {k: info[k] for k in EXTERNAL_IDS if info.get(k) not in (None, "")}


def eligible_slots(positions: list[str], slots: list[str]) -> list[str]:
    """Which of `slots` (distinct names) a player with these `fantasy_positions` may start in."""
    pos = set(positions or [])
    return [s for s in dict.fromkeys(slots) if SLOT_ELIGIBLE.get(s, set()) & pos]


@dataclass
class NbaSpot:
    player_id: str
    name: str
    position: str
    positions: list[str]            # fantasy_positions: what slots he may fill
    team: str | None                # Sleeper team code
    slot: str                       # PG ... UTIL, BENCH, IR, TAXI
    starter: bool
    injury_status: str | None = None
    ids: dict = field(default_factory=dict)   # external ids


@dataclass
class NbaTeam:
    team_id: str
    name: str
    owner: str = ""
    roster: list[NbaSpot] = field(default_factory=list)
    wins: int = 0
    losses: int = 0
    ties: int = 0
    points_for: float = 0.0
    points_against: float = 0.0
    division: int | None = None
    faab_left: float | None = None
    waiver_position: int | None = None


@dataclass
class NbaMatchup:
    """One roster's side of a weekly matchup. `starters[i]` fills `slots[i]`."""
    team_id: str
    opponent_id: str | None
    matchup_id: int | None
    starters: list[str]
    points: float
    starters_points: list[float]
    players_points: dict[str, float]
    players: list[str]


@dataclass
class NbaLeague:
    league_id: str
    name: str
    season: int
    week: int
    scoring: NbaScoring
    slots: list[str]                # starting slots in order, e.g. PG SG G SF PF F C UTIL UTIL
    bench_size: int
    ir_slots: int
    teams: dict[str, NbaTeam]
    matchups: list[NbaMatchup]
    settings: dict
    faab_budget: float | None
    format: dict = field(default_factory=dict)   # formats.detect(): lock-in / best ball / categories and why
    platform: str = "sleeper"                    # "espn" leagues come from ffproj.nba.espnleague
    my_team_id: str | None = None                # ESPN: the owner's team (saved team_id, or the SWID cookie's team)
    free_agents: dict | None = None              # ESPN: {player id: Sleeper-meta-like info} of the league's free agents
    lineups: dict = field(default_factory=dict)  # ESPN: {"lock": "day" | "week", "history": {date: {team_id: {pid: slot}}}}
    espn: dict = field(default_factory=dict)     # ESPN: the parsed settings (espnleague.parse_settings)

    def slot_eligibility(self) -> dict[str, set[str]]:
        return {s: SLOT_ELIGIBLE.get(s, set()) for s in dict.fromkeys(self.slots)}


def build_matchups(rows: list[dict]) -> list[NbaMatchup]:
    """/league/<id>/matchups/<week> rows -> NbaMatchups with each roster's opponent filled in."""
    pairs = {}
    for m in rows:
        if m.get("matchup_id") is not None:
            pairs.setdefault(m["matchup_id"], []).append(str(m["roster_id"]))
    opp = {}
    for v in pairs.values():
        if len(v) == 2:
            opp[v[0]], opp[v[1]] = v[1], v[0]
    out = []
    for m in rows:
        rid = str(m["roster_id"])
        out.append(NbaMatchup(rid, opp.get(rid), m.get("matchup_id"), list(m.get("starters") or []),
                              float(m.get("custom_points") or m.get("points") or 0.0),
                              [float(x or 0.0) for x in m.get("starters_points") or []],
                              {k: float(v or 0.0) for k, v in (m.get("players_points") or {}).items()},
                              list(m.get("players") or [])))
    return out


def build_league(lg: dict, rosters: list[dict], users: list[dict], matchup_rows: list[dict], week: int,
                 meta: dict) -> NbaLeague:
    """Pure assembly from the raw API payloads (load_league fetches them), so it can be tested offline."""
    st = lg.get("settings") or {}
    positions = lg.get("roster_positions") or []
    slots = [x for x in positions if x not in NON_STARTING]
    owners = {u["user_id"]: u for u in users}
    week_starters = {m["roster_id"]: m.get("starters") or [] for m in matchup_rows}
    budget = st.get("waiver_budget") or None
    teams = {}
    for r in rosters:
        rid = r["roster_id"]
        owner = owners.get(r.get("owner_id"), {})
        rs = r.get("settings") or {}
        name = (owner.get("metadata") or {}).get("team_name") or owner.get("display_name") or f"Team {rid}"
        starters = week_starters.get(rid) or r.get("starters") or []
        ir, taxi = set(r.get("reserve") or []), set(r.get("taxi") or [])
        spots = []
        for i, pid in enumerate(starters):
            if pid and pid != "0":
                spots.append((pid, slots[i] if i < len(slots) else "UTIL", True))
        for pid in r.get("players") or []:
            if pid not in starters:
                spots.append((pid, "IR" if pid in ir else "TAXI" if pid in taxi else "BENCH", False))
        roster = []
        for pid, slot, starter in spots:
            info = meta.get(pid) or {}
            nm = info.get("full_name") or " ".join(x for x in (info.get("first_name"), info.get("last_name")) if x)
            roster.append(NbaSpot(pid, nm or f"Sleeper #{pid}", info.get("position") or "?",
                                  list(info.get("fantasy_positions") or []), nba_team(info.get("team")), slot,
                                  starter, info.get("injury_status"), external_ids(pid, meta)))
        teams[str(rid)] = NbaTeam(
            str(rid), name, owner.get("display_name", ""), roster, int(rs.get("wins") or 0),
            int(rs.get("losses") or 0), int(rs.get("ties") or 0),
            float(rs.get("fpts") or 0) + float(rs.get("fpts_decimal") or 0) / 100,
            float(rs.get("fpts_against") or 0) + float(rs.get("fpts_against_decimal") or 0) / 100,
            rs.get("division"),
            None if not budget else float(budget) - float(rs.get("waiver_budget_used") or 0),
            rs.get("waiver_position"))
    return NbaLeague(str(lg.get("league_id", "")), lg.get("name", ""), int(lg.get("season") or 0), week,
                     translate_scoring(lg.get("scoring_settings") or {}), slots, positions.count("BN"),
                     int(st.get("reserve_slots") or 0), teams, build_matchups(matchup_rows), st,
                     None if not budget else float(budget), detect_format(st, lg))


def load_league(league_id: str, week: int | None = None) -> NbaLeague:
    """Settings, slots, rosters, owners, standings, FAAB and one week's matchups. `week` defaults to the
    current Sleeper NBA week (/state/nba)."""
    if week is None:
        week = int(_get("/state/nba").get("week") or 1)
    return build_league(_get(f"/league/{league_id}"), _get(f"/league/{league_id}/rosters"),
                        _get(f"/league/{league_id}/users"), _get(f"/league/{league_id}/matchups/{week}") or [],
                        week, players_meta())


def standings(league: NbaLeague) -> list[NbaTeam]:
    """Teams by wins, then points for (the league's playoff_seed_type 0 = record)."""
    return sorted(league.teams.values(), key=lambda t: (-t.wins, -t.points_for))


def week_matchups(league_id: str, week: int) -> list[NbaMatchup]:
    return build_matchups(_get(f"/league/{league_id}/matchups/{week}") or [])


def lock_hints(league_id: str, week: int) -> dict:
    """EXPERIMENTAL lock-in state from Sleeper's undocumented GraphQL (no login, but it can change anytime).

    `starters_games`: roster_id -> {player_id: game_id}. Present for most starters of finished weeks and for a
    few in the current week; it tracks the game a starter's score is taken from for about 56 percent of
    entries (weeks 1-4) and its exact meaning is not decoded. Treat it as a hint, not truth.
    `substituted`: player_id -> epoch ms he was last moved into a starting slot this week
    (league_players settings "last_substituted_as_starter:regular:<season>:<week>"). A starter whose
    substitution time is after a game's tipoff was NOT starting during that game."""
    legs = _graphql('{ matchup_legs_raw(league_id:"%s", round:%d){ roster_id starters_games } }'
                    % (league_id, week))["data"].get("matchup_legs_raw") or []
    lps = _graphql('{ league_players(league_id:"%s"){ player_id settings } }' % league_id)["data"].get(
        "league_players") or []
    return {"starters_games": {str(x["roster_id"]): x.get("starters_games") or {} for x in legs},
            "substituted": substitution_times(lps, week)}


def substitution_times(league_players: list[dict], week: int) -> dict[str, int]:
    """player_id -> last time (epoch ms) he was subbed into a starting slot in `week`."""
    out = {}
    for x in league_players:
        for k, v in (x.get("settings") or {}).items():
            if k.startswith("last_substituted_as_starter:") and k.endswith(f":{week}"):
                out[str(x["player_id"])] = int(v)
    return out


def transactions(league_id: str, weeks) -> list[dict]:
    """Completed transactions of the given weeks (adds / drops with epoch-ms times)."""
    out = []
    for w in weeks:
        out += [t for t in (_get(f"/league/{league_id}/transactions/{w}") or []) if t.get("status") == "complete"]
    return out


def last_drops(txs: list[dict]) -> dict[str, int]:
    """{player_id: epoch ms of the latest drop} from `transactions`."""
    out = {}
    for t in txs:
        for pid in (t.get("drops") or {}):
            out[pid] = max(out.get(pid, 0), int(t.get("status_updated") or t.get("created") or 0))
    return out


def trending_adds(hours: int = 24, limit: int = 100) -> dict[str, int]:
    """{player_id: adds across all Sleeper leagues} over the last `hours` (public, no auth). {} when unreachable."""
    try:
        rows = _get(f"/players/nba/trending/add?lookback_hours={hours}&limit={limit}")
    except requests.RequestException:
        return {}
    return {str(r["player_id"]): int(r["count"]) for r in rows or []}
