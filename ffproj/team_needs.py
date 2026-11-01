"""Team needs: how each roster is built, what it lacks, what it can spare, and what a player is worth to it.

Roles. Every remaining week each team starts its best lineup (simcore.Scorer). A starter in a dedicated
position slot (QB, RB, WR, TE) counts 1.0; one who only starts because a flex slot is open counts FLEX_W (a
flex starter is a lineup decision, not a fixture); a QB in a superflex/OP slot counts 1.0 (the slot exists
to start QBs). A player's role is his points-weighted share of weeks in those slots.

Replaceability. A team does not lose a player's points when he leaves; it loses the gap to whoever fills
his spot, from any position the slot takes. That gap divided by his starting points above the waiver level
(the best free agents at his position) is his replaceability: 1 when nobody on the roster beats the waiver
wire for his spot, near 0 for a flex WR whose spot an RB4 fills almost as well.

Value to a team. market x fit, fit = BENCH_W + (1 - BENCH_W) x role x (REP_FLOOR + (1 - REP_FLOOR) x
replaceability), for players leaving (gap left behind) and arriving (gap filled). The role dominates: a
dedicated starter stays core even when his bench covers him (a superflex QB whose spot a WR could fill is
still the QB), while replaceability separates the flex and depth pieces a team would actually part with.
Need premium: market value is league-wide demand, and a team with a hole pays more. A player who would start at
one of the team's need positions (see Profiles) is worth up to NEED_PREMIUM above market to it, in full once
the need reaches NEED_FULL points per week above the league's median team. Packages of these values use a mild
consolidation curve (ROSTER_P): fit already discounts players who would not start, so the raw-market curve's
"extra bodies are worth less" would count that twice; what is left is a stud premium. A clear starter is valued near full market; a body who would sit or barely
move the lineup keeps BENCH_W (depth, a trade chip). The trade finder and calculator use it to judge whether a
partner would say yes: what he receives, valued for *his* roster, against what he gives up.

Profiles. Per team and position: points per week from that position's starters (flex included) and the
league rank, flex usage by position, upgrade value (lineup points per week a league-median starter at the
position would add: positional value for this roster in this league's slots), fragility (points per week lost
if the top player there goes down) and surplus (valuable players the lineup barely needs).
"""
from __future__ import annotations

from collections import Counter

import numpy as np

from .optimizer import ELIGIBLE

BENCH_W = 0.25     # value floor for a player who would not start for the team (depth, trade chip)
FLEX_W = 0.65      # a flex starter vs a dedicated starter
SKILL = ["QB", "RB", "WR", "TE"]
SUPER = {"SUPERFLEX", "OP"}
REP_FLOOR = 0.4    # replaceability adjusts the role, it does not erase it
NEED_PREMIUM = 0.25  # most a starter at a need position is worth above market to that team
NEED_FULL = 5.0      # need (points per week above the league's median team) that earns the full premium
ROSTER_P = 1.15      # consolidation exponent for packages of roster values (a stud premium)
SURPLUS_FIT = 0.5  # value to his own team at or below this share of market = surplus
WAIVER_DEPTH = 3   # waiver level = average points per game of the best N free agents at the position


def waiver_levels(values) -> dict[str, float]:
    """Points per week the waiver wire offers at each position (unrostered, healthy, best WAIVER_DEPTH)."""
    if values is None or "ros_ppg" not in values:
        return {}
    v = values[values.owner.isna()] if "owner" in values else values
    if "injury" in v:
        v = v[~v.injury.fillna("").isin(["IR", "Out", "PUP", "Suspended", "Doubtful", "NFI"])]
    return {p: float(g.nlargest(WAIVER_DEPTH, "ros_ppg").ros_ppg.mean())
            for p, g in v.dropna(subset=["ros_ppg"]).groupby("position")}


def roster_package(v) -> float:
    """Package value of roster values: (sum v^ROSTER_P)^(1/ROSTER_P)."""
    v = np.clip(np.asarray(v, float), 0, None)
    return float((v ** ROSTER_P).sum() ** (1 / ROSTER_P)) if len(v) else 0.0


def need_map(team_profile: dict) -> dict[str, float]:
    """{position: need in points per week} for a team's need positions (profile()["needs"])."""
    return {p: team_profile["positions"][p]["need"] for p in team_profile.get("needs", [])}


def fit_of(role, rep):
    return BENCH_W + (1 - BENCH_W) * np.asarray(role) * (REP_FLOOR + (1 - REP_FLOOR) * np.asarray(rep))


def _above(sc, rows, mask, loc, waiver) -> float:
    """Starting points of rows[loc] above the waiver level at their positions."""
    w = np.array([waiver.get(p, 0.0) for p in sc.pos[rows[loc]]])[:, None]
    return float(np.where(mask[loc], np.clip(sc.pts[rows[loc]] - w, 0, None), 0.0).sum())


def _dedicated(slots) -> Counter:
    return Counter(s for s in slots if len(ELIGIBLE.get(s, {s})) == 1)


BENCH, DEDICATED, FLEX, SUPERFLEX = 0, 1, 2, 3
KIND_W = np.array([0.0, 1.0, FLEX_W, 1.0])
LABELS = {BENCH: "bench", DEDICATED: "starter", FLEX: "flex", SUPERFLEX: "superflex"}


def slot_kinds(sc, rows: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """(rows, weeks) kind of each start. Dedicated slots take the best at the position (as Scorer._fill
    does), so a position's starters beyond its dedicated slots are in a flex slot; a QB there is in the
    superflex when the league has one."""
    pos, pts = sc.pos[rows], sc.pts[rows]
    ded = _dedicated(sc.slots)
    sf = any(s in SUPER for s in sc.slots)
    k = np.zeros(mask.shape, int)
    for p in set(pos):
        m = np.where(pos == p)[0]
        extra = SUPERFLEX if (p == "QB" and sf) else FLEX
        n_ded = ded.get(p, 0)
        if len(m) <= n_ded:  # every starter here is in a dedicated slot
            k[m] = np.where(mask[m], DEDICATED, BENCH)
            continue
        sp = np.where(mask[m], pts[m], -np.inf)
        rank = np.argsort(np.argsort(-sp, axis=0, kind="stable"), axis=0, kind="stable")
        k[m] = np.where(mask[m], np.where(rank < n_ded, DEDICATED, extra), BENCH)
    return k


def slot_weights(sc, rows: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """(rows, weeks) weight of each start: 1.0 dedicated slot, FLEX_W flex, 1.0 for a QB in a superflex."""
    return KIND_W[slot_kinds(sc, rows, mask)]


def _lineup(sc, rows: np.ndarray):
    """(starter mask, points per week) of the best lineup from these rows, every remaining week."""
    pts = sc.pts[rows]
    mask = sc._fill(pts, sc.pos[rows], sc.slots)
    return mask, np.where(mask, pts, 0.0).sum(axis=0)


def roles(sc, rows: np.ndarray, mask: np.ndarray, kinds: np.ndarray | None = None) -> np.ndarray:
    """Per row: points-weighted share of remaining weeks in a lineup slot, weighted by slot_weights."""
    pts = np.clip(sc.pts[rows], 0.0, None)
    w = KIND_W[slot_kinds(sc, rows, mask) if kinds is None else kinds]
    tot = pts.sum(axis=1)
    return np.where(tot > 0, (w * pts).sum(axis=1) / np.maximum(tot, 1e-9), 0.0)


def team_value(sc, with_ids: list[str], without_ids: list[str], moving: list[str], market: dict,
               waiver: dict, labels: bool = True, cache: dict | None = None, lineup=None,
               needs: dict[str, float] | None = None) -> dict:
    """What `moving` is worth to a team whose roster is `with_ids` with them and `without_ids` without them.
    Returns {"value": package values (list, per moving player), "fit": per player, "role": per player,
    "label": per player (with `labels`), "replace": shared replaceability, "gain": lineup points per week they
    are worth to the team}. `cache`: {roster: lineup total} shared across calls (the trade finder); `lineup`:
    (rows, starter mask) of `with_ids` already computed by the caller; `needs`: need_map of the team, for the
    need premium (players who would start there: role >= 0.5)."""
    if lineup is not None and all(p in with_ids for p in moving):
        rw, mask = lineup
        tot_w = np.where(mask, sc.pts[rw], 0.0).sum(axis=0)
    else:
        with_ids = list(with_ids) + [p for p in moving if p not in with_ids]  # e.g. a player moving off IR
        rw = sc.rows(with_ids)
        mask, tot_w = _lineup(sc, rw)
    key = tuple(sorted(without_ids))
    if cache is not None and key in cache:
        tot_wo = cache[key]
    else:
        tot_wo = float(_lineup(sc, sc.rows(without_ids))[1].sum())
        if cache is not None:
            cache[key] = tot_wo
    loc = [with_ids.index(p) for p in moving]
    above = _above(sc, rw, mask, loc, waiver)
    gain = float(tot_w.sum() - tot_wo)
    rep = float(np.clip(gain / above, 0.0, 1.0)) if above > 0 else 0.0
    kinds = slot_kinds(sc, rw, mask)
    role = roles(sc, rw, mask, kinds)[loc]
    fit = fit_of(role, rep)
    if needs:
        pos = sc.pos[rw[loc]]
        prem = np.array([1 + NEED_PREMIUM * min(max(needs.get(p, 0.0), 0.0) / NEED_FULL, 1.0) for p in pos])
        fit = fit * np.where(role >= 0.5, prem, 1.0)
    return {"value": [market.get(p, 0.0) * f for p, f in zip(moving, fit)], "fit": fit.tolist(),
            "role": role.tolist(), "replace": rep, "gain": gain / max(len(sc.weeks), 1),
            "label": [role_label(kinds[i], sc.pts[rw[i]]) for i in loc] if labels else None}


def role_label(kinds: np.ndarray, pts: np.ndarray) -> str:
    """Most common use (points-weighted) over the remaining weeks: starter, flex, superflex or bench."""
    pts = np.clip(pts, 0, None)
    if pts.sum() <= 0:
        return "bench"
    share = np.bincount(kinds, weights=pts, minlength=4) / pts.sum()
    return LABELS[int(np.argmax(share))] if share[1:].sum() >= 0.5 else "bench"


def profile(league, sc, values=None) -> dict:
    """{team_id: {"positions": {pos: {...}}, "needs": [pos...], "surplus": [...], "players": [...]}}."""
    market = {} if values is None or "market" not in values else dict(
        zip(values.player_id, values.market.fillna(0.0)))
    waiver = waiver_levels(values)
    W = len(sc.weeks)
    ded = _dedicated(sc.slots)
    n_teams = len(league.teams)
    base = {}
    for tid, t in league.teams.items():
        ids = [s.player_id for s in t.roster if s.player_id and s.slot not in ("IR", "TAXI")]
        rows = sc.rows(ids)
        mask, tot = _lineup(sc, rows)
        base[tid] = (ids, rows, mask, tot)
    # League-median starter at each position: the weekly points of the (n_teams x slots / 2)-th best starter.
    median = {}
    for p in SKILL:
        pts = []
        for ids, rows, mask, _ in base.values():
            m = sc.pos[rows] == p
            pts.append(np.where(mask[m], sc.pts[rows[m]], np.nan))
        allp = np.concatenate([x for x in pts if len(x)]) if any(len(x) for x in pts) else np.zeros((0, W))
        k = max(int(n_teams * max(ded.get(p, 0), 1) / 2), 1)
        srt = -np.sort(-np.nan_to_num(allp, nan=-np.inf), axis=0)
        median[p] = np.where(np.isfinite(srt[k - 1]), srt[k - 1], 0.0) if len(srt) >= k else np.zeros(W)
    pos_pts = {p: {} for p in SKILL}
    out = {}
    for tid, (ids, rows, mask, tot) in base.items():
        pos = sc.pos[rows]
        info = {}
        flex = Counter()
        kinds = slot_kinds(sc, rows, mask)
        for p in SKILL:
            m = pos == p
            pw = float(np.where(mask[m], sc.pts[rows[m]], 0.0).sum() / W)
            pos_pts[p][tid] = pw
            flex[p] = float((kinds[m] == FLEX).sum() / W)
            # Upgrade: a league-median starter at p added to the roster.
            pts = np.vstack([sc.pts[rows], median[p][None, :]])
            mk = sc._fill(pts, np.append(pos, p), sc.slots)
            up = float((np.where(mk, pts, 0.0).sum(axis=0) - tot).sum() / W)
            # Fragility: the top player at p goes down for the rest of the season.
            frag = 0.0
            if m.any():
                top = np.where(m)[0][np.argmax(sc.pts[rows[m]].sum(axis=1))]
                keep = np.delete(rows, top)
                frag = float((tot - _lineup(sc, keep)[1]).sum() / W)
            info[p] = {"starter_ppw": pw, "upgrade_ppw": up, "fragility_ppw": frag,
                       "starters": float(mask[m].sum() / W), "dedicated": ded.get(p, 0)}
        players = []
        r = roles(sc, rows, mask)
        for i, pid in enumerate(ids):
            if pos[i] not in SKILL:
                continue
            keep = np.delete(rows, i)
            loss = float((tot - _lineup(sc, keep)[1]).sum())
            sp = _above(sc, rows, mask, [i], waiver)
            rep = float(np.clip(loss / sp, 0, 1)) if sp > 0 else 0.0
            fit = float(fit_of(r[i], rep))
            players.append({"player_id": pid, "position": pos[i], "role": role_label(kinds[i], sc.pts[rows[i]]),
                            "start_share": float(r[i]), "replaceability": rep, "fit": float(fit),
                            "loss_ppw": loss / W, "market": market.get(pid)})
        mk_vals = [x["market"] for x in players if x["market"]]
        floor = float(np.median(mk_vals)) if mk_vals else 0.0
        surplus = sorted([x for x in players if (x["market"] or 0) >= floor and x["fit"] <= SURPLUS_FIT],
                         key=lambda x: -(x["market"] or 0))
        tot_flex = sum(flex.values())
        out[tid] = {"positions": info, "players": players, "surplus": [x["player_id"] for x in surplus],
                    "flex_mix": {p: (flex[p] / tot_flex if tot_flex else 0.0) for p in SKILL if p != "QB"},
                    "lineup_ppw": float(tot.sum() / W)}

    for p in SKILL:
        order = sorted(pos_pts[p], key=lambda t: -pos_pts[p][t])
        for k, t in enumerate(order):
            out[t]["positions"][p]["rank"] = k + 1
    # Needs are relative: every roster gains most from RB/WR help (more slots), so a need is an upgrade worth
    # more to this team than to the league's median team, at a position where it ranks in the bottom half.
    med_up = {p: float(np.median([d["positions"][p]["upgrade_ppw"] for d in out.values()])) for p in SKILL}
    for tid, d in out.items():
        for p, x in d["positions"].items():
            x["need"] = x["upgrade_ppw"] - med_up[p]
        ups = sorted(((p, x["need"]) for p, x in d["positions"].items()
                      if x["rank"] > n_teams / 2 and x["need"] >= 0.5), key=lambda z: -z[1])
        d["needs"] = [p for p, _ in ups][:2]
        d["strengths"] = [p for p in SKILL if d["positions"][p]["rank"] <= max(n_teams // 4, 1)]
    return out
