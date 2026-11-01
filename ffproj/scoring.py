"""League scoring rules and fantasy-point calculation from (projected or actual) stat lines."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

import numpy as np
import pandas as pd

# Points-allowed tiers for D/ST: (max points allowed inclusive, fantasy points). ESPN default.
ESPN_PA_TIERS = [(0, 5.0), (6, 4.0), (13, 3.0), (17, 1.0), (27, 0.0), (34, -1.0), (45, -3.0), (999, -5.0)]
SLEEPER_PA_TIERS = [(0, 10.0), (6, 7.0), (13, 4.0), (20, 1.0), (27, 0.0), (34, -1.0), (999, -4.0)]


@dataclass
class Scoring:
    name: str = "Half PPR"
    pass_yds: float = 0.04
    pass_td: float = 4.0
    pass_int: float = -2.0
    pass_2pt: float = 2.0
    rush_yds: float = 0.1
    rush_td: float = 6.0
    rush_2pt: float = 2.0
    rec: float = 0.5
    rec_yds: float = 0.1
    rec_td: float = 6.0
    rec_2pt: float = 2.0
    fum_lost: float = -2.0
    # Volume scoring some leagues use
    pass_att: float = 0.0
    pass_cmp: float = 0.0
    pass_inc: float = 0.0
    rush_att: float = 0.0
    targets: float = 0.0
    # Positional reception bonuses (TE premium etc.)
    rec_bonus_te: float = 0.0
    # Kicking
    fg_0_39: float = 3.0
    fg_40_49: float = 4.0
    fg_50p: float = 5.0
    fg_miss: float = -1.0
    pat_made: float = 1.0
    pat_miss: float = -1.0
    # D/ST
    dst_sack: float = 1.0
    dst_int: float = 2.0
    dst_fum_rec: float = 2.0
    dst_td: float = 6.0
    dst_safety: float = 2.0
    dst_ff: float = 0.0             # forced fumbles
    dst_blk: float = 0.0            # blocked kicks
    pa_tiers: list = field(default_factory=lambda: list(ESPN_PA_TIERS))
    unmapped: list = field(default_factory=list)  # league rules we could not translate

    @classmethod
    def blank(cls, name: str) -> "Scoring":
        """All-zero rules: platform translators start here so a rule the league omits scores 0 rather than
        silently inheriting this app's half-PPR defaults."""
        s = cls(name=name)
        for k, v in asdict(s).items():
            if isinstance(v, float):
                setattr(s, k, 0.0)
        s.pa_tiers = [(hi, 0.0) for hi, _ in ESPN_PA_TIERS]
        return s

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, d):
        return cls(**d)


def preset(name: str) -> Scoring:
    name = name.lower()
    if name in ("ppr", "full ppr"):
        return Scoring(name="PPR", rec=1.0)
    if name in ("standard", "std", "non-ppr"):
        return Scoring(name="Standard", rec=0.0)
    return Scoring(name="Half PPR", rec=0.5)


PRESETS = ["Half PPR", "PPR", "Standard"]

OFFENSE_STATS = ["pass_yds", "pass_td", "pass_int", "pass_2pt", "rush_yds", "rush_td", "rush_2pt", "rec",
                 "rec_yds", "rec_td", "rec_2pt", "fum_lost", "pass_att", "pass_cmp", "rush_att", "targets"]


def _col(df, c):
    return df[c].fillna(0).to_numpy(float) if c in df else np.zeros(len(df))


def offense_points(df: pd.DataFrame, s: Scoring) -> np.ndarray:
    pts = np.zeros(len(df))
    for c in OFFENSE_STATS:
        pts += _col(df, c) * getattr(s, c)
    if s.pass_inc:
        pts += (_col(df, "pass_att") - _col(df, "pass_cmp")) * s.pass_inc
    if s.rec_bonus_te and "position" in df:
        pts += _col(df, "rec") * s.rec_bonus_te * (df.position.to_numpy() == "TE")
    return pts


def kicker_points(df: pd.DataFrame, s: Scoring) -> np.ndarray:
    fg_miss = _col(df, "fg_att") - _col(df, "fg_made")
    pat_miss = _col(df, "pat_att") - _col(df, "pat_made")
    return (_col(df, "fg_made_0_39") * s.fg_0_39 + _col(df, "fg_made_40_49") * s.fg_40_49
            + _col(df, "fg_made_50p") * s.fg_50p + fg_miss * s.fg_miss
            + _col(df, "pat_made") * s.pat_made + pat_miss * s.pat_miss)


def pa_points(points_allowed: np.ndarray, s: Scoring) -> np.ndarray:
    pa = np.asarray(points_allowed, float)
    out = np.full(pa.shape, s.pa_tiers[-1][1])
    for hi, pts in reversed(s.pa_tiers):
        out = np.where(pa <= hi, pts, out)
    return out


def expected_pa_points(mean_pa: np.ndarray, sd: float, s: Scoring) -> np.ndarray:
    """E[tier points] when points allowed ~ Normal(mean, sd), discretised to whole points."""
    grid = np.arange(0, 70)
    tier = pa_points(grid, s)
    mean_pa = np.asarray(mean_pa, float)[:, None]
    w = np.exp(-0.5 * ((grid[None, :] - mean_pa) / sd) ** 2)
    w /= w.sum(axis=1, keepdims=True)
    return (w * tier[None, :]).sum(axis=1)


def dst_points(df: pd.DataFrame, s: Scoring, expected: bool = False, pa_sd: float = 10.0) -> np.ndarray:
    base = (_col(df, "dst_sacks") * s.dst_sack + _col(df, "dst_int") * s.dst_int
            + _col(df, "dst_fum_rec") * s.dst_fum_rec + _col(df, "dst_td") * s.dst_td
            + _col(df, "dst_safety") * s.dst_safety + _col(df, "dst_ff") * s.dst_ff
            + _col(df, "dst_blk") * s.dst_blk)
    pa = _col(df, "points_allowed")
    return base + (expected_pa_points(pa, pa_sd, s) if expected else pa_points(pa, s))


def fantasy_points(df: pd.DataFrame, s: Scoring, expected: bool = False) -> np.ndarray:
    """Points for a mixed frame of positions. `expected=True` treats D/ST points allowed as a mean."""
    pos = df.position.to_numpy()
    out = offense_points(df, s)
    k = pos == "K"
    if k.any():
        out[k] = kicker_points(df[k], s)
    d = pos == "DST"
    if d.any():
        out[d] = dst_points(df[d], s, expected=expected)
    return out
