import { Link } from "react-router-dom";
import { AlertList } from "@/components/LineupAlerts";
import { AlertTriangle, ArrowRight, CheckCircle2, LayoutDashboard, Link2, Sparkles, Swords } from "lucide-react";
import { useApp } from "@/app/context";
import { useDashboard } from "@/app/hooks";
import type { DashboardCard } from "@/lib/types";
import { pct, plural, pts, signed, signedPct } from "@/lib/format";
import { useTitle } from "@/lib/useTitle";
import { Badge, Card } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { CardSkeleton, EmptyState, ErrorState } from "@/components/ui/States";
import { PageHeader } from "@/components/ui/PageHeader";
import { InjuryTag, PositionChip } from "@/components/player";
import { SideDot, StatTile, WinProbabilityBar } from "@/components/stats";

function LeagueCard({ card }: { card: DashboardCard }) {
  const { sportHref } = useApp();
  const t = card.my_team;
  const opt = sportHref("optimizer", { lg: card.key });
  const mu = sportHref("matchups", { lg: card.key });

  const head = (
    <div className="mb-4 flex items-start justify-between gap-3">
      <div className="min-w-0">
        <h2 className="truncate text-base font-semibold tracking-tight">{card.name}</h2>
        <div className="mt-1 flex items-center gap-2"><Badge className="capitalize">{card.platform}</Badge></div>
      </div>
      <Link to={mu} className="shrink-0"><Button size="sm" icon={<Swords className="size-3.5" aria-hidden />}>All matchups</Button></Link>
    </div>
  );

  if (card.error) {
    return (
      <Card>
        {head}
        <div className="flex items-start gap-2 rounded-lg bg-bad-soft p-3 text-[13px] text-bad" role="alert">
          <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden /><span>{card.error}</span>
        </div>
      </Card>
    );
  }
  if (!t) {
    return (
      <Card>
        {head}
        <p className="text-[13px] text-muted">We couldn't find your team in this league. Set your Sleeper username on the Leagues page so it can be matched.</p>
      </Card>
    );
  }

  const winGain = t.win !== null && t.optimized_win !== null ? t.optimized_win - t.win : 0;
  const ptsGain = t.optimized_proj - t.proj;

  return (
    <Card className="flex flex-col">
      {head}
      <div className="grid grid-cols-[1fr_auto_1fr] items-end gap-3">
        <div className="min-w-0">
          <div className="flex items-center gap-1.5 text-[13px] text-muted"><SideDot side="a" /><span className="truncate font-medium text-fg">{t.name}</span></div>
          <div className="num mt-1 text-3xl font-bold leading-none tracking-tight">{pts(t.proj)}</div>
          <div className="mt-1 text-[12px] text-subtle">projected points</div>
        </div>
        <div className="pb-1 text-[11px] font-bold uppercase tracking-widest text-subtle">vs</div>
        <div className="min-w-0 text-right">
          <div className="flex items-center justify-end gap-1.5 text-[13px] text-muted"><span className="truncate font-medium text-fg">{t.opponent ?? "Bye week"}</span><SideDot side="b" /></div>
          {t.opponent_proj != null && (
            <div className="num mt-1 text-3xl font-bold leading-none tracking-tight">{pts(t.opponent_proj)}</div>
          )}
          <div className="mt-1 text-[12px] text-subtle">{t.opponent_proj != null ? "opponent projected" : "this week's opponent"}</div>
        </div>
      </div>

      {t.opponent && (
        <WinProbabilityBar className="mt-4" a={{ label: t.name, win: t.win }} b={{ label: t.opponent, win: t.win === null ? null : 1 - t.win }} />
      )}

      <div className="mt-5 border-t border-line pt-4">
        {t.n_moves > 0 ? (
          <div className="flex flex-wrap items-center gap-3">
            <div className="flex min-w-0 flex-1 items-start gap-2.5">
              <span className="mt-0.5 grid size-7 shrink-0 place-items-center rounded-full bg-good-soft text-good"><Sparkles className="size-4" aria-hidden /></span>
              <div className="min-w-0 text-[13px]">
                <div className="font-semibold">{plural(t.n_moves, "lineup improvement")} available</div>
                <div className="num text-muted">
                  <span className="font-semibold text-good">{signed(ptsGain)} pts</span>
                  {t.win !== null && <> &middot; <span className="font-semibold text-good">{signedPct(winGain, 1)} win</span> ({pct(t.win)} &rarr; {pct(t.optimized_win)})</>}
                </div>
              </div>
            </div>
            <Link to={opt}><Button variant="primary" size="sm" icon={<ArrowRight className="size-3.5" aria-hidden />}>Optimize lineup</Button></Link>
          </div>
        ) : (
          <div className="flex items-center gap-2.5 text-[13px] text-muted">
            <CheckCircle2 className="size-4 text-good" aria-hidden />
            Your lineup is already optimal for this week.
            <Link to={opt} className="ml-auto text-accent hover:underline">Details</Link>
          </div>
        )}
        {t.alerts.length > 0 && (
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <span className="text-[12px] font-medium text-muted">Needs attention</span>
            {t.alerts.map((a, i) => (
              <span key={i} className="inline-flex items-center gap-1.5 rounded-full border border-line-strong bg-surface-2 py-1 pl-1.5 pr-2 text-[12px]">
                <PositionChip position={a.position} />
                <span className="font-medium">{a.name}</span>
                <InjuryTag status={a.injury} />
              </span>
            ))}
          </div>
        )}
      </div>
    </Card>
  );
}

export default function Dashboard() {
  useTitle("Dashboard");
  const { sport, season, week, sportHref } = useApp();
  const q = useDashboard();
  const cards = q.data?.leagues ?? [];
  const mine = cards.filter((c) => c.my_team);
  const totalMoves = mine.reduce((s, c) => s + (c.my_team?.n_moves ?? 0), 0);
  const alerts = mine.reduce((s, c) => s + (c.my_team?.alerts.length ?? 0), 0);

  return (
    <div className="fade-in">
      <PageHeader
        icon={<LayoutDashboard className="size-5" aria-hidden />}
        title="Dashboard"
        description={`${sport.name} · ${season} season, week ${week}. Where each of your leagues stands this week.`}
        actions={<Link to={sportHref("projections")}><Button>Browse projections</Button></Link>}
      />
      {q.isLoading && (
        <div className="grid gap-4 lg:grid-cols-2"><CardSkeleton rows={5} /><CardSkeleton rows={5} /></div>
      )}
      {q.isError && <ErrorState error={q.error} onRetry={() => q.refetch()} />}
      {q.data && cards.length === 0 && (
        <EmptyState
          icon={<Link2 className="size-5" aria-hidden />}
          title="No leagues connected yet"
          action={<Link to="/leagues"><Button variant="primary">Connect a league</Button></Link>}
        >
          Add your Sleeper or ESPN league to see win probabilities, lineup improvements and injury alerts here.
        </EmptyState>
      )}
      {q.data && cards.length > 0 && (
        <div className="space-y-4">
          <AlertList />
          {mine.length > 0 && (
            <div className="grid grid-cols-2 gap-2 sm:gap-3">
              <StatTile label="Leagues" value={cards.length} sub="saved" />
              <StatTile label="Improvements" value={totalMoves} sub={alerts > 0 ? plural(alerts, "starter alert") : "no starter alerts"} tone={totalMoves > 0 ? "accent" : undefined} />
            </div>
          )}
          <div className="grid gap-4 lg:grid-cols-2">
            {cards.map((c) => <LeagueCard key={c.key} card={c} />)}
          </div>
        </div>
      )}
    </div>
  );
}
