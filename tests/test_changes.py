import numpy as np
import pandas as pd
import pytest

from ffproj import changes as C
from ffproj.scoring import Scoring, offense_points


def _wr(att, tshare, w, f, injury="", car=25.0, cshare=0.02, ypt=8.0, pid="wr"):
    targets, rush = att * tshare * w, car * cshare * w
    row = {"player_id": pid, "name": "Wide Receiver", "position": "WR", "team": "AAA", "opp": "BBB",
           "game_id": "g", "injury": injury, "locked": False, "p_play": w, "team_implied": 24.0,
           "game_total": 47.0, "margin_line": -3.0, "tshare": tshare, "cshare": cshare, "qshare": 0.0,
           "targets": targets, "rec": targets * 0.65, "rec_yds": targets * ypt, "rec_td": targets * 0.05,
           "rush_att": rush, "rush_yds": rush * 5, "rush_td": rush * 0.02, "pass_att": 0.0, "pass_cmp": 0.0,
           "pass_yds": 0.0, "pass_td": 0.0, "pass_int": 0.0, "fum_lost": (targets * 0.65 + rush) * 0.01}
    df = pd.DataFrame([row])
    df["model_proj"] = offense_points(df, Scoring())
    df["expert_factor"] = f
    df["proj"] = df.model_proj * f
    return df


def test_shapley_is_exact():
    rng = np.random.default_rng(0)
    a, b = rng.uniform(0, 2, (50, 5)), rng.uniform(0, 2, (50, 5))
    assert np.allclose(C.shapley(a, b).sum(axis=1), b.prod(axis=1) - a.prod(axis=1))


def test_parts_add_up_and_point_the_right_way():
    old, new = _wr(35, 0.20, 0.9, 1.00), _wr(33, 0.26, 0.95, 1.04)
    [row], hidden = C.explain(old, new, Scoring())
    parts = {p["key"]: p for p in row["parts"]}
    assert sum(p["points"] for p in row["parts"]) == pytest.approx(row["delta"], abs=0.06)
    assert "other" not in parts                       # nothing unexplained beyond rounding
    assert parts["role.targets"]["points"] > 0 and parts["role.targets"]["to"] == pytest.approx(0.26)
    assert parts["volume.targets"]["points"] < 0 and parts["experts"]["points"] > 0
    assert parts["play"]["points"] > 0 and hidden == 0


def test_ruled_out_is_all_availability_and_named():
    old = _wr(35, 0.2, 0.9, 1.0)
    new = old.assign(injury="Out", p_play=np.nan, proj=0.0, model_proj=0.0,
                     **{c: 0.0 for c in C.STAT_COLS}, tshare=np.nan, cshare=np.nan)
    [row], _ = C.explain(old, new, Scoring())
    assert row["parts"][0]["key"] == "play" and row["parts"][0]["points"] == pytest.approx(row["delta"], abs=0.01)
    assert row["triggers"][0] == "Wide Receiver ruled out"


def test_teammate_ruling_is_the_trigger_and_small_changes_hide():
    old = pd.concat([_wr(35, 0.20, 0.9, 1.0), _wr(35, 0.25, 0.9, 1.0, pid="wr2").assign(name="Other Guy"),
                     _wr(35, 0.10, 0.9, 1.0, pid="wr3")])
    new = pd.concat([_wr(35, 0.26, 0.9, 1.0), _wr(35, 0.25, 0.9, 1.0, pid="wr2").assign(
        name="Other Guy", injury="Out", proj=0.0), _wr(35, 0.101, 0.9, 1.0, pid="wr3")])
    rows, hidden = C.explain(old, new, Scoring())
    me = next(r for r in rows if r["player_id"] == "wr")
    assert "Other Guy ruled out" in me["triggers"] and hidden == 1


def test_snapshots_dedupe_and_history(tmp_path, monkeypatch):
    monkeypatch.setenv("FFAPP_JOURNAL_DIR", str(tmp_path))
    s = Scoring()
    p = _wr(35, 0.2, 0.9, 1.0)
    assert C.snapshot(2026, 9, s, p) is not None
    assert C.snapshot(2026, 9, s, p) is None                     # unchanged: no new file
    assert C.snapshots(2026, 9, Scoring(name="PPR", rec=1.0)) == []  # another scoring has its own history
    assert [h["proj"] for h in C.history(2026, 9, s, "wr")] == [round(float(p.proj[0]), 2)]
