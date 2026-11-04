"""Train the FAAB expected-price model -> artifacts/faab_price.json (read by ffproj.faab.predict_price).

Training data is not in the repo: it is the research cache of anonymized Sleeper leagues (research/data,
research/data/ext, research/data/ext2; research/ is excluded from git, see docs/BRANCHING.md). Rebuild it with
research/pull.py, pull_ext.py and pull_hop2.py before retraining.

Each won QB/RB/WR/TE claim is one row. Sleeper processes transaction week L's waivers after week L's games, so
the claim counts from week L+1 and its features are what was known going into L+1 (ffproj.usage,
faab.league_features with the league's earlier rounds only). Target: log(1 + winning bid as % of budget).
Three HistGradientBoosting quantile models (10 / 50 / 90%) are checked with 5-fold cross-validation that holds
out whole leagues, then refit on everything and exported as plain trees (faab.export_trees).

    python scripts/train_faab_price.py
"""
from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.model_selection import GroupKFold

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ffproj import faab, usage  # noqa: E402
from ffproj.data import load_history, load_player_ids, load_roster_weekly, load_snap_counts  # noqa: E402
from ffproj.leagues.base import id_map, nfl_team  # noqa: E402
from ffproj.leagues.sleeper import players_meta  # noqa: E402

DATA = ROOT / "research" / "data"
SKIP = {"index.json", "hop1_faab.json", "frontier.json"}
TYPES = {0: "redraft", 1: "keeper", 2: "dynasty"}
PARAMS = dict(max_iter=120, learning_rate=0.1, max_leaf_nodes=15, min_samples_leaf=40, random_state=0)


def _ids():
    m = id_map("sleeper_id")
    meta = players_meta()
    for pid, info in meta.items():
        if pid not in m and info.get("gsis_id"):
            m[pid] = info["gsis_id"].strip()

    def gsis(pid):
        return f"DST_{nfl_team(pid)}" if pid.isalpha() else m.get(pid)

    def pos(pid):
        p = (meta.get(pid) or {}).get("position")
        return "DST" if pid.isalpha() else {"DEF": "DST", "FB": "RB"}.get(p, p)
    return gsis, pos


def claims() -> pd.DataFrame:
    gsis, pos = _ids()
    rows = []
    for folder in (DATA, DATA / "ext", DATA / "ext2"):
        for f in sorted(folder.glob("*.json")):
            if f.name in SKIP:
                continue
            d = json.loads(f.read_text())
            lg = d["league"]
            st = lg.get("settings") or {}
            if st.get("waiver_type") != 2 or not st.get("waiver_budget"):
                continue
            budget, teams = float(st["waiver_budget"]), lg.get("total_rosters") or 12
            ss, slots = lg.get("scoring_settings") or {}, lg.get("roster_positions") or []
            history = []   # every claim so far, as sleeper.waiver_bids would return it
            for leg in sorted(d["transactions"], key=int):
                leg_i = int(leg)
                by = {}
                for t in d["transactions"][leg]:
                    if t.get("type") != "waiver" or t.get("status") not in ("complete", "failed"):
                        continue
                    bid = (t.get("settings") or {}).get("waiver_bid")
                    for pid in (t.get("adds") or {}):
                        by.setdefault(pid, []).append((bid, t["status"]))
                lf = faab.league_features(history, leg_i + 1, teams, budget, TYPES.get(st.get("type"), "other"),
                                          float(ss.get("rec", 0) or 0), float(ss.get("bonus_rec_te", 0) or 0),
                                          any(s in ("SUPER_FLEX", "SUPERFLEX") for s in slots))
                for pid, cs in by.items():
                    won = [b for b, s in cs if s == "complete" and b is not None]
                    p = pos(pid)
                    if won and p in faab.POSITIONS and gsis(pid):
                        rows.append({"league": lg["league_id"], "season": int(lg["season"]), "week": leg_i + 1,
                                     "player_id": gsis(pid), "position": p, "bid_pct": float(won[0]) / budget, **lf})
                for pid, cs in by.items():
                    for b, s in cs:
                        history.append({"week": leg_i, "player_id": gsis(pid), "bid": None if b is None else float(b),
                                        "status": s})
    return pd.DataFrame(rows)


def features(c: pd.DataFrame) -> pd.DataFrame:
    seasons = sorted(set(c.season) | {s - 1 for s in c.season})
    players, _, _ = load_history()
    players = players[players.season.isin(seasons)]
    snaps = pd.concat([load_snap_counts(s) for s in seasons], ignore_index=True)
    rosters = pd.concat([load_roster_weekly(s) for s in seasons], ignore_index=True)
    u = usage.Usage(usage.game_table(players, snaps, rosters))
    ids = load_player_ids()[["gsis_id", "draft_year", "draft_round"]].dropna(subset=["gsis_id"]).drop_duplicates("gsis_id")
    draft = {r.gsis_id: (pd.to_numeric(r.draft_year, errors="coerce"), pd.to_numeric(r.draft_round, errors="coerce"))
             for r in ids.itertuples()}
    rows = []
    for r in c.itertuples():
        dy, dr = draft.get(r.player_id, (np.nan, np.nan))
        rows.append(faab.player_features(u.before(r.player_id, r.season, r.week), r.position, dy == r.season, dr))
    league_cols = [k for k in faab.PRICE_FEATURES if k in c.columns]
    return pd.concat([faab.feature_frame(rows).drop(columns=league_cols), c[league_cols].reset_index(drop=True)],
                     axis=1).reindex(columns=faab.PRICE_FEATURES).astype(float)


def main() -> None:
    c = claims().reset_index(drop=True)
    print(f"{len(c)} won QB/RB/WR/TE claims in {c.league.nunique()} league-seasons")
    X = features(c)
    y = np.log1p(100 * c.bid_pct.to_numpy())
    oof = {q: np.zeros(len(c)) for q in (0.1, 0.5, 0.9)}
    for tr, te in GroupKFold(5).split(X, groups=c.league):
        for q in oof:
            m = HistGradientBoostingRegressor(loss="quantile", quantile=q, **PARAMS).fit(X.iloc[tr], y[tr])
            oof[q][te] = np.expm1(m.predict(X.iloc[te])) / 100
    t = c.bid_pct.to_numpy()
    ev = {"claims": int(len(c)), "leagues": int(c.league.nunique()),
          "median_abs_error_pct": round(float(np.median(np.abs(oof[0.5] - t)) * 100), 2),
          "rank_corr": round(float(pd.Series(oof[0.5]).rank().corr(pd.Series(t).rank())), 3),
          "within_2_pct": round(float((np.abs(oof[0.5] - t) <= 0.02).mean()), 3),
          "coverage_10_90": round(float(((t >= oof[0.1]) & (t <= oof[0.9])).mean()), 3)}
    print("held out by league:", ev)
    out = {"features": faab.PRICE_FEATURES, "trained": date.today().isoformat(), "params": PARAMS, "eval": ev,
           "target": "log1p(100 * winning bid / budget)", "quantiles": {}}
    for name, q in (("lo", 0.1), ("mid", 0.5), ("hi", 0.9)):
        m = HistGradientBoostingRegressor(loss="quantile", quantile=q, **PARAMS).fit(X, y)
        out["quantiles"][name] = faab.export_trees(m)
        check = faab.predict_price(X.head(500), {"features": faab.PRICE_FEATURES, "quantiles": {name: out["quantiles"][name]}})[name]
        assert np.allclose(check, np.clip(np.expm1(m.predict(X.head(500))) / 100, 0, 1), atol=1e-9), "export mismatch"
    faab.PRICE_PATH.write_text(json.dumps(out, separators=(",", ":")))
    print(f"wrote {faab.PRICE_PATH} ({faab.PRICE_PATH.stat().st_size / 1e6:.2f} MB)")


if __name__ == "__main__":
    main()
