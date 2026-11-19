import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { AlertTriangle, Link2, RotateCw, WifiOff } from "lucide-react";
import type { UseQueryResult } from "@tanstack/react-query";
import { ApiError } from "@/lib/api";
import { ago, useTick } from "@/lib/nba";
import { cn } from "@/lib/cn";
import { Button } from "@/components/ui/Button";
import { Card, Skeleton } from "@/components/ui/Card";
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

/**
 * One line under the page header: when the data last arrived, and a warning when a refresh failed so what is on
 * screen is older than it looks. Keeps showing the earlier data (never blanks the page on a failed refresh).
 */
export function DataStatus({ q, action }: { q: Pick<UseQueryResult<unknown>, "dataUpdatedAt" | "isError" | "isFetching" | "data" | "refetch">; action?: ReactNode }) {
  const now = useTick(30_000);
  if (!q.data) return null;
  const age = Math.max(0, now - q.dataUpdatedAt);
  const stale = q.isError || age > 10 * 60_000;
  return (
    <div className="mb-4 flex flex-wrap items-center gap-x-3 gap-y-2 text-[12px] text-muted" aria-live="polite">
      <span className={cn("num inline-flex items-center gap-1.5", stale && "font-semibold text-warn")}>
        {stale && <WifiOff className="size-3.5" aria-hidden />}
        {q.isFetching ? "Updating…" : `Updated ${ago(age)}`}
      </span>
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
