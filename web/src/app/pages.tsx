import { lazy, type ComponentType, type LazyExoticComponent } from "react";
import {
  ArrowLeftRight, BarChart3, CalendarCheck, ChartNoAxesColumn, ClipboardList, Lock, ClipboardCheck, CalendarRange, FlaskConical, Gem, History, Link2, ListChecks, Scale, Swords, Table2, Trophy, UserPlus,
  UserRound, Wand2, createLucideIcon, type LucideIcon,
} from "lucide-react";
import type { NbaFormatId } from "@/lib/types";

/**
 * PAGE REGISTRY - the single place where pages are declared.
 *
 * Navigation (sidebar + mobile drawer) and routes are both generated from this list, filtered by the active
 * sport's `features` (from GET /api/sports). To add a page: create a component in src/pages/ and add one entry here.
 *
 *  scope "sport"  -> route /:sport/<path>, shown only if sport.features includes `feature`
 *  scope "global" -> route /<path>, shown for every sport
 *  nav false      -> routable but not listed in the sidebar (e.g. detail pages)
 *  context        -> which global controls (season/week stepper, scoring picker) the top bar shows on that page
 */
export interface PageDef {
  id: string;
  path: string;
  label: string;
  icon: LucideIcon;
  section: string;
  feature: string;
  scope: "sport" | "global";
  nav?: boolean;
  context?: "full" | "none";
  /**
   * Basketball only: the league formats this page fits. Set, the page is listed (and is a home page) only when the active
   * league's format is one of them; the default (nothing known) is "lockin", so a lock-in league keeps what it had.
   */
  formats?: NbaFormatId[];
  /** Optional one-liner used by empty states / search. */
  description?: string;
  component: LazyExoticComponent<ComponentType>;
}

export const PAGES: PageDef[] = [
  {
    id: "lockin", path: "lockin", label: "Lock-In", icon: Lock, section: "Overview",
    feature: "lockin", scope: "sport", context: "full", formats: ["lockin"],
    description: "Which scores to lock this week, and when", component: lazy(() => import("@/pages/LockIn")),
  },
  {
    id: "nba-matchup", path: "matchup", label: "Matchup", icon: Swords, section: "Overview",
    feature: "nba_matchup", scope: "sport", context: "full", formats: ["lockin"],
    description: "Both lineups, side by side, day by day", component: lazy(() => import("@/pages/NbaMatchup")),
  },
  // ---- basketball formats other than weekly lock-in (docs/NBA_API.md "Formats")
  {
    id: "cats-matchup", path: "category-matchup", label: "Matchup", icon: Swords, section: "Overview",
    feature: "categories", scope: "sport", context: "full", formats: ["categories"],
    description: "Category by category: where you win, where you lose, where it is close", component: lazy(() => import("@/pages/CatsMatchup")),
  },
  {
    id: "cats-lineup", path: "daily-lineup", label: "Daily Lineup", icon: CalendarCheck, section: "Overview",
    feature: "categories", scope: "sport", context: "full", formats: ["categories"],
    description: "Who to start today, by the categories you need", component: lazy(() => import("@/pages/CatsLineup")),
  },
  {
    id: "points-matchup", path: "points-matchup", label: "Matchup", icon: Swords, section: "Overview",
    feature: "leagues", scope: "sport", context: "full", formats: ["points"],
    description: "Your week against your opponent, in fantasy points", component: lazy(() => import("@/pages/PointsMatchup")),
  },
  {
    id: "bb-team", path: "team-outlook", label: "Team Outlook", icon: ChartNoAxesColumn, section: "Overview",
    feature: "bestball", scope: "sport", context: "full", formats: ["bestball"],
    description: "What your best lineup is worth this week and the next four", component: lazy(() => import("@/pages/BestBallTeam")),
  },
  {
    id: "today", path: "today", label: "Today", icon: ListChecks, section: "Overview",
    feature: "today", scope: "sport", context: "full",
    description: "What to do in each league right now", component: lazy(() => import("@/pages/Today")),
  },
  {
    id: "receipts", path: "receipts", label: "Receipts", icon: ClipboardCheck, section: "Overview",
    feature: "receipts", scope: "sport", context: "full",
    description: "Your calls, graded on what was known at kickoff", component: lazy(() => import("@/pages/Receipts")),
  },
  {
    id: "projections", path: "projections", label: "Projections", icon: Table2, section: "Research",
    feature: "projections", scope: "sport", context: "full",
    description: "Every player, every position", component: lazy(() => import("@/pages/Projections")),
  },
  {
    id: "changes", path: "changes", label: "What Changed", icon: History, section: "Research",
    feature: "changes", scope: "sport", context: "full",
    description: "Why projections moved", component: lazy(() => import("@/pages/Changes")),
  },
  {
    id: "player", path: "players/:id", label: "Player", icon: UserRound, section: "Research",
    feature: "players", scope: "sport", nav: false, context: "full",
    component: lazy(() => import("@/pages/PlayerDetail")),
  },
  {
    id: "matchups", path: "matchups", label: "Matchups", icon: Swords, section: "Research",
    feature: "matchups", scope: "sport", context: "full",
    description: "Win probabilities and distributions", component: lazy(() => import("@/pages/Matchups")),
  },
  {
    id: "optimizer", path: "optimizer", label: "Lineup Optimizer", icon: Wand2, section: "Research",
    feature: "optimizer", scope: "sport", context: "full",
    description: "Best lineup for your matchup", component: lazy(() => import("@/pages/Optimizer")),
  },
  {
    id: "duel", path: "start-sit", label: "Start/Sit", icon: Scale, section: "Research",
    feature: "duel", scope: "sport", context: "full",
    description: "Who to start, judged by your matchup", component: lazy(() => import("@/pages/Duel")),
  },
  {
    id: "waivers", path: "waivers", label: "Waiver Wire", icon: UserPlus, section: "League",
    feature: "waivers", scope: "sport", context: "full",
    description: "Free agents valued against your lineup", component: lazy(() => import("@/pages/Waivers")),
  },
  {
    id: "nba-waivers", path: "waiver-wire", label: "Waiver Wire", icon: UserPlus, section: "League",
    feature: "nba_waivers", scope: "sport", context: "full", formats: ["lockin"],
    description: "Free agents worth adding, with who to drop", component: lazy(() => import("@/pages/NbaWaivers")),
  },
  {
    id: "cats-waivers", path: "category-waivers", label: "Waiver Wire", icon: UserPlus, section: "League",
    feature: "categories", scope: "sport", context: "full", formats: ["categories"],
    description: "Free agents worth adding, by the categories they win you", component: lazy(() => import("@/pages/CatsWaivers")),
  },
  {
    id: "bb-waivers", path: "best-ball-waivers", label: "Waiver Wire", icon: UserPlus, section: "League",
    feature: "bestball", scope: "sport", context: "full", formats: ["bestball"],
    description: "Free agents worth adding to your best lineup", component: lazy(() => import("@/pages/BestBallWaivers")),
  },
  {
    id: "bb-board", path: "draft-board", label: "Draft Board", icon: ClipboardList, section: "League",
    feature: "bestball", scope: "sport", context: "full", formats: ["bestball"],
    description: "Players by projected points (no expert rankings)", component: lazy(() => import("@/pages/BestBallBoard")),
  },
  {
    id: "analyzer", path: "analyzer", label: "League Analyzer", icon: Trophy, section: "League",
    feature: "analyzer", scope: "sport", context: "full",
    description: "Standings, luck and playoff odds", component: lazy(() => import("@/pages/Analyzer")),
  },
  {
    id: "playoffs", path: "playoffs", label: "Playoff Lens", icon: CalendarRange, section: "League",
    feature: "playoffs", scope: "sport", context: "full",
    description: "Your roster through the playoff weeks", component: lazy(() => import("@/pages/Playoffs")),
  },
  {
    id: "values", path: "values", label: "Player Values", icon: Gem, section: "League",
    feature: "values", scope: "sport", context: "full",
    description: "Our value vs the trade market", component: lazy(() => import("@/pages/Values")),
  },
  {
    id: "trade", path: "trade", label: "Trade Calculator", icon: ArrowLeftRight, section: "League",
    feature: "trade", scope: "sport", context: "full",
    description: "What a trade does now and later", component: lazy(() => import("@/pages/Trade")),
  },
  {
    id: "leagues", path: "leagues", label: "Leagues", icon: Link2, section: "Manage",
    feature: "leagues", scope: "global", context: "none",
    description: "Connect Sleeper or ESPN", component: lazy(() => import("@/pages/Leagues")),
  },
  {
    id: "model", path: "model", label: "Accuracy", icon: FlaskConical, section: "Manage",
    feature: "model", scope: "sport", context: "none",
    description: "How accurate are the projections?", component: lazy(() => import("@/pages/Model")),
  },
];

export const BRAND_ICON: LucideIcon = BarChart3;
/** lucide 1.x dropped its brand icons (no "dribbble"), so the basketball is drawn here in lucide's own stroke style. */
const Basketball = createLucideIcon("basketball", [
  ["circle", { cx: "12", cy: "12", r: "10", key: "ring" }],
  ["path", { d: "M12 2v20", key: "v" }],
  ["path", { d: "M2 12h20", key: "h" }],
  ["path", { d: "M4.9 4.9c3.4 3 3.4 11.2 0 14.2", key: "l" }],
  ["path", { d: "M19.1 4.9c-3.4 3-3.4 11.2 0 14.2", key: "r" }],
]);

/** Keyed by the sport's `icon` name from GET /api/sports. */
export const SPORT_ICONS: Record<string, LucideIcon> = { trophy: Trophy, dribbble: Basketball };

export function pagePath(p: PageDef, sportId: string): string {
  return p.scope === "global" ? `/${p.path}` : `/${sportId}/${p.path}`;
}

/**
 * Pages visible for a sport (feature-gated; global pages are always visible). A page that declares `formats` is visible
 * only for a basketball league of one of those formats; `format` is the active league's (null = unknown: lock-in).
 */
export function pagesFor(features: string[], format: NbaFormatId | null = null): PageDef[] {
  const f = format ?? "lockin";
  return PAGES.filter((p) => (p.scope === "global" || features.includes(p.feature)) && (!p.formats || p.formats.includes(f)));
}

/** First page in a sport's nav: where the sport switcher and the home route land (Today for football, Lock-In or the format's first page for basketball). */
export function homePage(features: string[], format: NbaFormatId | null = null): PageDef | undefined {
  return pagesFor(features, format).find((p) => p.scope === "sport" && p.nav !== false);
}

/** Nav sections in registry order. */
export function navSections(features: string[], format: NbaFormatId | null = null): { name: string; pages: PageDef[] }[] {
  const out: { name: string; pages: PageDef[] }[] = [];
  for (const p of pagesFor(features, format)) {
    if (p.nav === false) continue;
    let s = out.find((x) => x.name === p.section);
    if (!s) out.push((s = { name: p.section, pages: [] }));
    s.pages.push(p);
  }
  return out;
}
