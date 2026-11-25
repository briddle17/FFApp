import { useMemo, useState } from "react";
import { ArrowDownRight, ChevronDown, Flame, RotateCw, UserPlus } from "lucide-react";
import { api } from "@/lib/api";
import { useApp } from "@/app/context";
import type { NbaCatDef, NbaCatsCandidate, NbaCatsWaiversResponse } from "@/lib/types";
import { EM, catShort, d1, dChance, int, p1, tidyNum, useNbaLeague } from "@/lib/nba";
import { cn } from "@/lib/cn";
import { useTitle } from "@/lib/useTitle";
import { Badge, Card } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { ToggleChip } from "@/components/ui/Form";
import { EmptyState } from "@/components/ui/States";
import { PageHeader } from "@/components/ui/PageHeader";
import { BlockSkeleton, DataStatus, NbaError, NbaNoLeague, UnmatchedNotice } from "@/components/nba";
import { AssumptionsNote, AvailabilityBadge, Figure, FmtDataNotes, FormatBadge, PlayerLine, WhatIfNote, useFmtPage } from "@/components/nbaformat";

// H2H categories waivers: free agents ranked by the change in categories you are projected to win this week.

const POSITIONS = ["PG", "SG", "SF", "PF", "C"];

function Delta({ text, value, label }: { text: string; value: number; label: string }) {
  return (
    <span className={cn("num font-semibold", value > 0.004 ? "text-good" : value < -0.004 ? "text-bad" : "text-muted")}>
      <span className="sr-only">{value > 0.004 ? "up " : value < -0.004 ? "down " : ""}{label} </span>{text}
    </span>
  );
}

/** "Helps REB +0.06, hurts FT%": the categories whose win chance moves most (a change of at least 2 points of chance). */
function Effect({ by, defs, className }: { by: Record<string, number>; defs: NbaCatDef[]; className?: string }) {
  const order = defs.map((d) => d.key);
  const rows = Object.entries(by).filter(([, v]) => Math.abs(v) >= 0.02).sort((a, b) => Math.abs(b[1]) - Math.abs(a[1])).slice(0, 5);
  if (rows.length === 0) return <p className={cn("text-[12px] text-muted", className)}>No category changes by more than 2 points of chance.</p>;
  rows.sort((a, b) => order.indexOf(a[0]) - order.indexOf(b[0]));
  return (
    <ul className={cn("flex flex-wrap gap-1.5", className)} aria-label="Effect on each category's win chance" data-testid="cat-effect">
      {rows.map(([k, v]) => (
        <li key={k}>
          <Badge tone={v > 0 ? "good" : "bad"} className="text-[12px]" title={`${v > 0 ? "Raises" : "Lowers"} your chance to win ${catShort(k)} by ${Math.abs(Math.round(v * 100))} points`}>
            {v > 0 ? "Helps" : "Hurts"} {catShort(k)} <span className="num">{dChance(v)}</span>
          </Badge>
        </li>
      ))}
    </ul>
  );
}

function Drops({ c, defs }: { c: NbaCatsCandidate; defs: NbaCatDef[] }) {
  if (c.drops.length === 0) return <p className="text-[13px] text-muted">No drop needed: you have an open roster spot.</p>;
  return (
    <ol className="space-y-2" aria-label={`Who to drop for ${c.player.name}`}>
      {c.drops.map((dr, i) => (
        <li key={dr.player?.id ?? `open-${i}`} className="rounded-lg border border-line bg-surface-2 p-3">
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <span className="text-[12px] font-semibold text-muted">Option {i + 1}</span>
            <span className="text-sm font-semibold">{dr.player ? dr.player.name : "Open roster spot"}</span>
            {dr.player?.team && <span className="text-[12px] text-muted">{dr.player.team}</span>}
            <span className="num ml-auto text-[12px] text-muted">
              Net <Delta value={dr.d_exp_cats_won} text={`${d1(dr.d_exp_cats_won)} categories`} label="categories" /> this week
            </span>
          </div>
          <Effect by={dr.by_category} defs={defs} className="mt-2" />
          <p className="mt-1.5 text-[13px] leading-relaxed">{tidyNum(dr.reason)}</p>
        </li>
      ))}
    </ol>
  );
}

function Card1({ c, defs, open, onToggle, rank }: { c: NbaCatsCandidate; defs: NbaCatDef[]; open: boolean; onToggle: () => void; rank: number }) {
  const id = `cdrops-${c.player.id}`;
  return (
    <Card padded={false} className="p-4" data-testid="cat-candidate">
      <div className="flex items-start gap-3">
        <span className="num mt-1 grid size-8 shrink-0 place-items-center rounded-full bg-accent-soft text-[13px] font-bold text-accent" aria-label={`Rank ${rank}`}>{rank}</span>
        <div className="min-w-0 flex-1"><PlayerLine p={c.player} /></div>
      </div>
      <div className="mt-2"><AvailabilityBadge a={c.availability} /></div>
      <dl className="mt-3 grid grid-cols-2 gap-x-4 gap-y-3 border-t border-line pt-3">
        <div><dt className="text-[11px] text-muted">Games left this week</dt><dd className="num text-[15px] font-semibold">{int(c.games_left)}</dd></div>
        <div>
          <dt className="text-[11px] text-muted">Categories you win, this week</dt>
          <dd className="num text-[15px] font-semibold"><Delta value={c.value_cats} text={d1(c.value_cats)} label="categories" /></dd>
          <dd className="text-[11px] text-muted">{c.drops[0]?.player ? `after dropping ${c.drops[0].player.name}` : "open roster spot"}</dd>
        </div>
        <div><dt className="text-[11px] text-muted">Chance to win the week</dt><dd className="text-[15px]"><Delta value={c.this_week.d_p_win} text={dChance(c.this_week.d_p_win)} label="chance to win" /></dd></div>
        <div>
          <dt className="text-[11px] text-muted">Trending</dt>
          <dd className="num text-[15px] font-semibold">{c.trending_adds ? <span className="inline-flex items-center gap-1"><Flame className="size-3.5 text-warn" aria-hidden />{int(c.trending_adds)}<span className="text-[11px] font-normal text-muted"> adds today</span></span> : EM}</dd>
        </div>
      </dl>
      <div className="mt-3 border-t border-line pt-3">
        <div className="mb-1 text-[11px] text-muted">What he does for each category</div>
        <Effect by={c.this_week.by_category} defs={defs} />
      </div>
      <div className="mt-2 border-t border-line pt-2">
        <button
          type="button" aria-expanded={open} aria-controls={id} onClick={onToggle}
          className="inline-flex min-h-11 cursor-pointer items-center gap-1.5 whitespace-nowrap rounded-lg px-1 text-[13px] font-medium text-accent hover:underline lg:min-h-8"
        >
          <ArrowDownRight className="size-4" aria-hidden />
          {open ? "Hide drop options" : `Who to drop (${c.drops.length || "none needed"})`}
          <ChevronDown className={cn("size-4", open && "rotate-180")} aria-hidden />
        </button>
        <div id={id} hidden={!open} className="mt-2">{open && <Drops c={c} defs={defs} />}</div>
      </div>
    </Card>
  );
}

export default function CatsWaivers() {
  useTitle("Waiver Wire");
  const { week } = useApp();
  const league = useNbaLeague();
  const [pos, setPos] = useState("All");
  const [open, setOpen] = useState<Set<string>>(new Set());
  const { q, refresh } = useFmtPage<NbaCatsWaiversResponse>("cats-waivers", league, week, api.catsWaivers, null, 180_000);
  const d = q.data;
  const rows = useMemo(() => (d?.candidates ?? []).filter((c) => pos === "All" || c.player.positions.includes(pos)), [d, pos]);
  const toggle = (id: string) => setOpen((cur) => { const n = new Set(cur); if (n.has(id)) n.delete(id); else n.add(id); return n; });

  const header = (
    <PageHeader
      icon={<UserPlus className="size-5" aria-hidden />}
      title="Waiver Wire"
      description="Free agents worth adding, ranked by the categories they win you this week, with who to drop."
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
          <WhatIfNote d={d} expected="categories" ran="head-to-head categories" />
          <UnmatchedNotice unmatched={d.unmatched} scope="both" className="mb-4" />
          <Card className="mb-5">
            <div className="grid gap-4 sm:grid-cols-2">
              <Figure label="Categories you win this week, projected">{p1(d.baseline.exp_cats_won)} <span className="text-sm font-normal text-muted">of {d.category_defs.length}</span></Figure>
              <Figure label="Free agents looked at">{int(d.considered)} <span className="text-sm font-normal text-muted">{int(d.simulated)} tested closely</span></Figure>
            </div>
            <p className="mt-3 text-[12px] text-muted">
              Sorted by the change in categories you are projected to win this week (highest first), after the best drop. We tested the best {int(d.simulated)} of {int(d.considered)} free agents.
              Only games that tip off after a claim could run count, and this view looks at this week only. We don't estimate free-agent budget (FAAB) prices.
            </p>
            <AssumptionsNote className="mt-2" lead="Assumes you start your best lineup each day." items={d.assumptions} />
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
            <EmptyState title="Everyone available is on waivers this week" icon={<UserPlus className="size-5" aria-hidden />}>
              No free agent can change this week's matchup. After a new week starts, players who are available are usually on waivers until after this week's last
              game, so their games would come too late to count. Check again after the next waiver run{d.rules.nightly_run ? ` (nightly at ${d.rules.nightly_run})` : ""}.
            </EmptyState>
          ) : rows.length === 0 ? (
            <EmptyState title="No players match this position" icon={<UserPlus className="size-5" aria-hidden />} action={<Button onClick={() => setPos("All")}>Show all positions</Button>}>
              Try another position.
            </EmptyState>
          ) : (
            <ul className="grid gap-3 lg:grid-cols-2" aria-label="Free agents ranked for your team">
              {rows.map((c) => <li key={c.player.id}><Card1 c={c} defs={d.category_defs} rank={d.candidates.indexOf(c) + 1} open={open.has(c.player.id)} onToggle={() => toggle(c.player.id)} /></li>)}
            </ul>
          )}
          <p className="mt-4 text-[12px] text-muted">{tidyNum(d.rules.note)}</p>
          <FmtDataNotes d={d} />
        </>
      )}
    </div>
  );
}
