"""The official NBA injury report (a PDF, refreshed every 15 minutes on game days) as a tie-breaker for ESPN's feed.

Why: ESPN's NBA feed (ffproj.nba.injuries) is fast but its status is the coarse "Day-To-Day / Out" one. The league's
own report names the real tier (Out / Doubtful / Questionable / Probable / Available) and the reason (injury, rest
"Management", G League assignment), and it is what the teams are obliged to file, so on game days it wins ties.

Files: https://ak-static.cms.nba.com/referee/injury/Injury-Report_<YYYY-MM-DD>_<HH>_<MM><AM|PM>.pdf (US Eastern,
15-minute slots, a slot not published yet answers 403 / 404). Akamai refuses a default client User-Agent, so a normal
browser one is sent (nothing about the owner). A game whose teams have not filed yet reads "NOT YET SUBMITTED":
that is "unknown", never "healthy".

Parsing: `pdfplumber` is an OPTIONAL dependency (`pip install pdfplumber`; the module imports without it and
`available()` says whether it is there). Its table extractor returns only the header row on this layout, so the
parser works on word positions: the report is a table with the columns GameDate GameTime Matchup Team PlayerName
CurrentStatus Reason; the horizontal rules across the player column are the row boundaries, a reason that is too
long wraps onto extra lines inside its row (sometimes one above and one below the player's own line), and the
date / time / matchup / team cells are merged downwards, so they are carried forward. The team's code comes from
the matchup ("GSW@MEM": first team listed is the away one), which avoids mapping "GoldenStateWarriors".
`parse_pages` is pure (word / line dicts in, rows out), so it is tested without a PDF library.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import time

import requests

from ..config import CACHE_DIR
from .calendar import nba_team, to_eastern
from .sleeper import name_key

BASE = "https://ak-static.cms.nba.com/referee/injury/Injury-Report_{day}_{hh}_{mm}{ap}.pdf"
SLOT_MIN = 15
MAX_BACK_SLOTS = 6          # a missing newest slot: try up to 1.5 h of earlier ones
MIN_POLL = 15 * 60          # at most one look per 15 minutes
WINDOW_BEFORE = dt.timedelta(hours=6)   # poll only from 6 h before the day's first tip ...
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/124.0.0.0 Safari/537.36")
STATUSES = {"out": "Out", "doubtful": "Doubtful", "questionable": "Questionable", "probable": "Probable",
            "available": "Available"}
HEADERS = ("GameDate", "GameTime", "Matchup", "Team", "PlayerName", "CurrentStatus", "Reason")
COLS = ("date", "time", "matchup", "team", "player", "status", "reason")
PLAYER_RE = re.compile(r"^[^,]+,[^,]+$")
# "Butler III" arrives as "ButlerIII" (the PDF text extraction glues the suffix onto the last name); a capital
# suffix right after a lower-case letter or a full stop is split off again. A bare "V" is left alone (too many
# surnames end in a lower-case letter plus V-like text to be sure), the spaced "Smith V" form survives as it is.
SUFFIX_RE = re.compile(r"(?<=[a-z.])(Jr\.?|Sr\.?|III|II|IV)$")
NOT_SUBMITTED = "NOTYETSUBMITTED"


def available() -> bool:
    """True when the optional PDF library (pdfplumber) can be imported."""
    try:
        import pdfplumber  # noqa: F401
        return True
    except ImportError:
        return False


# ------------------------------------------------------------------------------------------------ URLs

def slot_floor(now: dt.datetime) -> dt.datetime:
    """The newest 15-minute slot at or before `now`, as a naive US Eastern datetime."""
    et = to_eastern(now).replace(tzinfo=None) if now.tzinfo else now
    return et.replace(minute=et.minute - et.minute % SLOT_MIN, second=0, microsecond=0)


def slot_url(slot: dt.datetime) -> str:
    return BASE.format(day=slot.strftime("%Y-%m-%d"), hh=slot.strftime("%I"), mm=slot.strftime("%M"),
                       ap=slot.strftime("%p"))


def fetch_latest(now: dt.datetime, get=requests.get) -> tuple[bytes, dt.datetime] | None:
    """(pdf bytes, slot) of the newest published report at or before `now` today (ET), or None when none is out."""
    slot = slot_floor(now)
    day = slot.date()
    for _ in range(MAX_BACK_SLOTS):
        if slot.date() != day:
            return None
        r = get(slot_url(slot), headers={"User-Agent": USER_AGENT, "Accept": "application/pdf,*/*"}, timeout=20)
        if r.status_code == 200 and r.content[:4] == b"%PDF":
            return r.content, slot
        if r.status_code not in (403, 404):
            r.raise_for_status()
        slot -= dt.timedelta(minutes=SLOT_MIN)
    return None


# ------------------------------------------------------------------------------------------------ parsing

def pdf_pages(data: bytes) -> list[dict]:
    """[{"words": [...], "lines": [...]}] per page via pdfplumber (ImportError when it is not installed)."""
    import io

    import pdfplumber
    out = []
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for p in pdf.pages:
            words = [{k: w[k] for k in ("text", "x0", "x1", "top", "bottom")} for w in p.extract_words()]
            lines = [{k: l[k] for k in ("x0", "x1", "top")} for l in p.lines if abs(l["top"] - l["bottom"]) < 0.5]
            out.append({"words": words, "lines": lines})
    return out


def _split_camel(s: str) -> str:
    s = re.sub(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", s)
    return s.replace("/", " / ").replace("  ", " ").strip()


def pretty_reason(raw: str) -> tuple[str, str]:
    """(plain words, category) from the report's reason text, e.g. "Injury/Illness-RightKneeInjuryManagement" ->
    ("Injury/Illness: Right Knee Injury Management", "injury"). Category: injury, g_league, management, other."""
    raw = (raw or "").strip()
    if not raw:
        return "", ""
    low = raw.lower()
    if low.startswith("gleague"):
        cat = "g_league"
    elif "management" in low or low.startswith("rest"):
        cat = "management"
    elif low.startswith("injury") or "illness" in low:
        cat = "injury"
    else:
        cat = "other"
    head, _, tail = raw.partition("-")
    text = _split_camel(head) + (": " + _split_camel(tail.replace("-", " ")) if tail else "")
    text = text.replace("G League: Two Way", "G League (two-way)").replace("G League: Assignment", "G League (assignment)")
    return text.replace(" / ", "/"), cat


def parse_player(cell: str) -> str | None:
    """"Beal,Bradley" -> "Bradley Beal" (the report lists Last,First); None when the cell is not a player. A glued
    suffix is separated again: "ButlerIII,Jimmy" -> "Jimmy Butler III", "JacksonJr.,Jaren" -> "Jaren Jackson Jr."."""
    cell = " ".join((cell or "").split())
    if not PLAYER_RE.match(cell):
        return None
    last, first = (x.strip() for x in cell.split(","))
    last = SUFFIX_RE.sub(lambda m: " " + m.group(1), last)
    return f"{first} {last}".strip()


def parse_time(day: str, clock: str) -> dt.datetime | None:
    """("11/19/2026", "08:00(ET)") -> naive ET datetime; None on anything else."""
    try:
        return dt.datetime.strptime(f"{day} {clock.replace('(ET)', '').strip()}", "%m/%d/%Y %I:%M")  \
            .replace(hour=0) + _clock_delta(clock)
    except ValueError:
        return None


def _clock_delta(clock: str) -> dt.timedelta:
    # the PDF writes "08:00(ET)" for 8 pm: a 12 hour clock without AM / PM. NBA tips are 12:00-23:30 ET.
    h, m = (int(x) for x in clock.replace("(ET)", "").split(":"))
    if h < 12:
        h += 12
    return dt.timedelta(hours=h, minutes=m)


def _col_of(x0: float, starts: list[float]) -> int:
    k = 0
    for i, s in enumerate(starts):
        if x0 >= s - 4:
            k = i
    return k


def parse_pages(pages: list[dict]) -> list[dict]:
    """Rows from the report's pages. A row is {"game_date": "2026-11-19", "tip": "2026-11-19T20:00", "matchup":
    "GSW@MEM", "team": "GSW", "submitted": True, "player": "Bradley Beal" | None, "status": "Out" | None,
    "reason": plain words, "category": ..., "reason_raw": ...}. A team that has not filed has one row with
    submitted False and no player."""
    rows, ctx, starts = [], {"date": None, "time": None, "matchup": None, "n_team": -1}, None
    for page in pages:
        words = page["words"]
        head = {w["text"]: w for w in words if w["text"] in HEADERS}
        if all(h in head for h in HEADERS):                 # page 1 carries the column header; later pages do not
            starts = [head[h]["x0"] for h in HEADERS]
            top = max(head[h]["bottom"] for h in HEADERS)
        elif starts is not None:
            top = max([w["bottom"] for w in words if w["top"] < 70] + [60.0])   # below the "Injury Report" title
        else:
            continue                                        # a page without the table (blank / notes)
        pcol, scol = starts[4], starts[5]
        cuts = sorted({round(l["top"], 1) for l in page["lines"]
                       if l["top"] > top and l["x0"] <= pcol + 5 and l["x1"] >= scol - 5})
        bounds = [top] + cuts + [max([w["bottom"] for w in words] + [top]) + 1]
        body = [w for w in words if w["top"] > top and not re.match(r"^Page\d+of\d+$", w["text"])]
        for lo, hi in zip(bounds, bounds[1:]):
            cells = {c: [] for c in COLS}
            for w in body:
                if lo <= (w["top"] + w["bottom"]) / 2 < hi:
                    cells[COLS[_col_of(w["x0"], starts)]].append(w)
            txt = {c: " ".join(w["text"] for w in sorted(ws, key=lambda w: (round(w["top"]), w["x0"])))
                   for c, ws in cells.items()}
            raw = "".join(w["text"] for w in sorted(cells["reason"], key=lambda w: (round(w["top"]), w["x0"])))
            if txt["date"]:
                ctx["date"] = txt["date"]
            if txt["time"]:
                ctx["time"] = txt["time"]
            if txt["matchup"]:
                ctx.update(matchup=txt["matchup"], n_team=-1)
            if txt["team"]:
                ctx["n_team"] += 1
            if ctx["matchup"] is None or "@" not in ctx["matchup"]:
                continue
            away, home = ctx["matchup"].split("@", 1)
            team = nba_team(away if ctx["n_team"] <= 0 else home)
            tip = parse_time(ctx["date"] or "", ctx["time"] or "")
            base = {"game_date": tip.date().isoformat() if tip else None,
                    "tip": tip.isoformat(timespec="minutes") if tip else None, "matchup": ctx["matchup"], "team": team}
            player = parse_player(txt["player"])
            if player is None and raw and rows and rows[-1]["player"] and not NOT_SUBMITTED in raw:
                # a reason that wrapped past its row (or onto the next page): the tail belongs to the last player
                rows[-1]["reason_raw"] += raw
                rows[-1]["reason"], rows[-1]["category"] = pretty_reason(rows[-1]["reason_raw"])
                continue
            if player is None:
                if NOT_SUBMITTED in raw.replace(" ", "") or NOT_SUBMITTED in txt["player"].replace(" ", ""):
                    rows.append({**base, "submitted": False, "player": None, "status": None, "reason": "",
                                 "category": "", "reason_raw": ""})
                continue
            status = STATUSES.get(txt["status"].replace(" ", "").lower())
            reason, cat = pretty_reason(raw)
            rows.append({**base, "submitted": True, "player": player, "status": status, "reason": reason,
                         "category": cat, "reason_raw": raw})
    return rows


def parse_pdf(data: bytes) -> list[dict]:
    return parse_pages(pdf_pages(data))


# ------------------------------------------------------------------------------------------------ cache

def _path():
    return CACHE_DIR / "nba_official_injury_report.json"


def load_cached() -> dict | None:
    p = _path()
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    except ValueError:
        return None


def refresh(now: dt.datetime, tips: list[dt.datetime], get=requests.get, force: bool = False) -> dict | None:
    """The newest official report for today's games, as {"slot": ET iso, "fetched_at": epoch, "rows": [...]}.

    Network only on a game day within WINDOW_BEFORE of the first tip (until the last tip) and at most once per
    MIN_POLL seconds; otherwise the cached copy (if it is today's) is returned. Never raises: a missing PDF library,
    a 403 or a layout the parser cannot read gives the last good copy or None, with the reason in "error"."""
    hit = load_cached()
    today = to_eastern(now).date()
    first, last = (min(tips), max(tips)) if tips else (None, None)
    in_window = bool(tips) and first - WINDOW_BEFORE <= now <= last
    if hit and hit.get("day") != today.isoformat():
        hit = None                                          # yesterday's report says nothing about tonight
    due = force or hit is None or now.timestamp() - hit.get("fetched_at", 0) >= MIN_POLL
    if not (in_window and due):
        return hit
    if not available():
        return (hit or {"day": today.isoformat(), "rows": [], "slot": None, "fetched_at": 0}) | {
            "error": "pdfplumber is not installed (pip install pdfplumber): official NBA report skipped"}
    try:
        got = fetch_latest(now, get)
        if got is None:
            return hit
        data, slot = got
        rows = parse_pdf(data)
        if not rows:
            raise ValueError("no rows parsed (layout changed?)")
        out = {"day": today.isoformat(), "slot": slot.isoformat(timespec="minutes"), "fetched_at": now.timestamp(),
               "rows": rows}
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = _path().with_suffix(".tmp")
        tmp.write_text(json.dumps(out), encoding="utf-8")
        tmp.replace(_path())
        return out
    except Exception as err:                                # network, PDF library or layout: keep the last good copy
        base = hit or {"day": today.isoformat(), "rows": [], "slot": None, "fetched_at": 0}
        return base | {"error": f"official NBA report unavailable: {err}"}


def match_key(name: str) -> str:
    """Join key for report names: ffproj.nba.sleeper.name_key with the spaces dropped too (the PDF's text
    extraction sometimes glues words together)."""
    return re.sub(r"(jr|sr|iii|ii|iv)$", "", name_key(name).replace(" ", ""))
