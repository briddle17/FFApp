import type { ReactNode } from "react";
import { AlertTriangle, Lock, MoveRight } from "lucide-react";
import { useApp } from "@/app/context";
import type { LineupRow, OptLineupRow } from "@/lib/types";
import { cn } from "@/lib/cn";
import { DASH, pts, range } from "@/lib/format";
import { Badge } from "@/components/ui/Card";
import { useIsPhone } from "@/lib/useMedia";
import { PlayerCell, RangeBar, readable } from "./player";

/** Normalised lineup slot used by every lineup view. */
export interface SlotRow {
  slot: string;
  id?: string | null;
  name: string;
  position: string | null;
  team: string | null;
  opp: string | null;
  proj: number | null;
  actual: number | null;
  p10: number | null;
  p90: number | null;
  injury: string | null;
  locked?: boolean;
  change?: string | null;
  unmatched?: boolean;
}

export const fromLineup = (r: LineupRow): SlotRow => ({
  slot: r.slot, id: r.player_id, name: r.name, position: r.position, team: r.team, opp: r.opp, proj: r.proj,
  actual: r.actual, p10: r.p10, p90: r.p90, injury: r.injury, locked: r.locked, unmatched: r.matched === false,
});

export const fromOpt = (r: OptLineupRow, ids?: Map<string, string>): SlotRow => ({
  slot: r.slot, id: ids?.get(r.name) ?? null, name: r.name, position: r.pos, team: r.team, opp: r.opp, proj: r.proj,
  actual: r.actual, p10: r.p10, p90: r.p90, injury: r.injury, locked: r.actual !== null, change: r.change,
});

const isEmpty = (r: SlotRow) => r.name === "(empty)" || r.proj === null;

export function SlotBadge({ slot }: { slot: string }) {
  const { color, sport } = useApp();
  const c = sport.positions.includes(slot) ? color(slot) : undefined;
  return (
    <span
      className={cn("inline-flex h-6 min-w-[44px] items-center justify-center rounded-md px-1.5 text-[11px] font-bold tracking-wide", !c && "bg-surface-3 text-muted")}
      style={c ? { color: readable(c), background: `color-mix(in srgb, ${c} 16%, transparent)` } : undefined}
    >
      {slot === "SUPERFLEX" ? "SFLEX" : slot}
    </span>
  );
}

export function LineupTable({ rows, compact, scaleMax, className }: {
  rows: SlotRow[]; compact?: boolean; scaleMax?: number; className?: string;
}) {
  const max = scaleMax ?? Math.max(10, ...rows.map((r) => r.p90 ?? 0)) * 1.05;
  const total = rows.reduce((s, r) => s + (r.proj ?? 0), 0);
  const hasActual = rows.some((r) => r.actual !== null);
  const minW = compact ? 400 : 640;
  if (useIsPhone()) {
    // Phones: one card row per slot (slot + projection on top, the player under it) instead of a table that clips.
    return (
      <div className={cn("overflow-hidden rounded-xl border border-line bg-surface", className)}>
        <ul aria-label="Lineup" className="divide-y divide-line">
          {rows.map((r, i) => {
            const empty = isEmpty(r);
            const incoming = r.change === "IN";
            return (
              <li key={`${r.slot}-${i}`} className={cn("p-3", empty && "bg-bad-soft", incoming && "bg-good-soft")}>
                <div className="flex items-center gap-2">
                  <SlotBadge slot={r.slot} />
                  {incoming && <Badge tone="good">IN</Badge>}
                  {r.unmatched && <Badge tone="warn" title="Could not match this player to a projection">unmatched</Badge>}
                  <span className="ml-auto flex items-baseline gap-2">
                    {r.actual !== null && <span className="num inline-flex items-center gap-1 text-[13px] font-semibold text-accent"><Lock className="size-3" aria-label="Final" />{pts(r.actual)}</span>}
                    <span className="num text-[15px] font-bold">{empty ? DASH : pts(r.proj)}</span>
                    {!empty && <span className="num text-[11px] text-muted">{range(r.p10, r.p90)}</span>}
                  </span>
                </div>
                <div className="mt-2">
                  {empty ? (
                    <div className="flex items-center gap-2 text-bad"><AlertTriangle className="size-4 shrink-0" aria-hidden /><span className="font-medium">Empty slot</span><span className="text-[12px] text-muted">no eligible player</span></div>
                  ) : (
                    <PlayerCell id={r.id} name={r.name} position={r.position} team={r.team} opp={r.opp} injury={r.injury} size={compact ? 30 : 34} injuryDetail={!compact} />
                  )}
                </div>
              </li>
            );
          })}
        </ul>
        <div className="flex items-center justify-between border-t border-line-strong bg-surface-2 px-3 py-2.5 text-[11px] font-semibold uppercase tracking-wide text-muted">
          <span>Total of all slots</span><span className="num text-[14px] normal-case tracking-normal text-fg">{pts(total)}</span>
        </div>
      </div>
    );
  }
  return (
    <div tabIndex={0} role="region" aria-label="Lineup, scrolls sideways" className={cn("overflow-x-auto rounded-xl border border-line bg-surface", className)}>
      <table className="w-full border-collapse text-[13px]" style={{ minWidth: minW }}>
        <thead>
          <tr className="border-b border-line bg-surface-2 text-[11px] font-semibold uppercase tracking-wide text-muted">
            <th className="h-9 w-[60px] pl-3 text-left">Slot</th>
            <th className="text-left">Player</th>
            <th className="w-[64px] pr-3 text-right">Proj</th>
            {!compact && <th className="hidden w-[190px] px-3 text-left md:table-cell">Likely range</th>}
            {compact && <th className="w-[84px] pr-3 text-right">Range</th>}
            {hasActual && <th className="w-[64px] pr-3 text-right">Actual</th>}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => {
            const empty = isEmpty(r);
            const incoming = r.change === "IN";
            return (
              <tr
                key={`${r.slot}-${i}`}
                className={cn("border-b border-line last:border-0", empty && "bg-bad-soft", incoming && "bg-good-soft")}
                style={{ height: compact ? 52 : 56 }}
              >
                <td className="pl-3"><SlotBadge slot={r.slot} /></td>
                <td className="max-w-0 py-1 pr-2">
                  {empty ? (
                    <div className="flex items-center gap-2 text-bad">
                      <AlertTriangle className="size-4 shrink-0" aria-hidden />
                      <span className="font-medium">Empty slot</span>
                      <span className="hidden text-[12px] text-muted sm:inline">no eligible player assigned</span>
                    </div>
                  ) : (
                    <div className="flex items-center gap-2">
                      <PlayerCell id={r.id} name={r.name} position={r.position} team={r.team} opp={r.opp} injury={r.injury} size={compact ? 30 : 34} injuryDetail={!compact} />
                      {incoming && <Badge tone="good" className="shrink-0">IN</Badge>}
                      {r.unmatched && <Badge tone="warn" className="shrink-0" title="Could not match this player to a projection">unmatched</Badge>}
                    </div>
                  )}
                </td>
                <td className="num pr-3 text-right font-semibold">{empty ? DASH : pts(r.proj)}</td>
                {!compact && (
                  <td className="hidden px-3 md:table-cell">
                    {empty ? null : <RangeBar p10={r.p10} p90={r.p90} proj={r.proj} actual={r.actual} max={max} position={r.position} labels />}
                  </td>
                )}
                {compact && <td className="num pr-3 text-right text-[12px] text-muted">{empty ? DASH : range(r.p10, r.p90)}</td>}
                {hasActual && (
                  <td className="num pr-3 text-right">
                    {r.actual !== null ? (
                      <span className="inline-flex items-center justify-end gap-1 font-semibold text-accent">
                        <Lock className="size-3" aria-label="Final" />{pts(r.actual)}
                      </span>
                    ) : <span className="text-subtle">{DASH}</span>}
                  </td>
                )}
              </tr>
            );
          })}
        </tbody>
        <tfoot>
          <tr className="border-t border-line-strong bg-surface-2 font-semibold">
            <td className="h-10 pl-3 text-[11px] uppercase tracking-wide text-muted" colSpan={2}>Sum of slots<span className="num ml-2 text-[13px] normal-case tracking-normal text-fg md:hidden">{pts(total)}</span></td>
            <td className="num pr-3 text-right">{pts(total)}</td>
            <td colSpan={(compact ? 1 : 1) + (hasActual ? 1 : 0)} className={cn(!compact && "hidden md:table-cell")} />
          </tr>
        </tfoot>
      </table>
    </div>
  );
}

/** "IN <-> OUT" recommended move card. `action` renders under it (e.g. a link to compare the two). */
export function MoveCard({ incoming, outgoing, action }: {
  incoming: { id: string; name: string; position: string; team: string | null; opp: string | null; proj: number; injury: string; headshot?: string | null } | null;
  outgoing: { id: string; name: string; position: string; team: string | null; opp: string | null; proj: number; injury: string } | null;
  action?: ReactNode;
}) {
  const delta = incoming && outgoing ? incoming.proj - outgoing.proj : null;
  return (
    <div className="rounded-xl border border-line bg-surface p-3.5 shadow-card sm:p-4">
      <div className="grid items-center gap-3 sm:grid-cols-[1fr_auto_1fr]">
        <div className="rounded-lg border border-good/40 bg-good-soft p-3">
          <div className="mb-2 text-[11px] font-bold uppercase tracking-wider text-good">Start</div>
          {incoming && <PlayerCell id={incoming.id} name={incoming.name} position={incoming.position} team={incoming.team} opp={incoming.opp} injury={incoming.injury} injuryDetail />}
          {incoming && <div className="num mt-2 text-lg font-bold">{pts(incoming.proj)} <span className="text-xs font-medium text-muted">proj</span></div>}
        </div>
        <div className="flex flex-col items-center gap-1 text-muted">
          <MoveRight className="hidden size-5 sm:block" aria-hidden />
          <span className="rotate-90 sm:hidden"><MoveRight className="size-5" aria-hidden /></span>
          {delta !== null && (
            <span className={cn("num text-[12px] font-bold", delta >= 0 ? "text-good" : "text-warn")}>{delta >= 0 ? "+" : "−"}{Math.abs(delta).toFixed(1)}</span>
          )}
        </div>
        <div className="rounded-lg border border-bad/40 bg-bad-soft p-3">
          <div className="mb-2 text-[11px] font-bold uppercase tracking-wider text-bad">Sit</div>
          {outgoing ? (
            <>
              <PlayerCell id={outgoing.id} name={outgoing.name} position={outgoing.position} team={outgoing.team} opp={outgoing.opp} injury={outgoing.injury} injuryDetail />
              <div className="num mt-2 text-lg font-bold">{pts(outgoing.proj)} <span className="text-xs font-medium text-muted">proj</span></div>
            </>
          ) : <div className="text-sm text-muted">Empty slot</div>}
        </div>
      </div>
      {action && <div className="mt-2.5 flex justify-end">{action}</div>}
    </div>
  );
}
