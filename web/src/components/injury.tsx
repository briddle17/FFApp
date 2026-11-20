import { useEffect, useState } from "react";
import { AlertTriangle, Clock, Newspaper } from "lucide-react";
import { useInjuries, useInjury } from "@/app/injuries";
import { cn } from "@/lib/cn";
import { ago, bodyPartText, injuryTone, isStale, playsPct, playsReason, statusKey, type InjuryInfo } from "@/lib/injury";
import { Badge } from "@/components/ui/Card";

/** A clock that re-renders every `ms`, so "12 min ago" keeps counting while the page stays open. */
function useNow(ms = 30_000): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const h = setInterval(() => setNow(Date.now()), ms);
    return () => clearInterval(h);
  }, [ms]);
  return now;
}

/** Status in plain words ("Questionable", "Injured reserve"). Renders nothing for a practice-report-only player. */
export function InjuryChip({ info, className }: { info: InjuryInfo | null | undefined; className?: string }) {
  const label = statusKey(info);
  if (!info || !label) return null;
  const pct = playsPct(info);
  return (
    <Badge tone={injuryTone(label)} className={className} title={`Status: ${label}${info.source ? ` (${info.source})` : ""}`}>
      <AlertTriangle className="size-3" aria-hidden />
      {label}
      {pct !== null && <span className="num font-medium">{pct}%</span>}
    </Badge>
  );
}

/** "Status changed since you last looked" dot, with the words for screen readers. */
export function InjuryDot({ id, className }: { id: string | null | undefined; className?: string }) {
  const c = useInjuries().changed.get(id ?? "");
  if (!c) return null;
  const to = c.to || "healthy";
  return (
    <span
      className={cn("inline-block size-2 shrink-0 rounded-full bg-accent", className)}
      title={`Changed since you last looked: ${c.from || "healthy"} to ${to.toLowerCase()}`}
    >
      <span className="sr-only">Changed since you last looked: {c.from || "healthy"} to {to.toLowerCase()}</span>
    </span>
  );
}

/**
 * The injury lines under a player: what hurts and the practice report, the chance to play (with why, for Questionable
 * players) and the latest news in one line with how long ago. `compact` keeps it to two short lines for table rows.
 */
export function InjuryDetail({ info, compact, className }: { info: InjuryInfo | null | undefined; compact?: boolean; className?: string }) {
  const now = useNow();
  if (!info) return null;
  const pct = playsPct(info);
  const part = bodyPartText(info);
  const what = [part, info.detail].filter(Boolean).join(" · ");
  const news = info.news ? `${info.news}` : null;
  const when = ago(info.news_time, now);
  if (!what && !info.practice && pct === null && !news) return null;
  return (
    <div className={cn("min-w-0 text-[12px] leading-snug text-muted", className)}>
      {(what || info.practice) && (
        <div className="truncate">
          {what}
          {what && info.practice ? " · " : ""}
          {info.practice && <><span className="sr-only">Practice: </span>{info.practice}</>}
        </div>
      )}
      {pct !== null && (
        <div className={cn(compact ? "truncate" : "")} title={playsReason(info)}>
          <span className="font-semibold text-fg">Plays: <span className="num">{pct}%</span></span>
          {!compact && <span> · {playsReason(info)}</span>}
        </div>
      )}
      {news && (
        <div className="flex min-w-0 items-baseline gap-1" title={news}>
          <Newspaper className="size-3 shrink-0 translate-y-0.5" aria-hidden />
          <span className="truncate">{news}</span>
          {when && <span className="shrink-0 text-subtle">· {when}</span>}
        </div>
      )}
    </div>
  );
}

/** Chip + detail for a player id from the shared injury feed (rows in tables and cards). */
export function PlayerInjury({ id, compact = true, className }: { id: string | null | undefined; compact?: boolean; className?: string }) {
  const info = useInjury(id);
  if (!info) return null;
  return <InjuryDetail info={info} compact={compact} className={className} />;
}

/** "Injury news updated 12 min ago", amber once it is more than 30 minutes old. */
export function InjuryStamp({ updatedAt: given, className }: { updatedAt?: string | null; className?: string }) {
  const feed = useInjuries();
  const updatedAt = given === undefined ? feed.updatedAt : given;
  const now = useNow();
  if (given === undefined && !feed.ready) return null;
  const stale = isStale(updatedAt, now);
  const text = updatedAt ? `Injury news updated ${ago(updatedAt, now)}` : "Injury news not loaded yet";
  return (
    <span
      role="status"
      className={cn("inline-flex items-center gap-1.5 text-[12px]", stale ? "font-medium text-warn" : "text-muted", className)}
      title={stale ? "Injury news is more than 30 minutes old: check your league app before game time." : "Injury news is checked every few minutes, and every 4 minutes around kickoff."}
    >
      <Clock className="size-3.5" aria-hidden />{text}
    </span>
  );
}

/** The full injury block on a player's page: status, what and where, practice, chance to play and the latest news. */
export function InjuryPanel({ info, updatedAt, className }: { info: InjuryInfo; updatedAt?: string | null; className?: string }) {
  const now = useNow();
  const pct = playsPct(info);
  const part = bodyPartText(info);
  const label = statusKey(info);
  const rows: [string, string][] = [];
  if (part || info.detail) rows.push(["Injury", [part, info.detail].filter(Boolean).join(" · ")]);
  if (info.practice) rows.push(["Practice", info.practice]);
  if (info.return_date) rows.push(["Expected back", new Date(info.return_date).toLocaleDateString(undefined, { month: "short", day: "numeric" })]);
  return (
    <section aria-label="Injury news" className={cn("rounded-xl border border-line bg-surface p-4 shadow-card", className)}>
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="text-[13px] font-semibold uppercase tracking-wide text-muted">Injury news</h2>
        {label ? <InjuryChip info={info} /> : <Badge>Practice report only</Badge>}
        <InjuryStamp updatedAt={updatedAt} className="ml-auto" />
      </div>
      {pct !== null && (
        <p className="mt-2 text-[14px]"><span className="font-semibold">Plays: <span className="num">{pct}%</span></span> <span className="text-muted">{playsReason(info)}</span></p>
      )}
      {rows.length > 0 && (
        <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-[13px]">
          {rows.map(([k, v]) => <div key={k} className="contents"><dt className="text-muted">{k}</dt><dd>{v}</dd></div>)}
        </dl>
      )}
      {info.news && (
        <p className="mt-3 border-t border-line pt-3 text-[13px]">
          {info.news}
          <span className="block text-[12px] text-muted">{ago(info.news_time, now)}{info.news_time ? " · " : ""}Source: {info.source}</span>
        </p>
      )}
    </section>
  );
}
