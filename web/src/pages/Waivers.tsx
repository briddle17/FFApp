import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { StreamPlanner } from "@/components/StreamPlanner";
import { AlertTriangle, Clock, Coins, Flame, Link2, UserMinus, UserPlus, X } from "lucide-react";
import { useApp } from "@/app/context";
import { useLeagueChoice, useWaivers } from "@/app/hooks";
import type { FaabAdvice, FaabPlayerAdvice, WaiverPlayer, WaiverRosterRow, WaiversResponse } from "@/lib/types";
import { DASH, int, pct, plural, pts, signed } from "@/lib/format";
import { useTitle } from "@/lib/useTitle";
import { cn } from "@/lib/cn";
import { Badge, Card, SectionTitle } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { DataTable, type Column } from "@/components/ui/DataTable";
import { SearchInput, Segmented, Select, Switch, ToggleChip } from "@/components/ui/Form";
import { CardSkeleton, EmptyState, ErrorState } from "@/components/ui/States";
import { PageHeader } from "@/components/ui/PageHeader";
import { SlotBadge } from "@/components/LineupTable";
import { PlayerCell, PositionChip } from "@/components/player";
import { StatTile } from "@/components/stats";

const GAIN_EPS = 0.05; // below this a "gain" is rounding noise

function GainCell({ value }: { value: number }) {
  if (Math.abs(value) < GAIN_EPS) return <span className="text-subtle">0.0</span>;
  return <span className={cn("num font-bold", value > 0 ? "text-good" : "text-bad")}>{signed(value)}</span>;
}

/** Where the player would fit in your lineup that week. */
function RoleCell({ w }: { w: WaiverPlayer["weeks"][string] | undefined }) {
  if (!w) return <span className="text-subtle">{DASH}</span>;
  if (w.opp === null) return <span className="text-[12px] text-subtle">Bye</span>;
  if (w.locked) return <span className="text-[12px] text-subtle">Game played</span>;
  if (!w.slot) return <span className="text-[12px] text-subtle">Bench</span>;
  return (
    <div className="flex min-w-0 items-center gap-1.5">
      <SlotBadge slot={w.slot} />
      <span className="truncate text-[12px] text-muted">
        {w.bumps === "empty slot" ? <span className="font-semibold text-good">fills empty slot</span> : <>over <span className="font-medium text-fg">{w.bumps}</span></>}
      </span>
    </div>
  );
}

function clearsIn(ms: number | null): string {
  if (!ms) return "";
  const h = Math.max(0, (ms - Date.now()) / 3_600_000);
  return h < 24 ? `clears in ${Math.ceil(h)}h` : `clears in ${Math.round(h / 24)}d`;
}

export default function Waivers() {
  useTitle("Waiver Wire");
  const { leagues, sport, season, week, color } = useApp();
  const [params, setParams] = useSearchParams();
  const league = useLeagueChoice(params.get("lg"));
  const teamParam = params.get("team");
  const drop = params.get("drop") ?? "auto";
  const view: "players" | "streamers" = params.get("view") === "streamers" ? "streamers" : "players";
  const q = useWaivers(league?.key, teamParam, drop);
  const d = q.data;
  const set = (k: string, v: string | null) =>
    setParams((p) => {
      const n = new URLSearchParams(p);
      if (v === null) n.delete(k); else n.set(k, v);
      if (k === "lg") { n.delete("team"); n.delete("drop"); }
      if (k === "team") n.delete("drop");
      return n;
    }, { replace: true });

  const [positions, setPositions] = useState<string[]>([]);
  const [search, setSearch] = useState("");
  const [startersOnly, setStartersOnly] = useState(false);
  const [hideWaivers, setHideWaivers] = useState(false);
  const [bidFor, setBidFor] = useState<string | null>(null);
  const [showFlat, setShowFlat] = useState(false);

  const posOptions = useMemo(() => {
    const have = new Set(d?.players.map((p) => p.position) ?? []);
    return sport.positions.filter((p) => have.has(p));
  }, [d, sport.positions]);

  const rows = useMemo(() => {
    if (!d) return [];
    const s = search.trim().toLowerCase();
    return d.players.filter((p) =>
      (positions.length === 0 || positions.includes(p.position)) &&
      (!s || p.name.toLowerCase().includes(s) || (p.team ?? "").toLowerCase().includes(s)) &&
      (!startersOnly || Object.values(p.weeks).some((w) => w.slot)) &&
      (!hideWaivers || p.status !== "waivers"),
    );
  }, [d, positions, search, startersOnly, hideWaivers]);
  // Most free agents would not change your lineup (gain 0.0): fold them away unless you search or ask, so the useful rows lead.
  const flatCount = rows.filter((p) => Math.abs(p.gain) < GAIN_EPS).length;
  const shownRows = showFlat || search.trim() || flatCount === rows.length ? rows : rows.filter((p) => Math.abs(p.gain) >= GAIN_EPS);

  const columns = useMemo<Column<WaiverPlayer>[]>(() => {
    if (!d) return [];
    const cols: Column<WaiverPlayer>[] = [
      {
        id: "player", header: "Player", width: 220, sticky: true, sort: (r) => r.name,
        cell: (r) => (
          <PlayerCell
            id={r.player_id} name={r.name} headshot={r.headshot}
            position={r.position} team={r.team} injury={r.injury} size={32}
            sub={r.status === "waivers" ? <span className="inline-flex items-center gap-1 text-warn"><Clock className="size-3" aria-hidden />Waivers {clearsIn(r.waivers_until)}</span>
              : r.drop && r.drop !== d.drop ? <span className="text-muted">for {d.roster.find((x) => x.platform_id === r.drop)?.name ?? "your " + r.position}</span> : undefined}
          />
        ),
      },
      {
        id: "gain", header: "Lineup gain", title: `Projected points your best lineup gains over weeks ${d.weeks.join(" + ")}`,
        width: 92, align: "right", descFirst: true, sort: (r) => r.gain, cell: (r) => <GainCell value={r.gain} />,
      },
    ];
    for (const w of d.weeks) {
      const k = String(w);
      cols.push(
        {
          id: `proj${w}`, header: `W${w} proj`, width: 88, align: "right", descFirst: true,
          sort: (r) => r.weeks[k]?.proj ?? null,
          cell: (r) => {
            const x = r.weeks[k];
            return (
              <div className="leading-tight">
                <div className="num font-semibold">{x && x.opp !== null ? pts(x.proj) : DASH}</div>
                <div className="text-[11px] text-subtle">{x?.opp ? `vs ${x.opp}` : "bye"}</div>
              </div>
            );
          },
        },
        {
          id: `role${w}`, header: `W${w} in your lineup`, width: 172, sort: (r) => r.weeks[k]?.gain ?? null, descFirst: true,
          cell: (r) => <RoleCell w={r.weeks[k]} />,
        },
      );
    }
    if (d.faab) {
      const faab = d.faab;
      cols.splice(2, 0, {
        id: "price", header: "Expected FAAB bid", title: "What players like him usually go for in leagues like yours: the typical bid, and the usual low to high range. Click for the detail.",
        width: 124, align: "right", descFirst: true, sort: (r) => faab.players[r.player_id]?.price?.mid ?? null,
        cell: (r) => {
          const a = faab.players[r.player_id];
          if (!a) return <span className="text-subtle">{DASH}</span>;
          return (
            <button type="button" onClick={() => setBidFor(r.player_id)} aria-label={`FAAB detail for ${r.name}`}
              className="cursor-pointer rounded-md px-1.5 py-0.5 text-right leading-tight hover:bg-surface-3">
              <div className="num font-bold text-accent">{a.price ? `$${a.price.mid}` : "Details"}</div>
              <div className="num text-[11px] text-subtle">
                {a.price ? `$${a.price.lo}–$${a.price.hi}` : ""}{a.trend ? <span className="ml-1 font-semibold text-good">role ↑</span> : null}
              </div>
            </button>
          );
        },
      });
    }
    cols.push(
      { id: "form", header: "Last 3", title: "Average points over his last 3 games (league scoring)", width: 70, align: "right", descFirst: true, sort: (r) => r.form, cell: (r) => <span className="num">{pts(r.form)}</span> },
      { id: "ppg", header: "Season", title: "Season points per game (league scoring)", width: 92, align: "right", descFirst: true, sort: (r) => r.season_ppg, cell: (r) => r.games ? <span className="num text-muted">{pts(r.season_ppg)}<span className="text-[11px] text-subtle"> /{r.games}g</span></span> : <span className="text-subtle">{DASH}</span> },
      {
        id: "trend", header: "Trending", title: "Sleeper-wide adds in the last 24 hours", width: 92, align: "right", descFirst: true, sort: (r) => r.trending,
        cell: (r) => r.trending > 0 ? <span className="num inline-flex items-center gap-1 font-semibold text-warn"><Flame className="size-3.5" aria-hidden />{int(r.trending)}</span> : <span className="text-subtle">{DASH}</span>,
      },
    );
    return cols;
  }, [d]);

  const header = (
    <PageHeader
      icon={<UserPlus className="size-5" aria-hidden />}
      title="Waiver Wire"
      description="Every player nobody in your league rosters, projected with your league's scoring and valued by what they would add to your best lineup."
      meta={<Badge>{season} &middot; Week {week}</Badge>}
    />
  );

  if (leagues.length === 0) {
    return (
      <div className="fade-in">{header}
        <EmptyState icon={<Link2 className="size-5" aria-hidden />} title="No saved leagues" action={<Link to="/leagues"><Button variant="primary">Connect a league</Button></Link>}>
          The waiver wire needs a connected league to know who is already rostered.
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
        <Select label="Team" value={d?.team_id ?? teamParam ?? ""} disabled={!d} onChange={(e) => set("team", e.target.value)} className="w-full sm:w-56">
          {!d && <option value="">Loading teams...</option>}
          {d?.teams.map((t) => <option key={t.team_id} value={t.team_id}>{t.name}</option>)}
        </Select>
        {view === "players" && <DropSelect d={d} value={drop} onChange={(v) => set("drop", v === "auto" ? null : v)} />}
      </div>
      <Segmented
        className="mb-4" label="Waiver view" value={view} onChange={(v) => set("view", v === "players" ? null : v)}
        options={[{ value: "players", label: "Available players" }, { value: "streamers", label: "Streamers" }]}
      />
      {view === "streamers" && league && <StreamPlanner leagueKey={league.key} teamId={d?.team_id ?? teamParam} />}

      {view === "players" && q.isLoading && <div className="space-y-4"><div className="grid gap-3 sm:grid-cols-3"><CardSkeleton rows={2} /><CardSkeleton rows={2} /><CardSkeleton rows={2} /></div><CardSkeleton rows={10} /></div>}
      {view === "players" && q.isError && <ErrorState error={q.error} onRetry={() => q.refetch()} title="Could not load the waiver wire" />}

      {view === "players" && d && (
        <div className={cn("space-y-5 transition-opacity", q.isFetching && "opacity-60")}>
          <Summary d={d} />
          <DropAdvice d={d} auto={drop === "auto"} onPick={(v) => set("drop", v)} />
          <EmptySlotAlert d={d} />
          {d.faab && bidFor && d.faab.players[bidFor] && (
            <FaabPanel advice={d.faab.players[bidFor]} faab={d.faab} player={d.players.find((p) => p.player_id === bidFor)}
              budget={d.faab_left} onClose={() => setBidFor(null)} />
          )}
          {d.faab?.history && <FaabHistoryNote faab={d.faab} budget={d.faab_budget} />}

          <section aria-labelledby="fa-h">
            <SectionTitle
              title={<span id="fa-h">Available players</span>}
              hint={`${plural(shownRows.length, "player")} · lineup gain = points added to your best lineup${d.drop ? " after the drop" : ""}, weeks ${d.weeks.join(" + ")}`}
            />
            <div className="mb-3 flex flex-wrap items-center gap-2">
              {posOptions.map((p) => (
                <ToggleChip key={p} active={positions.includes(p)} color={color(p)}
                  onClick={() => setPositions((x) => x.includes(p) ? x.filter((y) => y !== p) : [...x, p])}>{p}</ToggleChip>
              ))}
              <SearchInput label="Search players" placeholder="Search players or teams" value={search} onChange={(e) => setSearch(e.target.value)} className="w-full min-w-0 sm:w-56" />
              <Switch checked={startersOnly} onChange={setStartersOnly} label="Only players who would start for me" />
              {d.waiver_type && <Switch checked={hideWaivers} onChange={setHideWaivers} label="Hide players still on waivers" />}
            </div>
            <DataTable
              rows={shownRows} columns={columns} rowKey={(r) => r.player_id} rowHeight={56} maxHeight="70vh"
              defaultSort={{ id: "gain", dir: "desc" }} caption="Available players"
              rowClassName={(r) => (r.gain >= GAIN_EPS ? "bg-good-soft/40" : undefined)}
              empty={<div className="p-6 text-center text-[13px] text-muted">No available players match these filters.</div>}
            />
            {shownRows.length < rows.length && (
              <div className="mt-2 flex justify-center">
                <Button size="sm" className="!h-auto max-w-full !whitespace-normal py-1.5 text-center" onClick={() => setShowFlat(true)}>Show {plural(rows.length - shownRows.length, "more player")} who wouldn&rsquo;t change your lineup</Button>
              </div>
            )}
            {showFlat && flatCount > 0 && flatCount < rows.length && (
              <div className="mt-2 flex justify-center">
                <Button size="sm" variant="ghost" className="!h-auto max-w-full !whitespace-normal py-1.5 text-center" onClick={() => setShowFlat(false)}>Hide the {flatCount} who wouldn&rsquo;t change your lineup</Button>
              </div>
            )}
          </section>

          <RosterSection d={d} onDrop={(id) => set("drop", id)} />
        </div>
      )}
    </div>
  );
}

/** FAAB advisor detail: worth to you, the role trend, the expected price and who else would start him. */
function FaabPanel({ advice: a, faab, player, budget, onClose }: {
  advice: FaabPlayerAdvice; faab: FaabAdvice; player: WaiverPlayer | undefined; budget: number | null; onClose: () => void;
}) {
  const pos = player?.position ?? "";
  const market = faab.history?.by_position[pos];
  const ref = useRef<HTMLDivElement>(null);
  // The panel sits above the table: bring it into view when a price far down the list is clicked.
  useEffect(() => { ref.current?.scrollIntoView({ behavior: "smooth", block: "start" }); }, [a.player_id]);
  return (
    <div ref={ref} className="scroll-mt-4">
    <Card className="relative" aria-labelledby="bid-h">
      <button type="button" onClick={onClose} aria-label="Close FAAB detail" className="absolute right-3 top-3 cursor-pointer rounded-md p-1 text-muted hover:bg-surface-2"><X className="size-4" aria-hidden /></button>
      <div className="flex flex-wrap items-start gap-x-8 gap-y-4">
        <div className="min-w-0 max-w-lg">
          <div className="flex items-center gap-2 text-[12px] font-medium uppercase tracking-wide text-muted"><Coins className="size-3.5" aria-hidden />FAAB</div>
          <h3 id="bid-h" className="mt-0.5 flex items-center gap-2 text-lg font-semibold">
            {player && <PositionChip position={player.position} />}{player?.name ?? a.player_id}
          </h3>
          <p className="mt-1 text-[13px] text-muted">{a.why}</p>
        </div>
        <div className="grid grid-cols-2 gap-2 text-center">
          <div className="rounded-xl bg-surface-2 px-3 py-2">
            <div className="text-[11px] font-medium uppercase tracking-wide text-muted">Worth to you</div>
            <div className="num text-2xl font-bold">{signed(a.gain_ppw)}</div>
            <div className="text-[11px] text-subtle">lineup pts / week, {faab.weeks} weeks</div>
            {a.soon_gain !== null && a.soon_gain > 0.05 && (
              <div className="num text-[11px] font-semibold text-good">{signed(a.soon_gain)} pts in the next {plural(player ? Object.keys(player.weeks).length : 1, "week")}</div>
            )}
          </div>
          <div className="rounded-xl bg-accent-soft px-3 py-2">
            <div className="text-[11px] font-medium uppercase tracking-wide text-muted">Expected FAAB bid</div>
            <div className="num text-2xl font-bold text-accent">{a.price ? `$${a.price.mid}` : DASH}</div>
            <div className="num text-[11px] text-subtle">{a.price ? `usually $${a.price.lo}–$${a.price.hi}` : "no model for this position"}{budget !== null ? ` · you have $${budget}` : ""}</div>
          </div>
        </div>
      </div>

      {a.trend && (
        <div className="mt-4 rounded-xl border border-good/40 bg-good-soft p-3 text-[13px]" role="note">
          <strong className="text-good">Role growing.</strong> {a.trend.why}
          {a.trend.jumps.length > 1 && (
            <span className="block text-muted">Also: {a.trend.jumps.slice(1).map((j) => `${j.label.toLowerCase()} ${pct(j.from)} → ${pct(j.to)}`).join(", ")}.</span>
          )}
        </div>
      )}

      <div className="mt-4 grid gap-4 sm:grid-cols-2">
        <div>
          <div className="mb-1.5 text-[12px] font-semibold uppercase tracking-wide text-muted">Other teams that would start him</div>
          {a.rivals.length === 0 ? (
            <p className="text-[13px] text-muted">None: nobody else's lineup gets better with him.</p>
          ) : (
            <ul className="divide-y divide-line">
              {a.rivals.slice(0, 6).map((r) => (
                <li key={r.team_id} className="flex items-center gap-3 py-1.5 text-[13px]">
                  <span className="min-w-0 flex-1 truncate font-medium">{r.name}</span>
                  <span className="num text-[12px] text-muted">{signed(r.gain_ppw)} pts/wk</span>
                  <span className={cn("num w-14 text-right text-[12px]", budget !== null && (r.faab_left ?? 0) > budget ? "font-semibold text-warn" : "text-muted")}>
                    {r.faab_left === null ? DASH : `$${int(r.faab_left)}`}
                  </span>
                </li>
              ))}
            </ul>
          )}
          {a.rivals.length > 6 && <p className="mt-1 text-[12px] text-subtle">{a.rivals.length - 6} more.</p>}
        </div>
        <div>
          <div className="mb-1.5 text-[12px] font-semibold uppercase tracking-wide text-muted">{pos || "This position"} in your league this season</div>
          {market ? (
            <p className="text-[13px] text-muted">
              {plural(market.n, "winning bid")}, median <span className="num font-semibold text-fg">${int(market.median)}</span>, biggest <span className="num font-semibold text-fg">${int(market.max)}</span>.{" "}
              {pct(market.contested)} drew more than one bid.
            </p>
          ) : <p className="text-[13px] text-muted">No winning bids at this position yet.</p>}
        </div>
      </div>
      <p className="mt-3 text-[11px] text-subtle">
        The expected price comes from {faab.price_model ? `${int(faab.price_model.claims)} winning bids in ${int(faab.price_model.leagues)} other Sleeper leagues` : "other Sleeper leagues"}, adjusted for your league's type, size, scoring and its own bids so far.
        It's a range for planning: whether a given bid wins depends on who else bids, which can't be predicted reliably.
      </p>
    </Card>
    </div>
  );
}

function FaabHistoryNote({ faab, budget }: { faab: FaabAdvice; budget: number | null }) {
  const h = faab.history!;
  const top = h.top[0];
  return (
    <div className="flex items-start gap-2.5 rounded-xl border border-line bg-surface-2 p-3.5 text-[13px]" role="note">
      <Coins className="mt-0.5 size-4 shrink-0 text-accent" aria-hidden />
      <span>
        <strong>Your league's bidding this season:</strong> {plural(h.n_won, "winning bid")}, median <span className="num font-semibold">${int(h.median)}</span>
        {budget ? ` of $${budget}` : ""}{top ? <>; the biggest was <span className="num font-semibold">${int(top.bid)}</span> on {top.name ?? "a player"} ({top.team}, week {top.week})</> : ""}.
        <span className="block text-muted">Expected prices come from bids in similar leagues and your league's own bidding. Click a price for the detail.</span>
      </span>
    </div>
  );
}

function DropSelect({ d, value, onChange }: { d: WaiversResponse | undefined; value: string; onChange: (v: string) => void }) {
  const suggested = d?.roster.find((r) => r.platform_id === d.drop);
  return (
    <Select label="Drop" value={value} disabled={!d} onChange={(e) => onChange(e.target.value)} className="w-full sm:w-64">
      <option value="auto">{d && value === "auto" ? (suggested ? `Suggested drop: ${suggested.name}` : "Suggested: no drop needed") : "Suggested drop"}</option>
      <option value="none">Don't drop anyone</option>
      {d?.roster.filter((r) => r.droppable).sort((a, b) => a.name.localeCompare(b.name)).map((r) => (
        <option key={r.platform_id} value={r.platform_id}>Drop {r.name} ({r.position})</option>
      ))}
    </Select>
  );
}

/** Why the suggested drop: the drop advisor's reason (rest of season, playoff weeks, trade value). */
function DropAdvice({ d, auto, onPick }: { d: WaiversResponse; auto: boolean; onPick: (platformId: string) => void }) {
  const opts = d.drop_options.map((id) => d.roster.find((x) => x.platform_id === id)).filter((r): r is WaiverRosterRow => !!r);
  const [r, ...rest] = opts;
  if (!r || !auto) return null;
  const swaps = d.roster.some((x) => x.position === "DST" || x.position === "K");
  return (
    <div className="flex items-start gap-2.5 rounded-xl border border-warn/40 bg-warn-soft p-3.5 text-[13px]" role="note">
      <UserMinus className="mt-0.5 size-4 shrink-0 text-warn" aria-hidden />
      <div className="min-w-0 flex-1">
        <strong>Suggested drop: {r.name}</strong> ({r.position}). {r.why ?? "He costs your lineup the least over the next two weeks."}
        {rest.length > 0 && (
          <ol start={2} className="mt-2 space-y-1">
            {rest.map((x, i) => (
              <li key={x.platform_id} className="flex flex-wrap items-center gap-x-2">
                <span className="num w-4 text-muted">{i + 2}.</span>
                <span className="font-semibold">{x.name}</span><span className="text-muted">({x.position})</span>
                {x.why && <span className="min-w-0 flex-1 truncate text-muted" title={x.why}>{x.why}</span>}
                <button type="button" onClick={() => onPick(x.platform_id)}
                  className="cursor-pointer rounded-md px-1.5 py-0.5 text-[12px] font-medium text-accent hover:bg-surface-2">Drop instead</button>
              </li>
            ))}
          </ol>
        )}
        <span className="mt-1.5 block text-muted">
          {d.drop_basis === "season"
            ? "Judged on the rest of the season (playoff weeks count 1.5x), injuries and returns, and what he would fetch in a trade."
            : "Judged on the next two weeks only: the season view couldn't load just now."}
          {swaps && " A D/ST or kicker pickup swaps out your weakest one instead."}
        </span>
      </div>
    </div>
  );
}

function Summary({ d }: { d: WaiversResponse }) {
  const best = d.players[0];
  const dropped = d.roster.find((r) => r.platform_id === d.drop);
  const dropCost = Object.values(d.drop_cost).reduce((s, x) => s + x, 0);
  const bestOut = !!best && /^(Out|IR|Doubtful|Inactive|Suspended|PUP)$/.test(best.injury ?? "");
  const budget =
    d.waiver_type === "FAAB" && d.faab_left !== null
      ? <StatTile label="FAAB left" value={`$${d.faab_left}`} sub={`of $${d.faab_budget} · priority #${d.waiver_priority ?? DASH}`} />
      : d.waiver_priority !== null
        ? <StatTile label="Waiver priority" value={`#${d.waiver_priority}`} sub={d.waiver_type ?? ""} />
        : <StatTile label="Waivers" value={DASH} sub={d.platform === "espn" ? "ESPN waiver status isn't synced" : "unknown"} />;
  return (
    <div className="grid gap-3 sm:grid-cols-3">
      {budget}
      <StatTile
        label={d.open_spots && d.open_spots > 0 ? "Open roster spots" : "Drop to make room"}
        value={d.open_spots && d.open_spots > 0 ? d.open_spots : dropped ? dropped.name : "None"}
        sub={d.open_spots && d.open_spots > 0 ? "no drop needed" : dropped ? `${dropped.position} · ${Math.abs(dropCost) < GAIN_EPS ? "costs your lineup nothing" : `${signed(dropCost)} lineup pts`}` : "every evaluation keeps your full roster"}
        icon={<UserMinus className="size-4" aria-hidden />}
      />
      <StatTile
        label="Best pickup" tone={best && best.gain >= GAIN_EPS ? (bestOut ? undefined : "good") : undefined}
        value={best && best.gain >= GAIN_EPS ? best.name : "No upgrade"}
        sub={best && best.gain >= GAIN_EPS ? `${signed(best.gain)} lineup pts over weeks ${d.weeks.join(" + ")}${bestOut ? ` · listed ${best.injury}, so check his status before you bid` : ""}` : "nobody available beats your current starters"}
      />
    </div>
  );
}

function EmptySlotAlert({ d }: { d: WaiversResponse }) {
  const slots = new Set<string>();
  for (const p of d.players) for (const w of Object.values(p.weeks)) if (w.bumps === "empty slot" && w.slot) slots.add(w.slot);
  if (slots.size === 0) return null;
  return (
    <div className="flex items-start gap-2.5 rounded-xl border border-bad/40 bg-bad-soft p-3.5 text-[13px] text-bad" role="alert">
      <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden />
      <span><strong>Empty lineup slot: {[...slots].join(", ")}.</strong> Nobody on your roster can fill it, so any player listed for that slot is pure gain.</span>
    </div>
  );
}

function RosterSection({ d, onDrop }: { d: WaiversResponse; onDrop: (platformId: string) => void }) {
  const cols = useMemo<Column<WaiverRosterRow>[]>(() => [
    { id: "player", header: "Player", width: 220, sticky: true, sort: (r) => r.name, cell: (r) => <div className="flex min-w-0 items-center gap-2"><PositionChip position={r.position} /><span className="truncate font-semibold">{r.name}</span></div> },
    { id: "slot", header: "Slot", width: 84, sort: (r) => r.slot, cell: (r) => r.slot === "BENCH" ? <span className="text-[12px] text-subtle">Bench</span> : <SlotBadge slot={r.slot} /> },
    ...d.weeks.map<Column<WaiverRosterRow>>((w) => ({
      id: `w${w}`, header: `W${w}`, width: 66, align: "right", descFirst: true, sort: (r) => r.weeks[String(w)] ?? null,
      cell: (r) => <span className={cn("num", r.starts.includes(w) ? "font-semibold" : "text-muted")}>{pts(r.weeks[String(w)])}</span>,
    })),
    { id: "ppg", header: "Season", width: 72, align: "right", descFirst: true, sort: (r) => r.season_ppg, cell: (r) => <span className="num text-muted">{pts(r.season_ppg)}</span> },
    { id: "cost", header: "Lineup cost", title: "Projected lineup points lost over these weeks if he were cut with nobody added", width: 96, align: "right", sort: (r) => r.lineup_cost, cell: (r) => r.lineup_cost === null ? <span className="text-subtle">{DASH}</span> : <GainCell value={-r.lineup_cost} /> },
    ...(d.drop_basis === "season" ? [
      { id: "ros", header: "Rest of season", title: "Lineup points lost the rest of the way (playoff weeks count 1.5x)", width: 104, align: "right" as const, sort: (r: WaiverRosterRow) => r.lineup_ros, cell: (r: WaiverRosterRow) => <span className="num">{pts(r.lineup_ros)}</span> },
      { id: "trade", header: "Trade value", title: "What the trade market would give for him, in the same points scale", width: 92, align: "right" as const, sort: (r: WaiverRosterRow) => r.trade_value, cell: (r: WaiverRosterRow) => <span className="num text-muted">{pts(r.trade_value)}</span> },
      { id: "keep", header: "Keep value", title: "The larger of rest-of-season lineup value and half his trade value. Lowest = best cut.", width: 92, align: "right" as const, sort: (r: WaiverRosterRow) => r.keep, cell: (r: WaiverRosterRow) => <span className="num font-semibold" title={r.why ?? undefined}>{pts(r.keep)}</span> },
    ] : []),
    {
      id: "act", header: "", width: 96, align: "right",
      cell: (r) => r.platform_id === d.drop
        ? <Badge tone="warn">Dropping</Badge>
        : r.droppable ? <Button size="sm" onClick={() => onDrop(r.platform_id)}>Drop</Button> : <span className="text-[12px] text-subtle">Locked</span>,
    },
  ], [d, onDrop]);
  // Pre-sorted by keep score, so among equal lineup costs the weakest players come first (the sort is stable).
  const byKeep = useMemo(() => [...d.roster].sort((a, b) => (a.keep ?? a.keep_score) - (b.keep ?? b.keep_score)), [d]);
  return (
    <section aria-labelledby="roster-h">
      <SectionTitle title={<span id="roster-h">Your roster</span>} hint={d.drop_basis === "season" ? "Who you could cut, cheapest first. Keep value weighs the rest of the season, your playoff weeks and trade value; hover it for the reason." : "Who you could cut. Lineup cost is what your starters lose without him over these weeks."} />
      <Card padded={false} className="overflow-hidden">
        <DataTable rows={byKeep} columns={cols} rowKey={(r) => r.platform_id} rowHeight={46} dense caption="Your roster"
          defaultSort={{ id: d.drop_basis === "season" ? "keep" : "cost", dir: "asc" }} rowClassName={(r) => (r.platform_id === d.drop ? "bg-warn-soft/50" : undefined)} />
      </Card>
    </section>
  );
}
