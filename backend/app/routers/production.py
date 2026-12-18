"""EPUB production, downloads, in-app preview and QA."""
from __future__ import annotations

import mimetypes
import zipfile
from pathlib import Path, PurePosixPath

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse, Response
from lxml import etree
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import services
from ..agents.qa import NS
from ..database import get_db
from ..jobs import runner, task_to_dict
from ..models import EpubBuild, ValidationRun
from ..storage import iso
from .projects import project_or_404

router = APIRouter(prefix="/api/projects/{pid}", tags=["production"])


def build_dict(b: EpubBuild, current_fp: str | None = None) -> dict:
    return {"id": b.id, "version": b.version, "size_bytes": b.size_bytes, "sha256": b.sha256,
            "chapter_count": b.chapter_count, "word_count": b.word_count, "log": b.log,
            "created_at": iso(b.created_at), "filename": Path(b.path).name, "cover_id": b.cover_id,
            "is_current": current_fp == b.content_fingerprint if current_fp else None}


def validation_dict(v: ValidationRun) -> dict:
    return {"id": v.id, "build_id": v.build_id, "epubcheck_available": v.epubcheck_available,
            "epubcheck_version": v.epubcheck_version, "issues": v.issues, "error_count": v.error_count,
            "warning_count": v.warning_count, "passed": v.passed, "stats": v.stats, "created_at": iso(v.created_at)}


@router.post("/epub/build")
def build(pid: str, db: Session = Depends(get_db)):
    project_or_404(db, pid)
    return {"task_id": runner.submit(pid, "build_epub", "Generate EPUB3")}


@router.get("/builds")
def builds(pid: str, db: Session = Depends(get_db)):
    project_or_404(db, pid)
    fp = services.current_fingerprint(db, pid)
    bs = db.scalars(select(EpubBuild).where(EpubBuild.project_id == pid).order_by(EpubBuild.version.desc())).all()
    t = services.last_task(db, pid, "build_epub")
    return {"builds": [build_dict(b, fp) for b in bs], "last_task": task_to_dict(t) if t else None,
            "current_fingerprint": fp}


def _build(db: Session, pid: str, bid: str) -> EpubBuild:
    b = db.get(EpubBuild, bid)
    if b is None or b.project_id != pid:
        raise HTTPException(404, "Build not found")
    return b


@router.get("/builds/{bid}/download")
def download(pid: str, bid: str, db: Session = Depends(get_db)):
    b = _build(db, pid, bid)
    return FileResponse(b.path, media_type="application/epub+zip", filename=Path(b.path).name)


@router.get("/builds/{bid}/cover")
def download_cover(pid: str, bid: str, db: Session = Depends(get_db)):
    b = _build(db, pid, bid)
    p = Path(b.path).parent / "cover.jpg"
    if not p.exists():
        raise HTTPException(404, "This build has no cover")
    return FileResponse(p, media_type="image/jpeg", filename="cover.jpg")


@router.get("/builds/{bid}/spine")
def spine(pid: str, bid: str, db: Session = Depends(get_db)):
    """Reading order of the *built* EPUB, for the in-app preview."""
    b = _build(db, pid, bid)
    with zipfile.ZipFile(b.path) as z:
        container = etree.fromstring(z.read("META-INF/container.xml"))
        opf_path = container.find(".//c:rootfile", NS).get("full-path")
        opf = etree.fromstring(z.read(opf_path))
        base = PurePosixPath(opf_path).parent
        manifest = {i.get("id"): i for i in opf.find("opf:manifest", NS)}
        items = []
        for ref in opf.find("opf:spine", NS):
            it = manifest.get(ref.get("idref"))
            if it is None:
                continue
            path = str(base / it.get("href"))
            title = path
            try:
                doc = etree.fromstring(z.read(path))
                t = doc.find(".//{http://www.w3.org/1999/xhtml}title")
                title = (t.text or path) if t is not None else path
            except Exception:  # noqa: BLE001
                pass
            items.append({"path": path, "title": title})
    return {"items": items}


@router.get("/builds/{bid}/file/{path:path}")
def epub_file(pid: str, bid: str, path: str, db: Session = Depends(get_db)):
    b = _build(db, pid, bid)
    with zipfile.ZipFile(b.path) as z:
        if path not in z.namelist() or ".." in path:
            raise HTTPException(404, "Not in EPUB")
        data = z.read(path)
    mt = "application/xhtml+xml" if path.endswith(".xhtml") else (mimetypes.guess_type(path)[0] or
                                                                     "application/octet-stream")
    return Response(data, media_type=mt, headers={"Content-Security-Policy": "script-src 'none'"})


@router.post("/qa/validate")
def validate(pid: str, build_id: str | None = None, db: Session = Depends(get_db)):
    project_or_404(db, pid)
    b = _build(db, pid, build_id) if build_id else services.latest_build(db, pid)
    if b is None:
        raise HTTPException(400, "Build the EPUB first.")
    return {"task_id": runner.submit(pid, "validate_epub", f"Validate EPUB v{b.version}", {"build_id": b.id})}


@router.get("/qa")
def qa(pid: str, db: Session = Depends(get_db)):
    project_or_404(db, pid)
    b = services.latest_build(db, pid)
    v = services.latest_validation(db, pid, b.id if b else None) if b else None
    current = services.build_is_current(db, pid)
    t = services.last_task(db, pid, "validate_epub")
    ready = bool(b and current and v and v.passed)
    reasons = []
    if not b:
        reasons.append("No EPUB has been built yet.")
    elif not current:
        reasons.append("The manuscript, metadata or cover changed since the last build — rebuild.")
    if b and not v:
        reasons.append("The latest build has not been validated.")
    if v and not v.passed:
        reasons.append(f"{v.error_count} error(s) must be fixed." if v.error_count else
                       "EPUBCheck could not run; install it to confirm validity.")
    return {"build": build_dict(b) if b else None, "build_current": current,
            "validation": validation_dict(v) if v else None, "ready": ready, "reasons": reasons,
            "last_task": task_to_dict(t) if t else None}


@router.get("/qa/history")
def qa_history(pid: str, db: Session = Depends(get_db)):
    project_or_404(db, pid)
    vs = db.scalars(select(ValidationRun).where(ValidationRun.project_id == pid)
                    .order_by(ValidationRun.created_at.desc()).limit(20)).all()
    return [validation_dict(v) | {"issues": None} for v in vs]
