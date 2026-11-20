/**
 * Football injury news, as the API sends it (`injury_info` on player rows, `injury_updated_at` on endpoints) plus the
 * "changed since you last looked" memory (last-seen status per rostered player, kept in localStorage).
 */

export interface InjuryInfo {
  /** Plain words: "Out", "Questionable", "Doubtful", "Injured reserve", "Inactive for the game", ... or "Practice report only". */
  status_label: string;
  detail: string | null;
  body_part: string | null;
  return_date: string | null;
  news: string | null;
  news_time: string | null;
  /** "DNP Wed · Limited Thu" */
  practice: string | null;
  /** Chance to play (0..1); set for Questionable / Doubtful players. */
  p_play: number | null;
  source: string;
}

const PRACTICE_ONLY = "Practice report only";

/** The status as a person would say it: a player with only a practice line has no status to show. */
export const statusKey = (i: InjuryInfo | null | undefined): string => (!i || i.status_label === PRACTICE_ONLY ? "" : i.status_label);

export type InjuryTone = "bad" | "warn" | "neutral";
export function injuryTone(label: string): InjuryTone {
  if (/^questionable$/i.test(label)) return "warn";
  return label === "" ? "neutral" : "bad";
}

/** nflverse writes "Not injury related - resting player"; say "Rest day". */
export function bodyPartText(i: InjuryInfo): string | null {
  const b = i.body_part;
  if (!b) return null;
  if (/not injury related/i.test(b)) return "Rest day";
  return b;
}

/** "Plays: 71%" only where a chance exists and the status leaves it open. */
export function playsPct(i: InjuryInfo): number | null {
  if (i.p_play === null || i.p_play === undefined) return null;
  return /^(questionable|doubtful)$/i.test(i.status_label) ? Math.round(i.p_play * 100) : null;
}

/** Why the chance is what it is: the status and the last practice, measured against how such players played before. */
export function playsReason(i: InjuryInfo): string {
  const last = (i.practice ?? "").split(" · ").pop()?.split(" ")[0] ?? "";
  const how = last === "DNP" ? "did not practice" : last === "Limited" ? "was limited in practice" : last === "Full" ? "practiced fully" : null;
  const lead = `${i.status_label}${how ? ` and ${how}` : ""}`;
  return `${lead}: players in that spot in past seasons played about this often.`;
}

/** "12 min ago", "3 h ago", "2 days ago"; empty when the time is missing or unreadable. */
export function ago(iso: string | null | undefined, now: number = Date.now()): string {
  if (!iso) return "";
  const t = Date.parse(iso);
  if (!Number.isFinite(t)) return "";
  const min = Math.max(0, Math.round((now - t) / 60_000));
  if (min < 1) return "just now";
  if (min < 60) return `${min} min ago`;
  const h = Math.round(min / 60);
  if (h < 24) return `${h} h ago`;
  const d = Math.round(h / 24);
  return `${d} ${d === 1 ? "day" : "days"} ago`;
}

export const STALE_MINUTES = 30;
export const isStale = (iso: string | null | undefined, now: number = Date.now()): boolean => {
  const t = iso ? Date.parse(iso) : NaN;
  return !Number.isFinite(t) || now - t > STALE_MINUTES * 60_000;
};

// ------------------------------------------------------------------ "changed since you last looked"

const SEEN_KEY = "ff.injury.seen";
export interface Seen { at: string; s: Record<string, string> }

function read(): Seen | null {
  try {
    const v = JSON.parse(localStorage.getItem(SEEN_KEY) ?? "null") as Seen | null;
    return v && typeof v.s === "object" && v.s ? v : null;
  } catch { return null; }
}

let seen: Seen | null | undefined; // undefined = not read yet
const listeners = new Set<() => void>();
export const seenStore = {
  get(): Seen | null { if (seen === undefined) seen = read(); return seen; },
  subscribe(fn: () => void) { listeners.add(fn); return () => { listeners.delete(fn); }; },
  /** Remember these statuses as the ones the person has now seen. */
  commit(s: Record<string, string>) {
    seen = { at: new Date().toISOString(), s };
    try { localStorage.setItem(SEEN_KEY, JSON.stringify(seen)); } catch { /* storage unavailable: dots clear for this session only */ }
    listeners.forEach((f) => f());
  },
};

export interface InjuryChange { id: string; from: string; to: string }

/** Players whose status differs from the last time it was committed. Players not in the snapshot are skipped. */
export function diffSeen(prev: Seen | null, now: (id: string) => string): InjuryChange[] {
  if (!prev) return [];
  const out: InjuryChange[] = [];
  for (const [id, from] of Object.entries(prev.s)) {
    const to = now(id);
    if (to !== from) out.push({ id, from, to });
  }
  return out;
}
