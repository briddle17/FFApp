import { useEffect, useState } from "react";
import { useApp } from "@/app/context";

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
