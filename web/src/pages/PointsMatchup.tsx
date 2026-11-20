import { Link } from "react-router-dom";
import { RotateCw, Swords } from "lucide-react";
import { api } from "@/lib/api";
import { useApp } from "@/app/context";
import type { NbaPointsMatchupResponse } from "@/lib/types";
import { chance, d1, fmtDay, int, p1, rangeTxt, useNbaLeague, weeksIn10 } from "@/lib/nba";
import { useTitle } from "@/lib/useTitle";
import { Badge, Card, SectionTitle } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { PageHeader } from "@/components/ui/PageHeader";
import { PositionChip } from "@/components/player";
import { SideDot, WinProbabilityBar } from "@/components/stats";
import { BlockSkeleton, DataStatus, NbaError, NbaNoLeague, UnmatchedNotice } from "@/components/nba";
import { AssumptionsNote, FmtDataNotes, FormatBadge, WhatIfNote, useFmtPage } from "@/components/nbaformat";

// H2H points (ESPN points leagues): your week total against his, on the same simulated weeks.

export default function PointsMatchup() {
  useTitle("Matchup");
  const { week, sportHref } = useApp();
  const league = useNbaLeague();
  const { q, refresh } = useFmtPage<NbaPointsMatchupResponse>("points-matchup", league, week, api.pointsMatchup);
  const d = q.data;

  const header = (
    <PageHeader
      icon={<Swords className="size-5" aria-hidden />}
      title="Matchup"
      description={d ? `Your week against ${d.opponent?.name ?? "your opponent"}, in fantasy points.` : "Your week against your opponent, in fantasy points."}
      meta={d ? <><Badge tone="accent">{d.league}</Badge><Badge>{d.season} &middot; Week {d.week}</Badge><FormatBadge format={d.format} /></> : undefined}
      actions={league ? <Button size="sm" icon={<RotateCw className="size-3.5" aria-hidden />} disabled={q.isFetching || refresh.isPending} onClick={() => refresh.mutate()}>Refresh</Button> : undefined}
    />
  );
  if (!league) return <div className="fade-in">{header}<NbaNoLeague what="The matchup view" /></div>;

  const opp = d?.opponent?.name ?? "Opponent";
  const lead = d ? d.summary.mine.mean - d.summary.opp.mean : 0;
  const dayMax = d ? Math.max(1, ...d.by_day.flatMap((x) => [x.mine, x.opp])) : 1;
  return (
    <div className="fade-in">
      {header}
      {q.isLoading && <BlockSkeleton label="Loading the matchup" heights={[170, 320, 260]} />}
      {q.isError && !d && <NbaError title="Couldn't build the matchup" error={q.error} onRetry={() => void q.refetch()} />}
      {refresh.isError && <p className="mb-3 text-[13px] text-bad" role="alert">Couldn't refresh the matchup. Try again in a minute.</p>}
      {d && (
        <>
          <DataStatus q={q} />
          <WhatIfNote d={d} expected="points" ran="head-to-head points" />
          <UnmatchedNotice unmatched={d.unmatched} className="mb-4" />
          <Card className="mb-5" data-testid="points-hero">
            <div className="mb-3 flex flex-wrap items-center justify-between gap-x-4 gap-y-1 text-sm">
              <span className="flex min-w-0 items-center gap-2 font-semibold"><SideDot side="a" /><span className="truncate">{d.me.name}</span></span>
              <span className="text-[12px] text-muted">chance to win week {d.week}</span>
              <span className="flex min-w-0 items-center gap-2 font-semibold"><span className="truncate">{opp}</span><SideDot side="b" /></span>
            </div>
            <WinProbabilityBar fmt={chance} a={{ label: d.me.name, win: d.summary.p_win }} b={{ label: opp, win: 1 - d.summary.p_win - d.summary.p_tie }} />
            <p className="mt-3 text-sm" data-testid="points-words">
              You would win about <span className="num font-bold">{chance(d.summary.p_win)}</span> of the time: {weeksIn10(d.summary.p_win)}.
              {d.espn_score_now && <> {d.espn_score_now.platform ?? "ESPN"} shows <span className="num font-semibold">{p1(d.espn_score_now.mine)}</span> to <span className="num font-semibold">{p1(d.espn_score_now.opp)}</span> right now.</>}
            </p>
            <dl className="mt-3 grid grid-cols-2 gap-4 border-t border-line pt-3 sm:grid-cols-3">
              <div>
                <dt className="text-[12px] text-muted">You, projected week</dt>
                <dd className="num text-2xl font-bold">{p1(d.summary.mine.mean)}</dd>
                <dd className="num text-[11px] text-muted">Likely range {rangeTxt(d.summary.mine.p10, d.summary.mine.p90)}</dd>
              </div>
              <div>
                <dt className="text-[12px] text-muted">{opp}, projected week</dt>
                <dd className="num text-2xl font-bold">{p1(d.summary.opp.mean)}</dd>
                <dd className="num text-[11px] text-muted">Likely range {rangeTxt(d.summary.opp.p10, d.summary.opp.p90)}</dd>
              </div>
              <div className="col-span-2 sm:col-span-1">
                <dt className="text-[12px] text-muted">Expected margin</dt>
                <dd className="num text-2xl font-bold">{d1(lead)}</dd>
                <dd className="num text-[11px] text-muted">{lead >= 0 ? "in your favour" : "in his favour"}</dd>
              </div>
            </dl>
            <AssumptionsNote className="mt-3" lead="Past days use the lineups ESPN shows; days not set yet assume each team starts its best lineup." items={d.assumptions} />
          </Card>

          <section className="mb-6" aria-labelledby="pday-h">
            <SectionTitle title={<span id="pday-h">Day by day</span>} hint="Projected points each team's lineup scores on each game day." />
            <Card>
              <ul className="divide-y divide-line" aria-label="Points by day">
                {d.by_day.map((x) => (
                  <li key={x.date} className="grid gap-x-4 gap-y-1 py-2.5 sm:grid-cols-[6rem_minmax(0,1fr)] sm:items-center" data-testid="points-day">
                    <div className="text-[13px] font-medium">{fmtDay(x.date)}</div>
                    <div className="space-y-1.5">
                      {([["a", d.me.name, x.mine, x.my_lineup], ["b", opp, x.opp, x.opp_lineup]] as const).map(([side, name, v, src]) => (
                        <div key={side} className="flex items-center gap-2 text-[12px]">
                          <SideDot side={side} />
                          <span className="w-24 shrink-0 truncate text-muted sm:w-32">{name}</span>
                          <div className="h-2.5 min-w-0 flex-1 rounded-full bg-surface-3" role="img" aria-label={`${name}: ${p1(v)} points`}>
                            <div className="h-full rounded-full" style={{ width: `${(v / dayMax) * 100}%`, background: side === "a" ? "var(--side-a)" : "var(--side-b)" }} />
                          </div>
                          <span className="num w-12 shrink-0 text-right font-semibold">{p1(v)}</span>
                          <span className="hidden w-24 shrink-0 text-[11px] text-muted sm:inline">{src === "espn" ? "ESPN's lineup" : "Assumed lineup"}</span>
                        </div>
                      ))}
                    </div>
                  </li>
                ))}
              </ul>
              <p className="mt-2 text-[12px] text-muted">"ESPN's lineup" is what ESPN shows for days already set. "Assumed lineup" is our best guess for days that are not set yet.</p>
            </Card>
          </section>

          <section className="mb-6" aria-labelledby="pp-h">
            <SectionTitle title={<span id="pp-h">Your players this week</span>} hint="Projected points over the games left, in your lineup or not." />
            <Card padded={false}>
              <ul className="divide-y divide-line px-4 sm:px-5" aria-label="Your players">
                {d.players.map((p) => (
                  <li key={p.id} className="flex flex-wrap items-center gap-x-2 gap-y-1 py-2.5">
                    <Link to={sportHref(`players/${encodeURIComponent(p.id)}`)} className="inline-flex min-h-11 items-center text-sm font-semibold hover:text-accent hover:underline lg:min-h-0">{p.name}</Link>
                    {p.positions.map((x) => <PositionChip key={x} position={x} />)}
                    <span className="text-[12px] text-muted">{p.team ?? ""}</span>
                    <span className="num ml-auto text-[13px] text-muted">{int(p.games)} {p.games === 1 ? "game" : "games"} · <span className="font-bold text-fg">{p1(p.exp_points)}</span> points</span>
                  </li>
                ))}
              </ul>
            </Card>
          </section>
          <FmtDataNotes d={d} />
        </>
      )}
    </div>
  );
}
