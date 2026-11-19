import { createContext, useContext, useMemo, useSyncExternalStore, type ReactNode } from "react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { diffSeen, seenStore, statusKey, type InjuryChange, type InjuryInfo } from "@/lib/injury";
import { useApp } from "./context";

/**
 * Football injury news for every page: one read of the projections (they carry `injury_info` for every player with a
 * report) shared through context, so a player row anywhere can show his status without its own request. The same query
 * key as useProjections, so it costs nothing extra when that page is open. Refreshes every 5 minutes while the app is
 * open, and `updatedAt` says how old the feed itself is.
 * Basketball: nothing is fetched here and every lookup is empty (its pages use their own injury fields).
 */
interface Injuries {
  /** player_id -> injury news block. */
  byId: Map<string, InjuryInfo>;
  /** When the injury feed was last fetched (UTC ISO), or null if unknown. */
  updatedAt: string | null;
  /** True once the first answer is in. */
  ready: boolean;
  /** Players whose status differs from the last time the person dismissed the "changed" banner. */
  changed: Map<string, InjuryChange>;
}

const EMPTY: Injuries = { byId: new Map(), updatedAt: null, ready: false, changed: new Map() };
const Ctx = createContext<Injuries>(EMPTY);

export function InjuryProvider({ children }: { children: ReactNode }) {
  const { sport, ctx, ctxKey } = useApp();
  const nfl = sport.id === "nfl";
  const q = useQuery({
    queryKey: ["projections", ctxKey],
    queryFn: () => api.projections(sport.id, ctx),
    enabled: nfl,
    placeholderData: keepPreviousData,
    staleTime: 5 * 60_000,
    refetchInterval: nfl ? 5 * 60_000 : false,
  });
  const seen = useSyncExternalStore(seenStore.subscribe, seenStore.get, seenStore.get);
  const data = nfl ? q.data : undefined;
  const value = useMemo<Injuries>(() => {
    if (!data) return EMPTY;
    const byId = new Map<string, InjuryInfo>();
    for (const p of data.players) if (p.injury_info) byId.set(p.player_id, p.injury_info);
    const changed = new Map(diffSeen(seen, (id) => statusKey(byId.get(id))).map((c) => [c.id, c]));
    return { byId, updatedAt: data.injury_updated_at ?? null, ready: true, changed };
  }, [data, seen]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export const useInjuries = () => useContext(Ctx);

/** One player's injury block (null when healthy or when the sport has none). */
export const useInjury = (id: string | null | undefined): InjuryInfo | null => useContext(Ctx).byId.get(id ?? "") ?? null;
