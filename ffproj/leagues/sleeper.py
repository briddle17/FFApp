"""Sleeper (public read-only API, no auth): https://docs.sleeper.com"""
from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor

import requests

from ..config import CACHE_DIR
from ..scoring import Scoring
from .base import League, LeagueTeam, NameMatcher, RosterSpot, SeasonInfo, id_map, nfl_team

BASE = "https://api.sleeper.app/v1"


def _get(path: str):
    r = requests.get(BASE + path, timeout=30)
    r.raise_for_status()
    return r.json()


def user_leagues(username: str, season: int) -> list[dict]:
    user = _get(f"/user/{username}")
    if not user:
        raise ValueError(f"Sleeper user '{username}' not found")
    leagues = _get(f"/user/{user['user_id']}/leagues/nfl/{season}") or []
    return [{"league_id": lg["league_id"], "name": lg["name"]} for lg in leagues]


DIRECT = {"pass_yd": "pass_yds", "pass_td": "pass_td", "pass_int": "pass_int", "pass_2pt": "pass_2pt",
          "pass_att": "pass_att", "pass_cmp": "pass_cmp", "pass_inc": "pass_inc",
          "rush_yd": "rush_yds", "rush_td": "rush_td", "rush_2pt": "rush_2pt", "rush_att": "rush_att",
          "rec": "rec", "rec_yd": "rec_yds", "rec_td": "rec_td", "rec_2pt": "rec_2pt", "rec_tgt": "targets",
          "fum_lost": "fum_lost", "bonus_rec_te": "rec_bonus_te",
          "fgmiss": "fg_miss", "xpm": "pat_made", "xpmiss": "pat_miss",
          "sack": "dst_sack", "int": "dst_int", "fum_rec": "dst_fum_rec", "def_td": "dst_td", "safe": "dst_safety",
          "ff": "dst_ff", "blk_kick": "dst_blk"}
PA_KEYS = [("pts_allow_0", 0), ("pts_allow_1_6", 6), ("pts_allow_7_13", 13), ("pts_allow_14_20", 20),
           ("pts_allow_21_27", 27), ("pts_allow_28_34", 34), ("pts_allow_35p", 999)]
# Only rules for players we never project (individual defenders) are hidden; every other non-zero rule we
# cannot translate is listed so the user sees what the projection ignores.
IGNORED_PREFIXES = ("idp_",)


def translate_scoring(ss: dict) -> Scoring:
    s = Scoring.blank("Sleeper league")
    for k, v in ss.items():
        if k in DIRECT:
            setattr(s, DIRECT[k], float(v))
    # Field goals by distance: Sleeper splits finer than we project; average within our buckets.
    near = [ss.get(k) for k in ("fgm_0_19", "fgm_20_29", "fgm_30_39") if k in ss]
    if near:
        s.fg_0_39 = float(sum(near) / len(near))
    if "fgm_40_49" in ss:
        s.fg_40_49 = float(ss["fgm_40_49"])
    # 50+ bucket: 60+ yard makes are rare, so use the 50-59 value rather than averaging them in.
    for k in ("fgm_50_59", "fgm_50p", "fgm_60p"):
        if k in ss:
            s.fg_50p = float(ss[k])
            break
    if any(k in ss for k, _ in PA_KEYS):
        s.pa_tiers = [(hi, float(ss.get(k, 0.0))) for k, hi in PA_KEYS]
    known = set(DIRECT) | {k for k, _ in PA_KEYS} | {"fgm_0_19", "fgm_20_29", "fgm_30_39", "fgm_40_49",
                                                     "fgm_50_59", "fgm_60p", "fgm_50p", "fgm", "fga"}
    s.unmapped = sorted(f"{k}={v}" for k, v in ss.items()
                        if k not in known and v and not k.startswith(IGNORED_PREFIXES))
    return s


SLOT_NAMES = {"DEF": "DST", "SUPER_FLEX": "SUPERFLEX", "REC_FLEX": "WR/TE", "WRRB_FLEX": "RB/WR"}
POS_MAP = {"DEF": "DST", "FB": "RB"}
META_TTL_HOURS = 24
# Kept from Sleeper's player dictionary: identity, plus injury status / body part / notes ("Knee - ACL",
# "Surgery"), which back up ESPN's feed for the injury timetables (ffproj.injuries).
META_FIELDS = ("full_name", "first_name", "last_name", "position", "team", "gsis_id", "espn_id",
               "injury_status", "injury_body_part", "injury_notes")


def players_meta() -> dict:
    """Sleeper's full player dictionary (~5MB), cached on disk for a day. Sleeper asks clients not to call
    /players/nfl more than about once per day."""
    path = CACHE_DIR / "sleeper_players.json"
    fresh = path.exists() and (time.time() - path.stat().st_mtime) / 3600 < META_TTL_HOURS
    if not fresh:
        try:
            data = _get("/players/nfl")
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({k: {f: v.get(f) for f in META_FIELDS} for k, v in data.items()}))
        except requests.RequestException:
            if not path.exists():
                return {}
    return json.loads(path.read_text())


def player_ref(pid: str, meta: dict, ids: dict[str, str], by_name=None) -> dict:
    """A Sleeper player id -> {gsis, name, position}. `meta`: players_meta(); `ids`: sleeper id -> gsis id;
    `by_name`: an optional NameMatcher for players the crosswalk misses. Team defenses are "DET" etc."""
    if pid.isalpha():
        code = nfl_team(pid)
        return {"gsis": f"DST_{code}", "name": f"{code} D/ST", "position": "DST"}
    info = meta.get(pid, {})
    name = info.get("full_name") or " ".join(
        x for x in (info.get("first_name"), info.get("last_name")) if x) or f"Sleeper #{pid}"
    pos = POS_MAP.get(info.get("position"), info.get("position") or "?")
    gsis = ids.get(pid) or info.get("gsis_id") or (by_name(name, nfl_team(info.get("team")), pos) if by_name else None)
    return {"gsis": gsis, "name": name, "position": pos}


def past_seasons(league_id: str, n: int) -> list[dict]:
    """Up to `n` earlier seasons of this league, newest first, following Sleeper's previous_league_id chain:
    {league_id, season, name, reg_season_end}."""
    out, lid = [], (_get(f"/league/{league_id}") or {}).get("previous_league_id")
    while lid and lid != "0" and len(out) < n:
        lg = _get(f"/league/{lid}") or {}
        if not lg:
            break
        st = lg.get("settings") or {}
        out.append({"league_id": str(lid), "season": int(lg.get("season") or 0), "name": lg.get("name") or str(lid),
                    "reg_season_end": int(st.get("playoff_week_start") or 15) - 1})
        lid = lg.get("previous_league_id")
    return out


def taxi(league_id: str) -> set[str]:
    """Players on any team's taxi squad (they cannot be started)."""
    return {p for r in _get(f"/league/{league_id}/rosters") or [] for p in r.get("taxi") or []}


def load_league(league_id: str, week: int, pool=None) -> League:
    lg = _get(f"/league/{league_id}")
    rosters = _get(f"/league/{league_id}/rosters")
    users = {u["user_id"]: u for u in _get(f"/league/{league_id}/users")}
    matchups = _get(f"/league/{league_id}/matchups/{week}") or []
    ids = id_map("sleeper_id", pool)
    by_name = NameMatcher(pool)
    slots =[SLOT_NAMES.get(x, x) for x in lg.get("roster_positions", []) if x not in ("BN", "IR", "TAXI")]

    teams = {}
    week_starters = {m["roster_id"]: m.get("starters") or [] for m in matchups}
    meta = players_meta()
    for r in rosters:
        rid = r["roster_id"]
        owner = users.get(r.get("owner_id"), {})
        name = (owner.get("metadata") or {}).get("team_name") or owner.get("display_name") or f"Team {rid}"
        starters = week_starters.get(rid) or r.get("starters") or []
        spots = []
        for i, pid in enumerate(starters):
            if pid and pid != "0":
                spots.append((pid, slots[i] if i < len(slots) else "FLEX", True))
        for pid in r.get("players") or []:
            if pid not in starters:
                slot = "IR" if pid in (r.get("reserve") or []) else "TAXI" if pid in (r.get("taxi") or []) else "BENCH"
                spots.append((pid, slot, False))
        roster = []
        for pid, slot, starter in spots:
            ref = player_ref(pid, meta, ids, by_name)
            roster.append(RosterSpot(pid, ref["name"], ref["position"], slot, starter, ref["gsis"]))
        teams[str(rid)] = LeagueTeam(str(rid), name, owner.get("display_name", ""), roster)

    pairs = {}
    for m in matchups:
        if m.get("matchup_id") is not None:
            pairs.setdefault(m["matchup_id"], []).append(str(m["roster_id"]))
    games = [tuple(v) for v in pairs.values() if len(v) == 2]
    size = sum(1 for x in lg.get("roster_positions", []) if x not in ("IR", "TAXI"))
    return League("sleeper", league_id, lg.get("name", league_id), int(lg.get("season", 0)),
                  translate_scoring(lg.get("scoring_settings", {})), teams, games, week, slots, size or None)


WAIVER_TYPES = {0: "rolling", 1: "reverse standings", 2: "FAAB"}


def waiver_info(league_id: str, week: int, ids: dict[str, str]) -> dict:
    """Waiver rules, each roster's FAAB left / waiver priority, and players still on waivers after a drop.
    `ids` maps sleeper id -> gsis id. Player keys in the result are gsis ids (or DST_<team>)."""
    lg = _get(f"/league/{league_id}")
    st = lg.get("settings") or {}
    budget = st.get("waiver_budget") or 0
    teams = {}
    for r in _get(f"/league/{league_id}/rosters"):
        rs = r.get("settings") or {}
        teams[str(r["roster_id"])] = {"faab_left": budget - (rs.get("waiver_budget_used") or 0) if budget else None,
                                      "priority": rs.get("waiver_position")}
    clear_ms = (st.get("waiver_clear_days") or 0) * 86_400_000
    on_waivers = {}
    for leg in {max(week - 1, 1), week}:
        for tx in _get(f"/league/{league_id}/transactions/{leg}") or []:
            if tx.get("status") != "complete":
                continue
            for pid in tx.get("drops") or {}:
                until = tx["created"] + clear_ms
                key = f"DST_{nfl_team(pid)}" if pid.isalpha() else ids.get(pid)
                if key and until > on_waivers.get(key, 0):
                    on_waivers[key] = until
    now = time.time() * 1000
    return {"type": WAIVER_TYPES.get(st.get("waiver_type"), "unknown"), "budget": budget or None, "teams": teams,
            "min_bid": int(st.get("waiver_bid_min") or 0),
            "league_type": {0: "redraft", 1: "keeper", 2: "dynasty"}.get(st.get("type"), "redraft"),
            "on_waivers": {k: v for k, v in on_waivers.items() if v > now}}


def waiver_bids(league_id: str, week: int, ids: dict[str, str]) -> list[dict]:
    """FAAB claims this season, weeks 1..`week`: {week, player_id (gsis / DST_<team>), team_id, bid, status},
    status "complete" (won) or "failed" (lost or invalid)."""
    weeks = list(range(1, max(week, 1) + 1))
    with ThreadPoolExecutor(max_workers=8) as ex:
        txs = list(ex.map(lambda w: (w, _get(f"/league/{league_id}/transactions/{w}") or []), weeks))
    out = []
    for w, rows in txs:
        for tx in rows:
            if tx.get("type") != "waiver" or tx.get("status") not in ("complete", "failed"):
                continue
            bid = (tx.get("settings") or {}).get("waiver_bid")
            for pid, rid in (tx.get("adds") or {}).items():
                key = f"DST_{nfl_team(pid)}" if pid.isalpha() else ids.get(pid)
                out.append({"week": w, "player_id": key, "sleeper_id": pid, "team_id": str(rid),
                            "bid": None if bid is None else float(bid), "status": tx["status"]})
    return out


def week_matchups(league_id: str, week: int) -> list[dict]:
    """One week's matchups: each roster's players, starters, points per player and total (ffproj.history)."""
    return _get(f"/league/{league_id}/matchups/{week}") or []


def week_transactions(league_id: str, week: int) -> list[dict]:
    """One transaction week (Sleeper "leg"): waiver claims, free-agent adds, drops, trades. Leg w's waivers run
    after week w's games; ffproj.history.effective_week says when each one counts."""
    return _get(f"/league/{league_id}/transactions/{week}") or []


def trending_adds(ids: dict[str, str], hours: int = 24, limit: int = 200) -> dict[str, int]:
    """Sleeper-wide adds over the last `hours` (a free 'who is everyone grabbing' signal). gsis id -> adds."""
    out = {}
    for t in _get(f"/players/nfl/trending/add?lookback_hours={hours}&limit={limit}") or []:
        pid = t["player_id"]
        key = f"DST_{nfl_team(pid)}" if pid.isalpha() else ids.get(pid)
        if key:
            out[key] = out.get(key, 0) + int(t["count"])
    return out


def playoff_rounds(start: int, n_teams: int, round_type: int) -> list[list[int]]:
    """Sleeper playoff_round_type: 0 = one week per round, 1 = two-week championship, 2 = two weeks per round."""
    n_rounds = max(1, (max(n_teams, 2) - 1).bit_length())
    out, w = [], start
    for r in range(n_rounds):
        length = 2 if round_type == 2 or (round_type == 1 and r == n_rounds - 1) else 1
        out.append(list(range(w, w + length)))
        w += length
    return out


def season_info(league_id: str, week: int) -> SeasonInfo:
    """Results for weeks before `week`, the schedule from `week` to the end of the regular season."""
    lg = _get(f"/league/{league_id}")
    st = lg.get("settings") or {}
    start = int(st.get("playoff_week_start") or 15)
    n_po = int(st.get("playoff_teams") or 0)
    meta = players_meta()

    def pos(pid):
        p = (meta.get(pid) or {}).get("position") or "?"
        return "DST" if pid.isalpha() else POS_MAP.get(p, p)
    info = SeasonInfo(reg_season_end=start - 1, playoff_teams=n_po,
                      playoff_rounds=playoff_rounds(start, n_po, int(st.get("playoff_round_type") or 0)),
                      median_game=bool(st.get("league_average_match")),
                      seeding="points" if st.get("playoff_seed_type") == 1 else "record")
    if st.get("divisions"):
        info.divisions = {str(r["roster_id"]): int((r.get("settings") or {}).get("division") or 0)
                          for r in _get(f"/league/{league_id}/rosters")}
    weeks = list(range(int(st.get("start_week") or 1), start))
    with ThreadPoolExecutor(max_workers=8) as ex:
        by_week = dict(zip(weeks, ex.map(lambda w: _get(f"/league/{league_id}/matchups/{w}") or [], weeks)))
    for w in weeks:
        ms = by_week[w]
        pairs = {}
        for m in ms:
            if m.get("matchup_id") is not None:
                pairs.setdefault(m["matchup_id"], []).append(str(m["roster_id"]))
        opp = {a: b for v in pairs.values() if len(v) == 2 for a, b in (v, v[::-1])}
        if w < week:
            info.week_points[w] = {}
            for m in ms:
                rid = str(m["roster_id"])
                info.results.append({"week": w, "team_id": rid, "opp_id": opp.get(rid),
                                     "points": float(m.get("custom_points") or m.get("points") or 0.0)})
                pp = m.get("players_points") or {}
                info.week_points[w][rid] = [(pos(pid), float(pp.get(pid) or 0.0)) for pid in m.get("players") or []]
        else:
            info.schedule[w] = [tuple(v) for v in pairs.values() if len(v) == 2]
    return info
