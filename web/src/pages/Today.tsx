import { Link } from "react-router-dom";
import { AlertList } from "@/components/LineupAlerts";
import {
  AlertTriangle, ArrowRight, CheckCircle2, ChevronDown, History, Info, Link2, ListChecks, Scale, Sparkles, Trophy,
} from "lucide-react";
import { useApp } from "@/app/context";
import { useToday } from "@/app/hooks";
import type { LeagueSetting, TodayMove, TodayResponse } from "@/lib/types";
import { DASH, int, pct, plural, signed, signedPct } from "@/lib/format";
import { useTitle } from "@/lib/useTitle";
import { cn } from "@/lib/cn";
import { Badge, Card } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { CardSkeleton, EmptyState, ErrorState } from "@/components/ui/States";
import { PageHeader } from "@/components/ui/PageHeader";
import { PositionChip } from "@/components/player";
import { InjuryWatch } from "@/components/InjuryWatch";
import { InjuryDot, PlayerInjury } from "@/components/injury";
import { WinProbabilityBar } from "@/components/stats";

/** The move's worth in the league's unit, e.g. "+0.9% title odds" or "+4.4% win chance". */
function worth(m: { title_delta: number | null; win_delta: number | null }, unit: TodayResponse["unit"]) {
  const v = unit === "title" ? m.title_delta : m.win_delta;
  return v === null || v === undefined ? null : `${signedPct(v, 1)} ${unit === "title" ? "title odds" : "win chance"}`;
}

/** The other unit, shown smaller: this week's win chance under a title ranking and vice versa. */
function secondary(m: TodayMove, unit: TodayResponse["unit"]) {
  const v = unit === "title" ? m.win_delta : m.title_delta;
  if (v === null || v === undefined || Math.abs(v) < 0.0005) return null;
  return `${signedPct(v, 1)} ${unit === "title" ? "win chance this week" : "title odds"}`;
}

function MoveRow({ m, d }: { m: TodayMove; d: TodayResponse }) {
  const { sportHref } = useApp();
  const action =
    m.kind === "lineup"
      ? m.compare
        ? { to: sportHref("start-sit", { league: d.key, ids: m.compare.join(",") }), label: "Compare", icon: <Scale className="size-3.5" aria-hidden /> }
        : { to: sportHref("optimizer", { league: d.key }), label: "Lineup", icon: <ArrowRight className="size-3.5" aria-hidden /> }
      : m.kind === "stream"
        ? { to: sportHref("waivers", { league: d.key, view: "streamers" }), label: "Plan", icon: <ArrowRight className="size-3.5" aria-hidden /> }
        : { to: sportHref("waivers", { league: d.key }), label: "Waivers", icon: <ArrowRight className="size-3.5" aria-hidden /> };
  // A move that rounds to 0.0% says so in words instead of showing a bare "+0.0% win chance" that looks like a bug.
  const raw = d.unit === "title" ? m.title_delta : m.win_delta;
  const flat = raw !== null && raw !== undefined && Math.abs(raw) < 0.0005;
  const w = flat ? "No change to your odds" : worth(m, d.unit);
  const sub = secondary(m, d.unit);
  return (
    <li className="flex items-start gap-3 rounded-xl bg-surface-2 p-3">
      <PositionChip position={m.position} className="mt-0.5" />
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <span className="font-semibold">{m.title}</span>
          <InjuryDot id={m.out?.player_id} />
          {m.injury_swap && <Badge tone="bad">Injury swap</Badge>}
          {m.price && (
            <Badge tone="accent" title="FAAB bid: what players like him usually go for in leagues like yours. The figures in brackets are the usual low and high bid.">
              Expected FAAB bid ${m.price.mid} (${m.price.lo}–${m.price.hi})
            </Badge>
          )}
          {m.trend && <Badge tone="good" title={m.trend.why}>Role growing</Badge>}
        </div>
        <div className="mt-0.5 text-[13px] text-muted">{m.detail}</div>
        {m.out && <PlayerInjury id={m.out.player_id} className="mt-1" />}
        {m.alternatives && m.alternatives.length > 0 && (
          <div className="mt-1 text-[12px] text-subtle">
            Or: {m.alternatives.map((a) => `${a.title.replace(/^(Add|Stream) /, "")}${worth(a, d.unit) ? ` (${worth(a, d.unit)})` : ""}`).join(", ")}
          </div>
        )}
      </div>
      <div className="flex shrink-0 flex-col items-end gap-1.5 text-right">
        <span className={cn("num text-[14px] font-bold", m.value > 0 ? "text-good" : "text-muted")}>{w ?? `${signed(m.points)} pts`}</span>
        {sub && <span className="num text-[11px] text-subtle">{sub}</span>}
        <Link to={action.to}><Button size="sm" icon={action.icon}>{action.label}</Button></Link>
      </div>
    </li>
  );
}

function Header({ d }: { d: TodayResponse }) {
  const better = d.win !== null && d.optimized_win !== null && d.optimized_win - d.win >= 0.001;
  return (
    <div className="grid grid-cols-1 gap-3 sm:grid-cols-[1fr_auto] sm:items-end">
      <div className="min-w-0">
        <div className="text-[12px] font-medium uppercase tracking-wide text-muted">
          {d.opponent ? <>You vs <span className="text-fg">{d.opponent}</span></> : "No matchup this week"}
        </div>
        {d.win !== null ? (
          <div className="mt-1 flex flex-wrap items-baseline gap-x-3">
            <span className="num text-4xl font-bold leading-none tracking-tight">{pct(d.win)}</span>
            <span className="text-[13px] text-muted">
              win chance now
              {better && <> &rarr; <span className="num font-semibold text-good">{pct(d.optimized_win)}</span> with the lineup changes</>}
            </span>
          </div>
        ) : (
          <div className="num mt-1 text-2xl font-bold">{signed(d.optimized_proj - d.proj)} pts available</div>
        )}
      </div>
      {d.title !== null && (
        <div className="flex gap-4 text-right">
          <div>
            <div className="text-[11px] font-medium uppercase tracking-wide text-muted">Playoffs</div>
            <div className="num text-xl font-bold">{pct(d.playoff, 0)}</div>
          </div>
          <div>
            <div className="text-[11px] font-medium uppercase tracking-wide text-muted">Title</div>
            <div className="num text-xl font-bold text-accent">{pct(d.title, 1)}</div>
          </div>
        </div>
      )}
      {d.opponent && d.win !== null && (
        <WinProbabilityBar className="sm:col-span-2" size="sm" a={{ label: d.team, win: d.win }} b={{ label: d.opponent, win: 1 - d.win }} />
      )}
    </div>
  );
}

function LeagueToday({ league }: { league: LeagueSetting }) {
  const { sportHref } = useApp();
  const q = useToday(league.key);
  const d = q.data;
  const head = (
    <div className="mb-4 flex items-start justify-between gap-3">
      <div className="min-w-0">
        <h2 className="truncate text-base font-semibold tracking-tight">{league.name}</h2>
        <div className="mt-1 flex flex-wrap items-center gap-2">
          <Badge className="capitalize">{league.platform}</Badge>
          {d && <span className="truncate text-[12px] text-muted">{d.team}</span>}
          {d?.waiver_type === "FAAB" && d.faab_left !== null && <Badge>${int(d.faab_left)} FAAB left</Badge>}
        </div>
      </div>
      <Link to={sportHref("optimizer", { league: league.key })} className="shrink-0">
        <Button size="sm">Lineup</Button>
      </Link>
    </div>
  );
  if (q.isLoading) return <Card>{head}<CardSkeleton rows={4} className="border-0 p-0 shadow-none" /></Card>;
  if (q.isError) return <Card>{head}<ErrorState error={q.error} onRetry={() => q.refetch()} title="Could not build today's list" /></Card>;
  if (!d) return null;

  const top = d.moves.slice(0, d.top);
  const more = d.moves.slice(d.top);
  return (
    <Card className={cn("flex flex-col gap-4 transition-opacity", q.isFetching && "opacity-60")}>
      {head}
      <Header d={d} />

      {d.moves.length > 0 ? (
        <section aria-label="Do these">
          <div className="mb-2 flex items-center gap-2 text-[12px] font-semibold uppercase tracking-wide text-muted">
            <Sparkles className="size-3.5 text-accent" aria-hidden />Do these
          </div>
          <ul className="space-y-2">{top.map((m) => <MoveRow key={m.id} m={m} d={d} />)}</ul>
          {more.length > 0 && (
            <details className="group mt-2">
              <summary className="flex cursor-pointer list-none items-center gap-1.5 py-1.5 text-[13px] font-medium text-accent">
                <ChevronDown className="size-4 transition group-open:rotate-180" aria-hidden />
                {plural(more.length, "more idea")}
              </summary>
              <ul className="mt-2 space-y-2">{more.map((m) => <MoveRow key={m.id} m={m} d={d} />)}</ul>
            </details>
          )}
        </section>
      ) : (
        <div className="flex items-center gap-2.5 rounded-xl bg-good-soft p-3 text-[13px] text-good">
          <CheckCircle2 className="size-4 shrink-0" aria-hidden />
          <span><strong>All clear.</strong> Your lineup is set and no pickup moves your odds enough to be worth a move.</span>
        </div>
      )}

      {d.done.length > 0 && (
        <section aria-label="Done">
          <div className="mb-1.5 text-[12px] font-semibold uppercase tracking-wide text-muted">Done this week</div>
          <ul className="space-y-1">
            {d.done.map((x) => (
              <li key={x.id} className="flex items-center gap-2 text-[13px] text-muted">
                <CheckCircle2 className="size-4 shrink-0 text-good" aria-hidden /><span className="line-through decoration-line-strong">{x.title}</span>
              </li>
            ))}
          </ul>
        </section>
      )}

      {d.changes.length > 0 && (
        <section aria-label="What changed">
          <div className="mb-1.5 flex items-center justify-between gap-2">
            <span className="flex items-center gap-1.5 text-[12px] font-semibold uppercase tracking-wide text-muted"><History className="size-3.5" aria-hidden />What changed (24h)</span>
            <Link to={sportHref("changes", { league: d.key })} className="text-[12px] text-accent hover:underline">All changes</Link>
          </div>
          <ul className="space-y-1">
            {d.changes.map((c) => (
              <li key={c.player_id} className="flex items-center gap-2 text-[13px]">
                <PositionChip position={c.position} />
                <span className="truncate font-medium">{c.name}</span>
                <span className="truncate text-muted">{c.group === "opponent" ? "opponent · " : ""}{c.triggers[0] ?? c.parts[0]?.label ?? ""}</span>
                <span className={cn("num ml-auto shrink-0 font-semibold", c.delta > 0 ? "text-good" : "text-bad")}>{signed(c.delta)} pts</span>
              </li>
            ))}
          </ul>
        </section>
      )}

      {(d.unit_why || d.notes.length > 0) && (
        <div className="space-y-1.5 text-[12px] text-muted">
          {d.unit_why && <p className="flex items-start gap-1.5"><Info className="mt-0.5 size-3.5 shrink-0" aria-hidden />{d.unit_why}</p>}
          {d.notes.map((n) => <p key={n} className="flex items-start gap-1.5 text-warn"><AlertTriangle className="mt-0.5 size-3.5 shrink-0" aria-hidden />{n}</p>)}
        </div>
      )}
      <p className="text-[11px] text-subtle">
        {d.unit === "title"
          ? "Ranked by change in title odds"
          : "Ranked by change in this week's win chance"}
        {d.n_sims ? ` · ${int(d.n_sims)} season simulations` : ""}
        {d.leverage !== null && d.unit === "title" ? ` · a win this week is worth ${signedPct(d.leverage, 1)} title odds` : ""}
        {d.title === null ? ` · title odds ${DASH}` : ""}
      </p>
    </Card>
  );
}

export default function Today() {
  useTitle("Today");
  const { leagues, sport, season, week } = useApp();
  const mine = leagues; // already the active sport's
  return (
    <div className="fade-in">
      <PageHeader
        icon={<ListChecks className="size-5" aria-hidden />}
        title="Today"
        description={`${sport.name} · ${season}, week ${week}. What to do in each league right now, best first, each move priced by what it does to your title odds.`}
        meta={<Badge><Trophy className="size-3" aria-hidden />{plural(mine.length, "league")}</Badge>}
      />
      {mine.length === 0 ? (
        <EmptyState
          icon={<Link2 className="size-5" aria-hidden />}
          title="No leagues connected yet"
          action={<Link to="/leagues"><Button variant="primary">Connect a league</Button></Link>}
        >
          Add your Sleeper or ESPN league and Today will rank your lineup swaps, pickups and streamers by what they're worth.
        </EmptyState>
      ) : (
        <div className="space-y-4">
          <InjuryWatch />
          <AlertList />
          <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
            {mine.map((l) => <LeagueToday key={l.key} league={l} />)}
          </div>
        </div>
      )}
    </div>
  );
}
