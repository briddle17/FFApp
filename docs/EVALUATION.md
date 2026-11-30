# Evaluation

**The projections beat a recent-average baseline by about 7% on four held-out seasons, their 80% outcome ranges contain about 80% of results, and four live weeks of 2026 score in line with the backtest.**

Three findings support that:

1. **More accurate than the baseline, at every position.**
2. **The outcome ranges are honest.**
3. **The backtest holds up live.** Players ruled out after the last projection are the main real-world cost.

All numbers are half-PPR, for fantasy-relevant skill players (projected at 5 or more points). Intervals are 95% cluster-bootstrap intervals (2,000 resamples): they resample whole weeks for the backtest and whole games for the live check. Players in the same week or game share a game script, so their errors move together; resampling single rows would understate the uncertainty.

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

## 2. The outcome ranges are honest

Each projection comes with a floor and ceiling (the 10th and 90th percentiles), fitted on residuals from the tuning seasons only. A well-calibrated range contains about 80% of results.

![Share of results inside the 80% range, by position](evaluation/range_coverage.png)

- **Held-out backtest:** 79.7% of results fell inside the 80% range (n = 11,865). By position, the range runs from 77.0% (QB, slightly narrow) to 80.9% (RB).
- **Live 2026:** 82.6% (79.2% to 85.9%). The live ranges run slightly wide, and clearly so for WR (85.6%, interval 81.4% to 89.6%). That's the safer direction for start/sit decisions, and worth re-checking at season end.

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
- **The baseline is deliberately simple.** Beating ESPN or FantasyPros projections would need their historical projections, which aren't freely available.

## Reproduce

```powershell
.venv\Scripts\python scripts\run_backtest.py          # writes artifacts/ (about 3 min)
.venv\Scripts\python -m pip install -r requirements-eval.txt
.venv\Scripts\python scripts\eval_report.py           # writes docs/evaluation/
```

The live check reads `journal/projections/`, which only exists on a machine that has run the app during the season. The script writes aggregates only.
