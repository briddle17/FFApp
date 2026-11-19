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

## Injury news (`injury_info`, `injury_updated_at`)

Injury data comes from ESPN's NBA injuries feed (refreshed every 12 minutes, every 4 minutes from 45 minutes before to
15 minutes after any tipoff today), with the official NBA injury report laid over it for tonight's game (game days only,
needs `pip install pdfplumber`) and Sleeper's daily copy as the fallback for players ESPN does not list. Precedence:
official report (before that game tips) > ESPN > Sleeper. The model's P(play) uses the same statuses.

**Every row of `GET /projections` and the `player` of `GET /players/{id}` carries:**

| Field | Meaning |
| --- | --- |
| `injury` | unchanged legacy short code the football-shaped tables read: `""` (healthy / cleared), `Out`, `IR`, `GTD`, `Questionable`, `Doubtful`, `Probable`, ... Now fed from the fresh status. Do not show it to people: use `injury_info.status_label`. |
| `injury_info` | `null` for a healthy player, else the object below. (Named `injury_info`, not `injury`, so the existing string keeps working in the current tables.) |

`injury_info`: `{status_label, status, detail, body_part, return_date, news, news_time, source, source_label, reason, minutes_cap}`

* `status_label`: plain words: `Out`, `Out for the season`, `Game-time decision`, `Questionable`, `Doubtful`, `Probable`, `Available`,
  `Day-to-day` (Sleeper), `Suspended`, ... Never a code like GTD / DTD.
* `status`: the same as a lowercase machine key (`out`, `ir`, `gtd`, `questionable`, `doubtful`, `probable`, `available`, `dtd`, `sus`, ...).
* `detail`: "Right hip inflammation"; `body_part`: "Hip"; `return_date`: ESPN's expected return `YYYY-MM-DD` or null.
* `news` / `news_time`: ESPN's one-sentence news headline (RotoWire-style; keep the credit when quoting) and when it was
  posted (UTC ISO, `...Z`). Show it as a muted line with a relative time.
* `source`: `espn`, `nba_official` or `sleeper`; `source_label`: "ESPN", "NBA official report", "Sleeper".
* `reason`: why the chance to play is what it is, e.g. "NBA injury report (12:30 ET) lists him questionable: Injury/Illness:
  Left Hip Soreness". Show it next to `p_play`.
* `minutes_cap`: `null`, or `{cap, games, why}` when the news says "minutes restriction / limit" (or a return under a
  limit): his first `games` games this week are capped at `cap` minutes.

**Freshness.** `GET /projections`, `GET /players/{id}`, `GET /lockin`, `GET /matchup` and `GET /waivers` all return
`injury_updated_at` (when the ESPN data was last refreshed, UTC ISO, null if never) and `injury_stale` (true when ESPN
could not be refreshed and the last good copy, or Sleeper's, is in use). `/projections` and `/players/{id}` also return
`injury_notes` (strings, e.g. "official NBA report skipped (pdfplumber is not installed)"). Suggested UI: "Injury news
updated 4 min ago", amber after 30 minutes or when `injury_stale`.

**Players the Sleeper-to-ESPN match missed.** `GET /lockin`, `/matchup` and `/waivers` return `unmatched`:
`{rostered: [names], free_agents: [names], n_rostered, n_free_agents}`: players with no ESPN id (newly signed, two-way, a
spelling the name key misses) have no projection. `/lockin` also adds a line to `warnings` when any rostered player is
unmatched. Fix one by adding its ids to `MANUAL_IDS` in `ffproj/nba/data.py`. (`freshness.unmatched` and
`freshness.injury_updated_at` carry the same values.)

In lock-in slots, bench and waiver candidates the existing `injury` string now follows the fresh status too.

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

## `GET /matchup?league=<key>&roster=<id>&week=<n>&sims=500&fresh=false`

Both teams of this week's matchup side by side. It reads the SAME cached computation as `/lockin` (policy `rollout`), so
`p_win` equals `/lockin`'s headline `p_win` and the totals equal its `total` / `opp_total`. Errors as `/lockin`.
Cached 2 minutes with the lock-in (a few ms once `/lockin` or `/waivers` has run for the same league / roster / week / sims).

* `p_win`: P(my week total beats the opponent's) under my recommended plan and the opponent's base policy (lock a banked
  score iff it is at least what he is worth if he plays on). `me` / `opponent`: `{roster_id, name, banked (Sleeper's points now),
  total (mean sd q05 q25 q50 q75 q95 of the week total), games_left {starters, bench}, slots[]}`.
* `slots[]` (one per starting slot): `state` `locked | pending | live | open | unknown | empty` (`unknown` = Sleeper shows an
  earlier game's score while a newer one has tipped and the snapshot log cannot yet say whether it was locked; modeled as
  unlocked), `banked` (the locked game, else Sleeper's credited score), `locked_game` (same as `/lockin`, null if none),
  `remaining_games[]` (his games not yet final: `status`, `date`, `tip`, `opp`, `p_play` and `proj` {mean p10 p90} of that
  game's fantasy points), `lock_question`, and for the OPPONENT `base_call` when the slot is pending (below).
* `opponent.pending[]`: the opponent's lockable players and what the base policy expects of them: `score`, `v_next` (his
  value if he plays on), `expected_action` `LOCK | WAIT` (deterministic: the score is known), `deadline`, `reason`.
  Opponent locks are inferred exactly like ours (snapshot log); manual locks only apply to the saved user's roster.
* `timeline[]`: row 0 `now` (Sleeper's current points), a row `start` ONLY when the model's expectation before the next game
  day differs from Sleeper's number by more than 2 points (games in progress are played out from their running line and
  clock, so a live game never ends below what he has done; what is left is a slot where Sleeper still credits an
  OLDER game higher than the live one, or an unsettled lock modeled as unlocked), then one row per game day with games left. Each row: `me` / `opp` `{banked_mean, games_today
  {starters, bench}, games_left (after that day)}`, `p_ahead` (P(my score is higher at the end of that day), ties half)
  and `p_win_if_ahead` / `p_win_if_behind` (P(I win the week | I lead / trail after that day); null under 20 sims).
  `banked_mean` is the score if the week ended after that day (locked + pending scores, plus free players' last started
  game in leftover slots), so the last row equals the mean week total. From row 1 on it is non-decreasing. A per-day
  "P(win)" is deliberately not a single number: averaged over every way the early days can go it is the final `p_win`;
  the informative curve is who leads and what leading is worth.

### Example (synthetic two-slot league, Tuesday night)

```json
{
 "league": "Test League",
 "season": 2026,
 "week": 5,
 "now": "2026-11-17T23:00",
 "p_win": 1.0,
 "policy": "rollout",
 "me": {
  "roster_id": "1",
  "name": "me",
  "banked": 39.0,
  "total": {
   "mean": 36.0,
   "sd": 0.0,
   "q05": 36.0,
   "q25": 36.0,
   "q50": 36.0,
   "q75": 36.0,
   "q95": 36.0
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
    "state": "unknown",
    "banked": 15.0,
    "locked_game": null,
    "remaining_games": [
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
    ],
    "lock_question": "Did you lock Pat One's Mon 15? Sleeper still shows it, but there is not enough history to tell a lock from a lagging score",
    "lock_question_applies": true,
    "notes": [
     "Sleeper still shows 15 from his Mon game, but there are not enough reads yet to tell a lock from Sleeper lagging"
    ],
    "base_call": null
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
    "banked": 24.0,
    "locked_game": null,
    "remaining_games": [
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
     },
     {
      "game_id": "g_bos_fri",
      "date": "2026-11-20",
      "tip": "2026-11-20T19:00",
      "opp": "NYK",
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
    "notes": [],
    "base_call": null
   }
  ],
  "games_left": {
   "starters": 3,
   "bench": 1
  }
 },
 "opponent": {
  "roster_id": "2",
  "name": "rival",
  "banked": 28.0,
  "total": {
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
     "id": "p3",
     "name": "Tom Three",
     "team": "BOS",
     "positions": [
      "PG"
     ],
     "injury": null
    },
    "state": "pending",
    "banked": 10.0,
    "locked_game": null,
    "remaining_games": [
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
     },
     {
      "game_id": "g_bos_fri",
      "date": "2026-11-20",
      "tip": "2026-11-20T19:00",
      "opp": "NYK",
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
    "notes": [],
    "base_call": {
     "player_id": "p3",
     "name": "Tom Three",
     "slot": "PG",
     "slot_index": 0,
     "score": 10.0,
     "v_next": 12.0,
     "expected_action": "WAIT",
     "deadline": "2026-11-18T19:00",
     "reason": "lets 10.0 go: he is worth 12.0 if he plays on",
     "lock_question_applies": false
    }
   },
   {
    "index": 1,
    "slot": "SG",
    "player": {
     "id": "p4",
     "name": "Dan Four",
     "team": "LAL",
     "positions": [
      "SG"
     ],
     "injury": null
    },
    "state": "pending",
    "banked": 18.0,
    "locked_game": null,
    "remaining_games": [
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
    ],
    "lock_question": null,
    "lock_question_applies": false,
    "notes": [],
    "base_call": {
     "player_id": "p4",
     "name": "Dan Four",
     "slot": "SG",
     "slot_index": 1,
     "score": 18.0,
     "v_next": 12.0,
     "expected_action": "LOCK",
     "deadline": "2026-11-19T19:00",
     "reason": "banks 18.0: it is at least the 12.0 he is worth if he plays on",
     "lock_question_applies": false
    }
   }
  ],
  "games_left": {
   "starters": 3,
   "bench": 0
  },
  "pending": [
   {
    "player_id": "p3",
    "name": "Tom Three",
    "slot": "PG",
    "slot_index": 0,
    "score": 10.0,
    "v_next": 12.0,
    "expected_action": "WAIT",
    "deadline": "2026-11-18T19:00",
    "reason": "lets 10.0 go: he is worth 12.0 if he plays on",
    "lock_question_applies": false
   },
   {
    "player_id": "p4",
    "name": "Dan Four",
    "slot": "SG",
    "slot_index": 1,
    "score": 18.0,
    "v_next": 12.0,
    "expected_action": "LOCK",
    "deadline": "2026-11-19T19:00",
    "reason": "banks 18.0: it is at least the 12.0 he is worth if he plays on",
    "lock_question_applies": false
   }
  ]
 },
 "timeline": [
  {
   "date": null,
   "label": "now",
   "me": {
    "banked_mean": 39.0,
    "games_today": {
     "starters": 0,
     "bench": 0
    },
    "games_left": {
     "starters": 3,
     "bench": 1
    }
   },
   "opp": {
    "banked_mean": 28.0,
    "games_today": {
     "starters": 0,
     "bench": 0
    },
    "games_left": {
     "starters": 3,
     "bench": 0
    }
   },
   "p_ahead": 1.0,
   "p_win_if_ahead": null,
   "p_win_if_behind": null,
   "note": "Sleeper's points right now"
  },
  {
   "date": null,
   "label": "start",
   "me": {
    "banked_mean": 34.0,
    "games_today": {
     "starters": 0,
     "bench": 0
    },
    "games_left": {
     "starters": 3,
     "bench": 1
    }
   },
   "opp": {
    "banked_mean": 28.0,
    "games_today": {
     "starters": 0,
     "bench": 0
    },
    "games_left": {
     "starters": 3,
     "bench": 0
    }
   },
   "p_ahead": 1.0,
   "p_win_if_ahead": null,
   "p_win_if_behind": null,
   "note": "the model's expectation before the next game day: games in progress finished, unsettled locks treated as unlocked"
  },
  {
   "date": "2026-11-18",
   "label": "Wed Nov 18",
   "me": {
    "banked_mean": 34.0,
    "games_today": {
     "starters": 1,
     "bench": 0
    },
    "games_left": {
     "starters": 2,
     "bench": 1
    }
   },
   "opp": {
    "banked_mean": 30.0,
    "games_today": {
     "starters": 1,
     "bench": 0
    },
    "games_left": {
     "starters": 2,
     "bench": 0
    }
   },
   "p_ahead": 1.0,
   "p_win_if_ahead": 1.0,
   "p_win_if_behind": null
  },
  {
   "date": "2026-11-19",
   "label": "Thu Nov 19",
   "me": {
    "banked_mean": 36.0,
    "games_today": {
     "starters": 1,
     "bench": 1
    },
    "games_left": {
     "starters": 1,
     "bench": 0
    }
   },
   "opp": {
    "banked_mean": 30.0,
    "games_today": {
     "starters": 1,
     "bench": 0
    },
    "games_left": {
     "starters": 1,
     "bench": 0
    }
   },
   "p_ahead": 1.0,
   "p_win_if_ahead": 1.0,
   "p_win_if_behind": null
  },
  {
   "date": "2026-11-20",
   "label": "Fri Nov 20",
   "me": {
    "banked_mean": 36.0,
    "games_today": {
     "starters": 1,
     "bench": 0
    },
    "games_left": {
     "starters": 0,
     "bench": 0
    }
   },
   "opp": {
    "banked_mean": 30.0,
    "games_today": {
     "starters": 1,
     "bench": 0
    },
    "games_left": {
     "starters": 0,
     "bench": 0
    }
   },
   "p_ahead": 1.0,
   "p_win_if_ahead": 1.0,
   "p_win_if_behind": null
  }
 ],
 "warnings": [],
 "freshness": {
  "n_sim": 200
 }
}
```

## `GET /waivers?league=<key>&roster=<id>&week=<n>&sims=500&fresh=false`

Free agents ranked for this roster (default: the saved username's), each with the drop that costs least. Same errors as
`/lockin`. Cold (data cache warm, lock-in not yet computed) about 8 s on the real league, about 3 s on top of a cached
`/lockin`, tens of ms cached. No FAAB price is estimated (it would be an outcome claim needing validation in `research/` first).

* `rules`: the league's waiver settings (`waiver_type`, `daily_waivers`, `waiver_clear_days`, `waiver_after_game_start`), the
  nightly run (`03:09 ET`) and `faab: null`. `me.waiver_position` / `me.claim_priority` is the roster's waiver priority ("5 of 10", 1 = first claim); `rules.waiver_type_note` says what `waiver_type` means (Sleeper does not document it; this league behaves as priority waivers).
* `baseline`: `p_win` (= `/lockin`) and expected week points before any move. `considered` free agents were pre-scored with
  a cheap lineup model and the best `simulated` (25) were simulated. `not_droppable[]`: my players who cannot be cut and why
  (locked; lock unsettled; game in progress; already played a game this week from a starting slot, so a cut would forfeit
  his banked / lockable score; `protected: true` = keeper value: his rest-of-season value once healthy is in about the top 30%
  of your roster, e.g. a long-term-injured star, so he is never auto-suggested). `open_roster_spot`: when true a drop is optional (`drops[].player` can be null).
* `candidates[]` (best first, `rank`): `player` (`id` Sleeper id, `team`, `positions`, `injury`, `injury_note`),
  `availability` {`state` `free_agent | waivers`, `active_from` (first moment his games count for me), `reason`},
  `trending_adds` (Sleeper's 24-hour add count across all leagues, null if not trending / unavailable), `games_left` and
  `games[]` (only games that tip off after `active_from`; `proj` mean / p10 / p90 of fantasy points), `proj_per_game`,
  `ev_this_week` (what a starting slot gets from his remaining games under optimal locking), `this_week`
  {`drop`, `d_p_win`, `d_exp_points`, `use` `starts | bench`} (change in P(win) and in expected week points from adding him
  and dropping `drop`, simulated on the advisor's random numbers; `use` = whether the engine starts him or he is best left
  on the bench; the value is never below "add and bench him"), `ros` {`weeks[]` {week, games, ev_slot, per_game} for the next 4
  weeks, `points` = the sum of `ev_slot`, `delta_vs_best_drop`: lineup points gained over the 4 weeks}, `value_points`
  (this-week expected points + the 4-week lineup delta, the ranking key; ties by `ros.points`).
* `drops[]` (up to 3, best first by `combined_points`, ties by the lowest keep value): `player`, `this_week` (as above for
  this drop), `ros_points`, `combined_points`, `keep_value` {this_week_lineup, ros_lineup} (what the lineup loses without
  him, nobody added) and a plain `reason` (injured players carry a note: their value is only the games the model expects,
  and a trade return is not priced).
* Units: everything is points ("points" labeled, never dollars). `d_p_win` has Monte Carlo noise of roughly 0.5-1 point of
  win chance at 500 sims; rank by `value_points` and use `d_p_win` as the this-week tiebreak.

### Example (synthetic league, trimmed to two candidates)

```json
{
 "league": "Test League",
 "season": 2026,
 "week": 5,
 "now": "2026-11-17T23:00",
 "me": {
  "roster_id": "1",
  "name": "me",
  "waiver_position": null
 },
 "rules": {
  "waiver_type": null,
  "daily_waivers": false,
  "waiver_clear_days": 2,
  "waiver_after_game_start": false,
  "nightly_run": "03:09 ET",
  "faab": null,
  "note": "Free agents are added instantly until their team's game tips off; after that, and for players dropped in the last waiver_clear_days days, a claim runs at the next 3:09 am ET waiver run and only later games count. FAAB prices are not estimated (no validated price model for basketball yet)."
 },
 "baseline": {
  "p_win": 1.0,
  "exp_points": 36.0
 },
 "candidates": [
  {
   "player": {
    "id": "fa_star",
    "name": "fa_star",
    "team": "BOS",
    "positions": [
     "PG",
     "SG"
    ],
    "injury": null,
    "injury_note": null
   },
   "availability": {
    "state": "free_agent",
    "active_from": "2026-11-17T23:00",
    "reason": null
   },
   "trending_adds": 321,
   "games_left": 2,
   "games": [
    {
     "date": "2026-11-18",
     "tip": "2026-11-18T19:00",
     "opp": "XXX",
     "p_play": 0.95,
     "proj": {
      "mean": 34.0,
      "p10": 34.0,
      "p90": 34.0
     }
    }
   ],
   "proj_per_game": 34.0,
   "ev_this_week": 34.0,
   "this_week": {
    "drop": "p5",
    "d_p_win": 0.0,
    "d_exp_points": 22.0,
    "use": "starts"
   },
   "ros": {
    "weeks": [
     {
      "week": 6,
      "games": 2,
      "ev_slot": 34.0,
      "per_game": 34.0
     },
     {
      "week": 7,
      "games": 0,
      "ev_slot": 0.0,
      "per_game": 0.0
     }
    ],
    "points": 34.0,
    "delta_vs_best_drop": 22.0
   },
   "value_points": 44.0,
   "drops": [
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
     "this_week": {
      "d_p_win": 0.0,
      "d_exp_points": 22.0,
      "use": "starts"
     },
     "ros_points": 22.0,
     "combined_points": 44.0,
     "keep_value": {
      "this_week_lineup": 0.0,
      "ros_lineup": 0.0
     },
     "reason": "Bo Five is the cheapest cut for this add: the swap is +22.0 expected points this week and +22.0 over the next 4 weeks; without him your lineup loses about 0.0 this week and 0.0 over 4 weeks."
    }
   ],
   "rank": 1
  },
  {
   "player": {
    "id": "fa_late",
    "name": "fa_late",
    "team": "BOS",
    "positions": [
     "SG"
    ],
    "injury": null,
    "injury_note": null
   },
   "availability": {
    "state": "waivers",
    "active_from": "2026-11-20T03:09",
    "reason": "dropped Tue 12:00 PM: on waivers for 2 days"
   },
   "trending_adds": null,
   "games_left": 1,
   "games": [
    {
     "date": "2026-11-20",
     "tip": "2026-11-20T19:00",
     "opp": "XXX",
     "p_play": 0.95,
     "proj": {
      "mean": 29.0,
      "p10": 29.0,
      "p90": 29.0
     }
    }
   ],
   "proj_per_game": 29.0,
   "ev_this_week": 29.0,
   "this_week": {
    "drop": "p5",
    "d_p_win": 0.0,
    "d_exp_points": 0.0,
    "use": "starts"
   },
   "ros": {
    "weeks": [
     {
      "week": 6,
      "games": 2,
      "ev_slot": 29.0,
      "per_game": 29.0
     },
     {
      "week": 7,
      "games": 0,
      "ev_slot": 0.0,
      "per_game": 0.0
     }
    ],
    "points": 29.0,
    "delta_vs_best_drop": 17.0
   },
   "value_points": 17.0,
   "drops": [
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
     "this_week": {
      "d_p_win": 0.0,
      "d_exp_points": 0.0,
      "use": "starts"
     },
     "ros_points": 17.0,
     "combined_points": 17.0,
     "keep_value": {
      "this_week_lineup": 0.0,
      "ros_lineup": 0.0
     },
     "reason": "Bo Five is the cheapest cut for this add: the swap is +0.0 expected points this week and +17.0 over the next 4 weeks; without him your lineup loses about 0.0 this week and 0.0 over 4 weeks."
    }
   ],
   "rank": 2
  }
 ],
 "not_droppable": [
  {
   "player_id": "p1",
   "name": "Pat One",
   "reason": "his lock is unsettled (you may have locked him), so dropping could forfeit a banked game"
  },
  {
   "player_id": "p2",
   "name": "Sam Two",
   "reason": "he already played a game this week from a starting slot: dropping him would forfeit his banked / lockable score (rule 6)"
  }
 ],
 "open_roster_spot": false,
 "considered": 3,
 "simulated": 3,
 "warnings": [],
 "freshness": {
  "waivers_seconds": 0.1
 }
}
```

## `POST /lockin/lock`

Records a lock you made in Sleeper (Sleeper does not expose them; inference is the fallback and a recorded lock
overrides it). Body `{league, player_id, game_date: "YYYY-MM-DD", week?, points?, roster?}`; `points` defaults to the
box score scored with the league's rules (400 if there is no box score yet: pass it). The player must be in a starting
slot now. 409 if that slot is already locked to something else. Response `{ok, lock: {week, slot: "PG:0", player_id,
game_date, points}}` (the slot is stored as `<slot>:<index>` so the two UTIL slots stay distinct). `GET /lockin/locks?week`
lists the recorded locks. Locks live in `journal/nba_locks.json`.

## `DELETE /lockin/lock?league&player_id&game_date&week`

Undo a lock recorded with `POST /lockin/lock` (a mis-tap on "I already locked this"). Removes this week's recorded lock
for `player_id` (and `game_date` if given); the slot is advised on again from the next read. 404 if no such recorded lock
exists (inferred locks are not stored). Response `{ok, removed: [{week, slot, player_id, game_date, points}]}`.

## Lock-In card fields added with the redesign

* Every slot / bench / matchup player ref carries `injury_info` (same object as the projections rows, `null` when healthy);
  waiver candidates' `player` carries it too.
* `slots[]` and `recommendations[]` carry `lock_certainty`: `sure` (credited number matches his latest game), `inferred`
  (read from the snapshot log) or `unknown` (Sleeper's number cannot be told from a lock yet). Show a chip for the last two.
* Every game has `frac_left` (share of the game still to play, live games only, else null). For a live game `proj.mean`
  is the projected FINAL score (conditioned on the running line), `partial` the score so far.
* `recommendations[].reason` now leads with the player's own next game and its projection, then explains the option value
  in plain words; it no longer repeats the win chances (show `p_win_wait - p_win_lock` once).
