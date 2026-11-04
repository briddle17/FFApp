import numpy as np
import pandas as pd
import pytest

from ffproj import usage as U


def _players(rows):
    """rows: (player_id, position, team, week, targets, rush_att, pass_att, rec_yds)."""
    base = {"season": 2025, "name": "", "opp": "X", "pass_cmp": 0, "pass_yds": 0, "pass_td": 0, "pass_int": 0,
            "sacks": 0, "rush_yds": 0, "rush_td": 0, "rec": 0, "rec_td": 0, "fum_lost": 0, "pass_2pt": 0,
            "rush_2pt": 0, "rec_2pt": 0, "fg_att": 0, "fg_made": 0, "fg_made_0_39": 0, "fg_made_40_49": 0,
            "fg_made_50p": 0, "pat_att": 0, "pat_made": 0}
    return pd.DataFrame([base | {"player_id": p, "position": pos, "team": t, "week": w, "game_id": f"g{t}{w}",
                                 "targets": tg, "rush_att": ra, "pass_att": pa, "rec_yds": ry}
                         for p, pos, t, w, tg, ra, pa, ry in rows])


def test_game_table_shares_and_snap_only_games():
    pl = _players([("wr1", "WR", "BUF", 1, 6, 0, 0, 60), ("wr2", "WR", "BUF", 1, 4, 0, 0, 30),
                   ("qb", "QB", "BUF", 1, 0, 2, 30, 0), ("rb", "RB", "BUF", 1, 0, 18, 0, 0)])
    snaps = pd.DataFrame({"season": [2025] * 3, "week": [1] * 3, "game_id": ["gBUF1"] * 3, "team": ["BUF"] * 3,
                          "position": ["WR", "WR", "TE"], "pfr_player_id": ["p1", "p2", "p3"],
                          "offense_snaps": [60, 40, 20], "offense_pct": [0.9, 0.6, 0.3]})
    rosters = pd.DataFrame({"pfr_id": ["p1", "p2", "p3"], "gsis_id": ["wr1", "wr2", "te_blocker"]})
    g = U.game_table(pl, snaps, rosters).set_index("player_id")
    assert g.tshare["wr1"] == pytest.approx(0.6) and g.snap["wr1"] == 0.9
    assert g.share["rb"] == pytest.approx(0.9) and g.share["qb"] == pytest.approx(1.0)   # carries, pass attempts
    assert g.pts["te_blocker"] == 0 and g.snap["te_blocker"] == 0.3   # a snap but no touch is still a game
    assert np.isnan(g.snap["rb"])                                    # no snap row: unknown, not 0%


def _usage_frame():
    """A backup RB whose snaps and carries jump in weeks 5-6, and the starter who missed week 6."""
    rows = []
    for w in range(1, 7):
        rows.append({"player_id": "back", "season": 2025, "week": w, "team": "KC", "position": "RB",
                     "pts": 12.0 if w >= 5 else 3.0, "snap": 0.75 if w >= 5 else 0.3, "tshare": 0.05,
                     "cshare": 0.6 if w >= 5 else 0.2, "share": 0.6 if w >= 5 else 0.2})
        if w < 6:
            rows.append({"player_id": "lead", "season": 2025, "week": w, "team": "KC", "position": "RB",
                         "pts": 15.0, "snap": 0.7, "tshare": 0.1, "cshare": 0.7, "share": 0.7})
    rows.append({"player_id": "back", "season": 2024, "week": 3, "team": "KC", "position": "RB", "pts": 4.0,
                 "snap": 0.2, "tshare": 0.0, "cshare": 0.1, "share": 0.1})
    return pd.DataFrame(rows)


def test_before_uses_only_earlier_games_and_sees_the_opening():
    u = U.Usage(_usage_frame())
    f = u.before("back", 2025, 7)
    assert f["n_games"] == 6 and f["pts_rec"] == 12.0 and f["pts_pri"] == 3.0
    assert f["snap_jump"] == pytest.approx(0.45) and f["weeks_since"] == 1 and f["ls_ppg"] == 4.0
    assert f["vacated"] == pytest.approx(0.7) and f["room_rank"] == 2      # the lead back missed week 6
    early = u.before("back", 2025, 3)
    assert early["n_games"] == 2 and early["pts_rec"] == 3.0 and early["vacated"] == 0
    assert u.before("nobody", 2025, 7)["n_games"] == 0


def test_role_trend_flags_a_real_jump_with_its_evidence():
    t = U.role_trend(U.Usage(_usage_frame()).before("back", 2025, 7))
    assert t["kind"] == "snap" and t["kept"] == U.KEPT["RB"]["snap"]
    assert {j["kind"] for j in t["jumps"]} == {"snap", "carry"}
    assert "Snap share 30% → 75%" in t["why"] and "59%" in t["why"]


def test_role_trend_needs_a_current_jump_and_enough_games():
    u = U.Usage(_usage_frame())
    assert U.role_trend(u.before("lead", 2025, 7)) is None           # steady role, and he missed last week
    assert U.role_trend(u.before("back", 2025, 4)) is None           # only 3 games
    assert U.role_trend({"position": "QB", "n_games": 8, "weeks_since": 1}) is None
