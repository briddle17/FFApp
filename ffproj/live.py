"""Weekly projections for an upcoming (or in-progress) week using the validated engine."""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from .config import ARTIFACT_DIR
from . import injuries
from .data import POS_MAP, RELOCATED, load_injuries, load_roster_weekly
from .model import Engine, Params, actual_dst
from .scoring import Scoring, fantasy_points
from .variance import VarianceModel

OUT_STATUSES = {"Out", "Doubtful", "IR", "Inactive"}
# nflverse weekly roster status -> label shown in the app ("" = active, use the injury report)
ROSTER_STATUS = {"ACT": "", "RES": "IR", "INA": "Inactive"}
STAT_COLS = ["pass_att", "pass_cmp", "pass_yds", "pass_td", "pass_int", "sacks", "rush_att", "rush_yds", "rush_td",
             "targets", "rec", "rec_yds", "rec_td", "fum_lost", "pass_2pt", "rush_2pt", "rec_2pt", "fg_att",
             "fg_made", "fg_made_0_39", "fg_made_40_49", "fg_made_50p", "pat_att", "pat_made"]


def load_params() -> Params:
    path = ARTIFACT_DIR / "params.json"
    return Params(**json.loads(path.read_text())) if path.exists() else Params()


def load_variance() -> VarianceModel | None:
    path = ARTIFACT_DIR / "variance.json"
    return VarianceModel.from_dict(json.loads(path.read_text())) if path.exists() else None


def week_slate(teams: pd.DataFrame, season: int, week: int) -> pd.DataFrame:
    return teams[(teams.season == season) & (teams.week == week)][
        ["game_id", "team", "opp", "played", "gameday", "implied", "total_line", "margin_line"]]


def player_pool(season: int, week: int, players: pd.DataFrame, asof: int | None = None,
                out_through: dict[str, int] | None = None, live: dict[str, str] | None = None) -> pd.DataFrame:
    """Every active offensive player and their current team, with injury designations for `week`.

    `asof`: the latest week whose rosters / injury reports are known (default `week`). Projecting a later week
    keeps roster statuses (IR) as of `asof` but has no injury report, exactly as live projections of future
    weeks do. `out_through` (future weeks, from ffproj.injuries): {player_id: last week he is more likely out
    than not}. Those players sit through that week (their volume goes to teammates) and are projected healthy
    after it, instead of "IR = out for the season, Out = back next week". `live` (this week, from
    injuries.Availability.live_status): {player_id: status} from the live injury feeds, which outranks the
    nflverse report (it only carries the official practice-report designations, not game-day inactives).
    With `live` set (this week), Questionable players also get `p_avail`: their chance to play from history."""
    asof = week if asof is None else min(asof, week)
    ros = load_roster_weekly(season)
    if len(ros):
        ros = ros[ros.week <= asof].sort_values("week").groupby("gsis_id").tail(1)
        ros = ros[ros.status.isin(list(ROSTER_STATUS)) & ros.gsis_id.notna()].copy()
        ros["team"] = ros.team.replace(RELOCATED)
        # INA marks a single game's inactives; carried forward from an earlier week it means nothing.
        ros.loc[(ros.status == "INA") & (ros.week != week), "status"] = "ACT"
        ros["position"] = ros.position.replace(POS_MAP)
        ros = ros[ros.position.isin(["QB", "RB", "WR", "TE", "K"])]
        pool = ros.rename(columns={"gsis_id": "player_id", "full_name": "name"})[
            ["player_id", "name", "position", "team", "headshot_url", "espn_id", "sleeper_id", "status"]]
    else:  # offseason / no roster file yet: last known team from stats
        last = players.sort_values(["season", "week"]).groupby("player_id").tail(1)
        pool = last[last.season >= season - 1][["player_id", "name", "position", "team", "headshot_url"]]
        pool["espn_id"] = pool["sleeper_id"] = np.nan
        pool["status"] = "ACT"
    inj = load_injuries(season)
    pool["injury"] = ""
    pool["practice"] = None
    if len(inj):
        kind = inj.season_type if "season_type" in inj else inj.game_type  # older files lack season_type
        wk = inj[(inj.week == week) & (inj.week <= asof) & (kind == "REG")]
        status = wk.drop_duplicates("gsis_id", keep="last").set_index("gsis_id").report_status
        pool["injury"] = pool.player_id.map(status).fillna("")
        last = wk.drop_duplicates("gsis_id", keep="last").set_index("gsis_id").practice_status
        pool["practice"] = pool.player_id.map(last).map(injuries.practice_short)
    if live and week == asof:
        pool["injury"] = pool.player_id.map(live).fillna(pool.injury)
    # Roster status (IR, inactive) outranks the weekly report.
    pool["injury"] = pool.status.map(ROSTER_STATUS).replace("", np.nan).fillna(pool.injury)
    # Chance to play for Questionable players (injuries.play_prob). Only the live week (`live` is passed): past
    # weeks keep their old numbers, and with no fitted model the column is all 1.
    pool["p_avail"] = 1.0
    if live is not None and week == asof:
        model = injuries.load_play_model()
        q = pool.injury == "Questionable"
        if model and q.any():
            pp = [injuries.play_prob("Questionable", pr, po, model) for pr, po in zip(pool.practice[q], pool.position[q])]
            pool.loc[q, "p_avail"] = pd.Series(pp, index=pool.index[q]).astype(float).fillna(1.0).clip(0.05, 1.0)
    if out_through:
        last = pool.player_id.map(out_through)
        timed = last.notna()
        pool.loc[timed & (week <= last), "injury"] = "Out"
        pool.loc[timed & (week > last) & pool.injury.isin(list(OUT_STATUSES)), "injury"] = ""
    pool.loc[pool.injury.isin(list(OUT_STATUSES)), "p_avail"] = 1.0   # ruled out: handled as out, not as a discount
    return pool.drop(columns="status").drop_duplicates("player_id").reset_index(drop=True)


APPEAR_GAMES = 4        # recent eligible games used for the appearance rate
APPEAR_DEFAULT = 0.5    # players with no eligible games yet (e.g. week-1 rookies, call-ups)


def appearance_rates(season: int, week: int, players: pd.DataFrame, teams: pd.DataFrame) -> pd.Series:
    """P(player records a stat line), from his last few games while on an active roster.

    This mirrors the backtest population (players with a stat line in that game). Weeks on IR/reserve and
    team byes are not counted against a player, so a starter back from injury is not penalised; healthy
    scratches and deep depth players get low rates.
    """
    ros = pd.concat([load_roster_weekly(s) for s in (season - 1, season)], ignore_index=True)
    if ros.empty:
        return pd.Series(dtype=float)
    ros = ros[(ros.status == "ACT") & ros.gsis_id.notna()][["season", "week", "team", "gsis_id"]]
    ros = ros[(ros.season < season) | (ros.week < week)]
    ros["team"] = ros.team.replace(RELOCATED)
    played = teams[teams.played][["season", "week", "team"]]
    elig = ros.merge(played, on=["season", "week", "team"]).drop_duplicates(["gsis_id", "season", "week"])
    seen = players[["player_id", "season", "week"]].drop_duplicates().assign(appeared=1.0)
    elig = elig.merge(seen, left_on=["gsis_id", "season", "week"], right_on=["player_id", "season", "week"],
                      how="left")
    elig["appeared"] = elig.appeared.fillna(0.0)
    recent = elig.sort_values(["season", "week"]).groupby("gsis_id").tail(APPEAR_GAMES)
    g = recent.groupby("gsis_id").appeared.agg(["sum", "count"])
    # One eligible game is too little evidence to call a healthy call-up a 0% or 100%: pull it to the default.
    thin = g["count"] < 2
    rate = g["sum"] / g["count"]
    rate[thin] = (g["sum"][thin] + APPEAR_DEFAULT) / (g["count"][thin] + 1)
    return rate


USAGE_GAMES = 4                                 # recent games used to judge who had a real role
LIFT_SLOTS = {"RB": 2, "WR": 3, "TE": 1}        # how far down each room a vacated job is felt
LIFT_FLOOR = 0.95                               # a promoted backup suits up like a starter
# What counts as a starter whose absence opens a job: share of the team's carries / targets, or a raw per-game
# count for a back-up-heavy offence whose shares are all small.
STARTER_USAGE = {"RB": ("cshare", "rush_att", 0.15, 5.0), "WR": ("tshare", "targets", 0.12, 3.0),
                 "TE": ("tshare", "targets", 0.12, 3.0)}


def recent_usage(players: pd.DataFrame, season: int, week: int, games: int = USAGE_GAMES) -> pd.DataFrame:
    """Each player's average share of his team's carries and targets over his last few games, using only games
    strictly before (`season`, `week`). Indexed by player_id, with the raw per-game counts alongside."""
    h = players[(players.season < season) | ((players.season == season) & (players.week < week))]
    cols = ["cshare", "tshare", "rush_att", "targets"]
    if h.empty:
        return pd.DataFrame(columns=cols, dtype=float)
    tm = h.groupby(["game_id", "team"])[["rush_att", "targets"]].transform("sum")
    h = h.assign(cshare=(h.rush_att / tm.rush_att.replace(0, np.nan)).fillna(0.0),
                 tshare=(h.targets / tm.targets.replace(0, np.nan)).fillna(0.0))
    recent = h.sort_values(["season", "week"]).groupby("player_id").tail(games)
    return recent.groupby("player_id")[cols].mean()


def _lift_vacated_appearance(target: pd.DataFrame, sitting: pd.DataFrame, players: pd.DataFrame, season: int,
                             week: int, rates: pd.Series) -> pd.DataFrame:
    """Raise `p_play` for the backups stepping into a room a real starter has vacated.

    An appearance rate from the last four games is the right prior for a rotational body, and the wrong one for
    that same body the week the man in front of him is ruled out: he is now playing every snap. Only the top of
    the remaining depth chart is lifted (RB2, the next three receivers, the second tight end); deep bench
    players keep their own rate.
    """
    if target.empty or sitting.empty:
        return target
    use = recent_usage(players, season, week)
    if use.empty:
        return target
    rooms = set()
    for pid, team, pos in zip(sitting.player_id, sitting.team, sitting.position):
        if pos not in STARTER_USAGE or pid not in use.index:
            continue
        share_col, count_col, lo_share, lo_count = STARTER_USAGE[pos]
        u = use.loc[pid]
        if u[share_col] >= lo_share or u[count_col] >= lo_count:
            rooms.add((team, pos))
    out = target.copy()
    for team, pos in sorted(rooms):
        room = out[(out.team == team) & (out.position == pos)]
        if room.empty:
            continue
        share_col = STARTER_USAGE[pos][0]
        room = room.assign(_use=room.player_id.map(use[share_col]).fillna(0.0),
                           _app=room.player_id.map(rates).fillna(APPEAR_DEFAULT))
        top = room.sort_values(["_use", "_app", "player_id"], ascending=[False, False, True])
        top = top.head(LIFT_SLOTS[pos]).index
        out.loc[top, "p_play"] = out.loc[top, "p_play"].clip(lower=LIFT_FLOOR)
    return out


QB_RECENT_GAMES = 6   # team games looked back on to find who has been taking the snaps
INJURED = {"Out", "Doubtful", "IR"}


def _injured_weeks(season: int) -> set[tuple[str, int]]:
    """(player_id, week) pairs this season where the player was on the injury report as Out/Doubtful or on
    injured reserve: games he missed because he was hurt, not because he was benched."""
    out = set()
    inj = load_injuries(season)
    if len(inj):
        x = inj[inj.report_status.isin(INJURED)]
        out |= set(zip(x.gsis_id, x.week.astype(int)))
    ros = load_roster_weekly(season)
    if len(ros):
        x = ros[ros.status.isin(["RES", "INA"])]
        out |= set(zip(x.gsis_id, x.week.astype(int)))
    return out


def assign_starting_qbs(teams: pd.DataFrame, players: pd.DataFrame, target: pd.DataFrame, season: int,
                        week: int, injured: set[tuple[str, int]] | None = None) -> pd.DataFrame:
    """Who starts at QB in each game being projected.

    The engine gives the listed starter (the schedule's qb_id) a starter's passing share and every other QB a
    mop-up share, so the listing must name someone who will actually play. nflverse keeps listing an injured
    starter until kickoff and leaves future games blank. For each pending game, among the team's active QBs
    (in `target`: not ruled out, not on IR):
      1. the listed starter, if active;
      2. the incumbent: the active QB with the most starts for the team this season. If someone else started
         the team's last game, the incumbent gets the job back only if every game he missed since his last
         start was an injury (Out/Doubtful/IR); if he was healthy and not starting, he was benched and the
         last game's starter keeps it;
      3. no starts this season: the active QB with the most pass attempts for the team over its last
         QB_RECENT_GAMES games (then this season, then career).
    Teams with no active QB are left as they are."""
    games = set(target.game_id)
    m = (teams.season == season) & (teams.week == week) & teams.game_id.isin(games)
    if not m.any():
        return teams
    injured = _injured_weeks(season) if injured is None else injured
    active = target[target.position == "QB"].groupby("team").player_id.apply(set).to_dict()
    qbs = players[(players.position == "QB") & players.pass_att.notna()]
    # Who actually started each played game: the QB with the most pass attempts in the box score. The
    # schedule's qb_id is the pre-game listing and can be wrong for weeks (it named the backup for five games
    # one starter played in full); it is only the fallback for games whose stats are not in yet.
    # This season and last cover every look-back below (career attempts come from `qbs`).
    played = teams[teams.played & (teams.season >= season - 1)].sort_values(["season", "week"])
    box = qbs[(qbs.season >= season - 1) & qbs.game_id.isin(played.game_id)].sort_values("pass_att", ascending=False).drop_duplicates(
        ["game_id", "team"]).set_index(["game_id", "team"]).player_id
    played = played.assign(qb_id=[box.get((g, t), q) for g, t, q in zip(played.game_id, played.team, played.qb_id)])
    played = played[played.qb_id.notna()]
    by_team = dict(tuple(played[played.season == season].groupby("team")))
    empty = played.iloc[:0]
    col = teams.columns.get_loc("qb_id")
    out = teams.copy()
    for i in np.where(m.to_numpy())[0]:
        team, listed = out.iat[i, out.columns.get_loc("team")], out.iat[i, col]
        cands = active.get(team, set())
        if not cands or (isinstance(listed, str) and listed in cands):
            continue
        tg = by_team.get(team, empty)
        starts = tg[tg.qb_id.isin(cands)].qb_id.value_counts()
        last = tg.qb_id.iloc[-1] if len(tg) else None
        pick = None
        if len(starts):
            top = starts.index[0]
            pick = top
            if last in cands and last != top:
                last_start = tg[tg.qb_id == top].week.max()
                missed = tg[tg.week > last_start].week
                hurt = all((top, int(w)) in injured for w in missed)
                pick = top if hurt else last
        if pick is None:
            recent = played[played.team == team].game_id.tail(QB_RECENT_GAMES)
            mine = qbs[qbs.player_id.isin(cands)]
            score = pd.DataFrame({
                "recent": mine[mine.game_id.isin(recent) & (mine.team == team)].groupby("player_id").pass_att.sum(),
                "season": mine[(mine.season == season) & (mine.team == team)].groupby("player_id").pass_att.sum(),
                "career": mine.groupby("player_id").pass_att.sum()}).reindex(sorted(cands)).fillna(0.0)
            pick = score.sort_values(["recent", "season", "career"], ascending=False).index[0]
        out.iat[i, col] = pick
    return out


def flip_qbs(teams: pd.DataFrame, players: pd.DataFrame, target: pd.DataFrame, sitting: pd.DataFrame,
             rates: pd.Series, season: int, week: int, injured: set[tuple[str, int]]):
    """Target rows for the same games with each team's QB situation flipped, and each team's primary QB.

    The primary QB (qb1) is who would start with everyone healthy: assign_starting_qbs over all the team's
    QBs, injured ones included. If he starts in `target`, the alternate removes him so the next QB up starts;
    if he is sitting hurt, the alternate puts him back. Teams with nobody to flip to are left out.
    Returns (alternate target, {team: (qb1, qb1 starts in `target`)})."""
    cols = ["player_id", "name", "position", "team", "opp", "game_id"]
    hurt = sitting.loc[sitting.position == "QB", cols]
    games = set(target.game_id)
    week_rows = (teams.season == season) & (teams.week == week) & teams.game_id.isin(games)

    def starters(t):
        a = assign_starting_qbs(teams, players, t, season, week, injured)[week_rows]
        return dict(zip(a.team, a.qb_id))

    base = starters(target)
    primary = starters(pd.concat([target[cols], hurt], ignore_index=True))
    drop, add, info = set(), [], {}
    for team, q in primary.items():
        if not isinstance(q, str):
            continue
        if base.get(team) == q:
            if ((target.team == team) & (target.position == "QB") & (target.player_id != q)).any():
                drop.add(q)
                info[team] = (q, True)
        elif (hurt.player_id == q).any():
            add.append(hurt[hurt.player_id == q])
            info[team] = (q, False)
    alt = target[~target.player_id.isin(drop)]
    if add:
        new = pd.concat(add, ignore_index=True).assign(season=season, week=week)
        new["p_play"] = new.player_id.map(rates).fillna(APPEAR_DEFAULT)
        for c in STAT_COLS:
            new[c] = np.nan
        alt = pd.concat([alt, new], ignore_index=True)
    return alt, info


def project_week(players: pd.DataFrame, teams: pd.DataFrame, season: int, week: int, scoring: Scoring,
                 params: Params | None = None, vm: VarianceModel | None = None,
                 asof: int | None = None, out_through: dict[str, int] | None = None,
                 live: dict[str, str] | None = None) -> pd.DataFrame:
    """Projections (and P10/P50/P90 outcomes) for every player in `season`/`week`.

    `proj` is always the pre-game projection (for finished games it is rebuilt from games before this one,
    exactly as in the backtest). Finished games also carry `actual` and `locked=True`, so league matchups
    mid-week only simulate what is still uncertain. `asof`: see `player_pool` (rest-of-season backtests).
    """
    params = params or load_params()
    vm = vm or load_variance()
    slate = week_slate(teams, season, week)
    pool = player_pool(season, week, players, asof, out_through, live)
    rows = pool.merge(slate[["game_id", "team", "opp", "played"]], on="team", how="left")
    bye = rows[rows.game_id.isna()]
    # A game is "done" only once both the score and the player stat lines are published; the schedule can
    # flip to final before the stats file updates. A game with stats is never re-projected from target rows
    # (its stat rows already carry the pre-game projection), which also prevents duplicate rows.
    has_stats = set(players.game_id[(players.season == season) & (players.week == week)])
    done_games = slate[slate.played & slate.game_id.isin(has_stats)].game_id
    pending = rows[rows.game_id.notna() & ~rows.game_id.isin(has_stats)]
    # Players who will not play are kept out of the engine entirely, so their volume is redistributed
    # to teammates (as in the backtest) instead of being projected and then thrown away.
    sitting = pending[pending.injury.isin(OUT_STATUSES)]
    pending = pending[~pending.injury.isin(OUT_STATUSES)]
    target = pending[["player_id", "name", "position", "team", "opp", "game_id"]].assign(season=season, week=week)
    # A Questionable player takes his usual share in the engine but only counts `p_avail` of the time toward the
    # team's totals, so the slice of his role that his absence would free up reaches his teammates.
    target["p_avail"] = pending.p_avail.fillna(1.0)
    rates = appearance_rates(season, week, players, teams)
    target["p_play"] = target.player_id.map(rates).fillna(APPEAR_DEFAULT)
    target = _lift_vacated_appearance(target, sitting, players, season, week, rates)
    for c in STAT_COLS:
        target[c] = np.nan

    injured = _injured_weeks(season)
    teams0 = teams
    teams = assign_starting_qbs(teams0, players, target, season, week, injured)
    eng = Engine(players, teams, params, target_rows=target)
    # Only games strictly before this week: fitting on `season` as a whole would let a past week's
    # "pre-game" projection learn league rates and volume coefficients from the weeks that followed it.
    f = eng.fit(train_end=season, before_week=week)
    # Whole week: target rows for pending games plus the already-played rows of finished games, whose
    # features only use earlier games, so their projection is the honest pre-game number.
    in_week = lambda d: (d.season == season) & (d.week == week)  # noqa: E731
    pred = eng.predict(f, mask_players=in_week, mask_teams=in_week)
    pred["proj"] = fantasy_points(pred, scoring, expected=True)

    # The same games with each team's QB situation flipped (primary QB out, or back from injury), for the
    # season sim: a simulated week where the primary QB's availability differs uses these numbers.
    alt_target, qb1 = flip_qbs(teams0, players, target, sitting, rates, season, week, injured)
    alt = pd.DataFrame(columns=["player_id", "game_id", "proj_alt"])
    if qb1:
        eng2 = Engine(players, assign_starting_qbs(teams0, players, alt_target, season, week, injured), params,
                      target_rows=alt_target)
        p2 = eng2.predict(eng2.fit(train_end=season, before_week=week), mask_players=in_week, mask_teams=in_week)
        p2 = p2[p2.game_id.isin(set(alt_target.game_id)) & p2.team.isin(set(qb1))]
        alt = p2[["player_id", "game_id"]].assign(proj_alt=fantasy_points(p2, scoring, expected=True))

    # Finished games this week: actual results alongside the projection.
    act = players[players.game_id.isin(done_games)].copy()
    act["actual"] = fantasy_points(act, scoring)
    act_d = actual_dst(eng.tf[eng.tf.game_id.isin(done_games)])
    act_d["actual"] = fantasy_points(act_d, scoring)
    actuals = pd.concat([act[["player_id", "game_id", "actual"]], act_d[["player_id", "game_id", "actual"]]])
    pred = pred.merge(actuals, on=["player_id", "game_id"], how="left")
    pred["locked"] = pred.game_id.isin(done_games)

    out = pred
    out = out.merge(pool[["player_id", "injury", "headshot_url", "espn_id", "sleeper_id", "p_avail"]].rename(
        columns={"headshot_url": "headshot"}), on="player_id", how="left")
    out["injury"] = out.injury.fillna("")
    out_mask = out.injury.isin(OUT_STATUSES) & ~out.locked
    out.loc[out_mask, "proj"] = 0.0
    # Questionable: expected points = P(plays) x points if he plays. `full` keeps the if-he-plays number for the
    # range below. (He keeps his own full share in the engine; only his teammates see the part he may vacate.)
    out["p_avail"] = out.p_avail.fillna(1.0).where(~out.locked & ~out_mask, 1.0)
    out["proj_full"] = out.proj
    out.loc[out.p_avail < 1, "proj"] = out.proj * out.p_avail
    byes = bye[["player_id", "name", "position", "team"]].assign(proj=0.0, locked=True, injury="BYE",
                                                                 season=season, week=week)
    sits = sitting[["player_id", "name", "position", "team", "opp", "game_id", "injury"]].assign(
        proj=0.0, locked=True, season=season, week=week)
    # Pool players whose game is final but who did not play (IR, inactive, DNP) scored zero, and D/ST on a
    # bye: keep them so rosters join to a locked 0 instead of "not found".
    gone = rows[rows.game_id.isin(done_games) & ~rows.player_id.isin(act.player_id)]
    gone = gone[["player_id", "name", "position", "team", "opp", "game_id", "injury"]].assign(
        injury=gone.injury.replace("", "DNP"), proj=0.0, actual=0.0, locked=True, season=season, week=week)
    bye_d = pd.DataFrame({"team": pd.Series(sorted(set(teams[teams.season == season].team) - set(slate.team)),
                                            dtype=object)})  # typed so weeks with no byes don't break
    bye_d = bye_d.assign(player_id="DST_" + bye_d.team, name=bye_d.team + " D/ST", position="DST", proj=0.0,
                         locked=True, injury="BYE", season=season, week=week)
    out = pd.concat([out, byes, sits, gone, bye_d], ignore_index=True)
    out = out.merge(slate[["team", "implied", "total_line"]].rename(
        columns={"implied": "team_implied", "total_line": "game_total"}), on="team", how="left")
    # Flipped teams: every pending skill player gets the alternate number (0 if he is not in it, e.g. the
    # primary QB removed); everyone else's alternate is his projection.
    out = out.merge(alt, on=["player_id", "game_id"], how="left")
    flip = out.team.isin(set(qb1)) & out.game_id.isin(set(alt_target.game_id)) & (out.position != "DST")
    out["p_avail"] = out.p_avail.fillna(1.0)
    disc = (out.p_avail < 1).to_numpy()
    out["proj_alt"] = np.where(flip, out.proj_alt.astype(float).fillna(0.0), out.proj).astype(float).round(2)
    out.loc[disc & flip.to_numpy(), "proj_alt"] = (out.proj_alt * out.p_avail)[disc & flip.to_numpy()]
    out["qb1"] = np.where(flip, out.team.map({t: q for t, (q, _) in qb1.items()}), None)
    out["qb1_starts"] = np.where(flip, out.team.map({t: s for t, (_, s) in qb1.items()}), True).astype(bool)

    # The if-he-plays projection stays on the frame: `variance.simulate` needs it to condition a Questionable
    # player's draw, and rebuilding it there as proj / p_avail blows up at a 5% chance to play.
    out["proj_full"] = out.proj_full.fillna(out.proj)
    if vm is not None:
        pos = out.position.to_numpy()
        vol = vm.vol_features(out)  # player spread features; rows without them get the positional spread
        for q, name in [(0.1, "p10"), (0.5, "p50"), (0.9, "p90")]:
            out[name] = vm.quantile(out.proj, pos, q, vol)
            # A Questionable player's range is a mixture: a (1 - p) chance of 0, else his if-he-plays outcome.
            for i in np.where(disc)[0]:
                p_ = float(out.p_avail.iat[i])
                out.iat[i, out.columns.get_loc(name)] = 0.0 if q <= 1 - p_ else float(
                    vm.quantile(out.proj_full.iloc[[i]], pos[[i]], (q - (1 - p_)) / p_,
                                None if vol is None else vol[[i]])[0])
        # Finished games keep their pre-game range (useful to see a boom/bust); only certain zeros collapse.
        zero = out.proj.to_numpy() <= 0
        for name in ("p10", "p50", "p90"):
            out.loc[zero, name] = 0.0
    out["proj_full"] = out.proj_full.round(2)
    out["proj"] = out.proj.round(2)
    out["actual"] = out.actual.round(2)
    out["low_data"] = out.n_prior.fillna(0) < 3
    return out.sort_values("proj", ascending=False).reset_index(drop=True)
