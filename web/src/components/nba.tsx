import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { AlertTriangle, Link2, RotateCw, Stethoscope, UserX, WifiOff } from "lucide-react";
import type { UseQueryResult } from "@tanstack/react-query";
import { ApiError } from "@/lib/api";
import { ago, agoLong, fmtDay, INJURY_WORDS, sinceUtc, useTick } from "@/lib/nba";
import type { NbaInjuryInfo, NbaInjuryMeta } from "@/lib/types";
import { cn } from "@/lib/cn";
import { Button } from "@/components/ui/Button";
import { Badge, Card, Skeleton } from "@/components/ui/Card";
import { EmptyState, SlowNotice } from "@/components/ui/States";

// Pieces shared by the basketball advice pages: the "no league / loading / error / stale" states and the
// "updated X ago" line. Copy follows the design guide: say what happened and what to do, no stack traces.

/** What went wrong, in words a person can act on. The raw message stays out of sight unless it is a 4xx the user can fix. */
function plainError(e: unknown): string {
  if (e instanceof ApiError) {
    if (e.status === 0) return "Couldn't reach the app's server. Check that it is running, then try again.";
    if (e.status === 400 || e.status === 404) return e.message;
    if (e.status === 502) return "Couldn't reach Sleeper or the box-score data. Try again in a minute.";
  }
  return "Something broke on our end. Try again in a minute.";
}

export function NbaError({ title, error, onRetry, className }: { title: string; error: unknown; onRetry?: () => void; className?: string }) {
  return (
    <Card className={cn("flex flex-col items-center gap-3 py-10 text-center", className)} role="alert">
      <div className="grid size-11 place-items-center rounded-full bg-bad-soft text-bad">
        <AlertTriangle className="size-5" aria-hidden />
      </div>
      <div>
        <h2 className="text-[15px] font-semibold">{title}</h2>
        <p className="mx-auto mt-1 max-w-md text-[13px] text-muted">{plainError(error)}</p>
      </div>
      {onRetry && <Button size="sm" icon={<RotateCw className="size-3.5" aria-hidden />} onClick={onRetry}>Try again</Button>}
    </Card>
  );
}

export function NbaNoLeague({ what }: { what: string }) {
  return (
    <EmptyState
      icon={<Link2 className="size-5" aria-hidden />} title="No basketball league saved yet"
      action={<Link to="/leagues"><Button variant="primary">Open Leagues</Button></Link>}
    >
      {what} needs your Sleeper league. On the Leagues page, enter your Sleeper username, press Find leagues, and save the basketball league.
    </EmptyState>
  );
}

type Tone = "neutral" | "accent" | "good" | "bad" | "warn";

/** The injury object of any row, whatever its (football-shaped) type says; null when healthy or absent. */
export function injuryInfoOf(row: unknown): NbaInjuryInfo | null {
  return (row as { injury_info?: NbaInjuryInfo | null } | null | undefined)?.injury_info ?? null;
}

const OUT_KEYS = new Set(["out", "ir", "sus", "suspended", "pup", "na"]);

function injuryTone(info: NbaInjuryInfo | null, legacy: string | null | undefined): Tone {
  const k = (info?.status ?? legacy ?? "").toLowerCase();
  if (OUT_KEYS.has(k) || k.startsWith("out")) return "bad";
  if (k === "probable" || k === "available") return "good";
  return "warn";
}

/** Status chip in plain words ("Game-time decision", never GTD): icon + text, tone from how likely he is to miss out. */
export function InjuryChip({ info, legacy, className }: { info?: NbaInjuryInfo | null; legacy?: string | null; className?: string }) {
  const label = info?.status_label ?? (legacy ? INJURY_WORDS[legacy] ?? legacy : null);
  if (!label) return null;
  const detail = [info?.detail, info?.source_label && `Source: ${info.source_label}`].filter(Boolean).join(". ");
  return (
    <Badge tone={injuryTone(info ?? null, legacy)} className={className} title={detail || `Status: ${label}`}>
      <AlertTriangle className="size-3" aria-hidden />{label}
    </Badge>
  );
}

/**
 * One muted line of injury news with its age ("Right hip soreness. 12 min ago") and, when the news says so, the
 * minutes limit. Renders nothing for a healthy player. The headline is ESPN's (RotoWire-style): the credit stays.
 */
export function InjuryNews({ info, className }: { info?: NbaInjuryInfo | null; className?: string }) {
  const now = useTick(60_000);
  if (!info) return null;
  const age = sinceUtc(info.news_time, now);
  const text = info.news ?? info.detail;
  const cap = info.minutes_cap;
  if (!text && !cap && !info.reason) return null;
  return (
    <div className={cn("space-y-0.5 text-[12px] leading-snug text-muted", className)} data-testid="injury-news">
      {text && (
        <p>
          <span className="text-fg">{text}</span>
          {age !== null && <span className="num text-subtle"> &middot; {agoLong(age)}</span>}
          {info.source_label && <span className="text-subtle"> &middot; {info.source_label}</span>}
        </p>
      )}
      {cap && (
        <p className="font-medium text-warn">
          On a minutes limit (about {Math.round(cap.cap)} min){cap.games ? ` for his first ${cap.games} ${cap.games === 1 ? "game" : "games"}` : ""}, so we project fewer points.
        </p>
      )}
      {!text && info.reason && <p>{info.reason}</p>}
    </div>
  );
}

/** "Injury news updated 4 min ago": amber after 30 minutes or when the feed could not be refreshed. */
export function InjuryFreshness({ meta, className }: { meta: NbaInjuryMeta | null | undefined; className?: string }) {
  const now = useTick(60_000);
  if (!meta || (meta.injury_updated_at === undefined && meta.injury_stale === undefined)) return null;
  const age = sinceUtc(meta.injury_updated_at, now);
  const warn = !!meta.injury_stale || age === null || age > 30 * 60_000;
  return (
    <span className={cn("num inline-flex items-center gap-1.5", warn && "font-semibold text-warn", className)} data-testid="injury-fresh">
      <Stethoscope className="size-3.5" aria-hidden />
      {age === null ? "Injury news unavailable: using Sleeper's daily list" : `Injury news updated ${agoLong(age)}`}
      {meta.injury_stale && age !== null && " (couldn't refresh)"}
    </span>
  );
}

/** Players Sleeper lists but ESPN could not be matched to: they have no projection, so say so. */
export function UnmatchedNotice({ unmatched, scope = "rostered", className }: { unmatched: NbaInjuryMeta["unmatched"]; scope?: "rostered" | "both"; className?: string }) {
  if (!unmatched) return null;
  const names = scope === "both" ? [...unmatched.rostered, ...unmatched.free_agents] : unmatched.rostered;
  if (names.length === 0) return null;
  const shown = names.slice(0, 4).join(", ");
  return (
    <p className={cn("flex items-start gap-2 rounded-lg border border-line bg-warn-soft px-3 py-2 text-[12px] text-warn", className)} role="note">
      <UserX className="mt-0.5 size-3.5 shrink-0" aria-hidden />
      <span>
        {names.length} {names.length === 1 ? "player couldn't" : "players couldn't"} be matched to a projection: {shown}{names.length > 4 ? ` and ${names.length - 4} more` : ""}.
        They count as zero here until they are added to the match list.
      </span>
    </p>
  );
}

/** Like the shared Switch, but the whole label is a 44px tap target (the shared one is a 36x20 pill). */
export function TapSwitch({ checked, onChange, label, className }: { checked: boolean; onChange: (v: boolean) => void; label: string; className?: string }) {
  return (
    <label className={cn("inline-flex min-h-11 cursor-pointer select-none items-center gap-2 text-[13px] text-muted hover:text-fg", className)}>
      <button
        type="button" role="switch" aria-checked={checked} aria-label={label} onClick={() => onChange(!checked)}
        className={cn("relative h-6 w-11 shrink-0 rounded-full transition", checked ? "bg-accent-strong" : "border border-line-strong bg-surface-3")}
      >
        <span className={cn("absolute top-0.5 size-5 rounded-full bg-white shadow transition-all", checked ? "left-[22px]" : "left-0.5")} />
      </button>
      <span>{label}</span>
    </label>
  );
}

/** A small "pick one" switch (You / Opponent / Both) with 44px buttons; the shared Segmented is 32px tall. */
export function ViewSwitch<T extends string>({ value, onChange, options, label }: {
  value: T; onChange: (v: T) => void; options: { value: T; label: ReactNode }[]; label: string;
}) {
  return (
    <div role="group" aria-label={label} className="inline-flex rounded-lg border border-line bg-surface-2 p-0.5">
      {options.map((o) => (
        <button
          key={o.value} type="button" aria-pressed={value === o.value} onClick={() => onChange(o.value)}
          className={cn(
            "min-h-11 min-w-14 cursor-pointer rounded-md px-3.5 text-[13px] font-medium transition lg:min-h-9",
            value === o.value ? "bg-surface text-fg shadow-sm ring-1 ring-line-strong" : "text-muted hover:text-fg",
          )}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

/**
 * One line under the page header: how old the numbers are (the server's own age plus the time since they arrived),
 * the box-score day, injury-news freshness, and a warning when a refresh failed so what is on screen is older than it
 * looks. Keeps showing the earlier data (never blanks the page on a failed refresh).
 */
export function DataStatus({ q, action }: { q: Pick<UseQueryResult<unknown>, "dataUpdatedAt" | "isError" | "isFetching" | "data" | "refetch">; action?: ReactNode }) {
  const now = useTick(30_000);
  if (!q.data) return null;
  const d = q.data as NbaInjuryMeta & { freshness?: { age_seconds?: number; box_through?: string | null } };
  const since = Math.max(0, now - q.dataUpdatedAt);
  const serverAge = d.freshness?.age_seconds;
  const age = since + (typeof serverAge === "number" ? serverAge * 1000 : 0);
  const stale = q.isError || age > 10 * 60_000;
  const box = d.freshness?.box_through;
  return (
    <div className="mb-4 flex flex-wrap items-center gap-x-3 gap-y-2 text-[12px] text-muted" aria-live="polite">
      <span className={cn("num inline-flex items-center gap-1.5", stale && "font-semibold text-warn")} data-testid="data-age">
        {stale && <WifiOff className="size-3.5" aria-hidden />}
        {q.isFetching ? "Updating…" : typeof serverAge === "number" ? `Numbers from ${ago(age)}` : `Updated ${ago(since)}`}
      </span>
      {box && <span className="num" title="The last day with a full box-score file; tonight's games come from ESPN's live feed">Box scores through {fmtDay(box)}</span>}
      <InjuryFreshness meta={d} />
      {q.isError && (
        <span className="inline-flex items-center gap-2 text-warn">
          Couldn't refresh, so this is the last data we have.
          <Button size="sm" onClick={() => void q.refetch()}>Try again</Button>
        </span>
      )}
      {action}
    </div>
  );
}

/** Loading placeholder with fixed block heights close to the final layout so the page does not jump. */
export function BlockSkeleton({ heights, label }: { heights: number[]; label: string }) {
  return (
    <div className="space-y-3" aria-busy="true" aria-label={label} role="status">
      {heights.map((h, i) => (
        <Card key={i} className="space-y-3" aria-hidden>
          <Skeleton className="h-4 w-1/3" />
          <div className="skeleton w-full" style={{ height: h }} />
        </Card>
      ))}
      <p className="text-center text-[12px] text-muted">Simulating the rest of the week. The first run can take up to 15 seconds.</p>
      <SlowNotice />
    </div>
  );
}
