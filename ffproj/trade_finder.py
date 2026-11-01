"""Trade finder: search every two-team trade built around the players you want to move, and rank the deals by
what you are trying to achieve (this week, playoff odds, title odds, floor, ceiling, ...), using the same
season simulation as the trade calculator.

What can move. You mark players on your roster. Two modes:
  * "only":     the deal sends only marked players (all of them, or any subset with must_all=False);
  * "package":  the deal sends every marked player, plus up to max_give - len(marked) others from your roster.
The other side is any 1..max_get of one partner's top POOL players (K and D/ST left out).

Stage 1, screen (every candidate, milliseconds each).
  * Market: the partner must plausibly say yes. Package market value uses a consolidation curve,
    (sum v^P)^(1/P), so two mid players are worth less than their sum (a stud costs a premium); the partner
    must receive at least `fair` x what it sends, and you never send more than OVERPAY x.
  * Lineups: both rosters are re-set every remaining week with a fast lineup fill (dedicated slots, then flex
    slots narrowest first; identical to the exact Hungarian optimizer for the nested slot structures leagues
    use, checked in tests). A partner whose lineup loses more than `partner_guard` ROS points is dropped.
  * Each objective gets a quick proxy (normal approximation for this week's win, lineup mean -/+ 1.28 sd for
    floor / ceiling, regular-season points for playoff odds, playoff-week points for title odds), and the
    weighted proxies pick the `depth` most promising, varied deals.
Stage 2, simulate (the shortlist, together). Every shortlisted deal, split scenarios included, is played
  out as its own version of the league in one correlated Monte Carlo: each player is drawn once per week and
  shared by every version (common random numbers), so the differences between deals are the deals, not noise.
  Standings, seeds and the playoff bracket come from season.outcomes, exactly as in the analyzer.
Ranking. Objectives are Off, Protect (must not get worse by more than its tolerance), Want (weight 1) or
  Priority (weight WEIGHTS["priority"]). Score = sum of weight x delta / unit, where UNITS sets an exchange
  rate (1 unit = 10 ROS points = 2% playoff odds = 1% title odds = ...), so the score reads in "units".
"""
from __future__ import annotations

import itertools
import math

import numpy as np
import pandas as pd

from .leagues.base import League
from .optimizer import ELIGIBLE
from .season import outcomes, season_weeks
from .trades import apply_trade
from .variance import VarianceModel

P = 1.4             # consolidation exponent for package market value
OVERPAY = 1.6       # never send more than this x the market value you receive
PER_PARTNER = 3     # results kept per partner
POOL = 12           # partner players considered (top by market / our value)
EXTRA_POOL = 10     # extra players of yours considered in "package" mode
SKIP_POS = {"K", "DST"}
SD_Z = 2.5631       # P90 - P10 of a normal = 2.5631 sd
Z10 = 1.2816        # P10 / P90 of a normal = mean -/+ 1.2816 sd

# objective -> (one scoring unit, protect tolerance). Probabilities are fractions; floor / ceiling are
# points per week (average over remaining weeks of the 10th / 90th percentile of your weekly score).
UNITS = {"this_week": (0.03, 0.01), "ros": (10.0, 3.0), "playoff_pts": (5.0, 2.0), "playoff_odds": (0.02, 0.01),
         "champ_odds": (0.01, 0.005), "floor": (0.5, 0.2), "ceiling": (0.5, 0.2)}
OBJECTIVES = list(UNITS)
WEIGHTS = {"off": 0.0, "protect": 0.0, "want": 1.0, "priority": 2.5}
# Stage-1 proxies: (unit, protect tolerance) in the proxy's own scale.
PROXY_UNITS = {"this_week": (0.03, 0.02), "ros": (10.0, 6.0), "playoff_pts": (5.0, 4.0), "playoff_odds": (10.0, 8.0),
               "champ_odds": (5.0, 4.0), "floor": (0.5, 0.4), "ceiling": (0.5, 0.4)}
DEPTH = {"quick": (30, 2000), "standard": (60, 4000), "deep": (150, 5000)}  # (deals simulated, sims)
PRESETS = {
    "balanced":  {"ros": "want", "playoff_odds": "want", "champ_odds": "priority"},
    "win_now":   {"this_week": "priority", "playoff_odds": "protect", "ros": "protect"},
    "title":     {"champ_odds": "priority", "playoff_pts": "want", "playoff_odds": "protect"},
    "playoffs":  {"playoff_odds": "priority", "this_week": "want"},
    "floor":     {"floor": "priority", "ros": "protect"},
    "ceiling":   {"ceiling": "priority", "champ_odds": "want"},
}


def package_value(v) -> float:
    v = np.clip(np.asarray(v, float), 0, None)
    return float((v ** P).sum() ** (1 / P)) if len(v) else 0.0


class Scorer:
    """Fast lineups for every remaining week, for any roster."""

    def __init__(self, league: League, projs: dict[int, pd.DataFrame], values: pd.DataFrame | None = None,
                 extra_ids=()):
        self.weeks = sorted(projs)
        self.week0 = self.weeks[0]
        self.slots = [s for s in league.lineup_slots if s not in ("BENCH", "IR")]
        ids = sorted({s.player_id for t in league.teams.values() for s in t.roster if s.player_id} | set(extra_ids))
        self.ids = ids
        self.idx = {p: i for i, p in enumerate(ids)}
        n, W = len(ids), len(self.weeks)
        self.pts = np.zeros((n + 1, W))   # last row = unknown player (0)
        self.var = np.zeros((n + 1, W))
        self.pos = np.array([""] * (n + 1), dtype=object)
        self.locked0 = np.zeros(n + 1, bool)
        self.final0 = np.zeros(n + 1, bool)
        for j, w in enumerate(self.weeks):
            p = projs[w].drop_duplicates("player_id").set_index("player_id").reindex(ids)
            locked = p.locked.fillna(False).astype(bool).to_numpy()
            final = locked & p.actual.notna().to_numpy() if "actual" in p else locked
            proj = p.proj.fillna(0.0).to_numpy()
            self.pts[:n, j] = np.where(final, p.actual.fillna(0.0).to_numpy() if "actual" in p else proj, proj)
            sd = ((p.p90 - p.p10) / SD_Z).fillna(0.0).to_numpy() if "p90" in p else np.zeros(n)
            self.var[:n, j] = np.where(final, 0.0, sd ** 2)
            pos = p.position.to_numpy()
            need = (self.pos[:n] == "") & pd.notna(pos)
            self.pos[:n][need] = pos[need]
            if j == 0:
                # Game already played (a bye week is not a lock: there is nothing to score either way).
                has_game = p.game_id.notna().to_numpy() if "game_id" in p else np.ones(n, bool)
                self.locked0[:n] = locked & has_game
                self.final0[:n] = final
        roster_pos = {s.player_id: s.position for t in league.teams.values() for s in t.roster if s.player_id}
        for p_, i in self.idx.items():
            if not self.pos[i]:
                self.pos[i] = roster_pos.get(p_, "")
        self.value = {} if values is None else dict(zip(values.player_id, values.value.fillna(0.0)))

    def rows(self, pids) -> np.ndarray:
        return np.array([self.idx.get(p, len(self.idx)) for p in pids], int)

    @staticmethod
    def _fill(pts: np.ndarray, pos: np.ndarray, slots: list[str]) -> np.ndarray:
        """(rows, weeks) points -> (rows, weeks) starter mask. Dedicated slots take the best at the position,
        then flex-type slots, narrowest eligibility first, take the best eligible player left."""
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
            order[p] = m[o]                     # (k, W) row indices, best first per week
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


FA_PER_POS = 3                # free agents per position considered for an open roster spot
FA_MIN_GAIN = 1.0             # ROS lineup points a pickup must add (else the spot stays open)
OUT = {"IR", "Out", "PUP", "Suspended", "Doubtful", "NFI"}


def free_agents(league: League, values: pd.DataFrame, per_pos: int = FA_PER_POS) -> list:
    """The best available players by ROS points, per position, as bench roster spots ("fa:<id>")."""
    from .leagues.base import RosterSpot
    if "ros_pts" not in values:
        return []
    rostered ={s.player_id for t in league.teams.values() for s in t.roster if s.player_id}
    v = values[~values.player_id.isin(rostered) & values.ros_pts.notna() & (values.ros_pts > 0)]
    if "injury" in v:
        v = v[~v.injury.fillna("").isin(OUT)]
    v = v.drop_duplicates("player_id").sort_values("ros_pts", ascending=False).groupby("position").head(per_pos)
    return [RosterSpot(f"fa:{r.player_id}", r.name, r.position, "BENCH", False, r.player_id) for r in v.itertuples()]


def open_spots(team, roster_size: int | None) -> int:
    if not roster_size:
        return 0
    return max(roster_size - sum(1 for s in team.roster if s.slot not in ("IR", "TAXI")), 0)


def best_pickups(sc: "Scorer", spots: list, n: int, fas: list, zero0: set | None = None,
                 taken: set | None = None) -> list:
    """Greedy: fill `n` open spots, each with the free agent who adds the most ROS lineup points."""
    picks, spots = [], list(spots)
    taken = set() if taken is None else taken
    for _ in range(n):
        base = sc.totals(*sc.pick(spots, zero0))[0].sum()
        best, gain = None, FA_MIN_GAIN
        for fa in fas:
            if fa.player_id in taken or any(s.player_id == fa.player_id for s in spots):
                continue
            g = sc.totals(*sc.pick(spots + [fa], zero0))[0].sum() - base
            if g > gain:
                best, gain = fa, g
        if best is None:
            break
        picks.append(best)
        spots.append(best)
        taken.add(best.player_id)
    return picks


def fill_open_spots(league_after: League, teams: list[str], sc: "Scorer", fas: list, locked: set,
                    orig: dict[str, set], before: League) -> dict[str, list[str]]:
    """Give each listed team the trade left short-handed its best free-agent pickups (in place: the teams must
    be apply_trade copies). Only spots the trade opened are filled: a spot that was already empty is empty in
    the before-trade version too. Returns {team_id: names added}."""
    added, taken = {}, set()
    for t in teams:
        team = league_after.teams[t]
        n = open_spots(team, league_after.roster_size) - open_spots(before.teams[t], before.roster_size)
        if n:
            picks = best_pickups(sc, team.roster, n, fas, locked - orig[t], taken)
            team.roster = team.roster + picks
            if picks:
                added[t] = [p.name for p in picks]
    return added


def _roster_after(team, out_ids: set, in_spots: list, roster_size: int | None, value: dict) -> tuple[list, list]:
    """(spots kept, names dropped), mirroring trades.apply_trade (incoming players arrive on the bench)."""
    keep = [s for s in team.roster if s.platform_id not in out_ids]
    inc = [type(s)(s.platform_id, s.name, s.position, "BENCH", False, s.player_id) for s in in_spots]
    new = keep + inc
    dropped = []
    if roster_size:
        active = [s for s in new if s.slot not in ("IR", "TAXI")]
        extra = len(active) - roster_size
        if extra > 0:
            cands = sorted([s for s in keep if s.slot not in ("IR", "TAXI") and not s.starter],
                           key=lambda s: value.get(s.player_id, 0.0))[:extra]
            dropped = [s.name for s in cands]
            drop = {s.platform_id for s in cands}
            new = [s for s in new if s.platform_id not in drop]
    return new, dropped


def _phi(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def _opponent(info, week: int, team: str) -> str | None:
    for x, y in (info.schedule.get(week, []) if info is not None else []):
        if x == team:
            return y
        if y == team:
            return x
    return None


def levels_for(objectives: dict[str, str] | None, preset: str | None = None) -> dict[str, str]:
    lv = dict(PRESETS.get(preset or "balanced", PRESETS["balanced"])) if not objectives else dict(objectives)
    lv = {k: v for k, v in lv.items() if k in UNITS and v in WEIGHTS}
    if not any(WEIGHTS[v] > 0 for v in lv.values()):
        lv["ros"] = "want"  # something has to be maximized
    return lv


# ---------------------------------------------------------------------------- stage 2: batch simulation

def simulate_versions(sc: Scorer, league: League, info, base: pd.DataFrame, projs: dict[int, pd.DataFrame],
                      vm: VarianceModel, versions: list[League], teams: list[list[str]], n_sims: int,
                      seed: int = 7) -> list[dict]:
    """Season outcomes for several versions of the league in one correlated simulation.

    versions[0] must be the league as it is. A team object shared between versions (untouched by a deal) is
    set and summed once. Returns, per version, {team_id: metrics} for the teams listed in `teams[k]`."""
    weeks = sc.weeks
    ids = list(league.teams)
    reg, po = season_weeks(info)
    po_set = set(po)
    # Players that cannot score for their new team this week: game over, not originally on that team.
    orig = {t: {s.player_id for s in tm.roster} for t, tm in league.teams.items()}
    locked = {sc.ids[i] for i in np.where(sc.locked0[:-1])[0]}
    picks = {}  # id(team object) -> (rows, mask)
    for lg in versions:
        for t, tm in lg.teams.items():
            if id(tm) not in picks:
                picks[id(tm)] = sc.pick(tm.roster, locked - orig[t])
    # One draw per player per week, shared by every version.
    sims, col = {}, {}
    for j, w in enumerate(weeks):
        used = sorted({int(r) for rows, mask in picks.values() for r in rows[mask[:, j]] if r < len(sc.ids)})
        pids = [sc.ids[r] for r in used]
        p = projs[w].drop_duplicates("player_id").set_index("player_id").reindex(pids).reset_index()
        p = p[p.position.notna()].reset_index(drop=True)
        sims[w] = vm.simulate(p, n_sims=n_sims, seed=seed + w).astype(np.float32)
        col[w] = {pid: k for k, pid in enumerate(p.player_id)}
    team_sum = {}

    def sums(tm) -> tuple[dict, dict]:
        key = id(tm)
        if key not in team_sum:
            rows, mask = picks[key]
            s, pp = {}, {}
            for j, w in enumerate(weeks):
                c = [col[w][sc.ids[r]] for r in rows[mask[:, j]] if r < len(sc.ids) and sc.ids[r] in col[w]]
                s[w] = sims[w][:, c].sum(axis=1) if c else np.zeros(n_sims, np.float32)
                pp[w] = float(np.where(mask[:, j], sc.pts[rows, j], 0.0).sum())
            team_sum[key] = (s, pp)
        return team_sum[key]

    week0 = sc.week0
    out = []
    for k, lg in enumerate(versions):
        per = {t: sums(tm) for t, tm in lg.teams.items()}
        scores = {w: np.stack([per[t][0][w] for t in ids], axis=1).astype(float) for w in weeks}
        proj_pts = {w: {t: per[t][1][w] for t in ids} for w in weeks}
        o = outcomes(lg, info, base, scores, proj_pts, n_sims)
        by = {x["team_id"]: x for x in o["teams"]}
        res = {}
        for t in teams[k]:
            j = ids.index(t)
            opp = _opponent(info, week0, t) if week0 <= info.reg_season_end else None
            win = None
            if opp is not None:
                a, b = scores[week0][:, j], scores[week0][:, ids.index(opp)]
                win = float((a > b).mean() + 0.5 * (a == b).mean())
            weekly = np.stack([scores[w][:, j] for w in weeks], axis=1)
            res[t] = {"this_week": win, "this_week_pts": proj_pts[week0][t],
                      "ros": sum(proj_pts[w][t] for w in weeks),
                      "playoff_pts": sum(proj_pts[w][t] for w in weeks if w in po_set),
                      "playoff_odds": by[t]["playoff_pct"], "champ_odds": by[t]["champ_pct"],
                      "bye_odds": by[t]["bye_pct"], "proj_wins": by[t]["proj_wins"],
                      "floor": float(np.percentile(weekly, 10, axis=0).mean()),
                      "ceiling": float(np.percentile(weekly, 90, axis=0).mean())}
        out.append(res)
        for tm in lg.teams.values():   # changed teams are not reused by other versions
            if k > 0 and all(tm is not b for b in versions[0].teams.values()):
                team_sum.pop(id(tm), None)
    return out


def _delta(before: dict, after: dict) -> dict:
    out = {}
    for k, a in after.items():
        b = before.get(k)
        out[k] = {"before": b, "after": a, "delta": None if a is None or b is None else a - b}
    return out


# ---------------------------------------------------------------------------- search

def find(league: League, info, projs: dict[int, pd.DataFrame], values: pd.DataFrame, me: str, marked: list[str],
         mode: str = "only", must_all: bool = True, objectives: dict[str, str] | None = None,
         preset: str | None = None, fair: float = 0.9, max_give: int = 3, max_get: int = 3,
         partners: list[str] | None = None, want: list[str] | None = None, partner_guard: float | None = 15.0,
         limit: int = 25, depth: str = "standard", base: pd.DataFrame | None = None,
         vm: VarianceModel | None = None, seed: int = 7) -> dict:
    """Search, shortlist and (when `vm` and `base` are given) simulate. Without a variance model the ranking
    uses the stage-1 proxies only (tests, quick previews)."""
    lv = levels_for(objectives, preset)
    weights = {k: WEIGHTS[v] for k, v in lv.items() if WEIGHTS[v] > 0}
    protect = [k for k, v in lv.items() if v == "protect"]
    fas = free_agents(league, values)
    sc = Scorer(league, projs, values, extra_ids=[f.player_id for f in fas])
    v = values.drop_duplicates("player_id").set_index("player_id")
    mkt = v.market.fillna(0.0).to_dict() if "market" in v else {}
    ours = v.value.fillna(0.0).to_dict()
    weeks = sc.weeks
    reg, po = season_weeks(info)
    po_mask = np.array([w in set(po) for w in weeks])
    reg_mask = np.array([w <= info.reg_season_end for w in weeks])
    my_team = league.teams[me]
    by_pid = {s.platform_id: s for t in league.teams.values() for s in t.roster}
    marked = [m for m in marked if m in {s.platform_id for s in my_team.roster}]
    if not marked:
        return {"trades": [], "scenarios": [], "searched": 0, "levels": lv}
    week0 = sc.week0
    opp0 = {t: _opponent(info, week0, t) for t in league.teams} if week0 <= info.reg_season_end else {}
    orig = {t: {s.player_id for s in tm.roster} for t, tm in league.teams.items()}
    locked = {sc.ids[i] for i in np.where(sc.locked0[:-1])[0]}

    def tradable(s):
        return s.position not in SKIP_POS and s.player_id is not None

    # Subsets of the marked players are always searched: they are the building blocks of split scenarios.
    subsets = [tuple(c) for k in range(1, len(marked) + 1) for c in itertools.combinations(marked, k)]
    if mode == "only":
        gives = subsets
    else:
        extras = sorted([s for s in my_team.roster if s.platform_id not in marked and tradable(s)],
                        key=lambda s: -(mkt.get(s.player_id, 0) + ours.get(s.player_id, 0)))[:EXTRA_POOL]
        room = max(max_give - len(marked), 0)
        gives = [tuple(marked) + tuple(s.platform_id for s in c)
                 for k in range(room + 1) for c in itertools.combinations(extras, k)]
        gives += [g for g in subsets if len(g) < len(marked)]

    base_cache = {}

    def lineup(tid, spots):
        rows, mask = sc.pick(spots, locked - orig[tid])
        return sc.totals(rows, mask)

    def base_l(tid):
        if tid not in base_cache:
            base_cache[tid] = lineup(tid, league.teams[tid].roster)
        return base_cache[tid]

    def win0(tid, pts, var, after):
        o = opp0.get(tid)
        if o is None:
            return None
        op, ov = after.get(o, base_l(o))
        return _phi((pts[0] - op[0]) / math.sqrt(max(var[0] + ov[0], 1.0)))

    pickup_cache = {}

    def pickups(tid: str) -> list:
        """Stage-1 shortcut: the free agents that best fit this team as it is now, best first (the exact,
        post-trade choice is made for the simulated shortlist)."""
        if tid not in pickup_cache:
            pickup_cache[tid] = best_pickups(sc, league.teams[tid].roster, 2, fas, locked - orig[tid])
        return pickup_cache[tid]

    def fast(changes: dict[str, tuple[set, list]]) -> dict:
        """Stage-1 evaluation. changes = {team_id: (platform ids leaving, spots arriving)}."""
        after, dropped = {}, {}
        for tid, (out_ids, in_spots) in changes.items():
            spots, d = _roster_after(league.teams[tid], out_ids, in_spots, league.roster_size, sc.value)
            if league.roster_size:
                n_open = (league.roster_size - sum(1 for s in spots if s.slot not in ("IR", "TAXI"))
                          - open_spots(league.teams[tid], league.roster_size))
                spots = spots + pickups(tid)[:max(n_open, 0)]
            after[tid] = lineup(tid, spots)
            if d:
                dropped[tid] = d
        res = {}
        for tid in changes:
            (bp, bv), (ap, av) = base_l(tid), after[tid]
            wb, wa = win0(tid, bp, bv, {}), win0(tid, ap, av, after)
            d = ap - bp
            res[tid] = {"ros": float(d.sum()), "playoff_pts": float(d[po_mask].sum()),
                        "reg_pts": float(d[reg_mask].sum()), "this_week_pts": float(d[0]),
                        "this_week": None if wb is None else wa - wb,
                        "floor": float(((ap - Z10 * np.sqrt(av)) - (bp - Z10 * np.sqrt(bv))).mean()),
                        "ceiling": float(((ap + Z10 * np.sqrt(av)) - (bp + Z10 * np.sqrt(bv))).mean())}
        return {"teams": res, "dropped": dropped}

    def proxies(r: dict) -> dict:
        return {"this_week": r["this_week"] if r["this_week"] is not None else r["this_week_pts"] / 30,
                "ros": r["ros"], "playoff_pts": r["playoff_pts"], "playoff_odds": r["reg_pts"],
                "champ_odds": r["playoff_pts"] + 0.3 * r["reg_pts"], "floor": r["floor"], "ceiling": r["ceiling"]}

    def screen(d: dict) -> float:
        if partner_guard is not None and any(t != me and x["ros"] < -partner_guard for t, x in d["teams"].items()):
            return -np.inf  # they would see their lineup gutted
        px = proxies(d["teams"][me])
        if any(px[k] < -PROXY_UNITS[k][1] for k in protect):
            return -np.inf
        return sum(w * px[k] / PROXY_UNITS[k][0] for k, w in weights.items())

    others = [t for t in league.teams if t != me and (not partners or t in partners)]
    want = set(want or [])
    cands, searched = [], 0
    give_mv = {g: package_value([mkt.get(by_pid[x].player_id, 0) for x in g]) for g in gives}
    for pt in others:
        team = league.teams[pt]
        pool = sorted([s for s in team.roster if tradable(s)],
                      key=lambda s: -(mkt.get(s.player_id, 0) + ours.get(s.player_id, 0)))[:POOL]
        gets = [c for k in range(1, max_get + 1) for c in itertools.combinations(pool, k)]
        get_mv = np.array([package_value([mkt.get(s.player_id, 0) for s in c]) for c in gets])
        for g in gives:
            gm = give_mv[g]
            ok = np.where((gm >= fair * get_mv) & (gm <= OVERPAY * np.maximum(get_mv, 1.0)))[0]
            for i in ok:
                c = gets[i]
                if want and not any(s.position in want for s in c):
                    continue
                if len(g) + len(c) > 6:
                    continue
                searched += 1
                give_spots = [by_pid[x] for x in g]
                d = fast({me: (set(g), list(c)), pt: ({s.platform_id for s in c}, give_spots)})
                s_ = screen(d)
                if not np.isfinite(s_):
                    continue
                cands.append({"partner": pt, "give": g, "get": tuple(s.platform_id for s in c), "screen": s_,
                              "fast": d, "give_market": gm, "get_market": float(get_mv[i]),
                              "_give": give_spots, "_get": list(c)})

    cands.sort(key=lambda c: (-c["screen"], len(c["give"]) + len(c["get"])))
    full = (lambda c: set(marked) <= set(c["give"])) if mode == "package" or must_all else (lambda c: True)
    n_sim, n_sims = DEPTH.get(depth, DEPTH["standard"])
    simulate = vm is not None and base is not None
    shortlist = _diverse([c for c in cands if full(c)], n_sim if simulate else limit,
                         per_partner=max(PER_PARTNER, math.ceil(2 * n_sim / max(len(others), 1))) if simulate
                         else PER_PARTNER, key="screen", tol=0.1)
    plans = _plans(cands, marked, me, fast, screen) if len(marked) > 1 else []
    plans = plans[:max(8, n_sim // 5)] if simulate else plans[:8]

    def player(s):
        return {"platform_id": s.platform_id, "player_id": s.player_id, "name": s.name, "position": s.position,
                "value": ours.get(s.player_id), "market": mkt.get(s.player_id),
                "locked_this_week": bool(sc.locked0[sc.idx.get(s.player_id, len(sc.idx))])}

    def edge(c):
        return (c["get_market"] - c["give_market"]) / max(c["get_market"], c["give_market"], 1.0)

    if simulate:
        versions, teams, dropped, added = [league], [list(league.teams)], [{}], [{}]
        for c in shortlist:
            lg, d = apply_trade(league, me, c["partner"], list(c["give"]), list(c["get"]), values)
            versions.append(lg)
            teams.append([me, c["partner"]])
            dropped.append(d)
            added.append(fill_open_spots(lg, [me, c["partner"]], sc, fas, locked, orig, league))
        for p in plans:
            lg, d = league, {}
            for c in p["combo"]:
                lg, dd = apply_trade(lg, me, c["partner"], list(c["give"]), list(c["get"]), values)
                d.update({k: d.get(k, []) + x for k, x in dd.items()})
            ts = [me] + [c["partner"] for c in p["combo"]]
            versions.append(lg)
            teams.append(ts)
            dropped.append(d)
            added.append(fill_open_spots(lg, ts, sc, fas, locked, orig, league))
        res = simulate_versions(sc, league, info, base, projs, vm, versions, teams, n_sims, seed)
        before = res[0]

        def metrics(k: int) -> dict:
            return {t: _delta(before[t], m) for t, m in res[k].items()}

        def final(m: dict) -> float:
            mine = m[me]

            def d(k):
                x = mine[k]["delta"]
                if k == "this_week" and x is None:  # no head-to-head game: lineup points stand in
                    return mine["this_week_pts"]["delta"] / 30
                return x or 0.0
            if any(d(k) < -UNITS[k][1] for k in protect):
                return -np.inf
            return sum(w * d(k) / UNITS[k][0] for k, w in weights.items())

        for i, c in enumerate(shortlist):
            c["metrics"], c["dropped"], c["added"] = metrics(1 + i), dropped[1 + i], added[1 + i]
            c["score"] = final(c["metrics"])
        for i, p in enumerate(plans):
            k = 1 + len(shortlist) + i
            p["metrics"], p["dropped"], p["added"] = metrics(k), dropped[k], added[k]
            p["score"] = final(p["metrics"])
    else:
        for c in shortlist + plans:
            c["metrics"], c["dropped"], c["added"] = _fast_metrics(c["fast"]), c["fast"]["dropped"], {}
            c["score"] = c["screen"]

    ranked = _diverse(_variants([c for c in shortlist if np.isfinite(c["score"])]), limit, PER_PARTNER,
                      key="score", tol=0.05)
    trades = [{"partner": c["partner"], "give": [player(s) for s in c["_give"]],
               "get": [player(s) for s in c["_get"]], "score": c["score"], "me": c["metrics"][me],
               "them": c["metrics"][c["partner"]], "market_give": c["give_market"], "market_get": c["get_market"],
               "market_edge": edge(c), "dropped": c["dropped"], "added": c["added"],
               "value_edge": sum(ours.get(s.player_id, 0) for s in c["_get"]) -
                             sum(ours.get(s.player_id, 0) for s in c["_give"]),
               "win_win": (c["metrics"][me]["ros"]["delta"] or 0) > 0 and (c["metrics"][c["partner"]]["ros"]["delta"] or 0) > 0,
               "variants": [{"out": by_pid[o].name, "in": by_pid[i].name, "score": sc_} for o, i, sc_ in c["variants"]]}
              for c in ranked]
    plans = _dedupe_plans(sorted([p for p in plans if np.isfinite(p["score"])], key=lambda p: -p["score"]), "score", 0.3)
    scenarios = [{"score": p["score"], "me": p["metrics"][me], "dropped": p["dropped"], "added": p["added"],
                  "trades": [{"partner": c["partner"], "give": [player(s) for s in c["_give"]],
                              "get": [player(s) for s in c["_get"]], "them": p["metrics"][c["partner"]],
                              "market_edge": edge(c)} for c in p["combo"]]}
                 for p in plans[:8]]
    return {"trades": trades, "scenarios": scenarios, "searched": searched, "packages": len(gives), "me": me,
            "levels": lv, "simulated": (len(shortlist) + len(plans)) if simulate else 0,
            "n_sims": n_sims if simulate else 0}


def _fast_metrics(d: dict) -> dict:
    """Stage-1 numbers in the same shape as simulated ones (deltas only)."""
    out = {}
    for t, r in d["teams"].items():
        out[t] = {k: {"before": None, "after": None, "delta": r.get(k)} for k in
                  ("this_week", "ros", "playoff_pts", "floor", "ceiling")}
        for k in ("playoff_odds", "champ_odds", "bye_odds", "proj_wins"):
            out[t][k] = {"before": None, "after": None, "delta": None}
        out[t]["this_week_pts"] = {"before": None, "after": None, "delta": r["this_week_pts"]}
    return out


def _diverse(cands: list[dict], limit: int, per_partner: int, key: str, tol: float) -> list[dict]:
    """Best first, at most `per_partner` per partner, and no deal that is a kept deal plus throw-ins that add
    under `tol` (in the ranking's units)."""
    cands = sorted(cands, key=lambda c: (-c[key], len(c["give"]) + len(c["get"])))
    kept, per = [], {}
    for c in cands:
        if per.get(c["partner"], 0) >= per_partner:
            continue
        gs, ts = set(c["give"]), set(c["get"])
        if any(k["partner"] == c["partner"] and set(k["give"]) <= gs and set(k["get"]) <= ts
               and k[key] >= c[key] - tol for k in kept):
            continue
        kept.append(c)
        per[c["partner"]] = per.get(c["partner"], 0) + 1
        if len(kept) >= limit:
            break
    return kept


def _plans(cands, marked, me, fast, screen, per_block: int = 4) -> list[dict]:
    """Split the marked players across partners: every partition of the marked set into 2+ blocks, each block a
    separate trade with a different partner, screened as one combined roster change."""
    def partitions(items):
        if len(items) == 1:
            yield [items]
            return
        first, rest = items[0], items[1:]
        for p in partitions(rest):
            for i in range(len(p)):
                yield p[:i] + [[first] + p[i]] + p[i + 1:]
            yield [[first]] + p

    best = {}
    for c in cands:
        if all(x in marked for x in c["give"]):  # blocks are plain subsets of the marked players
            best.setdefault(frozenset(c["give"]), []).append(c)
    plans = []
    for part in partitions(list(marked)):
        if len(part) < 2:
            continue
        blocks = [best.get(frozenset(b), [])[:per_block * 2] for b in part]
        if any(not b for b in blocks):
            continue
        for combo in itertools.product(*blocks):
            partners = [c["partner"] for c in combo]
            if len(set(partners)) < len(partners):
                continue
            changes = {me: (set().union(*(set(c["give"]) for c in combo)), [s for c in combo for s in c["_get"]])}
            for c in combo:
                changes[c["partner"]] = (set(c["get"]), c["_give"])
            d = fast(changes)
            plans.append({"combo": combo, "fast": d, "screen": screen(d)})
    return _dedupe_plans(sorted([p for p in plans if np.isfinite(p["screen"])], key=lambda p: -p["screen"]),
                         "screen", 0.1)


def _dedupe_plans(plans: list[dict], key: str, tol: float) -> list[dict]:
    """Drop a split that is a kept split with a throw-in added somewhere and no better (plans sorted best first)."""
    kept = []
    for p in plans:
        deals = {(c["partner"], c["give"]): set(c["get"]) for c in p["combo"]}
        if any(k.keys() == deals.keys() and all(k[d] <= deals[d] for d in deals) and ks >= p[key] - tol
               for k, ks, _ in kept):
            continue
        kept.append((deals, p[key], p))
    return [p for _, _, p in kept]


def _variants(cands: list[dict]) -> list[dict]:
    """Fold deals that differ from a better one only by swapping one incoming player (same partner, same players
    sent) into that deal's `variants` list: (player out, player in, score) - "or ask for X instead of Y"."""
    cands = sorted(cands, key=lambda c: -c["score"])
    kept = []
    for c in cands:
        c["variants"] = []
        g = set(c["get"])
        for k in kept:
            kg = set(k["get"])
            if k["partner"] == c["partner"] and k["give"] == c["give"] and len(kg) == len(g) and len(kg - g) == 1:
                k["variants"].append((next(iter(kg - g)), next(iter(g - kg)), c["score"]))
                break
        else:
            kept.append(c)
    return kept
