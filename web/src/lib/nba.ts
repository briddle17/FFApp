import { useEffect, useState } from "react";
import { useApp } from "@/app/context";
import type { NbaCatRow, NbaFormat } from "@/lib/types";

// Shared helpers for the basketball pages: time handling (the API sends naive US Eastern strings), number
// formatting that follows the design checklist (one decimal for points, true minus, em dash for missing) and
// the plain-word forms of probabilities.

export const EM = "—";
export const MINUS = "−";
type N = number | null | undefined;
const ok = (n: N): n is number => typeof n === "number" && Number.isFinite(n);

/** Points: one decimal, em dash when missing. */
export const p1 = (n: N) => (ok(n) ? n.toFixed(1).replace("-", MINUS) : EM);
/** Signed change in points: +2.4 / −1.0 (true minus), em dash when missing. */
export const d1 = (n: N) => (ok(n) ? `${n >= 0.05 ? "+" : n <= -0.05 ? MINUS : ""}${Math.abs(n).toFixed(1)}` : EM);
/** Chance to win: whole percent, ">99%" and "<1%" at the ends, never a raw 0.xx. */
export const winPct = (p: N) => {
  if (!ok(p)) return EM;
  const v = p * 100;
  if (v >= 99.5) return ">99%";
  if (v < 0.5) return "<1%";
  return `${Math.round(v)}%`;
};
/** Change in chance to win, in percentage points with a true minus. */
export const dChance = (p: N) => (ok(p) ? `${p * 100 >= 0.05 ? "+" : p * 100 <= -0.05 ? MINUS : ""}${Math.abs(p * 100).toFixed(1)}%` : EM);
export const rangeTxt = (lo: N, hi: N) => (ok(lo) && ok(hi) ? `${p1(lo)} to ${p1(hi)}` : EM);
export const int = (n: N) => (ok(n) ? new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 }).format(n) : EM);

// ------------------------------------------------------------------ time
// Parsed as if UTC so differences are exact and the display does not depend on the browser's time zone.
export const parseTs = (iso: string) => Date.parse(iso.length <= 10 ? `${iso}T00:00:00Z` : `${iso.slice(0, 16)}Z`);
export const fmtTip = (iso: string) =>
  new Date(parseTs(iso)).toLocaleString("en-US", { weekday: "short", hour: "numeric", minute: "2-digit", timeZone: "UTC" });
export const fmtDay = (iso: string) =>
  new Date(parseTs(iso)).toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric", timeZone: "UTC" });
export const fmtWeekday = (iso: string) =>
  new Date(parseTs(iso)).toLocaleDateString("en-US", { weekday: "short", timeZone: "UTC" });

export function countdown(ms: number): string {
  if (ms <= 0) return "tipped off";
  const m = Math.floor(ms / 60_000);
  const d = Math.floor(m / 1440);
  const h = Math.floor((m % 1440) / 60);
  if (d > 0) return `${d}d ${h}h`;
  if (h > 0) return `${h}h ${String(m % 60).padStart(2, "0")}m`;
  if (m > 0) return `${m}m`;
  return "under a minute";
}

/** "3 min ago" style age of a client-side timestamp. */
export function ago(ms: number): string {
  const s = Math.max(0, Math.round(ms / 1000));
  if (s < 45) return "just now";
  const m = Math.round(s / 60);
  if (m < 60) return `${m} min ago`;
  const h = Math.round(m / 60);
  return `${h} h ago`;
}

/** Re-renders every `every` ms so relative times stay current. */
export function useTick(every = 30_000): number {
  const [t, setT] = useState(() => Date.now());
  useEffect(() => {
    const id = setInterval(() => setT(Date.now()), every);
    return () => clearInterval(id);
  }, [every]);
  return t;
}

/** Server "now" advanced by the time since the data arrived. */
export function useServerNow(serverNow: string | undefined, receivedAt: number): number | null {
  const tick = useTick(30_000);
  if (!serverNow) return null;
  return parseTs(serverNow) + (tick - receivedAt);
}

/** True while the viewport matches a media query (e.g. phones). */
export function useMedia(query: string): boolean {
  const get = () => (typeof window === "undefined" ? false : window.matchMedia(query).matches);
  const [m, setM] = useState(get);
  useEffect(() => {
    const mq = window.matchMedia(query);
    const on = () => setM(mq.matches);
    on();
    mq.addEventListener("change", on);
    return () => mq.removeEventListener("change", on);
  }, [query]);
  return m;
}

/** The saved basketball league the advice pages run against (scoring picker choice, else the first saved one). */
export function useNbaLeague(): string | null {
  const { scoring, leagues } = useApp();
  return scoring.kind === "league" ? scoring.value : leagues[0]?.key ?? null;
}

/** Id-safe fragment for anchors. */
export const slug = (s: string) => s.replace(/[^a-z0-9]+/gi, "-").toLowerCase();

/** API sentences into house style: true minus sign, "projected" rather than "expected". */
export const tidy = (s: string | null | undefined): string =>
  (s ?? "").replace(/(^|[\s(])-(?=\d)/g, `$1${MINUS}`).replace(/\bexpected (points|pts)\b/gi, "projected $1");

/** A win chance in words a person can picture: 0.3 -> "about 3 weeks in 10". */
export function weeksInTen(p: N): string {
  if (!ok(p)) return EM;
  const n = Math.round(p * 10);
  if (n <= 0) return p < 0.02 ? "almost never" : "fewer than 1 week in 10";
  if (n >= 10) return p > 0.98 ? "almost every week" : "nearly 10 weeks in 10";
  return `about ${n} ${n === 1 ? "week" : "weeks"} in 10`;
}

/** Whole points of win chance between two probabilities, e.g. 0.33 vs 0.20 -> 13. */
export const pointsOfChance = (a: N, b: N) => (ok(a) && ok(b) ? Math.round((a - b) * 100) : null);

/** Milliseconds since a UTC ISO timestamp ("...Z" or with an offset) at `now` (epoch ms); null when it is missing. */
export function sinceUtc(iso: string | null | undefined, now: number): number | null {
  if (!iso) return null;
  const t = Date.parse(iso);
  return Number.isFinite(t) ? Math.max(0, now - t) : null;
}

/** "2 min ago" for ages from a minute to days (ago() is for the "just now" end of the scale). */
export function agoLong(ms: number): string {
  const m = Math.round(ms / 60_000);
  if (m < 1) return "just now";
  if (m < 60) return `${m} min ago`;
  const h = Math.round(m / 60);
  if (h < 48) return `${h} h ago`;
  return `${Math.round(h / 24)} days ago`;
}

/** Plain words for the injury code the older tables carry (used only when there is no injury_info). */
export const INJURY_WORDS: Record<string, string> = {
  GTD: "Game-time decision", DTD: "Day-to-day", IR: "Out (injured reserve)", Sus: "Suspended", SUS: "Suspended",
  Q: "Questionable", D: "Doubtful", O: "Out", NA: "Not active", PUP: "Out (injury list)",
};

/**
 * The rule line of a Lock-In call. `v_next` is the points-only threshold; the call itself comes from the win-chance
 * rollout. When they agree the rule is "Lock only at X or more". When they disagree (WAIT although the banked score
 * clears the bar, or LOCK although it does not) the threshold is NOT shown as the rule: the line says the points-only
 * answer and why the win chance says otherwise, so the headline never contradicts the call.
 */
export function lockRule(r: { action: "LOCK" | "WAIT"; score: number; v_next: number; p_win_lock: number; p_win_wait: number }) {
  const clears = r.score >= r.v_next;
  if (r.action === "WAIT" && clears) {
    return { kind: "points-lock" as const, head: "Points alone say lock; waiting gives a better chance to win",
      sub: r.p_win_wait > 0.5 ? "You are in a good spot, but waiting for a bigger score is what wins more weeks." : "You are behind, so you need a bigger score than this one." };
  }
  if (r.action === "LOCK" && !clears) {
    return { kind: "points-wait" as const, head: r.p_win_lock >= 0.5 ? "Lock to protect your lead" : "Points alone say wait; locking still gives the better chance to win",
      sub: "Waiting could score more on average, but taking this score is the safer way to win the week." };
  }
  return { kind: "agree" as const, head: `Lock only at ${r.v_next.toFixed(1)} or more`, sub: "" };
}

// ------------------------------------------------------------------ formats (best ball, H2H categories, H2H points)


const clampN = (n: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, n));

/**
 * A chance to win for the format pages. These come from simulations that are overconfident at the ends (a stated 99%
 * happens about 87 times in 100), so the shown number is held to 2 to 98 percent; the words below say "very likely".
 */
export const chance = (p: N) => (ok(p) ? `${clampN(Math.round(p * 100), 2, 98)}%` : EM);
/** "very likely" / "very unlikely" where the number is clamped; null in the middle. */
export const chanceWord = (p: N): string | null => (!ok(p) ? null : p >= 0.95 ? "very likely" : p <= 0.05 ? "very unlikely" : null);
/** A win chance as weeks in ten, never "10 in 10" or "0 in 10". */
export function weeksIn10(p: N): string {
  if (!ok(p)) return EM;
  if (p >= 0.95) return "nearly every week (very likely)";
  if (p <= 0.05) return "almost never (very unlikely)";
  const n = clampN(Math.round(p * 10), 1, 9);
  return `about ${n} ${n === 1 ? "week" : "weeks"} in 10`;
}
/** Expected categories to one decimal with "of N". */
export const catsOf = (v: N, n: number) => `${p1(v)} of ${n}`;
/** Change in expected categories, signed, one decimal. */
export const dCats = d1;

/** The plain-words chip text of a league's format. */
export function formatChip(f: Pick<NbaFormat, "format" | "categories"> | null | undefined): string {
  if (!f) return "Weekly lock-in";
  switch (f.format) {
    case "categories": return f.categories.length ? `H2H categories · ${f.categories.length}-cat` : "H2H categories";
    case "bestball": return "Best ball";
    case "points": return "H2H points";
    case "roto": return "Roto (not supported yet)";
    default: return "Weekly lock-in";
  }
}

/** What each format means, in a sentence a person can use to check it matches their league. */
export const FORMAT_WORDS: Record<string, string> = {
  lockin: "Each starting slot scores one game a week and you lock the score you like in Sleeper.",
  categories: "You win the week by winning more stat categories than your opponent, not by total points.",
  bestball: "Nobody sets a lineup: the league takes your best lineup automatically.",
  points: "You win the week with more fantasy points than your opponent.",
  roto: "Teams are ranked over the whole season in each category. The app does not support this yet.",
};

/** A category value as shown: percentages as 46.4%, counts to one decimal. */
export function catValue(r: Pick<NbaCatRow, "kind">, v: N): string {
  if (!ok(v)) return EM;
  return r.kind === "pct" ? `${(v * 100).toFixed(1)}%` : p1(v);
}
/** The lead in a category from my side (positive = I am ahead, for turnovers too), shown in the category's own unit. */
export function catLead(r: NbaCatRow): string {
  const lead = r.lower_is_better ? r.opp.mean - r.mine.mean : r.mine.mean - r.opp.mean;
  if (!ok(lead)) return EM;
  const v = r.kind === "pct" ? lead * 100 : lead;
  const sign = v >= 0.05 ? "+" : v <= -0.05 ? MINUS : "";
  return `${sign}${Math.abs(v).toFixed(1)}${r.kind === "pct" ? " pts" : ""}`;
}

/** Round every long decimal inside an API sentence to one place ("0.00 expected categories" -> "0.0 projected categories"). */
export const tidyNum = (s: string | null | undefined): string =>
  tidy(s).replace(/(\d+)\.(\d{2,})/g, (_, a: string, b: string) => Number(`${a}.${b}`).toFixed(1));

/** Category names for responses that carry only keys (the daily lineup's `helps` and `category_need`). */
export const CAT_NAMES: Record<string, { label: string; short: string }> = {
  pts: { label: "Points", short: "PTS" }, reb: { label: "Rebounds", short: "REB" }, ast: { label: "Assists", short: "AST" },
  stl: { label: "Steals", short: "STL" }, blk: { label: "Blocks", short: "BLK" }, tpm: { label: "3-pointers made", short: "3PM" },
  fgpct: { label: "Field goal %", short: "FG%" }, ftpct: { label: "Free throw %", short: "FT%" }, tov: { label: "Turnovers", short: "TO" },
};
export const catLabel = (k: string) => CAT_NAMES[k]?.label ?? k.toUpperCase();
export const catShort = (k: string) => CAT_NAMES[k]?.short ?? k.toUpperCase();

/** The format's evidence lines (raw settings keys) as sentences a person can check against their league. */
export function plainEvidence(line: string): string {
  const l = line.trim();
  if (/game_mode\s*=\s*1/.test(l)) return "Sleeper marks it as a weekly lock-in league, the only kind of basketball league Sleeper offers.";
  if (/scoringType\s*=\s*H2H_MOST_CATEGORIES/.test(l)) return "ESPN says it is head-to-head, and the team with more categories wins.";
  if (/scoringType\s*=\s*H2H_CATEGORY/.test(l)) return "ESPN says it is head-to-head categories.";
  if (/scoringType\s*=\s*H2H_POINTS/.test(l)) return "ESPN says it is head-to-head points.";
  if (/scoringType\s*=\s*ROTO/.test(l)) return "ESPN says it is rotisserie: teams are ranked all season in each category.";
  if (/scoringType\s*=/.test(l)) return "ESPN's scoring type is one we do not recognise, so this is a best guess.";
  if (/lineupLocktimeType\s*=.*(one lineup per week)/.test(l)) return "Lineups lock once a week, so the lineup you set holds for the whole week.";
  if (/lineupLocktimeType\s*=.*(a lineup per day)/.test(l)) return "Lineups lock game by game, so you can set a new lineup every day.";
  if (/saved league entry says format/.test(l)) return "You set the format yourself on the Leagues page.";
  if (/settings\.best_ball\s*=\s*1/.test(l)) return "The league settings carry Sleeper's best-ball flag.";
  if (/category list/.test(l) || /scoring_type|scoring_format/.test(l)) return "The league settings name categories.";
  return l;
}

/** Notes from the format object, without the codes ESPN uses for its scoring types. */
export const plainNote = (s: string) =>
  s.replace(/H2H_CATEGORY/g, "Head-to-head categories").replace(/H2H_MOST_CATEGORIES/g, "Head-to-head most categories").replace(/H2H_POINTS/g, "Head-to-head points");
