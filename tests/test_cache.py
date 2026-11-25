"""api.state.cached: single-flight per key, no cross-key blocking, stale-while-revalidate, bounds, throttle."""
import threading
import time

import pytest

from api import state


@pytest.fixture(autouse=True)
def _clean():
    state.clear()
    state._fresh_at.clear()
    state._failed.clear()
    yield
    state.clear()


def test_slow_build_does_not_block_other_keys():
    started, release = threading.Event(), threading.Event()

    def slow():
        started.set()
        release.wait(5)
        return "slow"
    t = threading.Thread(target=lambda: state.cached(("slow",), 60, slow))
    t.start()
    assert started.wait(2)
    state.cached(("warm",), 60, lambda: 1)
    t0 = time.time()
    assert state.cached(("warm",), 60, lambda: 2) == 1          # a warm hit while "slow" is still building
    assert state.cached(("other",), 60, lambda: 3) == 3          # and a cold build of another key
    assert time.time() - t0 < 0.5
    release.set()
    t.join()


def test_same_key_builds_once():
    n, gate = [], threading.Event()

    def build():
        n.append(1)
        gate.wait(2)
        return 7
    out = []
    ts = [threading.Thread(target=lambda: out.append(state.cached(("k",), 60, build))) for _ in range(5)]
    for t in ts:
        t.start()
    time.sleep(0.2)
    gate.set()
    for t in ts:
        t.join()
    assert out == [7] * 5 and len(n) == 1


def test_stale_while_revalidate_serves_old_then_new():
    vals = iter(range(10))
    state.cached(("swr",), 0.2, lambda: next(vals), stale_for=30)
    time.sleep(0.3)
    t0 = time.time()
    assert state.cached(("swr",), 0.2, lambda: (time.sleep(0.4), next(vals))[1], stale_for=30) == 0   # stale, instantly
    assert time.time() - t0 < 0.3
    time.sleep(0.8)                                              # the background rebuild finishes
    assert state.cached(("swr",), 5, lambda: -1, stale_for=30) == 1


def test_past_hard_max_age_waits_for_a_build():
    state.cached(("old",), 0.05, lambda: "a", stale_for=0.05)
    time.sleep(0.2)
    assert state.cached(("old",), 0.05, lambda: "b", stale_for=0.05) == "b"


def test_failed_background_rebuild_keeps_serving_stale():
    state.cached(("f",), 0.05, lambda: "good", stale_for=30)
    time.sleep(0.1)

    def boom():
        raise RuntimeError("offline")
    assert state.cached(("f",), 0.05, boom, stale_for=30) == "good"
    time.sleep(0.2)
    assert state.cached(("f",), 0.05, boom, stale_for=30) == "good"


def test_lru_is_bounded(monkeypatch):
    monkeypatch.setattr(state, "MAX_ENTRIES", 5)
    for i in range(20):
        state.cached(("n", i), 60, lambda: i)
    assert state.stats()["entries"] <= 5
    state.cached(("history",), 60, lambda: "pinned")
    for i in range(20):
        state.cached(("m", i), 60, lambda: i)
    assert state.cached(("history",), 60, lambda: "rebuilt") == "pinned"


def test_clear_by_prefix_tuple():
    state.cached(("league", "nba", "a"), 60, lambda: 1)
    state.cached(("league", "k", 1), 60, lambda: 2)
    state.clear(("league", "nba"))
    assert state.cached(("league", "nba", "a"), 60, lambda: 9) == 9
    assert state.cached(("league", "k", 1), 60, lambda: 9) == 2


def test_fresh_throttle():
    assert state.fresh_ok("x", 30) and not state.fresh_ok("x", 30) and state.fresh_ok("y", 30)


def test_stale_ok_can_veto_a_stale_answer():
    state.cached(("v",), 0.05, lambda: "old", stale_for=30)
    time.sleep(0.1)
    assert state.cached(("v",), 0.05, lambda: "new", stale_for=30, stale_ok=lambda v, age: False) == "new"
    time.sleep(0.1)
    seen = []
    assert state.cached(("v",), 0.05, lambda: "newer", stale_for=30,
                        stale_ok=lambda v, age: seen.append((v, age)) or True) == "new"    # allowed: served stale
    assert seen and seen[0][0] == "new" and seen[0][1] >= 0.05
