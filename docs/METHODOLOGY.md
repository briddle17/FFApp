# Methodology review

This document covers the statistical and mathematical choices behind FFApp: what each part assumes, how
sound that assumption is, what was tested, and what's still open. Numbers come from the walk-forward
backtest. Tuning uses 2019–2022, and the holdout is 2023–2026, which is never used for any choice.

## 1. Architecture: why a structural model

The projection is built top-down: **Vegas implied points → team volume → player share → efficiency →
stat line → points**.

- **Why structure instead of a single regression on fantasy points:** fantasy points are a product of
  volume and efficiency, each with very different signal-to-noise ratios. Volume (targets, carries) is
  stable week to week. Efficiency (yards per target, TD rate) is mostly noise. Modelling them separately
  lets each be shrunk by the right amount. A single fantasy-point model mixes them.
- **Why Vegas as the anchor:** betting markets fold in injuries, QB changes, weather and matchup quality,
  and they're hard to beat. Every opponent and context effect enters through the implied total and spread.
  The tests below show that adding our own matchup or QB-context adjustments on top of the market doesn't
  help.
- **Scoring independence:** the model projects stat lines, so any league's scoring applies after the fact,
  including synced Sleeper and ESPN rules.

## 2. Recency: exponentially weighted history

Every history feature is an exponentially weighted sum over prior games:
`S = Σ x_j · 2^(−Δt/h)`, where Δt is measured in "football weeks" and an offseason counts as
`offseason_gap` extra weeks.

- **Why exponential:** it's the simplest estimator that discounts old information smoothly. It's equivalent
  to a local-level (random-walk-plus-noise) model, whose optimal Kalman filter is an exponential smoother.
  The half-life is that model's signal-to-noise ratio expressed in weeks.
- **Separate memories:** role (shares), efficiency and team volume each get their own half-life, because
  they change at different speeds.
- **The tested balance (goal 1).** Every candidate is scored on the *same* fixed set of fantasy-relevant
  player-games (projection or baseline of 5 or more under a reference model):

  | role half-life (weeks) | tuning RMSE | holdout RMSE | holdout bias (actual − proj) |
  |---|---|---|---|
  | 2.5 | 6.605 | 6.504 | +0.28 |
  | **4 (chosen)** | **6.605** | **6.502** | +0.25 |
  | 9 | 6.607 | 6.509 | +0.23 |
  | 20 | 6.636 | 6.546 | +0.28 |

  - **Anything from 2.5 to 9 weeks performs the same.** 20 weeks is clearly worse. Efficiency memory is best
    around 16–32 weeks; shorter chases noise.
  - **Correction:** an earlier grid in this session suggested 13–20 weeks. That came from scoring each
    candidate on rows selected by its own projections. A longer memory changes *which* players clear the
    5-point bar, not just how well they're projected. On a fixed row set the effect disappears.
  - **Why the balance matters less than intuition suggests:** two-level shrinkage (section 3) already blends
    recent role with long-run role. The half-life only decides how much of the long-run role to borrow.
  - **The baseline gets the same courtesy (audited).** The naive points-per-game baseline uses the same 4-week
    half-life as the model, which could flatter the model if the baseline's own optimum were elsewhere. Tuned
    independently on `TUNE_SEASONS`, it is: its best half-life is about 16 weeks (6.91 RMSE, against 7.19 at
    4.0 weeks). A properly tuned baseline is still clearly behind the two-timescale structural model
    (6.65 tune RMSE), so the comparison in section 10 and EVALUATION holds, if by a little less than the
    4-week numbers imply.

## 3. Shrinkage: empirical-Bayes style

Rates use `(Σ num + k·prior) / (Σ den + k)`, which is the posterior mean of a Beta-Binomial (or
Gamma-Poisson) model. `k` is the prior's weight in pseudo-observations.

- **Efficiency** shrinks toward positional league means with large `k`, so a receiver needs hundreds of
  targets before his own TD rate dominates. This matches the known "stabilisation points" of these stats.
- **Shares** use two levels: recent share → the player's own long-run share → a newcomer prior. Shrinking
  straight to a positional prior was the first version, and it under-projected established starters by
  about 1.7 points.
- **QB efficiency** (YPA, TD rate) shrinkage was strengthened from k = 250/400 to 600/1000 attempts. On
  starting QBs this cut tuning RMSE from 7.563 to 7.541, and it ties the strongest setting on the holdout.
  - Much of the QB over-dispersion the stacking experiment found actually came from a bug: every listed
    starter was forced to 100% of team attempts (section 11).
  - The rest is a backtest selection effect: relievers appear in the data only *because* they played.
- **Limitation:** each `k` is fixed per stat, not learned per player. Hierarchical estimation (`k` from the
  observed between-player variance) would be more principled, but would add complexity for an expected
  gain of about 0.1%.

## 4. Team volume and consistency

- **Volume:** dropbacks and carries come from OLS on [own recent volume, implied points, spread]. Four
  coefficients each on about 1,500 team-games, so overfitting risk is negligible.
- **Consistency:** player shares are made to add up per team. Over 100% (double counting) is scaled down;
  under the norm (vacated volume) is redistributed. Redistribution was the largest single bias fix, from
  −0.59 to −0.15 bias.
- **Participation weighting (live only):** each player's share counts in proportion to how often he
  recently recorded a stat. The live-mode backtest showed that without it, depth charts diluted real roles
  (−0.54 bias; −0.9 for top target-share players).
- **Known asymmetry:** scaling down is proportional, so a team whose shares total 120% takes the same
  proportional cut from its WR1 and its WR5. Removing the excess from the most shrinkage-inflated shares
  (low-history players) would be more accurate. This is open.

## 5. Context: opponents and QB changes (goal 1)

- **Opponent vs position** (`def_weight`): opponent fantasy points allowed by position, shrunk and applied
  on top of Vegas. The tuner never adopted it. The market already prices the matchup.
- **Starting-QB context** (`qb_context_weight`, `qb_context_weight_team`): history from games with a
  different starting QB than this week's counts with weight λ. Tested at λ ∈ {1, 0.75, 0.5, 0.25, 0}:

  | λ (player level) | all rows | QB-change rows | returning-starter rows |
  |---|---|---|---|
  | 1.0 (blind) | 6.625 | 6.114 | 6.099 |
  | 0.5 | 6.631 | 6.134 | 6.113 |
  | 0.0 | 6.689 | 6.424 | 6.282 |

  Team level only: flat (6.6250 vs 6.6243).

  - **Why it doesn't help:** a player's share hardly moves with the QB. Henry had 65–77% of Ravens carries
    with both Lamar and Huntley. What moves is team scoring and efficiency, and Vegas already prices the
    starter: Baltimore's implied total goes from about 21 back to 25.75 with Lamar. Throwing away games only
    adds noise.
  - **Henry specifically:** the Lamar return enters through the implied total. His TD expectation scales
    with implied points, and his yardage efficiency partly does too. In Week 8 he projects 15.3 half-PPR;
    discarding every Huntley game gives 15.9. Only 0.6 points remain once the market is in the model.

## 6. Distributions (floors, ceilings)

- **Scale:** `sd = a + b·proj + Σ c_k·(v_k − mean v_k)` per position (`ffproj/variance.py`). The first two terms
  are the projection itself: residual spread grows with projection, though more slowly than a Poisson count
  would.
- **Player-level spread (`VOL_COLS`).** Two per-player features now enter the scale, both from
  `model.predict_players`: `past_sd`, a shrunk, strictly-prior exponentially weighted SD of the player's own past
  fantasy points, and `td_share`, how much of his projection is touchdown points. Both are centred, their
  coefficients are constrained `c ≥ 0` (a reading can widen a range, never narrow it below the structural
  scale), and they are fitted on the tuning seasons only. A frame without the columns still works: the terms
  drop out and the spread falls back to `a + b·proj`, which is what a debutant or a D/ST gets. There is one
  code path for backtest and live, so the live ranges are the ones that were scored.
- **Shape:** empirical quantiles of standardised residuals, by projection bucket. Fantasy outcomes are
  right-skewed with a dud mass near 0, and low-projection players are more dud-prone. Bucketing fixed P10
  coverage, which had been at 13.5% instead of 10%.
- **Questionable players** carry `proj_full`, the if-he-plays projection, so the mixture range is built from the
  conditional number rather than from `proj / p_avail` (a 5% chance to play would otherwise inflate it 20×;
  `PA_DIV_FLOOR` bounds the fallback when the caller does not carry `proj_full`). Section 13 covers `p_avail`.
- **Holdout calibration (2023–26, n = 17,612).** The player-level terms are a small, consistent gain:

  | | before | after |
  |---|---:|---:|
  | mean pinball loss | 1.46652 | 1.46562 |
  | P90 pinball loss | 1.2509 | 1.2479 |
  | volatile-tercile coverage (80%) | 79.51% | 80.27% |
  | volatile tercile above P90 | 11.70% | 11.41% |

  The ceiling also stops being a relabelled projection: within a position, ranking by ceiling no longer matches
  ranking by projection exactly (rank correlation WR .996, RB .998, TE .992, K .891, against 1.000 before).
- **How much is left there, measured.** Not much. A blunt ceiling is largely structural: `past_sd` correlates
  0.75–0.78 with the projection itself, so most of what a player's past volatility says is already in `b·proj`,
  and its incremental R² on |residual| is only 0.0003–0.002. `td_share` carries the cleaner signal (TD-heavy
  projections really are lumpier). This is why the gains above are in the third decimal: a player-level range
  was the clearest next step, and it was worth about what the regression said it would be.
- **Open issues:**
  - QB and K land above P90 too often (13.15% and 13.43%). The cause is now diagnosed, not guessed: see
    section 10, item 1.
  - The tails are bounded by the most extreme residual in the data the shape was fitted on.

## 7. Correlation and matchups

- **Method:** a Gaussian copula over the residual quantiles. Pair correlations (QB with own WR, QB with
  opposing QB, D/ST with opposing QB, and so on) are measured from residuals and shrunk toward 0 by
  sample size.
- **Learned values:** QB with own WR +0.28, QB with own TE +0.25, opposing QBs +0.18, D/ST with opposing
  QB −0.42.
- **Limitations, both tested and both left default-off** (`VarianceModel.fit(wr_tiers=, copula_df=)`; the
  defaults are `False` / `None`, i.e. pooled WR ranks and a Gaussian copula). Scored on 3,120 *paired* stacked
  matchups — the lineups where correlation can matter at all — against the same draws:
  - **WR role tiers.** Pair correlations are averages over all WR ranks, and the split is real in the data:
    QB with a team's top receivers correlates 0.305, against 0.204 with its depth receivers. Splitting them
    anyway made win probabilities slightly *worse* (+0.00004 ± 0.00006 Brier). Fitting two pair correlations
    off a sample that used to fit one costs more than the finer structure buys.
  - **Tail dependence.** A Gaussian copula has none, so it understates "everything booms together" shootouts.
    A Student-t copula (df = 15, a shared shock scale) is indistinguishable from assuming independence
    altogether: −0.00017 vs −0.00018 Brier against the Gaussian baseline.
  - Neither is deleted; both stay as switches so the experiment is reproducible. The honest reading is that
    on this scoring and these lineup sizes, the copula's *shape* is not where the remaining error lives.
- **Validation:** synthetic held-out matchups score Brier 0.220, against 0.228 for the thread's ESPN-style
  formula. For randomly drawn lineups, correlations barely matter (independent players score the same
  0.220). They matter for stacked lineups.

## 8. Would an ML model help? (goal 2)

The experiment is in `scripts/ml_experiment.py`. Training uses only tuning-season walk-forward predictions;
evaluation is a single pass over the holdout, with a block bootstrap by week.

| Method | Holdout RMSE (skill) | Δ vs structural | 95% CI |
|---|---|---|---|
| Structural model | 6.511 | — | — |
| Per-position linear recalibration (12 params) | 6.485 | −0.026 | [−0.038, −0.016] |
| Gradient-boosted residual correction | 6.466 | −0.045 | [−0.061, −0.029] |
| Gradient-boosted direct model | 6.464 | −0.047 | [−0.066, −0.029] |

- **The gain is real but small** (0.7%), it holds in all 4 holdout seasons, and almost all of it is QB
  (−2.7% RMSE at QB; RB and WR about 0; TE slightly worse).
- **It points at a fixable structural flaw.** The correction mostly undoes QB over-dispersion (slope 0.84).
  The right response is to fix QB shrinkage in the structural model, which is interpretable and survives
  model changes, not to bolt on a black box.
- **The direct ML model matching the structured one** shows the features carry the signal. The structural
  model is what makes those features exist (shares, implied, projected volume), and it keeps the output
  explainable ("5.8 targets × 0.62 catch rate").
- **Re-run on the final, bug-fixed model:**

  | Method | Holdout RMSE (skill) | Δ | 95% CI | Seasons better |
  |---|---|---|---|---|
  | Structural model | 6.563 | — | — | — |
  | Linear recalibration | 6.537 | −0.026 | [−0.038, −0.017] | 4/4 |
  | Gradient-boosted residual correction | 6.537 | −0.026 | [−0.042, −0.010] | 3/4 |
  | Gradient-boosted direct model | 6.532 | −0.031 | [−0.049, −0.014] | 3/4 |

- **Verdict: no ML layer for now.**
  - The remaining gain is 0.4%. A 12-parameter linear recalibration matches the tree model, so there's no
    non-linear signal to justify a black box.
  - Part of the gain comes from conditioning on "this player recorded a stat line", which a live projection
    can't know.
  - The cheap option (the per-position linear recalibration) can be revisited after a few live weeks are
    scored by the live-mode backtest.

## 9. Validation design

- **Walk-forward features:** every feature uses only games strictly before the row.
- **Two-way split:** tune on 2019–2022 and judge on 2023–2026. Every fitted piece (regressions, priors,
  variance model) only sees seasons before the window it's scored on.
- **Expanding-window refits, and no past-week leak.** `backtest.backtest_frame` refits once per scored season
  with `train_end = s − 1`, so season *s* is projected by a model that has never seen any part of it, and later
  seasons get the benefit of the earlier ones rather than one frozen fit for the whole window.
  `live.project_week` passes `before_week`, which cuts the current season off at the week being projected
  (`model.train_mask`), so an in-season live fit learns only from games already played. Before this, a live fit
  could see the rest of its own season: the measured effect was small (0.07 maximum absolute difference in
  projected points) but it was a real past-week fit leak, and it is gone.
- **Guarded coordinate search:** a change must cut RMSE by at least 0.2% to be adopted.
- **RMSE objective, not MAE:** MAE rewards projecting medians, which under-projects skewed fantasy scores.
- **Live-mode backtest** (`scripts/live_mode_backtest.py`): re-runs the actual live pipeline (roster pool,
  injury report, participation) as of each past week. This catches differences between backtest and live
  that the main backtest can't see.
- **Remaining risk:** many configurations are compared on the same tuning seasons, so tuning RMSE is
  slightly optimistic (the winner's curse). The holdout guards against this, and the gains are small enough
  that any optimism is about 0.1%.

## 10. Current verdict and next steps

The final tune kept every parameter, since no single change cut RMSE by 0.2% on the fixed row set.

**Holdout (2023–2026), fantasy-relevant skill rows:**
- MAE 5.06 vs 5.48 for the recent-average baseline (7.8% better on the same rows).
- Correlation 0.55 vs 0.47.
- Floor/ceiling bands: 79.5% in the 80% band, 50.1% in the 50% band.
- Win-probability Brier 0.220, against 0.228 for the ESPN-style formula.

**Live-mode 2025 (Weeks 3–17, the real live pipeline):** overall bias −0.04, essentially unbiased.

**Open items, in priority order:**
1. QB/K above-P90 rate is 13.15% / 13.43%, and the cause is a projection problem, not a range problem. An
   oracle decomposition (re-scoring the holdout with the projection's level and scale errors removed, one at a
   time) attributes it to a 2023–26 **level shift** (projections low by 0.71 points at QB, 0.48 at K) plus
   **scale drift** (the spread of actuals grew 11.6% at QB, 7.0% at K). Removing both lands QB at 9.59% and K
   at 10.23%, which is the target. The expanding-window refit of section 9 recovers only 0.6pp at QB and 0.1pp
   at K: refitting recentres the quantiles on the *new* residuals, which preserves the mean error rather than
   removing it. The fix has to be in the QB and K projections.
2. Proportional share capping takes the same fraction from a WR1 as from a WR5 (section 4).
3. The live-mode bias by target-share decile: the top decile is +0.5 over-projected in 2025.
4. A sitting Questionable player's volume does not move to his teammates (the chance of playing itself is now
   priced; section 13).
5. A Gaussian copula has no tail dependence (shootouts), though on stacked matchups a Student-t one did not
   help (section 7).

## 11. Bugs found in the 2026-10-31 audit (all fixed)

Three parallel reviewers covered data/model, statistics/optimizer and live/leagues/app. Every finding was
re-verified on real data before being fixed.

| Severity | Bug | Effect |
|---|---|---|
| High | Schedule used OAK/SD while stats used LV/LAC | 81 team-games and about 990 player-games silently dropped (2016–19); 2019 Raiders projected 0 targets in the tuning window |
| High | Starting-QB share prior used the median (1.000) | Every starter forced to 100% of attempts, about 3.5% too much passing |
| High | Seasons before 2025 crashed the app | Older injury files have a different schema |
| High | A game marked final before stats were published locked all its players at 0 | Wrong matchup odds in the gap between score and stats updates |
| High | Live player pool counted every active player fully | −0.54 bias; −0.9 for top-target players (fixed with participation weighting) |
| Medium | Single-game "inactive" carried into later weeks | Players like Mike Evans would have projected 0 the next week |
| Medium | Old team codes in rosters before 2020 | Duplicate rows and ghost byes in historical weeks |
| Medium | Sleeper 50+ yard FG averaged with 60+ | Kickers scored 0.5–1 pt too high vs Sleeper |
| Medium | Sleeper D/ST forced fumbles and blocked kicks ignored, and hidden from the warnings | D/ST about 1 pt low |
| Medium | QB passing share redistributed up to 100% | Erased the real risk of an in-game injury or benching |
| Medium | Optimizer's "start X over Y" paired players by points | Advice could read "start a QB over a WR" |
| Medium | Tuning row set depended on the candidate (two separate ways) | Spurious recency conclusions, now a fixed reference set |
| Low-med | Baseline fallback used holdout actuals | Headline improvement overstated by about 0.9 points |
| Low | Starter rushing prior used the median; D/ST fumble prior mismatched; translators inherited half-PPR defaults; taxi players startable; weeks without byes crashed; stale caches after refresh; a corrupt settings file could be overwritten | Small biases and robustness issues |

**Verified after the fixes:** every Week 7 score for 287 rostered players in both Sleeper test leagues
matches Sleeper's own points exactly, including kickers and D/STs.

## 12. Rest of season, player values and trades

**ROS backtest** (`scripts/ros_backtest.py`, 2021–25, as of weeks 4/6/8/10/12, 150 season/week/position
splits). History was truncated before the week. Each source was judged on actual PPR points over the rest of
the season, using Spearman within position:

| Skill positions | rank corr | MAE (pts) |
|---|---|---|
| Our ROS projections | 0.427 | 34.1 |
| FantasyPros ROS consensus | 0.444 | 33.9 |
| **50/50 blend (used)** | **0.458** | **32.8** |
| Season-to-date points per game | 0.368 | – |

The blend beat ours in 65% of splits and the experts in 63%. In the blend, the experts contribute only
their order within a position: their k-th RB gets our k-th RB point total, so the scale stays in each
league's scoring.

**Is 50/50 the right weight?** (`scripts/blend_analysis.py`)

Rank correlation peaks across a wide range of expert weights:

| Expert weight | 0 | 0.3 | 0.4 | 0.5 | 0.6 | 0.7 | 1 |
|---|---|---|---|---|---|---|---|
| ROS | .427 | .449 | .455 | **.458** | .458 | .457 | .444 |
| Weekly (2021–25) | .368 | .384 | .386 | .388 | **.389** | .388 | .383 |

- *Choosing the weight from the other seasons* (leave one season out) did no better than fixed 0.5. For ROS it was 0.452 vs 0.458; for weekly, 0.3883 vs 0.3881.
- *Bootstrap 90% range of the best weight:* ROS 0.4–0.8, weekly 0.5–0.7.
- *Per-position weights* overfit, scoring 0.445 vs 0.458 out of sample. The one exception is weekly D/ST: our model alone beat the blend in 4 of 5 seasons, and the experts were worst in all 5. Weekly D/ST therefore uses our model only.
- *Close calls* (two players within 6 expert ranks): every source orders them correctly only 55–57% of the time.
- *Weekly caveat:* weekly rows are players who recorded a stat line, so the experts get no credit for knowing about inactives.

**Projection used in the app** = this blend: the weekly blend for the current week, the ROS blend for later weeks. Our model's own number is kept as `model_proj`. Past weeks have no archived expert ranks in the live feed, so they show our model.

Estimating future Vegas lines from team ratings did not help (0.420, and QBs were clearly worse), so weeks
without lines use the team's own points per game (recency-weighted, shrunk toward the league average over
3 games; `model.team_volume_design`), which does not adjust for the opponent.

On IR: only about 19% of players on IR at a given week are back on the active roster 5–9 weeks later, so IR
counts as out for the rest of the season.

**Player value** = ROS points above the *starter line* (`ffproj/values.py`). The starter line is where
league-wide starting jobs run out once every lineup, flex and superflex included, is filled. Measuring above
the waiver level instead made every backup QB a top "buy" in superflex. Depth is still valued, but in trades,
where lineups are re-optimized team by team.

**Market** = FantasyCalc redraft trade values for the league's shape. They are kept separate from the
experts, because FantasyCalc has no public history and so cannot be backtested. It answers "what will people
pay", not "who will score". The 0.90 agreement between our values and the market in a 12-team superflex
league is in line with the experts' agreement with the market (0.96).

**Season sim and trades** (`ffproj/season.py`, `ffproj/trades.py`): every remaining week, each team starts
its best projected lineup, and all starters are drawn jointly from the variance model. The standings
tiebreaks and the bracket follow the league's settings. Trade before/after sims share random numbers, and a
null trade gives exactly zero change.

**Schedule luck, with a scale (`season.standings`).** The League Analyzer already reported luck as
`actual wins − all-play expected wins`. A raw win differential says nothing about whether it is unusual, so the
spread of that differential is now computed analytically over schedule permutations: a team's H2H opponent in a
week is one draw from the other teams, so its wins are a sum of independent Bernoulli trials and
`luck_sd = sqrt(Σ p·(1 − p))` over the weeks played, with `luck_z = luck / luck_sd`. No simulation, and exact
under the permutation model. A team with 0 or 1 opponents to draw from gets `luck_sd` 0 and `luck_z` 0 rather
than a divide-by-zero. The limit is the model: it assumes any opponent was equally likely each week, which is
true of a random schedule and not of divisional or rivalry weeks.

**Rest-of-season calibration** (`scripts/ros_calibration.py`, `ros.calibrate`). Earlier this section said
ROS projections run "about 4% low". A closer look at the blended ROS numbers the app uses shows something
different:
* The average miss is small: +1.7 points per player over the rest of the season.
* Season-to-season swings are much larger, from −4 to +7. No fixed correction can predict a high-scoring year, and
  a flat per-position factor made out-of-sample accuracy worse.
* What is stable is spread. Over a multi-week horizon, top players are projected too high and the middle too low:
  injuries and role changes even things out. The worst case is TE: the top 6 were 7.3 points too high and TEs
  ranked 13–24 were 7.9 too low.

The fix tested per position was `actual per week = a + b × projected per week`, checked by holding out one season
at a time. It is applied only where it lowered error without hurting the cross-position ranking, which drives
flex and trade values. That was **TE only** (a = 3.27, b = 0.61):

| | TE error | All-position error | Cross-position ranking | Top-6 TE miss |
|---|---|---|---|---|
| Before | 27.85 | 29.09 | .5499 | −7.3 |
| After | 26.98 | 28.98 | .5507 | +1.6 |

Above the fitted range (13.5 points per game), a TE loses the same 2.0 points per game as at the top of the range,
rather than an extrapolated amount. Effect today: McBride and Bowers lose about 10% of their ROS points, mid-tier
TEs about 8%, and low-end TEs about nothing. The current week is never touched; weekly projections are calibrated
separately and are unbiased.

**Open roster spots** (`trade_finder.fill_open_spots`, used by the calculator and finder). A side that sends
more players than it gets picks up free agents with the spots the trade opened. It takes the best available
players by ROS points, 3 per position, and picks the one that adds the most to its lineup, with a 1-point minimum.
Spots that were already empty before the trade stay empty in both versions, so they don't skew the comparison.
Before this, consolidation trades were undervalued for the side freeing the spot.

### Trade finder (`ffproj/trade_finder.py`)

You mark up to 5 players. **Just marked players** searches deals that send only those players: all of them, or any combination if "every marked player must go" is off. **Marked + anyone else** searches deals that send every marked player plus up to `max_give` total from the rest of your roster. The other side of each deal is 1–3 of the partner's top 12 players. K and D/ST are left out.

**Goals.** There are seven:
* Win this week
* Playoff odds
* Title odds
* Rest-of-season (ROS) points
* Playoff-week points
* Floor: your 10th-percentile weekly score, averaged over the remaining weeks
* Boom: your 90th-percentile weekly score, averaged over the remaining weeks

Each goal is set to Off, **Protect**, **Want** (weight 1) or **Priority** (weight 2.5).
* **Fit** = Σ weight × change / unit. One unit is any of:
  * 3% this-week win
  * 2% playoff odds
  * 1% title odds
  * 10 ROS points
  * 5 playoff-week points
  * 0.5 points per week of floor or boom
* **Protect** drops any deal that makes that goal worse by more than its tolerance (1% / 1% / 0.5% / 3 / 2 / 0.2 / 0.2, in the same order).
* **Presets** set the levels: Balanced, Win this week, Title push, Make the playoffs, Raise my floor, Boom potential.

**Stage 1: screen every deal** (a few milliseconds each).
1. **Market screen.** A package is valued as `(Σ v^1.4)^(1/1.4)` of FantasyCalc values, so two mid players are worth less than their sum (a stud costs a premium). The partner must receive at least 0.9× what they send, and you never send more than 1.6×.
2. **Partner realism**, set by the fairness setting:
   * **Realistic**: the partner's ROS lineup loses at most 15 points. This is the calculator's "maybe" line. It is checked again on the simulated result in stage 2.
   * **Win-win**: the partner's lineup must improve.
   * **Market only**: no lineup filter.
3. **Lineups.** Both rosters are re-set every remaining week with a fast lineup fill: dedicated slots first, then flex slots from narrowest eligibility to widest. For the nested slot structures leagues use, this matches the exact (Hungarian) optimizer, which a test checks. This week respects platform locks: a starter whose game is over keeps his slot, and a player traded in after his game can't score for you this week.
4. **Proxies.** Each goal gets a quick stand-in:
   * Win this week: a normal approximation of the matchup.
   * Floor / boom: lineup mean ∓ 1.28 sd.
   * Playoff odds: regular-season points.
   * Title odds: playoff-week points + 0.3 × regular-season points.

   The weighted proxies, with loose Protect checks, pick the shortlist. Quick shortlists 30 deals, Standard 60 and Deep 150, with at most a few per partner.

**Stage 2: simulate the shortlist together.** Every shortlisted deal and split scenario becomes its own version of the league inside one correlated Monte Carlo. Each player is drawn once per week, and every version uses that same draw (common random numbers). Standings, seeds and the bracket come from `season.outcomes`, the same code the analyzer uses. The whole batch costs about one season simulation; KTown, Standard depth: 6,815 deals screened and 67 simulated in about 6s.

Checks against the existing code:
* The current league simulated this way matches `season.simulate`: ROS points exactly, playoff and title odds within noise.
* On the same deal, the finder matches `trades.evaluate` on ROS and playoff odds, and is within about 1 point on title and this-week odds.

**Pickups.** A side left with open roster spots fills them with free agents adding at least 3 ROS lineup points (more than a single bye-week fill-in), and never a second kicker or D/ST: before this rule almost every deal "picked up" one, worth a few points in his starter's bye week, which also padded the partner's numbers past the 15-point guard.

**Will they accept?** Generation stays on market value: what a deal is worth to the partner's roster is a prediction about the other manager, not a reason to hide deals from you. Every result is labelled likely yes / maybe / no by the calculator's rule (below), from the deal's value to his roster and his simulated gain, with the reasons: his role for each player, and which of his needs the deal fills. "Hide deals they'd likely turn down" (off by default) drops the no's. (0.3.0-alpha.1 used the roster test as a filter; it hid market-fair deals, cost 50% more search time, and is now a label.)

**Results.**
* Each deal shows the likely yes / maybe / no, what it is worth to the partner's roster ("1.02x by their roster"), each player's role for them, and which of their needs it fills.
* Deals that differ only by one swapped incoming player are folded into "Also works: X instead of Y".
* Split scenarios (marked players sent to different teams) are simulated in the same batch.
* "Open in calculator" loads a deal into the calculator for the week-by-week breakdown.


### Team needs and value to a roster (`ffproj/team_needs.py`)
Every remaining week each team starts its best lineup. What a player is worth *to a team* depends on how that roster is built:
* **Role.** A start in a dedicated position slot counts 1.0, a start in a flex slot 0.65 (a flex starter is a lineup decision, not a fixture), and a QB in a superflex/OP slot 1.0 (the slot exists to start QBs). Dedicated slots take the best at the position, so a position's starters beyond its dedicated slots are its flex starters. Role = the points-weighted share of remaining weeks in those slots.
* **Replaceability.** A team does not lose a player's points when he leaves, it loses the gap to whoever fills the spot, from any position the slot takes. Replaceability = that gap / his starting points above the waiver level (the best 3 free agents at his position): 1 when nobody on the roster beats the waiver wire for his spot, near 0 for a flex WR whose spot an RB4 fills almost as well.
* **Fit** = 0.25 + 0.75 × role × (0.4 + 0.6 × replaceability). The role dominates: a dedicated starter stays core even when his bench covers him (a superflex QB whose spot a WR could fill is still the QB); replaceability separates the flex and depth pieces a team would actually give up. 0.25 is the floor for a player who would sit (depth, a trade chip): managers value a starter far more than someone they would have to consider starting over someone else.
* **Need premium.** Market value is league-wide demand, and a team with a hole pays more. A player who would start (role ≥ 0.5) at one of the team's need positions is worth up to 25% above market to it, in full once the need reaches 5 points per week above the league's median team. Example: WillthePill99 ranks 12th of 12 at QB with an RB in the superflex (an average QB would add 10 points a week), so Lamar is worth 118% of his market value to them.
* **Packages** of these values use `(Σ v^1.15)^(1/1.15)`: fit already discounts players who would not start, so the raw-market curve's "extra bodies are worth less" (exponent 1.4) would count that twice. What is left is a stud premium.

Typical fits on the two test leagues: lone starters 0.9–1.0, starters with a good backup 0.8, superflex QBs 0.65–0.72, flex players 0.5–0.78, bench 0.25–0.36.

**Profiles** (Analyzer table, trade-finder cards), per team and position: points per week from that position's starters (flex included) and league rank; flex usage by position; **upgrade value** (points per week a league-median starter at the position would add to this lineup in this league's slots: positional value for this roster); fragility (points per week lost if the top player there goes down); **needs** (upgrade value at least 0.5/week above the league's median team, at a position where the team ranks in the bottom half: needs are relative, since every roster gains most from RB/WR help); **surplus** (players at or above the roster's median market value whose fit is 0.5 or less).

**Would they accept** (calculator verdict and the trade finder's label): no whenever their ROS lineup loses 15+ points; yes at ≥ 1.05× by their roster, or at ≥ 0.95× when their projected lineup and title odds both improve; maybe at ≥ 0.9×; no below.

## 13. Injuries: return timetables, injury risk, and pre-kickoff alerts

### Return timetables (`ffproj/injuries.py`)
Each injured player gets P(still out) for every remaining week, from the most specific source available:
1. **Reported timetable.** ESPN's public injury feed (one call, all teams) carries beat-writer comments.
   About 15% name a timeframe ("expected to miss 4-6 weeks", "season-ending", "out for the season"). A return
   date after the season, or a torn ACL or Achilles in the body-part detail (Sleeper's "Knee - ACL"), also means
   out for the year.
2. **Designation.** IR-R, PUP-R and NFI-R mean designated to return, with the 21-day practice window open, so the
   player is back within 3 games. Plain IR carries the 4-game minimum.
3. **History** (`scripts/injury_model.py`). Return curves come from nflverse injury reports and game logs.
   * **Sample:** 861 injuries to fantasy-relevant players (7+ half-PPR points per game), 2016–2025.
   * **Method:** Kaplan-Meier, because 41% of injuries are still open at season end, by status (Out vs IR) and
     body part, and conditioned on games already missed.
   * **Era:** curves use 2020+ only. Before 2020, IR was effectively season-ending (very limited returns), and
     mixing eras made the predictions too pessimistic.

**Held-out test (fit 2016–2023, scored on 2024–25 injuries).** Error is the Brier score; lower is better.

| | Error | IR | Out |
|---|---|---|---|
| Old rule (IR = out for the season, Out = back next game) | 0.227 | 0.273 | 0.187 |
| Return curves | **0.155** | 0.190 | 0.124 |
| Curves + Platt recalibration | 0.167 | 0.224 | 0.119 |

The recalibration step was rejected: it was learned on 2020–23 and didn't transfer. The curves are well calibrated
from 30% up, but a little pessimistic below that: when they say 18% still out, 7% actually are.

### Injury risk without double counting
Players play only about 78% of remaining weeks, yet ROS projections land within 2% of actual points. So the
average chance of missing time is already in every projection, and a blanket injury discount would double count.
Instead (`ffproj/simcore.py`):
* **Healthy players** keep their expected points. In the season simulation they miss weeks at the historical rate,
  about 4–5% per week (RB highest), with a historical absence length. When they play, they are worth
  proj ÷ P(no new-injury absence), so the mean is unchanged.
* **Known injuries** are new information and do change the mean:
  * **Projections:** a player sits through his most likely last missed week, and his volume goes to teammates.
    After that he is projected healthy.
  * **Values:** each week counts as P(back) × his healthy projection.
  * **Simulation:** a return week is drawn per simulated season, so he can come back early or late.
* **Each simulated week, every team starts its best available players.** Bench depth now counts. Projected lineup
  scores for the top teams rise about 7% (128 → 137 per week in KTown), because a missed game used to count as
  zero even with a capable backup on the bench.

Limitation: a random new injury in the simulation doesn't move volume to the backup. Only known injuries do, through
the projections.

### Chance to play for Questionable players (`scripts/play_model.py`, `injuries.play_prob`)
Until now a Questionable player was projected as if he were certain to play. History says otherwise.
* **Sample:** fantasy-relevant QB/RB/WR/TE (7+ half-PPR points per game over at least two earlier games that season) listed
  Questionable or Doubtful for a game his team played, 2016-2026: 1,968 player-games. "Played" means he has a stat line.
* **Key:** report status x last practice of the week (DNP / Limited / Full) x position. nflverse keeps one row per player-week,
  so the practice status is the last one reported, not the Wed/Thu/Fri sequence. Cells are shrunk toward status x practice
  (12 pseudo-games), then toward the status rate. **Quarterbacks are different:** Questionable QBs played 52% of the time
  against 70-77% for RB/WR/TE, and the rate keeps falling (about 0.75 in 2016-17, 0.46 in 2021, 0.3 in 2024-26). So QBs have
  their own base rate, their practice cells shrink toward it, and their games are weighted by recency (half-life 2 seasons).
* **Fitted rates (all seasons):** Questionable Full 90%, Limited 70%, DNP 53%; Doubtful about 0.3%.
* **Held-out test (fit 2016-2023, scored on 2024-2026, 340 Questionable games):** Brier 0.196 fitted vs 0.329 for treating
  Questionable as playing (status rate alone 0.223; every season improves: 2024 0.164 vs 0.275, 2025 0.171 vs 0.293, 2026 0.206
  vs 0.338). Held-out Questionable by position (n, predicted, actual): RB 88, 0.70, 0.73; WR 164, 0.76, 0.75; TE 35, 0.75, 0.71;
  QB 53, 0.51, 0.30. The QB change (own base rate + recency) cut the QB Brier from 0.261 to 0.236 and the all-position Brier from
  0.1996 to 0.1957, but QBs are still over-predicted on 2024-26: the sitting rate shifted after the fit window ends, which
  history cannot foresee, and a walk-forward check (each season from earlier ones) shows recency weighting helps QBs
  (0.2556 -> 0.2490). The final model is fitted through 2026, so it already carries the recent QB rate (0.40 predicted vs
  0.52 unweighted in sample). Doubtful: 0 of 43 played, so Doubtful stays "out".
* **Use:** this week only. Projection = P(play) x points-if-he-plays; range = mixture with a (1 - p) mass at 0; simulations
  draw him as a coin flip (0 when he sits). The expert blend works on the if-he-plays number. No artifact, no change.
* **Limits:** a sitting Questionable player's volume does not move to teammates; Wed/Thu Questionable designations (before
  the Friday report) are priced with the same final-report rates, a little pessimistic for a Wednesday DNP.

### Game-day inactives and the feed's size
The ESPN feed is the only source that flips a player to INACTIVE about 90 minutes before kickoff. `injuries.set_windows`
(called by the alert job with the week's kickoffs) opens a window from 90 minutes before each kickoff through kickoff in
which the alert job checks every 4 minutes and `injuries.FEED_TTL` (a float that reads the clock) is 4 minutes instead of 15, so
every consumer of the feed speeds up. INACTIVE is in `injuries.OUT_NOW`, so `Availability.live_status` sits him. Tested with a
stubbed entry; not yet seen on a real game day. The cached ESPN payload is filtered to non-Active entries, entries with a
game designation, and the user's rostered players (registered by the alert job), about 0.2 MB instead of 8.8 MB.

### Pre-kickoff lineup alerts (`ffproj/alerts.py`, `api/alerts_job.py`)
A background job in the API server re-syncs your actual lineup from Sleeper or ESPN in every saved league. It runs
every 15 minutes, and every 4 minutes from 90 minutes before each kickoff through kickoff (inactives come out about 90 minutes
before each game). It also refreshes the ESPN injury feed.

**What gets flagged** (starters whose game hasn't started):
* **Out:** Out, Inactive, IR/PUP/NFI, suspended, bye, or not on an NFL roster.
* **Doubtful.**
* **Questionable:** shown as a heads-up only.

**Suggested fix:**
* the best eligible bench player whose game hasn't started;
* the best free agent, if he beats that bench option by more than a point.

**Where it shows:**
* a banner on every page (out and doubtful only);
* the full list on the Dashboard;
* optional browser notifications while an app tab is open.

`FFAPP_NO_ALERTS=1` turns the job off.

### Starting QB (`live.assign_starting_qbs`)
The engine gives the listed starter a starter's passing share (at least 90%) and every other QB a mop-up share
(at most 2%), so the listing has to name someone who will actually play. The schedule's `qb_id` failed in two ways:
* **Injured starters stay listed until kickoff.** Hurts on IR kept McKee at 0.3 pass attempts (0.5 points).
* **Future games list no one.** Every team's QBs then split volume by history: starters averaged 26.5 attempts and
  13.4 points in future weeks (should be about 33 and 16), and backups like Winston and Huntley got 8–11 points.
  That understated every starter's ROS value by about 20%.

For every game being projected, the starter is chosen from the team's active QBs (not ruled out, not inside an
injury timetable):
1. the listed starter, if active;
2. otherwise the **incumbent**, the QB with the most starts this season. If someone else started the last game, the
   incumbent gets the job back only if every game he missed was an injury (Out/Doubtful/IR). If he was healthy and
   not starting, he was benched, and the new starter keeps it;
3. otherwise the QB with the most recent pass attempts for the team.

Who started a past game comes from the box score (most pass attempts), not the schedule listing. The listing named
Seattle's backup for five games Darnold played in full.

### QB changes in the season simulation (`live.flip_qbs`, `simcore.expected_points`)
Each pending game is projected twice: as listed, and with the team's QB situation flipped. The team's
**primary QB** is who would start with everyone healthy (the rules above, injured QBs included). If he starts in
the projection, the flipped version removes him and the next QB up starts; if he is sitting hurt, it puts him
back. Every player on the team is re-projected in the flipped version (`proj_alt`), with `qb1` and `qb1_starts`
on each row.
* **Simulation.** In a simulated week where the primary QB's drawn availability differs from the projection's,
  his whole team scores from the flipped numbers. A backup QB therefore scores like a starter in exactly the
  simulated weeks the starter misses (new injuries, or a known injury running long), and an injured starter
  who comes back early takes the job back, sending his fill-in to mop-up volume.
* **Expected points and values** mix the two: P(primary QB plays) x numbers with him + P(he does not) x numbers
  without him, where P(plays) = P(back from a known injury) x P(no new injury). Backup QBs now carry roughly
  one start's worth of ROS points (13-17 in a half-PPR superflex, from 0-5). A fill-in starter loses the
  weeks his starter may be back for: McKee's weeks 11-14 went from 16 to 11-13 (Hurts 22-36% to be back),
  and weeks 15-17 from 0.2 to 6.5-7 (Hurts only 56-59% to be back).
* **Expert blend.** A QB's flipped number is a different role from the one the experts ranked, so the expert
  factor is not applied to it (teammates' flipped numbers are scaled like their projections).
* **Known limits.** The Vegas line is kept as posted in the flipped game (books typically move a few points for
  a starting-QB change), and the model's receiver efficiency barely depends on the QB, so teammates move little
  (an RB gains or loses about 1 point; WRs about 0). D/ST projections are not flipped.

### Implied team totals (checked 2026-11-01)
implied = total/2 + margin/2, with margin = nflverse spread_line from the home side (positive = home favoured)
and its negative for the away side. Checks: home teams average +1.8; the margin line correlates 0.45 with
the final margin; implied totals land within 0.8 points of actual scoring in every season since 2016 (actual
is about 0.5 higher since 2024, which the model absorbs because it scales by implied / league-average implied).
This week's posted lines matched ESPN's odds on every game but one half-point move. Projected offensive TDs
rise 0.139-0.146 per point of implied total in the backtest against 0.138 in real games; a finer grid on
`td_env_exp` (0.6-1.0) found no accuracy gain over 1.0. Weeks without posted lines use the team's own recent
scoring (section 12).


## 14. Basketball (NBA): per-game stat lines and the lock-in advisor

Basketball (`ffproj/nba/`, `/api/nba`) is validated in `research/` (never committed) the same way as football:
walk-forward, tuned on one season (2021-22), the rest only scored. Two layers: a per-game stat-line
distribution for every player, and a lock-in decision engine on top of it.

### 14.1 The per-game model (`model.py`)

- **Data:** the hoopR / sportsdataverse ESPN parquet releases (free, like nflverse): player box scores
  including inactive / DNP rows, and the schedule. Refreshed about daily, so tonight's games are missing until
  tomorrow (the lock-in builder falls back to ESPN's box score endpoint, section 14.3).
- **P(play):** logistic on availability averages (half-lives 6 and 20 games), recent minutes, starter share,
  back-to-back, rest, current absence streak. Injury news overrides it (`data.injury_p_play`; judgment
  calls, not fitted; section 14.5 says where the news comes from). "Out" is 0 for the player's NEXT game only, unless
  the injury is major: a long-term status (IR, Sus, NA, PUP, DNR), or Out with an ESPN return date after the last
  day of the week (or `injury_start_date` at least 14 days old, which Sleeper never fills), or a body part / detail
  naming surgery, a fracture, a tear or rupture, ACL, Achilles, a season-ending injury. Major injuries are 0 for every
  game of the week. For a short-term Out player's later games the model's own P(play) is used (its absence-streak
  features already know that a player who keeps missing games keeps missing them). Doubtful 0.10, Questionable /
  DTD 0.55-0.60, GTD 0.50, Probable 0.90, all next game only. Players missing from the latest box score (the mirror lists only part of the
  inactive list) keep their own last state plus the team games they missed (`apply_absence`).
- **Minutes | play:** ridge on exponentially weighted minutes (half-lives 4 / 12 / 40) plus role / rest / return
  flags; the noise is resampled from empirical residual pools by predicted-minutes bucket.
- **Rates:** per-minute rates (half-life 25 games) shrunk toward a position prior (60 pseudo-minutes; shooting
  percentages with 100 pseudo-attempts).
- **Sampler "P" (the default):** attempts, rebounds, assists, steals, blocks, turnovers ~ Poisson(rate x minutes x
  Gamma) with a Gaussian copula on the Gamma latents, makes ~ Binomial(attempts, shrunk percentage), one shared
  "hot night" factor (sd 0.15). Draw k of every (player, game) is one coherent world, so team totals and the
  lock-in rollouts use the same sims. (The research code also has a resampling sampler "R"; it under-covers the
  tails, so it was not ported.)
- **Scoring:** league `scoring_settings` applied to the sampled lines (`scoring.py`): bonuses dd / td and 40p / 50p
  are cumulative (verified against Sleeper: 474 of 486 non-zero `players_points` reproduce). tf / ff (technicals,
  flagrants) have no data in box scores and are ignored in projections.

Backtest (RMSE of one player-game's fantasy points, league scoring minus tf / ff; baseline = trailing-10 games with
DNP counted as 0, the fair baseline since the model also predicts availability):

| Season | n | model | trailing-10 | bias (model) |
|---|---|---|---|---|
| 2022-23 | 26,064 | 6.854 | 7.103 | -0.03 |
| 2023-24 | 25,537 | 6.977 | 7.209 | -0.12 |
| 2024-25 | 25,504 | 7.315 | 7.593 | -0.07 |
| 2025-26 | 26,114 | 7.182 | 7.450 | -0.08 |
| 2026-27 (partial) | 4,564 | 6.873 | 7.300 | +0.74 |

About 3.5-4 percent lower RMSE than the baseline (about 5 percent against trailing-10 of played games only).
Minutes RMSE including DNP 7.7-8.3 vs 8.8-9.7. P(play) looked calibrated (mean 0.88 vs 0.88 observed) but only on box rows that exist: see 14.8, the box omits many absences. 80 percent bands
cover 83-84 percent (6-7 percent below p10, about 10 percent above p90). Double-double Brier beats the constant by
8-10 percent and ties the player's own trailing rate; triple-double, 40+ and 50+ events are too rare to beat a
constant, and the sampler over-states 40+/50+ by about 1.3x, so tail bonuses are good to roughly +-30 percent. The
residual correlations between stats are reproduced to within 0.02.

**Open:** newcomers (no history) use the position prior and were not backtested; the daily hoopR mirror can lag or
be down (a stale cache is used). The numbers above are the v1 model; what runs now is v1 plus section 14.6
(early-season fix, game context, tail calibration), 14.8 (P(play) fitted on a complete player-game grid) and 14.9
(within-week absence persistence, vacated minutes).

**Cost:** fitting (~270k player-games, 8 seasons) takes about 4 s and is cached in
`data_cache/nba_model_<season>.pkl` for a week; projecting a week for every player (about 1,250 player-games x 500
sims) takes about 1 s, because the state pass only needs the last two seasons. Cold start including downloads:
about 14 s; warm: 0.2 s.

### 14.6 Early season, game context and tails (v2; research in `research/nba2/`)

All numbers are walk-forward (fit on strictly earlier seasons), 2022-23 to 2026-27, rows = the fantasy-relevant
population (about 108k player-games), 200-300 sims. "v1" = the model of 14.1 as shipped before.

**Early-season over-projection (the +0.74).** Cause: a player's state is carried over from last season and the
population is selected on last season's minutes, so early games regress: players come back with fewer minutes
than their old average. The bias was +0.4 to +1.3 points in a player's first 5 games in EVERY season; 2026-27
just has mostly early games. Almost all of it is minutes (about +1.5 to 2 minutes per player-game), not per-minute
rates. Fix: `early = exp(-team games played / 6)` and `early x (m1 - 24)` in the minutes ridge and `early` in the
P(play) logistic; the fit learns how much of the carried-over average to trust at game 1, 5, 15.

| first 15 team games of | v1 bias / RMSE | v2 bias / RMSE |
|---|---|---|
| 2022-23 | +0.36 / 6.786 | +0.09 / 6.744 |
| 2023-24 | +0.20 / 6.858 | -0.11 / 6.837 |
| 2024-25 | +0.43 / 7.305 | +0.07 / 7.248 |
| 2025-26 | +0.25 / 7.191 | -0.10 / 7.141 |
| 2026-27 (to date) | +0.72 / 6.830 | +0.17 / 6.791 |

All rows of those seasons: RMSE 7.0764 to 7.0655 from this change alone; the 2026-27 overall bias +0.71 to +0.17.

**Game context.** ESPN odds exist for 99.9 percent of games back to 2019-20 (`ffproj/nba/odds.py`; median of the
pre-game books). On 8,500 games: the line explains margins (corr 0.48, sd of margin around the line 13.4) and
totals (corr 0.45, sd 18.1; the realised total vs the line has sd 7.8 percent in log). Fantasy points rise with the
game total but at elasticity ~0.4 on a 3 percent sd (a 1 percent effect). The realised total moves everyone
together (loading ~0.5, so a shared factor with sd 4 percent), and a blowout (margin past 10) takes starters' minutes
(a favourite's starter loses 2 minutes at a 15+ spread; rotation players gain). What ships:
- per game and sim, one final margin ~ N(expected margin, 13.4) and one lognormal pace factor (sd 0.04) shared by
  every player in the game (`simulate_rows`); the margin enters the minutes through the terms `bw`, `bl` (margin
  past +/-10, times starter-ness), fitted on realised margins from the box score; the noise pools are the residual
  around that blowout-aware prediction;
- the opponent effect: each counting stat's rate times exp(slope x opp_def), opp_def = log(opponent points allowed /
  league), exponentially weighted (half-life 20 games); slopes fitted in `fit` per stat (fga 0.53, tpa 0.47, fta
  0.94, reb 0.62, ast 0.93, stl 1.33, blk 1.72, tov -0.11);
- the expected margin comes from the two teams' scoring form (each side scores the mean of its own points for and
  the opponent's points against, home +1.5). Market lines (`odds.game_lines`, `project_games(use_lines=True)`) work
  but are OFF by default: they did not beat the team ratings.

| variant (all rows) | RMSE | bias | first-15 RMSE / bias | 80% cov | team-total z sd | corr teammates act / sim | corr opponents act / sim |
|---|---|---|---|---|---|---|---|
| v1 (original) | 7.0764 | -0.042 | 6.9945 / +0.39 | - | - | - | - |
| early fix only | 7.0655 | -0.059 | 6.9526 / +0.03 | 0.833 | 0.96 | 0.031 / 0.017 | 0.017 / 0.016 |
| + game factor, lines | 7.0584 | -0.106 | 6.9713 / -0.09 | 0.827 | 0.94 | 0.040 / 0.034 | 0.030 / 0.035 |
| + game factor, team ratings | 7.0585 | -0.037 | 6.9645 / -0.04 | 0.826 | 0.95 | 0.037 / 0.032 | 0.026 / 0.032 |
| + game + opponent defence, lines | 7.0396 | -0.089 | 6.9608 / -0.07 | 0.828 | 0.92 | 0.034 / 0.035 | 0.028 / 0.034 |
| **shipped: game + defence, team ratings** | **7.0385** | **-0.016** | **6.9599 / -0.02** | 0.828 | 0.92 | 0.031 / 0.033 | 0.024 / 0.033 |

Reading it: the same-game residual correlations (teammates, opponents) were 0.017 / 0.016 against 0.03 to 0.04 /
0.02 to 0.03 in the data and are now within 0.01 (the minutes residual correlation is 0.07 vs 0.10: still low). The
opponent-defence term is the larger RMSE gain (about 0.02); the pace / margin factor mainly buys the correlations
(about 0.007 RMSE). Market lines gave no RMSE gain over team ratings (7.0396 vs 7.0385) and a worse bias, so they
are not on the default path. Team totals (the sum of fantasy points of a team's modelled players) are slightly
OVER-dispersed (z sd 0.92 vs 1; it was 0.96 before the game factor); not tuned further. Same-game correlations
matter for the win probabilities of the week simulations, which is why this precedes categories. Not tried: opponent
effects beyond a log-linear slope per stat, and using the line total for pace (no gain once the opponent term is in).

**Tails (40+ / 50+).** The per-player "hot night" factor (sd 0.15, shared by all stats) was split: shooting volume
(fga, 3pa, fta) now has sd 0.07, the other stats keep 0.15. Predicted / observed frequency over the five seasons:
40+ 1.5 down to 1.07, 50+ 2.2 down to 1.27 (both measured in the same runs, with the game factor on), triple-doubles
0.88, double-doubles 0.96. Brier scores of the events do not move. Not worth more tuning: 50+ is 0.07 percent of games.

**Cost.** Projecting 7 days for the whole league (1,449 player-games x 500 sims): 1.2 s before, 1.3 s now (+10
percent); refit 4.3 s to 4.9 s. No network on the default path (lines are opt-in).

### 14.5 Injury news (`injuries.py`, `officialreport.py`)

- **Sources, in order:** (1) the official NBA injury report for tonight's game, only on game days, only until that game
  tips, as the tie-breaker; (2) ESPN's NBA injuries feed (`site.api.espn.com/.../basketball/nba/injuries`: status, body
  part, return date, a RotoWire-style headline), keyed by ESPN athlete id, the id the model already uses; (3) Sleeper's
  `injury_status` (cached a day) for players ESPN does not list (suspensions, NA, IR). Each yields a status in Sleeper's
  vocabulary, so `data.injury_p_play` stays the one place with the P(play) constants.
- **Cadence:** the feed is cached on disk for 12 minutes, 4 minutes from 45 minutes before to 15 minutes after any tipoff
  today; a failed fetch keeps the last good copy (flagged stale). The official PDF is fetched at most every 15 minutes, only
  on a game day from 6 hours before the first tip, with a normal browser User-Agent (Akamai refuses a default client).
  The background poller (`pointsjob`) does the refreshing and writes the status log; GETs only read the caches.
- **ESPN's coarse status** ("Out" / "Day-To-Day") is refined by the news sentence while it is under 30 hours old:
  "ruled out / is out / won't play" makes a Day-To-Day player Out for his next game, but only when the return date is
  after that game (otherwise he is expected back and the old ruling is ignored); "questionable / doubtful / probable /
  available" set that tier. A player leaving a game ("won't return") is not a ruling about the next one. Without a
  usable sentence a Day-To-Day player is a game-time decision (0.50).
- **Official report:** Out / Doubtful / Questionable / Probable / Available replace ESPN's tier for that game ("Available"
  is 0.95, a judgment call); reasons (injury, "Management" rest, G League, not with team) are kept for the log. A team that
  has not filed reads "NOT YET SUBMITTED" and means unknown. The PDF is parsed from word positions (pdfplumber's table
  extractor returns only the header on this layout; `pdfplumber` is an optional dependency).
- **Minutes cap:** a regex over the news text ("minutes restriction / limit", "limited to about 20 minutes", "on a
  limit", a return from injury together with a limit word) caps the first 2 games (1 for the return pattern) at 24 minutes
  (28 for the return pattern, or the number in the text, 12 to 32): draws above the cap are cut to it and the other counting
  stats scaled by the same ratio. A sentence has to be about the player (his last name, or "He / His"). Validated by
  running it over every headline and long note of the live feed read on 2026-11-19 (104 entries): zero hits, and over
  typical restriction phrasings (written to the patterns: none was in the feed that day). Expect misses.
- **Calibration:** every pre-game status is logged (`journal/nba_injury_log.jsonl`, one row per player-game when the
  status changes). `scripts/nba_injury_rates.py` joins the last row before each tipoff with the box score and prints the
  play rate per status with an 80 percent interval, to replace the guessed constants once there are enough games.

### 14.2 Lock-in decision engine (`lockin.py`)

Rules (confirmed by the user): Monday-Sunday weeks; each starting slot scores ONE game; after a game a player who
started it can be locked (permanent); the deadline is his next tipoff; an unlocked slot scores its occupant's latest
game played while starting; benching a player (or letting the next game pass) forfeits the lock.

- **Per player, exact optimal stopping:** V_k = E[X_k], V_j = E[max(X_j, V_{j+1})]; lock after game j iff the score is
  at least V_{j+1}. This maximizes expected points.
- **Lineup-wide, win probability:** a vectorized simulator of the rest of the week for both teams (slot matching with
  eligibility, bench alternatives, pending slots held until the deadline) and a one-step lookahead rollout: each
  pending LOCK / WAIT decision is simulated both ways with common random numbers under the EV threshold policy for
  everything else, and the action with the higher P(win) is recommended (the EV answer is reported next to it).
- **Validation** (synthetic weeks, `research/`): the EV-threshold policy beats never locking by +46 points per week
  and +22 percentage points of win rate; the win-probability rollout beats the EV threshold by +3.4 percentage
  points of win rate (standard error 0.8). The rollout earns it by locking safe scores when ahead and waiting for
  upside when behind. These are simulator numbers: they assume the model's sample distributions are right and the
  rules above are exact, so treat them as an upper bound on the real-world gain.

### 14.3 Rebuilding the week state from public data (`week.py`)

Sleeper does not expose lock state, so the engine's inputs are reconstructed. Every inference below has a known
failure mode, and the API reports each one in `warnings`.

1. **Games and actual points.** Games this week and tipoffs come from the ESPN schedule (`calendar.py`). Finished
   games are scored from hoopR box scores with league scoring. A game that tipped off but is not in hoopR yet is
   fetched from ESPN's `/summary` (cached once final); if that fails too it is a "missing box" game: treated as live
   (sampled) for 3.5 hours after tipoff, and after that, if it is the player's latest started game, scored with
   Sleeper's credited number. Failure: technicals / flagrants are not in box scores, so a box can be 2-4 points above
   Sleeper's number (matches use a tolerance, and where Sleeper's credited number is known it replaces the box number).
2. **Started in a slot?** Sleeper's `players_points` for a starter is ONE game (the locked one, else the latest played
   while starting). It keeps showing the last FINAL started game while the next one is live, and for a while after
   it ends (a Monday 28.0 stayed credited after the Tuesday game was final), so the credited number is NOT the live
   running total. Which games were played from a starting slot comes
   from the undocumented GraphQL setting `last_substituted_as_starter:regular:<season>:<week>` (epoch ms of the last
   move into a starting slot): current starters with no timestamp are assumed to have started all week, a timestamp
   after a game's tipoff means that game was played from the bench, and a player on the bench now never started
   (benching after a game forfeits the lock anyway). A starter credited exactly 0 although he played (a free-agent
   add straight into a slot sets no timestamp) is treated as moved in after those games. Failure: bench-and-restart
   within the week looks like "started late"; slot history is not available, so a player is assumed to have been in
   his current slot.
3. **Locks, from a series of reads.** One read of `players_points` proves nothing: Sleeper shows the previous game for
   an unlocked player for a while after a new game starts (a Monday 28.0 stayed after Tuesday's game was final), single
   reads of the matchups endpoint can be stale cached copies (28.0 read 23.0 and then 28.0 an hour later, which a lock
   could never do), and an unlocked player's credited score does follow the live game's running total. So the app
   keeps a snapshot log (`ffproj/nba/pointslog.py`, `journal/nba_points_log.jsonl`, gitignored): a background poller
   (`pointsjob.py`, off with `FFAPP_NO_ALERTS`) reads every saved basketball league's matchups every 5 minutes while a
   game is on or within an hour of tipoff and every 30 minutes otherwise, and each advisor call adds a read too; only
   changes are stored. For a starter whose credited score equals an earlier banked game G_old while a newer started
   game G_new has tipped:
   * **unlocked** if at least one read after G_new tipped shows credited following G_new
     (its final score, or at most its running total and not G_old's score) while he has points in G_new;
   * **locked on G_old** if at least 6 reads spanning 45 minutes or more after G_new tipped ALL show G_old's score
     while his G_new points differ from it by more than the tolerance (4 points: technicals);
   * otherwise **unknown**, treated as unlocked. Before G_new tips nothing is inferred and the card stays open until the
     deadline (correct behaviour: nothing can be known yet). Once G_new has tipped (the lock deadline for G_old has
     passed) and the answer is still unknown, the slot gets `lock_question` ("Did you lock X's Mon 26?") so the user
     is asked once.
   A finished week has no lag, so the earlier-game-match rule is applied to the consensus of the last 5 reads (one
   read if there is no log). Manual locks (`POST /api/nba/lockin/lock`) override inference. Failures: with no log (the
   app was not running during the game) everything is unknown; a lock on the LATEST game cannot be told from "not
   locked yet"; the thresholds (one fresh read proves unlocked; 6 reads over 45 minutes with no fresh read for locked) are judgment
   calls set from live data. Sleeper flip-flops for UNLOCKED players: Wiggins alternated 24.0 / 2.0 every few minutes
   for 45 minutes, Lendeborg 28.0 / 5.5 / 8.5, and user-confirmed unlocked Coward read 5.0 once and then showed his old
   26.0 on every read for 40 more minutes. A short run of old scores is therefore not evidence of a lock, and a single fresh
   read is proof of no lock. A player who showed the old score on all 21 reads over 46 minutes (Fears, 28.0 against a
   Monday box of 30) is inferred locked: unconfirmed, ask the user.
4. **Future games** are sampled from section 14.1. **A game in progress is conditioned on what has happened**: ESPN's
   partial box gives the running line and the clock (`espn._frac_left`: share of the 48 minutes left; minutes played vs
   projected minutes when there is no clock), the rest of the game is the model's full-game sample THINNED
   (Binomial(count, share left) for makes and attempts separately, points rebuilt from them; sims where the model had him
   sit out are replaced by ones where he plays), and the final is running line + remainder (`week.condition_live`). So
   every counting stat finishes at least at its running value, E[final] = line + share left x E[full game], and DD / TD /
   40+ / 50+ come out of current + remaining. Without a partial box (ESPN down) the game is sampled unconditionally. The
   opponent gets exactly the same treatment from its roster in this week's matchup.
5. **Checks.** Ground truth from the user: Coward (credited 26.0 = his Monday game while Wednesday's game was live) was
   NOT locked, which a single read cannot tell and the snapshot rule handles as "not enough reads" (his later reads follow
   the live total, 5.0). On the finished weeks 1-4 (lag irrelevant) 172 starter-weeks have credited equal to an earlier
   started game: 172 inferred locks (167 exact, 5 within the technical-foul tolerance), 135 equal to the latest game, 20
   unknown. The locked score beats the player's latest game 83 percent of the time (mean 30.3 vs 22.2 points), which
   is what deliberate locking looks like and what a coincidence or a wrong "started" inference would not. Sleeper's
   `starters_games` hint cannot confirm it (Sleeper-internal game ids), so there is still no true ground truth for past
   locks.
6. **One plan.** The headline P(win) is the win chance of the FULL recommended plan, and each card's recommended
   branch is evaluated with every other card at its final call (same random numbers), so the two always agree; after
   the first sequential pass the cards are re-evaluated until no call changes (at most 3 passes). A card can also
   recommend WAIT although banking beats the single-player threshold, because releasing a slot lets a bench player use
   it (`bench_option`, and the reason says so).
### 14.4 The matchup view and the waiver wire (`matchup.py`, `waivers.py`)

Both read one shared computation (`service.WeekBundle`, cached by the router): the two `WeekState`s and the advisor's
result, including the recommended plan's week totals, the opponent's totals and the pending decisions. `/lockin`,
`/matchup` and `/waivers` therefore quote the same numbers (a test checks that the headlines are equal).

**Matchup timeline.** Inside the one simulation the score each side would have if the week ended after each game day is
recorded (locked + pending scores, plus free players' last started game in leftover slots). The expected score is
non-decreasing from the model's starting point on (Sleeper's current number can be higher: games in progress are
replaced by their sampled final score and an unsettled lock is modeled as unlocked, which is why row 1 `start` exists). A
single "P(win) at the end of day d" would be the final P(win) again (a martingale), so the per-day columns are P(I lead
after d) and P(win | lead) / P(win | trail). The opponent is simulated under the base policy only (lock a banked score
iff it is at least his value if he plays on), so its "expected action" per pending player is deterministic; an opponent
who locks on gut feel can differ.

**When can an added player be used (derived from the league's 27 transactions; the settings are `daily_waivers` 0,
`waiver_clear_days` 2, `waiver_after_game_start` 1, `waiver_type` 0).** Every `free_agent` add was instant; every
`waiver` add (5 of 5) was for a player whose team's game had tipped off 0.2-7.9 hours earlier, and every claim processed
at 03:09 ET the next morning (Wed 10-21, Thu 10-22, Sat 10-24, Mon 11-16 03:09). All 19 instant adds were of players
whose team had no game that day, had not tipped yet, or whose last game was 13-16 hours earlier (after the 03:09 run). So: a free agent whose team has not tipped off
today is added instantly and every game that tips off after the add counts for me; once his team's game has started he is
on waivers until the next 03:09 ET run, and a claim made now activates then (only later games count). A player a team
dropped in the last `waiver_clear_days` days is on waivers the same way (rounded up to the next run); that rule is from the
setting, not observed (no instant add of a recently dropped player and no waiver add after a league drop in the history
to confirm or contradict it). Not modeled: losing the claim (priority `waiver_position`), and the add being blocked
by a full roster (the drop is part of every suggestion). **FAAB:** the league has `waiver_budget` 100 but `waiver_type` 0
and every waiver transaction carries a sequence number and no bid (`waiver_budget_used` is 0 for all rosters), so it
behaves like priority waivers; no FAAB price is estimated in any case (an outcome claim needing validation first).

**Waiver value, this week.** The candidate's games are the model's samples for the games he can play after activation (same
sims as everyone else); he joins my `WeekState`, the dropped player leaves it, the pending lock decisions stay at the
advisor's recommendation, and the week is re-simulated on the same random numbers. The reported change in P(win) and
in expected points is relative to the advisor's plan. The engine starts players by its greedy marginal-value rule, which
can do worse than simply leaving the new player on the bench; since a manager can do that, the value of an add is floored at
"add him and bench him" (`this_week.use` says which). Cost control: every free agent with a projection is pre-scored with a
cheap lineup model (below), the best 25 are simulated, each against up to six cheap-ranked drops (top four of the cheap
ranking plus the two cheapest cuts on their own) from which the best three are kept.

**Waiver value, the next four weeks.** A slot scores ONE game a week, so a player's weekly value is `ev_lock`: optimal-locking
backward induction over that week's games (not mean x games). The roster's weekly value is the best lineup (max-weight
slot assignment with the slots' eligibility) of those values over the next four weeks (one projection of all four weeks, 200
sims, major injuries only). The value of a swap is the change in that lineup value, which respects positions: a center
does not help a roster that needs a guard. The same numbers rank the drops (`keep_value`: what the lineup loses without
him, nobody added). The ranking key is this-week expected points + the four-week lineup delta, both in points; weeks are
equally weighted (no playoff weighting, no discounting); ties go to the player's own four-week points. It
is "what he is worth to MY lineup", so most free agents score 0 on a deep roster; that is a feature, not a bug.
**Not droppable:** players locked, with an unsettled lock, in a game on now, or who already started a game this week (the
cut would forfeit a banked or lockable score, rule 6), and IR players are not roster spots. Injured players are valued only
on the games the model expects them to play, and there is no trade-market value for basketball, so a long-term-injured
star can look like a free cut; the reason line says so.

**Keeper league (`max_keepers` 1).** A player whose value once healthy (ev_lock over the next four weeks with sims
where he does not play removed) is within 5 percent of the roster's 30th-percentile player is never offered as a drop and is
listed in `not_droppable` as `protected` ("long-term injury, keeper value" when he is Out / IR). The check uses the player's
health-adjusted value, so an injured star is protected even though the model projects him to miss games.
**`waiver_type`:** docs.sleeper.com does not define it (the league `settings` object is a placeholder there). Its
transactions doc says a FAAB claim carries `settings.waiver_bid`; this league's waiver transactions carry only
`settings.seq`, so claims are ordered by priority (`waiver_position`, exposed in `/waivers`). 0 = rolling,
1 = reverse standings, 2 = FAAB is the mapping commonly reported by third-party libraries; unverified here.

**Open / not validated:** the waiver and trending signals have not been scored against outcomes; the engine's start rule is greedy
(above); `d_p_win` carries Monte Carlo noise of about 0.5-1 point of win chance at 500 sims.

### 14.7 Best ball and H2H categories (`formats.py`, `lines.py`, `bestball.py`, `cats.py`, `fmtservice.py`, `catservice.py`)

Both reuse the per-game samples of 14.1/14.6 unchanged (`lines.py` turns a roster's week into stat lines [sims, 12]: real box
lines for finished games, conditioned samples for live games, projections for the rest). No new stochastic model.

**Format detection (`formats.detect`).** Verified on six real Sleeper NBA leagues (2025-26): all have `settings.game_mode = 1`,
`type = 0`, no `best_ball`, no category field. Sleeper's support pages list only Lock-In and Game Pick for basketball and say
categories "may be considered in the future". So detection is: saved override > `best_ball = 1` (assumed, football's key) > a
category hint (assumed) > `game_mode = 1` (verified) > default lock-in. The owner's league is lock-in.

**Best ball.** Per period (week = Mon-Sun by default, or day) the best valid lineup of the roster is taken per sim:
max-weight feasible set over the slots, exact by greedy because slot eligibility is a transversal matroid. Feasibility is
Hall's condition over the 32 subsets of positions (players inside T <= slots touching T), vectorised over sims; it equals the
lock-in matcher (`lockin._Slots`) exactly (tested). A week-period score is the sum of a player's games. Roster value = expected
best-lineup total; a player's value = the change when he is added or cut; waivers add the next 4 weeks (200-sim projection).

**Categories.** Per sim, category totals = sums over started players' lines; FG% and FT% = summed makes / summed attempts
(never averaged), TO lower wins. Per-category win chance counts ties half; P(win) = P(more categories won) + half of
P(tie). Leverage = P(win | win category) - P(win | lose it). Lineups: Sleeper keeps no lineup history, so every day's lineup is
the best valid one by season-to-date category value (each stat / sd of a rotation player-game, percentage categories as makes
above the league's pooled percentage, TO negative); future games use the mean of the game's samples. Daily advice swaps players
to maximise expected categories won on the same sims, starting from a lineup weighted by category closeness. Waivers re-run
the roster with the add and each cheap drop.

**Backtest** (`research/validate_formats.py`, not shipped): 2025-26, 10 Monday-Sunday weeks, model as of each Monday (box scores
before the week, parameters fitted on seasons <= 2024-25, priors strictly from earlier seasons), 6 snake drafts per week of
10 teams x 13 players from the top 150 players by season-to-date value with draft noise (60 rosters per week, 300 matchups,
2,700 category outcomes, 600 best-ball rosters), real box lines scored with the same lineup rule. No historical injury feed.

| per-category win chance (predicted bin) | n | mean predicted | observed |
| --- | --- | --- | --- |
| 0.0-0.1 | 313 | 0.039 | 0.105 |
| 0.1-0.2 | 215 | 0.148 | 0.249 |
| 0.2-0.3 | 215 | 0.251 | 0.265 |
| 0.3-0.4 | 299 | 0.353 | 0.401 |
| 0.4-0.5 | 296 | 0.451 | 0.439 |
| 0.5-0.6 | 286 | 0.548 | 0.463 |
| 0.6-0.7 | 285 | 0.647 | 0.625 |
| 0.7-0.8 | 238 | 0.750 | 0.706 |
| 0.8-0.9 | 216 | 0.850 | 0.762 |
| 0.9-1.0 | 337 | 0.964 | 0.874 |

Brier: categories 0.1925 (always 0.5: 0.2461), matchup 0.1988 (0.2467); matchup bins 0.7-0.8: 0.748 predicted, 0.643 observed;
0.9-1.0: 0.961, 0.963; 0.1-0.2: 0.153, 0.300. Per category Brier: PTS .182, REB .172, AST .166, STL .204, BLK .166, 3PM .182,
FG% .216, FT% .221, TO .223 (the percentage categories and TO are the least predictable).
Best ball (weekly): realised best-lineup total 592.9, expected total bias +43.9, MAE 60.5, RMSE 79.1, z sd 1.39, the 10-90
range covers 55.8 percent (50 percent range: 36.3). Daily: bias +75.1 on 666.6, MAE 88.4, coverage 46.2. The best lineup of the
MEAN scores is lower (+28.4 weekly), as it must be (E[max] >= max of E), but still too high.
**Cause (diagnosed):** among the drafted players the model's P(play) is 0.836 against a realised 0.737 (bins: predicted 0.97
-> 0.90 played, 0.92 -> 0.75, 0.79 -> 0.47); stars rest and get hurt more than the model's average-population fit says, and the
backtest has no injury news. In production news lowers P(play) for listed players but a healthy-looking star still carries
the 0.97. Independent thinning of games to a map fitted on 2024-25 (`VADJ=indep`) gave categories Brier 0.1873, matchup 0.1975,
best-ball bias -23.3, MAE 56.0, coverage 67.7: better but over-corrected (the map includes unknown injuries), so it was NOT
shipped. Not tried to completion: an absence that carries across the week's games (the persistent variant did not finish).
Needed upstream: calibrate P(play) for high-minute players and make absences persist across a week. (The first is done in 14.8: the cause was the box omitting absences; the second in 14.9. The numbers above are from before both fixes.)

### 14.8 P(play) calibration: the box hides absences (`data.fill_absences`, `model.derive_absence`; research in `research/pp/`)

**Diagnosis.** The earlier "0.88 vs 0.88" was an overall check on the rows the box HAS, and those rows are a survivor set. hoopR lists
only part of each game's inactive list, so a hurt or resting player is often simply absent from a game's rows: between a rotation
player's first and last row of a season, 13 percent of his team's games have no row (2022-23..2025-26: rows / team games 0.86-0.87);
for 24+ minute players played / rows is 0.958 but played / team games is 0.836. P(play) was fitted on the existing rows only, so it
learned an availability near 0.96 for stars (realised 0.84) and a streak counter that skipped unlisted misses. By predicted bin,
minutes tier and streak the old model looked fine on existing rows (stars 0.971 predicted, 0.969 played); scored on the real
universe (every team game of every rostered player) it averaged 0.872 against 0.724 realised, Brier 0.193, fantasy bias +1.93 per
player-game, RMSE 8.41. Horizon (a game 3 days ahead is predicted from a stale state) was checked and is not the cause: the old
model's stale-state predictions stayed calibrated at 1 to 6 games ahead. Rest patterns: stars on the second night of a back-to-back
(healthy 28+ minute players: 0.95 predicted / 0.94 played on a rest day, 0.90 / 0.88 on the second night; modelled by `b2b_m`,
`b2b_ok`) and the last 17 team games of a season (`late`).

**Fix (not a rescale).** (1) The state pass runs on a complete grid: `fill_absences` gives every team game inside a player's stint
with a team (first to last row of a season) a DNP row if the box has none, and at fit time `tail = 30` team games past his last row
(stopping where he appears elsewhere; the same 30-game window `upcoming_rows` uses), so a season-ending injury is a long streak
of misses and not a missing label. Live projection uses tail 0: `apply_absence` already folds the games missed since his last row.
The minutes and rate models still train on played rows only, and those are unchanged, so they do not move. (2) The streak
enters as flags (1, 2, 3, 4-7, 8+, 20+ games), each with a minutes and an availability interaction, plus log played-streak,
back-to-back x minutes, back-to-back x healthy and late x minutes (`derive_absence` is shared by the state pass and
`apply_absence`). A recency-weighted personal rate (misses in the last 10 / 30 / 60 games, season-to-date availability) and
star-curvature terms were tried and added nothing (Brier 0.1062 vs 0.1061); a gradient-boosted model reached 0.1042, so little
signal is left in these features.

**Walk-forward (fit on earlier seasons, test 2022-23..2025-26, 125,742 player-games of rostered rotation players)**

| | old P(play) | new P(play) |
| --- | --- | --- |
| P(play) Brier | 0.1929 | 0.1062 |
| mean predicted / realised | 0.872 / 0.724 | 0.725 / 0.724 |
| 28+ minute players predicted / realised | 0.956 / 0.791 | 0.797 / 0.791 |
| per-game fantasy bias | +1.93 | -0.01 |
| per-game fantasy RMSE | 8.41 | 7.37 |

Reliability by tier (new, predicted / realised): minutes 0-16 0.581 / 0.573, 16-22 0.707 / 0.710, 22-28 0.779 / 0.783, 28-32
0.776 / 0.769, 32+ 0.849 / 0.847; currently healthy by the same tiers 0.82 / 0.79, 0.89 / 0.90, 0.92 / 0.92, 0.94 / 0.92, 0.95 /
0.94; absence streak of 1 game 0.46 / 0.50, 2: 0.32 / 0.34, 3: 0.26 / 0.28, 4-7: 0.18 / 0.17, 8-19: 0.08 / 0.08, 20+: 0.04 / 0.04;
each season 2023-2026 within 0.5 points. Remaining gap: healthy stars are 1 point over (0.94 vs 0.93, a drift as load management
grows; recency weighting did not help), and in the formats pool the top bins are 3-4 points over (0.96 predicted, 0.92 played).
**Trade-off, stated plainly:** on the old benchmark set (only rows the box already had) per-game RMSE rises 7.08 to 7.35 and bias
goes from +0.04 to -0.99, Brier 0.075 to 0.088, because that set silently drops the absences. On the complete universe, which is
what a roster really faces, every measure improves.

**Formats backtest (`research/validate_formats.py`, same draws, 2025-26)**

| | before | after |
| --- | --- | --- |
| pool P(play) predicted / realised | 0.836 / 0.737 | 0.752 / 0.737 |
| best ball (week) expected-total bias | +43.9 | +5.4 |
| best ball (week) MAE / RMSE | 60.5 / 79.1 | 50.3 / 63.3 |
| best ball (week) 10-90 coverage (0.80) | 0.558 | 0.683 |
| best ball (day) bias / coverage | +75.1 / 0.462 | +12.7 / 0.648 |
| category Brier | 0.1925 | 0.1858 |
| matchup Brier | 0.1988 | 0.1833 |

Per-category Brier fell for all nine (PTS .182 to .168, FG% .216 to .214, TO .223 to .214). The category win chance is still
over-confident at the extremes: 0.963 predicted / 0.888 realised in the top bin (was 0.964 / 0.874), 0.037 / 0.090 in the bottom
(was 0.039 / 0.105); matchup 0.9-1.0: 0.961 / 0.909. What remains is variance, not the marginal P(play): an absence that carries
across a week was not modelled (games shared no availability draw) - that is fixed in 14.9 - and P(play) for the 4th game of a
week is still about 2.2 points high, which 14.9 shows is a separate problem.

**Injury overrides, no double count.** An override REPLACES P(play) for the flagged player's games (`project_games`), so a flagged
player never sees the baseline twice. The baseline now averages over absences the feed would announce, so an UNflagged player's
next game is somewhat under-stated once the feed is live: the whole unconditional miss rate of a currently healthy rotation
player is 6 to 10 percent, which bounds that error. It cannot be fitted: no historical injury statuses exist (`ffproj.nba.injuries`
is logging them now). Later games in the week have no news yet, so the baseline is right for them.

**Name parsing (`officialreport.parse_player`).** The report's "ButlerIII,Jimmy" came out as "Jimmy ButlerIII"; a Jr / Sr / II /
III / IV glued onto the last name is split off again ("Jimmy Butler III"; matching was unaffected, `match_key` drops the suffix).

### 14.9 What ties a week together: absence persistence and vacated minutes (`model.fit_persistence`, `sim_play`, `vacated`; research in `research/nba/upgrade_eval.py`)

Two gaps left by 14.8 were about the week, not the game: a player who sat Monday was drawn independently again on
Wednesday, and a sidelined teammate's minutes went nowhere.

**Within-week absence persistence (a 2-state Markov step).** Each game's availability draw is now conditioned on the
previous game of the same week:

```
P(play | played it) = p + (1 - q) * rho        P(play | sat it out) = p - q * rho
```

with `q` the previous game's probability and `rho = Params.persist`. Both branches average back to `p` exactly, so
**every game's marginal P(play) is unchanged** and nothing in 14.8's calibration moves; only the joint distribution
over a week does. `rho` is fitted from the residual covariance of consecutive games,
`rho = Σ (y_g - p_g)(y_{g-1} - p_{g-1}) / Σ p_{g-1}(1 - p_{g-1})`, so it is only the persistence the frozen pre-week
state cannot already see (the streak flags of 14.8 carry the rest). Fitted at 0.589 to 0.676 by season, and clipped
per draw to the range that keeps both branches inside [0, 1] (so it is 0 at `p` = 0 or 1).

What it buys is the thing best ball and categories needed: the **variance of a player's games played in a week**. The
ratio of simulated to observed variance went from 0.418 to 0.933 (var_sim 0.338 to 0.756, against 0.81 observed). An
independent-draw week cannot produce enough all-in and all-out weeks, which is exactly the shape a weekly total cares
about.

**Not the same thing as the 4th-game gap.** P(play) for the 4th game of a week remains about 2.2 points high. That is a
*marginal* error and persistence is a *joint* correction, so it cannot fix it: its cause is that the week is projected
from one frozen state while `PLAY_FEATS` were fitted per game, so the later games of a week are predicted from a state
that is several games stale. Listed separately on purpose.

**Vacated minutes (`vac`, `vac_m`).** When teammates are out, their minutes go to whoever is left. The features are the
sum of the sidelined teammates' prior exponentially weighted minutes per game (`vac`, in units of `VAC_SCALE` = 10) and
the same crossed with the player's own minutes level (`vac_m`), both entering the minutes ridge; live, a teammate at or
below `VAC_THRESH` = 0.15 P(play) counts as out. Walk-forward 2023-27 (n about 137k player-games):

| | before | after |
|---|---|---|
| fantasy points RMSE | 7.7176 | 7.6978 |
| minutes RMSE | 9.7783 | 9.7413 |
| bias, 2+ rotation teammates out | -0.307 | +0.039 |

The overall RMSE gain is small, as it has to be (most player-games have nobody out). The bias column is the point: the
games where a rotation is short-handed were the ones the model got wrong, and they are now unbiased.

**Rejected: a separate vacated-usage multiplier (`VAC_USAGE = False`).** The obvious companion - scaling the
counting-stat rates by the vacated FGA (`vac_fga`, `Params.vac_beta`) - was worse in all five scored seasons (RMSE
7.7002 to 7.7272, bias +0.14 to +0.46 in its own run of the same harness). The reason is double counting: the extra
shot volume already arrives through the minutes the vacated-minutes term adds, and multiplying the per-minute rates on
top of it adds it twice. Left in the code behind the switch so the experiment is reproducible.
