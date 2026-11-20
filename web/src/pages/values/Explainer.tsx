import type { ReactNode } from "react";
import { ChevronRight } from "lucide-react";
import type { ValuesResponse } from "@/lib/types";
import { DASH, dec2, dec3, int, pct, signed } from "@/lib/format";
import { Card } from "@/components/ui/Card";
import { useIsPhone } from "@/lib/useMedia";
import { DataTable, type Column } from "@/components/ui/DataTable";

const POS_ORDER = ["QB", "RB", "WR", "TE", "K", "DST"];
const num = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : null);
const posIdx = (p: string) => { const i = POS_ORDER.indexOf(p); return i < 0 ? 99 : i; };
const byPos = (a: string, b: string) => posIdx(a) - posIdx(b);

function Term({ name, children }: { name: string; children: ReactNode }) {
  return <li><strong className="font-semibold text-fg">{name}.</strong> {children}</li>;
}

/** Small read-only tables. None is a true matrix (each row is one source or position), so phones get card rows. */
function MiniTable<T>({ rows, columns, rowKey, caption, phoneCols = 3 }: { rows: T[]; columns: Column<T>[]; rowKey: (r: T) => string; caption: string; phoneCols?: 2 | 3 }) {
  const phone = useIsPhone();
  return (
    <div className={phone ? undefined : "overflow-hidden rounded-lg border border-line"}>
      <DataTable rows={rows} columns={columns} rowKey={rowKey} rowHeight={38} dense caption={caption} phoneCols={phoneCols} />
    </div>
  );
}

interface SrcRow { id: string; name: string; rho: number | null; mae: number | null; used?: boolean }
interface PosRow { pos: string; ours: number | null; ecr: number | null; blend: number | null }
interface AgreeRow { pos: string; oc: number | null; op: number | null; cp: number | null; gap: number | null; n: number | null }

export function Explainer({ d }: { d: ValuesResponse }) {
  const bt = d.backtest;
  const skill = bt?.blend?.skill ?? [];
  const at = (w: number) => skill.find((s) => Math.abs(s.w_ecr - w) < 1e-6);
  const srcRows: SrcRow[] = bt
    ? [
        { id: "ours", name: "Our model", rho: at(0)?.rho ?? num(bt.overall.rho_ours_avg), mae: at(0)?.mae ?? null },
        { id: "ecr", name: "Experts (FantasyPros)", rho: at(1)?.rho ?? num(bt.overall.rho_ecr), mae: at(1)?.mae ?? null },
        { id: "blend", name: "50/50 blend (used)", rho: at(0.5)?.rho ?? num(bt.overall.rho_blend), mae: at(0.5)?.mae ?? null, used: true },
      ]
    : [];
  const srcCols: Column<SrcRow>[] = [
    { id: "src", header: "Source", width: 190, cell: (r) => <span className={r.used ? "font-semibold" : undefined}>{r.name}</span> },
    { id: "rho", header: "Rank corr", title: "Spearman rank correlation with actual rest-of-season points (higher is better)", width: 100, align: "right", cell: (r) => <span className={r.used ? "num font-bold" : "num"}>{dec3(r.rho)}</span> },
    { id: "mae", header: "MAE", title: "Mean absolute error in points (lower is better)", width: 90, align: "right", cell: (r) => <span className="num">{r.mae === null ? DASH : r.mae.toFixed(1)}</span> },
  ];

  const posRows: PosRow[] = (bt?.by_position ?? [])
    .map((r) => ({ pos: String(r.position), ours: num(r.rho_ours_avg), ecr: num(r.rho_ecr), blend: num(r.rho_blend) }))
    .sort((a, b) => byPos(a.pos, b.pos));
  const posCols: Column<PosRow>[] = [
    { id: "pos", header: "Position", width: 90, cell: (r) => <span className="font-semibold">{r.pos}</span> },
    { id: "ours", header: "Ours", width: 80, align: "right", cell: (r) => <span className="num">{dec3(r.ours)}</span> },
    { id: "ecr", header: "Experts", width: 80, align: "right", cell: (r) => <span className="num">{dec3(r.ecr)}</span> },
    { id: "blend", header: "Blend", width: 80, align: "right", cell: (r) => <span className="num font-semibold">{dec3(r.blend)}</span> },
  ];

  const agreeRows: AgreeRow[] = Object.entries(d.compare.by_position)
    .map(([pos, v]) => ({
      pos, oc: num(v["ours~fantasycalc"]), op: num(v["ours~fantasypros"]), cp: num(v["fantasycalc~fantasypros"]),
      gap: num(v.mean_gap), n: num(v.n),
    }))
    .sort((a, b) => byPos(a.pos, b.pos));
  const agreeCols: Column<AgreeRow>[] = [
    { id: "pos", header: "Position", width: 90, cell: (r) => <span className="font-semibold">{r.pos}</span> },
    { id: "oc", header: "Ours ~ market", title: "Rank correlation, ours vs FantasyCalc", width: 110, align: "right", cell: (r) => <span className="num">{dec2(r.oc)}</span> },
    { id: "op", header: "Ours ~ experts", width: 110, align: "right", cell: (r) => <span className="num">{dec2(r.op)}</span> },
    { id: "cp", header: "Market ~ experts", width: 120, align: "right", cell: (r) => <span className="num">{dec2(r.cp)}</span> },
    { id: "gap", header: "Mean gap", title: "Average of (our value - market-implied pts) at this position", width: 96, align: "right", cell: (r) => <span className="num">{signed(r.gap)}</span> },
    { id: "n", header: "Players", width: 80, align: "right", cell: (r) => <span className="num text-muted">{int(r.n)}</span> },
  ];

  return (
    <Card padded={false}>
      <details className="group">
        <summary className="flex cursor-pointer list-none items-center gap-2 p-4 text-[15px] font-semibold tracking-tight sm:px-5 [&::-webkit-details-marker]:hidden">
          <ChevronRight className="size-4 text-subtle transition group-open:rotate-90" aria-hidden />
          How these numbers work
          <span className="text-[13px] font-normal text-muted">scoring, market, track record</span>
        </summary>
        <div className="space-y-6 border-t border-line p-4 text-[13px] leading-relaxed text-muted sm:p-5">
          <ul className="max-w-3xl list-none space-y-2.5">
            <Term name="Our value">
              Rest-of-season (ROS) points above the starter line at the position, in this league&apos;s scoring and roster
              settings. The starter line is where starting jobs run out league-wide: fill every team&apos;s lineup (flex and
              superflex included) with the best projected players, and take the level between the last starter and the best player
              left over. It is never below what the best free agents offer. A player who would rarely start for a typical team
              is worth about 0 here, even if he beats the waiver wire. Bigger leagues and superflex push the line down at
              QB, so starting QBs gain value. Our ROS projections blend our model 50/50 with the FantasyPros expert consensus,
              because past seasons showed the blend is more accurate than either alone.
            </Term>
            <Term name="Market">
              FantasyCalc redraft trade values (computed from real trades) for this league&apos;s shape: teams, PPR and
              1QB/superflex. Players FantasyCalc doesn&apos;t list fall back to the expert consensus mapped onto FantasyCalc&apos;s
              scale, marked &quot;experts&quot;. The trend is the change over 30 days.
            </Term>
            <Term name="Experts">The FantasyPros ROS consensus position rank.</Term>
            <Term name="Market-implied pts and Gap">
              Market value converted onto our points scale by rank. Gap is our value minus that number. Positive means the market
              underrates him (buy); negative means it overrates him (sell). Gaps beyond about 10 pts get a Buy or Sell badge. Our
              value and the market value are different units and are never directly comparable; only the rank-matched
              market-implied points are.
            </Term>
          </ul>

          {bt && srcRows.length > 0 && (
            <div className="grid gap-5 lg:grid-cols-2">
              <div className="min-w-0 space-y-2">
                <h3 className="text-[13px] font-semibold text-fg">Track record: how well each source predicted rest-of-season points</h3>
                <p className="text-[12px]">
                  {bt.seasons[0]}&ndash;{bt.seasons[bt.seasons.length - 1]}, as of weeks {bt.asof_weeks.join("/")}. Rank correlation
                  is Spearman against actual ROS points.
                </p>
                <MiniTable rows={srcRows} columns={srcCols} rowKey={(r) => r.id} caption="Track record by source" phoneCols={2} />
                {bt.blend && (
                  <p className="text-[12px]">
                    The 50/50 blend beat our model alone in {pct(bt.blend.half_beats_ours)} of {bt.blend.splits} season/week splits
                    and the experts alone in {pct(bt.blend.half_beats_experts)}.
                  </p>
                )}
              </div>
              <div className="min-w-0 space-y-2">
                <h3 className="text-[13px] font-semibold text-fg">Rank correlation by position</h3>
                <MiniTable rows={posRows} columns={posCols} rowKey={(r) => r.pos} caption="Track record by position" />
              </div>
            </div>
          )}
          <p className="text-[12px]">
            FantasyCalc has no public history, so its track record can&apos;t be checked. It is used as the &quot;what will people pay&quot;
            number, not as a predictor.
          </p>

          {agreeRows.length > 0 && (
            <div className="min-w-0 space-y-2">
              <h3 className="text-[13px] font-semibold text-fg">How much the three sources agree, by position</h3>
              <p className="text-[12px]">Rank correlations in this league right now. Mean gap is the average of our value minus market-implied pts.</p>
              <MiniTable rows={agreeRows} columns={agreeCols} rowKey={(r) => r.pos} caption="Agreement by position" />
            </div>
          )}
        </div>
      </details>
    </Card>
  );
}
