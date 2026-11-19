"""Injury timetables and availability for the rest of the season.

For every player we need P(he is unavailable) in each remaining week. Sources, most specific first:

1. Reported timetable (ESPN injury feed, beat-writer comments): "season-ending" / "out for the season" -> out
   for good; "expected to miss 4-6 weeks" -> back uniformly between 4 and 6 weeks after the report (+1 week of
   slippage). ESPN's return date also flags season-ending injuries (a date after the fantasy season).
2. Designation. IR-R / PUP-R / NFI-R (designated to return: the 21-day practice window is open) -> back within
   3 games (RETURN_WINDOW). Plain IR -> at least IR_MIN_GAMES missed in total before the history curve applies.
3. History (scripts/injury_model.py): return curves by status (Out vs IR) and body part, conditioned on the
   games already missed. On held-out 2024-25 injuries these beat the old rule (IR = gone for the season,
   Out = back next game): Brier 0.155 vs 0.227.

Healthy players can get hurt: each week a fantasy-relevant player misses the next game with a new injury at
a position rate of about 4-5% (QB lowest, RB highest), and a new injury's length follows the "new" curve.

Two uses:
  * projections (state.projections): `out_through(...)` gives each injured player's most likely last missed
    week, so the projection sits him (and gives his volume to teammates) until then;
  * the season simulation (`Availability.draw`): availability is drawn per simulated season, so a player
    can come back early or late and healthy players get hurt; each simulated week the team starts its best
    available players (season.week_scores).
Questionable players (play_prob): nflverse history gives P(he plays) by report status x last practice x
position (scripts/play_model.py, artifacts/play_model.json). It enters this week's projections as an expected
value (live.project_week: proj = P(play) x proj if he plays) and the matchup simulations as a coin flip
(variance.simulate: he scores 0 in the other draws). Doubtful stays "out" (history: 0 of 43 played).
Known simplification: a random new injury in the simulation does not move volume to his backup (only known
injuries do, through the projections).
"""
from __future__ import annotations

import json
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import requests

from .config import ARTIFACT_DIR, CACHE_DIR

ESPN_INJURIES = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/injuries"
BASE_FEED_TTL = 15 * 60      # seconds
LIVE_FEED_TTL = 4 * 60       # seconds, from WINDOW_LEAD before each kickoff through kickoff (inactives come out ~90 min before)
WINDOW_LEAD = timedelta(minutes=90)
ET = ZoneInfo("America/New_York")


class _FeedTTL(float):
    """The feed's cache age limit: BASE_FEED_TTL, or LIVE_FEED_TTL inside a kickoff window (see set_windows).
    A float whose comparisons look at the clock, so every `age < injuries.FEED_TTL` check in the app (the feed
    cache, api.state's availability cache) speeds up around kickoffs without each caller knowing about windows."""

    def _now(self) -> float:
        return float(LIVE_FEED_TTL if in_window() else BASE_FEED_TTL)

    def __lt__(self, o): return self._now() < o
    def __le__(self, o): return self._now() <= o
    def __gt__(self, o): return self._now() > o
    def __ge__(self, o): return self._now() >= o
    def __float__(self): return self._now()
    def __int__(self): return int(self._now())


_windows: list[tuple[datetime, datetime]] = []
_win_lock = threading.Lock()


def set_windows(kicks) -> None:
    """Kickoff times (UTC) of this week's games -> the windows [kickoff - 90 min, kickoff] in which the ESPN feed
    is refreshed every ~4 minutes (game-day inactives). Called by the alert job on every check."""
    with _win_lock:
        _windows[:] = sorted({(k - WINDOW_LEAD, k) for k in kicks})


def in_window(now: datetime | None = None) -> bool:
    now = now or datetime.now(timezone.utc)
    with _win_lock:
        return any(a <= now <= b for a, b in _windows)


def seconds_to_next_window(now: datetime | None = None) -> float | None:
    """Seconds until the next kickoff window opens (0 inside one); None when none is left this week."""
    now = now or datetime.now(timezone.utc)
    with _win_lock:
        ahead = [max((a - now).total_seconds(), 0.0) for a, b in _windows if b >= now]
    return min(ahead) if ahead else None


FEED_TTL = _FeedTTL(BASE_FEED_TTL)
IR_MIN_GAMES = 4             # NFL rule since 2022: at least 4 games on injured reserve
RETURN_WINDOW = [0.45, 0.80, 1.0]  # designated to return: P(back by 1st, 2nd, 3rd game from now)
SLIP = 1                     # weeks of slippage added to a reported "X-Y weeks" range
OUT_NOW = {"OUT", "IR", "IR-R", "PUP", "PUP-R", "NFI", "NFI-R", "INACTIVE", "DOUBTFUL", "SUSPENSION", "RESERVE-SUS"}
DESIGNATED = {"IR-R", "PUP-R", "NFI-R"}
WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
         "ten": 10, "twelve": 12, "a": 1, "several": 3, "multiple": 3, "a few": 2, "a couple": 2, "a couple of": 2}
NUM = r"(\d+|one|two|three|four|five|six|seven|eight|nine|ten|twelve)"
RANGE_RE = re.compile(NUM + r"\s*(?:-|to|or)\s*" + NUM + r"\s*weeks", re.I)
SINGLE_RE = re.compile(r"(?:miss|sideline\w*|out|shelve\w*|absence of|recovery (?:time )?of)\D{0,25}?"
                       r"(\d+|one|two|three|four|five|six|seven|eight|nine|ten|twelve|several|multiple|a few|a couple(?: of)?)"
                       r"\s*(?:more |additional |extra )?weeks", re.I)
TEAR_RE = re.compile(r"\bacl\b|achilles", re.I)  # in a body-part detail: a season-ending tear
SEASON_RE = re.compile(r"season-ending|out for the (?:rest of the |remainder of the )?season|remainder of the season|"
                       r"rest of the season|won't play again this season|miss the rest of|torn (?:his )?(?:acl|achilles)",
                       re.I)
BODY = [("hamstring", r"hamstring"), ("soft_tissue", r"calf|groin|quad|thigh|pectoral|achilles"),
        ("ankle", r"ankle"), ("knee", r"knee|acl|mcl|meniscus"), ("foot", r"foot|toe|heel"),
        ("concussion", r"concussion|head"),
        ("upper", r"shoulder|elbow|wrist|hand|finger|thumb|arm|forearm|collarbone|clavicle"),
        ("core", r"back|rib|chest|abdom|oblique|hip|neck|spine"), ("illness", r"illness|covid|personal|not injury")]


def body_group(text) -> str:
    t = str(text or "").lower()
    for name, pat in BODY:
        if re.search(pat, t):
            return name
    return "other"


def load_model() -> dict:
    path = ARTIFACT_DIR / "injury_model.json"
    return json.loads(path.read_text()) if path.exists() else {}


# ---------------------------------------------------------------------------- the ESPN feed

ROSTERED_FILE = "rostered_espn_ids.json"


def espn_id_of(entry: dict) -> str | None:
    for link in (entry.get("athlete") or {}).get("links", []):
        m = re.search(r"/id/(\d+)", link.get("href", ""))
        if m:
            return m.group(1)
    return None


def set_rostered(espn_ids) -> None:
    """Remember which players (ESPN ids) sit on the user's rosters, so the feed cache keeps their entries even
    while ESPN lists them as Active (their practice notes). Written by the alert job; a new id forces a refetch."""
    path = CACHE_DIR / ROSTERED_FILE
    ids = sorted({str(int(float(i))) for i in espn_ids if i is not None and str(i) not in ("", "nan")})
    try:
        if json.loads(path.read_text(encoding="utf-8")) == ids:
            return
    except (OSError, ValueError):
        pass
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(ids), encoding="utf-8")


def rostered_ids() -> set[str]:
    try:
        return set(json.loads((CACHE_DIR / ROSTERED_FILE).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return set()


def _slim(e: dict) -> dict:
    """An entry cut to the fields parse_feed reads: the athlete's many link objects shrink to the one with his id."""
    a = e.get("athlete") or {}
    links = [{"href": l["href"]} for l in a.get("links", []) if "/id/" in l.get("href", "")][:1]
    return {"status": e.get("status"), "date": e.get("date"), "shortComment": e.get("shortComment"),
            "longComment": e.get("longComment"), "details": e.get("details"),
            "athlete": {"displayName": a.get("displayName"), "position": {"abbreviation": (a.get("position") or {}).get("abbreviation")},
                        "links": links}}


def filter_payload(d: dict, keep: set[str]) -> dict:
    """The ESPN payload cut to what the app uses: every entry that is not Active (Out, Questionable, Doubtful,
    IR, ...) or carries a game designation, plus the entries of players in `keep` (ESPN ids). The full payload is ~8.8 MB, of which ~70% are
    Active players with game recaps."""
    teams = []
    for t in d.get("injuries", []):
        kept = [i for i in t.get("injuries", []) if i.get("status") != "Active" or espn_id_of(i) in keep
                or ((i.get("details") or {}).get("fantasyStatus") or {}).get("abbreviation")]
        if kept:
            teams.append({"displayName": t.get("displayName"), "injuries": [_slim(i) for i in kept]})
    return {"timestamp": d.get("timestamp"), "season": d.get("season"), "injuries": teams}


def _read_feed_cache(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def fetch_feed(max_age: float = FEED_TTL) -> list[dict]:
    """Raw ESPN injury entries (all teams), cached on disk for `max_age` seconds. Only the filtered payload is
    cached and served (filter_payload); a roster change that adds players the cache dropped forces a refetch."""
    path = CACHE_DIR / "espn_injuries.json"
    keep = rostered_ids()
    d = _read_feed_cache(path) if path.exists() and time.time() - path.stat().st_mtime < max_age else None
    if d is not None and ("fetched_at" not in d or not keep <= set(d.get("rostered", []))):
        d = None   # an older, unfiltered cache file, or one that dropped a player who is now rostered
    if d is None:
        r = requests.get(ESPN_INJURIES, timeout=30)
        r.raise_for_status()
        d = filter_payload(r.json(), keep) | {"rostered": sorted(keep), "fetched_at": time.time()}
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(d), encoding="utf-8")
    return [i | {"_team": t.get("displayName")} for t in d.get("injuries", []) for i in t.get("injuries", [])]


def feed_updated_at() -> str | None:
    """When the cached ESPN feed was fetched (ISO, UTC), or None if there is no cache."""
    path = CACHE_DIR / "espn_injuries.json"
    if not path.exists():
        return None
    d = _read_feed_cache(path) or {}
    t = d.get("fetched_at") or path.stat().st_mtime
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


def parse_feed(entries: list[dict], ids: pd.DataFrame | None = None) -> pd.DataFrame:
    """One row per player: ESPN id (and nflverse id when `ids` maps it), status, designation, body part,
    detail, return date, report date, comment and any timetable read from the comment."""
    rows = []
    for e in entries:
        a, det = e.get("athlete", {}), e.get("details") or {}
        espn_id = espn_id_of(e)
        text = f"{e.get('shortComment') or ''} {e.get('longComment') or ''}"
        rows.append({"espn_id": espn_id, "name": a.get("displayName"), "position": (a.get("position") or {}).get("abbreviation"),
                     "status": e.get("status"), "designation": ((det.get("fantasyStatus") or {}).get("abbreviation") or "").upper(),
                     "body": det.get("type"), "detail": det.get("detail"), "return_date": det.get("returnDate"),
                     "date": e.get("date"), "comment": (e.get("shortComment") or "").strip(),
                     "long_comment": (e.get("longComment") or "").strip(),
                     **timetable_from_text(text)})
    df = pd.DataFrame(rows)
    if ids is not None and len(df):
        m = ids.dropna(subset=["espn_id", "gsis_id"]).assign(espn_id=lambda d: d.espn_id.astype(str).str.replace(r"\.0$", "", regex=True))
        df = df.merge(m[["espn_id", "gsis_id"]].drop_duplicates("espn_id"), on="espn_id", how="left")
        df = df.rename(columns={"gsis_id": "player_id"})
    return df


def _num(s: str) -> int:
    s = s.lower()
    return int(s) if s.isdigit() else WORDS.get(s, 3)


def timetable_from_text(text: str) -> dict:
    """{"season_out": bool, "weeks_lo": int|None, "weeks_hi": int|None} from a news comment."""
    out = {"season_out": bool(SEASON_RE.search(text or "")), "weeks_lo": None, "weeks_hi": None}
    m = RANGE_RE.search(text or "")
    if m:
        lo, hi = sorted((_num(m.group(1)), _num(m.group(2))))
        out["weeks_lo"], out["weeks_hi"] = lo, hi
        return out
    m = SINGLE_RE.search(text or "")
    if m:
        n = _num(m.group(1))
        out["weeks_lo"], out["weeks_hi"] = n, n
    return out


# ---------------------------------------------------------------------------- per-player outlook

def _curve(model: dict, status: str, body: str) -> np.ndarray:
    c = model.get("curves", {})
    return np.array(c.get(f"{status}:{body}", c.get(status, c.get("new", [1.0] * 19))), float)


def out_probs(row: dict, games_missed: int, n_games: int, model: dict, season_end: datetime | None = None,
              now: datetime | None = None) -> tuple[np.ndarray, str]:
    """P(unavailable) for this player's next `n_games` team games (index 0 = this week's game) and the
    source used ("season", "reported", "designated", "ir_min", "history")."""
    now = now or datetime.now(timezone.utc)
    designation = (row.get("designation") or "").upper()
    # Only a player who is ruled out or on a reserve list has an absence to time. ESPN also lists healthy and
    # questionable players with news notes ("will start for the rest of the season") and placeholder return
    # dates; reading those as timetables marked healthy starters out for the year.
    if designation not in OUT_NOW and designation not in DESIGNATED:
        return np.zeros(n_games), "healthy"
    rd = pd.to_datetime(row.get("return_date"), utc=True, errors="coerce")
    torn = bool(TEAR_RE.search(f"{row.get('body') or ''} {row.get('detail') or ''}"))
    if bool(row.get("season_out")) or torn or (season_end is not None and pd.notna(rd) and rd > season_end):
        return np.ones(n_games), "season"
    if pd.notna(row.get("weeks_lo")):
        when = pd.to_datetime(row.get("date"), utc=True, errors="coerce")
        elapsed = 0 if pd.isna(when) else max(int((now - when).days // 7), 0)
        lo = max(int(row["weeks_lo"]) - elapsed, 0)
        hi = max(int(row["weeks_hi"]) - elapsed, lo) + SLIP
        g = np.arange(n_games)
        # back uniformly in games lo .. hi (out for every game before lo)
        p = np.clip((hi - g) / max(hi - lo + 1, 1), 0.0, 1.0)
        p[g < lo] = 1.0
        if designation in OUT_NOW and n_games:
            p[0] = 1.0
        return p, "reported"
    if designation in DESIGNATED:
        back = np.array(RETURN_WINDOW + [1.0] * max(n_games - len(RETURN_WINDOW), 0))[:n_games]
        p = 1.0 - np.concatenate([[0.0], back[:-1]]) if n_games else np.zeros(0)
        return np.clip(p, 0, 1), "designated"
    if designation not in OUT_NOW:
        return np.zeros(n_games), "healthy"
    status = "IR" if designation.startswith(("IR", "PUP", "NFI")) else "Out"
    S = _curve(model, status, body_group(row.get("body")))
    k0 = min(games_missed, len(S) - 1)
    # Out for this week's game (spell game k0+1); P(out for game k0+1+i) = S(k0+i) / S(k0).
    idx = np.minimum(k0 + np.arange(n_games), len(S) - 1)
    p = S[idx] / max(S[k0], 1e-9)
    src = "history"
    if status == "IR":
        must = max(IR_MIN_GAMES - games_missed, 0)
        p[:must] = 1.0
        src = "ir_min" if must else src
    return np.clip(p, 0, 1), src


def games_missed(player_id: str, team: str | None, season: int, week: int, stats: pd.DataFrame,
                 sched: dict) -> int:
    """Team games in a row this player has missed up to (not including) `week`."""
    weeks = [w for w in sched.get(team, []) if w < week]
    played = set(stats.week[stats.player_id == player_id]) if len(stats) else set()
    k = 0
    for w in reversed(weeks):
        if w in played:
            break
        k += 1
    return k


class Availability:
    """P(unavailable) per player per remaining week, and correlated-in-time draws for the season sim."""

    def __init__(self, weeks: list[int], p_out: dict[str, np.ndarray], hazard: dict[str, float],
                 new_curve: np.ndarray, position: dict[str, str], sources: dict[str, str] | None = None,
                 info: dict[str, dict] | None = None):
        self.weeks = list(weeks)
        self.p_out = p_out                  # player_id -> (len(weeks),) known-injury outlook
        self.hazard = hazard
        self.new_curve = np.asarray(new_curve, float)
        self.position = position
        self.sources = sources or {}
        self.info = info or {}

    def healthy_curve(self, position: str, n_weeks: int) -> np.ndarray:
        """P(no new-injury absence) in each week for a player healthy now (index 0 = this week = 1)."""
        h = self.hazard.get(position, 0.0)
        S = self.new_curve
        newout = np.zeros(n_weeks)
        for s in range(1, n_weeks):
            newout[s:] += h * S[np.minimum(np.arange(n_weeks - s), len(S) - 1)]
        return np.clip(1.0 - newout, 0.0, 1.0)

    def live_status(self, since=None) -> dict[str, str]:
        """{player_id: label} for players the live reports (ESPN, else Sleeper) rule out of this week's game:
        game-day inactives and late downgrades that nflverse's Friday injury report never picks up. An inactive
        ruling is for one game: one reported before `since` (the end of last week's games) is ignored."""
        since = pd.to_datetime(since, utc=True) if since is not None else None
        res = {}
        for pid, d in self.info.items():
            des = (d.get("designation") or "").upper()
            if des not in OUT_NOW and des not in DESIGNATED:
                continue
            when = pd.to_datetime(d.get("date"), utc=True, errors="coerce")
            if des == "INACTIVE" and since is not None and pd.notna(when) and when < since:
                continue
            res[pid] = ("Doubtful" if des == "DOUBTFUL" else "Inactive" if des == "INACTIVE"
                        else "IR" if des.startswith(("IR", "PUP", "NFI")) else "Out")
        return res

    def out_through(self, threshold: float = 0.5) -> dict[str, int]:
        """Last NFL week each known-injured player is more likely out than not, counting from this week
        (99 = the rest of the season). Used to sit him in projections and give his volume to teammates."""
        res = {}
        for pid, p in self.p_out.items():
            if not len(p) or p[0] < threshold:
                continue
            n = int(np.argmax(np.asarray(p) < threshold)) if (np.asarray(p) < threshold).any() else len(p)
            res[pid] = 99 if n == len(p) else self.weeks[n - 1]
        return res

    def draw(self, player_ids: list[str], has_game: np.ndarray, n_sims: int, seed: int = 0) -> np.ndarray:
        """(n_sims, players, weeks) bool available. Week 0 is this week (known statuses only). `has_game`:
        (players, weeks) whether his team plays that week (byes do not count down an absence)."""
        rng = np.random.default_rng(seed + 7919)
        n, W = len(player_ids), len(self.weeks)
        avail = np.ones((n_sims, n, W), bool)
        if n == 0 or W == 0:
            return avail
        # Known injuries: a return week per simulated season, from the outlook (non-increasing in time).
        for i, pid in enumerate(player_ids):
            p = self.p_out.get(pid)
            if p is None:
                continue
            p = np.minimum.accumulate(np.asarray(p, float))  # P(still out) can only fall
            u = rng.random(n_sims)
            avail[:, i, :] = u[:, None] >= p[None, :]
        # New injuries from week 1 on.
        haz = np.array([self.hazard.get(self.position.get(pid, ""), 0.0) for pid in player_ids])
        S = self.new_curve
        remaining = np.zeros((n_sims, n), int)
        for j in range(1, W):
            hit = (remaining == 0) & avail[:, :, j - 1] & has_game[None, :, j] & (rng.random((n_sims, n)) < haz[None, :])
            if hit.any():
                u = rng.random(hit.sum())
                # length L >= 1 with P(L > k) = S(k): L = 1 + #{k >= 1: S(k) > u}
                L = 1 + (S[None, 1:] > u[:, None]).sum(axis=1)
                remaining[hit] = L
            out = remaining > 0
            avail[:, :, j] &= ~out
            remaining = np.where(out & has_game[None, :, j], remaining - 1, remaining)
        return avail


def build(season: int, week: int, weeks: list[int], players_pool: pd.DataFrame, stats: pd.DataFrame,
          games: pd.DataFrame, ids: pd.DataFrame, feed: list[dict] | None = None,
          now: datetime | None = None, sleeper: dict | None = None) -> Availability:
    """Availability for every player in `players_pool` (player_id, position, team) over `weeks`."""
    model = load_model()
    hazard = model.get("hazard", {})
    new_curve = np.array(model.get("curves", {}).get("new", [1.0] + [0.0] * 18), float)
    g = games[(games.season == season) & (games.game_type == "REG")]
    sched = {}
    for side in ("home_team", "away_team"):
        for t, w in zip(g[side], g.week):
            sched.setdefault(t, []).append(int(w))
    sched = {t: sorted(ws) for t, ws in sched.items()}
    season_end = pd.Timestamp(f"{season + 1}-01-10", tz="UTC")
    try:
        feed = fetch_feed() if feed is None else feed
    except Exception:
        feed = []
    rep = parse_feed(feed, ids)
    rep = rep[rep.player_id.notna()].drop_duplicates("player_id", keep="first") if len(rep) else rep
    pos = dict(zip(players_pool.player_id, players_pool.position))
    team = dict(zip(players_pool.player_id, players_pool.team))
    # Players ESPN does not list (or we cannot map): fall back on the app's own status (nflverse roster status
    # and injury report), e.g. IR players whose ESPN id is missing from the id map.
    known = set(rep.player_id) if len(rep) else set()
    fallback = {"IR": "IR", "Out": "OUT", "Doubtful": "DOUBTFUL", "Inactive": "INACTIVE", "PUP": "PUP",
                "Sus": "SUSPENSION"}
    # Sleeper rarely carries the nflverse id; the player pool has each player's Sleeper id.
    sid = {}
    if "sleeper_id" in players_pool:
        for pid, x in zip(players_pool.player_id, players_pool.sleeper_id):
            if pd.notna(x):
                sid[pid] = str(int(float(x))) if str(x).replace(".0", "").isdigit() else str(x)
    sl = {pid: (sleeper or {}).get(k) for pid, k in sid.items() if ((sleeper or {}).get(k) or {}).get("injury_status")}
    extra = []
    for pid, inj in zip(players_pool.player_id, players_pool.get("injury", pd.Series([""] * len(players_pool)))):
        if pid in known:
            continue
        v = sl.get(pid, {})
        status = v.get("injury_status") or inj
        if status not in fallback:
            continue
        text = f"{v.get('injury_body_part') or ''} {v.get('injury_notes') or ''}"
        extra.append({"player_id": pid, "designation": fallback[status], "body": v.get("injury_body_part"),
                      "detail": v.get("injury_notes"), "comment": text.strip(), "status": status,
                      **timetable_from_text(text)})
    if extra:
        rep = pd.concat([rep, pd.DataFrame(extra)], ignore_index=True)
    # ESPN rows without a body part / detail: take Sleeper's ("Knee - ACL", "Surgery").
    if len(rep):
        sb = rep.player_id.map(lambda x: (sl.get(x) or {}).get("injury_body_part"))
        sn = rep.player_id.map(lambda x: (sl.get(x) or {}).get("injury_notes"))
        rep["detail"] = rep.get("detail", pd.Series([None] * len(rep))).astype(object)
        rep["detail"] = rep.detail.where(rep.detail.notna() & (rep.detail.astype(str) != "Not Specified"), sn)
        rep["detail"] = [" ".join(str(x) for x in (d, b) if isinstance(x, str) and x) or None
                         for d, b in zip(rep.detail, sb)]
        rep["body"] = rep.body.where(rep.body.notna(), sb)
    st = stats[(stats.season == season)] if len(stats) else stats
    p_out, sources, info = {}, {}, {}
    for r in rep.to_dict("records"):
        pid = r["player_id"]
        if pid not in pos:
            continue
        tw = sched.get(team.get(pid), [])
        # map remaining NFL weeks to his team's game index (byes do not count)
        idx, k = [], -1
        for w in weeks:
            if w in tw:
                k += 1
            idx.append(max(k, 0))
        n_games = (k + 1) if k >= 0 else 0
        missed = games_missed(pid, team.get(pid), season, week, st, sched)
        p, src = out_probs(r, missed, max(n_games, 1), model, season_end, now)
        if src == "healthy":
            continue
        per_week = np.array([p[min(i, len(p) - 1)] for i in idx])
        # a bye week: nothing to miss, but carry the outlook so the curve stays monotone
        p_out[pid], sources[pid] = per_week, src
        info[pid] = {"designation": r.get("designation"), "body": r.get("body"), "detail": r.get("detail"),
                     "games_missed": missed, "source": src, "comment": r.get("comment"), "date": r.get("date"),
                     "weeks_lo": r.get("weeks_lo"), "weeks_hi": r.get("weeks_hi")}
    return Availability(weeks, p_out, hazard, new_curve, pos, sources, info)


def expected_projs(projs: dict[int, pd.DataFrame], avail: Availability | None) -> dict[int, pd.DataFrame]:
    """Projections priced for known injuries and QB changes, for player values. In each week after this one:
    a known-injured player is worth P(back) x his healthy projection (weeks he is projected to sit use his first
    week back), and players on a team whose primary QB may miss the week mix the projections with and without
    him (simcore.expected_points), so a backup QB carries his share of starts. Other healthy players are
    unchanged: the average chance of missing time is already in their projections."""
    from .simcore import expected_points

    weeks = sorted(projs)
    if avail is None or len(weeks) < 2:
        return projs
    flips = any("qb1" in projs[w] and projs[w].qb1.notna().any() for w in weeks[1:])
    if not avail.p_out and not flips:
        return projs
    frames = {w: projs[w].drop_duplicates("player_id").set_index("player_id") for w in weeks}
    ids = sorted(set().union(*[set(frames[w].index) for w in weeks[1:]]))
    idx = {p_: i for i, p_ in enumerate(ids)}
    n, W = len(ids), len(weeks)
    healthy = np.zeros((n, W))
    alt = np.zeros((n, W))
    game = np.zeros((n, W), bool)
    qbr = np.full((n, W), -1, int)
    qb_in = np.ones((n, W), bool)
    pos = pd.Series("", index=ids, dtype=object)
    for j, w in enumerate(weeks):
        f = frames[w].reindex(ids)
        healthy[:, j] = f.proj.fillna(0.0).to_numpy()
        game[:, j] = f.game_id.notna().to_numpy()
        alt[:, j] = healthy[:, j]
        if j and "qb1" in f:
            flip = f.qb1.notna().to_numpy()
            alt[:, j] = np.where(flip, f.proj_alt.fillna(0.0).to_numpy(), healthy[:, j])
            qbr[:, j] = np.where(flip, [idx.get(q, -1) if isinstance(q, str) else -1 for q in f.qb1], -1)
            qb_in[:, j] = np.where(flip, f.qb1_starts.fillna(True).astype(bool).to_numpy(), True)
        pos = pos.where(pos != "", f.position.fillna(""))
    p_back = np.ones((n, W))
    for pid, p in avail.p_out.items():
        i = idx.get(pid)
        if i is None:
            continue
        p = np.asarray(p, float)
        p_back[i, 1:] = 1.0 - np.array([p[j] if j < len(p) else p[-1] for j in range(1, W)])
        nxt = 0.0
        for j in range(W - 1, 0, -1):
            if healthy[i, j] > 0:
                nxt = healthy[i, j]
            elif game[i, j]:
                healthy[i, j] = nxt
    curves = {p_: avail.healthy_curve(p_, W) for p_ in set(pos)}
    q = np.stack([curves[p_] for p_ in pos])
    exp = expected_points(healthy, alt, qbr, qb_in, p_back, q)
    out = {weeks[0]: projs[weeks[0]]}
    for j, w in enumerate(weeks[1:], start=1):
        d = projs[w].copy()
        rows = d.player_id.map(idx)
        d["proj"] = np.where(rows.notna(), exp[rows.fillna(0).astype(int).to_numpy(), j], d.proj)
        out[w] = d
    return out


# ---------------------------------------------------------------------------- chance to play (Questionable)

PRACTICE_SHORT = {"Did Not Participate In Practice": "DNP", "Limited Participation in Practice": "Limited",
                  "Full Participation in Practice": "Full"}
_play_cache: dict = {}


def load_play_model() -> dict:
    """artifacts/play_model.json (scripts/play_model.py); {} when missing, which turns the feature off."""
    path = ARTIFACT_DIR / "play_model.json"
    if not path.exists():
        return {}
    m = path.stat().st_mtime
    if _play_cache.get("mtime") != m:
        _play_cache.update(mtime=m, model=json.loads(path.read_text(encoding="utf-8")))
    return _play_cache["model"]


def practice_short(status) -> str | None:
    """nflverse's practice_status -> "DNP" / "Limited" / "Full" (None when unknown)."""
    return PRACTICE_SHORT.get(status) if isinstance(status, str) else None


def play_prob(status: str | None, practice: str | None, position: str | None, model: dict | None = None) -> float | None:
    """P(he plays this week's game) from his report status, last practice (DNP / Limited / Full) and position,
    as fitted on nflverse history. Questionable and Doubtful only; Out-type statuses are 0. None when the
    status carries no information or there is no fitted model: callers treat None as "no change"."""
    model = load_play_model() if model is None else model
    s = str(status or "")
    if s.upper() in OUT_NOW and s.upper() != "DOUBTFUL":
        return 0.0
    s = s.title() if s.upper() in ("QUESTIONABLE", "DOUBTFUL") else s
    if s not in ("Questionable", "Doubtful") or not model:
        return None
    for key, tab in ((f"{s}|{practice}|{position}", "cells"), (f"{s}|{position}", "pos_status"),
                     (f"{s}|{practice}", "status_practice"), (s, "status")):
        hit = model.get(tab, {}).get(key)
        if hit:
            return float(hit[0])
    return None


# ---------------------------------------------------------------------------- practice participation

DAYS = {"monday": "Mon", "tuesday": "Tue", "wednesday": "Wed", "thursday": "Thu", "friday": "Fri", "saturday": "Sat"}
DAY_ORDER = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
DAY_RE = re.compile(r"\b(monday|tuesday|wednesday|thursday|friday|saturday)", re.I)
CLAUSE_RE = re.compile(r"[.;]| but | while | then | before | after |, and ", re.I)
DNP_RE = re.compile(r"(?:did not|didn't|didn’t|does not|doesn't|not) (?:participate|practice)|held out|sat out|"
                    r"no practice|dnp|rest(?:ed)? (?:day|purposes)|out of (?:\w+ )?practice|missed", re.I)
LIMITED_RE = re.compile(r"limited|\bpartial", re.I)
FULL_RE = re.compile(r"\bfull(?:y)?\b", re.I)


def practice_from_text(text: str) -> dict[str, str]:
    """{"Wed": "DNP", "Thu": "Limited"} read from ESPN's news blurbs ("didn't participate in Wednesday's
    practice", "was limited on Thursday", "logged a full practice Friday"). Clause by clause, so
    "limited Wednesday but full Thursday" gives both. Misses are expected; the nflverse report fills the latest day."""
    out: dict[str, str] = {}
    for clause in CLAUSE_RE.split(text or ""):
        days = [DAYS[d.lower()] for d in DAY_RE.findall(clause)]
        if not days or not re.search(r"practice|participat|limited|full", clause, re.I):
            continue
        if DNP_RE.search(clause):
            st = "DNP"
        elif LIMITED_RE.search(clause):
            st = "Limited"
        elif FULL_RE.search(clause):
            st = "Full"
        else:
            continue
        for d in days:
            out[d] = st
    return out


def practice_line(days: dict[str, str]) -> str | None:
    """{"Wed": "DNP", "Thu": "Limited"} -> "DNP Wed · Limited Thu" (None when empty)."""
    parts = [f"{days[d]} {d}" for d in DAY_ORDER if d in days]
    return " · ".join(parts) if parts else None


def latest_practice_day(now: datetime | None = None) -> str | None:
    """The most recent practice day that has happened this game week, Wed..Fri (the week's report is built from
    Wednesday on; Saturday and Sunday still show Friday's). None Monday and Tuesday: no report yet."""
    wd = (now or datetime.now(timezone.utc)).astimezone(ET).weekday()   # Mon=0
    return {2: "Wed", 3: "Thu", 4: "Fri", 5: "Fri", 6: "Fri"}.get(wd)


PRACTICE_LOG = "practice_log.json"
_log_lock = threading.Lock()


def record_practice(season: int, week: int, latest: dict[str, str], now: datetime | None = None) -> dict:
    """Keep each day's practice status per player (nflverse only carries the latest day, so the Wed -> Thu -> Fri
    trend has to be saved as it arrives). `latest`: {gsis_id: "DNP"|"Limited"|"Full"} as of now. Returns the
    week's log {gsis_id: {"Wed": ...}}. A status is stamped with latest_practice_day(); if nflverse has not
    rebuilt yet it repeats the previous day's value until it does."""
    key, day = f"{season}-{week}", latest_practice_day(now)
    path = CACHE_DIR / PRACTICE_LOG
    with _log_lock:
        try:
            log = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            log = {}
        wk = log.setdefault(key, {})
        if day:
            changed = False
            for pid, st in latest.items():
                if st and wk.setdefault(pid, {}).get(day) != st:
                    wk[pid][day] = st
                    changed = True
            if changed:
                for old in [k for k in log if k != key][:-4]:   # keep a few past weeks
                    log.pop(old)
                CACHE_DIR.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(log), encoding="utf-8")
    return wk


# ---------------------------------------------------------------------------- the per-player injury block (API)

STATUS_WORDS = {"OUT": "Out", "QUESTIONABLE": "Questionable", "DOUBTFUL": "Doubtful", "IR": "Injured reserve",
                "IR-R": "Injured reserve (designated to return)", "PUP": "Physically unable to perform list",
                "PUP-R": "Physically unable to perform (designated to return)", "NFI": "Non-football injury list",
                "NFI-R": "Non-football injury list (designated to return)", "INACTIVE": "Inactive for the game",
                "SUSPENSION": "Suspended", "RESERVE-SUS": "Suspended", "RESERVE-EX": "Reserve list"}
REPORT_WORDS = {"Out": "Out", "Questionable": "Questionable", "Doubtful": "Doubtful"}


def player_blocks(pids, season: int, week: int, feed: pd.DataFrame | None, inj: pd.DataFrame | None,
                  now: datetime | None = None, model: dict | None = None, position: dict | None = None) -> dict[str, dict]:
    """{gsis_id: {status_label, detail, body_part, return_date, news, news_time, practice, p_play, source}} for
    the players that have a report. `feed`: parse_feed rows (ESPN, with player_id), `inj`: nflverse injuries
    for this week. ESPN outranks nflverse for the status and the news; the practice line merges ESPN blurbs
    (specific days), our own daily log and nflverse's latest status. Players with neither source are left out."""
    now = now or datetime.now(timezone.utc)
    position = position or {}
    espn = {}
    if feed is not None and len(feed) and "player_id" in feed:
        espn = {r["player_id"]: r for r in feed[feed.player_id.notna()].drop_duplicates("player_id").to_dict("records")}
    rep = {}
    if inj is not None and len(inj):
        rep = {r["gsis_id"]: r for r in inj.drop_duplicates("gsis_id", keep="last").to_dict("records")}
    latest = {pid: practice_short(r.get("practice_status")) for pid, r in rep.items()}
    log = record_practice(season, week, {p: v for p, v in latest.items() if v}, now)
    day = latest_practice_day(now)
    out = {}
    for pid in pids:
        e, r = espn.get(pid), rep.get(pid)
        if e is None and r is None:
            continue
        des = ((e or {}).get("designation") or "").upper()
        espn_status = str((e or {}).get("status") or "")
        report = (r or {}).get("report_status")
        report = report if isinstance(report, str) else None
        if des:
            label = STATUS_WORDS.get(des, espn_status or des.title())
        elif report in REPORT_WORDS:
            label = REPORT_WORDS[report]
        elif espn_status and espn_status != "Active":
            label = espn_status
        elif latest.get(pid):
            label = "Practice report only"
        else:
            continue
        days = dict(log.get(pid, {}))
        if day and latest.get(pid):
            days.setdefault(day, latest[pid])
        if e is not None:
            # Blurbs also look ahead ("expected to practice Friday"): keep only days that have happened.
            said = practice_from_text(f"{e.get('long_comment') or ''} {e.get('comment') or ''}")
            days |= {d: v for d, v in said.items() if day and DAY_ORDER.index(d) <= DAY_ORDER.index(day)}
        status_for_p = des or report
        last_practice = latest.get(pid) or (days[[d for d in DAY_ORDER if d in days][-1]] if days else None)
        p_play = play_prob(status_for_p, last_practice, position.get(pid) or (r or {}).get("position"), model)
        out_type = des in OUT_NOW or des in DESIGNATED
        rd = (e or {}).get("return_date") if out_type else None
        text = lambda x: x if isinstance(x, str) and x.strip() and x != "Not Specified" else None  # noqa: E731
        out[pid] = {
            "status_label": label,
            "detail": text((e or {}).get("detail")),
            "body_part": text((e or {}).get("body")) or text((r or {}).get("report_primary_injury"))
            or text((r or {}).get("practice_primary_injury")),
            "return_date": text(rd),
            "news": text((e or {}).get("comment")),
            "news_time": text((e or {}).get("date")),
            "practice": practice_line(days),
            "p_play": p_play,
            "source": "ESPN" if e is not None else "nflverse injury report",
        }
    return out
