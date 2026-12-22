# Decision log

Product and engineering decisions, newest first. Every decision should improve the user experience (UX),
the developer experience (DX) and the agent experience (AX) together, without breaking anything. Each entry
records what was decided, why, and what was traded away, so a person or an agent can pick up the reasoning
without redoing it.

Your own lineup and start/sit decisions are a different log: `journal/decisions.jsonl` (see `ffproj/journal.py`).

Entry format: date, title, then **Decision**, **Why**, **Trade-offs**, **Where**.

---

## 2026-12-21 · Football ranges: a player-level spread, and the ceiling is structurally blunt

**Decision:** The per-position spread becomes `sd = a + b·proj + Σ c_k·(v_k − mean v_k)` with two per-player
features (`variance.VOL_COLS`): `past_sd`, a shrunk strictly-prior exponentially weighted SD of the player's own
past fantasy points, and `td_share`, the share of his projection that is touchdown points. The features are
centred, their coefficients constrained `c ≥ 0`, and fitted on the tuning seasons only; a frame without the
columns falls back to `a + b·proj` (debutants, D/ST). One code path serves the backtest and live, and Questionable
players carry `proj_full` so the mixture range is built from the if-he-plays projection instead of
`proj / p_avail`. WR role tiers and a Student-t copula were tested and left default-off.
**Why:** The clearest open item in EVALUATION was that two players at the same projection got the same range, so
the ceiling could never flag upside (rank correlation with the projection 1.000). Holdout 2023-26 (n = 17,612):
mean pinball 1.46652 to 1.46562, P90 pinball 1.2509 to 1.2479, volatile-tercile coverage 79.51% to 80.27%
(above-P90 11.70% to 11.41%), and the ceiling now orders a position differently from the projection (WR .996,
RB .998, TE .992, K .891).
**Trade-offs:** The gain is in the third decimal, and the docs now say why rather than selling it: a blunt ceiling
is largely structural. `past_sd` correlates 0.75-0.78 with the projection, so most of what it knows is already in
`b·proj`; its incremental R² on |residual| is 0.0003-0.002, and `td_share` carries the cleaner signal. Tested and
NOT shipped, on 3,120 paired stacked matchups: WR role tiers (measured QB-WRtop r = 0.305 vs WRdepth 0.204) were
slightly worse (+0.00004 ± 0.00006 Brier), and a Student-t copula (df = 15) is indistinguishable from independence
(-0.00017 vs -0.00018). Both stay as switches (`fit(wr_tiers=, copula_df=)`) so the experiments are reproducible.
QB/K above-P90 is untouched by any of this: it is a projection-level problem (next entry's section 10 item).
**Where:** `ffproj/variance.py` (`VOL_COLS`, `corr_pos`, `copula_df`), `ffproj/model.py` (`past_sd`, `td_share`,
`k_vol`), `ffproj/live.py` (`proj_full`), `tests/test_core.py`, METHODOLOGY 6 / 7 / 10, EVALUATION 2.

## 2026-12-21 · Football: expanding-window refits, and no past-week fit leak

**Decision:** `backtest.backtest_frame` refits once per scored season with `train_end = s − 1` instead of holding
one fit for the whole window, and `live.project_week` passes `before_week` so an in-season live fit sees only
games strictly before the week being projected (`model.train_mask`). QB/K above-P90 was then diagnosed rather
than guessed at, by an oracle decomposition on the holdout.
**Why:** A live fit could previously learn from later weeks of its own season. The measured effect was small
(0.07 maximum absolute difference in projected points) but it was a genuine leak and cheap to close, and a
per-season refit is what the walk-forward design claims to do anyway. The diagnosis: the 13.15% / 13.43% QB and K
above-P90 rates come from a 2023-26 projection level shift (+0.71 QB, +0.48 K) plus scale drift (+11.6% QB,
+7.0% K); removing both lands QB at 9.59% and K at 10.23%.
**Trade-offs:** Refitting per season costs backtest time. It does not fix the tails: quantile recentring preserves
the mean error, so the expanding refit recovers only 0.6pp at QB and 0.1pp at K. The remaining fix has to be in
the QB and K projections, and is still open.
**Where:** `ffproj/backtest.py` (`backtest_frame(expanding=)`), `ffproj/model.py` (`train_mask`, `fit`),
`ffproj/live.py::project_week`, METHODOLOGY 9 and 10.

## 2026-12-21 · League Analyzer: schedule luck gets a scale, computed not simulated

**Decision:** `season.standings` reports `luck_sd` and `luck_z` beside `luck` (actual wins − all-play expected
wins). A team's weekly H2H opponent is one draw from the other teams, so its wins are a sum of independent
Bernoulli trials and the permutation spread is exact: `luck_sd = sqrt(Σ p·(1 − p))` over the weeks played, with
`luck_z = luck / luck_sd` (0 when `luck_sd` is 0).
**Why:** "+2.3 wins of luck" says nothing about whether that is remarkable. A z-score does, and in a 10- or
12-team league the analytical answer is free: no simulation, no random numbers to disagree with the season sim's.
**Trade-offs:** The permutation model assumes any opponent was equally likely each week, which is true of a random
schedule and not of divisional or rivalry weeks. Single-opponent weeks give `luck_sd` 0 rather than an error.
**Where:** `ffproj/season.py::standings`, `tests/test_season.py`, METHODOLOGY 12.

## 2026-12-21 · Basketball: a week is one correlated thing (absence persistence, vacated minutes)

**Decision:** Two within-week couplings ship in the NBA per-game model. (1) Availability persists: a 2-state
Markov step per game conditions each draw on the previous game of the same week,
`P(play | played it) = p + (1 − q)·rho`, `P(play | sat) = p − q·rho`, which preserves every game's marginal
P(play) exactly (`fit_persistence`, `sim_play`; fitted rho 0.589-0.676 by season, clipped per draw to keep both
branches in [0, 1]). (2) Sidelined teammates hand over their minutes: `vac` (their prior exponentially weighted
minutes per game, in units of `VAC_SCALE`) and `vac_m` (crossed with the player's own minutes level) join the
minutes ridge; live, a teammate at or below `VAC_THRESH` = 0.15 P(play) counts as out. A separate vacated-usage
rate multiplier was tested and rejected (`VAC_USAGE = False`).
**Why:** 14.7/14.8 left both gaps named. Independent draws cannot make enough all-in or all-out weeks, which is
exactly what best ball and categories depend on: the simulated-to-observed variance ratio of a player's weekly
games played went from 0.418 to 0.933 (var_sim 0.338 to 0.756 against 0.81 observed), with no change to any
marginal. Vacated minutes, walk-forward 2023-27 (n about 137k): fantasy RMSE 7.7176 to 7.6978, minutes RMSE
9.7783 to 9.7413, and the bias on games with 2+ rotation teammates out -0.307 to +0.039.
**Trade-offs:** The overall RMSE gain from vacated minutes is small by construction (most player-games have
nobody out); the value is in the short-handed games, which were the biased ones. Persistence is a joint
correction and cannot fix a marginal error: P(play) for the 4th game of a week is still about 2.2 points high,
a separate problem (the week is projected from one frozen state while `PLAY_FEATS` were fitted per game).
The vacated-usage multiplier was worse in all five scored seasons (RMSE 7.7002 to 7.7272, bias +0.14 to +0.46):
the extra volume already arrives through the added minutes, so multiplying the per-minute rates counts it twice.
It stays behind the switch so the experiment is reproducible.
**Where:** `ffproj/nba/model.py` (`fit_persistence`, `sim_play`, `Params.persist`, `vacated`, `VAC_FEATS`,
`VAC_USAGE`, `VAC_THRESH`), `tests/test_nba_model.py`, METHODOLOGY 14.9.

## 2026-11-19 · Football: one league choice, phone card rows, injury news on every page

**Decision:** The header league picker is the only league choice on football pages. `?league=` is the one URL
parameter (an old `?lg=` is rewritten), the per-page league dropdowns are gone, and choosing a league also sets the
scoring the pages use (the league's own rules); the filter sheet on phones (season, scoring, refresh, theme) only
overrides that on purpose. Tables become card rows at 640 px and under (`DataTable` card view; a grid that is truly a
matrix opts out with `data-matrix` and scrolls sideways). Football pages also get one shared injury feed
(`InjuryProvider`, `app/injuries.tsx`): status chip in plain words, practice line, "Plays: N%", the latest news line,
an "Injury news updated N min ago" stamp that turns amber after 30 minutes, and on Today a "Changed since you last
looked" banner plus a dot next to each player whose status changed (last-seen statuses live in localStorage).
**Why:** Two league choices (header and page) could disagree about which league and scoring a number came from, and
tables that scrolled sideways at 320 px hid most of their columns. Injury status was the thing a manager checks
last before kickoff and had no page of its own.
**Trade-offs:** `InjuryProvider` adds one `GET /api/nfl/projections` per football page load (same react-query key as
the Projections page, so it is fetched once and shared; refetched every 5 minutes). Measured on this machine
(681 players, 102 with an injury block): 518 KB uncompressed, 54 KB gzipped, but the server sends it uncompressed;
3.0 to 3.8 s per call over five calls while a trivial endpoint (`/api/sports`) took 1.0 s on the same machine, so
roughly 2 to 2.5 s of that is building and serializing the rows on every request (`state.records` plus
`_with_injury`; only the injury blocks are cached). It loads in the background and pages do not wait for it (the stamp
and chips appear when it lands), but it competes with the page's own requests on a cold start. Cheapest fixes, not
done here (backend): a gzip middleware, or a small `/api/nfl/injuries` endpoint that returns only the 100 or so players
with a block. The "changed" banner needs the rosters from the optimizer answers, so it appears a couple of seconds
after the rest of Today.
**Where:** `web/src/app/{Shell,injuries,context}.tsx`, `web/src/components/{injury,InjuryWatch}.tsx`,
`web/src/components/ui/DataTable.tsx`, `web/src/lib/injury.ts`, `web/scripts/football-checks.mjs` (checks 5, 11, 12).

## 2026-11-19 · Cache: per-key single-flight, stale-while-revalidate, startup prewarm

**Decision:** `api.state.cached` no longer holds one lock while computing. Each key has its own lock (one build
per key, other keys never wait), entries are bounded (LRU per size class plus an age sweep, history pinned), and
the expensive keys take `stale_for`: past their ttl they are served at once while one worker thread rebuilds
them; only an entry older than ttl + stale_for makes a request wait. A background pass (`api/prewarm.py`)
builds each saved league's slow pages at startup and repeats every 10 minutes on game days (3 hours
otherwise). `fresh=true` and `POST /api/refresh` rebuild at most once per 30 s (per league for basketball, and
`fresh` now clears only basketball's league keys, not football's). Only the background poller writes the
basketball points log; opening Lock-In or Matchup no longer adds rows.
**Why:** One cold Today (28 s) froze every other request, warm hits included (13.9 s measured), and the first
visitor paid for every simulation. Repeated Refresh taps repeated full rebuilds, and every open device appended
to the points log.
**Trade-offs:** The old cache was the simplest thing that could not race; this one has more moving parts and a
worker pool of 4. A stale answer can be up to ttl + stale_for old (Today 5 + 30 minutes, the Lock-In bundle 2 + 15) until the
rebuild lands, EXCEPT when a decision is close: the Lock-In bundle must be at most 3 minutes old when any rostered or
opposing player's game is live or tips within 60 minutes, and Today at most 6 minutes old from 1 hour before to 3.5
hours after any kickoff (`stale_ok`). Lock-In/Matchup/Waivers responses carry `freshness.age_seconds`/`built_at`, Today `built_at`. Startup now does background work (turn it off with FFAPP_NO_PREWARM=1 or
FFAPP_NO_ALERTS=1). Build D's user scoping is not part of this (single user).
**Where:** `api/state.py` (`cached`, `clear`, `fresh_ok`), `api/prewarm.py`, `api/main.py` lifespan,
`api/routers/nba.py::_bundle`, `ffproj/nba/service.py::build_bundle`, `tests/test_cache.py`.
## 2026-11-19 · Football injuries: Questionable is a chance to play, fitted on history; the feed refreshes around kickoff and is cut server-side

**Decision:** A Questionable player (nflverse report status) now carries `p_avail`, his chance to play, from history by last
practice (DNP / Limited / Full) and position (`scripts/play_model.py` -> `artifacts/play_model.json`, shrunk toward status x
practice, then status). This week's projection becomes P(play) x points-if-he-plays, his P10/P50/P90 become the matching
mixture (a (1 - p) chance of 0), and every matchup / optimizer simulation gives him 0 in the other draws
(`VarianceModel.simulate` reads `p_avail`). The expert blend compares him on his if-he-plays number so it does not undo the
discount. Applies only to the live week and only with the artifact present; past weeks, backtests and all other football
numbers are unchanged. Doubtful stays "out": 0 of 43 held-out Doubtful players played. Player rows gain `injury_info`
(status in words, detail, body part, return date, news and its time, practice line, p_play, source) and the endpoints say when
the injury news was fetched (`injury_updated_at`). Game days: from 90 minutes before each kickoff through kickoff the alert
job checks every 4 minutes and the ESPN feed cache (`injuries.FEED_TTL`) drops from 15 to 4 minutes; an INACTIVE designation
counts as out. The cached ESPN payload keeps only non-Active entries, entries with a game designation, and the user's
rostered players (8.8 MB -> about 0.2 MB).
**Why:** Questionable players sat out about a third of the time, so counting them as playing overstated them (Brier 0.329 as
"always plays" vs 0.196 fitted on held-out 2024-26 games). Practice pattern matters (Full 90%, Limited 70%, DNP 53%).
**Trade-offs:** nflverse stores one practice status per player-week (the last), so history is fitted on the final practice
status, not the Wed/Thu/Fri sequence; the day-by-day line shown on a row comes from ESPN blurbs and our own daily snapshots, and
is only as good as how often the app ran that week. A Questionable player's teammates are not lifted when he sits (he keeps his
full share in the engine). Quarterbacks have their own base rate and recency weighting (their Questionable play rate fell from about
0.75 to 0.3 over 2016-2026); on the held-out seasons QBs are still over-predicted (51% vs 30% actual, 53 games, Brier 0.261 ->
0.236), because the drop came after the fit window. Real game-day behaviour (ESPN flipping to INACTIVE) is covered by a stubbed test only; verify on a Sunday.
**Where:** `ffproj/injuries.py` (`play_prob`, `filter_payload`, windows, practice parsing, `player_blocks`),
`ffproj/live.py` (`player_pool`, `project_week`), `ffproj/variance.py`, `ffproj/ros.py`, `ffproj/matchups.py`,
`api/alerts_job.py`, `api/routers/nfl.py`, `scripts/play_model.py`, tests in `tests/test_injuries.py`.
## 2026-11-19 · Basketball injuries: ESPN feed first, official report as tie-breaker, Sleeper as fallback; constants kept until logged data exists

**Decision:** The NBA model reads injuries from ESPN's NBA injuries feed (12 min cache, 4 min near tipoff, last good copy on
failure) instead of Sleeper's 24-hour copy. On game days the official NBA injury report (PDF) replaces ESPN's tier for that
night's game. Sleeper stays for ids and as the fallback for players ESPN does not list. ESPN's `returnDate` drives the
"major injury" rule (Out with a return date after the week = out every game this week); a plain Out is still next game
only. ESPN marks many ruled-out players "Day-To-Day", so the headline sentence ("has been ruled out for...") is read, but
only while under 30 hours old and only when the return date is after his next game. Each pre-game status is logged by the
background poller (`journal/nba_injury_log.jsonl`); `scripts/nba_injury_rates.py` fits play rates from it. **The P(play)
constants (Doubtful 0.10, Questionable 0.55, Probable 0.90, DTD 0.60, GTD 0.50) are unchanged**, plus "Available" 0.95
for an official clearance, until the log has enough games to replace them. A minutes cap (24, 1-2 games) is read from news
text by regex. The API adds `injury_info` and `injury_updated_at`.
**Why:** A player ruled out at 3 PM was "healthy" in the app until the next day's Sleeper refresh. ESPN's feed is current to the
minute, has return dates (Sleeper's `injury_start_date` is empty for every player) and is keyed by the id the model uses.
**Trade-offs:** ESPN's endpoint is undocumented (cached, falls back). The official PDF needs `pdfplumber` (optional: without
it the app says so and runs on ESPN) and its layout could change (parsed from word positions; tested on four real reports).
The minutes-cap phrases were checked for false positives on the live feed (none) but no real restriction blurb existed that
day to test recall. Injury statuses apply to a player's next game in the projection window, as before: a status for a game
that has already tipped is not told apart. The legacy `injury` string was kept (the web tables read it) and the new object is
`injury_info`.
**Where:** `ffproj/nba/injuries.py`, `officialreport.py`, `data.py::injury_p_play`, `service.py` (`injury_statuses`,
`injury_overrides`, `project_week`, `player_table`, `unmatched_players`), `pointsjob.py`, `api/routers/nba.py`,
`docs/NBA_API.md`, METHODOLOGY 14.5, `tests/test_nba_injuries.py`.

---

## 2026-11-19 · Basketball: matchup view and waiver wire share the lock-in computation; waiver value is points, never prices

**Decision:** `/api/nba/matchup` (both teams side by side, a by-day timeline) and `/api/nba/waivers` (free agents ranked for my
team) read the same cached `WeekBundle` as `/lockin`, so every page quotes the same P(win). The timeline reports the expected
score after each game day and who leads (`p_ahead`, `p_win_if_ahead / behind`), not a per-day "P(win)" (that is the final
P(win) again). Waiver value has two parts kept apart: the change in P(win) and expected points this week (the lock-in engine
re-run with the candidate added and the drop removed on the advisor's own random numbers, only games after he can be activated)
and a rest-of-season value in points (best-lineup value of the next four weeks, a slot's weekly value being the optimal-locking
`ev_lock`). Three drops per add, never a locked player or one whose banked / lockable game a cut would forfeit. Activation
timing comes from the league's own transactions: free agents are instant until their team tips off, then on waivers until the
next 03:09 ET run. Sleeper trending adds are a column. No FAAB price.
**Why:** The engine already answers "what is this roster worth this week"; re-running it with one swap is the same question at
the same price (about 8 ms per swap, so 25 candidates x a few drops fits in a second), and one shared computation cannot
disagree with `/lockin`. In a lock-in league `mean x games` is the wrong ROS measure (a slot scores one game), and a
positions-blind sum would suggest a center for a roster that needs a guard, so the ROS value is a lineup assignment. FAAB:
this league has `waiver_type` 0 and no bids in its transactions (priority waivers in practice), and a price would be an
outcome claim that needs validation in `research/` first (see the FAAB entries below for how long that took in football).
**Trade-offs:** The engine's greedy start rule can lose to benching the new player, so the add is floored at "add and bench
him". Losing a claim (priority) is not modeled. The recently-dropped waiver rule is from the setting, not observed. No trade
value for basketball: a long-term-injured star can look like a free drop (the reason says so). Pre-scoring is a cheap lineup
model, so a candidate whose value is only in the simulated week could be missed outside the top 80 by it. The opponent is
simulated under the base policy only. Unsettled locks are modeled as unlocked and the matchup timeline shows that jump
(`now` vs `start`).
Follow-up the same day: games in progress are conditioned on ESPN's running line and clock (thinned remainder, never below
the line); keeper protection (top ~30 percent of the roster by value once healthy is never a suggested drop); claim priority
shown. **Where:** `ffproj/nba/{matchup,waivers,service,lockin,week,espn}.py`, `api/routers/nba.py`, `docs/NBA_API.md`, `docs/METHODOLOGY.md` 14.4,
`tests/test_nba_ui.py`.

---

## 2026-11-18 · Basketball: a second sport with a lock-in advisor, built on public data only

**Decision:** Fantasy basketball (sport id `nba`, Sleeper leagues) is added as a second sport with its own engine
(`ffproj/nba/`), router (`/api/nba`) and registry entry. The engine has two layers: a per-game, sampleable
stat-line model for every player (hoopR box scores, P(play) + minutes + shrunk per-minute rates, sampler "P"), and
a lock-in advisor for leagues where each slot scores one game a week and a game can be locked after it is played.
The advisor reports, per lockable slot, LOCK or WAIT with P(win) both ways, the expected-points threshold,
the deadline and the reason, plus the recommended next-day lineup. Sleeper does not publish lock state, so the
week state is inferred from `players_points`, box scores and Sleeper's GraphQL substitution times, with every
inference listed in the response `warnings`; a lock you record (`POST /api/nba/lockin/lock`) overrides it. Heavy
results are cached through `api/state.cached`; the fitted model is cached in `data_cache/` (cold start 14 s, warm 0.2 s).
**Why:** The user's main league is a lock-in league and the decision (lock a 28 now, or gamble on a later game) is
exactly an optimal-stopping problem the app can do better than a gut call: in simulation the EV threshold beats never
locking by 46 points and 22 points of win rate a week, and the win-probability rollout adds 3.4 points of win rate
over the EV threshold. Layering (stat lines, then per-format logic) keeps best ball and categories leagues a
formatting problem later. Basketball projections are 3.5-4 percent better than the fair trailing-10 baseline.
**Trade-offs:** Lock state is inferred, not observed (a lock on a player's latest game looks the same as "not
locked yet", equal scores are ambiguous); the GraphQL fields are undocumented and can change, so the builder
degrades to "everyone started all week" with a warning. tf / ff (technicals) have no data and are ignored in
projections. No pace / opponent effect in the model. Injury news is only Sleeper's `injury_status` (cached up to a
day) mapped to judgment-call probabilities. Football alerts, league warm-up and the saved-league lookups skip other
sports' leagues, and a basketball league key is a 404 on the football router and the reverse.
**Where:** `ffproj/nba/{data,model,espn,week,service,lockin,locks,scoring,calendar,sleeper}.py`,
`api/routers/nba.py`, `ffproj/sports.py`, `docs/NBA_API.md`, `docs/METHODOLOGY.md` section 14, tests
`tests/test_nba_*.py`.

---

## 2026-11-04 · Receipts: grade lineups on what was known at kickoff, backfilled from league history

**Decision:** A new Receipts page grades every finished regular-season week for every team in a Sleeper league,
rebuilt from the platform's history (`ffproj/history.py`) rather than from a log the app had to be running to
keep. Your started lineup is compared with the model's recommended lineup at kickoff, in projected points,
win chance against your opponent's actual starters, and real points. The letter grade uses only the win chance
given up (cut-offs from the research distribution: A <= 0.5%, B <= 2%, C <= 5%, D <= 10% a week; a season's
cut-offs are tighter because averages vary less). Each week gets a plain verdict ("Right calls, bad luck", "The
lineup cost you this one"), the individual calls ("Started A over B": projected and real), and the league's
managers ranked the same way. Your pickups are judged against the player dropped over the next 4 weeks.
A baseline grades your earlier seasons in the same league the same way (Sleeper's `previous_league_id` chain,
up to 3 seasons, your team matched by owner), counting only `HOLDOUT_SEASONS` so the model is never graded on
seasons it was tuned on. Receipts and the baseline are warmed in the background (the alerts loop, and right after
a league is connected), in memory only: a restart rebuilds them (~7 s this season, ~13 s per earlier season).
**Why:** Validated in `research/` before branching: the model's kickoff lineup beat what managers started by
+1.25 real points a week (90% CI +0.49 to +2.06, 616 team-weeks); the projected gap turns into real points
almost one for one (slope 0.95); the win chance at kickoff is calibrated (Brier 0.225); and the process gap is a
stable trait (odd vs even weeks +0.73) that relates to winning (-0.31 with win%), while hindsight bench points
are noisier. Backfilling means new users get a full season of receipts on day one, in any Sleeper league.
**Trade-offs:** Sleeper only (ESPN has no comparable public history yet). A player's taxi status is today's, not that week's. Grades are about process: the page shows real
results and hindsight bench points but keeps them out of the grade. About 7 s for a cold season, then cached.
**Update (since shipped):** the benchmark is now the **win-maximizing** lineup, not the max-points one. Receipts
calls `win_max()` (the max-points assignment, then `_local_search`), the same search Today and the Optimizer run,
so the lineup a week is graded against is the lineup the app actually recommended; a user can no longer be marked
down against a benchmark the app never told them to set, and no lineup can beat its own benchmark on win chance.
With no opponent starters to beat the search has nothing to chase and the two agree. `N_SIMS` went from 4,000 to
20,000 so that the graded win-chance differences are larger than the Monte Carlo noise in them (grades cut at
0.5% / 2% / 5% / 10% a week, which 4,000 sims could not resolve cleanly).
**Where:** `ffproj/receipts.py` (`win_max`, `N_SIMS`), `ffproj/optimizer.py` (`_local_search`, `max_points`),
`ffproj/leagues/sleeper.py` (`player_ref`, `taxi`), `api/routers/nfl.py`
(`/leagues/{key}/receipts`, `_kickoff`, `_receipt_week`), `web/src/pages/Receipts.tsx`.

## 2026-11-04 · FAAB advisor v2: worth, role trend and an expected price; no win chances

**Decision:** The FAAB advisor no longer suggests a bid or a chance to win. Per free agent it shows: worth to you
(rest-of-season lineup points per week), the other teams that would start him and their budgets (facts only),
a role trend when his snap / carry / target share just jumped (`ffproj/usage.py`), and an expected price: the
10 / 50 / 90% winning bid in leagues like yours, from a quantile model trained on 46,653 won claims in 504
anonymized Sleeper league-seasons (`scripts/train_faab_price.py` -> `artifacts/faab_price.json`). The league's
own bids this season are shown by position.
**Why:** Backtested in `research/` before branching (docs/BRANCHING.md). The alpha.5 win chance failed: on 643
past bids it scored worse than a constant (Brier 0.31 vs 0.22) and predicted rival bidders with correlation
+0.03. What held up: worth (pickup edge vs the next 4 weeks +0.59; season ppg +0.33); role jumps persist
(snap 59-66%, carry 57-78% of the jump a month later, vs 13-23% for a points spike); and the price model, with
whole leagues held out, ranks winning bids with correlation 0.38 (median error 1.5% of budget, 89% inside the
10-90% range) and beats position / type medians on the user's leagues (corr 0.31 vs 0.01). The user wants the
app to work for other people's leagues, which is why it trains on many leagues and is tested on unseen ones.
**Trade-offs:** The price is a planning range, not a bid that wins; the page says so. D/ST and K have no modeled
price (league history only). Training data stays out of git (other people's leagues, anonymized), so retraining
needs the research cache. Two things tested and not shipped: a riser bump to projections (RMSE -0.06%, fails the
0.2% rule) and "usage risers are underpriced" (not true on 507 leagues: points spikes return more per dollar).
**Where:** `ffproj/faab.py`, `ffproj/usage.py`, `ffproj/data.py` (snap counts), `api/state.py` (`usage`,
`draft_info`), `api/routers/nfl.py` (`_faab`), `web/src/pages/Waivers.tsx` (`FaabPanel`), Today's pickup badge.

## 2026-11-03 · One short-lived branch per page change; validate in research/ first

**Decision:** `main` stays shippable. Each page change gets its own branch (`feature/`, `fix/`, `chore/`) cut
from `main`, merged by pull request and deleted. Shared backend pieces land first in a `chore/` branch.
Versions are bumped only on `main` at release time. Features that claim something about outcomes are
backtested in the git-excluded `research/` folder before any branch. Details: `docs/BRANCHING.md`.
**Why:** The user wants each page's work organized on its own branch. Until now everything went straight to
`main` in large mixed commits (alpha.4 and alpha.5 each bundled several pages), which made it hard to see or
revert one page's change. Alpha.5 shipped a FAAB win chance that a later backtest showed doesn't hold up; a
validate-then-branch rule keeps that out of `main` (UX), one PR per page keeps history readable (DX), and the
written rules let agents follow the same process (AX).
**Trade-offs:** Branches are per change, not permanent per page: permanent page branches would drift because
most changes touch shared files (`nfl.py`, `types.ts`, `hooks.ts`). More PRs and rebases than committing to
`main`. Version bumps wait for release so parallel branches don't conflict on `VERSION`.
**Where:** `docs/BRANCHING.md`.

## 2026-11-03 · Today prices every move in title odds, with a win-chance fallback

**Decision:** Today collects moves from the existing engines (optimizer swaps, waiver pickups with the drop
advisor's cut, streaming adds) and prices them in one unit. Roster moves: one season simulation (6,000 runs,
common random numbers) of your roster as is and with each add; worth = change in title odds. Lineup swaps:
each scored alone on the optimizer's simulation, times leverage = P(title | win this week) - P(title | loss).
If title odds are under 0.5% or leverage is under 0.5 points, the unit is this week's win chance, and roster
moves that add title odds are still kept. Same-position roster moves are alternatives: one is listed.
**Why:** The answers were spread over nine pages. One sorted list with one number answers "what now?" (UX).
On the user's MSBA league every team makes the playoffs, so leverage was 0.2 points: ranking by title odds
there would have buried a +4% win-chance QB swap, which is why the fallback exists and the page says so. The
engine is pure functions over existing modules, with tests (DX/AX).
**Trade-offs:** Title odds assume each team starts its best projected lineup, not the one set now. A streaming
add is priced as a permanent add (later switches aren't simulated). Trade ideas aren't in Today yet (the
finder needs marked players). Platforms are read-only, so the buttons link to the page where you act.
**Where:** `ffproj/today.py`, `GET /api/nfl/leagues/{key}/today`, `web/src/pages/Today.tsx`.

## 2026-11-03 · FAAB bids from worth, rival claim habits and the league's own claim rate

**Decision:** Worth = rest-of-season lineup points a player adds to each team (playoff weeks 1.5x), per
remaining week. Willingness to pay = budget x min(1, worth / 20 pts per week). A rival bids with probability
activity x min(1, claims / his rank of the player) x min(1, worth / 1 pt), then scaled so the average priced
player draws the league's observed rival claims per claimed player. Bid amounts are lognormal around
willingness. Suggested bids are the smallest reaching 40% / 70% / 90% win chance; fair is capped at your
worth; round numbers are bumped by $1.
**Why:** The first version (10-pt scale, every rival who'd start him bids) said a D/ST needed $31 to win. The
user's leagues' history (99 and 116 claims this season) showed median winning bids of $0-3 and 1.2-1.4 claims
per claimed player. The 20-pt scale and the claim-rate scaling bring the advice in line: about $3 for a D/ST,
$1 for an uncontested TE. History is shown on the page so the user can judge the advice (UX), and every
number in the panel says where it came from (DX/AX).
**Trade-offs:** The 20-pt scale is checked against two leagues, not fitted; the scoring of past bids against
outcomes (did "fair" win?) needs pre-waiver projections we don't keep yet. Worth ignores the player a full
roster cuts. Sleeper only (ESPN FAAB needs its transactions endpoint).
**Where:** `ffproj/faab.py`, `ffproj/leagues/sleeper.py` (`waiver_bids`), `api/routers/nfl.py` (`_faab`),
`web/src/pages/Waivers.tsx` (Bid column, `FaabPanel`).

## 2026-11-03 · One drop advisor for waivers and streaming

**Decision:** Keep value = max(rest-of-season lineup cost, 0.5 x trade value). Lineup cost is the points your
best lineup loses each remaining week without him and with nobody added, on injury-priced projections, with
playoff weeks weighted 1.5x. Trade value is `values.market_pts` (market rank on our points scale). The lowest
keep value is the suggested cut, ties going to fewer raw points. Waivers' "auto" drop and the streaming plan
both use it. The background check pre-builds the season context it needs.
**Why:** The old rule (lineup cost over the next two weeks) could suggest cutting a star who is out now but
back for the playoffs, or a bench player the trade market values. The new inputs already existed (season
context, injury model, market values, playoff weeks). One advisor means one answer and one reason string
everywhere (UX). It's a pure function with tests and an endpoint (DX/AX).
**Trade-offs:** "Nobody added" overstates what a K, D/ST or TE costs when the waiver wire has a similar
player. That keeps your only kicker from being cut, and the reason line names the free agent who'd replace
him. The 1.5x and 0.5 weights are judgment calls, not fitted. If the season context fails, waivers fall back
to the two-week rule (`drop_basis: "two_weeks"`) and the page says so.
**Where:** `ffproj/drops.py`, `api/routers/nfl.py` (`_drop_advice`, `_stream_drop`), `Waivers.tsx`,
`StreamPlanner.tsx`.

## 2026-11-03 · TE streaming, and "keep" vs "swap" streaming

**Decision:** TE is streamable where the league starts exactly one TE (two-TE leagues hold theirs). TE and QB
use a "keep" model: your starter stays, and the plan's state is which streamer (if any) sits next to him.
Each week counts the better of the two, and each new streamer is one move (a bench drop). D/ST and K keep
the "swap" model: one spot changes hands.
**Why:** The user asked for TE streamers. On their league the swap model said to drop Colston Loveland for
his bye week and re-add him later, which no manager would do. Keeping the starter matches how people stream
TEs (bye weeks, bad matchups) and gives a plain answer: "Keep Loveland and add Okonkwo for week 10".
**Trade-offs:** It doesn't pick which bench player to drop (the Waivers tab's drop suggestion covers that).
An elite TE almost never gets a stream suggestion, which is correct.
**Where:** `ffproj/streaming.py` (`KEEPERS`, `_best_path`), response fields `mode` and `starts`.

## 2026-11-03 · Playoff Lens ranks targets by lineup points added, not raw points

**Decision:** For each remaining playoff week, build your best lineup exactly, then re-run it with each of the
80 best outside players added. A target's worth is the summed gain (at least 1 point), shown beside its
trade-market value ("points per 1k"). Cells are tiered against the position's league starter level that week
(flex not counted). Core starters (who start in at least half the weeks) who sit a round are flagged with
their fill-in.
**Why:** Raw playoff points over-rank players at positions you're already strong at. Lineup gain is what
actually changes your playoff score. The trade and waiver links make it actionable (UX), and the engine is a
pure function over existing projections (DX/AX).
**Trade-offs:** It's a dedicated page, not the toggle on Values the spec proposed: Values is already dense,
and a separate page keeps it independent and loads from the cached season context. Weeks without lines are
nearly flat. That's shown honestly rather than over-shaded. A study of how much late-season matchups
actually predict is still to do.
**Where:** `ffproj/playoffs.py`, `GET /api/nfl/leagues/{key}/playoffs`, `/nfl/playoffs`.

## 2026-11-03 · Streaming is a small dynamic program with a user-set move cost

**Decision:** Over the next 4 weeks, the state is who you hold. Value is projected points (0 on a bye, and 0
for a pickup whose game is already final). Each switch costs "free" 0, "cheap" 1.5 or "precious" 4 points.
The candidates are your current player plus the 12 best free agents. QB is offered only in 1-QB leagues.
**Why:** Streaming one week at a time wastes moves. The cost knob lets FAAB and waiver-priority leagues say how
scarce moves are, without the app guessing. It's a "Streamers" tab on Waivers, where pickups already happen.
**Trade-offs:** It plans one slot (your best player at the position). It doesn't bid FAAB (#4 will). It
re-plans as lines post, so later weeks are softer. The season-replay check against "best each week" and
"hold" is still to do.
**Where:** `ffproj/streaming.py`, `GET /api/nfl/leagues/{key}/streaming`, `web/src/components/StreamPlanner.tsx`.

## 2026-11-03 · Build order for the "next ten" upgrades

**Decision:** Decision journal first (it feeds #5 Receipts), then #2 Start/Sit Duel and #3 What Changed, then
#8 Playoff Lens and #9 Streaming (both done). Then #1 Today and
#4 FAAB (0.4.0-alpha.5). Open: #5 Receipts (after week 9's games, so it can be checked on real lineups),
#6 Usage/xFP, #7 Draft, #10 Insurance.
**Why:** Receipts need weeks of logged decisions before they can say anything. Logging now means the data
exists once the feature is built.
**Where:** `ffproj/journal.py`, `ffproj/duel.py`, `ffproj/changes.py`.

## 2026-11-03 · The journal is append-only JSONL on this computer

**Decision:** `journal/decisions.jsonl`, one versioned event per line (`v`, `ts`, `kind`, `key`, `sig`,
`season`, `week`, `league_key`, `team_id`, `data`), gitignored, with its path overridable by
`FFAPP_JOURNAL_DIR` (the tests use a temp folder). An event is skipped if its `sig` matches the last one with
the same `key`.
**Why:** UX: personal data stays local, like `user_settings.json`. DX: no database, and a crash mid-write
loses at most one line, which readers skip. AX: `grep`/`tail` work on it and the schema is in the module
docstring. Dedupe keeps the file small while the background job checks every 5 to 15 minutes.
**Trade-offs:** Not shared across devices. Reads scan the whole file (fine for a season of events).

## 2026-11-03 · Lineups are journaled by the background alerts job

**Decision:** Each alerts check also runs the optimizer (the same sims and seed as the Optimizer page) and
logs `lineup` events: what's started, what's recommended, and both win chances. A new event is written when
the lineup, the advice or the odds (rounded to the point) change.
**Why:** The job already re-syncs lineups every 5 minutes before kickoff, so the last event before a game is
the lineup you locked in. Nothing to click.
**Trade-offs:** Only covers the time the app is running. Adds one optimizer run per league per check
(about 1 to 3 s, on a background thread). A journal failure is reported in `errors` and never blocks an alert.

## 2026-11-03 · Start/sit is judged by win chance, with honest toss-ups

**Decision:** Every candidate is scored on one correlated simulation (common random numbers). The other
candidates sit and their open spots refill from the bench at max projection. There are three goals: win,
points and floor. A call is a "toss-up" when the gap is under 0.5 points of win chance or under 2 paired
standard errors.
**Why:** It answers the real question ("does this help me win?") and doesn't overstate tiny edges.
**Trade-offs:** Free agents can be compared, but adding one doesn't model the drop it would need.
**Where:** `GET /api/nfl/leagues/{key}/duel?ids=a,b`, the `/nfl/start-sit` page, and "Compare these two" on
Optimizer moves.

## 2026-11-03 · "What changed" uses an exact Shapley split of the projection's own structure

**Decision:** Every rebuild of this week's projections is snapshotted (parquet, per scoring, only when the
content hash changes). A change is split across chance to play × team volume × share × points per
opportunity × expert factor, per channel (targets, carries, dropbacks), using Shapley values. K and D/ST
split into model × expert factor. A factor that's undefined on one side (ruled out, no role) takes the other
side's value.
**Why:** The parts add up to the change exactly (on real data: within 0.005 pts), so the explanation can't
drift from the number. It is tested in `tests/test_changes.py`. Triggers come from the snapshots themselves
(own ruling, same-position teammate first, line moves, expert consensus).
**Trade-offs:** "Efficiency" mixes per-play skill with the Vegas scaling on yards and TDs, because the
snapshot does not store the environment multiplier separately. History starts when the app first runs.
**Where:** snapshotting is in `api/state.projections`. Also `GET /api/nfl/changes`,
`GET /api/nfl/players/{id}/history`, the `/nfl/changes` page, and the player-page history strip.

## 2026-11-19 · NBA model v2: early-season fix, shared game factor, opponent defence, tail calibration

**Decision:** (1) Early-season terms (`exp(-team games / 6)` and its interaction with recent minutes) in the minutes
ridge and the P(play) logistic. (2) Per game and sim, one shared final margin and pace factor; the margin
drives starters' minutes (blowouts), the pace factor scales both teams. (3) The opponent's points allowed scales each
counting-stat rate (slopes fitted per stat). (4) Shooting-volume "hot night" sd 0.15 to 0.07. The expected margin comes
from team scoring form, NOT from betting lines. Market lines are built (`ffproj/nba/odds.py`, 99.9 percent
historical coverage) and tested, but off by default (`project_games(use_lines=True)`).
**Why:** First-5-games bias was +0.4 to +1.3 in every season (stale carried-over minutes), now about 0.1. RMSE
7.0764 to 7.0385 overall; same-game residual correlations went from 0.017 to 0.03 (data: 0.03 to 0.04); 40+
over-statement 1.5x to 1.07x. Lines did not improve RMSE over team ratings (7.0396 vs 7.0385) and add a network call
to the hot path.
**Trade-offs:** Team totals are slightly over-dispersed (z sd 0.92). The minutes correlation between teammates is
still low (0.07 vs 0.10). Triple-doubles are 12 percent under-predicted. Cached fits from before are refitted once
(`MODEL_VER`). The `Projection` interface is unchanged.
**Where:** `ffproj/nba/model.py`, `ffproj/nba/odds.py`, METHODOLOGY section 14.6.

## Lock-In card: one rule, one chance change, undo for manual locks

**Decision:** Each Lock-In card leads with the rule "Lock only at X or more" (`v_next`), then a reason that starts with the
player's own next game and its projection. The two whole-week win chances are shown once, as one difference ("+13 points
of win chance if you wait"); the raw pair sits in a collapsed "numbers behind this". The reason no longer calls the
whole-week plan gap "the slot's value" (it includes the bench option and later games, so a 14.2 projection appeared to
beat 18.5 by 10.3). "I already locked this" can be undone (`DELETE /api/nba/lockin/lock`, an undo toast, and an Undo
button on a manual lock in the lineup). Cards group by deadline; groups more than 6 hours away start collapsed.
**Why:** Review of the real league (basketball.md): the number a manager acts on was 12 px grey text, and the reason text
read like a computation error. A mis-tap silenced advice for the slot all week with no way back.
**Trade-offs:** Wording only: no change to the model, the policy or any probability. Inferred locks cannot be undone (they
are not stored), only recorded ones. The 6 hour collapse rarely triggers on a day where most calls share one deadline.
**Where:** `ffproj/nba/lockin.py plain_reason`, `ffproj/nba/locks.py remove_lock`, `api/routers/nba.py undo_lock`,
`web/src/pages/LockIn.tsx`.

## 2026-11-19 · NBA formats: best ball and H2H categories (backend), format detection

**Decision:** Add best ball (best valid lineup per week or day from the per-game samples; team outlook, waivers, player
values, optional values-only draft board) and H2H categories (per-sim category totals, per-category win chance and
leverage, P(win) = more categories, daily lineup advice, waivers by expected categories won) as new endpoints under
`/api/nba/bestball` and `/api/nba/cats`. A league's format comes from `ffproj/nba/formats.py` (a saved override wins).
**Why:** Phase 5 of the plan. Verified on six real Sleeper NBA leagues: all are Lock-In (`game_mode = 1`); Sleeper's docs say it
has no NBA categories format and give no NBA best-ball evidence, so these formats are reached by an explicit league override
(`PUT /api/nba/leagues/{key}/format`) and detection of `best_ball = 1` / category hints is labelled assumed. The owner's league stays
lock-in and its endpoints are unchanged. Best ball period defaults to the week (football help article), `day` supported.
**Trade-offs:** Categories lineups are an assumption (no lineup history on Sleeper): the best valid lineup by season-to-date
value each day, stated in every response. Backtested win chances are overconfident at the extremes and best-ball totals ~7
percent high because P(play) is over-confident for stars and absences do not persist across a week (METHODOLOGY 14.7); a
thinning recalibration helped but over-corrected and is not shipped. There is no expert-rank source, so the draft board is
values only. Waiver value for categories is this week only.
**Where:** `ffproj/nba/{formats,lines,bestball,cats,fmtservice,catservice}.py`, `api/routers/nba.py`, `docs/NBA_API.md` "Formats".

## 2026-11-19 · NBA P(play): train on every team game, not only the rows the box lists

**Decision:** Fit and run P(play) on a complete player-game grid: team games a player sat out without ESPN listing him become DNP
rows (`data.fill_absences`; at fit time also up to 30 team games past his last row), and the absence streak enters as flags with
minutes / availability interactions plus back-to-back x minutes, back-to-back x healthy and late-season terms. `MODEL_VER` 2 to 3
(cached fits refit once). No global rescale or thinning. Also: `officialreport.parse_player` splits glued suffixes ("ButlerIII").
**Why:** The 0.88 / 0.88 calibration was checked on existing rows only; the box omits about 13 percent of a rotation player's team
games (16 percent for stars), so P(play) was 0.96 for stars who played 0.84 of their team's games (the formats backtest of
METHODOLOGY 14.7 exposed it; diagnosis in 14.8).
**Result (walk-forward 2022-23..2025-26):** P(play) Brier 0.193 to 0.106, per-game fantasy bias +1.93 to -0.01, RMSE 8.41 to 7.37
on the full universe. Formats backtest: best-ball weekly bias +43.9 to +5.4, MAE 60.5 to 50.3, coverage 0.558 to 0.683; category
Brier 0.1925 to 0.1858; matchup Brier 0.1988 to 0.1833.
**Trade-offs:** On the old benchmark set (existing rows only) RMSE is 7.08 to 7.35 and bias +0.04 to -0.99: that set drops
absences, so it is the wrong yardstick. Stars are still 1 point over (3-4 in the formats pool); category win chances stay
over-confident at the extremes (variance, not availability); absences do not persist across a week's games. An unflagged player's
next game is slightly low once the injury feed is live (the baseline includes announced absences; no history to fit it).
**Where:** `ffproj/nba/data.py fill_absences`, `ffproj/nba/model.py` (`derive_absence`, `PLAY_FEATS`, `build_state(tail=)`,
`MODEL_VER`), `ffproj/nba/officialreport.py`, METHODOLOGY 14.8.

## 2026-11-19 · ESPN basketball leagues (backend)

**Decision:** Support ESPN fantasy basketball leagues (public by id, private by espn_s2/SWID like football) because ESPN has H2H
categories, H2H points and roto, which Sleeper lacks. `ffproj/nba/espnleague.py` produces the same `NbaLeague` the engines read
(ESPN athlete ids are used directly; Sleeper ids are attached when the name match knows the player). Format comes from
`scoringType` + `lineupLocktimeType`. Lock-in endpoints return 400 for ESPN; new `/points/matchup`; `/cats` and `/bestball` work.
**Why:** The owner asked. Verified on four real public leagues; the engine's week-5 category totals match ESPN's own for both
teams of two leagues. ESPN keeps each day's lineup, so past days use real lineups (Sleeper must assume them); dropped players
who scored for the week are kept as "ghost" lines so totals still match.
**Trade-offs:** No live H2H-points league existed to run the points engine on; roto has no engine; a two-week playoff period is
analysed one week at a time; no ESPN transaction feed (waiver timing = `waiverProcessDate`); a bulk id scan got the dev machine
CDN-blocked for ~25 minutes, so fetches are spaced and a block is remembered.
**Where:** `ffproj/nba/{espnleague,pointsservice,fmtservice,catservice,cats}.py`, `api/routers/{nba,meta}.py`, `tests/test_nba_espn.py`,
`tests/data/espn_fba/`, `docs/NBA_API.md` "ESPN leagues".
