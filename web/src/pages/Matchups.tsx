import { useMemo } from "react";
import { useSearchParams } from "react-router-dom";
import { AlertTriangle, Link2, Swords } from "lucide-react";
import { Link } from "react-router-dom";
import { useApp } from "@/app/context";
import { useLeague, useLeagueChoice } from "@/app/hooks";
import { useTitle } from "@/lib/useTitle";
import { Badge } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { Segmented, Select } from "@/components/ui/Form";
import { CardSkeleton, EmptyState, ErrorState } from "@/components/ui/States";
import { PageHeader } from "@/components/ui/PageHeader";
import { MatchupCard } from "@/components/MatchupCard";
import { CustomMatchup } from "./matchups/CustomMatchup";

export default function Matchups() {
  useTitle("Matchups");
  const { leagues, season, week } = useApp();
  const [params, setParams] = useSearchParams();
  const tab = params.get("tab") === "custom" ? "custom" : "league";
  const league = useLeagueChoice(params.get("lg"));
  const q = useLeague(tab === "league" ? league?.key : null);

  const set = (k: string, v: string | null) =>
    setParams((p) => { const n = new URLSearchParams(p); if (v === null) n.delete(k); else n.set(k, v); return n; }, { replace: true });

  const mine = useMemo(() => q.data?.matchups.filter((m) => m.is_mine) ?? [], [q.data]);
  const others = useMemo(() => q.data?.matchups.filter((m) => !m.is_mine) ?? [], [q.data]);

  return (
    <div className="fade-in">
      <PageHeader
        icon={<Swords className="size-5" aria-hidden />}
        title="Matchups"
        description="Win chance comes from 20,000 simulated games that account for how teammates' and opponents' scores move together."
        meta={<Badge>{season} &middot; Week {week}</Badge>}
        actions={
          <Segmented
            label="Matchup mode" value={tab} onChange={(v) => set("tab", v === "custom" ? "custom" : null)}
            options={[{ value: "league", label: "My leagues" }, { value: "custom", label: "Custom" }]}
          />
        }
      />

      {tab === "custom" ? (
        <CustomMatchup />
      ) : leagues.length === 0 ? (
        <EmptyState
          icon={<Link2 className="size-5" aria-hidden />}
          title="No saved leagues"
          action={<Link to="/leagues"><Button variant="primary">Connect a league</Button></Link>}
        >
          Connect a league to see every matchup this week, or switch to Custom to build any two lineups by hand.
        </EmptyState>
      ) : (
        <>
          <div className="mb-4 flex flex-wrap items-center gap-2">
            <Select label="League" value={league?.key ?? ""} onChange={(e) => set("lg", e.target.value)} className="w-full sm:w-72">
              {leagues.map((l) => <option key={l.key} value={l.key}>{l.name}</option>)}
            </Select>
            {q.data && (
              <>
                <Badge tone="accent">{q.data.scoring}</Badge>
                {q.data.unmapped.length > 0 && (
                  <Badge tone="warn" title={`Not modeled: ${q.data.unmapped.join(", ")}`}>
                    <AlertTriangle className="size-3" aria-hidden />{q.data.unmapped.length} scoring rules not modeled
                  </Badge>
                )}
              </>
            )}
          </div>
          {q.isLoading && <div className="grid gap-4 xl:grid-cols-2"><CardSkeleton rows={5} /><CardSkeleton rows={5} /></div>}
          {q.isError && <ErrorState error={q.error} onRetry={() => q.refetch()} title="Could not load this league" />}
          {q.data && (
            <div className="space-y-4">
              {mine.map((m) => <MatchupCard key={`${m.a.team_id}-${m.b.team_id}`} m={m} defaultOpen />)}
              {others.length > 0 && (
                <>
                  <h2 className="pt-2 text-[13px] font-semibold uppercase tracking-wide text-muted">Around the league</h2>
                  <div className="grid items-start gap-4 xl:grid-cols-2">
                    {others.map((m) => <MatchupCard key={`${m.a.team_id}-${m.b.team_id}`} m={m} />)}
                  </div>
                </>
              )}
              {q.data.matchups.length === 0 && <EmptyState title="No matchups this week">This league has no games scheduled for week {week}.</EmptyState>}
            </div>
          )}
        </>
      )}
    </div>
  );
}
