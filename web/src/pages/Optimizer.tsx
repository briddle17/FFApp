import { useMemo } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { AlertTriangle, CheckCircle2, Link2, Lock, Scale, Wand2 } from "lucide-react";
import { useApp } from "@/app/context";
import { useLeague, useLeagueChoice, useOptimizer } from "@/app/hooks";
import type { OptRosterRow } from "@/lib/types";
import { DASH, pct, plural, pts, signed, signedPct } from "@/lib/format";
import { useTitle } from "@/lib/useTitle";
import { Badge, Card, SectionTitle } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { DataTable, type Column } from "@/components/ui/DataTable";
import { Select } from "@/components/ui/Form";
import { CardSkeleton, EmptyState, ErrorState } from "@/components/ui/States";
import { PageHeader } from "@/components/ui/PageHeader";
import { LineupTable, MoveCard, SlotBadge, fromOpt } from "@/components/LineupTable";
import { PlayerCell, RangeBar } from "@/components/player";
import { StatTile } from "@/components/stats";

export default function Optimizer() {
  useTitle("Lineup Optimizer");
  const { leagues, season, week, sportHref } = useApp();
  const [params, setParams] = useSearchParams();
  const league = useLeagueChoice(params.get("lg"));
  const lg = useLeague(league?.key);
  const teamParam = params.get("team");
  const teamId = teamParam && lg.data?.teams.some((t) => t.team_id === teamParam) ? teamParam : null;
  const opt = useOptimizer(league?.key, teamId);
  const set = (k: string, v: string | null) =>
    setParams((p) => { const n = new URLSearchParams(p); if (v === null) n.delete(k); else n.set(k, v); if (k === "lg") n.delete("team"); return n; }, { replace: true });

  const d = opt.data;
  const ids = useMemo(() => new Map(d?.roster.map((r) => [r.name, r.player_id]) ?? []), [d]);
  const lineup = useMemo(() => d?.lineup.map((r) => fromOpt(r, ids)) ?? [], [d, ids]);
  const emptyCount = lineup.filter((r) => r.name === "(empty)").length;
  const maxRoster = useMemo(() => Math.max(10, ...(d?.roster.map((r) => r.p90) ?? [0])) * 1.04, [d]);

  const rosterCols = useMemo<Column<OptRosterRow>[]>(() => [
    { id: "slot", header: "Slot", width: 76, sticky: true, sort: (r) => r.slot, cell: (r) => r.slot === "BENCH" ? <span className="rounded-md bg-surface-3 px-1.5 py-1 text-[11px] font-bold text-subtle">BENCH</span> : <SlotBadge slot={r.slot} /> },
    { id: "player", header: "Player", width: 230, sort: (r) => r.name, cell: (r) => <PlayerCell id={r.player_id} name={r.name} position={r.position} team={r.team} opp={r.opp} injury={r.injury} size={30} /> },
    { id: "proj", header: "Proj", width: 70, align: "right", descFirst: true, sort: (r) => r.proj, cell: (r) => <span className="num font-bold">{pts(r.proj)}</span> },
    { id: "range", header: "Likely range", width: 180, sort: (r) => r.p90, descFirst: true, cell: (r) => <RangeBar p10={r.p10} p90={r.p90} proj={r.proj} actual={r.actual} max={maxRoster} position={r.position} labels /> },
    { id: "actual", header: "Actual", width: 76, align: "right", sort: (r) => r.actual, descFirst: true, cell: (r) => r.actual === null ? <span className="text-subtle">{DASH}</span> : <span className="num font-semibold text-accent">{pts(r.actual)}</span> },
    { id: "lock", header: "Status", width: 100, cell: (r) => r.immovable ? <Badge tone="accent"><Lock className="size-3" aria-hidden />Locked</Badge> : <span className="text-[12px] text-subtle">Movable</span> },
  ], [maxRoster]);

  const header = (
    <PageHeader
      icon={<Wand2 className="size-5" aria-hidden />}
      title="Lineup Optimizer"
      description="The lineup that maximizes your chance to win this week's matchup, with the exact swaps to make."
      meta={<Badge>{season} &middot; Week {week}</Badge>}
    />
  );

  if (leagues.length === 0) {
    return (
      <div className="fade-in">{header}
        <EmptyState icon={<Link2 className="size-5" aria-hidden />} title="No saved leagues" action={<Link to="/leagues"><Button variant="primary">Connect a league</Button></Link>}>
          The optimizer needs your roster and opponent from a connected league.
        </EmptyState>
      </div>
    );
  }

  const winGain = d && d.current.win !== null && d.optimized.win !== null ? d.optimized.win - d.current.win : null;
  const ptsGain = d ? d.optimized.proj - d.current.proj : 0;
  const alreadyOptimal = !!d && d.moves.length === 0 && emptyCount === 0;

  return (
    <div className="fade-in">
      {header}
      <div className="mb-4 flex flex-wrap items-center gap-2">
        <Select label="League" value={league?.key ?? ""} onChange={(e) => set("lg", e.target.value)} className="w-full sm:w-64">
          {leagues.map((l) => <option key={l.key} value={l.key}>{l.name}</option>)}
        </Select>
        <Select
          label="Team" value={d?.team_id ?? teamId ?? lg.data?.my_team_id ?? ""} disabled={!lg.data}
          onChange={(e) => set("team", e.target.value)} className="w-full sm:w-64"
        >
          {!lg.data && <option value="">{lg.isError ? "Teams unavailable" : "Loading teams…"}</option>}
          {lg.data?.teams.map((t) => <option key={t.team_id} value={t.team_id}>{t.name}{t.team_id === lg.data!.my_team_id ? " (me)" : ""}</option>)}
        </Select>
        {d?.opponent && <span className="text-[13px] text-muted">vs <span className="font-semibold text-fg">{d.opponent}</span>{d.opponent_proj != null && <> · <span className="num font-semibold text-fg">{pts(d.opponent_proj)}</span> projected</>}</span>}
      </div>

      {opt.isLoading && <div className="space-y-4"><div className="grid gap-3 sm:grid-cols-3"><CardSkeleton rows={2} /><CardSkeleton rows={2} /><CardSkeleton rows={2} /></div><CardSkeleton rows={8} /></div>}
      {opt.isError && <ErrorState error={opt.error} onRetry={() => opt.refetch()} title="Could not optimize this lineup" />}

      {d && (
        <div className="space-y-5">
          {alreadyOptimal ? (
            <Card className="flex items-center gap-3 text-[13px]" role="status">
              <span className="grid size-10 shrink-0 place-items-center rounded-full bg-good-soft text-good"><CheckCircle2 className="size-5" aria-hidden /></span>
              <div>
                <div className="text-sm font-semibold">Your lineup is already optimal</div>
                <div className="text-muted">
                  No swap improves your chances this week. It projects <span className="num font-semibold text-fg">{pts(d.current.proj)}</span> points{d.current.win !== null && <> and <span className="num font-semibold text-fg">{pct(d.current.win)}</span> to win</>}.
                </div>
              </div>
            </Card>
          ) : (
            <div className="grid gap-3 sm:grid-cols-3">
              <StatTile label="Current lineup" value={`${pts(d.current.proj)}`} sub={d.current.win !== null ? <>{pct(d.current.win)} to win</> : "projected points"} />
              <StatTile
                label="Optimized lineup" value={`${pts(d.optimized.proj)}`} tone="accent"
                sub={d.optimized.win !== null ? <>{pct(d.optimized.win)} to win</> : "projected points"}
              />
              <StatTile
                label="Net improvement"
                value={`${signed(ptsGain)} pts`}
                tone={d.moves.length > 0 ? "good" : undefined}
                delta={winGain !== null ? { text: `${signedPct(winGain, 1)} win probability`, direction: winGain > 0.0005 ? "up" : winGain < -0.0005 ? "down" : "flat" } : undefined}
                sub={plural(d.moves.length, "move")}
              />
            </div>
          )}

          {d.variance_trade && (
            <div className="flex items-start gap-2.5 rounded-xl border border-warn/40 bg-warn-soft p-3.5 text-[13px]" role="note">
              <AlertTriangle className="mt-0.5 size-4 shrink-0 text-warn" aria-hidden />
              <span>
                The win-maximizing lineup gives up some expected points for more upside. Playing purely for points instead would project <strong>{pts(d.max_points.proj)}</strong> ({pct(d.max_points.win)} to win).
              </span>
            </div>
          )}
          {emptyCount > 0 && (
            <div className="flex items-start gap-2.5 rounded-xl border border-bad/40 bg-bad-soft p-3.5 text-[13px] text-bad" role="alert">
              <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden />
              <span><strong>{plural(emptyCount, "empty slot")}.</strong> No eligible player on this roster can fill {emptyCount === 1 ? "it" : "them"}. Add a player in your league app.</span>
            </div>
          )}

          {!alreadyOptimal && (
          <section aria-labelledby="moves-h">
            <SectionTitle title={<span id="moves-h">Recommended moves</span>} hint="Make these swaps to reach the optimized lineup" />
            {(
              <div className="grid gap-3 xl:grid-cols-2">
                {d.moves.map((m, i) => (
                  <MoveCard
                    key={i} incoming={m.in && { id: m.in.player_id, ...m.in }} outgoing={m.out && { id: m.out.player_id, ...m.out }}
                    action={m.in && m.out && league ? (
                      <Link to={sportHref("start-sit", { lg: league.key, team: d.team_id, ids: `${m.in.player_id},${m.out.player_id}` })}
                        className="inline-flex items-center gap-1.5 text-[13px] font-medium text-accent hover:underline">
                        <Scale className="size-3.5" aria-hidden />Compare these two
                      </Link>
                    ) : undefined}
                  />
                ))}
              </div>
            )}
          </section>
          )}

          <section aria-labelledby="lineup-h">
            <SectionTitle title={<span id="lineup-h">Optimized lineup</span>} hint="Changed slots are highlighted. Players whose games are final stay locked." />
            <LineupTable rows={lineup} />
          </section>

          <section aria-labelledby="roster-h">
            <SectionTitle title={<span id="roster-h">Full roster</span>} hint={`${d.roster.length} players`} />
            <DataTable rows={d.roster} columns={rosterCols} rowKey={(r) => r.player_id} rowHeight={54} defaultSort={{ id: "proj", dir: "desc" }} dense caption="Full roster" />
          </section>
        </div>
      )}
    </div>
  );
}
