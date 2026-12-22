"""League analysis: standings from completed weeks and a Monte Carlo of the rest of the season.

Standings add what a record hides:
  * max possible points: the best lineup each roster could have started that week (same exact assignment the
    optimizer uses), so efficiency = points for / max possible points measures lineup decisions;
  * all-play record: your record had you played every team every week, which strips out schedule luck;
  * luck = actual wins - all-play expected wins.

The simulation plays out every remaining regular-season week and the playoff bracket. Each simulated week,
every team starts its best projected lineup (players already locked in this week keep their real points),
and all teams' starters are drawn jointly from the variance model, so players in the same NFL game stay
correlated across fantasy teams. With an injury outlook (ffproj.injuries), injuries play out per simulated
season and each simulated week starts the best available players (ffproj.simcore). Seeds follow the league's tiebreak (wins then points for, or points
for), division winners first when the league has divisions; the bracket gives top seeds the byes.
"""
from __future__ import annotations

import copy

import numpy as np
import pandas as pd

from .leagues.base import League, SeasonInfo
from .optimizer import _current, _fixed_from, max_points, roster_pool
from .variance import VarianceModel


def lineup_slots(league: League) -> list[str]:
    return [s for s in league.lineup_slots if s not in ("BENCH", "IR")]


def max_possible(slots: list[str], players: list[tuple[str, float]]) -> float:
    """Best lineup score from (position, points) pairs."""
    if not players:
        return 0.0
    pool = pd.DataFrame(players, columns=["position", "value"]).assign(name="", immovable=False)
    assign = max_points(pool, slots)
    return float(sum(pool.value[i] for i in assign if i is not None))


def standings(league: League, info: SeasonInfo) -> pd.DataFrame:
    slots = lineup_slots(league)
    ids = list(league.teams)
    res = pd.DataFrame(info.results, columns=["week", "team_id", "opp_id", "points"])
    out = pd.DataFrame(index=pd.Index(ids, name="team_id"))
    out["name"] = [league.teams[t].name for t in ids]
    out["owner"] = [league.teams[t].owner for t in ids]
    for c in ("wins", "losses", "ties", "pf", "pa", "games", "ap_wins", "ap_losses", "ap_ties", "exp_wins",
              "max_pf", "high", "low"):
        out[c] = 0.0
    out["high"], out["low"] = np.nan, np.nan
    if res.empty:
        out["efficiency"] = out["luck"] = out["avg_pf"] = out["avg_pa"] = out["form"] = np.nan
        out["luck_sd"] = out["luck_z"] = np.nan
        return out
    pts = res.set_index(["week", "team_id"]).points
    # How much luck a team could have had from the schedule: its H2H opponent is one draw from the other
    # teams, so each week contributes p(1-p) wins of variance. The median game is deterministic given the
    # team's own score, so it adds none.
    var_luck = pd.Series(0.0, index=out.index)
    for w, g in res.groupby("week"):
        scores = g.set_index("team_id").points
        n = len(scores)
        med = scores.median()
        for t, p in scores.items():
            if t not in out.index:
                continue
            above, below = (scores > p).sum(), (scores < p).sum()
            ties = n - 1 - above - below
            out.loc[t, ["ap_wins", "ap_losses", "ap_ties"]] += [below, above, ties]
            out.loc[t, "exp_wins"] += (below + 0.5 * ties) / max(n - 1, 1)
            p_win = (below + 0.5 * ties) / max(n - 1, 1)
            var_luck[t] += p_win * (1.0 - p_win)
            out.loc[t, "pf"] += p
            out.loc[t, "high"] = np.nanmax([out.loc[t, "high"], p])
            out.loc[t, "low"] = np.nanmin([out.loc[t, "low"], p])
            if info.median_game:
                out.loc[t, "wins" if p > med else "losses" if p < med else "ties"] += 1
                out.loc[t, "exp_wins"] += (below + 0.5 * (n - 1 - above - below)) / max(n - 1, 1)
        for r in g.itertuples():
            if r.team_id not in out.index or r.opp_id is None or (w, r.opp_id) not in pts.index:
                continue
            o = pts[(w, r.opp_id)]
            out.loc[r.team_id, "pa"] += o
            out.loc[r.team_id, "games"] += 1
            out.loc[r.team_id, "wins" if r.points > o else "losses" if r.points < o else "ties"] += 1
    for w, teams in info.week_points.items():
        for t, players in teams.items():
            if t in out.index:
                out.loc[t, "max_pf"] += max_possible(slots, players)
    if not info.week_points:
        out["max_pf"] = np.nan
    weeks = res.week.nunique()
    out["efficiency"] = out.pf / out.max_pf.replace(0, np.nan)
    out["luck"] = out.wins + 0.5 * out.ties - out.exp_wins
    out["luck_sd"] = np.sqrt(var_luck)
    out["luck_z"] = np.where(out.luck_sd > 0, out.luck / out.luck_sd.replace(0, np.nan), 0.0)
    out["avg_pf"] = out.pf / weeks
    out["avg_pa"] = out.pa / out.games.replace(0, np.nan)
    last3 = res[res.week > res.week.max() - 3].groupby("team_id").points.mean()
    out["form"] = out.index.map(last3)
    return out


def week_lineups(league: League, proj: pd.DataFrame, exclude: dict[str, set] | None = None) -> dict[str, pd.DataFrame]:
    """Every team's best projected lineup for one week. Players already locked into a slot stay there."""
    slots = lineup_slots(league)
    out = {}
    for tid, team in league.teams.items():
        pool = roster_pool(team, proj)
        if exclude and exclude.get(tid):
            pool = pool[~pool.player_id.isin(exclude[tid])]
        assign = max_points(pool, slots, _fixed_from(pool, _current(pool, slots)))
        out[tid] = pool.loc[[i for i in assign if i is not None]]
    return out


def bracket_order(size: int) -> list[int]:
    """Seed order of a standard bracket, e.g. 8 -> [1, 8, 4, 5, 2, 7, 3, 6] (1 and 2 can only meet in the final)."""
    order = [1]
    while len(order) < size:
        n = 2 * len(order)
        order = [s for x in order for s in (x, n + 1 - x)]
    return order


def _seed(wins: np.ndarray, pf: np.ndarray, info: SeasonInfo, ids: list[str]) -> np.ndarray:
    """(n_sims, n_teams) -> team index by seed (column 0 = 1st seed)."""
    key = pf if info.seeding == "points" else wins * 1e5 + pf
    order = np.argsort(-key, axis=1, kind="stable")
    if not info.divisions:
        return order
    div = np.array([info.divisions.get(t, 0) for t in ids])
    out = np.empty_like(order)
    for s in range(len(order)):
        o = order[s]
        winners, seen = [], set()
        for t in o:
            if div[t] not in seen:
                seen.add(div[t])
                winners.append(t)
        rest = [t for t in o if t not in winners]
        out[s] = winners + rest
    return out


def week_scores(leagues: list[League], projs: dict[int, pd.DataFrame], weeks: list[int], vm: VarianceModel,
                n_sims: int = 10000, seed: int = 0, exclude: dict[int, dict[str, set]] | None = None,
                avail=None):
    """Simulated weekly scores for one or more versions of the same league (e.g. before / after a trade).

    Each player is drawn once per week no matter which version or team he is on (common random numbers), so
    differences between versions are the roster change, not simulation noise. `exclude` = {week: {team_id:
    player_ids}} keeps players out of a team's lineup that week (a traded player whose game is already over).
    `avail` (injuries.Availability): injuries play out per simulated season and each simulated week starts the
    best available players (simcore). Returns ([{week: (n_sims, n_teams)}] per version,
    [{week: {team_id: expected lineup points}}] per version)."""
    from .simcore import Scorer, WeekSim
    weeks = [w for w in sorted(weeks) if w in projs]
    ids = list(leagues[0].teams)
    if not weeks:
        return [dict() for _ in leagues], [dict() for _ in leagues]
    extra = {s.player_id for lg in leagues for t in lg.teams.values() for s in t.roster if s.player_id}
    sc = Scorer(leagues[0], {w: projs[w] for w in weeks}, extra_ids=extra, avail=avail)
    ws = WeekSim(sc, projs, vm, n_sims, seed)
    ex = (exclude or {}).get(weeks[0], {})
    seen = {}
    scores, proj_pts = [], []
    for lg in leagues:
        per = {}
        for t, tm in lg.teams.items():
            if id(tm) not in seen:
                seen[id(tm)] = ws.team(tm.roster, set(ex.get(t, ())))
            per[t] = seen[id(tm)]
        scores.append({w: np.stack([per[t][0][w] for t in ids], axis=1).astype(float) for w in weeks})
        proj_pts.append({w: {t: per[t][1][w] for t in ids} for w in weeks})
    return scores, proj_pts


def season_weeks(info: SeasonInfo) -> tuple[list[int], list[int]]:
    reg = sorted(w for w in info.schedule if w <= info.reg_season_end)
    return reg, [w for r in info.playoff_rounds for w in r]


def simulate(league: League, info: SeasonInfo, projs: dict[int, pd.DataFrame], vm: VarianceModel,
             base: pd.DataFrame, n_sims: int = 10000, seed: int = 0, avail=None) -> dict:
    """Play out the season. `projs` = {week: projections} covering every remaining week through the final
    playoff week; `base` = standings() so far."""
    reg, po = season_weeks(info)
    scores, proj_pts = week_scores([league], projs, sorted(set(reg) | set(po)), vm, n_sims, seed, avail=avail)
    return outcomes(league, info, base, scores[0], proj_pts[0], n_sims)


def outcomes(league: League, info: SeasonInfo, base: pd.DataFrame, scores: dict, proj_pts: dict,
             n_sims: int, detail: bool = False) -> dict:
    """Standings, seeds and the playoff bracket from simulated weekly scores. With `detail`, also "champ":
    the champion's team index per simulation (-1: no bracket), for odds conditional on a week's result."""
    ids = list(league.teams)
    idx = {t: i for i, t in enumerate(ids)}
    n = len(ids)
    reg_weeks, po_weeks = season_weeks(info)
    wins = np.tile((base.wins + 0.5 * base.ties).reindex(ids).fillna(0).to_numpy(float), (n_sims, 1))
    pf = np.tile(base.pf.reindex(ids).fillna(0).to_numpy(float), (n_sims, 1))
    for w in reg_weeks:
        if w not in scores:
            continue
        s = scores[w]
        pf += s
        for a, b in info.schedule[w]:
            ia, ib = idx.get(a), idx.get(b)
            if ia is None or ib is None:
                continue
            wins[:, ia] += (s[:, ia] > s[:, ib]) + 0.5 * (s[:, ia] == s[:, ib])
            wins[:, ib] += (s[:, ib] > s[:, ia]) + 0.5 * (s[:, ia] == s[:, ib])
        if info.median_game:
            med = np.median(s, axis=1, keepdims=True)
            wins += (s > med) + 0.5 * (s == med)

    seeds = _seed(wins, pf, info, ids)
    seed_of = np.empty_like(seeds)
    rows = np.arange(n_sims)[:, None]
    seed_of[rows, seeds] = np.arange(n)[None, :]  # team -> 0-based seed
    n_po = min(info.playoff_teams, n)
    champ = np.full(n_sims, -1)
    finals = np.zeros((n_sims, n), bool)
    byes = 0
    if n_po >= 2 and all(w in scores for w in po_weeks):
        size = 1 << (n_po - 1).bit_length()
        byes = size - n_po
        order = bracket_order(size)
        slots = np.stack([seeds[:, s - 1] if s <= n_po else np.full(n_sims, -1) for s in order], axis=1)
        if slots.shape[1] == 2:
            for k in range(2):
                finals[np.arange(n_sims), slots[:, k]] = True
        for r, weeks in enumerate(info.playoff_rounds[:size.bit_length() - 1]):
            rs = sum(scores[w] for w in weeks)
            nxt = []
            for k in range(0, slots.shape[1], 2):
                a, b = slots[:, k], slots[:, k + 1]
                sa = np.where(a >= 0, rs[np.arange(n_sims), np.maximum(a, 0)], -np.inf)
                sb = np.where(b >= 0, rs[np.arange(n_sims), np.maximum(b, 0)], -np.inf)
                nxt.append(np.where(sa >= sb, a, b))
            slots = np.stack(nxt, axis=1)
            if slots.shape[1] == 2:
                for k in range(2):
                    finals[np.arange(n_sims), slots[:, k]] = True
        champ = slots[:, 0]

    rem_opp = {t: [] for t in ids}
    for w in reg_weeks:
        for a, b in info.schedule[w]:
            if a in rem_opp and b in rem_opp and w in proj_pts:
                rem_opp[a].append(proj_pts[w][b])
                rem_opp[b].append(proj_pts[w][a])
    teams = []
    for t in ids:
        j = idx[t]
        ts = seed_of[:, j]
        teams.append({
            "team_id": t,
            "proj_wins": float(wins[:, j].mean()), "wins_p10": float(np.percentile(wins[:, j], 10)),
            "wins_p90": float(np.percentile(wins[:, j], 90)), "proj_pf": float(pf[:, j].mean()),
            "playoff_pct": float((ts < n_po).mean()), "bye_pct": float((ts < byes).mean()) if byes else None,
            "final_pct": float(finals[:, j].mean()), "champ_pct": float((champ == j).mean()),
            "last_pct": float((ts == n - 1).mean()),
            "seed_dist": np.bincount(ts, minlength=n).astype(float) / n_sims,
            "strength": float(np.mean([proj_pts[w][t] for w in proj_pts])) if proj_pts else None,
            "sos": float(np.mean(rem_opp[t])) if rem_opp[t] else None,
            "weekly_proj": {w: proj_pts[w][t] for w in sorted(proj_pts)},
        })
    out = {"teams": teams, "reg_weeks": reg_weeks, "playoff_weeks": po_weeks, "playoff_teams": n_po,
           "byes": byes, "n_sims": n_sims}
    if detail:
        out["champ"] = champ
    return out
