import { useMemo, useState } from "react";
import { ArrowDownRight, ChevronDown, Flame, RotateCw, UserPlus } from "lucide-react";
import { api } from "@/lib/api";
import { useApp } from "@/app/context";
import type { NbaBBCandidate, NbaBBWaiversResponse } from "@/lib/types";
import { EM, d1, int, p1, tidyNum, useNbaLeague } from "@/lib/nba";
import { cn } from "@/lib/cn";
import { useTitle } from "@/lib/useTitle";
import { Badge, Card } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { ToggleChip } from "@/components/ui/Form";
import { EmptyState } from "@/components/ui/States";
import { PageHeader } from "@/components/ui/PageHeader";
import { BlockSkeleton, DataStatus, NbaError, NbaNoLeague, UnmatchedNotice } from "@/components/nba";
import { AvailabilityBadge, Figure, FmtDataNotes, FormatBadge, PlayerLine, WhatIfNote, useFmtPage } from "@/components/nbaformat";

// Best ball waivers: free agents ranked by how much they raise the roster's expected best-lineup total
// (this week plus the next four). No lineup to set and no locks, so the only question is "does he make my best lineup better".

const POSITIONS = ["PG", "SG", "SF", "PF", "C"];

function Delta({ value, unit = "pts" }: { value: number; unit?: string }) {
  return (
    <span className={cn("num font-semibold", value > 0.04 ? "text-good" : value < -0.04 ? "text-bad" : "text-muted")}>
      <span className="sr-only">{value > 0.04 ? "up " : value < -0.04 ? "down " : ""}points </span>{d1(value)} {unit}
    </span>
  );
}

function Drops({ c }: { c: NbaBBCandidate }) {
  if (c.drops.length === 0) return <p className="text-[13px] text-muted">No drop needed: you have an open roster spot.</p>;
  return (
    <ol className="space-y-2" aria-label={`Who to drop for ${c.player.name}`}>
      {c.drops.map((dr, i) => (
        <li key={dr.player?.id ?? `open-${i}`} className="rounded-lg border border-line bg-surface-2 p-3">
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <span className="text-[12px] font-semibold text-muted">Option {i + 1}</span>
            <span className="text-sm font-semibold">{dr.player ? dr.player.name : "Open roster spot"}</span>
            {dr.player?.team && <span className="text-[12px] text-muted">{dr.player.team}</span>}
            <span className="num ml-auto text-[12px] text-muted">Net <Delta value={dr.combined_points} /> over about 5 weeks</span>
          </div>
          <p className="num mt-1 text-[12px] text-muted">This week <Delta value={dr.this_week.d_exp_points} unit="" />, next four weeks <Delta value={dr.ros_points} unit="" /></p>
          <p className="mt-1.5 text-[13px] leading-relaxed">{tidyNum(dr.reason)}</p>
        </li>
      ))}
    </ol>
  );
}

function CandidateCard({ c, rank, open, onToggle }: { c: NbaBBCandidate; rank: number; open: boolean; onToggle: () => void }) {
  const id = `bdrops-${c.player.id}`;
  const dr = c.drops[0];
  return (
    <Card padded={false} className="p-4" data-testid="bb-candidate">
      <div className="flex items-start gap-3">
        <span className="num mt-1 grid size-8 shrink-0 place-items-center rounded-full bg-accent-soft text-[13px] font-bold text-accent" aria-label={`Rank ${rank}`}>{rank}</span>
        <div className="min-w-0 flex-1"><PlayerLine p={c.player} /></div>
      </div>
      <div className="mt-2"><AvailabilityBadge a={c.availability} /></div>
      <dl className="mt-3 grid grid-cols-2 gap-x-4 gap-y-3 border-t border-line pt-3">
        <div><dt className="text-[11px] text-muted">Games left this week</dt><dd className="num text-[15px] font-semibold">{int(c.games_left)}</dd></div>
        <div>
          <dt className="text-[11px] text-muted">Points a game</dt>
          <dd className="num text-[15px] font-semibold">{p1(c.proj_per_game)}</dd>
        </div>
        <div>
          <dt className="text-[11px] text-muted">Net points, this week and the next four</dt>
          <dd className="text-[15px]"><Delta value={c.value_points} /></dd>
          <dd className="text-[11px] text-muted">{dr?.player ? `after dropping ${dr.player.name}` : "open roster spot"}</dd>
        </div>
        <div>
          <dt className="text-[11px] text-muted">Added with nobody dropped</dt>
          <dd className="text-[15px]"><Delta value={c.add_alone.this_week} unit="" /> <span className="text-[11px] text-muted">this week</span></dd>
          <dd className="text-[15px]"><Delta value={c.add_alone.ros} unit="" /> <span className="text-[11px] text-muted">next four weeks</span></dd>
        </div>
        <div>
          <dt className="text-[11px] text-muted">Trending</dt>
          <dd className="num text-[15px] font-semibold">{c.trending_adds ? <span className="inline-flex items-center gap-1"><Flame className="size-3.5 text-warn" aria-hidden />{int(c.trending_adds)}<span className="text-[11px] font-normal text-muted"> adds today</span></span> : EM}</dd>
        </div>
      </dl>
      <div className="mt-2 border-t border-line pt-2">
        <button
          type="button" aria-expanded={open} aria-controls={id} onClick={onToggle}
          className="inline-flex min-h-11 cursor-pointer items-center gap-1.5 whitespace-nowrap rounded-lg px-1 text-[13px] font-medium text-accent hover:underline lg:min-h-8"
        >
          <ArrowDownRight className="size-4" aria-hidden />
          {open ? "Hide drop options" : `Who to drop (${c.drops.length || "none needed"})`}
          <ChevronDown className={cn("size-4", open && "rotate-180")} aria-hidden />
        </button>
        <div id={id} hidden={!open} className="mt-2">{open && <Drops c={c} />}</div>
      </div>
    </Card>
  );
}

export default function BestBallWaivers() {
  useTitle("Waiver Wire");
  const { week } = useApp();
  const league = useNbaLeague();
  const [pos, setPos] = useState("All");
  const [open, setOpen] = useState<Set<string>>(new Set());
  const { q, refresh } = useFmtPage<NbaBBWaiversResponse>("bb-waivers", league, week, api.bbWaivers, null, 180_000);
  const d = q.data;
  const rows = useMemo(() => (d?.candidates ?? []).filter((c) => pos === "All" || c.player.positions.includes(pos)), [d, pos]);
  const toggle = (id: string) => setOpen((cur) => { const n = new Set(cur); if (n.has(id)) n.delete(id); else n.add(id); return n; });

  const header = (
    <PageHeader
      icon={<UserPlus className="size-5" aria-hidden />}
      title="Waiver Wire"
      description="Free agents worth adding to your best lineup, with who to drop."
      meta={d ? <><Badge tone="accent">{d.league}</Badge><Badge>{d.season} &middot; Week {d.week}</Badge><FormatBadge format={d.format} /></> : undefined}
      actions={league ? <Button size="sm" icon={<RotateCw className="size-3.5" aria-hidden />} disabled={q.isFetching || refresh.isPending} onClick={() => refresh.mutate()}>Refresh</Button> : undefined}
    />
  );
  if (!league) return <div className="fade-in">{header}<NbaNoLeague what="The waiver wire" /></div>;

  return (
    <div className="fade-in">
      {header}
      {q.isLoading && <BlockSkeleton label="Loading the waiver wire" heights={[110, 320, 320]} />}
      {q.isError && !d && <NbaError title="Couldn't build the waiver list" error={q.error} onRetry={() => void q.refetch()} />}
      {refresh.isError && <p className="mb-3 text-[13px] text-bad" role="alert">Couldn't refresh the waiver list. Try again in a minute.</p>}
      {d && (
        <>
          <DataStatus q={q} />
          <WhatIfNote d={d} expected="bestball" ran="best ball" />
          <UnmatchedNotice unmatched={d.unmatched} scope="both" className="mb-4" />
          <Card className="mb-5">
            <div className="grid gap-4 sm:grid-cols-2">
              <Figure label="Projected best-lineup total this week">{p1(d.baseline.exp_points)}</Figure>
              <Figure label="Free agents looked at">{int(d.considered)} <span className="text-sm font-normal text-muted">{int(d.simulated)} tested closely</span></Figure>
            </div>
            <p className="mt-3 text-[12px] text-muted">
              Sorted by the points a player adds to your best lineup this week and over the next four weeks, after the best drop (highest first).
              Nothing is locked or set in best ball, so only roster spots matter. Many best-ball leagues turn waivers off: if yours does, use this only to see who you are missing.
              We don't estimate free-agent budget (FAAB) prices.
            </p>
          </Card>

          {d.candidates.length > 0 && (
            <div className="mb-3 flex flex-wrap items-center gap-x-4 gap-y-2">
              <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Filter by position">
                {["All", ...POSITIONS].map((p) => <ToggleChip key={p} active={pos === p} onClick={() => setPos(p)}>{p}</ToggleChip>)}
              </div>
              <span className="num ml-auto text-[12px] text-muted" aria-live="polite">{rows.length} of {d.candidates.length} players</span>
            </div>
          )}

          {d.candidates.length === 0 ? (
            <EmptyState title="No free agents worth adding" icon={<UserPlus className="size-5" aria-hidden />}>
              Nobody on the wire would raise your best-lineup total over the next five weeks. Check back after the next game day.
            </EmptyState>
          ) : rows.length === 0 ? (
            <EmptyState title="No players match this position" icon={<UserPlus className="size-5" aria-hidden />} action={<Button onClick={() => setPos("All")}>Show all positions</Button>}>
              Try another position.
            </EmptyState>
          ) : (
            <ul className="grid gap-3 lg:grid-cols-2" aria-label="Free agents ranked for your team">
              {rows.map((c) => <li key={c.player.id}><CandidateCard c={c} rank={d.candidates.indexOf(c) + 1} open={open.has(c.player.id)} onToggle={() => toggle(c.player.id)} /></li>)}
            </ul>
          )}
          <p className="mt-4 text-[12px] text-muted">{tidyNum(d.rules.note)}</p>
          <FmtDataNotes d={d} />
        </>
      )}
    </div>
  );
}
