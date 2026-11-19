"""Tests never start the background lineup-alert poller (it calls Sleeper, ESPN and the injury feed), and never
write to your real journal (decisions and projection snapshots go to a throwaway folder)."""
import os
import tempfile

os.environ.setdefault("FFAPP_NO_ALERTS", "1")
os.environ.setdefault("FFAPP_JOURNAL_DIR", tempfile.mkdtemp(prefix="ffapp-journal-"))
os.environ.setdefault("FFAPP_NO_INJURY_FEED", "1")   # the NBA injury feeds (ESPN, official PDF) are never fetched by tests
