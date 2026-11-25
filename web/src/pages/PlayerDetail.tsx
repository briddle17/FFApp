import { useMedia } from "@/lib/nba";
import { InjuryChip as NbaInjuryChip, InjuryFreshness, InjuryNews, NbaError, injuryInfoOf } from "@/components/nba";
import type { NbaInjuryMeta } from "@/lib/types";
import { useMemo, type ReactNode } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { ArrowLeft, Calculator, Gauge, History, Layers, Percent, Swords, Target, Trophy } from "lucide-react";
import { useApp } from "@/app/context";
import { usePlayer, usePlayerHistory } from "@/app/hooks";
import type { Breakdown, GameLogRow, NbaPlayerExtra, PlayerRow } from "@/lib/types";
import { DASH, dec2, int, pct, pts, range, signed, when } from "@/lib/format";
import { useTitle } from "@/lib/useTitle";
import { Badge, Card, SectionTitle, Skeleton } from "@/components/ui/Card";
import { DataTable, type Column } from "@/components/ui/DataTable";
import { ErrorState } from "@/components/ui/States";
import { GameLogChart } from "@/components/charts";
import { InjuryTag, PlayerAvatar, PositionChip, RangeBar } from "@/components/player";
import { InjuryChip, InjuryPanel } from "@/components/injury";
import { statusKey } from "@/lib/injury";
import { StatTile } from "@/components/stats";

interface Step {
  title: string;
  icon: ReactNode;
  text: ReactNode;
  tiles: { label: string; value: string }[];
}

const b = (s: ReactNode) => <strong className="font-semibold text-fg">{s}</strong>;
const n1 = (v: number | null | undefined) => (v === null || v === undefined ? DASH : v.toFixed(1));

/** Build the plain-language "why this number" chain from the API's breakdown + player row. */
function buildSteps(p: PlayerRow, bd: Breakdown, scoring: string): Step[] {
  const ic = "size-4";
  const team = p.team ?? "The team";
  const steps: Step[] = [];

  if (p.position === "DST") {
    steps.push({
      title: "Game environment", icon: <Trophy className={ic} aria-hidden />,
      text: <>{b(team)} defends against {b(p.opp ?? "its opponent")}. The opponent's expected scoring (from Vegas lines) sets how many points the defense is likely to allow and how many drives it faces.</>,
      tiles: [{ label: "Game total", value: n1(bd.team.game_total) }, { label: "Proj. points allowed", value: n1(p.points_allowed) }],
    });
    steps.push({
      title: "Defensive events", icon: <Target className={ic} aria-hidden />,
      text: <>Expected sacks, takeaways and fumble recoveries come from this defense's own rates, adjusted for how often the opponent gives the ball away.</>,
      tiles: [{ label: "Sacks", value: n1(p.dst_sacks) }, { label: "Interceptions", value: n1(p.dst_int) }, { label: "Fumble rec.", value: n1(p.dst_fum_rec) }],
    });
  } else if (p.position === "K") {
    steps.push({
      title: "Game environment", icon: <Trophy className={ic} aria-hidden />,
      text: <>{b(team)} is expected to score {b(n1(bd.team.implied))} points{p.opp ? <> against {b(p.opp)}</> : null} in a game with a {b(n1(bd.team.game_total))}-point total. More team points means more extra-point and field-goal chances.</>,
      tiles: [{ label: "Team implied pts", value: n1(bd.team.implied) }, { label: "Game total", value: n1(bd.team.game_total) }],
    });
    steps.push({
      title: "Kicking volume", icon: <Layers className={ic} aria-hidden />,
      text: <>The model translates implied points into expected scoring drives that end in kicks.</>,
      tiles: [{ label: "Field goals", value: n1(p.fg_made) }, { label: "Extra points", value: n1(p.pat_made) }],
    });
  } else {
    steps.push({
      title: "Game environment", icon: <Trophy className={ic} aria-hidden />,
      text: <>{b(team)} is expected to score {b(n1(bd.team.implied))} points{p.opp ? <> against {b(p.opp)}</> : null} in a game with a {b(n1(bd.team.game_total))}-point total. Higher-scoring games and favorites mean more plays and more touchdowns.</>,
      tiles: [{ label: "Team implied pts", value: n1(bd.team.implied) }, { label: "Game total", value: n1(bd.team.game_total) }],
    });

    const r = bd.role;
    const roleParts: ReactNode[] = [];
    const roleTiles: Step["tiles"] = [];
    if (p.position === "QB") {
      roleParts.push(<>takes {b(pct(r.pass_share))} of the team's dropbacks</>);
      roleTiles.push({ label: "Dropback share", value: pct(r.pass_share) });
      if ((r.carry_share ?? 0) > 0.02) { roleParts.push(<>and {b(pct(r.carry_share))} of its carries</>); roleTiles.push({ label: "Carry share", value: pct(r.carry_share) }); }
    } else {
      if ((r.carry_share ?? 0) > 0.03) { roleParts.push(<>gets {b(pct(r.carry_share))} of team carries</>); roleTiles.push({ label: "Carry share", value: pct(r.carry_share) }); }
      if ((r.target_share ?? 0) > 0.01) { roleParts.push(<>{roleParts.length ? "and " : ""}draws {b(pct(r.target_share))} of team targets</>); roleTiles.push({ label: "Target share", value: pct(r.target_share) }); }
    }
    if (r.p_play !== null && r.p_play < 1) roleTiles.push({ label: "Chance to play", value: pct(r.p_play) });
    steps.push({
      title: "Role & shares", icon: <Percent className={ic} aria-hidden />,
      text: roleParts.length
        ? <>Recent usage, blended with long-run history, says {b(p.name)} {roleParts.map((x, i) => <span key={i}>{i > 0 ? " " : ""}{x}</span>)}.{r.p_play !== null && r.p_play < 1 ? <> Availability is uncertain, which trims the projection.</> : null}</>
        : <>{b(p.name)} has a small share of the team's volume.</>,
      tiles: roleTiles,
    });

    const vol: Step["tiles"] = [];
    if (p.position === "QB") vol.push({ label: "Pass attempts", value: n1(bd.volume.pass_att) });
    if ((bd.volume.rush_att ?? 0) > 0.3) vol.push({ label: "Rush attempts", value: n1(bd.volume.rush_att) });
    if ((bd.volume.targets ?? 0) > 0.1) vol.push({ label: "Targets", value: n1(bd.volume.targets) });
    steps.push({
      title: "Expected volume", icon: <Layers className={ic} aria-hidden />,
      text: <>Team play volume (shaped by the spread and total) multiplied by {b(p.name)}'s share gives the expected opportunities below.</>,
      tiles: vol,
    });

    const e = bd.efficiency;
    const eff: Step["tiles"] = [];
    if (p.position === "QB") {
      eff.push({ label: "Yds / attempt", value: dec2(e.yards_per_attempt) }, { label: "TD rate", value: pct(e.pass_td_rate, 1) });
    }
    if ((bd.volume.rush_att ?? 0) > 3 || p.position === "RB") eff.push({ label: "Yds / carry", value: dec2(e.yards_per_carry) });
    if ((bd.volume.targets ?? 0) > 0.5) eff.push({ label: "Catch rate", value: pct(e.catch_rate) }, { label: "Yds / target", value: dec2(e.yards_per_target) }, { label: "TD / target", value: pct(e.rec_td_per_target, 1) });
    steps.push({
      title: "Efficiency", icon: <Gauge className={ic} aria-hidden />,
      text: <>Per-opportunity rates are pulled hard toward the position average so a few big plays don't dominate. Touchdown and yardage rates also scale with the team's implied total.</>,
      tiles: eff,
    });
  }

  steps.push({
    title: "Fantasy points", icon: <Calculator className={ic} aria-hidden />,
    text: <>Applying <strong className="font-semibold text-fg">{scoring}</strong> scoring to that stat line gives {p.expert_rank != null && p.model_proj != null
      ? <>our model&apos;s {b(pts(p.model_proj))} points. Blended 50/50 with the FantasyPros consensus ({p.position}{Math.round(p.expert_rank)} this week), which has beaten either alone in past seasons, the projection is {b(pts(p.proj))}</>
      : <>a projection of {b(pts(p.proj))} points</>}. The likely range is {b(range(p.p10, p.p90))}; the median outcome is {b(pts(p.p50))} because fantasy scores skew toward busts with a long upside.</>,
    tiles: [{ label: "Low end", value: pts(p.p10) }, { label: "Typical", value: pts(p.p50) }, { label: "Projection", value: pts(p.proj) }, { label: "High end", value: pts(p.p90) }],
  });
  return steps;
}

function WhyThisNumber({ steps }: { steps: Step[] }) {
  return (
    <ol className="relative space-y-0">
      {steps.map((s, i) => (
        <li key={s.title} className="relative flex gap-3.5 pb-6 last:pb-0">
          {i < steps.length - 1 && <span className="absolute left-[15px] top-9 bottom-0 w-px bg-line-strong" aria-hidden />}
          <span className="z-[1] grid size-8 shrink-0 place-items-center rounded-full border border-line-strong bg-surface-2 text-accent">{s.icon}</span>
          <div className="min-w-0 flex-1 pt-0.5">
            <h3 className="text-sm font-semibold"><span className="mr-1.5 text-subtle">{i + 1}.</span>{s.title}</h3>
            <p className="mt-1 text-[13px] leading-relaxed text-muted">{s.text}</p>
            {s.tiles.length > 0 && (
              <div className="mt-2.5 flex flex-wrap gap-2">
                {s.tiles.map((t) => (
                  <div key={t.label} className="rounded-lg border border-line bg-surface-2 px-3 py-1.5">
                    <div className="text-[11px] text-subtle">{t.label}</div>
                    <div className="num text-[15px] font-bold">{t.value}</div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </li>
      ))}
    </ol>
  );
}

function StatLine({ p }: { p: PlayerRow }) {
  const rows: [string, string][] = [];
  const add = (label: string, v: number | null, fmt: (x: number | null) => string = n1, min = 0.05) => { if (v !== null && Math.abs(v) >= min) rows.push([label, fmt(v)]); };
  if (p.position === "QB") { add("Pass attempts", p.pass_att); add("Completions", p.pass_cmp); add("Pass yards", p.pass_yds, int); add("Pass TD", p.pass_td, (v) => dec2(v)); add("Interceptions", p.pass_int, dec2); }
  add("Rush attempts", p.rush_att); add("Rush yards", p.rush_yds, int); add("Rush TD", p.rush_td, dec2);
  add("Targets", p.targets); add("Receptions", p.rec); add("Receiving yards", p.rec_yds, int); add("Receiving TD", p.rec_td, dec2);
  add("Field goals", p.fg_made, n1); add("Extra points", p.pat_made, n1);
  if (p.position === "DST") { add("Sacks", p.dst_sacks); add("Interceptions", p.dst_int, dec2); add("Fumble recoveries", p.dst_fum_rec, dec2); add("Points allowed", p.points_allowed); }
  return (
    <dl className="divide-y divide-line">
      {rows.map(([k, v]) => (
        <div key={k} className="flex items-center justify-between py-2 text-[13px]">
          <dt className="text-muted">{k}</dt><dd className="num font-semibold">{v}</dd>
        </div>
      ))}
    </dl>
  );
}

const gameKey = (g: GameLogRow) => g.date ?? `${g.season}-${g.week}`;

/** Basketball: average box-score line over the logged games (all of them, usually the last 15). */
function NbaStatLine({ log }: { log: GameLogRow[] }) {
  const played = log.filter((g) => (g.minutes ?? 0) > 0);
  if (!played.length) return <p className="py-6 text-center text-[13px] text-muted">No recent games on record.</p>;
  const avg = (f: (g: GameLogRow) => number | null | undefined) => played.reduce((s, g) => s + (f(g) ?? 0), 0) / played.length;
  const rows: [string, string][] = [
    ["Minutes", n1(avg((g) => g.minutes))], ["Points", n1(avg((g) => g.pts))], ["Rebounds", n1(avg((g) => g.reb))],
    ["Assists", n1(avg((g) => g.ast))], ["Steals", n1(avg((g) => g.stl))], ["Blocks", n1(avg((g) => g.blk))],
    ["Turnovers", n1(avg((g) => g.tov))], ["3-pointers", n1(avg((g) => g.tpm))],
  ];
  return (
    <>
      <dl className="divide-y divide-line">
        {rows.map(([k, v]) => (
          <div key={k} className="flex items-center justify-between py-2 text-[13px]">
            <dt className="text-muted">{k}</dt><dd className="num font-semibold">{v}</dd>
          </div>
        ))}
      </dl>
      <p className="mt-2 text-[12px] text-subtle">Per-game average over his last {played.length} games played.</p>
    </>
  );
}

/** Basketball: what the model expects in each game he has left this week. */
function NbaUpcoming({ p, nba }: { p: PlayerRow; nba: NbaPlayerExtra }) {
  const max = Math.max(10, ...nba.upcoming.map((g) => g.p90)) * 1.08;
  const tip = (iso: string) => new Date(`${iso.slice(0, 10)}T${iso.slice(11, 16) || "00:00"}:00Z`)
    .toLocaleString("en-US", { weekday: "short", hour: "numeric", minute: "2-digit", timeZone: "UTC" });
  return (
    <Card>
      <SectionTitle title="Games left this week" hint="A starting slot scores one game: the projection is the average over these, and a locked score replaces the rest." />
      {nba.upcoming.length === 0 ? <p className="py-4 text-[13px] text-muted">No games left.</p> : (
        <ul className="divide-y divide-line">
          {nba.upcoming.map((g) => (
            <li key={g.game_id} className="py-3">
              <div className="flex items-baseline justify-between gap-3">
                <span className="text-sm font-semibold">{tip(g.tipoff)} <span className="font-normal text-muted">{g.home ? "vs" : "@"} {g.opp}</span></span>
                <span className="num text-lg font-bold">{pts(g.mean)}</span>
              </div>
              <RangeBar className="mt-1" p10={g.p10} p90={g.p90} proj={g.mean} max={max} position={p.position} />
              <div className="num mt-1 flex flex-wrap gap-x-4 gap-y-0.5 text-[12px] text-muted">
                <span>Likely range {range(g.p10, g.p90)}</span>
                <span>{pct(g.p_play)} to play</span>
                <span title="Chance of each bonus game">Double-double {pct(g.events.dd)} &middot; triple-double {pct(g.events.td)} &middot; 40+ points {pct(g.events.p40)} &middot; 50+ points {pct(g.events.p50)}</span>
              </div>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

/** Phone layout for the basketball game log: one card per game instead of a table that scrolls sideways. */
function NbaGameCards({ log }: { log: GameLogRow[] }) {
  const f = (v: number | null | undefined) => (v == null ? "—" : String(Math.round(v)));
  return (
    <section aria-label="Game log">
      <h2 className="mb-2 text-[15px] font-semibold">Game log</h2>
      <ul className="space-y-2">
        {log.map((g) => (
          <li key={gameKey(g)} className="rounded-xl border border-line bg-surface p-3 shadow-card">
            <div className="flex items-baseline justify-between gap-3">
              <span className="text-sm font-semibold">{g.date ?? `${g.season} W${g.week}`} <span className="font-normal text-muted">{g.opp ? `vs ${g.opp}` : ""}</span></span>
              <span className="num text-lg font-bold">{pts(g.points)}<span className="ml-1 text-[11px] font-normal text-muted">fantasy pts</span></span>
            </div>
            <p className="num mt-1 text-[12px] text-muted">
              {f(g.minutes)} min &middot; {f(g.pts)} pts &middot; {f(g.reb)} reb &middot; {f(g.ast)} ast &middot; {f(g.stl)} stl &middot; {f(g.blk)} blk &middot; {f(g.tov)} turnovers &middot; {f(g.tpm)} threes
            </p>
          </li>
        ))}
      </ul>
    </section>
  );
}

function gameLogColumns(log: GameLogRow[]): Column<GameLogRow>[] {
  const any = (f: (g: GameLogRow) => number | null) => log.some((g) => (f(g) ?? 0) > 0);
  const num = (id: string, header: string, get: (g: GameLogRow) => number | null, w = 62): Column<GameLogRow> => ({
    id, header, width: w, align: "right", descFirst: true, sort: get, cell: (g) => <span className="num text-muted">{int(get(g))}</span>,
  });
  const cols: Column<GameLogRow>[] = [
    {
      id: "wk", header: "Game", width: 150, sticky: true, sort: (g) => (g.date ? Date.parse(g.date) : g.season * 100 + (g.week ?? 0)),
      cell: (g) => <span className="font-medium"><span className="num">{g.date ?? `${g.season} W${g.week}`}</span> <span className="text-muted">{g.opp ? `vs ${g.opp}` : ""}</span></span>,
    },
    { id: "pts", header: "Pts", width: 66, align: "right", descFirst: true, sort: (g) => g.points, cell: (g) => <span className="num font-bold">{pts(g.points)}</span> },
  ];
  if (log.some((g) => g.model_proj !== null && g.model_proj !== undefined)) {
    cols.push({
      id: "model", header: "Model", title: "Model's pre-game projection (half PPR)", width: 70, align: "right", sort: (g) => g.model_proj ?? null,
      cell: (g) => <span className="num text-muted">{pts(g.model_proj)}</span>,
    });
  }
  if (log.some((g) => g.minutes != null)) {
    cols.push(num("min", "Min", (g) => g.minutes ?? null, 56), num("bpts", "PTS", (g) => g.pts ?? null, 56), num("reb", "REB", (g) => g.reb ?? null, 56), num("ast", "AST", (g) => g.ast ?? null, 56),
      num("stl", "STL", (g) => g.stl ?? null, 56), num("blk", "BLK", (g) => g.blk ?? null, 56), num("tov", "TO", (g) => g.tov ?? null, 52), num("tpm", "3PM", (g) => g.tpm ?? null, 56));
  }
  if (any((g) => g.pass_att)) cols.push(num("pass_att", "Att", (g) => g.pass_att, 56), num("pass_yds", "Pass Yds", (g) => g.pass_yds, 80), num("pass_td", "TD", (g) => g.pass_td, 52), num("pass_int", "INT", (g) => g.pass_int, 52));
  if (any((g) => g.rush_att)) cols.push(num("rush_att", "Car", (g) => g.rush_att, 56), num("rush_yds", "Rush Yds", (g) => g.rush_yds, 80), num("rush_td", "TD", (g) => g.rush_td, 52));
  if (any((g) => g.targets)) cols.push(num("targets", "Tgt", (g) => g.targets, 56), num("rec", "Rec", (g) => g.rec, 56), num("rec_yds", "Rec Yds", (g) => g.rec_yds, 80), num("rec_td", "TD", (g) => g.rec_td, 52));
  return cols;
}

/** This week's projection each time it moved, newest first, linking to the explained feed. */
function ProjectionHistory({ id }: { id: string }) {
  const { sportHref } = useApp();
  const h = usePlayerHistory(id);
  const points = h.data?.points ?? [];
  if (points.length < 2) return null;
  const recent = points.map((x, i) => ({ ...x, delta: i ? x.proj - points[i - 1].proj : null })).reverse().slice(0, 6);
  return (
    <Card className="mb-4">
      <SectionTitle
        title={<span className="inline-flex items-center gap-2"><History className="size-4 text-muted" aria-hidden />This week's projection</span>}
        hint="Each time it moved"
        actions={<Link to={sportHref("changes", { players: "all", since: "week" })} className="text-[13px] font-medium text-accent hover:underline">Why it moved</Link>}
      />
      <ol className="flex flex-wrap gap-2">
        {recent.map((x) => (
          <li key={x.ts} className="rounded-lg border border-line bg-surface-2 px-3 py-2 text-[12px]">
            <div className="text-muted">{when(x.ts)}</div>
            <div className="num text-[15px] font-bold">
              {pts(x.proj)}
              {x.delta !== null && <span className={x.delta > 0 ? "ml-1.5 text-[12px] text-good" : "ml-1.5 text-[12px] text-bad"}>{signed(x.delta)}</span>}
            </div>
            {x.injury && <div className="text-warn">{x.injury}</div>}
          </li>
        ))}
      </ol>
    </Card>
  );
}

export default function PlayerDetail() {
  const { id } = useParams();
  const { sportHref, scoringLabel, week, season, sport } = useApp();
  const navigate = useNavigate();
  const q = usePlayer(id);
  const p = q.data?.player;
  useTitle(p?.name ?? "Player");

  const isNba = sport.id === "nba";
  const phone = useMedia("(max-width: 767px)");
  const steps = useMemo(() => (q.data && !isNba ? buildSteps(q.data.player, q.data.breakdown, scoringLabel) : []), [q.data, scoringLabel, isNba]);
  const log = q.data?.game_log ?? [];
  const logCols = useMemo(() => gameLogColumns(log), [log]);

  const back = (
    <Link to={sportHref("projections")} className="mb-4 inline-flex items-center gap-1.5 text-[13px] text-muted hover:text-fg">
      <ArrowLeft className="size-4" aria-hidden />Projections
    </Link>
  );

  if (q.isLoading) {
    return (
      <div>{back}<div className="space-y-4"><Skeleton className="h-40" /><Skeleton className="h-72" /></div></div>
    );
  }
  if ((q.isError && !q.data) || !p || !q.data) {
    return (
      <div>
        {back}
        {isNba ? <NbaError title="Player unavailable" error={q.error ?? new Error("not found")} onRetry={() => void q.refetch()} /> : (
        <ErrorState
          title="Player unavailable"
          error={q.error}
          onRetry={() => navigate(sportHref("projections"))}
        />)}
        <p className="mt-3 text-center text-[13px] text-muted">The player may not be projected for week {week} of {season} under this scoring source.</p>
      </div>
    );
  }

  const hasProjLog = log.some((g) => g.model_proj !== null && g.model_proj !== undefined);
  const max = Math.max(10, p.p90) * 1.08;

  return (
    <div className="fade-in">
      {back}
      <Card className="mb-4 overflow-hidden" padded={false}>
        <div className="h-1.5 w-full" style={{ background: sport.position_colors[p.position] }} />
        <div className="grid gap-5 p-4 sm:p-6 lg:grid-cols-[1fr_minmax(300px,420px)] lg:items-center">
          <div className="flex min-w-0 items-center gap-4">
            <PlayerAvatar name={p.name} src={p.headshot} position={p.position} size={84} />
            <div className="min-w-0">
              <h1 className="break-words text-2xl leading-tight font-bold tracking-tight sm:text-3xl">{p.name}</h1>
              <div className="mt-2 flex flex-wrap items-center gap-2 text-sm text-muted">
                <PositionChip position={p.position} />
                {p.team && <Badge>{p.team}</Badge>}
                {p.opp && <span className="inline-flex items-center gap-1"><Swords className="size-3.5" aria-hidden />{p.opp === "BYE" ? "Bye week" : `vs ${p.opp}`}</span>}
                {isNba ? <NbaInjuryChip info={injuryInfoOf(p)} legacy={p.injury} />
                  : p.injury_info && statusKey(p.injury_info) ? <InjuryChip info={p.injury_info} /> : <InjuryTag status={p.injury} />}
                {p.low_data && <Badge tone="warn" title="Limited history for this player">Low data</Badge>}
              </div>
              {isNba && <InjuryNews info={injuryInfoOf(p)} className="mt-2" />}
              {isNba && injuryInfoOf(p)?.reason && <p className="mt-1 text-[12px] text-muted">{injuryInfoOf(p)!.reason}</p>}
              {isNba && <div className="mt-2 text-[12px] text-subtle"><InjuryFreshness meta={q.data as NbaInjuryMeta} /></div>}
              <div className="mt-2 text-[12px] text-subtle">{season} &middot; Week {week} &middot; {scoringLabel}</div>
            </div>
          </div>
          <div className="rounded-xl border border-line bg-surface-2 p-4">
            <div className="flex items-end justify-between gap-3">
              <div>
                <div className="text-[11px] font-semibold uppercase tracking-wide text-muted">Projected points</div>
                <div className="num text-5xl font-bold leading-none tracking-tight">{pts(p.proj)}</div>
                {p.expert_rank != null && p.model_proj != null && (
                  <div className="num mt-2 text-[12px] text-muted" title="The projection blends our model 50/50 with the FantasyPros weekly consensus">
                    Our model {pts(p.model_proj)} &middot; Experts {p.position}{Math.round(p.expert_rank)}
                  </div>
                )}
              </div>
              {p.actual !== null && (
                <div className="text-right">
                  <div className="text-[11px] font-semibold uppercase tracking-wide text-accent">Final</div>
                  <div className="num text-3xl font-bold leading-none text-accent">{pts(p.actual)}</div>
                </div>
              )}
            </div>
            <RangeBar className="mt-4" p10={p.p10} p90={p.p90} proj={p.proj} actual={p.actual} max={max} position={p.position} />
            <div className="num mt-1 flex justify-between text-[12px] text-muted"><span>{isNba ? "Bad game" : "Low end"} {pts(p.p10)}</span><span>{isNba ? "Great game" : "High end"} {pts(p.p90)}</span></div>
          </div>
        </div>
      </Card>

      {!isNba && p.injury_info && <InjuryPanel info={p.injury_info} updatedAt={q.data.injury_updated_at} className="mb-4" />}

      <div className="mb-4 grid grid-cols-2 gap-3 md:grid-cols-4">
        <StatTile label={isNba ? "Bad game" : "Low end"} value={pts(p.p10)} sub={isNba ? "1 game in 10 is worse" : "1 game in 10 scores less"} />
        <StatTile label={isNba ? "Typical game" : "Typical"} value={pts(p.p50)} sub="half his games score more" />
        <StatTile label={isNba ? "Great game" : "High end"} value={pts(p.p90)} sub={isNba ? "1 game in 10 is better" : "1 game in 10 scores more"} />
        <StatTile label="Chance to play" value={pct(p.p_play ?? (p.position === "DST" ? 1 : null))} sub={p.injury ? p.injury : "healthy"} tone={p.p_play !== null && p.p_play < 0.8 ? "bad" : undefined} />
      </div>

      {id && <ProjectionHistory id={id} />}

      <div className="mb-4 grid gap-4 lg:grid-cols-[minmax(0,1.5fr)_minmax(0,1fr)]">
        {isNba && q.data.nba ? <NbaUpcoming p={p} nba={q.data.nba} /> : (
          <Card>
            <SectionTitle title="Why this number" hint="From the game environment down to fantasy points" />
            <WhyThisNumber steps={steps} />
          </Card>
        )}
        <Card className="self-start">
          <SectionTitle title={isNba ? "Recent averages" : "Projected stat line"} hint={isNba ? "Box-score line, per game" : "Expected value, not a single scenario"} />
          {isNba ? <NbaStatLine log={log} /> : <StatLine p={p} />}
        </Card>
      </div>

      <Card className="mb-4">
        <SectionTitle
          title="Recent games"
          hint={hasProjLog ? "Actual fantasy points (bars) vs the model's pre-game projection (line)" : "Actual fantasy points by game"}
          actions={log.length > 0 ? <span className="num text-[12px] text-muted">last {log.length} games &middot; {scoringLabel}</span> : undefined}
        />
        {log.length > 0 ? <GameLogChart log={log} /> : (
          <p className="py-8 text-center text-[13px] text-muted">{p.position === "DST" ? "Game logs aren't tracked for team defenses." : "No recent games on record for this player."}</p>
        )}
      </Card>

      {log.length > 0 && (isNba && phone ? <NbaGameCards log={[...log].reverse()} /> : (
        <DataTable rows={[...log].reverse()} columns={logCols} rowKey={gameKey} rowHeight={44} dense caption="Game log" />
      ))}
    </div>
  );
}
