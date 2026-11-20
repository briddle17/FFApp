"""Which fantasy basketball FORMAT is a league playing: weekly lock-in, best ball or H2H categories.

What was verified and what was not (Phase 5, 2026-11-19; docs/NBA_API.md "Formats" repeats this):

  VERIFIED on live public data (six real Sleeper NBA leagues reached through the user graph of the owner's leagues,
  2025 and 2026): every NBA league has `settings.game_mode = 1`, `settings.type = 0` (redraft), NO `best_ball` key
  and nothing category-like in `settings`, the league body or `scoring_settings` (pure per-stat points weights).
  `game_mode = 1` is Lock-In. Sleeper's support pages (League Formats & Game Modes; Basketball guide) list Lock-In
  (the default) and Game Pick (only for leagues renewed into 2026-27) and say Rotisserie, Head-to-Head Categories
  and 9-Cat "may be considered in the future" with "no plans to offer them now". So today Sleeper NBA has NO
  categories format and the only NBA game mode we have ever seen is Lock-In.
  VERIFIED for football: NFL league settings carry `best_ball` (0 here). Sleeper's best-ball help article (football
  framed) says lineups are set automatically from the top scorers EACH WEEK and are always locked.
  ASSUMED (no real league exists to read): that an NBA best-ball league would set `settings.best_ball = 1` like
  football, with a weekly scoring period (Sleeper's NBA scoring weeks are Mon-Sun); that a categories league would
  announce itself in a `scoring_type` / `scoring_format`-like field containing "cat", or a `settings.categories` /
  `settings.cats` list. All of those guesses are in `detect` below and every use is labelled `verified: false`.

Because Sleeper cannot be relied on to say, a saved league entry may carry an explicit override that always wins:
    {"format": "bestball" | "categories" | "lockin", "categories": "9cat" | "8cat" | [keys], "period": "week" | "day"}
(`PUT /api/nba/leagues/{key}/format` writes it). Rosters, opponents and the roster slots still come from Sleeper's
league JSON, so a category league needs a Sleeper league (or a league mirrored there) to supply them.
"""
from __future__ import annotations

LOCKIN, BESTBALL, CATEGORIES = "lockin", "bestball", "categories"
POINTS, ROTO = "points", "roto"           # ESPN only: head-to-head points (lineups set by the manager) and rotisserie
FORMATS = (LOCKIN, BESTBALL, CATEGORIES)  # what a saved override may name (and what GET /formats lists)
LABELS = {LOCKIN: "Weekly lock-in", BESTBALL: "Best ball", CATEGORIES: "Head-to-head categories",
          POINTS: "Head-to-head points", ROTO: "Rotisserie"}
PERIODS = ("week", "day")

# Category catalogue. kind "count": the per-game stat summed over the week. kind "pct": made / attempts, always from
# the SUMMED makes and attempts (never an average of percentages). `lower` = lower is better.
CATEGORY_INFO = {
    "pts": {"label": "Points", "short": "PTS", "kind": "count", "stat": "pts", "lower": False},
    "reb": {"label": "Rebounds", "short": "REB", "kind": "count", "stat": "reb", "lower": False},
    "ast": {"label": "Assists", "short": "AST", "kind": "count", "stat": "ast", "lower": False},
    "stl": {"label": "Steals", "short": "STL", "kind": "count", "stat": "stl", "lower": False},
    "blk": {"label": "Blocks", "short": "BLK", "kind": "count", "stat": "blk", "lower": False},
    "tpm": {"label": "3-pointers made", "short": "3PM", "kind": "count", "stat": "tpm", "lower": False},
    "fgpct": {"label": "Field goal %", "short": "FG%", "kind": "pct", "num": "fgm", "den": "fga", "lower": False},
    "ftpct": {"label": "Free throw %", "short": "FT%", "kind": "pct", "num": "ftm", "den": "fta", "lower": False},
    "tov": {"label": "Turnovers", "short": "TO", "kind": "count", "stat": "tov", "lower": True},
}
CATEGORY_SETS = {"9cat": ["pts", "reb", "ast", "stl", "blk", "tpm", "fgpct", "ftpct", "tov"],
                 "8cat": ["pts", "reb", "ast", "stl", "blk", "tpm", "fgpct", "ftpct"]}
ALIASES = {"pts": "pts", "points": "pts", "p": "pts", "reb": "reb", "rebounds": "reb", "trb": "reb", "ast": "ast",
           "assists": "ast", "stl": "stl", "steals": "stl", "blk": "blk", "blocks": "blk", "tpm": "tpm", "3pm": "tpm",
           "3pt": "tpm", "fg3m": "tpm", "threes": "tpm", "fgpct": "fgpct", "fg%": "fgpct", "fg_pct": "fgpct",
           "fgp": "fgpct", "ftpct": "ftpct", "ft%": "ftpct", "ft_pct": "ftpct", "ftp": "ftpct", "tov": "tov",
           "to": "tov", "turnovers": "tov"}


def normalize_categories(spec) -> tuple[list[str], list[str]]:
    """A category spec -> (category keys in CATEGORY_INFO order, unknown names). `spec` is "9cat" / "8cat", a list
    of names, or a {name: truthy} dict. Unknown names are returned, never silently dropped."""
    if isinstance(spec, str) and spec.lower() in CATEGORY_SETS:
        return list(CATEGORY_SETS[spec.lower()]), []
    items = [k for k, v in spec.items() if v] if isinstance(spec, dict) else list(spec or [])
    keys, bad = [], []
    for it in items:
        k = ALIASES.get(str(it).strip().lower().replace(" ", ""))
        if k is None:
            bad.append(str(it))
        elif k not in keys:
            keys.append(k)
    return [k for k in CATEGORY_INFO if k in keys], bad


def category_defs(keys: list[str]) -> list[dict]:
    return [{"key": k, **CATEGORY_INFO[k]} for k in keys]


def _cat_spec(lg: dict, st: dict):
    """The category list a league body declares, if any (assumed field names, see the module docstring)."""
    for src in (st, lg):
        for k in ("categories", "cats", "stat_categories"):
            if src.get(k):
                return src[k]
    return None


def detect(settings: dict | None, league_body: dict | None = None, entry: dict | None = None) -> dict:
    """The league's format and why. `settings` = Sleeper league `settings`, `league_body` = the league JSON (for
    top-level fields), `entry` = the saved league entry (its `format` override wins).

    Returns {format, label, source ("saved override" | "sleeper settings" | "default"), verified, evidence [str],
    period ("week" | "day"), categories [keys] (categories format only), unknown_categories, notes [str]}.
    `verified` is true only for what has been read from real Sleeper data: Lock-In from game_mode = 1."""
    st, lg, entry = settings or {}, league_body or {}, entry or {}
    out = {"format": LOCKIN, "label": LABELS[LOCKIN], "source": "default", "verified": False, "evidence": [],
           "period": "week", "categories": [], "unknown_categories": [], "notes": []}
    spec, fmt = None, None
    ov = str(entry.get("format") or "").lower()
    if ov in FORMATS:
        fmt, out["source"] = ov, "saved override"
        out["evidence"].append(f"saved league entry says format={ov}")
        spec = entry.get("categories")
        if entry.get("period") in PERIODS:
            out["period"] = entry["period"]
        out["verified"] = True            # the owner said so
    elif str(st.get("best_ball", "")).lower() in ("1", "true"):
        fmt, out["source"] = BESTBALL, "sleeper settings"
        out["evidence"].append("settings.best_ball = 1 (the football key; never seen on a real NBA league)")
    else:
        hint = [f"{k}={v}" for src in (st, lg) for k, v in src.items()
                if k in ("scoring_type", "scoring_format", "league_scoring", "type_scoring") and "cat" in str(v).lower()]
        spec = _cat_spec(lg, st)
        if hint or spec:
            fmt, out["source"] = CATEGORIES, "sleeper settings"
            out["evidence"] += hint or ["settings carry a category list"]
        elif st.get("game_mode") == 1:
            fmt, out["source"], out["verified"] = LOCKIN, "sleeper settings", True
            out["evidence"].append("settings.game_mode = 1 (Lock-In; every real NBA league seen has it)")
        else:
            fmt = LOCKIN
            gm = st.get("game_mode")
            out["notes"].append(f"no format field recognised (game_mode={gm!r}): treated as weekly lock-in")
    out["format"], out["label"] = fmt, LABELS[fmt]
    if fmt == CATEGORIES:
        keys, bad = normalize_categories(spec if spec else "9cat")
        if not spec:
            out["notes"].append("no category list in the league: the standard 9 categories are assumed "
                                "(set categories on the saved league to change it)")
        if not keys:
            keys, bad = list(CATEGORY_SETS["9cat"]), bad + ["(no usable category)"]
        out["categories"], out["unknown_categories"] = keys, bad
        if bad:
            out["notes"].append("unsupported categories ignored: " + ", ".join(bad))
        out["period"] = "week"
    if fmt == BESTBALL:
        out["notes"].append("Sleeper's best ball scores each WEEK (football help article); the NBA period is assumed "
                            "weekly, override with period=day for a daily best-ball league")
    return out
