"""Shared queries over project state."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from .agents.ebook import fingerprint
from .models import (BookMetadata, Chapter, CoverAsset, EpubBuild, KdpSubmission, Project, ValidationRun,
                     WorkflowTask)
from .storage import iso

META_FIELDS = ("title", "subtitle", "series_name", "series_number", "edition", "author_prefix", "author_first",
               "author_middle", "author_last", "contributors", "description", "keywords", "categories", "language",
               "publisher", "target_audience", "adult_content", "publication_year")


def get_project(db: Session, project_id: str) -> Project | None:
    return db.get(Project, project_id)


def chapters(db: Session, project_id: str) -> list[Chapter]:
    return list(db.scalars(select(Chapter).where(Chapter.project_id == project_id).order_by(Chapter.position)))


def chapter_dict(c: Chapter, with_content: bool = True) -> dict:
    d = {"id": c.id, "position": c.position, "title": c.title, "level": c.level, "kind": c.kind,
         "include": c.include, "source_pages": c.source_pages, "detection": c.detection,
         "word_count": c.word_count, "updated_at": iso(c.updated_at),
         "edited": c.content != c.original_content}
    if with_content:
        d["content"] = c.content
    return d


def metadata(db: Session, project_id: str) -> BookMetadata:
    m = db.get(BookMetadata, project_id)
    if m is None:
        m = BookMetadata(project_id=project_id, contributors=[], keywords=[], categories=[])
        db.add(m)
        db.flush()
    return m


def last_author(db: Session, exclude_project: str) -> tuple[str, str]:
    """The author name from the most recently edited other book, so you don't retype it."""
    m = (db.query(BookMetadata)
         .filter(BookMetadata.project_id != exclude_project, BookMetadata.author_last.isnot(None),
                 BookMetadata.author_last != "")
         .order_by(BookMetadata.updated_at.desc()).first())
    return (m.author_first or "", m.author_last or "") if m else ("", "")


def fill_author_if_missing(db: Session, m: BookMetadata) -> None:
    if not (m.author_first or m.author_last):
        m.author_first, m.author_last = last_author(db, m.project_id)


def metadata_dict(m: BookMetadata) -> dict:
    d = {f: getattr(m, f) for f in META_FIELDS}
    d.update(approved=m.approved, approved_at=iso(m.approved_at), suggestions=m.suggestions,
             suggestion_source=m.suggestion_source, updated_at=iso(m.updated_at))
    return d


def selected_cover(db: Session, project_id: str) -> CoverAsset | None:
    return db.scalars(select(CoverAsset).where(CoverAsset.project_id == project_id, CoverAsset.selected)).first()


def latest_build(db: Session, project_id: str) -> EpubBuild | None:
    return db.scalars(select(EpubBuild).where(EpubBuild.project_id == project_id)
                      .order_by(EpubBuild.version.desc())).first()


def latest_validation(db: Session, project_id: str, build_id: str | None = None) -> ValidationRun | None:
    q = select(ValidationRun).where(ValidationRun.project_id == project_id)
    if build_id:
        q = q.where(ValidationRun.build_id == build_id)
    return db.scalars(q.order_by(ValidationRun.created_at.desc())).first()


def current_fingerprint(db: Session, project_id: str) -> str:
    chs = [chapter_dict(c) for c in chapters(db, project_id)]
    m = metadata_dict(metadata(db, project_id))
    cov = selected_cover(db, project_id)
    return fingerprint(chs, m, cov.id if cov else None)


def build_is_current(db: Session, project_id: str) -> bool:
    b = latest_build(db, project_id)
    return bool(b and b.content_fingerprint == current_fingerprint(db, project_id))


def submission(db: Session, project_id: str, create: bool = False) -> KdpSubmission | None:
    s = db.scalars(select(KdpSubmission).where(KdpSubmission.project_id == project_id)).first()
    if s is None and create:
        s = KdpSubmission(project_id=project_id, steps={}, publishing_options={}, confirmations={}, evidence=[])
        db.add(s)
        db.flush()
    return s


def last_task(db: Session, project_id: str, job_type: str) -> WorkflowTask | None:
    return db.scalars(select(WorkflowTask).where(WorkflowTask.project_id == project_id,
                                                 WorkflowTask.job_type == job_type)
                      .order_by(WorkflowTask.created_at.desc())).first()
