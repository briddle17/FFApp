"""Football endpoints, mounted at /api/nfl."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from ffproj import (changes as changes_mod, drops, duel as duel_mod, faab as faab_mod, history, injuries, journal,
                    market, optimizer, playoffs, receipts as receipts_mod, ros, season as season_mod, settings,
                    streaming as streaming_mod, team_needs, today as today_mod, trade_finder, trades,
                    usage as usage_mod, values as values_mod)
from ffproj.simcore import Scorer
from ffproj.config import ARTIFACT_DIR, HOLDOUT_SEASONS, ROOT
from ffproj.data import load_games, load_injuries, load_player_ids, load_roster_weekly
from ffproj.leagues import espn, sleeper
from ffproj.leagues.base import id_map
from ffproj.matchups import league_matchups, lineup_frame
from ffproj.scoring import fantasy_points
from ffproj.sports import SPORTS
from ffproj.variance import matchup
from ffproj.waivers import evaluate

from .. import state

router = APIRouter(prefix="/api/nfl")
SPORT = SPORTS["nfl"]

PLAYER_COLS = ["player_id", "name", "position", "team", "opp", "game_id", "headshot", "proj", "model_proj", "expert_rank", "actual", "p10",
               "p50", "p90", "locked", "injury", "p_play", "team_implied", "game_total", "low_data", "pass_att",
               "pass_cmp", "pass_yds", "pass_td", "pass_int", "rush_att", "rush_yds", "rush_td", "targets", "rec",
               "rec_yds", "rec_td", "fg_made", "pat_made", "dst_sacks", "dst_int", "dst_fum_rec", "points_allowed",
               "tshare", "cshare", "qshare"]
LINEUP_COLS = ["slot", "player_id", "name", "position", "team", "opp", "proj", "actual", "p10", "p90", "injury",
               "locked", "matched"]


def _when(season: int | None, week: int | None) -> tuple[int, int]:
    cur = SPORT.current()
    return int(season or cur["season"]), int(week or cur["week"])


def _injury_blocks(season: int, week: int) -> tuple[dict, str | None]:
    """({player_id: injury block}, when the ESPN feed was last fetched) for the current week; empty for any other
    week (the practice reports and ESPN's notes only describe now). Built from the filtered ESPN feed and the
    nflverse report (injuries.player_blocks); a feed outage leaves the nflverse part."""
    if week != SPORT.current()["week"]:
        return {}, None

    def build():
        try:
            feed = injuries.parse_feed(injuries.fetch_feed(), load_player_ids())
        except Exception:
            feed = pd.DataFrame()
        inj = load_injuries(season)
        if len(inj):
            kind = inj.season_type if "season_type" in inj else inj.game_type
            inj = inj[(inj.week == week) & (kind == "REG")]
        pool = state.pool(season, week)
        pids = set(inj.gsis_id) if len(inj) else set()
        if len(feed) and "player_id" in feed:
            pids |= set(feed.player_id.dropna())
        blocks = injuries.player_blocks(pids, season, week, feed, inj, position=dict(zip(pool.player_id, pool.position)))
        return blocks, injuries.feed_updated_at()
    return state.cached(("injury_blocks", season, week), injuries.FEED_TTL, build)


def _with_injury(rows: list[dict], season: int, week: int) -> list[dict]:
    """Player rows plus `injury_info` (status_label, detail, body_part, return_date, news, news_time, practice,
    p_play, source) or None. Additive: the existing `injury` label stays as it was."""
    blocks, _ = _injury_blocks(season, week)
    for r in rows:
        r["injury_info"] = blocks.get(r.get("player_id"))
    return rows


def _entry(key: str) -> dict:
    for x in settings.load()["leagues"]:
        if settings.league_key(x) == key:
            if x.get("sport", "nfl") != "nfl":
                raise HTTPException(404, f"league {key} is not a football league")
            return x
    raise HTTPException(404, f"league {key} is not saved")


def _league(key: str, season: int, week: int, ttl: float = 600):
    """The synced league. `ttl`: how old a cached copy may be (lineup alerts want a fresh lineup)."""
    e = _entry(key)

    def load():
        pool = state.pool(season, week)
        if e["platform"] == "sleeper":
            return sleeper.load_league(e["league_id"], week, pool)
        return espn.load_league(e["league_id"], season, week, e.get("espn_s2"), e.get("swid"), pool)
    try:
        return state.cached(("league", key, season, week), ttl, load)
    except PermissionError as err:
        raise HTTPException(403, str(err))
    except Exception as err:  # platform API failure: surface it, don't 500 with a trace
        raise HTTPException(502, f"could not sync {e.get('name', key)}: {err}")


def _proj(season: int, week: int, scoring: str | None, league: str | None) -> tuple[pd.DataFrame, str]:
    lg = _league(league, season, week) if league else None
    sc = state.scoring_from(scoring, lg)
    return state.projections(season, week, sc), (lg.name if lg else sc.name)


def _hist(a: np.ndarray, b: np.ndarray, bins: int = 40) -> dict:
    lo, hi = np.percentile(np.concatenate([a, b]), [0.5, 99.5])
    edges = np.linspace(lo, hi, bins + 1)
    return {"edges": edges.round(2).tolist(), "a": np.histogram(a, edges)[0].tolist(),
            "b": np.histogram(b, edges)[0].tolist()}


def _side(team, lineup: pd.DataFrame, mean: float, pct: dict, win: float | None) -> dict:
    return {"team_id": team.team_id, "name": team.name, "owner": team.owner, "proj": round(mean, 1),
            "p10": pct[10], "p90": pct[90], "win": None if win is None else round(win, 4),
            "lineup": state.records(lineup, LINEUP_COLS)}


# ---------------------------------------------------------------------------- projections & players

@router.get("/projections")
def projections(season: int | None = None, week: int | None = None, scoring: str | None = None,
                league: str | None = None):
    season, week = _when(season, week)
    p, scoring_name = _proj(season, week, scoring, league)
    return {"season": season, "week": week, "scoring": scoring_name, "injury_updated_at": _injury_blocks(season, week)[1],
            "players": _with_injury(state.records(p, PLAYER_COLS), season, week)}


@router.get("/injuries")
def injury_news(season: int | None = None, week: int | None = None):
    """Only the injury blocks ({player_id: injury_info}) and the feed time: what every football page needs for its
    injury chips, without the whole projections table (about 100 players instead of about 700, and no row rebuild)."""
    season, week = _when(season, week)
    blocks, updated = _injury_blocks(season, week)
    return {"season": season, "week": week, "injury_updated_at": updated, "players": blocks}


@router.get("/players/{player_id}")
def player(player_id: str, season: int | None = None, week: int | None = None, scoring: str | None = None,
           league: str | None = None):
    season, week = _when(season, week)
    p, scoring_name = _proj(season, week, scoring, league)
    row = p[p.player_id == player_id]
    if row.empty:
        raise HTTPException(404, "player not in this week's projections")
    r = row.iloc[0]
    sc = state.scoring_from(scoring, _league(league, season, week) if league else None)

    def rate(num, den):
        return float(r[num] / r[den]) if r.get(den) and r[den] > 0 else None
    breakdown = {
        "team": {"implied": r.get("team_implied"), "game_total": r.get("game_total")},
        "role": {"target_share": r.get("tshare"), "carry_share": r.get("cshare"), "pass_share": r.get("qshare"),
                 "p_play": r.get("p_play")},
        "volume": {"targets": r.get("targets"), "rush_att": r.get("rush_att"), "pass_att": r.get("pass_att")},
        "efficiency": {"catch_rate": rate("rec", "targets"), "yards_per_target": rate("rec_yds", "targets"),
                       "yards_per_carry": rate("rush_yds", "rush_att"), "yards_per_attempt": rate("pass_yds", "pass_att"),
                       "rec_td_per_target": rate("rec_td", "targets"), "rush_td_per_carry": rate("rush_td", "rush_att"),
                       "pass_td_rate": rate("pass_td", "pass_att")},
    }
    players, teams, _ = state.history()
    log = pd.DataFrame()
    if r.position == "DST":
        pass
    else:
        log = players[players.player_id == player_id].sort_values(["season", "week"]).tail(17).copy()
        if len(log):
            log["points"] = fantasy_points(log, sc)
            # Pre-game projections for past games (half PPR backtest) where available.
            hp = ARTIFACT_DIR / "holdout_predictions.parquet"
            if hp.exists() and sc.name == "Half PPR":
                bt = pd.read_parquet(hp, columns=["player_id", "game_id", "proj"])
                log = log.merge(bt[bt.player_id == player_id].rename(columns={"proj": "model_proj"}),
                                on=["player_id", "game_id"], how="left")
    log_cols = ["season", "week", "team", "opp", "points", "model_proj", "pass_att", "pass_yds", "pass_td",
                "pass_int", "rush_att", "rush_yds", "rush_td", "targets", "rec", "rec_yds", "rec_td"]
    return {"season": season, "week": week, "scoring": scoring_name,
            "injury_updated_at": _injury_blocks(season, week)[1],
            "player": _with_injury(state.records(row, PLAYER_COLS), season, week)[0], "breakdown": state.clean(breakdown),
            "game_log": state.records(log, log_cols) if len(log) else []}


@router.get("/players/{player_id}/history")
def player_history(player_id: str, season: int | None = None, week: int | None = None, scoring: str | None = None,
                   league: str | None = None):
    """The player's projection this week each time it moved (ffproj.changes snapshots)."""
    season, week = _when(season, week)
    lg = _league(league, season, week) if league else None
    sc = state.scoring_from(scoring, lg)
    state.projections(season, week, sc)  # make sure the latest numbers are snapshotted
    return {"season": season, "week": week, "points": changes_mod.history(season, week, sc, player_id)}


@router.get("/changes")
def what_changed(season: int | None = None, week: int | None = None, scoring: str | None = None,
                 league: str | None = None, since: datetime | None = None, min_change: float = changes_mod.MIN_CHANGE):
    """Why projections moved (ffproj.changes): the latest snapshot against the last one taken at or before
    `since` (default: 24 hours ago; the first snapshot of the week if none is that old). With `league`, only
    your roster, your opponent's and free agents worth a look, each tagged with `group`."""
    season, week = _when(season, week)
    lg = _league(league, season, week) if league else None
    sc = state.scoring_from(scoring, lg)
    proj = state.projections(season, week, sc)
    snaps = changes_mod.snapshots(season, week, sc)
    since = since or datetime.now(timezone.utc) - timedelta(hours=24)
    since = since if since.tzinfo else since.replace(tzinfo=timezone.utc)
    out = {"season": season, "week": week, "scoring": sc.name, "n_snapshots": len(snaps),
           "tracking_since": snaps[0][0].isoformat() if snaps else None, "from": None,
           "to": snaps[-1][0].isoformat() if snaps else None, "min_change": min_change, "hidden": 0, "changes": []}
    if len(snaps) < 2:
        return out
    older = [x for x in snaps if x[0] <= since]
    base = older[-1] if older else snaps[0]
    out["from"] = base[0].isoformat()
    if base[1] == snaps[-1][1]:
        return out
    rows, hidden = changes_mod.explain(pd.read_parquet(base[1]), pd.read_parquet(snaps[-1][1]), sc, min_change)
    if lg is not None:
        group = _change_groups(lg, proj)
        rows = [r | {"group": group[r["player_id"]]} for r in rows if r["player_id"] in group]
    headshots = dict(zip(proj.player_id, proj.get("headshot", pd.Series(dtype=object))))
    out.update(hidden=hidden, changes=state.clean([r | {"headshot": headshots.get(r["player_id"])} for r in rows]))
    return out


FA_WATCH = 40  # free agents in the "what changed" feed: the top this many by projection


def _change_groups(lg, proj: pd.DataFrame) -> dict[str, str]:
    """player_id -> "mine" | "opponent" | "free_agent" for the players worth showing in a league's feed."""
    me = optimizer.find_my_team(lg, settings.load().get("sleeper_username"))
    opp = optimizer.opponent_of(lg, me) if me else None
    rostered = {s.player_id for t in lg.teams.values() for s in t.roster}
    fa = proj[~proj.player_id.isin(rostered)].sort_values("proj", ascending=False).head(FA_WATCH).player_id
    out = {p: "free_agent" for p in fa}
    if opp:
        out |= {s.player_id: "opponent" for s in lg.teams[opp].roster}
    if me:
        out |= {s.player_id: "mine" for s in lg.teams[me].roster}
    return out


# ---------------------------------------------------------------------------- leagues

@router.get("/leagues/lookup")
def lookup(username: str, season: int | None = None):
    season, _ = _when(season, None)
    try:
        found = sleeper.user_leagues(username, season)
    except ValueError as err:
        raise HTTPException(404, str(err))
    saved = {settings.league_key(x) for x in settings.load()["leagues"]}
    return [{**f, "platform": "sleeper", "saved": f"sleeper:{f['league_id']}" in saved} for f in found]


@router.get("/leagues/{key}")
def league(key: str, season: int | None = None, week: int | None = None, sims: int = Query(20000, le=50000)):
    season, week = _when(season, week)
    lg = _league(key, season, week)
    vm = state.variance()
    if vm is None:
        raise HTTPException(503, "no variance model: run scripts/run_backtest.py")
    proj = state.projections(season, week, lg.scoring)
    mine = optimizer.find_my_team(lg, settings.load().get("sleeper_username"))
    out = []
    for m in league_matchups(lg, proj, vm, n_sims=sims):
        out.append({"a": _side(m["a"], m["lineup_a"], m["mean_a"], m["pct_a"], m["win_a"]),
                    "b": _side(m["b"], m["lineup_b"], m["mean_b"], m["pct_b"], 1 - m["win_a"]),
                    "margin_sd": round(m["margin_sd"], 1), "hist": _hist(m["sims_a"], m["sims_b"]),
                    "is_mine": mine in (m["a"].team_id, m["b"].team_id)})
    out.sort(key=lambda x: not x["is_mine"])
    teams = [{"team_id": t.team_id, "name": t.name, "owner": t.owner} for t in lg.teams.values()]
    return {"key": key, "name": lg.name, "platform": lg.platform, "season": season, "week": week,
            "scoring": lg.scoring.name, "unmapped": lg.scoring.unmapped, "lineup_slots": lg.lineup_slots,
            "my_team_id": mine, "teams": teams, "matchups": out}


@router.get("/leagues/{key}/roster/{team_id}")
def roster(key: str, team_id: str, season: int | None = None, week: int | None = None):
    season, week = _when(season, week)
    lg = _league(key, season, week)
    if team_id not in lg.teams:
        raise HTTPException(404, "unknown team")
    proj = state.projections(season, week, lg.scoring)
    return {"team_id": team_id, "name": lg.teams[team_id].name, "injury_updated_at": _injury_blocks(season, week)[1],
            "players": _with_injury(state.records(lineup_frame(lg.teams[team_id], proj, starters_only=False),
                                                  LINEUP_COLS + ["starter"]), season, week)}


def _opt_view(res: dict, which: str) -> dict:
    pool = res["pool"]
    cols = ["player_id", "name", "position", "team", "opp", "proj", "actual", "p10", "p90", "injury"]

    def player(i):
        return None if i is None else state.records(pool.loc[[i]], cols)[0]
    return {"moves": [{"in": player(a), "out": player(b)} for a, b in optimizer.move_pairs(res, which)],
            "lineup": state.records(optimizer.lineup_table(res, which))}


@router.get("/leagues/{key}/optimizer")
def optimize(key: str, team_id: str | None = None, season: int | None = None, week: int | None = None):
    season, week = _when(season, week)
    lg = _league(key, season, week)
    vm = state.variance()
    if vm is None:
        raise HTTPException(503, "no variance model: run scripts/run_backtest.py")
    team_id = team_id or optimizer.find_my_team(lg, settings.load().get("sleeper_username")) or next(iter(lg.teams))
    if team_id not in lg.teams:
        raise HTTPException(404, "unknown team")
    proj = state.projections(season, week, lg.scoring)
    opp_id = optimizer.opponent_of(lg, team_id)
    res = optimizer.optimize(lg, lg.teams[team_id], proj, vm, lg.teams[opp_id] if opp_id else None)
    objective = "max_win" if opp_id else "max_points"
    best = res[objective]

    def summary(lu):
        return {"proj": round(lu.proj, 1), "win": None if lu.win is None else round(lu.win, 4)}
    pool_cols = ["player_id", "name", "position", "slot", "team", "opp", "proj", "actual", "p10", "p90", "injury",
                 "immovable"]
    return {"key": key, "season": season, "week": week, "team_id": team_id, "team": lg.teams[team_id].name,
            "opponent": lg.teams[opp_id].name if opp_id else None,
            "opponent_proj": None if res["opponent_proj"] is None else round(res["opponent_proj"], 1),
            "objective": objective,
            "current": summary(res["current"]), "optimized": summary(best), "max_points": summary(res["max_points"]),
            "variance_trade": objective == "max_win" and res["max_win"].assign != res["max_points"].assign,
            "injury_updated_at": _injury_blocks(season, week)[1],
            **_opt_view(res, objective),
            "roster": _with_injury(state.records(res["pool"], pool_cols), season, week)}


@router.get("/leagues/{key}/duel")
def start_sit(key: str, ids: str, team_id: str | None = None, slot: int | None = None, season: int | None = None,
              week: int | None = None):
    """Start/sit duel (ffproj.duel): which of 2-4 players (comma-separated player ids, roster or free agents)
    to start in one lineup slot, judged by win chance in this week's matchup. `slot` is an index into the
    starting slots; by default the slot a candidate already holds. Journaled as kind "duel" for receipts."""
    season, week = _when(season, week)
    lg = _league(key, season, week)
    vm = _vm()
    team_id = team_id or optimizer.find_my_team(lg, settings.load().get("sleeper_username")) or next(iter(lg.teams))
    if team_id not in lg.teams:
        raise HTTPException(404, "unknown team")
    want = [i for i in ids.split(",") if i]

    def build():
        proj = state.projections(season, week, lg.scoring)
        opp_id = optimizer.opponent_of(lg, team_id)
        try:
            res = duel_mod.duel(lg, lg.teams[team_id], proj, vm, want, lg.teams[opp_id] if opp_id else None, slot)
        except ValueError as err:
            raise HTTPException(400, str(err))
        res = state.clean(res) | {"key": key, "season": season, "week": week, "team_id": team_id,
                                  "team": lg.teams[team_id].name}
        if team_id == optimizer.find_my_team(lg, settings.load().get("sleeper_username")):
            picks = {g: v["player_id"] for g, v in res["verdict"].items()}
            journal.log("duel", f"duel:{key}:{team_id}:{season}:{week}:{','.join(sorted(want))}",
                        {"slot": res["slot"]["name"], "goal": res["goal"], "picks": picks,
                         "candidates": [{k: c[k] for k in ("player_id", "name", "position", "proj", "win")}
                                        for c in res["candidates"]]},
                        season=season, week=week, league_key=key, team_id=team_id,
                        sig=journal.signature([picks, [round(c["win"] or 0, 2) for c in res["candidates"]]]))
        return res
    return state.cached(("duel", key, team_id, season, week, ",".join(want), slot), 300, build)


@router.get("/decisions")
def decisions(season: int | None = None, week: int | None = None, league: str | None = None,
              kind: str | None = None):
    """The decision journal (ffproj.journal), oldest first: lineups you set vs the optimizer's, start/sit duels.
    Filters are optional; with none you get everything."""
    return {"path": str(journal.decisions_path()), "events": journal.events(kind, season, week, league)}


# ---------------------------------------------------------------------------- waiver wire

def _lined_weeks(season: int, week: int) -> list[int]:
    """This week, plus next week once its Vegas lines are out (projections need them)."""
    g = load_games()
    nxt = g[(g.season == season) & (g.week == week + 1)]
    return [week] + ([week + 1] if len(nxt) and nxt.total_line.notna().any() else [])


@router.get("/leagues/{key}/waivers")
def waivers(key: str, team_id: str | None = None, season: int | None = None, week: int | None = None,
            drop: str = "auto"):
    season, week = _when(season, week)
    lg = _league(key, season, week)
    team_id = team_id or optimizer.find_my_team(lg, settings.load().get("sleeper_username")) or next(iter(lg.teams))
    if team_id not in lg.teams:
        raise HTTPException(404, "unknown team")

    def build():
        weeks = _lined_weeks(season, week)
        projs = {w: state.projections(season, w, lg.scoring) for w in weeks}
        ids = id_map("sleeper_id", state.pool(season, week))
        trending = state.cached(("trending",), 3600, lambda: _safe(lambda: sleeper.trending_adds(ids), {}))
        wi = None
        if lg.platform == "sleeper":
            wi = _safe(lambda: sleeper.waiver_info(lg.league_id, week, ids), None)
        players, _, _ = state.history()
        # Rest-of-season drop advice needs the season context; without it the two-week rule still works.
        advice = _safe(lambda: _drop_advice(key, team_id, season, week), None)
        res = evaluate(lg, lg.teams[team_id], projs, players, season, drop=drop, trending=trending,
                       on_waivers=(wi or {}).get("on_waivers"), advice=advice)
        mine = (wi or {}).get("teams", {}).get(team_id, {})
        faab = None
        if (wi or {}).get("type") == "FAAB" and wi.get("budget"):
            faab = _safe(lambda: _faab(key, lg, team_id, season, week, res["players"], wi, ids), None)
        return {"key": key, "name": lg.name, "platform": lg.platform, "season": season, "week": week,
                "team_id": team_id, "team": lg.teams[team_id].name,
                "teams": [{"team_id": t.team_id, "name": t.name, "owner": t.owner} for t in lg.teams.values()],
                "waiver_type": (wi or {}).get("type"), "faab_budget": (wi or {}).get("budget"),
                "faab_left": mine.get("faab_left"), "waiver_priority": mine.get("priority"),
                "roster_size": lg.roster_size, "faab": faab, **res}
    return state.clean(state.cached(("waivers", key, team_id, season, week, drop), 600, build, stale_for=3600))


def _faab(key: str, lg, team_id: str, season: int, week: int, rows: list[dict], wi: dict, ids: dict) -> dict:
    """ffproj.faab for the free agents worth the most to you over the rest of the season: worth to each team,
    the expected price in this league, the role trend, and this season's winning bids as context."""
    c = _season_ctx(key, season, week)
    projs = injuries.expected_projs(c["projs"], c["avail"])
    po = [w for r in c["info"].playoff_rounds for w in r]
    cands = [r["player_id"] for r in rows]
    sc = Scorer(lg, projs, extra_ids=cands)
    rosters = {t.team_id: [s.player_id for s in t.roster if s.player_id and s.slot not in ("IR", "TAXI")]
               for t in lg.teams.values()}
    # Every free agent gets advice, so any player you look at has a price (all of them takes ~1 s).
    top = cands
    gains = faab_mod.worth(sc, rosters, top, po)
    soon = {r["player_id"]: r["gain"] for r in rows}  # the waiver table's lineup gain over the next weeks
    budgets = {t: d.get("faab_left") for t, d in wi["teams"].items()}
    names = {t.team_id: t.name for t in lg.teams.values()}
    bids = state.cached(("faab_bids", key, season, week), 3600,
                        lambda: _safe(lambda: sleeper.waiver_bids(lg.league_id, week, ids), []))
    v = c["values"].drop_duplicates("player_id")
    pname, ppos = dict(zip(v.player_id, v.name)), dict(zip(v.player_id, v.position))
    budget = wi.get("budget")
    hist = faab_mod.history_summary([b | {"name": pname.get(b["player_id"])} for b in bids], names, budget, ppos)
    prices, trends = {}, {}
    u = _safe(lambda: state.usage(season), None)
    if u is not None:
        lf = faab_mod.league_features(bids, week, len(lg.teams), budget, wi.get("league_type") or "redraft",
                                      lg.scoring.rec, getattr(lg.scoring, "rec_bonus_te", 0.0),
                                      any(s in ("SUPERFLEX", "OP") for s in lg.lineup_slots))
        draft = state.draft_info()
        priced, feats = [], []
        for pid in top:
            f = u.before(pid, season, week)
            trends[pid] = usage_mod.role_trend(f)
            pos = ppos.get(pid)
            if pos in faab_mod.POSITIONS:
                dy, dr = draft.get(pid, (None, None))
                feats.append(faab_mod.player_features(f, pos, dy == season, dr) | lf)
                priced.append(pid)
        p = faab_mod.predict_price(faab_mod.feature_frame(feats)) if feats else None
        if p is not None:
            prices = {pid: {k: float(p[k][i]) for k in p} for i, pid in enumerate(priced)}
    model = faab_mod._model() or {}
    return {"players": faab_mod.advise(gains, team_id, budgets, len(sc.weeks), names, prices, trends, budget,
                                       soon, len(_lined_weeks(season, week))),
            "weeks": len(sc.weeks), "budget": budget, "league_type": wi.get("league_type"),
            "price_model": model.get("eval"), "history": hist}


def _safe(fn, default):
    """Optional extras (trending, waiver status) must never take the page down."""
    try:
        return fn()
    except Exception:
        return default


# ---------------------------------------------------------------------------- season context (analyzer, values, trades)

def _season_info(key: str, season: int, week: int):
    e = _entry(key)

    def load():
        if e["platform"] == "sleeper":
            return sleeper.season_info(e["league_id"], week)
        return espn.season_info(e["league_id"], season, week, e.get("espn_s2"), e.get("swid"))
    try:
        return state.cached(("season_info", key, season, week), 600, load)
    except PermissionError as err:
        raise HTTPException(403, str(err))
    except Exception as err:
        raise HTTPException(502, f"could not load the schedule for {e.get('name', key)}: {err}")


def _market_inputs(lg, season: int, week: int):
    """(ECR, FantasyCalc) for this league's shape. Either may be None if its source is unreachable."""
    ecr = state.cached(("ecr",), 3600, lambda: _safe(market.ecr, None))
    ids = id_map("sleeper_id", state.pool(season, week))
    sf = any(s in ("SUPERFLEX", "OP") for s in lg.lineup_slots)
    fc = state.cached(("fc", len(lg.teams), sf, lg.scoring.rec), 3600,
                      lambda: _safe(lambda: market.fantasycalc(len(lg.teams), sf, lg.scoring.rec, ids), None))
    return ecr, fc


def _season_ctx(key: str, season: int, week: int) -> dict:
    """League, schedule, standings, expert-blended ROS projections and player values, cached together."""
    lg = _league(key, season, week)
    info = _season_info(key, season, week)

    def build():
        last = min(max([w for r in info.playoff_rounds for w in r] + [info.reg_season_end, week]), 18)
        raw = {w: state.projections(season, w, lg.scoring) for w in range(week, last + 1)}
        ecr, fc = _market_inputs(lg, season, week)
        projs, factors = ros.expert_blend(raw, ecr)
        projs = ros.calibrate(projs)  # TE rest-of-season spread fix (scripts/ros_calibration.py)
        po = [w for r in info.playoff_rounds for w in r]
        avail = _safe(lambda: state.availability(season, week), None)
        # Values price in known injuries (P(back) x healthy projection); healthy players are unchanged.
        vals = values_mod.market_values(values_mod.our_values(lg, injuries.expected_projs(projs, avail), po), ecr, fc)
        return {"lg": lg, "info": info, "base": season_mod.standings(lg, info), "projs": projs, "ecr": ecr,
                "fc": fc, "values": vals, "factors": factors, "avail": avail}
    return state.cached(("season_ctx", key, season, week), 600, build, stale_for=6 * 3600)


def _vm():
    vm = state.variance()
    if vm is None:
        raise HTTPException(503, "no variance model: run scripts/run_backtest.py")
    return vm


def _team_list(lg) -> list[dict]:
    return [{"team_id": t.team_id, "name": t.name, "owner": t.owner} for t in lg.teams.values()]


STANDING_COLS = ["wins", "losses", "ties", "pf", "pa", "max_pf", "efficiency", "ap_wins", "ap_losses", "ap_ties",
                 "exp_wins", "luck", "avg_pf", "avg_pa", "form", "high", "low"]


@router.get("/leagues/{key}/analysis")
def analysis(key: str, season: int | None = None, week: int | None = None, sims: int = Query(10000, le=50000)):
    season, week = _when(season, week)

    def build():
        c = _season_ctx(key, season, week)
        lg, info, base = c["lg"], c["info"], c["base"]
        sim = season_mod.simulate(lg, info, c["projs"], _vm(), base, n_sims=sims, avail=c["avail"])
        mine = optimizer.find_my_team(lg, settings.load().get("sleeper_username"))
        by_id = {t["team_id"]: t for t in sim["teams"]}
        teams = []
        for tid, t in lg.teams.items():
            row = {"team_id": tid, "name": t.name, "owner": t.owner, "is_mine": tid == mine}
            row.update({k: base.loc[tid, k] for k in STANDING_COLS})
            sm = dict(by_id[tid])
            sm["seed_dist"] = [round(float(x), 4) for x in sm["seed_dist"]]
            row.update(sm)
            teams.append(row)
        res = pd.DataFrame(info.results, columns=["week", "team_id", "opp_id", "points"])
        weekly = [{"week": int(w), "scores": {str(r.team_id): r.points for r in g.itertuples()}}
                  for w, g in res.groupby("week")]
        return {"key": key, "name": lg.name, "platform": lg.platform, "season": season, "week": week,
                "my_team_id": mine, "n_teams": len(lg.teams), "reg_season_end": info.reg_season_end,
                "playoff_teams": sim["playoff_teams"], "playoff_weeks": sim["playoff_weeks"], "byes": sim["byes"],
                "median_game": info.median_game, "has_divisions": bool(info.divisions), "seeding": info.seeding,
                "has_max_pf": bool(info.week_points), "n_sims": sims, "weeks_played": int(res.week.nunique()),
                "teams": teams, "weekly": weekly,
                "schedule": {str(w): v for w, v in info.schedule.items()}}
    return state.clean(state.cached(("analysis", key, season, week, sims), 600, build, stale_for=3600))


VALUE_COLS = ["player_id", "name", "position", "team", "injury", "headshot", "owner", "ros_pts", "ros_ppg", "games",
              "this_week", "value", "playoff_value", "replacement", "value_rank", "pos_value_rank", "fc_value",
              "fc_rank", "fc_trend", "ecr_pos_rank", "ecr_ovr_rank", "ecr_sd", "ecr_value", "market",
              "market_src", "market_pts", "market_rank", "gap"]


def _backtest_summary() -> dict | None:
    path = ARTIFACT_DIR / "ros_backtest.json"
    if not path.exists():
        return None
    d = json.loads(path.read_text())
    return {"seasons": d["seasons"], "asof_weeks": d["asof_weeks"], "by_position": d["by_position"],
            "overall": d["overall"], "blend": d.get("blend")}


@router.get("/leagues/{key}/values")
def player_values(key: str, season: int | None = None, week: int | None = None, min_value: float = 0.0):
    season, week = _when(season, week)

    def build():
        c = _season_ctx(key, season, week)
        lg, allv = c["lg"], c["values"]
        v = allv[(allv.value.fillna(0) > min_value) | allv.owner.notna() | allv.market.notna()]
        v = v.sort_values("value", ascending=False)
        mine = optimizer.find_my_team(lg, settings.load().get("sleeper_username"))
        fc_params = c["fc"].attrs.get("params") if c["fc"] is not None else None
        return {"key": key, "name": lg.name, "season": season, "week": week, "my_team_id": mine,
                "weeks": sorted(c["projs"]), "playoff_weeks": [w for r in c["info"].playoff_rounds for w in r],
                "teams": _team_list(lg), "replacement": allv.attrs.get("replacement"),
                "scoring": lg.scoring.name, "superflex": any(s in ("SUPERFLEX", "OP") for s in lg.lineup_slots),
                "market": {"fantasycalc": fc_params, "fantasycalc_players": 0 if c["fc"] is None else len(c["fc"]),
                           "ecr_date": None if c["ecr"] is None else c["ecr"].attrs.get("scrape_date"),
                           "ecr_players": 0 if c["ecr"] is None else len(c["ecr"])},
                "compare": values_mod.compare(allv), "backtest": _backtest_summary(),
                "players": state.records(v, VALUE_COLS)}
    return state.clean(state.cached(("values", key, season, week, min_value), 600, build))


class TradeIn(BaseModel):
    team_id: str | None = None
    partner_id: str
    give: list[str]          # platform ids from my roster
    get: list[str]           # platform ids from the partner's roster
    season: int | None = None
    week: int | None = None
    sims: int = 5000


@router.post("/leagues/{key}/trade")
def trade(key: str, body: TradeIn):
    season, week = _when(body.season, body.week)
    c = _season_ctx(key, season, week)
    lg = c["lg"]
    me = body.team_id or optimizer.find_my_team(lg, settings.load().get("sleeper_username"))
    if me not in lg.teams or body.partner_id not in lg.teams or me == body.partner_id:
        raise HTTPException(400, "pick two different teams in this league")
    mine = {s.platform_id for s in lg.teams[me].roster}
    theirs = {s.platform_id for s in lg.teams[body.partner_id].roster}
    if not set(body.give) <= mine or not set(body.get) <= theirs:
        raise HTTPException(400, "every player must be on the roster of the team trading him")
    res = trades.evaluate(lg, c["info"], c["base"], c["projs"], _vm(), me, body.partner_id, body.give, body.get,
                          c["values"], n_sims=min(max(body.sims, 1000), 20000), avail=c["avail"])
    res["team_names"] = {t.team_id: t.name for t in lg.teams.values()}
    return state.clean(res)


class FindIn(BaseModel):
    team_id: str | None = None
    marked: list[str]                 # platform ids from my roster
    mode: str = "only"                # "only" = just the marked players; "package" = marked + anyone else of mine
    must_all: bool = True             # "only": every marked player must go
    preset: str | None = "balanced"   # trade_finder.PRESETS key, used when `objectives` is empty
    objectives: dict[str, str] | None = None  # objective -> "off" | "protect" | "want" | "priority"
    depth: str = "standard"           # "quick" | "standard" | "deep": deals simulated
    fairness: str = "realistic"       # "realistic" | "win_win" | "market"
    max_give: int = 3
    max_get: int = 3
    partners: list[str] | None = None
    want: list[str] | None = None     # positions the incoming side must include
    likely_only: bool = False         # hide deals the partner would likely turn down
    season: int | None = None
    week: int | None = None


# (partner must receive >= this x the market value he sends, most ROS lineup points he may lose). 15 points is
# where the calculator's verdict stops calling a deal "maybe" for the partner.
FAIRNESS = {"realistic": (0.9, 15.0), "win_win": (0.9, 0.0), "market": (0.9, None)}


@router.get("/trade/objectives")
def trade_objectives():
    """Objective units, protect tolerances and presets, so the page explains exactly what it ranks by."""
    return {"units": {k: {"unit": u, "tolerance": t} for k, (u, t) in trade_finder.UNITS.items()},
            "weights": trade_finder.WEIGHTS, "presets": trade_finder.PRESETS,
            "depth": {k: {"deals": d, "sims": n} for k, (d, n) in trade_finder.DEPTH.items()}}


@router.post("/leagues/{key}/trade/find")
def trade_find(key: str, body: FindIn):
    season, week = _when(body.season, body.week)
    c = _season_ctx(key, season, week)
    lg = c["lg"]
    me = body.team_id or optimizer.find_my_team(lg, settings.load().get("sleeper_username"))
    if me not in lg.teams:
        raise HTTPException(400, "pick your team in this league")
    mine = {s.platform_id for s in lg.teams[me].roster}
    if not body.marked or not set(body.marked) <= mine:
        raise HTTPException(400, "mark at least one player from your roster")
    if len(body.marked) > 5:
        raise HTTPException(400, "mark at most 5 players")
    fair, guard = FAIRNESS.get(body.fairness, FAIRNESS["realistic"])
    vm = _vm()

    def build():
        res = trade_finder.find(lg, c["info"], c["projs"], c["values"], me, body.marked, mode=body.mode,
                                must_all=body.must_all, objectives=body.objectives, preset=body.preset,
                                fair=fair, partner_guard=guard, max_give=min(max(body.max_give, 1), 4),
                                max_get=min(max(body.max_get, 1), 3), partners=body.partners, want=body.want,
                                depth=body.depth, base=c["base"], vm=vm, avail=c["avail"],
                                likely_only=body.likely_only)
        res["team_names"] = {t.team_id: t.name for t in lg.teams.values()}
        res["week"] = week
        res["has_matchup"] = week <= c["info"].reg_season_end
        return res
    return state.clean(state.cached(("trade_find", key, season, week, body.model_dump_json()), 600, build))


def _needs(key: str, season: int, week: int) -> dict:
    """team_needs.profile for every team, with player names, cached with the season context."""
    c = _season_ctx(key, season, week)

    def build():
        lg = c["lg"]
        sc = Scorer(lg, c["projs"], c["values"], avail=c["avail"])
        prof = team_needs.profile(lg, sc, c["values"])
        name = dict(zip(c["values"].player_id, c["values"].name))
        for d in prof.values():
            for p in d["players"]:
                p["name"] = name.get(p["player_id"])
        return prof
    return state.cached(("needs", key, season, week), 600, build)


@router.get("/leagues/{key}/needs")
def needs(key: str, season: int | None = None, week: int | None = None):
    """Each team's positional strength, needs, flex mix, fragility and surplus (ffproj.team_needs)."""
    season, week = _when(season, week)
    c = _season_ctx(key, season, week)
    lg = c["lg"]
    prof = _needs(key, season, week)
    return state.clean({"key": key, "season": season, "week": week, "n_teams": len(lg.teams),
                        "my_team_id": optimizer.find_my_team(lg, settings.load().get("sleeper_username")),
                        "superflex": any(s in ("SUPERFLEX", "OP") for s in lg.lineup_slots),
                        "teams": [{"team_id": t, "name": lg.teams[t].name, **d} for t, d in prof.items()]})


def _lined(season: int, weeks: list[int]) -> dict[int, set[str]]:
    """Week -> teams whose game already has a Vegas total. Other weeks use the model's no-line defaults."""
    g = load_games()
    g = g[(g.season == season) & g.week.isin(weeks) & g.total_line.notna()]
    out = {w: set() for w in weeks}
    for r in g.itertuples():
        out[int(r.week)] |= {r.home_team, r.away_team}
    return out


def _my_team(lg, team_id: str | None) -> str:
    team_id = team_id or optimizer.find_my_team(lg, settings.load().get("sleeper_username")) or next(iter(lg.teams))
    if team_id not in lg.teams:
        raise HTTPException(404, "unknown team")
    return team_id


def _drop_advice(key: str, team_id: str, season: int, week: int) -> list[dict]:
    """ffproj.drops.advise for a team: cheapest cut first (rest of season, playoffs weighted, trade value)."""
    c = _season_ctx(key, season, week)

    def build():
        po = [w for r in c["info"].playoff_rounds for w in r]
        return drops.advise(c["lg"], c["lg"].teams[team_id], injuries.expected_projs(c["projs"], c["avail"]), po,
                            c["values"])
    return state.cached(("drops", key, team_id, season, week), 600, build)


@router.get("/leagues/{key}/drops")
def drop_advice(key: str, team_id: str | None = None, season: int | None = None, week: int | None = None):
    """Who to cut (ffproj.drops): every rostered player, cheapest first, with his keep value and why."""
    season, week = _when(season, week)
    lg = _league(key, season, week)
    team_id = _my_team(lg, team_id)
    return state.clean({"key": key, "season": season, "week": week, "team_id": team_id,
                        "playoff_weight": drops.PLAYOFF_W, "trade_weight": drops.TRADE_W,
                        "players": _drop_advice(key, team_id, season, week)})


@router.get("/leagues/{key}/playoffs")
def playoff_lens(key: str, team_id: str | None = None, season: int | None = None, week: int | None = None):
    """Playoff lens (ffproj.playoffs): your roster week by week through the league's remaining playoff weeks,
    problem spots (core starters on bye or out), and targets ranked by points added to those lineups."""
    season, week = _when(season, week)
    c = _season_ctx(key, season, week)
    lg = c["lg"]
    team_id = _my_team(lg, team_id)

    def build():
        rounds = [r for r in ([w for w in r if w >= week] for r in c["info"].playoff_rounds) if r]
        weeks = [w for r in rounds for w in r]
        res = playoffs.lens(lg, team_id, injuries.expected_projs(c["projs"], c["avail"]), rounds,
                            _lined(season, weeks), c["values"])
        return state.clean(res | {"key": key, "season": season, "week": week, "team_id": team_id,
                                  "team": lg.teams[team_id].name, "teams": _team_list(lg),
                                  "my_team_id": optimizer.find_my_team(lg, settings.load().get("sleeper_username")),
                                  "reg_season_end": c["info"].reg_season_end})
    return state.cached(("playoffs", key, team_id, season, week), 600, build)


@router.get("/leagues/{key}/streaming")
def stream_plan(key: str, position: str | None = None, cost: str = "cheap", team_id: str | None = None,
                season: int | None = None, week: int | None = None):
    """Streaming plan (ffproj.streaming) for D/ST, K, TE (1-TE leagues) or QB (1-QB leagues) over the next weeks: who to add and
    how long to hold, net of `cost` per move ("free" | "cheap" | "precious"). Journaled as kind "stream"."""
    season, week = _when(season, week)
    c = _season_ctx(key, season, week)
    lg = c["lg"]
    team_id = _my_team(lg, team_id)
    positions = streaming_mod.positions_for(lg)
    position = position or (positions[0] if positions else None)
    if position not in positions:
        raise HTTPException(400, f"this league streams {', '.join(positions) or 'nothing'}")
    if cost not in streaming_mod.COSTS:
        raise HTTPException(400, f"cost must be one of {', '.join(streaming_mod.COSTS)}")

    def build():
        weeks = [w for w in sorted(c["projs"]) if w >= week][:streaming_mod.HORIZON]
        wi = None
        if lg.platform == "sleeper":
            ids = id_map("sleeper_id", state.pool(season, week))
            wi = _safe(lambda: sleeper.waiver_info(lg.league_id, week, ids), None)
        res = streaming_mod.plan(lg, team_id, injuries.expected_projs(c["projs"], c["avail"]), position, weeks,
                                 _lined(season, weeks), streaming_mod.COSTS[cost], (wi or {}).get("on_waivers"))
        res = state.clean(res) | {"key": key, "season": season, "week": week, "team_id": team_id,
                                  "team": lg.teams[team_id].name, "positions": positions, "cost": cost,
                                  "costs": streaming_mod.COSTS}
        res["drop"] = state.clean(_stream_drop(key, lg, team_id, res, season, week))
        if team_id == optimizer.find_my_team(lg, settings.load().get("sleeper_username")):
            steps = [[x["player_id"], x["from_week"], x["to_week"]] for x in res["plan"]]
            journal.log("stream", f"stream:{key}:{team_id}:{season}:{week}:{position}",
                        {"position": position, "cost": cost, "summary": res["summary"], "plan": steps,
                         "gain": res["gain"], "current": res["current"]},
                        season=season, week=week, league_key=key, team_id=team_id,
                        sig=journal.signature([position, cost, steps]))
        return res
    return state.cached(("streaming", key, team_id, season, week, position, cost), 600, build)


def _stream_drop(key: str, lg, team_id: str, plan: dict, season: int, week: int) -> dict | None:
    """Who makes room for the plan's first pickup. Swapping a D/ST or K drops the one you have; adding a TE or
    QB streamer (or a first D/ST/K) drops the drop advisor's pick, never your starter at the position."""
    first = next((s for s in plan["plan"] if s["add"]), None)
    if first is None:
        return None
    team = lg.teams[team_id]
    plat = {s.player_id: s for s in team.roster}
    if plan["mode"] == "swap" and plan["current"] in plat:
        s = plat[plan["current"]]
        return {"platform_id": s.platform_id, "name": s.name, "position": s.position,
                "why": f"{first['name']} takes {s.name}'s spot.", "open_spot": False}
    spots = drops.open_spots(lg, team, state.projections(season, week, lg.scoring))
    if spots is not None and spots > 0:
        return {"platform_id": None, "name": None, "position": None, "why": "You have an open roster spot.",
                "open_spot": True}
    keep = {plat[plan["current"]].platform_id} if plan["current"] in plat else set()
    pick = drops.suggestion(_safe(lambda: _drop_advice(key, team_id, season, week), []), keep)
    return None if pick is None else {"platform_id": pick["platform_id"], "name": pick["name"],
                                      "position": pick["position"], "why": pick["why"], "open_spot": False}


PICKUPS = 4  # waiver adds priced per league in Today (best lineup gain first, then best FAAB worth)


TODAY_NEAR_MAX_AGE = 360.0   # seconds: the oldest Today may be near kickoff or during games (lineup decisions)


def _today_stale_ok(season: int, week: int, age: float, now=None) -> bool:
    """Today may be served stale (while it rebuilds) only when no kickoff is within an hour and no game is on
    (a game window is ~3.5 h from kickoff); otherwise it must be at most TODAY_NEAR_MAX_AGE old."""
    if age <= TODAY_NEAR_MAX_AGE:
        return True
    now = now or datetime.now(timezone.utc)
    from ffproj import alerts as A
    kicks = A.kickoffs(load_games(), season, week).values()
    return not any(k - timedelta(hours=1) <= now <= k + timedelta(hours=3.5) for k in kicks)


@router.get("/leagues/{key}/today")
def today(key: str, team_id: str | None = None, season: int | None = None, week: int | None = None,
          sims: int = Query(today_mod.N_SIMS, ge=1000, le=20000)):
    """Today (ffproj.today): what to do in this league right now, best first, each move priced as the change in
    your title odds (or this week's win chance, see `unit`). Lineup swaps, waiver pickups (with the drop and,
    in FAAB leagues, the expected price) and streaming adds, plus moves done since they were suggested and what changed for
    your players. Every source is optional: one that fails is skipped and named in `notes`."""
    season, week = _when(season, week)
    lg = _league(key, season, week)
    team_id = _my_team(lg, team_id)
    vm = _vm()

    def build():
        notes = []
        proj = state.projections(season, week, lg.scoring)
        opp_id = optimizer.opponent_of(lg, team_id)
        res = optimizer.optimize(lg, lg.teams[team_id], proj, vm, lg.teams[opp_id] if opp_id else None)
        objective = "max_win" if opp_id else "max_points"
        opp_name = lg.teams[opp_id].name if opp_id else None
        moves = today_mod.lineup_moves(res, objective, opp_name)

        adds = []
        wv = _safe(lambda: waivers(key, team_id, season, week, "auto"), None)
        if wv is None:
            notes.append("Waiver pickups are missing: the waiver wire could not be loaded.")
        else:
            faab = (wv.get("faab") or {}).get("players", {})
            rows = [r for r in wv["players"] if r["gain"] > 0][:PICKUPS]
            by_worth = sorted((p for p in faab.values() if p["gain_ppw"] > 0), key=lambda p: -p["ros_gain"])
            picked = {r["player_id"] for r in rows}
            row_of = {r["player_id"]: r for r in wv["players"]}
            rows += [row_of[p["player_id"]] for p in by_worth if p["player_id"] not in picked
                     and p["player_id"] in row_of][:max(PICKUPS - len(rows), 1)]
            roster = {x["platform_id"]: x for x in wv["roster"]}
            for r in rows:  # each row's own drop: a D/ST or K pickup drops one of yours (waivers.SWAP_POSITIONS)
                adds.append(_pickup_move(r, roster.get(r.get("drop", wv.get("drop"))), faab.get(r["player_id"]), wv))
        for pos in streaming_mod.positions_for(lg):
            plan = _safe(lambda: stream_plan(key, pos, "cheap", team_id, season, week), None)
            first = next((s for s in (plan or {}).get("plan", []) if s["add"]), None)
            if first is None:
                continue
            adds = [a for a in adds if a["player_id"] != first["player_id"]]  # the stream plan has the better drop
            adds.append(_stream_move(plan, first))

        priced = None
        if adds or moves:
            try:
                c = _season_ctx(key, season, week)
                priced = today_mod.price_roster_moves(
                    c["lg"], c["info"], c["base"], c["projs"], vm, team_id, opp_id,
                    [{"id": a["id"], "player_id": a["player_id"], "name": a["player"]["name"],
                      "position": a["position"], "drop": (a["out"] or {}).get("platform_id")} for a in adds],
                    n_sims=sims, avail=c["avail"])
            except Exception as err:
                notes.append(f"Title odds are unavailable ({getattr(err, 'detail', err)}), so pickups are hidden "
                             "and lineup moves are ranked by this week's win chance.")
        info = _safe(lambda: _season_info(key, season, week), None)
        unit, unit_why = today_mod.unit_for(priced, info.playoff_teams if info else None, len(lg.teams))
        ranked = today_mod.rank(moves + adds, priced, unit)
        for m in ranked:
            if m["kind"] == "pickup":  # the simulation's rest-of-season gain beats the waiver page's two weeks
                m["detail"] = " · ".join(x for x in (m.pop("status"), f"+{m['ros_points']:.1f} lineup pts rest of season",
                                                     m["out"] and f"drop {m['out']['name']}") if x)

        me = team_id == optimizer.find_my_team(lg, settings.load().get("sleeper_username"))
        done = []
        if me:
            jkey = f"today:{key}:{team_id}:{season}:{week}"
            earlier = [e for e in journal.events("today", season, week, key) if e["key"] == jkey]
            done = today_mod.done_moves(earlier, {m["id"] for m in ranked}, lg.teams[team_id])
            listed = [{"id": m["id"], "kind": m["kind"], "title": m["title"],
                       "player_id": (m["player"] or {}).get("player_id"), "out_id": (m["out"] or {}).get("player_id"),
                       "value": round(m["value"], 4)} for m in ranked]
            journal.log("today", jkey, {"unit": unit, "moves": listed}, season=season, week=week, league_key=key,
                        team_id=team_id, sig=journal.signature(sorted(m["id"] for m in listed)))

        changed = _safe(lambda: what_changed(season=season, week=week, scoring=None, league=key, since=None,
                                             min_change=changes_mod.MIN_CHANGE), None)
        changes = [] if changed is None else [x for x in changed["changes"] if x.get("group") in ("mine", "opponent")][:3]
        best = res[objective]
        return state.clean({
            "key": key, "name": lg.name, "platform": lg.platform, "season": season, "week": week,
            "team_id": team_id, "team": lg.teams[team_id].name, "opponent": opp_name,
            "proj": res["current"].proj, "opponent_proj": res["opponent_proj"], "optimized_proj": best.proj,
            "win": res["current"].win, "optimized_win": best.win, "unit": unit, "unit_why": unit_why,
            "title": None if priced is None else priced["title"],
            "playoff": None if priced is None else priced["playoff"],
            "leverage": None if priced is None else priced["leverage"],
            "n_sims": None if priced is None else priced["n_sims"], "top": today_mod.TOP,
            "waiver_type": None if wv is None else wv.get("waiver_type"),
            "faab_left": None if wv is None else wv.get("faab_left"),
            "moves": ranked, "done": done, "changes": changes, "notes": notes,
            "built_at": datetime.now(timezone.utc).isoformat()})   # the UI can say how old this answer is
    return state.cached(("today", key, team_id, season, week, sims), 300, build, stale_for=1800,
                        stale_ok=lambda _v, age: _today_stale_ok(season, week, age))


def _pickup_move(r: dict, drop: dict | None, bid: dict | None, wv: dict) -> dict:
    n = len(wv["weeks"])
    gain = f"+{r['gain']:.1f} lineup pts {'this week' if n == 1 else f'over the next {n} weeks'}"
    status = "On waivers" if r["status"] == "waivers" else "Free agent"
    detail = f"{status} · {gain}" + (f" · drop {drop['name']}" if drop else "")
    w0 = wv["weeks"][0]
    now = r["weeks"].get(w0) or r["weeks"].get(str(w0)) or {}
    return {"id": f"pickup:{r['player_id']}", "kind": "pickup", "title": f"Add {r['name']}", "detail": detail,
            "player": {"player_id": r["player_id"], "name": r["name"], "position": r["position"],
                       "team": r["team"], "proj": now.get("proj"), "injury": r.get("injury") or ""},
            "out": None if drop is None else {"player_id": drop["player_id"], "platform_id": drop["platform_id"],
                                              "name": drop["name"], "position": drop["position"]},
            "position": r["position"], "player_id": r["player_id"], "points": r["gain"], "status": status,
            "price": None if bid is None else bid["price"], "trend": None if bid is None else bid["trend"],
            "win_delta": None, "compare": None}


def _stream_move(plan: dict, first: dict) -> dict:
    d = plan.get("drop") or {}
    out = None if not d.get("platform_id") else {"player_id": None, "platform_id": d["platform_id"],
                                                 "name": d["name"], "position": d["position"]}
    row = next((r for r in plan["rows"] if r["player_id"] == first["player_id"]), {})
    return {"id": f"stream:{plan['position']}:{first['player_id']}", "kind": "stream",
            "title": f"Stream {first['name']}", "detail": plan["summary"] + (f" Drop {d['name']}." if out else ""),
            "player": {"player_id": first["player_id"], "name": first["name"], "position": plan["position"],
                       "team": row.get("team"), "proj": None, "injury": row.get("injury") or ""},
            "out": out, "position": plan["position"], "player_id": first["player_id"],
            "points": plan["gain"], "price": None, "trend": None, "win_delta": None, "compare": None}


# ---------------------------------------------------------------------------- receipts

def _kickoff(season: int, week: int, scoring) -> pd.DataFrame:
    """history.kickoff_view for a finished week, in this scoring."""
    def build():
        proj = state.projections(season, week, scoring, blend=False)
        prev = state.projections(season, week - 1, scoring, blend=False) if week > 1 else None
        out = history.known_out(load_injuries(season), load_roster_weekly(season), week)
        g = load_games()
        g = g[(g.season == season) & (g.week == week)]
        return history.kickoff_view(proj, prev, out, set(g.home_team) | set(g.away_team))
    return state.cached(("kickoff", season, week, json.dumps(scoring.to_dict(), sort_keys=True)), 86400, build)


def _matchups(key: str, lg, season: int, week: int) -> list[dict]:
    return state.cached(("matchups", key, season, week), 86400, lambda: sleeper.week_matchups(lg.league_id, week))


def _receipt_week(key: str, lg, season: int, week: int, meta: dict, exclude: set[str]) -> dict:
    """Every team's graded week (receipts.grade_week + verdict), each player's real points and each team's
    starters. A finished week never changes, so it is cached for a day (and dropped when the engine changes)."""
    vm = _vm()

    def build():
        tws = history.team_weeks(_matchups(key, lg, season, week))
        if not tws:
            return {"teams": {}, "points": {}, "starters": {}}
        kv = _kickoff(season, week, lg.scoring)
        slots = [s for s in lg.lineup_slots if s not in ("BENCH", "IR")]
        graded = {rid: receipts_mod.verdict(receipts_mod.grade_week(t, tws.get(t.opponent), slots, kv, meta, vm,
                                                                    seed=week, exclude=exclude))
                  for rid, t in tws.items()}
        return {"teams": graded, "points": {p: v for t in tws.values() for p, v in t.points.items()},
                "starters": {rid: set(t.starters) for rid, t in tws.items()}}
    return state.cached(("receipt_week", key, season, week), 86400, build)


def _real_points(season: int, scoring) -> dict[tuple[str, int], float]:
    """(gsis id, week) -> real points in this scoring, for players no team rostered that week."""
    def build():
        players, _, _ = state.history()
        p = players[players.season == season]
        return dict(zip(zip(p.player_id, p.week), fantasy_points(p, scoring)))
    return state.cached(("real_points", season, json.dumps(scoring.to_dict(), sort_keys=True)), 3600, build)


def _my_adds(txs: dict[int, list[dict]], team_id: str, season: int) -> list[dict]:
    """A team's completed waiver and free-agent adds, from the first week each player could play for it."""
    games = load_games()
    out = []
    for leg, rows in txs.items():
        for tx in rows:
            if tx.get("type") not in ("waiver", "free_agent") or tx.get("status") != "complete":
                continue
            drops_ = [p for p, r in (tx.get("drops") or {}).items() if str(r) == team_id]
            for pid, rid in (tx.get("adds") or {}).items():
                if str(rid) == team_id:
                    out.append({"player": pid, "drop": drops_[0] if drops_ else None, "type": tx["type"],
                                "week": history.effective_week(tx, leg, season, games),
                                "bid": (tx.get("settings") or {}).get("waiver_bid")})
    return out


def _graded_season(cache_id: str, lg, season: int, weeks: list[int], pool_week: int, exclude: set[str]) -> dict:
    """Every team's graded weeks of one league-season (`_receipt_week`), with the player lookup and the
    transactions they were built from. `cache_id` names the league-season in the caches."""
    # Sequential on purpose: state.cached holds its lock while a build runs, so worker threads calling it would
    # deadlock. Each call is ~0.1 s.
    ms = {w: _matchups(cache_id, lg, season, w) for w in weeks}
    txs = {w: sleeper.week_transactions(lg.league_id, w) for w in weeks}
    # Everyone who was on a roster or moved in a transaction, as {gsis, name, position}.
    pids = {s.platform_id for t in lg.teams.values() for s in t.roster}
    pids |= {p for x in ms.values() for m in x for p in m.get("players") or []}
    pids |= {p for x in txs.values() for tx in x for p in (tx.get("adds") or {}) | (tx.get("drops") or {})}
    ids, pm = id_map("sleeper_id", state.pool(season, pool_week)), sleeper.players_meta()
    meta = {p: sleeper.player_ref(p, pm, ids) for p in pids}
    done = {w: _receipt_week(cache_id, lg, season, w, meta, exclude) for w in weeks}
    played = [w for w in weeks if done[w]["teams"]]
    names = {t.team_id: t.name for t in lg.teams.values()}
    by_team = {t: [done[w]["teams"][t] | {"week": w} for w in played if t in done[w]["teams"]] for t in lg.teams}
    return {"done": done, "played": played, "meta": meta, "txs": txs, "names": names, "by_team": by_team}


@router.get("/leagues/{key}/receipts")
def receipts(key: str, team_id: str | None = None, season: int | None = None, week: int | None = None):
    """Receipts (ffproj.receipts): every finished regular-season week graded on what was known at kickoff,
    you against the model's lineup and against the league, plus your pickups judged over the next weeks.
    Sleeper only for now: it reads past weeks' matchups and transactions."""
    season, week = _when(season, week)
    lg = _league(key, season, week)
    if lg.platform != "sleeper":
        raise HTTPException(501, "Receipts read past weeks from Sleeper. ESPN leagues aren't supported yet.")
    team_id = _my_team(lg, team_id)

    def build():
        info = _season_info(key, season, week)
        weeks = list(range(1, min(week - 1, info.reg_season_end) + 1))
        g = _graded_season(key, lg, season, weeks, week, _safe(lambda: sleeper.taxi(lg.league_id), set()))
        done, played, meta, names = g["done"], g["played"], g["meta"], g["names"]
        mine = [w | {"opponent_name": names.get(w["opponent"], w["opponent"])} for w in g["by_team"].get(team_id, [])]
        hist_pts = _real_points(season, lg.scoring)

        def real(pid, w):
            if w not in played:
                return None
            v = done[w]["points"].get(pid)
            return v if v is not None else hist_pts.get(((meta.get(pid) or {}).get("gsis"), w))
        picks = receipts_mod.pickups(_my_adds(g["txs"], team_id, season),
                                     {w: _kickoff(season, w, lg.scoring) for w in played}, real,
                                     {w: done[w]["starters"].get(team_id, set()) for w in played},
                                     max(played, default=0), meta)
        table = receipts_mod.league_table(g["by_team"], names)
        return {"key": key, "name": lg.name, "platform": lg.platform, "season": season, "week": week,
                "team_id": team_id, "team": names[team_id], "teams": _team_list(lg),
                "season_summary": next((r for r in table if r["team_id"] == team_id), None),
                "weeks": sorted(mine, key=lambda w: -w["week"]), "league": table, "pickups": picks,
                "horizon": receipts_mod.HORIZON, "n_sims": receipts_mod.N_SIMS,
                "missing_weeks": [w for w in weeks if w not in played]}
    return state.clean(state.cached(("receipts", key, team_id, season, week), 900, build))


def _past_table(past: dict) -> dict:
    """A finished earlier season of a league, every manager graded (receipts.league_table). Kept for a week:
    nothing about it changes but the engine (whose updates drop the cache anyway)."""
    def build():
        end = past["reg_season_end"]
        plg = sleeper.load_league(past["league_id"], end, state.pool(past["season"], end))
        g = _graded_season(past["league_id"], plg, past["season"], list(range(1, end + 1)), end, set())
        return {"lg": plg, "table": receipts_mod.league_table(g["by_team"], g["names"])}
    return state.cached(("receipts_past", past["league_id"]), 7 * 86400, build)


@router.get("/leagues/{key}/receipts/baseline")
def receipts_baseline(key: str, team_id: str | None = None, season: int | None = None, week: int | None = None):
    """Your baseline: the same season grade for your earlier seasons in this league (Sleeper's previous_league_id
    chain), so this season can be read against it. Only seasons the projection model never saw while it was
    tuned (config.HOLDOUT_SEASONS) count: earlier ones would grade in the model's favor. You are matched to
    your earlier team by owner."""
    season, week = _when(season, week)
    lg = _league(key, season, week)
    if lg.platform != "sleeper":
        raise HTTPException(501, "Receipts read past weeks from Sleeper. ESPN leagues aren't supported yet.")
    team_id = _my_team(lg, team_id)
    owner = lg.teams[team_id].owner

    def build():
        pasts = state.cached(("past_seasons", lg.league_id), 86400,
                             lambda: sleeper.past_seasons(lg.league_id, receipts_mod.BASELINE_SEASONS))
        rows, skipped = [], []
        for p in pasts:
            if p["season"] not in HOLDOUT_SEASONS:
                skipped.append(p["season"])
                continue
            past = _past_table(p)
            mine = next((t.team_id for t in past["lg"].teams.values() if owner and t.owner == owner), None)
            r = next((x for x in past["table"] if x["team_id"] == mine), None)
            if r is None:
                skipped.append(p["season"])
                continue
            rows.append(r | {"season": p["season"], "league": p["name"], "teams": len(past["table"]),
                             "league_given_up": receipts_mod.median_given_up(past["table"])})
        return {"key": key, "team_id": team_id, "seasons": rows, "baseline": receipts_mod.baseline(rows),
                "skipped": skipped}
    return state.clean(state.cached(("receipts_baseline", key, team_id, season), 86400, build))


@router.get("/alerts")
def lineup_alerts(refresh: bool = False):
    """Starters in your saved leagues who are out, doubtful or questionable before kickoff, with a suggested swap.
    Served from the background checker (api.alerts_job); `refresh` forces a new check."""
    from api import alerts_job
    return state.clean(alerts_job.latest(0 if refresh else 120))


@router.get("/leagues/{key}/rosters")
def rosters(key: str, season: int | None = None, week: int | None = None):
    """Every team's roster with our and market values (the trade builder's player lists)."""
    season, week = _when(season, week)
    c = _season_ctx(key, season, week)
    lg = c["lg"]
    v = c["values"].drop_duplicates("player_id").set_index("player_id")
    cols = ["value", "market", "market_pts", "ros_pts", "this_week", "injury", "team", "ecr_pos_rank", "fc_value",
            "gap"]
    out = []
    for t in lg.teams.values():
        players = []
        for s in t.roster:
            r = v.loc[s.player_id] if s.player_id in v.index else None
            players.append({"platform_id": s.platform_id, "player_id": s.player_id, "name": s.name,
                            "position": s.position, "slot": s.slot,
                            **{k: (None if r is None else r.get(k)) for k in cols}})
        players.sort(key=lambda p: -(p["value"] or 0))
        out.append({"team_id": t.team_id, "name": t.name, "owner": t.owner, "players": players})
    mine = optimizer.find_my_team(lg, settings.load().get("sleeper_username"))
    return state.clean({"key": key, "name": lg.name, "season": season, "week": week, "my_team_id": mine,
                        "roster_size": lg.roster_size, "teams": out})


# ---------------------------------------------------------------------------- custom matchup

class MatchupIn(BaseModel):
    a: list[str]
    b: list[str]
    season: int | None = None
    week: int | None = None
    scoring: str | None = None
    league: str | None = None


@router.post("/matchup")
def custom_matchup(body: MatchupIn):
    season, week = _when(body.season, body.week)
    p, _ = _proj(season, week, body.scoring, body.league)
    vm = state.variance()
    if vm is None:
        raise HTTPException(503, "no variance model")
    la, lb = p[p.player_id.isin(body.a)], p[p.player_id.isin(body.b)]
    if la.empty or lb.empty:
        raise HTTPException(400, "both sides need at least one projected player")
    res = matchup(vm, la, lb)
    return {"win_a": round(res["win_a"], 4), "mean_a": round(res["mean_a"], 1), "mean_b": round(res["mean_b"], 1),
            "pct_a": res["pct_a"], "pct_b": res["pct_b"], "margin_sd": round(res["margin_sd"], 1),
            "hist": _hist(res["sims_a"], res["sims_b"]),
            "a": state.records(la, PLAYER_COLS), "b": state.records(lb, PLAYER_COLS)}


# ---------------------------------------------------------------------------- dashboard & model

ALERT_STATUSES = {"Out", "Doubtful", "IR", "Inactive", "BYE", "Questionable", "not on NFL roster", "unknown id"}


@router.get("/dashboard")
def dashboard(season: int | None = None, week: int | None = None):
    """One card per saved league: my matchup, win odds, and anything that needs attention."""
    season, week = _when(season, week)
    s = settings.load()
    cards = []
    for e in [x for x in s["leagues"] if x.get("sport", "nfl") == "nfl"]:
        key = settings.league_key(e)
        try:
            lg = _league(key, season, week)
            vm = state.variance()
            proj = state.projections(season, week, lg.scoring)
            mine = optimizer.find_my_team(lg, s.get("sleeper_username"))
            card = {"key": key, "name": lg.name, "platform": lg.platform, "my_team": None}
            if mine and vm is not None:
                opp_id = optimizer.opponent_of(lg, mine)
                res = optimizer.optimize(lg, lg.teams[mine], proj, vm, lg.teams[opp_id] if opp_id else None)
                best = res["max_win" if opp_id else "max_points"]
                starters = lineup_frame(lg.teams[mine], proj)
                alerts = starters[starters.injury.isin(ALERT_STATUSES)]
                card["my_team"] = {
                    "team_id": mine, "name": lg.teams[mine].name,
                    "opponent": lg.teams[opp_id].name if opp_id else None,
                    "opponent_proj": None if res["opponent_proj"] is None else round(res["opponent_proj"], 1),
                    "proj": round(res["current"].proj, 1), "win": res["current"].win,
                    "optimized_proj": round(best.proj, 1), "optimized_win": best.win,
                    "n_moves": len(optimizer.move_pairs(res, "max_win" if opp_id else "max_points")),
                    "alerts": state.records(alerts, ["slot", "name", "position", "team", "injury"]),
                }
            cards.append(state.clean(card))
        except Exception as err:  # one broken league must not break the dashboard
            cards.append({"key": key, "name": e.get("name", key), "platform": e["platform"], "error": str(getattr(err, "detail", err))})
    return {"season": season, "week": week, "leagues": cards}


@router.get("/model")
def model_report():
    path = ARTIFACT_DIR / "backtest_report.json"
    if not path.exists():
        raise HTTPException(404, "no backtest report: run scripts/run_backtest.py")
    rep = json.loads(path.read_text())
    doc = ROOT / "docs" / "METHODOLOGY.md"
    rep["methodology_md"] = doc.read_text(encoding="utf-8") if doc.exists() else ""
    return state.clean(rep)
