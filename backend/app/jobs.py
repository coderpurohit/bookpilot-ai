"""Persistent background job runner.

Every job is a ``WorkflowTask`` row. Jobs run in a thread pool, report real
progress (e.g. pages processed / total pages), and save checkpoints so an
interrupted job (server restart, crash) can resume where it stopped.
"""
from __future__ import annotations

import logging
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Callable

from . import activity
from .database import session_scope
from .events import bus
from .models import TimingSample, WorkflowTask, utcnow
from .storage import iso

log = logging.getLogger("bookpilot.jobs")


class JobCancelled(Exception):
    pass


class JobTimeout(Exception):
    pass


class UserFacingError(Exception):
    """An error whose message is safe and useful to show the user verbatim."""


@dataclass
class JobSpec:
    job_type: str
    stage: str
    func: Callable[["JobContext", dict], dict | None]
    timeout_s: int = 3600
    resumable: bool = True


class JobContext:
    def __init__(self, task_id: str, project_id: str, checkpoint: dict | None, timeout_s: int):
        self.task_id = task_id
        self.project_id = project_id
        self.checkpoint: dict = dict(checkpoint or {})
        self._deadline = time.monotonic() + timeout_s
        self._cancel = threading.Event()
        self._last_progress_emit = 0.0

    # --- cooperative controls -------------------------------------------------
    def check(self) -> None:
        if self._cancel.is_set():
            raise JobCancelled("cancelled by user")
        if time.monotonic() > self._deadline:
            raise JobTimeout("job exceeded its time limit")

    def cancel(self) -> None:
        self._cancel.set()

    # --- reporting ----------------------------------------------------------------
    def progress(self, current: int, total: int | None, label: str | None = None, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self._last_progress_emit < 0.4 and (total is None or current < total):
            return
        self._last_progress_emit = now
        with session_scope() as db:
            t = db.get(WorkflowTask, self.task_id)
            if t:
                t.progress_current, t.progress_total, t.progress_label = current, total, label
        bus.publish(
            self.project_id,
            "task.progress",
            {"task_id": self.task_id, "current": current, "total": total, "label": label},
        )

    def save_checkpoint(self, **updates: Any) -> None:
        self.checkpoint.update(updates)
        with session_scope() as db:
            t = db.get(WorkflowTask, self.task_id)
            if t:
                t.checkpoint = dict(self.checkpoint)

    def log(self, message: str, level: str = "info", **details: Any) -> None:
        stage = None
        with session_scope() as db:
            t = db.get(WorkflowTask, self.task_id)
            stage = t.stage if t else None
        activity.record(self.project_id, message, level=level, stage=stage, details=details or None)


def task_to_dict(t: WorkflowTask) -> dict:
    duration = None
    if t.started_at:
        end = t.completed_at or utcnow()
        from .storage import as_utc

        duration = (as_utc(end) - as_utc(t.started_at)).total_seconds()
    return {
        "id": t.id,
        "project_id": t.project_id,
        "stage": t.stage,
        "job_type": t.job_type,
        "name": t.name,
        "status": t.status,
        "progress": {"current": t.progress_current, "total": t.progress_total, "label": t.progress_label},
        "error": t.error,
        "attempts": t.attempts,
        "result": t.result,
        "has_checkpoint": bool(t.checkpoint),
        "created_at": iso(t.created_at),
        "started_at": iso(t.started_at),
        "completed_at": iso(t.completed_at),
        "duration_s": duration,
        "resumable": t.status in ("failed", "interrupted", "cancelled") and t.job_type != "milestone",
    }


class JobRunner:
    def __init__(self, max_workers: int = 3) -> None:
        self._specs: dict[str, JobSpec] = {}
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="bookpilot-job")
        self._contexts: dict[str, JobContext] = {}
        self._lock = threading.Lock()

    def register(self, spec: JobSpec) -> None:
        self._specs[spec.job_type] = spec

    def spec(self, job_type: str) -> JobSpec:
        return self._specs[job_type]

    def submit(self, project_id: str, job_type: str, name: str, params: dict | None = None) -> str:
        spec = self._specs[job_type]
        with session_scope() as db:
            running = (
                db.query(WorkflowTask)
                .filter(
                    WorkflowTask.project_id == project_id,
                    WorkflowTask.job_type == job_type,
                    WorkflowTask.status.in_(("pending", "running")),
                )
                .first()
            )
            if running:
                return running.id  # never run the same job twice concurrently
            t = WorkflowTask(
                project_id=project_id, stage=spec.stage, job_type=job_type, name=name, params=params or {}, status="pending"
            )
            db.add(t)
            db.flush()
            task_id = t.id
            payload = task_to_dict(t)
        bus.publish(project_id, "task.created", payload)
        self._pool.submit(self._run, task_id)
        return task_id

    def resume(self, task_id: str, *, from_scratch: bool = False) -> str:
        with session_scope() as db:
            t = db.get(WorkflowTask, task_id)
            if t is None:
                raise KeyError(task_id)
            if t.status in ("pending", "running"):
                return t.id
            if t.job_type not in self._specs:
                raise UserFacingError(f"Task type '{t.job_type}' cannot be retried automatically.")
            if from_scratch or not self._specs[t.job_type].resumable:
                t.checkpoint = None
            t.status, t.error, t.completed_at = "pending", None, None
            project_id = t.project_id
        bus.publish(project_id, "task.updated", {"task_id": task_id, "status": "pending"})
        self._pool.submit(self._run, task_id)
        return task_id

    def cancel(self, task_id: str) -> bool:
        ctx = self._contexts.get(task_id)
        if ctx:
            ctx.cancel()
            return True
        return False

    def _run(self, task_id: str) -> None:
        with session_scope() as db:
            t = db.get(WorkflowTask, task_id)
            if t is None or t.status not in ("pending",):
                return
            spec = self._specs[t.job_type]
            t.status, t.started_at, t.attempts = "running", utcnow(), t.attempts + 1
            t.progress_current = t.progress_total = None
            project_id, params, checkpoint, name = t.project_id, dict(t.params or {}), t.checkpoint, t.name
        ctx = JobContext(task_id, project_id, checkpoint, spec.timeout_s)
        with self._lock:
            self._contexts[task_id] = ctx
        bus.publish(project_id, "task.updated", {"task_id": task_id, "status": "running"})
        activity.record(project_id, f"Started: {name}", stage=spec.stage)
        started = time.monotonic()
        status, error, result = "completed", None, None
        try:
            result = spec.func(ctx, params) or {}
        except JobCancelled as e:
            status, error = "cancelled", str(e)
        except JobTimeout as e:
            status, error = "failed", f"{e}. You can resume it; completed work is kept."
        except UserFacingError as e:
            status, error = "failed", str(e)
        except Exception as e:  # noqa: BLE001
            status, error = "failed", f"{type(e).__name__}: {e}"
            log.error("job %s failed\n%s", task_id, traceback.format_exc())
        finally:
            with self._lock:
                self._contexts.pop(task_id, None)
        elapsed = time.monotonic() - started
        with session_scope() as db:
            t = db.get(WorkflowTask, task_id)
            t.status, t.error, t.result, t.completed_at = status, error, result, utcnow()
            if status == "completed" and result and isinstance(result.get("_units"), (int, float)):
                db.add(TimingSample(job_type=t.job_type, units=float(result["_units"]), seconds=elapsed))
            payload = task_to_dict(t)
        bus.publish(project_id, "task.updated", payload)
        level = "info" if status == "completed" else ("warning" if status == "cancelled" else "error")
        msg = f"{'Completed' if status == 'completed' else status.capitalize()}: {name}"
        if error:
            msg += f" — {error}"
        activity.record(project_id, msg, level=level, stage=spec.stage, details={"seconds": round(elapsed, 1)})

    def recover_after_restart(self) -> int:
        """Mark jobs that were running when the server stopped as interrupted."""
        with session_scope() as db:
            stale = db.query(WorkflowTask).filter(WorkflowTask.status.in_(("pending", "running"))).all()
            for t in stale:
                t.status = "interrupted"
                t.error = "The server stopped while this task was running. Resume to continue from the last checkpoint."
                t.completed_at = utcnow()
            ids = [(t.project_id, t.name) for t in stale]
        for pid, name in ids:
            activity.record(pid, f"Interrupted by server restart: {name}", level="warning")
        return len(ids)

    def shutdown(self) -> None:
        for ctx in list(self._contexts.values()):
            ctx.cancel()
        self._pool.shutdown(wait=False, cancel_futures=True)


runner = JobRunner()


def record_milestone(project_id: str, stage: str, name: str, result: dict | None = None) -> None:
    """Record a user-driven milestone (e.g. 'Manuscript approved') on the timeline."""
    with session_scope() as db:
        now = utcnow()
        t = WorkflowTask(
            project_id=project_id,
            stage=stage,
            job_type="milestone",
            name=name,
            status="completed",
            started_at=now,
            completed_at=now,
            result=result,
            attempts=1,
        )
        db.add(t)
        db.flush()
        payload = task_to_dict(t)
    bus.publish(project_id, "task.created", payload)
    activity.record(project_id, name, stage=stage)
