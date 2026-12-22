"""Outcome distributions learned from backtest residuals, plus correlated Monte Carlo for matchups.

Per position:
  sd(proj, v) = a + b * proj + sum_k c_k * (v_k - mean v_k)   (fit on |residual|; every c_k >= 0)
  z = (actual - proj) / sd                   (empirical quantiles keep the real skew: busts near 0, long right tail)
`v` are per-player spread features from model.predict_players (`VOL_COLS`): `past_sd`, a shrunk strictly-prior
exponentially weighted SD of his own past fantasy points, and `td_share`, how much of the projection is
touchdown points. Without them two players at the same projection get the same range, so the ceiling can never
flag upside. A frame that does not carry the columns still works: the terms drop out and the spread falls back
to a + b * proj, which is also what a player with no reading (a debutant, a D/ST) gets.
The z quantiles are fit per projection bucket and blended linearly between bucket centres: the shape
(chance of a near-zero dud, size of the boom tail) differs between a 6-point and a 20-point projection,
and a pooled shape plus a normal-theory scale leaves the floor/ceiling tails miscalibrated.
Players in the same NFL game are correlated through a copula whose pair correlations
(QB-own WR, QB-opposing QB, D/ST-opposing QB, ...) are measured from residuals, not assumed.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from scipy.special import ndtr, stdtr

QGRID = np.linspace(0.0, 1.0, 201)
FLOOR = {"QB": -4.0, "RB": -2.0, "WR": -2.0, "TE": -2.0, "K": -2.0, "DST": -6.0}
# Per-player spread features produced by model.predict_players, beyond the projection itself.
VOL_COLS = ("past_sd", "td_share")
SD_FLOOR = 0.5               # a player-level term must never drive the spread to zero
# Availability floor used only when a Questionable player's if-he-plays projection has to be reconstructed as
# proj / p_avail. Without it a 5% chance to play inflates the conditional projection 20x.
PA_DIV_FLOOR = 0.15


def pair_key(pa: str, pb: str, same_team: bool) -> str:
    a, b = sorted([pa, pb])
    return f"{a}-{b}-{'same' if same_team else 'opp'}"


def corr_pos(players: pd.DataFrame, wr_tiers: bool = True) -> np.ndarray:
    """Position labels used *only* for correlation pair keys.

    With `wr_tiers`, a team's primary receivers are separated from its depth receivers: a QB's passing day
    moves his WR1 far more than his WR4, and pooling them averages the stack correlation away. Membership is
    read off the projection (top 2 WRs on the team-game, or a projected target share >= 0.18), both of which
    are known before kickoff.
    """
    pos = players.position.to_numpy(object).copy()
    if not wr_tiers:
        return pos
    is_wr = pos == "WR"
    if not is_wr.any():
        return pos
    top = np.zeros(len(players), bool)
    if "tshare" in players:
        top |= np.nan_to_num(players.tshare.to_numpy(float)) >= 0.18
    key = (players.game_id.astype(str) + "|" + players.team.astype(str)).to_numpy()
    rank = pd.Series(players.proj.to_numpy(float)).groupby(
        pd.Series(np.where(is_wr, key, "_"))).rank(ascending=False, method="first").to_numpy()
    top |= is_wr & (rank <= 2)
    pos[is_wr] = np.where(top[is_wr], "WRtop", "WRdepth")
    return pos


@dataclass
class VarianceModel:
    sd_coef: dict = field(default_factory=dict)      # pos -> [a, b]
    zq: dict = field(default_factory=dict)           # pos -> quantiles of standardized residual on QGRID
    corr: dict = field(default_factory=dict)         # pair key -> correlation
    corr_n: dict = field(default_factory=dict)
    zq_b: dict = field(default_factory=dict)         # pos -> {"x": bucket-centre projections, "q": [quantiles per bucket]}
    vol_cols: list = field(default_factory=list)     # spread-feature names, in coefficient order
    vol_coef: dict = field(default_factory=dict)     # pos -> [c per feature] (each >= 0), on centred features
    vol_mean: dict = field(default_factory=dict)     # pos -> [mean per feature] on the fitting rows
    wr_tiers: bool = False                           # were the pair correlations fit with WRtop/WRdepth split?
    copula_df: float | None = None                   # Student-t copula degrees of freedom (None = Gaussian)

    def to_dict(self):
        return {"sd_coef": self.sd_coef, "zq": {k: list(v) for k, v in self.zq.items()}, "corr": self.corr,
                "corr_n": self.corr_n,
                "zq_b": {k: {"x": list(v["x"]), "q": [list(r) for r in v["q"]]} for k, v in self.zq_b.items()},
                "vol_cols": list(self.vol_cols), "vol_coef": self.vol_coef, "vol_mean": self.vol_mean,
                "wr_tiers": self.wr_tiers, "copula_df": self.copula_df}

    @classmethod
    def from_dict(cls, d):
        zq_b = {k: {"x": np.asarray(v["x"], float), "q": np.asarray(v["q"], float)}
                for k, v in d.get("zq_b", {}).items()}  # older files have only the pooled shape
        return cls(sd_coef=d["sd_coef"], zq={k: np.asarray(v) for k, v in d["zq"].items()}, corr=d["corr"],
                   corr_n=d.get("corr_n", {}), zq_b=zq_b,
                   # older files have no player-volatility term and no tiered keys: both degrade to the
                   # projection-only spread and the pooled WR correlations.
                   vol_cols=list(d.get("vol_cols", [])),
                   vol_coef=d.get("vol_coef", {}), vol_mean=d.get("vol_mean", {}),
                   wr_tiers=bool(d.get("wr_tiers", False)), copula_df=d.get("copula_df"))

    # -- fitting ------------------------------------------------------------
    @classmethod
    def fit(cls, bt: pd.DataFrame, min_pairs: int = 300, shrink_pairs: float = 300.0,
            n_buckets: int = 4, vol: bool | tuple = True, wr_tiers: bool = False,
            copula_df: float | None = None) -> "VarianceModel":
        """`bt` needs: position, proj, actual, game_id, team (half-PPR backtest rows).

        `vol`: which of `VOL_COLS` to use as per-player spread features (True = all present, False = none).
        """
        cols = () if vol is False else (VOL_COLS if vol is True else tuple(vol))
        cols = tuple(c for c in cols if c in bt)
        vm = cls(vol_cols=list(cols), wr_tiers=wr_tiers, copula_df=copula_df)
        bt = bt[bt.proj > 0.5].copy()
        for pos, g in bt.groupby("position"):
            resid = (g.actual - g.proj).to_numpy()
            # E|e| = sd * sqrt(2/pi) for a normal; good enough to set the scale, quantiles fix the shape.
            y = np.abs(resid) * np.sqrt(np.pi / 2)
            x = g.proj.to_numpy()
            # Centre each feature on its positional mean, so a + b * proj stays the spread of an average
            # player and the extra terms only say how he differs from one.
            V = np.column_stack([g[c].to_numpy(float) for c in cols]) if cols else np.zeros((len(g), 0))
            mu = np.array([np.nanmean(V[:, k]) if np.isfinite(V[:, k]).sum() >= 50 else np.nan
                           for k in range(V.shape[1])])
            keep = [k for k in range(V.shape[1]) if np.isfinite(mu[k]) and np.nanstd(V[:, k]) > 1e-9]
            V = np.nan_to_num(V[:, keep] - mu[keep], nan=0.0)
            cf = np.zeros(len(cols))
            # A feature may only widen a range, never narrow it below the projection-only fit: refit without
            # any whose coefficient comes out negative (QB touchdown share flips sign between periods).
            fsel = list(range(len(keep)))
            while True:
                beta = np.linalg.lstsq(np.column_stack([np.ones(len(g)), x, V[:, fsel]]), y, rcond=None)[0]
                bad = [i for i, c in zip(fsel, beta[2:]) if c < 0]
                if not bad:
                    break
                fsel = [i for i in fsel if i not in bad]
            a, b = beta[0], beta[1]
            for i, c in zip(fsel, beta[2:]):
                cf[keep[i]] = float(c)
            a = max(a, 1.0)
            b = max(b, 0.05)
            vm.sd_coef[pos] = [float(a), float(b)]
            if cf.any():
                vm.vol_coef[pos] = cf.tolist()
                vm.vol_mean[pos] = [float(m) if np.isfinite(m) else 0.0 for m in mu]
            sd = np.maximum(a + b * x + (V[:, fsel] @ beta[2:] if fsel else 0.0), SD_FLOOR)
            z = resid / sd
            q = np.quantile(z, QGRID)
            vm.zq[pos] = q - z.mean()  # centre: the projection stays the mean of the distribution
            # Same quantiles within projection buckets (equal-count, so each has ~n/n_buckets rows).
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
        bt["z"] = (bt.actual - bt.proj) / vm.sd(bt.proj.to_numpy(), bt.position.to_numpy(), vm.vol_features(bt))
        bt = bt[bt.proj >= 3]
        bt["cpos"] = corr_pos(bt, wr_tiers)
        cols = ["game_id", "player_id", "cpos", "team", "z"]
        pairs = bt[cols].merge(bt[cols], on="game_id", suffixes=("_a", "_b"))
        pairs = pairs[pairs.player_id_a < pairs.player_id_b]
        same = pairs.team_a.to_numpy() == pairs.team_b.to_numpy()
        pa, pb = pairs.cpos_a.to_numpy(), pairs.cpos_b.to_numpy()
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

    def vol_features(self, players: pd.DataFrame):
        """This model's spread features pulled out of a frame, or None if the frame carries none of them."""
        if not self.vol_cols or not any(c in players for c in self.vol_cols):
            return None
        return np.column_stack([players[c].to_numpy(float) if c in players else np.full(len(players), np.nan)
                                for c in self.vol_cols])

    def sd(self, proj, pos, vol=None):
        proj = np.asarray(proj, float)
        keys = [self._pos(p) for p in pos]
        coef = [self.sd_coef.get(k, [3.0, 0.5]) for k in keys]
        a = np.array([c[0] for c in coef])
        b = np.array([c[1] for c in coef])
        s = a + b * np.clip(proj, 0, None)
        if vol is not None and self.vol_coef:
            V = np.atleast_2d(np.asarray(vol, float).T).T  # a 1-D array means the first feature only
            nf = len(self.vol_cols) or V.shape[1]
            C = np.array([list(self.vol_coef.get(k, [0.0] * nf)) for k in keys], float)
            M = np.array([list(self.vol_mean.get(k, [np.nan] * nf)) for k in keys], float)
            k = min(V.shape[1], C.shape[1], M.shape[1])
            # A row with no reading for a feature sits at the positional mean, i.e. the projection-only spread.
            d = np.where(np.isfinite(V[:, :k]) & np.isfinite(M[:, :k]), V[:, :k] - M[:, :k], 0.0)
            s = s + (C[:, :k] * d).sum(axis=1)
        return np.maximum(s, SD_FLOOR)

    def _zq_at(self, proj: float, p: str) -> np.ndarray:
        """Standardized-residual quantile curve for one player: bucket curves blended by projection."""
        b = self.zq_b.get(self._pos(p))
        if b is None:
            return self._zq(p)
        x, Q = b["x"], b["q"]
        j = int(np.clip(np.searchsorted(x, proj) - 1, 0, len(x) - 2))
        t = float(np.clip((proj - x[j]) / (x[j + 1] - x[j]), 0.0, 1.0))
        return (1 - t) * Q[j] + t * Q[j + 1]

    def quantile(self, proj, pos, q: float, vol=None):
        proj = np.asarray(proj, float)
        sd = self.sd(proj, pos, vol)
        z = np.array([np.interp(q, QGRID, self._zq_at(x, p)) for x, p in zip(proj, pos)])
        return np.maximum(proj + sd * z, [FLOOR.get(p, -2) for p in pos])

    def _pair_corr(self, pa: str, pb: str, same: bool) -> float:
        """Tiered key first (WRtop/WRdepth), then the pooled position key an older artifact would hold."""
        r = self.corr.get(pair_key(pa, pb, same))
        if r is None:
            base = {"WRtop": "WR", "WRdepth": "WR"}
            r = self.corr.get(pair_key(base.get(pa, pa), base.get(pb, pb), same), 0.0)
        return r

    def corr_matrix(self, players: pd.DataFrame) -> np.ndarray:
        n = len(players)
        R = np.eye(n)
        gid = players.game_id.to_numpy()
        team = players.team.to_numpy()
        pos = corr_pos(players, self.wr_tiers)
        for i in range(n):
            for j in range(i + 1, n):
                if gid[i] == gid[j] and isinstance(gid[i], str):
                    if players.player_id.iat[i] == players.player_id.iat[j]:
                        r = 1.0
                    else:
                        r = self._pair_corr(pos[i], pos[j], team[i] == team[j])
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
        """Return (n_sims, n_players) fantasy points. `players` needs proj, position, team, game_id, player_id.

        Optional columns: `VOL_COLS` (per-player spread), `p_avail` / `proj_full` (Questionable players),
        `locked` / `actual` (finished games).
        """
        n = len(players)
        if n == 0:
            return np.zeros((n_sims, 0))
        rng = np.random.default_rng(seed)
        R = np.eye(n) if independent else self.corr_matrix(players)
        L = np.linalg.cholesky(R + 1e-9 * np.eye(n))
        z = rng.standard_normal((n_sims, n)) @ L.T
        if self.copula_df:
            # Student-t copula: a common shock scale makes extreme weeks happen together, which a Gaussian
            # copula with the same pair correlations cannot produce.
            df = float(self.copula_df)
            u = stdtr(df, z / np.sqrt(rng.chisquare(df, size=(n_sims, 1)) / df))
        else:
            u = ndtr(z)
        pos = players.position.to_numpy()
        proj = players.proj.to_numpy(float)
        vol = self.vol_features(players)
        sd = self.sd(proj, pos, vol)
        out = np.empty_like(u)
        for j in range(n):
            zz = np.interp(u[:, j], QGRID, self._zq_at(proj[j], pos[j]))
            out[:, j] = np.maximum(proj[j] + sd[j] * zz, FLOOR.get(pos[j], -2))
        # Questionable players (p_avail < 1): `proj` is the expected value, so the draw above is scaled to his
        # points if he plays and he scores 0 in the other (1 - p_avail) of the draws. That if-he-plays number
        # is `proj_full` when the caller carries it; reconstructing it as proj / p_avail is the fallback, and
        # is floored because at p_avail = 0.05 the division alone would project him for 20x his expectation.
        if "p_avail" in players:
            pa = players.p_avail.fillna(1.0).to_numpy(float).clip(0.05, 1.0)
            hit = np.where(pa < 1)[0]
            if len(hit):
                cp = proj / np.clip(pa, PA_DIV_FLOOR, 1.0)
                if "proj_full" in players:
                    full = players.proj_full.to_numpy(float)
                    cp = np.where(np.isfinite(full) & (full > 0), full, cp)
                csd = self.sd(cp, pos, vol)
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
