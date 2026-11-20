"""Sport-agnostic endpoints: available sports, saved leagues, user settings, cache control."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ffproj import settings
from ffproj.sports import SPORTS

from .. import state

router = APIRouter(prefix="/api")


@router.get("/health")
def health():
    return {"ok": True, "code_version": state.code_version()}


@router.get("/sports")
def sports():
    return [s.to_dict() for s in SPORTS.values()]


class SettingsPatch(BaseModel):
    sleeper_username: str | None = None
    default: str | None = None


def _settings_view() -> dict:
    d = settings.load()
    leagues = [{"key": settings.league_key(x), "platform": x["platform"], "league_id": x["league_id"],
                "name": x.get("name", x["league_id"]), "sport": x.get("sport", "nfl"),
                "has_credentials": bool(x.get("espn_s2"))} for x in d["leagues"]]
    return {"leagues": leagues, "default": d.get("default"), "sleeper_username": d.get("sleeper_username")}


@router.get("/settings")
def get_settings():
    return _settings_view()


@router.patch("/settings")
def patch_settings(body: SettingsPatch):
    d = settings.load()
    if body.sleeper_username is not None:
        d["sleeper_username"] = body.sleeper_username
    if body.default is not None:
        if body.default and body.default not in {settings.league_key(x) for x in d["leagues"]}:
            raise HTTPException(404, "unknown league")
        d["default"] = body.default or None
    settings.save(d)
    return _settings_view()


class LeagueIn(BaseModel):
    platform: str          # sleeper | espn
    league_id: str
    name: str | None = None
    sport: str = "nfl"
    espn_s2: str | None = None
    swid: str | None = None
    team_id: str | None = None     # ESPN basketball: the owner's team (GET /api/nba/leagues/espn-lookup lists them)


@router.post("/leagues")
def add_league(body: LeagueIn):
    if body.platform not in ("sleeper", "espn"):
        raise HTTPException(400, "platform must be sleeper or espn")
    entry = {"platform": body.platform, "league_id": body.league_id, "name": body.name or body.league_id,
             "sport": body.sport}
    if body.espn_s2 and body.swid:
        entry.update(espn_s2=body.espn_s2, swid=body.swid)
    if body.team_id:
        entry["team_id"] = str(body.team_id)
    settings.add_league(entry)
    state.clear("league")
    if body.sport == "nfl":
        from api import alerts_job
        alerts_job.warm_league(settings.league_key(entry))  # Receipts are graded before the page is first opened
    return _settings_view()


@router.delete("/leagues/{key}")
def delete_league(key: str):
    settings.remove_league(key)
    state.clear("league")
    return _settings_view()


@router.post("/refresh")
def refresh():
    """Drop cached projections and league syncs (e.g. right after games finish)."""
    if not state.fresh_ok("refresh"):      # taps within 30 s of the last one would only repeat the same rebuild
        return {"ok": True, "throttled": True}
    for p in ("proj", "league", "pool"):
        state.clear(p)
    return {"ok": True}
