import { ArrowLeftRight } from "lucide-react";
import { EmptyState } from "@/components/ui/States";

/** Empty state: how to use the page and what it measures. */
export function Intro() {
  return (
    <EmptyState icon={<ArrowLeftRight className="size-5" aria-hidden />} title="Build a trade to see what it does">
      Pick a trade partner, then tick the players you would give (left) and get (right). Both rosters are re-optimized for every remaining week before and after the trade, so a stud you can start beats two bench players. Before and after season sims share random numbers, so the deltas are the trade's effect, not noise. Results take about 5 seconds.
    </EmptyState>
  );
}

export function Method() {
  return (
    <p className="text-[12px] text-subtle">
      Lineups are re-optimized every remaining week for both teams, and the before and after sims share random numbers. Value is rest-of-season points over the starter line; market is FantasyCalc trade value.
    </p>
  );
}
