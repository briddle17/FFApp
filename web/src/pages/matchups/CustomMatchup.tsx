import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeftRight, Sparkles, Trash2, X } from "lucide-react";
import { api } from "@/lib/api";
import { useApp } from "@/app/context";
import { useProjections } from "@/app/hooks";
import type { PlayerRow } from "@/lib/types";
import { pct, pts, range } from "@/lib/format";
import { Card, SectionTitle } from "@/components/ui/Card";
import { Button, IconButton } from "@/components/ui/Button";
import { EmptyState, ErrorState, TableSkeleton } from "@/components/ui/States";
import { PlayerPicker } from "@/components/PlayerPicker";
import { PlayerCell, PositionChip } from "@/components/player";
import { DistributionChart } from "@/components/charts";
import { SideDot, StatTile, WinProbabilityBar } from "@/components/stats";
import { cn } from "@/lib/cn";

function Side({ which, name, players, all, onAdd, onRemove, onClear, otherIds }: {
  which: "a" | "b"; name: string; players: PlayerRow[]; all: PlayerRow[];
  onAdd: (p: PlayerRow) => void; onRemove: (id: string) => void; onClear: () => void; otherIds: Set<string>;
}) {
  const total = players.reduce((s, p) => s + p.proj, 0);
  const exclude = useMemo(() => new Set([...otherIds, ...players.map((p) => p.player_id)]), [otherIds, players]);
  return (
    <Card className="min-w-0">
      <div className="mb-3 flex items-center gap-2">
        <SideDot side={which} />
        <h3 className="text-sm font-semibold">{name}</h3>
        <span className="num ml-auto text-[13px] text-muted">{players.length} players &middot; <span className="font-bold text-fg">{pts(total)}</span> pts</span>
        {players.length > 0 && <IconButton label={`Clear ${name}`} size="sm" onClick={onClear}><Trash2 className="size-4" aria-hidden /></IconButton>}
      </div>
      <PlayerPicker players={all} exclude={exclude} onPick={onAdd} label={`Search players for ${name}`} placeholder="Search and add players" />
      <ul className="mt-3 divide-y divide-line">
        {players.map((p) => (
          <li key={p.player_id} className="flex items-center gap-2 py-2">
            <div className="min-w-0 flex-1"><PlayerCell id={p.player_id} name={p.name} headshot={p.headshot} position={p.position} team={p.team} opp={p.opp} injury={p.injury} size={30} /></div>
            <PositionChip position={p.position} className="hidden sm:inline-flex" />
            <span className="num w-12 text-right text-[13px] font-semibold">{pts(p.proj)}</span>
            <IconButton label={`Remove ${p.name}`} size="sm" onClick={() => onRemove(p.player_id)}><X className="size-4" aria-hidden /></IconButton>
          </li>
        ))}
        {players.length === 0 && <li className="py-6 text-center text-[13px] text-subtle">No players yet. Search above to build this lineup.</li>}
      </ul>
    </Card>
  );
}

export function CustomMatchup() {
  const { sport, ctx, ctxKey, scoringLabel } = useApp();
  const proj = useProjections();
  const all = proj.data?.players ?? [];
  const [a, setA] = useState<PlayerRow[]>([]);
  const [b, setB] = useState<PlayerRow[]>([]);

  const idsA = useMemo(() => new Set(a.map((p) => p.player_id)), [a]);
  const idsB = useMemo(() => new Set(b.map((p) => p.player_id)), [b]);

  const sim = useQuery({
    queryKey: ["custom-matchup", ctxKey, a.map((p) => p.player_id), b.map((p) => p.player_id)],
    queryFn: () => api.customMatchup(sport.id, { a: a.map((p) => p.player_id), b: b.map((p) => p.player_id), ...ctx }),
    enabled: a.length > 0 && b.length > 0,
    staleTime: 5 * 60_000,
    retry: false,
  });

  function example() {
    // Alternate the top projected players by position so both sides are roughly even.
    const pick = (pos: string, n: number) => all.filter((p) => p.position === pos && p.proj > 0 && !p.injury).sort((x, y) => y.proj - x.proj).slice(0, n);
    const pool = [...pick("QB", 2), ...pick("RB", 4), ...pick("WR", 4), ...pick("TE", 2)];
    // Snake-draft the pool so totals are close.
    setA(pool.filter((_, i) => [0, 3, 4, 7, 8, 11].includes(i)));
    setB(pool.filter((_, i) => [1, 2, 5, 6, 9, 10].includes(i)));
  }

  if (proj.isLoading) return <TableSkeleton rows={6} />;
  if (proj.isError) return <ErrorState error={proj.error} onRetry={() => proj.refetch()} />;

  const r = sim.data;
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <p className="mr-auto text-[13px] text-muted">Build any two lineups with real projections ({scoringLabel} scoring) and simulate the head-to-head.</p>
        <Button size="sm" icon={<Sparkles className="size-3.5" aria-hidden />} onClick={example}>Try an example</Button>
        <Button size="sm" icon={<ArrowLeftRight className="size-3.5" aria-hidden />} disabled={!a.length && !b.length} onClick={() => { setA(b); setB(a); }}>Swap sides</Button>
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        <Side which="a" name="Lineup A" players={a} all={all} otherIds={idsB} onAdd={(p) => setA((x) => [...x, p])} onRemove={(id) => setA((x) => x.filter((p) => p.player_id !== id))} onClear={() => setA([])} />
        <Side which="b" name="Lineup B" players={b} all={all} otherIds={idsA} onAdd={(p) => setB((x) => [...x, p])} onRemove={(id) => setB((x) => x.filter((p) => p.player_id !== id))} onClear={() => setB([])} />
      </div>

      {(!a.length || !b.length) && (
        <EmptyState title="Add players to both sides">The simulation runs automatically as soon as each lineup has at least one player.</EmptyState>
      )}
      {sim.isError && <ErrorState error={sim.error} onRetry={() => sim.refetch()} title="Simulation failed" />}
      {a.length > 0 && b.length > 0 && sim.isLoading && <TableSkeleton rows={3} />}
      {r && (
        <Card className={cn("space-y-5", sim.isFetching && "opacity-70")}>
          <SectionTitle title="Simulation result" hint={`${pct(r.win_a)} for Lineup A across 20,000 simulated games`} />
          <WinProbabilityBar a={{ label: "Lineup A", win: r.win_a }} b={{ label: "Lineup B", win: 1 - r.win_a }} />
          <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
            <StatTile label="Lineup A mean" value={pts(r.mean_a)} sub={`${range(r.pct_a["10"], r.pct_a["90"])} (likely range)`} />
            <StatTile label="Lineup B mean" value={pts(r.mean_b)} sub={`${range(r.pct_b["10"], r.pct_b["90"])} (likely range)`} />
            <StatTile label="Projected margin" value={`${r.mean_a - r.mean_b >= 0 ? "+" : "−"}${Math.abs(r.mean_a - r.mean_b).toFixed(1)}`} sub="A minus B" tone={r.mean_a >= r.mean_b ? "good" : "bad"} />
            <StatTile label="Margin spread" value={`±${r.margin_sd.toFixed(1)}`} sub="1 standard deviation" />
          </div>
          <DistributionChart hist={r.hist} aLabel="Lineup A" bLabel="Lineup B" aMean={r.mean_a} bMean={r.mean_b} />
        </Card>
      )}
    </div>
  );
}
