import { useMemo } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { AlertTriangle, Link2, Scale, TrendingDown, TrendingUp } from "lucide-react";
import { useApp } from "@/app/context";
import { useLeagueChoice, useValues } from "@/app/hooks";
import type { PlayerValue, ValuesResponse } from "@/lib/types";
import { DASH, dec2, int, plural, pts, signed } from "@/lib/format";
import { useTitle } from "@/lib/useTitle";
import { cn } from "@/lib/cn";
import { Badge, Card, SectionTitle } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { DataTable, type Column } from "@/components/ui/DataTable";
import { SearchInput, Select, ToggleChip } from "@/components/ui/Form";
import { CardSkeleton, EmptyState, ErrorState } from "@/components/ui/States";
import { PageHeader } from "@/components/ui/PageHeader";
import { PlayerCell } from "@/components/player";
import { StatTile } from "@/components/stats";
import { Explainer } from "./values/Explainer";

const THRESHOLD = 10; // |gap| beyond this earns a Buy / Sell badge
const POSITIONS = ["QB", "RB", "WR", "TE", "K", "DST"];

function GapCell({ gap }: { gap: number | null }) {
  if (gap === null) return <span className="text-subtle">{DASH}</span>;
  const tone = gap >= THRESHOLD ? "good" : gap <= -THRESHOLD ? "bad" : null;
  return (
    <div className="flex items-center justify-end gap-1.5">
      <span className={cn("num font-semibold", gap > 0.05 ? "text-good" : gap < -0.05 ? "text-bad" : "text-muted")}>{signed(gap)}</span>
      {tone && <Badge tone={tone}>{tone === "good" ? "Buy" : "Sell"}</Badge>}
    </div>
  );
}

export default function Values() {
  useTitle("Player Values");
  const { leagues, season, week, color } = useApp();
  const [params, setParams] = useSearchParams();
  const league = useLeagueChoice(params.get("lg"));
  const q = useValues(league?.key);
  const d = q.data;

  const pos = params.get("pos") ?? "all";
  const owner = params.get("owner") ?? "all";
  const search = params.get("q") ?? "";
  const set = (k: string, v: string | null) =>
    setParams((p) => {
      const n = new URLSearchParams(p);
      if (v === null || v === "") n.delete(k); else n.set(k, v);
      if (k === "lg") n.delete("owner");
      return n;
    }, { replace: true });

  const teamName = useMemo(() => new Map(d?.teams.map((t) => [t.team_id, t.name]) ?? []), [d]);

  const rows = useMemo(() => {
    if (!d) return [];
    const s = search.trim().toLowerCase();
    return d.players.filter((p) =>
      (pos === "all" || p.position === pos) &&
      (owner === "all" ||
        (owner === "mine" ? p.owner !== null && p.owner === d.my_team_id : owner === "fa" ? p.owner === null : p.owner === owner)) &&
      (!s || p.name.toLowerCase().includes(s) || (p.team ?? "").toLowerCase().includes(s)),
    );
  }, [d, pos, owner, search]);

  const columns = useMemo<Column<PlayerValue>[]>(() => [
    {
      id: "player", header: "Player", width: 240, sticky: true, sort: (r) => r.name,
      cell: (r) => (
        <PlayerCell
          id={r.player_id} name={r.name} headshot={r.headshot} position={r.position} team={r.team} injury={r.injury} size={32}
          sub={
            <>
              <span className="font-semibold">{r.position}</span>
              {r.team && <span>{r.team}</span>}
              <span className={cn("truncate", r.owner === null ? "font-semibold text-accent" : d?.my_team_id === r.owner ? "font-semibold text-fg" : "text-subtle")}>
                {r.owner === null ? "FA" : teamName.get(r.owner) ?? `Team ${r.owner}`}
              </span>
            </>
          }
        />
      ),
    },
    {
      id: "value", header: "Our value", title: "Rest-of-season points above the starter line at his position, in this league's scoring", width: 112, align: "right", descFirst: true,
      sort: (r) => r.value,
      cell: (r) => r.value === null ? <span className="text-subtle">{DASH}</span> : (
        <div className="leading-tight">
          <div className="num font-bold">{pts(r.value)}</div>
          <div className="num text-[11px] text-subtle">{pts(r.ros_pts)} pts · {pts(r.ros_ppg)}/g</div>
        </div>
      ),
    },
    {
      id: "playoff", header: "Playoffs", title: "Our value counting only the fantasy playoff weeks", width: 84, align: "right", descFirst: true,
      sort: (r) => r.playoff_value, cell: (r) => <span className="num text-muted">{pts(r.playoff_value)}</span>,
    },
    {
      id: "market", header: "Market", title: "FantasyCalc trade value (its own scale, not points)", width: 118, align: "right", descFirst: true,
      sort: (r) => r.market,
      cell: (r) => r.market === null ? <span className="text-subtle">{DASH}</span> : (
        <div className="leading-tight">
          <div className="num flex items-center justify-end gap-1.5 font-semibold">
            {r.market_src === "experts" && <Badge title="FantasyCalc doesn't list him; value comes from the expert rank">experts</Badge>}
            {int(r.market)}
          </div>
          {r.fc_trend !== null && r.fc_trend !== 0 && (
            <div className={cn("num text-[11px]", r.fc_trend > 0 ? "text-good" : "text-bad")} title="30-day change in market value">
              {r.fc_trend > 0 ? "+" : "−"}{int(Math.abs(r.fc_trend))} 30d
            </div>
          )}
        </div>
      ),
    },
    {
      id: "ecr", header: "Experts", title: "FantasyPros rest-of-season position rank", width: 80, align: "right",
      sort: (r) => r.ecr_pos_rank,
      cell: (r) => r.ecr_pos_rank === null ? <span className="text-subtle">{DASH}</span> : <span className="num">{r.position}{r.ecr_pos_rank}</span>,
    },
    {
      id: "mpts", header: "Market-implied", title: "Market value converted onto our points scale by rank", width: 108, align: "right", descFirst: true,
      sort: (r) => r.market_pts, cell: (r) => <span className="num text-muted">{pts(r.market_pts)}</span>,
    },
    {
      id: "gap", header: "Gap", title: "Our value minus market-implied pts. Positive = market underrates him (buy)", width: 128, align: "right", descFirst: true,
      sort: (r) => r.gap, cell: (r) => <GapCell gap={r.gap} />,
    },
  ], [d, teamName]);

  const header = (
    <PageHeader
      icon={<Scale className="size-5" aria-hidden />}
      title="Player Values"
      description={d ? subtitle(d) : "What each player is worth to you in this league's scoring, compared with what the market and the experts say."}
      meta={<Badge>{season} &middot; Week {week}</Badge>}
    />
  );

  if (leagues.length === 0) {
    return (
      <div className="fade-in">{header}
        <EmptyState icon={<Link2 className="size-5" aria-hidden />} title="No saved leagues" action={<Link to="/leagues"><Button variant="primary">Connect a league</Button></Link>}>
          Player values depend on your league&apos;s scoring and waiver pool, so they need a connected league.
        </EmptyState>
      </div>
    );
  }

  return (
    <div className="fade-in">
      {header}
      <div className="mb-4 flex flex-wrap items-center gap-2">
        <Select label="League" value={league?.key ?? ""} onChange={(e) => set("lg", e.target.value)} className="w-full sm:w-64">
          {leagues.map((l) => <option key={l.key} value={l.key}>{l.name}</option>)}
        </Select>
      </div>

      {q.isLoading && (
        <div className="space-y-4">
          <p className="text-[13px] text-muted" role="status">Building rest-of-season values&hellip; the first load can take about 15 seconds.</p>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4"><CardSkeleton rows={2} /><CardSkeleton rows={2} /><CardSkeleton rows={2} /><CardSkeleton rows={2} /></div>
          <CardSkeleton rows={10} />
        </div>
      )}
      {q.isError && <ErrorState error={q.error} onRetry={() => q.refetch()} title="Could not load player values" />}

      {d && (
        <div className={cn("space-y-5 transition-opacity", q.isFetching && "opacity-60")}>
          <Warnings d={d} />
          <Tiles d={d} />

          <section aria-labelledby="values-h">
            <SectionTitle
              title={<span id="values-h">All players</span>}
              hint={`${plural(rows.length, "player")} · our value is in points, market is FantasyCalc's own scale; only the market-implied column is comparable to ours`}
            />
            <div className="mb-3 flex flex-wrap items-center gap-2">
              <ToggleChip active={pos === "all"} onClick={() => set("pos", null)}>All</ToggleChip>
              {POSITIONS.map((p) => (
                <ToggleChip key={p} active={pos === p} color={color(p)} onClick={() => set("pos", pos === p ? null : p)}>{p}</ToggleChip>
              ))}
              <Select label="Owner" value={owner} onChange={(e) => set("owner", e.target.value === "all" ? null : e.target.value)} className="w-full sm:w-56">
                <option value="all">All players</option>
                {d.my_team_id && <option value="mine">My team</option>}
                <option value="fa">Free agents</option>
                {d.teams.map((t) => <option key={t.team_id} value={t.team_id}>{t.name}</option>)}
              </Select>
              <SearchInput label="Search players" placeholder="Search players or teams" value={search} onChange={(e) => set("q", e.target.value)} className="w-full min-w-0 sm:w-56" />
            </div>
            <DataTable
              rows={rows} columns={columns} rowKey={(r) => r.player_id} rowHeight={56} maxHeight="70vh"
              defaultSort={{ id: "value", dir: "desc" }} caption="Player values"
              empty={<div className="p-6 text-center text-[13px] text-muted">No players match these filters.</div>}
            />
          </section>

          <Explainer d={d} />
        </div>
      )}
    </div>
  );
}

function subtitle(d: ValuesResponse): string {
  const fc = d.market.fantasycalc;
  const parts = [
    d.scoring,
    d.superflex ? "superflex" : "1QB",
    fc ? `FantasyCalc: ${fc.numTeams} teams, ${fc.ppr} PPR, ${fc.numQbs} QB` : null,
    d.market.ecr_date ? `experts as of ${d.market.ecr_date}` : null,
  ];
  return parts.filter(Boolean).join(" · ");
}

function Warnings({ d }: { d: ValuesResponse }) {
  const msgs: string[] = [];
  if (!d.market.fantasycalc || d.market.fantasycalc_players === 0) msgs.push("FantasyCalc values are unavailable, so market numbers use the expert consensus.");
  if (d.market.ecr_players === 0) msgs.push("Expert rankings are unavailable right now, so our projections are not blended with the consensus.");
  if (msgs.length === 0) return null;
  return (
    <div className="flex items-start gap-2.5 rounded-xl border border-warn/40 bg-warn-soft p-3.5 text-[13px] text-warn" role="alert">
      <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden />
      <span>{msgs.join(" ")}</span>
    </div>
  );
}

function Tiles({ d }: { d: ValuesResponse }) {
  const mine = d.my_team_id;
  const sell = useMemo(() => {
    let b: PlayerValue | null = null;
    for (const p of d.players) if (mine && p.owner === mine && p.gap !== null && p.gap < 0 && (!b || p.gap < (b.gap ?? 0))) b = p;
    return b;
  }, [d, mine]);
  const buy = useMemo(() => {
    let b: PlayerValue | null = null;
    for (const p of d.players) if (p.owner !== null && p.owner !== mine && p.gap !== null && p.gap > 0 && (!b || p.gap > (b.gap ?? 0))) b = p;
    return b;
  }, [d, mine]);
  const ov = d.compare.overall;
  const teamOf = (id: string | null) => d.teams.find((t) => t.team_id === id)?.name;
  const repl = d.replacement ? POSITIONS.filter((p) => d.replacement![p] !== undefined) : [];

  return (
    <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
      <Card padded={false} className="flex min-w-0 flex-col gap-1.5 p-3 sm:p-5">
        <div className="text-[12px] font-medium uppercase tracking-wide text-muted">Starter line</div>
        {repl.length === 0 ? <div className="text-[13px] text-muted">Not available</div> : (
          <div className="grid grid-cols-3 gap-x-3 gap-y-1">
            {repl.map((p) => (
              <div key={p} className="flex items-baseline justify-between gap-1 text-[13px]">
                <span className="font-semibold text-muted">{p}</span>
                <span className="num font-semibold">{pts(d.replacement![p])}</span>
              </div>
            ))}
          </div>
        )}
        <div className="text-[12px] text-muted">pts per game where starting jobs run out</div>
      </Card>
      <Card padded={false} className="flex min-w-0 flex-col gap-1.5 p-3 sm:p-5">
        <div className="text-[12px] font-medium uppercase tracking-wide text-muted">Agreement</div>
        <div className="space-y-1 text-[13px]">
          {([["Ours ~ market", "ours~fantasycalc"], ["Ours ~ experts", "ours~fantasypros"], ["Market ~ experts", "fantasycalc~fantasypros"]] as const).map(([l, k]) => (
            <div key={k} className="flex items-baseline justify-between gap-2">
              <span className="text-muted">{l}</span>
              <span className="num font-semibold">{dec2(ov[k])}</span>
            </div>
          ))}
        </div>
        <div className="text-[12px] text-muted">rank correlation, 1.00 = same order</div>
      </Card>
      <StatTile
        label="Sell-high candidate" tone={sell ? "bad" : undefined} icon={<TrendingDown className="size-4" aria-hidden />}
        value={sell ? sell.name : DASH}
        sub={sell ? `${sell.position} · ${signed(sell.gap)} pts vs market` : mine ? "none of your players is overrated" : "no team selected"}
      />
      <StatTile
        label="Buy-low target" tone={buy ? "good" : undefined} icon={<TrendingUp className="size-4" aria-hidden />}
        value={buy ? buy.name : DASH}
        sub={buy ? `${buy.position} · ${signed(buy.gap)} pts · ${teamOf(buy.owner) ?? "other team"}` : "no underrated players on other teams"}
      />
    </div>
  );
}
