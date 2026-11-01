"""Shared simulation core: fast lineups (Scorer) and one correlated draw per player per week (WeekSim),
used by the league analyzer, the trade calculator and the trade finder.

Lineups. Scorer._fill sets a lineup in one vectorized pass: dedicated slots take the best at the position,
then flex-type slots, narrowest eligibility first, take the best eligible player left. For the nested slot
structures leagues use (FLEX inside SUPERFLEX, ...) that is the same lineup the exact Hungarian optimizer
picks (checked in tests), at a fraction of the cost, so it can be run per simulated week.

Availability (ffproj.injuries). Projections are calibrated against outcomes that already include missed games
(ROS backtest: players play ~78% of remaining weeks, yet projections land within ~2% of actual points), so the
average chance of missing time is already in every projection. The simulation does not lower that mean; it
turns it into all-or-nothing weeks: a healthy player misses a week with the position's injury chance and, when
he plays, is worth proj / P(no new-injury absence) so his expected total is unchanged. Known injuries are new
information and do change the mean: a player's expected points in a week are P(back from his current injury)
x his healthy projection (weeks he is projected to sit borrow the projection from his first week back).
Each simulated week, every team starts its best available players, so bench depth finally counts.

Quarterback changes. Projections name one starting QB per game and give the backup mop-up volume. Each
projection row also carries the team's primary QB (`qb1`), whether he starts in that projection (`qb1_starts`)
and every player's number in the flipped situation (`proj_alt`: the backup starting, or the injured primary
back). In a simulated week where the primary QB's availability differs from the projection's, his whole team
uses the flipped numbers, so a backup QB scores like a starter in exactly the weeks the starter misses.
Expected points mix the two by the primary QB's chance of playing (expected_points).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .leagues.base import League
from .optimizer import ELIGIBLE

SD_Z = 2.5631       # P90 - P10 of a normal = 2.5631 sd


def expected_points(healthy: np.ndarray, alt: np.ndarray, qbr: np.ndarray, qb_in: np.ndarray,
                    p_back: np.ndarray, q: np.ndarray) -> np.ndarray:
    """(players, weeks) expected points: P(back from a known injury) x [P(team's primary QB plays) x the
    numbers with him in + P(he does not) x the numbers without him]. `healthy`/`alt`: the projection and the
    flipped-QB projection; `qbr`: row of the player's primary QB (-1: no flip); `qb_in`: whether he plays in
    `healthy`. P(primary QB plays) = his P(back) x P(no new injury). The QB himself only scores with him in."""
    n, W = healthy.shape
    has = qbr >= 0
    r = np.where(has, qbr, 0)
    cols = np.arange(W)[None, :]
    a = np.where(has, p_back[r, cols] * q[r, cols], 1.0)
    h_in = np.where(qb_in, healthy, alt)
    h_out = np.where(qb_in, alt, healthy)
    own = has & (qbr == np.arange(n)[:, None])
    mix = np.where(own, h_in, np.where(has, a * h_in + (1 - a) * h_out, healthy))
    return p_back * mix


class Scorer:
    """Fast lineups for every remaining week, for any roster. With `avail`, `pts` is the expected value
    (known injuries priced in) and `play` the value when he plays in a simulated week."""

    def __init__(self, league: League, projs: dict[int, pd.DataFrame], values: pd.DataFrame | None = None,
                 extra_ids=(), avail=None):
        self.weeks = sorted(projs)
        self.week0 = self.weeks[0]
        self.slots = [s for s in league.lineup_slots if s not in ("BENCH", "IR")]
        ids = {s.player_id for t in league.teams.values() for s in t.roster if s.player_id} | set(extra_ids)
        # Primary QBs of the players' teams, rostered or not: their availability decides the flips.
        for w in self.weeks[1:]:
            if "qb1" in projs[w]:
                p = projs[w]
                ids |= set(p.qb1[p.player_id.isin(ids) & p.qb1.notna()])
        ids = sorted(ids)
        self.ids = ids
        self.idx = {p: i for i, p in enumerate(ids)}
        n, W = len(ids), len(self.weeks)
        self.pts = np.zeros((n + 1, W))   # last row = unknown player (0)
        self.var = np.zeros((n + 1, W))
        self.has_game = np.zeros((n + 1, W), bool)
        self.pos = np.array([""] * (n + 1), dtype=object)
        self.locked0 = np.zeros(n + 1, bool)
        self.final0 = np.zeros(n + 1, bool)
        self.alt = np.zeros((n + 1, W))               # flipped-QB projection (see module docstring)
        self.qbr = np.full((n + 1, W), -1, int)       # row of the player's primary QB, -1 = no flip
        self.qb_in = np.ones((n + 1, W), bool)        # the primary QB plays in `pts`
        for j, w in enumerate(self.weeks):
            p = projs[w].drop_duplicates("player_id").set_index("player_id").reindex(ids)
            locked = p.locked.fillna(False).astype(bool).to_numpy()
            final = locked & p.actual.notna().to_numpy() if "actual" in p else locked
            proj = p.proj.fillna(0.0).to_numpy()
            self.pts[:n, j] = np.where(final, p.actual.fillna(0.0).to_numpy() if "actual" in p else proj, proj)
            sd = ((p.p90 - p.p10) / SD_Z).fillna(0.0).to_numpy() if "p90" in p else np.zeros(n)
            self.var[:n, j] = np.where(final, 0.0, sd ** 2)
            game = p.game_id.notna().to_numpy().copy() if "game_id" in p else np.ones(n, bool)
            if "injury" in p:
                game &= (p.injury.fillna("") != "BYE").to_numpy()
            self.has_game[:n, j] = game
            self.alt[:n, j] = self.pts[:n, j]
            if j > 0 and "qb1" in p:
                flip = p.qb1.notna().to_numpy() & ~final
                self.alt[:n, j] = np.where(flip, p.proj_alt.fillna(0.0).to_numpy(), self.pts[:n, j])
                self.qbr[:n, j] = np.where(flip, [self.idx.get(q, -1) if isinstance(q, str) else -1
                                                  for q in p.qb1], -1)
                self.qb_in[:n, j] = np.where(flip, p.qb1_starts.fillna(True).astype(bool).to_numpy(), True)
            pos = p.position.to_numpy()
            need = (self.pos[:n] == "") & pd.notna(pos)
            self.pos[:n][need] = pos[need]
            if j == 0:
                # Game already played (a bye week is not a lock: there is nothing to score either way).
                self.locked0[:n] = locked & game
                self.final0[:n] = final
        roster_pos = {s.player_id: s.position for t in league.teams.values() for s in t.roster if s.player_id}
        for p_, i in self.idx.items():
            if not self.pos[i]:
                self.pos[i] = roster_pos.get(p_, "")
        self.value = {} if values is None else dict(zip(values.player_id, values.value.fillna(0.0)))
        self.avail = avail
        self.healthy = self.pts.copy()
        self.play = self.pts.copy()
        self.play_alt = self.alt.copy()
        if avail is not None and W > 1:
            self._apply_availability(avail)

    def _apply_availability(self, avail) -> None:
        n, W = len(self.ids), len(self.weeks)
        known = np.zeros((n + 1, W))
        for pid, p in avail.p_out.items():
            i = self.idx.get(pid)
            if i is None:
                continue
            known[i] = np.asarray(p, float)[:W] if len(p) >= W else np.pad(p, (0, W - len(p)), mode="edge")
            # Weeks he is projected to sit: borrow the projection from his first week back.
            nxt = 0.0
            for j in range(W - 1, 0, -1):
                if self.healthy[i, j] > 0:
                    nxt = self.healthy[i, j]
                elif self.has_game[i, j]:
                    self.healthy[i, j] = nxt
        known[:, 0] = 0.0  # this week is already in the projections
        self.p_back = 1.0 - known
        curves = {p: avail.healthy_curve(p, W) for p in set(self.pos)}
        self.q = np.stack([curves[p] for p in self.pos]) if n + 1 else np.ones((0, W))
        self.pts[:, 1:] = expected_points(self.healthy, self.alt, self.qbr, self.qb_in, self.p_back, self.q)[:, 1:]
        self.play[:, 1:] = self.healthy[:, 1:] / np.maximum(self.q[:, 1:], 1e-6)
        self.play_alt[:, 1:] = self.alt[:, 1:] / np.maximum(self.q[:, 1:], 1e-6)

    def rows(self, pids) -> np.ndarray:
        return np.array([self.idx.get(p, len(self.idx)) for p in pids], int)

    @staticmethod
    def _fill(pts: np.ndarray, pos: np.ndarray, slots: list[str]) -> np.ndarray:
        """(rows, cols) points -> (rows, cols) starter mask; a column is a week or a simulated week."""
        r, W = pts.shape
        mask = np.zeros((r, W), bool)
        if r == 0 or not slots:
            return mask
        cols = np.arange(W)
        single, multi = {}, []
        for s in slots:
            if len(ELIGIBLE.get(s, {s})) == 1:
                single[s] = single.get(s, 0) + 1
            else:
                multi.append(s)
        multi.sort(key=lambda s: len(ELIGIBLE[s]))
        order, ptr = {}, {}
        for p in set(pos):
            m = np.where(pos == p)[0]
            o = np.argsort(-pts[m], axis=0, kind="stable")
            order[p] = m[o]                     # (k, W) row indices, best first per column
            ptr[p] = np.zeros(W, int)
        for s, k in single.items():
            if s not in order:
                continue
            take = min(k, len(order[s]))
            sel = order[s][:take]
            ok = pts[sel, cols] > -1e8
            mask[sel[ok], np.broadcast_to(cols, sel.shape)[ok]] = True
            ptr[s][:] = take
        for s in multi:
            elig = [p for p in ELIGIBLE[s] if p in order]
            if not elig:
                continue
            cand = np.full((len(elig), W), -np.inf)
            row = np.zeros((len(elig), W), int)
            for a, p in enumerate(elig):
                ok = ptr[p] < len(order[p])
                i = np.minimum(ptr[p], len(order[p]) - 1)
                row[a] = order[p][i, cols]
                cand[a] = np.where(ok, pts[row[a], cols], -np.inf)
            best = np.argmax(cand, axis=0)
            got = cand[best, cols]
            has = np.isfinite(got) & (got > 0)
            mask[row[best, cols][has], cols[has]] = True
            for a, p in enumerate(elig):
                ptr[p] += (best == a) & has
        return mask

    def pick(self, spots, zero0: set | None = None) -> tuple[np.ndarray, np.ndarray]:
        """Active roster spots -> (rows, starter mask (rows, weeks)). Week 0 respects platform locks: a starter
        whose game is final keeps his slot, a benched one stays benched; `zero0` = player ids that cannot score
        this week (traded in after their game)."""
        spots = [s for s in spots if s.slot not in ("IR", "TAXI")]
        rows = self.rows([s.player_id for s in spots])
        pts = self.pts[rows].copy()
        pos = self.pos[rows]
        mask = self._fill(pts, pos, self.slots)
        # Week 0 again, with locks (only when this roster has a finished game or a just-arrived player in it).
        if not self.final0[rows].any() and not (zero0 and any(s.player_id in zero0 for s in spots)):
            return rows, mask
        p0 = pts[:, :1].copy()
        slots0 = list(self.slots)
        fixed = np.zeros(len(rows), bool)
        for k, s in enumerate(spots):
            if zero0 and s.player_id in zero0:
                p0[k] = -1e9
            elif self.final0[rows[k]]:
                if s.starter and s.slot in slots0:
                    slots0.remove(s.slot)
                    fixed[k] = True
                    p0[k] = -1e9
                elif not s.starter:
                    p0[k] = -1e9
        m0 = self._fill(p0, pos, slots0)[:, 0] | fixed
        mask[:, 0] = m0
        return rows, mask

    def totals(self, rows: np.ndarray, mask: np.ndarray, zero0: np.ndarray | None = None):
        pts = np.where(mask, self.pts[rows], 0.0)
        if zero0 is not None:
            pts[zero0, 0] = 0.0
        return pts.sum(axis=0), np.where(mask, self.var[rows], 0.0).sum(axis=0)

    def lineup(self, rows: np.ndarray, zero0: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
        """(points per week, variance per week) of the best lineup from these rows (no lock handling)."""
        pts = self.pts[rows].copy()
        if zero0 is not None and len(zero0):
            pts[np.isin(rows, zero0), 0] = 0.0
        mask = self._fill(pts, self.pos[rows], self.slots)
        return np.where(mask, pts, 0.0).sum(axis=0), np.where(mask, self.var[rows], 0.0).sum(axis=0)


class WeekSim:
    """One correlated draw per player per week, shared by every version of the league (common random numbers),
    plus (with availability) who is available in each simulated week."""

    def __init__(self, sc: Scorer, projs: dict[int, pd.DataFrame], vm, n_sims: int, seed: int = 0):
        self.sc, self.n_sims = sc, n_sims
        n, W = len(sc.ids), len(sc.weeks)
        self.sims = []
        for j, w in enumerate(sc.weeks):
            p = projs[w].drop_duplicates("player_id").set_index("player_id").reindex(sc.ids).reset_index()
            p["proj"] = sc.play[:n, j]  # what he scores when he plays (equals proj without availability)
            keep = (p.position.notna() & (p.proj > 0) | p.locked.fillna(False).astype(bool)).to_numpy()
            s = np.zeros((n_sims, n + 1), np.float32)
            if keep.any():
                s[:, np.where(keep)[0]] = vm.simulate(p[keep].reset_index(drop=True), n_sims=n_sims,
                                                      seed=seed + w).astype(np.float32)
            self.sims.append(s)
        self.avail = None
        if sc.avail is not None and W > 1:
            a = sc.avail.draw(sc.ids, sc.has_game[:n], n_sims, seed)          # (n_sims, n, W)
            self.avail = np.concatenate([a, np.ones((n_sims, 1, W), bool)], axis=1)
        # Draws of the flipped-QB numbers, only for players whose number changes: (n_sims, k) per week, and
        # each player's column in it (-1 = same as his normal draw).
        self.alt_sims, self.alt_col = [], []
        for j, w in enumerate(sc.weeks):
            col = np.full(n + 1, -1, int)
            diff = np.where((sc.qbr[:n, j] >= 0) & ~np.isclose(sc.play_alt[:n, j], sc.play[:n, j]))[0]
            s = np.zeros((n_sims, len(diff)), np.float32)
            if self.avail is not None and j > 0 and len(diff):
                col[diff] = np.arange(len(diff))
                p = projs[w].drop_duplicates("player_id").set_index("player_id").reindex(
                    [sc.ids[i] for i in diff]).reset_index()
                p["proj"] = sc.play_alt[diff, j]
                keep = (p.position.notna() & (p.proj > 0)).to_numpy()
                if keep.any():
                    s[:, np.where(keep)[0]] = vm.simulate(p[keep].reset_index(drop=True), n_sims=n_sims,
                                                          seed=seed + w + 500).astype(np.float32)
            self.alt_sims.append(s)
            self.alt_col.append(col)

    def team(self, spots, zero0: set | None = None) -> tuple[dict, dict]:
        """({week: (n_sims,) points}, {week: expected lineup points}) for one roster."""
        sc = self.sc
        rows, mask = sc.pick(spots, zero0)
        scores, exp = {}, {}
        for j, w in enumerate(sc.weeks):
            if j == 0 or self.avail is None:
                m = mask[:, j]
                scores[w] = self.sims[j][:, rows[m]].sum(axis=1)
                exp[w] = float(sc.pts[rows[m], j].sum())
                continue
            # This simulated week: best lineup among the players available in it, on the flipped-QB numbers
            # where the team's primary QB's availability differs from the projection's.
            val = np.repeat(sc.play[rows, j][:, None], self.n_sims, axis=1)       # (r, n_sims)
            draws = self.sims[j][:, rows]                                         # (n_sims, r)
            qr = sc.qbr[rows, j]
            f = np.where(qr >= 0)[0]
            if len(f):
                use = (self.avail[:, qr[f], j] != sc.qb_in[rows[f], j]).T          # (k, n_sims)
                val[f] = np.where(use, sc.play_alt[rows[f], j][:, None], val[f])
                ac = self.alt_col[j][rows[f]]
                g = ac >= 0
                if g.any():
                    draws = draws.copy()
                    draws[:, f[g]] = np.where(use[g].T, self.alt_sims[j][:, ac[g]], draws[:, f[g]])
            V = np.where(self.avail[:, rows, j].T, val, -1e9)
            m = sc._fill(V, sc.pos[rows], sc.slots)
            scores[w] = (draws * m.T).sum(axis=1)
            exp[w] = float(np.where(m, val, 0.0).sum(axis=0).mean())
        return scores, exp
