import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ffproj.backtest import backtest_frame, metrics
from ffproj.data import load_history
from ffproj.model import Engine, Params

t0 = time.time()
players, teams, games = load_history()
print("loaded", players.shape, teams.shape, round(time.time() - t0, 1)); t0 = time.time()
eng = Engine(players, teams, Params())
print("features", round(time.time() - t0, 1)); t0 = time.time()
bt, f = backtest_frame(players, teams, Params(), [2019, 2020, 2021, 2022], 2018, eng)
print("bt", bt.shape, round(time.time() - t0, 1))
print(metrics(bt).round(3).to_string(index=False))
print(f.vol_coef)
print(bt.sort_values("proj", ascending=False).head(10)[["name", "position", "season", "week", "proj", "actual",
                                                         "baseline"]])
# per-stat bias (projected - actual), relevant skill rows
from ffproj.backtest import relevant
act = players.set_index(["player_id","game_id"])
b = bt[relevant(bt) & bt.position.isin(["QB","RB","WR","TE"])].set_index(["player_id","game_id"])
for c in ["targets","rec","rec_yds","rec_td","rush_att","rush_yds","rush_td","pass_att","pass_yds","pass_td","pass_int"]:
    a = act.loc[b.index, c]
    print(f"{c:10s} proj {b[c].mean():7.3f} act {a.mean():7.3f}")
