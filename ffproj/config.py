from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = ROOT / "data_cache"
ARTIFACT_DIR = ROOT / "artifacts"

# First season of history to load. Earlier seasons add little and slow everything down.
FIRST_SEASON = 2016

# Walk-forward evaluation split. Hyperparameters are tuned on TUNE_SEASONS only;
# HOLDOUT_SEASONS are never looked at while tuning.
TUNE_SEASONS = [2019, 2020, 2021, 2022]
HOLDOUT_SEASONS = [2023, 2024, 2025, 2026]

SKILL_POSITIONS = ["QB", "RB", "WR", "TE"]
ALL_POSITIONS = SKILL_POSITIONS + ["K", "DST"]

NFLVERSE = "https://github.com/nflverse/nflverse-data/releases/download"
URLS = {
    "player_week": NFLVERSE + "/stats_player/stats_player_week_{season}.parquet",
    "team_week": NFLVERSE + "/stats_team/stats_team_week_{season}.parquet",
    "injuries": NFLVERSE + "/injuries/injuries_{season}.parquet",
    "roster_weekly": NFLVERSE + "/weekly_rosters/roster_weekly_{season}.parquet",
    "snap_counts": NFLVERSE + "/snap_counts/snap_counts_{season}.parquet",
    "games": NFLVERSE + "/schedules/games.csv",
    "player_ids": "https://github.com/dynastyprocess/data/raw/master/files/db_playerids.csv",
}
