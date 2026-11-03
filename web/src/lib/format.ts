const nf1 = new Intl.NumberFormat("en-US", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
const nf0 = new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 });
const nf2 = new Intl.NumberFormat("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const nf3 = new Intl.NumberFormat("en-US", { minimumFractionDigits: 3, maximumFractionDigits: 3 });

export const DASH = "–";
type N = number | null | undefined;
const ok = (n: N): n is number => typeof n === "number" && Number.isFinite(n);

/** Fantasy points / stat: one decimal. */
export const pts = (n: N) => (ok(n) ? nf1.format(n) : DASH);
export const int = (n: N) => (ok(n) ? nf0.format(n) : DASH);
export const dec2 = (n: N) => (ok(n) ? nf2.format(n) : DASH);
export const dec3 = (n: N) => (ok(n) ? nf3.format(n) : DASH);
/** Signed delta, e.g. +2.4 / -1.0 */
export const signed = (n: N, digits = 1) =>
  ok(n) ? `${n > 0 ? "+" : n < 0 ? "−" : ""}${Math.abs(n).toFixed(digits)}` : DASH;
/** Fraction (0..1) as percent. */
export const pct = (n: N, digits = 0) => (ok(n) ? `${(n * 100).toFixed(digits)}%` : DASH);
export const signedPct = (n: N, digits = 0) =>
  ok(n) ? `${n > 0 ? "+" : n < 0 ? "−" : ""}${Math.abs(n * 100).toFixed(digits)}%` : DASH;
export const range = (lo: N, hi: N) => (ok(lo) && ok(hi) ? `${nf1.format(lo)}–${nf1.format(hi)}` : DASH);

export function initials(name: string): string {
  const parts = name
    .replace(/[^A-Za-z\s'-]/g, "")
    .trim()
    .split(/\s+/)
    .filter(Boolean);
  if (!parts.length) return "?";
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
}

/** A moment as "Sun 9:41 AM", or just "9:41 AM" if it is today. */
export function when(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = new Date(iso);
  const today = d.toDateString() === new Date().toDateString();
  return d.toLocaleString(undefined, today ? { hour: "numeric", minute: "2-digit" } : { weekday: "short", hour: "numeric", minute: "2-digit" });
}

export const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

/** Statuses where the player is not expected to produce (hidden by default in tables). */
const UNAVAILABLE = new Set([
  "Out", "IR", "BYE", "Inactive", "DNP", "Doubtful", "not on NFL roster", "unknown id", "PUP", "Suspended",
]);
export const isUnavailable = (inj: string | null | undefined) => !!inj && UNAVAILABLE.has(inj);
