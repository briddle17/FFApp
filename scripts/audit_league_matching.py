r"""Audit how well Sleeper league rosters (starters + bench) map onto the weekly projections.

    .venv\Scripts\python scripts\audit_league_matching.py [league_id ...] [--season 2026]
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd

from ffproj.data import load_history, next_week
from ffproj.leagues import sleeper
from ffproj.leagues.base import nfl_team
from ffproj.live import player_pool, project_week

DEFAULT = ["1389376228300955649", "1385131934354509824"]
NFL_TEAMS = 32


def reason(spot, meta, pool, proj, slate_teams):
    """Why a roster spot has no projection (None if it is matched)."""
    pid = spot.player_id
    if not pid:
        return "no id mapping (not on an NFL roster)" if not meta.get(spot.platform_id, {}).get("team") \
            else "no id mapping (crosswalk/gsis gap)"
    if pid.startswith("DST_"):
        return f"D/ST team {pid[4:]} not in schedule"
    row = pool[pool.player_id == pid]
    if row.empty:
        team = meta.get(spot.platform_id, {}).get("team")
        return "mapped but not in projection pool (" + ("not on NFL roster" if not team else f"pool excludes; sleeper team {team}") + ")"
    r = row.iloc[0]
    if r.injury in ("IR", "Inactive"):
        return r.injury
    if r.team not in slate_teams:
        return f"bye ({r.team})"
    return f"in pool but not projected (injury={r.injury or '-'})"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("leagues", nargs="*", default=DEFAULT)
    ap.add_argument("--season", type=int, default=2026)
    a = ap.parse_args()
    players, teams, _ = load_history()
    week = next_week(teams, a.season)
    pool = player_pool(a.season, week, players)
    slate = teams[(teams.season == a.season) & (teams.week == week)]
    slate_teams = set(slate.team)
    print(f"season {a.season} week {week}; {len(slate_teams)} teams in slate, {len(pool)} players in pool")

    all_teams = set(teams[teams.season == a.season].team)
    sl_def = sorted(k for k, v in sleeper.players_meta().items() if v.get("position") == "DEF")
    bad = [k for k in sl_def if f"{nfl_team(k)}" not in all_teams]
    print(f"D/ST: {len(all_teams)} NFL teams in data; Sleeper DEF codes {len(sl_def)}, unmapped: {bad or 'none'}; "
          f"on bye this week: {sorted(all_teams - slate_teams) or 'none'}")

    meta = sleeper.players_meta()
    for lid in a.leagues:
        lg_probe = sleeper.load_league(lid, week, pool)
        proj = project_week(players, teams, a.season, week, lg_probe.scoring)
        ids = set(proj.player_id)
        print(f"\n=== {lg_probe.name} ({lid}) ===")
        n_ok = n_bad = 0
        flagged = {}
        zero = proj.set_index("player_id").injury
        for t in lg_probe.teams.values():
            for s in t.roster:
                if s.player_id in ids:
                    n_ok += 1
                    if zero[s.player_id] in ("BYE", "IR", "Inactive", "DNP", "Out", "Doubtful"):
                        flagged[zero[s.player_id]] = flagged.get(zero[s.player_id], 0) + 1
                    continue
                n_bad += 1
                print(f"  UNMATCHED [{t.name}] {s.name} | {s.position} | slot {s.slot} | sleeper id {s.platform_id} | "
                      f"player_id {s.player_id} | {reason(s, meta, pool, proj, slate_teams)}")
        print(f"matched {n_ok}, unmatched {n_bad} (of {n_ok + n_bad}); matched-but-zero: {flagged}")


if __name__ == "__main__":
    main()
