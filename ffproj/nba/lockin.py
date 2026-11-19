"""Lock-in decision engine for lock-in (optimal stopping) fantasy basketball leagues. Pure: no data loading.

Rules modeled (all confirmed): weeks run Mon-Sun; every starting slot scores ONE game; after a game a player
who STARTED it can be locked (that game's score is banked in that slot for the week, permanently); the lock
deadline is his next tipoff; an unlocked slot scores its occupant's most recent game played while starting
(rule 7, `rule7="started"`, now confirmed; `rule7="any"` keeps the looser reading as an option); unlocked starters
move freely between eligible slots, but benching a player (or letting his next game pass) forfeits the lock
on his earlier game.

Interface
---------
Inputs (dataclasses below): `Game`, `Player`, `WeekState`.
  * Game: tipoff datetime; status "final" (points, started, slot known), "in_progress" (started, slot known, plus
    `samples`) or "future" (`samples`: np.ndarray [n_sims], one fantasy-point draw per sim; sims share an index
    across players, so draws may be correlated). A DNP is just a 0 in the samples.
  * Player: pid, positions (PG/SG/SF/PF/C, several allowed), games.
  * WeekState: players, `now`, `locks` {slot_index: (pid, game_index)}, `slots` (default PG SG G SF PF F C UTIL UTIL).
  * opponent: a second WeekState (simulated with the same base policy) OR a week-total sample array [n_sims].
`advise(state, opponent, policy="rollout")` returns `Advice`:
  (a) `locks`: one `LockAdvice` per lockable player (action LOCK/WAIT, p_win and expected week points under each,
      `v_next` = the EV threshold, ev_action, reason). WAIT means "decline this game's score for good and play on";
      `p_win_defer` is the value of staying pending and deciding at the deadline with the base rule (information
      only helps, so it is >= the better of the two when the deadline is not imminent).
  (b) `lineup`: {slot_index: pid} for the unlocked slots on the next game day, `lineup_day`.
  (c) `p_win`, `total` summary of my week-total distribution (mean, sd, quantiles), `opp_total` likewise.

Algorithm
---------
1. `backward_induction`: exact single-player optimal stopping, V_k = E[X_k], V_j = E[max(X_j, V_{j+1})].
2. `_run`: a vectorized (all sims at once) lineup-level simulator of the rest of the week. Per game day:
   lock decisions for pending players whose deadline is today (base rule: lock iff banked >= V_next), then the
   starting lineup of the unlocked slots by a max-weight matching (weights = V_j - V_{j+1}, the marginal value of
   starting at game j; weights depend only on the player so a greedy over a transversal matroid is exact, and
   feasibility over the nested slots G/F/UTIL is an exact bipartite matching, cached), then games are played and
   starters become "pending" (slot reserved until the deadline). Week end: locked + pending banked scores, plus
   free players in leftover slots (`end_fill`) by their last started game.
3. `advise`: one-step lookahead rollout. For each pending decision the rest of the week is simulated twice
   (LOCK now / WAIT = release) under the base policy with common random numbers (same samples), P(win) =
   P(my total > opp total) + half the ties. Pending decisions are handled sequentially (earlier answers fixed).

Simplifications (documented, deliberate)
----------------------------------------
* Decisions happen at game-day starts; lineups are set once per game day (no intra-day moves).
* A slot reserved by a pending player is held until his deadline, and a no-games-left pending player is kept (lock
  is always right unless a bench player's value beats the banked score; that slot-opportunity cost is not modeled
  for players with no later game, except that WAIT releases the slot and the lineup logic then compares).
* Slots for newly started players come from the matching (most restrictive slot first); real recorded slots are
  used for games already played. The ev threshold for a player assumes he is started in his remaining games.
* In-progress games are treated as already started with sampled scores; the earlier game's lock has expired.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

import numpy as np

DEFAULT_SLOTS = ("PG", "SG", "G", "SF", "PF", "F", "C", "UTIL", "UTIL")
SLOT_ELIG = {"PG": ("PG",), "SG": ("SG",), "G": ("PG", "SG"), "SF": ("SF",), "PF": ("PF",),
             "F": ("SF", "PF"), "C": ("C",), "UTIL": ("PG", "SG", "SF", "PF", "C")}
BIG = 10 ** 6
EPS = 1e-6


@dataclass
class Game:
    tip: dt.datetime
    status: str = "future"            # "final" | "in_progress" | "future"
    points: float | None = None       # final games: actual fantasy points
    started: bool | None = None       # final / in_progress: was he in a starting slot during the game
    slot: int | None = None           # final / in_progress: slot index (into state.slots) he occupied
    samples: np.ndarray | None = None  # in_progress / future: [n_sims]


@dataclass
class Player:
    pid: str
    positions: tuple
    games: list = field(default_factory=list)


@dataclass
class WeekState:
    players: list
    now: dt.datetime
    locks: dict = field(default_factory=dict)   # {slot_index: (pid, game_index)}
    slots: tuple = DEFAULT_SLOTS


@dataclass
class LockAdvice:
    pid: str
    game_idx: int
    score: float
    deadline: dt.datetime | None
    action: str
    p_win_lock: float
    p_win_wait: float
    p_win_defer: float
    ev_lock: float
    ev_wait: float
    v_next: float
    ev_action: str
    reason: str


@dataclass
class Advice:
    locks: list
    lineup: dict
    lineup_day: dt.date | None
    p_win: float
    total: dict
    opp_total: dict | None


def backward_induction(samples: list) -> np.ndarray:
    """V[j] = value of being started from game j on with optimal locking. V[-1] = E[X_last]."""
    k = len(samples)
    V = np.zeros(k)
    if k == 0:
        return V
    V[k - 1] = float(np.mean(samples[k - 1]))
    for j in range(k - 2, -1, -1):
        V[j] = float(np.mean(np.maximum(samples[j], V[j + 1])))
    return V


def _summ(x: np.ndarray) -> dict:
    q = np.quantile(x, [0.05, 0.25, 0.5, 0.75, 0.95])
    return {"mean": float(x.mean()), "sd": float(x.std()), "q05": float(q[0]), "q25": float(q[1]),
            "q50": float(q[2]), "q75": float(q[3]), "q95": float(q[4])}


def win_prob(mine: np.ndarray, opp: np.ndarray) -> float:
    return float(np.mean((mine > opp) + 0.5 * (mine == opp)))


class _Slots:
    """Exact slot feasibility/assignment for nested eligibility (cached bipartite matching)."""

    def __init__(self, slots, positions):
        self.ns = len(slots)
        self.elig = []
        for pos in positions:
            m = 0
            for s, name in enumerate(slots):
                ok = SLOT_ELIG.get(name, ())
                if name == "UTIL" or set(pos) & set(ok):
                    m |= 1 << s
            self.elig.append(m)
        size = [sum(1 for e in self.elig if e >> s & 1) for s in range(self.ns)]
        self.order = sorted(range(self.ns), key=lambda s: (size[s], s))   # most restrictive slot first
        self._cache = {}

    def assign(self, mask, avail):
        key = (mask, avail)
        if key in self._cache:
            return self._cache[key]
        players = [p for p in range(len(self.elig)) if mask >> p & 1]
        slots = [s for s in self.order if avail >> s & 1]
        owner = {}

        def aug(p, seen):
            for s in slots:
                if s in seen or not (self.elig[p] >> s & 1):
                    continue
                seen.add(s)
                if s not in owner or aug(owner[s], seen):
                    owner[s] = p
                    return True
            return False

        players.sort(key=lambda p: bin(self.elig[p] & avail).count("1"))
        res = {}
        if all(aug(p, set()) for p in players):
            res = {p: s for s, p in owner.items()}
        else:
            res = None
        self._cache[key] = res
        return res

    def select(self, W, cand, avail):
        """Per-sim greedy max-weight feasible starter set. W [n,P] (w > 0 only), cand [n,P] bool, avail [n] int.
        Returns slot [n,P] int8 (-1 = not selected)."""
        n, P = W.shape
        Wm = np.where(cand & np.isfinite(W) & (W > 0), W, -np.inf)
        order = np.argsort(-Wm, axis=1, kind="stable")
        rows = np.arange(n)
        sel = np.zeros(n, np.int64)
        av = avail.astype(np.int64)
        for r in range(P):
            p = order[:, r]
            ok = np.isfinite(Wm[rows, p])
            if not ok.any():
                break
            trial = sel | (np.int64(1) << p.astype(np.int64))
            key = (trial << 10) | av
            uk, inv = np.unique(key, return_inverse=True)
            feas = np.array([self.assign(int(k) >> 10, int(k) & 1023) is not None for k in uk])[inv]
            sel = np.where(ok & feas, trial, sel)
        key = (sel << 10) | av
        uk, inv = np.unique(key, return_inverse=True)
        tab = np.full((len(uk), P), -1, np.int8)
        for i, k in enumerate(uk):
            a = self.assign(int(k) >> 10, int(k) & 1023)
            for p, s in a.items():
                tab[i, p] = s
        return tab[inv]


class _Team:
    """A WeekState compiled to arrays for n sims."""

    def __init__(self, state: WeekState, n: int):
        self.n, self.state = n, state
        self.P = len(state.players)
        self.pids = [p.pid for p in state.players]
        self.slots = state.slots
        self.sl = _Slots(state.slots, [p.positions for p in state.players])
        self.full = (1 << len(state.slots)) - 1
        fut_dates = set()
        self.fut, self.inprog, self.init_lock, self.init_pend = [], {}, {}, {}
        self.standing_st = np.full(self.P, np.nan)
        self.standing_any = np.full(self.P, np.nan)
        for i, p in enumerate(state.players):
            for g in p.games:
                if g.status == "future":
                    fut_dates.add(g.tip.date())
        self.days = sorted(fut_dates)
        didx = {d: k for k, d in enumerate(self.days)}
        self.gdays, self.gx, self.gidx, self.gtip = [], [], [], []
        locked_pids = {pid: (s, gi) for s, (pid, gi) in state.locks.items()}
        used = {}
        for i, p in enumerate(state.players):
            games = sorted(p.games, key=lambda g: g.tip)
            if p.games != games:
                raise ValueError("games must be sorted by tipoff")
            fut = [g for g in games if g.status == "future"]
            self.gdays.append([didx[g.tip.date()] for g in fut])
            self.gx.append([np.asarray(g.samples, float)[:n] for g in fut])
            self.gtip.append([g.tip for g in fut])
            self.gidx.append({d: k for k, d in enumerate(self.gdays[-1])})
            prog = [g for g in games if g.status == "in_progress"]
            finals = [g for g in games if g.status == "final"]
            for g in finals:
                if g.started and g.points is not None:
                    self.standing_st[i] = g.points
                if g.points is not None:
                    self.standing_any[i] = g.points
            if p.pid in locked_pids:
                s, gi = locked_pids[p.pid]
                self.init_lock[i] = (s, float(games[gi].points))
                used[s] = p.pid
                continue
            if prog:
                g = prog[0]
                self.inprog[i] = (np.asarray(g.samples, float)[:n], bool(g.started), g.slot)
                continue
            if finals and finals[-1].started and finals[-1].points is not None:
                self.init_pend[i] = (finals[-1].slot, float(finals[-1].points))
        # reserve slots for locks / pending / in-progress starters
        self.res = {}
        for i, (s, _) in self.init_lock.items():
            self.res[i] = s
        for i, (s, _) in self.init_pend.items():
            if s is None:
                raise ValueError("final started game needs its slot")
            self.res[i] = s
        for i, (x, st, s) in self.inprog.items():
            if st:
                if s is None:
                    raise ValueError("in-progress started game needs its slot")
                self.res[i] = s
        if len(set(self.res.values())) != len(self.res):
            raise ValueError("two players claim the same slot")
        self.avail0 = self.full
        for s in self.res.values():
            self.avail0 &= ~(1 << s)

    def vtab(self, mode):
        out = []
        for i in range(self.P):
            xs = self.gx[i]
            if mode == "never":
                out.append(np.full(len(xs), float(xs[-1].mean())) if xs else np.zeros(0))
            elif mode == "first":
                out.append(np.array([float(x.mean()) for x in xs]))
            else:
                out.append(backward_induction(xs))
        return out


def _run(tm: _Team, mode="ev", decisions=None, rule7="started", end_fill=True, trace=None):
    """Simulate the rest of the week for all sims under base policy `mode` ("ev" | "never" | "first").
    decisions: {pid: "lock"|"release"|"defer"} for players pending at `now`. Returns totals [n]."""
    n, P, sl = tm.n, tm.P, tm.sl
    decisions = decisions or {}
    V = tm.vtab(mode)
    wg = []
    for i in range(P):
        v = V[i]
        if mode == "first":      # lock-first starts the best players: value = this game's mean
            w = [float(tm.gx[i][g].mean()) for g in range(len(v))]
        else:
            w = [float(v[g] - (v[g + 1] if g + 1 < len(v) else 0.0)) + EPS * float(tm.gx[i][g].mean())
                 for g in range(len(v))]
        wg.append(w)
    locked = np.zeros((n, P), bool)
    lock_sc = np.zeros((n, P))
    pend = np.zeros((n, P), bool)
    pS = np.zeros((n, P))
    rs = np.full((n, P), -1, np.int64)
    st = np.tile(tm.standing_st, (n, 1))
    anyg = np.tile(tm.standing_any, (n, 1))
    avail = np.full(n, tm.avail0, np.int64)
    pdd = np.full(P, BIG)
    dflt = {"ev": "defer", "never": "release", "first": "lock"}[mode]

    def reserve(i, mask, slot, S):
        pend[mask, i] = True
        pS[mask, i] = S[mask] if np.ndim(S) else S
        rs[mask, i] = slot[mask] if np.ndim(slot) else slot

    for i, (s, sc) in tm.init_lock.items():
        locked[:, i] = True
        lock_sc[:, i] = sc
        rs[:, i] = s
    for i, (s, S) in tm.init_pend.items():
        d = decisions.get(tm.pids[i], dflt)
        pdd[i] = tm.gdays[i][0] if tm.gdays[i] else BIG
        if d == "lock":
            locked[:, i] = True
            lock_sc[:, i] = S
            rs[:, i] = s
        elif d == "release":
            avail |= (1 << s)
        else:
            pend[:, i] = True
            pS[:, i] = S
            rs[:, i] = s
    # in-progress games (previous lock expired)
    for i, (x, started, s) in tm.inprog.items():
        anyg[:, i] = x
        if started:
            st[:, i] = x
            keep = mode != "never" or not tm.gdays[i]
            if keep:
                pend[:, i] = True
                pS[:, i] = x
                rs[:, i] = s
                pdd[i] = tm.gdays[i][0] if tm.gdays[i] else BIG
            else:
                avail |= (1 << s)
    ar = np.arange(n)
    for d in range(len(tm.days)):
        # 1. lock decisions at the deadline
        for i in range(P):
            if pdd[i] != d or not pend[:, i].any():
                continue
            g = tm.gidx[i][d]
            if mode == "ev":
                lk = pend[:, i] & (pS[:, i] >= V[i][g])
            elif mode == "first":
                lk = pend[:, i].copy()
            else:
                lk = np.zeros(n, bool)
            locked[:, i] |= lk
            lock_sc[lk, i] = pS[lk, i]
            rel = pend[:, i] & ~lk
            avail[rel] |= np.left_shift(np.int64(1), rs[rel, i])
            rs[rel, i] = -1
            pend[:, i] = False
        # 2. lineup of the free players
        free = ~locked & ~pend
        W = np.full((n, P), -np.inf)
        cand = np.zeros((n, P), bool)
        standing = st if rule7 == "started" else anyg
        for i in range(P):
            if d in tm.gidx[i]:
                W[:, i] = wg[i][tm.gidx[i][d]]
                cand[:, i] = free[:, i]
            elif not tm.gdays[i] or tm.gdays[i][-1] < d:
                W[:, i] = standing[:, i]
                cand[:, i] = free[:, i] & ~np.isnan(standing[:, i])
        slot = sl.select(np.nan_to_num(W, nan=-np.inf), cand, avail)
        if d == 0 and trace is not None:
            trace["slot"] = slot
        # 3. play the day
        for i in range(P):
            if d not in tm.gidx[i]:
                continue
            g = tm.gidx[i][d]
            X = tm.gx[i][g]
            started = (slot[:, i] >= 0) & free[:, i]
            st[started, i] = X[started]
            anyg[free[:, i], i] = X[free[:, i]]
            later = g + 1 < len(tm.gdays[i])
            if mode != "never" or not later:
                new = started
                if new.any():
                    pend[new, i] = True
                    pS[new, i] = X[new]
                    rs[new, i] = slot[new, i]
                    avail[new] &= ~np.left_shift(np.int64(1), slot[new, i].astype(np.int64))
                    pdd[i] = tm.gdays[i][g + 1] if later else BIG
    total = (lock_sc * locked).sum(1) + (pS * pend).sum(1)
    if end_fill:
        free = ~locked & ~pend
        standing = st if rule7 == "started" else anyg
        cand = free & ~np.isnan(standing)
        slot = sl.select(np.nan_to_num(standing, nan=-np.inf), cand, avail)
        total = total + np.where(slot >= 0, np.nan_to_num(standing), 0.0).sum(1)
    return total


def _opp_totals(opp, n):
    if isinstance(opp, WeekState):
        return _run(_Team(opp, n), "ev")
    a = np.asarray(opp, float)
    return a[:n]


def advise(state: WeekState, opponent, policy: str = "rollout", rule7: str = "started",
           end_fill: bool = True, tie_tol: float = 1e-3) -> Advice:
    """See module docstring. policy: "rollout" (win-prob lookahead), "ev" (threshold), "never", "first"."""
    first = [g for p in state.players for g in p.games if g.samples is not None]
    n = len(first[0].samples) if first else (len(opponent) if not isinstance(opponent, WeekState) else 1)
    mode = {"rollout": "ev", "ev": "ev", "never": "never", "first": "first"}[policy]
    tm = _Team(state, n)
    opp = _opp_totals(opponent, n)
    kw = dict(rule7=rule7, end_fill=end_fill)
    pend_ids = sorted(tm.init_pend, key=lambda i: tm.gdays[i][0] if tm.gdays[i] else BIG)
    decisions, advs = {}, []
    for i in pend_ids:
        pid = tm.pids[i]
        s, S = tm.init_pend[i]
        v_next = float(tm.vtab("ev")[i][0]) if tm.gdays[i] else 0.0
        ev_action = "LOCK" if S >= v_next else "WAIT"
        res = {}
        for name, dec in (("lock", "lock"), ("wait", "release"), ("defer", "defer")):
            t = _run(tm, mode, {**decisions, pid: dec}, **kw)
            res[name] = (win_prob(t, opp), float(t.mean()))
        if policy == "rollout":
            diff = res["lock"][0] - res["wait"][0]
            action = ev_action if abs(diff) < tie_tol else ("LOCK" if diff > 0 else "WAIT")
        elif policy == "ev":
            action = ev_action
        else:
            action = "LOCK" if policy == "first" else "WAIT"
        decisions[pid] = "lock" if action == "LOCK" else "release"
        game_idx = max(k for k, g in enumerate(state.players[i].games) if g.status == "final")
        dl = tm.gtip[i][0] if tm.gdays[i] else None
        reason = (f"Banked {S:.1f} vs value of playing on {v_next:.1f} (EV threshold -> {ev_action}). "
                  f"P(win) lock {res['lock'][0]:.1%} vs wait {res['wait'][0]:.1%}; expected week points "
                  f"{res['lock'][1]:.1f} vs {res['wait'][1]:.1f}. ")
        if dl is None:
            reason += "No games left: nothing to wait for, locking secures the slot."
        else:
            reason += f"Deadline {dl:%a %H:%M}; deciding later (defer) gives {res['defer'][0]:.1%}."
        advs.append(LockAdvice(pid, game_idx, S, dl, action, res["lock"][0], res["wait"][0], res["defer"][0],
                               res["lock"][1], res["wait"][1], v_next, ev_action, reason))
    # lineup / projection under the recommendations (pending players with later deadlines stay reserved)
    next_dd = min((g[0] for g in tm.gdays if g), default=None)
    dec2 = {}
    for a in advs:
        i = tm.pids.index(a.pid)
        dd = tm.gdays[i][0] if tm.gdays[i] else BIG
        dec2[a.pid] = decisions[a.pid] if dd == next_dd else ("lock" if a.action == "LOCK" else "defer")
    trace = {}
    totals = _run(tm, mode, dec2, trace=trace, **kw)
    lineup = {}
    if "slot" in trace:
        rows, counts = np.unique(trace["slot"], axis=0, return_counts=True)
        row = rows[np.argmax(counts)]
        lineup = {int(s): tm.pids[p] for p, s in enumerate(row) if s >= 0}
    return Advice(advs, lineup, tm.days[0] if tm.days else None, win_prob(totals, opp), _summ(totals),
                  _summ(opp))
