"""BookPilot AI — FastAPI application."""
from __future__ import annotations

import asyncio
import logging
import logging.handlers
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import activity
from .auth import AuthMiddleware
from .auth import router as auth_router
from .config import REPO_ROOT, get_settings
from .database import init_db
from .events import bus
from .jobs import runner
from .kdp import service as kdp_service
from .kdp.automation import agent
from .pipeline import register_jobs
from .security import LocalOnlyMiddleware
from .routers import design, kdp, manuscript, production, projects, system, workflow, writer


def _setup_logging() -> None:
    s = get_settings()
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    root = logging.getLogger()
    if any(getattr(h, "_bookpilot", False) for h in root.handlers):
        return
    fh = logging.handlers.RotatingFileHandler(s.log_dir / "bookpilot.log", maxBytes=5_000_000, backupCount=5,
                                              encoding="utf-8")
    fh.setFormatter(fmt)
    fh._bookpilot = True  # type: ignore[attr-defined]
    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    sh._bookpilot = True  # type: ignore[attr-defined]
    root.addHandler(fh)
    root.addHandler(sh)
    root.setLevel(logging.INFO)


@asynccontextmanager
async def lifespan(app: FastAPI):
    _setup_logging()
    init_db()
    register_jobs()
    bus.bind_loop(asyncio.get_running_loop())
    n_jobs = runner.recover_after_restart()
    n_kdp = kdp_service.recover_after_restart()
    if n_jobs or n_kdp:
        activity.record(None, f"Recovered after restart: {n_jobs} interrupted task(s), {n_kdp} KDP session(s) "
                              "need reconnecting", level="warning")
    yield
    agent.shutdown()
    runner.shutdown()


app = FastAPI(title="BookPilot AI", version="1.0.0", lifespan=lifespan,
              description="Your PDF. Your Book. Published.")
app.add_middleware(AuthMiddleware)  # inside CORS, so the website can read "please sign in"
app.add_middleware(CORSMiddleware, allow_origins=get_settings().cors_origin_list, allow_credentials=True,
                   allow_methods=["*"], allow_headers=["*"])
# Added last, so it runs first.
app.add_middleware(LocalOnlyMiddleware, allowed_origins=get_settings().cors_origin_list,
                   allowed_hosts=get_settings().allowed_host_list)

for r in (auth_router, projects.router, writer.router, manuscript.router, design.router, production.router, kdp.router, kdp.global_router,
          workflow.router, workflow.global_router, system.router, system.ws_router):
    app.include_router(r)


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    logging.getLogger("bookpilot").exception("Unhandled error on %s", request.url.path)
    return JSONResponse(status_code=500, content={"detail": f"Internal error: {type(exc).__name__}: {exc}"})


# Serve the built frontend (single-port production mode) if it exists.
DIST = REPO_ROOT / "frontend" / "dist"
if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str):
        candidate = (DIST / full_path).resolve()
        if full_path and DIST.resolve() in candidate.parents and candidate.is_file():
            return FileResponse(candidate)
        # never cache the page shell, so an installed update shows up on the next reload
        return FileResponse(DIST / "index.html", headers={"Cache-Control": "no-cache, must-revalidate"})
