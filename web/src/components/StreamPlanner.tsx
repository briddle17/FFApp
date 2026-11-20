import { useSearchParams } from "react-router-dom";
import { CalendarClock, Clock } from "lucide-react";
import { useStreaming } from "@/app/hooks";
import type { StreamCost, StreamingResponse } from "@/lib/types";
import { cn } from "@/lib/cn";
import { plural, pts, signed } from "@/lib/format";
import { Badge, Card, SectionTitle } from "@/components/ui/Card";
import { Segmented } from "@/components/ui/Form";
import { CardSkeleton, ErrorState } from "@/components/ui/States";
import { PlayerCell } from "@/components/player";
import { HeatCards, HeatCell, HeatLegend } from "@/components/heat";
import { useIsPhone } from "@/lib/useMedia";

const COST_LABELS: Record<StreamCost, string> = { free: "Moves are free", cheap: "Cheap", precious: "Precious" };
const POS_LABELS: Record<string, string> = { DST: "D/ST", K: "Kicker", TE: "TE", QB: "QB" };

/** Waiver-wire tab: who to stream at D/ST, K, TE (1-TE leagues) or QB (1-QB leagues), and for how long. State lives in the URL. */
export function StreamPlanner({ leagueKey, teamId }: { leagueKey: string; teamId: string | null }) {
  const [params, setParams] = useSearchParams();
  const cost = (["free", "cheap", "precious"].includes(params.get("cost") ?? "") ? params.get("cost") : "cheap") as StreamCost;
  const q = useStreaming(leagueKey, teamId, params.get("pos"), cost);
  const d = q.data;
  const set = (k: string, v: string | null) =>
    setParams((p) => { const n = new URLSearchParams(p); if (v === null) n.delete(k); else n.set(k, v); return n; }, { replace: true });

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        {d && d.positions.length > 1 && (
          <Segmented label="Position" value={d.position} onChange={(v) => set("pos", v)} options={d.positions.map((p) => ({ value: p, label: POS_LABELS[p] ?? p }))} />
        )}
        <Segmented label="How costly is a move?" value={cost} onChange={(v) => set("cost", v === "cheap" ? null : v)}
          options={(Object.keys(COST_LABELS) as StreamCost[]).map((c) => ({ value: c, label: COST_LABELS[c] }))} />
      </div>
      {q.isLoading && <><CardSkeleton rows={2} /><CardSkeleton rows={6} /></>}
      {q.isError && <ErrorState error={q.error} onRetry={() => q.refetch()} title="Could not build a streaming plan" />}
      {d && <Plan d={d} />}
    </div>
  );
}

function Plan({ d }: { d: StreamingResponse }) {
  const phone = useIsPhone();
  const current = d.rows.find((r) => r.mine);
  const unlined = d.weeks.some((w) => !w.lined);
  const span = d.weeks.length ? `weeks ${d.weeks[0].week}–${d.weeks[d.weeks.length - 1].week}` : "";
  return (
    <>
      <Card className="border-accent/40 bg-accent-soft">
        <div className="text-[11px] font-bold uppercase tracking-wider text-accent">Plan &middot; {POS_LABELS[d.position] ?? d.position}, {span}</div>
        <p className="mt-1 text-lg font-semibold">{d.summary}</p>
        <p className="num mt-1 text-[13px] text-muted">
          {d.moves > 0
            ? <>{signed(d.gain)} points over {plural(d.weeks.length, "week")} vs {current ? (d.mode === "keep" ? `${current.name} alone` : `keeping ${current.name}`) : "leaving the spot empty"}, for {plural(d.moves, d.mode === "keep" ? "pickup" : "move")}{d.mode === "keep" && !d.drop ? " (drop a bench player for it)" : ""}.</>
            : <>{current ? `${current.name} projects ${pts(d.hold_pts)}` : "Nothing projects"} over {span}.</>}
          {" "}Each move has to be worth {d.move_cost} points.
        </p>
        {d.drop && (
          <p className="mt-2 border-t border-accent/30 pt-2 text-[13px]">
            {d.drop.open_spot
              ? <><span className="font-semibold">No drop needed:</span> you have an open roster spot.</>
              : <><span className="font-semibold">Drop {d.drop.name}</span>{d.drop.position ? <span className="text-muted"> ({d.drop.position})</span> : null}. <span className="text-muted">{d.drop.why}</span></>}
          </p>
        )}
      </Card>

      <section>
        <SectionTitle title="Week by week" hint="Ringed: who plays each week under the plan. Shading compares each week to a league starter at the position." actions={<HeatLegend unlined={unlined} />} />
        {phone ? (
          <HeatCards
            label="Week by week plan" totalLabel="Total"
            weeks={d.weeks.map((w) => ({ key: String(w.week), label: `W${w.week}` }))}
            rows={d.rows.map((r) => ({
              key: r.player_id, total: pts(r.total),
              title: <PlayerCell id={r.player_id} name={r.name} headshot={r.headshot} position={d.position} team={r.team} injury={r.injury} size={28}
                sub={r.mine ? <Badge tone="accent">Yours</Badge> : r.waivers_until ? <span className="inline-flex items-center gap-1 text-warn"><Clock className="size-3" aria-hidden />On waivers</span> : <span>Free agent</span>} />,
              cells: d.weeks.map((w) => {
                const c = r.weeks[String(w.week)];
                const planned = d.starts[String(w.week)] === r.player_id;
                return (
                  <HeatCell key={w.week} tier={c.tier} lined={c.lined} highlight={planned}
                    title={c.bye ? "Bye" : `vs ${c.opp}${c.opp_implied !== null ? ` · opponent implied ${c.opp_implied.toFixed(1)} pts` : ""}${c.final ? " · game final" : ""}`}>
                    <span className={cn(planned && "font-bold")}>{c.bye ? "BYE" : c.final && !r.mine ? "final" : pts(c.proj)}</span>
                    {!c.bye && <span className="text-[10px] text-muted">{c.opp}</span>}
                  </HeatCell>
                );
              }),
            }))}
          />
        ) : (
        <Card padded={false} className="overflow-x-auto" tabIndex={0} role="region" aria-label="Week by week plan, scrolls sideways" data-matrix>
          <table className="w-full min-w-[520px] border-separate border-spacing-1 text-[13px]">
            <thead>
              <tr className="text-[11px] font-semibold uppercase tracking-wide text-muted">
                <th className="px-2 text-left">{POS_LABELS[d.position] ?? d.position}</th>
                {d.weeks.map((w) => <th key={w.week} className="w-24 text-center">W{w.week}</th>)}
                <th className="w-16 text-center">Total</th>
              </tr>
            </thead>
            <tbody>
              {d.rows.map((r) => (
                <tr key={r.player_id}>
                  <td className="w-[40%] min-w-[150px] px-2 py-0.5">
                    <PlayerCell id={r.player_id} name={r.name} headshot={r.headshot} position={d.position} team={r.team} injury={r.injury} size={28}
                      sub={r.mine ? <Badge tone="accent">Yours</Badge> : r.waivers_until ? <span className="inline-flex items-center gap-1 text-warn"><Clock className="size-3" aria-hidden />On waivers</span> : <span>Free agent</span>} />
                  </td>
                  {d.weeks.map((w) => {
                    const c = r.weeks[String(w.week)];
                    const planned = d.starts[String(w.week)] === r.player_id;
                    return (
                      <td key={w.week}>
                        <HeatCell tier={c.tier} lined={c.lined} highlight={planned}
                          title={c.bye ? "Bye" : `vs ${c.opp}${c.opp_implied !== null ? ` · opponent implied ${c.opp_implied.toFixed(1)} pts` : ""}${c.final ? " · game final" : ""}`}>
                          <span className={cn(planned && "font-bold")}>{c.bye ? "BYE" : c.final && !r.mine ? "final" : pts(c.proj)}</span>
                          {!c.bye && <span className="text-[10px] text-muted">{c.opp}</span>}
                        </HeatCell>
                      </td>
                    );
                  })}
                  <td className="num text-center font-bold">{pts(r.total)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
        )}
        <p className="mt-2 flex items-start gap-1.5 text-[12px] text-muted">
          <CalendarClock className="mt-0.5 size-3.5 shrink-0" aria-hidden />
          {d.position === "DST" ? "D/ST weeks are best against turnover-prone offenses with low implied totals (hover a cell). " : ""}
          {unlined ? "Weeks without a Vegas line use average game environments, so later weeks of a plan are softer; it re-plans as lines post." : ""}
        </p>
      </section>
    </>
  );
}
