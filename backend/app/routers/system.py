from __future__ import annotations

import asyncio
import shutil
import sys

from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..agents import llm, qa
from ..agents.document_intelligence import tesseract_status
from ..config import get_settings
from ..database import get_db
from ..events import GLOBAL, bus
from ..models import Project
from .projects import summary

router = APIRouter(prefix="/api", tags=["system"])
ws_router = APIRouter(tags=["ws"])


def _playwright_status() -> dict:
    try:
        import playwright  # noqa: F401
        from playwright._impl._driver import compute_driver_executable  # noqa: F401
    except Exception as e:  # noqa: BLE001
        return {"available": False, "reason": f"Playwright not installed: {e}"}
    s = get_settings()
    if s.kdp_browser_channel or s.kdp_browser_executable:
        return {"available": True, "browser": s.kdp_browser_channel or s.kdp_browser_executable}
    from pathlib import Path
    import os

    roots = [Path(os.environ["PLAYWRIGHT_BROWSERS_PATH"])] if os.environ.get("PLAYWRIGHT_BROWSERS_PATH") else []
    if sys.platform == "win32":
        roots.append(Path(os.environ.get("LOCALAPPDATA", "")) / "ms-playwright")
    elif sys.platform == "darwin":
        roots.append(Path.home() / "Library/Caches/ms-playwright")
    else:
        roots.append(Path.home() / ".cache/ms-playwright")
    exe = "chrome-win64/chrome.exe" if sys.platform == "win32" else "*"
    found = [str(p) for r in roots if r.exists() for p in r.glob("chromium-*") if any(p.glob(exe))]
    if found:
        return {"available": True, "browser": found[-1]}
    for fallback in (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                     r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"):
        if sys.platform == "win32" and Path(fallback).exists():
            return {"available": True, "browser": fallback, "note": "Playwright Chromium missing; using this browser"}
    return {"available": False, "reason": "Chromium for Playwright is not installed. Run: "
                                          "python -m playwright install chromium"}


@router.get("/health")
def health():
    s = get_settings()
    disk = shutil.disk_usage(s.data_dir)
    return {
        "ok": True,
        "tesseract": tesseract_status(),
        "ollama": llm.status(force=True),
        "epubcheck": qa.epubcheck_status(),
        "playwright": _playwright_status(),
        "kindle_previewer": {"available": bool(s.kindle_previewer()), "path": s.kindle_previewer()},
        "data_dir": str(s.data_dir),
        "disk_free_gb": round(disk.free / 1e9, 1),
        "platform": sys.platform,
    }


@router.get("/dashboard")
def dashboard(db: Session = Depends(get_db)):
    ps = db.scalars(select(Project).where(Project.archived.is_(False)).order_by(Project.created_at.desc())).all()
    items = [summary(db, p) for p in ps]
    submitted_states = {"submitted", "under_review", "published", "rejected"}
    completed = [i for i in items if i["kdp_state"] in submitted_states]
    durations = [i["timer"]["elapsed_seconds"] for i in completed if i["timer"]["completed_at"]]
    return {
        "projects": items,
        "stats": {
            "total": len(items),
            "active": sum(1 for i in items if i["kdp_state"] not in submitted_states),
            "processing": sum(1 for i in items if i["has_running_task"]),
            "attention": sum(1 for i in items if i["has_failed_task"]),
            "submitted": len(completed),
            "published": sum(1 for i in items if i["kdp_state"] == "published"),
            "under_target": sum(1 for d in durations if d <= get_settings().workflow_target_minutes * 60),
            "avg_minutes_to_submit": round(sum(durations) / len(durations) / 60, 1) if durations else None,
        },
    }


@ws_router.websocket("/ws")
async def ws_global(ws: WebSocket):
    await _pump(ws, GLOBAL)


@ws_router.websocket("/ws/projects/{pid}")
async def ws_project(ws: WebSocket, pid: str):
    await _pump(ws, pid)


async def _pump(ws: WebSocket, channel: str) -> None:
    await ws.accept()
    q = bus.subscribe(channel)
    try:
        await ws.send_json({"type": "hello", "channel": channel})
        while True:
            event = await q.get()
            await ws.send_json(event)
    except WebSocketDisconnect:
        pass
    except asyncio.CancelledError:
        # The server is shutting down (Ctrl+C) while a browser tab is connected: end quietly
        # instead of printing a traceback.
        pass
    except Exception:  # noqa: BLE001
        pass
    finally:
        bus.unsubscribe(channel, q)
