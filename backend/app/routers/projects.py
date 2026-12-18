from __future__ import annotations

import hashlib
import re
import shutil
import tempfile
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import activity, services, workflow, writing
from ..agents.document_intelligence import PdfValidationError, validate_pdf
from ..config import get_settings
from ..database import get_db
from ..jobs import runner, task_to_dict
from ..kdp import service as kdp_service
from ..models import Project
from ..storage import iso, resolve_inside, sub

router = APIRouter(prefix="/api/projects", tags=["projects"])


def project_or_404(db: Session, pid: str) -> Project:
    p = db.get(Project, pid)
    if p is None or p.archived:
        raise HTTPException(404, "Project not found")
    return p


def summary(db: Session, p: Project) -> dict:
    m = services.metadata(db, p.id)
    cov = services.selected_cover(db, p.id)
    b = services.latest_build(db, p.id)
    s = services.submission(db, p.id)
    wf = workflow.status(db, p)
    running = [t for t in wf["tasks"] if t["status"] in ("running", "pending")]
    failed = [t for t in wf["tasks"] if t["status"] in ("failed", "interrupted")]
    return {
        "id": p.id,
        "name": p.name,
        "mode": "write" if writing.is_writer(p.id) else "publish",
        "title": m.title or p.name,
        "author": " ".join(x for x in (m.author_first, m.author_last) if x),
        "status": p.status,
        "current_stage": wf["current_stage"],
        "page_count": p.page_count,
        "original_filename": p.original_filename,
        "pdf_size_bytes": p.pdf_size_bytes,
        "created_at": iso(p.created_at),
        "updated_at": iso(p.updated_at),
        "cover_id": cov.id if cov else None,
        "latest_build": {"id": b.id, "version": b.version} if b else None,
        "kdp_state": s.state if s else "not_connected",
        "kdp_state_label": kdp_service.STATES.get(s.state if s else "not_connected"),
        "timer": {k: wf[k] for k in ("started_at", "completed_at", "elapsed_seconds", "remaining_seconds",
                                     "over_target", "running", "target_minutes")},
        "stage_counts": wf["counts"],
        "has_running_task": bool(running),
        "has_failed_task": bool(failed) and not wf["completed_at"],
    }


@router.post("")
async def upload_pdf(file: UploadFile = File(...), allow_duplicate: bool = Query(False),
                     mode: str = Form("publish"), length: str = Form("standard"), tone: str = Form("reflective"),
                     audience: str = Form(""), author: str = Form(""), instructions: str = Form(""),
                     db: Session = Depends(get_db)):
    """Upload a PDF. mode=publish: the PDF is the finished manuscript. mode=write: the PDF is
    source material and the local model writes a book from it (after you approve its plan)."""
    if mode not in writing.MODES:
        raise HTTPException(400, "mode must be 'publish' or 'write'.")
    s = get_settings()
    name = file.filename or "manuscript.pdf"
    if not name.lower().endswith(".pdf") and file.content_type not in ("application/pdf", "application/x-pdf"):
        raise HTTPException(400, "Only PDF files are accepted.")
    max_bytes = s.max_upload_mb * 1024 * 1024
    h = hashlib.sha256()
    size = 0
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".pdf", dir=s.data_dir)
    try:
        with tmp:
            while chunk := await file.read(1 << 20):
                size += len(chunk)
                if size > max_bytes:
                    raise HTTPException(413, f"PDF exceeds the {s.max_upload_mb} MB limit.")
                h.update(chunk)
                tmp.write(chunk)
        if size == 0:
            raise HTTPException(400, "The uploaded file is empty.")
        digest = h.hexdigest()
    except BaseException:
        Path(tmp.name).unlink(missing_ok=True)
        raise
    settings = {"length": length, "tone": tone, "audience": audience, "author": author,
                "instructions": instructions} if mode == "write" else None
    return _register_pdf(db, Path(tmp.name), name, size, digest, allow_duplicate, settings)


def _register_pdf(db: Session, tmp: Path, name: str, size: int, digest: str, allow_duplicate: bool,
                  writer_settings: dict | None, label: str | None = None) -> dict:
    """Validate a PDF already written to ``tmp``, store it read-only, create the project, start analysis."""
    try:
        dup = db.scalars(select(Project).where(Project.pdf_sha256 == digest, Project.archived.is_(False))).first()
        if dup and not allow_duplicate:
            raise HTTPException(409, {"message": "This exact PDF was already uploaded.", "project_id": dup.id})
        try:
            info = validate_pdf(tmp)
        except PdfValidationError as e:
            raise HTTPException(422, str(e)) from e
        clean = re.sub(r"[^\w.\- ]+", "_", Path(name).name)[:150]
        p = Project(name=Path(clean).stem[:300], original_filename=clean, original_pdf_path="", pdf_sha256=digest,
                    pdf_size_bytes=size, page_count=info["page_count"], status="created")
        db.add(p)
        db.flush()
        dest = sub(p.id, "original") / clean
        shutil.move(str(tmp), dest)
        dest.chmod(0o444)  # the original manuscript is preserved read-only
        p.original_pdf_path = str(dest)
        db.commit()
    finally:
        tmp.unlink(missing_ok=True)
    if writer_settings is not None:
        writing.save_settings(p.id, writer_settings)
    what = label or (f"Uploaded {clean} ({size / 1e6:.1f} MB, {info['page_count']} pages)"
                     + (" as source material for a new book" if writer_settings is not None else ""))
    activity.record(p.id, f"{what} — timer started", stage="upload")
    task_id = runner.submit(p.id, "analyze_pdf", "Extract text, images, tables and OCR scanned pages")
    return {"project": summary(db, p), "validation": info, "task_id": task_id}


class TopicBody(BaseModel):
    topic: str
    length: str = "standard"
    tone: str = "reflective"
    audience: str = ""
    author: str = ""
    instructions: str = ""
    model: str = ""


@router.post("/from-topic")
def create_from_topic(body: TopicBody, db: Session = Depends(get_db)):
    """Write a book from just a topic: a word, a phrase or a sentence. BookPilot turns the topic into a
    one-page brief PDF (the input), then the normal Writer pipeline runs: plan → approval → writing."""
    topic = re.sub(r"\s+", " ", body.topic).strip()
    if len(topic) < 2:
        raise HTTPException(400, "Type a topic: a word, a phrase or a sentence.")
    if len(topic) > 500:
        raise HTTPException(400, "Keep the topic under 500 characters; put extra guidance in the instructions.")
    s = get_settings()
    data = writing.topic_brief_pdf(topic, body.model_dump())
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".pdf", dir=s.data_dir)
    with tmp:
        tmp.write(data)
    slug = re.sub(r"[^\w]+", "-", topic.lower()).strip("-")[:60] or "topic"
    settings = body.model_dump() | {"topic": topic, "source": "topic"}
    return _register_pdf(db, Path(tmp.name), f"topic-{slug}.pdf", len(data), hashlib.sha256(data).hexdigest(),
                         True, settings, label=f"Started a book from the topic “{topic[:80]}”")


@router.get("")
def list_projects(db: Session = Depends(get_db)):
    ps = db.scalars(select(Project).where(Project.archived.is_(False)).order_by(Project.created_at.desc())).all()
    return [summary(db, p) for p in ps]


@router.get("/{pid}")
def get_project(pid: str, db: Session = Depends(get_db)):
    p = project_or_404(db, pid)
    out = summary(db, p)
    out.update(analysis=p.analysis, structure_info=p.structure_info,
               manuscript_approved_at=iso(p.manuscript_approved_at),
               build_current=services.build_is_current(db, pid))
    return out


@router.delete("/{pid}")
def archive_project(pid: str, confirm: bool = Query(False), db: Session = Depends(get_db)):
    p = project_or_404(db, pid)
    if not confirm:
        raise HTTPException(400, "Archiving requires confirm=true.")
    p.archived = True
    db.commit()
    activity.record(pid, "Project archived (files kept on disk)")
    return {"archived": True}


@router.get("/{pid}/pdf")
def original_pdf(pid: str, db: Session = Depends(get_db)):
    p = project_or_404(db, pid)
    return FileResponse(p.original_pdf_path, media_type="application/pdf", filename=p.original_filename)


@router.post("/{pid}/analyze")
def reanalyze(pid: str, db: Session = Depends(get_db)):
    project_or_404(db, pid)
    return {"task_id": runner.submit(pid, "analyze_pdf", "Re-run extraction and OCR", {"fresh": True})}


@router.get("/{pid}/analysis")
def analysis(pid: str, db: Session = Depends(get_db)):
    p = project_or_404(db, pid)
    t = services.last_task(db, pid, "analyze_pdf")
    return {"analysis": p.analysis, "task": task_to_dict(t) if t else None, "page_count": p.page_count}


@router.get("/{pid}/images/{name}")
def image(pid: str, name: str, db: Session = Depends(get_db)):
    project_or_404(db, pid)
    try:
        path = resolve_inside(sub(pid, "images"), name)
    except ValueError:
        raise HTTPException(400, "bad path")
    if not path.exists():
        raise HTTPException(404, "image not found")
    return FileResponse(path)
