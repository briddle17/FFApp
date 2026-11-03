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
        !lined && "border border-dashed border-line-strong opacity-70",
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
