import { useMemo } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { CheckCircle2, Link2, Lock, Scale } from "lucide-react";
import { useApp } from "@/app/context";
import { useDuel, useLeague, useLeagueChoice, useOptimizer, useProjections } from "@/app/hooks";
import type { DuelCandidate, DuelGoal, DuelResponse } from "@/lib/types";
import { pct, pts, signed, signedPct } from "@/lib/format";
import { useTitle } from "@/lib/useTitle";
import { Badge, Card, SectionTitle } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { Segmented, Select, ToggleChip } from "@/components/ui/Form";
import { CardSkeleton, EmptyState, ErrorState } from "@/components/ui/States";
import { PageHeader } from "@/components/ui/PageHeader";
import { PlayerCell } from "@/components/player";
import { PlayerPicker } from "@/components/PlayerPicker";
import { MultiDistributionChart, SERIES_COLORS } from "@/components/charts";

const MAX = 4;
const GOALS: { value: DuelGoal; label: string }[] = [
  { value: "win", label: "Max win chance" }, { value: "points", label: "Max points" }, { value: "floor", label: "Safe floor" },
];
const METRIC: Record<DuelGoal, { label: string; value: (c: DuelCandidate) => number | null; fmt: (n: number | null) => string }> = {
  win: { label: "win chance", value: (c) => c.win, fmt: (n) => pct(n, 1) },
  points: { label: "lineup projection", value: (c) => c.team_proj, fmt: pts },
  floor: { label: "lineup low end", value: (c) => c.team_p10, fmt: pts },
};

const lastName = (name: string) => (name.endsWith("D/ST") ? name : name.split(" ").filter((p) => !/^(Jr|Sr|II|III|IV|V)\.?$/.test(p)).pop() ?? name);

export default function Duel() {
  useTitle("Start/Sit");
  const { leagues, season, week } = useApp();
  const [params, setParams] = useSearchParams();
  const league = useLeagueChoice(params.get("lg"));
  const lg = useLeague(league?.key);
  const teamParam = params.get("team");
  const teamId = teamParam && lg.data?.teams.some((t) => t.team_id === teamParam) ? teamParam : null;
  const opt = useOptimizer(league?.key, teamId);
  const all = useProjections();
  const ids = useMemo(() => (params.get("ids") ?? "").split(",").filter(Boolean).slice(0, MAX), [params]);
  const slotParam = params.get("slot");
  const duel = useDuel(league?.key, ids, teamId, slotParam === null ? null : Number(slotParam));
  const d = duel.data;

  const set = (changes: Record<string, string | null>) =>
    setParams((p) => {
      const n = new URLSearchParams(p);
      for (const [k, v] of Object.entries(changes)) if (v === null) n.delete(k); else n.set(k, v);
      return n;
    }, { replace: true });
  const setIds = (next: string[]) => set({ ids: next.length ? next.join(",") : null, slot: null });
  const toggle = (id: string) => setIds(ids.includes(id) ? ids.filter((x) => x !== id) : ids.length >= MAX ? ids : [...ids, id]);

  const roster = useMemo(() => [...(opt.data?.roster ?? [])].sort((a, b) => b.proj - a.proj), [opt.data]);
  const rosterIds = useMemo(() => new Set(roster.map((r) => r.player_id)), [roster]);
  const outsiders = useMemo(() => (all.data?.players ?? []).filter((p) => ids.includes(p.player_id) && !rosterIds.has(p.player_id)), [all.data, ids, rosterIds]);
  const colorOf = (id: string) => SERIES_COLORS[ids.indexOf(id)] ?? undefined;
  const goalParam = params.get("goal") as DuelGoal | null;
  const goal: DuelGoal = d && goalParam && d.verdict[goalParam] ? goalParam : d?.goal ?? "win";

  const header = (
    <PageHeader
      icon={<Scale className="size-5" aria-hidden />}
      title="Start/Sit"
      description="Pick two to four players for one lineup spot. The verdict is whoever most raises your chance to win this matchup, which isn't always the highest projection."
      meta={<Badge>{season} &middot; Week {week}</Badge>}
    />
  );

  if (leagues.length === 0) {
    return (
      <div className="fade-in">{header}
        <EmptyState icon={<Link2 className="size-5" aria-hidden />} title="No saved leagues" action={<Link to="/leagues"><Button variant="primary">Connect a league</Button></Link>}>
          Start/sit needs your roster and this week's opponent from a connected league.
        </EmptyState>
      </div>
    );
  }

  return (
    <div className="fade-in">
      {header}
      <div className="mb-4 flex flex-wrap items-center gap-2">
        <Select label="League" value={league?.key ?? ""} onChange={(e) => set({ lg: e.target.value, team: null, ids: null, slot: null })} className="w-full sm:w-64">
          {leagues.map((l) => <option key={l.key} value={l.key}>{l.name}</option>)}
        </Select>
        <Select
          label="Team" value={opt.data?.team_id ?? teamId ?? lg.data?.my_team_id ?? ""} disabled={!lg.data}
          onChange={(e) => set({ team: e.target.value, ids: null, slot: null })} className="w-full sm:w-64"
        >
          {!lg.data && <option value="">{lg.isError ? "Teams unavailable" : "Loading teams…"}</option>}
          {lg.data?.teams.map((t) => <option key={t.team_id} value={t.team_id}>{t.name}{t.team_id === lg.data!.my_team_id ? " (me)" : ""}</option>)}
        </Select>
        {opt.data?.opponent && <span className="text-[13px] text-muted">vs <span className="font-semibold text-fg">{opt.data.opponent}</span></span>}
      </div>

      <Card className="mb-5">
        <SectionTitle
          title="Who are you deciding between?"
          hint={ids.length < 2 ? `Pick ${ids.length ? "at least one more" : "two to four"} from your roster` : `${ids.length} of ${MAX} picked`}
          actions={ids.length > 0 ? <Button size="sm" variant="ghost" onClick={() => setIds([])}>Clear</Button> : undefined}
        />
        {opt.isLoading && <div className="text-[13px] text-muted">Loading your roster...</div>}
        {opt.isError && <ErrorState error={opt.error} onRetry={() => opt.refetch()} title="Could not load this roster" />}
        <div className="flex flex-wrap gap-2">
          {roster.map((r) => {
            const on = ids.includes(r.player_id);
            const locked = r.immovable;
            return (
              <ToggleChip
                key={r.player_id} active={on} color={on ? colorOf(r.player_id) : undefined}
                onClick={() => !locked && (on || ids.length < MAX) && toggle(r.player_id)}
                label={`${on ? "Remove" : "Add"} ${r.name}${locked ? " (game final)" : ""}`}
              >
                <span className="inline-flex items-center gap-1.5">
                  {locked && <Lock className="size-3" aria-hidden />}
                  <span className="text-[11px] opacity-70">{r.position}</span>
                  {lastName(r.name)}
                  <span className="num text-[11px] opacity-70">{pts(r.proj)}</span>
                </span>
              </ToggleChip>
            );
          })}
          {outsiders.map((p) => (
            <ToggleChip key={p.player_id} active color={colorOf(p.player_id)} onClick={() => toggle(p.player_id)} label={`Remove ${p.name}`}>
              <span className="inline-flex items-center gap-1.5"><span className="text-[11px] opacity-70">{p.position}</span>{lastName(p.name)}<span className="text-[11px] opacity-70">not yours</span></span>
            </ToggleChip>
          ))}
        </div>
        {all.data && ids.length < MAX && (
          <div className="mt-3 max-w-md">
            <PlayerPicker
              players={all.data.players} exclude={new Set([...ids, ...rosterIds])} onPick={(p) => toggle(p.player_id)}
              label="Compare with a free agent" placeholder="Compare with a free agent or any player"
            />
          </div>
        )}
      </Card>

      {ids.length >= 2 && duel.isLoading && <div className="space-y-4"><CardSkeleton rows={2} /><CardSkeleton rows={4} /></div>}
      {ids.length >= 2 && duel.isError && <ErrorState error={duel.error} onRetry={() => duel.refetch()} title="Could not compare these players" />}
      {ids.length >= 2 && d && <Result d={d} goal={goal} onGoal={(g) => set({ goal: g })} onSlot={(s) => set({ slot: String(s) })} colorOf={colorOf} />}
    </div>
  );
}

function Result({ d, goal, onGoal, onSlot, colorOf }: {
  d: DuelResponse; goal: DuelGoal; onGoal: (g: DuelGoal) => void; onSlot: (s: number) => void; colorOf: (id: string) => string | undefined;
}) {
  const v = d.verdict[goal]!;
  const byId = new Map(d.candidates.map((c) => [c.player_id, c]));
  const best = byId.get(v.player_id)!;
  const runner = byId.get(v.runner_up)!;
  const m = METRIC[goal];
  const ranked = [...d.candidates].sort((a, b) => (m.value(b) ?? 0) - (m.value(a) ?? 0));
  const h2h = d.h2h[best.player_id]?.[runner.player_id];
  const goals = GOALS.filter((g) => d.verdict[g.value]);
  return (
    <div className="space-y-4">
      <Card className="border-accent/40 bg-accent-soft">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <div className="text-[11px] font-bold uppercase tracking-wider text-accent">Verdict &middot; your {d.slot.name === "SUPERFLEX" ? "superflex" : d.slot.name} spot</div>
            <h2 className="mt-1 text-2xl font-bold tracking-tight sm:text-3xl">
              {v.toss_up ? <>Toss-up: {lastName(best.name)} or {lastName(runner.name)}</> : <>Start {best.name}</>}
            </h2>
            <p className="mt-2 max-w-2xl text-[14px] text-fg">{v.reason}</p>
          </div>
          <div className="flex flex-col items-start gap-2 sm:items-end">
            {goals.length > 1 && <Segmented label="Decide by" value={goal} onChange={onGoal} options={goals} />}
            {d.slots.length > 1 && (
              <Select label="Lineup spot" value={String(d.slot.index)} onChange={(e) => onSlot(Number(e.target.value))} className="w-44">
                {d.slots.map((s) => <option key={s.index} value={s.index}>{s.name}</option>)}
              </Select>
            )}
          </div>
        </div>
      </Card>

      <Card padded={false}>
        <ul className="divide-y divide-line">
          {ranked.map((c) => {
            const val = m.value(c);
            const diff = val !== null && m.value(best) !== null ? val - m.value(best)! : null;
            return (
              <li key={c.player_id} className="flex items-start gap-3 p-3.5 sm:p-4">
                <span className="mt-3.5 size-2.5 shrink-0 rounded-full" style={{ background: colorOf(c.player_id) }} aria-hidden />
                <div className="min-w-0 flex-1">
                  <PlayerCell id={c.player_id} name={c.name} position={c.position} team={c.team} opp={c.opp} injury={c.injury}
                    sub={<span className="num">Usually {Math.round(c.p10)} to {Math.round(c.p90)} &middot; avg {pts(c.proj)}</span>} />
                  <div className="mt-1.5 flex flex-wrap items-center gap-1.5 pl-[44px] text-[12px] text-muted empty:hidden">
                    {c.player_id === v.player_id && !v.toss_up && <Badge tone="good"><CheckCircle2 className="size-3" aria-hidden />Pick</Badge>}
                    {c.starting && <Badge>Starting now</Badge>}
                    {!c.on_roster && <Badge tone="warn">Not on your roster</Badge>}
                    {c.fills.length > 0 && <span>With him, {c.fills.join(" and ")} fill{c.fills.length === 1 ? "s" : ""} the other open spot</span>}
                  </div>
                </div>
                <div className="w-24 shrink-0 text-right sm:w-28">
                  <div className="num text-lg font-bold leading-tight">{m.fmt(val)}</div>
                  <div className="text-[11px] text-muted">{diff !== null && Math.abs(diff) > 1e-9 ? <span className="num">{goal === "win" ? signedPct(diff, 1) : signed(diff)} · </span> : null}{m.label}</div>
                </div>
              </li>
            );
          })}
        </ul>
      </Card>

      <div className="grid gap-4 lg:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)]">
        <Card>
          <SectionTitle title="How each might score" hint={`${d.n_sims.toLocaleString()} simulated weeks, the same draws for every option`} />
          <MultiDistributionChart
            edges={d.hist.edges}
            series={d.candidates.map((c) => ({ id: c.player_id, label: c.name, counts: d.hist.counts[c.player_id], color: colorOf(c.player_id) ?? "var(--fg)" }))}
          />
        </Card>
        <Card className="self-start">
          <SectionTitle title="Head to head" />
          {h2h !== undefined && (
            <p className="text-[14px]">
              {lastName(best.name)} outscores {lastName(runner.name)} in <strong className="num">{Math.round(h2h * 100)} of 100</strong> simulated weeks.
              {goal === "win" && h2h < 0.5 && !v.toss_up && <> He scores less on average and still wins you more matchups.</>}
            </p>
          )}
          <p className="mt-3 text-[12px] text-muted">
            Each option keeps the rest of your lineup as set; a spot a benched candidate leaves open goes to your best bench player.
            {goal === "win" && v.se !== null && <> Gaps under {Math.max(0.5, 2 * v.se * 100).toFixed(1)} points of win chance are called a toss-up.</>}
          </p>
        </Card>
      </div>
    </div>
  );
}
