# Fantasy projections

Automatic weekly fantasy football projections, outcome ranges and matchup win odds, built top-down the way
ESPN's projections appear to work, and validated with a walk-forward backtest.

## Quick start

Needs **Python 3.12 or newer** (the pinned numpy requires it) and **Node.js** for the web UI.

```powershell
pymanager install 3.13                           # skip if you already have Python 3.12+
pymanager exec -V:3.13 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python scripts\run_backtest.py     # ~3 min: tunes, validates, writes artifacts/
cd web; npm install; npm run build; cd ..
.venv\Scripts\python -m api                      # http://127.0.0.1:8000
```

If you activate the venv (`.venv\Scripts\Activate.ps1`), `python` and `pip` point at it; `deactivate` turns it off.
Installing with a bare `pip` outside the venv puts packages in your global Python, where the app can't see them.

All data is free and public (nflverse). It's cached in `data_cache/`, and the current season's files refresh every 6 hours.

## How a projection is made

1. **Game environment.** The closing Vegas spread and total give each team's implied points.
2. **Team volume.** Dropbacks and carries come from regressions on the team's recent volume (shrunk toward
   league average), implied points and spread. Favorites run more and underdogs throw more.
3. **Player role.** Target, carry and dropback shares use two-level shrinkage. Recent share is pulled toward the
   player's own long-run share, and that long-run share is pulled toward a newcomer prior. Shares are made
   consistent per team: double counting is scaled down and vacated volume is redistributed. The schedule's
   listed starting QB gets a starter's share.
4. **Efficiency.** Catch rate, yards per target, yards per carry, yards per attempt, TD and INT rates use long
   memory and heavy regression to positional means. TD and yardage rates scale with the implied total.
5. **Stat line, then points.** Points are applied for any scoring system, including synced league settings.
6. **K and D/ST.** Field goals and PATs come from implied points. D/ST events come from the defense's rates, the
   opponent's giveaway rates and the opponent's implied total. Points allowed is the opponent's implied total.

Every feature uses only games **before** the one being projected, so the backtest and the live projections
run the same code.

## Variance and matchups

- Each player's spread is `sd = a + b × projection` by position, fitted on backtest residuals.
- The shape comes from the empirical residual quantiles, so the skew (busts near 0, a long right tail) is real.
- Same-game correlations (QB with own WR, QB with opposing QB, D/ST with opposing QB, …) are measured from
  residuals and applied with a Gaussian copula in a Monte Carlo of 20,000 simulations.
- Games already final are locked at their actual score.

## Your decisions and projection history

FantasyProjections keeps a local journal in `journal/` (gitignored; move it with `FFAPP_JOURNAL_DIR`):

- `decisions.jsonl`: your lineup vs the optimizer's at each change (logged by the background lineup check
  while the app runs), plus start/sit verdicts. Schema: `ffproj/journal.py`. API: `GET /api/nfl/decisions`.
- `projections/`: this week's projections, snapshotted whenever they change. They power the What Changed
  page (`ffproj/changes.py`).

Product and engineering decisions are recorded in `docs/DECISIONS.md`.

## Backtest design (anti-overfitting)

- Tune on 2019–2022 and judge once on 2023–2026. Fitted pieces (regressions, priors, variance model) only
  see seasons before the window they're evaluated on.
- A small search space (about 10 knobs, coordinate search), and a change is only kept if it cuts RMSE by at
  least 0.2%.
- The objective is RMSE, not MAE: MAE rewards projecting the median, which runs systematically low for skewed
  fantasy scores, and matchup math needs unbiased means.
- Reported: accuracy vs a recent-average baseline, bias, floor/ceiling band coverage, and win probability
  calibration on synthetic held-out matchups, compared against the ESPN-style formula from the thread.

## League sync

- **Sleeper:** username or league ID. Public API, no login.
- **ESPN:** league ID. Private leagues also need the `espn_s2` and `SWID` cookies from a logged-in browser.
- **Yahoo:** not yet (needs an OAuth app).

Scoring rules are translated automatically. Rules the model can't project (first downs, IDP, distance bonuses)
are listed in the app.

## Known limitations (v1)

- No in-game live updating. A game is either not started (projected) or final (locked).
- Injury handling is probabilistic, not binary: Out and Doubtful players are zeroed (0 of 43 held-out Doubtful
  players suited up), while a Questionable player carries a calibrated chance to play from his status, his last
  practice of the week and his position (about 90% after a full practice, 70% limited, 53% DNP; QBs have their
  own, much lower base rate). His projection is that probability times his if-he-plays points, his range is a
  mixture with the rest of the mass at zero, and simulations draw him as a coin flip. The remaining limitation
  is that a sitting Questionable player's volume does not move to his teammates, and it applies to the current
  week only. See section 13 of `docs/METHODOLOGY.md`.
- Opponent-vs-position adjustments are available (`def_weight`), but the tuner decides whether they help.
- The backtest knows which players actually suited up. Live projections rely on the injury report, so
  real-world accuracy will be slightly worse than the backtest when late scratches happen.
- Rookies and players with no NFL history get conservative newcomer priors.

## Web app (React + FastAPI)

The UI lives in `web/` (Vite, React, TypeScript, Tailwind v4). The API in `api/` serves it in production.

**Development** (hot reload; API on :8000, UI on http://localhost:5173 with `/api` proxied):

```powershell
powershell -File scripts\dev.ps1   # installs web dependencies on first run
```

**Production** (one process): build once with `cd web; npm install; npm run build; cd ..`, then run
`.venv\Scripts\python -m api` and open http://127.0.0.1:8000. Rebuild after UI changes.

Extending the UI (new pages or sports): see `web/README.md`. Screenshots of every route: `cd web; npm run screenshots`.
