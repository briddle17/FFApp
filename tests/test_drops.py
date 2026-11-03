import numpy as np
import pandas as pd

from ffproj import drops as D
from test_optimizer import _league, _team


def _projs(table, weeks=(9, 10, 11, 12)):
    """table: player -> (position, [points per week]); None = bye / not playing."""
    out = {}
    for t, w in enumerate(weeks):
        out[w] = pd.DataFrame([{"player_id": p, "name": p, "position": pos, "team": f"T{p}",
                                "opp": None if v[t] is None else "X", "game_id": None if v[t] is None else f"g{p}",
                                "proj": v[t] or 0.0, "injury": "BYE" if v[t] is None else "", "locked": False,
                                "actual": np.nan} for p, (pos, v) in table.items()])
    return out


TABLE = {
    "starter": ("WR", [15, 15, 15, 15]),
    "hurt_star": ("WR", [0, 0, 18, 18]),     # out now, back for week 11 and the playoffs
    "scrub": ("WR", [3, 3, 3, 3]),
    "chip": ("WR", [4, 4, 4, 4]),            # never starts, but the market likes him
    "fa": ("WR", [5, 5, 5, 5]),              # free agent
}


def _team_and_league():
    me = _team("me", [("starter", "WR", "WR"), ("hurt_star", "WR", "BENCH"), ("scrub", "WR", "BENCH"),
                      ("chip", "WR", "BENCH")])
    return me, _league(["WR", "WR"], me)


def test_cut_the_scrub_not_the_injured_star_or_the_trade_chip():
    me, lg = _team_and_league()
    values = pd.DataFrame({"player_id": ["chip"], "market_pts": [30.0]})
    adv = D.advise(lg, me, _projs(TABLE), [12], values)
    order = [a["platform_id"] for a in adv]
    assert order[0] == "scrub" and order[-1] in ("hurt_star", "starter")
    hurt = next(a for a in adv if a["platform_id"] == "hurt_star")
    assert hurt["lineup_now"] == 0 and hurt["lineup_playoffs"] > 0 and "later" in hurt["why"]
    chip = next(a for a in adv if a["platform_id"] == "chip")
    assert chip["keep"] == 15.0 and "trade him instead" in chip["why"]
    scrub = adv[0]
    assert scrub["replacement"] == "fa" and "never makes your best lineup" in scrub["why"]


def test_suggestion_skips_excluded_and_locked_players():
    me, lg = _team_and_league()
    projs = _projs(TABLE)
    projs[9].loc[projs[9].player_id == "scrub", ["locked", "actual"]] = [True, 2.0]
    adv = D.advise(lg, me, projs, [12])
    assert not next(a for a in adv if a["platform_id"] == "scrub")["droppable"]
    assert D.suggestion(adv)["platform_id"] == "chip"
    assert D.suggestion(adv, {"chip"})["platform_id"] not in ("chip", "scrub")
