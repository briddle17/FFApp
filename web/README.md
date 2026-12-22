# FantasyProjections web

Vite + React + TypeScript (strict) + Tailwind CSS v4 + React Router + TanStack Query + Recharts.

```
npm install
npm run dev          # http://localhost:5173, proxies /api -> http://127.0.0.1:8000
npm run build        # type-checks, emits dist/ (served by FastAPI)
npm run screenshots  # needs API on :8000 serving dist; writes screenshots/ (1440x900 + 390x844, dark + light)
```

## Layout

```
src/lib/        api.ts (typed client), types.ts (from real responses), format.ts (number formatting)
src/app/        context.tsx (sport/season/week/scoring + URL sync), pages.tsx (PAGE REGISTRY), Shell.tsx, App.tsx, hooks.ts (queries)
src/components/ui/   primitives: Button, Card, Badge, Form controls, DataTable (sortable, virtualized), states, PageHeader
src/components/      domain: player (avatar, chips, RangeBar), stats (StatTile, WinProbabilityBar), charts, LineupTable, MatchupCard
src/pages/      one component per page
```

State in the URL: `?season=&week=&scoring=<preset>|&league=<key>` so links are shareable. Scoring also falls back to
localStorage, then to the default league from settings. Theme is persisted in localStorage (`ff.theme`).

## How to add a page

1. Create `src/pages/MyPage.tsx` with a **default export** component (use `useApp()` for sport/season/week/scoring and
   `src/app/hooks.ts` or `useQuery` + `src/lib/api.ts` for data).
2. Add one entry to `PAGES` in `src/app/pages.tsx`:
   ```ts
   { id: "trends", path: "trends", label: "Trends", icon: TrendingUp, section: "Research",
     feature: "trends", scope: "sport", context: "full", component: lazy(() => import("@/pages/Trends")) }
   ```
   The sidebar entry and route (`/:sport/trends`) are generated. `scope: "global"` gives `/trends` for all sports;
   `nav: false` hides it from the sidebar; `context: "none"` hides the week/scoring controls on that page.
3. The page only appears for sports whose `features` (from `GET /api/sports`, defined in `ffproj/sports.py`) include `feature`.
   Basketball pages also declare `formats: ["lockin" | "bestball" | "categories" | "points"]`: the sidebar, the home route and the
   page list show only the pages that fit the active league's format (`useActiveFormat()` in `src/app/hooks.ts`, from
   `GET /api/nba/leagues/{key}/format`). A page without `formats` shows for every format.

## How to add a sport

1. Backend: engine package, a `Sport` entry in `ffproj/sports.py` (icon, positions, presets, `features`, `position_colors`),
   and a router mounted at `/api/<id>/` in `api/main.py`. Use the same endpoint shapes as `/api/nfl` for features you want to reuse.
2. Frontend: nothing required. The sport switcher, nav, routes, position colours and scoring presets are built from `/api/sports`.
   `lib/api.ts` calls `/api/${sport.id}/...`. Add the sport's lucide icon to `SPORT_ICONS` in `src/app/pages.tsx` if it isn't `trophy`.
3. For sport-specific UI, add pages gated by a feature name unique to that sport, or branch on `sport.id` inside shared pages.
