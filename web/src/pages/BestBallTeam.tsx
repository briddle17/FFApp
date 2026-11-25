import { Link } from "react-router-dom";
import { ChartNoAxesColumn, RotateCw } from "lucide-react";
import { api } from "@/lib/api";
import { useApp } from "@/app/context";
import type { NbaBBTeamResponse } from "@/lib/types";
import { chance, fmtDay, int, p1, rangeTxt, tidy, useNbaLeague } from "@/lib/nba";
import { useTitle } from "@/lib/useTitle";
import { Badge, Card, SectionTitle } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { PageHeader } from "@/components/ui/PageHeader";
import { EmptyState } from "@/components/ui/States";
import { PositionChip } from "@/components/player";
import { BlockSkeleton, DataStatus, InjuryChip, NbaError, NbaNoLeague, UnmatchedNotice, injuryInfoOf } from "@/components/nba";
import { FmtDataNotes, FormatBadge, Figure, WhatIfNote, useFmtPage } from "@/components/nbaformat";

// Best ball: nobody sets a lineup, the league takes the best valid lineup automatically. So the page is about the value of
// the roster: the expected best-lineup total, its range, how it splits over days, who contributes, and the next weeks.

/** A bar with the likely range as a lighter band and the average as a tick; `max` sets the scale. */
function RangeRow({ label, sub, mean, lo, hi, max }: { label: string; sub?: string; mean: number; lo: number; hi: number; max: number }) {
  const pc = (v: number) => `${Math.max(0, Math.min(100, (v / max) * 100))}%`;
  return (
    <li className="grid grid-cols-[4.5rem_minmax(0,1fr)] items-center gap-x-3 gap-y-0.5 py-2 sm:grid-cols-[6rem_minmax(0,1fr)_9rem]">
      <div className="text-[13px] font-medium">{label}{sub && <div className="text-[11px] font-normal text-muted">{sub}</div>}</div>
      <div className="relative h-5 min-w-0 rounded bg-surface-3" role="img" aria-label={`${label}: about ${p1(mean)}, likely range ${rangeTxt(lo, hi)}`}>
        <div className="absolute inset-y-0 rounded bg-accent-soft ring-1 ring-inset ring-line-strong" style={{ left: pc(lo), width: `calc(${pc(hi)} - ${pc(lo)})` }} />
        <div className="absolute inset-y-0 w-[3px] rounded-sm" style={{ left: `calc(${pc(mean)} - 1px)`, background: "var(--side-a)" }} />
      </div>
      <div className="num col-start-2 text-[12px] text-muted sm:col-start-3 sm:text-right"><span className="font-semibold text-fg">{p1(mean)}</span> · {rangeTxt(lo, hi)}</div>
    </li>
  );
}

export default function BestBallTeam() {
  useTitle("Team Outlook");
  const { week, sportHref } = useApp();
  const league = useNbaLeague();
  const { q, refresh } = useFmtPage<NbaBBTeamResponse>("bb-team", league, week, api.bbTeam);
  const d = q.data;

  const header = (
    <PageHeader
      icon={<ChartNoAxesColumn className="size-5" aria-hidden />}
      title="Team Outlook"
      description="What your best lineup is projected to score this week and over the next four. Best ball picks the lineup for you."
      meta={d ? <><Badge tone="accent">{d.league}</Badge><Badge>{d.season} &middot; Week {d.week}</Badge><FormatBadge format={d.format} /></> : undefined}
      actions={league ? <Button size="sm" icon={<RotateCw className="size-3.5" aria-hidden />} disabled={q.isFetching || refresh.isPending} onClick={() => refresh.mutate()}>Refresh</Button> : undefined}
    />
  );
  if (!league) return <div className="fade-in">{header}<NbaNoLeague what="The team outlook" /></div>;

  const dayMax = d ? Math.max(1, ...d.by_day.map((x) => x.p90)) : 1;
  const weekMax = d ? Math.max(1, d.total.p90, ...d.next_weeks.map((x) => x.p90)) : 1;
  const contribMax = d ? Math.max(1, ...d.players.map((p) => p.exp_counted)) : 1;

  return (
    <div className="fade-in">
      {header}
      {q.isLoading && <BlockSkeleton label="Loading the team outlook" heights={[140, 260, 380]} />}
      {q.isError && !d && <NbaError title="Couldn't build the team outlook" error={q.error} onRetry={() => void q.refetch()} />}
      {refresh.isError && <p className="mb-3 text-[13px] text-bad" role="alert">Couldn't refresh the outlook. Try again in a minute.</p>}
      {d && (
        <>
          <DataStatus q={q} />
          <WhatIfNote d={d} expected="bestball" ran="best ball" />
          <UnmatchedNotice unmatched={d.unmatched} className="mb-4" />
          <Card className="mb-5" data-testid="bb-hero">
            <div className="grid gap-4 sm:grid-cols-3">
              <Figure label={`Week ${d.week}: projected best-lineup total`} sub={`Likely range ${rangeTxt(d.total.p10, d.total.p90)}`}>{p1(d.total.mean)}</Figure>
              <Figure label="Games already played">{int(d.games_played)}</Figure>
              <Figure label="Lineup slots counted" sub={d.period === "day" ? "Best lineup is taken each day" : "Best lineup is taken for the whole week"}>{d.slots.length}</Figure>
            </div>
            <p className="mt-3 text-[12px] text-muted">
              Slots: {d.slots.join(", ")}. {tidy(d.note)} In past weeks our totals ran about 7% high and the likely range was too narrow, so treat the number as a slightly generous guide.
            </p>
          </Card>

          <section className="mb-6" aria-labelledby="bbday-h">
            <SectionTitle title={<span id="bbday-h">Day by day</span>} hint="How the week's total builds up. Past days show real scores." />
            <Card>
              {d.by_day.length === 0 ? <p className="text-[13px] text-muted">No game days this week.</p> : (
                <ul className="divide-y divide-line" aria-label="Projected points by day">
                  {d.by_day.map((x) => <RangeRow key={x.date} label={fmtDay(x.date).split(",")[0]} sub={`${x.players_with_games} players`} mean={x.mean} lo={x.p10} hi={x.p90} max={dayMax} />)}
                </ul>
              )}
              <p className="mt-2 text-[12px] text-muted">The tick is the average; the band is the likely range.</p>
            </Card>
          </section>

          <section className="mb-6" aria-labelledby="bbp-h">
            <SectionTitle title={<span id="bbp-h">Who adds the points</span>} hint="Points each player adds when he is in your best lineup this week." />
            <Card padded={false}>
              {d.players.length === 0 ? <EmptyState title="No players on your roster" className="border-0 shadow-none">Nobody on this roster has a game left this week.</EmptyState> : (
                <ul className="divide-y divide-line px-4 sm:px-5" aria-label="Contribution by player">
                  {d.players.map((p) => (
                    <li key={p.id} className="py-3" data-testid="bb-player">
                      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                        <Link to={sportHref(`players/${encodeURIComponent(p.id)}`)} className="inline-flex min-h-11 items-center text-sm font-semibold hover:text-accent hover:underline lg:min-h-0">{p.name}</Link>
                        {p.positions.map((x) => <PositionChip key={x} position={x} />)}
                        <span className="text-[12px] text-muted">{p.team ?? ""}</span>
                        <InjuryChip info={injuryInfoOf(p)} legacy={p.injury} />
                        <span className="num ml-auto text-sm font-bold">{p1(p.exp_counted)}</span>
                      </div>
                      <div className="mt-1.5 h-2 rounded-full bg-surface-3" role="img" aria-label={`${p.name} adds about ${p1(p.exp_counted)} points`}>
                        <div className="h-full rounded-full" style={{ width: `${(p.exp_counted / contribMax) * 100}%`, background: "var(--side-a)" }} />
                      </div>
                      <p className="num mt-1 text-[12px] text-muted">
                        {int(p.games)} {p.games === 1 ? "game" : "games"} · {p1(p.exp_points)} projected points in all · in your best lineup in {chance(p.p_in_lineup)} of simulated weeks
                      </p>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
          </section>

          <section className="mb-6" aria-labelledby="bbn-h">
            <SectionTitle title={<span id="bbn-h">The next four weeks</span>} hint="Projected best-lineup total with your current roster." />
            <Card>
              <ul className="divide-y divide-line" aria-label="Next four weeks">
                <RangeRow label="This week" sub={`Week ${d.week}`} mean={d.total.mean} lo={d.total.p10} hi={d.total.p90} max={weekMax} />
                {d.next_weeks.map((w) => <RangeRow key={w.week} label={`Week ${w.week}`} sub={`${int(w.games)} games`} mean={w.mean} lo={w.p10} hi={w.p90} max={weekMax} />)}
              </ul>
              <p className="mt-2 text-[12px] text-muted">Weeks with fewer games project lower. Later weeks are less certain than this one.</p>
            </Card>
          </section>
          <FmtDataNotes d={d} />
        </>
      )}
    </div>
  );
}
