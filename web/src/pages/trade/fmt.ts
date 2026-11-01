import { DASH, signed, signedPct } from "@/lib/format";

/** Below this many points a delta is shown as flat. */
export const PTS_EPS = 0.05;
/** Below this (fraction, i.e. 0.5 pp) a probability delta is shown as flat. */
export const PROB_EPS = 0.0005;

export type Direction = "up" | "down" | "flat";

export const dir = (d: number | null | undefined, eps: number): Direction =>
  d === null || d === undefined || Math.abs(d) < eps ? "flat" : d > 0 ? "up" : "down";

/** Probability delta (fraction): whole percent, one decimal when under 1 percentage point. */
export function dProb(d: number | null | undefined): string {
  if (d === null || d === undefined) return DASH;
  return signedPct(d, Math.abs(d) < 0.01 ? 1 : 0);
}

/** Title / bye odds are small numbers, so deltas always keep one decimal. */
export const dOdds = (d: number | null | undefined) => signedPct(d, 1);

export const dPts = (d: number | null | undefined) => signed(d, 1);

export const toneClass = (d: Direction) => (d === "up" ? "text-good" : d === "down" ? "text-bad" : "text-muted");

/** Plain probability for before/after values: whole percent. */
export const probText = (p: number | null | undefined) => (p === null || p === undefined ? DASH : `${Math.round(p * 100)}%`);
