import pandas as pd
import pytest

from ffproj import receipts as R
from ffproj.history import TeamWeek
from test_optimizer import _vm

SLOTS = ["QB", "WR", "FLEX"]
META = {p: {"gsis": f"g_{p}", "name": p.upper(), "position": pos}
        for p, pos in [("qb", "QB"), ("qb2", "QB"), ("wr1", "WR"), ("wr2", "WR"), ("rb1", "RB"), ("oqb", "QB"),
                       ("owr", "WR"), ("orb", "RB"), ("taxi", "WR")]}


def _kv(projs: dict[str, float]) -> pd.DataFrame:
    return pd.DataFrame([{"player_id": f"g_{p}", "proj": v, "position": META[p]["position"], "team": f"T{i}",
                          "game_id": f"G{i}", "late_scratch": False} for i, (p, v) in enumerate(projs.items())]
                        ).set_index("player_id")


KV = _kv({"qb": 20, "qb2": 10, "wr1": 15, "wr2": 6, "rb1": 12, "oqb": 18, "owr": 12, "orb": 10, "taxi": 30})
OPP = TeamWeek("2", ["oqb", "owr", "orb"], ["oqb", "owr", "orb"], {"oqb": 20, "owr": 10, "orb": 10}, 40.0, "1")


def _me(starters, points, total=None):
    return TeamWeek("1", ["qb", "qb2", "wr1", "wr2", "rb1", "taxi"], starters, points,
                    total if total is not None else sum(points.get(s, 0) for s in starters), "2")


def test_grade_week_compares_with_the_model_lineup_at_kickoff():
    # You started WR2 (proj 6) in the flex over RB1 (proj 12); WR2 scored 20, RB1 2.
    pts = {"qb": 18, "qb2": 3, "wr1": 10, "wr2": 20, "rb1": 2}
    w = R.verdict(R.grade_week(_me(["qb", "wr1", "wr2"], pts), OPP, SLOTS, KV, META, _vm(), n_sims=2000,
                               exclude={"taxi"}))
    assert w["proj_started"] == 41 and w["proj_model"] == 47 and w["proj_gap"] == 6
    assert w["act_started"] == 48 and w["act_model"] == 30 and w["real_gap"] == -18
    assert w["act_best"] == 48 and w["bench"] == 0          # taxi players can't be started, even in hindsight
    assert w["win_model"] > w["win_started"] and w["given_up"] > 0 and w["won"] == 1.0
    [c] = w["calls"]
    assert c["started"]["name"] == "WR2" and c["over"]["name"] == "RB1" and c["result"] == "paid_off"
    assert w["verdict"] in ("poor_win", "good_win")


def test_same_lineup_is_an_A_whatever_happened():
    pts = {"qb": 2, "qb2": 3, "wr1": 1, "wr2": 0, "rb1": 1}
    w = R.verdict(R.grade_week(_me(["qb", "wr1", "rb1"], pts), OPP, SLOTS, KV, META, _vm(), n_sims=500,
                               exclude={"taxi"}))
    assert w["same_lineup"] and w["grade"] == "A" and w["verdict"] == "same" and w["calls"] == []


def test_starting_the_win_max_lineup_gives_up_nothing():
    # The grade is measured against the win-maximizing lineup: start it and nothing was left on the table.
    pts = {"qb": 18, "qb2": 3, "wr1": 10, "wr2": 20, "rb1": 2}
    t = _me(["qb", "wr1", "rb1"], pts)
    pool = R.lineup_pool([p for p in t.players if p != "taxi"], KV, t.points, META)
    opool = R.lineup_pool(OPP.starters, KV, OPP.points, META)
    sims = _vm().simulate(pd.concat([pool, opool], ignore_index=True), n_sims=4000, seed=0)
    mine, theirs = sims[:, :len(pool)], sims[:, len(pool):].sum(axis=1)
    lu = R.win_max(pool, SLOTS, R.max_points(pool, SLOTS), mine, theirs)
    starters = [pool.pid[i] for i in lu.assign if i is not None]
    w = R.verdict(R.grade_week(_me(starters, pts), OPP, SLOTS, KV, META, _vm(), n_sims=4000, exclude={"taxi"}))
    assert w["given_up"] == 0.0 and w["grade"] == "A"


def test_platform_adjustments_carry_into_the_model_total():
    pts = {"qb": 18, "qb2": 3, "wr1": 10, "wr2": 20, "rb1": 2}
    w = R.grade_week(_me(["qb", "wr1", "wr2"], pts, total=50.0), None, SLOTS, KV, META, _vm(), exclude={"taxi"})
    assert w["act_model"] == 32 and w["win_started"] is None


def test_empty_slot_and_known_out_starter_are_calls():
    pts = {"qb": 18, "qb2": 3, "wr1": 10, "wr2": 20, "rb1": 2}
    kv = KV.drop(index="g_wr1")                               # WR1 was known out: projects 0
    w = R.grade_week(_me(["qb", "wr1", "0"], pts), OPP, SLOTS, kv, META, _vm(), n_sims=500, exclude={"taxi"})
    started = {(c["started"] or {}).get("name") for c in w["calls"]}
    over = {(c["over"] or {}).get("name") for c in w["calls"]}
    assert started == {"WR1", None} and over == {"WR2", "RB1"}


def test_verdicts():
    base = {"win_model": 0.6, "proj_model": 50, "proj_started": 45, "act_model": 50, "act_best": 60,
            "same_lineup": False}
    good = base | {"win_started": 0.59}
    poor = base | {"win_started": 0.50}
    assert R.verdict(good | {"won": 0.0, "act_started": 40, "opp_total": 45})["verdict"] == "good_loss"
    assert R.verdict(poor | {"won": 1.0, "act_started": 50, "opp_total": 45})["verdict"] == "poor_win"
    assert R.verdict(poor | {"won": 0.0, "act_started": 40, "opp_total": 45})["verdict"] == "poor_loss_cost"
    assert R.verdict(poor | {"won": 0.0, "act_started": 40, "opp_total": 55})["verdict"] == "poor_loss"
    assert R.verdict(poor | {"won": 0.0, "act_started": 40, "opp_total": 55})["grade"] == "D"


def test_grade_cutoffs():
    assert [R.grade(x) for x in (0, 0.005, 0.01, 0.03, 0.08, 0.2)] == ["A", "A", "B", "C", "D", "F"]
    assert R.grade(0.03, R.SEASON_GRADES) == "C"


def _week(given, won, started, model, verdict="good_win", same=False):
    return {"given_up": given, "won": won, "act_started": started, "act_model": model, "proj_gap": 1.0,
            "real_gap": model - started, "bench": 5.0, "verdict": verdict, "same_lineup": same}


def test_season_and_league_table():
    a = [_week(0.0, 1.0, 100, 100, "same", True), _week(0.04, 0.0, 90, 110, "poor_loss_cost")]
    b = [_week(0.01, 1.0, 120, 110), _week(0.01, 0.5, 100, 100)]
    s = R.season(a)
    assert s["given_up"] == pytest.approx(0.02) and s["grade"] == "B" and s["wins"] == 1 and s["losses"] == 1
    assert s["vs_model"] == {"you": 0, "model": 1, "same": 1} and s["losses_cost"] == 1 and s["same_lineup"] == 1
    t = R.league_table({"a": a, "b": b, "c": []}, {"a": "Alpha", "b": "Beta"})
    assert [(r["name"], r["rank"]) for r in t] == [("Beta", 1), ("Alpha", 2)]
    assert R.season([]) == {"weeks": 0}


def test_pickups_judge_the_add_against_the_drop_from_his_first_playable_week():
    pts = {("wr2", 3): 10.0, ("wr2", 4): 12.0, ("rb1", 3): 4.0, ("rb1", 4): 1.0}
    adds = [{"player": "wr2", "drop": "rb1", "week": 3, "bid": 7, "type": "waiver"},
            {"player": "qb2", "drop": None, "week": 9, "bid": None, "type": "free_agent"}]   # not played yet
    [p] = R.pickups(adds, {3: KV}, lambda pid, w: pts.get((pid, w)), {3: {"wr2"}, 4: set()}, 4, META)
    assert p["weeks"] == 2 and not p["complete"] and p["edge_proj"] == pytest.approx(-6.0)
    assert p["add_pts"] == 22 and p["drop_pts"] == 5 and p["edge_real"] == 17 and p["result"] == "paid_off"
    assert p["started_pts"] == 10 and p["starts"] == 1 and p["bid"] == 7 and p["player"]["name"] == "WR2"


def test_baseline_pools_seasons_by_weeks():
    rows = [{"weeks": 14, "given_up": 0.02, "proj_gap": 2.0, "real_gap": 1.0},
            {"weeks": 7, "given_up": 0.05, "proj_gap": 5.0, "real_gap": 4.0}]
    b = R.baseline(rows)
    assert b["weeks"] == 21 and b["given_up"] == pytest.approx(0.03) and b["grade"] == "C" and b["seasons"] == 2
    assert R.baseline([]) is None
    assert R.median_given_up([{"given_up": x} for x in (0.01, 0.03, 0.02)]) == pytest.approx(0.02)
