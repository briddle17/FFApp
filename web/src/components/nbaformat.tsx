import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertCircle, FlaskConical, Info, Zap, Clock } from "lucide-react";
import { useApp } from "@/app/context";
import { chance, chanceWord, fmtTip, formatChip, FORMAT_WORDS, tidy } from "@/lib/nba";
import type { NbaFmtAvailability, NbaFmtEnvelope, NbaFormat, NbaFormatId, NbaPlayerRef } from "@/lib/types";
import { cn } from "@/lib/cn";
import { Badge, Card } from "@/components/ui/Card";
import { PositionChip } from "@/components/player";
import { InjuryChip, InjuryNews, injuryInfoOf } from "@/components/nba";

// Pieces shared by the best ball, H2H categories and H2H points pages.

/** The format chip ("Weekly lock-in", "H2H categories · 9-cat", ...) with the one-line meaning as its tooltip. */
export function FormatBadge({ format, className }: { format: Pick<NbaFormat, "format" | "categories"> | null | undefined; className?: string }) {
  const id = format?.format ?? "lockin";
  return <Badge tone={id === "roto" ? "warn" : "neutral"} className={className} title={FORMAT_WORDS[id]}>{formatChip(format)}</Badge>;
}

/**
 * Said at the top of a page when the league plays another format than the page is about (a deep link, or the format was
 * changed): the numbers are a what-if, never advice for the league's own scoring.
 */
export function WhatIfNote({ d, expected, ran }: { d: Pick<NbaFmtEnvelope, "format" | "notes">; expected: NbaFormatId; ran: string }) {
  if (d.format.format === expected) return null;
  return (
    <p className="mb-4 flex items-start gap-2 rounded-lg border border-line bg-accent-soft px-3 py-2 text-[13px]" role="note" data-testid="what-if">
      <FlaskConical className="mt-0.5 size-4 shrink-0 text-accent" aria-hidden />
      <span>
        <span className="font-semibold">What-if.</span> This league plays {formatChip(d.format).toLowerCase()}. These numbers show how your roster would do in {ran}; they do not describe how your league scores.
      </span>
    </p>
  );
}

/** "Assumes you start your best lineup each day" in one visible line, the full wording from the API behind a details. */
export function AssumptionsNote({ items, lead, className }: { items: string[] | undefined; lead: string; className?: string }) {
  return (
    <div className={cn("text-[12px] text-muted", className)} data-testid="assumptions">
      <p className="flex items-start gap-2"><Info className="mt-0.5 size-3.5 shrink-0" aria-hidden /><span>{lead}</span></p>
      {items && items.length > 0 && (
        <details className="mt-1 pl-5">
          <summary className="flex min-h-11 cursor-pointer select-none items-center font-medium text-accent">How lineups are assumed</summary>
          <ul className="mb-2 list-disc space-y-1.5 pl-4">{items.map((a, i) => <li key={i}>{tidy(a)}</li>)}</ul>
        </details>
      )}
    </div>
  );
}

/** Data notes (warnings and API notes), collapsed. */
export function FmtDataNotes({ d }: { d: Pick<NbaFmtEnvelope, "warnings" | "freshness" | "notes"> }) {
  const n = d.warnings.length;
  return (
    <details className="mb-8 mt-6 rounded-xl border border-line bg-surface px-4 py-3 text-[12px] text-muted">
      <summary className="flex min-h-11 cursor-pointer select-none items-center font-medium">
        Data notes{n ? ` (${n})` : ""}
        <span className="ml-2 font-normal">{d.freshness?.n_sim ? `${d.freshness.n_sim} simulated weeks` : ""}</span>
      </summary>
      {n > 0 ? (
        <ul className="mt-2 space-y-1.5">
          {d.warnings.map((w, i) => <li key={i} className="flex items-start gap-2"><AlertCircle className="mt-0.5 size-3.5 shrink-0 text-warn" aria-hidden /><span>{tidy(w)}</span></li>)}
        </ul>
      ) : <p className="mt-2">Nothing was inferred or missing.</p>}
      <p className="mt-2">Chances come from simulated weeks and are least certain at the ends, so we show them between 2% and 98%. Treat them as a guide to who is ahead, not exact odds.</p>
    </details>
  );
}

/** A chance, with "very likely / very unlikely" beside the clamped number. */
export function Chance({ p, className }: { p: number | null | undefined; className?: string }) {
  const w = chanceWord(p);
  return <span className={cn("num", className)} data-testid="chance">{chance(p)}{w && <span className="ml-1 text-[12px] font-normal text-muted">{w}</span>}</span>;
}

/** A horizontal bar for a chance (the filled part is the chance), with the number printed beside it. */
export function ChanceBar({ p, label, className }: { p: number; label: string; className?: string }) {
  const w = Math.min(98, Math.max(2, Math.round(p * 100)));
  return (
    <div className={cn("flex items-center gap-2", className)} role="img" aria-label={`${label}: ${chance(p)}`}>
      <div className="h-2.5 min-w-0 flex-1 overflow-hidden rounded-full bg-surface-3">
        <div className="h-full rounded-full" style={{ width: `${w}%`, background: "var(--side-a)" }} />
      </div>
    </div>
  );
}

/** Player name (link to the player page), position chips, team and injury chip with news, as in the lock-in lists. */
export function PlayerLine({ p, extra }: { p: NbaPlayerRef & { injury_note?: string | null }; extra?: ReactNode }) {
  const { sportHref } = useApp();
  return (
    <div className="min-w-0">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <Link to={sportHref(`players/${encodeURIComponent(p.id)}`)} className="inline-flex min-h-11 items-center text-[15px] font-semibold hover:text-accent hover:underline lg:min-h-0">{p.name}</Link>
        {p.positions.map((x) => <PositionChip key={x} position={x} />)}
        <span className="text-[12px] text-muted">{p.team ?? "No team"}</span>
        <InjuryChip info={injuryInfoOf(p)} legacy={p.injury} />
        {extra}
      </div>
      {injuryInfoOf(p) ? <InjuryNews info={injuryInfoOf(p)} className="mt-1" />
        : p.injury_note && <p className="mt-0.5 text-[12px] text-muted">{p.injury_note}</p>}
    </div>
  );
}

/** Free agent or on waivers, with the time a claim runs. */
export function AvailabilityBadge({ a }: { a: NbaFmtAvailability }) {
  const waivers = a.state === "waivers";
  return (
    <div className="text-[13px]">
      <Badge tone={waivers ? "warn" : "good"} className="text-[12px]" title={a.reason || undefined}>
        {waivers ? <Clock className="size-3" aria-hidden /> : <Zap className="size-3" aria-hidden />}
        {waivers ? (a.active_from ? `Claim runs ${fmtTip(a.active_from)}` : "On waivers") : "Add now: free agent"}
      </Badge>
      <p className="mt-1 text-[12px] text-muted">
        {waivers ? "On waivers: only games after the claim runs count for you." : "His remaining games count for you from the moment you add him."}
      </p>
    </div>
  );
}

/** A small stat: label over a number (used in summary cards). */
export function Figure({ label, children, sub, className }: { label: string; children: ReactNode; sub?: ReactNode; className?: string }) {
  return (
    <div className={cn("min-w-0", className)}>
      <div className="text-[12px] text-muted">{label}</div>
      <div className="num text-2xl font-bold leading-tight">{children}</div>
      {sub && <div className="text-[11px] text-muted">{sub}</div>}
    </div>
  );
}

/** A card with no league saved yet for this kind of page (reuses the shared copy). */
export function Panel({ children, className }: { children: ReactNode; className?: string }) {
  return <Card className={className}>{children}</Card>;
}

/** One format page's data: the query (kept fresh like the lock-in pages) and a Refresh that bypasses the server's 2-minute cache. */
export function useFmtPage<T>(name: string, league: string | null, week: number, fn: (league: string, week: number, fresh: boolean) => Promise<T>, extra?: unknown, every = 120_000) {
  const qc = useQueryClient();
  const key = [name, league, week, extra ?? null];
  const q = useQuery({ queryKey: key, queryFn: () => fn(league!, week, false), enabled: !!league, staleTime: 60_000, refetchInterval: every, retry: false });
  const refresh = useMutation({ mutationFn: () => fn(league!, week, true), onSuccess: (data) => qc.setQueryData(key, data) });
  return { q, refresh };
}

/**
 * One radio option as a whole 44px row. The real input covers the row (invisible) so the tap target is the row, and the
 * visible dot is drawn beside the text; the ring shows when the input has keyboard focus.
 */
export function RadioRow({ name, value, checked, onChange, children, className }: {
  name: string; value: string; checked: boolean; onChange: () => void; children: ReactNode; className?: string;
}) {
  return (
    <label className={cn("relative flex min-h-11 cursor-pointer items-center gap-3 rounded-lg border px-3 py-2 has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-accent",
      checked ? "border-accent bg-accent-soft" : "border-line bg-surface", className)}>
      <input type="radio" name={name} value={value} checked={checked} onChange={onChange} className="absolute inset-0 size-full cursor-pointer opacity-0" />
      <span aria-hidden className="grid size-4 shrink-0 place-items-center rounded-full border border-line-strong bg-surface">{checked && <span className="size-2 rounded-full bg-accent-strong" />}</span>
      <span className="min-w-0 flex-1">{children}</span>
    </label>
  );
}
