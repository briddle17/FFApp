import { Fragment, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertCircle, ArrowDownRight, Armchair, ChevronDown, Clock, Flame, Lock, Play, RotateCw, ShieldCheck, UserPlus, Zap } from "lucide-react";
import { api } from "@/lib/api";
import { useApp } from "@/app/context";
import type { NbaWaiverCandidate, NbaWaiverDrop, NbaWaiversResponse } from "@/lib/types";
import { EM, d1, dChance, fmtTip, int, p1, tidy, winPct, useNbaLeague } from "@/lib/nba";
import { cn } from "@/lib/cn";
import { useTitle } from "@/lib/useTitle";
import { Badge, Card, SectionTitle } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { ToggleChip } from "@/components/ui/Form";
import { EmptyState } from "@/components/ui/States";
import { PageHeader } from "@/components/ui/PageHeader";
import { PositionChip } from "@/components/player";
import { BlockSkeleton, DataStatus, InjuryChip, InjuryNews, NbaError, NbaNoLeague, TapSwitch, UnmatchedNotice, injuryInfoOf } from "@/components/nba";

const POSITIONS = ["PG", "SG", "SF", "PF", "C"];

type Blocked = { reason: string; protected: boolean };

/** The backend's reasons mention internal rules; say the same thing in plain words. */
function plainBlock(reason: string, isProtected: boolean): string {
  const r = tidy(reason);
  if (isProtected) {
    const m = r.match(/^protected \(([^)]*)\):?\s*(.*)$/i);
    const why = m ? m[1].replace(/^./, (c) => c.toUpperCase()) : "Keeper value";
    const rest = m ? m[2].replace(/^./, (c) => c.toUpperCase()) : r;
    return `${why}. ${rest}${/[.!]$/.test(rest) ? "" : "."}`.replace(/\.\.$/, ".");
  }
  if (/already played|forfeit his banked/i.test(r)) return "Already played for you this week; dropping him gives up that score.";
  if (/unsettled|may have locked/i.test(r)) return "His lock isn't confirmed yet; dropping him could give up a banked score.";
  if (/in progress/i.test(r)) return "His game is on right now; he can't be dropped until it ends.";
  return r.replace(/\s*\(rule \d+\)/gi, "").replace(/banked \/ lockable/gi, "banked").replace(/^./, (c) => c.toUpperCase());
}

/** Sign shown with an arrow or word as well as colour (the sign itself carries the meaning for assistive tech). */
function Delta({ text, value, label }: { text: string; value: number; label: string }) {
  return (
    <span className={cn("num font-semibold", value > 0 ? "text-good" : value < 0 ? "text-bad" : "text-muted")}>
      <span className="sr-only">{value > 0 ? "up " : value < 0 ? "down " : ""}{label} </span>{text}
    </span>
  );
}

function Availability({ c }: { c: NbaWaiverCandidate }) {
  const a = c.availability;
  const waivers = a.state === "waivers";
  return (
    <div className="text-[13px]">
      <Badge tone={waivers ? "warn" : "good"} className="text-[12px]" title={a.reason || undefined}>
        {waivers ? <Clock className="size-3" aria-hidden /> : <Zap className="size-3" aria-hidden />}
        {waivers
          ? (a.active_from ? `Claim runs ${fmtTip(a.active_from)}` : "Claim runs at the next waiver run")
          : "Add now: free agent"}
      </Badge>
      <p className="mt-1 text-[12px] text-muted">
        {waivers
          ? "On waivers: only his later games count for you."
          : "His remaining games count for you from the moment you add him."}
      </p>
    </div>
  );
}

/** What the net figure is measured against: the best drop (or none needed). */
function netSub(c: NbaWaiverCandidate): string {
  const dr = c.drops[0];
  return dr?.player ? `after dropping ${dr.player.name}` : "open roster spot";
}

function UseBadge({ use }: { use: "starts" | "bench" }) {
  return use === "starts"
    ? <Badge tone="good" className="text-[12px]"><Play className="size-3" aria-hidden />Would start</Badge>
    : <Badge className="text-[12px]"><Armchair className="size-3" aria-hidden />Bench only</Badge>;
}

function PlayerName({ c }: { c: NbaWaiverCandidate }) {
  const { sportHref } = useApp();
  return (
    <div className="min-w-0">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <Link
          to={sportHref(`players/${encodeURIComponent(c.player.id)}`)}
          className="inline-flex min-h-11 items-center text-[15px] font-semibold hover:text-accent hover:underline lg:min-h-0"
        >
          {c.player.name}
        </Link>
        {c.player.positions.map((p) => <PositionChip key={p} position={p} />)}
        <span className="text-[12px] text-muted">{c.player.team ?? "No team"}</span>
        <InjuryChip info={injuryInfoOf(c.player)} legacy={c.player.injury} />
      </div>
      {injuryInfoOf(c.player) ? <InjuryNews info={injuryInfoOf(c.player)} className="mt-1" />
        : c.player.injury_note && <p className="mt-0.5 text-[12px] text-muted">{c.player.injury_note}</p>}
    </div>
  );
}

// ------------------------------------------------------------------ drops

function DropList({ c, blocked }: { c: NbaWaiverCandidate; blocked: Map<string, Blocked> }) {
  const { sportHref } = useApp();
  if (c.drops.length === 0) return <p className="text-[13px] text-muted">No drop needed: you have an open roster spot.</p>;
  return (
    <ol className="space-y-2" aria-label={`Who to drop for ${c.player.name}`}>
      {c.drops.map((dr: NbaWaiverDrop, i) => {
        const id = dr.player?.id ?? "";
        const b = blocked.get(id);
        const isProtected = !!dr.protected || !!b?.protected;
        const cant = !isProtected && !!b;
        const reasonBlocked = dr.protected_reason ? plainBlock(dr.protected_reason, true) : b ? plainBlock(b.reason, isProtected) : null;
        return (
          <li key={id || i} className="rounded-lg border border-line bg-surface-2 p-3">
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
              <span className="text-[12px] font-semibold text-muted">Option {i + 1}</span>
              {dr.player ? (
                <Link to={sportHref(`players/${encodeURIComponent(dr.player.id)}`)} className="inline-flex min-h-11 items-center text-sm font-semibold hover:text-accent hover:underline lg:min-h-0">{dr.player.name}</Link>
              ) : <span className="text-sm font-semibold">Open roster spot</span>}
              {dr.player?.team && <span className="text-[12px] text-muted">{dr.player.team}</span>}
              {dr.player && <InjuryChip info={injuryInfoOf(dr.player)} legacy={dr.player.injury} />}
              {isProtected && <Badge tone="warn" className="text-[12px]"><ShieldCheck className="size-3" aria-hidden />Protected</Badge>}
              {cant && <Badge className="text-[12px]"><Lock className="size-3" aria-hidden />Can't drop this week</Badge>}
              <span className="num ml-auto text-[12px] text-muted">
                Net <Delta value={dr.combined_points} text={`${d1(dr.combined_points)} pts`} label="points" /> over about 4 weeks
              </span>
            </div>
            <p className="mt-1.5 text-[13px] leading-relaxed">{tidy(dr.reason)}</p>
            {(isProtected || cant) && <p className={cn("mt-1 text-[12px]", isProtected ? "text-warn" : "text-muted")}>{reasonBlocked ?? "You marked this player as protected."}</p>}
          </li>
        );
      })}
    </ol>
  );
}

function DropToggle({ c, blocked, open, onToggle, panel = true }: { c: NbaWaiverCandidate; blocked: Map<string, Blocked>; open: boolean; onToggle: () => void; panel?: boolean }) {
  const id = `drops-${c.player.id}`;
  return (
    <>
      <button
        type="button" aria-expanded={open} aria-controls={id} onClick={onToggle}
        className="inline-flex min-h-11 cursor-pointer items-center gap-1.5 whitespace-nowrap rounded-lg px-1 text-[13px] font-medium text-accent hover:underline lg:min-h-8"
      >
        <ArrowDownRight className="size-4" aria-hidden />
        {open ? "Hide drop options" : `Who to drop (${c.drops.length || "none needed"})`}
        <ChevronDown className={cn("size-4", open && "rotate-180")} aria-hidden />
      </button>
      {panel && <div id={id} hidden={!open} className="mt-2">{open && <DropList c={c} blocked={blocked} />}</div>}
    </>
  );
}

// ------------------------------------------------------------------ cards (phones and tablets)

function Stat({ label, children, sub }: { label: string; children: React.ReactNode; sub?: React.ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="text-[11px] text-muted">{label}</dt>
      <dd className="num text-[15px] font-semibold">{children}</dd>
      {sub && <dd className="text-[11px] text-muted">{sub}</dd>}
    </div>
  );
}

function CandidateCard({ c, blocked, open, onToggle }: { c: NbaWaiverCandidate; blocked: Map<string, Blocked>; open: boolean; onToggle: () => void }) {
  return (
    <Card padded={false} className="p-4">
      <div className="flex items-start gap-3">
        <span className="num mt-1 grid size-8 shrink-0 place-items-center rounded-full bg-accent-soft text-[13px] font-bold text-accent" aria-label={`Rank ${c.rank}`}>{c.rank}</span>
        <div className="min-w-0 flex-1"><PlayerName c={c} /></div>
      </div>
      <div className="mt-2"><Availability c={c} /></div>
      <dl className="mt-3 grid grid-cols-2 gap-x-4 gap-y-3 border-t border-line pt-3">
        <Stat label="Games left this week">{int(c.games_left)}</Stat>
        <Stat label="Chance to win this week"><Delta value={c.this_week.d_p_win} text={dChance(c.this_week.d_p_win)} label="chance to win" /></Stat>
        <Stat label="Points this week"><Delta value={c.this_week.d_exp_points} text={d1(c.this_week.d_exp_points)} label="points" /></Stat>
        <Stat label="Net points, about 4 weeks" sub={netSub(c)}><Delta value={c.value_points} text={d1(c.value_points)} label="points" /></Stat>
        <Stat label="Trending">{c.trending_adds ? <span className="inline-flex items-center gap-1"><Flame className="size-3.5 text-warn" aria-hidden />{int(c.trending_adds)}<span className="text-[11px] font-normal text-muted"> adds today</span></span> : EM}</Stat>
        <Stat label="On your team"><UseBadge use={c.this_week.use} /></Stat>
      </dl>
      {c.claim_priority != null && <p className="num mt-3 text-[12px] text-muted">Claim priority for this add: <span className="font-semibold text-fg">{c.claim_priority}</span></p>}
      <div className="mt-2 border-t border-line pt-2"><DropToggle c={c} blocked={blocked} open={open} onToggle={onToggle} /></div>
    </Card>
  );
}

// ------------------------------------------------------------------ table (desktop)

function CandidateTable({ rows, blocked, openIds, toggle }: { rows: NbaWaiverCandidate[]; blocked: Map<string, Blocked>; openIds: Set<string>; toggle: (id: string) => void }) {
  const th = "h-10 px-3 text-[11px] font-semibold uppercase tracking-wide text-muted";
  return (
    <div className="rounded-xl border border-line bg-surface shadow-card">
      <table className="w-full table-fixed border-collapse text-[13px]">
        <caption className="sr-only">Free agents ranked for your team</caption>
        <colgroup>
          <col style={{ width: 44 }} /><col /><col style={{ width: 210 }} /><col style={{ width: 70 }} /><col style={{ width: 96 }} />
          <col style={{ width: 84 }} /><col style={{ width: 112 }} /><col style={{ width: 104 }} /><col style={{ width: 120 }} />
        </colgroup>
        <thead className="bg-surface-2">
          <tr className="border-b border-line">
            <th scope="col" className={cn(th, "text-left")}><span className="sr-only">Rank</span>#</th>
            <th scope="col" className={cn(th, "text-left")}>Player</th>
            <th scope="col" className={cn(th, "text-left")}>Availability</th>
            <th scope="col" className={cn(th, "text-right")} title="Games left this week">Games</th>
            <th scope="col" className={cn(th, "text-right")} title="Change in your chance to win this week if you add him and make the best drop">Win chance</th>
            <th scope="col" className={cn(th, "text-right")} title="Change in your expected points this week">Points</th>
            <th scope="col" className={cn(th, "text-right")} title="Points he adds to your lineup this week and over about the next 4 weeks, after the best drop">Net, 4 wks</th>
            <th scope="col" className={cn(th, "text-right")} title="People adding him in the last 24 hours, across all Sleeper leagues">Trending</th>
            <th scope="col" className={cn(th, "text-left")}>Role</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((c) => (
            <Fragment key={c.player.id}>
              <tr className={cn("align-top", !openIds.has(c.player.id) && "border-b border-line")}>
                <td className="num px-3 py-3 font-bold text-accent">{c.rank}</td>
                <td className="px-3 py-3"><PlayerName c={c} /><div className="mt-1"><DropToggle panel={false} c={c} blocked={blocked} open={openIds.has(c.player.id)} onToggle={() => toggle(c.player.id)} /></div></td>
                <td className="px-3 py-3"><Availability c={c} /></td>
                <td className="num px-3 py-3 text-right">{int(c.games_left)}</td>
                <td className="num px-3 py-3 text-right"><Delta value={c.this_week.d_p_win} text={dChance(c.this_week.d_p_win)} label="chance to win" /></td>
                <td className="num px-3 py-3 text-right"><Delta value={c.this_week.d_exp_points} text={d1(c.this_week.d_exp_points)} label="points" /></td>
                <td className="num px-3 py-3 text-right"><div className="font-semibold"><Delta value={c.value_points} text={d1(c.value_points)} label="points" /></div><div className="text-[11px] text-muted">{netSub(c)}</div></td>
                <td className="num px-3 py-3 text-right">{c.trending_adds ? int(c.trending_adds) : EM}</td>
                <td className="px-3 py-3"><UseBadge use={c.this_week.use} />{c.claim_priority != null && <div className="num mt-1 text-[11px] text-muted">Claim priority {c.claim_priority}</div>}</td>
              </tr>
              {openIds.has(c.player.id) && (
                <tr id={`drops-${c.player.id}`} className="border-b border-line bg-surface-2/40">
                  <td />
                  <td colSpan={8} className="px-3 pb-4"><DropList c={c} blocked={blocked} /></td>
                </tr>
              )}
            </Fragment>
          ))}
        </tbody>
      </table>
    </div>
  );
}

// ------------------------------------------------------------------ page

function Summary({ d }: { d: NbaWaiversResponse }) {
  const prio = d.me.claim_priority ?? d.me.waiver_position;
  return (
    <Card className="mb-5">
      <div className="grid gap-4 sm:grid-cols-3">
        <div><div className="text-[12px] text-muted">Your chance to win this week</div><div className="num text-2xl font-bold">{winPct(d.baseline.p_win)}</div></div>
        <div><div className="text-[12px] text-muted">Projected points this week</div><div className="num text-2xl font-bold">{p1(d.baseline.exp_points)}</div></div>
        <div>
          <div className="text-[12px] text-muted">Your waiver priority</div>
          <div className={cn("num font-bold", typeof prio === "string" ? "text-lg" : "text-2xl")}>{prio ?? EM}</div>
          <div className="text-[11px] text-muted">{typeof prio === "number" ? "1 means your claim goes first" : prio == null ? "Not available" : ""}</div>
        </div>
      </div>
      <p className="mt-3 text-[12px] text-muted">
        Sorted by net points added to your lineup this week and over about the next 4 weeks, after the best drop (highest first), so a one-game player can rank below a regular.
        We don't estimate prices: how much of your free-agent budget (FAAB) to bid is up to you.
        We looked at {int(d.considered)} free agents and tested the best {int(d.simulated)}.
      </p>
    </Card>
  );
}

export default function NbaWaivers() {
  useTitle("Waiver Wire");
  const { week } = useApp();
  const league = useNbaLeague();
  const qc = useQueryClient();
  const [pos, setPos] = useState<string>("All");
  const [hideNoGames, setHideNoGames] = useState(false);
  const [open, setOpen] = useState<Set<string>>(new Set());
  const [seeded, setSeeded] = useState(false);

  const q = useQuery({
    queryKey: ["nba-waivers", league, week],
    queryFn: () => api.nbaWaivers(league!, week),
    enabled: !!league,
    staleTime: 60_000,
    refetchInterval: 180_000,
    retry: false,
  });
  const refresh = useMutation({
    mutationFn: () => api.nbaWaivers(league!, week, true),
    onSuccess: (data) => qc.setQueryData(["nba-waivers", league, week], data),
  });
  const d = q.data;

  // Open the first card's drop options once so the page shows what they look like.
  if (d && !seeded && d.candidates[0]) { setSeeded(true); setOpen(new Set([d.candidates[0].player.id])); }
  const toggle = (id: string) => setOpen((cur) => { const n = new Set(cur); if (n.has(id)) n.delete(id); else n.add(id); return n; });

  const blocked = useMemo(() => new Map<string, Blocked>((d?.not_droppable ?? []).map((n) => [n.player_id, { reason: n.reason, protected: !!n.protected }])), [d]);
  const rows = useMemo(() => (d?.candidates ?? []).filter((c) => (pos === "All" || c.player.positions.includes(pos)) && (!hideNoGames || c.games_left > 0)), [d, pos, hideNoGames]);

  const header = (
    <PageHeader
      icon={<UserPlus className="size-5" aria-hidden />}
      title="Waiver Wire"
      description="Free agents worth adding, ranked for your team, each with the drops that cost you least."
      meta={d ? <><Badge tone="accent">{d.league}</Badge><Badge>{d.season} &middot; Week {d.week}</Badge></> : undefined}
      actions={league ? (
        <Button size="sm" icon={<RotateCw className="size-3.5" aria-hidden />} disabled={q.isFetching || refresh.isPending} onClick={() => refresh.mutate()}>Refresh</Button>
      ) : undefined}
    />
  );

  if (!league) return <div className="fade-in">{header}<NbaNoLeague what="The waiver wire" /></div>;

  return (
    <div className="fade-in">
      {header}
      {q.isLoading && <BlockSkeleton label="Loading the waiver wire" heights={[90, 300, 300]} />}
      {q.isError && !d && <NbaError title="Couldn't build the waiver list" error={q.error} onRetry={() => void q.refetch()} />}
      {refresh.isError && <p className="mb-3 text-[13px] text-bad" role="alert">Couldn't refresh the waiver list. Try again in a minute.</p>}
      {d && (
        <>
          <DataStatus q={q} />
          <UnmatchedNotice unmatched={d.unmatched} scope="both" className="mb-4" />
          <Summary d={d} />

          <div className="mb-3 flex flex-wrap items-center gap-x-4 gap-y-2">
            <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Filter by position">
              {["All", ...POSITIONS].map((p) => <ToggleChip key={p} active={pos === p} onClick={() => setPos(p)}>{p}</ToggleChip>)}
            </div>
            <TapSwitch checked={hideNoGames} onChange={setHideNoGames} label="Hide players with no games left" />
            <span className="num ml-auto text-[12px] text-muted" aria-live="polite">{rows.length} of {d.candidates.length} players, sorted by net points</span>
          </div>

          {d.candidates.length === 0 ? (
            <EmptyState title="No free agents worth adding" icon={<UserPlus className="size-5" aria-hidden />}>
              Nobody on the wire would improve your lineup this week. Check back after the next game day.
            </EmptyState>
          ) : rows.length === 0 ? (
            <EmptyState title="No players match these filters" icon={<UserPlus className="size-5" aria-hidden />}
              action={<Button onClick={() => { setPos("All"); setHideNoGames(false); }}>Clear filters</Button>}>
              Try another position, or show players with no games left.
            </EmptyState>
          ) : (
            <>
              <ul className="space-y-3 lg:hidden" aria-label="Free agents ranked for your team">
                {rows.map((c) => <li key={c.player.id}><CandidateCard c={c} blocked={blocked} open={open.has(c.player.id)} onToggle={() => toggle(c.player.id)} /></li>)}
              </ul>
              <div className="hidden lg:block"><CandidateTable rows={rows} blocked={blocked} openIds={open} toggle={toggle} /></div>
            </>
          )}

          {d.not_droppable.length > 0 && (
            <section className="mt-6" aria-labelledby="nodrop-h">
              <SectionTitle title={<span id="nodrop-h">Players you can't drop right now</span>} hint="Dropping them would give up a score that is banked or can still be locked." />
              <Card padded={false} className="divide-y divide-line">
                {d.not_droppable.map((n) => (
                  <div key={n.player_id} className="flex flex-wrap items-start gap-x-3 gap-y-1 px-4 py-3 text-[13px]">
                    {n.protected
                      ? <Badge tone="warn" className="text-[12px]"><ShieldCheck className="size-3" aria-hidden />Protected</Badge>
                      : <Badge className="text-[12px]"><Lock className="size-3" aria-hidden />Can't drop this week</Badge>}
                    <span className="font-semibold">{n.name}</span>
                    <span className="min-w-0 basis-full flex-1 text-muted sm:basis-0">{plainBlock(n.reason, !!n.protected)}</span>
                  </div>
                ))}
              </Card>
            </section>
          )}

          <details className="mb-8 mt-6 rounded-xl border border-line bg-surface px-4 py-3 text-[12px] text-muted">
            <summary className="flex min-h-11 cursor-pointer select-none items-center font-medium">Waiver rules and data notes{d.warnings.length ? ` (${d.warnings.length})` : ""}</summary>
            <p className="mt-2">{tidy(d.rules.note)}</p>
            <p className="mt-2">Waivers run nightly at {d.rules.nightly_run}. {d.open_roster_spot ? "You have an open roster spot, so a drop is optional." : "Your roster is full, so every add needs a drop."}</p>
            {d.warnings.length > 0 && (
              <ul className="mt-2 space-y-1.5">
                {d.warnings.map((w, i) => <li key={i} className="flex items-start gap-2"><AlertCircle className="mt-0.5 size-3.5 shrink-0 text-warn" aria-hidden /><span>{tidy(w)}</span></li>)}
              </ul>
            )}
          </details>
        </>
      )}
    </div>
  );
}
