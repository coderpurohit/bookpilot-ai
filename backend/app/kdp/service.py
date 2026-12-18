"""Persistent KDP submission state, shared by the API and the browser agent."""
from __future__ import annotations

from typing import Any

from .. import activity, services
from ..database import session_scope
from ..events import bus
from ..jobs import record_milestone
from ..models import KdpSubmission, Project, utcnow
from ..storage import iso

STATES = {
    "not_connected": "Not connected",
    "awaiting_auth": "Awaiting KDP sign-in",
    "authenticated": "Authenticated",
    "ready_for_upload": "Ready for upload",
    "uploading": "Uploading",
    "awaiting_preview": "Awaiting preview",
    "awaiting_final_approval": "Awaiting your final approval",
    "submitted": "Submitted to KDP",
    "under_review": "Under review by Amazon",
    "published": "Published (Live)",
    "rejected": "Rejected / action required",
    "failed": "Failed",
}
TERMINAL = {"submitted", "under_review", "published", "rejected"}
BROWSER_DEPENDENT = {"awaiting_auth", "authenticated", "ready_for_upload", "uploading", "awaiting_preview",
                     "awaiting_final_approval"}

STEP_LABELS = {
    "auth": "Signed in to KDP",
    "details": "Book details entered and saved",
    "content": "Manuscript and cover uploaded",
    "preview": "Kindle preview reviewed",
    "pricing": "Rights, territories and pricing saved",
    "publish": "Submitted for publishing",
}
STEP_STAGE = {"auth": "kdp_auth", "details": "kdp_details", "content": "kdp_content", "preview": "kdp_content",
              "pricing": "kdp_pricing", "publish": "kdp_submit"}


def to_dict(s: KdpSubmission | None, browser: dict | None = None) -> dict:
    if s is None:
        return {"state": "not_connected", "state_label": STATES["not_connected"], "steps": {}, "evidence": [],
                "publishing_options": {}, "confirmations": {}, "browser": browser or {}}
    return {
        "id": s.id,
        "state": s.state,
        "state_label": STATES.get(s.state, s.state),
        "kdp_document_id": s.kdp_document_id,
        "kdp_draft_url": s.kdp_draft_url,
        "asin": s.asin,
        "steps": s.steps or {},
        "manual_action": s.manual_action,
        "publishing_options": s.publishing_options or {},
        "confirmations": s.confirmations or {},
        "preview_approved_at": iso(s.preview_approved_at),
        "final_approved_at": iso(s.final_approved_at),
        "submitted_at": iso(s.submitted_at),
        "kdp_status_text": s.kdp_status_text,
        "last_status_check_at": iso(s.last_status_check_at),
        "evidence": s.evidence or [],
        "last_error": s.last_error,
        "build_id": s.build_id,
        "cover_id": s.cover_id,
        "browser": browser or {},
        "updated_at": iso(s.updated_at),
    }


def _emit(project_id: str, s: KdpSubmission) -> None:
    from .automation import agent  # late import to avoid a cycle

    bus.publish(project_id, "kdp.updated", to_dict(s, agent.status()))


def update(project_id: str, **fields: Any) -> dict:
    with session_scope() as db:
        s = services.submission(db, project_id, create=True)
        old_state = s.state
        for k, v in fields.items():
            setattr(s, k, v)
        if "state" in fields and fields["state"] != old_state:
            activity.record(project_id, f"KDP: {STATES.get(old_state, old_state)} → {STATES.get(s.state, s.state)}",
                            stage="kdp", level="error" if s.state == "failed" else "info")
            p = db.get(Project, project_id)
            if p and s.state in TERMINAL:
                p.status = s.state
        db.flush()
        _emit(project_id, s)
        return to_dict(s)


def get(project_id: str) -> KdpSubmission:
    with session_scope() as db:
        s = services.submission(db, project_id, create=True)
        db.expunge(s)
        return s


def set_step(project_id: str, step: str, status: str, details: dict | None = None) -> None:
    """status: done | manual | failed | in_progress"""
    with session_scope() as db:
        s = services.submission(db, project_id, create=True)
        steps = dict(s.steps or {})
        steps[step] = {"status": status, "at": utcnow().isoformat(), "details": details or {}}
        s.steps = steps
        db.flush()
        _emit(project_id, s)
    if status in ("done", "manual"):
        suffix = " (completed manually by you)" if status == "manual" else ""
        record_milestone(project_id, STEP_STAGE.get(step, "kdp"), STEP_LABELS.get(step, step) + suffix,
                         result=details)


def set_manual(project_id: str, action: dict | None) -> None:
    with session_scope() as db:
        s = services.submission(db, project_id, create=True)
        s.manual_action = action
        db.flush()
        _emit(project_id, s)
    if action:
        activity.record(project_id, f"KDP needs your action: {action.get('title')}", level="warning", stage="kdp")


def add_evidence(project_id: str, kind: str, *, url: str | None = None, screenshot: str | None = None,
                 text: str | None = None, data: dict | None = None) -> None:
    with session_scope() as db:
        s = services.submission(db, project_id, create=True)
        ev = list(s.evidence or [])
        ev.append({"kind": kind, "at": utcnow().isoformat(), "url": url, "screenshot": screenshot,
                   "text": (text or "")[:2000], "data": data})
        s.evidence = ev[-200:]
        db.flush()
        _emit(project_id, s)


def fail(project_id: str, step: str, message: str, *, keep_state: bool = True) -> None:
    """Record an automation failure. The state is kept so the user can resume."""
    with session_scope() as db:
        s = services.submission(db, project_id, create=True)
        s.last_error = message
        if not keep_state:
            s.state = "failed"
        steps = dict(s.steps or {})
        if steps.get(step, {}).get("status") not in ("done", "manual"):
            steps[step] = {"status": "failed", "at": utcnow().isoformat(), "details": {"error": message}}
        s.steps = steps
        db.flush()
        _emit(project_id, s)
    activity.record(project_id, f"KDP step '{step}' failed: {message}", level="error", stage="kdp")


def recover_after_restart() -> int:
    """The browser does not survive a server restart; keep progress, require reconnection."""
    n = 0
    with session_scope() as db:
        for s in db.query(KdpSubmission).filter(KdpSubmission.state.in_(BROWSER_DEPENDENT)).all():
            s.last_error = ("BookPilot restarted, so the KDP browser closed. Your progress is saved — reconnect to "
                            "continue from the last completed step.")
            s.state = "not_connected"
            n += 1
    return n


def next_step(s: KdpSubmission) -> str:
    steps = s.steps or {}
    done = lambda k: steps.get(k, {}).get("status") in ("done", "manual")  # noqa: E731
    for step in ("details", "content", "preview", "pricing"):
        if not done(step):
            return step
    return "publish" if not s.submitted_at else "status"


def state_for_progress(s: KdpSubmission) -> str:
    """State to show once authenticated, derived from completed steps."""
    if s.submitted_at:
        return s.state if s.state in TERMINAL else "submitted"
    nxt = next_step(s)
    return {"details": "ready_for_upload", "content": "ready_for_upload", "preview": "awaiting_preview",
            "pricing": "ready_for_upload",
            "publish": "awaiting_final_approval"}.get(nxt, "authenticated")
