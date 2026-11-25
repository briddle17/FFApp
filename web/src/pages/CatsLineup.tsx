import { useState } from "react";
import { Link } from "react-router-dom";
import { Armchair, ArrowRightLeft, CalendarCheck, ChevronLeft, ChevronRight, Lock, Play, RotateCw } from "lucide-react";
import { api } from "@/lib/api";
import { useApp } from "@/app/context";
import type { NbaCatsLineupResponse, NbaLineupPlayer } from "@/lib/types";
import { catLabel, d1, fmtDay, fmtTip, tidyNum, useNbaLeague } from "@/lib/nba";
import { cn } from "@/lib/cn";
import { useTitle } from "@/lib/useTitle";
import { Badge, Card, SectionTitle } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { PageHeader } from "@/components/ui/PageHeader";
import { EmptyState } from "@/components/ui/States";
import { PositionChip } from "@/components/player";
import { BlockSkeleton, DataStatus, InjuryChip, InjuryNews, NbaError, NbaNoLeague, UnmatchedNotice, injuryInfoOf } from "@/components/nba";
import { AssumptionsNote, FmtDataNotes, FormatBadge, WhatIfNote, useFmtPage } from "@/components/nbaformat";

// H2H categories, daily lineup: who to start on one day, judged by the categories the matchup still needs.

/** "2026-11-19" plus or minus whole days, without the browser's time zone getting involved. */
function shiftDay(iso: string, by: number): string {
  const t = Date.parse(`${iso}T00:00:00Z`) + by * 86_400_000;
  return new Date(t).toISOString().slice(0, 10);
}

function playsWords(p: number | null | undefined): string {
  if (p == null) return "";
  if (p >= 0.95) return "Expected to play";
  return `About ${Math.max(2, Math.round(p * 100))}% to play`;
}

function Helps({ keys }: { keys: string[] | undefined }) {
  if (!keys || keys.length === 0) return null;
  return <p className="text-[12px] text-muted">Helps you most in <span className="font-medium text-fg">{keys.map(catLabel).join(", ")}</span></p>;
}

function Who({ p }: { p: NbaLineupPlayer }) {
  const { sportHref } = useApp();
  return (
    <div className="min-w-0">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <Link to={sportHref(`players/${encodeURIComponent(p.id)}`)} className="inline-flex min-h-11 items-center text-[15px] font-semibold hover:text-accent hover:underline lg:min-h-0">{p.name}</Link>
        <span className="text-[12px] text-muted">{p.team ?? ""}</span>
        <InjuryChip info={injuryInfoOf(p)} legacy={p.injury} />
      </div>
      <p className="text-[12px] text-muted">
        {p.opp ? `vs ${p.opp}` : ""}{p.tip ? ` · ${fmtTip(p.tip)}` : ""}{p.p_play != null ? ` · ${playsWords(p.p_play)}` : ""}
      </p>
      <Helps keys={p.helps} />
      {injuryInfoOf(p) && <InjuryNews info={injuryInfoOf(p)} className="mt-1" />}
    </div>
  );
}

function ChangeCard({ d }: { d: NbaCatsLineupResponse }) {
  const c = d.change;
  if (!c) return null;
  const vs = c.vs_current_exp_cats_won ?? c.vs_default_exp_cats_won;
  const base = c.vs_current_exp_cats_won != null ? "the lineup Sleeper has now" : "starting your best lineup by season value";
  const same = vs == null || Math.abs(vs) < 0.05;
  return (
    <Card className="mb-5" data-testid="lineup-change">
      <div className="text-[12px] text-muted">Following this lineup, compared with {base}</div>
      <div className="num text-2xl font-bold">{same ? "About the same" : `${d1(vs)} categories`}</div>
      <p className="mt-1 text-[13px]">
        {same
          ? "Your lineup is already close to the best one for today."
          : vs! > 0 ? "That is how many more categories you win on average over the whole week." : "The advice and your current lineup are within sampling noise of each other."}
      </p>
      <p className="num mt-1 text-[12px] text-muted">Projected categories won this week with it: {c.exp_cats_won.toFixed(1)}</p>
      {d.category_need && (
        <p className="mt-2 text-[12px] text-muted">
          Biggest needs today:{" "}
          <span className="font-medium text-fg">
            {Object.entries(d.category_need).sort((a, b) => b[1] - a[1]).slice(0, 3).map(([k]) => catLabel(k)).join(", ")}
          </span>
        </p>
      )}
      <AssumptionsNote className="mt-3" lead="Assumes you start your best lineup each day, except today, where it uses the advice below." items={d.assumptions} />
    </Card>
  );
}

export default function CatsLineup() {
  useTitle("Daily Lineup");
  const { week } = useApp();
  const league = useNbaLeague();
  const [date, setDate] = useState<string | null>(null);
  const { q, refresh } = useFmtPage<NbaCatsLineupResponse>("cats-lineup", league, week, (l, w, f) => api.catsLineup(l, w, date, f), date);
  const d = q.data;
  const shown = d?.date ?? date;

  const header = (
    <PageHeader
      icon={<CalendarCheck className="size-5" aria-hidden />}
      title="Daily Lineup"
      description="Who to start on one day, judged by the categories your matchup still needs."
      meta={d ? <><Badge tone="accent">{d.league}</Badge><Badge>{d.season} &middot; Week {d.week}</Badge><FormatBadge format={d.format} /></> : undefined}
      actions={league ? <Button size="sm" icon={<RotateCw className="size-3.5" aria-hidden />} disabled={q.isFetching || refresh.isPending} onClick={() => refresh.mutate()}>Refresh</Button> : undefined}
    />
  );
  if (!league) return <div className="fade-in">{header}<NbaNoLeague what="The daily lineup" /></div>;

  return (
    <div className="fade-in">
      {header}
      {q.isLoading && <BlockSkeleton label="Loading the daily lineup" heights={[120, 420, 160]} />}
      {q.isError && !d && <NbaError title="Couldn't build the daily lineup" error={q.error} onRetry={() => void q.refetch()} />}
      {refresh.isError && <p className="mb-3 text-[13px] text-bad" role="alert">Couldn't refresh the lineup. Try again in a minute.</p>}
      {d && (
        <>
          <DataStatus q={q} />
          <WhatIfNote d={d} expected="categories" ran="head-to-head categories" />
          <UnmatchedNotice unmatched={d.unmatched} className="mb-4" />
          <div className="mb-4 flex items-center gap-2" role="group" aria-label="Choose the day">
            <Button aria-label="Previous day" disabled={!shown} onClick={() => shown && setDate(shiftDay(shown, -1))} icon={<ChevronLeft className="size-4" aria-hidden />} className="min-h-11 min-w-11" />
            <div className="min-w-0 flex-1 text-center">
              <div className="text-[12px] text-muted">Lineup for</div>
              <div className="num text-base font-bold" data-testid="lineup-day">{shown ? fmtDay(shown) : "No game day left"}</div>
            </div>
            <Button aria-label="Next day" disabled={!shown} onClick={() => shown && setDate(shiftDay(shown, 1))} icon={<ChevronRight className="size-4" aria-hidden />} className="min-h-11 min-w-11" />
          </div>

          {d.lineup.length === 0 ? (
            <EmptyState title="No game left to set a lineup for" icon={<CalendarCheck className="size-5" aria-hidden />}
              action={date ? <Button onClick={() => setDate(null)}>Back to the next game day</Button> : undefined}>
              {d.note ? tidyNum(d.note) : "None of your players has a game on this day. Pick another day with the arrows."}
            </EmptyState>
          ) : (
            <>
              <ChangeCard d={d} />
              <section className="mb-6" aria-labelledby="start-h">
                <SectionTitle title={<span id="start-h">Start these players</span>} hint="Each row is a lineup slot. Moves are marked." />
                <Card padded={false}>
                  <ul className="divide-y divide-line px-4 sm:px-5" aria-label="Lineup for the day">
                    {d.lineup.map((r, i) => (
                      <li key={`${r.slot}-${i}-${r.player.id}`} className="grid grid-cols-[44px_minmax(0,1fr)] items-start gap-x-3 gap-y-1 py-3" data-testid="lineup-row">
                        <div className="pt-0.5"><PositionChip position={r.slot} className="w-full" /></div>
                        <div className="min-w-0">
                          <Who p={r.player} />
                          <div className="mt-1.5">
                            {r.locked
                              ? <Badge tone="neutral"><Lock className="size-3" aria-hidden />Game started: stays</Badge>
                              : r.in_current_lineup
                                ? <Badge tone="good"><Play className="size-3" aria-hidden />Already in your lineup</Badge>
                                : <Badge tone="accent"><ArrowRightLeft className="size-3" aria-hidden />Move him in</Badge>}
                          </div>
                        </div>
                      </li>
                    ))}
                  </ul>
                </Card>
                {d.now_in_sleeper && d.now_in_sleeper.length > 0 && (
                  <p className="mt-2 text-[12px] text-muted">Your lineup in Sleeper right now: {d.now_in_sleeper.join(", ")}.</p>
                )}
              </section>

              {d.bench.length > 0 && (
                <section className="mb-6" aria-labelledby="sit-h">
                  <SectionTitle title={<span id="sit-h">Sit these players</span>} hint="They have a game but the lineup is better without them." />
                  <Card padded={false}>
                    <ul className="divide-y divide-line px-4 sm:px-5" aria-label="Players to sit">
                      {d.bench.map((b) => (
                        <li key={b.player.id} className="py-3">
                          <Who p={b.player} />
                          <div className="mt-1.5">
                            {b.in_current_lineup
                              ? <Badge tone="warn"><Armchair className="size-3" aria-hidden />Move him out</Badge>
                              : <Badge><Armchair className="size-3" aria-hidden />On your bench</Badge>}
                          </div>
                        </li>
                      ))}
                    </ul>
                  </Card>
                </section>
              )}

              {d.no_game.length > 0 && (
                <details className="mb-6 rounded-xl border border-line bg-surface px-4 py-3 text-[13px]">
                  <summary className="flex min-h-11 cursor-pointer select-none items-center font-medium">No game this day ({d.no_game.length})</summary>
                  <p className={cn("pb-2 text-muted")}>{d.no_game.map((n) => n.name).join(", ")}</p>
                </details>
              )}
            </>
          )}
          <FmtDataNotes d={d} />
        </>
      )}
    </div>
  );
}
