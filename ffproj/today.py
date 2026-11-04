"""Today: one ranked list of what to do in a league right now, each move priced in one unit.

Sources. This module only collects and prices; the moves come from engines that already exist:
    lineup   the optimizer's swaps (max win chance vs this week's opponent). A swap that benches an out,
             inactive or bye-week starter is tagged as an injury swap, so the lineup alerts and the
             optimizer don't both report it.
    pickup   the waiver wire's best adds (ffproj.waivers lineup gain), each with the drop advisor's cut and,
             in FAAB leagues, the FAAB advisor's expected price.
    stream   each streaming plan's first add (D/ST, K, TE, QB), with its own drop.

Pricing. One season simulation (season.week_scores, common random numbers) plays out the rest of the season
for your roster as it is and with each pickup or stream add; a roster move is worth the change in your title
odds, and its change in this week's win chance comes from the same draws. Lineup moves only change this week:
each swap is scored alone on the optimizer's own simulation (change in win chance), and its title worth is
that change x leverage, how much winning this week moves your title odds: P(title | win) - P(title | loss)
in the base simulation. Teams whose title odds are under MIN_TITLE, or whose week barely matters
(leverage under MIN_LEVERAGE: e.g. every team makes the playoffs), rank by this week's win chance instead,
keeping roster moves that add title odds; the unit and why are in the response. Roster moves at the same
position are alternatives (you'd make one), so the best is listed and the others ride on it.

Done. Each build is journaled (kind "today"). A move listed earlier this week that is gone now, and whose
action shows on the synced roster (the player now starts, or is now yours), is reported as done.
"""
from __future__ import annotations

import copy

import numpy as np

from .leagues.base import League, RosterSpot
from .optimizer import eligible, move_pairs
from .season import outcomes, week_scores

N_SIMS = 6000          # season simulations for pricing roster moves
MIN_TITLE = 0.005      # below these title odds, moves are ranked by this week's win chance
MIN_LEVERAGE = 0.005   # ... and below this leverage (e.g. every team makes the playoffs)
MIN_TITLE_GAIN = 0.002 # a roster move must add this much title chance to be listed (title unit)
MIN_WIN_GAIN = 0.003   # ... or this much win chance this week (win unit); the optimizer's swap threshold
TOP = 3                # moves shown as "Do these"; the rest fold into "More"
OUT_STATUSES = {"Out", "Doubtful", "IR", "Inactive", "BYE", "PUP", "Sus", "not on NFL roster", "unknown id"}
STATUS_TEXT = {"BYE": "on bye", "Out": "out", "Doubtful": "doubtful", "Inactive": "inactive", "Sus": "suspended",
               "not on NFL roster": "not on an NFL roster", "unknown id": "not matched to an NFL player"}


def lineup_moves(res: dict, objective: str, opponent: str | None) -> list[dict]:
    """The optimizer's swaps vs your current lineup, each priced alone (change in this week's win chance)."""
    pool, slots, cur = res["pool"], res["slots"], res["current"]
    best = res[objective]
    pairs = move_pairs(res, objective)
    total_pts = best.proj - cur.proj
    total_win = None if cur.win is None else best.win - cur.win
    out = []
    for a, b in pairs:
        single = _single_swap(res, a, b)
        win = None
        if cur.win is not None:
            win = (single.win - cur.win) if single is not None else (total_win / max(len(pairs), 1))
        pts = (float(pool.value[a]) if a is not None else 0.0) - (float(pool.value[b]) if b is not None else 0.0)
        pin, pout = _player(pool, a), _player(pool, b)
        hurt = pout is not None and pout["injury"] in OUT_STATUSES
        if pin is None:
            title, detail = f"Bench {pout['name']}", "Leave the spot empty: nobody eligible projects to score."
        elif pout is None:
            title, detail = f"Start {pin['name']}", "Fill an empty lineup spot."
        elif hurt:
            title = f"{pout['name']} is {STATUS_TEXT.get(pout['injury'], 'on ' + pout['injury'])}"
            detail = f"Swap in {pin['name']} ({pin['position']}, {pin['proj']:.1f} pts) from your bench."
        else:
            title = f"Start {pin['name']} over {pout['name']}"
            if pts >= 0.05:
                detail = f"{pts:+.1f} projected points"
            elif win is not None and win > 0:
                detail = ("Fewer points on average, but more ways to beat "
                          f"{opponent or 'your opponent'}: the matchup favors his range of outcomes.")
            else:
                detail = "About even on points."
        ids = [x["player_id"] for x in (pin, pout) if x is not None]
        out.append({"id": "lineup:" + ":".join(str(i) for i in ids), "kind": "lineup",
                    "injury_swap": hurt, "title": title, "detail": detail,
                    "player": pin, "out": pout, "position": (pin or pout)["position"],
                    "win_delta": win, "points": pts, "compare": ids if len(ids) == 2 else None})
    return out


def _player(pool, i) -> dict | None:
    if i is None:
        return None
    r = pool.loc[i]
    inj = r.injury if isinstance(r.injury, str) else ""
    return {"player_id": r.player_id, "platform_id": r.platform_id, "name": r["name"], "position": r.position,
            "team": r.team, "proj": float(pool.value[i]), "injury": inj}


def _single_swap(res: dict, a, b):
    """Score the current lineup with only this swap applied, on the optimizer's simulations (None if the swap
    only makes sense together with another one, e.g. a slot shuffle)."""
    score = res.get("score")
    if score is None:
        return None
    pool, slots, cur = res["pool"], res["slots"], list(res["current"].assign)
    if b is not None and b in cur:
        k = cur.index(b)
    else:
        k = next((k for k, i in enumerate(cur) if i is None and a is not None and eligible(slots[k], pool.position[a])),
                 None)
    if k is None:
        return None
    if a is not None:
        if not eligible(slots[k], pool.position[a]):
            return None
        if a in cur:
            k2 = cur.index(a)
            if b is None or not eligible(slots[k2], pool.position[b]):
                return None
            cur[k2] = b
    cur[k] = a
    return score(cur)


def with_add(league: League, team_id: str, player_id: str, name: str, position: str,
             drop: str | None) -> League:
    """Copy of `league` with a free agent on `team_id`'s bench and `drop` (platform id) cut."""
    lg = copy.copy(league)
    lg.teams = dict(league.teams)
    t = copy.deepcopy(league.teams[team_id])
    t.roster = [s for s in t.roster if s.platform_id != drop] if drop else t.roster
    t.roster.append(RosterSpot(f"fa:{player_id}", name, position, "BENCH", False, player_id))
    lg.teams[team_id] = t
    return lg


def price_roster_moves(league: League, info, base, projs: dict, vm, me: str, opponent: str | None,
                       adds: list[dict], n_sims: int = N_SIMS, seed: int = 11, avail=None) -> dict:
    """Title odds and this week's win chance for your roster as it is and with each add (one simulation,
    common random numbers). `adds`: [{"id", "player_id", "name", "position", "drop"}]."""
    ids = list(league.teams)
    i = ids.index(me)
    j = ids.index(opponent) if opponent in ids else None
    week0 = min(projs)
    weeks = sorted(projs)
    leagues = [league] + [with_add(league, me, a["player_id"], a["name"], a["position"], a.get("drop"))
                          for a in adds]
    p0 = projs[week0]
    locked = set(p0.player_id[p0.locked.fillna(False).astype(bool)]) if "locked" in p0 else set()
    exclude = {week0: {me: {a["player_id"] for a in adds} & locked}}
    scores, proj_pts = week_scores(leagues, projs, weeks, vm, n_sims, seed, exclude, avail)

    def view(k: int) -> dict:
        o = outcomes(leagues[k], info, base, scores[k], proj_pts[k], n_sims, detail=True)
        title = float((o["champ"] == i).mean())
        s0 = scores[k][week0]
        win = None if j is None else float((s0[:, i] > s0[:, j]).mean() + 0.5 * (s0[:, i] == s0[:, j]).mean())
        return {"title": title, "win": win, "champ": o["champ"], "s0": s0,
                "playoff": next(t["playoff_pct"] for t in o["teams"] if t["team_id"] == me)}

    b = view(0)
    leverage = 0.0
    if j is not None:
        won = b["s0"][:, i] > b["s0"][:, j]
        if 0 < won.sum() < len(won):
            champ = b["champ"] == i
            leverage = float(champ[won].mean() - champ[~won].mean())
    by_id = {}
    for k, a in enumerate(adds, start=1):
        v = view(k)
        by_id[a["id"]] = {"title_delta": v["title"] - b["title"],
                          "win_delta": None if b["win"] is None else v["win"] - b["win"],
                          "playoff_delta": v["playoff"] - b["playoff"],
                          "ros_points": float(sum(proj_pts[k][w][me] - proj_pts[0][w][me] for w in proj_pts[0]))}
    return {"title": b["title"], "playoff": b["playoff"], "win": b["win"], "leverage": leverage,
            "n_sims": n_sims, "by_id": by_id}


def unit_for(priced: dict | None, playoff_teams: int | None = None, n_teams: int | None = None) -> tuple[str, str | None]:
    """("title" | "win", why the unit is "win" or None)."""
    if not priced:
        return "win", "Title odds couldn't be simulated, so moves are ranked by this week's win chance."
    if priced["title"] < MIN_TITLE:
        return "win", "Your title odds are under 0.5%, so moves are ranked by this week's win chance."
    if priced["leverage"] < MIN_LEVERAGE:
        if playoff_teams and n_teams and playoff_teams >= n_teams:
            return "win", ("Every team makes the playoffs in this league, so this week's game barely moves your "
                           "title odds. Moves are ranked by this week's win chance; title odds are shown too.")
        return "win", ("This week's game barely moves your title odds, so moves are ranked by this week's win "
                       "chance; title odds are shown too.")
    return "title", None


def rank(moves: list[dict], priced: dict | None, unit: str) -> list[dict]:
    """Attach title / win worth to every move, drop roster moves too small to matter, best first. Roster moves
    at the same position are alternatives (you'd make one): the best is listed, the rest ride on it.
    In the "win" unit a roster move that adds title odds is kept even when it doesn't help this week."""
    lev = priced["leverage"] if priced else 0.0
    out = []
    for m in moves:
        if m["kind"] == "lineup":
            m["title_delta"] = None if m["win_delta"] is None or not priced else m["win_delta"] * lev
        else:
            p = (priced or {}).get("by_id", {}).get(m["id"])
            if p is None:
                continue  # unpriced roster moves are not shown: a number we can't back up is worse than none
            m["title_delta"], m["win_delta"], m["ros_points"] = p["title_delta"], p["win_delta"], p["ros_points"]
        v = m["title_delta"] if unit == "title" else m["win_delta"]
        m["value"] = 0.0 if v is None else float(v)
        if m["kind"] != "lineup":
            helps_title = (m["title_delta"] or 0.0) >= MIN_TITLE_GAIN
            helps_week = (m["win_delta"] or 0.0) >= MIN_WIN_GAIN
            if not (helps_title if unit == "title" else helps_week or helps_title):
                continue
        out.append(m)
    out.sort(key=lambda m: (-m["value"], -(m["title_delta"] or 0.0), -m["points"]))
    best, ranked = {}, []
    for m in out:
        if m["kind"] == "lineup":
            ranked.append(m)
            continue
        lead = best.get(m["position"])
        if lead is None:
            best[m["position"]] = m
            m["alternatives"] = []
            ranked.append(m)
        else:
            lead["alternatives"].append({k: m[k] for k in ("id", "kind", "title", "detail", "value", "title_delta",
                                                           "win_delta", "price") if k in m})
    return ranked


def done_moves(earlier: list[dict], current_ids: set[str], team) -> list[dict]:
    """Moves listed earlier this week (journal kind "today", oldest first) that are gone now and whose action
    shows on the synced roster: a lineup swap whose player now starts, a pickup now on your roster."""
    starting = {s.player_id for s in team.roster if s.starter}
    owned = {s.player_id for s in team.roster}
    seen, out = set(), []
    for e in reversed(earlier):
        for m in e["data"].get("moves", []):
            if m["id"] in current_ids or m["id"] in seen:
                continue
            seen.add(m["id"])
            pid = m.get("player_id")
            if m["kind"] == "lineup":
                ok = (pid is None or pid in starting) and (m.get("out_id") is None or m["out_id"] not in starting)
            else:
                ok = pid in owned
            if ok:
                out.append({"id": m["id"], "kind": m["kind"], "title": m["title"], "at": e["ts"]})
    return out
