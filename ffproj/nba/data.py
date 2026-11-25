"""NBA data: hoopR / sportsdataverse ESPN parquet releases (free, like nflverse) + Sleeper <-> ESPN id matching.

Same pattern as ffproj.data: each file is downloaded once into data_cache/ (finished seasons never expire; the
live season and the schedule refresh every LIVE_TTL_HOURS) and a stale cache beats no data when the mirror is down.
ESPN's `season` is the END year (2027 == the 2026-27 season == Sleeper's season "2026").

Two things worth knowing about this source:
  * The player box score includes inactive / DNP rows (minutes NaN, did_not_play True). That roster-membership
    signal is what lets ffproj.nba.model fit an honest P(play).
  * It is refreshed about once a day, so games from "today" are often missing: `box_game_ids` / `box_lag` tell
    the lock-in builder which finished games have no box score yet (see ffproj.nba.week).
No technicals / flagrants in this data (league tf / ff weights are ignored by the projections).
Injury news: the status (ESPN feed first, Sleeper `injury_status` as fallback, see ffproj.nba.injuries) becomes a
P(play) override (`injury_p_play`): "Out" covers only the next game unless the injury is major (long-term status,
a return date after the week, an old start date, or surgery / fracture / torn... in the notes).
"""
from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd
import requests

from ..config import CACHE_DIR
from ..data import LIVE_TTL_HOURS, _fetch
from .calendar import nba_team
from .sleeper import name_key

REL = "https://github.com/sportsdataverse/sportsdataverse-data/releases/download"
URLS = {
    "player_box": REL + "/espn_nba_player_boxscores/player_box_{season}.parquet",
    "schedule": REL + "/espn_nba_schedules/nba_schedule_{season}.parquet",
}
FIRST_SEASON = 2019          # ESPN end-year of the oldest season the model trains on (2018-19)

# Sleeper player id -> ESPN athlete id for people name + team matching gets wrong or misses. Fill in as found
# (e.g. a name spelled differently by the two sources). Keys and values are strings.
MANUAL_IDS: dict[str, str] = {}

BOX_COLS = ["game_id", "season", "season_type", "game_date_time", "athlete_id", "athlete_display_name", "team_id",
            "team_abbreviation", "minutes", "field_goals_made", "field_goals_attempted",
            "three_point_field_goals_made", "three_point_field_goals_attempted", "free_throws_made",
            "free_throws_attempted", "rebounds", "assists", "steals", "blocks", "turnovers", "fouls", "points",
            "starter", "did_not_play", "ejected", "athlete_position_abbreviation", "home_away", "opponent_team_id"]


def current_season(today: dt.date | None = None) -> int:
    """ESPN season id (end year): Aug-Dec belongs to the season that ends next calendar year."""
    today = today or dt.date.today()
    return today.year + 1 if today.month >= 8 else today.year


def season_file(kind: str, season: int, force: bool = False):
    url = URLS[kind].format(season=season)
    path = CACHE_DIR / f"nba_{url.rsplit('/', 1)[1]}"
    live = season >= current_season()
    _fetch(url, path, 0 if force else (LIVE_TTL_HOURS if live else None))
    return path


def _et(s: pd.Series) -> pd.Series:
    return pd.to_datetime(s, utc=True).dt.tz_convert("America/New_York")


def load_player_box(seasons, force: bool = False) -> pd.DataFrame:
    """One row per rostered player per game INCLUDING inactive/DNP rows. `game_date_time` is ET."""
    frames = []
    for s in seasons:
        try:
            frames.append(pd.read_parquet(season_file("player_box", s, force), columns=BOX_COLS))
        except requests.HTTPError:
            continue   # a season the mirror does not have (yet)
    df = pd.concat(frames, ignore_index=True)
    df["game_date_time"] = _et(df["game_date_time"])
    df["game_date"] = df["game_date_time"].dt.tz_localize(None).dt.normalize()
    df["played"] = (df["minutes"].fillna(0) > 0) & ~df["did_not_play"].fillna(False).astype(bool)
    df = df[df["athlete_id"].notna()].copy()
    df["athlete_id"] = pd.to_numeric(df["athlete_id"]).astype("int64").astype(str)   # "123", never "123.0"
    df["game_id"] = df["game_id"].astype(str)
    return df


def load_schedule(seasons, force: bool = False) -> pd.DataFrame:
    """Regular-season games, one row per game (final and upcoming), ET tipoff time, `game_id` as str."""
    cols = ["game_id", "season", "season_type", "game_date_time", "home_id", "away_id", "home_abbreviation",
            "away_abbreviation", "status_type_name"]
    df = pd.concat([pd.read_parquet(season_file("schedule", s, force), columns=cols) for s in seasons],
                   ignore_index=True)
    df["game_date_time"] = _et(df["game_date_time"])
    df["game_date"] = df["game_date_time"].dt.tz_localize(None).dt.normalize()
    df["final"] = df["status_type_name"].eq("STATUS_FINAL")
    df["game_id"] = df["game_id"].astype(str)
    return df[df["season_type"] == 2].reset_index(drop=True)


def team_games(box: pd.DataFrame, sched: pd.DataFrame | None = None) -> pd.DataFrame:
    """One row per (team, game): date, home flag, opponent, rest days. Box history plus schedule rows for games
    the box does not have yet (so a team's rest before an upcoming game is right)."""
    tg = (box.drop_duplicates(["game_id", "team_id"])
          [["game_id", "team_id", "game_date_time", "game_date", "home_away", "opponent_team_id", "season"]]
          .rename(columns={"opponent_team_id": "opp_id"}))
    tg["home"] = tg.pop("home_away").eq("home")
    if sched is not None:
        up = sched[~sched["game_id"].isin(tg["game_id"].unique())]
        h = pd.DataFrame({"game_id": up.game_id, "team_id": up.home_id, "game_date_time": up.game_date_time,
                          "game_date": up.game_date, "opp_id": up.away_id, "season": up.season, "home": True})
        a = pd.DataFrame({"game_id": up.game_id, "team_id": up.away_id, "game_date_time": up.game_date_time,
                          "game_date": up.game_date, "opp_id": up.home_id, "season": up.season, "home": False})
        tg = pd.concat([tg, h, a], ignore_index=True)
    tg = tg.sort_values(["team_id", "game_date_time"]).reset_index(drop=True)
    gap = tg.groupby("team_id")["game_date"].diff().dt.days
    tg["rest_days"] = (gap - 1).clip(0, 4)
    tg["b2b"] = (gap == 1).astype(float)
    tg["rest_days"] = tg["rest_days"].fillna(4.0)
    return tg


TAIL_GAMES = 30              # team games after a player's last box row that still count as roster time (the live window)


def fill_absences(box: pd.DataFrame, tg: pd.DataFrame, tail: int = 0) -> pd.DataFrame:
    """The box rows plus a synthetic DNP row for every team game a player sat out without ESPN listing him.

    The hoopR box lists only PART of the inactive list: a hurt or resting player is often simply absent from the
    game's rows (about 13 percent of the team games between a rotation player's first and last row of a season, 16
    percent for stars: played / rows 0.96 for a 24+ minute player, played / team games 0.84). Fitting P(play) on
    the rows that exist therefore learns an availability that is far too high and a streak counter that skips
    unlisted misses (research/pp, docs/METHODOLOGY.md 14.8). Here every team game inside a player's stint with a
    team (first to last row of one season) gets a row, DNP if the box has none. `tail` also extends a stint that many
    team games past his last row (capped at the team's last game, and stopping where he reappears elsewhere): a
    season-ending injury is then a long streak of misses instead of a missing label (right-censoring would make
    "out 20 games" look like "back soon"). Live projection passes tail = 0: `upcoming_rows` / `apply_absence`
    already carry the games missed after the last row. Rows with played NaN (upcoming games) are never touched."""
    real = box[box["played"].notna()]
    t = tg[tg["game_id"].isin(set(real["game_id"]))].sort_values(["team_id", "game_date_time"]).copy()
    t["k"] = t.groupby(["team_id", "season"]).cumcount()
    kk = real.merge(t[["game_id", "team_id", "k"]], on=["game_id", "team_id"])
    st = kk.sort_values("game_date_time").groupby(["athlete_id", "team_id", "season"]).agg(
        k0=("k", "min"), k1=("k", "max"), t0=("game_date_time", "min"), name=("athlete_display_name", "last"),
        pos=("athlete_position_abbreviation", "last"), abbr=("team_abbreviation", "last")).reset_index()
    kmax = t.groupby(["team_id", "season"])["k"].max().rename("kmax").reset_index()
    st = st.merge(kmax, on=["team_id", "season"])
    st = st.sort_values(["athlete_id", "season", "t0"])
    st["next_t0"] = st.groupby(["athlete_id", "season"])["t0"].shift(-1)
    st["k_end"] = np.minimum(st["k1"] + tail, st["kmax"])
    cand = st.merge(t, on=["team_id", "season"])
    cand = cand[(cand["k"] >= cand["k0"]) & (cand["k"] <= cand["k_end"])]
    cand = cand[cand["next_t0"].isna() | (cand["game_date_time"] < cand["next_t0"])]
    have = pd.MultiIndex.from_frame(box[["athlete_id", "game_id"]])
    cand = cand[~pd.MultiIndex.from_frame(cand[["athlete_id", "game_id"]]).isin(have)]
    if cand.empty:
        return box
    syn = pd.DataFrame({"game_id": cand["game_id"].to_numpy(), "season": cand["season"].to_numpy(), "season_type": 2,
                        "game_date_time": cand["game_date_time"].to_numpy(), "game_date": cand["game_date"].to_numpy(),
                        "athlete_id": cand["athlete_id"].to_numpy(), "athlete_display_name": cand["name"].to_numpy(),
                        "team_id": cand["team_id"].to_numpy(), "team_abbreviation": cand["abbr"].to_numpy(),
                        "athlete_position_abbreviation": cand["pos"].to_numpy(),
                        "home_away": np.where(cand["home"], "home", "away"),
                        "opponent_team_id": cand["opp_id"].to_numpy(), "did_not_play": True, "played": False})
    return pd.concat([box, syn], ignore_index=True)


def box_game_ids(box: pd.DataFrame, season: int) -> set[str]:
    """Games of `season` that have a box score in the data (any row, DNP rows included)."""
    return set(box.loc[(box["season"] == season) & (box["season_type"] == 2), "game_id"].unique())


def box_lag(box: pd.DataFrame, sched: pd.DataFrame, now: pd.Timestamp) -> list[str]:
    """Game ids tipped off before `now` (ET) that the schedule has but the box score does not: finished or live
    games the daily hoopR refresh has not reached yet."""
    have = set(box["game_id"].unique())
    past = sched[(sched["game_date_time"] < now) & ~sched["game_id"].isin(have)]
    return past["game_id"].tolist()


# --------------------------------------------------------------------------------------- Sleeper <-> ESPN ids

def match_sleeper_to_espn(box: pd.DataFrame, sleeper: dict, manual: dict[str, str] | None = None) -> dict[str, str]:
    """Sleeper player id -> ESPN athlete id.

    Sleeper's /players/nba has NO espn_id (0 of 556 rostered players), so we join on ffproj.nba.sleeper.name_key
    (ASCII, lower case, no punctuation or Jr/Sr/II) and break namesakes by team (Sleeper's current team vs the ESPN
    athlete's most recent team, both in Sleeper codes). Players with no match (two-way, just waived: no Sleeper
    team and no recent box row) are simply absent. `manual` (default MANUAL_IDS) wins over everything."""
    manual = MANUAL_IDS if manual is None else manual
    last = (box.sort_values("game_date_time").groupby("athlete_id")
            .agg(name=("athlete_display_name", "last"), team=("team_abbreviation", "last")).reset_index())
    by_key: dict[str, list] = {}
    for a, n, t in zip(last["athlete_id"], last["name"], last["team"]):
        by_key.setdefault(name_key(n), []).append((a, nba_team(t)))
    out = {}
    for pid, p in sleeper.items():
        if pid in manual:
            out[pid] = str(manual[pid])
            continue
        name = p.get("full_name") or " ".join(x for x in (p.get("first_name"), p.get("last_name")) if x)
        cands = by_key.get(name_key(name)) if name else None
        if not cands:
            continue
        if len(cands) > 1:
            team = nba_team(p.get("team"))
            same = [c for c in cands if c[1] == team]
            cands = same or cands
            if len(cands) > 1 and not same:
                continue   # ambiguous namesakes and no team to decide: leave unmatched rather than guess
        out[pid] = cands[0][0]
    return out


# ---------------------------------------------------------------------------------------- Sleeper injury news

# Sleeper injury_status -> P(plays in the player's NEXT game). Judgment calls, not fitted: NBA "Questionable" /
# game-time decisions play roughly 50-65% of the time, "Doubtful" ~10-15%, "Probable" ~90%.
#   * "Out" applies to the next game only, unless the injury is MAJOR (then every game this week is 0). Later games
#     use the model's own P(play), whose absence-streak features already learn that a player who keeps missing games
#     keeps missing them.
#   * MAJOR = a long-term status (IR, Sus, NA, PUP, DNR), or "Out" with `injury_start_date` at least 14 days before
#     today, or an injury note / body part that names a multi-week problem (surgery, fracture, torn, rupture, ACL,
#     Achilles, season-ending...). Sleeper's NBA feed currently carries no injury_start_date (0 of 92 "Out"), so in
#     practice the keyword rule and the status do the work.
#   * Questionable / Doubtful / Probable / DTD / GTD are next-game-only values.
MAJOR_STATUSES = {"IR", "Sus", "DNR", "PUP", "NA", "COV"}
MAJOR_DAYS = 14
MAJOR_WORDS = ("surgery", "fracture", "torn", "tear", "rupture", "acl", "achilles", "season", "indefinite", "broken")
P_PLAY_BY_STATUS = {"Doubtful": 0.10, "Questionable": 0.55, "Probable": 0.90, "DTD": 0.60, "GTD": 0.50,
                    "Available": 0.95}   # "Available": the official report cleared him for tonight (not a fitted number)
# These constants are still the judgment calls above: ffproj.nba.injuries logs every pre-game status so
# scripts/nba_injury_rates.py can fit real play rates once there is data (docs/DECISIONS.md, 2026-11-19).


def injury_p_play(status: str | None, start_date: str | None = None, body_part: str | None = None,
                  notes: str | None = None, today: dt.date | None = None, return_date: str | None = None,
                  week_end: dt.date | None = None) -> tuple[float | None, bool]:
    """(p_play override or None, applies_to_all_games). See the comment above for what "major" means.

    `return_date` (ESPN's expected return, "YYYY-MM-DD") makes an "Out" major when it falls after `week_end` (the
    last day of the week being projected): he misses every game of the week. Without `week_end` the return date
    counts as major when it is MAJOR_DAYS or more away. The keyword rule still applies on top of it."""
    if not status:
        return None, False
    if status in MAJOR_STATUSES:
        return 0.0, True
    if status == "Out":
        today = today or dt.date.today()
        major = False
        try:
            major = (today - dt.date.fromisoformat(str(start_date)[:10])).days >= MAJOR_DAYS if start_date else False
        except ValueError:
            pass
        try:
            if return_date:
                back = dt.date.fromisoformat(str(return_date)[:10])
                major = major or (back > week_end if week_end else (back - today).days >= MAJOR_DAYS)
        except ValueError:
            pass
        text = f"{body_part or ''} {notes or ''}".lower()
        return 0.0, major or any(w in text for w in MAJOR_WORDS)
    if status in P_PLAY_BY_STATUS:
        return P_PLAY_BY_STATUS[status], False
    return None, False
