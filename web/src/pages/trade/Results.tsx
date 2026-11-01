import type { ReactNode } from "react";
import { AlertTriangle, CheckCircle2, Info, Lock, ThumbsDown, ThumbsUp, XCircle, UserPlus } from "lucide-react";
import type { TradeResponse, TradeSide, TradeTeamView, TradeWeekView } from "@/lib/types";
import { DASH, int, pts } from "@/lib/format";
import { cn } from "@/lib/cn";
import { Card, SectionTitle } from "@/components/ui/Card";
import { PositionChip } from "@/components/player";
import { StatTile } from "@/components/stats";
import { dir, dOdds, dProb, dPts, probText, PROB_EPS, PTS_EPS, toneClass, type Direction } from "./fmt";
import { buildVerdict, type Goal } from "./verdict";

type Tone = "good" | "bad" | "accent" | undefined;
const tileTone = (d: Direction): Tone => (d === "up" ? "good" : d === "down" ? "bad" : undefined);
const oddsText = (p: number) => `${(p * 100).toFixed(1)}%`;

// ---------------------------------------------------------------------------------------------- verdict

export function VerdictBanner({ t, goal }: { t: TradeResponse; goal: Goal }) {
  const v = buildVerdict(t, goal);
  const styles = {
    good: "border-good/40 bg-good-soft", bad: "border-bad/40 bg-bad-soft",
    warn: "border-warn/40 bg-warn-soft", neutral: "border-line-strong bg-surface-2",
  } as const;
  const Icon = v.tone === "good" ? CheckCircle2 : v.tone === "bad" ? XCircle : v.tone === "warn" ? AlertTriangle : Info;
  const color = v.tone === "good" ? "text-good" : v.tone === "bad" ? "text-bad" : v.tone === "warn" ? "text-warn" : "text-muted";
  const PartnerIcon = v.partnerTone === "bad" ? ThumbsDown : ThumbsUp;
  return (
    <div className={cn("rounded-xl border p-4", styles[v.tone])} role="status">
      <div className="flex items-start gap-3">
        <Icon className={cn("mt-0.5 size-5 shrink-0", color)} aria-hidden />
        <div className="min-w-0">
          <p className="text-[15px] font-semibold leading-snug sm:text-base">{v.headline}.</p>
          <p className="mt-1.5 flex items-start gap-1.5 text-[13px] text-muted">
            <PartnerIcon className={cn("mt-0.5 size-3.5 shrink-0", v.partnerTone === "good" ? "text-good" : v.partnerTone === "warn" ? "text-warn" : "text-bad")} aria-hidden />
            <span>{v.partner}</span>
          </p>
        </div>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------------------------- stat cards

function Group({ title, hint, children }: { title: string; hint?: ReactNode; children: ReactNode }) {
  return (
    <section>
      <SectionTitle title={title} hint={hint} className="!mb-2" />
      <div className="grid gap-3 sm:grid-cols-2">{children}</div>
    </section>
  );
}

const ptsTile = (label: string, before: number, after: number) => {
  const d = after - before;
  const direction = dir(d, PTS_EPS);
  return <StatTile label={label} value={pts(after)} tone={tileTone(direction)} delta={{ text: dPts(d), direction }} sub={`was ${pts(before)}`} />;
};

const probTile = (label: string, before: number | null, after: number | null, opts: { odds?: boolean; sub?: ReactNode } = {}) => {
  const fmt = opts.odds ? (p: number | null) => (p === null ? DASH : oddsText(p)) : probText;
  const d = before === null || after === null ? null : after - before;
  const direction = dir(d, PROB_EPS);
  return (
    <StatTile
      label={label} value={fmt(after)} tone={tileTone(direction)}
      delta={d === null ? undefined : { text: opts.odds ? dOdds(d) : dProb(d), direction }}
      sub={<>was {fmt(before)}{opts.sub && <> · {opts.sub}</>}</>}
    />
  );
};

function WeekCard({ title, w, names }: { title: string; w: TradeWeekView | undefined; names: Record<string, string> }) {
  if (!w) return null;
  const opp = w.opponent ? (names[w.opponent] ?? `Team ${w.opponent}`) : null;
  return (
    <Group title={`${title} (week ${w.week})`} hint={opp ? `vs ${opp}` : "Bye week"}>
      {ptsTile("Lineup projection", w.proj_before, w.proj_after)}
      {probTile("Win probability", w.win_before, w.win_after)}
    </Group>
  );
}

function RosCard({ v }: { v: TradeTeamView }) {
  const r = v.ros;
  return (
    <Group title="Rest of season" hint="Starting-lineup points, with the lineup re-optimized every week">
      {ptsTile("Total lineup pts", r.proj_before, r.proj_after)}
      {ptsTile("Regular season", r.reg_before, r.reg_after)}
      {ptsTile("Playoff weeks", r.playoffs_before, r.playoffs_after)}
    </Group>
  );
}

function SeasonCard({ v }: { v: TradeTeamView }) {
  const s = v.season;
  return (
    <Group title="Season odds" hint="Simulated with shared random numbers, so the deltas are the trade, not noise">
      {ptsTile("Projected wins", s.proj_wins_before, s.proj_wins_after)}
      {probTile("Playoff odds", s.playoff_pct_before, s.playoff_pct_after)}
      {probTile("Title odds", s.champ_pct_before, s.champ_pct_after, { odds: true })}
      {s.bye_pct_before !== null && s.bye_pct_after !== null && probTile("First-round bye", s.bye_pct_before, s.bye_pct_after)}
    </Group>
  );
}

/** My cards, ordered by the goal toggle. */
export function MyCards({ t, goal }: { t: TradeResponse; goal: Goal }) {
  const v = t.teams[t.me];
  if (!v) return null;
  const now = [
    <WeekCard key="tw" title="This week" w={v.this_week} names={t.team_names} />,
    <WeekCard key="nw" title="Next week" w={v.next_week} names={t.team_names} />,
  ];
  const later = [<RosCard key="ros" v={v} />, <SeasonCard key="season" v={v} />];
  return <div className="space-y-5">{goal === "now" ? [...now, ...later] : [...later, ...now]}</div>;
}

// ---------------------------------------------------------------------------------------------- partner

function Line({ label, before, after, delta, text }: { label: string; before: string; after: string; delta: number; text: string }) {
  return (
    <div className="flex items-baseline justify-between gap-3 py-1.5 text-[13px]">
      <span className="min-w-0 text-muted">{label}</span>
      <span className="num flex shrink-0 items-baseline gap-2">
        <span className="text-subtle">{before} {"→"} {after}</span>
        <span className={cn("w-14 text-right font-semibold", toneClass(dir(delta, 1e-9)))}>{text}</span>
      </span>
    </div>
  );
}

export function PartnerCard({ t }: { t: TradeResponse }) {
  const v = t.teams[t.partner];
  if (!v) return null;
  const name = t.team_names[t.partner] ?? "Partner";
  const w = v.this_week;
  const s = v.season;
  const d = (b: number, a: number) => a - b;
  return (
    <Card>
      <SectionTitle title={`${name}'s side`} hint="What the deal does to the other manager (green is good for them)" className="!mb-1" />
      <div className="divide-y divide-line">
        {w && <Line label={`Week ${w.week} lineup`} before={pts(w.proj_before)} after={pts(w.proj_after)} delta={d(w.proj_before, w.proj_after)} text={dPts(d(w.proj_before, w.proj_after))} />}
        {w && w.win_before !== null && w.win_after !== null && (
          <Line label={`Week ${w.week} win %`} before={probText(w.win_before)} after={probText(w.win_after)} delta={d(w.win_before, w.win_after)} text={dProb(d(w.win_before, w.win_after))} />
        )}
        <Line label="Rest-of-season pts" before={pts(v.ros.proj_before)} after={pts(v.ros.proj_after)} delta={d(v.ros.proj_before, v.ros.proj_after)} text={dPts(d(v.ros.proj_before, v.ros.proj_after))} />
        <Line label="Playoff odds" before={probText(s.playoff_pct_before)} after={probText(s.playoff_pct_after)} delta={d(s.playoff_pct_before, s.playoff_pct_after)} text={dProb(d(s.playoff_pct_before, s.playoff_pct_after))} />
        <Line label="Title odds" before={oddsText(s.champ_pct_before)} after={oddsText(s.champ_pct_after)} delta={d(s.champ_pct_before, s.champ_pct_after)} text={dOdds(d(s.champ_pct_before, s.champ_pct_after))} />
      </div>
    </Card>
  );
}

// ---------------------------------------------------------------------------------------------- value check

function SideList({ title, side, tone }: { title: string; side: TradeSide; tone: "a" | "b" }) {
  return (
    <div className="min-w-0">
      <div className="mb-1 flex items-center gap-1.5 text-[12px] font-medium uppercase tracking-wide text-muted">
        <span className="size-2 rounded-full" style={{ background: tone === "a" ? "var(--side-a)" : "var(--side-b)" }} />
        <span className="flex-1">{title}</span>
        <span className="w-12 text-right">Value</span>
        <span className="w-14 text-right">Market</span>
      </div>
      <ul className="divide-y divide-line">
        {side.players.map((p) => (
          <li key={p.platform_id} className="flex items-center gap-2 py-1.5 text-[13px]">
            <PositionChip position={p.position} />
            <span className="min-w-0 flex-1 truncate font-medium">{p.name}</span>
            <span className="num w-12 text-right" title="Our value (ROS points over the starter line)">{pts(p.value)}</span>
            <span className="num w-14 text-right text-muted" title="Market value (FantasyCalc)">{p.market === null ? DASH : int(p.market)}</span>
          </li>
        ))}
        <li className="flex items-center gap-2 py-1.5 text-[13px] font-bold">
          <span className="flex-1">Total</span>
          <span className="num w-12 text-right">{pts(side.value)}</span>
          <span className="num w-14 text-right">{int(side.market)}</span>
        </li>
      </ul>
    </div>
  );
}

export function ValueCard({ t }: { t: TradeResponse }) {
  const e = t.verdict.market_edge;
  const edge = Math.round(Math.abs(e) * 100);
  const valueDelta = t.you_get.value - t.you_give.value;
  return (
    <Card>
      <SectionTitle
        title="Value check"
        hint={<><strong className="font-semibold text-fg">Value</strong> is our rest-of-season points over the starter line at his position. <strong className="font-semibold text-fg">Market</strong> is FantasyCalc trade value (about 0 to 11000). They are different units, so compare each within itself.</>}
      />
      <div className="grid gap-5 sm:grid-cols-2">
        <SideList title="You give" side={t.you_give} tone="a" />
        <SideList title="You get" side={t.you_get} tone="b" />
      </div>
      <div className="mt-3 flex flex-wrap gap-x-5 gap-y-1 border-t border-line pt-3 text-[13px]">
        <span>Our value: <strong className={cn("num", toneClass(dir(valueDelta, PTS_EPS)))}>{dPts(valueDelta)} pts</strong> <span className="text-subtle">(get minus give)</span></span>
        <span>Market: <strong className={cn("num", toneClass(dir(e, 0.01)))}>{edge < 1 ? "even" : e > 0 ? `${edge}% in your favor` : `${edge}% in their favor`}</strong></span>
      </div>
    </Card>
  );
}

// ---------------------------------------------------------------------------------------------- weekly chart

/** Before/after lineup points per remaining week for my team, with the weekly delta on the right. No chart library needed. */
export function WeeklyChart({ t }: { t: TradeResponse }) {
  const weekly = t.teams[t.me]?.ros.weekly ?? [];
  if (weekly.length === 0) return null;
  const max = Math.max(...weekly.flatMap((w) => [w.before, w.after]), 1);
  return (
    <Card>
      <SectionTitle
        title="Your lineup, week by week"
        hint="Projected starting-lineup points before and after the trade"
        actions={
          <div className="flex items-center gap-3 text-[12px] text-muted">
            <span className="inline-flex items-center gap-1.5"><span className="h-2 w-4 rounded-full bg-line-strong" />Before</span>
            <span className="inline-flex items-center gap-1.5"><span className="h-2 w-4 rounded-full" style={{ background: "var(--side-a)" }} />After</span>
          </div>
        }
      />
      <ol className="space-y-2">
        {weekly.map((w) => {
          const d = w.after - w.before;
          return (
            <li key={w.week} className="flex items-center gap-2 text-[12px]" aria-label={`Week ${w.week}: ${pts(w.before)} before, ${pts(w.after)} after`}>
              <span className="num w-8 shrink-0 text-muted">W{w.week}</span>
              <div className="min-w-0 flex-1 space-y-0.5">
                <div className="h-1.5 rounded-full bg-line-strong" style={{ width: `${(w.before / max) * 100}%` }} />
                <div className="h-1.5 rounded-full" style={{ width: `${(w.after / max) * 100}%`, background: "var(--side-a)" }} />
              </div>
              <span className="num w-11 shrink-0 text-right text-muted">{pts(w.after)}</span>
              <span className={cn("num w-12 shrink-0 text-right font-semibold", toneClass(dir(d, PTS_EPS)))}>{dPts(d)}</span>
            </li>
          );
        })}
      </ol>
    </Card>
  );
}

// ---------------------------------------------------------------------------------------------- notes

export function Notes({ t }: { t: TradeResponse }) {
  const dropped = Object.entries(t.dropped).filter(([, names]) => names.length > 0);
  const added = Object.entries(t.added ?? {}).filter(([, names]) => names.length > 0);
  const lockedGet = t.you_get.players.filter((p) => p.locked_this_week);
  const lockedGive = t.you_give.players.filter((p) => p.locked_this_week);
  if (dropped.length + added.length + lockedGet.length + lockedGive.length === 0) return null;
  const partnerName = t.team_names[t.partner] ?? "your partner";
  return (
    <Card className="space-y-2 text-[13px]">
      {dropped.map(([id, names]) => (
        <p key={id} className="flex items-start gap-2">
          <AlertTriangle className="mt-0.5 size-4 shrink-0 text-warn" aria-hidden />
          <span><strong>{id === t.me ? "You" : (t.team_names[id] ?? `Team ${id}`)}</strong> must drop {names.join(", ")} to stay under the roster limit.</span>
        </p>
      ))}
      {added.map(([id, names]) => (
        <p key={`add-${id}`} className="flex items-start gap-2">
          <UserPlus className="mt-0.5 size-4 shrink-0 text-good" aria-hidden />
          <span><strong>{id === t.me ? "You" : (t.team_names[id] ?? `Team ${id}`)}</strong> {id === t.me ? "pick" : "picks"} up {names.join(", ")} with the open roster spot (the free agent who helps the lineup most; counted in the numbers above).</span>
        </p>
      ))}
      {lockedGet.length > 0 && (
        <p className="flex items-start gap-2">
          <Lock className="mt-0.5 size-4 shrink-0 text-subtle" aria-hidden />
          <span>{lockedGet.map((p) => p.name).join(", ")} already played this week, so he can't help you until next week.</span>
        </p>
      )}
      {lockedGive.length > 0 && (
        <p className="flex items-start gap-2">
          <Lock className="mt-0.5 size-4 shrink-0 text-subtle" aria-hidden />
          <span>{lockedGive.map((p) => p.name).join(", ")} already played this week, so he can't help {partnerName} until next week.</span>
        </p>
      )}
    </Card>
  );
}
