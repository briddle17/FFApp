# Basketball API (`/api/nba`)

Contract for the web app. Basketball is the sport id `nba` (`GET /api/sports` lists it: features `lockin`,
`projections`, `players`, `leagues`; positions PG SG SF PF C; scoring preset "League").
The engine behind it is described in `docs/METHODOLOGY.md` (section 14) and `ffproj/nba/`.

Conventions: JSON never carries NaN (null instead); dates are US Eastern; times are naive ISO strings in US
Eastern (`2026-11-18T19:00` = 7:00 pm ET); `week` is the Sleeper week (Monday to Sunday, week 1 starts at the
season opener). Saving a league: `POST /api/leagues` with `{"platform": "sleeper", "league_id": "...", "sport": "nba"}`
(football ignores leagues of other sports, and the other way round: a basketball key on `/api/nfl/...` is a 404).
Your roster is found through the saved `sleeper_username` (`PATCH /api/settings`).

## Same shapes as football (existing pages work)

| Endpoint | Notes |
| --- | --- |
| `GET /projections?season&week&scoring&league` | `{season, week, scoring, players: PlayerRow[]}`. `scoring` is a preset name, `league` a saved league key (wins). One row per player with a game left this week. `proj` = mean fantasy points of ONE game averaged over his remaining games (a starter slot scores one game); `p10 p50 p90` one game; `p_play` mean P(plays); extra fields `games` (games left), `ev_lock` (value of a starter slot if locked optimally, see below), `min` (projected minutes). Football-only columns are present and null. `player_id` is the Sleeper id. |
| `GET /players/{id}?season&week&scoring&league` | `{player, breakdown, game_log, nba}`. `breakdown` nulls (football fields); `game_log` rows have `points, minutes, pts reb ast stl blk tov tpm` and null football columns; `nba.upcoming[]` per game `{game_id, tipoff, opp, home, p_play, mean, p10, p90, events: {dd, td, p40, p50}}`. 404 if he has no game left this week. |
| `GET /players/{id}/history` | empty history (no projection snapshots yet). |
| `GET /leagues/lookup?username` | the user's Sleeper NBA leagues `{league_id, name, platform, saved}`. |
| `GET /leagues/{key}?week` | `{key, name, season, week, scoring, lineup_slots, my_team_id, teams: [{team_id, name, owner, wins, losses, ties, points_for}], matchups: [{a: {team_id, name, points}, b: {...}, is_mine}]}` (current scores, no win odds: use `/lockin`). |

## `GET /lockin?league=<key>&roster=<id>&week=<n>&sims=500&policy=rollout&fresh=false`

Advice for `roster` (default: the saved username's roster) against its opponent this week. `sims` 100-2000;
`policy` `rollout` (win-probability lookahead; the recommended one), `ev` (expected-points threshold), `never`, `first`;
`fresh=true` bypasses the 2-minute cache. Errors: 404 unknown / non-basketball league, 400 no roster / no opponent, 502 data
unavailable. Typical latency: 4 s uncached once the inputs are warm, 14 s on a cold start, a few ms cached.

### Example (synthetic two-slot league, Tuesday night: the first slot shows `lock_question` because Tuesday's game ended only hours ago)

```json
{
 "league": "Test League",
 "season": 2026,
 "week": 5,
 "now": "2026-11-17T23:00",
 "me": {
  "roster_id": "1",
  "name": "me",
  "banked": 39.0
 },
 "opponent": {
  "roster_id": "2",
  "name": "rival",
  "banked": 28.0
 },
 "p_win": 1.0,
 "total": {
  "mean": 36.0,
  "sd": 0.0,
  "q05": 36.0,
  "q25": 36.0,
  "q50": 36.0,
  "q75": 36.0,
  "q95": 36.0
 },
 "opp_total": {
  "mean": 30.0,
  "sd": 0.0,
  "q05": 30.0,
  "q25": 30.0,
  "q50": 30.0,
  "q75": 30.0,
  "q95": 30.0
 },
 "slots": [
  {
   "index": 0,
   "slot": "PG",
   "player": {
    "id": "p1",
    "name": "Pat One",
    "team": "LAL",
    "positions": [
     "PG"
    ],
    "injury": null
   },
   "state": "pending",
   "credited": 15.0,
   "locked_game": null,
   "games": [
    {
     "game_id": "g_lal_mon",
     "date": "2026-11-16",
     "tip": "2026-11-16T19:00",
     "opp": "BOS",
     "home": true,
     "status": "final",
     "points": 15.0,
     "started": true,
     "partial": null,
     "p_play": null,
     "proj": null
    },
    {
     "game_id": "g_lal_tue",
     "date": "2026-11-17",
     "tip": "2026-11-17T19:00",
     "opp": "BKN",
     "home": true,
     "status": "final",
     "points": 10.0,
     "started": true,
     "partial": null,
     "p_play": null,
     "proj": null
    }
   ],
   "lock_question": "Sleeper still shows an earlier score (15 from Mon); tell us if you locked it",
   "notes": []
  },
  {
   "index": 1,
   "slot": "SG",
   "player": {
    "id": "p2",
    "name": "Sam Two",
    "team": "BOS",
    "positions": [
     "SG"
    ],
    "injury": "Questionable"
   },
   "state": "pending",
   "credited": 24.0,
   "locked_game": null,
   "games": [
    {
     "game_id": "g_lal_mon",
     "date": "2026-11-16",
     "tip": "2026-11-16T19:00",
     "opp": "LAL",
     "home": false,
     "status": "final",
     "points": 24.0,
     "started": true,
     "partial": null,
     "p_play": null,
     "proj": null
    },
    {
     "game_id": "g_bos_wed",
     "date": "2026-11-18",
     "tip": "2026-11-18T19:00",
     "opp": "ATL",
     "home": true,
     "status": "future",
     "points": null,
     "started": false,
     "partial": null,
     "p_play": 0.95,
     "proj": {
      "mean": 12.0,
      "p10": 12.0,
      "p90": 12.0
     }
    }
   ],
   "lock_question": null,
   "notes": []
  }
 ],
 "opponent_slots": [
  {
   "index": 0,
   "slot": "PG",
   "player": {
    "id": "p3",
    "name": "Tom Three",
    "team": "BOS",
    "positions": [
     "PG"
    ],
    "injury": null
   },
   "state": "pending",
   "credited": 10.0,
   "locked_game": null,
   "games": [
    {
     "game_id": "g_lal_mon",
     "date": "2026-11-16",
     "tip": "2026-11-16T19:00",
     "opp": "LAL",
     "home": false,
     "status": "final",
     "points": 10.0,
     "started": true,
     "partial": null,
     "p_play": null,
     "proj": null
    },
    {
     "game_id": "g_bos_wed",
     "date": "2026-11-18",
     "tip": "2026-11-18T19:00",
     "opp": "ATL",
     "home": true,
     "status": "future",
     "points": null,
     "started": false,
     "partial": null,
     "p_play": 0.95,
     "proj": {
      "mean": 12.0,
      "p10": 12.0,
      "p90": 12.0
     }
    }
   ],
   "lock_question": null,
   "notes": []
  }
 ],
 "recommendations": [
  {
   "slot_index": 1,
   "slot": "SG",
   "player_id": "p2",
   "name": "Sam Two",
   "game": {
    "game_id": "g_lal_mon",
    "date": "2026-11-16",
    "tip": "2026-11-16T19:00",
    "opp": "LAL",
    "home": false,
    "status": "final",
    "points": 24.0,
    "started": true,
    "partial": null,
    "p_play": null,
    "proj": null
   },
   "score": 24.0,
   "action": "LOCK",
   "ev_action": "LOCK",
   "p_win_lock": 1.0,
   "p_win_wait": 0.0,
   "p_win_defer": 1.0,
   "ev_lock": 36.0,
   "ev_wait": 24.0,
   "v_next": 12.0,
   "deadline": "2026-11-18T19:00",
   "reason": "Banked 24.0 vs value of playing on 12.0 (EV threshold -> LOCK). P(win) lock 100.0% vs wait 0.0%; expected week points 36.0 vs 24.0. Deadline Wed 19:00; deciding later (defer) gives 100.0%."
  },
  {
   "slot_index": 0,
   "slot": "PG",
   "player_id": "p1",
   "name": "Pat One",
   "game": {
    "game_id": "g_lal_tue",
    "date": "2026-11-17",
    "tip": "2026-11-17T19:00",
    "opp": "BKN",
    "home": true,
    "status": "final",
    "points": 10.0,
    "started": true,
    "partial": null,
    "p_play": null,
    "proj": null
   },
   "score": 10.0,
   "action": "WAIT",
   "ev_action": "WAIT",
   "p_win_lock": 1.0,
   "p_win_wait": 1.0,
   "p_win_defer": 1.0,
   "ev_lock": 34.0,
   "ev_wait": 36.0,
   "v_next": 12.0,
   "deadline": "2026-11-19T19:00",
   "reason": "Banked 10.0 vs value of playing on 12.0 (EV threshold -> WAIT). P(win) lock 100.0% vs wait 100.0%; expected week points 34.0 vs 36.0. Deadline Thu 19:00; deciding later (defer) gives 100.0%."
  }
 ],
 "lineup": {
  "day": "2026-11-18",
  "slots": []
 },
 "bench": [
  {
   "player": {
    "id": "p5",
    "name": "Bo Five",
    "team": "LAL",
    "positions": [
     "PG",
     "SG"
    ],
    "injury": null
   },
   "games": [
    {
     "game_id": "g_lal_thu",
     "date": "2026-11-19",
     "tip": "2026-11-19T19:00",
     "opp": "MIA",
     "home": true,
     "status": "future",
     "points": null,
     "started": false,
     "partial": null,
     "p_play": 0.95,
     "proj": {
      "mean": 12.0,
      "p10": 12.0,
      "p90": 12.0
     }
    }
   ]
  }
 ],
 "warnings": [],
 "freshness": {
  "box_through": "2026-11-17",
  "model_fitted_on": "2026-11-17",
  "n_sim": 300,
  "advise_seconds": 0.01,
  "box_sources": [
   "hoopR"
  ],
  "games_missing_box": []
 }
}
```

### Fields

* `p_win`: P(my week total beats the opponent's) under the recommended decisions; `total` / `opp_total`: distribution of the
  week total (`mean sd q05 q25 q50 q75 q95`) including points already banked. `me.banked` / `opponent.banked` are Sleeper's
  current matchup points.
* `slots[]` (one per starting slot, in Sleeper's order; `opponent_slots` the same for the opponent):
  * `state`: `locked` (a game is banked), `pending` (his latest game while starting is final and can still be locked
    until his next tipoff), `live` (a started game is on or awaiting its box score), `open` (nothing scored yet),
    `empty`.
  * `credited`: what Sleeper currently credits the slot (`players_points`), the locked game else the latest started game.
  * `locked_game`: the game banked, with `source` `inferred` | `manual`, `confidence` (`exact`, `approximate`,
    `recorded`) and a plain-language `note`. An inferred lock appears only when Sleeper's credited number equals an
    earlier game AND the player's latest game ended more than 24 hours ago (Sleeper lags after games and while the
    next game is live, so a lock cannot be read from the credited number sooner). UI rule: show inferred locks with
    an "inferred" marker.
  * `lock_question`: non-null when Sleeper still shows an earlier game's score but a lock cannot be concluded yet (the
    slot is simulated as unlocked): show "Sleeper still shows an earlier score (26 from Mon); tell us if you locked
    it" with a button that calls `POST /lockin/lock`.
  * `games[]`: every game this week in tipoff order: `status` `final` (points = box score, or Sleeper's number when that was
    available), `live` (tipped off, running total in `partial` when known), `no_box` (finished but no box score yet), `future`
    (`proj` = mean/p10/p90 of that game's fantasy points, `p_play`). `started`: he was in a starting slot during that game
    (inferred, see warnings).
* `recommendations[]` (one per lockable slot, i.e. `pending` slots with a decision to make): `action` is the
  recommended call, `LOCK` (bank `score` now) or `WAIT` (decline it for good and play the next game); `ev_action` what a
  pure expected-points rule says (`score >= v_next`); `p_win_lock` / `p_win_wait` P(win) under each choice; `p_win_defer`
  P(win) if you decide at the deadline instead; `ev_lock` / `ev_wait` expected week points; `v_next` the threshold (value of
  playing on); `deadline` his next tipoff (null: no game left, locking just secures the slot); `reason` a sentence.
  Calls are handled in deadline order with earlier answers fixed, so act on them in the order returned.
* `lineup`: the recommended starters for the next game day (`day`) in the slots that are free (slots held by a pending
  or locked player are not listed).
* `bench[]`: rostered non-starters with games this week (same `games` shape).
* `warnings[]`: show them. Everything that was inferred or is missing: inferred locks, a game whose box score is
  missing (and how it was filled in), players with no projection, a mismatch between Sleeper's credited number and the
  box scores, unavailable Sleeper substitution times.
* `freshness`: `box_through` (last day in the hoopR box scores), `model_fitted_on`, `n_sim`, `loaded_seconds`,
  `box_sources` (`hoopR`, `espn`), `games_missing_box`, `advise_seconds`.

## `POST /lockin/lock`

Records a lock you made in Sleeper (Sleeper does not expose them; inference is the fallback and a recorded lock
overrides it). Body `{league, player_id, game_date: "YYYY-MM-DD", week?, points?, roster?}`; `points` defaults to the
box score scored with the league's rules (400 if there is no box score yet: pass it). The player must be in a starting
slot now. 409 if that slot is already locked to something else. Response `{ok, lock: {week, slot: "PG:0", player_id,
game_date, points}}` (the slot is stored as `<slot>:<index>` so the two UTIL slots stay distinct). `GET /lockin/locks?week`
lists the recorded locks. Locks live in `journal/nba_locks.json`.
