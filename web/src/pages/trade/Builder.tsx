import { useMemo } from "react";
import { Check } from "lucide-react";
import type { RosterValueRow } from "@/lib/types";
import { DASH, int, plural, pts } from "@/lib/format";
import { cn } from "@/lib/cn";
import { Badge, Card } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { InjuryTag, PositionChip } from "@/components/player";

const byValue = (a: RosterValueRow, b: RosterValueRow) => (b.value ?? -Infinity) - (a.value ?? -Infinity);

function Stat({ label, value, title }: { label: string; value: string; title: string }) {
  return (
    <div className="w-[46px] shrink-0 text-right leading-tight sm:w-[54px]" title={title}>
      <div className="num text-[13px] font-semibold">{value}</div>
      <div className="text-[10px] uppercase tracking-wide text-subtle">{label}</div>
    </div>
  );
}

function PlayerRow({ p, selected, onToggle }: { p: RosterValueRow; selected: boolean; onToggle: () => void }) {
  return (
    <button
      type="button" role="checkbox" aria-checked={selected} onClick={onToggle}
      className={cn(
        "flex w-full cursor-pointer items-center gap-2 border-b border-line px-3 py-2 text-left transition last:border-b-0",
        selected ? "bg-accent-soft" : "hover:bg-surface-2",
      )}
    >
      <span className={cn("grid size-5 shrink-0 place-items-center rounded border", selected ? "border-accent-strong bg-accent-strong text-white" : "border-line-strong")}>
        {selected && <Check className="size-3.5" aria-hidden />}
      </span>
      <PositionChip position={p.position} className="shrink-0" />
      <div className="min-w-0 flex-1 leading-tight">
        <div className="flex min-w-0 items-center gap-1.5">
          <span className="truncate text-[13px] font-semibold">{p.name}</span>
          <InjuryTag status={p.injury} className="shrink-0" />
        </div>
        <div className="mt-0.5 truncate text-[11px] text-muted">
          {p.team ?? "FA"}{p.slot === "BENCH" ? " · bench" : p.slot ? ` · ${p.slot}` : ""}
        </div>
      </div>
      <Stat label="Value" value={pts(p.value)} title="Our value: projected rest-of-season points over the starter line" />
      <Stat label="Mkt" value={p.market === null ? DASH : int(p.market)} title="Market value: FantasyCalc trade value (about 0 to 11000)" />
      <Stat label="ROS" value={pts(p.ros_pts)} title="Projected rest-of-season fantasy points" />
    </button>
  );
}

export function RosterColumn({ title, subtitle, players, selected, onToggle, tone }: {
  title: string; subtitle: string; players: RosterValueRow[]; selected: Set<string>; onToggle: (id: string) => void; tone: "a" | "b";
}) {
  const rows = useMemo(() => [...players].sort(byValue), [players]);
  return (
    <Card padded={false} className="flex min-w-0 flex-col overflow-hidden">
      <div className="flex items-center justify-between gap-2 border-b border-line px-3 py-2.5">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <span className="size-2.5 shrink-0 rounded-full" style={{ background: tone === "a" ? "var(--side-a)" : "var(--side-b)" }} />
            <h3 className="truncate text-[14px] font-semibold">{title}</h3>
          </div>
          <p className="truncate text-[12px] text-muted">{subtitle}</p>
        </div>
        {selected.size > 0 && <Badge tone="accent">{selected.size} selected</Badge>}
      </div>
      <div className="max-h-[26rem] overflow-y-auto" role="group" aria-label={title}>
        {rows.length === 0 && <div className="p-4 text-center text-[13px] text-muted">No players on this roster.</div>}
        {rows.map((p) => <PlayerRow key={p.platform_id} p={p} selected={selected.has(p.platform_id)} onToggle={() => onToggle(p.platform_id)} />)}
      </div>
    </Card>
  );
}

const sum = (rows: RosterValueRow[], k: "value" | "market") => rows.reduce((s, r) => s + (r[k] ?? 0), 0);

/** Running totals for both sides of the proposed deal. Value and market are different units, so they are never combined. */
export function SummaryBar({ give, get, onClear }: { give: RosterValueRow[]; get: RosterValueRow[]; onClear: () => void }) {
  const Side = ({ label, rows, tone }: { label: string; rows: RosterValueRow[]; tone: "a" | "b" }) => (
    <div className="min-w-0 flex-1">
      <div className="flex items-center gap-1.5 text-[12px] font-medium uppercase tracking-wide text-muted">
        <span className="size-2 rounded-full" style={{ background: tone === "a" ? "var(--side-a)" : "var(--side-b)" }} />
        {label} <span className="normal-case tracking-normal text-subtle">· {plural(rows.length, "player")}</span>
      </div>
      <div className="num mt-0.5 text-[13px]">
        <span className="font-semibold">{pts(sum(rows, "value"))}</span> <span className="text-subtle">value</span>
        <span className="mx-1.5 text-line-strong">|</span>
        <span className="font-semibold">{int(sum(rows, "market"))}</span> <span className="text-subtle">market</span>
      </div>
    </div>
  );
  return (
    <Card className="flex flex-wrap items-center gap-x-6 gap-y-3 !p-3 sm:!p-4" aria-live="polite">
      <Side label="You give" rows={give} tone="a" />
      <Side label="You get" rows={get} tone="b" />
      <Button size="sm" variant="ghost" disabled={give.length + get.length === 0} onClick={onClear}>Clear</Button>
    </Card>
  );
}
