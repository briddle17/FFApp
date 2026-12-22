"""FastAPI app: JSON API under /api, and the built React app (web/dist) for everything else."""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from ffproj import __version__
from ffproj.nba import pointsjob
from ffproj.config import ROOT

from . import alerts_job, prewarm
from .routers import meta, nba, nfl


@asynccontextmanager
async def lifespan(_: FastAPI):
    alerts_job.start()  # pre-kickoff lineup alerts (FFAPP_NO_ALERTS=1 turns it off)
    pointsjob.start()   # basketball: Sleeper credited-points snapshots for lock inference (same switch)
    prewarm.start()     # builds each saved league's slow pages in the background (FFAPP_NO_PREWARM=1 turns it off)
    yield
    prewarm.stop()
    alerts_job.stop()
    pointsjob.stop()


app = FastAPI(title="FantasyProjections", version=__version__, lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
                   allow_methods=["*"], allow_headers=["*"])
app.include_router(meta.router)
app.include_router(nfl.router)
app.include_router(nba.router)  # new sports: add their router here and an entry in ffproj/sports.py

DIST = ROOT / "web" / "dist"
if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        """Client-side routes (e.g. /nfl/projections) all serve index.html."""
        f = DIST / path
        return FileResponse(f if path and f.is_file() else DIST / "index.html")
