import { useEffect } from "react";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import type { NbaFormatId, NbaFormatResponse, StreamCost, TradeFindIn, TradeIn } from "@/lib/types";
import { useApp } from "./context";

/** Keep the last answer on screen while a refetch runs, but only for the same sport and league: moving to another
 * league (or sport) must show a loading state, not the previous league's numbers. Week and team changes keep it. */
function keepSameLeague<T>(prev: T | undefined, prevQuery: { queryKey: readonly unknown[] } | undefined, key: unknown, sport: string, teamId?: string | null) {
  const k = prevQuery?.queryKey;
  return k && k[1] === sport && k[2] === key && (teamId === undefined || k[3] === teamId) ? prev : undefined;
}

/** Data hooks. Every key carries the sport + season/week/scoring so changing context refetches automatically. */

export function useProjections() {
  const { sport, ctx, ctxKey } = useApp();
  return useQuery({
    queryKey: ["projections", ctxKey],
    queryFn: () => api.projections(sport.id, ctx),
    placeholderData: keepPreviousData,
    staleTime: 5 * 60_000,
    // Basketball scores change every game day: keep the table current (football keeps its manual refresh).
    refetchInterval: sport.id === "nba" ? 5 * 60_000 : false,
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

/** Today for one league: ranked moves priced in title odds (first build ~5s, then cached server-side). */
export function useToday(key: string | null | undefined, teamId: string | null = null) {
  const { sport, season, week } = useApp();
  return useQuery({
    queryKey: ["today", sport.id, key, teamId, season, week],
    queryFn: () => api.today(sport.id, key!, teamId, { season, week }),
    enabled: !!key,
    placeholderData: (prev, prevQuery) => keepSameLeague(prev, prevQuery, key, sport.id, teamId),
    staleTime: 2 * 60_000,
    retry: false,
  });
}

/** Receipts for one league: finished weeks graded on what was known at kickoff (first build ~10s, then cached). */
export function useReceipts(key: string | null | undefined, teamId: string | null = null) {
  const { sport, season, week } = useApp();
  return useQuery({
    queryKey: ["receipts", sport.id, key, teamId, season, week],
    queryFn: () => api.receipts(sport.id, key!, teamId, { season, week }),
    enabled: !!key,
    staleTime: 10 * 60_000,
    retry: false,
  });
}

/** Your earlier seasons in a league, graded the same way (first build ~15s a season, warmed in the background). */
export function useReceiptsBaseline(key: string | null | undefined, teamId: string | null = null) {
  const { sport, season, week } = useApp();
  return useQuery({
    queryKey: ["receipts", "baseline", sport.id, key, teamId, season, week],
    queryFn: () => api.receiptsBaseline(sport.id, key!, teamId, { season, week }),
    enabled: !!key,
    staleTime: 60 * 60_000,
    retry: false,
  });
}

export function useLeague(key: string | null | undefined) {
  const { sport, season, week } = useApp();
  return useQuery({
    queryKey: ["league", sport.id, key, season, week],
    queryFn: () => api.league(sport.id, key!, { season, week }),
    enabled: !!key,
    placeholderData: (prev, prevQuery) => keepSameLeague(prev, prevQuery, key, sport.id),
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
    placeholderData: (prev, prevQuery) => keepSameLeague(prev, prevQuery, key, sport.id, teamId),
    staleTime: 5 * 60_000,
    retry: false,
  });
}

/** Start/sit duel for 2-4 players in one slot. Runs once at least two are picked. */
export function useDuel(key: string | null | undefined, ids: string[], teamId: string | null, slot: number | null) {
  const { sport, season, week } = useApp();
  return useQuery({
    queryKey: ["duel", sport.id, key, ids, teamId, slot, season, week],
    queryFn: () => api.duel(sport.id, key!, ids, teamId, slot, { season, week }),
    enabled: !!key && ids.length >= 2,
    placeholderData: keepPreviousData,
    staleTime: 2 * 60_000,
    retry: false,
  });
}

export type ChangeWindow = "6h" | "24h" | "week";
const WINDOW_HOURS: Record<ChangeWindow, number> = { "6h": 6, "24h": 24, week: 24 * 30 };

/** Projection changes since a window ago, explained. `league` (a saved league key) uses its scoring and narrows to
 * players that matter there; null = every player under the current scoring preset. */
export function useChanges(league: string | null, window: ChangeWindow) {
  const { sport, ctx, ctxKey } = useApp();
  return useQuery({
    queryKey: ["changes", ctxKey, league, window],
    queryFn: () => api.changes(sport.id, { ...ctx, league },
      new Date(Date.now() - WINDOW_HOURS[window] * 3600_000).toISOString()),
    placeholderData: keepPreviousData,
    staleTime: 60_000,
    refetchInterval: 5 * 60_000,
  });
}

export function usePlayerHistory(id: string | undefined) {
  const { sport, ctx, ctxKey } = useApp();
  return useQuery({
    queryKey: ["playerHistory", id, ctxKey],
    queryFn: () => api.playerHistory(sport.id, id!, ctx),
    enabled: !!id,
    staleTime: 60_000,
    retry: false,
  });
}

/** Playoff lens: shares the server's season context with the analyzer (first load ~15s). */
export function usePlayoffs(key: string | null | undefined, teamId: string | null) {
  const { sport, season, week } = useApp();
  return useQuery({
    queryKey: ["playoffs", sport.id, key, teamId, season, week],
    queryFn: () => api.playoffs(sport.id, key!, teamId, { season, week }),
    enabled: !!key,
    placeholderData: keepPreviousData,
    staleTime: 5 * 60_000,
    retry: false,
  });
}

/** Streaming plan for one position (null = the league's first streamable position). */
export function useStreaming(key: string | null | undefined, teamId: string | null, position: string | null, cost: StreamCost) {
  const { sport, season, week } = useApp();
  return useQuery({
    queryKey: ["streaming", sport.id, key, teamId, position, cost, season, week],
    queryFn: () => api.streaming(sport.id, key!, teamId, position, cost, { season, week }),
    enabled: !!key,
    placeholderData: keepPreviousData,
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
    placeholderData: (prev, prevQuery) => keepSameLeague(prev, prevQuery, key, sport.id),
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

/** The saved league a league-scoped page shows: the header's league (`?league=`), else the default, else the first.
 * League pages have no picker of their own, so one choice drives every page. */
export function useLeagueChoice() {
  const { leagues, scoring, defaultLeague } = useApp();
  return (
    (scoring.kind === "league" ? leagues.find((l) => l.key === scoring.value) : undefined) ??
    defaultLeague ??
    leagues[0] ??
    null
  );
}

// ------------------------------------------------------------------ basketball format routing

const LS_FMT = "ff.nbafmt.";
const lsGet = (k: string): string | null => { try { return localStorage.getItem(k); } catch { return null; } };

/** One league's format (what the pages route on). Not retried: a failure falls back to lock-in in useActiveFormat. */
export function useLeagueFormat(key: string | null | undefined) {
  return useQuery({
    queryKey: ["nba-format", key],
    queryFn: () => api.nbaFormat(key!),
    enabled: !!key,
    staleTime: 5 * 60_000,
    retry: false,
  });
}

export interface ActiveFormat {
  /** The league the advice pages run against (null: none saved, or not a basketball page). */
  key: string | null;
  /** The format used for routing: the league's, else the last one seen for it, else null while unknown. */
  id: NbaFormatId | null;
  data: NbaFormatResponse | undefined;
  /** Still asking, with nothing remembered: pages fall back to the lock-in set meanwhile. */
  pending: boolean;
}

/**
 * The format of the active basketball league. The id is remembered per league in localStorage, so the sidebar does not
 * flash the wrong pages on a reload. Football leagues have no format (id null).
 */
export function useActiveFormat(): ActiveFormat {
  const { sport, scoring, leagues } = useApp();
  const key = sport.id === "nba" ? (scoring.kind === "league" ? scoring.value : leagues[0]?.key ?? null) : null;
  const q = useLeagueFormat(key);
  const id = q.data?.format ?? (key ? (lsGet(LS_FMT + key) as NbaFormatId | null) : null);
  useEffect(() => {
    if (key && q.data) { try { localStorage.setItem(LS_FMT + key, q.data.format); } catch { /* storage unavailable */ } }
  }, [key, q.data]);
  return { key, id: q.isError ? "lockin" : id, data: q.data, pending: !!key && q.isLoading && !id };
}
