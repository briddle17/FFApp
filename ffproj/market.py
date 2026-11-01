"""Market values: what the rest of the fantasy world thinks a player is worth.

Two independent views, kept separate because they measure different things:
  * FantasyPros expert consensus rest-of-season rankings (ECR), scraped daily by DynastyProcess
    (https://github.com/dynastyprocess/data). Ranks, not values; PPR; covers K and D/ST.
  * FantasyCalc redraft trade values (https://fantasycalc.com), derived from real trades. A value scale built
    for trading, adjusted for league size, PPR and 1QB/superflex; QB/RB/WR/TE only.
Everything is keyed by nflverse gsis id (D/ST as DST_<team>), via the DynastyProcess id crosswalk and
FantasyCalc's own Sleeper/ESPN ids.
"""
from __future__ import annotations

import json
import time

import numpy as np
import pandas as pd
import requests

from .config import CACHE_DIR
from .data import _fetch, load_player_ids
from .leagues.base import nfl_team

ECR_LATEST = "https://github.com/dynastyprocess/data/raw/master/files/db_fpecr_latest.csv"
ECR_HISTORY = "https://github.com/dynastyprocess/data/raw/master/files/db_fpecr.parquet"
FC_URL = "https://api.fantasycalc.com/values/current"
MARKET_TTL_HOURS = 12
# FantasyPros' own team codes for defences (players are matched by id, so only D/ST needs these).
FP_TEAMS = {"TBB": "TB", "GBP": "GB", "KCC": "KC", "NEP": "NE", "NOS": "NO", "SFO": "SF", "LVR": "LV", "JAC": "JAX",
            "LAR": "LA", "WSH": "WAS"}
ECR_POS_PAGES = {"QB": "redraft-qb", "RB": "redraft-rb", "WR": "redraft-wr", "TE": "redraft-te",
                 "K": "redraft-k", "DST": "redraft-dst"}


def _fp_ids() -> dict[str, str]:
    ids = load_player_ids()[["fantasypros_id", "gsis_id"]].dropna()
    return dict(zip(ids.fantasypros_id.str.replace(r"\.0$", "", regex=True), ids.gsis_id))


def _key_ecr(df: pd.DataFrame) -> pd.DataFrame:
    """Attach gsis ids (DST_<team> for defences) to FantasyPros rows."""
    fp = _fp_ids()
    ids = df["id"].astype(str).str.replace(r"\.0$", "", regex=True).map(fp)
    team = df.get("tm", df.get("team")).astype(str).str.upper().replace(FP_TEAMS).map(nfl_team)
    df = df.assign(player_id=np.where(df.pos == "DST", "DST_" + team, ids))
    return df[df.player_id.notna()]


def shape_ecr(raw: pd.DataFrame) -> pd.DataFrame:
    """Rest-of-season consensus, one row per player: overall rank (skill positions) and position rank (all)."""
    pos = raw[raw.page_type.isin(ECR_POS_PAGES.values())].copy()
    pos["pos_ecr"] = pos.ecr
    pos = _key_ecr(pos)[["player_id", "player", "pos", "pos_ecr", "sd", "best", "worst"]]
    ov = _key_ecr(raw[raw.page_type == "redraft-overall"].copy())[["player_id", "ecr", "sd"]].rename(
        columns={"ecr": "ovr_ecr", "sd": "ovr_sd"})
    out = pos.drop_duplicates("player_id").merge(ov.drop_duplicates("player_id"), on="player_id", how="left")
    # FantasyPros ranks are averages across experts; re-rank them so ties and gaps behave.
    out["pos_rank"] = out.groupby("pos").pos_ecr.rank(method="first")
    out["ovr_rank"] = out.ovr_ecr.rank(method="first")
    return out.rename(columns={"player": "name", "pos": "position"})


WEEKLY_PAGES = {"weekly-qb": "QB", "weekly-rb": "RB", "weekly-wr": "WR", "weekly-te": "TE", "weekly-k": "K",
                "weekly-dst": "DST"}


def shape_weekly(raw: pd.DataFrame) -> pd.DataFrame:
    """This week's FantasyPros consensus: player_id, position, pos_rank (re-ranked within position)."""
    w = raw[raw.page_type.isin(WEEKLY_PAGES)].copy()
    w["position"] = w.page_type.map(WEEKLY_PAGES)
    w = _key_ecr(w).drop_duplicates("player_id")
    w["pos_rank"] = w.groupby("position").ecr.rank(method="first")
    return w[["player_id", "position", "pos_rank", "ecr", "sd"]].reset_index(drop=True)


def ecr_weekly(force: bool = False) -> pd.DataFrame:
    path = CACHE_DIR / "db_fpecr_latest.csv"
    _fetch(ECR_LATEST, path, 0 if force else MARKET_TTL_HOURS)
    raw = pd.read_csv(path, low_memory=False)
    out = shape_weekly(raw)
    out.attrs["scrape_date"] = str(raw.scrape_date.max())
    return out


def ecr(force: bool = False) -> pd.DataFrame:
    path = CACHE_DIR / "db_fpecr_latest.csv"
    _fetch(ECR_LATEST, path, 0 if force else MARKET_TTL_HOURS)
    raw = pd.read_csv(path, low_memory=False)
    out = shape_ecr(raw)
    out.attrs["scrape_date"] = str(raw.scrape_date.max())
    return out


def ecr_history() -> pd.DataFrame:
    """Every weekly FantasyPros scrape since 2020 (~40MB, refreshed weekly). For backtests only."""
    path = CACHE_DIR / "db_fpecr.parquet"
    _fetch(ECR_HISTORY, path, 24 * 7)
    h = pd.read_parquet(path)
    return h[h.page_type.isin(list(ECR_POS_PAGES.values()) + ["redraft-overall"])]


def fc_params(n_teams: int, superflex: bool, ppr: float) -> dict:
    return {"isDynasty": "false", "numQbs": 2 if superflex else 1, "numTeams": int(n_teams),
            "ppr": min([0, 0.5, 1], key=lambda x: abs(x - ppr))}


def fantasycalc(n_teams: int = 12, superflex: bool = False, ppr: float = 1.0, ids: dict | None = None,
                force: bool = False) -> pd.DataFrame:
    """FantasyCalc redraft values for a league shape. `ids` maps sleeper id -> gsis id (fallback crosswalk)."""
    q = fc_params(n_teams, superflex, ppr)
    path = CACHE_DIR / f"fantasycalc_{q['numTeams']}_{q['numQbs']}_{q['ppr']}.json"
    fresh = path.exists() and (time.time() - path.stat().st_mtime) / 3600 < MARKET_TTL_HOURS and not force
    if not fresh:
        try:
            r = requests.get(FC_URL, params=q, timeout=30)
            r.raise_for_status()
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            path.write_text(r.text)
        except requests.RequestException:
            if not path.exists():
                return pd.DataFrame(columns=["player_id", "fc_position", "fc_value", "fc_rank", "fc_trend", "fc_trade_freq"])
    data = json.loads(path.read_text())
    ids = ids or {}
    xw = load_player_ids()[["sleeper_id", "espn_id", "gsis_id"]]
    by_sleeper = dict(zip(xw.sleeper_id.dropna().str.replace(r"\.0$", "", regex=True), xw.gsis_id))
    by_espn = dict(zip(xw.espn_id.dropna().str.replace(r"\.0$", "", regex=True), xw.gsis_id))
    rows = []
    for x in data:
        p = x["player"]
        sid, eid = str(p.get("sleeperId") or ""), str(p.get("espnId") or "")
        gsis = ids.get(sid) or by_sleeper.get(sid) or by_espn.get(eid)
        if not gsis:
            continue
        rows.append({"player_id": gsis, "fc_name": p["name"], "fc_position": p.get("position"), "fc_value": float(x["value"]),
                     "fc_rank": int(x["overallRank"]), "fc_trend": x.get("trend30Day"),
                     "fc_trade_freq": x.get("maybeTradeFrequency")})
    out = pd.DataFrame(rows).drop_duplicates("player_id")
    out.attrs["params"] = q
    return out
