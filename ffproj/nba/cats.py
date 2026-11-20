"""Head-to-head categories: the week is won by taking MORE CATEGORIES than the opponent (PTS REB AST STL BLK 3PM FG% FT%
and, in the 9-cat set, TO where lower wins). Pure maths on `lines.PLine`s; ffproj.nba.fmtservice loads the data.

What the samples already give (no new model): every (player, game) is a stat line [min pts reb ast stl blk tov tpm
fgm fga ftm fta] per sim, sim k being one coherent world across ALL rows, so players of one game (teammates AND the
two opponents) stay correlated through the model's shared margin / pace factor. Per sim a roster's category totals
are sums of its started players' lines over the week; the percentage categories are made / attempts of the SUMMED
makes and attempts (never an average of percentages); turnovers win when LOWER. Then, per category, P(mine beats his)
(ties count half), and P(win the matchup) = P(I win more categories than he does) with a tied matchup counting half
(`p_tie` is reported separately), expected categories won, and each category's LEVERAGE = P(win the matchup | I win
that category) - P(win | I lose it): the swing categories are the close ones that also move the result.

Lineups. Categories leagues set DAILY lineups (a player scores only on days he starts) and Sleeper keeps no lineup
history, so two assumptions, both stated in every response: (1) what has happened so far this week is counted for
each roster by starting, each game day, the best valid lineup among the players who had a game, ranked by a static
value (the season-to-date category value, NOT the day's own outcome, so there is no hindsight), and (2) the days still
to come use the same rule for the opponent and for me unless `lineup_advice` improves mine. The rank value puts all
categories on one scale (each stat divided by the sd of one player-game among regular rotation players; a percentage
category counts makes above what the league's pooled percentage would make on those attempts; turnovers count
negative), and for FUTURE games it uses the mean of that game's samples (so injuries and minutes caps are in it).

Daily advice (`advise_day`): for one date, players whose game has tipped and who are starting right now stay put; the
rest of the slots are filled to maximise the expected number of categories won over the whole week on the same sims
(exact evaluation, a swap search that starts from the need-weighted lineup, weights = how close each category is).
"""
from __future__ import annotations

import datetime as dt

import numpy as np

from . import model as M
from .bestball import OFFSET, slots_for
from .formats import CATEGORY_INFO, category_defs

COMP = ("pts", "reb", "ast", "stl", "blk", "tpm", "tov", "fgm", "fga", "ftm", "fta")
CX = {s: i for i, s in enumerate(COMP)}
CI = [M.S_IDX[s] for s in COMP]


def comp(stats) -> np.ndarray:
    """[n, 12] stat samples -> [n, 11] components."""
    return np.asarray(stats, float)[:, CI]


def coef(keys: list, scale: dict, w: dict | None = None) -> np.ndarray:
    """Linear value of a player-game over the 11 components for these categories (see the module docstring)."""
    c = np.zeros(len(COMP))
    for k in keys:
        info = CATEGORY_INFO[k]
        wk = (w or {}).get(k, 1.0)
        if info["kind"] == "count":
            c[CX[info["stat"]]] += wk * (-1.0 if info["lower"] else 1.0) / scale["sd"][info["stat"]]
        else:
            p, sd = (scale["fg"], scale["sd_fgi"]) if k == "fgpct" else (scale["ft"], scale["sd_fti"])
            c[CX[info["num"]]] += wk / sd
            c[CX[info["den"]]] -= wk * p / sd
    return c


def cat_matrix(tot: np.ndarray, keys: list) -> np.ndarray:
    """[n, 11] summed components -> [n, K] category values (percentages from summed makes / attempts)."""
    cols = []
    for k in keys:
        info = CATEGORY_INFO[k]
        if info["kind"] == "count":
            cols.append(tot[:, CX[info["stat"]]])
        else:
            num, den = tot[:, CX[info["num"]]], tot[:, CX[info["den"]]]
            cols.append(np.divide(num, den, out=np.zeros_like(num), where=den > 0))
    return np.column_stack(cols)


def compare(me: np.ndarray, opp: np.ndarray, keys: list) -> tuple:
    """(win, tie, loss) bool [n, K] from my and his category values (lower-is-better handled)."""
    sign = np.array([-1.0 if CATEGORY_INFO[k]["lower"] else 1.0 for k in keys])
    d = (me - opp) * sign
    eps = 1e-9
    return d > eps, np.abs(d) <= eps, d < -eps


def matchup_stats(win, tie, loss) -> dict:
    """Matchup-level numbers from [n, K] outcomes."""
    cw, cl, ct = win.sum(1), loss.sum(1), tie.sum(1)
    strict = float(np.mean(cw > cl))
    tied = float(np.mean(cw == cl))
    return {"p_win": strict + 0.5 * tied, "p_win_strict": strict, "p_tie": tied,
            "exp_cats_won": float(np.mean(cw + 0.5 * ct)), "exp_cats_lost": float(np.mean(cl + 0.5 * ct)),
            "cats_won": cw, "cats_lost": cl}


class Side:
    """One roster's week: its games, static values and the lineup / total machinery."""

    def __init__(self, lines: list, keys: list, scale: dict, slots, means: dict, n: int, n_real: int | None = None):
        """`lines[n_real:]` are ghosts (ESPN players dropped since they started on a past day): their finished games
        count in the totals of the lineups they were in, but they are never a candidate for a lineup."""
        self.lines, self.keys, self.scale, self.slots, self.n = lines, keys, scale, tuple(slots), n
        self.n_real = len(lines) if n_real is None else n_real
        self.mc = []                  # per player: list of (date, status, mean component vector)
        self.cmp = []                 # per player: list of [n, 11] component samples
        self.static = []              # per player: mean component vector for ranking finished games
        for pl in lines:
            self.cmp.append([comp(g.stats) for g in pl.games])
            m = means.get(pl.aid)
            self.static.append(None if m is None else np.asarray(m, float)[CI])
            self.mc.append([(g.tip.date(), g.status, c.mean(0)) for g, c in zip(pl.games, self.cmp[-1])])
        self.days = sorted({d for row in self.mc for d, _, _ in row})
        self.pos = [pl.positions for pl in lines]

    def day_players(self, day) -> list:
        return [j for j, row in enumerate(self.mc) if j < self.n_real and any(d == day for d, _, _ in row)]

    def weights(self, cf: np.ndarray, day, j: int) -> float:
        """Rank value of player j's game(s) on `day`."""
        v = 0.0
        for d, status, mc in self.mc[j]:
            if d != day:
                continue
            base = self.static[j] if status == "final" and self.static[j] is not None else mc
            v += float(cf @ base)
        return v

    def select(self, day, cf: np.ndarray, fixed: dict | None = None, allowed=None) -> list:
        """Best valid lineup (player indices) among the players with a game on `day`. `fixed`: {j: slot name} already
        occupying a slot; `allowed`: restrict free choices to these players."""
        fixed = fixed or {}
        slots = list(self.slots)
        for nm in fixed.values():
            if nm in slots:
                slots.remove(nm)
        cand = [j for j in self.day_players(day) if j not in fixed and (allowed is None or j in allowed)]
        if not cand or not slots:
            return list(fixed)
        sl = slots_for(slots, [self.pos[j] for j in cand])
        W = np.array([[self.weights(cf, day, j) + OFFSET for j in cand]])
        slot = sl.select(W, np.ones_like(W, bool), np.array([(1 << len(slots)) - 1], np.int64))[0]
        return list(fixed) + [cand[i] for i, s in enumerate(slot) if s >= 0]

    def default_lineups(self, cf: np.ndarray, skip=()) -> dict:
        return {d: self.select(d, cf) for d in self.days if d not in skip}

    def total(self, lineups: dict) -> np.ndarray:
        """[n, 11] summed components of the started players' games."""
        tot = np.zeros((self.n, len(COMP)))
        for day, js in lineups.items():
            for j in js:
                for (d, _, _), c in zip(self.mc[j], self.cmp[j]):
                    if d == day:
                        tot += c
        return tot

    def banked(self, lineups: dict) -> np.ndarray:
        """[11] components from FINISHED games of started players (a constant)."""
        out = np.zeros(len(COMP))
        for day, js in lineups.items():
            for j in js:
                for (d, st, mc), g in zip(self.mc[j], self.lines[j].games):
                    if d == day and st == "final":
                        out += mc
        return out


def cat_rows(me_cat: np.ndarray, opp_cat: np.ndarray, keys: list, win, tie, loss, ms: dict, banked_me=None,
             banked_opp=None) -> list:
    """Per-category rows for the API (see docs/NBA_API.md /cats/matchup)."""
    rows = []
    cw, cl = ms["cats_won"], ms["cats_lost"]
    win_m = cw > cl
    for i, k in enumerate(keys):
        info = CATEGORY_INFO[k]
        pw, pt, pl_ = float(win[:, i].mean()), float(tie[:, i].mean()), float(loss[:, i].mean())
        p = pw + 0.5 * pt
        lev = None
        if win[:, i].sum() >= 20 and loss[:, i].sum() >= 20:
            lev = float(win_m[win[:, i]].mean() - win_m[loss[:, i]].mean())
        closeness = 4 * p * (1 - p)
        dec = 3 if info["kind"] == "pct" else 1
        sc = 1.0 if info["kind"] == "pct" else 1.0
        rows.append({"key": k, "label": info["label"], "short": info["short"], "kind": info["kind"],
                     "lower_is_better": info["lower"],
                     "mine": _band(me_cat[:, i], 3 if info["kind"] == "pct" else 1),
                     "opp": _band(opp_cat[:, i], 3 if info["kind"] == "pct" else 1),
                     "margin_mean": round(float(((me_cat[:, i] - opp_cat[:, i]) * (-1 if info["lower"] else 1)).mean()), dec + 1),
                     "p_win": round(p, 4), "p_win_strict": round(pw, 4), "p_tie": round(pt, 4), "p_loss": round(pl_, 4),
                     "leverage": None if lev is None else round(lev, 3), "closeness": round(closeness, 3),
                     "state": _state(p), "swing": bool(0.25 <= p <= 0.75)})
    order = sorted(rows, key=lambda r: -(r["closeness"] * (r["leverage"] if r["leverage"] is not None else 0.3)))
    rank = {r["key"]: i + 1 for i, r in enumerate(order)}
    for r in rows:
        r["swing_rank"] = rank[r["key"]]
    return rows


def _state(p: float) -> str:
    return ("safe_win" if p >= 0.9 else "lean_win" if p >= 0.65 else "toss_up" if p > 0.35 else
            "lean_loss" if p > 0.1 else "safe_loss")


def _band(x: np.ndarray, dec: int) -> dict:
    return {"mean": round(float(x.mean()), dec), "p10": round(float(np.quantile(x, 0.1)), dec),
            "p90": round(float(np.quantile(x, 0.9)), dec)}


def need_weights(rows: list) -> dict:
    """Category weights for lineup ranking: close categories count most, decided ones keep a small weight."""
    return {r["key"]: 0.15 + r["closeness"] for r in rows}


def advise_day(me: Side, opp_total: np.ndarray, day: dt.date, fixed: dict, cf_default: np.ndarray, keys: list,
               rows: list, base_lineups: dict) -> dict:
    """Best lineup for `day`. `fixed` {player index: slot name} are starters whose game already tipped. Returns
    {"lineup": [j...], "default": [j...], "exp_cats_won", "p_win", "default_exp_cats_won", "default_p_win",
    "candidates": [j...]} on the same sims; every other day keeps its default lineup."""
    rest = me.total({d: js for d, js in base_lineups.items() if d != day})
    opp_cat = cat_matrix(opp_total, keys)

    def score(js) -> tuple:
        t = rest + me.total({day: js})
        w, ti, lo = compare(cat_matrix(t, keys), opp_cat, keys)
        s = matchup_stats(w, ti, lo)
        return s["exp_cats_won"], s["p_win"]
    cand = [j for j in me.day_players(day) if j not in fixed]
    cf_need = coef(keys, me.scale, need_weights(rows))
    default = me.select(day, cf_default, fixed)
    best = me.select(day, cf_need, fixed)
    cur = score(best)
    for _ in range(25):
        improved = False
        for i in [j for j in best if j not in fixed]:
            for o in [j for j in cand if j not in best]:
                trial = [o if j == i else j for j in best]
                if not _feasible(me, trial, fixed):
                    continue
                s = score(trial)
                if s[0] > cur[0] + 1e-6:
                    best, cur, improved = trial, s, True
                    break
            if improved:
                break
        if not improved:
            break
    d0 = score(default)
    return {"lineup": best, "default": default, "exp_cats_won": cur[0], "p_win": cur[1],
            "default_exp_cats_won": d0[0], "default_p_win": d0[1], "candidates": cand,
            "scorer": score}


def _feasible(me: Side, js: list, fixed: dict) -> bool:
    slots = list(me.slots)
    for nm in fixed.values():
        if nm in slots:
            slots.remove(nm)
    free = [j for j in js if j not in fixed]
    sl = slots_for(slots, [me.pos[j] for j in free])
    return sl.assign((1 << len(free)) - 1, (1 << len(slots)) - 1) is not None


def slot_assignment(me: Side, js: list, fixed: dict) -> dict:
    """{player index: slot name} for a valid lineup (fixed players keep theirs)."""
    out = dict(fixed)
    slots = list(me.slots)
    for nm in fixed.values():
        if nm in slots:
            slots.remove(nm)
    free = [j for j in js if j not in fixed]
    if not free:
        return out
    sl = slots_for(slots, [me.pos[j] for j in free])
    a = sl.assign((1 << len(free)) - 1, (1 << len(slots)) - 1) or {}
    for p, s in a.items():
        out[free[p]] = slots[s]
    return out
