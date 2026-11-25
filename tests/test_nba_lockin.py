"""Lock-in engine: backward induction, rules (deadline, bench forfeit, rule 7, eligibility, permanence), speed."""
import datetime as dt
import itertools
import time

import numpy as np

from ffproj.nba.lockin import (DEFAULT_SLOTS, Game, Player, WeekState, _Slots, _Team, _run, advise,
                               backward_induction)

MON = dt.datetime(2026, 11, 16)


def tip(day, hour=19):
    return MON + dt.timedelta(days=day, hours=hour)


def fut(day, x, n):
    return Game(tip(day), "future", samples=np.full(n, float(x)))


def fin(day, pts, slot, started=True):
    return Game(tip(day), "final", points=float(pts), started=started, slot=slot)


def test_backward_induction_matches_bruteforce():
    # three games with small discrete supports; brute-force the best stopping rule by enumeration
    sup = [np.array([10., 30.]), np.array([0., 20., 40.]), np.array([5., 25.])]
    V = backward_induction([np.repeat(s, 6 // len(s) * 1) for s in sup])
    # expected value of optimal stopping: enumerate all outcome triples, stop at first score >= V[j+1]
    ev = 0.0
    for x in itertools.product(*sup):
        if x[0] >= V[1]:
            ev += x[0]
        elif x[1] >= V[2]:
            ev += x[1]
        else:
            ev += x[2]
    ev /= 2 * 3 * 2
    assert abs(ev - V[0]) < 1e-9
    assert abs(V[2] - 15.0) < 1e-9
    # closed form for two games: V0 = E[max(X1, E X2)]
    assert abs(V[1] - np.mean(np.maximum(sup[1], V[2]))) < 1e-9


def test_eligibility_nested_slots():
    sl = _Slots(DEFAULT_SLOTS, [("PG",)] * 9)
    assert sl.assign(0b111111111, 0b111111111) is None     # only PG, G, UTIL, UTIL fit
    a = sl.assign(0b1111, 0b111111111)
    assert a is not None and set(a.values()) == {0, 2, 7, 8}
    sl = _Slots(DEFAULT_SLOTS, [("PG", "SG"), ("PG",), ("SG",)])
    assert sl.assign(0b111, 0b111111111) is not None
    sl = _Slots(DEFAULT_SLOTS, [("C",), ("C",), ("C",)])
    assert sl.assign(0b111, 0b111111111) is not None       # C, UTIL, UTIL
    assert _Slots(DEFAULT_SLOTS, [("C",)] * 4).assign(0b1111, 0b111111111) is None


def one_slot_state(players, n=4, locks=None):
    return WeekState(players, tip(2, 0), locks or {}, slots=("UTIL",))


def test_unlocked_slot_uses_last_started_game():
    n = 4
    a = Player("A", ("PG",), [fut(0, 50, n), fut(2, 10, n)])
    b = Player("B", ("PG",), [fut(2, 5, n)])
    tm = _Team(WeekState([a, b], tip(0, 0) - dt.timedelta(hours=1), {}, slots=("UTIL",)), n)
    # never lock: A starts both games and scores his LAST (10), not the 50
    assert np.allclose(_run(tm, "never"), 10.0)
    # B is better than A on day 2 so A is benched then; the slot scores its occupant (B)
    b2 = Player("B", ("PG",), [fut(2, 30, n)])
    tm = _Team(WeekState([a, b2], tip(0, 0) - dt.timedelta(hours=1), {}, slots=("UTIL",)), n)
    assert np.allclose(_run(tm, "never"), 30.0)


def test_lock_and_bench_forfeit():
    n = 4
    # A banked 90 in a started game, has a game left worth 20: lock it, or release it and forfeit the 90
    a = Player("A", ("PG",), [fin(0, 90, 0), fut(2, 20, n)])
    st = WeekState([a], tip(1, 0), {}, slots=("UTIL",))
    tm = _Team(st, n)
    assert np.allclose(_run(tm, "ev", {"A": "lock"}), 90.0)
    assert np.allclose(_run(tm, "ev", {"A": "release"}), 20.0)       # benching/releasing forfeits the 90
    adv = advise(st, np.full(n, 50.0))
    assert adv.locks[0].action == "LOCK" and adv.locks[0].v_next == 20.0


def test_deadline_rule():
    n = 4
    # A's next game already finished (he started it too): the first game can no longer be locked
    a = Player("A", ("PG",), [fin(0, 90, 0), fin(1, 10, 0), fut(3, 20, n)])
    st = WeekState([a], tip(2, 0), {}, slots=("UTIL",))
    adv = advise(st, np.full(n, 50.0))
    assert [x.score for x in adv.locks] == [10.0]       # only the latest game is lockable
    # a game in progress also kills the earlier lock; benched in the last game -> not lockable either
    b = Player("B", ("PG",), [fin(0, 40, 0), fin(1, 70, None, started=False), fut(3, 20, n)])
    st = WeekState([b], tip(2, 0), {}, slots=("UTIL",))
    assert advise(st, np.full(n, 50.0)).locks == []


def test_locks_are_permanent_and_slot_fixed():
    n = 50
    rng = np.random.default_rng(0)
    a = Player("A", ("PG",), [fin(0, 80, 0)])
    b = Player("B", ("PG",), [Game(tip(3), "future", samples=rng.normal(30, 5, n))])
    c = Player("C", ("PG",), [Game(tip(3), "future", samples=rng.normal(40, 5, n))])
    st = WeekState([a, b, c], tip(1, 0), {0: ("A", 0)}, slots=("UTIL", "UTIL"))
    tm = _Team(st, n)
    t = _run(tm, "ev")
    assert np.all(t >= 80)                                   # the lock is never undone
    assert np.allclose(t - 80, tm.gx[2][0])                  # the one free slot takes the better player (C)
    adv = advise(st, np.full(n, 100.0))
    assert 0 not in adv.lineup and adv.lineup[1] == "C"


def test_speed_and_sanity():
    rng = np.random.default_rng(3)
    n = 2000
    pos = ["PG", "SG", "SF", "PF", "C"]
    players = []
    for i in range(15):
        days = sorted(rng.choice(7, 4, replace=False).tolist())
        games = []
        for k, d in enumerate(days):
            x = rng.gamma(8, rng.uniform(20, 50) / 8, n)
            games.append(Game(tip(d), "future", samples=x))
        players.append(Player(f"p{i}", (pos[i % 5],), games))
    # five players already played their first game while starting
    for i in range(5):
        players[i].games[0] = Game(players[i].games[0].tip, "final", points=40.0 + i, started=True, slot=[0, 1, 3, 4, 6][i])
    st = WeekState(players, MON + dt.timedelta(days=0, hours=23))
    st.now = players[0].games[0].tip + dt.timedelta(hours=3)
    for p in players:    # games before now are final for the five; drop other early games' samples
        pass
    opp = rng.normal(330, 40, n)
    t0 = time.time()
    adv = advise(st, opp)
    assert time.time() - t0 < 2.0
    assert 0.0 <= adv.p_win <= 1.0 and adv.total["mean"] > 200
    for a in adv.locks:
        assert a.action in ("LOCK", "WAIT")


def test_bench_option_makes_wait_beat_a_good_lock_and_reason_says_so():
    # A banked 21 (threshold 14 if he plays on) but a bench PG projects 24 in a later game: releasing the slot
    # lets the bench player use it. The single-player threshold says LOCK, the plan says WAIT.
    n = 200
    a = Player("A", ("PG",), [Game(tip(0), "final", points=21.0, started=True, slot=0), fut(2, 10, n), fut(3, 14, n)])
    b = Player("B", ("PG",), [fut(3, 24, n)])
    state = WeekState([a, b], tip(1), {}, ("PG",))
    adv = advise(state, np.full(n, 23.0), names={"A": "Ann", "B": "Bea"})
    c = adv.locks[0]
    assert c.thr_action == "LOCK" and c.v_next == 14.0 and c.action == "WAIT" and c.ev_action == "WAIT"
    assert c.alt_pid == "B" and c.alt_mean == 24.0 and c.ev_wait > c.ev_lock
    assert "Bea" in c.reason and "Don't lock 21.0" in c.reason
    assert c.own_mean == 10.0 and c.reason.index("Ann plays") < c.reason.index("Bea")   # his own game comes first


def test_headline_equals_every_cards_recommended_branch():
    # three pending players, shared slots: the headline P(win) is the full plan's, and each card's recommended
    # branch (evaluated with all other cards at their final call, same random numbers) equals it
    rng = np.random.default_rng(3)
    n = 400
    pl = []
    for k, pts in enumerate((26.0, 19.0, 22.0)):
        pl.append(Player(f"P{k}", ("PG", "SG"), [Game(tip(0), "final", points=pts, started=True, slot=k),
                                                  Game(tip(2 + k), "future", samples=rng.normal(20, 8, n))]))
    pl.append(Player("B", ("PG", "SG"), [Game(tip(3), "future", samples=rng.normal(24, 9, n))]))
    state = WeekState(pl, tip(1), {}, ("PG", "SG", "G"))
    adv = advise(state, rng.normal(62, 14, n))
    assert len(adv.locks) == 3
    for c in adv.locks:
        chosen = c.p_win_lock if c.action == "LOCK" else c.p_win_wait
        assert abs(chosen - adv.p_win) < 1e-9


def test_plain_reason_leads_with_own_game_and_never_calls_the_option_value_a_slot_value():
    from ffproj.nba.lockin import plain_reason
    import datetime as dt
    thu, sat = dt.datetime(2026, 11, 19, 20, 0), dt.datetime(2026, 11, 21, 19, 0)
    # the LaMelo case: banked 18.5, his own game tonight projected 22.5, rule 26.1, bench Maxey 14.2 on Sat,
    # the plan gap +10.3 points over the week
    r = plain_reason("LaMelo Ball", 18.5, 26.1, "WAIT", 0.20, 0.33, 150.0, 160.3, thu, "Tyrese Maxey", 14.2, sat,
                     22.5, thu)
    assert r.startswith("Don't lock 18.5. LaMelo plays Thu 8:00 PM, projected 22.5.")
    assert "Tyrese Maxey (14.2, Sat 7:00 PM)" in r and "whole week 10.3 points ahead" in r
    assert "the slot is then worth" not in r and "%" not in r           # the win-chance change is shown once, by the UI
    lock = plain_reason("LaMelo Ball", 30.0, 26.1, "LOCK", 0.5, 0.4, 150.0, 149.0, thu, None, None, None, 22.5, thu)
    assert lock.startswith("Lock 30.0. LaMelo plays Thu 8:00 PM, projected 22.5.") and "bank it" in lock
    # no own-game projection: still a sensible sentence
    assert plain_reason("A B", 10.0, 12.0, "WAIT", .3, .4, 1.0, 1.0, thu, None, None, None).startswith("Don't lock 10.0. Playing on")
