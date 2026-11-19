"""Fit real play rates for each pre-game injury status (replaces the judgment-call constants in
ffproj/nba/data.py::P_PLAY_BY_STATUS once there is enough data).

Input: journal/nba_injury_log.jsonl, written by the background poller (ffproj.nba.injuries.poll): one row each time a
player's status for his next game changed. The LAST row before tipoff is the pre-game status of that player-game.
Outcome: the hoopR box score (did he play: minutes > 0 and not marked did-not-play).

    python scripts/nba_injury_rates.py            # table of rates by status (and by reason for official rows)
    python scripts/nba_injury_rates.py --min-n 30 # only print rows with at least 30 player-games

Read it as: "rate" = share of player-games in that status where he played, with an 80% Wilson interval. Compare it with
the constant in the last column. Statuses with fewer than --min-n games are listed but flagged "too few". Games not in
the box yet (hoopR refreshes about once a day) are skipped, so run it after the box has caught up.
"""
from __future__ import annotations

import argparse
import datetime as dt
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ffproj.nba import data as D  # noqa: E402
from ffproj.nba import injuries as INJ  # noqa: E402


def wilson(k: int, n: int, z: float = 1.2816) -> tuple[float, float]:
    """80% Wilson score interval for k successes in n trials."""
    if n == 0:
        return 0.0, 1.0
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return (c - h) / d, (c + h) / d


def pregame_rows(log: list[dict]) -> dict:
    """{(player, game_id): last log row before that game's tipoff}."""
    last = {}
    for r in sorted(log, key=lambda r: r["ts"]):
        tip = dt.datetime.fromisoformat(r["tip"]).timestamp()
        if r["ts"] >= tip:
            continue          # a status posted after tipoff says nothing about whether he was ruled out beforehand
        last[(r.get("espn_id") or r.get("name"), r["game_id"])] = r
    return last


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-n", type=int, default=20)
    args = ap.parse_args()
    log = INJ.load_log()
    if not log:
        print("no rows in", INJ.log_path(), "- run the app for a few game days first (the poller writes the log)")
        return
    cur = D.current_season()
    box = D.load_player_box([cur])
    box = box[box["season_type"] == 2]
    played = {}
    for a, g, p in zip(box["athlete_id"], box["game_id"], box["played"]):
        played[(a, g)] = bool(p)
    games_in_box = set(box["game_id"])
    index = INJ.name_index(box)
    resolve = INJ.resolver(index)
    stats = {}
    skipped = 0
    for (who, game), r in pregame_rows(log).items():
        aid = r.get("espn_id") or resolve(r.get("name") or "", r.get("team"))
        if game not in games_in_box or aid is None:
            skipped += 1
            continue
        # a player absent from the box rows of a game that is in the box did not dress (hoopR lists only part of
        # the inactive list), so "no row" counts as did not play
        did = played.get((aid, game), False)
        key = (r["key"], r.get("reason") or "-")
        n, k = stats.get(key, (0, 0))
        stats[key] = (n + 1, k + int(did))
    print(f"{len(log)} log rows, {sum(n for n, _ in stats.values())} player-games joined, {skipped} skipped "
          "(game not in the box yet, or no id)\n")
    print(f"{'status':<14}{'reason':<12}{'n':>5}{'played':>8}{'rate':>7}   80% interval   current constant")
    for (status, reason), (n, k) in sorted(stats.items(), key=lambda x: (-x[1][0], x[0])):
        lo, hi = wilson(k, n)
        const = D.P_PLAY_BY_STATUS.get(status, 0.0 if status in ("Out", "IR") else None)
        flag = "" if n >= args.min_n else "  too few"
        print(f"{status:<14}{reason:<12}{n:>5}{k:>8}{k / n:>7.2f}   [{lo:.2f}, {hi:.2f}]   "
              f"{'-' if const is None else f'{const:.2f}'}{flag}")


if __name__ == "__main__":
    main()
