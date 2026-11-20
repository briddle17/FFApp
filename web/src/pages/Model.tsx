import { useMemo } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { FlaskConical } from "lucide-react";
import { useApp } from "@/app/context";
import { useModel } from "@/app/hooks";
import type { CoverageRow, MetricRow, ModelReport } from "@/lib/types";
import { dec2, dec3, pct, pts } from "@/lib/format";
import { useTitle } from "@/lib/useTitle";
import { Badge, Card, SectionTitle } from "@/components/ui/Card";
import { DataTable, type Column } from "@/components/ui/DataTable";
import { CardSkeleton, ErrorState } from "@/components/ui/States";
import { PageHeader } from "@/components/ui/PageHeader";
import { CalibrationChart } from "@/components/charts";
import { PositionChip } from "@/components/player";
import { StatTile } from "@/components/stats";

const isAgg = (pos: string) => pos === "ALL" || pos === "ALL SKILL";
const PosCell = ({ pos }: { pos: string }) => (isAgg(pos) ? <span className="text-[12px] font-bold">{pos}</span> : <PositionChip position={pos} />);

const metricCols: Column<MetricRow>[] = [
  { id: "pos", header: "Position", width: 110, sticky: true, cell: (r) => <PosCell pos={r.position} /> },
  { id: "n", header: "Games", width: 80, align: "right", cell: (r) => <span className="num text-muted">{r.n.toLocaleString()}</span> },
  { id: "mae", header: "MAE", title: "Mean absolute error (points)", width: 76, align: "right", cell: (r) => <span className="num font-semibold">{dec2(r.mae)}</span> },
  { id: "base", header: "Baseline MAE", title: "Recent-average baseline", width: 110, align: "right", cell: (r) => <span className="num text-muted">{dec2(r.baseline_mae)}</span> },
  { id: "imp", header: "Improvement", width: 106, align: "right", cell: (r) => <span className="num font-semibold text-good">{r["mae_improvement_%"].toFixed(1)}%</span> },
  { id: "rmse", header: "RMSE", width: 76, align: "right", cell: (r) => <span className="num">{dec2(r.rmse)}</span> },
  { id: "bias", header: "Bias", title: "Average over/under-projection (points)", width: 76, align: "right", cell: (r) => <span className="num text-muted">{r.bias > 0 ? "+" : ""}{dec2(r.bias)}</span> },
  { id: "r", header: "Corr. (r)", width: 84, align: "right", cell: (r) => <span className="num">{dec3(r.r)}</span> },
  { id: "br", header: "Baseline r", width: 92, align: "right", cell: (r) => <span className="num text-muted">{dec3(r.baseline_r)}</span> },
];

function Coverage({ rows }: { rows: CoverageRow[] }) {
  return (
    <div className="space-y-3">
      {rows.map((r) => {
        const p80 = r["in_80%_band"], p50 = r["in_50%_band"];
        return (
          <div key={r.position} className="grid grid-cols-[64px_1fr_auto] items-center gap-3">
            <PosCell pos={r.position} />
            <div className="relative h-3 rounded-full bg-surface-3" role="img" aria-label={`${r.position}: ${pct(p80, 1)} of outcomes fell in the 80% band`}>
              <div className="absolute inset-y-0 left-0 rounded-full bg-accent/35" style={{ width: `${p80 * 100}%` }} />
              <div className="absolute inset-y-0 left-0 rounded-full bg-accent" style={{ width: `${p50 * 100}%` }} />
              <div className="absolute -inset-y-1 w-0.5 bg-fg/70" style={{ left: "80%" }} title="80% target" />
              <div className="absolute -inset-y-1 w-0.5 bg-fg/70" style={{ left: "50%" }} title="50% target" />
            </div>
            <div className="num w-[170px] text-right text-[12px] text-muted">
              <span className="font-semibold text-fg">{pct(p50, 1)}</span> in 50% &middot; <span className="font-semibold text-fg">{pct(p80, 1)}</span> in 80%
            </div>
          </div>
        );
      })}
      <p className="text-[12px] text-subtle">Ideal: 50% of results inside the P25&ndash;P75 band and 80% inside P10&ndash;P90 (marks on each bar).</p>
    </div>
  );
}

const POS_ORDER = ["QB", "RB", "WR", "TE", "K", "DST"];

function CorrelationGrid({ corr, kind, title }: { corr: ModelReport["correlations"]; kind: "same" | "opp"; title: string }) {
  const m = useMemo(() => {
    const out = new Map<string, number>();
    for (const [k, v] of Object.entries(corr)) {
      const parts = k.split("-");
      if (parts[2] !== kind) continue;
      out.set(`${parts[0]}|${parts[1]}`, v.r);
      out.set(`${parts[1]}|${parts[0]}`, v.r);
    }
    return out;
  }, [corr, kind]);
  const cell = (r: number | undefined) => {
    if (r === undefined) return { background: "transparent", color: "var(--subtle)" };
    const a = Math.min(1, Math.abs(r) / 0.45);
    const base = r >= 0 ? "var(--good)" : "var(--bad)";
    return { background: `color-mix(in srgb, ${base} ${Math.round(a * 55)}%, transparent)`, color: "var(--fg)" };
  };
  return (
    <div>
      <h3 className="mb-2 text-[13px] font-semibold">{title}</h3>
      <div className="overflow-x-auto" tabIndex={0} role="region" aria-label={`${title}, scrolls sideways`} data-matrix>
        <table className="w-full border-separate border-spacing-1 text-center text-[12px]" style={{ minWidth: 340 }}>
          <thead>
            <tr><th />{POS_ORDER.map((p) => <th key={p} className="pb-1"><PositionChip position={p} /></th>)}</tr>
          </thead>
          <tbody>
            {POS_ORDER.map((a) => (
              <tr key={a}>
                <th className="pr-1 text-right"><PositionChip position={a} /></th>
                {POS_ORDER.map((b) => {
                  const r = m.get(`${a}|${b}`);
                  return <td key={b} className="num h-9 rounded-md font-semibold" style={cell(r)} title={r === undefined ? "n/a" : `${a} / ${b}: r = ${r.toFixed(3)}`}>{r === undefined ? "–" : r.toFixed(2)}</td>;
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

export default function Model() {
  useTitle("Model accuracy");
  const { sport } = useApp();
  const q = useModel();
  const r = q.data;
  const all = r?.holdout_metrics.find((m) => m.position === "ALL SKILL") ?? r?.holdout_metrics.find((m) => m.position === "ALL");
  const cov = r?.holdout_coverage.find((c) => c.position === "ALL");
  const cal = r?.win_calibration;
  const seasonData = r?.holdout_by_season.map((s) => ({ season: String(s.season), "Model": s.mae, "Recent-average baseline": s.baseline_mae }));

  return (
    <div className="fade-in">
      <PageHeader
        icon={<FlaskConical className="size-5" aria-hidden />}
        title="Model accuracy"
        description={`How the ${sport.name.toLowerCase()} projection model is built and how it performs on seasons it never saw while being tuned.`}
        meta={r ? <><Badge>Tuned on {r.tune_seasons[0]}&ndash;{r.tune_seasons[r.tune_seasons.length - 1]}</Badge><Badge tone="accent">Judged on {r.holdout_seasons[0]}&ndash;{r.holdout_seasons[r.holdout_seasons.length - 1]}</Badge></> : undefined}
      />
      {q.isLoading && <div className="space-y-4"><div className="grid grid-cols-1 gap-3 sm:grid-cols-4"><CardSkeleton rows={2} /><CardSkeleton rows={2} /><CardSkeleton rows={2} /><CardSkeleton rows={2} /></div><CardSkeleton rows={8} /></div>}
      {q.isError && <ErrorState error={q.error} onRetry={() => q.refetch()} title="No accuracy report" />}
      {r && all && (
        <div className="space-y-5">
          <p className="text-[13px] text-muted">
            In short: MAE is how many points the projection misses by on average (lower is better); Brier score does the same for win chances; a backtest replays past seasons the model never saw.
          </p>
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            <StatTile label="Holdout MAE" value={pts(all.mae)} sub={<>vs {pts(all.baseline_mae)} baseline</>} />
            <StatTile label="Beats baseline by" value={`${all["mae_improvement_%"].toFixed(1)}%`} tone="good" sub="lower error" />
            <StatTile label="80% band coverage" value={cov ? pct(cov["in_80%_band"], 1) : "–"} sub="target 80%" />
            <StatTile label="Win-prob Brier" value={cal?.p_model ? cal.p_model.brier.toFixed(3) : "–"} sub={cal?.p_espn_style ? <>ESPN-style {cal.p_espn_style.brier.toFixed(3)}</> : undefined} />
          </div>

          <Card padded={false}>
            <div className="p-4 pb-0 sm:p-5 sm:pb-0"><SectionTitle title="Holdout accuracy by position" hint={`Out-of-sample games from ${r.holdout_seasons[0]} on. Lower MAE is better.`} /></div>
            <div className="px-4 pb-4 sm:px-5 sm:pb-5">
              <DataTable rows={r.holdout_metrics} columns={metricCols} rowKey={(m) => m.position} rowHeight={44} dense caption="Holdout metrics" />
            </div>
          </Card>

          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <Card>
              <SectionTitle title="Floor & ceiling coverage" hint="Do outcomes land inside the predicted ranges as often as promised?" />
              <Coverage rows={r.holdout_coverage} />
            </Card>
            <Card>
              <SectionTitle title="Error by season" hint="Mean absolute error per holdout season" />
              <div style={{ height: 250 }} role="img" aria-label="Mean absolute error by season, model versus baseline">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={seasonData} margin={{ top: 8, right: 8, bottom: 0, left: -18 }}>
                    <CartesianGrid stroke="var(--chart-grid)" vertical={false} />
                    <XAxis dataKey="season" stroke="var(--chart-grid)" tickLine={false} />
                    <YAxis domain={[0, "auto"]} stroke="var(--chart-grid)" tickLine={false} axisLine={false} width={44} />
                    <Tooltip cursor={{ fill: "var(--surface-2)" }} contentStyle={{ background: "var(--surface)", border: "1px solid var(--line-strong)", borderRadius: 10, fontSize: 12 }} formatter={(v) => pts(Number(v))} />
                    <Legend iconType="circle" formatter={(v: string) => <span style={{ color: "var(--muted)", fontSize: 12 }}>{v}</span>} />
                    <Bar dataKey="Model" fill="var(--accent)" radius={[4, 4, 0, 0]} maxBarSize={36} isAnimationActive={false} />
                    <Bar dataKey="Recent-average baseline" fill="var(--surface-3)" stroke="var(--line-strong)" radius={[4, 4, 0, 0]} maxBarSize={36} isAnimationActive={false} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </Card>
          </div>

          {cal && (
            <Card>
              <SectionTitle
                title="Win probability calibration"
                hint={`${r.n_synthetic_matchups.toLocaleString()} synthetic held-out matchups. Closer to the diagonal means the percentages can be trusted.`}
              />
              <div className="grid grid-cols-1 items-center gap-4 lg:grid-cols-[minmax(0,1.5fr)_minmax(0,1fr)]">
                <CalibrationChart series={Object.fromEntries(Object.entries(cal).map(([k, v]) => [k, v.reliability]))} />
                <div className="overflow-x-auto" tabIndex={0} role="region" aria-label="Accuracy by method, scrolls sideways">
                  <table className="w-full text-[13px]">
                    <thead><tr className="text-left text-[11px] uppercase tracking-wide text-muted"><th className="pb-2">Method</th><th className="pb-2 text-right">Brier</th><th className="pb-2 text-right">Log loss</th></tr></thead>
                    <tbody className="divide-y divide-line">
                      {Object.entries(cal).map(([k, v]) => (
                        <tr key={k}>
                          <td className="py-2 font-medium">{k === "p_model" ? "This model" : k === "p_independent" ? "Independent players" : k === "p_espn_style" ? "ESPN-style formula" : k}</td>
                          <td className="num py-2 text-right">{v.brier.toFixed(3)}</td>
                          <td className="num py-2 text-right">{v.log_loss.toFixed(3)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  <p className="mt-3 text-[12px] text-subtle">Brier score and log loss: lower is better.</p>
                </div>
              </div>
            </Card>
          )}

          <Card>
            <SectionTitle title="Learned correlations" hint="Residual correlation between players' scores. Applied in the matchup simulation." />
            <div className="grid grid-cols-1 gap-6 md:grid-cols-2">
              <CorrelationGrid corr={r.correlations} kind="same" title="Same team / same game" />
              <CorrelationGrid corr={r.correlations} kind="opp" title="Opposing teams" />
            </div>
          </Card>

          {r.methodology_md && (
            <Card>
              <article className="prose-ff">
                <ReactMarkdown
                  remarkPlugins={[remarkGfm]}
                  components={{ table: ({ children }) => <div className="table-wrap" tabIndex={0} role="region" aria-label="Table, scrolls sideways" data-matrix><table>{children}</table></div> }}
                >
                  {r.methodology_md}
                </ReactMarkdown>
              </article>
            </Card>
          )}
        </div>
      )}
    </div>
  );
}
