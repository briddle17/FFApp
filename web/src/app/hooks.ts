import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import type { TradeFindIn, TradeIn } from "@/lib/types";
import { useApp } from "./context";

/** Data hooks. Every key carries the sport + season/week/scoring so changing context refetches automatically. */

export function useProjections() {
  const { sport, ctx, ctxKey } = useApp();
  return useQuery({
    queryKey: ["projections", ctxKey],
    queryFn: () => api.projections(sport.id, ctx),
    placeholderData: keepPreviousData,
    staleTime: 5 * 60_000,
  });
}

export function usePlayer(id: string | undefined) {
  const { sport, ctx, ctxKey } = useApp();
  return useQuery({
    queryKey: ["player", id, ctxKey],
    queryFn: () => api.player(sport.id, id!, ctx),
    enabled: !!id,
    staleTime: 5 * 60_000,
    retry: false,
  });
}

export function useDashboard() {
  const { sport, season, week } = useApp();
  return useQuery({
    queryKey: ["dashboard", sport.id, season, week],
    queryFn: () => api.dashboard(sport.id, { season, week }),
    staleTime: 5 * 60_000,
  });
}

export function useLeague(key: string | null | undefined) {
  const { sport, season, week } = useApp();
  return useQuery({
    queryKey: ["league", sport.id, key, season, week],
    queryFn: () => api.league(sport.id, key!, { season, week }),
    enabled: !!key,
    staleTime: 5 * 60_000,
    retry: false,
  });
}

export function useOptimizer(key: string | null | undefined, teamId: string | null) {
  const { sport, season, week } = useApp();
  return useQuery({
    queryKey: ["optimizer", sport.id, key, teamId, season, week],
    queryFn: () => api.optimizer(sport.id, key!, teamId, { season, week }),
    enabled: !!key,
    staleTime: 5 * 60_000,
    retry: false,
  });
}

export function useWaivers(key: string | null | undefined, teamId: string | null, drop: string) {
  const { sport, season, week } = useApp();
  return useQuery({
    queryKey: ["waivers", sport.id, key, teamId, drop, season, week],
    queryFn: () => api.waivers(sport.id, key!, teamId, drop, { season, week }),
    enabled: !!key,
    placeholderData: keepPreviousData,
    staleTime: 5 * 60_000,
    retry: false,
  });
}

/** League analyzer, player values and trade rosters share one server-side season context (first load ~15s). */
export function useAnalysis(key: string | null | undefined) {
  const { sport, season, week } = useApp();
  return useQuery({
    queryKey: ["analysis", sport.id, key, season, week],
    queryFn: () => api.analysis(sport.id, key!, { season, week }),
    enabled: !!key,
    placeholderData: keepPreviousData,
    staleTime: 5 * 60_000,
    retry: false,
  });
}

export function useValues(key: string | null | undefined) {
  const { sport, season, week } = useApp();
  return useQuery({
    queryKey: ["values", sport.id, key, season, week],
    queryFn: () => api.values(sport.id, key!, { season, week }),
    enabled: !!key,
    placeholderData: keepPreviousData,
    staleTime: 5 * 60_000,
    retry: false,
  });
}

export function useRosters(key: string | null | undefined) {
  const { sport, season, week } = useApp();
  return useQuery({
    queryKey: ["rosters", sport.id, key, season, week],
    queryFn: () => api.rosters(sport.id, key!, { season, week }),
    enabled: !!key,
    placeholderData: keepPreviousData,
    staleTime: 5 * 60_000,
    retry: false,
  });
}

/** Trade evaluation is a POST (body = the proposed deal); results are cached per deal. */
export function useTrade(key: string | null | undefined, body: TradeIn | null) {
  const { sport, season, week } = useApp();
  return useQuery({
    queryKey: ["trade", sport.id, key, season, week, body],
    queryFn: () => api.trade(sport.id, key!, { ...body!, season, week }),
    enabled: !!key && !!body && (body.give.length > 0 || body.get.length > 0),
    staleTime: 5 * 60_000,
    retry: false,
  });
}

/** Every team's positional strengths, needs, flex mix and surplus (ffproj.team_needs). */
export function useNeeds(key: string | null | undefined) {
  const { sport, season, week } = useApp();
  return useQuery({
    queryKey: ["needs", sport.id, key, season, week],
    queryFn: () => api.needs(sport.id, key!, { season, week }),
    enabled: !!key,
    staleTime: 5 * 60_000,
  });
}

/** Trade finder search (a POST). Runs only when `body` is set, i.e. after the user presses Find. */
export function useTradeFind(key: string | null | undefined, body: TradeFindIn | null) {
  const { sport, season, week } = useApp();
  return useQuery({
    queryKey: ["tradeFind", sport.id, key, season, week, body],
    queryFn: () => api.tradeFind(sport.id, key!, { ...body!, season, week }),
    enabled: !!key && !!body && body.marked.length > 0,
    staleTime: 5 * 60_000,
    retry: false,
  });
}

/** Pre-kickoff lineup alerts across saved leagues (served by the API's background checker). */
export function useAlerts() {
  const { sport } = useApp();
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: ["alerts", sport.id],
    queryFn: () => api.alerts(sport.id),
    refetchInterval: 120_000,
    refetchIntervalInBackground: true,
    staleTime: 60_000,
    retry: false,
  });
  // "Check now": a forced re-sync of lineups and injury news, shown as fetching like any refetch.
  const refetchFresh = () => qc.fetchQuery({ queryKey: ["alerts", sport.id], queryFn: () => api.alerts(sport.id, true), staleTime: 0 });
  return Object.assign(q, { refetchFresh });
}

export function useModel() {
  const { sport } = useApp();
  return useQuery({ queryKey: ["model", sport.id], queryFn: () => api.model(sport.id), staleTime: 3600_000, retry: false });
}

export function useRefresh() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: api.refresh,
    onSuccess: () => qc.invalidateQueries({ predicate: (q) => q.queryKey[0] !== "sports" }),
  });
}

/** Resolve which saved league a league-scoped page should show: ?lg= param, else scoring league, else default, else first. */
export function useLeagueChoice(param: string | null) {
  const { leagues, scoring, defaultLeague } = useApp();
  const chosen =
    leagues.find((l) => l.key === param) ??
    (scoring.kind === "league" ? leagues.find((l) => l.key === scoring.value) : undefined) ??
    defaultLeague ??
    leagues[0] ??
    null;
  return chosen;
}
