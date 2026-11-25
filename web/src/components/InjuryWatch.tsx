import { useEffect, useMemo, useSyncExternalStore } from "react";
import { useQueries } from "@tanstack/react-query";
import { BellRing } from "lucide-react";
import { useApp } from "@/app/context";
import { useInjuries } from "@/app/injuries";
import { api } from "@/lib/api";
import { playsPct, seenStore, statusKey, type InjuryInfo } from "@/lib/injury";
import { Button } from "@/components/ui/Button";
import { PositionChip } from "@/components/player";
import { InjuryChip, InjuryStamp } from "@/components/injury";

/**
 * Today / lineup: "Injury news updated N min ago" and, for players on your rosters, what changed since you last
 * looked. The last-seen status of every rostered player is kept in localStorage (see lib/injury.ts); the banner stays
 * until you press "Got it", so a reload does not hide news you have not read. Rosters come from the optimizer answers,
 * which the Optimizer page uses too (same query key, so no extra work when both are open).
 */
export function InjuryWatch() {
  const { sport, leagues, season, week } = useApp();
  const inj = useInjuries();
  const seen = useSyncExternalStore(seenStore.subscribe, seenStore.get, seenStore.get);
  const results = useQueries({
    queries: leagues.map((l) => ({
      queryKey: ["optimizer", sport.id, l.key, null, season, week],
      queryFn: () => api.optimizer(sport.id, l.key, null, { season, week }),
      staleTime: 5 * 60_000,
      retry: false,
      enabled: sport.id === "nfl",
    })),
  });
  const loaded = results.length > 0 && results.every((r) => r.isSuccess);

  /** Every rostered player (any league) with the status shown now, from the same answers that list the rosters. */
  const roster = useMemo(() => {
    const m = new Map<string, { name: string; position: string; info: InjuryInfo | null }>();
    for (const r of results) for (const p of r.data?.roster ?? []) m.set(p.player_id, { name: p.name, position: p.position, info: p.injury_info ?? null });
    return m;
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [results.map((r) => r.dataUpdatedAt).join(",")]);

  const now = useMemo(() => {
    const s: Record<string, string> = {};
    for (const [id, p] of roster) s[id] = statusKey(p.info);
    return s;
  }, [roster]);

  // First visit: nothing to compare with yet, so remember what is true now.
  useEffect(() => { if (loaded && inj.ready && seen === null) seenStore.commit(now); }, [loaded, inj.ready, seen, now]);

  const changes = [...inj.changed.values()].filter((c) => roster.has(c.id));
  return (
    <div className="space-y-3">
      <InjuryStamp />
      {changes.length > 0 && (
        <section aria-label="Injury news changed" className="rounded-xl border border-warn/40 bg-warn-soft p-3.5 text-[13px]">
          <div className="flex items-start gap-2.5">
            <BellRing className="mt-0.5 size-4 shrink-0 text-warn" aria-hidden />
            <div className="min-w-0 flex-1">
              <strong>Changed since you last looked</strong>
              <ul className="mt-1.5 space-y-1.5">
                {changes.map((c) => {
                  const p = roster.get(c.id)!;
                  const pct = p.info ? playsPct(p.info) : null;
                  return (
                    <li key={c.id} className="flex flex-wrap items-center gap-x-2 gap-y-1">
                      <PositionChip position={p.position} />
                      <span className="font-semibold">{p.name}</span>
                      <span className="text-muted">{c.from || "Healthy"} &rarr;</span>
                      {c.to ? <InjuryChip info={p.info} /> : <span className="font-medium text-good">Healthy</span>}
                      {pct !== null && <span className="num text-muted">Plays: {pct}%</span>}
                    </li>
                  );
                })}
              </ul>
            </div>
            <Button size="sm" className="shrink-0" onClick={() => seenStore.commit({ ...(seenStore.get()?.s ?? {}), ...now })}>Got it</Button>
          </div>
        </section>
      )}
    </div>
  );
}
