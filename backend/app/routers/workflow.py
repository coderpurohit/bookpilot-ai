from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import workflow
from ..database import get_db
from ..jobs import UserFacingError, runner, task_to_dict
from ..models import ActivityLog, WorkflowTask
from ..storage import iso
from .projects import project_or_404

router = APIRouter(prefix="/api/projects/{pid}", tags=["workflow"])
global_router = APIRouter(prefix="/api", tags=["workflow"])


def activity_dict(a: ActivityLog) -> dict:
    return {"id": a.id, "project_id": a.project_id, "level": a.level, "stage": a.stage, "message": a.message,
            "details": a.details, "created_at": iso(a.created_at)}


@router.get("/workflow")
def get_workflow(pid: str, db: Session = Depends(get_db)):
    return workflow.status(db, project_or_404(db, pid))


@router.post("/workflow/stop-timer")
def stop_timer(pid: str, db: Session = Depends(get_db)):
    """Stop the 120-minute clock by hand (e.g. KDP's weekly limit means submission is days away).
    It is recorded as stopped by you, never as a completed submission."""
    from .. import activity
    from ..models import AppSetting, utcnow

    p = project_or_404(db, pid)
    if p.workflow_completed_at is None:
        now = utcnow()
        p.workflow_completed_at = now
        db.merge(AppSetting(key=f"timer_stopped:{pid}", value={"reason": "Stopped by you", "at": iso(now)}))
        db.commit()
        activity.record(pid, "120-minute timer stopped by you (not a KDP submission)", stage="kdp_submit",
                        level="warning")
    return workflow.status(db, p)


def _task(db: Session, pid: str, tid: str) -> WorkflowTask:
    t = db.get(WorkflowTask, tid)
    if t is None or t.project_id != pid:
        raise HTTPException(404, "Task not found")
    return t


@router.post("/tasks/{tid}/resume")
def resume(pid: str, tid: str, db: Session = Depends(get_db)):
    _task(db, pid, tid)
    try:
        return {"task_id": runner.resume(tid)}
    except UserFacingError as e:
        raise HTTPException(400, str(e))


@router.post("/tasks/{tid}/retry")
def retry(pid: str, tid: str, db: Session = Depends(get_db)):
    _task(db, pid, tid)
    try:
        return {"task_id": runner.resume(tid, from_scratch=True)}
    except UserFacingError as e:
        raise HTTPException(400, str(e))


@router.post("/tasks/{tid}/cancel")
def cancel(pid: str, tid: str, db: Session = Depends(get_db)):
    _task(db, pid, tid)
    return {"cancelling": runner.cancel(tid)}


@router.get("/tasks/{tid}")
def get_task(pid: str, tid: str, db: Session = Depends(get_db)):
    return task_to_dict(_task(db, pid, tid))


@router.get("/activity")
def project_activity(pid: str, limit: int = 200, db: Session = Depends(get_db)):
    project_or_404(db, pid)
    rows = db.scalars(select(ActivityLog).where(ActivityLog.project_id == pid, ActivityLog.level != "debug")
                      .order_by(ActivityLog.id.desc()).limit(min(limit, 1000))).all()
    return [activity_dict(a) for a in rows]


@global_router.get("/activity")
def recent_activity(limit: int = 50, db: Session = Depends(get_db)):
    rows = db.scalars(select(ActivityLog).where(ActivityLog.level != "debug")
                      .order_by(ActivityLog.id.desc()).limit(min(limit, 500))).all()
    return [activity_dict(a) for a in rows]
