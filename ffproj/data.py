"""Download + cache nflverse data and shape it into the tables the model uses."""
from __future__ import annotations

import datetime as dt
import time

import numpy as np
import pandas as pd
import requests

from .config import CACHE_DIR, FIRST_SEASON, URLS

# Files for finished seasons never change; the current season and schedule do.
LIVE_TTL_HOURS = 6


def current_season(today: dt.date | None = None) -> int:
    today = today or dt.date.today()
    return today.year if today.month >= 8 else today.year - 1


def _fetch(url: str, path, ttl_hours: float | None) -> None:
    if path.exists():
        if ttl_hours is None:
            return
        age_h = (time.time() - path.stat().st_mtime) / 3600
        if age_h < ttl_hours:
            return
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    try:
        r = requests.get(url, timeout=60)
        r.raise_for_status()
    except requests.RequestException:
        if path.exists():  # stale cache beats no data
            return
        raise
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(r.content)
    tmp.replace(path)


def _season_file(kind: str, season: int, force: bool = False):
    url = URLS[kind].format(season=season)
    path = CACHE_DIR / url.rsplit("/", 1)[1]
    live = season >= current_season()
    _fetch(url, path, 0 if force else (LIVE_TTL_HOURS if live else None))
    return path


def _optional_season_frame(kind: str, season: int, force: bool = False) -> pd.DataFrame:
    try:
        return pd.read_parquet(_season_file(kind, season, force))
    except requests.HTTPError:
        return pd.DataFrame()


def load_player_weeks(seasons, force: bool = False) -> pd.DataFrame:
    frames = [_optional_season_frame("player_week", s, force) for s in seasons]
    return pd.concat([f for f in frames if len(f)], ignore_index=True)


def load_team_weeks(seasons, force: bool = False) -> pd.DataFrame:
    frames = [_optional_season_frame("team_week", s, force) for s in seasons]
    return pd.concat([f for f in frames if len(f)], ignore_index=True)


def load_games(force: bool = False) -> pd.DataFrame:
    path = CACHE_DIR / "games.csv"
    _fetch(URLS["games"], path, 0 if force else LIVE_TTL_HOURS)
    return pd.read_csv(path, low_memory=False)


def load_player_ids(force: bool = False) -> pd.DataFrame:
    path = CACHE_DIR / "db_playerids.csv"
    _fetch(URLS["player_ids"], path, 0 if force else 24)
    return pd.read_csv(path, low_memory=False, dtype=str)


def load_injuries(season: int, force: bool = False) -> pd.DataFrame:
    return _optional_season_frame("injuries", season, force)


def load_snap_counts(season: int, force: bool = False) -> pd.DataFrame:
    """Offensive snaps per player-game (PFR ids; ffproj.usage maps them to gsis ids). Empty if not published."""
    return _optional_season_frame("snap_counts", season, force)


def load_roster_weekly(season: int, force: bool = False) -> pd.DataFrame:
    return _optional_season_frame("roster_weekly", season, force)


# ---------------------------------------------------------------------------
# Shaped tables
# ---------------------------------------------------------------------------

RELOCATED = {"OAK": "LV", "SD": "LAC", "STL": "LA"}


def team_games(games: pd.DataFrame) -> pd.DataFrame:
    """One row per team per game with the Vegas context from that team's side.

    nflverse spread_line is the expected home margin (positive = home favored).
    """
    g = games[games.season >= FIRST_SEASON].copy()
    # The schedule keeps relocated franchises' old codes (OAK 2016-19, SD 2016); stats files use the modern
    # ones. Normalise so (game_id, team) joins work. game_id strings are left as-is.
    g["home_team"] = g.home_team.replace(RELOCATED)
    g["away_team"] = g.away_team.replace(RELOCATED)
    common = ["game_id", "season", "week", "game_type", "gameday", "total_line", "roof", "temp", "wind"]
    home = g[common + ["home_team", "away_team", "home_score", "away_score", "spread_line", "home_qb_id"]].rename(
        columns={"home_team": "team", "away_team": "opp", "home_score": "pts", "away_score": "opp_pts",
                 "home_qb_id": "qb_id"})
    home["margin_line"] = home.pop("spread_line")
    home["is_home"] = 1
    away = g[common + ["away_team", "home_team", "away_score", "home_score", "spread_line", "away_qb_id"]].rename(
        columns={"away_team": "team", "home_team": "opp", "away_score": "pts", "home_score": "opp_pts",
                 "away_qb_id": "qb_id"})
    away["margin_line"] = -away.pop("spread_line")
    away["is_home"] = 0
    tg = pd.concat([home, away], ignore_index=True)
    tg["implied"] = tg.total_line / 2 + tg.margin_line / 2
    tg["opp_implied"] = tg.total_line / 2 - tg.margin_line / 2
    tg["played"] = tg.pts.notna()
    return tg


def build_team_table(team_weeks: pd.DataFrame, games: pd.DataFrame) -> pd.DataFrame:
    """Team-game table: Vegas context + realised volume (NaN for unplayed games)."""
    tg = team_games(games)
    tw = team_weeks.copy()
    tw["dropbacks"] = tw.attempts + tw.sacks_suffered
    keep = ["game_id", "team", "attempts", "sacks_suffered", "dropbacks", "carries", "fg_att", "fg_made",
            "pat_att", "pat_made", "passing_tds", "rushing_tds", "def_sacks", "def_interceptions",
            "fumble_recovery_opp", "def_tds", "special_teams_tds", "def_safeties", "passing_interceptions",
            "sack_fumbles_lost", "rushing_fumbles_lost", "receiving_fumbles_lost", "def_fumbles_forced",
            "def_fg_blocks", "def_punt_blocks", "def_pat_blocks"]
    tw = tw.copy()
    tw["def_blocks"] = tw.reindex(columns=["def_fg_blocks", "def_punt_blocks", "def_pat_blocks"]).fillna(0).sum(axis=1)
    keep.append("def_blocks")
    tw = tw[[c for c in keep if c in tw.columns]].rename(columns={
        "attempts": "team_att", "sacks_suffered": "team_sacks", "dropbacks": "team_db", "carries": "team_car",
        "fg_att": "team_fga", "fg_made": "team_fgm", "pat_att": "team_pata", "pat_made": "team_patm"})
    tw["team_fum_lost"] = tw[["sack_fumbles_lost", "rushing_fumbles_lost", "receiving_fumbles_lost"]].sum(axis=1)
    out = tg.merge(tw, on=["game_id", "team"], how="left")
    # Pair each team with its opponent's offensive giveaways (feeds D/ST).
    opp = out[["game_id", "team", "team_sacks", "passing_interceptions", "team_fum_lost"]].rename(columns={
        "team": "opp", "team_sacks": "opp_sacks_allowed", "passing_interceptions": "opp_int_thrown",
        "team_fum_lost": "opp_fum_lost"})
    out = out.merge(opp, on=["game_id", "opp"], how="left")
    return out.sort_values(["season", "week", "game_id", "team"]).reset_index(drop=True)


POS_MAP = {"FB": "RB", "HB": "RB"}


def build_player_table(player_weeks: pd.DataFrame) -> pd.DataFrame:
    """Offensive player-game rows for QB/RB/WR/TE/K with consistently named stats."""
    p = player_weeks.copy()
    p["position"] = p.position.replace(POS_MAP)
    p = p[p.position.isin(["QB", "RB", "WR", "TE", "K"])]
    p = p.rename(columns={
        "player_display_name": "name", "opponent_team": "opp",
        "attempts": "pass_att", "completions": "pass_cmp", "passing_yards": "pass_yds", "passing_tds": "pass_td",
        "passing_interceptions": "pass_int", "sacks_suffered": "sacks", "carries": "rush_att",
        "rushing_yards": "rush_yds", "rushing_tds": "rush_td", "receptions": "rec", "receiving_yards": "rec_yds",
        "receiving_tds": "rec_td", "passing_2pt_conversions": "pass_2pt", "rushing_2pt_conversions": "rush_2pt",
        "receiving_2pt_conversions": "rec_2pt"})
    p["fum_lost"] = p[["sack_fumbles_lost", "rushing_fumbles_lost", "receiving_fumbles_lost"]].fillna(0).sum(axis=1)
    p["fg_made_0_39"] = p[["fg_made_0_19", "fg_made_20_29", "fg_made_30_39"]].fillna(0).sum(axis=1)
    p["fg_made_40_49"] = p["fg_made_40_49"].fillna(0)
    p["fg_made_50p"] = p[["fg_made_50_59", "fg_made_60_"]].fillna(0).sum(axis=1)
    cols = ["player_id", "name", "position", "season", "week", "game_id", "team", "opp", "pass_att", "pass_cmp",
            "pass_yds", "pass_td", "pass_int", "sacks", "rush_att", "rush_yds", "rush_td", "targets", "rec",
            "rec_yds", "rec_td", "fum_lost", "pass_2pt", "rush_2pt", "rec_2pt", "fg_att", "fg_made",
            "fg_made_0_39", "fg_made_40_49", "fg_made_50p", "pat_att", "pat_made", "headshot_url"]
    p = p[cols]
    num = p.columns[8:-1]
    p[num] = p[num].fillna(0).astype(float)
    return p.reset_index(drop=True)


def load_history(through_season: int | None = None, force: bool = False):
    """Everything the model needs: (players, teams, games)."""
    last = through_season or current_season()
    seasons = list(range(FIRST_SEASON, last + 1))
    games = load_games(force)
    players = build_player_table(load_player_weeks(seasons, force))
    teams = build_team_table(load_team_weeks(seasons, force), games)
    teams = teams[teams.season <= last]
    return players, teams, games


def next_week(teams: pd.DataFrame, season: int) -> int:
    """First week of `season` that still has unplayed games (the week to project)."""
    s = teams[(teams.season == season)]
    unplayed = s[~s.played]
    if len(unplayed):
        return int(unplayed.week.min())
    return int(s.week.max()) if len(s) else 1


def game_time_index(season, week, offseason_gap: float) -> np.ndarray:
    """Monotone 'football time' used for exponential decay. Postseason weeks run 19-22."""
    return (np.asarray(season) - 2000) * (22 + offseason_gap) + np.asarray(week)
