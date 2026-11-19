"""NBA fantasy scoring: Sleeper `scoring_settings` -> NbaScoring, and a stat line -> fantasy points.

Verified against the real league (1413580446725324800, weeks 1-4): 474 of 486 non-zero `players_points`
reproduce exactly from ESPN box scores with these rules (the rest are 1-2 point stat corrections / unknown
technical attributions). What the check showed:
  * dd and td are CUMULATIVE: a triple-double earns dd + td (1 + 2 = 3 here).
  * bonus_pt_40p and bonus_pt_50p are CUMULATIVE: a 50-point game earns both (2 + 2 = 4).
  * dd/td count categories at 10+ among pts, reb, ast, stl, blk.
  * tf (technical) counts player technicals, including flopping/hanging/delay-of-game-by-player technicals but
    NOT defensive-3-seconds technicals (Sleeper's feed does not charge those). ff counts flagrant fouls.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

# Sleeper scoring key -> NbaScoring field. Everything on the left is a per-unit weight.
DIRECT = {"pts": "pts", "reb": "reb", "ast": "ast", "stl": "stl", "blk": "blk", "to": "tov", "tpm": "tpm",
          "dd": "dd", "td": "td", "qd": "qd", "bonus_pt_40p": "bonus_40p", "bonus_pt_50p": "bonus_50p",
          "ff": "ff", "tf": "tf",
          "fgm": "fgm", "fga": "fga", "fgmi": "fgmi", "ftm": "ftm", "fta": "fta", "ftmi": "ftmi",
          "tpa": "tpa", "oreb": "oreb", "dreb": "dreb", "pf": "pf"}
# The five categories that count toward double / triple / quadruple doubles.
DOUBLE_CATS = ("pts", "reb", "ast", "stl", "blk")
# Stat-line columns a caller may supply beyond the five categories. Missing ones count as 0.
LINE_COLUMNS = ("pts", "reb", "ast", "stl", "blk", "tov", "tpm", "tpa", "fgm", "fga", "ftm", "fta", "oreb", "dreb",
                "pf", "dd", "td", "qd", "tf", "ff")


@dataclass
class NbaScoring:
    name: str = "Sleeper NBA league"
    pts: float = 0.0
    reb: float = 0.0
    ast: float = 0.0
    stl: float = 0.0
    blk: float = 0.0
    tov: float = 0.0        # Sleeper "to"; negative in most leagues
    tpm: float = 0.0
    tpa: float = 0.0
    fgm: float = 0.0
    fga: float = 0.0
    fgmi: float = 0.0       # missed field goals (fga - fgm)
    ftm: float = 0.0
    fta: float = 0.0
    ftmi: float = 0.0
    oreb: float = 0.0
    dreb: float = 0.0
    pf: float = 0.0
    dd: float = 0.0         # per double-double (2+ categories at 10+)
    td: float = 0.0         # EXTRA for a triple-double (stacks on dd)
    qd: float = 0.0         # EXTRA for a quadruple-double
    bonus_40p: float = 0.0  # 40+ points (stacks with bonus_50p)
    bonus_50p: float = 0.0
    ff: float = 0.0         # flagrant foul
    tf: float = 0.0         # technical foul
    unmapped: list[str] = field(default_factory=list)  # non-zero Sleeper keys we could not translate

    @classmethod
    def blank(cls, name: str = "Sleeper NBA league") -> "NbaScoring":
        return cls(name=name)


def translate_scoring(ss: dict) -> NbaScoring:
    """Sleeper NBA `scoring_settings` -> NbaScoring. Non-zero keys we do not know land in `.unmapped`."""
    s = NbaScoring.blank()
    for k, v in ss.items():
        if k in DIRECT:
            setattr(s, DIRECT[k], float(v))
    s.unmapped = sorted(f"{k}={v}" for k, v in ss.items() if k not in DIRECT and v)
    return s


def _col(line, key: str):
    """One stat from a dict / Series / DataFrame, 0 when absent."""
    if isinstance(line, pd.DataFrame):
        return line[key].astype(float) if key in line else pd.Series(0.0, index=line.index)
    v = line.get(key, 0) if hasattr(line, "get") else 0
    return 0.0 if v is None or v != v else float(v)


def double_count(line):
    """Number of categories (pts, reb, ast, stl, blk) at 10+. Works on a dict or a DataFrame."""
    n = 0
    for k in DOUBLE_CATS:
        n = n + (_col(line, k) >= 10)
    return n


def score_line(line, s: NbaScoring):
    """Fantasy points for one stat line (dict / Series) or one per row of a DataFrame.

    dd / td / qd are taken from the line when present ("dd" and "td" 0/1 flags) and otherwise derived from the
    category counts, so a line straight from a box score works. `tf` / `ff` default to 0: box scores do not
    carry technicals, they come from play-by-play."""
    n = double_count(line)
    dd = _col(line, "dd") if "dd" in line else (n >= 2) * 1.0
    td = _col(line, "td") if "td" in line else (n >= 3) * 1.0
    qd = _col(line, "qd") if "qd" in line else (n >= 4) * 1.0
    pts = _col(line, "pts")
    total = (s.pts * pts + s.reb * _col(line, "reb") + s.ast * _col(line, "ast") + s.stl * _col(line, "stl")
             + s.blk * _col(line, "blk") + s.tov * _col(line, "tov") + s.tpm * _col(line, "tpm")
             + s.tpa * _col(line, "tpa") + s.fgm * _col(line, "fgm") + s.fga * _col(line, "fga")
             + s.fgmi * (_col(line, "fga") - _col(line, "fgm")) + s.ftm * _col(line, "ftm")
             + s.fta * _col(line, "fta") + s.ftmi * (_col(line, "fta") - _col(line, "ftm"))
             + s.oreb * _col(line, "oreb") + s.dreb * _col(line, "dreb") + s.pf * _col(line, "pf")
             + s.dd * dd + s.td * td + s.qd * qd
             + s.bonus_40p * (pts >= 40) + s.bonus_50p * (pts >= 50)
             + s.tf * _col(line, "tf") + s.ff * _col(line, "ff"))
    return total
