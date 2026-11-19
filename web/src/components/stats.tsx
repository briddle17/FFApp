import type { ReactNode } from "react";
import { ArrowDown, ArrowUp } from "lucide-react";
import { cn } from "@/lib/cn";
import { pct } from "@/lib/format";
import { Card } from "@/components/ui/Card";

export function StatTile({ label, value, sub, delta, tone, icon, className }: {
  label: string; value: ReactNode; sub?: ReactNode; delta?: { text: string; direction: "up" | "down" | "flat" };
  tone?: "good" | "bad" | "accent"; icon?: ReactNode; className?: string;
}) {
  return (
    <Card padded={false} className={cn("flex min-w-0 flex-col gap-1 p-3 sm:p-5", className)}>
      <div className="flex items-center justify-between gap-2 text-[12px] font-medium uppercase tracking-wide text-muted">
        <span>{label}</span>
        {icon}
      </div>
      <div className={cn("num min-w-0 text-[28px] font-bold leading-tight tracking-tight [overflow-wrap:anywhere] sm:text-3xl", tone === "good" && "text-good", tone === "bad" && "text-bad", tone === "accent" && "text-accent")}>
        {value}
      </div>
      <div className="flex min-h-5 flex-wrap items-center gap-x-2 text-[12px] text-muted">
        {delta && (
          <span className={cn("num inline-flex items-center gap-0.5 font-semibold", delta.direction === "up" && "text-good", delta.direction === "down" && "text-bad")}>
            {delta.direction === "up" && <ArrowUp className="size-3" aria-hidden />}
            {delta.direction === "down" && <ArrowDown className="size-3" aria-hidden />}
            {delta.text}
          </span>
        )}
        {sub}
      </div>
    </Card>
  );
}

/** Two-sided win probability bar. The favourite's percent is emphasised. */
export function WinProbabilityBar({ a, b, size = "md", className, fmt = pct }: {
  a: { label: string; win: number | null }; b: { label: string; win: number | null }; size?: "sm" | "md"; className?: string;
  /** How a probability prints (basketball passes one that never shows 100% or 0%). */
  fmt?: (n: number | null) => string;
}) {
  const wa = a.win ?? 0.5;
  const wb = b.win ?? 1 - wa;
  const total = wa + wb || 1;
  const pa = (wa / total) * 100;
  const aLeads = wa >= wb;
  const h = size === "sm" ? "h-2" : "h-3";
  return (
    <div className={className} role="img" aria-label={`${a.label} ${fmt(wa)} chance to win, ${b.label} ${fmt(wb)}`}>
      <div className="mb-1.5 flex items-baseline justify-between gap-3 text-[13px]">
        <span className="flex min-w-0 items-baseline gap-1.5">
          <span className={cn("num text-lg font-bold leading-none", aLeads ? "text-fg" : "text-muted")} style={aLeads ? { color: "var(--side-a)" } : undefined}>{fmt(wa)}</span>
        </span>
        <span className="flex min-w-0 items-baseline gap-1.5">
          <span className={cn("num text-lg font-bold leading-none", !aLeads ? "text-fg" : "text-muted")} style={!aLeads ? { color: "var(--side-b)" } : undefined}>{fmt(wb)}</span>
        </span>
      </div>
      <div className={cn("flex w-full overflow-hidden rounded-full bg-surface-3", h)}>
        <div className="transition-all duration-500" style={{ width: `${pa}%`, background: "var(--side-a)", opacity: aLeads ? 1 : 0.55 }} />
        <div className="w-[2px] bg-surface" />
        <div className="flex-1 transition-all duration-500" style={{ background: "var(--side-b)", opacity: aLeads ? 0.55 : 1 }} />
      </div>
    </div>
  );
}

/** Small legend dot used with the A / B colours. */
export function SideDot({ side, className }: { side: "a" | "b"; className?: string }) {
  return <span className={cn("inline-block size-2.5 shrink-0 rounded-full", className)} style={{ background: side === "a" ? "var(--side-a)" : "var(--side-b)" }} />;
}
