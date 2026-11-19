"""Tests never start the background lineup-alert poller (it calls Sleeper, ESPN and the injury feed), and never
write to your real journal (decisions and projection snapshots go to a throwaway folder)."""
import os
import tempfile

os.environ.setdefault("FFAPP_NO_ALERTS", "1")
os.environ.setdefault("FFAPP_JOURNAL_DIR", tempfile.mkdtemp(prefix="ffapp-journal-"))
os.environ.setdefault("FFAPP_NO_INJURY_FEED", "1")   # the NBA injury feeds (ESPN, official PDF) are never fetched by tests


import json  # noqa: E402
from pathlib import Path  # noqa: E402
from types import SimpleNamespace  # noqa: E402

import pytest  # noqa: E402

ESPN_STUB = {"timestamp": "2026-11-19T12:00:00Z", "season": {"year": 2026}, "injuries": [{"displayName": "Test Team", "injuries": [
    {"id": "1", "status": "Questionable", "date": "2026-11-19T02:00Z", "shortComment": "Smith (hamstring) was limited in Wednesday's practice.",
     "longComment": "", "athlete": {"displayName": "Sam Smith", "position": {"abbreviation": "WR"},
                                    "links": [{"href": "https://www.espn.com/nfl/player/_/id/111/sam-smith"}]},
     "details": {"fantasyStatus": {"abbreviation": "QUESTIONABLE"}, "type": "Hamstring"}},
    {"id": "2", "status": "Active", "date": "2026-11-19T02:00Z", "shortComment": "Recap of a game.", "longComment": "x" * 500,
     "athlete": {"displayName": "Al Active", "position": {"abbreviation": "RB"},
                 "links": [{"href": "https://www.espn.com/nfl/player/_/id/222/al-active"}]}, "details": {}}]}]}


@pytest.fixture(autouse=True, scope="session")
def _no_espn_network(tmp_path_factory):
    """The ESPN injury feed is stubbed (and its cache, rostered list and practice log kept in a temp folder), so no
    test depends on the network or on a game day."""
    from ffproj import injuries
    mp = pytest.MonkeyPatch()
    mp.setattr(injuries, "CACHE_DIR", tmp_path_factory.mktemp("injcache"))

    def get(url, **kw):
        if url != injuries.ESPN_INJURIES:
            raise AssertionError(f"unexpected network call: {url}")
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: json.loads(json.dumps(ESPN_STUB)))
    mp.setattr(injuries, "requests", SimpleNamespace(get=get))
    yield
    mp.undo()
