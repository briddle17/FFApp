import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { ArrowLeftRight, Link2, Loader2 } from "lucide-react";
import { useApp } from "@/app/context";
import { useLeagueChoice, useRosters, useTrade } from "@/app/hooks";
import type { TradeIn, TradeResponse } from "@/lib/types";
import { useTitle } from "@/lib/useTitle";
import { cn } from "@/lib/cn";
import { Badge } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { Segmented, Select } from "@/components/ui/Form";
import { CardSkeleton, EmptyState, ErrorState } from "@/components/ui/States";
import { PageHeader } from "@/components/ui/PageHeader";
import { RosterColumn, SummaryBar } from "./trade/Builder";
import { Finder } from "./trade/Finder";
import { Intro, Method } from "./trade/Intro";
import { MyCards, Notes, PartnerCard, ValueCard, VerdictBanner, WeeklyChart } from "./trade/Results";
import type { Goal } from "./trade/verdict";

const DEBOUNCE_MS = 600;
const csv = (v: string | null) => (v ? v.split(",").filter(Boolean) : []);

export default function Trade() {
  useTitle("Trade Calculator");
  const { leagues, season, week } = useApp();
  const [params, setParams] = useSearchParams();
  const league = useLeagueChoice(params.get("lg"));
  const rosters = useRosters(league?.key);
  const r = rosters.data;

  const goal: Goal = params.get("goal") === "ros" ? "ros" : "now";
  const tab: "build" | "find" = params.get("tab") === "find" ? "find" : "build";

  // Resolve teams from the URL, falling back to sensible defaults.
  const teams = r?.teams ?? [];
  const find = (id: string | null) => teams.find((t) => t.team_id === id);
  const me = find(params.get("team")) ?? find(r?.my_team_id ?? null) ?? teams[0];
  const partner = (() => {
    const p = find(params.get("partner"));
    return p && p.team_id !== me?.team_id ? p : teams.find((t) => t.team_id !== me?.team_id);
  })();

  // Only keep ids that are really on the relevant roster (stale or shared links).
  const give = useMemo(() => {
    const have = new Set(me?.players.map((p) => p.platform_id));
    return csv(params.get("give")).filter((id) => have.has(id));
  }, [params, me]);
  const get = useMemo(() => {
    const have = new Set(partner?.players.map((p) => p.platform_id));
    return csv(params.get("get")).filter((id) => have.has(id));
  }, [params, partner]);

  const update = useCallback((changes: Record<string, string | null>) => {
    setParams((p) => {
      const n = new URLSearchParams(p);
      for (const [k, v] of Object.entries(changes)) { if (v === null || v === "") n.delete(k); else n.set(k, v); }
      return n;
    }, { replace: true });
  }, [setParams]);

  const toggle = (key: "give" | "get", list: string[], id: string) =>
    update({ [key]: (list.includes(id) ? list.filter((x) => x !== id) : [...list, id]).join(",") });

  const giveRows = me?.players.filter((p) => give.includes(p.platform_id)) ?? [];
  const getRows = partner?.players.filter((p) => get.includes(p.platform_id)) ?? [];

  // Debounced request body, so ticking several players fires one evaluation.
  const bodyKey = me && partner && (give.length > 0 || get.length > 0)
    ? JSON.stringify({ team_id: me.team_id, partner_id: partner.team_id, give, get }) : null;
  const [debouncedKey, setDebouncedKey] = useState(bodyKey);
  useEffect(() => {
    if (bodyKey === null) { setDebouncedKey(null); return; }
    const h = setTimeout(() => setDebouncedKey(bodyKey), DEBOUNCE_MS);
    return () => clearTimeout(h);
  }, [bodyKey]);
  const body = useMemo<TradeIn | null>(() => (debouncedKey ? (JSON.parse(debouncedKey) as TradeIn) : null), [debouncedKey]);

  const trade = useTrade(league?.key, body);
  // Keep the last good result on screen (dimmed) while a new deal is simulated.
  const [last, setLast] = useState<{ lg: string; data: TradeResponse } | null>(null);
  useEffect(() => {
    if (trade.data && league) setLast({ lg: league.key, data: trade.data });
  }, [trade.data, league]);
  const shown = trade.data ?? (last && last.lg === league?.key ? last.data : undefined);
  const waiting = bodyKey !== debouncedKey;
  const simulating = bodyKey !== null && (waiting || trade.isFetching);

  const header = (
    <PageHeader
      icon={<ArrowLeftRight className="size-5" aria-hidden />}
      title="Trade Calculator"
      description="See what a trade does to your lineup this week, to the rest of your season, and whether the other manager would say yes. Or mark players you want to move and let it find the deals."
      meta={<Badge>{season} &middot; Week {week}</Badge>}
    />
  );

  if (leagues.length === 0) {
    return (
      <div className="fade-in">{header}
        <EmptyState icon={<Link2 className="size-5" aria-hidden />} title="No saved leagues" action={<Link to="/leagues"><Button variant="primary">Connect a league</Button></Link>}>
          The trade calculator needs a connected league to know both rosters.
        </EmptyState>
      </div>
    );
  }

  return (
    <div className="fade-in">
      {header}
      <Segmented<"build" | "find"> label="Mode" value={tab} className="mb-3 w-full sm:w-auto"
        onChange={(t) => update({ tab: t === "build" ? null : t })}
        options={[{ value: "build", label: "Build a trade" }, { value: "find", label: "Find trades" }]} />
      <div className="mb-4 flex flex-wrap items-center gap-2">
        <Select label="League" value={league?.key ?? ""} className="w-full sm:w-60"
          onChange={(e) => update({ lg: e.target.value, team: null, partner: null, give: null, get: null })}>
          {leagues.map((l) => <option key={l.key} value={l.key}>{l.name}</option>)}
        </Select>
        <Select label="My team" value={me?.team_id ?? ""} disabled={!r} className="w-full sm:w-52"
          onChange={(e) => update({ team: e.target.value, give: null, ...(e.target.value === partner?.team_id ? { partner: null, get: null } : {}) })}>
          {!r && <option value="">Loading teams...</option>}
          {teams.map((t) => <option key={t.team_id} value={t.team_id}>{t.name}</option>)}
        </Select>
        {tab === "build" && (
          <Select label="Trade with" value={partner?.team_id ?? ""} disabled={!r} className="w-full sm:w-52"
            onChange={(e) => update({ partner: e.target.value, get: null })}>
            {!r && <option value="">Loading teams...</option>}
            {teams.filter((t) => t.team_id !== me?.team_id).map((t) => <option key={t.team_id} value={t.team_id}>{t.name}</option>)}
          </Select>
        )}
        {tab === "build" && (
          <Segmented<Goal> label="Goal" value={goal} onChange={(g) => update({ goal: g === "now" ? null : g })} className="w-full sm:w-auto"
            options={[{ value: "now", label: "Win now" }, { value: "ros", label: "Rest of season" }]} />
        )}
      </div>

      {rosters.isLoading && (
        <div className="space-y-3">
          <p className="flex items-center gap-2 text-[13px] text-muted"><Loader2 className="size-4 animate-spin" aria-hidden />Loading rosters and values. The first load can take about 15 seconds.</p>
          <div className="grid gap-4 md:grid-cols-2"><CardSkeleton rows={8} /><CardSkeleton rows={8} /></div>
        </div>
      )}
      {rosters.isError && <ErrorState error={rosters.error} onRetry={() => rosters.refetch()} title="Could not load rosters" />}

      {/* The finder stays mounted (hidden) while building, so its marks and results survive a round trip. */}
      {r && me && league && (
        <div className={cn(tab !== "find" && "hidden")}>
          <Finder key={`${league.key}:${me.team_id}`} leagueKey={league.key} me={me} teams={teams}
            onOpen={(p, g, x) => { update({ tab: null, partner: p, give: g.join(","), get: x.join(",") }); window.scrollTo({ top: 0, behavior: "smooth" }); }} />
        </div>
      )}

      {r && me && partner && tab === "build" && (
        <div className="space-y-4">
          <div className={cn("grid gap-4 md:grid-cols-2", rosters.isFetching && "opacity-70")}>
            <RosterColumn tone="a" title={`You give: ${me.name}`} subtitle="Tick players to send away" players={me.players}
              selected={new Set(give)} onToggle={(id) => toggle("give", give, id)} />
            <RosterColumn tone="b" title={`You get: ${partner.name}`} subtitle="Tick players to ask for" players={partner.players}
              selected={new Set(get)} onToggle={(id) => toggle("get", get, id)} />
          </div>
          <SummaryBar give={giveRows} get={getRows} onClear={() => update({ give: null, get: null })} />

          {bodyKey === null && <Intro />}

          {bodyKey !== null && (
            <div className="space-y-5" aria-busy={simulating}>
              {simulating && (
                <div className="flex items-center gap-2 rounded-lg border border-line bg-surface-2 px-3 py-2 text-[13px] text-muted" role="status">
                  <Loader2 className="size-4 animate-spin text-accent" aria-hidden />Simulating the rest of the season&hellip;
                </div>
              )}
              {trade.isError && !simulating && <ErrorState error={trade.error} onRetry={() => trade.refetch()} title="Could not evaluate this trade" />}
              {!shown && simulating && <div className="space-y-4"><CardSkeleton rows={2} /><CardSkeleton rows={4} /></div>}
              {shown && (
                <div className={cn("space-y-5 transition-opacity", simulating && "pointer-events-none opacity-50")}>
                  <VerdictBanner t={shown} goal={goal} />
                  <MyCards t={shown} goal={goal} />
                  <div className="grid gap-4 lg:grid-cols-2">
                    <PartnerCard t={shown} />
                    <ValueCard t={shown} />
                  </div>
                  <WeeklyChart t={shown} />
                  <Notes t={shown} />
                  <Method />
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
