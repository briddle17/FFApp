"""Locally saved user settings (saved leagues, default league). Stored next to the app in user_settings.json.

ESPN cookies are only written here if the user explicitly opts in; they are credentials, so the file stays on
this computer and should not be shared.
"""
from __future__ import annotations

import json

from .config import ROOT

PATH = ROOT / "user_settings.json"


def load() -> dict:
    try:
        d = json.loads(PATH.read_text())
    except FileNotFoundError:
        d = {}
    except json.JSONDecodeError:
        # Keep the damaged file instead of letting the next save overwrite the user's leagues.
        PATH.replace(PATH.with_suffix(".json.bak"))
        d = {}
    d.setdefault("leagues", [])
    d.setdefault("default", None)
    return d


def save(d: dict) -> None:
    PATH.write_text(json.dumps(d, indent=2))


def league_key(entry: dict) -> str:
    return f"{entry['platform']}:{entry['league_id']}"


def add_league(entry: dict, make_default: bool = False) -> dict:
    d = load()
    d["leagues"] = [x for x in d["leagues"] if league_key(x) != league_key(entry)] + [entry]
    if make_default or d["default"] is None:
        d["default"] = league_key(entry)
    save(d)
    return d


def remove_league(key: str) -> dict:
    d = load()
    d["leagues"] = [x for x in d["leagues"] if league_key(x) != key]
    if d["default"] == key:
        d["default"] = league_key(d["leagues"][0]) if d["leagues"] else None
    save(d)
    return d


def set_default(key: str | None) -> None:
    d = load()
    d["default"] = key
    save(d)
