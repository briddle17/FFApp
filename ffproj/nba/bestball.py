"""Best ball: nobody sets a lineup, the best valid lineup is taken automatically each scoring period.

Rules modeled (what Sleeper's best-ball help article says for football, assumed for basketball; see
ffproj.nba.formats): after the period ends the league takes the top-scoring valid lineup from the whole roster
(IR and taxi excluded). `period="week"` (default; Sleeper NBA weeks are Mon-Sun): a player's score is the SUM of his
games that week, and one lineup is chosen for the week. `period="day"`: a lineup per game day from that day's scores.
No locks, no waiting, no lineup moves: a roster's value is purely WHO is on it, which is why everything here is
"expected best-lineup total" and the marginal change from adding or dropping a player.

Mechanics. Per sim the best lineup is a max-weight feasible set over the slots (PG SG G SF PF F C UTIL UTIL): the
slot-eligibility structure is a transversal matroid, so taking players in score order and keeping each one that stays
feasible is exact. That is the same matcher the lock-in engine uses (`lockin._Slots.select`), run on simulated period
scores with nothing locked. Scores get a large constant added for ranking (so a rare negative score is still placed
when a slot would otherwise stay empty); the total is the sum of the real scores. A player with no game in the period
is simply not a candidate.

Known simplifications (documented, deliberate): technicals / flagrants are not simulated (the box score has none);
a player's week is the sum of independent per-game samples that share their sim index (the model's game-level
correlations survive, a player's own game-to-game correlation is whatever the model has); final games use the real
box line scored with the league weights.
"""
from __future__ import annotations

import datetime as dt
from functools import lru_cache

import numpy as np

from . import lockin
from . import model as M
from .scoring import NbaScoring

OFFSET = 1000.0
_slot_cache: dict = {}


def slots_for(slots, positions) -> "lockin._Slots":
    """A cached slot matcher for these slots and player position tuples (its assignment cache is reused)."""
    key = (tuple(slots), tuple(tuple(p) for p in positions))
    if key not in _slot_cache:
        if len(_slot_cache) > 400:
            _slot_cache.clear()
        _slot_cache[key] = lockin._Slots(tuple(slots), [tuple(p) or ("PG", "SG", "SF", "PF", "C") for p in positions])
    return _slot_cache[key]


_POS = ("PG", "SG", "SF", "PF", "C")
_TSETS = np.arange(32)                      # every subset T of the five positions, as a bitmask


def _pos_mask(pos) -> int:
    m = 0
    for p in pos or _POS:
        if p in _POS:
            m |= 1 << _POS.index(p)
    return m or 31


@lru_cache(maxsize=None)
def _inc(pos: tuple) -> np.ndarray:
    """Which of the 32 position subsets T a player with these positions lies inside (his counter increments)."""
    m = _pos_mask(pos)
    return np.array([1 if (m & ~T) == 0 else 0 for T in _TSETS], np.int16)


@lru_cache(maxsize=None)
def _caps(slots: tuple) -> np.ndarray:
    """cap[T] = number of slots a player whose positions lie inside T could use (slots touching T)."""
    el = [sum(1 << _POS.index(p) for p in lockin.SLOT_ELIG[s]) for s in slots]
    return np.array([sum(1 for e in el if e & T) for T in _TSETS])


def best_lineup(scores: np.ndarray, has: np.ndarray, slots, positions) -> np.ndarray:
    """[n, P] period scores, [P] (or [n, P]) has-a-game flags -> selected [n, P] bool: the best valid lineup per sim.

    Exact greedy over a transversal matroid, vectorised across sims. A set of players fits the slots iff Hall's
    condition holds for every subset T of positions: the players whose positions all lie in T are at most the slots
    that touch T (32 counters per sim, so a feasibility check is one comparison, no matching)."""
    n, P = scores.shape
    if P == 0:
        return np.zeros((n, 0), bool)
    cand = np.broadcast_to(np.asarray(has, bool), (n, P))
    W = np.where(cand, scores + OFFSET, -np.inf)
    inc = np.stack([_inc(tuple(pos)) for pos in positions])               # [P, 32]
    cap = _caps(tuple(slots)).astype(np.int16)
    order = np.argsort(-W, axis=1, kind="stable")
    rows = np.arange(n)
    cnt = np.zeros((n, 32), np.int16)
    sel = np.zeros((n, P), bool)
    for r in range(P):
        p = order[:, r]
        ok = np.isfinite(W[rows, p])
        if not ok.any():
            break
        new = cnt + inc[p]
        fit = ok & (new <= cap).all(1)
        cnt = np.where(fit[:, None], new, cnt)
        sel[rows[fit], p[fit]] = True
    return sel


def _summ(x: np.ndarray) -> dict:
    q = np.quantile(x, [0.1, 0.25, 0.5, 0.75, 0.9])
    return {"mean": round(float(x.mean()), 2), "sd": round(float(x.std()), 2), "p10": round(float(q[0]), 1),
            "p25": round(float(q[1]), 1), "p50": round(float(q[2]), 1), "p75": round(float(q[3]), 1),
            "p90": round(float(q[4]), 1)}


class Pool:
    """Fantasy-point samples of a set of players (PLines) by game day, for one set of weeks.

    `D[date]` = [n, P] fantasy points of each player's game(s) that day (0 where none), `H[date]` = [P] has a game.
    Subsets of players are addressed by column indices (`cols`), so adding / dropping a player is a different `cols`."""

    def __init__(self, lines: list, scoring: NbaScoring, slots, period: str = "week", n: int | None = None,
                 dates: list | None = None):
        self.lines, self.slots, self.period = lines, tuple(slots), period
        n = n or next((g.stats.shape[0] for pl in lines for g in pl.games), 1)
        self.n = n
        days = set(dates or [])
        for pl in lines:
            days |= {g.tip.date() for g in pl.games}
        self.dates = sorted(days)
        didx = {d: i for i, d in enumerate(self.dates)}
        self.D = np.zeros((len(self.dates), n, len(lines)))
        self.H = np.zeros((len(self.dates), len(lines)), bool)
        for j, pl in enumerate(lines):
            for g in pl.games:
                i = didx[g.tip.date()]
                self.D[i, :, j] += M.fantasy(np.asarray(g.stats, float)[:n], scoring)
                self.H[i, j] = True
        self.pos = [pl.positions for pl in lines]

    def periods(self) -> list:
        """[(label, day indices)]: one period for the week, or one per game day."""
        if self.period == "day":
            return [(d.isoformat(), [i]) for i, d in enumerate(self.dates)]
        return [("week", list(range(len(self.dates))))]

    def run(self, cols: list, want_days: bool = False):
        """Best-lineup total per sim for the players `cols`. Returns (total [n], sel_count [P_cols] share of sims
        in the lineup, days [D, n] points the best lineup got on each game day (when want_days), sel [n, len(cols)]
        bool: in the lineup in at least one period)."""
        cols = list(cols)
        total = np.zeros(self.n)
        days = np.zeros((len(self.dates), self.n)) if want_days else None
        ever = np.zeros((self.n, len(cols)), bool)
        if not cols:
            return total, np.zeros(0), days, ever
        pos = [self.pos[c] for c in cols]
        D, H = self.D[:, :, cols], self.H[:, cols]
        for _, idx in self.periods():
            if not idx:
                continue
            sc, has = D[idx].sum(0), H[idx].any(0)
            sel = best_lineup(sc, has, self.slots, pos)
            total += (sc * sel).sum(1)
            ever |= sel
            if want_days:
                for i in idx:
                    days[i] += (D[i] * sel).sum(1)
        return total, ever.mean(0), days, ever


def expected_total(pool: Pool, cols) -> float:
    return float(pool.run(cols)[0].mean())


def outlook(pool: Pool, scoring_name: str = "") -> dict:
    """The roster's expected best-lineup total for the period set in `pool`, its range and by-day split."""
    cols = list(range(len(pool.lines)))
    total, share, days, ever = pool.run(cols, want_days=True)
    by_day = [{"date": d.isoformat(), "mean": round(float(days[i].mean()), 1),
               "p10": round(float(np.quantile(days[i], 0.1)), 1), "p90": round(float(np.quantile(days[i], 0.9)), 1),
               "players_with_games": int(pool.H[i].sum())} for i, d in enumerate(pool.dates)]
    players = []
    for k, pl in enumerate(pool.lines):
        scores = pool.D[:, :, k].sum(0)
        players.append({"id": pl.pid, "name": pl.name, "team": pl.team, "positions": list(pl.positions),
                        "injury": pl.injury, "games": int(pool.H[:, k].sum()),
                        "exp_points": round(float(scores.mean()), 1), "p_in_lineup": round(float(share[k]), 3),
                        "exp_counted": round(float((scores * ever[:, k]).mean()), 1)})
    players.sort(key=lambda p: -p["exp_counted"])
    return {"total": _summ(total), "by_day": by_day, "players": players}


def drop_costs(pool: Pool, base: float) -> dict:
    """{column: expected best total lost if that player were cut}."""
    cols = list(range(len(pool.lines)))
    return {c: base - expected_total(pool, [x for x in cols if x != c]) for c in cols}


def dates_of_week(week: int):
    from .calendar import week_range
    lo, hi = week_range(week)
    return [lo + dt.timedelta(days=i) for i in range((hi - lo).days + 1)]
