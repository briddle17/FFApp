"""Lock-in WeekState for ANY roster in a Sleeper NBA league, for the current week, plus the advisor report.

Sleeper's public API does not expose lock state, so everything here is reconstructed from what IS public. The
inferences (and how they fail) are listed in docs/METHODOLOGY.md "Basketball"; the short version:

  actual points   box scores (hoopR via ffproj.nba.data; ESPN /summary for games hoopR has not got yet) scored with
                  the league scoring. tf / ff (technicals, flagrants) are not in box scores, so a game can be 2-4
                  points higher than Sleeper's number; where Sleeper's `players_points` says what was credited we
                  use Sleeper's number for that game.
  started?        a roster's current starters are assumed to have been in their slot for every game of the week
                  unless Sleeper's undocumented `last_substituted_as_starter:regular:<season>:<week>` timestamp
                  says they were moved in later: a game that tipped BEFORE that timestamp was played from the
                  bench. A player on the bench now is treated as not started in any game (benching after a game
                  forfeits that game's lock anyway, rule 6). Failure: someone benched and re-started mid-week
                  looks like "started late" for earlier games. The timestamp also moves when a starter is re-slotted,
                  so if Sleeper credits a game the timestamp says he sat out, the credited number wins.
  slot            the slot a starter occupies now (Sleeper does not keep a history of slot moves).
  locks           inferred from a SERIES of reads of `players_points` (ffproj.nba.pointslog; one read proves
                  nothing: Sleeper shows the previous game for a while after a new one starts, and single reads can
                  be stale copies). With an older banked game and a newer started game that has tipped: credited
                  following the new game over >= 2 reads / 10 min -> unlocked; >= 6 reads / 45 min ALL still showing
                  the old score while the new game's points differ -> locked; else unknown (treated as unlocked).
                  Before the newer game tips nothing is inferred (the card is open until the deadline); once it
                  has tipped and the answer is still unknown the slot carries `lock_question` ("Did you lock X's
                  Mon 26?"). A finished week uses the consensus of the last reads and the earlier-game-match rule.
                  Manual locks (ffproj.nba.locks) override inference. Failure: no snapshots (the app was not
                  running) means unknown; a lock on the LATEST game cannot be told from "not locked yet".
  finished games with no box yet   fetched from ESPN; if even that fails the game is treated as in progress
                  (sampled), Sleeper's credited number fills it in when it is the latest started game, and a
                  warning says so.
"""
from __future__ import annotations

import datetime as dt
import time
from dataclasses import dataclass, field

import numpy as np
import pandas as pd
import requests

from . import espn, lockin
from . import model as M
from .model import fantasy
from . import locks as locks_mod
from .calendar import Game as CalGame, Schedule, to_eastern, week_range
from .lockin import Game, Player, WeekState
from .scoring import NbaScoring, score_line
from .sleeper import NbaLeague, NbaMatchup, NbaSpot, NbaTeam

TOL_UP = 4.01      # box score may exceed Sleeper's credited number by technicals / flagrants (-2 each)
TOL_DOWN = 1.01    # ... or fall short of it by a one-point stat correction
OVER_AFTER = dt.timedelta(hours=3.5)     # an NBA game (even with overtimes) is over this long after tipoff
POSITIONS = ("PG", "SG", "SF", "PF", "C")
EXPAND = {"G": ("PG", "SG"), "F": ("SF", "PF")}


# ------------------------------------------------------------------------------------------------- results

@dataclass
class Results:
    """What has actually happened in a week's games."""
    lines: dict = field(default_factory=dict)     # (athlete_id, game_id) -> {"points", "played", "live"}
    have: set = field(default_factory=set)        # games with a final box score (hoopR or ESPN)
    live: set = field(default_factory=set)        # games ESPN says are in progress
    source: dict = field(default_factory=dict)    # game_id -> "hoopR" | "espn"
    frac_left: dict = field(default_factory=dict)  # live game_id -> share of the game still to play (ESPN clock)
    missing: set = field(default_factory=set)     # tipped off, no box score anywhere
    warnings: list = field(default_factory=list)


def load_results(box: pd.DataFrame, games: list[CalGame], now: dt.datetime, scoring: NbaScoring,
                 fetch=espn.fetch_box) -> Results:
    """Box-score lines for the week's games that have tipped off. hoopR rows first; for each game that tipped
    off but has no hoopR rows, ESPN's /summary (`fetch`), so tonight's finished games are not "missing" until
    tomorrow's refresh. `now` is aware."""
    res = Results()
    ids = {g.game_id for g in games if g.tipoff <= now}
    rows = box[box["game_id"].isin(ids)]
    if len(rows):
        stats = pd.DataFrame({"pts": rows["points"], "reb": rows["rebounds"], "ast": rows["assists"],
                              "stl": rows["steals"], "blk": rows["blocks"], "tov": rows["turnovers"],
                              "tpm": rows["three_point_field_goals_made"]}).fillna(0).astype(float)
        fp = score_line(stats, scoring)
        for aid, gid, played, p in zip(rows["athlete_id"], rows["game_id"], rows["played"], fp):
            res.lines[(aid, gid)] = {"points": float(p), "played": bool(played), "live": False}
        res.have |= set(rows["game_id"])
        res.source.update({g: "hoopR" for g in set(rows["game_id"])})
    for g in sorted(ids - res.have):
        try:
            got = fetch(g)
        except requests.RequestException as err:
            res.missing.add(g)
            res.warnings.append(f"box score missing for game {g}: not in hoopR and ESPN failed ({err})")
            continue
        if got["state"] == "pre" or not got["rows"]:
            res.missing.add(g)
            res.warnings.append(f"box score missing for game {g}: tipped off, no box anywhere yet")
            continue
        live = not got["completed"]
        for r in got["rows"]:
            res.lines[(r["athlete_id"], g)] = {"points": float(score_line(r, scoring)),
                                               "played": not r["dnp"], "live": live, "row": r}
        if live:
            res.live.add(g)
            if got.get("frac_left") is not None:
                res.frac_left[g] = float(got["frac_left"])
        else:
            res.have.add(g)
            res.source[g] = "espn"
    espn_games = [g for g, s in res.source.items() if s == "espn"]
    if espn_games:
        res.warnings.append(f"{len(espn_games)} finished game(s) not in hoopR yet were scored from ESPN's box score")
    return res


def condition_live(x: np.ndarray, current: dict, frac_left: float | None, seed: int = 0) -> np.ndarray:
    """Final-game stat samples [sims, stats] for a game in progress, conditioned on what has happened.

    `x`: the model's full-game samples (stats as model.STATS). `current`: the running line (keys minutes pts reb ast stl
    blk tov tpm fgm fga ftm fta). `frac_left`: share of the game still to play from the game clock; None falls back to
    1 - minutes played / projected minutes, floored at 0. He has played, so sims in which the model had him
    sit out are replaced by ones where he played. The rest of the game is each counting stat THINNED:
    Binomial(sampled full-game count, frac_left) (makes and attempts separately, points rebuilt from them), so
    final >= current for every counting stat, the remainder keeps the model's correlations and its fat tails, and
    DD / TD / 40+ / 50+ come out right from current + remaining. E[final] = current + frac_left x E[full game]."""
    rng = np.random.default_rng(seed)
    x = np.asarray(x, np.float32)
    mn = x[:, M.S_IDX["min"]]
    ok = np.flatnonzero(mn > 0)
    if len(ok) and len(ok) < len(x):
        pick = np.arange(len(x))
        bad = np.flatnonzero(mn <= 0)
        pick[bad] = ok[np.arange(len(bad)) % len(ok)]
        x = x[pick]
        mn = x[:, M.S_IDX["min"]]
    proj_min = float(mn[mn > 0].mean()) if (mn > 0).any() else 30.0
    r = frac_left if frac_left is not None else max(0.0, 1.0 - float(current.get("minutes", 0.0)) / proj_min)
    r = float(min(1.0, max(0.0, r)))
    g = lambda k: x[:, M.S_IDX[k]].astype(np.int64)
    thin = lambda v: rng.binomial(np.maximum(v, 0), r)
    out = np.zeros_like(x)
    ftm = thin(g("ftm"))
    # three-pointers are a subset of the field goals: thin the 3s and the 2s apart so points = 2 x 2s + 3 x 3s + ft
    m3 = thin(g("tpm"))
    m2 = thin(np.maximum(g("fgm") - g("tpm"), 0))
    cur = lambda k: float(current.get(k, 0.0))
    out[:, M.S_IDX["min"]] = cur("minutes") + r * x[:, M.S_IDX["min"]]
    out[:, M.S_IDX["tpm"]] = cur("tpm") + m3
    out[:, M.S_IDX["fgm"]] = cur("fgm") + m2 + m3
    out[:, M.S_IDX["ftm"]] = cur("ftm") + ftm
    out[:, M.S_IDX["pts"]] = cur("pts") + 2 * m2 + 3 * m3 + ftm
    for k in ("reb", "ast", "stl", "blk", "tov", "fga", "fta"):
        out[:, M.S_IDX[k]] = cur(k) + thin(g(k))
    return out


class Samples:
    """Fantasy-point samples [sims] per (athlete, game) for a scoring, from a model.Projection."""

    def __init__(self, proj, scoring: NbaScoring):
        self.proj = proj
        self.fp = proj.fantasy(scoring)
        self.scoring = scoring
        self.n = self.fp.shape[1]

    def get(self, aid: str, gid: str):
        i = self.proj.row(aid, gid)
        return None if i is None else self.fp[i]

    def conditioned(self, aid: str, gid: str, current: dict, frac_left: float | None, seed: int = 0):
        """Fantasy-point samples of a game IN PROGRESS: what he has already done plus the rest of the game (see
        `condition_live`). None without a projection."""
        i = self.proj.row(aid, gid)
        if i is None:
            return None
        return fantasy(condition_live(self.proj.samples[i], current, frac_left, seed), self.scoring)

    def p_play(self, aid: str, gid: str):
        i = self.proj.row(aid, gid)
        return None if i is None else float(self.proj.rows["p_play"].iloc[i])


# --------------------------------------------------------------------------------------------- per player

@dataclass
class GameRec:
    game_id: str
    tip: dt.datetime            # naive US Eastern
    opp: str
    home: bool
    status: str                 # final | live | no_box | future
    points: float | None = None
    started: bool = False
    partial: float | None = None    # live game running total, for display
    frac_left: float | None = None  # live game: share of the game still to play (ESPN clock), None = unknown
    samples: np.ndarray | None = None
    p_play: float | None = None


@dataclass
class PlayerWeek:
    pid: str
    name: str
    team: str | None
    positions: tuple
    aid: str | None
    slot_idx: int | None            # starting slot index now, None = bench
    slot: str | None
    injury: str | None
    credited: float | None          # Sleeper's players_points
    games: list = field(default_factory=list)
    lock: dict | None = None        # {"game_idx", "source": "inferred"|"manual", "confidence", "note"}
    notes: list = field(default_factory=list)
    question: str | None = None     # "Sleeper still shows an earlier score; tell us if you locked it"
    injury_info: dict | None = None  # injuries.player_injury(): plain-word status, news, minutes cap (None = healthy)
    certainty: str = "sure"          # how sure the lock state is: "sure" | "inferred" (read from snapshots) | "unknown"


@dataclass
class TeamWeek:
    team_id: str
    name: str
    state: WeekState
    players: dict                   # pid -> PlayerWeek
    banked: float                   # Sleeper's matchup points right now
    warnings: list = field(default_factory=list)


def _positions(spot: NbaSpot) -> tuple:
    out = []
    for p in spot.positions or [spot.position]:
        out += list(EXPAND.get(p, (p,)))
    return tuple(dict.fromkeys(p for p in out if p in POSITIONS))


def _match(points: float | None, credited: float) -> int:
    """2 = exact, 1 = within the technical / correction tolerance, 0 = no."""
    if points is None:
        return 0
    d = points - credited
    if abs(d) < 0.01:
        return 2
    return 1 if -TOL_DOWN <= d <= TOL_UP else 0


UNLOCK_SNAPS, UNLOCK_SPAN = 1, 0      # one read of his new game's score is proof: a locked slot never shows it
LOCK_SNAPS, LOCK_SPAN = 6, 2700       # ... "he still shows the old score during the new game" (45 min)
CONSENSUS = 5                         # finished week: the last few reads, not one


def _tip_ts(r: GameRec) -> float:
    from .calendar import _aware
    return _aware(r.tip).timestamp()


def infer_lock(credited: float | None, started: list[GameRec], now_ts: float | None = None,
               snaps: list | None = None, week_over: bool = False) -> dict:
    """Which started game (if any) is locked. `started` = the player's games played while starting, in tipoff
    order; `snaps` = [(unix ts, credited)] polls at which he was a starter (ffproj.nba.pointslog); `week_over` = no
    game of the week is left. Returns {"state": "unlocked" | "locked" | "unknown", "rec", "confidence", "note",
    "asked": bool}; `asked` = a newer started game has tipped (his lock deadline for the older one has passed) and the
    answer is still unknown, so the UI should ask the user once.

    Sleeper shows the previous game's score for an unlocked player for a while after a new game starts, and single
    reads of the matchups endpoint can be stale copies, so ONE read proves nothing. With an older banked game G_old
    (credited equals it) and a newer started game G_new that has tipped:
      * UNLOCKED if at least 1 snapshot after G_new tipped shows credited following G_new (its
        final score, or <= its running total and not G_old's score) while he has points in G_new;
      * LOCKED on G_old if at least 6 snapshots spanning >= 45 minutes after G_new tipped ALL show credited == G_old
        (none shows anything else) while his G_new points differ from G_old by more than the tolerance;
      * otherwise UNKNOWN (treated as unlocked). Before G_new tips nothing can be inferred and the card is simply
        open until the deadline.
    A finished week has no lag: the earlier-game rule is applied to the consensus (mode) of the last few reads."""
    none = {"state": "unlocked", "rec": None, "confidence": "n/a", "note": "", "asked": False}
    if credited is None or not started:
        return none
    snaps = sorted(snaps or [])
    if week_over and snaps:
        vals = [round(c, 1) for _, c in snaps[-CONSENSUS:]]
        credited = max(set(vals), key=vals.count)
    latest = started[-1]
    finals = [r for r in started if r.status == "final"]
    exact = [r for r in finals if _match(r.points, credited) == 2]
    near = [r for r in finals if _match(r.points, credited) == 1]
    hit, conf = (exact, "exact") if exact else (near, "approximate")
    if latest.status == "final" and hit == [latest]:
        return {**none, "confidence": conf}
    if not hit:
        if latest.status != "final":
            return none                                   # the open game's running total
        return {"state": "unknown", "rec": None, "confidence": "mismatch", "asked": False,
                "note": f"credited {credited:g} matches none of his started games "
                        f"({', '.join(f'{r.points:g}' for r in finals)})"}
    old = [r for r in hit if r is not latest]
    if latest in hit or len(old) > 1:
        return {"state": "unknown", "rec": None, "confidence": "ambiguous", "asked": False,
                "note": f"credited {credited:g} equals more than one started game: cannot tell if locked"}
    g_old = old[0]
    if week_over:
        return {"state": "locked", "rec": g_old, "confidence": conf, "asked": False,
                "note": f"credited {credited:g} equals his {g_old.tip:%a} game, not his latest, in a finished week "
                        f"({conf} match" + (f", last {min(len(snaps), CONSENSUS)} reads agree)" if snaps else ", one read)")}
    new_pts = latest.points if latest.status == "final" else latest.partial
    tip = _tip_ts(latest)
    after = [(t, c) for t, c in snaps if t >= tip]
    tol = TOL_UP

    def tracking(c):
        if latest.status == "final":
            return abs(c - new_pts) <= tol and abs(c - g_old.points) > tol / 2
        return c <= new_pts + tol and abs(c - g_old.points) > tol / 2

    asked = {"asked": now_ts is None or now_ts >= tip}
    if new_pts is not None and new_pts > tol:
        trk = [t for t, c in after if tracking(c)]
        if len(trk) >= UNLOCK_SNAPS and trk[-1] - trk[0] >= UNLOCK_SPAN:
            return {**none, "confidence": "snapshots", "note": f"credited is following his {latest.tip:%a} game"}
    if (new_pts is not None and abs(new_pts - g_old.points) > tol and len(after) >= LOCK_SNAPS
            and after[-1][0] - after[0][0] >= LOCK_SPAN and all(_match(g_old.points, c) for _, c in after)):
        return {"state": "locked", "rec": g_old, "confidence": "snapshots", "asked": False,
                "note": f"{len(after)} reads over {int((after[-1][0] - after[0][0]) / 60)} min after his "
                        f"{latest.tip:%a} game began still show {g_old.points:g} from his {g_old.tip:%a} game, "
                        f"while that game is at {new_pts:g}"}
    return {"state": "unknown", "rec": g_old, "confidence": "unsettled", **asked,
            "note": f"Sleeper still shows {credited:g} from his {g_old.tip:%a} game, but there are not enough "
                    "reads yet to tell a lock from Sleeper lagging"}


def build_team_week(team: NbaTeam, matchup: NbaMatchup | None, league: NbaLeague, week: int, now: dt.datetime,
                    schedule: Schedule, results: Results, samples: Samples | None, mapping: dict,
                    substituted: dict | None, manual_locks: list | None = None, n_sims: int = 500,
                    snaplog: dict | None = None) -> TeamWeek:
    """Assemble one roster's lockin.WeekState. `now` is aware. `substituted`: Sleeper's pid -> epoch ms of the last
    move into a starting slot this week (None = unavailable: everyone is then assumed to have started all week).
    `manual_locks`: ffproj.nba.locks rows (apply to the user's own roster only). `snaplog`: pointslog.load(week)."""
    warn = []
    spots = {s.player_id: s for s in team.roster}
    starters = list(matchup.starters) if matchup and matchup.starters else [
        s.player_id for s in team.roster if s.starter]
    credited = matchup.players_points if matchup else {}
    slot_of = {pid: i for i, pid in enumerate(starters) if pid and pid != "0"}
    if substituted is None:
        warn.append("Sleeper substitution times unavailable: every current starter is assumed to have started "
                    "every game this week")
    players, engine = {}, []
    now_et = to_eastern(now).replace(tzinfo=None)
    wk_games = schedule.week_games(week)
    week_over = bool(wk_games) and all(g.tipoff + OVER_AFTER < now for g in wk_games)
    for pid, spot in spots.items():
        if spot.slot in ("IR", "TAXI"):
            continue
        aid = mapping.get(pid)
        idx = slot_of.get(pid)
        pw = PlayerWeek(pid, spot.name, spot.team, _positions(spot), aid, idx,
                        league.slots[idx] if idx is not None and idx < len(league.slots) else None,
                        spot.injury_status, credited.get(pid) if idx is not None else None)
        if aid is None:
            pw.notes.append("no ESPN id match: no box scores or projection")
            warn.append(f"{spot.name} could not be matched to an ESPN player (no projection)")
        sub_ts = (substituted or {}).get(pid)
        for g in schedule.games_in_week(spot.team, week) if spot.team else []:
            line = results.lines.get((aid, g.game_id)) if aid else None
            tip = to_eastern(g.tipoff).replace(tzinfo=None)
            rec = GameRec(g.game_id, tip, g.opponent(spot.team), g.home == spot.team, "future")
            if g.tipoff <= now:
                if g.game_id in results.have:
                    if line is None or not line["played"]:
                        continue                       # DNP, or not on his team's box (traded): no game
                    rec.status, rec.points = "final", line["points"]
                elif g.game_id in results.live:
                    rec.status = "live"
                    rec.partial = line["points"] if line and line["played"] else None
                    rec.frac_left = results.frac_left.get(g.game_id)
                    if line is not None and not line["played"]:
                        continue
                else:       # tipped off, no box anywhere: still on (ESPN lags tipoff) unless it must be over
                    rec.status = "no_box" if now - g.tipoff > OVER_AFTER else "live"
            rec.started = (idx is not None and rec.status != "future"
                           and (sub_ts is None or sub_ts / 1000.0 <= g.tipoff.timestamp()))
            if rec.status in ("live", "no_box", "future"):
                rec.samples = samples.get(aid, g.game_id) if samples and aid else None
                row = line.get("row") if line else None
                if rec.status == "live" and row is not None and samples and aid:
                    cond = samples.conditioned(aid, g.game_id, {**row, "minutes": row["minutes"]},
                                               results.frac_left.get(g.game_id))
                    if cond is not None:
                        rec.samples = cond
                rec.p_play = samples.p_play(aid, g.game_id) if samples and aid else None
                if rec.samples is None:
                    rec.samples = np.zeros(n_sims)
                    if aid:
                        pw.notes.append(f"no projection for {g.game_id}")
            pw.games.append(rec)
        players[pid] = pw
    manual = {m["player_id"]: m for m in (manual_locks or []) if m["week"] == week}
    for pw in players.values():
        if pw.slot_idx is None:
            continue
        started = [r for r in pw.games if r.started]
        if pw.credited and not any(r.status != "final" for r in started) and not any(
                _match(r.points, pw.credited) for r in started):
            # Sleeper credits a game the substitution time says he sat out: the timestamp moves when a starter is
            # re-slotted (or locked), so trust the credited number and treat that game as started.
            hit = [r for r in pw.games if r.status == "final" and not r.started and _match(r.points, pw.credited) == 2]
            if len(hit) == 1:
                hit[0].started = True
                pw.notes.append(f"treated as started on {hit[0].tip:%a}: credited {pw.credited:g} equals that game")
                started = [r for r in pw.games if r.started]
        inf = infer_lock(pw.credited, started, now.timestamp(), (snaplog or {}).get((team.team_id, pw.pid)),
                         week_over)
        pw.certainty = ("unknown" if inf["state"] == "unknown" else
                        "inferred" if inf["confidence"] == "snapshots" else "sure")
        last = started[-1] if started else None
        if (last is not None and inf["state"] == "unlocked" and last.status == "final"
                and _match(last.points, pw.credited or 0.0) == 1 and pw.credited is not None):
            last.points = pw.credited                   # Sleeper's number includes technicals / corrections
        if started and started[-1].status == "no_box" and inf["state"] == "unlocked" and pw.credited is not None:
            started[-1].points = pw.credited          # box lag fallback: credited IS his latest started game
            started[-1].status = "final"
            pw.notes.append("final game scored from Sleeper's credited number (no box score yet)")
            warn.append(f"{pw.name}: latest game has no box score yet; used Sleeper's credited {pw.credited:g}")
        row = manual.get(pw.pid)
        if row:
            hit = [r for r in started if r.tip.date().isoformat() == row["game_date"] and r.status == "final"]
            if hit:
                hit[0].points = float(row["points"])
                pw.lock = {"game": hit[0], "source": "manual", "confidence": "recorded",
                           "note": "recorded by you"}
                continue
            warn.append(f"manual lock for {pw.name} on {row['game_date']} matches no game he started: ignored")
        if inf["state"] == "locked":
            inf["rec"].points = pw.credited
            pw.lock = {"game": inf["rec"], "source": "inferred", "confidence": inf["confidence"],
                       "note": inf["note"]}
            warn.append(f"lock inferred for {pw.name} ({inf['confidence']}): {inf['note']}")
        elif inf["state"] == "unknown" and inf["confidence"] == "mismatch" and pw.credited == 0:
            # Sleeper credits 0 to a starter who only played from the bench: the substitution time was missing /
            # wrong (a free-agent add straight into a slot sets none), so those games were not started.
            for r in started:
                r.started = False
            pw.notes.append("credited 0 although he played: treated as moved into his slot after those games")
        elif inf["state"] == "unknown" and inf["confidence"] == "unsettled":
            if inf["asked"]:          # his next game has tipped: the lock deadline passed with no answer
                pw.question = (f"Did you lock {pw.name}'s {inf['rec'].tip:%a} {inf['rec'].points:g}? Sleeper still "
                               "shows it, but there is not enough history to tell a lock from a lagging score")
            pw.notes.append(inf["note"])
        elif inf["state"] == "unknown":
            pw.notes.append(inf["note"])
            warn.append(f"{pw.name}: {inf['note']}")
    locks, eng_players = {}, []
    for pw in players.values():
        if pw.slot_idx is None and not any(r.status != "final" for r in pw.games):
            continue                                      # bench with nothing left this week
        games = []
        for r in pw.games:
            if r.status == "final":
                games.append(Game(r.tip, "final", points=r.points, started=r.started,
                                  slot=pw.slot_idx if r.started else None))
            elif r.status == "future":
                games.append(Game(r.tip, "future", samples=r.samples))
            else:
                games.append(Game(r.tip, "in_progress", started=r.started,
                                  slot=pw.slot_idx if r.started else None, samples=r.samples))
        if pw.lock:
            gi = pw.games.index(pw.lock["game"])
            locks[pw.slot_idx] = (pw.pid, gi)
        eng_players.append(Player(pw.pid, pw.positions or POSITIONS, games))
    state = WeekState(eng_players, now_et, locks, tuple(league.slots))
    return TeamWeek(team.team_id, team.name, state, players, matchup.points if matchup else 0.0, warn)


# ------------------------------------------------------------------------------------------------- report

def _band(x: np.ndarray) -> dict:
    return {"mean": round(float(x.mean()), 1), "p10": round(float(np.quantile(x, 0.1)), 1),
            "p90": round(float(np.quantile(x, 0.9)), 1)}


def _game_json(r: GameRec) -> dict:
    out = {"game_id": r.game_id, "date": r.tip.date().isoformat(), "tip": r.tip.isoformat(timespec="minutes"),
           "opp": r.opp, "home": r.home, "status": r.status, "points": r.points, "started": r.started,
           "partial": r.partial, "frac_left": None if r.frac_left is None else round(r.frac_left, 3), "p_play": None if r.p_play is None else round(r.p_play, 3)}
    out["proj"] = _band(r.samples) if r.samples is not None else None
    return out


def _slot_rows(tw: TeamWeek, league: NbaLeague, lineup: dict | None = None) -> list[dict]:
    """One row per starting slot: who is in it and what state it is in."""
    by_slot = {pw.slot_idx: pw for pw in tw.players.values() if pw.slot_idx is not None}
    rows = []
    for i, slot in enumerate(league.slots):
        pw = by_slot.get(i)
        if pw is None:
            rows.append({"index": i, "slot": slot, "player": None, "state": "empty", "credited": None,
                         "locked_game": None, "games": [], "lock_question": None,
                         "lock_question_applies": False, "notes": []})
            continue
        started = [r for r in pw.games if r.started]
        if pw.lock:
            state = "locked"
        elif any(r.status in ("live", "no_box") and r.started for r in pw.games):
            state = "live"
        elif started and started[-1].status == "final":
            state = "pending" if any(r.status == "future" for r in pw.games) else "open"
        else:
            state = "open"
        lg = pw.lock["game"] if pw.lock else None
        rows.append({
            "index": i, "slot": slot,
            "player": {"id": pw.pid, "name": pw.name, "team": pw.team, "positions": list(pw.positions),
                       "injury": pw.injury, "injury_info": pw.injury_info},
            "state": state, "credited": pw.credited,
            "locked_game": None if lg is None else {**_game_json(lg), "source": pw.lock["source"],
                                                    "confidence": pw.lock["confidence"], "inferred": pw.lock["source"] == "inferred",
                                                    "note": pw.lock["note"]},
            "games": [_game_json(r) for r in pw.games],
            "lock_question": pw.question, "lock_question_applies": pw.question is not None, "notes": pw.notes,
            "lock_certainty": pw.certainty})
    return rows


def lockin_report(league: NbaLeague, me: TeamWeek, opp: TeamWeek, week: int, now: dt.datetime, results: Results,
                  freshness: dict | None = None, policy: str = "rollout", adv=None) -> dict:
    """The advisor output for `me` vs `opp` as JSON-ready data (docs/NBA_API.md). `adv`: a finished
    lockin.Advice (the matchup and waiver views share it, so every page quotes the same numbers)."""
    t0 = time.time()
    if adv is None:
        adv = lockin.advise(me.state, opp.state, policy=policy, names={pw.pid: pw.name for pw in me.players.values()})
    name = {pw.pid: pw for pw in me.players.values()}
    recs = []
    for a in adv.locks:
        pw = name[a.pid]
        rec = pw.games[a.game_idx]
        recs.append({"slot_index": pw.slot_idx, "slot": pw.slot, "player_id": a.pid, "name": pw.name,
                     "game": _game_json(rec), "score": round(a.score, 1), "action": a.action,
                     "ev_action": a.ev_action, "threshold_action": a.thr_action,
                     "bench_option": None if a.alt_pid is None else {
                         "player_id": a.alt_pid, "name": name[a.alt_pid].name if a.alt_pid in name else a.alt_pid,
                         "mean": round(a.alt_mean, 1), "tip": a.alt_day.isoformat(timespec="minutes")},
                     "lock_question_applies": pw.question is not None, "lock_question": pw.question,
                     "lock_certainty": pw.certainty,
                     "p_win_lock": round(a.p_win_lock, 4),
                     "p_win_wait": round(a.p_win_wait, 4), "p_win_defer": round(a.p_win_defer, 4),
                     "ev_lock": round(a.ev_lock, 2), "ev_wait": round(a.ev_wait, 2), "v_next": round(a.v_next, 2),
                     "deadline": None if a.deadline is None else a.deadline.isoformat(timespec="minutes"),
                     "reason": a.reason})
    lineup = [{"slot_index": i, "slot": league.slots[i], "player_id": pid, "name": me.players[pid].name}
              for i, pid in sorted(adv.lineup.items())]
    warnings = list(dict.fromkeys(results.warnings + me.warnings + [f"opponent: {w}" for w in opp.warnings]))
    bench = [{"player": {"id": pw.pid, "name": pw.name, "team": pw.team, "positions": list(pw.positions),
                         "injury": pw.injury, "injury_info": pw.injury_info}, "games": [_game_json(r) for r in pw.games]}
             for pw in me.players.values() if pw.slot_idx is None and pw.games]
    return {"league": league.name, "season": league.season, "week": week,
            "now": to_eastern(now).replace(tzinfo=None).isoformat(timespec="minutes"),
            "me": {"roster_id": me.team_id, "name": me.name, "banked": round(me.banked, 1)},
            "opponent": {"roster_id": opp.team_id, "name": opp.name, "banked": round(opp.banked, 1)},
            "p_win": round(adv.p_win, 4), "total": {k: round(v, 1) for k, v in adv.total.items()},
            "opp_total": None if adv.opp_total is None else {k: round(v, 1) for k, v in adv.opp_total.items()},
            "slots": _slot_rows(me, league), "opponent_slots": _slot_rows(opp, league),
            "recommendations": recs, "lineup": {"day": None if adv.lineup_day is None else adv.lineup_day.isoformat(),
                                                "slots": lineup},
            "bench": bench, "warnings": warnings,
            "freshness": {**(freshness or {}), "advise_seconds": round(time.time() - t0, 2),
                          "box_sources": sorted(set(results.source.values())),
                          "games_missing_box": sorted(results.missing)}}
