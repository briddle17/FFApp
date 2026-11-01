# Changelog

Versioning: [semantic versioning](https://semver.org) with pre-release tags. The repo-root `VERSION` file is
the single source (read by `ffproj.__version__`, the API, and the web build).

* `0.x.y-alpha.N`: alpha. Features and numbers can still change between builds; bump `N` for each change set.
* `0.x.y-beta.N`: feature-complete for the season, fixing and tuning only.
* `1.0.0`: first stable release.

Within 0.x, bump the minor version for a new feature area and the patch version for fixes.
To release: edit `VERSION` (and `web/package.json`), add a section here, commit, then `git tag v<version>`.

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
