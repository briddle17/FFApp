"""Glue between synced leagues, weekly projections and the matchup simulator."""
from __future__ import annotations

import pandas as pd

from .leagues.base import League, LeagueTeam
from .variance import VarianceModel, matchup

SIM_COLS = ["player_id", "name", "position", "team", "opp", "game_id", "proj", "actual", "p10", "p90", "locked",
            "injury", "p_avail",
            # Carried for variance.simulate, not for display: the if-he-plays projection and the per-player
            # spread features. API responses pick their columns explicitly, so these never reach a payload.
            "proj_full", "past_sd", "td_share"]


def lineup_frame(team: LeagueTeam, proj: pd.DataFrame, starters_only: bool = True) -> pd.DataFrame:
    spots = [s for s in team.roster if s.starter or not starters_only]
    rows = pd.DataFrame([{"platform_id": s.platform_id, "player_id": s.player_id, "name": s.name, "position": s.position, "slot": s.slot,
                          "starter": s.starter} for s in spots])
    if rows.empty:
        return pd.DataFrame(columns=SIM_COLS + ["slot", "starter", "matched"])
    p = proj[[c for c in SIM_COLS if c in proj]].drop_duplicates("player_id")
    out = rows.merge(p, on="player_id", how="left", suffixes=("_roster", ""))
    # Projections are the authority on who a player is; the platform roster is only a fallback.
    # (Position drives the outcome distribution, so it must never be a placeholder.)
    out["name"] = out["name"].fillna(out.pop("name_roster"))
    out["position"] = out["position"].fillna(out.pop("position_roster"))
    out["matched"] = out.proj.notna()
    out["proj"] = out.proj.fillna(0.0)
    out["locked"] = out.locked.fillna(True).astype(bool)
    out["injury"] = out.injury.fillna("").astype(str)
    # Unmatched: no id at all vs. an id the weekly pool does not know (retired / free agent / not on a roster).
    why = out.player_id.map(lambda i: "unknown id" if pd.isna(i) or not i else "not on NFL roster")
    out.loc[~out.matched, "injury"] = why[~out.matched]
    return out


def league_matchups(league: League, proj: pd.DataFrame, vm: VarianceModel, n_sims: int = 20000) -> list[dict]:
    results = []
    for a_id, b_id in league.matchups:
        a, b = league.teams[a_id], league.teams[b_id]
        la, lb = lineup_frame(a, proj), lineup_frame(b, proj)
        res = matchup(vm, la, lb, n_sims=n_sims)
        results.append({"a": a, "b": b, "lineup_a": la, "lineup_b": lb, **res})
    return results
