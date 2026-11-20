import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { ClipboardList, Info, RotateCw } from "lucide-react";
import { api } from "@/lib/api";
import { useApp } from "@/app/context";
import type { NbaBBBoardResponse, NbaBBBoardRow } from "@/lib/types";
import { EM, d1, int, p1, useNbaLeague } from "@/lib/nba";
import { useTitle } from "@/lib/useTitle";
import { Badge, Card } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { DataTable, type Column } from "@/components/ui/DataTable";
import { SearchInput, ToggleChip } from "@/components/ui/Form";
import { PageHeader } from "@/components/ui/PageHeader";
import { PositionChip } from "@/components/player";
import { BlockSkeleton, DataStatus, InjuryChip, NbaError, NbaNoLeague, injuryInfoOf } from "@/components/nba";
import { FmtDataNotes, FormatBadge, WhatIfNote, useFmtPage } from "@/components/nbaformat";

// Best ball draft board: values only. There is no expert-ranking source for basketball in this app, so there is no
// consensus rank or average draft position to show. The order is our own projected fantasy points over this week and the next four.

const POSITIONS = ["PG", "SG", "SF", "PF", "C"];

export default function BestBallBoard() {
  useTitle("Draft Board");
  const { week, sportHref } = useApp();
  const league = useNbaLeague();
  const [pos, setPos] = useState("All");
  const [text, setText] = useState("");
  const { q, refresh } = useFmtPage<NbaBBBoardResponse>("bb-board", league, week, (l, w) => api.bbBoard(l, w), null, 300_000);
  const d = q.data;

  const rows = useMemo(() => {
    const t = text.trim().toLowerCase();
    return (d?.players ?? []).filter((p) => (pos === "All" || p.positions.includes(pos)) && (!t || p.name.toLowerCase().includes(t) || (p.team ?? "").toLowerCase().includes(t)));
  }, [d, pos, text]);

  const columns = useMemo<Column<NbaBBBoardRow>[]>(() => [
    { id: "rank", header: "Rank", width: 72, align: "right", sort: (r) => r.rank, cell: (r) => <span className="num font-bold text-accent">{r.rank}</span>, phone: "hide" },
    {
      id: "name", header: "Player", width: 260, sort: (r) => r.name, phone: "title",
      cell: (r) => (
        <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
          <span className="num text-[12px] font-bold text-accent sm:hidden">#{r.rank}</span>
          <Link to={sportHref(`players/${encodeURIComponent(r.id)}`)} className="text-sm font-semibold hover:text-accent hover:underline">{r.name}</Link>
          {r.positions.map((x) => <PositionChip key={x} position={x} />)}
          <span className="text-[12px] text-muted">{r.team ?? ""}</span>
          <InjuryChip info={injuryInfoOf(r)} legacy={r.injury} />
        </div>
      ),
    },
    { id: "points", header: "Points, 5 weeks", title: "Projected fantasy points over this week and the next four", width: 120, align: "right", descFirst: true, sort: (r) => r.points, cell: (r) => <span className="num font-semibold">{p1(r.points)}</span> },
    { id: "over", header: "Over a replacement", title: "Points above what a free-agent-level player at his spot would give you", width: 130, align: "right", descFirst: true, sort: (r) => r.value_over_replacement, cell: (r) => <span className="num font-semibold">{d1(r.value_over_replacement)}</span> },
    { id: "week", header: "This week", width: 90, align: "right", descFirst: true, sort: (r) => r.points_this_week, cell: (r) => <span className="num">{p1(r.points_this_week)}</span> },
    { id: "round", header: "Round", title: "Our estimate of the round he goes in a snake draft: his overall rank divided by the number of teams", width: 80, align: "right", sort: (r) => r.round, cell: (r) => <span className="num">{int(r.round)}</span> },
    { id: "games", header: "Games", title: "Games in this week and the next four", width: 80, align: "right", descFirst: true, sort: (r) => r.games, cell: (r) => <span className="num">{int(r.games)}</span> },
    { id: "own", header: "On roster of", width: 150, sort: (r) => r.rostered_by ?? "", cell: (r) => <span className="text-[13px] text-muted">{r.rostered_by ?? "Free agent"}</span> },
  ], [sportHref]);

  const header = (
    <PageHeader
      icon={<ClipboardList className="size-5" aria-hidden />}
      title="Draft Board"
      description="Every player by projected fantasy points. Our own numbers, not expert rankings."
      meta={d ? <><Badge tone="accent">{d.league}</Badge><Badge>{d.season} &middot; Week {d.week}</Badge><FormatBadge format={d.format} /></> : undefined}
      actions={league ? <Button size="sm" icon={<RotateCw className="size-3.5" aria-hidden />} disabled={q.isFetching || refresh.isPending} onClick={() => refresh.mutate()}>Refresh</Button> : undefined}
    />
  );
  if (!league) return <div className="fade-in">{header}<NbaNoLeague what="The draft board" /></div>;

  return (
    <div className="fade-in">
      {header}
      {q.isLoading && <BlockSkeleton label="Loading the draft board" heights={[110, 480]} />}
      {q.isError && !d && <NbaError title="Couldn't build the draft board" error={q.error} onRetry={() => void q.refetch()} />}
      {d && (
        <>
          <DataStatus q={q} />
          <WhatIfNote d={d} expected="bestball" ran="best ball" />
          <Card className="mb-4" data-testid="bb-board-note">
            <p className="flex items-start gap-2 text-[13px]">
              <Info className="mt-0.5 size-4 shrink-0 text-accent" aria-hidden />
              <span>
                <span className="font-semibold">Values only.</span> This app has no source of expert basketball rankings, so there is no consensus rank or average draft position here.
                The order is our projected fantasy points over this week and the next {d.horizon_weeks} weeks. A free-agent-level player is worth about <span className="num">{p1(d.replacement_points)}</span> points over that stretch, and the Over a replacement column counts points above that.
              </span>
            </p>
          </Card>
          <div className="mb-3 flex flex-wrap items-center gap-x-4 gap-y-2">
            <SearchInput label="Find a player or team" placeholder="Find a player or team" value={text} onChange={(e) => setText(e.target.value)} className="w-full sm:w-64" />
            <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Filter by position">
              {["All", ...POSITIONS].map((p) => <ToggleChip key={p} active={pos === p} onClick={() => setPos(p)}>{p}</ToggleChip>)}
            </div>
            <span className="num ml-auto text-[12px] text-muted" aria-live="polite">{rows.length} of {d.players.length} players</span>
          </div>
          <DataTable
            rows={rows} columns={columns} rowKey={(r) => r.id} defaultSort={{ id: "rank", dir: "asc" }} maxHeight={640} rowHeight={60}
            caption="Players by projected points" phoneCols={2}
            empty={<p className="py-8 text-center text-[13px] text-muted">No players match. {EM} Clear the search or pick another position.</p>}
          />
          <FmtDataNotes d={d} />
        </>
      )}
    </div>
  );
}
