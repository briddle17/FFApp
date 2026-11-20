import type { ReactNode } from "react";
import type { Tier } from "@/lib/types";
import { cn } from "@/lib/cn";

/** Tier 1 (well above the position's starter level that week) to 5 (well below, or a bye). */
const TIER_BG: Record<Tier, string> = {
  1: "color-mix(in srgb, var(--good) 34%, transparent)",
  2: "color-mix(in srgb, var(--good) 16%, transparent)",
  3: "var(--surface-3)",
  4: "color-mix(in srgb, var(--bad) 16%, transparent)",
  5: "color-mix(in srgb, var(--bad) 30%, transparent)",
};

/** One week's cell in a heat grid. Unlined weeks (no Vegas line yet) are drawn lighter with a dashed edge. */
export function HeatCell({ tier, lined = true, highlight, title, children, className }: {
  tier: Tier; lined?: boolean; highlight?: boolean; title?: string; children: ReactNode; className?: string;
}) {
  return (
    <div
      title={title}
      className={cn(
        "num flex min-h-10 flex-col items-center justify-center rounded-md px-1.5 py-1 text-center text-[13px] leading-tight",
        !lined && "border border-dashed border-line-strong",
        highlight && "ring-2 ring-accent",
        className,
      )}
      style={{ background: TIER_BG[tier] }}
    >
      {children}
    </div>
  );
}

/** Legend for HeatCell shading. */
export function HeatLegend({ unlined }: { unlined?: boolean }) {
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[12px] text-muted">
      <span className="inline-flex items-center gap-1.5"><span className="size-3 rounded-sm" style={{ background: TIER_BG[1] }} />well above a starter</span>
      <span className="inline-flex items-center gap-1.5"><span className="size-3 rounded-sm" style={{ background: TIER_BG[3] }} />about a starter</span>
      <span className="inline-flex items-center gap-1.5"><span className="size-3 rounded-sm" style={{ background: TIER_BG[5] }} />well below / bye</span>
      {unlined && <span className="inline-flex items-center gap-1.5"><span className="size-3 rounded-sm border border-dashed border-line-strong opacity-70" />no Vegas line yet</span>}
    </div>
  );
}

/** Phone version of a heat grid: one card per player, a week label over each shaded cell. */
export function HeatCards({ weeks, rows, label, totalLabel = "Total" }: {
  weeks: { key: string; label: string; sub?: string }[];
  rows: { key: string; title: ReactNode; total: ReactNode; cells: ReactNode[]; muted?: boolean }[];
  label: string;
  totalLabel?: string;
}) {
  const cols = Math.min(Math.max(weeks.length, 1), 4);
  return (
    <ul className="space-y-2" aria-label={label}>
      {rows.map((r) => (
        <li key={r.key} className="rounded-xl border border-line bg-surface p-3 shadow-card">
          <div className="flex items-center justify-between gap-2">
            <div className={cn("min-w-0 flex-1", r.muted && "text-muted")}>{r.title}</div>
            <div className="shrink-0 text-right"><div className="text-[11px] text-muted">{totalLabel}</div><div className="num text-[15px] font-bold">{r.total}</div></div>
          </div>
          <div className="mt-2.5 grid gap-1.5" style={{ gridTemplateColumns: `repeat(${cols}, minmax(0, 1fr))` }}>
            {weeks.map((w, i) => (
              <div key={w.key} className="min-w-0">
                <div className="mb-0.5 text-center text-[11px] font-medium text-muted">{w.label}{w.sub ? ` · ${w.sub}` : ""}</div>
                {r.cells[i] ?? <div className="min-h-10" />}
              </div>
            ))}
          </div>
        </li>
      ))}
    </ul>
  );
}
