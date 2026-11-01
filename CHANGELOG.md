# Changelog

Versioning: [semantic versioning](https://semver.org) with pre-release tags. The repo-root `VERSION` file is
the single source (read by `ffproj.__version__`, the API, and the web build).

* `0.x.y-alpha.N`: alpha. Features and numbers can still change between builds; bump `N` for each change set.
* `0.x.y-beta.N`: feature-complete for the season, fixing and tuning only.
* `1.0.0`: first stable release.

Within 0.x, bump the minor version for a new feature area and the patch version for fixes.
To release: edit `VERSION` (and `web/package.json`), add a section here, commit, then `git tag v<version>`.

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
