import type { InjuryInfo } from "./injury";
import type {
  AlertsResponse, AnalysisResponse, ChangesResponse, CustomMatchupResponse, DuelResponse, LeagueDetail, LeagueIn, LeagueLookupItem, ModelReport,
  EspnLookupResponse, NbaBBBoardResponse, NbaBBTeamResponse, NbaBBWaiversResponse, NbaCatsLineupResponse, NbaCatsMatchupResponse,
  NbaCatsWaiversResponse, NbaFormatBody, NbaFormatResponse, NbaPointsMatchupResponse,
  NbaLockIn, NbaLockResponse, NbaLockinResponse, NbaUndoLockResponse, NbaMatchupResponse, NbaWaiversResponse, NeedsResponse,
  OptimizerResponse, PlayerDetail, PlayerHistoryResponse, PlayoffLensResponse, ProjectionsResponse, RostersResponse, Settings, Sport, TradeFindIn, TradeFindResponse, TradeIn, TradeResponse,
  ReceiptsBaselineResponse, ReceiptsResponse, StreamCost, StreamingResponse, TodayResponse, ValuesResponse, WaiversResponse,
} from "./types";

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(path, {
      ...init,
      headers: { ...(init?.body ? { "Content-Type": "application/json" } : {}), ...init?.headers },
    });
  } catch {
    throw new ApiError(0, "Could not reach the API. Is the server running on port 8000?");
  }
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`;
    try {
      const body = await res.json();
      if (typeof body?.detail === "string") detail = body.detail;
      else if (Array.isArray(body?.detail)) detail = body.detail.map((d: { msg?: string }) => d.msg).join("; ");
    } catch {
      /* non-JSON error body */
    }
    throw new ApiError(res.status, detail);
  }
  return res.json() as Promise<T>;
}

function qs(params: Record<string, string | number | null | undefined>): string {
  const u = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== null && v !== undefined && v !== "") u.set(k, String(v));
  const s = u.toString();
  return s ? `?${s}` : "";
}

/** Scoring selection sent to the API: a preset name or a saved league key (league wins server-side). */
export interface Ctx {
  season: number;
  week: number;
  scoring?: string | null;
  league?: string | null;
}
const ctxParams = (c: Ctx) => ({
  season: c.season,
  week: c.week,
  scoring: c.league ? null : c.scoring,
  league: c.league,
});

export const api = {
  sports: () => request<Sport[]>("/api/sports"),
  settings: () => request<Settings>("/api/settings"),
  patchSettings: (body: { sleeper_username?: string; default?: string }) =>
    request<Settings>("/api/settings", { method: "PATCH", body: JSON.stringify(body) }),
  addLeague: (body: LeagueIn) => request<Settings>("/api/leagues", { method: "POST", body: JSON.stringify(body) }),
  deleteLeague: (key: string) => request<Settings>(`/api/leagues/${encodeURIComponent(key)}`, { method: "DELETE" }),
  refresh: () => request<{ ok: boolean }>("/api/refresh", { method: "POST" }),

  projections: (sport: string, c: Ctx) => request<ProjectionsResponse>(`/api/${sport}/projections${qs(ctxParams(c))}`),
  /** Football only: the injury blocks by player id (no projections table), for the chips on every page. */
  injuries: (c: Pick<Ctx, "season" | "week">) =>
    request<{ season: number; week: number; injury_updated_at: string | null; players: Record<string, InjuryInfo> }>(
      `/api/nfl/injuries${qs({ season: c.season, week: c.week })}`),
  player: (sport: string, id: string, c: Ctx) =>
    request<PlayerDetail>(`/api/${sport}/players/${encodeURIComponent(id)}${qs(ctxParams(c))}`),
  lookup: (sport: string, username: string, season?: number) =>
    request<LeagueLookupItem[]>(`/api/${sport}/leagues/lookup${qs({ username, season })}`),
  league: (sport: string, key: string, c: Pick<Ctx, "season" | "week">) =>
    request<LeagueDetail>(`/api/${sport}/leagues/${encodeURIComponent(key)}${qs(c)}`),
  optimizer: (sport: string, key: string, teamId: string | null, c: Pick<Ctx, "season" | "week">) =>
    request<OptimizerResponse>(
      `/api/${sport}/leagues/${encodeURIComponent(key)}/optimizer${qs({ team_id: teamId, ...c })}`,
    ),
  duel: (sport: string, key: string, ids: string[], teamId: string | null, slot: number | null, c: Pick<Ctx, "season" | "week">) =>
    request<DuelResponse>(
      `/api/${sport}/leagues/${encodeURIComponent(key)}/duel${qs({ ids: ids.join(","), team_id: teamId, slot, ...c })}`,
    ),
  /** `since`: ISO time to compare against (server default: 24 hours ago). `league` narrows to players that matter there. */
  changes: (sport: string, c: Ctx, since: string | null) =>
    request<ChangesResponse>(`/api/${sport}/changes${qs({ ...ctxParams(c), since })}`),
  playerHistory: (sport: string, id: string, c: Ctx) =>
    request<PlayerHistoryResponse>(`/api/${sport}/players/${encodeURIComponent(id)}/history${qs(ctxParams(c))}`),
  playoffs: (sport: string, key: string, teamId: string | null, c: Pick<Ctx, "season" | "week">) =>
    request<PlayoffLensResponse>(`/api/${sport}/leagues/${encodeURIComponent(key)}/playoffs${qs({ team_id: teamId, ...c })}`),
  streaming: (sport: string, key: string, teamId: string | null, position: string | null, cost: StreamCost, c: Pick<Ctx, "season" | "week">) =>
    request<StreamingResponse>(
      `/api/${sport}/leagues/${encodeURIComponent(key)}/streaming${qs({ team_id: teamId, position, cost, ...c })}`,
    ),
  waivers: (sport: string, key: string, teamId: string | null, drop: string, c: Pick<Ctx, "season" | "week">) =>
    request<WaiversResponse>(
      `/api/${sport}/leagues/${encodeURIComponent(key)}/waivers${qs({ team_id: teamId, drop, ...c })}`,
    ),
  customMatchup: (sport: string, body: { a: string[]; b: string[] } & Ctx) =>
    request<CustomMatchupResponse>(`/api/${sport}/matchup`, {
      method: "POST",
      body: JSON.stringify({
        a: body.a,
        b: body.b,
        season: body.season,
        week: body.week,
        scoring: body.league ? null : body.scoring,
        league: body.league ?? null,
      }),
    }),
  analysis: (sport: string, key: string, c: Pick<Ctx, "season" | "week">) =>
    request<AnalysisResponse>(`/api/${sport}/leagues/${encodeURIComponent(key)}/analysis${qs(c)}`),
  values: (sport: string, key: string, c: Pick<Ctx, "season" | "week">) =>
    request<ValuesResponse>(`/api/${sport}/leagues/${encodeURIComponent(key)}/values${qs(c)}`),
  needs: (sport: string, key: string, c: Pick<Ctx, "season" | "week">) =>
    request<NeedsResponse>(`/api/${sport}/leagues/${encodeURIComponent(key)}/needs${qs(c)}`),
  rosters: (sport: string, key: string, c: Pick<Ctx, "season" | "week">) =>
    request<RostersResponse>(`/api/${sport}/leagues/${encodeURIComponent(key)}/rosters${qs(c)}`),
  trade: (sport: string, key: string, body: TradeIn & Pick<Ctx, "season" | "week">) =>
    request<TradeResponse>(`/api/${sport}/leagues/${encodeURIComponent(key)}/trade`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  tradeFind: (sport: string, key: string, body: TradeFindIn & Pick<Ctx, "season" | "week">) =>
    request<TradeFindResponse>(`/api/${sport}/leagues/${encodeURIComponent(key)}/trade/find`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  alerts: (sport: string, refresh = false) => request<AlertsResponse>(`/api/${sport}/alerts${refresh ? "?refresh=true" : ""}`),
  today: (sport: string, key: string, teamId: string | null, c: Pick<Ctx, "season" | "week">) =>
    request<TodayResponse>(`/api/${sport}/leagues/${encodeURIComponent(key)}/today${qs({ team_id: teamId, ...c })}`),
  receipts: (sport: string, key: string, teamId: string | null, c: Pick<Ctx, "season" | "week">) =>
    request<ReceiptsResponse>(`/api/${sport}/leagues/${encodeURIComponent(key)}/receipts${qs({ team_id: teamId, ...c })}`),
  receiptsBaseline: (sport: string, key: string, teamId: string | null, c: Pick<Ctx, "season" | "week">) =>
    request<ReceiptsBaselineResponse>(`/api/${sport}/leagues/${encodeURIComponent(key)}/receipts/baseline${qs({ team_id: teamId, ...c })}`),
  model: (sport: string) => request<ModelReport>(`/api/${sport}/model`),

  /** Basketball lock-in advisor. `roster` defaults to the saved Sleeper username's team; `fresh` skips the 2-minute cache. */
  nbaLockin: (league: string, week: number, fresh = false) =>
    request<NbaLockinResponse>(`/api/nba/lockin${qs({ league, week, fresh: fresh ? "true" : null })}`),
  /** Both teams of this week's matchup side by side, with the by-day timeline. */
  nbaMatchup: (league: string, week: number, fresh = false) =>
    request<NbaMatchupResponse>(`/api/nba/matchup${qs({ league, week, fresh: fresh ? "true" : null })}`),
  /** Free agents ranked for my roster, each with the drops that cost least. */
  nbaWaivers: (league: string, week: number, fresh = false) =>
    request<NbaWaiversResponse>(`/api/nba/waivers${qs({ league, week, fresh: fresh ? "true" : null })}`),
  /** Record a lock made in Sleeper (the API cannot see them). */
  nbaLock: (body: NbaLockIn) =>
    request<NbaLockResponse>("/api/nba/lockin/lock", { method: "POST", body: JSON.stringify(body) }),
  /** Undo a lock recorded with nbaLock (the toast's Undo button). */
  nbaUndoLock: (b: { league: string; player_id: string; game_date: string; week?: number | null }) =>
    request<NbaUndoLockResponse>(`/api/nba/lockin/lock${qs({ league: b.league, player_id: b.player_id, game_date: b.game_date, week: b.week })}`, { method: "DELETE" }),
  // ---- formats: routing, best ball, H2H categories, H2H points (docs/NBA_API.md "Formats")
  /** The league's format as the app routes it: what Sleeper / ESPN say, plus any saved override. */
  nbaFormat: (league: string) => request<NbaFormatResponse>(`/api/nba/leagues/${encodeURIComponent(league)}/format`),
  /** Save (format null clears) the manual override. Sleeper has no categories / best ball for NBA, so this is the only way. */
  nbaSetFormat: (league: string, body: NbaFormatBody) =>
    request<NbaFormatResponse>(`/api/nba/leagues/${encodeURIComponent(league)}/format`, { method: "PUT", body: JSON.stringify(body) }),
  /** Look an ESPN basketball league up before saving it. A POST so the cookies travel in the body, not in a URL the server logs. */
  espnLookup: (leagueId: string, espnS2?: string, swid?: string) =>
    request<EspnLookupResponse>("/api/nba/leagues/espn-lookup", { method: "POST", body: JSON.stringify({ league_id: leagueId, espn_s2: espnS2 || null, swid: swid || null }) }),
  nbaSetTeam: (league: string, teamId: string | null) =>
    request<{ key: string; team_id: string | null }>(`/api/nba/leagues/${encodeURIComponent(league)}/team`, { method: "PUT", body: JSON.stringify({ team_id: teamId }) }),
  catsMatchup: (league: string, week: number, fresh = false) =>
    request<NbaCatsMatchupResponse>(`/api/nba/cats/matchup${qs({ league, week, fresh: fresh ? "true" : null })}`),
  catsLineup: (league: string, week: number, date: string | null, fresh = false) =>
    request<NbaCatsLineupResponse>(`/api/nba/cats/lineup${qs({ league, week, date, fresh: fresh ? "true" : null })}`),
  catsWaivers: (league: string, week: number, fresh = false) =>
    request<NbaCatsWaiversResponse>(`/api/nba/cats/waivers${qs({ league, week, fresh: fresh ? "true" : null })}`),
  bbTeam: (league: string, week: number, fresh = false) =>
    request<NbaBBTeamResponse>(`/api/nba/bestball/team${qs({ league, week, fresh: fresh ? "true" : null })}`),
  bbWaivers: (league: string, week: number, fresh = false) =>
    request<NbaBBWaiversResponse>(`/api/nba/bestball/waivers${qs({ league, week, fresh: fresh ? "true" : null })}`),
  bbBoard: (league: string, week: number) =>
    request<NbaBBBoardResponse>(`/api/nba/bestball/board${qs({ league, week, limit: 150 })}`),
  pointsMatchup: (league: string, week: number, fresh = false) =>
    request<NbaPointsMatchupResponse>(`/api/nba/points/matchup${qs({ league, week, fresh: fresh ? "true" : null })}`),
};
