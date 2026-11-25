"""Local record of lock-in locks you make in Sleeper (the public REST API does not expose them).

Stored in <journal>/nba_locks.json (journal = $FFAPP_JOURNAL_DIR, else <app>/journal, which is gitignored).
Pass `root` to use another folder (tests use a temp dir).

Schema, version 1:

    {"v": 1, "locks": [{"week": 5, "slot": "PG", "player_id": "1970", "game_date": "2026-11-16",
                        "points": 44.5}]}

One lock per (week, slot): locks are permanent in Sleeper, but this record can be undone with `remove_lock` (a mis-tap).
Recording the same slot again replaces the row only if
it is identical in player and game, else raises.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from ..config import ROOT

FILE = "nba_locks.json"


def _path(root: Path | str | None) -> Path:
    base = Path(root) if root else Path(os.environ.get("FFAPP_JOURNAL_DIR") or ROOT / "journal")
    return base / FILE


def load_locks(week: int | None = None, root: Path | str | None = None) -> list[dict]:
    p = _path(root)
    if not p.exists():
        return []
    rows = json.loads(p.read_text(encoding="utf-8")).get("locks", [])
    return [r for r in rows if week is None or r["week"] == week]


def record_lock(week: int, slot: str, player_id: str, game_date: str, points: float,
                root: Path | str | None = None) -> dict:
    """Add a lock. Raises ValueError if that (week, slot) is already locked to something else."""
    row = {"week": int(week), "slot": slot, "player_id": str(player_id), "game_date": game_date,
           "points": float(points)}
    rows = load_locks(root=root)
    for r in rows:
        if r["week"] == row["week"] and r["slot"] == slot:
            if (r["player_id"], r["game_date"]) == (row["player_id"], row["game_date"]):
                return r
            raise ValueError(f"week {week} slot {slot} is already locked to {r['player_id']} ({r['game_date']})")
    rows.append(row)
    p = _path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"v": 1, "locks": rows}, indent=1), encoding="utf-8")
    tmp.replace(p)
    return row


def remove_lock(week: int, slot: str | None = None, player_id: str | None = None, game_date: str | None = None,
                root: Path | str | None = None) -> list[dict]:
    """Undo recorded locks (a mis-tap on "I already locked this"). Removes the rows of `week` matching every given
    field (`slot`, `player_id`, `game_date`; at least one is required, so a bare call can never wipe the week) and
    returns them, [] when nothing matched. The slot is then advised on again from the next read."""
    if slot is None and player_id is None:
        raise ValueError("say which lock to remove: a slot or a player_id")
    rows = load_locks(root=root)
    hit = [r for r in rows if r["week"] == int(week) and (slot is None or r["slot"] == slot)
           and (player_id is None or r["player_id"] == str(player_id))
           and (game_date is None or r["game_date"] == game_date)]
    if not hit:
        return []
    keep = [r for r in rows if r not in hit]
    p = _path(root)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"v": 1, "locks": keep}, indent=1), encoding="utf-8")
    tmp.replace(p)
    return hit
