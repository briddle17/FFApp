"""Append-only local journal: what the app recommended and what you actually did.

This is the raw material for weekly receipts (grading decisions by what was known at kickoff). Nothing in it
can be rebuilt from public data later, so it lives outside data_cache/, stays on this computer and is never
committed.

Layout (root = $FFAPP_JOURNAL_DIR, else <app>/journal):

    decisions.jsonl                                  one event per line (schema below)
    projections/<season>-w<WW>/<scoring>/<stamp>.parquet   projection snapshots (ffproj.changes)

Event schema, version 1:

    {"v": 1, "ts": "2026-11-03T18:05:00+00:00", "kind": "lineup", "key": "...", "sig": "...",
     "season": 2026, "week": 9, "league_key": "sleeper:123" | null, "team_id": "4" | null, "data": {...}}

Kinds:
    lineup  What you started vs what the optimizer recommended, with win chances. Logged by the lineup-alert
            job (api/alerts_job.py) whenever either changes, so the last event before a game's kickoff is
            the lineup you locked in.
    duel    A start/sit comparison (ffproj.duel): the candidates, their win chances and the verdict.
    stream  A streaming plan (ffproj.streaming): who to add at D/ST, K or QB and for which weeks.
    today   The Today list (ffproj.today) for a team and week: each move's id, kind, title, players and
            worth. Later builds compare against it to show which suggested moves you've done.

`key` names one decision (e.g. a team's lineup for a week). An event is not written if its `sig` matches the
last event with the same key, so the file only grows when something changed. Readers take the last event per
key at or before a moment, e.g. kickoff (`as_of`).
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path

from .config import ROOT

VERSION = 1
_lock = threading.Lock()
_last_sig: dict[tuple[str, str], str] = {}   # (decisions file, key) -> sig of the last event written
_loaded: set[str] = set()                     # decisions files whose signatures are in _last_sig


def root() -> Path:
    """Journal directory. Read on every call so tests can point it elsewhere."""
    return Path(os.environ.get("FFAPP_JOURNAL_DIR") or ROOT / "journal")


def decisions_path() -> Path:
    return root() / "decisions.jsonl"


def signature(data) -> str:
    return hashlib.sha1(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _load_sigs(path: Path) -> None:
    if str(path) in _loaded:
        return
    for e in _read(path):
        _last_sig[(str(path), e["key"])] = e.get("sig", "")
    _loaded.add(str(path))


def log(kind: str, key: str, data: dict, *, season: int, week: int, league_key: str | None = None,
        team_id: str | None = None, sig: str | None = None) -> dict | None:
    """Append one event. Returns it, or None if it repeats the last event with this key.

    `sig` defaults to a hash of `data`; pass your own when `data` holds noise (timestamps, simulated decimals)
    that should not count as a change."""
    path = decisions_path()
    sig = sig or signature(data)
    with _lock:
        _load_sigs(path)
        if _last_sig.get((str(path), key)) == sig:
            return None
        event = {"v": VERSION, "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "kind": kind,
                 "key": key, "sig": sig, "season": season, "week": week, "league_key": league_key,
                 "team_id": team_id, "data": data}
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(event, default=str) + "\n")
        _last_sig[(str(path), key)] = sig
        return event


def _read(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    with path.open(encoding="utf-8") as f:
        for line in f:
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:  # a torn last line (crash mid-write) must not hide the rest
                continue
    return out


def events(kind: str | None = None, season: int | None = None, week: int | None = None,
           league_key: str | None = None) -> list[dict]:
    """Logged events, oldest first, filtered by any of the given fields."""
    with _lock:
        rows = _read(decisions_path())
    return [e for e in rows if (kind is None or e["kind"] == kind) and (season is None or e["season"] == season)
            and (week is None or e["week"] == week) and (league_key is None or e["league_key"] == league_key)]


def as_of(rows: list[dict], when: datetime | None = None) -> dict[str, dict]:
    """The last event per key at or before `when` (default: latest), e.g. the lineup locked in at kickoff."""
    out: dict[str, dict] = {}
    for e in rows:
        if when is None or datetime.fromisoformat(e["ts"]) <= when:
            out[e["key"]] = e
    return out
