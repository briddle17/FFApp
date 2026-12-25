"""Who picks up the work of a player who is not in the projection, and the positional matchup funnel.

The share redistribution is tested on hand-built feature rows rather than through a full Engine: the point is
exactly where a vacated carry or target lands, which is easiest to read when every input share is a round
number.
"""
import numpy as np
import pandas as pd
import pytest

from ffproj import model as M
from ffproj.model import Fitted, Params, predict_players

ATT, CAR = 35.0, 25.0           # team pass attempts and carries in the toy game
RATES = {"catch": 0.65, "ypt": 8.0, "rec_td": 0.05, "ypc": 4.3, "rush_td": 0.03, "cmp": 0.65, "ypa": 7.2,
         "pass_td": 0.045, "int": 0.025, "fum": 0.01, "fg_pct": 0.85}
# (player_id, position, tshare, cshare): a full offence whose shares already add to the league norms.
ROOM = [("qb1", "QB", 0.0, 0.10), ("rb1", "RB", 0.10, 0.70), ("rb2", "RB", 0.05, 0.20),
        ("wr1", "WR", 0.25, 0.0), ("wr2", "WR", 0.20, 0.0), ("wr3", "WR", 0.13, 0.0),
        ("te1", "TE", 0.18, 0.0), ("te2", "TE", 0.04, 0.0)]


def _fitted():
    """Priors with no positional share of their own, so each row's share is the one the test asked for."""
    base = dict(RATES, fp_var=36.0, tshare=0.0, cshare=0.0, qshare=0.0)
    pri = {c: dict(base) for c in ("QB", "RB", "WR", "TE")}
    pri["QB"]["starter_qshare"] = 0.97
    pri["QB"]["starter_cshare"] = 0.10
    return Fitted(priors=pri, train_end=2025,
                  league={"tgt_per_att": 0.95, "car_cover": 1.0, "pat_pct": 0.95, "pos_tshare": dict(M.POS_TSHARE)})


def _pf(room, *, team="AAA", opp="BBB", game_id="g1", p_play=None, p_avail=None):
    """Feature rows for one team-game. `room` = (player_id, position, tshare, cshare) tuples."""
    rows = []
    for pid, pos, tsh, csh in room:
        r = {"player_id": pid, "name": pid, "position": pos, "team": team, "opp": opp, "game_id": game_id,
             "season": 2026, "week": 5, "n_prior": 20, "ef_W": 8.0, "ef_S_fp_hist": 80.0,
             "ef_S_fp_hist2": 900.0, "p_play": (p_play or {}).get(pid, 1.0),
             "p_avail": (p_avail or {}).get(pid, 1.0)}
        # History long enough that the shrinkage priors move these shares by well under a tenth of a percent.
        for lvl, mult in (("sh", 100.0), ("ef", 1000.0)):
            r[f"{lvl}_S_team_att"] = r[f"{lvl}_S_team_db"] = ATT * mult
            r[f"{lvl}_S_team_car"] = CAR * mult
            r[f"{lvl}_S_targets"] = ATT * mult * tsh
            r[f"{lvl}_S_rush_att"] = CAR * mult * csh
            r[f"{lvl}_S_pass_att"] = ATT * mult * (0.97 if pos == "QB" else 0.0)
            r[f"{lvl}_S_sacks"] = 0.0
        rows.append(r)
    return pd.DataFrame(rows)


def _tp(teams=(("g1", "AAA", "BBB"),)):
    return pd.DataFrame([{"game_id": g, "team": t, "opp": o, "season": 2026, "week": 5, "implied": 24.0,
                          "opp_implied": 23.0, "margin_line": -1.0, "total_line": 47.0, "qb_id": "qb1",
                          "implied_eff": 24.0, "proj_db": 37.0, "proj_car": CAR, "proj_att": ATT,
                          "proj_fga": 1.8, "proj_pata": 2.5, "env": 1.0} for g, t, o in teams])


def _project(room, **kw):
    p = kw.pop("params", Params())
    out = predict_players(_pf(room, **kw), _tp(), None, _fitted(), p)
    return out.set_index("player_id")


def _without(*ids):
    return [r for r in ROOM if r[0] not in ids]


# ---------------------------------------------------------------------------- vacated carries

def test_the_backup_back_absorbs_the_carries_and_the_quarterback_does_not():
    base, out = _project(ROOM), _project(_without("rb1"))
    # Nothing is vacated when the whole room is in: the shares come through as asked for.
    assert base.cshare["rb1"] == pytest.approx(0.70, abs=0.002)
    assert base.cshare["rb2"] == pytest.approx(0.20, abs=0.002)
    # RB1 out: his 70% of the carries goes to the back behind him, capped at rb_vac_cap (4x).
    assert out.cshare["rb2"] == pytest.approx(0.80, abs=0.01)
    assert out.cshare["rb2"] > base.cshare["rb2"] * 1.5
    assert out.rush_att["rb2"] > base.rush_att["rb2"] * 1.5
    # ... and not to the quarterback, who ran the same 10% of the carries either way.
    assert out.cshare["qb1"] == pytest.approx(base.cshare["qb1"], abs=1e-9)
    assert out.rush_att["qb1"] == pytest.approx(base.rush_att["qb1"], abs=1e-9)
    # The backup also inherits part of the vacated passing work.
    assert out.tshare["rb2"] > base.tshare["rb2"] * 1.5


def test_an_individual_back_is_not_pushed_past_the_carry_share_cap():
    # Only one back left, and the team vacates nearly all of its carries.
    out = _project([("qb1", "QB", 0.0, 0.10), ("rb2", "RB", 0.05, 0.30)] + _without("qb1", "rb1", "rb2"))
    assert out.cshare["rb2"] == pytest.approx(Params().rb_cshare_cap, abs=0.01)


def test_a_team_with_no_active_back_falls_back_to_scaling_the_whole_offence():
    room = _without("rb1", "rb2")
    out, base = _project(room), _project(room, params=Params(share_norm=0.0))
    # Nobody is eligible for the RB-first path, so the old team-wide bump (capped at 1.5x) applies instead.
    assert out.cshare["qb1"] == pytest.approx(min(1.0 / 0.10, 1.5) * base.cshare["qb1"], rel=0.01)


# ---------------------------------------------------------------------------- vacated targets

def test_the_other_receivers_absorb_a_vacated_wr1():
    base, out = _project(ROOM), _project(_without("wr1"))
    assert base.tshare.sum() == pytest.approx(0.95, abs=0.005)      # the room starts exactly at the norm
    assert out.tshare["wr2"] > base.tshare["wr2"] * 1.5
    assert out.tshare["wr3"] > base.tshare["wr3"] * 1.5
    assert out.targets["wr2"] > base.targets["wr2"] * 1.5
    # The receivers get more of it than the tight end does, who only sees the team-wide spillover.
    assert (out.tshare["wr2"] / base.tshare["wr2"]) > (out.tshare["te1"] / base.tshare["te1"]) * 1.3
    assert out.tshare.sum() == pytest.approx(0.95, abs=0.005)       # and it lands back on the norm


def test_the_second_tight_end_absorbs_a_vacated_te1():
    base, out = _project(ROOM), _project(_without("te1"))
    assert out.tshare["te2"] > base.tshare["te2"] * 1.5
    assert out.rec_yds["te2"] > base.rec_yds["te2"] * 1.5
    # A tight end's room is thin: he is capped at pos_tgt_cap (3x) before the spillover tops him up.
    assert out.tshare["te2"] < base.tshare["te2"] * (Params().pos_tgt_cap + 1)


def test_vacated_targets_do_not_reach_the_quarterback_or_break_the_norm():
    out = _project(_without("wr1", "te1"))
    assert out.targets["qb1"] == 0.0
    assert out.tshare.sum() == pytest.approx(0.95, abs=0.005)
    assert (out.tshare <= np.maximum(_project(ROOM).tshare.reindex(out.index).fillna(0.0),
                                     Params().tshare_cap) + 1e-9).all()


def test_pos_tgt_keep_decides_how_much_stays_in_the_room():
    base = _project(ROOM)
    kept = _project(_without("wr1"), params=Params(pos_tgt_keep=1.0))
    shared = _project(_without("wr1"), params=Params(pos_tgt_keep=0.0))
    # Keeping all of it in the room gives the other receivers more and the tight end less.
    assert kept.tshare["wr2"] > shared.tshare["wr2"]
    assert kept.tshare["te1"] < shared.tshare["te1"]
    assert shared.tshare["te1"] > base.tshare["te1"]        # pure spillover still lifts everyone a little


# ---------------------------------------------------------------------------- Questionable starters

def test_a_questionable_starter_keeps_his_own_line_and_only_his_teammates_see_the_spillover():
    base = _project(ROOM)
    half = _project(ROOM, p_avail={"wr1": 0.5})
    gone = _project(_without("wr1"))
    # His own if-he-plays line is untouched: live.project_week multiplies it by p_avail afterwards.
    assert half.tshare["wr1"] == pytest.approx(base.tshare["wr1"], rel=1e-5)
    assert half.targets["wr1"] == pytest.approx(base.targets["wr1"], rel=1e-5)
    assert half.rec_yds["wr1"] == pytest.approx(base.rec_yds["wr1"], rel=1e-5)
    # The teammates get half the boost they would get if he were ruled out.
    for pid in ("wr2", "wr3"):
        assert base.tshare[pid] < half.tshare[pid] < gone.tshare[pid]
    assert half.p_play["wr1"] == pytest.approx(1.0)        # p_avail is not p_play


def test_a_questionable_backup_cannot_absorb_his_own_absence():
    out = _project(_without("rb1"), p_avail={"rb2": 0.5})
    plain = _project(_without("rb1"))
    assert out.cshare["rb2"] == pytest.approx(0.20, abs=0.002)      # no boost at all
    assert plain.cshare["rb2"] > 0.7


# ---------------------------------------------------------------------------- positional funnel

AVG = {"QB": 18.0, "RB": 20.0, "WR": 35.0, "TE": 8.0}
RUN_STOP = dict(AVG, RB=10.0, WR=45.0)      # same total allowed, funnelled away from the run
PASS_STOP = dict(AVG, RB=30.0, WR=25.0)
FUNNEL_WEEKS = range(1, 9)


def _funnel_world():
    """Six defenses over eight weeks: four league-average, one that stops the run, one that stops the pass.
    Every defense allows the same total fantasy points, so only the split between positions differs."""
    defs = {"DRUN": RUN_STOP, "DPASS": PASS_STOP, **{f"D{i}": AVG for i in range(4)}}
    pl, tm = [], []
    for d, mix in defs.items():
        for wk in list(FUNNEL_WEEKS) + [9]:
            gid = f"w{wk}_{d}"
            tm.append({"game_id": gid, "team": d, "season": 2026, "week": wk, "played": wk <= 8})
            if wk > 8:
                continue
            for pos, fp in mix.items():
                # Yardage only: fp = yards x 0.1, so the mix above is exactly the points allowed.
                pl.append({"player_id": f"{d}{wk}{pos}", "position": pos, "team": f"O_{d}", "opp": d,
                           "game_id": gid, "season": 2026, "week": wk, "pass_yds": 0.0, "pass_td": 0.0,
                           "pass_int": 0.0, "rush_yds": fp * 10 if pos in ("QB", "RB") else 0.0,
                           "rec_yds": 0.0 if pos in ("QB", "RB") else fp * 10, "rush_td": 0.0, "rec_td": 0.0,
                           "rec": 0.0})
    return pd.DataFrame(pl), pd.DataFrame(tm)


def test_the_funnel_reads_the_split_not_the_level_of_points_allowed():
    pl, tm = _funnel_world()
    d = M.defense_vs_position(pl, tm, Params()).set_index(["game_id", "opp"])
    run, pas, avg = d.loc[("w9_DRUN", "DRUN")], d.loc[("w9_DPASS", "DPASS")], d.loc[("w9_D0", "D0")]
    # Identical totals allowed -> identical overall factor, so nothing is double counted with Vegas.
    assert run.dvp_all == pytest.approx(pas.dvp_all, abs=1e-6)
    assert run.dvp_all == pytest.approx(avg.dvp_all, abs=1e-6)
    # ... but the split is read: the run-stopper is a pass funnel, and the other way round.
    assert run.dvp_RB < 1.0 < pas.dvp_RB
    assert run.dvp_WR > 1.0 > pas.dvp_WR
    assert avg.dvp_RB == pytest.approx(1.0, abs=1e-6) and avg.dvp_WR == pytest.approx(1.0, abs=1e-6)
    # Every factor stays inside the safe range.
    cols = [f"dvp_{c}" for c in ("QB", "RB", "WR", "TE")]
    assert (d[cols] >= M.FUNNEL_LO).all().all() and (d[cols] <= M.FUNNEL_HI).all().all()


def test_a_run_funnel_defense_lowers_the_rb_and_lifts_the_receivers():
    pl, tm = _funnel_world()
    dvp = M.defense_vs_position(pl, tm, Params())
    p = Params()
    games = [("w9_DRUN", "OR", "DRUN"), ("w9_DPASS", "OP", "DPASS")]
    pf = pd.concat([_pf(ROOM, team=t, opp=o, game_id=g) for g, t, o in games], ignore_index=True)
    out = predict_players(pf, _tp(games), dvp, _fitted(), p).set_index(["team", "player_id"])
    # Same Vegas total and the same share of the carries: only the matchup differs.
    assert out.implied[("OR", "rb1")] == out.implied[("OP", "rb1")]
    assert out.rush_att[("OR", "rb1")] == pytest.approx(out.rush_att[("OP", "rb1")], abs=1e-9)
    assert out.rush_yds[("OR", "rb1")] < out.rush_yds[("OP", "rb1")] * 0.96
    assert out.rush_td[("OR", "rb1")] < out.rush_td[("OP", "rb1")] * 0.96
    # The run-stopper is the softer matchup for the pass catchers.
    assert out.rec_yds[("OR", "wr1")] > out.rec_yds[("OP", "wr1")] * 1.04
    # def_weight keeps it an adjustment, not an override.
    assert out.rush_yds[("OR", "rb1")] > out.rush_yds[("OP", "rb1")] * 0.8


def test_def_weight_zero_turns_the_funnel_off():
    pl, tm = _funnel_world()
    dvp = M.defense_vs_position(pl, tm, Params())
    games = [("w9_DRUN", "OR", "DRUN"), ("w9_DPASS", "OP", "DPASS")]
    pf = pd.concat([_pf(ROOM, team=t, opp=o, game_id=g) for g, t, o in games], ignore_index=True)
    out = predict_players(pf, _tp(games), dvp, _fitted(), Params(def_weight=0.0)).set_index(["team", "player_id"])
    assert out.rush_yds[("OR", "rb1")] == pytest.approx(out.rush_yds[("OP", "rb1")], abs=1e-9)


# ---------------------------------------------------------------------------- p_play for promoted backups

USAGE = {   # (player_id, position, team, carries, targets) averaged over the four weeks of history
    "AAA": [("rb1", "RB", 18, 1), ("rb2", "RB", 5, 2), ("rb3", "RB", 2, 1), ("rb4", "RB", 0, 0),
            ("wr1", "WR", 0, 10), ("wr2", "WR", 0, 6), ("wr3", "WR", 0, 4), ("wr4", "WR", 0, 2),
            ("wr5", "WR", 0, 0), ("te1", "TE", 0, 6), ("te2", "TE", 0, 1)],
    "BBB": [("b_rb1", "RB", 20, 2), ("b_deep", "RB", 1, 0), ("b_wr1", "WR", 0, 12)],
}


def _usage_history():
    rows = []
    for team, room in USAGE.items():
        for wk in range(1, 5):
            for pid, pos, car, tgt in room:
                rows.append({"player_id": pid, "position": pos, "team": team, "season": 2026, "week": wk,
                             "game_id": f"w{wk}_{team}", "rush_att": float(car), "targets": float(tgt)})
    return pd.DataFrame(rows)


def _rooms(teams=("AAA", "BBB")):
    rows = [{"player_id": pid, "position": pos, "team": t} for t in teams for pid, pos, _, _ in USAGE[t]]
    return pd.DataFrame(rows)


def _lift(out_ids, *, p_play=0.5, rates=None):
    from ffproj import live as L
    pool = _rooms()
    sitting = pool[pool.player_id.isin(out_ids)]
    target = pool[~pool.player_id.isin(out_ids)].assign(p_play=p_play)
    lifted = L._lift_vacated_appearance(target, sitting, _usage_history(), 2026, 5,
                                        rates if rates is not None else pd.Series(dtype=float))
    return lifted.set_index("player_id").p_play


def test_the_backups_behind_a_ruled_out_starter_are_lifted_to_a_starter_s_appearance_rate():
    from ffproj.live import LIFT_FLOOR
    p = _lift(["rb1", "wr1", "te1"])
    assert p["rb2"] == LIFT_FLOOR and p["rb3"] == LIFT_FLOOR          # top two backs
    assert p["wr2"] == p["wr3"] == p["wr4"] == LIFT_FLOOR             # top three receivers
    assert p["te2"] == LIFT_FLOOR                                     # the only other tight end
    # Deeper than that, a 50% appearance rate is still the right prior.
    assert p["rb4"] == 0.5 and p["wr5"] == 0.5
    # The other team had nobody ruled out.
    assert p["b_rb1"] == 0.5 and p["b_wr1"] == 0.5


def test_a_ruled_out_deep_back_does_not_promote_anyone():
    p = _lift(["b_deep"])
    assert p["b_rb1"] == 0.5 and p["b_wr1"] == 0.5
    assert (p == 0.5).all()


def test_the_lift_is_a_floor_and_never_lowers_a_regular_starter():
    p = _lift(["rb1"], p_play=1.0)
    assert p["rb2"] == 1.0 and p["rb3"] == 1.0


def test_only_the_vacated_position_room_is_lifted():
    p = _lift(["rb1"])
    assert p["rb2"] > 0.5 and p["wr2"] == 0.5 and p["te2"] == 0.5


def test_recent_usage_sees_only_earlier_games():
    from ffproj.live import recent_usage
    hist = _usage_history()
    u = recent_usage(hist, 2026, 5)
    assert u.cshare["rb1"] == pytest.approx(18 / 25)
    assert u.tshare["wr1"] == pytest.approx(10 / 33)
    assert recent_usage(hist, 2026, 1).empty                 # week 1: no history to read
    # A week that has already been played is not allowed to count itself.
    assert recent_usage(hist[hist.week < 4], 2026, 5).cshare["rb1"] == pytest.approx(18 / 25)


# ---------------------------------------------------------------------------- the learned positional norms

PLAYER_STATS = ["pass_att", "pass_cmp", "pass_yds", "pass_td", "pass_int", "sacks", "rush_att", "rush_yds",
                "rush_td", "targets", "rec", "rec_yds", "rec_td", "fum_lost", "fg_att", "fg_made",
                "fg_made_0_39", "fg_made_40_49", "fg_made_50p", "pat_att", "pat_made"]
TEAM_STATS = {"team_db": 37.0, "team_att": ATT, "team_sacks": 2.0, "team_car": CAR, "team_fga": 2.0,
              "team_fgm": 1.7, "team_pata": 2.0, "team_patm": 2.0, "def_sacks": 2.0, "def_interceptions": 0.8,
              "fumble_recovery_opp": 0.5, "def_tds": 0.1, "special_teams_tds": 0.05, "def_safeties": 0.02,
              "passing_interceptions": 0.8, "team_fum_lost": 0.6}


def _tiny_history(seasons=(2024, 2025), weeks=range(1, 6)):
    """Four teams who all run the ROOM shares every week, so the league splits are known exactly."""
    teams, players = [], []
    for s in seasons:
        for wk in weeks:
            total, margin = 42.0 + wk, -1.0
            for home, away in (("AAA", "BBB"), ("CCC", "DDD")):
                gid = f"{s}_{wk}_{home}"
                for t, o in ((home, away), (away, home)):
                    teams.append(dict(TEAM_STATS, game_id=gid, team=t, opp=o, season=s, week=wk, played=True,
                                      qb_id=f"{t}_qb1", total_line=total, margin_line=margin,
                                      implied=total / 2 + margin / 2, opp_implied=total / 2 - margin / 2,
                                      pts=total / 2 + margin / 2, opp_pts=total / 2 - margin / 2))
                    for pid, pos, tsh, csh in ROOM + [("k1", "K", 0.0, 0.0)]:
                        tg, ra, pa = ATT * tsh, CAR * csh, ATT * 0.97 * (pos == "QB")
                        players.append(dict(
                            {c: 0.0 for c in PLAYER_STATS}, player_id=f"{t}_{pid}", name=f"{t}_{pid}",
                            position=pos, team=t, opp=o, game_id=gid, season=s, week=wk, targets=tg,
                            rec=tg * 0.65, rec_yds=tg * 8.0, rec_td=tg * 0.05, rush_att=ra, rush_yds=ra * 4.3,
                            rush_td=ra * 0.03, pass_att=pa, pass_cmp=pa * 0.65, pass_yds=pa * 7.2,
                            pass_td=pa * 0.045, pass_int=pa * 0.025,
                            **({"fg_att": 2.0, "fg_made": 1.7, "fg_made_0_39": 1.2, "fg_made_40_49": 0.3,
                                "fg_made_50p": 0.2, "pat_att": 2.0, "pat_made": 2.0} if pos == "K" else {})))
    return pd.DataFrame(players), pd.DataFrame(teams)


def test_fit_learns_how_the_targets_split_between_the_position_rooms():
    from ffproj.model import Engine
    players, teams = _tiny_history()
    f = Engine(players, teams, Params()).fit(train_end=2024)
    assert f.league["tgt_per_att"] == pytest.approx(0.95)
    assert f.league["car_cover"] == pytest.approx(1.0)
    norms = f.league["pos_tshare"]
    assert set(norms) == {"WR", "TE", "RB"}
    assert norms["WR"] == pytest.approx(0.58) and norms["TE"] == pytest.approx(0.22)
    assert norms["RB"] == pytest.approx(0.15)
    assert sum(norms.values()) == pytest.approx(f.league["tgt_per_att"])


def test_a_fitted_without_the_positional_norms_falls_back_to_the_defaults():
    # Artifacts written before pos_tshare existed must still project.
    f = _fitted()
    f.league.pop("pos_tshare")
    out = predict_players(_pf(_without("wr1")), _tp(), None, f, Params()).set_index("player_id")
    assert out.tshare["wr2"] > _project(ROOM).tshare["wr2"] * 1.5
