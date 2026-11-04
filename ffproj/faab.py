"""FAAB advisor: what a free agent is worth to your team, whether his role is real, and what he'll likely cost
in your league. It does not predict whether a bid wins: that was tested and failed (docs/DECISIONS.md,
2026-11-04: who else bids is not predictable from lineup worth, and on 718 past bids the predicted win chance
scored worse than a constant).

Worth (team fit). For every team, the rest-of-season lineup points he adds (simcore.Scorer lineups on the
injury-priced projections, playoff weeks counted drops.PLAYOFF_W times), per remaining week. A player a team
would only bench is worth ~0 to it. Validated: on 649 past pickups the projected edge over the dropped player
correlated +0.59 with the next four weeks (season points per game: +0.33).

Role trend (ffproj.usage). A snap / target / carry share jump going into the week, with how often jumps like
it hold. Shown as evidence, not added to the projection.

Expected price. A gradient-boosted quantile model of the winning bid as a share of the league's budget
(artifacts/faab_price.json, trained by scripts/train_faab_price.py on ~50,000 won claims in ~500 anonymized
Sleeper leagues). Inputs are only what was known when waivers ran: the player's usage and production, his
room on the depth chart, rookie status and draft round, and the league: type (redraft / keeper / dynasty),
size, budget, scoring, week and its own winning bids so far this season. With whole leagues held out it ranks
prices with correlation 0.38 and a median error of 1.5% of budget; the 10-90% range covers ~89% of winning
bids. It is a range for planning, not a bid that wins.

Rivals. Facts only: the other teams that would start him, and their budget left.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

from .config import ARTIFACT_DIR
from .drops import PLAYOFF_W

MIN_PPW = 0.3          # a team gaining less than this per remaining week would not start him
PRICE_PATH = ARTIFACT_DIR / "faab_price.json"
LEAGUE_TYPES = ("redraft", "keeper", "dynasty")
POSITIONS = ("QB", "RB", "WR", "TE")
# Model inputs, in order. Positions and league types are one-hot so the exported trees stay purely numeric.
PRICE_FEATURES = (["pos_QB", "pos_RB", "pos_WR", "pos_TE", "type_redraft", "type_keeper", "type_dynasty",
                   "teams", "budget", "rec", "te_prem", "superflex", "week", "lg_median", "lg_n", "lg_spent",
                   "rookie", "draft_round", "n_games", "pts_rec", "pts_pri", "snap_rec", "snap_pri", "snap_jump",
                   "pts_jump", "tsh_rec", "csh_rec", "weeks_since", "ls_ppg", "ls_games", "pts_last", "snap_last",
                   "room_rank", "vacated", "room_top"])


# ---------------------------------------------------------------------------- worth

def worth(sc, rosters: dict[str, list[str]], candidates: list[str], playoff_weeks) -> dict[str, dict[str, float]]:
    """{candidate: {team_id: weighted rest-of-season lineup points he adds}} from one Scorer."""
    po = set(playoff_weeks)
    w = np.array([PLAYOFF_W if wk in po else 1.0 for wk in sc.weeks])
    out = {c: {} for c in candidates}
    for tid, ids in rosters.items():
        rows = sc.rows(ids)
        base = sc.lineup(rows)[0]
        for c in candidates:
            if c in ids:
                continue
            with_c = sc.lineup(np.append(rows, sc.rows([c])))[0]
            out[c][tid] = float(((with_c - base) * w).sum())
    return out


# ---------------------------------------------------------------------------- expected price

def league_features(bids: list[dict], week: int, teams: int, budget: float, league_type: str, rec: float,
                    te_prem: float, superflex: bool) -> dict:
    """The league's side of the price model. `bids`: this season's claims (sleeper.waiver_bids)."""
    won = sorted((b for b in bids if b["status"] == "complete" and b["bid"] is not None and b["week"] < week),
                 key=lambda b: b["week"])
    shares = [b["bid"] / budget for b in won]
    f = {f"type_{t}": float(league_type == t) for t in LEAGUE_TYPES}
    return f | {"teams": float(teams), "budget": float(budget), "rec": float(rec), "te_prem": float(te_prem),
                "superflex": float(superflex), "week": float(week),
                "lg_median": float(np.median(shares)) if shares else np.nan, "lg_n": float(len(shares)),
                "lg_spent": float(sum(b["bid"] for b in won) / (teams * budget))}


def player_features(usage: dict, position: str, rookie: bool, draft_round: float | None) -> dict:
    """The player's side of the price model. `usage`: ffproj.usage.Usage.before()."""
    f = {f"pos_{p}": float(position == p) for p in POSITIONS}
    f |= {"rookie": float(rookie), "draft_round": 8.0 if draft_round is None or pd.isna(draft_round) else float(draft_round)}
    for k in PRICE_FEATURES:
        if k not in f and k in usage:
            f[k] = usage[k]
    return f


def feature_frame(rows: list[dict]) -> pd.DataFrame:
    return pd.DataFrame(rows).reindex(columns=PRICE_FEATURES).astype(float)


@lru_cache(maxsize=1)
def _model(path: str = str(PRICE_PATH)) -> dict | None:
    p = Path(path)
    return json.loads(p.read_text()) if p.exists() else None


def _tree_values(trees: list[dict], X: np.ndarray) -> np.ndarray:
    """Sum of tree outputs for each row. Trees are flat arrays (export_trees): feature, threshold,
    missing_left, left, right, leaf, value."""
    out = np.zeros(len(X))
    for t in trees:
        node = np.zeros(len(X), dtype=int)
        leaf = np.asarray(t["leaf"], bool)
        feat, thr = np.asarray(t["feature"]), np.asarray(t["threshold"], float)
        mleft, left, right = np.asarray(t["missing_left"], bool), np.asarray(t["left"]), np.asarray(t["right"])
        active = ~leaf[node]
        while active.any():
            i = np.where(active)[0]
            n = node[i]
            x = X[i, feat[n]]
            go_left = np.where(np.isnan(x), mleft[n], x <= thr[n])
            node[i] = np.where(go_left, left[n], right[n])
            active = ~leaf[node]
        out += np.asarray(t["value"], float)[node]
    return out


def predict_price(X: pd.DataFrame, model: dict | None = None) -> dict[str, np.ndarray] | None:
    """{"lo", "mid", "hi"}: 10th / 50th / 90th percentile winning bid as a share of budget, or None if the
    model artifact is missing."""
    model = model or _model()
    if model is None:
        return None
    A = X.reindex(columns=model["features"]).to_numpy(float)
    return {k: np.clip(np.expm1(q["baseline"] + _tree_values(q["trees"], A)) / 100, 0.0, 1.0)
            for k, q in model["quantiles"].items()}


def export_trees(model) -> dict:
    """A fitted sklearn HistGradientBoostingRegressor (numeric features only) -> flat JSON-able trees."""
    trees = []
    for (pred,) in model._predictors:
        n = pred.nodes
        trees.append({"feature": n["feature_idx"].tolist(), "threshold": n["num_threshold"].tolist(),
                      "missing_left": n["missing_go_to_left"].astype(bool).tolist(), "left": n["left"].tolist(),
                      "right": n["right"].tolist(), "leaf": n["is_leaf"].astype(bool).tolist(),
                      "value": n["value"].tolist()})
    return {"baseline": float(np.ravel(model._baseline_prediction)[0]), "trees": trees}


# ---------------------------------------------------------------------------- the advice

def advise(gains: dict[str, dict[str, float]], me: str, budgets: dict[str, float | None], n_weeks: int,
           names: dict[str, str], prices: dict[str, dict] | None = None, trends: dict[str, dict] | None = None,
           budget: float | None = None, soon: dict[str, float] | None = None, soon_weeks: int = 1) -> dict[str, dict]:
    """Per candidate: worth to you, the rivals who'd start him, the expected price in dollars and the role trend.
    `prices`: player -> {"lo", "mid", "hi"} shares of budget; `trends`: player -> usage.role_trend(); `soon`:
    player -> lineup points he adds over the next `soon_weeks` (the waiver table's gain), so a short-term fill-in
    isn't described as useless."""
    prices, trends, soon = prices or {}, trends or {}, soon or {}
    left = budgets.get(me)
    out = {}
    for pid, by_team in gains.items():
        ros = by_team.get(me, 0.0)
        ppw = ros / max(n_weeks, 1)
        rivals = sorted(({"team_id": t, "name": names.get(t, t), "gain_ppw": g / max(n_weeks, 1),
                          "faab_left": budgets.get(t)} for t, g in by_team.items()
                         if t != me and g / max(n_weeks, 1) >= MIN_PPW), key=lambda r: -r["gain_ppw"])
        p = prices.get(pid)
        price = None
        if p is not None and budget:
            price = {k: int(round(p[k] * budget)) for k in ("lo", "mid", "hi")}
            price["share"] = {k: float(p[k]) for k in ("lo", "mid", "hi")}
        out[pid] = {"player_id": pid, "ros_gain": ros, "gain_ppw": ppw, "rivals": rivals,
                    "richer_rivals": sum(1 for r in rivals if (r["faab_left"] or 0) > (left or 0)),
                    "price": price, "trend": trends.get(pid), "soon_gain": soon.get(pid),
                    "why": _why(ppw, rivals, price, trends.get(pid), left, soon.get(pid), soon_weeks)}
    return out


def _why(ppw: float, rivals: list[dict], price: dict | None, trend: dict | None, left: float | None,
         soon: float | None = None, soon_weeks: int = 1) -> str:
    when = "this week" if soon_weeks == 1 else f"over the next {soon_weeks} weeks"
    if ppw < MIN_PPW and soon is not None and soon > 0.05:
        lead = f"He'd add {soon:.1f} lineup points {when}, but little after that"
    elif ppw < MIN_PPW:
        lead = "He wouldn't make your lineup, so he's worth little to you"
    else:
        lead = f"He'd add {ppw:.1f} lineup points a week to your team"
    if rivals:
        richer = sum(1 for r in rivals if (r["faab_left"] or 0) > (left or 0))
        lead += (f"; {len(rivals)} other team{'s' if len(rivals) > 1 else ''} would start him"
                 + (f" ({richer} with more FAAB than you)" if richer else ""))
    else:
        lead += "; no other team would start him"
    parts = [lead + "."]
    if price is not None:
        if price["mid"] == 0:
            parts.append(f"Players like him usually go for $0 in leagues like yours (up to ${price['hi']}).")
        else:
            parts.append(f"Players like him go for about ${price['mid']} in leagues like yours "
                         f"(usually ${price['lo']}–${price['hi']}).")
    if trend is not None:
        parts.append(f"His role is growing: {trend['label'].lower()} {trend['from']:.0%} → {trend['to']:.0%}.")
    return " ".join(parts)


def history_summary(bids: list[dict], names: dict[str, str], budget: float | None,
                    positions: dict[str, str] | None = None) -> dict | None:
    """Winning (and losing) bids this season, for context: typical, biggest, and by position."""
    won = [b for b in bids if b["status"] == "complete" and b["bid"] is not None]
    if not won:
        return None
    amounts = np.array([b["bid"] for b in won], float)
    top = sorted(won, key=lambda b: -b["bid"])[:5]
    by_pos = {}
    if positions:
        claims = {}
        for b in bids:
            claims.setdefault((b["week"], b["player_id"]), []).append(b)
        for (wk, pid), cs in claims.items():
            pos = positions.get(pid)
            w = [c for c in cs if c["status"] == "complete" and c["bid"] is not None]
            if pos is None or not w:
                continue
            d = by_pos.setdefault(pos, {"won": [], "contested": 0})
            d["won"].append(w[0]["bid"])
            d["contested"] += len(cs) > 1
        by_pos = {p: {"n": len(d["won"]), "median": float(np.median(d["won"])), "max": float(max(d["won"])),
                      "contested": d["contested"] / len(d["won"])} for p, d in by_pos.items()}
    return {"n_won": len(won), "n_lost": sum(1 for b in bids if b["status"] == "failed"),
            "median": float(np.median(amounts)), "mean": float(amounts.mean()), "max": float(amounts.max()),
            "share_median": None if not budget else float(np.median(amounts) / budget),
            "top": [b | {"team": names.get(b["team_id"], b["team_id"])} for b in top], "by_position": by_pos}
