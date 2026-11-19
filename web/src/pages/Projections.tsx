import { useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Info, Table2 } from "lucide-react";
import { useApp } from "@/app/context";
import { useProjections } from "@/app/hooks";
import type { PlayerRow } from "@/lib/types";
import { DASH, int, isUnavailable, pts } from "@/lib/format";
import { useTitle } from "@/lib/useTitle";
import { Badge } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { DataTable, type Column } from "@/components/ui/DataTable";
import { SearchInput, Select, Switch, ToggleChip } from "@/components/ui/Form";
import { ErrorState, TableSkeleton } from "@/components/ui/States";
import { PageHeader } from "@/components/ui/PageHeader";
import { InjuryTag, PlayerCell, PositionChip, RangeBar } from "@/components/player";
import { EM, INJURY_WORDS, p1, useMedia } from "@/lib/nba";
import { DataStatus, InjuryChip, InjuryNews, NbaError, TapSwitch, injuryInfoOf } from "@/components/nba";

const n1 = (v: number | null) => (v === null ? DASH : v.toFixed(1));

/** One-line projected stat line for the mixed-position view. */
function statLine(p: PlayerRow): string {
  switch (p.position) {
    case "QB": return `${int(p.pass_yds)} pass yds · ${n1(p.pass_td)} TD · ${int(p.rush_yds)} rush yds`;
    case "RB": return `${int(p.rush_yds)} rush yds · ${n1(p.rec)} rec · ${int(p.rec_yds)} rec yds`;
    case "WR":
    case "TE": return `${n1(p.targets)} tgt · ${n1(p.rec)} rec · ${int(p.rec_yds)} yds`;
    case "K": return `${n1(p.fg_made)} FG · ${n1(p.pat_made)} XP`;
    case "DST": return `${n1(p.dst_sacks)} sacks · ${n1(p.dst_int)} INT · ${n1(p.points_allowed)} PA`;
    default: return "";
  }
}

type Stat = { id: string; header: string; title: string; get: (p: PlayerRow) => number | null; fmt?: (v: number | null) => string };
const S = (id: string, header: string, title: string, get: (p: PlayerRow) => number | null, fmt: (v: number | null) => string = n1): Stat => ({ id, header, title, get, fmt });

const STATS: Record<string, Stat[]> = {
  QB: [S("pass_att", "Att", "Pass attempts", (p) => p.pass_att), S("pass_yds", "Yds", "Passing yards", (p) => p.pass_yds, int),
    S("pass_td", "TD", "Passing TDs", (p) => p.pass_td), S("pass_int", "INT", "Interceptions", (p) => p.pass_int),
    S("rush_att", "Car", "Rush attempts", (p) => p.rush_att), S("rush_yds", "Rush Yds", "Rushing yards", (p) => p.rush_yds, int), S("rush_td", "Rush TD", "Rushing TDs", (p) => p.rush_td)],
  RB: [S("rush_att", "Car", "Rush attempts", (p) => p.rush_att), S("rush_yds", "Rush Yds", "Rushing yards", (p) => p.rush_yds, int),
    S("rush_td", "Rush TD", "Rushing TDs", (p) => p.rush_td), S("targets", "Tgt", "Targets", (p) => p.targets),
    S("rec", "Rec", "Receptions", (p) => p.rec), S("rec_yds", "Rec Yds", "Receiving yards", (p) => p.rec_yds, int), S("rec_td", "Rec TD", "Receiving TDs", (p) => p.rec_td)],
  WR: [S("targets", "Tgt", "Targets", (p) => p.targets), S("rec", "Rec", "Receptions", (p) => p.rec),
    S("rec_yds", "Rec Yds", "Receiving yards", (p) => p.rec_yds, int), S("rec_td", "Rec TD", "Receiving TDs", (p) => p.rec_td),
    S("tshare", "Tgt %", "Target share", (p) => (p.tshare === null ? null : p.tshare * 100), (v) => (v === null ? DASH : `${v.toFixed(0)}%`)),
    S("rush_yds", "Rush Yds", "Rushing yards", (p) => p.rush_yds, int)],
  K: [S("fg_made", "FG", "Field goals made", (p) => p.fg_made), S("pat_made", "XP", "Extra points made", (p) => p.pat_made)],
  DST: [S("dst_sacks", "Sacks", "Sacks", (p) => p.dst_sacks), S("dst_int", "INT", "Interceptions", (p) => p.dst_int),
    S("dst_fum_rec", "FR", "Fumble recoveries", (p) => p.dst_fum_rec), S("points_allowed", "PA", "Points allowed", (p) => p.points_allowed)],
};
STATS.TE = STATS.WR;

/** Phone layout for basketball: one card per player instead of a table that scrolls sideways. */
type PhoneSort = "proj" | "games" | "plays" | "name";
function PlayerCards({ rows, max }: { rows: PlayerRow[]; max: number }) {
  const { sportHref, sport } = useApp();
  const nba = sport.id === "nba";
  const [sort, setSort] = useState<PhoneSort>("proj");
  const [shown, setShown] = useState(40);
  const sorted = useMemo(() => {
    const key: Record<PhoneSort, (p: PlayerRow) => number | string> = {
      proj: (p) => -p.proj, games: (p) => -(p.games ?? 0), plays: (p) => -(p.p_play ?? 0), name: (p) => p.name,
    };
    const k = key[sort];
    return [...rows].sort((a, b) => { const x = k(a), y = k(b); return typeof x === "string" ? x.localeCompare(y as string) : (x as number) - (y as number); });
  }, [rows, sort]);
  return (
    <div>
      <div className="mb-2 flex items-center gap-2 text-[13px]">
        <span className="text-muted">Sort by</span>
        <Select label="Sort players by" value={sort} onChange={(e) => setSort(e.target.value as PhoneSort)} className="w-[170px]">
          <option value="proj">Projection</option>
          <option value="games">Games left</option>
          <option value="plays">Chance he plays</option>
          <option value="name">Name</option>
        </Select>
      </div>
      {sorted.length === 0 && <p className="rounded-xl border border-line bg-surface px-4 py-8 text-center text-[13px] text-muted">No players match these filters.</p>}
      <ul className="space-y-2" aria-label="Player projections">
        {sorted.slice(0, shown).map((p) => (
          <li key={p.player_id}>
            <Link to={sportHref(`players/${encodeURIComponent(p.player_id)}`)} className="block-link block rounded-xl border border-line bg-surface p-3 shadow-card hover:bg-surface-2">
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                    <PositionChip position={p.position} />
                    <span className="text-[15px] font-semibold">{p.name}</span>
                    {nba ? <InjuryChip info={injuryInfoOf(p)} legacy={p.injury} /> : <InjuryTag status={p.injury} />}
                  </div>
                  <div className="mt-1 text-[12px] text-muted">{p.team ?? "Free agent"}{p.opp ? ` · ${p.opp === "BYE" ? "off" : `vs ${p.opp}`}` : ""}</div>
                </div>
                <div className="text-right">
                  <div className="num text-xl font-bold leading-tight">{p1(p.proj)}</div>
                  <div className="text-[11px] text-muted">per game</div>
                </div>
              </div>
              {nba && <InjuryNews info={injuryInfoOf(p)} className="mt-1.5" />}
              <RangeBar className="mt-2" p10={p.p10} p90={p.p90} proj={p.proj} actual={p.actual} max={max} position={p.position} />
              <div className="num mt-1 flex flex-wrap gap-x-4 text-[12px] text-muted">
                <span>Games left {p.games ?? EM}</span>
                <span>Chance he plays {p.p_play === null ? EM : `${Math.round(p.p_play * 100)}%`}</span>
              </div>
            </Link>
          </li>
        ))}
      </ul>
      {shown < sorted.length && (
        <div className="mt-3 text-center"><Button onClick={() => setShown((n) => n + 40)}>Show 40 more ({sorted.length - shown} left)</Button></div>
      )}
    </div>
  );
}

export default function Projections() {
  useTitle("Projections");
  const { sport, sportHref, scoringLabel, week, season } = useApp();
  const navigate = useNavigate();
  const q = useProjections();
  const [positions, setPositions] = useState<string[]>(sport.lineup_positions);
  const [team, setTeam] = useState("");
  const [search, setSearch] = useState("");
  const [showOut, setShowOut] = useState(false);
  const nba = sport.id === "nba";
  const phone = useMedia("(max-width: 767px)") && nba;

  const all = q.data?.players ?? [];
  const teams = useMemo(() => [...new Set(all.map((p) => p.team).filter((t): t is string => !!t))].sort(), [all]);
  const rows = useMemo(() => {
    const s = search.trim().toLowerCase();
    return all.filter(
      (p) =>
        positions.includes(p.position) &&
        (!team || p.team === team) &&
        (showOut || !isUnavailable(p.injury)) &&
        (!s || p.name.toLowerCase().includes(s) || (p.team ?? "").toLowerCase() === s),
    );
  }, [all, positions, team, search, showOut]);

  const single = positions.length === 1 ? positions[0] : null;
  const hasActual = rows.some((r) => r.actual !== null);
  const blended = rows.some((r) => r.expert_rank != null);
  const max = useMemo(() => Math.max(10, ...rows.map((r) => r.p90)) * 1.04, [rows]);

  const columns = useMemo(() => {
    const cols: Column<PlayerRow>[] = [
      {
        id: "player", header: "Player", sticky: true, width: 230, sort: (p) => p.name,
        cell: (p) => (
          <PlayerCell
            id={p.player_id} name={p.name} headshot={p.headshot} position={p.position} team={p.team} opp={p.opp} injury={nba ? (injuryInfoOf(p)?.status_label ?? (p.injury ? INJURY_WORDS[p.injury] ?? p.injury : p.injury)) : p.injury}
            sub={
              <>
                <span>{p.team ?? "FA"}</span>
                <span className="text-subtle">{p.opp ? (p.opp === "BYE" ? "BYE" : `vs ${p.opp}`) : ""}</span>
                {p.low_data && (
                  <span title="Limited history: this projection leans on position-level priors" className="inline-flex items-center gap-0.5 text-warn">
                    <Info className="size-3" aria-hidden />low data
                  </span>
                )}
              </>
            }
          />
        ),
      },
    ];
    if (!single) cols.push({ id: "pos", header: "Pos", width: 64, sort: (p) => p.position, cell: (p) => <PositionChip position={p.position} /> });
    cols.push(
      { id: "proj", header: "Proj", title: blended ? "Our model blended 50/50 with the FantasyPros weekly consensus (D/ST: our model only)" : undefined, width: 76, align: "right", descFirst: true, sort: (p) => p.proj, cell: (p) => <span className="num text-[15px] font-bold">{pts(p.proj)}</span> },
      {
        id: "range", header: nba ? "Likely range" : "P10 – P90", title: nba ? "Most games land inside the bar. The tick is the projection." : "80% range of outcomes. Marker = projection", width: 190, descFirst: true, sort: (p) => p.p90,
        cell: (p) => <RangeBar p10={p.p10} p90={p.p90} proj={p.proj} actual={p.actual} max={max} position={p.position} labels />,
      },
    );
    if (blended) {
      cols.push(
        {
          id: "model", header: "Model", title: "Our model's own projection, before blending with the experts", width: 70, align: "right", descFirst: true,
          sort: (p) => p.model_proj ?? null, cell: (p) => <span className="num text-muted">{p.model_proj == null ? DASH : pts(p.model_proj)}</span>,
        },
        {
          id: "experts", header: "Experts", title: "FantasyPros weekly consensus position rank", width: 72, align: "right",
          sort: (p) => p.expert_rank ?? null, cell: (p) => <span className="num text-muted">{p.expert_rank == null ? DASH : `${p.position}${Math.round(p.expert_rank)}`}</span>,
        },
      );
    }
    if (hasActual) {
      cols.push({
        id: "actual", header: "Actual", title: "Final fantasy points (game complete)", width: 78, align: "right", descFirst: true, sort: (p) => p.actual,
        cell: (p) => p.actual === null ? <span className="text-subtle">{DASH}</span> : (
          <span className={`num font-bold ${p.actual >= p.proj ? "text-good" : "text-bad"}`}>{pts(p.actual)}</span>
        ),
      });
    }
    if (nba) {
      // Basketball: one game scores per slot, so "Proj" is one game's mean and these say how many chances he has.
      cols.push(
        { id: "games", header: "Games", title: "Games left this week", width: 66, align: "right", descFirst: true, sort: (p) => p.games ?? null, cell: (p) => <span className="num text-muted">{int(p.games)}</span> },
        { id: "min", header: "Min", title: "Projected minutes", width: 60, align: "right", descFirst: true, sort: (p) => p.min ?? null, cell: (p) => <span className="num text-muted">{n1(p.min ?? null)}</span> },
        { id: "evlock", header: "Slot value", title: "Points a starting slot he holds is worth this week, if you lock his scores wisely", width: 90, align: "right", descFirst: true, sort: (p) => p.ev_lock ?? null, cell: (p) => <span className="num text-muted">{n1(p.ev_lock ?? null)}</span> },
        { id: "pplay", header: "Plays", title: "Chance he plays", width: 64, align: "right", descFirst: true, sort: (p) => p.p_play, cell: (p) => <span className="num text-muted">{p.p_play === null ? DASH : `${Math.round(p.p_play * 100)}%`}</span> },
      );
    } else if (single) {
      for (const s of STATS[single] ?? []) {
        cols.push({ id: s.id, header: s.header, title: s.title, width: 74, align: "right", descFirst: true, sort: s.get, cell: (p) => <span className="num text-muted">{(s.fmt ?? n1)(s.get(p))}</span> });
      }
    } else {
      cols.push({ id: "line", header: "Projected line", width: 250, cell: (p) => <span className="num text-[12px] text-muted">{statLine(p)}</span> });
    }
    if (!nba) cols.push({ id: "implied", header: "Team pts", title: "Team implied points (Vegas)", width: 82, align: "right", descFirst: true, sort: (p) => p.team_implied, cell: (p) => <span className="num text-muted">{n1(p.team_implied)}</span> });
    return cols;
  }, [single, hasActual, blended, max, nba]);

  const toggle = (pos: string) =>
    setPositions((cur) => (cur.includes(pos) ? (cur.length === 1 ? cur : cur.filter((p) => p !== pos)) : [...cur, pos]));

  return (
    <div className="fade-in">
      <PageHeader
        icon={<Table2 className="size-5" aria-hidden />}
        title="Projections"
        description={nba
          ? "Projected points for one game, with a likely range, for every player with a game left. A starting slot scores one game per week. Tap a player for the breakdown."
          : "Mean projection with a P10–P90 outcome range for every player. Click a row for the full breakdown."}
        meta={<><Badge tone="accent">{scoringLabel}</Badge><Badge>{season} &middot; Week {week}</Badge></>}
      />

      <div className="mb-3 flex flex-wrap items-center gap-2">
        <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Filter by position">
          {sport.positions.map((pos) => (
            <ToggleChip key={pos} active={positions.includes(pos)} color={nba ? `color-mix(in srgb, ${sport.position_colors[pos]} 38%, var(--fg))` : sport.position_colors[pos]} onClick={() => toggle(pos)}>{pos}</ToggleChip>
          ))}
          <Button variant="ghost" size="sm" onClick={() => setPositions(sport.positions)}>All</Button>
        </div>
        <div className="flex w-full flex-wrap items-center gap-2 sm:ml-auto sm:w-auto">
          <SearchInput label="Search players" placeholder="Search players" value={search} onChange={(e) => setSearch(e.target.value)} className="w-full min-w-0 sm:w-56" />
          <Select label="Filter by team" value={team} onChange={(e) => setTeam(e.target.value)} className="w-[110px]">
            <option value="">All teams</option>
            {teams.map((t) => <option key={t} value={t}>{t}</option>)}
          </Select>
          {nba ? <TapSwitch checked={showOut} onChange={setShowOut} label="Show out / IR / bye" /> : <Switch checked={showOut} onChange={setShowOut} label="Show out / IR / bye" />}
        </div>
      </div>

      {q.isLoading && <TableSkeleton rows={12} />}
      {q.isError && (!nba ? <ErrorState error={q.error} onRetry={() => q.refetch()} /> : !q.data && <NbaError title="Couldn't load projections" error={q.error} onRetry={() => void q.refetch()} />)}
      {nba && q.data && <DataStatus q={q} />}
      {q.data && (
        <>
          <div className="mb-2 text-[12px] text-muted" aria-live="polite">
            <span className="num font-semibold text-fg">{rows.length}</span> of {all.length} players
            {q.isFetching && <span className="ml-2 text-accent">updating&hellip;</span>}
          </div>
          {phone ? <PlayerCards rows={rows} max={max} /> : (
          <DataTable
            rows={rows}
            columns={columns}
            rowKey={(p) => p.player_id}
            defaultSort={{ id: "proj", dir: "desc" }}
            onRowClick={(p) => navigate(sportHref(`players/${encodeURIComponent(p.player_id)}`))}
            rowHeight={56}
            maxHeight="max(440px, calc(100vh - 300px))"
            caption="Player projections"
            empty="No players match these filters."
          />)}
        </>
      )}
    </div>
  );
}
