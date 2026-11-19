"""NBA injury news: ESPN's injuries feed as the primary source, the official NBA report as the tie-breaker, Sleeper as
the fallback, plus a status log for calibration and a minutes cap read from news text.

Why: the model used to read injuries from Sleeper's /players/nba, cached for 24 hours (Sleeper asks for about one call
a day), so a player ruled out at 3 PM still looked healthy. ESPN's feed (site.api.espn.com .../basketball/nba/injuries,
the same family the football side already uses, ffproj/injuries.py) is current to the minute, carries the RotoWire-style
news blurb and a return date, and is keyed by ESPN athlete id, the id the NBA model already uses.

Precedence per player: official NBA report for tonight's game (only on game days, only before that game tips) > ESPN
feed > Sleeper `injury_status`. Each layer yields the same thing, a status dict (see `espn_status`) with:
    key         Sleeper's vocabulary (Out, IR, GTD, Questionable, Doubtful, Probable, Available ...), which is what
                ffproj.nba.data.injury_p_play understands, so the P(play) constants live in one place
    p_play, all_games   what injury_p_play says (all_games: out for every game this week, "major")
    label, detail, body_part, return_date, news, news_time, source   what the API shows (plain words, no codes)
    minutes_cap         {"cap", "games", "why"} read from the news text, or None

Refresh cadence (the background poller in ffproj.nba.pointsjob calls `poll`; GET handlers only read the disk cache and
fetch when it is older than the TTL): FEED_TTL (12 min) normally, NEAR_TTL (4 min) from 45 min before to 15 min after
any tipoff today. A failed fetch keeps serving the last good copy (flagged `stale`).

ESPN's `status` is coarse ("Out" / "Day-To-Day"); the finer tier for a Day-To-Day player is in the news sentence
("has been ruled out for...", "is listed as questionable"), so `blurb_kind` reads it, but only while the news is
fresh and only against the player's next game date (the return date says when he can play again).
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

import requests

from ..config import CACHE_DIR, ROOT
from . import calendar as cal
from . import data as D
from . import officialreport as O

FEED_URL = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/injuries"
FEED_TTL = 12 * 60               # seconds between fetches in normal times
NEAR_TTL = 4 * 60                # ... and close to a tipoff
NEAR_BEFORE = dt.timedelta(minutes=45)
NEAR_AFTER = dt.timedelta(minutes=15)
FRESH_NEWS = dt.timedelta(hours=30)      # a news sentence older than this does not describe the next game
LOG_HORIZON = dt.timedelta(hours=36)     # status log: only games this close
LOG_FILE = "nba_injury_log.jsonl"

LABELS = {"Out": "Out", "IR": "Out for the season", "Sus": "Suspended", "NA": "Not with the team",
          "PUP": "Physically unable to perform", "DNR": "Did not report", "COV": "COVID protocols",
          "GTD": "Game-time decision", "DTD": "Day-to-day", "Questionable": "Questionable", "Doubtful": "Doubtful",
          "Probable": "Probable", "Available": "Available"}
SEASON_END = dt.date(2027, 6, 30)        # a return date after this is "out for the season" in words


# ------------------------------------------------------------------------------------------------ feed

def _cache_path() -> Path:
    return CACHE_DIR / "espn_nba_injuries.json"


def _athlete_id(athlete: dict) -> str | None:
    for link in athlete.get("links") or []:
        m = re.search(r"/id/(\d+)", link.get("href", ""))
        if m:
            return m.group(1)
    return None


def parse_feed(payload: dict) -> list[dict]:
    """The raw feed -> one small record per player: espn_id, name, team (Sleeper code), position, status (ESPN's
    own word), designation (OUT / GTD / OFS), type (body part), side, detail, return_date, news, long_news,
    news_time, news_source."""
    out = []
    for t in payload.get("injuries") or []:
        for e in t.get("injuries") or []:
            a = e.get("athlete") or {}
            det = e.get("details") or {}
            aid = _athlete_id(a)
            if not aid:
                continue
            notes = ((a.get("notes") or {}).get("items") or [{}])[0]
            out.append({"espn_id": aid, "name": a.get("displayName"),
                        "team": cal.nba_team((a.get("team") or {}).get("abbreviation")),
                        "position": (a.get("position") or {}).get("abbreviation"),
                        "status": e.get("status"),
                        "designation": ((det.get("fantasyStatus") or {}).get("abbreviation") or "").upper(),
                        "type": det.get("type"), "side": det.get("side"), "detail": det.get("detail"),
                        "return_date": det.get("returnDate"),
                        "news": (e.get("shortComment") or "").strip() or None,
                        "long_news": (e.get("longComment") or "").strip() or None,
                        "news_time": e.get("date"), "news_source": notes.get("source")})
    return out


def fetch_feed(max_age: float = FEED_TTL, get=requests.get, force: bool = False) -> dict:
    """{"records": [...], "feed_timestamp", "fetched_at": epoch, "stale": bool, "error": str|None}: the parsed feed,
    cached on disk for `max_age` seconds. On a failed fetch the last good copy is returned with stale=True; with no
    copy at all the error is raised."""
    path = _cache_path()
    cached = None
    if path.exists():
        try:
            cached = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            cached = None
    if cached and not force and time.time() - cached.get("fetched_at", 0) < max_age:
        return cached | {"stale": False, "error": None}
    try:
        r = get(FEED_URL, timeout=15)
        r.raise_for_status()
        payload = r.json()
        out = {"records": parse_feed(payload), "feed_timestamp": payload.get("timestamp"), "fetched_at": time.time()}
        if not out["records"] and cached:
            raise ValueError("feed parsed to zero entries")
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(out), encoding="utf-8")
        tmp.replace(path)
        return out | {"stale": False, "error": None}
    except Exception as err:
        if cached:
            return cached | {"stale": True, "error": f"ESPN injury feed unavailable ({err}): showing the last good copy"}
        raise


@dataclass
class Report:
    """One look at the injury sources. `records` = {espn_id: ESPN record}; `official` = the NBA report's parsed
    rows (or None); `stale` / `error` say when ESPN could not be refreshed."""
    records: dict = field(default_factory=dict)
    fetched_at: float = 0.0
    feed_timestamp: str | None = None
    stale: bool = False
    error: str | None = None
    official: dict | None = None
    notes: list = field(default_factory=list)

    @property
    def updated_at(self) -> str | None:
        """When the ESPN data was last refreshed (UTC ISO), None when never."""
        if not self.fetched_at:
            return None
        return dt.datetime.fromtimestamp(self.fetched_at, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    @property
    def stamp(self) -> tuple:
        """Changes whenever the data does (cache key for projections built on it)."""
        return (int(self.fetched_at), (self.official or {}).get("slot"))


def tipoffs_today(schedule, now: dt.datetime) -> list[dt.datetime]:
    """Aware tipoffs of the games on today's US Eastern date ([] without a schedule)."""
    if schedule is None:
        return []
    today = cal.to_eastern(now).date()
    return [g.tipoff for g in schedule.games if g.day == today]


def ttl_for(now: dt.datetime, tips: list[dt.datetime]) -> int:
    """NEAR_TTL within 45 min before / 15 min after any tipoff today, else FEED_TTL."""
    return NEAR_TTL if any(t - NEAR_BEFORE <= now <= t + NEAR_AFTER for t in tips) else FEED_TTL


def load(now: dt.datetime | None = None, schedule=None, get=requests.get, fetch: bool = True,
         force: bool = False) -> Report:
    """The current Report. Never raises: with no ESPN data at all the Report is empty and carries the error, and
    callers fall back to Sleeper. `fetch=False` reads the disk caches only (no network)."""
    now = now or dt.datetime.now(dt.timezone.utc)
    if os.environ.get("FFAPP_NO_INJURY_FEED") and get is requests.get:
        return Report(notes=["injury feeds disabled (FFAPP_NO_INJURY_FEED)"])     # tests / offline work
    tips = tipoffs_today(schedule, now)
    rep = Report()
    try:
        feed = fetch_feed(ttl_for(now, tips) if fetch else float("inf"), get, force and fetch)
        rep = Report({r["espn_id"]: r for r in feed["records"]}, feed["fetched_at"], feed.get("feed_timestamp"),
                     feed["stale"], feed["error"])
    except Exception as err:
        rep.stale, rep.error = True, f"ESPN injury feed unavailable ({err}): using Sleeper's daily copy"
    try:
        rep.official = O.refresh(now, tips, get, force) if fetch else _official_cached(now)
        if rep.official and rep.official.get("error"):
            rep.notes.append(rep.official["error"])
    except Exception as err:       # the tie-breaker must never cost the main feed
        rep.notes.append(f"official NBA report skipped ({err})")
    return rep


def _official_cached(now: dt.datetime) -> dict | None:
    hit = O.load_cached()
    return hit if hit and hit.get("day") == cal.to_eastern(now).date().isoformat() else None


# ------------------------------------------------------------------------------------------------ news text

FIRST_SENTENCE = re.compile(r"^(.*?[.!?])(?:\s|$)", re.S)
OUT_RE = re.compile(r"\bruled out\b|\bis out\b|\bare out\b|\blisted as out\b|\bwill (?:not|miss)\b(?! return)|"
                    r"\bwon't (?:play|suit up|be available|travel)|\bwill not (?:play|suit up|be available)|"
                    r"\bwill sit out\b|\bremains? on the inactive list\b|\bsidelined\b", re.I)
KIND_RE = [("doubtful", re.compile(r"\bdoubtful\b", re.I)), ("questionable", re.compile(r"\bquestionable\b", re.I)),
           ("probable", re.compile(r"\bprobable\b", re.I)),
           ("available", re.compile(r"\b(?:is|will be|are) available\b|\bexpected to play\b|\bcleared to play\b|"
                                    r"\bgood to go\b|\bwill play\b", re.I))]


def blurb_kind(news: str | None) -> str | None:
    """What a news headline says about the next game: "out", "doubtful", "questionable", "probable", "available" or
    None. Only the first sentence is read; "will not return" (a player leaving a game) is not "out"."""
    if not news:
        return None
    m = FIRST_SENTENCE.match(news.strip())
    s = m.group(1) if m else news
    if OUT_RE.search(s):
        return "out"
    for kind, rx in KIND_RE:
        if rx.search(s):
            return kind
    return None


def _date(x) -> dt.date | None:
    try:
        return dt.date.fromisoformat(str(x)[:10]) if x else None
    except ValueError:
        return None


def _news_dt(x) -> dt.datetime | None:
    try:
        return dt.datetime.fromisoformat(str(x).replace("Z", "+00:00")).astimezone(dt.timezone.utc) if x else None
    except ValueError:
        return None


def detail_text(rec: dict) -> str:
    """"Right hip inflammation" from the feed's side / body part / detail."""
    s = " ".join(x for x in (rec.get("side"), rec.get("type"), rec.get("detail")) if x)
    return (s[:1].upper() + s[1:].lower()) if s else ""


# ------------------------------------------------------------------------------------------------ minutes cap

CAP_EXPLICIT = [re.compile(p, re.I) for p in (
    r"\bminutes?[- ](?:restriction|limit|cap|count)s?\b",
    r"\b(?:restriction|limit|cap)s? (?:on|of) (?:his |about |around )?\d*\s*minutes\b",
    r"\bon an? (?:\w+ )?(?:minutes?|playing[- ]time) (?:restriction|limit|cap)\b",
    r"\bon an? (?:strict |hard |tight )?(?:restriction|limit)\b",
    r"\blimited (?:to|at) (?:about |around |roughly |approximately |just )?\d+(?:-\d+)? minutes\b",
    r"\b(?:minutes|playing time|workload) (?:will|should|is expected to|are expected to|is going to) be "
    r"(?:limited|restricted|capped|managed|monitored)\b",
    r"\blimited minutes\b",
    r"\b(?:eased|ease|easing) (?:him |his way )?(?:back )?(?:in|into)\b",
)]
RETURN_RE = re.compile(r"\breturn(?:s|ed|ing)? (?:from|after) (?:a |an |his |the )?(?:[\w-]+ ){0,3}"
                       r"(?:injury|absence|layoff|illness|surgery)\b|\bmake(?:s)? (?:his|a) (?:season debut|return)\b",
                       re.I)
LIMITWORD_RE = re.compile(r"\b(?:limit|restrict|cap|cautious|careful|monitor)\w*", re.I)
CAP_DEFAULT, CAP_RETURN, CAP_GAMES, CAP_MIN, CAP_MAX = 24.0, 28.0, 2, 12.0, 32.0
MINUTES_NUM = re.compile(r"(\d{2})(?:-(\d{2}))? minutes")
NEWS_DAYS = 4


def minutes_cap(text: str | None, name: str | None = None) -> dict | None:
    """{"cap": minutes, "games": 1-2, "why": the sentence} when a news text says the player is on a minutes
    restriction / limit or is returning from an injury under a limit; None otherwise. Heuristic regexes (tested on
    the live feed's blurbs, tests/test_nba_injuries.py): a sentence must be about THIS player (his last name, or it
    starts with He / His) so "Cade is out, so X sees more minutes" never caps X's teammate."""
    if not text:
        return None
    parts = [x.strip(".").lower() for x in (name or "").split()]
    while len(parts) > 1 and parts[-1] in ("jr", "sr", "ii", "iii", "iv"):
        parts.pop()
    last = parts[-1] if parts else ""
    for s in re.split(r"(?<=[.!?])\s+", text.strip()):
        about_him = (last and last in s.lower()) or bool(re.match(r"(?:he|his)\b", s, re.I))
        if not about_him:
            continue
        explicit = any(rx.search(s) for rx in CAP_EXPLICIT)
        ret = bool(RETURN_RE.search(s)) and bool(LIMITWORD_RE.search(s))
        if not (explicit or ret):
            continue
        m = MINUTES_NUM.search(s)
        cap = (float(m.group(1)) + float(m.group(2) or m.group(1))) / 2 if m else (CAP_DEFAULT if explicit else CAP_RETURN)
        return {"cap": min(max(cap, CAP_MIN), CAP_MAX), "games": CAP_GAMES if explicit else 1, "why": s.strip()}
    return None


def apply_minutes_caps(proj, caps: dict) -> int:
    """Scale down the sampled games of capped players in place: in each of his first `games` games of the window
    every simulation draw above `cap` minutes is cut to `cap` and its other counting stats are scaled by the same
    ratio (per-minute rates unchanged). `caps` = {athlete_id: {"cap", "games"}}. Returns the games touched."""
    import numpy as np

    from .model import S_IDX
    rows, n = proj.rows, 0
    for aid, c in caps.items():
        for i in rows.index[(rows["athlete_id"] == aid) & (rows["gno"] < c["games"])]:
            m = proj.samples[i][:, S_IDX["min"]]
            f = np.where(m > c["cap"], c["cap"] / np.maximum(m, 1e-9), 1.0).astype(proj.samples.dtype)
            proj.samples[i] = proj.samples[i] * f[:, None]
            n += 1
    return n


# ------------------------------------------------------------------------------------------------ statuses

def _status(key: str, today: dt.date, week_end: dt.date | None, **kw) -> dict:
    """A status dict for `key` with P(play) from ffproj.nba.data.injury_p_play."""
    p, all_games = D.injury_p_play(key, kw.pop("start_date", None), kw.get("body_part"), kw.pop("notes", None),
                                   today, kw.get("return_date"), week_end)
    label = LABELS.get(key, key)
    rd = _date(kw.get("return_date"))
    if key == "Out" and rd and rd > SEASON_END:
        label = LABELS["IR"]
    return {"key": key, "p_play": p, "all_games": all_games, "label": label, "detail": kw.get("detail"),
            "body_part": kw.get("body_part"), "return_date": kw.get("return_date"), "news": kw.get("news"),
            "news_time": kw.get("news_time"), "source": kw.get("source"), "reason": kw.get("reason"),
            "minutes_cap": kw.get("minutes_cap"), "team": kw.get("team"), "name": kw.get("name"),
            "espn": kw.get("espn"), "official": None}


def sleeper_status(info: dict, today: dt.date, week_end: dt.date | None = None) -> dict | None:
    """The fallback: Sleeper's own injury fields (up to a day old)."""
    key = info.get("injury_status")
    if not key:
        return None
    st = _status(key, today, week_end, start_date=info.get("injury_start_date"), notes=info.get("injury_notes"),
                 body_part=info.get("injury_body_part"), detail=info.get("injury_body_part"),
                 news=info.get("injury_notes"), source="sleeper",
                 reason=f"Sleeper lists him {LABELS.get(key, key).lower()} (data up to a day old)")
    return st if st["p_play"] is not None else None


def espn_status(rec: dict, now: dt.datetime, next_day: dt.date | None, today: dt.date,
                week_end: dt.date | None = None) -> dict:
    """Status dict from one ESPN record.

    status "Out": Out for the next game (the user's rule), or IR-like for the season (designation OFS), and
    injury_p_play makes it "every game this week" when the return date is after the week.
    status "Day-To-Day": the news sentence refines it while fresh: ruled out (only if the return date is after his next
    game, otherwise he is expected back), questionable / doubtful / probable / available; else a game-time decision."""
    news, rd = rec.get("news"), rec.get("return_date")
    kind = blurb_kind(news)
    when = _news_dt(rec.get("news_time"))
    fresh = when is not None and now - when <= FRESH_NEWS
    if rec.get("designation") == "OFS":
        key = "IR"
    elif rec.get("status") == "Out":
        key = "Out"
    elif kind == "out" and fresh and (not _date(rd) or next_day is None or _date(rd) > next_day):
        key = "Out"
    elif kind in ("doubtful", "questionable", "probable", "available") and fresh:
        key = kind.capitalize()
    else:
        key = "GTD"
    cap = minutes_cap(" ".join(x for x in (news, rec.get("long_news")) if x), rec.get("name")) \
        if when is not None and now - when <= dt.timedelta(days=NEWS_DAYS) else None
    return _status(key, today, week_end, detail=detail_text(rec) or None, body_part=rec.get("type"),
                   return_date=rd, news=news, news_time=rec.get("news_time"), source="espn", team=rec.get("team"),
                   name=rec.get("name"), minutes_cap=cap, reason=_espn_reason(key, rec),
                   espn=f"{rec.get('status')}/{rec.get('designation')}")


def _espn_reason(key: str, rec: dict) -> str:
    base = f"ESPN lists him {LABELS.get(key, key).lower()}"
    return base + (f", expected back {rec['return_date']}" if rec.get("return_date") and key in ("Out", "IR") else "")


def official_status(row: dict, existing: dict | None, slot: str | None, today: dt.date,
                    week_end: dt.date | None = None) -> dict:
    """Status dict from an official-report row for tonight's game. It replaces ESPN's tier for this game; a status
    ESPN already marked out for the whole week stays that way when the report also says Out."""
    key = row["status"]
    base = dict(existing or {})
    st = _status(key, today, week_end, detail=base.get("detail") or row.get("reason") or None,
                 body_part=base.get("body_part"), return_date=base.get("return_date"), news=base.get("news"),
                 news_time=base.get("news_time"), source="nba_official", team=row.get("team"),
                 name=base.get("name") or row.get("player"), minutes_cap=base.get("minutes_cap"),
                 espn=base.get("espn"))
    if key == "Out":
        st["all_games"] = bool(existing and existing.get("all_games") and existing.get("key") in ("Out", "IR"))
    elif key == "Available":
        st["all_games"] = False
    when = f" ({slot[11:16]} ET)" if slot else ""
    why = f": {row['reason']}" if row.get("reason") else ""
    st["reason"] = f"NBA injury report{when} lists him {key.lower()}{why}"
    st["official"] = {"status": key, "reason": row.get("reason"), "category": row.get("category"), "slot": slot}
    return st


def report_statuses(report: Report | None, now: dt.datetime, schedule=None, week_end: dt.date | None = None,
                    resolve=None) -> dict:
    """{espn id: status dict} from the ESPN feed with the official report laid over it. Players the official report
    names that cannot be matched to an id are keyed "name:<key>:<team>" (the model ignores those; the log keeps them).
    `resolve(name, team)` -> espn id | None for the official rows (default: names in the ESPN feed)."""
    if report is None or not (report.records or report.official):
        return {}
    today = cal.to_eastern(now).date()
    out = {}
    nxt = {}

    def next_day(team):
        if schedule is None or not team:
            return None
        if team not in nxt:
            g = schedule.next_game(team, now)
            nxt[team] = g.day if g else None
        return nxt[team]

    for aid, rec in report.records.items():
        out[aid] = espn_status(rec, now, next_day(rec.get("team")), today, week_end)
    by_name = {}
    for aid, rec in report.records.items():
        by_name.setdefault((O.match_key(rec.get("name") or ""), rec.get("team")), aid)
    off = report.official or {}
    now_et = cal.to_eastern(now).replace(tzinfo=None)
    for row in off.get("rows") or []:
        if not (row.get("submitted") and row.get("player") and row.get("status") and row.get("tip")):
            continue
        if dt.datetime.fromisoformat(row["tip"]) <= now_et:
            continue                              # the game has tipped: this tier no longer describes a game to come
        nd = next_day(row.get("team"))
        if nd is not None and nd.isoformat() != row.get("game_date"):
            continue                              # tonight's game is not his next one (it is over, or not his)
        mk = O.match_key(row["player"])
        aid = by_name.get((mk, row.get("team"))) or (resolve(row["player"], row.get("team")) if resolve else None)
        out[aid or f"name:{mk}:{row.get('team')}"] = official_status(row, out.get(aid), off.get("slot"), today, week_end)
    return out


def statuses(meta: dict, mapping: dict, report: Report | None = None, now: dt.datetime | None = None, schedule=None,
             week_end: dt.date | None = None, resolve=None) -> dict:
    """{espn athlete id: status dict} for everyone injured by any source: Sleeper's fields for mapped players
    first (fallback), then the ESPN feed and official report over them."""
    now = now or dt.datetime.now(dt.timezone.utc)
    today = cal.to_eastern(now).date()
    out = {}
    for pid, info in meta.items():
        aid = mapping.get(pid)
        st = sleeper_status(info, today, week_end) if aid else None
        if st:
            out[aid] = st
    out.update(report_statuses(report, now, schedule, week_end, resolve))
    return out


def player_injury(st: dict | None) -> dict | None:
    """The API's `injury` object for a status dict (None for a healthy player)."""
    if not st or st["key"] == "Available" and not st.get("news"):
        return None
    src = {"espn": "ESPN", "nba_official": "NBA official report", "sleeper": "Sleeper"}.get(st.get("source"), st.get("source"))
    return {"status_label": st["label"], "status": st["key"].lower(), "detail": st.get("detail"),
            "body_part": st.get("body_part"), "return_date": st.get("return_date"), "news": st.get("news"),
            "news_time": st.get("news_time"), "source": st.get("source"), "source_label": src,
            "reason": st.get("reason"), "minutes_cap": st.get("minutes_cap")}


def legacy_tag(st: dict | None) -> str:
    """The short code the existing web tables read from the `injury` string ("" = no tag)."""
    return "" if not st or st["key"] == "Available" else st["key"]


def name_index(box) -> dict:
    """{match_key: [(athlete id, team code)]} over the live season's box rows, to match official-report names that
    the ESPN feed does not list."""
    last = box.sort_values("game_date_time").groupby("athlete_id").agg(
        name=("athlete_display_name", "last"), team=("team_abbreviation", "last")).reset_index()
    idx: dict = {}
    for a, n, t in zip(last["athlete_id"], last["name"], last["team"]):
        idx.setdefault(O.match_key(n), []).append((a, cal.nba_team(t)))
    return idx


def resolver(index: dict):
    def resolve(name, team):
        c = index.get(O.match_key(name)) or []
        same = [x for x in c if x[1] == team]
        c = same or c
        return c[0][0] if len(c) == 1 else None
    return resolve


# ------------------------------------------------------------------------------------------------ status log

def log_path(root=None) -> Path:
    base = Path(root) if root else Path(os.environ.get("FFAPP_JOURNAL_DIR") or ROOT / "journal")
    return base / LOG_FILE


_last_sig: dict = {}


def _load_sigs(root) -> dict:
    p = log_path(root)
    sigs = {}
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            sigs[(r.get("espn_id") or r.get("name"), r.get("game_id"))] = r.get("sig")
    return sigs


def log_statuses(sts: dict, schedule, now: dt.datetime, root=None) -> int:
    """Append each player's pre-game status for his next game (within LOG_HORIZON) when it changed since the last
    row for that (player, game): the rows research/ scripts/nba_injury_rates.py joins with who actually played.
    Only ESPN / official statuses are logged (Sleeper's is the fallback, not a news event). Written by the background
    poller, never by a GET. Returns the rows written."""
    if schedule is None:
        return 0
    key = str(log_path(root))
    if key not in _last_sig:
        _last_sig[key] = _load_sigs(root)
    sigs = _last_sig[key]
    rows = []
    for aid, st in sts.items():
        if st.get("source") == "sleeper" or not st.get("team"):
            continue
        g = schedule.next_game(st["team"], now)
        if g is None or g.tipoff - now > LOG_HORIZON:
            continue
        off = st.get("official") or {}
        sig = [st["key"], st.get("source"), off.get("status"), off.get("category"), st.get("espn")]
        ident = None if str(aid).startswith("name:") else aid
        if sigs.get((ident or st.get("name"), g.game_id)) == sig:
            continue
        sigs[(ident or st.get("name"), g.game_id)] = sig
        rows.append({"ts": round(now.timestamp(), 1), "espn_id": ident, "name": st.get("name"), "team": st["team"],
                     "game_id": g.game_id, "tip": g.tipoff.isoformat(), "key": st["key"], "source": st.get("source"),
                     "espn": st.get("espn"), "official": off.get("status"), "reason": off.get("category"),
                     "reason_text": off.get("reason"), "return_date": st.get("return_date"), "sig": sig})
    if rows:
        p = log_path(root)
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")
    return len(rows)


def load_log(root=None) -> list[dict]:
    p = log_path(root)
    out = []
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    return out


def poll(now: dt.datetime | None = None, schedule=None, get=requests.get, root=None) -> dict:
    """One background refresh: fetch (TTL-governed) the feed and the official report and log the status changes.
    Returns {"interval": seconds until the next poll, "logged": rows, "stale": bool}."""
    now = now or dt.datetime.now(dt.timezone.utc)
    if schedule is None:
        schedule = cal.load_schedule()
    rep = load(now, schedule, get)
    week_end = None
    logged = log_statuses(report_statuses(rep, now, schedule, week_end), schedule, now, root)
    return {"interval": ttl_for(now, tipoffs_today(schedule, now)), "logged": logged, "stale": rep.stale}
