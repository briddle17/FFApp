import { useMemo, useState } from "react";
import { ArrowRight, Info, Loader2, Search, Shield, Shuffle, Sparkles, Target } from "lucide-react";
import { useNeeds, useTradeFind } from "@/app/hooks";
import type {
  FindDepth, FindFairness, FindMode, FoundAccept, FoundMetrics, FoundPlayer, FoundScenario, FoundTrade, Objective, ObjectiveLevel,
  RosterValueRow, TradeFindIn,
} from "@/lib/types";
import { NeedsCard, ROLE_LABEL } from "@/components/TeamNeeds";
import { DASH, pct, plural, pts } from "@/lib/format";
import { cn } from "@/lib/cn";
import { Badge, Card } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { Field, Segmented, Select, Switch, ToggleChip } from "@/components/ui/Form";
import { CardSkeleton, ErrorState } from "@/components/ui/States";
import { PositionChip } from "@/components/player";
import { RosterColumn } from "./Builder";
import { dOdds, dPts, dProb, dir, PROB_EPS, PTS_EPS, toneClass } from "./fmt";

const MAX_MARKED = 5;
const WANT_POS = ["QB", "RB", "WR", "TE"];

type Kind = "prob" | "odds" | "pts";
const METRICS: { key: Objective; label: string; short: string; kind: Kind; hint: string }[] = [
  { key: "this_week", label: "Win this week", short: "Win this wk", kind: "prob", hint: "Your chance to win this week's matchup" },
  { key: "playoff_odds", label: "Playoff odds", short: "Playoffs", kind: "odds", hint: "Chance to make the playoffs, from the full season simulation" },
  { key: "champ_odds", label: "Title odds", short: "Title", kind: "odds", hint: "Chance to win the championship" },
  { key: "ros", label: "Rest-of-season points", short: "ROS pts", kind: "pts", hint: "Projected starting-lineup points over every remaining week" },
  { key: "playoff_pts", label: "Playoff-week points", short: "Playoff pts", kind: "pts", hint: "Projected lineup points in the fantasy playoff weeks only" },
  { key: "floor", label: "Floor (bad weeks)", short: "Floor", kind: "pts", hint: "Your score in a bad week (a bad week for you), averaged over the remaining weeks" },
  { key: "ceiling", label: "Boom (big weeks)", short: "Boom", kind: "pts", hint: "Your score in a big week (a big week for you), averaged over the remaining weeks" },
];
const METRIC = Object.fromEntries(METRICS.map((m) => [m.key, m])) as Record<Objective, (typeof METRICS)[number]>;

type Levels = Partial<Record<Objective, ObjectiveLevel>>;
const PRESETS: { id: string; label: string; levels: Levels; hint: string }[] = [
  { id: "balanced", label: "Balanced", levels: { ros: "want", playoff_odds: "want", champ_odds: "priority" }, hint: "Title odds first, with playoff odds and season points" },
  { id: "win_now", label: "Win this week", levels: { this_week: "priority", playoff_odds: "protect", ros: "protect" }, hint: "This week's matchup, without hurting the rest of the season" },
  { id: "title", label: "Title push", levels: { champ_odds: "priority", playoff_pts: "want", playoff_odds: "protect" }, hint: "Built for the playoff weeks, without risking getting in" },
  { id: "playoffs", label: "Make the playoffs", levels: { playoff_odds: "priority", this_week: "want" }, hint: "Getting in is what matters" },
  { id: "floor", label: "Raise my floor", levels: { floor: "priority", ros: "protect" }, hint: "Fewer disaster weeks, without losing points overall" },
  { id: "ceiling", label: "Boom potential", levels: { ceiling: "priority", champ_odds: "want" }, hint: "Bigger spike weeks, the kind that win titles as an underdog" },
];
const LEVELS: { value: ObjectiveLevel; label: string }[] = [
  { value: "off", label: "Off" }, { value: "protect", label: "Protect" }, { value: "want", label: "Want" }, { value: "priority", label: "Priority" },
];
const FAIRNESS: { value: FindFairness; label: string; hint: string }[] = [
  { value: "realistic", label: "Realistic", hint: "Fair on the trade market, and their starting lineup loses no more than 15 points the rest of the way." },
  { value: "win_win", label: "Win-win", hint: "Fair on the trade market, and their lineup gets better too. The easiest deals to get accepted." },
  { value: "market", label: "Market only", hint: "Fair on the trade market, however much it hurts their lineup. They may still say yes." },
];
const DEPTHS: { value: FindDepth; label: string; hint: string }[] = [
  { value: "quick", label: "Quick", hint: "Simulates the 30 most promising deals (about 3 seconds)" },
  { value: "standard", label: "Standard", hint: "Simulates the 60 most promising deals (about 5 seconds)" },
  { value: "deep", label: "Deep", hint: "Simulates the 150 most promising deals with more simulations (about 10 seconds)" },
];

const same = (a: Levels, b: Levels) => METRICS.every((m) => (a[m.key] ?? "off") === (b[m.key] ?? "off"));

function fmtDelta(kind: Kind, d: number | null | undefined) {
  return kind === "pts" ? dPts(d) : kind === "odds" ? dOdds(d) : dProb(d);
}
function fmtAbs(kind: Kind, v: number | null | undefined) {
  return kind === "pts" ? pts(v) : v == null ? DASH : pct(v, kind === "odds" ? 1 : 0);
}

type Open = (partner: string, give: string[], get: string[]) => void;

/** One metric: delta big, before -> after on hover. Chosen objectives are highlighted. */
function MetricCell({ k, m, level }: { k: Objective; m: FoundMetrics; level?: ObjectiveLevel }) {
  const def = METRIC[k];
  let d = m[k]?.delta;
  let label = def.short;
  let kind = def.kind;
  if (k === "this_week" && d == null && m.this_week_pts?.delta != null) {
    d = m.this_week_pts.delta; label = "This wk pts"; kind = "pts"; // no head-to-head game this week
  }
  const direction = dir(d, kind === "pts" ? PTS_EPS : PROB_EPS);
  const before = k === "this_week" && kind === "pts" ? m.this_week_pts : m[k];
  const chosen = level === "want" || level === "priority";
  return (
    <div
      className={cn("min-w-0 rounded-md px-2 py-1.5", chosen ? "bg-accent-soft/60 ring-1 ring-accent/40" : level === "protect" ? "bg-surface-2" : "")}
      title={`${def.hint}${before?.before != null ? `: ${fmtAbs(kind, before.before)} -> ${fmtAbs(kind, before.after)}` : ""}`}
    >
      <div className={cn("num text-[15px] font-bold leading-tight", toneClass(direction))}>{fmtDelta(kind, d)}</div>
      <div className="flex items-center gap-1 truncate text-[11px] text-muted">
        {level === "protect" && <Shield className="size-3 shrink-0" aria-label="protected" />}
        {level === "priority" && <Target className="size-3 shrink-0 text-accent" aria-label="priority" />}
        {label}
      </div>
    </div>
  );
}

/** All seven metrics, the ones you asked for first. */
function MetricGrid({ m, levels }: { m: FoundMetrics; levels: Levels }) {
  const rank = (k: Objective) => ({ priority: 0, want: 1, protect: 2, off: 3 })[levels[k] ?? "off"];
  const keys = [...METRICS.map((x) => x.key)].sort((a, b) => rank(a) - rank(b));
  return (
    <div className="grid grid-cols-4 gap-1.5 lg:grid-cols-7">
      {keys.map((k) => <MetricCell key={k} k={k} m={m} level={levels[k]} />)}
    </div>
  );
}

const LIKELY = {
  yes: { text: "Likely yes", tone: "good" as const },
  maybe: { text: "Maybe", tone: "warn" as const },
  no: { text: "Likely no", tone: "bad" as const },
};

/** Will they accept: the deal valued for their roster, with the reasons. */
function Accept({ a }: { a: FoundAccept }) {
  const who = (xs: FoundAccept["they_get"]) => xs.map((p) => `${p.name} (${ROLE_LABEL[p.role]} ${Math.round(p.fit * 100)}%)`).join(", ");
  return (
    <p className="text-[12px] text-muted"
      title="Each player valued for their roster: market value x what a player in that role is worth to them (starter near 100%, flex less, bench 25%, up to 125% for a starter at a position they badly need), adjusted for how well the rest of their roster covers him. Yes at 1.05x, or 0.95x when their projected lineup and title odds improve; maybe at 0.9x.">
      Their side: <span className="num font-semibold text-fg">{a.ratio.toFixed(2)}x</span> by their roster.
      {" "}They get {who(a.they_get)}; they give {who(a.they_give)}.
      {a.fills.length > 0 && <> Fills their {a.fills.join("/")} need.</>}
    </p>
  );
}

function LikelyBadge({ a }: { a: FoundAccept | null }) {
  if (!a) return null;
  const l = LIKELY[a.likely];
  return <Badge tone={l.tone} title="Would they accept? Judged by what the deal is worth to their roster and what it does to their lineup">{l.text}</Badge>;
}

function Them({ m, name }: { m: FoundMetrics; name: string }) {
  const part = (k: Objective) => {
    const d = m[k]?.delta;
    const def = METRIC[k];
    return <span className={cn("num", toneClass(dir(d, def.kind === "pts" ? PTS_EPS : PROB_EPS)))}>{fmtDelta(def.kind, d)}</span>;
  };
  return (
    <p className="text-[12px] text-muted">
      {name}: {part("ros")} ROS pts · {part("playoff_odds")} playoffs · {part("champ_odds")} title
    </p>
  );
}

function marketLabel(edge: number): { text: string; tone: "neutral" | "good" | "warn" } {
  const p = Math.round(Math.abs(edge) * 100);
  if (p < 5) return { text: "Even on market", tone: "neutral" };
  return edge > 0 ? { text: `You win market +${p}%`, tone: "good" } : { text: `You pay ${p}% extra`, tone: "warn" };
}

function FitBadge({ score }: { score: number }) {
  return (
    <Badge tone={score > 0.05 ? "accent" : score < -0.05 ? "bad" : "neutral"}
      title="How well the deal matches what you asked for: weight x change / unit, summed (1 unit = 3% this-week win = 2% playoff odds = 1% title odds = 10 ROS pts = 5 playoff pts = 0.5 pts/week of floor or boom; Priority counts 2.5x)">
      Fit {score > 0 ? "+" : ""}{score.toFixed(1)}
    </Badge>
  );
}

function Players({ title, players, tone }: { title: string; players: FoundPlayer[]; tone: "a" | "b" }) {
  return (
    <div className="min-w-0 flex-1">
      <div className="mb-1 flex items-center gap-1.5 text-[11px] font-medium uppercase tracking-wide text-muted">
        <span className="size-2 rounded-full" style={{ background: tone === "a" ? "var(--side-a)" : "var(--side-b)" }} />{title}
      </div>
      <ul className="space-y-1">
        {players.map((p) => (
          <li key={p.platform_id} className="flex min-w-0 items-center gap-1.5">
            <PositionChip position={p.position} className="shrink-0" />
            <span className="truncate text-[13px] font-semibold">{p.name}</span>
            {p.locked_this_week && <span className="shrink-0 text-[11px] text-subtle" title="His game this week is over: he scores for his new team from next week">played</span>}
          </li>
        ))}
      </ul>
    </div>
  );
}

function Dropped({ dropped, added, names, me }: { dropped: Record<string, string[]>; added?: Record<string, string[]>; names: Record<string, string>; me: string }) {
  const who = (t: string, mine: string, theirs: string) => (t === me ? `you ${mine}` : `${names[t] ?? t} ${theirs}`);
  const rows = [
    ...Object.entries(dropped).filter(([, v]) => v.length).map(([t, v]) => `${who(t, "drop", "drops")} ${v.join(", ")}`),
    ...Object.entries(added ?? {}).filter(([, v]) => v.length).map(([t, v]) => `${who(t, "pick up", "picks up")} ${v.join(", ")}`),
  ];
  if (!rows.length) return null;
  return <p className="text-[12px] text-muted" title="Pickups fill an open roster spot with the free agent who helps that lineup most; they are counted in the numbers">Roster spots: {rows.join("; ")}.</p>;
}

function TradeCard({ t, rank, levels, names, me, onOpen }: { t: FoundTrade; rank: number; levels: Levels; names: Record<string, string>; me: string; onOpen: Open }) {
  const m = marketLabel(t.market_edge);
  return (
    <Card className="space-y-3 !p-3 sm:!p-4">
      <div className="flex flex-wrap items-center gap-2">
        <span className="num grid size-6 place-items-center rounded-full bg-surface-3 text-[12px] font-bold">{rank}</span>
        <h4 className="min-w-0 truncate text-[14px] font-semibold">with {names[t.partner] ?? t.partner}</h4>
        <FitBadge score={t.score} />
        <LikelyBadge a={t.accept} />
        {t.win_win && <Badge tone="good" title="Both starting lineups improve rest of season">Win-win</Badge>}
        <Badge tone={m.tone} title="Trade-market (FantasyCalc) value of what you get vs what you give, with a premium for the better single player">{m.text}</Badge>
      </div>
      <div className="flex flex-col gap-3 sm:flex-row">
        <Players title="You give" players={t.give} tone="a" />
        <ArrowRight className="hidden size-4 shrink-0 self-center text-subtle sm:block" aria-hidden />
        <Players title="You get" players={t.get} tone="b" />
      </div>
      {t.variants.length > 0 && (
        <p className="text-[12px] text-muted">
          Also works: {t.variants.slice(0, 3).map((v) => `${v.in} instead of ${v.out} (fit ${v.score.toFixed(1)})`).join("; ")}.
        </p>
      )}
      <div className="border-t border-line pt-2"><MetricGrid m={t.me} levels={levels} /></div>
      <Them m={t.them} name={names[t.partner] ?? t.partner} />
      {t.accept && <Accept a={t.accept} />}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Dropped dropped={t.dropped} added={t.added} names={names} me={me} />
        <Button size="sm" variant="secondary" className="ml-auto" onClick={() => onOpen(t.partner, t.give.map((p) => p.platform_id), t.get.map((p) => p.platform_id))}>
          Open in calculator<ArrowRight className="size-3.5" aria-hidden />
        </Button>
      </div>
    </Card>
  );
}

function ScenarioCard({ s, rank, levels, names, me, onOpen }: { s: FoundScenario; rank: number; levels: Levels; names: Record<string, string>; me: string; onOpen: Open }) {
  return (
    <Card className="space-y-3 !p-3 sm:!p-4">
      <div className="flex flex-wrap items-center gap-2">
        <span className="num grid size-6 place-items-center rounded-full bg-surface-3 text-[12px] font-bold">{rank}</span>
        <h4 className="text-[14px] font-semibold">{plural(s.trades.length, "trade")} with {s.trades.map((t) => names[t.partner] ?? t.partner).join(" + ")}</h4>
        <FitBadge score={s.score} />
      </div>
      <div className="space-y-2">
        {s.trades.map((t) => {
          const m = marketLabel(t.market_edge);
          return (
            <div key={t.partner} className="rounded-lg border border-line bg-surface-2 p-2.5">
              <div className="mb-2 flex flex-wrap items-center gap-2 text-[12px]">
                <span className="font-semibold">{names[t.partner] ?? t.partner}</span>
                <LikelyBadge a={t.accept} />
                <Badge tone={m.tone}>{m.text}</Badge>
                <span className={cn("num", toneClass(dir(t.them.ros?.delta, PTS_EPS)))} title="Their rest-of-season lineup points">them {dPts(t.them.ros?.delta)}</span>
                <Button size="sm" variant="ghost" className="ml-auto" onClick={() => onOpen(t.partner, t.give.map((p) => p.platform_id), t.get.map((p) => p.platform_id))}>
                  Analyze<ArrowRight className="size-3.5" aria-hidden />
                </Button>
              </div>
              <div className="flex flex-col gap-2 sm:flex-row">
                <Players title="You give" players={t.give} tone="a" />
                <Players title="You get" players={t.get} tone="b" />
              </div>
              {t.accept && <div className="mt-2"><Accept a={t.accept} /></div>}
            </div>
          );
        })}
      </div>
      <div className="border-t border-line pt-2"><MetricGrid m={s.me} levels={levels} /></div>
      <Dropped dropped={s.dropped} added={s.added} names={names} me={me} />
    </Card>
  );
}

/** What the search optimizes: presets plus a level per objective. */
function Objectives({ levels, setLevels }: { levels: Levels; setLevels: (l: Levels) => void }) {
  const preset = PRESETS.find((p) => same(p.levels, levels));
  return (
    <Card className="space-y-3">
      <div>
        <h3 className="text-[14px] font-semibold">What are you after?</h3>
        <p className="text-[12px] text-muted">
          Pick a preset or set each goal. <b className="text-fg">Priority</b> counts 2.5x, <b className="text-fg">Want</b> 1x,
          <b className="text-fg"> Protect</b> rules out deals that make it worse.
        </p>
      </div>
      <div className="flex flex-wrap gap-1.5" role="group" aria-label="Presets">
        {PRESETS.map((p) => (
          <ToggleChip key={p.id} active={preset?.id === p.id} onClick={() => setLevels(p.levels)} label={`${p.label}: ${p.hint}`}>{p.label}</ToggleChip>
        ))}
        {!preset && <Badge tone="accent" className="self-center">Custom</Badge>}
      </div>
      {preset && <p className="text-[12px] text-muted">{preset.hint}.</p>}
      <div className="divide-y divide-line rounded-lg border border-line">
        {METRICS.map((m) => (
          <div key={m.key} className="flex flex-col gap-1.5 px-3 py-2 sm:grid sm:grid-cols-[minmax(0,1fr)_auto] sm:items-center sm:gap-3">
            <div className="min-w-0">
              <div className="text-[13px] font-semibold">{m.label}</div>
              <div className="text-[11px] text-muted">{m.hint}</div>
            </div>
            <Segmented<ObjectiveLevel> label={m.label} value={levels[m.key] ?? "off"} className="shrink-0 [&_button]:px-2 [&_button]:py-1 [&_button]:text-[12px]"
              onChange={(v) => setLevels({ ...levels, [m.key]: v })} options={LEVELS} />
          </div>
        ))}
      </div>
    </Card>
  );
}

type View = "best" | "split";

export function Finder({ leagueKey, me, teams, onOpen }: {
  leagueKey: string; me: { team_id: string; name: string; players: RosterValueRow[] };
  teams: { team_id: string; name: string }[]; onOpen: Open;
}) {
  const [marked, setMarked] = useState<string[]>([]);
  const [levels, setLevels] = useState<Levels>(PRESETS[0].levels);
  const [mode, setMode] = useState<FindMode>("only");
  const [mustAll, setMustAll] = useState(true);
  const [fairness, setFairness] = useState<FindFairness>("realistic");
  const [depth, setDepth] = useState<FindDepth>("standard");
  const [maxGive, setMaxGive] = useState(3);
  const [maxGet, setMaxGet] = useState(3);
  const [want, setWant] = useState<string[]>([]);
  const [partner, setPartner] = useState("");
  const [likelyOnly, setLikelyOnly] = useState(false);
  const [body, setBody] = useState<TradeFindIn | null>(null);
  const [view, setView] = useState<View>("best");
  const q = useTradeFind(leagueKey, body);
  const needs = useNeeds(leagueKey);
  const needOf = (id: string) => needs.data?.teams.find((t) => t.team_id === id);

  const current = useMemo<TradeFindIn>(() => ({
    team_id: me.team_id, marked, mode, must_all: mustAll, objectives: levels, depth, fairness,
    max_give: Math.max(maxGive, mode === "only" ? marked.length : 1), max_get: maxGet,
    partners: partner ? [partner] : null, want: want.length ? want : null, likely_only: likelyOnly,
  }), [me.team_id, marked, mode, mustAll, levels, depth, fairness, maxGive, maxGet, partner, want, likelyOnly]);
  const stale = body !== null && JSON.stringify(body) !== JSON.stringify(current);
  const toggle = (id: string) =>
    setMarked((cur) => (cur.includes(id) ? cur.filter((x) => x !== id) : cur.length >= MAX_MARKED ? cur : [...cur, id]));

  const d = q.data;
  const names = d?.team_names ?? {};
  const shownLevels = (d?.levels ?? levels) as Levels;
  const anyGood = (d?.trades ?? []).some((t) => t.score > 0.05) || (d?.scenarios ?? []).some((s) => s.score > 0.05);
  const depthDef = DEPTHS.find((x) => x.value === (body?.depth ?? depth))!;

  return (
    <div className="space-y-4">
      <div className="grid gap-4 lg:grid-cols-2">
        <RosterColumn tone="a" title={`Shop from ${me.name}`} subtitle={`Mark the players you want to move (up to ${MAX_MARKED})`}
          players={me.players} selected={new Set(marked)} onToggle={toggle} />
        <Objectives levels={levels} setLevels={setLevels} />
      </div>

      <Card className="space-y-4">
        <h3 className="text-[14px] font-semibold">How to search</h3>
        <div className="grid gap-4 md:grid-cols-2">
          <div className="space-y-3">
            <Field label="Who can leave your team" hint={mode === "only"
              ? "Deals send only players you marked."
              : "Deals send every marked player, plus any others of yours that make the package work."}>
              <Segmented<FindMode> label="Who can leave" value={mode} onChange={setMode} className="w-full sm:w-auto"
                options={[{ value: "only", label: "Just marked players" }, { value: "package", label: "Marked + anyone else" }]} />
            </Field>
            {mode === "only" && marked.length > 1 && (
              <Switch checked={mustAll} onChange={setMustAll} label={`Every marked player must go (off: any ${marked.length > 2 ? "combination" : "one or both"})`} />
            )}
            <Field label="Would they say yes?" hint={FAIRNESS.find((f) => f.value === fairness)!.hint}>
              <Segmented<FindFairness> label="Fairness" value={fairness} onChange={setFairness} className="w-full sm:w-auto"
                options={FAIRNESS.map((f) => ({ value: f.value, label: f.label }))} />
            </Field>
            <Switch checked={likelyOnly} onChange={setLikelyOnly}
              label="Hide deals they'd likely turn down (judged by what the deal is worth to their roster)" />
          </div>
          <div className="space-y-3">
            <div className="flex flex-wrap gap-2">
              <Select label="Most players you send" value={maxGive} onChange={(e) => setMaxGive(Number(e.target.value))} className="w-[140px]" disabled={mode === "only"}>
                {[1, 2, 3, 4].map((n) => <option key={n} value={n}>Send up to {n}</option>)}
              </Select>
              <Select label="Most players you get" value={maxGet} onChange={(e) => setMaxGet(Number(e.target.value))} className="w-[130px]">
                {[1, 2, 3].map((n) => <option key={n} value={n}>Get up to {n}</option>)}
              </Select>
              <Select label="Trade partner" value={partner} onChange={(e) => setPartner(e.target.value)} className="w-[170px]">
                <option value="">Any team</option>
                {teams.filter((t) => t.team_id !== me.team_id).map((t) => <option key={t.team_id} value={t.team_id}>{t.name}</option>)}
              </Select>
            </div>
            <Field label="Looking for" hint="Optional: every deal must bring back at least one of these positions.">
              <div className="flex flex-wrap gap-1.5">
                {WANT_POS.map((p) => (
                  <ToggleChip key={p} active={want.includes(p)} onClick={() => setWant((w) => (w.includes(p) ? w.filter((x) => x !== p) : [...w, p]))}>{p}</ToggleChip>
                ))}
              </div>
            </Field>
            <Field label="Search depth" hint={DEPTHS.find((x) => x.value === depth)!.hint}>
              <Segmented<FindDepth> label="Search depth" value={depth} onChange={setDepth} className="w-full sm:w-auto"
                options={DEPTHS.map((x) => ({ value: x.value, label: x.label }))} />
            </Field>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-3 border-t border-line pt-3">
          <Button variant="primary" disabled={marked.length === 0 || q.isFetching} onClick={() => setBody(current)}>
            <Search className="size-4" aria-hidden />{stale ? "Search again" : "Find trades"}
          </Button>
          <span className="text-[12px] text-muted">
            {marked.length === 0 ? "Mark at least one player." : stale ? "Settings changed since the last search." : `${plural(marked.length, "player")} marked`}
          </span>
        </div>
      </Card>

      {needs.data && (
        <div className="grid gap-4 lg:grid-cols-2">
          {needOf(me.team_id) && <NeedsCard team={needOf(me.team_id)!} nTeams={needs.data.n_teams} title={`${me.name} (you)`} />}
          {partner && needOf(partner)
            ? <NeedsCard team={needOf(partner)!} nTeams={needs.data.n_teams} />
            : (
              <Card className="flex items-center text-[13px] text-muted">
                Pick a trade partner above to compare rosters side by side. Every deal also says what it&rsquo;s worth to the other team&rsquo;s roster and which of their needs it fills.
              </Card>
            )}
        </div>
      )}

      {body && (
        <div className="space-y-4" aria-busy={q.isFetching}>
          {q.isFetching && (
            <div className="flex items-center gap-2 rounded-lg border border-line bg-surface-2 px-3 py-2 text-[13px] text-muted" role="status">
              <Loader2 className="size-4 animate-spin text-accent" aria-hidden />
              Screening every market-fair deal, then playing out the season for the most promising ones&hellip; {depthDef.hint.match(/\(.*\)/)?.[0]}
            </div>
          )}
          {q.isError && <ErrorState error={q.error} onRetry={() => q.refetch()} title="Could not search trades" />}
          {!d && q.isFetching && <div className="space-y-3"><CardSkeleton rows={3} /><CardSkeleton rows={3} /></div>}
          {d && (
            <div className={cn("space-y-4", q.isFetching && "opacity-50")}>
              <div className="flex flex-wrap items-center gap-3">
                <Segmented<View> label="Results" value={view} onChange={setView} className="w-full sm:w-auto"
                  options={[
                    { value: "best", label: <span className="inline-flex items-center gap-1.5"><Sparkles className="size-3.5" aria-hidden />Best trades <span className="num text-subtle">{d.trades.length}</span></span> },
                    { value: "split", label: <span className="inline-flex items-center gap-1.5"><Shuffle className="size-3.5" aria-hidden />Split them up <span className="num text-subtle">{d.scenarios.length}</span></span> },
                  ]} />
                <p className="min-w-0 flex-1 text-[12px] text-muted">
                  {view === "best"
                    ? `${d.searched.toLocaleString()} market-fair deals screened; the ${d.simulated} most promising played out ${d.n_sims.toLocaleString()} times each through the rest of the season and playoffs.`
                    : "Your marked players sent to different teams in separate deals, simulated together."}
                </p>
              </div>
              {!anyGood && (d.trades.length > 0 || d.scenarios.length > 0) && (
                <div className="flex items-start gap-2 rounded-lg border border-line bg-surface-2 px-3 py-2 text-[13px] text-muted">
                  <Info className="mt-0.5 size-4 shrink-0" aria-hidden />
                  No deal improves what you&rsquo;re after; these are the least costly options. Try &ldquo;Marked + anyone else&rdquo;, different goals, or &ldquo;Market only&rdquo;.
                </div>
              )}
              {view === "best" && (
                <>
                  {d.trades.length === 0 && (
                    <Card className="text-[13px] text-muted">
                      No deal passed the filters{Object.values(shownLevels).includes("protect") ? " and your protected goals" : ""}. Try &ldquo;Market only&rdquo;, allow more players per side, or switch to &ldquo;Marked + anyone else&rdquo;.
                    </Card>
                  )}
                  <div className="grid gap-3 2xl:grid-cols-2">
                    {d.trades.map((t, i) => <TradeCard key={i} t={t} rank={i + 1} levels={shownLevels} names={names} me={d.me} onOpen={onOpen} />)}
                  </div>
                </>
              )}
              {view === "split" && (
                <>
                  {d.scenarios.length === 0 && (
                    <Card className="text-[13px] text-muted">
                      {body.marked.length < 2 ? "Mark two or more players to see them split across different teams." : "No split passed the filters."}
                    </Card>
                  )}
                  <div className="grid gap-3 2xl:grid-cols-2">
                    {d.scenarios.map((s, i) => <ScenarioCard key={i} s={s} rank={i + 1} levels={shownLevels} names={names} me={d.me} onOpen={onOpen} />)}
                  </div>
                </>
              )}
              <p className="text-[12px] text-subtle">
                Every deal is simulated with the same random outcomes, so the comparisons are fair. Even so, odds differences under about 1% are within noise. &ldquo;Open in calculator&rdquo; shows the full breakdown, week by week.
              </p>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
