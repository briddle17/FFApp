"""How our values, the FantasyCalc trade market and the FantasyPros experts disagree, for every saved league.

Prints agreement (Spearman), positional bias of the market vs us, where the trade market and the experts
part ways (by position and by age), and how much one player's value moves between leagues.
Usage: python scripts/value_report.py
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd
from fastapi.testclient import TestClient
from scipy.stats import spearmanr

from api.main import app
from ffproj import settings
from ffproj.data import load_player_ids

pd.set_option("display.width", 220)
c = TestClient(app)
ages = load_player_ids()[["gsis_id", "age"]].dropna().drop_duplicates("gsis_id").set_index("gsis_id").age.astype(float)
frames = {}
for e in settings.load()["leagues"]:
    key = settings.league_key(e)
    d = c.get(f"/api/nfl/leagues/{key}/values").json()
    v = pd.DataFrame(d["players"])
    v["age"] = v.player_id.map(ages)
    frames[d["name"]] = v
    sk = v[v.position.isin(["QB", "RB", "WR", "TE"]) & v.market.notna()].copy()
    print(f"\n=== {d['name']} ({d['scoring']}, {'superflex' if d['superflex'] else '1QB'}, "
          f"{len(d['teams'])} teams) ===")
    print("replacement ppg:", {k: round(x, 1) for k, x in (d["replacement"] or {}).items()})
    print("agreement:", {k: round(x, 3) for k, x in d["compare"]["overall"].items() if x is not None})
    print(pd.DataFrame(d["compare"]["by_position"]).T.round(3).to_string())
    # Market vs experts: where does the open market disagree with the experts? (rank within position)
    both = sk[sk.fc_value.notna() & sk.ecr_value.notna()].copy()
    both["fc_pos_rank"] = both.groupby("position").fc_value.rank(ascending=False)
    both["mkt_minus_exp"] = both.ecr_pos_rank - both.fc_pos_rank  # + = market ranks him higher than experts
    both["young"] = both.age < 25
    print("market vs experts, mean rank lift by position (+ = market likes more):",
          both.groupby("position").mkt_minus_exp.mean().round(2).to_dict())
    print("  by age (<25 vs 25+):", both.groupby("young").mkt_minus_exp.mean().round(2).to_dict(),
          "| corr(age, lift) =", round(spearmanr(both.age, both.mkt_minus_exp, nan_policy="omit").statistic, 3))
    sk["gap_rel"] = sk.gap / sk.value.clip(lower=1)
    print("ours vs market: corr(age, gap) =", round(spearmanr(sk.age, sk.gap, nan_policy="omit").statistic, 3),
          "| mean gap by pos:", sk.groupby("position").gap.mean().round(1).to_dict())
    cols = ["name", "position", "age", "value", "ros_pts", "market", "ecr_pos_rank", "market_pts", "gap"]
    top = sk[sk.value > 20]
    print("BUY (we like more than the market):")
    print(top.sort_values("gap", ascending=False).head(8)[cols].round(1).to_string(index=False))
    print("SELL (market likes more than we do):")
    print(top.sort_values("gap").head(8)[cols].round(1).to_string(index=False))

if len(frames) >= 2:
    (na, a), (nb, b) = list(frames.items())[:2]
    m = a.merge(b, on="player_id", suffixes=("_a", "_b"))
    m = m[m.value_a.notna() & m.value_b.notna() & ((m.value_a > 30) | (m.value_b > 30))]
    m["diff"] = m.value_a - m.value_b
    print(f"\n=== same player, two leagues: {na} minus {nb} ===")
    print(m.groupby("position_a")["diff"].mean().round(1).to_string())
    print(m.sort_values("diff")[["name_a", "position_a", "value_a", "value_b", "ros_pts_a", "ros_pts_b"]]
          .iloc[[0, 1, 2, -3, -2, -1]].round(1).to_string(index=False))
