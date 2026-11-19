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
   "lock_question": "Did you lock Pat One's Mon 15? Sleeper still shows it, but there is not enough history to tell a lock from a lagging score",
   "lock_question_applies": true,
   "notes": [
    "Sleeper still shows 15 from his Mon game, but there are not enough reads yet to tell a lock from Sleeper lagging"
   ]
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
   "lock_question_applies": false,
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
   "lock_question_applies": false,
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
   "threshold_action": "LOCK",
   "bench_option": {
    "player_id": "p5",
    "name": "Bo Five",
    "mean": 12.0,
    "tip": "2026-11-19T19:00"
   },
   "lock_question_applies": false,
   "lock_question": null,
   "p_win_lock": 1.0,
   "p_win_wait": 0.0,
   "p_win_defer": 1.0,
   "ev_lock": 36.0,
   "ev_wait": 24.0,
   "v_next": 12.0,
   "deadline": "2026-11-18T19:00",
   "reason": "Lock 24.0. 24.0 beats the 12.0 he is expected to be worth if you wait; locking raises your win chance from 0% to 100%. Decide before Wed 7:00 PM."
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
   "threshold_action": "WAIT",
   "bench_option": {
    "player_id": "p5",
    "name": "Bo Five",
    "mean": 12.0,
    "tip": "2026-11-19T19:00"
   },
   "lock_question_applies": true,
   "lock_question": "Did you lock Pat One's Mon 15? Sleeper still shows it, but there is not enough history to tell a lock from a lagging score",
   "p_win_lock": 1.0,
   "p_win_wait": 1.0,
   "p_win_defer": 1.0,
   "ev_lock": 34.0,
   "ev_wait": 36.0,
   "v_next": 12.0,
   "deadline": "2026-11-19T19:00",
   "reason": "Don't lock 10.0. Waiting frees this slot for Bo Five, who is projected for 12.0 on Thu 7:00 PM, and the slot is then worth about 2.0 more points than banking 10.0; your win chance goes from 100% (lock) to 100% (wait). Decide before Thu 7:00 PM."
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
  * `locked_game`: the game banked, with `source` `inferred` | `manual`, `confidence` (`snapshots`, `exact`, `approximate`,
    `recorded`) and a plain-language `note`. An inferred lock appears only when a series of reads of Sleeper's
    credited number (the snapshot log) shows the old score persisting while the newer game is on or final (or, in a
    finished week, the consensus of the last reads): one read cannot tell a lock from Sleeper lagging. UI rule: show inferred locks with
    an "inferred" marker.
  * `lock_question` / `lock_question_applies`: set only when Sleeper's credited score equals an EARLIER game while a newer
    started game has already tipped and the snapshot log cannot yet say whether it is a lock ("Did you lock Pat One's
    Mon 15?"). It is null / false whenever the credited score is his latest started game, before his next game tips
    (the card is simply open until the deadline), and whenever the log has settled the question. Show the prompt only
    when `lock_question_applies` is true, with a button that calls `POST /lockin/lock`. The slot is simulated as
    unlocked in the meantime.
  * `games[]`: every game this week in tipoff order: `status` `final` (points = box score, or Sleeper's number when that was
    available), `live` (tipped off, running total in `partial` when known), `no_box` (finished but no box score yet), `future`
    (`proj` = mean/p10/p90 of that game's fantasy points, `p_play`). `started`: he was in a starting slot during that game
    (inferred, see warnings).
* `recommendations[]` (one per lockable slot, i.e. `pending` slots with a decision to make): `action` is the
  recommended call, `LOCK` (bank `score` now) or `WAIT` (decline it for good and play the next game); `ev_action` what maximizing expected week points says (bench players included: releasing a slot lets a bench player use it;
  `bench_option` names the best one, `lock_question_applies` as above) and `threshold_action` the single-player rule (`score >= v_next`); `p_win_lock` / `p_win_wait` P(win) under each choice; `p_win_defer`
  P(win) if you decide at the deadline instead; `ev_lock` / `ev_wait` expected week points; `v_next` the threshold (value of
  playing on); `deadline` his next tipoff (null: no game left, locking just secures the slot); `reason` a plain-English sentence ("Lock 28.0. 28.0 beats the 24.6 he is expected to be worth if you wait; locking raises your win chance from 45% to 51%.").
  The headline `p_win` is the win chance of the whole recommended plan and equals each card's recommended branch.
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
