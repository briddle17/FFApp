"""FAAB advisor: what to bid on a free agent, from what he's worth to you and to everyone else who can bid.

Worth. For every team in the league, the rest-of-season lineup points he adds (simcore.Scorer lineups on the
injury-priced projections, playoff weeks counted drops.PLAYOFF_W times, as the drop advisor does), per
remaining week. A player a team would only bench is worth ~0 to it, so only rivals who would start him
compete. The add is priced without a drop: the player a full roster cuts is almost always a bench body, so
this slightly overstates worth for thin benches.

Willingness to pay. A team would spend share = min(1, worth per week / FULL_PPW) of what it has left. FULL_PPW
is the gain that justifies the whole budget; 20 points per week puts a lead back who adds 4 points a week at
20% and a flex fill-in at 1 point a week at 5%. On the two test leagues the median winning bid this season
was $0-3 of $100 and the biggest $26-36, which a 10-point scale overshot by about 2x. Measuring per remaining
week means a late pickup buys fewer total points for the same share of a budget that is worth less with
fewer weeks left to spend it. This is a judgment call checked against those leagues, not fitted (see
docs/DECISIONS.md).

Rival bids. Not every rival who would start him puts in a claim; managers claim the few players who help
them most. A rival bids with probability activity x min(1, claims / rank) x min(1, worth per week /
ENGAGE_PPW): activity is the share of this season's waiver weeks in which he made a claim, claims how many he
makes in such a week (CLAIMS_DEFAULT / ACTIVITY_DEFAULT without history), and rank where this player sits
among the priced free agents by *his* lineup gain. Those chances are then scaled (never above 1) so the
average priced player draws as many rival claims as claimed players in your league actually drew this season
(rival_rate; RIVAL_RATE_DEFAULT without history). On the test leagues most claimed players drew one claim (the
winner's): 1.2-1.4 claims per player, so 0.2-0.4 rival claims, where an unscaled model expected 4-5 on a
D/ST. A rival who bids does so around his own willingness to pay, with a lognormal spread (BID_SD), and never
above his budget.

Suggestion. Win chance of bid b = product over rivals of (1 - p + p x P(his bid < b)). low / fair / win it are the
smallest whole-dollar bids that reach WIN_LOW / WIN_FAIR / WIN_HIGH, capped at your budget; fair is also
capped at your own willingness to pay, and the result says when that cap binds. Bids ending in 0 or 5 are
bumped by $1: other managers bid round numbers, and beating them costs a dollar (4for4's tactic).

League history. Sleeper's waiver transactions this season (sleeper.waiver_bids) are summarized as context:
typical and top winning bids. They do not change the suggestion yet; fitting FULL_PPW to them is the next
step once enough weeks are logged.
"""
from __future__ import annotations

import math

import numpy as np

from .drops import PLAYOFF_W

FULL_PPW = 20.0        # worth (lineup points per remaining week) that justifies the whole remaining budget
MIN_PPW = 0.3          # a team gaining less than this per week would not bid
ENGAGE_PPW = 1.0       # a rival who'd start him for at least this much per week bids at his usual rate
ACTIVITY_DEFAULT = 0.5 # share of weeks a manager makes a claim, when the league has no waiver history
CLAIMS_DEFAULT = 1.5   # claims a manager makes in a week he claims, without history
RIVAL_RATE_DEFAULT = 0.4  # rival claims per claimed player, without history
BID_SD = 0.6           # spread of a rival's bid around his willingness to pay (log scale)
WIN_LOW, WIN_FAIR, WIN_HIGH = 0.4, 0.7, 0.9
CANDIDATES = 30        # free agents priced (best rest-of-season worth to you)


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def willingness(ppw: float, budget: float | None) -> float:
    """Dollars a team would spend for `ppw` lineup points per remaining week."""
    if not budget or ppw <= 0:
        return 0.0
    return float(budget) * min(1.0, ppw / FULL_PPW)


def p_below(bid: float, wtp: float, budget: float) -> float:
    """P(a rival with willingness `wtp` and `budget` left bids less than `bid`)."""
    if bid > budget:
        return 1.0
    if wtp <= 0:
        return 1.0 if bid > 0 else 0.0
    if bid <= 0:
        return 0.0
    return _norm_cdf((math.log(bid) - math.log(wtp)) / BID_SD)


def win_chance(bid: float, rivals: list[dict]) -> float:
    """P(bid beats every rival); a rival bids at all with probability r["p_bid"]."""
    return float(np.prod([1 - r["p_bid"] + r["p_bid"] * p_below(bid, r["wtp"], r["faab_left"])
                          for r in rivals])) if rivals else 1.0


def habits(bids: list[dict], team_ids, week: int) -> dict[str, dict[str, float]]:
    """Per team: "activity", the share of this season's waiver weeks (before `week`) in which it made a FAAB
    claim, and "claims", how many claims it makes in such a week."""
    weeks = max(week - 1, 0)
    if not bids or not weeks:
        return {t: {"activity": ACTIVITY_DEFAULT, "claims": CLAIMS_DEFAULT} for t in team_ids}
    by_week, n = {}, {}
    for b in bids:
        if b["week"] < week:
            by_week.setdefault(b["team_id"], set()).add(b["week"])
            n[b["team_id"]] = n.get(b["team_id"], 0) + 1
    return {t: {"activity": len(by_week.get(t, ())) / weeks,
                "claims": n[t] / len(by_week[t]) if t in by_week else CLAIMS_DEFAULT} for t in team_ids}


def rival_rate(bids: list[dict], week: int) -> float:
    """Claims beyond the winner's per player claimed this season (before `week`)."""
    past = [b for b in bids if b["week"] < week]
    players = {(b["week"], b["player_id"] or b.get("sleeper_id")) for b in past}
    return (len(past) - len(players)) / len(players) if players else RIVAL_RATE_DEFAULT


def _odd(b: int, cap: int) -> int:
    """Bump a round bid ($5, $10, ...) by a dollar when the budget allows."""
    return b + 1 if b > 1 and b % 5 == 0 and b + 1 <= cap else b


def _smallest(target: float, rivals: list[dict], cap: int, floor: int) -> int:
    for b in range(floor, cap + 1):
        if win_chance(b, rivals) >= target:
            return b
    return cap


def worth(sc, rosters: dict[str, list[str]], candidates: list[str], playoff_weeks) -> dict[str, dict[str, float]]:
    """{candidate: {team_id: weighted rest-of-season lineup points he adds}} from one Scorer."""
    po = set(playoff_weeks)
    w = np.array([PLAYOFF_W if wk in po else 1.0 for wk in sc.weeks])
    out = {c: {} for c in candidates}
    for tid, ids in rosters.items():
        rows = sc.rows(ids)
        base = sc.lineup(rows)[0]
        for c in candidates:
            if c in ids:
                continue
            with_c = sc.lineup(np.append(rows, sc.rows([c])))[0]
            out[c][tid] = float(((with_c - base) * w).sum())
    return out


def advise(gains: dict[str, dict[str, float]], me: str, budgets: dict[str, float | None], n_weeks: int,
           names: dict[str, str], min_bid: int = 0, habit: dict[str, dict] | None = None,
           rate: float = RIVAL_RATE_DEFAULT) -> dict[str, dict]:
    """Bid advice per candidate. `gains`: worth() output; `budgets`: team -> FAAB left; `names`: team names;
    `habit`: habits() per team (defaults without it); `rate`: rival_rate() of the league."""
    habit = habit or {}
    teams = {t for g in gains.values() for t in g}
    rank = {}  # (candidate, team) -> 1-based rank of the candidate on that team's own list
    for t in teams:
        order = sorted(gains, key=lambda c: -gains[c].get(t, 0.0))
        rank |= {(c, t): k + 1 for k, c in enumerate(order)}
    mine = budgets.get(me) or 0
    cap = int(mine)
    out = {}
    raw = {pid: _rivals(pid, by_team, me, budgets, names, habit, rank, n_weeks) for pid, by_team in gains.items()}
    mean = np.mean([sum(r["p_bid"] for r in rs) for rs, _ in raw.values()]) if raw else 0.0
    scale = rate / mean if mean > 0 else 1.0
    for pid, by_team in gains.items():
        rivals, quiet = raw[pid]
        for r in rivals:
            r["p_bid"] = min(1.0, r["p_bid"] * scale)
        my_ros = by_team.get(me, 0.0)
        my_ppw = my_ros / max(n_weeks, 1)
        my_wtp = willingness(my_ppw, mine)
        floor = max(min_bid, 0)
        if not rivals:
            low = fair = high = floor
        else:
            floor = max(floor, 1)
            low = _odd(_smallest(WIN_LOW, rivals, cap, floor), cap)
            fair = _odd(_smallest(WIN_FAIR, rivals, cap, floor), cap)
            high = _odd(_smallest(WIN_HIGH, rivals, cap, floor), cap)
        capped = bool(rivals) and fair > max(round(my_wtp), floor) and my_ppw >= MIN_PPW
        if capped:
            fair = max(floor, min(fair, int(round(my_wtp))))
            low = min(low, fair)
        if my_ppw < MIN_PPW:  # he'd sit on your bench: a bid is a block, not a pickup
            low = fair = high = floor
        win = {"low": win_chance(low, rivals), "fair": win_chance(fair, rivals), "high": win_chance(high, rivals)}
        for r in rivals:
            r["likely_bid"] = round(r.pop("wtp"), 0)
            r["threat"] = ("low_budget" if r["faab_left"] < max(fair, 1)
                           else "threat" if r["likely_bid"] >= 0.5 * max(fair, 1) and r["p_bid"] >= 0.25 else "minor")
        rivals.sort(key=lambda r: -r["p_bid"] * r["likely_bid"])
        out[pid] = {
            "player_id": pid, "ros_gain": my_ros, "gain_ppw": my_ppw, "worth_to_you": round(my_wtp, 0),
            "bid": {"low": low, "fair": fair, "high": high}, "win": win,
            "capped": capped, "rivals": rivals, "no_need": quiet,
            "why": _why(my_ppw, fair, rivals, capped, mine),
        }
    return out


def _rivals(pid: str, by_team: dict, me: str, budgets: dict, names: dict, habit: dict, rank: dict,
            n_weeks: int) -> tuple[list[dict], int]:
    """(rivals who would start him and can bid, with unscaled bid chances; how many teams wouldn't)."""
    rivals, quiet = [], 0
    for tid, g in by_team.items():
        if tid == me:
            continue
        ppw = g / max(n_weeks, 1)
        left = budgets.get(tid) or 0
        if ppw < MIN_PPW or left <= 0:
            quiet += 1
            continue
        h = habit.get(tid, {})
        act, claims = h.get("activity", ACTIVITY_DEFAULT), h.get("claims", CLAIMS_DEFAULT)
        r_ = rank.get((pid, tid), 1)
        rivals.append({"team_id": tid, "name": names.get(tid, tid), "gain_ppw": ppw, "faab_left": left,
                       "wtp": willingness(ppw, left), "activity": act, "his_rank": r_,
                       "p_bid": act * min(1.0, claims / r_) * min(1.0, ppw / ENGAGE_PPW)})
    return rivals, quiet


def _why(ppw: float, fair: int, rivals: list[dict], capped: bool, budget: float) -> str:
    if ppw < MIN_PPW:
        return "He wouldn't make your lineup, so he isn't worth FAAB to you."
    if not rivals:
        return "No other team with budget left would start him, so a minimum bid should do it."
    top = rivals[0]
    expected = sum(r["p_bid"] for r in rivals)
    if expected < 0.1:
        lead = (f"{len(rivals)} other team{'s' if len(rivals) > 1 else ''} could start him, but he's low on "
                "their lists, so a small bid should do it")
    else:
        others = len(rivals) - 1
        lead = (f"{top['name']} is the likeliest other bidder (would start him, ${top['faab_left']:.0f} left)"
                + (f"; {others} more could" if others else ""))
    if capped:
        return (f"{lead}. Winning him for sure costs more than he's worth to you: about "
                f"{100 * fair / max(budget, 1):.0f}% of your budget is the most he's worth.")
    return f"{lead}."


def history_summary(bids: list[dict], names: dict[str, str], budget: float | None) -> dict | None:
    """Winning (and losing) bids this season, for context: typical, biggest, most recent."""
    won = [b for b in bids if b["status"] == "complete" and b["bid"] is not None]
    if not won:
        return None
    amounts = np.array([b["bid"] for b in won], float)
    top = sorted(won, key=lambda b: -b["bid"])[:5]
    return {"n_won": len(won), "n_lost": sum(1 for b in bids if b["status"] == "failed"),
            "median": float(np.median(amounts)), "mean": float(amounts.mean()), "max": float(amounts.max()),
            "share_median": None if not budget else float(np.median(amounts) / budget),
            "top": [b | {"team": names.get(b["team_id"], b["team_id"])} for b in top]}
