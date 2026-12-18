"""Activity log: persisted to SQLite, mirrored to the log file and WebSockets."""
from __future__ import annotations

import logging
from typing import Any

from .database import session_scope
from .events import bus
from .models import ActivityLog

log = logging.getLogger("bookpilot.activity")


def record(
    project_id: str | None,
    message: str,
    *,
    level: str = "info",
    stage: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    getattr(log, level if level in ("debug", "info", "warning", "error") else "info")(
        "[%s] %s%s", project_id or "-", f"{stage}: " if stage else "", message
    )
    try:
        with session_scope() as db:
            entry = ActivityLog(project_id=project_id, level=level, stage=stage, message=message, details=details)
            db.add(entry)
            db.flush()
            payload = {"id": entry.id, "level": level, "stage": stage, "message": message, "details": details}
        bus.publish(project_id, "activity", payload)
    except Exception:  # logging must never break the caller
        log.exception("failed to persist activity entry")
