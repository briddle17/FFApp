import { Area, AreaChart, Bar, CartesianGrid, ComposedChart, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis, Legend } from "recharts";
import type { GameLogRow, Histogram, ReliabilityBin } from "@/lib/types";
import { pct, pts } from "@/lib/format";

const AXIS = { stroke: "var(--chart-grid)", tick: { fill: "var(--chart-axis)", fontSize: 11 } } as const;

function TooltipBox({ title, rows }: { title?: string; rows: { label: string; value: string; color?: string }[] }) {
  return (
    <div className="rounded-lg border border-line-strong bg-surface px-3 py-2 text-[12px] shadow-card">
      {title && <div className="mb-1 font-semibold text-fg">{title}</div>}
      {rows.map((r) => (
        <div key={r.label} className="flex items-center gap-2 text-muted">
          {r.color && <span className="size-2 rounded-full" style={{ background: r.color }} />}
          <span>{r.label}</span>
          <span className="num ml-auto pl-3 font-semibold text-fg">{r.value}</span>
        </div>
      ))}
    </div>
  );
}

/** Overlaid histograms of simulated team totals. A is the first side, B the second. */
export function DistributionChart({ hist, aLabel, bLabel, aMean, bMean, height = 220 }: {
  hist: Histogram; aLabel: string; bLabel: string; aMean?: number; bMean?: number; height?: number;
}) {
  const totalA = hist.a.reduce((s, v) => s + v, 0) || 1;
  const totalB = hist.b.reduce((s, v) => s + v, 0) || 1;
  const data = hist.a.map((v, i) => ({
    x: (hist.edges[i] + hist.edges[i + 1]) / 2,
    a: (v / totalA) * 100,
    b: (hist.b[i] / totalB) * 100,
  }));
  return (
    <div style={{ height }} className="w-full" role="img" aria-label={`Distribution of simulated scores: ${aLabel} versus ${bLabel}`}>
      <ResponsiveContainer width="100%" height="100%">
        <AreaChart data={data} margin={{ top: 8, right: 8, bottom: 0, left: -18 }}>
          <defs>
            <linearGradient id="gradA" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="var(--side-a)" stopOpacity={0.5} />
              <stop offset="100%" stopColor="var(--side-a)" stopOpacity={0.04} />
            </linearGradient>
            <linearGradient id="gradB" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="var(--side-b)" stopOpacity={0.5} />
              <stop offset="100%" stopColor="var(--side-b)" stopOpacity={0.04} />
            </linearGradient>
          </defs>
          <CartesianGrid stroke="var(--chart-grid)" vertical={false} />
          <XAxis dataKey="x" type="number" domain={["dataMin", "dataMax"]} tickFormatter={(v: number) => String(Math.round(v))} {...AXIS} tickLine={false} />
          <YAxis tickFormatter={(v: number) => `${v.toFixed(0)}%`} {...AXIS} tickLine={false} axisLine={false} width={44} />
          <Tooltip
            cursor={{ stroke: "var(--line-strong)" }}
            content={({ active, payload }) => {
              if (!active || !payload?.length) return null;
              const d = payload[0].payload as { x: number; a: number; b: number };
              return <TooltipBox title={`~${Math.round(d.x)} pts`} rows={[
                { label: aLabel, value: `${d.a.toFixed(1)}%`, color: "var(--side-a)" },
                { label: bLabel, value: `${d.b.toFixed(1)}%`, color: "var(--side-b)" },
              ]} />;
            }}
          />
          <Area type="monotone" dataKey="b" stroke="var(--side-b)" strokeWidth={2} fill="url(#gradB)" isAnimationActive={false} />
          <Area type="monotone" dataKey="a" stroke="var(--side-a)" strokeWidth={2} fill="url(#gradA)" isAnimationActive={false} />
          {aMean !== undefined && <ReferenceLine x={aMean} stroke="var(--side-a)" strokeDasharray="4 3" />}
          {bMean !== undefined && <ReferenceLine x={bMean} stroke="var(--side-b)" strokeDasharray="4 3" />}
        </AreaChart>
      </ResponsiveContainer>
    </div>
  );
}

/** Actual points per game (bars) with the model's pre-game projection overlaid (line) when present. */
export function GameLogChart({ log, height = 260 }: { log: GameLogRow[]; height?: number }) {
  // Football rows are keyed by season/week; basketball rows (week can be null) by game date.
  const data = log.map((g) => ({
    label: g.date ? g.date.slice(5).replace("-", "/") : `'${String(g.season).slice(-2)} W${g.week}`,
    sub: g.date ? `${g.date}${g.opp ? ` vs ${g.opp}` : ""}` : `${g.season} W${g.week}${g.opp ? ` vs ${g.opp}` : ""}`,
    points: g.points,
    proj: g.model_proj ?? null,
  }));
  const hasProj = data.some((d) => d.proj !== null);
  const avg = data.length ? data.reduce((s, d) => s + (d.points ?? 0), 0) / data.length : 0;
  return (
    <div style={{ height }} className="w-full" role="img" aria-label="Game log chart: actual fantasy points per game">
      <ResponsiveContainer width="100%" height="100%">
        <ComposedChart data={data} margin={{ top: 8, right: 8, bottom: 0, left: -18 }}>
          <CartesianGrid stroke="var(--chart-grid)" vertical={false} />
          <XAxis dataKey="label" {...AXIS} tickLine={false} interval="preserveStartEnd" />
          <YAxis {...AXIS} tickLine={false} axisLine={false} width={44} />
          <Tooltip
            cursor={{ fill: "var(--surface-2)" }}
            content={({ active, payload }) => {
              if (!active || !payload?.length) return null;
              const d = payload[0].payload as (typeof data)[number];
              return <TooltipBox title={d.sub} rows={[
                { label: "Actual", value: pts(d.points), color: "var(--accent)" },
                ...(d.proj !== null ? [{ label: "Model pre-game", value: pts(d.proj), color: "var(--warn)" }] : []),
              ]} />;
            }}
          />
          <ReferenceLine y={avg} stroke="var(--subtle)" strokeDasharray="4 4" label={{ value: `avg ${avg.toFixed(1)}`, fill: "var(--chart-axis)", fontSize: 11, position: "insideTopRight" }} />
          <Bar dataKey="points" fill="var(--accent)" fillOpacity={0.75} radius={[4, 4, 0, 0]} maxBarSize={28} isAnimationActive={false} />
          {hasProj && <Line type="monotone" dataKey="proj" stroke="var(--warn)" strokeWidth={2.5} dot={{ r: 3, fill: "var(--warn)", strokeWidth: 0 }} connectNulls isAnimationActive={false} />}
        </ComposedChart>
      </ResponsiveContainer>
    </div>
  );
}

const CAL_COLORS: Record<string, string> = {
  p_model: "var(--accent)", p_independent: "var(--good)", p_espn_style: "var(--warn)",
};
const CAL_LABELS: Record<string, string> = {
  p_model: "This model", p_independent: "Independent players", p_espn_style: "ESPN-style formula",
};

/** Reliability curves: predicted win probability vs observed win rate, against the perfect-calibration diagonal. */
export function CalibrationChart({ series, height = 340 }: { series: Record<string, ReliabilityBin[]>; height?: number }) {
  const keys = Object.keys(series);
  // Each series has its own predicted-x values: merge into one dataset (connectNulls joins the points).
  const data: Record<string, number | null>[] = [];
  for (const k of keys) for (const r of series[k]) data.push({ x: r.pred, [k]: r.actual, n: r.n });
  data.sort((a, b) => (a.x as number) - (b.x as number));
  data.push({ x: 0, ideal: 0 }, { x: 1, ideal: 1 });
  data.sort((a, b) => (a.x as number) - (b.x as number));
  return (
    <div style={{ height }} className="w-full" role="img" aria-label="Win probability calibration chart">
      <ResponsiveContainer width="100%" height="100%">
        <LineChart data={data} margin={{ top: 8, right: 12, bottom: 18, left: -8 }}>
          <CartesianGrid stroke="var(--chart-grid)" />
          <XAxis dataKey="x" type="number" domain={[0, 1]} ticks={[0, 0.2, 0.4, 0.6, 0.8, 1]} tickFormatter={(v: number) => pct(v)} {...AXIS}
            label={{ value: "Predicted win probability", position: "insideBottom", offset: -10, fill: "var(--chart-axis)", fontSize: 11 }} />
          <YAxis type="number" domain={[0, 1]} ticks={[0, 0.2, 0.4, 0.6, 0.8, 1]} tickFormatter={(v: number) => pct(v)} {...AXIS} width={48}
            label={{ value: "Actual win rate", angle: -90, position: "insideLeft", offset: 18, fill: "var(--chart-axis)", fontSize: 11 }} />
          <Tooltip
            content={({ active, payload, label }) => {
              if (!active || !payload?.length) return null;
              return <TooltipBox title={`Predicted ${pct(Number(label), 1)}`} rows={payload.filter((p) => p.value !== undefined && p.value !== null).map((p) => ({
                label: p.dataKey === "ideal" ? "Perfect" : CAL_LABELS[String(p.dataKey)] ?? String(p.dataKey),
                value: pct(Number(p.value), 1), color: String(p.color),
              }))} />;
            }}
          />
          <Legend verticalAlign="top" height={28} iconType="plainline" formatter={(v: string) => <span style={{ color: "var(--muted)", fontSize: 12 }}>{v === "ideal" ? "Perfect calibration" : CAL_LABELS[v] ?? v}</span>} />
          <Line dataKey="ideal" stroke="var(--subtle)" strokeDasharray="5 4" dot={false} strokeWidth={1.5} connectNulls isAnimationActive={false} />
          {keys.map((k) => (
            <Line key={k} dataKey={k} stroke={CAL_COLORS[k] ?? "var(--fg)"} strokeWidth={2.25} dot={{ r: 3 }} connectNulls isAnimationActive={false} />
          ))}
        </LineChart>
      </ResponsiveContainer>
    </div>
  );
}

/** Colours for up to four compared players (start/sit duel), in candidate order. */
export const SERIES_COLORS = ["var(--side-a)", "var(--side-b)", "var(--good)", "var(--warn)"];

/** Overlaid point distributions for 2-4 players sharing one set of bin edges (counts per series). */
export function MultiDistributionChart({ edges, series, height = 200 }: {
  edges: number[]; series: { id: string; label: string; counts: number[]; color: string }[]; height?: number;
}) {
  const totals = series.map((s) => s.counts.reduce((a, v) => a + v, 0) || 1);
  const data = edges.slice(0, -1).map((e, i) => {
    const row: Record<string, number> = { x: (e + edges[i + 1]) / 2 };
    series.forEach((s, k) => { row[s.id] = (s.counts[i] / totals[k]) * 100; });
    return row;
  });
  return (
    <div style={{ height }} className="w-full" role="img" aria-label={`Distribution of simulated points: ${series.map((s) => s.label).join(", ")}`}>
      <ResponsiveContainer width="100%" height="100%">
        <AreaChart data={data} margin={{ top: 8, right: 8, bottom: 0, left: -18 }}>
          <CartesianGrid stroke="var(--chart-grid)" vertical={false} />
          <XAxis dataKey="x" type="number" domain={["dataMin", "dataMax"]} tickFormatter={(v: number) => String(Math.round(v))} {...AXIS} tickLine={false} />
          <YAxis tickFormatter={(v: number) => `${v.toFixed(0)}%`} {...AXIS} tickLine={false} axisLine={false} width={44} />
          <Tooltip
            cursor={{ stroke: "var(--line-strong)" }}
            content={({ active, payload }) => {
              if (!active || !payload?.length) return null;
              const d = payload[0].payload as Record<string, number>;
              return <TooltipBox title={`~${Math.round(d.x)} pts`} rows={series.map((s) => ({ label: s.label, value: `${d[s.id].toFixed(1)}%`, color: s.color }))} />;
            }}
          />
          {series.map((s) => (
            <Area key={s.id} type="monotone" dataKey={s.id} stroke={s.color} strokeWidth={2} fill={s.color} fillOpacity={0.12} isAnimationActive={false} />
          ))}
        </AreaChart>
      </ResponsiveContainer>
    </div>
  );
}
