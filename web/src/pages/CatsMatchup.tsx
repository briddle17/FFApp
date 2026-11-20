import { useMemo } from "react";
import { Check, Minus, RotateCw, Swords, TrendingDown, TrendingUp, X, Zap } from "lucide-react";
import { api } from "@/lib/api";
import { useApp } from "@/app/context";
import type { NbaCatRow, NbaCatState, NbaCatsMatchupResponse } from "@/lib/types";
import { catLead, catValue, chance, int, p1, useNbaLeague, weeksIn10 } from "@/lib/nba";
import { cn } from "@/lib/cn";
import { useTitle } from "@/lib/useTitle";
import { Badge, Card, SectionTitle } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { PageHeader } from "@/components/ui/PageHeader";
import { EmptyState } from "@/components/ui/States";
import { SideDot, WinProbabilityBar } from "@/components/stats";
import { BlockSkeleton, DataStatus, NbaError, NbaNoLeague, UnmatchedNotice } from "@/components/nba";
import { AssumptionsNote, Chance, ChanceBar, FmtDataNotes, FormatBadge, WhatIfNote, useFmtPage } from "@/components/nbaformat";

// H2H categories: the week is won by taking more categories than the opponent. This page is the centre of that format:
// a row per category (mine vs his, a bar, the chance to win it), the swing categories flagged, and the whole-week chance.

const STATE: Record<NbaCatState, { label: string; tone: "good" | "bad" | "warn" | "neutral"; icon: typeof Check }> = {
  safe_win: { label: "Winning", tone: "good", icon: Check },
  lean_win: { label: "Likely win", tone: "good", icon: TrendingUp },
  toss_up: { label: "Toss-up", tone: "warn", icon: Minus },
  lean_loss: { label: "Likely loss", tone: "bad", icon: TrendingDown },
  safe_loss: { label: "Losing", tone: "bad", icon: X },
};

function CatRow({ r, me, opp }: { r: NbaCatRow; me: string; opp: string }) {
  const st = STATE[r.state];
  const Icon = st.icon;
  const ahead = r.lower_is_better ? r.mine.mean < r.opp.mean : r.mine.mean > r.opp.mean;
  return (
    <li className={cn("grid gap-x-4 gap-y-2 py-3 sm:grid-cols-[minmax(0,10rem)_minmax(0,1fr)_minmax(0,13rem)] sm:items-center", r.swing && "border-l-[3px] border-l-accent pl-3")} data-testid="cat-row" data-cat={r.key}>
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <h3 className="text-sm font-semibold">{r.label}</h3>
          {r.swing && <Badge tone="accent"><Zap className="size-3" aria-hidden />Swing</Badge>}
        </div>
        <Badge tone={st.tone} className="mt-1"><Icon className="size-3" aria-hidden />{st.label}</Badge>
        {r.lower_is_better && <p className="mt-1 text-[11px] text-muted">Fewer is better</p>}
      </div>
      <div className="min-w-0">
      <dl className="grid min-w-0 grid-cols-2 gap-x-3 text-[13px]">
        <div className="min-w-0">
          <dt className="flex items-center gap-1.5 text-[11px] text-muted"><SideDot side="a" /><span className="truncate">{me}</span></dt>
          <dd className={cn("num text-base font-bold", ahead ? "text-fg" : "text-muted")}>{catValue(r, r.mine.mean)}</dd>
          <dd className="num text-[11px] text-muted">banked {catValue(r, r.banked.mine)}</dd>
        </div>
        <div className="min-w-0">
          <dt className="flex items-center gap-1.5 text-[11px] text-muted"><SideDot side="b" /><span className="truncate">{opp}</span></dt>
          <dd className={cn("num text-base font-bold", !ahead ? "text-fg" : "text-muted")}>{catValue(r, r.opp.mean)}</dd>
          <dd className="num text-[11px] text-muted">banked {catValue(r, r.banked.opp)}</dd>
        </div>
      </dl>
      <p className="num mt-1 text-[11px] text-muted">Projected final for the week. You are {catLead(r).startsWith("−") ? "behind by" : "ahead by"} {catLead(r).replace(/^[+−]/, "")} on average.</p>
      </div>
      <div className="min-w-0">
        <div className="mb-1 flex items-baseline justify-between gap-2 text-[12px] text-muted">
          <span>Chance you win it</span>
          <Chance p={r.p_win} className="text-base font-bold text-fg" />
        </div>
        <ChanceBar p={r.p_win} label={`Chance you win ${r.label}`} />
      </div>
    </li>
  );
}

function Distribution({ dist, n, mine }: { dist: number[]; n: number; mine: number }) {
  const max = Math.max(...dist, 0.01);
  const best = dist.indexOf(Math.max(...dist));
  const need = Math.floor(n / 2) + 1;       // categories needed to win outright
  const pct = (p: number) => (p < 0.015 ? "<2%" : `${Math.round(p * 100)}%`);
  const summary = `Chance of winning exactly k of ${n} categories: ${dist.map((p, k) => `${k}: ${pct(p)}`).join(", ")}.`;
  return (
    <section className="mb-6" aria-labelledby="dist-h">
      <SectionTitle title={<span id="dist-h">How many categories you could win</span>} hint={`You need ${need} of ${n} to win the week${n % 2 === 0 ? " (4 and 4 is a tie)" : ""}.`} />
      <Card>
        <p className="mb-3 text-[13px]">
          Most likely: <span className="num font-semibold">{best} of {n}</span> ({pct(dist[best])} of simulated weeks). On average you take <span className="num font-semibold">{p1(mine)}</span>.
        </p>
        <div className="flex h-36 items-end gap-1 sm:gap-2" role="img" aria-label={summary}>
          {dist.map((p, k) => {
            const win = k >= need, tie = n % 2 === 0 && k === n / 2;
            return (
              <div key={k} className="flex h-full min-w-0 flex-1 flex-col justify-end text-center">
                <span className="num mb-1 text-[11px] text-muted">{pct(p)}</span>
                <div className="rounded-t" style={{ height: `${Math.max(3, (p / max) * 100)}%`, background: win ? "var(--good)" : tie ? "var(--line-strong)" : "var(--bad)", opacity: k === best ? 1 : 0.7 }} />
              </div>
            );
          })}
        </div>
        <div className="mt-1 flex gap-1 sm:gap-2" aria-hidden>
          {dist.map((_, k) => <span key={k} className="num min-w-0 flex-1 text-center text-[12px] font-medium">{k}</span>)}
        </div>
        <p className="mt-2 text-[12px] text-muted">Categories you win, from none to all {n}. Green bars are winning weeks, red bars are losing weeks{n % 2 === 0 ? ", grey is a tie" : ""}.</p>
      </Card>
    </section>
  );
}

export default function CatsMatchup() {
  useTitle("Category Matchup");
  const { week } = useApp();
  const league = useNbaLeague();
  const { q, refresh } = useFmtPage<NbaCatsMatchupResponse>("cats-matchup", league, week, api.catsMatchup);
  const d = q.data;
  const swingNames = useMemo(() => (d ? d.categories.filter((c) => c.swing).sort((a, b) => a.swing_rank - b.swing_rank).map((c) => c.label) : []), [d]);

  const header = (
    <PageHeader
      icon={<Swords className="size-5" aria-hidden />}
      title="Category Matchup"
      description={d ? `Your week against ${d.opponent?.name ?? "your opponent"}, one category at a time.` : "Your week against your opponent, one category at a time."}
      meta={d ? <><Badge tone="accent">{d.league}</Badge><Badge>{d.season} &middot; Week {d.week}</Badge><FormatBadge format={d.format} /></> : undefined}
      actions={league ? <Button size="sm" icon={<RotateCw className="size-3.5" aria-hidden />} disabled={q.isFetching || refresh.isPending} onClick={() => refresh.mutate()}>Refresh</Button> : undefined}
    />
  );
  if (!league) return <div className="fade-in">{header}<NbaNoLeague what="The category matchup" /></div>;

  const opp = d?.opponent?.name ?? "Opponent";
  return (
    <div className="fade-in">
      {header}
      {q.isLoading && <BlockSkeleton label="Loading the category matchup" heights={[150, 520, 200]} />}
      {q.isError && !d && <NbaError title="Couldn't build the category matchup" error={q.error} onRetry={() => void q.refetch()} />}
      {refresh.isError && <p className="mb-3 text-[13px] text-bad" role="alert">Couldn't refresh the matchup. Try again in a minute.</p>}
      {d && (
        <>
          <DataStatus q={q} />
          <WhatIfNote d={d} expected="categories" ran="head-to-head categories" />
          <UnmatchedNotice unmatched={d.unmatched} className="mb-4" />
          <Card className="mb-5" data-testid="cats-hero">
            <div className="mb-3 flex flex-wrap items-center justify-between gap-x-4 gap-y-1 text-sm">
              <span className="flex min-w-0 items-center gap-2 font-semibold"><SideDot side="a" /><span className="truncate">{d.me.name}</span></span>
              <span className="text-[12px] text-muted">chance to win week {d.week}</span>
              <span className="flex min-w-0 items-center gap-2 font-semibold"><span className="truncate">{opp}</span><SideDot side="b" /></span>
            </div>
            <WinProbabilityBar fmt={chance} a={{ label: d.me.name, win: d.summary.p_win }} b={{ label: opp, win: 1 - d.summary.p_win - d.summary.p_tie }} />
            <p className="mt-3 text-sm" data-testid="cats-words">
              You would win about <span className="num font-bold">{chance(d.summary.p_win)}</span> of the time: {weeksIn10(d.summary.p_win)}.
              {d.summary.p_tie >= 0.015 && <> A tied week (<span className="num">{chance(d.summary.p_tie)}</span>) counts as half a win here.</>}
            </p>
            <dl className="mt-3 grid grid-cols-2 gap-4 border-t border-line pt-3 sm:grid-cols-3">
              <div><dt className="text-[12px] text-muted">Categories you win, on average</dt><dd className="num text-2xl font-bold">{p1(d.summary.exp_cats_won)} <span className="text-sm font-normal text-muted">of {d.summary.n_categories}</span></dd></div>
              <div><dt className="text-[12px] text-muted">Games left</dt><dd className="num text-2xl font-bold">{int(d.summary.games_left.mine)} <span className="text-sm font-normal text-muted">to {int(d.summary.games_left.opp)}</span></dd></div>
              <div className="col-span-2 sm:col-span-1">
                <dt className="text-[12px] text-muted">Categories to fight for</dt>
                <dd className="text-[15px] font-semibold">{swingNames.length ? swingNames.join(", ") : "None are close"}</dd>
              </div>
            </dl>
            <AssumptionsNote className="mt-3" lead="Assumes you start your best lineup each day." items={d.assumptions} />
          </Card>

          <section className="mb-6" aria-labelledby="cats-h">
            <SectionTitle
              title={<span id="cats-h">Category by category</span>}
              hint="Swing categories are the close ones where your moves matter most this week."
            />
            <Card className="overflow-hidden">
              {d.categories.length === 0
                ? <EmptyState title="No categories to show" className="border-0 shadow-none">This league has no categories the app can run yet.</EmptyState>
                : <ul className="divide-y divide-line" aria-label="Categories this week">{d.categories.map((r) => <CatRow key={r.key} r={r} me={d.me.name} opp={opp} />)}</ul>}
            </Card>
          </section>

          <Distribution dist={d.summary.cats_won_distribution} n={d.summary.n_categories} mine={d.summary.exp_cats_won} />
          <FmtDataNotes d={d} />
        </>
      )}
    </div>
  );
}
