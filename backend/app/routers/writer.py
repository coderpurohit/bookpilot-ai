"""Writer mode API: plan, approve, write, progress."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .. import activity, services, writing
from ..database import get_db
from ..jobs import UserFacingError, runner, task_to_dict
from .projects import project_or_404

router = APIRouter(prefix="/api/projects/{pid}/writer", tags=["writer"])


def _state(db: Session, pid: str) -> dict:
    out = writing.state(pid)
    for job in ("plan_book", "write_book", "finish_written_book"):
        t = services.last_task(db, pid, job)
        out[f"{job}_task"] = task_to_dict(t) if t else None
    return out


def _writer_or_400(pid: str) -> None:
    if not writing.is_writer(pid):
        raise HTTPException(400, "This project publishes an existing manuscript; Writer mode is not on.")


@router.get("")
def get_state(pid: str, db: Session = Depends(get_db)):
    project_or_404(db, pid)
    return _state(db, pid)


class Settings(BaseModel):
    length: str | None = None
    tone: str | None = None
    audience: str | None = None
    author: str | None = None
    instructions: str | None = None
    model: str | None = None


@router.put("/settings")
def put_settings(pid: str, body: Settings, db: Session = Depends(get_db)):
    project_or_404(db, pid)
    cur = writing.settings_of(pid) or {}
    cur.update({k: v for k, v in body.model_dump().items() if v is not None})
    writing.save_settings(pid, cur)
    return _state(db, pid)


@router.post("/enable")
def enable(pid: str, body: Settings, db: Session = Depends(get_db)):
    """Switch an uploaded project to Writer mode (its PDF becomes source material)."""
    p = project_or_404(db, pid)
    if services.submission(db, pid) and services.submission(db, pid).submitted_at:
        raise HTTPException(409, "This book was already submitted to KDP.")
    writing.save_settings(pid, body.model_dump())
    if p.extraction_path:
        runner.submit(pid, "plan_book", "Design the book from the source material")
    activity.record(pid, "Writer mode on: the PDF is source material for a new book", stage="structuring")
    return _state(db, pid)


@router.post("/plan")
def replan(pid: str, db: Session = Depends(get_db)):
    project_or_404(db, pid)
    _writer_or_400(pid)
    runner.submit(pid, "plan_book", "Design the book from the source material")
    return _state(db, pid)


class Approve(BaseModel):
    title: str | None = None
    subtitle: str | None = None
    premise: str | None = None
    chapters: list[dict[str, Any]] | None = None


@router.post("/approve")
def approve(pid: str, body: Approve, db: Session = Depends(get_db)):
    project_or_404(db, pid)
    _writer_or_400(pid)
    try:
        plan = writing.approve_plan(pid, body.model_dump(exclude_none=True))
    except UserFacingError as e:
        raise HTTPException(409, str(e)) from e
    activity.record(pid, f"Book plan approved: “{plan['title']}”, {len(plan['chapters'])} chapters — writing",
                    stage="structuring")
    runner.submit(pid, "write_book", f"Write “{plan['title']}”")
    return _state(db, pid)


@router.get("/chapters/{ci}")
def chapter_preview(pid: str, ci: int, db: Session = Depends(get_db)):
    project_or_404(db, pid)
    plan = writing.plan_of(pid)
    if not plan or not 0 <= ci < len(plan["chapters"]):
        raise HTTPException(404, "No such chapter.")
    return {"title": plan["chapters"][ci]["title"], "text": writing.chapter_text(pid, ci)}
