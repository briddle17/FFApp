import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertCircle, CircleHelp, Clock, Lock, Radio, RotateCw, Swords, Timer, UserX } from "lucide-react";
import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, XAxis, YAxis } from "recharts";
import { api } from "@/lib/api";
import { useApp } from "@/app/context";
import type { NbaMatchupResponse, NbaMatchupSide, NbaMatchupSlot, NbaMatchupState, NbaOpponentPending, NbaTimelineRow } from "@/lib/types";
import { EM, d1, fmtDay, fmtTip, fmtWeekday, int, p1, rangeTxt, tidy, weeksInTen, winPct, useMedia, useNbaLeague } from "@/lib/nba";
import { cn } from "@/lib/cn";
import { useTitle } from "@/lib/useTitle";
import { Badge, Card, SectionTitle } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { EmptyState } from "@/components/ui/States";
import { PageHeader } from "@/components/ui/PageHeader";
import { PositionChip } from "@/components/player";
import { SideDot, WinProbabilityBar } from "@/components/stats";
import { BlockSkeleton, DataStatus, InjuryChip, InjuryNews, NbaError, NbaNoLeague, UnmatchedNotice, ViewSwitch, injuryInfoOf } from "@/components/nba";

// ------------------------------------------------------------------ slot state in plain words (always icon + text)

const STATE: Record<NbaMatchupState, { tone: "good" | "accent" | "warn" | "neutral"; label: string; icon: typeof Lock }> = {
  locked: { tone: "good", label: "Locked", icon: Lock },
  pending: { tone: "accent", label: "Can still lock", icon: Timer },
  live: { tone: "warn", label: "Playing now", icon: Radio },
  open: { tone: "neutral", label: "Hasn't played yet", icon: Clock },
  unknown: { tone: "warn", label: "Lock unclear", icon: CircleHelp },
  empty: { tone: "neutral", label: "Empty slot", icon: UserX },
};

function callOf(s: NbaMatchupSlot): "LOCK" | "WAIT" | null {
  const b = s.base_call;
  if (!b) return null;
  if (typeof b === "string") return b;
  return b.action ?? b.expected_action ?? null;
}

function SlotDetail({ s, mine }: { s: NbaMatchupSlot; mine: boolean }) {
  const next = s.remaining_games.find((g) => g.status === "future" || g.status === "live");
  const live = s.remaining_games.find((g) => g.status === "live");
  const more = s.remaining_games.filter((g) => g.status === "future").length - (next?.status === "future" ? 1 : 0);
  const bits: string[] = [];
  if (s.state === "locked" && s.locked_game) {
    bits.push(`${s.locked_game.source === "inferred" ? "Inferred lock" : "Lock you recorded"}${s.locked_game.opp ? `, vs ${s.locked_game.opp}` : ""}`);
  }
  if (s.state === "live" && live) {
    bits.push(live.partial != null ? `${p1(live.partial)} so far vs ${live.opp}` : `vs ${live.opp}, awaiting box score`);
    if (live.proj) bits.push(`projected final ${p1(live.proj.mean)}`);
    if (live.frac_left != null) bits.push(`about ${Math.round(live.frac_left * 100)}% of the game left`);
  }
  if (s.state !== "live" && next) {
    bits.push(`Next: ${fmtTip(next.tip)} ${next.home ? "vs" : "@"} ${next.opp}${next.proj ? `, projected ${p1(next.proj.mean)}` : ""}`);
    if (more > 0) bits.push(`${more} more ${more === 1 ? "game" : "games"} after`);
  } else if (s.state !== "live" && s.state !== "locked" && s.state !== "empty" && !next) {
    bits.push("No game left this week");
  }
  const call = !mine && s.state === "pending" ? callOf(s) : null;
  return (
    <div className="min-w-0 text-[12px] text-muted">
      {bits.length > 0 && <p>{bits.join(" · ")}</p>}
      {call && <p className="mt-0.5 font-medium text-fg">{call === "LOCK" ? "Likely to lock this score" : "Likely to wait for a better one"}</p>}
      {mine && s.lock_question && s.state === "unknown" && <p className="mt-0.5 text-warn">{tidy(s.lock_question)}</p>}
    </div>
  );
}

function SlotRow({ s, mine }: { s: NbaMatchupSlot; mine: boolean }) {
  const { sportHref } = useApp();
  const st = STATE[s.state];
  const Icon = st.icon;
  const hasScore = s.state === "locked" || s.state === "pending" || s.state === "live" || s.state === "unknown";
  return (
    <li className="grid grid-cols-[44px_minmax(0,1fr)_auto] items-start gap-x-3 gap-y-1.5 py-3">
      <div className="pt-0.5"><PositionChip position={s.slot} className="w-full" /></div>
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          {s.player ? (
            <Link
              to={sportHref(`players/${encodeURIComponent(s.player.id)}`)}
              className="inline-flex min-h-11 items-center truncate text-sm font-semibold hover:text-accent hover:underline lg:min-h-0"
            >
              {s.player.name}
            </Link>
          ) : <span className="text-sm font-semibold italic text-muted">Nobody in this slot</span>}
          {s.player?.team && <span className="text-[12px] text-muted">{s.player.team}</span>}
          {s.player && <InjuryChip info={injuryInfoOf(s.player)} legacy={s.player.injury} />}
        </div>
        <Badge tone={st.tone} className="mt-0.5"><Icon className="size-3" aria-hidden />{st.label}</Badge>
        <div className="mt-1.5"><SlotDetail s={s} mine={mine} /></div>
        {s.player && <InjuryNews info={injuryInfoOf(s.player)} className="mt-1.5" />}
      </div>
      <div className="text-right">
        <div className="num text-lg font-bold leading-tight">{hasScore ? p1(s.banked) : EM}</div>
        <div className="text-[11px] text-muted">{s.state === "locked" ? "banked" : s.state === "live" ? "credited" : hasScore ? "banked now" : "points"}</div>
      </div>
    </li>
  );
}

function TeamCard({ side, mine, label }: { side: NbaMatchupSide; mine: boolean; label: string }) {
  const left = side.games_left;
  return (
    <Card padded={false} className="overflow-hidden">
      <div className="border-b border-line p-4 sm:p-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <div className="text-[12px] font-medium text-muted">{label}</div>
            <h3 className="flex items-center gap-2 text-base font-semibold"><SideDot side={mine ? "a" : "b"} /><span className="truncate">{side.name}</span></h3>
          </div>
          <dl className="grid grid-cols-2 gap-x-5 text-right">
            <div><dt className="text-[11px] text-muted">Banked now</dt><dd className="num text-xl font-bold">{p1(side.banked)}</dd></div>
            <div><dt className="text-[11px] text-muted">Projected week</dt><dd className="num text-xl font-bold">{p1(side.total.mean)}</dd></div>
          </dl>
        </div>
        <p className="num mt-2 text-[12px] text-muted">
          Likely range <span title="Nine weeks in ten land inside this range">{rangeTxt(side.total.q05, side.total.q95)}</span>
          {" · "}Games left: {int(left.starters)} for starters, {int(left.bench)} for the bench
        </p>
      </div>
      <ul className="divide-y divide-line px-4 sm:px-5" aria-label={`${side.name} starting slots`}>
        {side.slots.map((s) => <SlotRow key={s.index} s={s} mine={mine} />)}
      </ul>
    </Card>
  );
}

// ------------------------------------------------------------------ opponent's pending decisions

function Pending({ list, name, now }: { list: NbaOpponentPending[]; name: string; now: string }) {
  const sorted = useMemo(() => [...list].sort((a, b) => (a.deadline ?? "9999").localeCompare(b.deadline ?? "9999")), [list]);
  return (
    <section className="mb-6" aria-labelledby="pending-h">
      <SectionTitle
        title={<span id="pending-h">What {name} still has to decide</span>}
        hint="Players with a finished game he can still lock. This is our read of what he is likely to do, based on how good the score is."
      />
      {sorted.length === 0 ? (
        <EmptyState title="Nothing to decide right now" icon={<Lock className="size-5" aria-hidden />}>
          {name} has no finished game waiting to be locked. New decisions show up after the next final.
        </EmptyState>
      ) : (
        <div className="grid gap-3 md:grid-cols-2">
          {sorted.map((p) => {
            const lock = p.expected_action === "LOCK";
            return (
              <Card key={`${p.player_id}-${p.slot_index}`} className="space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex min-w-0 items-center gap-2"><PositionChip position={p.slot} /><h3 className="truncate text-sm font-semibold">{p.name}</h3></div>
                  <Badge tone={lock ? "good" : "warn"} className="px-2 py-1 text-[12px]">
                    {lock ? <Lock className="size-3.5" aria-hidden /> : <Timer className="size-3.5" aria-hidden />}
                    {lock ? "Likely to lock" : "Likely to wait"}
                  </Badge>
                </div>
                <p className="text-[13px] leading-relaxed">
                  Has <span className="num font-semibold">{p1(p.score)}</span> banked. Playing on is worth about <span className="num font-semibold">{p1(p.v_next)}</span>,
                  so {lock ? "he is likely to take the score." : "he is likely to wait for a better one."}
                </p>
                <p className="flex items-center gap-1.5 text-[12px] text-muted">
                  <Clock className="size-3.5" aria-hidden />
                  {p.deadline ? `Must decide by ${fmtTip(p.deadline)}` : "No game left: locking only secures the slot"}
                </p>
              </Card>
            );
          })}
        </div>
      )}
      <span className="sr-only">As of {fmtTip(now)}</span>
    </section>
  );
}

// ------------------------------------------------------------------ timeline

const rowLabel = (r: NbaTimelineRow) => (r.date ? fmtDay(r.date) : r.label === "now" ? "Right now" : "Our starting point");
const shortLabel = (r: NbaTimelineRow) => (r.date ? fmtWeekday(r.date) : r.label === "now" ? "Now" : "Our start");

function MiniChart({ title, data, lines, domain, unit }: {
  title: string; data: Record<string, number | string>[];
  lines: { key: string; name: string; color: string; dash?: string }[]; domain: [number | "auto", number | "auto"]; unit: "%" | "";
}) {
  const summary = `${title}: ${data.map((d) => `${d.x} ${lines.map((l) => `${l.name} ${unit === "%" ? `${d[l.key]}%` : d[l.key]}`).join(", ")}`).join("; ")}.`;
  return (
    <div>
      <h3 className="mb-1 text-[13px] font-semibold">{title}</h3>
      <div className="mb-1 flex flex-wrap gap-x-4 gap-y-1 text-[12px] text-muted">
        {lines.map((l) => (
          <span key={l.key} className="inline-flex items-center gap-1.5">
            <svg width="22" height="8" aria-hidden><line x1="1" x2="21" y1="4" y2="4" stroke={l.color} strokeWidth="2.5" strokeDasharray={l.dash} /></svg>{l.name}
          </span>
        ))}
      </div>
      <div className="h-[180px] w-full" role="img" aria-label={summary}>
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={data} margin={{ top: 8, right: 12, left: 0, bottom: 0 }} accessibilityLayer={false}>
            <CartesianGrid stroke="var(--chart-grid)" vertical={false} />
            <XAxis dataKey="x" tickLine={false} axisLine={false} interval="preserveStartEnd" />
            <YAxis domain={domain} width={38} tickLine={false} axisLine={false} tickFormatter={(v: number) => (unit === "%" ? `${v}%` : String(v))} />
            {unit === "%" && <ReferenceLine y={50} stroke="var(--line-strong)" strokeDasharray="3 3" />}
            {lines.map((l) => (
              <Line key={l.key} dataKey={l.key} name={l.name} stroke={l.color} strokeWidth={2.5} strokeDasharray={l.dash} dot={{ r: 3 }} isAnimationActive={false} />
            ))}
          </LineChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
}

function Timeline({ d }: { d: NbaMatchupResponse }) {
  const rows = d.timeline;
  const aheadData = rows.map((r) => ({ x: shortLabel(r), lead: Math.round(r.p_ahead * 100) }));
  const bankedData = rows.map((r) => ({ x: shortLabel(r), me: Math.round(r.me.banked_mean * 10) / 10, them: Math.round(r.opp.banked_mean * 10) / 10 }));
  const lo = Math.min(...bankedData.flatMap((r) => [r.me, r.them]));
  const hi = Math.max(...bankedData.flatMap((r) => [r.me, r.them]));
  return (
    <section className="mb-6" aria-labelledby="timeline-h">
      <SectionTitle
        title={<span id="timeline-h">How the week could go, day by day</span>}
        hint="After each game day: how likely you are to be ahead, and what each side is expected to have banked."
      />
      <Card className="space-y-5">
        <div className="grid gap-6 lg:grid-cols-2">
          <MiniChart
            title="Chance you are leading"
            data={aheadData} unit="%" domain={[0, 100]}
            lines={[{ key: "lead", name: "Chance you lead", color: "var(--side-a)" }]}
          />
          <MiniChart
            title="Expected points banked"
            data={bankedData} unit="" domain={[Math.floor(lo / 10) * 10, Math.ceil(hi / 10) * 10]}
            lines={[{ key: "me", name: d.me.name, color: "var(--side-a)" }, { key: "them", name: d.opponent.name, color: "var(--side-b)", dash: "6 4" }]}
          />
        </div>

        {/* Desktop: a real table. Phones: one card per day (no sideways scrolling). */}
        <div className="hidden md:block">
          <table className="w-full text-[13px]">
            <caption className="sr-only">Day by day: chance to lead, expected points banked and games left for each side</caption>
            <thead>
              <tr className="border-b border-line text-left text-[11px] font-semibold uppercase tracking-wide text-muted">
                <th scope="col" className="py-2 pr-3">After</th>
                <th scope="col" className="py-2 pr-3 text-right">Chance you lead</th>
                <th scope="col" className="py-2 pr-3 text-right">Win chance if you lead</th>
                <th scope="col" className="py-2 pr-3 text-right">Win chance if you trail</th>
                <th scope="col" className="py-2 pr-3 text-right">Banked (you)</th>
                <th scope="col" className="py-2 pr-3 text-right">Banked ({d.opponent.name})</th>
                <th scope="col" className="py-2 pr-3 text-right">Games left (you)</th>
                <th scope="col" className="py-2 text-right">Games left ({d.opponent.name})</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r, i) => (
                <tr key={i} className="border-b border-line last:border-0">
                  <th scope="row" className="py-2 pr-3 text-left font-medium" title={r.note}>{rowLabel(r)}</th>
                  <td className="num py-2 pr-3 text-right font-semibold">{winPct(r.p_ahead)}</td>
                  <td className="num py-2 pr-3 text-right text-muted">{winPct(r.p_win_if_ahead)}</td>
                  <td className="num py-2 pr-3 text-right text-muted">{winPct(r.p_win_if_behind)}</td>
                  <td className="num py-2 pr-3 text-right">{p1(r.me.banked_mean)}</td>
                  <td className="num py-2 pr-3 text-right">{p1(r.opp.banked_mean)}</td>
                  <td className="num py-2 pr-3 text-right text-muted">{int(r.me.games_left.starters)}</td>
                  <td className="num py-2 text-right text-muted">{int(r.opp.games_left.starters)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="mt-2 text-[12px] text-muted">Games left counts starters only, after that day's games.</p>
        </div>

        <ul className="space-y-2 md:hidden" aria-label="Day by day">
          {rows.map((r, i) => (
            <li key={i} className="rounded-lg border border-line bg-surface-2 p-3">
              <div className="flex items-baseline justify-between gap-3">
                <h4 className="text-sm font-semibold">{rowLabel(r)}</h4>
                <span className="num text-sm"><span className="font-bold">{winPct(r.p_ahead)}</span> <span className="text-muted">you lead</span></span>
              </div>
              <dl className="mt-2 grid grid-cols-[1fr_auto_auto] gap-x-4 gap-y-1 text-[12px]">
                <dt className="sr-only">Side</dt><dd className="text-muted" aria-hidden />
                <dd className="text-right font-medium text-muted">Banked</dd><dd className="text-right font-medium text-muted">Games left</dd>
                <dt className="truncate text-muted">{d.me.name}</dt><dd className="num text-right">{p1(r.me.banked_mean)}</dd><dd className="num text-right">{int(r.me.games_left.starters)}</dd>
                <dt className="truncate text-muted">{d.opponent.name}</dt><dd className="num text-right">{p1(r.opp.banked_mean)}</dd><dd className="num text-right">{int(r.opp.games_left.starters)}</dd>
              </dl>
              {(r.p_win_if_ahead != null || r.p_win_if_behind != null) && (
                <p className="num mt-2 text-[12px] text-muted">
                  If you lead you win {winPct(r.p_win_if_ahead)} of the time; if you trail, {winPct(r.p_win_if_behind)}.
                </p>
              )}
            </li>
          ))}
        </ul>
        {rows.some((r) => !r.date && r.label !== "now") && (
          <p className="mt-2 text-[12px] text-muted">
            Our starting point differs from Sleeper's number because some players' latest games will replace their earlier
            scores unless those were locked.
          </p>
        )}
      </Card>
    </section>
  );
}

// ------------------------------------------------------------------ hero

function Hero({ d }: { d: NbaMatchupResponse }) {
  const gap = d.me.banked - d.opponent.banked;
  return (
    <Card className="mb-5">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-x-4 gap-y-1 text-sm">
        <span className="flex min-w-0 items-center gap-2 font-semibold"><SideDot side="a" /><span className="truncate">{d.me.name}</span></span>
        <span className="text-[12px] text-muted">chance to win week {d.week}</span>
        <span className="flex min-w-0 items-center gap-2 font-semibold"><span className="truncate">{d.opponent.name}</span><SideDot side="b" /></span>
      </div>
      <WinProbabilityBar fmt={winPct} a={{ label: d.me.name, win: d.p_win }} b={{ label: d.opponent.name, win: 1 - d.p_win }} />
      <p className="mt-3 text-sm">
        <span className="num font-bold">{winPct(d.p_win)}</span> chance to win: you would win {weeksInTen(d.p_win)}.
      </p>
      <p className="mt-1 text-[12px] text-muted">
        <span className="num">{d.freshness.n_sim}</span> simulated weeks, using the lock calls from the Lock-In page for you and our best guess at his.
        You have <span className="num font-semibold">{p1(d.me.banked)}</span> banked to his <span className="num font-semibold">{p1(d.opponent.banked)}</span>
        {gap !== 0 && <> ({d1(gap)} for you)</>}.
      </p>
    </Card>
  );
}

// ------------------------------------------------------------------ page

export default function NbaMatchup() {
  useTitle("Matchup");
  const { week, sport } = useApp();
  const league = useNbaLeague();
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: ["nba-matchup", league, week],
    queryFn: () => api.nbaMatchup(league!, week),
    enabled: !!league,
    staleTime: 60_000,
    refetchInterval: 120_000,
    retry: false,
  });
  const refresh = useMutation({
    mutationFn: () => api.nbaMatchup(league!, week, true),
    onSuccess: (data) => qc.setQueryData(["nba-matchup", league, week], data),
  });
  const d = q.data;
  // Both lineups stacked made this page 12,000 px tall on a phone: show one side at a time there.
  const phone = useMedia("(max-width: 1023px)");
  const [picked, setPicked] = useState<"you" | "opp" | "both" | null>(null);
  const view = picked ?? (phone ? "you" : "both");

  const header = (
    <PageHeader
      icon={<Swords className="size-5" aria-hidden />}
      title="Matchup"
      description={d ? `Your week against ${d.opponent.name}: both lineups, what is banked and what is still to play.` : `Your ${sport.name.toLowerCase()} week against your opponent, side by side.`}
      meta={d ? <><Badge tone="accent">{d.league}</Badge><Badge>{d.season} &middot; Week {d.week}</Badge></> : undefined}
      actions={league ? (
        <Button size="sm" icon={<RotateCw className="size-3.5" aria-hidden />} disabled={q.isFetching || refresh.isPending} onClick={() => refresh.mutate()}>
          Refresh
        </Button>
      ) : undefined}
    />
  );

  if (!league) return <div className="fade-in">{header}<NbaNoLeague what="The matchup view" /></div>;

  return (
    <div className="fade-in">
      {header}
      {q.isLoading && <BlockSkeleton label="Loading the matchup" heights={[150, 420, 260]} />}
      {q.isError && !d && <NbaError title="Couldn't build the matchup" error={q.error} onRetry={() => void q.refetch()} />}
      {refresh.isError && <p className="mb-3 text-[13px] text-bad" role="alert">Couldn't refresh the matchup. Try again in a minute.</p>}
      {d && (
        <>
          <DataStatus q={q} />
          <Hero d={d} />
          <UnmatchedNotice unmatched={d.unmatched} className="mb-4" />
          <section className="mb-6" aria-labelledby="lineups-h">
            <SectionTitle
              title={<span id="lineups-h">Lineups</span>}
              actions={(
                <ViewSwitch
                  label="Which lineup to show" value={view} onChange={setPicked}
                  options={[{ value: "you", label: "You" }, { value: "opp", label: "Opponent" }, { value: "both", label: "Both" }]}
                />
              )}
            />
            <div className={cn("grid gap-4", view === "both" && "lg:grid-cols-2")}>
              {view !== "opp" && <TeamCard side={d.me} mine label="You" />}
              {view !== "you" && <TeamCard side={d.opponent} mine={false} label="Opponent" />}
            </div>
          </section>
          <Pending list={d.opponent.pending ?? []} name={d.opponent.name} now={d.now} />
          <Timeline d={d} />
          <details className="mb-8 rounded-xl border border-line bg-surface px-4 py-3 text-[12px] text-muted">
            <summary className="flex min-h-11 cursor-pointer select-none items-center font-medium">
              Data notes{d.warnings.length ? ` (${d.warnings.length})` : ""}
              <span className="ml-2 font-normal">box scores through {d.freshness.box_through ? fmtDay(d.freshness.box_through) : EM}</span>
            </summary>
            {d.warnings.length > 0 ? (
              <ul className="mt-2 space-y-1.5">
                {d.warnings.map((w, i) => (
                  <li key={i} className="flex items-start gap-2"><AlertCircle className="mt-0.5 size-3.5 shrink-0 text-warn" aria-hidden /><span>{tidy(w)}</span></li>
                ))}
              </ul>
            ) : <p className="mt-2">Nothing was inferred or missing.</p>}
          </details>
        </>
      )}
      <span className={cn("sr-only")} aria-live="polite">{refresh.isPending ? "Refreshing the matchup" : ""}</span>
    </div>
  );
}
