import type { AcceptPlayer, TradeResponse } from "@/lib/types";
import { dOdds, dProb, dPts, PROB_EPS } from "./fmt";

export type Goal = "now" | "ros";

/** "Name (starter)": how the other team would use a player it receives. */
const rolePhrase = (p: AcceptPlayer) => `${p.name ?? "?"} (${p.role})`;
export type Polarity = "good" | "bad" | "flat";

export interface VerdictText {
  headline: string;
  tone: "good" | "bad" | "warn" | "neutral";
  partner: string;
  partnerTone: "good" | "bad" | "warn";
}

const lower = (s: string) => s.charAt(0).toLowerCase() + s.slice(1);

/** Rest-of-season polarity: title odds decide; lineup points break ties. */
export function restPolarity(v: TradeResponse["verdict"]): Polarity {
  if (Math.abs(v.title_delta) >= 0.001) return v.title_delta > 0 ? "good" : "bad";
  if (Math.abs(v.ros_points_delta) >= 0.5) return v.ros_points_delta > 0 ? "good" : "bad";
  return "flat";
}

export function weekPolarity(v: TradeResponse["verdict"]): Polarity | null {
  const d = v.this_week_win_delta;
  if (d === null) return null;
  return Math.abs(d) < PROB_EPS * 10 ? "flat" : d > 0 ? "good" : "bad";
}

function weekClause(v: TradeResponse["verdict"], p: Polarity): string {
  const d = dProb(v.this_week_win_delta);
  if (p === "good") return `Helps you win this week (${d} win prob)`;
  if (p === "bad") return `Hurts your odds this week (${d} win prob)`;
  return "Doesn't move this week's win odds";
}

function restClause(v: TradeResponse["verdict"], p: Polarity): string {
  const detail = `${dPts(v.ros_points_delta)} lineup pts, ${dOdds(v.title_delta)} title odds`;
  if (p === "good") return `Better for you the rest of the way (${detail})`;
  if (p === "bad") return `Worse for you the rest of the way (${detail})`;
  return `Changes little for the rest of the season (${detail})`;
}

export function buildVerdict(t: TradeResponse, goal: Goal): VerdictText {
  const v = t.verdict;
  const wp = weekPolarity(t.verdict);
  const rp = restPolarity(v);

  const first = goal === "now" && wp !== null ? "week" : "rest";
  const clauses: [string, Polarity][] = [];
  const week: [string, Polarity] | null = wp === null ? null : [weekClause(v, wp), wp];
  const rest: [string, Polarity] = [restClause(v, rp), rp];
  if (first === "week" && week) clauses.push(week, rest);
  else if (week) clauses.push(rest, week);
  else clauses.push(rest);

  let headline = clauses[0][0];
  if (clauses.length > 1) {
    const [a, b] = [clauses[0][1], clauses[1][1]];
    const same = a === b || a === "flat" || b === "flat";
    headline += same ? ` and ${lower(clauses[1][0])}` : ` but ${lower(clauses[1][0])}`;
  }

  const flags = v.flags;
  const tone: VerdictText["tone"] = flags.includes("bad_for_you") ? "bad"
    : flags.includes("win_win") ? "good"
    : flags.includes("win_now_costs_later") || flags.includes("costs_now_helps_later") ? "warn"
    : (goal === "now" ? wp : rp) === "good" ? "good" : (goal === "now" ? wp : rp) === "bad" ? "bad" : "neutral";

  // Partner acceptance, with the reason.
  const name = t.team_names[t.partner] ?? "The other manager";
  const edge = Math.round(Math.abs(v.market_edge) * 100);
  const market = edge < 2 ? "the market calls it even"
    : v.market_edge > 0 ? `the market favors you by ${edge}%` : `the market favors them by ${edge}%`;
  const theirs = `their lineup ${dPts(v.partner_ros_points_delta)} pts rest of season, ${dOdds(v.partner_title_delta)} title odds`;
  const lead = v.partner_likely === "yes" ? `${name} would likely accept`
    : v.partner_likely === "maybe" ? `${name} might accept` : `${name} would likely decline`;
  const acc = t.acceptance?.[t.partner];
  const roster = acc
    ? `; for their roster it's worth ${acc.ratio.toFixed(2)}x what they give (they get ${acc.gets.map(rolePhrase).join(", ") || "nobody"})`
    : "";

  return {
    headline, tone,
    partner: `${lead}: ${theirs}${roster}; ${market}.`,
    partnerTone: v.partner_likely === "yes" ? "good" : v.partner_likely === "maybe" ? "warn" : "bad",
  };
}
