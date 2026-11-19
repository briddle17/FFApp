import { useMemo } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { AlertTriangle, ArrowLeftRight, CalendarRange, Link2, UserPlus } from "lucide-react";
import { useApp } from "@/app/context";
import { useLeagueChoice, usePlayoffs } from "@/app/hooks";
import type { LensTarget, PlayoffLensResponse } from "@/lib/types";
import { cn } from "@/lib/cn";
import { int, pts, signed } from "@/lib/format";
import { useTitle } from "@/lib/useTitle";
import { Badge, Card, SectionTitle } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { Segmented, Select } from "@/components/ui/Form";
import { CardSkeleton, EmptyState, ErrorState } from "@/components/ui/States";
import { PageHeader } from "@/components/ui/PageHeader";
import { PlayerCell, PositionChip } from "@/components/player";
import { StatTile } from "@/components/stats";
import { HeatCards, HeatCell, HeatLegend } from "@/components/heat";
import { useIsPhone } from "@/lib/useMedia";

type Sort = "gain" | "value";

export default function Playoffs() {
  useTitle("Playoff Lens");
  const { leagues, season, week } = useApp();
  const [params, setParams] = useSearchParams();
  const league = useLeagueChoice();
  const q = usePlayoffs(league?.key, params.get("team"));
  const d = q.data;
  const set = (k: string, v: string | null) =>
    setParams((p) => { const n = new URLSearchParams(p); if (v === null) n.delete(k); else n.set(k, v); return n; }, { replace: true });

  const header = (
    <PageHeader
      icon={<CalendarRange className="size-5" aria-hidden />}
      title="Playoff Lens"
      description="Your roster through your league's playoff weeks only: who starts each round, where the holes are, and who would help most when it counts."
      meta={<Badge>{season} &middot; from week {week}</Badge>}
    />
  );

  if (leagues.length === 0) {
    return (
      <div className="fade-in">{header}
        <EmptyState icon={<Link2 className="size-5" aria-hidden />} title="No saved leagues" action={<Link to="/leagues"><Button variant="primary">Connect a league</Button></Link>}>
          The playoff lens needs your league's playoff schedule and rosters.
        </EmptyState>
      </div>
    );
  }

  return (
    <div className="fade-in">
      {header}
      <div className="mb-4 flex flex-wrap items-center gap-2">
        <Select label="Team" value={d?.team_id ?? ""} disabled={!d} onChange={(e) => set("team", e.target.value)} className="w-full sm:w-64">
          {!d && <option value="">Loading teams...</option>}
          {d?.teams.map((t) => <option key={t.team_id} value={t.team_id}>{t.name}{t.team_id === d.my_team_id ? " (me)" : ""}</option>)}
        </Select>
      </div>

      {q.isLoading && <div className="space-y-4"><div className="grid gap-3 sm:grid-cols-3"><CardSkeleton rows={2} /><CardSkeleton rows={2} /><CardSkeleton rows={2} /></div><CardSkeleton rows={8} /><p className="text-center text-[12px] text-muted">The first load builds the season context (about 15 seconds).</p></div>}
      {q.isError && <ErrorState error={q.error} onRetry={() => q.refetch()} title="Could not build the playoff lens" />}
      {d && d.weeks.length === 0 && (
        <EmptyState icon={<CalendarRange className="size-5" aria-hidden />} title="No playoff weeks left">
          Your league's playoff weeks are behind week {week}.
        </EmptyState>
      )}
      {d && d.weeks.length > 0 && <Lens d={d} leagueKey={league!.key} />}
    </div>
  );
}

function Lens({ d, leagueKey }: { d: PlayoffLensResponse; leagueKey: string }) {
  const { sportHref } = useApp();
  const [params, setParams] = useSearchParams();
  const sort: Sort = params.get("sort") === "value" ? "value" : "gain";
  const unlined = d.weeks.filter((w) => !w.lined).map((w) => w.week);
  const players = d.players.filter((p) => p.total > 0 || p.starts > 0);
  const phone = useIsPhone();
  const targets = useMemo(() => [...d.targets].sort((a, b) =>
    sort === "gain" ? b.gain - a.gain : (b.per_1k ?? Infinity) - (a.per_1k ?? Infinity) || b.gain - a.gain), [d.targets, sort]);
  const mine = d.team_id === d.my_team_id;

  return (
    <div className="space-y-5">
      <div className={cn("grid gap-3", d.lineups.length >= 3 ? "sm:grid-cols-3" : "sm:grid-cols-2")}>
        {d.lineups.map((lu) => (
          <StatTile key={lu.week} label={`Week ${lu.week} · ${lu.round}`} value={pts(lu.total)} sub="best lineup projection" />
        ))}
      </div>

      {unlined.length > 0 && (
        <p className="rounded-xl border border-line bg-surface-2 p-3.5 text-[13px] text-muted" role="note">
          No Vegas lines yet for week{unlined.length > 1 ? "s" : ""} {unlined.join(", ")}. Those projections use average game
          environments, so the weeks look alike and matchups barely move them. Byes and injuries are already real. Lines post about
          a week ahead and this view sharpens then.
        </p>
      )}

      {(d.problems.length > 0 || d.weakest) && (
        <Card className="border-warn/40 bg-warn-soft">
          <SectionTitle title="Problem spots" />
          <ul className="grid gap-2 text-[14px]">
            {d.problems.map((p) => (
              <li key={`${p.player_id}-${p.week}`} className="flex items-start gap-2"><AlertTriangle className="mt-0.5 size-4 shrink-0 text-warn" aria-hidden />{p.text}</li>
            ))}
            {d.weakest && (
              <li className="flex items-start gap-2">
                <AlertTriangle className="mt-0.5 size-4 shrink-0 text-warn" aria-hidden />
                Your weakest playoff spot is {d.weakest.slot}: it averages {pts(d.weakest.avg)} against a league starter's {pts(d.weakest.level)}.
              </li>
            )}
          </ul>
        </Card>
      )}

      <section aria-labelledby="grid-h">
        <SectionTitle title={<span id="grid-h">Your roster, week by week</span>} hint="Bold: in your best lineup that week. Shading compares each week to that position's starter level." actions={<HeatLegend unlined={unlined.length > 0} />} />
        {phone ? (
          <HeatCards
            label="Your roster week by week" totalLabel="Total"
            weeks={d.weeks.map((w) => ({ key: String(w.week), label: `W${w.week}`, sub: w.round }))}
            rows={players.map((p) => ({
              key: p.player_id, muted: p.starts === 0, total: pts(p.total),
              title: (
                <div className="flex items-center gap-2">
                  <PositionChip position={p.position} />
                  <span className="min-w-0 truncate font-semibold">{p.name}</span>
                  {p.slot === "IR" && <Badge tone="bad">IR</Badge>}
                </div>
              ),
              cells: d.weeks.map((w) => {
                const c = p.weeks[String(w.week)];
                return c ? (
                  <HeatCell key={w.week} tier={c.tier} lined={c.lined} title={c.bye ? "Bye" : `vs ${c.opp}${c.injury ? ` · ${c.injury}` : ""}${c.start ? " · starts" : " · bench"}`}>
                    <span className={cn(c.start ? "font-bold" : "font-normal")}>{c.bye ? "BYE" : pts(c.proj)}</span>
                    {!c.bye && <span className="text-[10px]">{c.opp}</span>}
                  </HeatCell>
                ) : null;
              }),
            }))}
          />
        ) : (
        <Card padded={false} className="overflow-x-auto" tabIndex={0} role="region" aria-label="Your roster week by week, scrolls sideways" data-matrix>
          <table className="w-full min-w-[560px] border-separate border-spacing-1 text-[13px]">
            <thead>
              <tr className="text-[11px] font-semibold uppercase tracking-wide text-muted">
                <th className="px-2 text-left">Player</th>
                {d.weeks.map((w) => <th key={w.week} className="w-24 text-center">W{w.week}<div className="font-normal normal-case">{w.round}</div></th>)}
                <th className="w-20 text-center">Total</th>
              </tr>
            </thead>
            <tbody>
              {players.map((p) => (
                <tr key={p.player_id}>
                  <td className="w-[40%] min-w-[150px] px-2 py-0.5">
                    <div className={cn("flex items-center gap-2", p.starts === 0 && "text-muted")}>
                      <PositionChip position={p.position} />
                      <span className="min-w-0 truncate font-semibold">{p.name}</span>
                      {p.slot === "IR" && <Badge tone="bad">IR</Badge>}
                    </div>
                  </td>
                  {d.weeks.map((w) => {
                    const c = p.weeks[String(w.week)];
                    return (
                      <td key={w.week}>
                        {c ? (
                          <HeatCell tier={c.tier} lined={c.lined} title={c.bye ? "Bye" : `vs ${c.opp}${c.injury ? ` · ${c.injury}` : ""}${c.start ? " · starts" : " · bench"}`}>
                            <span className={cn(c.start ? "font-bold" : "font-normal")}>{c.bye ? "BYE" : pts(c.proj)}</span>
                            {!c.bye && <span className="text-[10px]">{c.opp}</span>}
                          </HeatCell>
                        ) : null}
                      </td>
                    );
                  })}
                  <td className="num text-center font-bold">{pts(p.total)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
        )}
      </section>

      <section aria-labelledby="targets-h">
        <SectionTitle
          title={<span id="targets-h">Who would help most in the playoffs</span>}
          hint={`Points your best lineups in weeks ${d.weeks.map((w) => w.week).join(", ")} gain with him, from other rosters and free agents`}
          actions={<Segmented label="Sort targets" value={sort} onChange={(v) => setParams((p) => { const n = new URLSearchParams(p); if (v === "gain") n.delete("sort"); else n.set("sort", v); return n; }, { replace: true })}
            options={[{ value: "gain" as Sort, label: "Most points added" }, { value: "value" as Sort, label: "Best value" }]} />}
        />
        {targets.length === 0 ? (
          <Card className="text-[13px] text-muted">Nobody available adds a point or more to your playoff lineups.</Card>
        ) : (
          <Card padded={false}>
            <ul className="divide-y divide-line">
              {targets.map((t) => <TargetRow key={t.player_id} t={t} weeks={d.weeks.map((w) => w.week)} leagueKey={leagueKey} teamId={d.team_id} mine={mine} sportHref={sportHref} />)}
            </ul>
          </Card>
        )}
      </section>
    </div>
  );
}

function TargetRow({ t, weeks, leagueKey, teamId, mine, sportHref }: {
  t: LensTarget; weeks: number[]; leagueKey: string; teamId: string; mine: boolean;
  sportHref: (rel: string, extra?: Record<string, string | null | undefined>) => string;
}) {
  const link = t.owner_id && t.platform_id
    ? <Link to={sportHref("trade", { league: leagueKey, team: teamId, partner: t.owner_id, get: t.platform_id, goal: "ros" })} className="inline-flex items-center gap-1.5 text-[13px] font-medium text-accent hover:underline"><ArrowLeftRight className="size-3.5" aria-hidden />Build a trade</Link>
    : <Link to={sportHref("waivers", { league: leagueKey })} className="inline-flex items-center gap-1.5 text-[13px] font-medium text-accent hover:underline"><UserPlus className="size-3.5" aria-hidden />On waivers</Link>;
  return (
    <li className="p-3.5 sm:p-4">
      <div className="flex items-start gap-3">
        <div className="min-w-0 flex-1">
          <PlayerCell id={t.player_id} name={t.name} position={t.position} team={t.team}
            sub={<span className="truncate">{t.owner ?? "Free agent"} &middot; <span className="num">{pts(t.playoff_pts)} playoff pts</span>{t.market ? <> &middot; <span className="num">market {int(t.market)}</span></> : null}</span>} />
        </div>
        <div className="shrink-0 text-right">
          <div className="num text-lg font-bold leading-tight text-good">{signed(t.gain)}</div>
          <div className="text-[11px] text-muted">{t.per_1k !== null ? <span className="num">{t.per_1k.toFixed(1)} per 1k · </span> : null}lineup pts</div>
        </div>
      </div>
      <div className="mt-2 flex flex-wrap items-center justify-between gap-2 pl-[44px]">
        <div className="flex flex-wrap gap-1.5 text-[11px] text-muted">
          {weeks.map((w) => <span key={w} className="num rounded-md bg-surface-2 px-1.5 py-0.5">W{w} {signed(t.gain_by_week[String(w)] ?? 0)}</span>)}
        </div>
        {mine && link}
      </div>
    </li>
  );
}
