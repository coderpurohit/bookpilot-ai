"""120-minute workflow timer and stage tracking.

The clock starts when the PDF is uploaded and stops only when KDP confirms
the submission. It never pauses (review and sign-in time count). Stage status
is derived from persisted data, not from optimistic flags.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import services
from .config import get_settings
from .jobs import task_to_dict
from .models import Project, TimingSample, WorkflowTask, utcnow
from .storage import as_utc, iso

STAGES = [
    # key, label, estimate (minutes), kind
    ("upload", "Upload PDF", 2, "auto"),
    ("analysis", "Extraction & OCR", 10, "auto"),
    ("structuring", "Chapter structuring", 5, "auto"),
    ("manuscript_review", "Manuscript review", 30, "user"),
    ("metadata", "Metadata", 8, "user"),
    ("cover", "Cover design", 8, "user"),
    ("epub", "EPUB generation", 3, "auto"),
    ("qa", "Quality assurance", 7, "auto"),
    ("kdp_auth", "KDP sign-in & security", 8, "user"),
    ("kdp_details", "KDP book details", 10, "auto+user"),
    ("kdp_content", "Upload & Kindle preview", 15, "auto+user"),
    ("kdp_pricing", "Rights & pricing", 8, "auto+user"),
    ("kdp_submit", "Final approval & submission", 6, "user"),
]
STAGE_KEYS = [s[0] for s in STAGES]


def _analysis_estimate(db: Session, pages: int | None) -> float | None:
    """Minutes per the historical seconds-per-page of real extraction runs."""
    if not pages:
        return None
    row = db.execute(select(func.sum(TimingSample.seconds), func.sum(TimingSample.units))
                     .where(TimingSample.job_type == "analyze_pdf")).first()
    if not row or not row[1]:
        return None
    return round(row[0] / row[1] * pages / 60, 1)


def stage_completion(db: Session, p: Project) -> dict[str, datetime | None | bool]:
    """Map stage → completion time (or True if complete without a timestamp)."""
    done: dict[str, datetime | None | bool] = {k: None for k in STAGE_KEYS}
    done["upload"] = p.created_at
    an = services.last_task(db, p.id, "analyze_pdf")
    if p.analysis:
        done["analysis"] = an.completed_at if an and an.status == "completed" else True
    chs = services.chapters(db, p.id)
    if chs:
        st = services.last_task(db, p.id, "structure")
        done["structuring"] = (st.completed_at if st and st.status == "completed" else None) or \
            (an.completed_at if an else True)
    if p.manuscript_approved_at:
        done["manuscript_review"] = p.manuscript_approved_at
    m = services.metadata(db, p.id)
    if m.approved:
        done["metadata"] = m.approved_at or True
    cov = services.selected_cover(db, p.id)
    if cov:
        done["cover"] = cov.created_at
    b = services.latest_build(db, p.id)
    if b and services.build_is_current(db, p.id):
        done["epub"] = b.created_at
        v = services.latest_validation(db, p.id, b.id)
        if v and v.passed:
            done["qa"] = v.created_at
    s = services.submission(db, p.id)
    if s:
        steps = s.steps or {}

        def step_time(k):
            st = steps.get(k, {})
            if st.get("status") in ("done", "manual"):
                return datetime.fromisoformat(st["at"]) if st.get("at") else True
            return None

        done["kdp_auth"] = step_time("auth")
        done["kdp_details"] = step_time("details")
        c, pv = step_time("content"), step_time("preview")
        done["kdp_content"] = pv if (c and pv) else None
        done["kdp_pricing"] = step_time("pricing")
        done["kdp_submit"] = s.submitted_at
    return done


def status(db: Session, p: Project) -> dict:
    target = get_settings().workflow_target_minutes
    start = as_utc(p.workflow_started_at)
    end = as_utc(p.workflow_completed_at)
    now = utcnow()
    elapsed = ((end or now) - start).total_seconds()
    from .models import AppSetting
    stop = db.get(AppSetting, f"timer_stopped:{p.id}")
    stopped_reason = (stop.value or {}).get("reason") if stop and isinstance(stop.value, dict) else None
    done = stage_completion(db, p)
    tasks = list(db.scalars(select(WorkflowTask).where(WorkflowTask.project_id == p.id)
                            .order_by(WorkflowTask.created_at)))
    by_stage: dict[str, list[WorkflowTask]] = {}
    for t in tasks:
        by_stage.setdefault(t.stage, []).append(t)

    stages = []
    current = None
    for key, label, est, kind in STAGES:
        comp = done.get(key)
        st_tasks = by_stage.get(key, [])
        latest = st_tasks[-1] if st_tasks else None
        if comp:
            state = "completed"
        elif latest and latest.status in ("failed", "interrupted"):
            state = "failed"
        elif latest and latest.status in ("running", "pending"):
            state = "in_progress"
        else:
            state = "pending"
        if current is None and state != "completed":
            current = key
            if state == "pending":
                state = "in_progress" if kind != "auto" or latest else "pending"
        estimate = est
        if key == "analysis":
            hist = _analysis_estimate(db, p.page_count)
            if hist is not None:
                estimate = max(1, hist)
        started = min((as_utc(t.started_at) for t in st_tasks if t.started_at), default=None)
        stages.append({
            "key": key, "label": label, "kind": kind, "estimate_minutes": estimate,
            "estimate_basis": "your previous runs" if key == "analysis" and estimate != est else "typical",
            "status": state,
            "completed_at": iso(comp) if isinstance(comp, datetime) else None,
            "started_at": iso(started),
            "error": latest.error if latest and latest.status in ("failed", "interrupted") and not comp else None,
            "retry_task_id": latest.id if latest and latest.status in ("failed", "interrupted", "cancelled")
            and latest.job_type != "milestone" and not comp else None,
        })
    remaining_estimate = sum(s["estimate_minutes"] for s in stages if s["status"] != "completed")
    return {
        "target_minutes": target,
        "started_at": iso(start),
        "completed_at": iso(end),
        "elapsed_seconds": int(elapsed),
        "remaining_seconds": int(target * 60 - elapsed),
        "over_target": elapsed > target * 60,
        "running": end is None,
        "stopped_reason": stopped_reason,
        "current_stage": current if end is None else None,
        "stages": stages,
        "estimated_remaining_minutes": remaining_estimate if end is None else 0,
        "counts": {
            "completed": sum(1 for s in stages if s["status"] == "completed"),
            "pending": sum(1 for s in stages if s["status"] in ("pending", "in_progress")),
            "failed": sum(1 for s in stages if s["status"] == "failed"),
        },
        "tasks": [task_to_dict(t) for t in tasks],
        "note": "The 120-minute target is a goal, not a guarantee: PDF size, OCR, your review time, KDP sign-in "
                "and Amazon's processing all affect it. Amazon's review happens after submission and is not timed.",
    }
