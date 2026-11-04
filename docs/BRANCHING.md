# Branching and releases

How changes get into FFApp. Written for people and agents working in the repo.

## Rules

* **`main` is always shippable.** The test suite (`python -m pytest -q`) and the web build (`npm run build` in
  `web/`) pass on every commit to `main`.
* **One short-lived branch per page change**, cut from the latest `main` and deleted after it merges:

  | Prefix | For | Example |
  |---|---|---|
  | `feature/<page>-<what>` | new work on one page | `feature/receipts`, `feature/waivers-faab-v2` |
  | `fix/<page>-<what>` | a bug on one page | `fix/today-bye-week-swap` |
  | `chore/<what>` | shared plumbing, docs, tooling | `chore/history-replay` |

  Pages are the ones in `web/src/app/pages.tsx` (`today`, `waivers`, `start-sit`, ...). A branch is per change,
  not a permanent home for a page: long-lived page branches drift apart, because most changes also touch shared
  files (`api/routers/nfl.py`, `web/src/lib/types.ts`, `web/src/app/hooks.ts`).
* **Shared code lands first.** When two page branches need the same backend piece, it goes in its own `chore/`
  branch that merges to `main` first; the page branches are then rebased on `main`.
* **Merge through a GitHub pull request**, one per branch, so every page change has one reviewable record. The
  PR says what changed for the user, how it was validated (tests, backtest numbers), and any decision it adds to
  `docs/DECISIONS.md`.
* **Validate before branching.** A feature that makes a claim about outcomes (a projection change, a bid, a
  grade) is backtested first in `research/`, which is excluded from git (`.git/info/exclude`) and never
  committed. Only what holds up moves into the app, on a branch, with tests.

## Releases

Feature branches don't touch the version. After merges, on `main`:

1. Bump `VERSION` and `web/package.json` (`0.x.y-alpha.N`, see `CHANGELOG.md` for the scheme), then run
   `npm install --package-lock-only` in `web/` to sync the lockfile.
2. Add the release's section to `CHANGELOG.md`, listing what each merged branch brought.
3. Commit `vX.Y.Z-alpha.N: <summary>`, then `git tag vX.Y.Z-alpha.N` and push the tag.
