import { useMemo } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { BarChart3, Link2 } from "lucide-react";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { useApp } from "@/app/context";
import { useAnalysis, useLeagueChoice, useNeeds } from "@/app/hooks";
import type { AnalysisResponse, AnalysisTeam } from "@/lib/types";
import { DASH, pts, signed } from "@/lib/format";
import { useTitle } from "@/lib/useTitle";
import { cn } from "@/lib/cn";
import { Badge, Card, SectionTitle } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { DataTable, type Column } from "@/components/ui/DataTable";
import { Select } from "@/components/ui/Form";
import { CardSkeleton, EmptyState, ErrorState } from "@/components/ui/States";
import { PageHeader } from "@/components/ui/PageHeader";
import { StatTile } from "@/components/stats";
import { NeedsTable } from "@/components/TeamNeeds";

/** Whole-percent formatter with "<1%" / ">99%" at the extremes. */
function pc(n: number | null | undefined): string {
  if (n === null || n === undefined || !Number.isFinite(n)) return DASH;
  if (n <= 0) return "0%";
  if (n >= 1) return "100%";
  if (n < 0.01) return "<1%";
  if (n > 0.99) return ">99%";
  return `${Math.round(n * 100)}%`;
}

const rec = (w: number, l: number, t: number) => `${w}-${l}${t ? `-${t}` : ""}`;
const LUCK_EPS = 0.05;

function LuckText({ v }: { v: number | null }) {
  if (v === null) return <span className="text-subtle">{DASH}</span>;
  if (Math.abs(v) < LUCK_EPS) return <span className="num text-subtle">0.0</span>;
  return <span className={cn("num font-semibold", v > 0 ? "text-good" : "text-bad")}>{signed(v)}</span>;
}

/** Expected seed = sum(seed * P(seed)). */
const expSeed = (t: AnalysisTeam) => t.seed_dist.reduce((s, p, i) => s + p * (i + 1), 0);

export default function Analyzer() {
  useTitle("League Analyzer");
  const { leagues, season, week } = useApp();
  const [params, setParams] = useSearchParams();
  const league = useLeagueChoice(params.get("lg"));
  const q = useAnalysis(league?.key);
  const d = q.data;
  const setLg = (v: string) =>
    setParams((p) => { const n = new URLSearchParams(p); n.set("lg", v); return n; }, { replace: true });

  const header = (
    <PageHeader
      icon={<BarChart3 className="size-5" aria-hidden />}
      title="League Analyzer"
      description={d
        ? `Week ${d.week} · ${d.n_sims.toLocaleString("en-US")} simulations · ${d.weeks_played} ${d.weeks_played === 1 ? "week" : "weeks"} played · seeding by ${d.seeding === "points" ? "points for" : "record"}${d.median_game ? " + median game" : ""}`
        : "Standings, luck and simulated playoff odds for every team in your league."}
      meta={<Badge>{season} &middot; Week {week}</Badge>}
    />
  );

  if (leagues.length === 0) {
    return (
      <div className="fade-in">{header}
        <EmptyState icon={<Link2 className="size-5" aria-hidden />} title="No saved leagues" action={<Link to="/leagues"><Button variant="primary">Connect a league</Button></Link>}>
          The analyzer needs a connected league to read standings and schedules.
        </EmptyState>
      </div>
    );
  }

  return (
    <div className="fade-in">
      {header}
      <div className="mb-4 flex flex-wrap items-center gap-2">
        <Select label="League" value={league?.key ?? ""} onChange={(e) => setLg(e.target.value)} className="w-full sm:w-64">
          {leagues.map((l) => <option key={l.key} value={l.key}>{l.name}</option>)}
        </Select>
      </div>

      {q.isLoading && (
        <div className="space-y-4" role="status" aria-live="polite">
          <p className="text-[13px] text-muted">Simulating the rest of the season&hellip; this can take about 15 seconds the first time.</p>
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4"><CardSkeleton rows={2} /><CardSkeleton rows={2} /><CardSkeleton rows={2} /><CardSkeleton rows={2} /></div>
          <CardSkeleton rows={10} />
        </div>
      )}
      {q.isError && <ErrorState error={q.error} onRetry={() => q.refetch()} title="Could not analyze this league" />}

      {d && (
        <div className={cn("min-w-0 space-y-5 transition-opacity", q.isFetching && "opacity-60")}>
          <Summary d={d} />
          <StandingsSection d={d} />
          <SeedSection d={d} />
          <NeedsSection leagueKey={league?.key} />
          <LuckSection d={d} />
          <WeeklySection d={d} />
          <p className="text-[12px] leading-relaxed text-muted">
            The rest of the regular season and the playoff bracket are simulated {d.n_sims.toLocaleString("en-US")} times using projected best lineups.
            Max PF (points for) is the best possible lineup from each week&rsquo;s roster. &ldquo;Vs. everyone&rdquo; is a team&rsquo;s record had it played every other team every week.
            Luck = actual wins &minus; the wins that record vs. everyone would predict.
          </p>
        </div>
      )}
    </div>
  );
}

const allIn = (d: AnalysisResponse) => d.playoff_teams >= d.n_teams;

function Summary({ d }: { d: AnalysisResponse }) {
  const me = d.teams.find((t) => t.team_id === d.my_team_id) ?? d.teams.find((t) => t.is_mine);
  if (!me) return null;
  const everyone = allIn(d);
  const topSeed = me.seed_dist.reduce((b, p, i) => (p > me.seed_dist[b] ? i : b), 0);
  const tiles = [
    <StatTile key="rec" label="Record" value={rec(me.wins, me.losses, me.ties)} sub={`Vs. everyone ${rec(me.ap_wins, me.ap_losses, me.ap_ties)}`} />,
    everyone
      ? <StatTile key="po" label="#1 seed" value={pc(me.seed_dist[0])} sub={`Most likely seed #${topSeed + 1} (${pc(me.seed_dist[topSeed])})`} />
      : <StatTile key="po" label="Playoff odds" value={pc(me.playoff_pct)} tone="accent" sub={`Proj ${pts(me.proj_wins)} wins`} />,
    ...(d.byes > 0 ? [<StatTile key="bye" label="Bye" value={pc(me.bye_pct)} sub={`Top ${d.byes} ${d.byes === 1 ? "seed" : "seeds"}`} />] : []),
    <StatTile key="champ" label="Champion" value={pc(me.champ_pct)} sub={`Final ${pc(me.final_pct)}`} />,
    <StatTile key="luck" label="Luck" value={me.luck === null ? DASH : signed(me.luck)}
      tone={me.luck === null || Math.abs(me.luck) < LUCK_EPS ? undefined : me.luck > 0 ? "good" : "bad"}
      sub={`${pts(me.wins)} wins vs ${pts(me.exp_wins)} expected`} />,
  ];
  return (
    <section aria-label="My team summary">
      <div className={cn("grid grid-cols-2 gap-3", tiles.length >= 5 ? "lg:grid-cols-5" : "lg:grid-cols-4")}>{tiles}</div>
      {everyone && <p className="mt-2 text-[12px] text-muted">Every team makes the playoffs in this league, so playoff odds are not shown. Seeding still decides the bracket.</p>}
    </section>
  );
}

function StandingsSection({ d }: { d: AnalysisResponse }) {
  const everyone = allIn(d);
  const columns = useMemo<Column<AnalysisTeam>[]>(() => {
    const c: Column<AnalysisTeam>[] = [
      {
        id: "team", header: "Team", width: 190, sticky: true, sort: (r) => r.name,
        cell: (r) => (
          <div className="min-w-0 leading-tight">
            <div className="truncate font-semibold">{r.name}</div>
            <div className="truncate text-[11px] text-subtle">{r.owner}</div>
          </div>
        ),
      },
      { id: "rec", header: "Record", width: 76, align: "right", descFirst: true, sort: (r) => r.wins + r.ties / 2 - r.losses / 1000, cell: (r) => <span className="num font-semibold">{rec(r.wins, r.losses, r.ties)}</span> },
      { id: "pf", header: "PF", title: "Points for", width: 78, align: "right", descFirst: true, sort: (r) => r.pf, cell: (r) => <span className="num">{pts(r.pf)}</span> },
      { id: "pa", header: "PA", title: "Points against", width: 78, align: "right", sort: (r) => r.pa, cell: (r) => <span className="num text-muted">{pts(r.pa)}</span> },
      { id: "avg", header: "Avg PF", width: 72, align: "right", descFirst: true, sort: (r) => r.avg_pf, cell: (r) => <span className="num">{pts(r.avg_pf)}</span> },
    ];
    if (d.has_max_pf) {
      c.push(
        { id: "max", header: "Max PF", title: "Best possible lineup from each week's roster", width: 82, align: "right", descFirst: true, sort: (r) => r.max_pf, cell: (r) => <span className="num text-muted">{pts(r.max_pf)}</span> },
        { id: "eff", header: "Eff", title: "Efficiency: PF / Max PF", width: 62, align: "right", descFirst: true, sort: (r) => r.efficiency, cell: (r) => <span className="num">{pc(r.efficiency)}</span> },
      );
    }
    c.push(
      { id: "ap", header: "Vs. everyone", title: "Record had the team played every other team every week", width: 92, align: "right", descFirst: true, sort: (r) => r.exp_wins, cell: (r) => <span className="num">{rec(r.ap_wins, r.ap_losses, r.ap_ties)}</span> },
      { id: "luck", header: "Luck", title: "Actual wins minus the wins its record vs. everyone predicts", width: 66, align: "right", descFirst: true, sort: (r) => r.luck, cell: (r) => <LuckText v={r.luck} /> },
      {
        id: "pw", header: "Proj W", title: "Simulated final wins (average, with the low and high end)", width: 92, align: "right", descFirst: true, sort: (r) => r.proj_wins,
        cell: (r) => (
          <div className="leading-tight">
            <div className="num font-semibold">{pts(r.proj_wins)}</div>
            <div className="num text-[11px] text-subtle">{Math.round(r.wins_p10)}&ndash;{Math.round(r.wins_p90)}</div>
          </div>
        ),
      },
    );
    if (!everyone) c.push({ id: "po", header: "Playoff", width: 76, align: "right", descFirst: true, sort: (r) => r.playoff_pct, cell: (r) => <span className="num font-semibold">{pc(r.playoff_pct)}</span> });
    if (d.byes > 0) c.push({ id: "bye", header: "Bye", width: 62, align: "right", descFirst: true, sort: (r) => r.bye_pct, cell: (r) => <span className="num">{pc(r.bye_pct)}</span> });
    c.push(
      { id: "champ", header: "Champ", width: 72, align: "right", descFirst: true, sort: (r) => r.champ_pct, cell: (r) => <span className="num font-bold text-accent">{pc(r.champ_pct)}</span> },
      { id: "str", header: "Strength", title: "Projected best-lineup points per remaining week", width: 84, align: "right", descFirst: true, sort: (r) => r.strength, cell: (r) => <span className="num">{pts(r.strength)}</span> },
      { id: "sos", header: "Schedule", title: "Remaining schedule difficulty: average projected points of remaining opponents (higher = tougher)", width: 70, align: "right", descFirst: true, sort: (r) => r.sos, cell: (r) => <span className="num text-muted">{pts(r.sos)}</span> },
    );
    return c;
  }, [d, everyone]);

  return (
    <section aria-labelledby="st-h">
      <SectionTitle title={<span id="st-h">Standings and odds</span>} hint="Click a column to sort. Schedule: higher means a tougher remaining schedule." />
      <div className="max-w-full min-w-0">
        <DataTable rows={d.teams} columns={columns} rowKey={(r) => r.team_id} rowHeight={52} dense caption="Standings and odds"
          defaultSort={{ id: "champ", dir: "desc" }} rowClassName={(r) => (r.is_mine ? "bg-accent-soft/60" : undefined)} />
      </div>
    </section>
  );
}

function SeedSection({ d }: { d: AnalysisResponse }) {
  const rows = useMemo(() => [...d.teams].sort((a, b) => expSeed(a) - expSeed(b)), [d]);
  const seeds = Array.from({ length: d.n_teams }, (_, i) => i + 1);
  const line = d.playoff_teams < d.n_teams ? d.playoff_teams : null;
  const edge = (s: number) => (line === s ? "border-r-2 border-r-accent" : "");
  return (
    <section aria-labelledby="seed-h">
      <SectionTitle title={<span id="seed-h">Seed odds</span>}
        hint={`Chance of finishing at each seed.${line ? ` The accent line marks the ${line}-team playoff cutoff.` : ""}${d.byes > 0 ? ` Seeds 1-${d.byes} get a first-round bye.` : ""}`} />
      <Card padded={false} className="overflow-x-auto" tabIndex={0} role="region" aria-label="Seed odds table, scrolls sideways">
        <table className="border-collapse text-[12px]" style={{ minWidth: 150 + d.n_teams * 40 }}>
          <caption className="sr-only">Probability of each final seed by team</caption>
          <thead>
            <tr>
              <th scope="col" className="sticky left-0 z-[1] h-9 w-[150px] min-w-[150px] bg-surface-2 px-3 text-left text-[11px] font-semibold uppercase tracking-wide text-muted">Team</th>
              {seeds.map((s) => (
                <th key={s} scope="col" className={cn("h-9 w-10 min-w-10 bg-surface-2 text-center text-[11px] font-semibold tracking-wide", s <= d.byes ? "text-accent" : "text-muted", edge(s))}
                  title={s <= d.byes ? `Seed ${s} (bye)` : `Seed ${s}`}>
                  {s}{s <= d.byes ? "*" : ""}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((t) => (
              <tr key={t.team_id} className="border-t border-line">
                <th scope="row" className={cn("sticky left-0 z-[1] max-w-[150px] truncate px-3 py-1.5 text-left text-[13px] font-semibold", t.is_mine ? "bg-accent-soft text-accent" : "bg-surface")}>
                  <span className="block truncate">{t.name}</span>
                </th>
                {seeds.map((s) => {
                  const p = t.seed_dist[s - 1] ?? 0;
                  const whole = Math.round(p * 100);
                  return (
                    <td key={s} className={cn("num h-9 text-center", edge(s))}
                      style={p > 0.002 ? { background: `color-mix(in srgb, var(--accent) ${Math.max(6, Math.round(p * 80))}%, transparent)` } : undefined}
                      title={`${t.name}: ${(p * 100).toFixed(1)}% to finish seed ${s}`}>
                      {whole >= 1 ? whole : ""}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
        {d.byes > 0 && <p className="px-3 py-2 text-[11px] text-muted">* bye seeds</p>}
      </Card>
    </section>
  );
}

function NeedsSection({ leagueKey }: { leagueKey: string | undefined }) {
  const q = useNeeds(leagueKey);
  return (
    <section aria-labelledby="needs-h">
      <SectionTitle title={<span id="needs-h">Roster strengths and needs</span>}
        hint="Each position's starters (flex and superflex included), ranked across the league. Needs: where an average starter would add more to that lineup than to most teams'. Can spare: valuable players the lineup barely needs, the natural trade chips." />
      <Card className="min-w-0">
        {q.data ? <NeedsTable data={q.data} /> : q.isError ? <p className="text-[13px] text-muted">Could not load roster needs.</p> : <CardSkeleton rows={6} />}
      </Card>
    </section>
  );
}

function LuckSection({ d }: { d: AnalysisResponse }) {
  const data = useMemo(() => [...d.teams].sort((a, b) => b.exp_wins - a.exp_wins).map((t) => ({ name: t.name, wins: t.wins + t.ties / 2, exp: t.exp_wins, luck: t.luck })), [d]);
  const height = Math.max(240, data.length * 40 + 50);
  return (
    <section aria-labelledby="luck-h">
      <SectionTitle title={<span id="luck-h">Luck</span>} hint="Actual wins against the wins each team's scoring predicts. A team whose actual bar is longer has been luckier than its scoring deserves." />
      <Card className="min-w-0">
        <div className="mb-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-[12px] text-muted">
          <span className="inline-flex items-center gap-1.5"><span className="inline-block size-2.5 rounded-full" style={{ background: "var(--side-a)" }} />Actual wins</span>
          <span className="inline-flex items-center gap-1.5"><span className="inline-block size-2.5 rounded-full" style={{ background: "var(--side-b)" }} />Expected from scoring</span>
        </div>
        <div style={{ height }} className="w-full" role="img" aria-label="Actual wins versus wins expected from scoring, by team">
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={data} layout="vertical" margin={{ top: 4, right: 12, bottom: 0, left: 0 }} barCategoryGap={8}>
              <CartesianGrid stroke="var(--chart-grid)" horizontal={false} />
              <XAxis type="number" tick={{ fill: "var(--chart-axis)", fontSize: 11 }} stroke="var(--chart-grid)" tickLine={false} />
              <YAxis type="category" dataKey="name" width={96} interval={0} tick={{ fill: "var(--chart-axis)", fontSize: 11 }} stroke="var(--chart-grid)" tickLine={false} axisLine={false}
                tickFormatter={(v: string) => (v.length > 14 ? `${v.slice(0, 13)}…` : v)} />
              <Tooltip
                cursor={{ fill: "var(--surface-2)" }}
                content={({ active, payload }) => {
                  if (!active || !payload?.length) return null;
                  const p = payload[0].payload as (typeof data)[number];
                  return (
                    <div className="rounded-lg border border-line-strong bg-surface px-3 py-2 text-[12px] shadow-card">
                      <div className="mb-1 font-semibold text-fg">{p.name}</div>
                      <div className="flex gap-3 text-muted">Actual wins<span className="num ml-auto font-semibold text-fg">{pts(p.wins)}</span></div>
                      <div className="flex gap-3 text-muted">Expected<span className="num ml-auto font-semibold text-fg">{pts(p.exp)}</span></div>
                      <div className="flex gap-3 text-muted">Luck<span className="ml-auto"><LuckText v={p.luck} /></span></div>
                    </div>
                  );
                }}
              />
              <Bar dataKey="wins" fill="var(--side-a)" radius={[0, 3, 3, 0]} barSize={11} isAnimationActive={false} />
              <Bar dataKey="exp" fill="var(--side-b)" radius={[0, 3, 3, 0]} barSize={11} isAnimationActive={false} />
            </BarChart>
          </ResponsiveContainer>
        </div>
      </Card>
    </section>
  );
}

function WeeklySection({ d }: { d: AnalysisResponse }) {
  const teams = useMemo(() => [...d.teams].sort((a, b) => b.wins - a.wins || b.pf - a.pf), [d]);
  if (d.weekly.length === 0) return null;
  return (
    <section aria-labelledby="wk-h">
      <SectionTitle title={<span id="wk-h">Weekly scores</span>} hint="Each week's high score is bold, the low score is muted." />
      <Card padded={false} className="overflow-x-auto" tabIndex={0} role="region" aria-label="Weekly scores table, scrolls sideways">
        <table className="border-collapse text-[13px]" style={{ minWidth: 170 + d.weekly.length * 62 }}>
          <caption className="sr-only">Weekly scores by team</caption>
          <thead>
            <tr>
              <th scope="col" className="sticky left-0 z-[1] h-9 w-[170px] min-w-[170px] bg-surface-2 px-3 text-left text-[11px] font-semibold uppercase tracking-wide text-muted">Team</th>
              {d.weekly.map((w) => <th key={w.week} scope="col" className="h-9 w-[62px] min-w-[62px] bg-surface-2 px-2 text-right text-[11px] font-semibold uppercase tracking-wide text-muted">W{w.week}</th>)}
            </tr>
          </thead>
          <tbody>
            {teams.map((t) => (
              <tr key={t.team_id} className="border-t border-line">
                <th scope="row" className={cn("sticky left-0 z-[1] max-w-[170px] px-3 py-1.5 text-left text-[13px] font-semibold", t.is_mine ? "bg-accent-soft text-accent" : "bg-surface")}>
                  <span className="block truncate">{t.name}</span>
                </th>
                {d.weekly.map((w) => {
                  const v = w.scores[t.team_id];
                  const all = Object.values(w.scores);
                  const hi = v !== undefined && v === Math.max(...all);
                  const lo = v !== undefined && v === Math.min(...all);
                  return <td key={w.week} className={cn("num px-2 py-1.5 text-right", hi ? "font-bold text-fg" : lo ? "text-subtle" : "text-muted")}>{v === undefined ? DASH : pts(v)}</td>;
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
    </section>
  );
}
