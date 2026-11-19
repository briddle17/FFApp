"""Snapshot log of what Sleeper credits each player, polled while the app runs.

Why: a lock cannot be read from ONE look at `players_points`. Sleeper keeps showing a player's previous game for a
while (and single reads of /matchups/<week> can come from a stale cached copy: a score read 23.0 and then 28.0 an
hour later, which a lock could never do), so lock inference (ffproj.nba.week.infer_lock) needs a SERIES of reads.

Stored next to the locks, in <journal>/nba_points_log.jsonl (journal = $FFAPP_JOURNAL_DIR, else <app>/journal,
gitignored); pass `root` to use another folder (tests use a temp dir). One JSON object per line:

    {"ts": 1795044000.0, "week": 5, "poll": true}                                   one per poll
    {"ts": 1795044000.0, "week": 5, "rid": "2", "pid": "4748", "pts": 26.0, "st": true}   only when pts / st changed

So the log stays small (a poll with no changes is one line) and the credited value of a player at any poll is the
latest change row at or before it.
"""
from __future__ import annotations

import json
import os
from collections import defaultdict
from pathlib import Path

from ..config import ROOT

FILE = "nba_points_log.jsonl"


def _path(root: Path | str | None) -> Path:
    base = Path(root) if root else Path(os.environ.get("FFAPP_JOURNAL_DIR") or ROOT / "journal")
    return base / FILE


def _rows(root, week: int) -> list[dict]:
    p = _path(root)
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            continue          # a half-written last line must not cost the whole log
        if r.get("week") == week:
            out.append(r)
    return out


def record(week: int, matchups, ts: float, root: Path | str | None = None, min_gap: float = 0.0) -> int:
    """Append one poll: `matchups` = sleeper.NbaMatchup list for the week. Returns the number of lines written
    (0 when the last poll is less than `min_gap` seconds old)."""
    rows = _rows(root, week)
    polls = [r["ts"] for r in rows if r.get("poll")]
    if polls and ts - max(polls) < min_gap:
        return 0
    last = {}
    for r in rows:
        if "pid" in r:
            last[(r["rid"], r["pid"])] = (r["pts"], r["st"])
    new = [{"ts": ts, "week": week, "poll": True}]
    for m in matchups:
        starters = set(m.starters)
        for pid, pts in m.players_points.items():
            now = (float(pts), pid in starters)
            if last.get((m.team_id, pid)) != now:
                new.append({"ts": ts, "week": week, "rid": m.team_id, "pid": pid, "pts": now[0], "st": now[1]})
    p = _path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", encoding="utf-8") as f:
        f.write("".join(json.dumps(r) + "\n" for r in new))
    return len(new)


def load(week: int, root: Path | str | None = None) -> dict:
    """{(roster_id, player_id): [(poll_ts, credited), ...]} for every poll at which he was in a starting slot,
    in time order."""
    rows = _rows(root, week)
    polls = sorted(r["ts"] for r in rows if r.get("poll"))
    changes = defaultdict(list)
    for r in sorted((r for r in rows if "pid" in r), key=lambda r: r["ts"]):
        changes[(r["rid"], r["pid"])].append((r["ts"], r["pts"], r["st"]))
    out = {}
    for key, ch in changes.items():
        series, i, cur = [], 0, None
        for t in polls:
            while i < len(ch) and ch[i][0] <= t:
                cur = ch[i]
                i += 1
            if cur is not None and cur[2]:
                series.append((t, cur[1]))
        out[key] = series
    return out
