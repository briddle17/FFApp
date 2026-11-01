"""Streamlit UI.  Run:  .venv\\Scripts\\streamlit run app.py"""
from __future__ import annotations

import json

import altair as alt
import numpy as np
import pandas as pd
import streamlit as st

from ffproj import optimizer, settings
from ffproj.config import ARTIFACT_DIR, ROOT
from ffproj.data import current_season, load_history, next_week
from ffproj.leagues import espn, sleeper
from ffproj.live import load_params, load_variance, player_pool, project_week
from ffproj.matchups import league_matchups, lineup_frame
from ffproj.scoring import PRESETS, Scoring, preset
from ffproj.variance import matchup

st.set_page_config(page_title="Fantasy Projections", layout="wide")

# Streamlit only invalidates a cache when the cached function's own source changes, not the ffproj modules
# it calls. Every cached function takes this version so an app update never serves data shaped by old code.
# (Arguments starting with "_" are not hashed by Streamlit, so these deliberately have no underscore.)
CODE_VERSION = max(f.stat().st_mtime for f in (ROOT / "ffproj").rglob("*.py"))


@st.cache_data(ttl=6 * 3600, show_spinner="Loading NFL data...")
def history(code_version: float):
    return load_history()


@st.cache_data(ttl=3600, show_spinner="Projecting the week...")
def projections(season: int, week: int, scoring_json: str, code_version: float) -> pd.DataFrame:
    players, teams, _ = history(code_version)
    return project_week(players, teams, season, week, Scoring.from_dict(json.loads(scoring_json)))


@st.cache_data(ttl=6 * 3600)
def pool(season: int, week: int, code_version: float) -> pd.DataFrame:
    players, _, _ = history(code_version)
    return player_pool(season, week, players)


@st.cache_resource
def variance_model(artifact_mtime: float):
    """Keyed on the artifact's modification time so a new backtest is picked up without a restart."""
    return load_variance()


@st.cache_data(ttl=600, show_spinner="Syncing league...")
def sync_league(entry_json: str, season: int, week: int, code_version: float):
    e = json.loads(entry_json)
    if e["platform"] == "sleeper":
        return sleeper.load_league(e["league_id"], week, pool(season, week, code_version))
    return espn.load_league(e["league_id"], season, week, e.get("espn_s2"), e.get("swid"),
                            pool(season, week, code_version))


def scoring_key(s: Scoring) -> str:
    return json.dumps(s.to_dict(), sort_keys=True)


players, teams, _ = history(CODE_VERSION)
vm_path = ARTIFACT_DIR / "variance.json"
vm = variance_model(vm_path.stat().st_mtime if vm_path.exists() else 0.0)
season_now = current_season()

# ---------------------------------------------------------------------------- sidebar
st.sidebar.title("Fantasy Projections")
page = st.sidebar.radio("Page", ["Projections", "Matchup", "League", "Lineup Optimizer", "Model & Backtest"])
season = st.sidebar.number_input("Season", 2016, season_now, season_now)
week = st.sidebar.number_input("Week", 1, 22, next_week(teams, season) if season == season_now else 1)

saved = settings.load()
NO_LEAGUE = "None (preset scoring)"
keys = [NO_LEAGUE] + [settings.league_key(x) for x in saved["leagues"]]
labels = {NO_LEAGUE: NO_LEAGUE, **{settings.league_key(x): f"{x['name']} ({x['platform'].upper()})"
                                   for x in saved["leagues"]}}
default_idx = keys.index(saved["default"]) if saved["default"] in keys else 0
active_key = st.sidebar.selectbox("League", keys, index=default_idx, format_func=labels.get)
if (None if active_key == NO_LEAGUE else active_key) != saved["default"]:
    settings.set_default(None if active_key == NO_LEAGUE else active_key)  # remember the last league viewed

league = None
if active_key != NO_LEAGUE:
    entry = next(x for x in saved["leagues"] if settings.league_key(x) == active_key)
    try:
        league = sync_league(json.dumps(entry, sort_keys=True), int(season), int(week), CODE_VERSION)
    except Exception as e:  # surface API/auth problems instead of a stack trace
        st.sidebar.error(f"Could not sync {entry['name']}: {e}")
if league is not None:
    scoring = league.scoring
    st.sidebar.caption(f"Scoring: **{league.name}** (synced, week {league.week})")
    if st.sidebar.button("Refresh league + projections"):
        sync_league.clear()
        projections.clear()  # a game that just finished should lock now, not in an hour
        st.rerun()
else:
    scoring = preset(st.sidebar.selectbox("Scoring", PRESETS))
if vm is None:
    st.sidebar.warning("No backtest artifacts yet: run `python scripts/run_backtest.py` for floors, ceilings "
                       "and win odds.")

proj = projections(int(season), int(week), scoring_key(scoring), CODE_VERSION)


def fmt_table(df: pd.DataFrame) -> pd.DataFrame:
    cols = ["name", "position", "team", "opp", "proj", "actual", "p10", "p90", "injury", "team_implied", "pass_yds",
            "pass_td", "rush_att", "rush_yds", "rush_td", "targets", "rec", "rec_yds", "rec_td", "locked",
            "low_data"]
    return df[[c for c in cols if c in df]].round(2)


# ---------------------------------------------------------------------------- pages
if page == "Projections":
    st.header(f"Week {week} projections · {scoring.name}")
    c1, c2, c3 = st.columns([2, 2, 3])
    pos = c1.multiselect("Position", ["QB", "RB", "WR", "TE", "K", "DST"], ["QB", "RB", "WR", "TE"])
    nfl_teams = sorted(proj.team.dropna().unique())
    tsel = c2.multiselect("Team", nfl_teams)
    q = c3.text_input("Search player")
    view = proj[proj.position.isin(pos)]
    if tsel:
        view = view[view.team.isin(tsel)]
    if q:
        view = view[view.name.str.contains(q, case=False, na=False)]
    show_out = st.checkbox("Include players who are out (IR, inactive, Out, bye)")
    view = view[(view.proj > 0) | (show_out & view.injury.ne(""))]
    st.caption("proj = mean outcome · p10/p90 = floor/ceiling (80% of results land between) · "
               "actual = final score once the game is over · low_data = fewer than 3 prior games")
    st.dataframe(fmt_table(view), hide_index=True, width="stretch", height=640)
    st.download_button("Download CSV", fmt_table(view).to_csv(index=False), f"projections_w{week}.csv")

elif page == "Matchup":
    st.header("Matchup simulator")
    if vm is None:
        st.stop()
    names = proj[proj.proj > 0].assign(label=lambda d: d.name + " (" + d.position + ", " + d.team + ")")
    label_to_id = dict(zip(names.label, names.player_id))
    c1, c2 = st.columns(2)
    a_sel = c1.multiselect("Team A starters", names.label, key="ma")
    b_sel = c2.multiselect("Team B starters", names.label, key="mb")
    if a_sel and b_sel:
        la = proj[proj.player_id.isin([label_to_id[x] for x in a_sel])]
        lb = proj[proj.player_id.isin([label_to_id[x] for x in b_sel])]
        res = matchup(vm, la, lb)
        m1, m2, m3 = st.columns(3)
        m1.metric("Team A win probability", f"{res['win_a']:.1%}")
        m2.metric("Projected", f"{res['mean_a']:.1f} – {res['mean_b']:.1f}")
        m3.metric("Typical margin swing (1 sd)", f"±{res['margin_sd']:.1f}")
        hist = pd.DataFrame({"points": np.concatenate([res["sims_a"], res["sims_b"]]),
                             "team": ["A"] * len(res["sims_a"]) + ["B"] * len(res["sims_b"])})
        st.altair_chart(alt.Chart(hist).mark_area(opacity=0.45, interpolate="step").encode(
            alt.X("points:Q", bin=alt.Bin(maxbins=60), title="Team total"),
            alt.Y("count():Q", stack=None, title="Simulations"), color="team:N"), width="stretch")
        st.dataframe(pd.concat([fmt_table(la).assign(side="A"), fmt_table(lb).assign(side="B")]),
                     hide_index=True, width="stretch")

elif page == "League":
    st.header("Leagues")
    with st.expander("Add or manage leagues", expanded=not saved["leagues"]):
        platform = st.radio("Platform", ["Sleeper", "ESPN", "Yahoo"], horizontal=True)
        try:
            if platform == "Sleeper":
                c1, c2 = st.columns(2)
                username = c1.text_input("Sleeper username", value=saved.get("sleeper_username", ""))
                manual_id = c2.text_input("…or a league ID")
                found = []
                if manual_id:
                    found = [{"league_id": manual_id, "name": manual_id}]
                elif username:
                    found = sleeper.user_leagues(username, int(season))
                    if not found:
                        st.info("No leagues found for that user this season.")
                for f in found:
                    key = f"sleeper:{f['league_id']}"
                    is_saved = key in labels
                    col1, col2 = st.columns([4, 1])
                    col1.write(f"**{f['name']}** · `{f['league_id']}`" + (" ✓ saved" if is_saved else ""))
                    if not is_saved and col2.button("Save", key=f"save_{key}"):
                        d = settings.add_league({"platform": "sleeper", "league_id": f["league_id"],
                                                 "name": f["name"]}, make_default=not saved["leagues"])
                        if username:
                            d["sleeper_username"] = username
                            settings.save(d)
                        st.rerun()
            elif platform == "ESPN":
                c1, c2, c3 = st.columns(3)
                league_id = c1.text_input("ESPN league ID")
                s2 = c2.text_input("espn_s2 (private leagues)", type="password")
                swid = c3.text_input("SWID (private leagues)", type="password")
                remember = st.checkbox("Remember the cookies on this computer (stored in user_settings.json)")
                if league_id and st.button("Test and save"):
                    lg_test = espn.load_league(league_id, int(season), int(week), s2 or None, swid or None,
                                               pool(int(season), int(week), CODE_VERSION))
                    entry = {"platform": "espn", "league_id": league_id, "name": lg_test.name}
                    if remember and s2 and swid:
                        entry.update(espn_s2=s2, swid=swid)
                    settings.add_league(entry, make_default=not saved["leagues"])
                    st.rerun()
            else:
                st.info("Yahoo needs an OAuth app (client ID/secret from developer.yahoo.com) — planned for a "
                        "later version.")
        except Exception as e:  # surface API/auth problems instead of a stack trace
            st.error(f"League lookup failed: {e}")
        if saved["leagues"]:
            st.markdown("**Saved leagues**")
            for x in saved["leagues"]:
                key = settings.league_key(x)
                col1, col2 = st.columns([4, 1])
                col1.write(f"{labels[key]} · `{x['league_id']}`" + (" (default)" if key == saved["default"] else ""))
                if col2.button("Remove", key=f"rm_{key}"):
                    settings.remove_league(key)
                    sync_league.clear()
                    st.rerun()

    lg = league
    if lg is None:
        st.info("Pick a saved league in the sidebar to see its matchups.")
    elif vm is not None:
        st.subheader(f"{lg.name} · week {lg.week}")
        if lg.scoring.unmapped:
            with st.expander(f"{len(lg.scoring.unmapped)} scoring rules not modelled (projections ignore them)"):
                st.write(lg.scoring.unmapped)
        results = league_matchups(lg, proj, vm)
        if not results:
            st.info("No head-to-head matchups found for this week.")
        for r in results:
            with st.container(border=True):
                c1, c2, c3 = st.columns([3, 2, 3])
                c1.markdown(f"**{r['a'].name}**  \n{r['mean_a']:.1f} pts · P10–P90 {r['pct_a'][10]}–{r['pct_a'][90]}")
                c2.markdown(f"<h3 style='text-align:center'>{r['win_a']:.0%} – {1 - r['win_a']:.0%}</h3>",
                            unsafe_allow_html=True)
                c3.markdown(f"**{r['b'].name}**  \n{r['mean_b']:.1f} pts · P10–P90 {r['pct_b'][10]}–{r['pct_b'][90]}")
                with st.expander("Lineups"):
                    cols = ["slot", "name", "team", "opp", "proj", "actual", "p10", "p90", "injury", "locked"]
                    d1, d2 = st.columns(2)
                    d1.dataframe(r["lineup_a"][[c for c in cols if c in r["lineup_a"]]].round(1), hide_index=True)
                    d2.dataframe(r["lineup_b"][[c for c in cols if c in r["lineup_b"]]].round(1), hide_index=True)
        with st.expander("All rosters (incl. bench)"):
            team = st.selectbox("Team", list(lg.teams.values()), format_func=lambda t: t.name)
            st.dataframe(lineup_frame(team, proj, starters_only=False).round(1), hide_index=True)

elif page == "Lineup Optimizer":
    st.header("Lineup optimizer")
    if league is None or vm is None:
        st.info("Pick a saved league in the sidebar (League page to add one).")
        st.stop()
    team_ids = list(league.teams)
    mine = optimizer.find_my_team(league, saved.get("sleeper_username"))
    tid = st.selectbox("Your team", team_ids, index=team_ids.index(mine) if mine in team_ids else 0,
                       format_func=lambda t: league.teams[t].name)
    opp_id = optimizer.opponent_of(league, tid)
    res = optimizer.optimize(league, league.teams[tid], proj, vm,
                             league.teams[opp_id] if opp_id else None)
    objective = "max_win" if opp_id else "max_points"
    if opp_id:
        st.caption(f"Week {league.week} opponent: **{league.teams[opp_id].name}** · optimizing for win "
                   "probability (falls back to points when the difference is within simulation noise)")
    else:
        st.caption("No opponent found this week: optimizing projected points.")

    c1, c2, c3 = st.columns(3)
    cur, best = res["current"], res[objective]
    c1.metric("Current lineup", f"{cur.proj:.1f} pts", f"{cur.win:.0%} to win" if cur.win is not None else None,
              delta_color="off")
    c2.metric("Optimized lineup", f"{best.proj:.1f} pts", f"{best.proj - cur.proj:+.1f} pts")
    if best.win is not None:
        c3.metric("Win probability", f"{best.win:.1%}", f"{(best.win - cur.win) * 100:+.1f} pts")

    mv = optimizer.moves(res, objective)
    if mv:
        st.subheader("Recommended moves")
        for m in mv:
            st.markdown(f"- {m}")
    else:
        st.success("Your current lineup is already optimal.")
    table = optimizer.lineup_table(res, objective)
    empty = table[table.name == "(empty)"].slot.tolist()
    if empty:
        st.warning(f"No eligible player on the roster for: {', '.join(empty)} — check waivers.")
    st.dataframe(table.round(1), hide_index=True, width="stretch")
    if objective == "max_win" and res["max_win"].assign != res["max_points"].assign:
        st.info(f"Max-points lineup would project {res['max_points'].proj:.1f} pts but win only "
                f"{res['max_points'].win:.1%}: the swaps above trade a little expected scoring for variance "
                "that suits this matchup.")
    with st.expander("Full roster"):
        st.dataframe(res["pool"][["name", "position", "slot", "proj", "actual", "p10", "p90", "injury",
                                  "immovable"]].round(1), hide_index=True, width="stretch")
    st.caption("Players whose game is final can't be moved. Win odds use one joint simulation of your roster "
               "and the opponent's starters, including same-game correlations.")

else:
    st.header("Model & backtest")
    path = ARTIFACT_DIR / "backtest_report.json"
    if not path.exists():
        st.info("Run `python scripts/run_backtest.py` to generate the report.")
        st.stop()
    rep = json.loads(path.read_text())
    st.markdown(f"""
Walk-forward test: every projection uses only data from **before** that game. Parameters are tuned on
**{rep['tune_seasons'][0]}–{rep['tune_seasons'][-1]}** and judged once on held-out seasons
**{rep['holdout_seasons'][0]}–{rep['holdout_seasons'][-1]}**. Baseline = the player's recent average (half PPR).
""")
    st.subheader("Holdout accuracy (half PPR)")
    st.dataframe(pd.DataFrame(rep["holdout_metrics"]).round(3), hide_index=True)
    st.subheader("Holdout accuracy by season")
    st.dataframe(pd.DataFrame(rep["holdout_by_season"]).round(3), hide_index=True)
    st.subheader("Floor/ceiling calibration (target: 80% / 50%, 10% each tail)")
    st.dataframe(pd.DataFrame(rep["holdout_coverage"]).round(3), hide_index=True)
    st.subheader(f"Win probability on {rep['n_synthetic_matchups']} held-out synthetic matchups")
    wc = rep["win_calibration"]
    st.dataframe(pd.DataFrame({k: {"Brier (lower=better)": v["brier"], "log loss": v["log_loss"]}
                               for k, v in wc.items()}).T.round(4))
    rel = pd.concat([pd.DataFrame(v["reliability"]).assign(method=k) for k, v in wc.items()])
    st.altair_chart(
        alt.Chart(rel).mark_line(point=True).encode(x=alt.X("pred:Q", title="Predicted win %"),
                                                    y=alt.Y("actual:Q", title="Actual win rate"), color="method:N")
        + alt.Chart(pd.DataFrame({"x": [0, 1]})).mark_line(strokeDash=[4, 4], color="gray").encode(x="x", y="x"),
        width="stretch")
    st.subheader("Learned same-game correlations")
    st.dataframe(pd.DataFrame([{"pair": k, **v} for k, v in rep["correlations"].items()]).round(3),
                 hide_index=True)
    with st.expander("Parameters and tuning history"):
        st.json(rep["params"])
        st.dataframe(pd.DataFrame(rep["tuning_history"]), hide_index=True)
