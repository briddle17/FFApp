import { useEffect, useMemo, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertCircle, CheckCircle2, Clock, Link2, Lock, RotateCw, Timer } from "lucide-react";
import { api } from "@/lib/api";
import { useApp } from "@/app/context";
import type {
  NbaBenchPlayer, NbaGame, NbaLockinResponse, NbaPlayerRef, NbaRecommendation, NbaSlot,
} from "@/lib/types";
import { DASH, pct, pts, range } from "@/lib/format";
import { cn } from "@/lib/cn";
import { useTitle } from "@/lib/useTitle";
import { Badge, Card, SectionTitle } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { CardSkeleton, EmptyState, ErrorState } from "@/components/ui/States";
import { PageHeader } from "@/components/ui/PageHeader";
import { InjuryTag, PositionChip, RangeBar } from "@/components/player";
import { SideDot, StatTile, WinProbabilityBar } from "@/components/stats";

// ------------------------------------------------------------------ time helpers
// The API sends naive ISO strings in US Eastern. Everything is parsed as if it were UTC so that differences
// between two of them are exact and the display does not depend on the browser's time zone.

const parse = (iso: string) => Date.parse(iso.length <= 10 ? `${iso}T00:00:00Z` : `${iso.slice(0, 16)}Z`);
const fmtTip = (iso: string) =>
  new Date(parse(iso)).toLocaleString("en-US", { weekday: "short", hour: "numeric", minute: "2-digit", timeZone: "UTC" });
const fmtDay = (iso: string) =>
  new Date(parse(iso)).toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric", timeZone: "UTC" });

function countdown(ms: number): string {
  if (ms <= 0) return "tipped off";
  const m = Math.floor(ms / 60_000);
  const d = Math.floor(m / 1440);
  const h = Math.floor((m % 1440) / 60);
  if (d > 0) return `${d}d ${h}h`;
  if (h > 0) return `${h}h ${String(m % 60).padStart(2, "0")}m`;
  if (m > 0) return `${m}m`;
  return "under a minute";
}

/** Server "now" advanced by the time since the data arrived, re-rendered every 30 s so countdowns stay live. */
function useServerNow(serverNow: string | undefined, receivedAt: number): number | null {
  const [tick, setTick] = useState(0);
  useEffect(() => {
    const id = setInterval(() => setTick((t) => t + 1), 30_000);
    return () => clearInterval(id);
  }, []);
  void tick;
  if (!serverNow) return null;
  return parse(serverNow) + (Date.now() - receivedAt);
}

const slug = (s: string) => s.replace(/[^a-z0-9]+/gi, "-").toLowerCase();

// ------------------------------------------------------------------ pieces

function Header({ d }: { d: NbaLockinResponse }) {
  const ahead = d.me.banked - d.opponent.banked;
  return (
    <div className="mb-5 space-y-3">
      <Card>
        <div className="mb-3 flex flex-wrap items-center justify-between gap-x-4 gap-y-1 text-sm">
          <span className="flex min-w-0 items-center gap-2 font-semibold"><SideDot side="a" /><span className="truncate">{d.me.name}</span></span>
          <span className="text-[12px] text-subtle">chance to win week {d.week}</span>
          <span className="flex min-w-0 items-center gap-2 font-semibold"><span className="truncate">{d.opponent.name}</span><SideDot side="b" /></span>
        </div>
        <WinProbabilityBar a={{ label: d.me.name, win: d.p_win }} b={{ label: d.opponent.name, win: 1 - d.p_win }} />
        <p className="mt-3 text-[12px] text-subtle">
          Under the recommended calls below, from {d.freshness.n_sim} simulated rest-of-week outcomes.
        </p>
      </Card>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
        <StatTile
          label="Your projected total" tone="accent" value={pts(d.total.mean)}
          sub={<span className="num">5–95%: {range(d.total.q05, d.total.q95)}</span>}
        />
        <StatTile
          label={`${d.opponent.name} projected`} value={pts(d.opp_total.mean)}
          sub={<span className="num">5–95%: {range(d.opp_total.q05, d.opp_total.q95)}</span>}
        />
        <StatTile
          label="Banked so far" value={pts(d.me.banked)}
          delta={ahead === 0 ? undefined : { text: `${Math.abs(ahead).toFixed(1)} ${ahead > 0 ? "ahead" : "behind"}`, direction: ahead > 0 ? "up" : "down" }}
          sub={<span className="num">vs {pts(d.opponent.banked)}</span>}
        />
      </div>
    </div>
  );
}

function Choice({ label, win, ev, picked }: { label: string; win: number; ev: number; picked: boolean }) {
  return (
    <div className={cn("rounded-lg border px-3 py-2", picked ? "border-accent bg-accent-soft" : "border-line bg-surface-2")}>
      <div className={cn("text-[11px] font-semibold uppercase tracking-wide", picked ? "text-accent" : "text-muted")}>{label}</div>
      <div className="num text-lg font-bold leading-tight">{pct(win, 1)}<span className="ml-1 text-[11px] font-medium text-muted">to win</span></div>
      <div className="num text-[12px] text-muted">{pts(ev)} expected pts</div>
      {picked && <div className="mt-1 text-[11px] font-semibold text-accent">Recommended plan</div>}
    </div>
  );
}

function DecisionCard({ r, slot, now, league, week }: { r: NbaRecommendation; slot: NbaSlot | undefined; now: number | null; league: string; week: number }) {
  const qc = useQueryClient();
  const lock = useMutation({
    mutationFn: () => api.nbaLock({ league, player_id: r.player_id, game_date: r.game.date, points: r.score, week }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["nba-lockin"] }),
  });
  const left = r.deadline && now !== null ? parse(r.deadline) - now : null;
  const urgent = left !== null && left < 3_600_000;
  const soon = left !== null && left < 3 * 3_600_000;
  // Marked by the call itself: win chances on a card are for the whole week given the earlier calls, so several
  // cards can show the same number and a card's chosen option need not equal the headline P(win) exactly.
  const isLock = r.action === "LOCK";
  const ask = r.ask_lock ?? !!(r.lock_question ?? slot?.lock_question);
  const question = r.lock_question ?? slot?.lock_question ?? "Sleeper still shows an earlier score for this slot. Did you already lock it?";
  const evDiffers = r.ev_action !== r.action;

  return (
    <Card id={`decision-${slug(r.player_id)}-${r.slot_index}`} className="scroll-mt-24">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <PositionChip position={r.slot} />
            <h3 className="truncate text-[15px] font-semibold">{r.name}</h3>
            {slot?.player && <InjuryTag status={slot.player.injury} />}
          </div>
          <div className="mt-1 text-[13px] text-muted">
            Banked <span className="num font-semibold text-fg">{pts(r.score)}</span> in his {fmtDay(r.game.date)} game vs {r.game.opp}
          </div>
        </div>
        <div className="flex flex-col items-end gap-1">
          <Badge tone={isLock ? "good" : "warn"} className="px-2.5 py-1 text-[13px]">
            {isLock ? <Lock className="size-3.5" aria-hidden /> : <Timer className="size-3.5" aria-hidden />}{r.action}
          </Badge>
          {evDiffers && (
            <span className="text-[11px] text-subtle" title="A points-only rule (lock if score >= value of playing on) would say the opposite">
              points-only rule says {r.ev_action}
            </span>
          )}
        </div>
      </div>

      <p className="mt-3 text-[14px] leading-relaxed">{r.reason}</p>

      <div className="mt-3 grid grid-cols-2 gap-2">
        <Choice label="Lock it" win={r.p_win_lock} ev={r.ev_lock} picked={isLock} />
        <Choice label="Wait" win={r.p_win_wait} ev={r.ev_wait} picked={!isLock} />
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1 text-[13px]">
        {r.deadline ? (
          <span className={cn("inline-flex items-center gap-1.5 font-semibold", urgent ? "text-bad" : soon ? "text-warn" : "text-fg")}>
            <Clock className="size-4" aria-hidden />
            Decide by {fmtTip(r.deadline)}{left !== null && <span className="num font-medium text-muted">&middot; {countdown(left)} left</span>}
          </span>
        ) : (
          <span className="inline-flex items-center gap-1.5 text-muted"><Clock className="size-4" aria-hidden />No game left: locking only secures the slot</span>
        )}
      </div>

      <p className="num mt-2 text-[12px] text-subtle">
        Lock if his score is at least {pts(r.v_next)} (what playing on is worth). Win chances are for the whole week, given the earlier calls.
      </p>

      {ask && <p className="mt-3 rounded-md bg-warn-soft px-2.5 py-1.5 text-[12px] text-warn">{question}</p>}
      <div className="mt-3 flex flex-wrap items-center gap-3 border-t border-line pt-3">
        <Button size="sm" icon={<CheckCircle2 className="size-3.5" aria-hidden />} loading={lock.isPending} onClick={() => lock.mutate()}>
          I already locked this
        </Button>
        {lock.isError && <span className="text-[12px] text-bad" role="alert">{(lock.error as Error).message}</span>}
      </div>
    </Card>
  );
}

function Decisions({ d, now, league }: { d: NbaLockinResponse; now: number | null; league: string }) {
  const recs = useMemo(
    () => [...d.recommendations].sort((a, b) => (a.deadline ?? "9999").localeCompare(b.deadline ?? "9999") || a.slot_index - b.slot_index),
    [d.recommendations],
  );
  return (
    <section className="mb-6" aria-labelledby="decisions-h">
      <SectionTitle
        title={<span id="decisions-h">Lock decisions</span>}
        hint={recs.length ? "Most urgent deadline first. Act on them in this order: each call assumes the earlier ones." : undefined}
      />
      {recs.length === 0 ? (
        <EmptyState title="Nothing to lock right now" icon={<Lock className="size-5" aria-hidden />}>
          No starter has a finished game that can still be locked. New decisions appear after the next final.
        </EmptyState>
      ) : (
        <>
          <p className="mb-3 rounded-lg border border-line bg-surface-2 px-3 py-2 text-[12px] leading-relaxed text-muted">
            Sleeper does not tell us which scores you have locked. A player whose latest game is already locked looks exactly like one
            who is not, so if you have locked someone, press <strong className="text-fg">I already locked this</strong> and we stop advising on that slot.
          </p>
          <div className="grid gap-3 lg:grid-cols-2">
            {recs.map((r) => (
              <DecisionCard key={`${r.player_id}-${r.slot_index}`} r={r} slot={d.slots[r.slot_index]} now={now} league={league} week={d.week} />
            ))}
          </div>
        </>
      )}
    </section>
  );
}

function ConfidenceBadge({ g }: { g: NonNullable<NbaSlot["locked_game"]> }) {
  if (g.source === "manual") return <Badge tone="good" title="You recorded this lock">manual</Badge>;
  return <Badge tone="warn" title={`${g.note} (${g.confidence} match)`}>inferred &middot; {g.confidence}</Badge>;
}

const STATE_BADGE: Record<NbaSlot["state"], { tone: "good" | "accent" | "warn" | "neutral"; label: string }> = {
  locked: { tone: "good", label: "Locked" },
  pending: { tone: "accent", label: "Lockable" },
  live: { tone: "warn", label: "Live" },
  open: { tone: "neutral", label: "Open" },
  empty: { tone: "neutral", label: "Empty" },
  unknown: { tone: "warn", label: "Unsure" },
};

function nextGame(games: NbaGame[]): NbaGame | undefined {
  return games.find((g) => g.status === "future" || g.status === "live");
}

function SlotDetail({ s, recs }: { s: NbaSlot; recs: NbaRecommendation[] }) {
  const num = "num font-semibold text-fg";
  if (s.state === "locked" && s.locked_game) {
    const g = s.locked_game;
    return (
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <span><span className={num}>{pts(g.points ?? s.credited)}</span> {g.opp ? `vs ${g.opp}` : ""} &middot; {fmtDay(g.date)}</span>
        <ConfidenceBadge g={g} />
      </div>
    );
  }
  if (s.state === "pending" || s.state === "unknown") {
    const r = recs.find((x) => x.slot_index === s.index);
    return (
      <div>
        Banked <span className={num}>{pts(s.credited)}</span>{r ? ` (${fmtDay(r.game.date)} vs ${r.game.opp})` : ""}
        {r?.deadline ? <> &middot; decide by {fmtTip(r.deadline)}</> : null}
        {r && (
          <a href={`#decision-${slug(r.player_id)}-${r.slot_index}`} className="ml-2 font-medium text-accent hover:underline">
            {r.action}
          </a>
        )}
      </div>
    );
  }
  if (s.state === "live") {
    const g = s.games.find((x) => x.status === "live");
    return (
      <div>
        In play{g ? ` vs ${g.opp}` : ""}
        {g?.partial != null ? <> &middot; <span className={num}>{pts(g.partial)}</span> so far</> : " · awaiting box score"}
        {s.credited > 0 && <> &middot; credited <span className={num}>{pts(s.credited)}</span></>}
      </div>
    );
  }
  const n = nextGame(s.games);
  if (s.state === "open" && n) {
    return (
      <div>
        Next: {fmtTip(n.tip)} {n.home ? "vs" : "@"} {n.opp}
        {n.proj && n.proj.mean > 0 ? <> &middot; proj <span className={num}>{pts(n.proj.mean)}</span></> : null}
      </div>
    );
  }
  return <div>{s.state === "empty" ? "No player in this slot" : "No game left this week"}</div>;
}

function Lineup({ d }: { d: NbaLockinResponse }) {
  const { sportHref } = useApp();
  const st = (s: NbaSlot["state"]) => STATE_BADGE[s];
  return (
    <section className="mb-6" aria-labelledby="lineup-h">
      <SectionTitle title={<span id="lineup-h">Your lineup</span>} hint="One game scores per slot. Locked slots are banked; the rest take their last game." />
      <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
        {d.slots.map((s) => {
          const b = st(s.state);
          return (
            <Card key={s.index} padded={false} className="flex items-start gap-3 p-3">
              <div className="w-11 shrink-0 pt-0.5"><PositionChip position={s.slot} className="w-full" /></div>
              <div className="min-w-0 flex-1 text-[12px] text-muted">
                <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                  {s.player ? (
                    <Link to={sportHref(`players/${encodeURIComponent(s.player.id)}`)} className="truncate text-sm font-semibold text-fg hover:text-accent hover:underline">{s.player.name}</Link>
                  ) : (
                    <span className="text-sm font-semibold italic text-bad">(empty)</span>
                  )}
                  {s.player?.team && <span>{s.player.team}</span>}
                  {s.player && <InjuryTag status={s.player.injury} />}
                  <Badge tone={b.tone} className="ml-auto">{b.label}</Badge>
                </div>
                <div className="mt-1"><SlotDetail s={s} recs={d.recommendations} /></div>
              </div>
            </Card>
          );
        })}
      </div>

      <Card className="mt-3">
        <h3 className="text-sm font-semibold">
          Recommended starters{d.lineup.day ? <span className="font-normal text-muted"> for {fmtDay(d.lineup.day)}</span> : null}
        </h3>
        {d.lineup.slots.length === 0 ? (
          <p className="mt-1.5 text-[13px] text-muted">No change: every open slot already has the right player, or the rest are held by locked or lockable players.</p>
        ) : (
          <ul className="mt-2 flex flex-wrap gap-2">
            {d.lineup.slots.map((p) => (
              <li key={`${p.slot_index}-${p.player_id}`} className="flex items-center gap-2 rounded-lg border border-line bg-surface-2 px-2.5 py-1.5 text-[13px]">
                <PositionChip position={p.slot} />
                <Link to={sportHref(`players/${encodeURIComponent(p.player_id)}`)} className="font-semibold hover:text-accent hover:underline">{p.name}</Link>
              </li>
            ))}
          </ul>
        )}
        <p className="mt-2 text-[12px] text-subtle">Only slots that are still free are listed; a slot held by a locked or lockable player stays as it is.</p>
      </Card>
    </section>
  );
}

function PlayerGames({ player, games, tag, max }: { player: NbaPlayerRef; games: NbaGame[]; tag?: ReactNode; max: number }) {
  const { sportHref } = useApp();
  const upcoming = games.filter((g) => (g.status === "future" || g.status === "live") && g.proj && g.proj.p90 > 0);
  if (upcoming.length === 0) return null;
  const pos = player.positions[0] ?? null;
  return (
    <div className="py-3">
      <div className="mb-1.5 flex flex-wrap items-center gap-2">
        <Link to={sportHref(`players/${encodeURIComponent(player.id)}`)} className="text-sm font-semibold hover:text-accent hover:underline">{player.name}</Link>
        <span className="text-[12px] text-muted">{player.team}</span>
        <InjuryTag status={player.injury} />
        {tag}
      </div>
      <ul className="space-y-1">
        {upcoming.map((g) => (
          <li key={g.game_id} className="grid grid-cols-[88px_minmax(0,1fr)_48px] items-center gap-x-2 text-[12px] sm:grid-cols-[150px_minmax(0,1fr)_56px_72px]">
            <span className="truncate text-muted">
              {fmtTip(g.tip)} <span className="text-subtle">{g.home ? "vs" : "@"} {g.opp}</span>
            </span>
            <RangeBar p10={g.proj!.p10} p90={g.proj!.p90} proj={g.proj!.mean} max={max} position={pos} />
            <span className="num text-right text-sm font-bold">{pts(g.proj!.mean)}</span>
            <span className="num hidden text-right text-subtle sm:block" title="Chance he plays">{g.p_play === null ? DASH : `${Math.round(g.p_play * 100)}% play`}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function Upcoming({ d }: { d: NbaLockinResponse }) {
  const max = useMemo(() => {
    let m = 10;
    const all = [...d.slots.flatMap((s) => s.games), ...d.bench.flatMap((b: NbaBenchPlayer) => b.games)];
    for (const g of all) if (g.proj) m = Math.max(m, g.proj.p90);
    return m * 1.05;
  }, [d]);
  const starters = d.slots.filter((s) => s.player);
  const hasAny = [...starters.map((s) => s.games), ...d.bench.map((b) => b.games)].some((gs) => gs.some((g) => g.proj && g.status !== "final" && g.status !== "no_box"));
  return (
    <section className="mb-6" aria-labelledby="upcoming-h">
      <SectionTitle
        title={<span id="upcoming-h">Games still to play</span>}
        hint="Projected fantasy points for each remaining game: the bar is the 10th to 90th percentile, the tick is the mean."
      />
      <Card className="divide-y divide-line py-1 sm:py-2">
        {!hasAny && <p className="py-6 text-center text-[13px] text-muted">No games left this week.</p>}
        {starters.map((s) => s.player && <PlayerGames key={`s${s.index}`} player={s.player} games={s.games} max={max} tag={<Badge>{s.slot}</Badge>} />)}
        {d.bench.map((b) => <PlayerGames key={`b${b.player.id}`} player={b.player} games={b.games} max={max} tag={<Badge tone="neutral">bench</Badge>} />)}
      </Card>
    </section>
  );
}

function Notes({ d }: { d: NbaLockinResponse }) {
  const f = d.freshness;
  return (
    <details className="mb-8 rounded-xl border border-line bg-surface px-4 py-3 text-[12px] text-muted">
      <summary className="cursor-pointer select-none font-medium">
        Data notes{d.warnings.length ? ` (${d.warnings.length})` : ""}
        <span className="ml-2 font-normal text-subtle">
          box scores through {f.box_through ? fmtDay(f.box_through) : DASH} &middot; model fitted {f.model_fitted_on ? fmtDay(f.model_fitted_on) : DASH}
        </span>
      </summary>
      {d.warnings.length > 0 ? (
        <ul className="mt-2 space-y-1.5">
          {d.warnings.map((w, i) => (
            <li key={i} className="flex items-start gap-2"><AlertCircle className="mt-0.5 size-3.5 shrink-0 text-warn" aria-hidden /><span>{w}</span></li>
          ))}
        </ul>
      ) : <p className="mt-2">Nothing was inferred or missing.</p>}
      <p className="mt-3 text-subtle">
        {f.n_sim} simulations &middot; box scores from {f.box_sources.join(", ") || DASH}
        {f.games_missing_box.length > 0 && <> &middot; {f.games_missing_box.length} game(s) without a box score</>}
      </p>
    </details>
  );
}

// ------------------------------------------------------------------ page

export default function LockIn() {
  useTitle("Lock-In");
  const { scoring, leagues, week, sport } = useApp();
  const league = scoring.kind === "league" ? scoring.value : leagues[0]?.key ?? null;

  const q = useQuery({
    queryKey: ["nba-lockin", league, week],
    queryFn: () => api.nbaLockin(league!, week),
    enabled: !!league,
    staleTime: 60_000,
    refetchInterval: 120_000,
    retry: false,
  });
  const refresh = useMutation({ mutationFn: () => api.nbaLockin(league!, week, true) });
  const qc = useQueryClient();
  const now = useServerNow(q.data?.now, q.dataUpdatedAt);

  const header = (
    <PageHeader
      icon={<Lock className="size-5" aria-hidden />}
      title="Lock-In"
      description="Each starting slot scores one game this week. Lock a good score, or wait for a better one."
      meta={q.data ? <><Badge tone="accent">{q.data.league}</Badge><Badge>{q.data.season} &middot; Week {q.data.week}</Badge></> : undefined}
      actions={league ? (
        <Button
          size="sm" icon={<RotateCw className={cn("size-3.5", (q.isFetching || refresh.isPending) && "animate-spin")} aria-hidden />}
          disabled={q.isFetching || refresh.isPending}
          onClick={() => refresh.mutate(undefined, { onSuccess: (data) => qc.setQueryData(["nba-lockin", league, week], data) })}
        >
          Refresh
        </Button>
      ) : undefined}
    />
  );

  if (!league) {
    return (
      <div className="fade-in">
        {header}
        <EmptyState
          icon={<Link2 className="size-5" aria-hidden />} title={`No saved ${sport.name.toLowerCase()} league`}
          action={<Link to="/leagues"><Button variant="primary">Open Leagues</Button></Link>}
        >
          Lock-in advice needs your Sleeper league. On the Leagues page, enter your Sleeper username, press Find leagues, and save the
          basketball league (this app must be set to Basketball so it is saved as one).
        </EmptyState>
      </div>
    );
  }

  return (
    <div className="fade-in">
      {header}
      {q.isLoading && (
        <div className="space-y-3" aria-busy aria-label="Loading lock-in advice">
          <CardSkeleton rows={2} />
          <CardSkeleton rows={4} />
          <p className="text-center text-[12px] text-muted">Simulating the rest of the week. The first run can take up to 15 seconds.</p>
        </div>
      )}
      {q.isError && <ErrorState title="Could not build lock-in advice" error={q.error} onRetry={() => void q.refetch()} />}
      {refresh.isError && <p className="mb-3 text-[13px] text-bad" role="alert">{(refresh.error as Error).message}</p>}
      {q.data && (
        <>
          <Header d={q.data} />
          <Decisions d={q.data} now={now} league={league} />
          <Lineup d={q.data} />
          <Upcoming d={q.data} />
          <Notes d={q.data} />
        </>
      )}
    </div>
  );
}
