"""Tests never start the background lineup-alert poller (it calls Sleeper, ESPN and the injury feed)."""
import os

os.environ.setdefault("FFAPP_NO_ALERTS", "1")
