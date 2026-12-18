"""Filesystem storage for project assets."""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import get_settings

SUBDIRS = ("original", "extracted", "images", "covers", "builds", "qa", "kdp", "writer")


def project_dir(project_id: str) -> Path:
    if not project_id.isalnum():
        raise ValueError("invalid project id")
    root = get_settings().projects_dir / project_id
    for sub in SUBDIRS:
        (root / sub).mkdir(parents=True, exist_ok=True)
    return root


def sub(project_id: str, name: str) -> Path:
    if name not in SUBDIRS:
        raise ValueError(name)
    return project_dir(project_id) / name


def sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def write_json_atomic(path: Path, data: Any) -> None:
    """Write JSON atomically so a crash never leaves a half-written checkpoint."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def read_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def resolve_inside(base: Path, relative: str) -> Path:
    """Resolve ``relative`` under ``base`` and refuse path traversal."""
    target = (base / relative).resolve()
    if base.resolve() not in target.parents and target != base.resolve():
        raise ValueError("path escapes project directory")
    return target


def as_utc(dt: datetime | None) -> datetime | None:
    """SQLite drops tzinfo; all stored times are UTC."""
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def iso(dt: datetime | None) -> str | None:
    d = as_utc(dt)
    return d.isoformat() if d else None
