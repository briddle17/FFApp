"""Usage: each player's role game by game (snap share, target share, carry share), what it looked like going
into a week, and whether a recent jump in it is the kind that holds.

Game table. Every QB / RB / WR / TE game: box-score stats plus nflverse snap counts, so a backup who only blocks
or runs routes (a snap but no touch, hence no box-score row) is still there. Shares are of the team's game
totals: targets, carries, and for QBs pass attempts. A player's "share" is his main one (carries for RBs,
pass attempts for QBs, targets otherwise).

Going into week w (`before`): only games before w. Recent = his last 2 games, prior = up to 4 before them.

Role jumps (research backtest, 30,441 RB/WR/TE player-weeks 2016-2026, docs/DECISIONS.md 2026-11-04):
    snap share +15 points, target share +8, or (RB) carry share +15, recent vs prior.
How much of a jump is still there over the next 4 weeks (median): snap 59-66%, carry 57-78%, target 28-37%;
a points spike with no usage change keeps only 13-23%. Projections already price most of it in (a projection
bump failed the 0.2% RMSE rule), so this is shown as evidence a role is real, not added to the numbers.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .scoring import fantasy_points, preset

SNAP_JUMP, TARGET_JUMP, CARRY_JUMP = 0.15, 0.08, 0.15
# Median share of a jump still there 4 weeks later, by position and kind (research/usage_backtest.py).
KEPT = {"RB": {"snap": 0.59, "carry": 0.57, "target": 0.28}, "WR": {"snap": 0.66, "carry": 0.61, "target": 0.36},
        "TE": {"snap": 0.66, "carry": 0.78, "target": 0.37}}
POINTS_SPIKE_KEPT = 0.18   # a points spike without a usage change (13-23% by position)
POSITIONS = ("QB", "RB", "WR", "TE")


def game_table(players: pd.DataFrame, snaps: pd.DataFrame, rosters: pd.DataFrame) -> pd.DataFrame:
    """One row per player-game for QB/RB/WR/TE: season, week, team, position, pts (half PPR), snap, tshare,
    cshare, share. `snaps`: nflverse snap counts; `rosters`: weekly rosters (pfr -> gsis ids)."""
    p = players[players.position.isin(POSITIONS)].copy()
    p["pts"] = fantasy_points(p, preset("Half PPR"))
    tot = players.groupby(["game_id", "team"])[["targets", "rush_att", "pass_att"]].sum()
    tot.columns = ["tm_tgt", "tm_car", "tm_att"]
    p = p.join(tot, on=["game_id", "team"])
    sn = pd.DataFrame(columns=["season", "week", "player_id", "snap", "team", "position", "game_id"])
    if len(snaps) and len(rosters):
        xw = rosters[["pfr_id", "gsis_id"]].dropna().drop_duplicates("pfr_id")
        sn = snaps[snaps.offense_snaps > 0].merge(xw, left_on="pfr_player_id", right_on="pfr_id")
        sn = sn.rename(columns={"gsis_id": "player_id", "offense_pct": "snap"})
        sn["position"] = sn.position.replace({"FB": "RB"})
        sn = sn[["season", "week", "player_id", "snap", "team", "position", "game_id"]].drop_duplicates(
            ["season", "week", "player_id"])
    p = p.merge(sn[["season", "week", "player_id", "snap"]], on=["season", "week", "player_id"], how="left")
    extra = sn[sn.position.isin(POSITIONS)].merge(p[["season", "week", "player_id"]], how="left", indicator=True)
    extra = extra[extra._merge == "left_only"].drop(columns="_merge").join(tot, on=["game_id", "team"])
    for c in ("targets", "rush_att", "pass_att", "pts"):
        extra[c] = 0.0
    p = pd.concat([p, extra], ignore_index=True)
    p["tshare"] = (p.targets / p.tm_tgt.replace(0, np.nan)).fillna(0.0)
    p["cshare"] = (p.rush_att / p.tm_car.replace(0, np.nan)).fillna(0.0)
    qshare = (p.pass_att / p.tm_att.replace(0, np.nan)).fillna(0.0)
    p["share"] = np.where(p.position == "RB", p.cshare, np.where(p.position == "QB", qshare, p.tshare))
    cols = ["player_id", "season", "week", "team", "position", "pts", "snap", "tshare", "cshare", "share"]
    return p[cols].sort_values(["player_id", "season", "week"]).reset_index(drop=True)


class Usage:
    """Fast lookups over a game table: a player's games, a team's position room, who played each week."""

    def __init__(self, games: pd.DataFrame):
        self.games = games
        self.by_player = {k: g for k, g in games.groupby(["player_id", "season"])}
        self.rooms = {k: g for k, g in games.groupby(["team", "season", "position"])}
        self.played = set(zip(games.team, games.season, games.week))
        ppg = games.groupby(["player_id", "season"]).pts.agg(["mean", "size"])
        self.season_ppg = ppg

    def before(self, pid: str, season: int, week: int) -> dict:
        """Usage features going into `week` (only earlier games). Keys match faab.PRICE_FEATURES."""
        g = self.by_player.get((pid, season))
        g = g[g.week < week] if g is not None else None
        f = {"n_games": 0 if g is None else len(g)}
        last = self.season_ppg.loc[(pid, season - 1)] if (pid, season - 1) in self.season_ppg.index else None
        f["ls_ppg"] = np.nan if last is None else float(last["mean"])
        f["ls_games"] = 0 if last is None else int(last["size"])
        if g is None or not len(g):
            return f
        rec, pri = g.tail(2), g.iloc[:-2].tail(4)
        f.update(pts_rec=rec.pts.mean(), pts_pri=pri.pts.mean() if len(pri) else np.nan,
                 snap_rec=rec.snap.mean(), snap_pri=pri.snap.mean() if len(pri) else np.nan,
                 tsh_rec=rec.tshare.mean(), csh_rec=rec.cshare.mean(), weeks_since=week - int(g.week.iloc[-1]),
                 pts_last=float(g.pts.iloc[-1]), snap_last=float(g.snap.iloc[-1]),
                 tsh_pri=pri.tshare.mean() if len(pri) else np.nan, csh_pri=pri.cshare.mean() if len(pri) else np.nan,
                 team=g.team.iloc[-1], position=g.position.iloc[-1])
        f["snap_jump"] = f["snap_rec"] - f["snap_pri"]
        f["pts_jump"] = f["pts_rec"] - f["pts_pri"]
        f.update(self.room(f["team"], season, week, f["position"], pid))
        return f

    def room(self, team: str, season: int, week: int, pos: str, pid: str) -> dict:
        """His rank in the team's room at his position by share this season, and the share of teammates ahead
        of him who missed last week's game while the team played (an opening)."""
        room = self.rooms.get((team, season, pos))
        if room is None:
            return {}
        before = room[room.week < week]
        share = before.groupby("player_id").share.mean().sort_values(ascending=False)
        last = set(before[before.week == week - 1].player_id)
        mine = share.get(pid, 0.0)
        ahead = share[share > mine]
        vacated = float(ahead[[p not in last for p in ahead.index]].sum()) \
            if (team, season, week - 1) in self.played and len(ahead) else 0.0
        return {"room_rank": int((share > mine).sum()) + 1, "vacated": vacated,
                "room_top": float(share.iloc[0]) if len(share) else 0.0}


def role_trend(f: dict) -> dict | None:
    """A role jump going into the week, with how often jumps like it hold, or None. `f`: Usage.before()."""
    pos = f.get("position")
    if pos not in KEPT or f.get("n_games", 0) < 4 or f.get("weeks_since", 9) != 1:
        return None
    jumps = []
    if (f.get("snap_rec", 0) or 0) - (f.get("snap_pri") or 0) >= SNAP_JUMP and pd.notna(f.get("snap_pri")):
        jumps.append(("snap", "Snap share", f["snap_pri"], f["snap_rec"]))
    if pos == "RB" and pd.notna(f.get("csh_pri")) and f["csh_rec"] - f["csh_pri"] >= CARRY_JUMP:
        jumps.append(("carry", "Carry share", f["csh_pri"], f["csh_rec"]))
    if pd.notna(f.get("tsh_pri")) and f["tsh_rec"] - f["tsh_pri"] >= TARGET_JUMP:
        jumps.append(("target", "Target share", f["tsh_pri"], f["tsh_rec"]))
    if not jumps:
        return None
    kind, label, a, b = jumps[0]
    kept = KEPT[pos][kind]
    return {"kind": kind, "label": label, "from": float(a), "to": float(b), "kept": kept,
            "jumps": [{"kind": k, "label": lab, "from": float(x), "to": float(y)} for k, lab, x, y in jumps],
            "why": (f"{label} {a:.0%} → {b:.0%} over his last 2 games. Jumps like this usually hold: about "
                    f"{kept:.0%} of it is still there a month later, against {POINTS_SPIKE_KEPT:.0%} of a points "
                    "spike without a bigger role.")}
