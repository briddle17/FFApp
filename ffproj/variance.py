"""Outcome distributions learned from backtest residuals, plus correlated Monte Carlo for matchups.

Per position:
  sd(proj) = a + b * proj                    (fit on |residual|)
  z = (actual - proj) / sd                   (empirical quantiles keep the real skew: busts near 0, long right tail)
The z quantiles are fit per projection bucket and blended linearly between bucket centres: the shape
(chance of a near-zero dud, size of the boom tail) differs between a 6-point and a 20-point projection,
and a pooled shape plus a normal-theory scale leaves the floor/ceiling tails miscalibrated.
Players in the same NFL game are correlated through a Gaussian copula whose pair correlations
(QB-own WR, QB-opposing QB, D/ST-opposing QB, ...) are measured from residuals, not assumed.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from scipy.special import ndtr

QGRID = np.linspace(0.0, 1.0, 201)
FLOOR = {"QB": -4.0, "RB": -2.0, "WR": -2.0, "TE": -2.0, "K": -2.0, "DST": -6.0}


def pair_key(pa: str, pb: str, same_team: bool) -> str:
    a, b = sorted([pa, pb])
    return f"{a}-{b}-{'same' if same_team else 'opp'}"


@dataclass
class VarianceModel:
    sd_coef: dict = field(default_factory=dict)      # pos -> [a, b]
    zq: dict = field(default_factory=dict)           # pos -> quantiles of standardized residual on QGRID
    corr: dict = field(default_factory=dict)         # pair key -> correlation
    corr_n: dict = field(default_factory=dict)
    zq_b: dict = field(default_factory=dict)         # pos -> {"x": bucket-centre projections, "q": [quantiles per bucket]}

    def to_dict(self):
        return {"sd_coef": self.sd_coef, "zq": {k: list(v) for k, v in self.zq.items()}, "corr": self.corr,
                "corr_n": self.corr_n,
                "zq_b": {k: {"x": list(v["x"]), "q": [list(r) for r in v["q"]]} for k, v in self.zq_b.items()}}

    @classmethod
    def from_dict(cls, d):
        zq_b = {k: {"x": np.asarray(v["x"], float), "q": np.asarray(v["q"], float)}
                for k, v in d.get("zq_b", {}).items()}  # older files have only the pooled shape
        return cls(sd_coef=d["sd_coef"], zq={k: np.asarray(v) for k, v in d["zq"].items()}, corr=d["corr"],
                   corr_n=d.get("corr_n", {}), zq_b=zq_b)

    # -- fitting ------------------------------------------------------------
    @classmethod
    def fit(cls, bt: pd.DataFrame, min_pairs: int = 300, shrink_pairs: float = 300.0,
            n_buckets: int = 4) -> "VarianceModel":
        """`bt` needs: position, proj, actual, game_id, team (half-PPR backtest rows)."""
        vm = cls()
        bt = bt[bt.proj > 0.5].copy()
        for pos, g in bt.groupby("position"):
            resid = (g.actual - g.proj).to_numpy()
            # E|e| = sd * sqrt(2/pi) for a normal; good enough to set the scale, quantiles fix the shape.
            y = np.abs(resid) * np.sqrt(np.pi / 2)
            X = np.column_stack([np.ones(len(g)), g.proj.to_numpy()])
            a, b = np.linalg.lstsq(X, y, rcond=None)[0]
            a = max(a, 1.0)
            b = max(b, 0.05)
            vm.sd_coef[pos] = [float(a), float(b)]
            z = resid / (a + b * g.proj.to_numpy())
            q = np.quantile(z, QGRID)
            vm.zq[pos] = q - z.mean()  # centre: the projection stays the mean of the distribution
            # Same quantiles within projection buckets (equal-count, so each has ~n/n_buckets rows).
            x = g.proj.to_numpy()
            edges = np.quantile(x, np.linspace(0, 1, n_buckets + 1))
            idx = np.clip(np.searchsorted(edges, x, side="right") - 1, 0, n_buckets - 1)
            xs, qs = [], []
            for k in range(n_buckets):
                m = idx == k
                if m.sum() < 50:
                    continue
                xs.append(float(np.median(x[m])))
                qs.append(np.quantile(z[m], QGRID) - z[m].mean())
            if len(xs) >= 2:
                vm.zq_b[pos] = {"x": np.array(xs), "q": np.array(qs)}
        bt["z"] = (bt.actual - bt.proj) / vm.sd(bt.proj.to_numpy(), bt.position.to_numpy())
        bt = bt[bt.proj >= 3]
        cols = ["game_id", "player_id", "position", "team", "z"]
        pairs = bt[cols].merge(bt[cols], on="game_id", suffixes=("_a", "_b"))
        pairs = pairs[pairs.player_id_a < pairs.player_id_b]
        same = pairs.team_a.to_numpy() == pairs.team_b.to_numpy()
        pa, pb = pairs.position_a.to_numpy(), pairs.position_b.to_numpy()
        lo = np.where(pa < pb, pa, pb)
        hi = np.where(pa < pb, pb, pa)
        pairs["key"] = pd.Series(lo + "-" + hi).to_numpy() + np.where(same, "-same", "-opp")
        for key, g in pairs.groupby("key"):
            n = len(g)
            if n < min_pairs:
                continue
            r = float(np.corrcoef(g.z_a, g.z_b)[0, 1])
            vm.corr[key] = r * n / (n + shrink_pairs)  # shrink thin pair types toward 0
            vm.corr_n[key] = int(n)
        return vm

    # -- usage --------------------------------------------------------------
    # An unrecognised position must never mean "no uncertainty": fall back to a wide skill-position shape.
    FALLBACK_POS = "WR"

    def _pos(self, p):
        return p if p in self.zq and p in self.sd_coef else self.FALLBACK_POS

    def _zq(self, p):
        return self.zq.get(self._pos(p), np.zeros_like(QGRID))

    def sd(self, proj, pos):
        proj = np.asarray(proj, float)
        coef = [self.sd_coef.get(self._pos(p), [3.0, 0.5]) for p in pos]
        a = np.array([c[0] for c in coef])
        b = np.array([c[1] for c in coef])
        return a + b * np.clip(proj, 0, None)

    def _zq_at(self, proj: float, p: str) -> np.ndarray:
        """Standardized-residual quantile curve for one player: bucket curves blended by projection."""
        b = self.zq_b.get(self._pos(p))
        if b is None:
            return self._zq(p)
        x, Q = b["x"], b["q"]
        j = int(np.clip(np.searchsorted(x, proj) - 1, 0, len(x) - 2))
        t = float(np.clip((proj - x[j]) / (x[j + 1] - x[j]), 0.0, 1.0))
        return (1 - t) * Q[j] + t * Q[j + 1]

    def quantile(self, proj, pos, q: float):
        proj = np.asarray(proj, float)
        sd = self.sd(proj, pos)
        z = np.array([np.interp(q, QGRID, self._zq_at(x, p)) for x, p in zip(proj, pos)])
        return np.maximum(proj + sd * z, [FLOOR.get(p, -2) for p in pos])

    def corr_matrix(self, players: pd.DataFrame) -> np.ndarray:
        n = len(players)
        R = np.eye(n)
        gid = players.game_id.to_numpy()
        team = players.team.to_numpy()
        pos = players.position.to_numpy()
        for i in range(n):
            for j in range(i + 1, n):
                if gid[i] == gid[j] and isinstance(gid[i], str):
                    if players.player_id.iat[i] == players.player_id.iat[j]:
                        r = 1.0
                    else:
                        r = self.corr.get(pair_key(pos[i], pos[j], team[i] == team[j]), 0.0)
                    R[i, j] = R[j, i] = r
        # nearest positive semi-definite correlation matrix
        w, V = np.linalg.eigh(R)
        if w.min() < 1e-6:
            R = V @ np.diag(np.clip(w, 1e-6, None)) @ V.T
            d = np.sqrt(np.diag(R))
            R = R / d[:, None] / d[None, :]
        return R

    def simulate(self, players: pd.DataFrame, n_sims: int = 20000, seed: int | None = 0,
                 independent: bool = False) -> np.ndarray:
        """Return (n_sims, n_players) fantasy points. `players` needs proj, position, team, game_id, player_id."""
        n = len(players)
        if n == 0:
            return np.zeros((n_sims, 0))
        rng = np.random.default_rng(seed)
        R = np.eye(n) if independent else self.corr_matrix(players)
        L = np.linalg.cholesky(R + 1e-9 * np.eye(n))
        z = rng.standard_normal((n_sims, n)) @ L.T
        u = ndtr(z)
        pos = players.position.to_numpy()
        proj = players.proj.to_numpy(float)
        sd = self.sd(proj, pos)
        out = np.empty_like(u)
        for j in range(n):
            zz = np.interp(u[:, j], QGRID, self._zq_at(proj[j], pos[j]))
            out[:, j] = np.maximum(proj[j] + sd[j] * zz, FLOOR.get(pos[j], -2))
        # Questionable players (p_avail < 1): `proj` is the expected value, so the draw above is scaled to his
        # points if he plays (proj / p_avail) and he scores 0 in the other (1 - p_avail) of the draws.
        if "p_avail" in players:
            pa = players.p_avail.fillna(1.0).to_numpy(float).clip(0.05, 1.0)
            hit = np.where(pa < 1)[0]
            if len(hit):
                cp = proj / pa
                csd = self.sd(cp, pos)
                plays = np.random.default_rng(None if seed is None else seed + 104729).random(u.shape) < pa[None, :]
                for j in hit:
                    cond = np.maximum(cp[j] + csd[j] * np.interp(u[:, j], QGRID, self._zq_at(cp[j], pos[j])),
                                      FLOOR.get(pos[j], -2))
                    out[:, j] = np.where(plays[:, j], cond, 0.0)
        # players with no game (bye/out) score zero
        no_game = ~players.game_id.map(lambda g: isinstance(g, str)).to_numpy() | (proj <= 0)
        out[:, no_game] = 0.0
        # finished games carry no uncertainty: their score is the actual result (proj if none recorded)
        if "locked" in players:
            lock = players.locked.fillna(False).to_numpy(bool)
            final = players.actual.to_numpy(float) if "actual" in players else np.full(n, np.nan)
            final = np.where(np.isnan(final), np.where(no_game, 0.0, proj), final)
            out[:, lock] = final[lock]
        return out


def matchup(vm: VarianceModel, team_a: pd.DataFrame, team_b: pd.DataFrame, n_sims: int = 20000,
            seed: int | None = 0, independent: bool = False) -> dict:
    """Head-to-head distribution for two starting lineups (rows: player_id, position, team, game_id, proj)."""
    both = pd.concat([team_a, team_b], ignore_index=True)
    sims = vm.simulate(both, n_sims=n_sims, seed=seed, independent=independent)
    a = sims[:, :len(team_a)].sum(axis=1)
    b = sims[:, len(team_a):].sum(axis=1)
    margin = a - b
    pct = [10, 25, 50, 75, 90]
    return {
        "win_a": float((margin > 0).mean() + 0.5 * (margin == 0).mean()),
        "mean_a": float(a.mean()), "mean_b": float(b.mean()),
        "pct_a": dict(zip(pct, np.percentile(a, pct).round(1).tolist())),
        "pct_b": dict(zip(pct, np.percentile(b, pct).round(1).tolist())),
        "margin_sd": float(margin.std()),
        "sims_a": a, "sims_b": b,
    }
