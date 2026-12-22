"""Live projections must be reproducible from the past only: projecting a week that has already been played
has to give the same number it would have given before that week's games existed."""
import pandas as pd
import pytest

from ffproj.config import CACHE_DIR
from ffproj.live import project_week
from ffproj.model import train_mask
from ffproj.scoring import preset

SEASON, WEEK = 2026, 5


def test_train_mask_cuts_the_season_off_before_the_target_week():
    d = pd.DataFrame({"season": [2025, 2026, 2026, 2026], "week": [17, 1, 5, 9]})
    assert train_mask(d, 2026).tolist() == [True, True, True, True]
    assert train_mask(d, 2026, 5).tolist() == [True, True, False, False]
    assert train_mask(d, 2026, 1).tolist() == [True, False, False, False]  # week 1: prior seasons only


@pytest.fixture(scope="module")
def history():
    if not (CACHE_DIR / f"stats_player_week_{SEASON}.parquet").exists():
        pytest.skip("no cached nflverse history")
    from ffproj.data import load_history
    players, teams, _ = load_history()
    return players, teams


def test_past_week_projection_ignores_later_weeks(history):
    """Week 5's projections must not move when weeks 6+ of the same season are deleted."""
    players, teams = history
    full = project_week(players, teams, SEASON, WEEK, preset("half"))

    # The same world as it looked before week 6 kicked off.
    cut = players[~((players.season == SEASON) & (players.week > WEEK))]
    teams_cut = teams.copy()
    teams_cut.loc[(teams_cut.season == SEASON) & (teams_cut.week > WEEK), "played"] = False
    past = project_week(cut, teams_cut, SEASON, WEEK, preset("half"))

    j = full.set_index("player_id").proj.to_frame("full").join(
        past.set_index("player_id").proj.to_frame("past"), how="inner")
    assert len(j) == len(full) == len(past)
    assert (j.full - j.past).abs().max() == pytest.approx(0.0, abs=1e-9)
