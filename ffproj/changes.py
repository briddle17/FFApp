"""What changed: projection snapshots, and why a player's projection moved between two of them.

Snapshots. Whenever this week's projections are rebuilt (at most every 15 minutes, by the lineup-alert job or
any page), the projection and its parts are saved to the journal if anything moved:
journal/projections/<season>-w<WW>/<scoring>/<UTC stamp>_<content hash>.parquet. Snapshots are per scoring
system, since points (and the expert blend) depend on it.

Explaining a change. A skill player's points are a sum over three opportunity channels (targets, carries,
dropbacks), each

    chance to play  x  team volume  x  share  x  points per opportunity  x  expert factor

(the expert factor is ffproj.ros.blend_week's scaling toward the consensus). The change between two snapshots
is split across these factors with the Shapley rule: average each factor's effect over every order of applying
the changes. The split is exact, so the parts add up to the total change; what is left ("other") is rounding.
K and D/ST have no channels; their change splits between the model and the expert factor.

Triggers name what set a change off: an injury ruling for the player or a teammate, a Vegas line move, the
expert consensus, else a model update (new games, new data).
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from itertools import combinations
from math import factorial
from pathlib import Path

import numpy as np
import pandas as pd

from . import journal
from .live import OUT_STATUSES
from .scoring import Scoring

STAT_COLS = ["pass_att", "pass_cmp", "pass_yds", "pass_td", "pass_int", "rush_att", "rush_yds", "rush_td",
             "targets", "rec", "rec_yds", "rec_td", "fum_lost"]
SNAP_COLS = ["player_id", "name", "position", "team", "opp", "game_id", "injury", "locked", "actual", "proj",
             "model_proj", "expert_factor", "p_play", "team_implied", "game_total", "margin_line", "tshare", "cshare",
             "qshare"] + STAT_COLS
MIN_CHANGE = 0.5      # changes smaller than this (points) are hidden by default: keeps the feed calm
SHOW_PART = 0.05      # parts smaller than this are folded into nothing (they still count in the total)

# channel -> (opportunity column, share column, volume label, share label, efficiency label)
CHANNELS = {
    "targets": ("targets", "tshare", "Team pass attempts", "Target share", "Points per target"),
    "carries": ("rush_att", "cshare", "Team carries", "Carry share", "Points per carry"),
    "pass": ("pass_att", "qshare", "Team pass attempts", "Dropback share", "Points per dropback"),
}
FACTORS = ["play", "volume", "role", "efficiency", "experts"]


# ---------------------------------------------------------------------------- snapshots

def scoring_key(s: Scoring) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", s.name.lower()).strip("-") or "scoring"
    return f"{slug}-{hashlib.sha1(json.dumps(s.to_dict(), sort_keys=True).encode()).hexdigest()[:8]}"


def _dir(season: int, week: int, s: Scoring) -> Path:
    return journal.root() / "projections" / f"{season}-w{week:02d}" / scoring_key(s)


def snapshot(season: int, week: int, s: Scoring, proj: pd.DataFrame) -> Path | None:
    """Save `proj` (ffproj state.projections output) if it differs from the latest snapshot. Returns the path."""
    snap = proj[[c for c in SNAP_COLS if c in proj]].drop_duplicates("player_id").reset_index(drop=True)
    num = snap.select_dtypes("number").columns
    digest = hashlib.sha1(pd.util.hash_pandas_object(snap.assign(**{c: snap[c].round(3) for c in num}),
                                                     index=False).to_numpy().tobytes()).hexdigest()[:12]
    d = _dir(season, week, s)
    last = sorted(d.glob("*.parquet"))
    if last and last[-1].stem.endswith(digest):
        return None
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}_{digest}.parquet"
    snap.to_parquet(path, index=False)
    return path


def snapshots(season: int, week: int, s: Scoring) -> list[tuple[datetime, Path]]:
    """(taken at, path) for every snapshot of this week and scoring, oldest first."""
    out = []
    for p in sorted(_dir(season, week, s).glob("*.parquet")):
        out.append((datetime.strptime(p.stem.split("_")[0], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc), p))
    return out


def history(season: int, week: int, s: Scoring, player_id: str) -> list[dict]:
    """The player's projection in every snapshot this week (only points where it moved)."""
    out = []
    for ts, p in snapshots(season, week, s):
        row = pd.read_parquet(p, columns=["player_id", "proj", "injury"]).query("player_id == @player_id")
        if row.empty:
            continue
        r = row.iloc[0]
        if out and abs(out[-1]["proj"] - float(r.proj)) < 0.01 and out[-1]["injury"] == r.injury:
            continue
        out.append({"ts": ts.isoformat(), "proj": round(float(r.proj), 2), "injury": r.injury or ""})
    return out


# ---------------------------------------------------------------------------- explaining a change

def shapley(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Exact split of prod(b) - prod(a) across factors (rows: items, columns: factors)."""
    n, k = a.shape
    out = np.zeros((n, k))
    for i in range(k):
        others = [j for j in range(k) if j != i]
        for r in range(k):
            w = factorial(r) * factorial(k - r - 1) / factorial(k)
            for S in combinations(others, r):
                base = np.ones(n)
                for j in others:
                    base = base * (b[:, j] if j in S else a[:, j])
                out[:, i] += w * base * (b[:, i] - a[:, i])
    return out


def _channel_points(df: pd.DataFrame, s: Scoring) -> dict[str, np.ndarray]:
    """Points per channel; they add up to ffproj.scoring.offense_points (2-pt plays are not projected)."""
    c = {k: df[k].fillna(0).to_numpy(float) if k in df else np.zeros(len(df)) for k in STAT_COLS}
    touches = c["rush_att"] + c["rec"] + c["pass_att"]
    fum = np.divide(c["fum_lost"], touches, out=np.zeros(len(df)), where=touches > 0) * s.fum_lost
    te = (df.position.to_numpy() == "TE") * s.rec_bonus_te
    return {
        "targets": (c["targets"] * s.targets + c["rec"] * (s.rec + te) + c["rec_yds"] * s.rec_yds
                    + c["rec_td"] * s.rec_td + c["rec"] * fum),
        "carries": c["rush_att"] * s.rush_att + c["rush_yds"] * s.rush_yds + c["rush_td"] * s.rush_td
                   + c["rush_att"] * fum,
        "pass": (c["pass_att"] * (s.pass_att + s.pass_inc) + c["pass_cmp"] * (s.pass_cmp - s.pass_inc)
                 + c["pass_yds"] * s.pass_yds + c["pass_td"] * s.pass_td + c["pass_int"] * s.pass_int
                 + c["pass_att"] * fum),
    }


def _factors(df: pd.DataFrame, s: Scoring) -> tuple[np.ndarray, dict]:
    """Chance to play, and per channel (volume, share, points per opportunity); NaN where undefined."""
    out_now = df.injury.fillna("").isin(OUT_STATUSES).to_numpy()
    w = np.where(out_now, 0.0, df.p_play.astype(float).fillna(0.0).to_numpy())
    pts = _channel_points(df, s)
    ch = {}
    for name, (opp_col, share_col, *_) in CHANNELS.items():
        n = df[opp_col].astype(float).fillna(0.0).to_numpy()
        share = df[share_col].astype(float).to_numpy()
        cond = np.divide(n, w, out=np.full(len(df), np.nan), where=w > 0)
        vol = np.divide(cond, share, out=np.full(len(df), np.nan), where=np.nan_to_num(share) > 0)
        eff = np.divide(pts[name], n, out=np.full(len(df), np.nan), where=n > 0)
        ch[name] = (vol, share, eff)
    return w, ch


RULED = {"Out": "ruled out", "Doubtful": "listed doubtful", "IR": "placed on IR", "Inactive": "inactive"}


def _trigger_text(old: str, new: str) -> str:
    if new in OUT_STATUSES:
        return RULED.get(new, f"ruled {new}")
    if old in OUT_STATUSES:
        return "cleared to play" if not new else f"back ({new.lower()})"
    return f"now {new.lower()}" if new else f"no longer {old.lower()}"


def explain(old: pd.DataFrame, new: pd.DataFrame, s: Scoring, min_change: float = MIN_CHANGE) -> tuple[list, int]:
    """Why each player's projection moved from `old` to `new` (two snapshots). Returns (changes sorted by size,
    number hidden below `min_change`). Players whose game is final are skipped."""
    m = new.merge(old, on="player_id", how="left", suffixes=("", "_0"))
    # Final games are history, not news. (Players ruled out are "locked" at 0 too, but have no actual score.)
    final = m.locked.fillna(False).astype(bool) & m.get("actual", pd.Series(np.nan, index=m.index)).notna()
    m = m[~final].reset_index(drop=True)
    for c in ("proj", "proj_0"):
        m[c] = m[c].astype(float).fillna(0.0)
    m["delta"] = m.proj - m.proj_0
    teammates = _status_changes(_side(m, "_0"), m)
    hidden = int(((m.delta.abs() >= 0.01) & (m.delta.abs() < min_change)).sum())
    m = m[m.delta.abs() >= max(min_change, 0.01)].reset_index(drop=True)
    if m.empty:
        return [], hidden

    o = _side(m, "_0")
    w0, ch0 = _factors(o, s)
    w1, ch1 = _factors(m, s)
    f0 = o.expert_factor.astype(float).fillna(1.0).to_numpy()
    f1 = m.expert_factor.astype(float).fillna(1.0).to_numpy()
    skill = ~m.position.isin(["K", "DST"]).to_numpy()

    parts = {k: np.zeros(len(m)) for k in ["play", "experts", "model"]}
    detail = {}
    for name in CHANNELS:
        (v0, s0, e0), (v1, s1, e1) = ch0[name], ch1[name]
        # A factor undefined on one side (ruled out, no role, no snaps) takes the other side's value: the
        # product is 0 there either way, and the change is credited to what actually moved. A share of exactly
        # 0 is a real role change and stays.
        v0, v1 = np.where(np.isnan(v0), v1, v0), np.where(np.isnan(v1), v0, v1)
        e0, e1 = np.where(np.isnan(e0), e1, e0), np.where(np.isnan(e1), e0, e1)
        s0, s1 = np.where(np.isnan(s0), s1, s0), np.where(np.isnan(s1), s0, s1)
        a = np.nan_to_num(np.column_stack([w0, v0, s0, e0, f0]))
        b = np.nan_to_num(np.column_stack([w1, v1, s1, e1, f1]))
        phi = shapley(a, b) * skill[:, None]
        parts["play"] += phi[:, 0]
        parts["experts"] += phi[:, 4]
        detail[name] = {"volume": (phi[:, 1], v0, v1), "role": (phi[:, 2], s0, s1), "efficiency": (phi[:, 3], e0, e1)}
    # K / D/ST: model points x expert factor.
    mp0, mp1 = o.model_proj.astype(float).fillna(0.0).to_numpy(), m.model_proj.astype(float).fillna(0.0).to_numpy()
    phi = shapley(np.column_stack([mp0, f0]), np.column_stack([mp1, f1])) * (~skill)[:, None]
    parts["model"] += phi[:, 0]
    parts["experts"] += phi[:, 1]
    # A kicker or D/ST ruled out (or back) changed because of availability, not the game environment.
    flipped = o.injury.fillna("").isin(OUT_STATUSES).to_numpy() != m.injury.fillna("").isin(OUT_STATUSES).to_numpy()
    moved = ~skill & flipped
    parts["play"][moved] += parts["model"][moved]
    parts["model"][moved] = 0.0

    rows = []
    for i, r in m.iterrows():
        items = [{"key": "play", "label": "Chance to play", "points": parts["play"][i], "from": w0[i], "to": w1[i],
                  "unit": "pct"}]
        for name, (_, _, vlab, slab, elab) in CHANNELS.items():
            d = detail[name]
            items.append({"key": f"volume.{name}", "label": vlab, "points": d["volume"][0][i],
                          "from": d["volume"][1][i], "to": d["volume"][2][i], "unit": "num"})
            items.append({"key": f"role.{name}", "label": slab, "points": d["role"][0][i],
                          "from": d["role"][1][i], "to": d["role"][2][i], "unit": "pct"})
            items.append({"key": f"efficiency.{name}", "label": elab, "points": d["efficiency"][0][i],
                          "from": d["efficiency"][1][i], "to": d["efficiency"][2][i], "unit": "pts"})
        items.append({"key": "model", "label": "Model (Vegas & matchup)", "points": parts["model"][i],
                      "from": mp0[i], "to": mp1[i], "unit": "pts"})
        items.append({"key": "experts", "label": "Expert consensus", "points": parts["experts"][i],
                      "from": f0[i], "to": f1[i], "unit": "factor"})
        merged = _merge_volume(items)
        explained = sum(x["points"] for x in merged)
        merged.append({"key": "other", "label": "Rounding and other", "points": r.delta - explained,
                       "from": None, "to": None, "unit": None})
        shown = sorted([x for x in merged if abs(x["points"]) >= SHOW_PART], key=lambda x: -abs(x["points"]))
        rows.append({"player_id": r.player_id, "name": r["name"], "position": r.position, "team": r.team,
                     "opp": r.opp, "injury": r.injury or "", "injury_from": o.injury[i] if isinstance(o.injury[i], str) else "",
                     "proj_from": r.proj_0, "proj_to": r.proj, "delta": r.delta, "parts": shown,
                     "triggers": _triggers(i, r, o, teammates, f0[i], f1[i])})
    rows.sort(key=lambda x: -abs(x["delta"]))
    return rows, hidden


def _side(m: pd.DataFrame, suffix: str) -> pd.DataFrame:
    """The old snapshot's columns of a merged frame, under their own names (position from the new side)."""
    o = m[["player_id"]].copy()
    for c in SNAP_COLS[1:]:
        o[c] = m[f"{c}{suffix}"] if f"{c}{suffix}" in m else np.nan
    o["position"] = o.position.fillna(m.position)
    return o


def _merge_volume(items: list[dict]) -> list[dict]:
    """Targets and dropbacks both scale with team pass attempts: one "Team pass attempts" line, showing the
    from/to of whichever channel carries more of the change."""
    out, vol = [], {}
    for x in items:
        x = dict(x)
        prev = vol.get(x["label"]) if x["key"].startswith("volume.") else None
        if prev is None:
            vol[x["label"]] = x
            out.append(x)
            continue
        if abs(x["points"]) > abs(prev["points"]):
            prev.update({"from": x["from"], "to": x["to"]})
        prev["points"] += x["points"]
    return out


def _status_changes(o: pd.DataFrame, m: pd.DataFrame) -> pd.DataFrame:
    """Players whose availability flipped (in or out of OUT_STATUSES) between the snapshots."""
    old = o.injury.fillna("").astype(str)
    new = m.injury.fillna("").astype(str)
    flip = old.isin(OUT_STATUSES) != new.isin(OUT_STATUSES)
    ch = pd.DataFrame({"player_id": m.player_id, "name": m["name"], "team": m.team, "position": m.position,
                       "old": old, "new": new,
                       "weight": np.maximum(m.proj, m.proj_0)})[flip]
    return ch.sort_values("weight", ascending=False)


def _triggers(i, r, o, teammates, f0, f1) -> list[str]:
    out = []
    old_inj = o.injury[i] if isinstance(o.injury[i], str) else ""
    new_inj = r.injury or ""
    if old_inj != new_inj:
        out.append(f"{r['name']} {_trigger_text(old_inj, new_inj)}")
    elif r.position not in ("K", "DST"):  # a teammate's ruling moves volume between skill players
        mates = teammates[(teammates.team == r.team) & (teammates.player_id != r.player_id)
                          & ~teammates.position.isin(["K", "DST"])]
        mates = mates.assign(other=mates.position != r.position).sort_values(["other", "weight"],
                                                                             ascending=[True, False]).head(2)
        out += [f"{t['name']} {_trigger_text(t.old, t.new)}" for _, t in mates.iterrows()]
    ti0, ti1 = o.team_implied[i], r.team_implied
    if pd.notna(ti0) and pd.notna(ti1) and abs(ti1 - ti0) >= 0.5:
        out.append(f"Team total {ti0:.1f} → {ti1:.1f}")
    sp0, sp1 = o.margin_line[i], r.margin_line
    if pd.notna(sp0) and pd.notna(sp1) and abs(sp1 - sp0) >= 1:
        out.append(f"Spread {sp0:+.1f} → {sp1:+.1f}")
    if abs(f1 - f0) >= 0.02:
        out.append("Expert consensus moved")
    if pd.isna(o["name"][i]):
        out.append("New to the player pool")
    return out or ["Model update (new games or data)"]
