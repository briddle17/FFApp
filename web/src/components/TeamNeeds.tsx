import type { NeedsResponse, RosterRole, TeamNeeds } from "@/lib/types";
import { pct, pts } from "@/lib/format";
import { cn } from "@/lib/cn";
import { Badge, Card } from "@/components/ui/Card";
import { PositionChip } from "@/components/player";
import { useIsPhone } from "@/lib/useMedia";

const POS = ["QB", "RB", "WR", "TE"];

export const ROLE_LABEL: Record<RosterRole, string> = {
  starter: "starter", flex: "flex", superflex: "superflex", bench: "bench",
};

/** Rank colour: top quarter good, bottom third bad. */
function rankTone(rank: number, n: number): "good" | "bad" | "neutral" {
  if (rank <= Math.max(Math.floor(n / 4), 1)) return "good";
  if (rank > n - Math.ceil(n / 3)) return "bad";
  return "neutral";
}

const ordinal = (n: number) => `${n}${["th", "st", "nd", "rd"][(n % 100 > 10 && n % 100 < 14) || n % 10 > 3 ? 0 : n % 10]}`;

/** Compact strengths / needs / surplus for one team. */
export function NeedsCard({ team, nTeams, title, className }: { team: TeamNeeds; nTeams: number; title?: string; className?: string }) {
  const surplus = team.surplus
    .map((id) => team.players.find((p) => p.player_id === id))
    .filter((p): p is NonNullable<typeof p> => !!p)
    .slice(0, 4);
  const flex = Object.entries(team.flex_mix).filter(([, v]) => v > 0.05).sort((a, b) => b[1] - a[1]);
  return (
    <Card className={cn("space-y-3 !p-3 sm:!p-4", className)}>
      <div className="flex flex-wrap items-center gap-2">
        <h4 className="min-w-0 truncate text-[14px] font-semibold">{title ?? team.name}</h4>
        <span className="num text-[12px] text-muted" title="Projected starting-lineup points per remaining week">{pts(team.lineup_ppw)} pts/wk</span>
        <span className="ml-auto flex flex-wrap gap-1">
          {team.needs.map((p) => <Badge key={p} tone="bad" title="An average starter here adds more to this lineup than to most teams'">Needs {p}</Badge>)}
          {team.strengths.map((p) => <Badge key={p} tone="good" title="Top-quarter starters at this position">Strong {p}</Badge>)}
        </span>
      </div>
      <table className="w-full text-[12px]">
        <thead>
          <tr className="text-left text-[11px] uppercase tracking-wide text-subtle">
            <th className="pb-1 font-medium">Pos</th>
            <th className="pb-1 text-right font-medium" title="Points per week from this position's starters, flex and superflex included">Pts/wk</th>
            <th className="pb-1 text-right font-medium" title="League rank of those points">Rank</th>
            <th className="pb-1 text-right font-medium" title="Points per week a league-median starter at this position would add to this lineup (positional value for this roster)">Upgrade</th>
            <th className="pb-1 text-right font-medium" title="Points per week lost if the top player here went down for the season">If top hurt</th>
          </tr>
        </thead>
        <tbody className="num">
          {POS.map((p) => {
            const x = team.positions[p];
            if (!x) return null;
            const tone = rankTone(x.rank, nTeams);
            return (
              <tr key={p} className="border-t border-line">
                <td className="py-1"><PositionChip position={p} /> <span className="text-subtle">x{x.starters.toFixed(1)}</span></td>
                <td className="py-1 text-right">{pts(x.starter_ppw)}</td>
                <td className={cn("py-1 text-right font-semibold", tone === "good" ? "text-good" : tone === "bad" ? "text-bad" : "")}>{ordinal(x.rank)}</td>
                <td className={cn("py-1 text-right", x.need >= 0.5 ? "font-semibold text-bad" : "text-muted")}>+{pts(x.upgrade_ppw)}</td>
                <td className="py-1 text-right text-muted">-{pts(x.fragility_ppw)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
      <div className="space-y-1 text-[12px] text-muted">
        {flex.length > 0 && (
          <p title="Which positions fill this team's flex slots over the remaining weeks">
            Flex: {flex.map(([p, v]) => `${p} ${pct(v)}`).join(" · ")}
          </p>
        )}
        <p title="Valuable players this lineup barely needs: worth half their market value or less to this team. The pieces it can most easily give up.">
          Can spare: {surplus.length ? surplus.map((p) => `${p.name} (${ROLE_LABEL[p.role]})`).join(", ") : "nobody obvious"}
        </p>
      </div>
    </Card>
  );
}

/** League-wide grid: every team's rank at each position, needs and surplus. */
export function NeedsTable({ data }: { data: NeedsResponse }) {
  const n = data.n_teams;
  const teams = [...data.teams].sort((a, b) => b.lineup_ppw - a.lineup_ppw);
  const phone = useIsPhone();
  if (phone) {
    // Phones: one card per team (the same card the Trade page uses) instead of a seven-column grid.
    return (
      <ul className="space-y-3" aria-label="Team needs">
        {teams.map((t) => <li key={t.team_id}><NeedsCard team={t} nTeams={n} className={t.team_id === data.my_team_id ? "border-accent/50 bg-accent-soft/40" : undefined} /></li>)}
      </ul>
    );
  }
  return (
    <div className="overflow-x-auto" tabIndex={0} role="region" aria-label="Team needs, scrolls sideways">
      <table className="w-full min-w-[640px] text-[13px]">
        <thead>
          <tr className="text-left text-[11px] uppercase tracking-wide text-subtle">
            <th className="pb-2 font-medium">Team</th>
            <th className="pb-2 text-right font-medium" title="Projected starting-lineup points per remaining week">Pts/wk</th>
            {POS.map((p) => <th key={p} className="pb-2 text-center font-medium" title={`${p} starters' points per week and league rank`}>{p}</th>)}
            <th className="pb-2 font-medium">Needs</th>
            <th className="pb-2 font-medium" title="Valuable players the lineup barely needs">Can spare</th>
          </tr>
        </thead>
        <tbody>
          {teams.map((t) => (
            <tr key={t.team_id} className={cn("border-t border-line", t.team_id === data.my_team_id && "bg-accent-soft/40")}>
              <td className="max-w-[180px] truncate py-1.5 pr-2 font-semibold">{t.name}</td>
              <td className="num py-1.5 pr-2 text-right">{pts(t.lineup_ppw)}</td>
              {POS.map((p) => {
                const x = t.positions[p];
                const tone = x ? rankTone(x.rank, n) : "neutral";
                return (
                  <td key={p} className="py-1.5 text-center">
                    {x && (
                      <span className={cn("num inline-block min-w-[3.5rem] rounded px-1.5 py-0.5 text-[12px]",
                        tone === "good" ? "bg-good-soft text-good" : tone === "bad" ? "bg-bad-soft text-bad" : "text-muted")}
                        title={`${pts(x.starter_ppw)} pts/wk, ${ordinal(x.rank)} of ${n}; an average starter would add ${pts(x.upgrade_ppw)}/wk`}>
                        {ordinal(x.rank)} <span className="text-[11px]">{pts(x.starter_ppw)}</span>
                      </span>
                    )}
                  </td>
                );
              })}
              <td className="py-1.5 pr-2">
                <span className="flex flex-wrap gap-1">{t.needs.length ? t.needs.map((p) => <Badge key={p} tone="bad">{p}</Badge>) : <span className="text-subtle">–</span>}</span>
              </td>
              <td className="max-w-[240px] truncate py-1.5 text-[12px] text-muted">
                {t.surplus.map((id) => t.players.find((p) => p.player_id === id)?.name).filter(Boolean).slice(0, 3).join(", ") || "–"}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
