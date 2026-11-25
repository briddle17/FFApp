"""Stat-line view of a roster's week for the best-ball and categories formats. Pure (given the loaded inputs).

Lock-in needs one fantasy-point sample per game; the other two formats need the whole stat line (min pts reb ast stl
blk tov tpm fgm fga ftm fta, the order of model.STATS), because categories sum raw stats (and make percentages from
summed makes and attempts) and best ball scores with the league's own point weights. So every (player, game) of the
week becomes a `PGame` holding stats as an array [n_sims, 12]:
  final   the real box line (hoopR, or ESPN's /summary for games hoopR has not got yet), broadcast to every sim;
  live    the model's full-game samples conditioned on the running line (week.condition_live);
  future  the model's samples. Sim k is one coherent world across every row, so teammates and opponents of one game
          stay correlated.
Games he did not play (DNP) are left out. A player with no ESPN id match or no projection row has no future games.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from . import model as M
from .calendar import Schedule, to_eastern
from .week import OVER_AFTER, POSITIONS, EXPAND, Results, condition_live

NS = len(M.STATS)
BOX_TO_STAT = {"min": "minutes", "pts": "points", "reb": "rebounds", "ast": "assists", "stl": "steals",
               "blk": "blocks", "tov": "turnovers", "tpm": "three_point_field_goals_made",
               "fgm": "field_goals_made", "fga": "field_goals_attempted", "ftm": "free_throws_made",
               "fta": "free_throws_attempted"}


@dataclass
class PGame:
    game_id: str
    tip: dt.datetime                # naive US Eastern
    opp: str | None
    status: str                     # final | live | future
    stats: np.ndarray               # [n, NS]


@dataclass
class PLine:
    pid: str
    name: str
    team: str | None
    positions: tuple
    aid: str | None
    injury: str | None = None
    slot: str | None = None         # starting slot in Sleeper right now (None = bench)
    games: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    injury_info: dict | None = None  # injuries.player_injury(): plain-word status and news (None = healthy)

    def future(self) -> list:
        return [g for g in self.games if g.status != "final"]


def positions_of(raw) -> tuple:
    """Sleeper fantasy_positions -> the five real positions (G / F expanded)."""
    out = []
    for p in raw or []:
        out += list(EXPAND.get(p, (p,)))
    return tuple(dict.fromkeys(p for p in out if p in POSITIONS))


def box_stats(box: pd.DataFrame, game_ids) -> dict:
    """{(athlete_id, game_id): stat vector [NS]} for players who played in these hoopR games."""
    rows = box[box["game_id"].isin(set(game_ids)) & box["played"]]
    if rows.empty:
        return {}
    m = np.column_stack([rows[BOX_TO_STAT[s]].fillna(0).to_numpy(float) for s in M.STATS])
    return {(a, g): m[i] for i, (a, g) in enumerate(zip(rows["athlete_id"], rows["game_id"]))}


def row_vec(row: dict) -> np.ndarray:
    """An ESPN box line (espn.parse_summary row) -> stat vector."""
    v = np.zeros(NS)
    for s in M.STATS:
        v[M.S_IDX[s]] = float(row.get("minutes" if s == "min" else s) or 0.0)
    return v


def build_line(pid: str, name: str, team: str | None, positions: tuple, aid: str | None, injury, slot, week: int,
               now: dt.datetime, schedule: Schedule, results: Results | None, hoopr: dict,
               proj: M.Projection | None, n: int) -> PLine:
    """One player's games of `week` as PGames. `results` None = a future week (every game is a projection)."""
    pl = PLine(pid, name, team, positions, aid, injury, slot)
    if aid is None or not team:
        pl.notes.append("no ESPN id match: no projection")
        return pl
    for g in schedule.games_in_week(team, week):
        tip = to_eastern(g.tipoff).replace(tzinfo=None)
        opp = g.opponent(team)
        i = proj.row(aid, g.game_id) if proj is not None else None
        smp = None if i is None else np.asarray(proj.samples[i], float)
        if results is not None and g.tipoff <= now:
            if g.game_id in results.have:
                v = hoopr.get((aid, g.game_id))
                line = results.lines.get((aid, g.game_id))
                if v is None and line is not None and line.get("row") is not None and line["played"]:
                    v = row_vec(line["row"])
                if v is None:
                    continue                                    # DNP, or not on his team's box
                pl.games.append(PGame(g.game_id, tip, opp, "final", np.broadcast_to(v, (n, NS))))
                continue
            line = results.lines.get((aid, g.game_id))
            if g.game_id in results.live or (g.game_id not in results.have and now - g.tipoff <= OVER_AFTER):
                row = line.get("row") if line else None
                if line is not None and not line["played"]:
                    continue
                if row is not None and smp is not None:
                    cur = {**row, "minutes": row["minutes"]}
                    smp = condition_live(smp, cur, results.frac_left.get(g.game_id))
                elif row is not None:
                    smp = np.broadcast_to(row_vec(row), (n, NS))
                if smp is not None:
                    pl.games.append(PGame(g.game_id, tip, opp, "live", smp[:n]))
                continue
            continue                                            # tipped, over, no box anywhere: unknown, left out
        if smp is not None:
            pl.games.append(PGame(g.game_id, tip, opp, "future", smp[:n]))
    return pl


def season_means(box: pd.DataFrame, aids, cur: int, last: int = 15) -> dict:
    """{athlete_id: mean stat vector [NS] over his last `last` played regular-season games of the last two seasons}.
    The static value the default lineups are ranked by (a manager sets a lineup before the games, so it must not use
    the week's own outcomes)."""
    b = box[box["athlete_id"].isin(set(aids)) & box["played"] & (box["season_type"] == 2) & (box["season"] >= cur - 1)]
    if b.empty:
        return {}
    b = b.sort_values("game_date_time").groupby("athlete_id").tail(last)
    cols = [BOX_TO_STAT[s] for s in M.STATS]
    g = b.groupby("athlete_id")[cols].mean().fillna(0.0)
    return {a: row.to_numpy(float) for a, row in g.iterrows()}


def pool_scale(box: pd.DataFrame, cur: int) -> dict:
    """League-wide spread of one player-game's category value among regular rotation players (>= 18 minutes), used
    to put the categories on one scale when ranking players for a lineup: {"sd": {stat: sd}, "fg": pooled fg%,
    "ft": pooled ft%, "sd_fgi": sd of fg impact (fgm - fg% x fga), "sd_fti": same for ft}."""
    b = box[box["played"] & (box["season_type"] == 2) & (box["season"] >= cur - 1) & (box["minutes"] >= 18)]
    if b.empty:
        return {"sd": {s: 1.0 for s in M.STATS}, "fg": 0.47, "ft": 0.78, "sd_fgi": 1.5, "sd_fti": 1.0}
    fg = float(b["field_goals_made"].sum() / max(b["field_goals_attempted"].sum(), 1))
    ft = float(b["free_throws_made"].sum() / max(b["free_throws_attempted"].sum(), 1))
    sd = {s: float(b[BOX_TO_STAT[s]].fillna(0).std() or 1.0) for s in M.STATS}
    fgi = b["field_goals_made"] - fg * b["field_goals_attempted"]
    fti = b["free_throws_made"] - ft * b["free_throws_attempted"]
    return {"sd": sd, "fg": fg, "ft": ft, "sd_fgi": float(fgi.std() or 1.0), "sd_fti": float(fti.std() or 1.0)}
