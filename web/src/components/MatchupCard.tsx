import { useState } from "react";
import { ChevronDown, Star } from "lucide-react";
import type { LeagueMatchup, MatchupSide } from "@/lib/types";
import { cn } from "@/lib/cn";
import { pct, pts, range } from "@/lib/format";
import { Badge } from "@/components/ui/Card";
import { DistributionChart } from "./charts";
import { LineupTable, fromLineup } from "./LineupTable";
import { SideDot, WinProbabilityBar } from "./stats";

function SideSummary({ side, which, align }: { side: MatchupSide; which: "a" | "b"; align: "left" | "right" }) {
  const lead = (side.win ?? 0) >= 0.5;
  return (
    <div className={cn("min-w-0", align === "right" && "text-right")}>
      <div className={cn("flex items-center gap-1.5", align === "right" && "justify-end")}>
        <SideDot side={which} />
        <span className="truncate text-sm font-semibold">{side.name}</span>
      </div>
      {side.owner && <div className="truncate text-[12px] text-subtle">{side.owner}</div>}
      <div className={cn("num mt-1.5 text-3xl font-bold leading-none tracking-tight", lead ? "text-fg" : "text-muted")}>{pts(side.proj)}</div>
      <div className="num mt-1 text-[12px] text-muted">{range(side.p10, side.p90)} <span className="text-subtle">(P10&ndash;P90)</span></div>
    </div>
  );
}

export function MatchupCard({ m, defaultOpen = false }: { m: LeagueMatchup; defaultOpen?: boolean }) {
  const [open, setOpen] = useState(defaultOpen);
  const id = `mu-${m.a.team_id}-${m.b.team_id}`;
  return (
    <article
      className={cn(
        "rounded-xl border bg-surface shadow-card",
        m.is_mine ? "border-accent/60 ring-1 ring-accent/30" : "border-line",
      )}
    >
      <div className="p-4 sm:p-5">
        {m.is_mine && (
          <div className="mb-3 flex items-center gap-1.5">
            <Badge tone="accent"><Star className="size-3" aria-hidden />My matchup</Badge>
          </div>
        )}
        <div className="grid grid-cols-[1fr_auto_1fr] items-start gap-3 sm:gap-6">
          <SideSummary side={m.a} which="a" align="left" />
          <div className="pt-6 text-[11px] font-bold uppercase tracking-widest text-subtle">vs</div>
          <SideSummary side={m.b} which="b" align="right" />
        </div>
        <WinProbabilityBar className="mt-4" a={{ label: m.a.name, win: m.a.win }} b={{ label: m.b.name, win: m.b.win }} />
      </div>
      <button
        type="button"
        aria-expanded={open}
        aria-controls={id}
        onClick={() => setOpen((o) => !o)}
        className="flex w-full cursor-pointer items-center justify-center gap-1.5 border-t border-line py-2.5 text-[13px] font-medium text-muted transition hover:bg-surface-2 hover:text-fg"
      >
        {open ? "Hide lineups & distribution" : "Show lineups & distribution"}
        <ChevronDown className={cn("size-4 transition", open && "rotate-180")} aria-hidden />
      </button>
      {open && (
        <div id={id} className="space-y-5 border-t border-line p-4 sm:p-5">
          <div className="grid gap-4 xl:grid-cols-2">
            {([["a", m.a], ["b", m.b]] as const).map(([w, side]) => (
              <div key={w} className="min-w-0">
                <div className="mb-2 flex items-center gap-1.5 text-[13px] font-semibold"><SideDot side={w} />{side.name}<span className="num ml-auto text-muted">{pts(side.proj)} pts &middot; {pct(side.win)}</span></div>
                <LineupTable compact rows={side.lineup.map(fromLineup)} />
              </div>
            ))}
          </div>
          <div>
            <div className="mb-1 flex flex-wrap items-center gap-x-4 gap-y-1 text-[13px]">
              <span className="font-semibold">Simulated score distribution</span>
              <span className="flex items-center gap-1.5 text-muted"><SideDot side="a" />{m.a.name}</span>
              <span className="flex items-center gap-1.5 text-muted"><SideDot side="b" />{m.b.name}</span>
              <span className="num text-[12px] text-subtle sm:ml-auto">margin &sigma; {m.margin_sd.toFixed(1)} pts</span>
            </div>
            <DistributionChart hist={m.hist} aLabel={m.a.name} bLabel={m.b.name} aMean={m.a.proj} bMean={m.b.proj} />
          </div>
        </div>
      )}
    </article>
  );
}
