# Changelog

Versioning: [semantic versioning](https://semver.org) with pre-release tags. The repo-root `VERSION` file is
the single source (read by `ffproj.__version__`, the API, and the web build).

* `0.x.y-alpha.N`: alpha. Features and numbers can still change between builds; bump `N` for each change set.
* `0.x.y-beta.N`: feature-complete for the season, fixing and tuning only.
* `1.0.0`: first stable release.

Within 0.x, bump the minor version for a new feature area and the patch version for fixes.
To release: edit `VERSION` (and `web/package.json`), add a section here, commit, then `git tag v<version>`.

## Unreleased

* **Basketball: best ball and head-to-head categories (API).** League format detection (lock-in verified on six real Sleeper
  leagues; Sleeper has no NBA categories or best-ball mode, so those are chosen with `PUT /api/nba/leagues/{key}/format`),
  best-ball team outlook / waivers / player values / values-only draft board, and category matchup, daily lineup and waiver
  endpoints with 8-cat and 9-cat sets. Win chances are overconfident at the extremes in the 2025-26 backtest (docs/METHODOLOGY.md 14.7).
  The web app now routes a basketball league by its format (`GET /api/nba/leagues/{key}/format`): lock-in leagues keep the Lock-In,
  Matchup and Waiver Wire pages; H2H categories leagues get a Category Matchup (a row per category, swing categories, whole-week
  chance, distribution of categories won), Daily Lineup and Waiver Wire; best-ball leagues a Team Outlook, Waiver Wire and a
  values-only Draft Board; ESPN points leagues a Matchup. Leagues shows a format chip on every basketball league, a "Change format"
  control for Sleeper leagues, and adds ESPN basketball leagues by id (format detected and explained, pick your team, optional
  espn_s2/SWID for private leagues; the lookup is a POST so cookies never sit in a URL). Chances on these pages are shown between
  2% and 98%. New `POST /api/nba/leagues/espn-lookup`.
* **Football injuries.** Questionable players now carry a chance to play fitted on 2016-2026 history (by last practice and
  position; held-out Brier 0.196 vs 0.329 for "always plays"), priced into this week's projections, ranges and simulations.
  Player rows gain `injury_info` (status in words, body part, news and time, practice line such as "DNP Wed · Limited Thu",
  chance to play, source) and the endpoints return `injury_updated_at`. From 90 minutes before each kickoff the alert job and
  the ESPN feed refresh every 4 minutes (INACTIVE counts as out; verify on a real game day). The cached ESPN payload is cut
  from 8.8 MB to about 0.2 MB. Refit with `python scripts/play_model.py`.

## 0.4.0-alpha.5 (2026-11-03)

* **Today** replaces the dashboard as the first screen (`/nfl/today`; old `/dashboard` links land on it).
  One card per league ranks what to do right now: the optimizer's lineup swaps (an out or bye starter's swap
  is tagged), the best waiver pickups with the drop advisor's cut, and each streaming plan's first add. Every
  move is priced in one unit: the change in your title odds from one season simulation with common random
  numbers (lineup swaps: their change in this week's win chance x how much a win this week moves your title
  odds). Leagues where the week barely matters (e.g. every team makes the playoffs) or with title odds under
  0.5% rank by this week's win chance and say why. Same-position pickups collapse into one move with
  alternatives. The top 3 show, the rest fold into "More"; moves you've made since they were suggested are
  checked off ("Done this week", journal kind `today`), with the day's What Changed items for your players.
  `GET /api/nfl/leagues/{key}/today`. The background check keeps it warm.
* **FAAB advisor** (`ffproj/faab.py`) on the Waiver Wire in FAAB leagues: a Bid column (fair bid and its win
  chance) and a detail panel with low / fair / win-it bids, what he's worth to you, and the rivals who'd start
  him, with their budget, how often they bid and their likely bid. Rival interest follows each manager's claim
  habits this season and is scaled to your league's own claim rate; your league's winning bids this season are
  shown as context. Today's pickup cards carry the bid. `faab` in the waivers response.
* Sleeper: `waiver_bids` (this season's FAAB claims) and the league's minimum bid.

## 0.4.0-alpha.4 (2026-11-03)

* **Drop advisor** (`ffproj/drops.py`, `GET /api/nfl/leagues/{key}/drops`). Every rostered player gets a keep
  value: the larger of the lineup points your team loses without him over the rest of the season (playoff
  weeks count 1.5x; injury-priced, so byes, returns from injury and depth all count) and half his trade-market
  value. The cheapest cut is suggested with a plain reason ("He never makes your best lineup the rest of the
  way and he has little trade value. A free agent (Courtland Sutton) projects as well").
* **Waiver Wire** uses it for the suggested drop (it was "cheapest lineup cost over the next two weeks", which
  could cut an injured star due back for the playoffs or a player with trade value). It shows a "Suggested
  drop" card with the reason and new roster columns (rest of season, trade value, keep value). If the season
  view can't load, it falls back to the two-week rule and says so.
* **Streamers** name the drop for each plan: the D/ST or K being swapped out, or, for a TE/QB streamer, the
  advisor's pick (never your starter at that position), or "no drop needed" when a roster spot is open.
* The background lineup check keeps each league's season context warm, so waivers, values, the analyzer and
  the playoff lens open fast.

## 0.4.0-alpha.3 (2026-11-03)

* **TE streaming** in leagues that start exactly one TE. TE and QB streaming keep your starter and add a
  streamer only for weeks he outscores him: "Keep Colston Loveland and add Chig Okonkwo for week 10
  (Loveland's bye)". Before, the planner treated every position like D/ST and would drop your starter for a
  bye week. The grid rings whoever plays each week under the plan.

## 0.4.0-alpha.2 (2026-11-03)

* **Playoff Lens** (League > Playoff Lens). Your roster week by week through your league's remaining playoff
  rounds, shaded against each position's league starter level. It flags problem spots (a core starter on bye
  or out in a round, with the fill-in he leaves you) and your weakest playoff spot, and ranks players on other
  rosters and free agents by the points they add to your best playoff-week lineups. Each target has a
  "points per 1k market value" figure and links straight to the trade builder or waivers. Weeks without a
  Vegas line are drawn lighter and say so.
* **Streaming planner** (Waiver Wire > Streamers). For D/ST and K (and QB in 1-QB leagues) over the next 4
  weeks, it finds the best sequence of holds net of a cost per move ("free / cheap / precious"), e.g. "Add HOU
  D/ST for weeks 9–12" (+10.6 pts vs keeping CHI through its week 10 bye). It has a week-by-week grid with
  the plan ringed, the opponent's implied points on D/ST cells, and waiver status. Plans are journaled
  (kind `stream`).

## 0.4.0-alpha.1 (2026-11-03)

* **Decision journal.** `journal/decisions.jsonl` (local, gitignored) records what you started vs what the
  optimizer recommended, with win chances, each time either changes. The background lineup check writes it
  (every 5 minutes before kickoff), so the last entry before a game is the lineup you locked in. Start/sit
  verdicts are logged too. Read it at `GET /api/nfl/decisions`. This is the raw material for weekly receipts.
* **Start/Sit.** Pick 2 to 4 players (roster or free agents) for one lineup spot. The verdict is whoever most
  raises your chance to win this matchup, and it explains why: underdogs need ceiling, favourites want floor,
  and stacks matter. Max points and safe floor are alternate goals. Head-to-head odds and distributions come
  from one shared simulation. Close calls are labelled toss-ups. "Compare these two" on every Optimizer move.
* **What Changed.** This week's projections are snapshotted on every rebuild. A new page shows each move for
  your matchup and the top free agents, split exactly into chance to play, team volume, role, efficiency and
  expert consensus, with the trigger (a ruling for the player or a teammate, a line move). Player pages show
  the week's projection history.
* `docs/DECISIONS.md`: the log of product and engineering decisions.

## 0.3.1-alpha.2 (2026-11-01)

* **Players neither id crosswalk knows yet** (newly signed kickers, call-ups) are matched to the projection
  pool by name + team + position, else name + position, when exactly one player fits. Drew Stevens (WAS K)
  showed as "unknown id" with no projection.

## 0.3.1-alpha.1 (2026-11-01)

* **Game-day injury rulings.** This week's projections and lineups take Out / Doubtful / Inactive / IR from the
  live ESPN (else Sleeper) feed, refreshed every 15 minutes, instead of only nflverse's Friday injury report,
  which never records game-day inactives or late downgrades (Breece Hall was still "Questionable" after being
  ruled inactive). A sitting player's volume goes to his teammates as before. Inactive rulings from last
  week's games are ignored.

## 0.3.0-alpha.2 (2026-11-01)

* **"Will they accept" is a label, not a filter.** The trade finder generates deals by market value again
  (0.9x, partner guard, re-checked on the simulation) and labels each likely yes / maybe / no with the
  reasons; "Hide deals they'd likely turn down" is an option. Package searches are back to their old speed.
* **Need premium.** A starter at a position a team badly needs is worth up to 25% above market to it.
* **No double discount.** Packages of roster values use a mild stud premium (exponent 1.15) instead of the
  raw-market curve (1.4), which counted bench players twice.
* **Calculator.** A deal about even for the partner's roster (>= 0.95x) that improves his projected lineup
  and title odds is a "yes". Example: Lamar + McMillan + Pickens for Walker + Flowers went from "no" (0.82x)
  to "yes" (0.98x, Lamar fills their 12th-ranked QB spot; their lineup +7 points).

## 0.3.0-alpha.1 (2026-11-01)

* **Team needs.** New `ffproj/team_needs.py`: each team's starters by position (flex and superflex included),
  league rank, flex mix, upgrade value (positional value for that roster), fragility, needs and surplus. Shown
  as a league table on the Analyzer and as you-vs-partner cards on the trade finder (`/leagues/{key}/needs`).
* **Trades judged by the partner's roster.** A player is worth market x fit to the team holding him: near
  full value for a starter it needs, 0.65 weight for a flex start, 0.25 for a body who would sit, adjusted for
  how well the rest of the roster covers him. The finder only proposes deals worth >= 0.9x to the partner's
  roster (raw market >= 0.8x), checks the 15-point partner guard again on the simulated result, and says why
  the partner would say yes. The calculator's "would they accept" uses the same test. "Market only" keeps the
  old raw-market behaviour.
* **Pickups make sense.** No second kicker or D/ST after a trade; a pickup must add 3+ ROS lineup points.
* Package-mode searches are slower (about 50s at quick depth in a 12-team league, from about 33s).

## 0.2.0-alpha.3 (2026-11-01)

* **Backup QBs in the season sim.** Every game is also projected with the team's QB situation flipped (primary
  QB out, or back from injury). Simulated weeks where the starter misses time give his backup starter volume,
  and an injured starter who returns early takes the job back. Expected points and player values mix the
  two by the primary QB's chance of playing: backup QBs gain about one start's worth of ROS points, and
  fill-in starters lose the weeks their starter may be back for.
* Implied team totals verified (formula, sign, calibration against actual scoring, live lines vs ESPN, TD
  response in the backtest); no change needed.
* Starting-QB assignment is faster (looks back two seasons, groups by team once).

## 0.2.0-alpha.2 (2026-10-31)

* **Starting QB fix.** Projections now pick the QB who will actually start: the listed starter if active, else the
  incumbent (unless he was benched), else the QB taking the recent snaps. Before, an injured starter's backup got
  mop-up volume (McKee: 0.5 points, now about 12), and future weeks had no starter at all, which cut every starting
  QB's ROS projection by about 20% and handed backups real volume. Past starters come from box scores, not the
  schedule listing.
* **Injury fix.** Healthy or questionable players with an ESPN news note ("rest of the season") or a placeholder
  return date were timed as out for the year (9 players, incl. Mike Evans, Stefon Diggs, Zach Charbonnet). Only a
  player who is ruled out or on a reserve list gets a timetable now.

## 0.2.0-alpha.1 (2026-10-31)

* **Injury timetables.** Every injured player gets a week-by-week return outlook. Sources, in order: the reported
  timetable from ESPN news (incl. season-ending), the designation (IR-R / PUP-R: back within 3 games; IR: 4-game
  minimum), and history curves by status and body part (`scripts/injury_model.py`; held-out Brier 0.155 vs 0.227
  for the old "IR = gone, Out = back next week" rule). Projections sit a player until his likely return and give
  his volume to teammates; values price in P(back).
* **Injury risk in the season simulation** (analyzer, calculator, finder): injuries play out per simulated
  season and each simulated week starts the best available players, so depth counts. Healthy players keep
  their expected points (projections already include the average missed time).
* **Pre-kickoff lineup alerts.** A background check re-syncs your lineups and the ESPN injury feed (every 5
  minutes in the 2 hours before a kickoff) and flags starters who are out, inactive, doubtful, on bye or
  questionable, with the best bench / free-agent swap. Banner on every page, list on the Dashboard, optional
  browser notifications.
* Shared simulation core (`ffproj/simcore.py`) for the analyzer, calculator and finder.

## 0.1.0-alpha.2 (2026-10-31)

* **Trades: open roster spots are filled.** In the calculator and the finder, a side that sends more players
  than it gets picks up the free agent(s) who add the most to its lineup. Only spots opened by the trade are
  filled. The calculator notes and finder cards list the pickups.
* **Rest-of-season TE calibration.** Later-week TE projections are pulled toward the middle (elite TEs about 10%
  lower, mid-tier slightly higher), fit and checked one held-out season at a time in `scripts/ros_calibration.py`.
  The often-quoted "projections run 4% low" turned out to be season-to-season swings plus spread; a flat correction
  was tested and rejected.
* The web sidebar shows the app version.

## 0.1.0-alpha.1 (2026-10-31)

First tracked version. Includes:

* **Projections:** structural weekly model (recency weighting, shrinkage, team volume, Vegas context); a variance
  model for P10–P90 ranges and correlated simulations; backtests and methodology in `docs/METHODOLOGY.md`.
* **Expert blend:** 50/50 with the FantasyPros consensus, weekly and rest of season. D/ST weekly uses our
  model only. Backtested weight grid in `scripts/blend_analysis.py`.
* **Leagues:** Sleeper and ESPN sync (ESPN cookies only on opt-in), matchups, a lineup optimizer (max points
  or max win probability), waiver wire, dashboard with opponent projection.
* **League analyzer:** standings extras (all-play record, luck, max points, efficiency) and a season Monte
  Carlo (playoff, bye, final and title odds; seed distribution).
* **Player values:** ROS points over the starter line, per league scoring and roster; FantasyCalc market and
  FantasyPros values with buy/sell gaps.
* **Trade calculator:** lineup-aware before/after simulation for this week, rest of season and season odds.
* **Trade finder:** mark players, choose goals (win this week, playoff/title odds, ROS/playoff points,
  floor, boom) as Off/Protect/Want/Priority, then screen every market-fair deal and batch-simulate the best;
  split-across-teams scenarios.
