# Evaluation

**The projections beat a recent-average baseline by about 7% on four held-out seasons, in every common scoring format, and four live weeks of 2026 score in line with the backtest. The 80% outcome ranges are calibrated but blunt.**

Three findings support that:

1. **More accurate than the baseline, at every position and in every scoring format tested.**
2. **The outcome ranges are calibrated but blunt.** They contain 79.7% of results. They are only modestly sharper than simple alternatives, though, and they barely flag a high-upside player, even now that the spread carries player-level features.
3. **The backtest holds up live.** Players ruled out after the last projection are the main real-world cost.

Unless a section says otherwise, numbers are half-PPR, for fantasy-relevant skill players (projected at 5 or more points). Intervals are 95% cluster-bootstrap intervals (2,000 resamples): they resample whole weeks for the backtest and whole games for the live check. Players in the same week or game share a game script, so their errors move together; resampling single rows would understate the uncertainty.

## 1. More accurate than the baseline, at every position

Walk-forward backtest:

- Tuned on 2019–2022 and judged once on 2023–2026, over 74 weeks.
- Every feature uses only games played before the one being projected.
- The baseline is each player's recency-weighted average of their own past points, the number most people eyeball.

| Position | Player-games | RMSE, model | RMSE, baseline | RMSE reduction (95% CI) |
|---|---:|---:|---:|---|
| QB | 2,044 | 7.64 | 8.51 | 10.2% (6.8 to 13.4) |
| RB | 3,194 | 6.60 | 7.00 | 5.7% (4.4 to 7.1) |
| WR | 4,797 | 6.39 | 6.79 | 6.0% (4.8 to 7.2) |
| TE | 1,777 | 5.56 | 5.94 | 6.4% (4.6 to 8.5) |
| **All skill** | **11,812** | **6.56** | **7.06** | **7.0% (5.7 to 8.2)** |

No interval crosses zero. Mean absolute error tells the same story: 5.05 vs 5.48 points, 7.8% lower. QB gains most, likely because QB scoring tracks the Vegas total and team pass volume most directly, and the model starts from those.

**The gain holds in every scoring format tested.** The model projects stat lines, and each league's rules turn them into points. Here the baseline is rebuilt in each format:

| Scoring | Player-games | RMSE, model | RMSE, baseline | RMSE reduction |
|---|---:|---:|---:|---:|
| Half PPR | 11,812 | 6.56 | 7.06 | 7.0% |
| Full PPR | 13,239 | 6.92 | 7.39 | 6.4% |
| Standard | 10,045 | 6.38 | 6.91 | 7.7% |

Player counts differ because the 5-point relevance cut depends on scoring. Only half-PPR has bootstrap intervals, and the other two sit well clear of zero. Custom rules, such as 6-point passing TDs or a TE premium, weren't tested.

## 2. The outcome ranges are calibrated but blunt

Each projection comes with a floor and ceiling (the 10th and 90th percentiles), fitted on residuals from the tuning seasons only:
- **Spread:** it grows with the projection, by position.
- **Shape:** it keeps the real skew of the residuals, with busts near zero and a long right tail.

### Coverage: about right

![Share of results inside the 80% range, by position](evaluation/range_coverage.png)

- **Held-out backtest:** 79.7% of results fell inside the 80% range (n = 11,865). 9.7% fell below the floor and 10.7% above the ceiling. By position, coverage runs from 77.0% (QB, slightly narrow) to 80.9% (RB).
- **Live 2026:** 82.6% (79.2% to 85.9%). The live ranges run slightly wide, and clearly so for WR (85.6%, interval 81.4% to 89.6%). That's the safer direction for start/sit decisions, and worth re-checking at season end.
- **Other formats:** the app applies the half-PPR range to every format. It still covers 78.7% in full PPR and 79.6% in standard. Refitting per format would add about half a point.

### Coverage alone proves little

A range that ignores the player and uses only the position's usual spread of scores also covers 81%. What matters is how narrow a calibrated range is. Pinball loss scores exactly that: it is the standard loss for a quantile forecast, and lower is better. Every alternative below is fitted on the tuning seasons, like the model.

| Range | Coverage | Mean width (points) | Pinball loss | Model better by (95% CI) |
|---|---:|---:|---:|---|
| **Model** | 79.7% | 15.96 | 1.101 | — |
| Projection + a fixed spread per position | 81.0% | 16.15 | 1.135 | 3.0% (2.4 to 3.6) |
| Projection × a fixed ratio per position | 80.6% | 17.04 | 1.142 | 3.6% (3.1 to 4.1) |
| Position only (ignores the player) | 81.1% | 18.37 | 1.237 | 11.0% (9.7 to 12.2) |

- **Most of the value comes from the projection itself.** Scaling the spread and keeping the skew add a real but small 3%.
- **The ranges are wide.** Typical ranges:
  - an 8-point WR: 1.4 to 16.6;
  - a 12-point RB: 3.7 to 22.2;
  - an 18-point QB: 8.7 to 28.0.

  That's honest, because weekly scoring is that noisy, but it means the range says "a lot can happen" more than it says who to start.

### The ceiling barely flags upside

- **The range used to depend only on the projection.** Ranking by ceiling then gave exactly the same order as ranking by projection (rank correlation 1.000). A player-level spread has since shipped and broke the tie — only just: WR .996, RB .998, TE .992, K .891 (see the follow-up below).
- **Across flex positions it rarely helps either.** For RB, WR and TE pairs within 1 point of each other, the ceiling reverses the projection's order in only 7.3% of pairs, and only because the positions differ.
- **Volatile players were under-covered.** Volatility here is how far each player's earlier projections missed (at least 6 prior games, no look-ahead), split into thirds. These rows predate the player-level spread:

| Player volatility | Player-games | Inside the range | Below the floor | Above the ceiling |
|---|---:|---:|---:|---:|
| Steady third | 3,526 | 81.3% | 9.5% | 9.2% |
| Middle third | 3,525 | 81.0% | 8.9% | 10.1% |
| Volatile third | 3,525 | 77.3% | 10.0% | 12.7% |

- **Past misses carry real signal.** Even at the same projection, past volatility predicts the size of the next miss: |miss| ≈ 2.27 + 0.154 × projection + 0.201 × past SD. A player-level spread would let ceilings mean something. It was the clearest next step, and it has since shipped.
- **Players with fewer than 8 prior games** are covered 76.7% of the time (n = 828).

### Follow-up: the player-level spread, and how little was there

The range now carries two per-player features: the player's own shrunk past SD and the share of his projection that is touchdown points (METHODOLOGY section 6). Measured on the full holdout row set the variance model is scored on — 2023–26, n = 17,612, which is wider than the 5-point relevance cut used everywhere else on this page, so these numbers are not row-for-row comparable with the tables above:

| | before | after |
|---|---:|---:|
| Mean pinball loss | 1.46652 | 1.46562 |
| P90 pinball loss | 1.2509 | 1.2479 |
| Volatile third, inside the range | 79.51% | 80.27% |
| Volatile third, above the ceiling | 11.70% | 11.41% |

That is a real improvement in the right place — the volatile third is now covered as well as the steady third — and it is tiny. The honest reason: a blunt ceiling is mostly structural. Past SD correlates 0.75–0.78 with the projection itself, so most of what it knows is already in the projection-scaled spread, and its incremental R² on the size of the miss is 0.0003–0.002. The TD share carries the cleaner signal. The regression above said a player-level spread was worth about this much, and it was.

### Where the ranges earn their keep: matchup win odds

The ranges feed the app's head-to-head win probabilities. They were scored on 2,800 synthetic held-out matchups, using the Brier score (lower is better):
- **Model's skewed ranges, with same-game correlations:** 0.2199.
- **The same ranges, treating players as independent:** 0.2197.
- **A normal-curve formula built on summed player SDs:** 0.2281.

So the skewed shape helps, while the measured same-game correlations add nothing measurable. That's an honest null result.

Two refinements of the correlation structure were tested on 3,120 paired *stacked* matchups — the lineups where correlation can matter — and both stayed off by default:
- **WR role tiers.** The split is real in the residuals (a QB correlates 0.305 with his team's top receivers against 0.204 with its depth receivers), but using it made win probabilities slightly worse: +0.00004 ± 0.00006 Brier.
- **A Student-t copula** (df = 15), which would give the "everything booms together" shootout some tail dependence, is indistinguishable from assuming independence: −0.00017 vs −0.00018 Brier against the Gaussian baseline.

## 3. The backtest holds up live

The app saves a snapshot of the projections whenever they change. For weeks 9–12 of 2026 (57 completed games), I took each player's last projection before kickoff: what a user would have set a lineup on. I scored it against the results. The model's tuned parameters and variance fit were saved on Nov 1, before these weeks were played, so this is an out-of-sample test.

| Position | Played | RMSE live (95% CI) | RMSE held-out, same rule | Bias (proj − actual) |
|---|---:|---|---:|---:|
| QB | 106 | 7.59 (6.54 to 8.58) | 7.48 | +0.36 |
| RB | 179 | 7.55 (6.28 to 8.83) | 6.72 | −0.84 |
| WR | 222 | 6.22 (5.38 to 7.14) | 6.54 | −0.26 |
| TE | 92 | 5.04 (4.32 to 5.76) | 5.74 | +1.27 |
| **All skill** | **599** | **6.74 (6.07 to 7.43)** | **6.66** | **−0.09** |

Live accuracy matches the backtest: the held-out RMSE sits inside every live interval, and overall bias is near zero.

**The gap between backtest and reality is no-shows.** The backtest knows who suited up; live projections don't. 47 of 646 projected players (7.3%) didn't play, and they had been projected for 9.7 points on average. Counting them as zeros raises live RMSE from 6.74 to 7.06, about 5% worse.

The last saved projection was a median of 69 hours before kickoff, partly because snapshots are only saved while the app is running. Fresher injury news would shrink the no-show cost.

## Limits

- **Four live weeks is a small sample.** The live intervals are wide, and position-level differences (RB live 7.55 vs 6.72 held-out) are within noise. Re-run at season end.
- **The live check scores the model alone.** The app also blends in an expert consensus, which isn't evaluated here.
- **The baseline is deliberately simple.** Beating ESPN or FantasyPros projections would need their historical projections, which aren't freely available. The baseline was at least given a fair hearing: tuned on its own, its best half-life is about 16 weeks rather than the model's 4 (6.91 tuning RMSE against 7.19 at 4 weeks), and it is still behind the structural model's 6.65 (METHODOLOGY section 2).
- **Only three scoring presets were tested:** half PPR, full PPR and standard. Custom league rules weren't tested.
- **The ranges are barely player-specific.** Two players at the same position and projection now differ, but by very little: the ceiling still orders a position almost exactly as the projection does (section 2).
- **QB and K land above the ceiling too often** (13.15% and 13.43%). The cause is in the projections, not the range: the holdout seasons carry a level shift (QB low by 0.71 points, K by 0.48) and a scale drift (spread of actuals up 11.6% at QB, 7.0% at K). Removing both would land them at 9.59% and 10.23% (METHODOLOGY section 10).

## Reproduce

<!-- TODO before publishing: the scoring-format table and the range sections after "Coverage: about right" come from analysis scripts that aren't in this repo yet. Add them under scripts/ and list them here. -->


```powershell
.venv\Scripts\python scripts\run_backtest.py          # writes artifacts/ (about 3 min)
.venv\Scripts\python -m pip install -r requirements-eval.txt
.venv\Scripts\python scripts\eval_report.py           # writes docs/evaluation/
```

The live check reads `journal/projections/`, which only exists on a machine that has run the app during the season. The script writes aggregates only.
