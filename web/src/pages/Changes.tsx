import { useMemo } from "react";
import { useSearchParams } from "react-router-dom";
import { History } from "lucide-react";
import { useApp } from "@/app/context";
import { useChanges, useLeagueChoice, type ChangeWindow } from "@/app/hooks";
import type { ChangePart, PlayerChange } from "@/lib/types";
import { cn } from "@/lib/cn";
import { dec2, pct, plural, pts, signed, when } from "@/lib/format";
import { useTitle } from "@/lib/useTitle";
import { Badge, Card } from "@/components/ui/Card";
import { Segmented, Select } from "@/components/ui/Form";
import { CardSkeleton, EmptyState, ErrorState } from "@/components/ui/States";
import { PageHeader } from "@/components/ui/PageHeader";
import { PlayerCell } from "@/components/player";

const WINDOWS: { value: ChangeWindow; label: string }[] = [
  { value: "6h", label: "6 hours" }, { value: "24h", label: "24 hours" }, { value: "week", label: "This week" },
];
const GROUPS = { mine: "Your players", opponent: "Your opponent's", free_agent: "Free agents" } as const;
const GROUP_BADGE = { mine: "Your player", opponent: "Opponent's", free_agent: "Free agent" } as const;
type Group = keyof typeof GROUPS | "all";

function fmt(unit: ChangePart["unit"], v: number | null): string {
  if (v === null) return "";
  if (unit === "pct") return pct(v, v < 0.1 && v > 0 ? 1 : 0);
  if (unit === "num") return v.toFixed(1);
  if (unit === "pts") return dec2(v);
  if (unit === "factor") return `×${v.toFixed(2)}`;
  return "";
}

export default function Changes() {
  useTitle("What Changed");
  const { season, week, scoringLabel } = useApp();
  const [params, setParams] = useSearchParams();
  const allPlayers = params.get("players") === "all";
  const league = useLeagueChoice();
  const lgKey = allPlayers ? null : league?.key ?? null;
  const win = (WINDOWS.find((w) => w.value === params.get("since"))?.value ?? "24h") as ChangeWindow;
  const q = useChanges(lgKey, win);
  const d = q.data;
  const set = (k: string, v: string | null) =>
    setParams((p) => { const n = new URLSearchParams(p); if (v === null) n.delete(k); else n.set(k, v); return n; }, { replace: true });

  const groupParam = (params.get("group") ?? "all") as Group;
  const counts = useMemo(() => {
    const c: Record<string, number> = {};
    for (const x of d?.changes ?? []) if (x.group) c[x.group] = (c[x.group] ?? 0) + 1;
    return c;
  }, [d]);
  const group: Group = lgKey && (groupParam === "all" || counts[groupParam]) ? groupParam : "all";
  const rows = (d?.changes ?? []).filter((x) => group === "all" || x.group === group);

  return (
    <div className="fade-in">
      <PageHeader
        icon={<History className="size-5" aria-hidden />}
        title="What Changed"
        description="Every projection that moved, and why: split into chance to play, team volume, role, efficiency and the expert consensus. The parts add up to the change."
        meta={<Badge>{season} &middot; Week {week}</Badge>}
      />
      <div className="mb-4 flex flex-wrap items-center gap-2">
        <Select label="Players" value={allPlayers || !league ? "all" : "mine"} onChange={(e) => setParams((p) => { const n = new URLSearchParams(p); if (e.target.value === "all") n.set("players", "all"); else n.delete("players"); n.delete("group"); return n; }, { replace: true })} className="w-full sm:w-96">
          {league && <option value="mine">{league.name}: my matchup + free agents</option>}
          <option value="all">All players ({scoringLabel})</option>
        </Select>
        <Segmented label="Since" value={win} onChange={(v) => set("since", v)} options={WINDOWS} />
      </div>
      {lgKey && d && d.changes.length > 0 && (
        <Segmented
          className="mb-4" label="Whose players" value={group} onChange={(v) => set("group", v === "all" ? null : v)}
          options={[{ value: "all" as Group, label: `All ${d.changes.length}` },
            ...(Object.keys(GROUPS) as (keyof typeof GROUPS)[]).filter((g) => counts[g]).map((g) => ({ value: g as Group, label: `${GROUPS[g]} ${counts[g]}` }))]}
        />
      )}

      {q.isLoading && <div className="grid gap-3 xl:grid-cols-2"><CardSkeleton rows={4} /><CardSkeleton rows={4} /></div>}
      {q.isError && <ErrorState error={q.error} onRetry={() => q.refetch()} title="Could not load changes" />}
      {d && d.n_snapshots < 2 && (
        <EmptyState icon={<History className="size-5" aria-hidden />} title="Tracking has started">
          The first snapshot of week {week} was taken {when(d.tracking_since)}. Projections are rebuilt at most every 15 minutes
          while FantasyProjections runs (the lineup-alert check does it in the background), and every move will show up here with its reasons.
        </EmptyState>
      )}
      {d && d.n_snapshots >= 2 && (
        <>
          <p className="mb-3 text-[13px] text-muted">
            {when(d.from)} &rarr; {when(d.to)}
            {d.hidden > 0 && <> &middot; hiding {plural(d.hidden, "change")} under {d.min_change} pts</>}
          </p>
          {rows.length === 0 ? (
            <EmptyState icon={<History className="size-5" aria-hidden />} title={`Nothing moved more than ${d.min_change} points`}>
              No projection {lgKey ? "that matters in this league " : ""}changed by {d.min_change} points or more since {when(d.from)}.
            </EmptyState>
          ) : (
            <div className="grid gap-3 xl:grid-cols-2">
              {rows.map((c) => <ChangeCard key={c.player_id} c={c} />)}
            </div>
          )}
        </>
      )}
    </div>
  );
}

export function ChangeCard({ c }: { c: PlayerChange }) {
  const up = c.delta > 0;
  const [first, ...rest] = c.triggers;
  const parts = c.parts.filter((p) => p.key !== "other" || Math.abs(p.points) >= 0.1);
  return (
    <Card className="flex flex-col gap-3">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <PlayerCell id={c.player_id} name={c.name} headshot={c.headshot} position={c.position} team={c.team} opp={c.opp} injury={c.injury} />
        </div>
        <div className="shrink-0 text-right">
          <div className={cn("num text-xl font-bold leading-tight", up ? "text-good" : "text-bad")}>{signed(c.delta)}</div>
          <div className="num text-[12px] text-muted">{pts(c.proj_from)} &rarr; {pts(c.proj_to)}</div>
        </div>
      </div>
      <div className="text-[13px]">
        {c.group && <Badge className="mr-2 align-middle" tone={c.group === "mine" ? "accent" : "neutral"}>{GROUP_BADGE[c.group]}</Badge>}
        <span className="font-semibold">{first}</span>
        {rest.length > 0 && <span className="text-muted"> &middot; {rest.join(" · ")}</span>}
      </div>
      {parts.length > 0 && (
        <ul className="grid gap-1 border-t border-line pt-2.5 text-[12.5px]">
          {parts.map((p) => (
            <li key={p.key} className="flex items-baseline gap-2">
              <span className="min-w-0 flex-1 truncate text-muted">
                {p.label}
                {p.from !== null && p.to !== null && p.unit && <span className="num"> {fmt(p.unit, p.from)} &rarr; {fmt(p.unit, p.to)}</span>}
              </span>
              <span className={cn("num font-semibold", p.points > 0 ? "text-good" : "text-bad")}>{signed(p.points)}</span>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}
