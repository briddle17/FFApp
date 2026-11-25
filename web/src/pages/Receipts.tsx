import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { ChevronDown, ClipboardCheck, History, Info, Link2, Trophy, UserPlus } from "lucide-react";
import { useApp } from "@/app/context";
import { useReceipts, useReceiptsBaseline } from "@/app/hooks";
import type { LeagueSetting, ReceiptsBaselineResponse, ReceiptCall, ReceiptPickup, ReceiptSeason, ReceiptVerdict, ReceiptWeek, ReceiptsResponse } from "@/lib/types";
import { DASH, int, pct, plural, pts, signed } from "@/lib/format";
import { useTitle } from "@/lib/useTitle";
import { cn } from "@/lib/cn";
import { Badge, Card } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { CardSkeleton, EmptyState, ErrorState } from "@/components/ui/States";
import { PageHeader } from "@/components/ui/PageHeader";
import { PositionChip } from "@/components/player";
import { useIsPhone } from "@/lib/useMedia";

type Tone = "good" | "bad" | "warn" | "neutral" | "accent";

const GRADE_TONE: Record<string, string> = {
  A: "text-good", B: "text-good", C: "text-warn", D: "text-bad", F: "text-bad",
};

const VERDICT_TONE: Record<ReceiptVerdict, Tone> = {
  same: "good", good_win: "good", good_loss: "neutral", poor_win: "warn", poor_loss_cost: "bad", poor_loss: "neutral",
};

function record(s: ReceiptSeason) {
  return `${s.wins}–${s.losses}${s.ties ? `–${s.ties}` : ""}`;
}

function Grade({ g, size = "lg" }: { g: string; size?: "lg" | "sm" }) {
  return (
    <span className={cn("num font-bold leading-none tracking-tight", GRADE_TONE[g] ?? "text-fg",
      size === "lg" ? "text-5xl" : "text-lg")}>{g}</span>
  );
}

function Stat({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return (
    <div className="rounded-xl bg-surface-2 p-3">
      <div className="text-[11px] font-medium uppercase tracking-wide text-muted">{label}</div>
      <div className="num mt-0.5 text-xl font-bold">{value}</div>
      {sub && <div className="text-[12px] text-muted">{sub}</div>}
    </div>
  );
}

function Summary({ d }: { d: ReceiptsResponse }) {
  const s = d.season_summary;
  if (!s) return null;
  const n = d.league.length;
  const median = d.league.length ? [...d.league].map((r) => r.bench).sort((a, b) => a - b)[Math.floor(n / 2)] : null;
  return (
    <div className="grid grid-cols-1 gap-3">
      <div className="flex items-center gap-4">
        <Grade g={s.grade} />
        <div className="min-w-0">
          <div className="text-[12px] font-medium uppercase tracking-wide text-muted">Season decision grade</div>
          <div className="text-[13px] text-muted">
            You gave up <span className="num font-semibold text-fg">{pct(s.given_up, 1)}</span> win chance a week at kickoff
            · <span className="font-semibold text-fg">{ordinal(s.rank)}</span> of {n} in the league
          </div>
        </div>
      </div>
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        <Stat label="Left at kickoff" value={`${pts(s.proj_gap)} pts`} sub="projected, per week" />
        <Stat label="You vs the model" value={`${s.vs_model.you}–${s.vs_model.model}`}
          sub={s.vs_model.same ? `${plural(s.vs_model.same, "week")} the same` : "in real points"} />
        <Stat label="Losses the lineup cost" value={int(s.losses_cost)} sub={`record ${record(s)}`} />
        <Stat label="Left on bench" value={`${pts(s.bench)} pts`} sub={median !== null ? `hindsight · league median ${pts(median)}` : "hindsight"} />
      </div>
    </div>
  );
}

function Baseline({ d, b, loading }: { d: ReceiptsResponse; b: ReceiptsBaselineResponse | undefined; loading: boolean }) {
  const now = d.season_summary;
  if (loading) return <p className="text-[12px] text-muted">Grading your earlier seasons in this league…</p>;
  if (!b || !now) return null;
  if (!b.baseline) {
    return (
      <p className="text-[12px] text-muted">
        No earlier seasons to compare with{b.skipped.length > 0 ? ` (${b.skipped.join(", ")} predate the model's test seasons or your team couldn't be matched)` : ""}.
        This season is your baseline.
      </p>
    );
  }
  const diff = b.baseline.given_up - now.given_up;  // > 0: you give up less now
  const better = Math.abs(diff) < 0.002 ? "about the same as" : diff > 0 ? "better than" : "worse than";
  const years = b.seasons.map((s) => s.season);
  const span = years.length > 1 ? `${Math.min(...years)}–${Math.max(...years)}` : `${years[0]}`;
  return (
    <section aria-label="Baseline" className="rounded-xl bg-surface-2 p-3">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="flex items-center gap-1.5 text-[12px] font-semibold uppercase tracking-wide text-muted">
          <History className="size-3.5" aria-hidden />Your baseline
        </span>
        <span className="text-[13px]">
          <Grade g={b.baseline.grade} size="sm" /> <span className="num">{pct(b.baseline.given_up, 1)}</span> a week in {span}
          {" "}&rarr; this season <Grade g={now.grade} size="sm" /> <span className="num">{pct(now.given_up, 1)}</span>:
          {" "}<span className={cn("font-semibold", diff > 0.002 ? "text-good" : diff < -0.002 ? "text-bad" : "text-fg")}>{better}</span> your baseline
        </span>
      </div>
      <ul className="mt-2 space-y-1">
        {b.seasons.map((s) => (
          <li key={s.season} className="num flex flex-wrap items-center gap-x-2 text-[12px] text-muted">
            <span className="w-10 font-semibold text-fg">{s.season}</span>
            <span className={cn("w-4 font-bold", GRADE_TONE[s.grade])}>{s.grade}</span>
            <span>{pct(s.given_up, 1)} given up · {ordinal(s.rank)} of {s.teams} · league median {pct(s.league_given_up, 1)} · {record(s)}</span>
            {s.name !== d.team && <span className="truncate text-subtle">as {s.name}</span>}
          </li>
        ))}
      </ul>
    </section>
  );
}

function ordinal(n: number) {
  const s = ["th", "st", "nd", "rd"], v = n % 100;
  return `${n}${s[(v - 20) % 10] || s[v] || s[0]}`;
}

function CallRow({ c }: { c: ReceiptCall }) {
  const a = c.started, b = c.over;
  const title = a && b ? <>Started <b>{a.name}</b> over {b.name}</>
    : a ? <>Started <b>{a.name}</b></>
      : b ? <>Left a slot empty; {b.name} was available</> : null;
  const label = c.result === "paid_off" ? "Paid off" : c.result === "cost" ? "Cost you" : "Even";
  return (
    <li className="flex items-start gap-3 py-2">
      <PositionChip position={(a ?? b)?.position} className="mt-0.5" />
      <div className="min-w-0 flex-1">
        <div className="text-[13px]">{title}</div>
        <div className="num text-[12px] text-muted">
          Projected {pts(a?.proj ?? 0)} vs {pts(b?.proj ?? 0)} · scored {pts(a?.actual ?? 0)} vs {pts(b?.actual ?? 0)}
          {a?.late_scratch && " · surprise scratch"}
        </div>
      </div>
      <Badge tone={c.result === "paid_off" ? "good" : c.result === "cost" ? "bad" : "neutral"}
        title={`${c.result === "cost" ? "Lost" : "Gained"} ${pts(Math.abs(c.real_gap))} real points against the model's pick`}>
        {label}
      </Badge>
    </li>
  );
}

function WeekRow({ w }: { w: ReceiptWeek }) {
  const result = w.won === null ? DASH : w.won === 1 ? "W" : w.won === 0 ? "L" : "T";
  return (
    <details className="group rounded-xl bg-surface-2">
      <summary className="flex cursor-pointer list-none items-center gap-3 p-3">
        <div className="w-8 shrink-0 text-center"><Grade g={w.grade} size="sm" /></div>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <span className="font-semibold">Week {w.week}</span>
            <Badge tone={VERDICT_TONE[w.verdict]}>{w.verdict_text}</Badge>
          </div>
          <div className="num mt-0.5 truncate text-[12px] text-muted">
            {result} {pts(w.act_started)}–{pts(w.opp_total)}{w.opponent_name ? ` vs ${w.opponent_name}` : ""}
            {w.win_started !== null && <> · {pct(w.win_started)} at kickoff{!w.same_lineup && <> (model {pct(w.win_model)})</>}</>}
          </div>
        </div>
        {!w.same_lineup && (
          <div className="shrink-0 text-right">
            <div className={cn("num text-[13px] font-semibold", w.real_gap > 0 ? "text-bad" : w.real_gap < 0 ? "text-good" : "text-muted")}>
              {signed(-w.real_gap)} pts
            </div>
            <div className="text-[11px] text-subtle">vs model</div>
          </div>
        )}
        <ChevronDown className="size-4 shrink-0 text-muted transition group-open:rotate-180" aria-hidden />
      </summary>
      <div className="border-t border-line px-3 pb-2">
        {w.calls.length > 0 ? (
          <ul className="divide-y divide-line">{w.calls.map((c, i) => <CallRow key={i} c={c} />)}</ul>
        ) : (
          <p className="py-2 text-[13px] text-muted">You started exactly the lineup the model would have.</p>
        )}
        <p className="pb-1 text-[12px] text-subtle">
          Projected {pts(w.proj_started)} vs the model's {pts(w.proj_model)} · best possible in hindsight {pts(w.act_best)}
        </p>
      </div>
    </details>
  );
}

function PickupRow({ p, horizon }: { p: ReceiptPickup; horizon: number }) {
  const agreed = p.edge_proj !== null && p.edge_proj > 0;
  return (
    <li className="flex items-start gap-3 rounded-xl bg-surface-2 p-3">
      <PositionChip position={p.player.position} className="mt-0.5" />
      <div className="min-w-0 flex-1">
        <div className="text-[13px]">
          <b>{p.player.name}</b>{p.drop ? <> for {p.drop.name}</> : null}
          <span className="text-muted"> · week {p.week}{p.bid ? ` · $${p.bid}` : ""}</span>
        </div>
        <div className="num text-[12px] text-muted">
          {pts(p.add_pts)} pts{p.drop ? ` vs ${pts(p.drop_pts)}` : ""} over {plural(p.weeks, "week")}
          {!p.complete && ` (of ${horizon})`}
          {p.starts > 0 ? ` · ${pts(p.started_pts)} in ${plural(p.starts, "start")} for you` : " · not started yet"}
        </div>
        {p.edge_proj !== null && p.drop && (
          <div className="text-[12px] text-subtle">
            At the time the model {agreed ? "agreed" : "preferred the drop"} ({signed(p.edge_proj)} pts that week)
          </div>
        )}
      </div>
      <Badge tone={p.result === "paid_off" ? "good" : p.result === "cost" ? "bad" : "neutral"}>
        {p.result === "paid_off" ? "Paid off" : p.result === "cost" ? "Didn't pay off" : "Even"}
      </Badge>
    </li>
  );
}

function LeagueTable({ d }: { d: ReceiptsResponse }) {
  const phone = useIsPhone();
  if (phone) {
    return (
      <ul className="space-y-2" aria-label="League table">
        {d.league.map((r) => (
          <li key={r.team_id} className={cn("rounded-xl border border-line p-3", r.team_id === d.team_id ? "border-accent/50 bg-accent-soft" : "bg-surface")}>
            <div className="flex items-center gap-2">
              <span className="num w-6 shrink-0 text-muted">{r.rank}</span>
              <span className="min-w-0 flex-1 truncate font-semibold">{r.name}</span>
              <span className={cn("text-lg font-bold", GRADE_TONE[r.grade])}><span className="sr-only">Grade </span>{r.grade}</span>
            </div>
            <dl className="mt-2 grid grid-cols-3 gap-2 border-t border-line pt-2 text-[13px]">
              <div><dt className="text-[11px] text-muted" title="Win chance given up at kickoff, per week">Win chance given up</dt><dd className="num font-semibold">{pct(r.given_up, 1)}</dd></div>
              <div><dt className="text-[11px] text-muted" title="Projected points left at kickoff, per week">Points left</dt><dd className="num font-semibold">{pts(r.proj_gap)}</dd></div>
              <div><dt className="text-[11px] text-muted">Record</dt><dd className="num font-semibold">{record(r)}</dd></div>
            </dl>
          </li>
        ))}
      </ul>
    );
  }
  return (
    <div className="overflow-x-auto" tabIndex={0} role="region" aria-label="League table, scrolls sideways">
      <table className="w-full text-[13px]">
        <thead>
          <tr className="text-left text-[11px] uppercase tracking-wide text-muted">
            <th className="py-1.5 pr-2 font-medium">#</th>
            <th className="py-1.5 pr-2 font-medium">Team</th>
            <th className="py-1.5 pr-2 text-center font-medium">Grade</th>
            <th className="py-1.5 pr-2 text-right font-medium" title="Win chance given up at kickoff, per week">Given up</th>
            <th className="py-1.5 pr-2 text-right font-medium" title="Projected points left at kickoff, per week">Left</th>
            <th className="py-1.5 text-right font-medium">Record</th>
          </tr>
        </thead>
        <tbody>
          {d.league.map((r) => (
            <tr key={r.team_id} className={cn("border-t border-line", r.team_id === d.team_id && "bg-accent-soft font-semibold")}>
              <td className="num py-1.5 pr-2 text-muted">{r.rank}</td>
              <td className="max-w-[12rem] truncate py-1.5 pr-2">{r.name}</td>
              <td className="py-1.5 pr-2 text-center"><span className={cn("font-bold", GRADE_TONE[r.grade])}>{r.grade}</span></td>
              <td className="num py-1.5 pr-2 text-right">{pct(r.given_up, 1)}</td>
              <td className="num py-1.5 pr-2 text-right">{pts(r.proj_gap)}</td>
              <td className="num py-1.5 text-right">{record(r)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function SectionLabel({ children, icon }: { children: ReactNode; icon?: ReactNode }) {
  return <div className="mb-2 flex items-center gap-1.5 text-[12px] font-semibold uppercase tracking-wide text-muted">{icon}{children}</div>;
}

function LeagueReceipts({ league }: { league: LeagueSetting }) {
  const q = useReceipts(league.key);
  const bq = useReceiptsBaseline(q.data ? league.key : null);  // after this season, so it never delays the page
  const d = q.data;
  const head = (
    <div className="mb-4 flex items-start justify-between gap-3">
      <div className="min-w-0">
        <h2 className="truncate text-base font-semibold tracking-tight">{league.name}</h2>
        <div className="mt-1 flex flex-wrap items-center gap-2">
          <Badge className="capitalize">{league.platform}</Badge>
          {d && <span className="truncate text-[12px] text-muted">{d.team}</span>}
        </div>
      </div>
    </div>
  );
  if (league.platform !== "sleeper") {
    return <Card>{head}<p className="text-[13px] text-muted">Receipts read past weeks from Sleeper. ESPN leagues aren't supported yet.</p></Card>;
  }
  if (q.isLoading) return <Card>{head}<CardSkeleton rows={5} className="border-0 p-0 shadow-none" /></Card>;
  if (q.isError) return <Card>{head}<ErrorState error={q.error} onRetry={() => q.refetch()} title="Could not build your receipts" /></Card>;
  if (!d) return null;
  if (d.weeks.length === 0) {
    return <Card>{head}<p className="text-[13px] text-muted">No finished weeks yet. Your first receipt comes after week 1.</p></Card>;
  }
  const [latest, ...earlier] = d.weeks;
  return (
    <Card className={cn("flex flex-col gap-5 transition-opacity", q.isFetching && "opacity-60")}>
      {head}
      <Summary d={d} />
      <Baseline d={d} b={bq.data} loading={bq.isLoading} />

      <section aria-label="Weeks">
        <SectionLabel>Your weeks</SectionLabel>
        <div className="space-y-2">
          <WeekRow w={latest} />
          {earlier.length > 0 && (
            <details className="group/more">
              <summary className="flex cursor-pointer list-none items-center gap-1.5 py-1.5 text-[13px] font-medium text-accent">
                <ChevronDown className="size-4 transition group-open/more:rotate-180" aria-hidden />
                {plural(earlier.length, "earlier week")}
              </summary>
              <div className="mt-2 space-y-2">{earlier.map((w) => <WeekRow key={w.week} w={w} />)}</div>
            </details>
          )}
        </div>
      </section>

      {d.pickups.length > 0 && (
        <section aria-label="Pickups">
          <SectionLabel icon={<UserPlus className="size-3.5" aria-hidden />}>Your pickups, over their next {d.horizon} weeks</SectionLabel>
          <ul className="space-y-2">{d.pickups.slice(0, 5).map((p, i) => <PickupRow key={i} p={p} horizon={d.horizon} />)}</ul>
          {d.pickups.length > 5 && (
            <details className="group/pk mt-2">
              <summary className="flex cursor-pointer list-none items-center gap-1.5 py-1.5 text-[13px] font-medium text-accent">
                <ChevronDown className="size-4 transition group-open/pk:rotate-180" aria-hidden />
                {plural(d.pickups.length - 5, "more pickup")}
              </summary>
              <ul className="mt-2 space-y-2">{d.pickups.slice(5).map((p, i) => <PickupRow key={i} p={p} horizon={d.horizon} />)}</ul>
            </details>
          )}
        </section>
      )}

      <section aria-label="League">
        <SectionLabel icon={<Trophy className="size-3.5" aria-hidden />}>The league's decisions</SectionLabel>
        <LeagueTable d={d} />
      </section>

      <p className="flex items-start gap-1.5 text-[12px] text-muted">
        <Info className="mt-0.5 size-3.5 shrink-0" aria-hidden />
        Graded on what was known at kickoff: the model's pre-game projections, with players already ruled out at zero.
        A good call can still lose. The grade is the win chance your lineup gave up against the model's
        ({int(d.n_sims)} simulations of each matchup). Bench points in hindsight are shown, but they don't count.
        {d.missing_weeks.length > 0 && ` Weeks ${d.missing_weeks.join(", ")} couldn't be graded.`}
      </p>
    </Card>
  );
}

export default function Receipts() {
  useTitle("Receipts");
  const { leagues, sport, season, week } = useApp();
  return (
    <div className="fade-in">
      <PageHeader
        icon={<ClipboardCheck className="size-5" aria-hidden />}
        title="Receipts"
        description={`${sport.name} · ${season}, through week ${week - 1}. Your lineup calls and pickups, graded on what was known at kickoff, not on how the games went.`}
        meta={<Badge><Trophy className="size-3" aria-hidden />{plural(leagues.length, "league")}</Badge>}
      />
      {leagues.length === 0 ? (
        <EmptyState
          icon={<Link2 className="size-5" aria-hidden />}
          title="No leagues connected yet"
          action={<Link to="/leagues"><Button variant="primary">Connect a league</Button></Link>}
        >
          Add your Sleeper league and Receipts will grade every week you've played.
        </EmptyState>
      ) : (
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
          {leagues.map((l) => <LeagueReceipts key={l.key} league={l} />)}
        </div>
      )}
    </div>
  );
}
