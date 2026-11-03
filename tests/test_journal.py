from datetime import datetime, timedelta, timezone

from ffproj import journal


def test_log_skips_repeats_and_reads_back(tmp_path, monkeypatch):
    monkeypatch.setenv("FFAPP_JOURNAL_DIR", str(tmp_path))
    kw = dict(season=2026, week=9, league_key="sleeper:1", team_id="4")
    assert journal.log("lineup", "k1", {"a": 1}, **kw) is not None
    assert journal.log("lineup", "k1", {"a": 1}, **kw) is None          # same decision, unchanged
    assert journal.log("lineup", "k1", {"a": 2}, **kw) is not None      # changed
    assert journal.log("duel", "k2", {"a": 1}, **kw) is not None        # other key
    rows = journal.events(season=2026, week=9)
    assert [e["kind"] for e in rows] == ["lineup", "lineup", "duel"] and rows[0]["v"] == journal.VERSION
    assert journal.as_of(journal.events(kind="lineup"))["k1"]["data"] == {"a": 2}
    past = datetime.now(timezone.utc) - timedelta(days=1)
    assert journal.as_of(rows, past) == {}


def test_custom_signature_ignores_noise(tmp_path, monkeypatch):
    monkeypatch.setenv("FFAPP_JOURNAL_DIR", str(tmp_path))
    assert journal.log("lineup", "k", {"win": 0.5012}, season=2026, week=9, sig="same")
    assert journal.log("lineup", "k", {"win": 0.5031}, season=2026, week=9, sig="same") is None


def test_torn_line_does_not_hide_the_rest(tmp_path, monkeypatch):
    monkeypatch.setenv("FFAPP_JOURNAL_DIR", str(tmp_path))
    journal.log("lineup", "k", {"a": 1}, season=2026, week=9)
    with journal.decisions_path().open("a") as f:
        f.write('{"broken": \n')
    assert len(journal.events()) == 1
