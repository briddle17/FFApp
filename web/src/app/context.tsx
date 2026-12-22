import { createContext, useCallback, useContext, useEffect, useMemo, type ReactNode } from "react";
import { useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { api, type Ctx } from "@/lib/api";
import type { LeagueSetting, Settings, Sport } from "@/lib/types";
import { ErrorState } from "@/components/ui/States";
import { Skeleton } from "@/components/ui/Card";

/**
 * Global app context: active sport (from the URL path), season, week and scoring source.
 * Season/week/scoring live in URL search params (shareable links), fall back to localStorage (scoring only,
 * since a stale week would be misleading) and finally to defaults from /api/sports + /api/settings.
 */

export type ScoringSel = { kind: "preset"; value: string } | { kind: "league"; value: string };

export interface AppState {
  sports: Sport[];
  sport: Sport;
  settings: Settings;
  /** Saved leagues for the active sport. */
  leagues: LeagueSetting[];
  defaultLeague: LeagueSetting | null;
  season: number;
  week: number;
  setSeason(n: number): void;
  setWeek(n: number): void;
  scoring: ScoringSel;
  setScoring(s: ScoringSel): void;
  scoringLabel: string;
  /** Context in the shape the API client expects. */
  ctx: Ctx;
  /** Stable string for query keys. */
  ctxKey: string;
  setSport(id: string): void;
  /** Absolute app path, carrying season/week/scoring along. */
  href(path: string, extra?: Record<string, string | null | undefined>): string;
  /** Path within the active sport: sportHref("players/123") -> /nfl/players/123?... */
  sportHref(rel: string, extra?: Record<string, string | null | undefined>): string;
  color(position: string | null | undefined): string;
}

const Ctx_ = createContext<AppState | null>(null);
const CARRY = ["season", "week", "scoring", "league"] as const;
const LS_SCORING = "ff.scoring";
const LS_SPORT = "ff.sport";

function ls(key: string): string | null {
  try { return localStorage.getItem(key); } catch { return null; }
}
function lsSet(key: string, v: string) {
  try { localStorage.setItem(key, v); } catch { /* storage unavailable */ }
}
const clamp = (n: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, n));

export function AppProvider({ children }: { children: ReactNode }) {
  const sportsQ = useQuery({ queryKey: ["sports"], queryFn: api.sports, staleTime: 3600_000 });
  const settingsQ = useQuery({ queryKey: ["settings"], queryFn: api.settings, staleTime: 60_000 });

  if (sportsQ.isError || settingsQ.isError) {
    return (
      <div className="mx-auto max-w-lg p-6 pt-24">
        <ErrorState
          title="Cannot load FantasyProjections"
          error={sportsQ.error ?? settingsQ.error}
          onRetry={() => { void sportsQ.refetch(); void settingsQ.refetch(); }}
        />
      </div>
    );
  }
  if (!sportsQ.data || !settingsQ.data) {
    return (
      <div className="mx-auto max-w-lg space-y-3 p-6 pt-24" aria-busy aria-label="Loading">
        <Skeleton className="h-8 w-40" />
        <Skeleton className="h-24" />
        <Skeleton className="h-24" />
      </div>
    );
  }
  return <Resolved sports={sportsQ.data} settings={settingsQ.data}>{children}</Resolved>;
}

function Resolved({ sports, settings, children }: { sports: Sport[]; settings: Settings; children: ReactNode }) {
  const location = useLocation();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();

  const first = location.pathname.split("/")[1];
  // Global pages (/leagues) have no sport in the path: ?sport=, then the last sport page visited, then the only
  // sport that has saved leagues, then the first sport.
  const withLeagues = [...new Set(settings.leagues.map((l) => l.sport))];
  const sport =
    sports.find((s) => s.id === first) ?? sports.find((s) => s.id === params.get("sport")) ?? sports.find((s) => s.id === ls(LS_SPORT)) ??
    (withLeagues.length === 1 ? sports.find((s) => s.id === withLeagues[0]) : undefined) ?? sports[0];
  useEffect(() => { if (sports.some((s) => s.id === first)) lsSet(LS_SPORT, first); }, [sports, first]);
  const leagues = useMemo(() => settings.leagues.filter((l) => l.sport === sport.id), [settings, sport.id]);
  const defaultLeague = leagues.find((l) => l.key === settings.default) ?? null;

  const season = clamp(Number(params.get("season")) || sport.season, sport.first_season, sport.season);
  const week = clamp(Number(params.get("week")) || sport.week, 1, sport.max_week);

  const scoring = useMemo<ScoringSel>(() => {
    // `?league=` is the one league choice. `?lg=` was the name pages used before: still read, rewritten below.
    const lp = params.get("league") ?? params.get("lg");
    const sp = params.get("scoring");
    if (lp && leagues.some((l) => l.key === lp)) return { kind: "league", value: lp };
    if (sp && sport.scoring_presets.includes(sp)) return { kind: "preset", value: sp };
    try {
      const stored = JSON.parse(ls(LS_SCORING) ?? "null") as ScoringSel | null;
      if (stored?.kind === "league" && leagues.some((l) => l.key === stored.value)) return stored;
      if (stored?.kind === "preset" && sport.scoring_presets.includes(stored.value)) return stored;
    } catch { /* ignore corrupt value */ }
    if (defaultLeague) return { kind: "league", value: defaultLeague.key };
    return { kind: "preset", value: sport.scoring_presets[0] };
  }, [params, leagues, sport, defaultLeague]);

  // Old links (?lg=KEY) become ?league=KEY once, so the address bar and the header agree.
  const legacyLg = params.get("lg");
  useEffect(() => {
    if (!legacyLg) return;
    setParams((prev) => {
      const n = new URLSearchParams(prev);
      n.delete("lg");
      if (!n.get("league") && leagues.some((l) => l.key === legacyLg)) n.set("league", legacyLg);
      return n;
    }, { replace: true });
  }, [legacyLg, leagues, setParams]);

  const patch = useCallback(
    (changes: Record<string, string | null>) => {
      setParams((prev) => {
        const n = new URLSearchParams(prev);
        for (const [k, v] of Object.entries(changes)) { if (v === null) n.delete(k); else n.set(k, v); }
        return n;
      }, { replace: true });
    },
    [setParams],
  );

  const carried = useMemo(() => {
    const out: Record<string, string> = {};
    for (const k of CARRY) { const v = params.get(k); if (v) out[k] = v; }
    return out;
  }, [params]);

  const href = useCallback(
    (path: string, extra?: Record<string, string | null | undefined>) => {
      const q = new URLSearchParams(carried);
      for (const [k, v] of Object.entries(extra ?? {})) { if (v === null || v === undefined) q.delete(k); else q.set(k, v); }
      const s = q.toString();
      return s ? `${path}?${s}` : path;
    },
    [carried],
  );

  const value = useMemo<AppState>(() => {
    const leagueName = scoring.kind === "league" ? leagues.find((l) => l.key === scoring.value)?.name ?? scoring.value : null;
    const ctx: Ctx = {
      season, week,
      scoring: scoring.kind === "preset" ? scoring.value : null,
      league: scoring.kind === "league" ? scoring.value : null,
    };
    return {
      sports, sport, settings, leagues, defaultLeague, season, week, scoring, ctx,
      ctxKey: `${sport.id}|${season}|${week}|${scoring.kind}:${scoring.value}`,
      scoringLabel: leagueName ?? scoring.value,
      setSeason: (n) => patch({ season: String(clamp(n, sport.first_season, sport.season)) }),
      setWeek: (n) => patch({ week: String(clamp(n, 1, sport.max_week)) }),
      setScoring: (s) => {
        lsSet(LS_SCORING, JSON.stringify(s));
        // Team / owner / drop / trade picks belong to one league: another league's ids would be wrong.
        const switched = s.kind === "league" && !(scoring.kind === "league" && scoring.value === s.value);
        const reset: Record<string, string | null> = switched ? { team: null, drop: null, owner: null, partner: null, give: null, get: null, ids: null, slot: null } : {};
        patch(s.kind === "league" ? { league: s.value, scoring: null, ...reset } : { scoring: s.value, league: null });
      },
      setSport: (id) => {
        lsSet(LS_SPORT, id);
        const target = sports.find((x) => x.id === id);
        // /<sport> is the Home route, which picks the first page for the league's format (basketball) or Today (football).
        navigate(href(`/${target ? id : sports[0].id}`, { league: null, scoring: null }));
      },
      href,
      sportHref: (rel, extra) => href(`/${sport.id}/${rel}`, extra),
      color: (pos) => (pos && sport.position_colors[pos]) || "#94a3b8",
    };
  }, [sports, sport, settings, leagues, defaultLeague, season, week, scoring, patch, navigate, href]);

  return <Ctx_.Provider value={value}>{children}</Ctx_.Provider>;
}

export function useApp(): AppState {
  const v = useContext(Ctx_);
  if (!v) throw new Error("useApp must be used inside <AppProvider>");
  return v;
}
