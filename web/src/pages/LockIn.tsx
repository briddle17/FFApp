import { useEffect, useMemo, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertCircle, CheckCircle2, ChevronDown, CircleHelp, Clock, Link2, Lock, RotateCw, Timer, Undo2, X } from "lucide-react";
import { api } from "@/lib/api";
import { useApp } from "@/app/context";
import type {
  NbaBenchPlayer, NbaGame, NbaLockinResponse, NbaPlayerRef, NbaRecommendation, NbaSlot,
} from "@/lib/types";
import { EM as DASH, fmtDay, fmtTip, countdown, parseTs as parse, p1 as pts, lockRule, pointsOfChance, rangeTxt, slug, tidy, weeksInTen, winPct, useNbaLeague, useServerNow } from "@/lib/nba";
import { cn } from "@/lib/cn";
import { useTitle } from "@/lib/useTitle";
import { Badge, Card, SectionTitle } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { EmptyState } from "@/components/ui/States";
import { BlockSkeleton, DataStatus, InjuryChip, InjuryNews, NbaError, UnmatchedNotice, injuryInfoOf } from "@/components/nba";
import { PageHeader } from "@/components/ui/PageHeader";
import { PositionChip, RangeBar } from "@/components/player";
import { SideDot, StatTile, WinProbabilityBar } from "@/components/stats";

/** Groups further away than this start collapsed: nothing to decide yet. */
const FAR_MS = 6 * 3_600_000;
const cardId = (r: Pick<NbaRecommendation, "player_id" | "slot_index">) => `decision-${slug(r.player_id)}-${r.slot_index}`;

/** What the page needs to undo a lock (the toast and the lineup both offer it). */
interface LockRef { player_id: string; game_date: string; name: string }

// ------------------------------------------------------------------ pieces

/** Opponent slots whose lock state is a guess (inferred from Sleeper's numbers, or unknown): the headline relies on them. */
function guessedSlots(slots: NbaSlot[]): { name: string; why: string }[] {
  const out: { name: string; why: string }[] = [];
  for (const s of slots) {
    if (!s.player) continue;
    if (s.state === "locked" && s.locked_game?.inferred) out.push({ name: s.player.name, why: "lock inferred" });
    else if (s.lock_certainty === "unknown" || (s.state === "pending" && s.lock_question)) out.push({ name: s.player.name, why: "not sure if locked" });
  }
  return out;
}

function Header({ d }: { d: NbaLockinResponse }) {
  const ahead = d.me.banked - d.opponent.banked;
  const theirs = guessedSlots(d.opponent_slots);
  const mine = d.slots.filter((s) => s.player && s.lock_certainty === "unknown");
  return (
    <div className="mb-5 space-y-3">
      <Card>
        <div className="mb-3 flex flex-wrap items-center justify-between gap-x-4 gap-y-1 text-sm">
          <span className="flex min-w-0 items-center gap-2 font-semibold"><SideDot side="a" /><span className="truncate">{d.me.name}</span></span>
          <span className="text-[12px] text-subtle">chance to win week {d.week}</span>
          <span className="flex min-w-0 items-center gap-2 font-semibold"><span className="truncate">{d.opponent.name}</span><SideDot side="b" /></span>
        </div>
        <WinProbabilityBar fmt={winPct} a={{ label: d.me.name, win: d.p_win }} b={{ label: d.opponent.name, win: 1 - d.p_win }} />
        <p className="mt-3 text-sm" data-testid="win-words">
          <span className="num font-bold">{winPct(d.p_win)}</span> chance to win: you would win {weeksInTen(d.p_win)}.
        </p>
        <p className="mt-1 text-[12px] text-subtle">
          Under the recommended calls below, from {d.freshness.n_sim} simulated rest-of-week outcomes.
        </p>
        {(theirs.length > 0 || mine.length > 0) && (
          <ul className="mt-2 space-y-1 text-[12px] text-warn" data-testid="guess-note">
            {theirs.length > 0 && (
              <li className="flex items-start gap-1.5">
                <CircleHelp className="mt-0.5 size-3.5 shrink-0" aria-hidden />
                <span>
                  Based on a guess about {theirs.length} of {d.opponent.name}'s {theirs.length === 1 ? "slot" : "slots"} ({theirs.map((t) => `${t.name}: ${t.why}`).join("; ")}).
                  Sleeper doesn't show their locks.
                </span>
              </li>
            )}
            {mine.length > 0 && (
              <li className="flex items-start gap-1.5">
                <CircleHelp className="mt-0.5 size-3.5 shrink-0" aria-hidden />
                <span>We can't tell if you locked {mine.map((m) => m.player!.name).join(", ")}. Tell us on the card if you did.</span>
              </li>
            )}
          </ul>
        )}
      </Card>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
        <StatTile
          label="Your projected total" tone="accent" value={pts(d.total.mean)}
          sub={<span className="num" title="Nine weeks in ten land inside this range">Likely range {rangeTxt(d.total.q05, d.total.q95)}</span>}
        />
        <StatTile
          label={`${d.opponent.name} projected`} value={pts(d.opp_total.mean)}
          sub={<span className="num" title="Nine weeks in ten land inside this range">Likely range {rangeTxt(d.opp_total.q05, d.opp_total.q95)}</span>}
        />
        <StatTile
          label="Banked so far" value={pts(d.me.banked)}
          delta={ahead === 0 ? undefined : { text: `${pts(Math.abs(ahead))} ${ahead > 0 ? "ahead" : "behind"}`, direction: ahead > 0 ? "up" : "down" }}
          sub={<span className="num">vs {pts(d.opponent.banked)}</span>}
        />
      </div>
    </div>
  );
}

/** The change in win chance between the two choices, said once ("+13 points of win chance if you wait"). */
function chanceLine(r: NbaRecommendation): { text: string; tone: "good" | "muted" } {
  const diff = pointsOfChance(r.p_win_wait, r.p_win_lock);
  if (diff === null || Math.abs(diff) < 1) return { text: "Your win chance is about the same whether you lock or wait.", tone: "muted" };
  return diff > 0
    ? { text: `+${diff} points of win chance if you wait`, tone: "good" }
    : { text: `+${-diff} points of win chance if you lock`, tone: "good" };
}

function CertaintyChip({ level }: { level: NbaSlot["lock_certainty"] }) {
  if (level === "unknown") return <Badge tone="warn" title="Sleeper's number could be a lock or just lagging; we can't tell yet"><CircleHelp className="size-3" aria-hidden />Not sure if locked</Badge>;
  if (level === "inferred") return <Badge tone="neutral" title="Worked out from repeated reads of Sleeper's score, not from a record you made"><CircleHelp className="size-3" aria-hidden />Lock state inferred</Badge>;
  return null;
}

function DecisionCard({ r, slot, now, onLock, locking, error }: {
  r: NbaRecommendation; slot: NbaSlot | undefined; now: number | null; onLock: () => void; locking: boolean; error: string | null;
}) {
  const left = r.deadline && now !== null ? parse(r.deadline) - now : null;
  const urgent = left !== null && left < 3_600_000;
  const soon = left !== null && left < 3 * 3_600_000;
  const isLock = r.action === "LOCK";
  const ask = r.ask_lock ?? !!(r.lock_question ?? slot?.lock_question);
  const question = r.lock_question ?? slot?.lock_question ?? "Sleeper still shows an earlier score for this slot. Did you already lock it?";
  const evDiffers = r.ev_action !== r.action;
  const chance = chanceLine(r);
  const info = injuryInfoOf(slot?.player);
  const rule = lockRule(r);

  return (
    <Card id={cardId(r)} tabIndex={-1} className="scroll-mt-24 outline-none focus-visible:ring-2 focus-visible:ring-accent">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <PositionChip position={r.slot} />
            <h3 className="truncate text-[15px] font-semibold">{r.name}</h3>
            {slot?.player && <InjuryChip info={info} legacy={slot.player.injury} />}
            <CertaintyChip level={r.lock_certainty ?? slot?.lock_certainty} />
          </div>
        </div>
        <Badge tone={isLock ? "good" : "warn"} className="px-2.5 py-1 text-[13px]">
          {isLock ? <Lock className="size-3.5" aria-hidden /> : <Timer className="size-3.5" aria-hidden />}{r.action}
        </Badge>
      </div>

      <p className="num mt-3 text-xl font-bold leading-tight" data-testid="lock-rule" data-rule={rule.kind} data-call={r.action}>{rule.head}</p>
      <p className="mt-0.5 text-[13px] text-muted">
        You have <span className="num font-semibold text-fg">{pts(r.score)}</span> banked from his {fmtDay(r.game.date)} game vs {r.game.opp}
        {rule.kind === "agree" ? (r.score >= r.v_next ? ", which clears that bar." : ", which is below that bar.") : `. Playing on is worth about ${pts(r.v_next)} on average. ${rule.sub}`}
      </p>
      {evDiffers && rule.kind === "agree" && (
        <p className="mt-1 text-[12px] text-subtle">
          On points alone this would be a {r.ev_action}. The call above also weighs who is ahead this week.
        </p>
      )}

      <p className="mt-3 text-[14px] leading-relaxed">{tidy(r.reason)}</p>
      <p className={cn("num mt-2 text-[14px] font-semibold", chance.tone === "good" ? "text-accent" : "text-muted")} data-testid="chance-line">{chance.text}</p>

      {info && <InjuryNews info={info} className="mt-2" />}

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

      <details className="mt-2 text-[12px] text-muted">
        <summary className="flex min-h-11 cursor-pointer select-none items-center font-medium">The numbers behind this</summary>
        <p className="num pb-1">
          Lock now: {winPct(r.p_win_lock)} to win the week, {pts(r.ev_lock)} projected points. Wait: {winPct(r.p_win_wait)}, {pts(r.ev_wait)}.
          Both are for the whole week, given the earlier calls.
        </p>
      </details>

      {ask && <p className="mt-1 rounded-md bg-warn-soft px-2.5 py-1.5 text-[12px] text-warn">{question}</p>}
      <div className="mt-3 flex flex-wrap items-center gap-3 border-t border-line pt-3">
        <Button size="sm" className="min-h-11 sm:min-h-0" icon={<CheckCircle2 className="size-3.5" aria-hidden />} loading={locking} onClick={onLock}>
          I already locked this
        </Button>
        {error && <span className="text-[12px] text-bad" role="alert">{error}</span>}
      </div>
    </Card>
  );
}

/** One row of the "Decide now" strip: tap it to jump to its card. */
function DecideRow({ r, now, onJump }: { r: NbaRecommendation; now: number | null; onJump: (id: string) => void }) {
  const left = r.deadline && now !== null ? parse(r.deadline) - now : null;
  const isLock = r.action === "LOCK";
  return (
    <li>
      <a
        href={`#${cardId(r)}`}
        onClick={(e) => { e.preventDefault(); onJump(cardId(r)); }}
        className="grid min-h-11 grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-x-3 rounded-lg px-2 py-1.5 hover:bg-surface-2 focus-visible:ring-2 focus-visible:ring-accent"
      >
        <Badge tone={isLock ? "good" : "warn"} className="w-[62px] justify-center py-1 text-[12px]">
          {isLock ? <Lock className="size-3" aria-hidden /> : <Timer className="size-3" aria-hidden />}{r.action}
        </Badge>
        <span className="min-w-0">
          <span className="block truncate text-[14px] font-semibold">{r.name}</span>
          <span className="num block text-[12px] text-muted">
            banked {pts(r.score)} &middot; {lockRule(r).kind === "agree" ? `lock at ${pts(r.v_next)}+` : lockRule(r).kind === "points-lock" ? "points say lock, win chance says wait" : "points say wait, win chance says lock"}
          </span>
        </span>
        <span className={cn("num text-right text-[13px] font-semibold", left !== null && left < 3_600_000 ? "text-bad" : "text-fg")}>
          {left === null ? (r.deadline ? fmtTip(r.deadline) : "no game") : countdown(left)}
        </span>
      </a>
    </li>
  );
}

/** "Decide now": the next deadline and one row per open call, most urgent first. */
function DecideNow({ recs, now, onJump }: { recs: NbaRecommendation[]; now: number | null; onJump: (id: string) => void }) {
  if (recs.length === 0) return null;
  const next = recs.find((r) => r.deadline);
  const left = next?.deadline && now !== null ? parse(next.deadline) - now : null;
  const locks = recs.filter((r) => r.action === "LOCK").length;
  return (
    <section className="mb-5" aria-labelledby="decide-h" data-testid="decide-now">
      <Card padded={false} className="overflow-hidden">
        <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 border-b border-line px-4 py-3">
          <h2 id="decide-h" className="text-[15px] font-semibold tracking-tight">Decide now</h2>
          <p className="num text-[13px] text-muted">
            {next?.deadline
              ? <>Next deadline <span className="font-semibold text-fg">{fmtTip(next.deadline)}</span>{left !== null && <> &middot; in <span className="font-semibold text-fg">{countdown(left)}</span></>}</>
              : "No game left for these players"}
            {" "}&middot; {recs.length} {recs.length === 1 ? "call" : "calls"}: {locks} lock, {recs.length - locks} wait
          </p>
        </div>
        <ul className="px-2 py-1.5" aria-label="Open lock calls, most urgent first">
          {recs.map((r) => <DecideRow key={`${r.player_id}-${r.slot_index}`} r={r} now={now} onJump={onJump} />)}
        </ul>
      </Card>
    </section>
  );
}

const sortedRecs = (rs: NbaRecommendation[]) =>
  [...rs].sort((a, b) => (a.deadline ?? "9999").localeCompare(b.deadline ?? "9999") || a.slot_index - b.slot_index);

/** Cards grouped by deadline; groups more than ~6 hours away start collapsed. */
function Decisions({ d, now, onLock, lockingKey, errorKey, lockError, open, setOpen }: {
  d: NbaLockinResponse; now: number | null; onLock: (r: NbaRecommendation) => void; lockingKey: string | null;
  errorKey: string | null; lockError: string | null; open: Record<string, boolean>; setOpen: (k: string, v: boolean) => void;
}) {
  const recs = useMemo(
    () => [...d.recommendations].sort((a, b) => (a.deadline ?? "9999").localeCompare(b.deadline ?? "9999") || a.slot_index - b.slot_index),
    [d.recommendations],
  );
  const groups = useMemo(() => {
    const m = new Map<string, NbaRecommendation[]>();
    for (const r of recs) m.set(r.deadline ?? "none", [...(m.get(r.deadline ?? "none") ?? []), r]);
    return [...m.entries()];
  }, [recs]);
  const key = (r: NbaRecommendation) => `${r.player_id}-${r.slot_index}`;
  return (
    <section className="mb-6" aria-labelledby="decisions-h">
      <SectionTitle
        title={<span id="decisions-h">Lock decisions</span>}
        hint={recs.length ? "Grouped by deadline, most urgent first. Act on them in this order: each call assumes the earlier ones." : undefined}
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
            Pressed by mistake? Undo it right after, or from the lineup below.
          </p>
          <div className="space-y-4">
            {groups.map(([dl, rs]) => {
              const left = dl !== "none" && now !== null ? parse(dl) - now : null;
              const expanded = open[dl] ?? (left === null || left <= FAR_MS);
              const gid = `group-${slug(dl)}`;
              return (
                <div key={dl}>
                  <button
                    type="button" aria-expanded={expanded} aria-controls={gid} onClick={() => setOpen(dl, !expanded)}
                    className="flex min-h-11 w-full cursor-pointer items-center justify-between gap-3 rounded-lg px-1 text-left hover:bg-surface-2"
                  >
                    <span className="min-w-0 text-[14px] font-semibold">
                      {dl === "none" ? "No game left" : `Before ${fmtTip(dl)}`}
                      <span className="num font-normal text-muted"> &middot; {rs.length} {rs.length === 1 ? "call" : "calls"}{left !== null && ` · in ${countdown(left)}`}</span>
                    </span>
                    <ChevronDown className={cn("size-4 shrink-0 text-muted transition", expanded && "rotate-180")} aria-hidden />
                  </button>
                  <div id={gid} hidden={!expanded} className="mt-2">
                    {expanded && (
                      <div className="grid gap-3 lg:grid-cols-2">
                        {rs.map((r) => (
                          <DecisionCard
                            key={key(r)} r={r} slot={d.slots[r.slot_index]} now={now} onLock={() => onLock(r)}
                            locking={lockingKey === key(r)} error={errorKey === key(r) ? lockError : null}
                          />
                        ))}
                      </div>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        </>
      )}
    </section>
  );
}

/** Bottom toast after "I already locked this": the undo is one tap away for a few seconds, and stays on the lineup. */
function UndoToast({ toast, onUndo, onClose, busy }: { toast: { text: string; undo: LockRef | null }; onUndo: () => void; onClose: () => void; busy: boolean }) {
  useEffect(() => {
    const id = setTimeout(onClose, 12_000);
    return () => clearTimeout(id);
  }, [toast, onClose]);
  return (
    <div
      role="status" aria-live="polite" data-testid="undo-toast"
      className="fixed inset-x-4 bottom-4 z-50 flex items-center gap-2 rounded-xl border border-line-strong bg-surface px-4 py-2 shadow-lg sm:left-auto sm:w-[400px]"
    >
      <span className="min-w-0 flex-1 text-[13px]">{toast.text}</span>
      {toast.undo && (
        <Button size="sm" className="min-h-11 shrink-0 sm:min-h-0" icon={<Undo2 className="size-3.5" aria-hidden />} loading={busy} onClick={onUndo}>Undo</Button>
      )}
      <button type="button" aria-label="Dismiss" onClick={onClose} className="grid size-11 shrink-0 cursor-pointer place-items-center rounded-lg text-muted hover:bg-surface-2 sm:size-8">
        <X className="size-4" aria-hidden />
      </button>
    </div>
  );
}

function ConfidenceBadge({ g }: { g: NonNullable<NbaSlot["locked_game"]> }) {
  if (g.source === "manual") return <Badge tone="good" title="You recorded this lock">manual</Badge>;
  return <Badge tone="warn" title={g.note}>inferred</Badge>;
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

function SlotDetail({ s, recs, onJump, onUndo, undoing }: { s: NbaSlot; recs: NbaRecommendation[]; onJump: (id: string) => void; onUndo: (r: LockRef) => void; undoing: boolean }) {
  const num = "num font-semibold text-fg";
  if (s.state === "locked" && s.locked_game) {
    const g = s.locked_game;
    return (
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <span><span className={num}>{pts(g.points ?? s.credited)}</span> {g.opp ? `vs ${g.opp}` : ""} &middot; {fmtDay(g.date)}</span>
        <ConfidenceBadge g={g} />
        {g.source === "manual" && s.player && (
          <Button
            size="sm" className="min-h-11 sm:min-h-0" icon={<Undo2 className="size-3.5" aria-hidden />} loading={undoing}
            aria-label={`Undo the lock you recorded for ${s.player.name}`}
            onClick={() => onUndo({ player_id: s.player!.id, game_date: g.date, name: s.player!.name })}
          >
            Undo lock
          </Button>
        )}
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
          <a href={`#${cardId(r)}`} onClick={(e) => { e.preventDefault(); onJump(cardId(r)); }} className="ml-2 inline-flex min-h-11 items-center font-medium text-accent hover:underline lg:min-h-0">
            {r.action}
          </a>
        )}
      </div>
    );
  }
  if (s.state === "live") {
    const g = s.games.find((x) => x.status === "live");
    const final = g?.proj?.mean;
    const fl = g?.frac_left;
    return (
      <div data-testid="live-slot">
        In play{g ? ` vs ${g.opp}` : ""}
        {g?.partial != null ? <> &middot; <span className={num}>{pts(g.partial)}</span> so far</> : " · awaiting box score"}
        {final != null && <> &middot; projected final <span className={num}>{pts(final)}</span></>}
        {fl != null && <> &middot; about {Math.round(fl * 100)}% of the game left</>}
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

function Lineup({ d, onJump, onUndo, undoing }: { d: NbaLockinResponse; onJump: (id: string) => void; onUndo: (r: LockRef) => void; undoing: boolean }) {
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
                  {s.player && <InjuryChip info={injuryInfoOf(s.player)} legacy={s.player.injury} />}
                  {s.lock_certainty === "unknown" && s.state !== "locked" && <CertaintyChip level="unknown" />}
                  <Badge tone={b.tone} className="ml-auto">{b.label}</Badge>
                </div>
                <div className="mt-1"><SlotDetail s={s} recs={d.recommendations} onJump={onJump} onUndo={onUndo} undoing={undoing} /></div>
                {s.player && <InjuryNews info={injuryInfoOf(s.player)} className="mt-1.5" />}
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
        <InjuryChip info={injuryInfoOf(player)} legacy={player.injury} />
        {tag}
      </div>
      <InjuryNews info={injuryInfoOf(player)} className="mb-1.5" />
      <ul className="space-y-1">
        {upcoming.map((g) => (
          <li key={g.game_id} className="grid grid-cols-[88px_minmax(0,1fr)_48px] items-center gap-x-2 text-[12px] sm:grid-cols-[150px_minmax(0,1fr)_56px_72px]">
            <span className="truncate text-muted">
              {fmtTip(g.tip)} <span className="text-subtle">{g.home ? "vs" : "@"} {g.opp}</span>
            </span>
            <RangeBar p10={g.proj!.p10} p90={g.proj!.p90} proj={g.proj!.mean} max={max} position={pos} />
            <span className="num text-right text-sm font-bold">{pts(g.proj!.mean)}</span>
            <span className="num hidden text-right text-subtle sm:block" title="Chance he plays">{g.p_play === null ? DASH : `${Math.round(g.p_play * 100)}% to play`}</span>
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
        hint="Projected fantasy points for each remaining game. The bar is the likely range (a bad game to a great one); the tick is the projection."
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
            <li key={i} className="flex items-start gap-2"><AlertCircle className="mt-0.5 size-3.5 shrink-0 text-warn" aria-hidden /><span>{tidy(w)}</span></li>
          ))}
        </ul>
      ) : <p className="mt-2">Nothing was inferred or missing.</p>}
      {d.unmatched && d.unmatched.n_free_agents > 0 && (
        <p className="mt-2">{d.unmatched.n_free_agents} free agents couldn't be matched to a projection, so the waiver list can't see them.</p>
      )}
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
  const { week, sport } = useApp();
  const league = useNbaLeague();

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

  // collapsed / expanded deadline groups (default: collapse the ones more than ~6 h away)
  const [open, setOpenMap] = useState<Record<string, boolean>>({});
  const setOpen = (k: string, v: boolean) => setOpenMap((m) => ({ ...m, [k]: v }));
  const [toast, setToast] = useState<{ text: string; undo: LockRef | null } | null>(null);

  const lock = useMutation({
    mutationFn: (r: NbaRecommendation) => api.nbaLock({ league: league!, player_id: r.player_id, game_date: r.game.date, points: r.score, week }),
    onSuccess: (_res, r) => {
      void qc.invalidateQueries({ queryKey: ["nba-lockin"] });
      setToast({ text: `Recorded ${r.name}'s ${pts(r.score)} as locked.`, undo: { player_id: r.player_id, game_date: r.game.date, name: r.name } });
    },
  });
  const undo = useMutation({
    mutationFn: (r: LockRef) => api.nbaUndoLock({ league: league!, player_id: r.player_id, game_date: r.game_date, week }),
    onSuccess: (_res, r) => {
      void qc.invalidateQueries({ queryKey: ["nba-lockin"] });
      setToast({ text: `Undone: ${r.name} is advised on again.`, undo: null });
    },
    onError: (e) => setToast({ text: `Couldn't undo: ${(e as Error).message}`, undo: null }),
  });

  /** Scroll to a card, opening its group first if it is collapsed, and move focus there for keyboard users. */
  const jump = (id: string) => {
    const rec = q.data?.recommendations.find((r) => cardId(r) === id);
    if (rec) setOpen(rec.deadline ?? "none", true);
    setTimeout(() => {
      const el = document.getElementById(id);
      if (!el) return;
      const calm = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      el.scrollIntoView({ behavior: calm ? "auto" : "smooth", block: "start" });
      el.focus({ preventScroll: true });
    }, 60);
  };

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

  const keyOf = (r: NbaRecommendation) => `${r.player_id}-${r.slot_index}`;
  return (
    <div className="fade-in">
      {header}
      {q.isLoading && <BlockSkeleton label="Loading lock-in advice" heights={[150, 200, 360]} />}
      {q.isError && !q.data && <NbaError title="Couldn't build lock-in advice" error={q.error} onRetry={() => void q.refetch()} />}
      {refresh.isError && <p className="mb-3 text-[13px] text-bad" role="alert">Couldn't refresh the advice. Try again in a minute.</p>}
      {q.data && <DataStatus q={q} />}
      {q.data && (
        <>
          <UnmatchedNotice unmatched={q.data.unmatched} className="mb-4" />
          <DecideNow recs={sortedRecs(q.data.recommendations)} now={now} onJump={jump} />
          <Header d={q.data} />
          <Decisions
            d={q.data} now={now} onLock={(r) => lock.mutate(r)} lockingKey={lock.isPending && lock.variables ? keyOf(lock.variables) : null}
            errorKey={lock.isError && lock.variables ? keyOf(lock.variables) : null} lockError={lock.isError ? (lock.error as Error).message : null}
            open={open} setOpen={setOpen}
          />
          <Lineup d={q.data} onJump={jump} onUndo={(r) => undo.mutate(r)} undoing={undo.isPending} />
          <Upcoming d={q.data} />
          <Notes d={q.data} />
        </>
      )}
      {toast && <UndoToast toast={toast} busy={undo.isPending} onClose={() => setToast(null)} onUndo={() => toast.undo && undo.mutate(toast.undo)} />}
    </div>
  );
}
