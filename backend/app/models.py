"""SQLAlchemy models.

Large binaries (PDFs, images, covers, EPUBs, screenshots) live on the
filesystem under ``data/projects/<id>/``; the database stores references.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_id() -> str:
    return uuid.uuid4().hex


class Project(Base):
    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(300))
    original_filename: Mapped[str] = mapped_column(String(500))
    original_pdf_path: Mapped[str] = mapped_column(String(1000))
    pdf_sha256: Mapped[str] = mapped_column(String(64), index=True)
    pdf_size_bytes: Mapped[int] = mapped_column(Integer)
    page_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Overall lifecycle: created, analyzing, analyzed, structured, in_review,
    # manuscript_approved, producing, ready_to_publish, publishing, submitted,
    # under_review, published, rejected, failed
    status: Mapped[str] = mapped_column(String(40), default="created")
    current_stage: Mapped[str] = mapped_column(String(40), default="upload")
    analysis: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    extraction_path: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    structure_info: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    manuscript_approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    workflow_started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    workflow_completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    archived: Mapped[bool] = mapped_column(Boolean, default=False)

    chapters: Mapped[list["Chapter"]] = relationship(
        back_populates="project", cascade="all, delete-orphan", order_by="Chapter.position"
    )


class Chapter(Base):
    __tablename__ = "chapters"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(500))
    level: Mapped[int] = mapped_column(Integer, default=1)  # 1 = chapter, 2 = section
    kind: Mapped[str] = mapped_column(String(20), default="chapter")  # front, chapter, back
    include: Mapped[bool] = mapped_column(Boolean, default=True)
    original_content: Mapped[str] = mapped_column(Text, default="")  # XHTML fragment as extracted
    content: Mapped[str] = mapped_column(Text, default="")  # XHTML fragment as edited
    source_pages: Mapped[list | None] = mapped_column(JSON, nullable=True)
    detection: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # how the boundary was found
    word_count: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    project: Mapped[Project] = relationship(back_populates="chapters")


class ChapterRevision(Base):
    __tablename__ = "chapter_revisions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    chapter_id: Mapped[str] = mapped_column(ForeignKey("chapters.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(500))
    content: Mapped[str] = mapped_column(Text)
    note: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class BookMetadata(Base):
    __tablename__ = "book_metadata"

    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True)
    title: Mapped[str] = mapped_column(String(300), default="")
    subtitle: Mapped[str] = mapped_column(String(300), default="")
    series_name: Mapped[str] = mapped_column(String(300), default="")
    series_number: Mapped[str] = mapped_column(String(20), default="")
    edition: Mapped[str] = mapped_column(String(20), default="")
    author_prefix: Mapped[str] = mapped_column(String(40), default="")
    author_first: Mapped[str] = mapped_column(String(150), default="")
    author_middle: Mapped[str] = mapped_column(String(150), default="")
    author_last: Mapped[str] = mapped_column(String(150), default="")
    contributors: Mapped[list] = mapped_column(JSON, default=list)  # [{role, first, last}]
    description: Mapped[str] = mapped_column(Text, default="")
    keywords: Mapped[list] = mapped_column(JSON, default=list)
    categories: Mapped[list] = mapped_column(JSON, default=list)
    language: Mapped[str] = mapped_column(String(20), default="en")
    publisher: Mapped[str] = mapped_column(String(200), default="")
    target_audience: Mapped[str] = mapped_column(Text, default="")
    adult_content: Mapped[bool] = mapped_column(Boolean, default=False)
    publication_year: Mapped[str] = mapped_column(String(4), default="")
    suggestions: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # last AI output (raw, for audit)
    suggestion_source: Mapped[str | None] = mapped_column(String(80), nullable=True)
    approved: Mapped[bool] = mapped_column(Boolean, default=False)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class CoverAsset(Base):
    __tablename__ = "cover_assets"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    source: Mapped[str] = mapped_column(String(20))  # generated | uploaded
    style: Mapped[str | None] = mapped_column(String(40), nullable=True)
    params: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    path: Mapped[str] = mapped_column(String(1000))
    svg_path: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    width: Mapped[int] = mapped_column(Integer)
    height: Mapped[int] = mapped_column(Integer)
    size_bytes: Mapped[int] = mapped_column(Integer)
    selected: Mapped[bool] = mapped_column(Boolean, default=False)
    validation: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class EpubBuild(Base):
    __tablename__ = "epub_builds"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    path: Mapped[str] = mapped_column(String(1000))
    size_bytes: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    cover_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    chapter_count: Mapped[int] = mapped_column(Integer)
    word_count: Mapped[int] = mapped_column(Integer)
    log: Mapped[list] = mapped_column(JSON, default=list)
    content_fingerprint: Mapped[str] = mapped_column(String(64))  # hash of inputs; detects stale builds
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ValidationRun(Base):
    __tablename__ = "validation_runs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    build_id: Mapped[str] = mapped_column(ForeignKey("epub_builds.id", ondelete="CASCADE"))
    epubcheck_available: Mapped[bool] = mapped_column(Boolean)
    epubcheck_version: Mapped[str | None] = mapped_column(String(40), nullable=True)
    issues: Mapped[list] = mapped_column(JSON, default=list)  # [{severity, code, message, location, source, fix}]
    error_count: Mapped[int] = mapped_column(Integer, default=0)
    warning_count: Mapped[int] = mapped_column(Integer, default=0)
    passed: Mapped[bool] = mapped_column(Boolean, default=False)
    stats: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class WorkflowTask(Base):
    """A unit of tracked work: automated job or user milestone."""

    __tablename__ = "workflow_tasks"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    stage: Mapped[str] = mapped_column(String(40))
    job_type: Mapped[str] = mapped_column(String(60))  # e.g. analyze_pdf, build_epub, milestone
    name: Mapped[str] = mapped_column(String(200))
    # pending, running, completed, failed, interrupted, cancelled, waiting_user
    status: Mapped[str] = mapped_column(String(20), default="pending")
    progress_current: Mapped[int | None] = mapped_column(Integer, nullable=True)
    progress_total: Mapped[int | None] = mapped_column(Integer, nullable=True)
    progress_label: Mapped[str | None] = mapped_column(String(300), nullable=True)
    params: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    checkpoint: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ActivityLog(Base):
    __tablename__ = "activity_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[str | None] = mapped_column(String(32), index=True, nullable=True)
    level: Mapped[str] = mapped_column(String(10), default="info")
    stage: Mapped[str | None] = mapped_column(String(40), nullable=True)
    message: Mapped[str] = mapped_column(Text)
    details: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class KdpSubmission(Base):
    """Tracks a real KDP publishing attempt for a project."""

    __tablename__ = "kdp_submissions"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True, unique=True)
    # not_connected, awaiting_auth, authenticated, ready_for_upload, uploading,
    # awaiting_preview, awaiting_final_approval, submitted, under_review,
    # published, rejected, failed
    state: Mapped[str] = mapped_column(String(40), default="not_connected")
    kdp_document_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    kdp_draft_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    asin: Mapped[str | None] = mapped_column(String(20), nullable=True)
    build_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    cover_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # step name -> {status: done|manual|failed, at, details}
    steps: Mapped[dict] = mapped_column(JSON, default=dict)
    manual_action: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    publishing_options: Mapped[dict] = mapped_column(JSON, default=dict)  # rights, pricing, DRM, AI disclosure...
    confirmations: Mapped[dict] = mapped_column(JSON, default=dict)  # user attestations with timestamps
    preview_approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    final_approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    kdp_status_text: Mapped[str | None] = mapped_column(String(200), nullable=True)
    last_status_check_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    evidence: Mapped[list] = mapped_column(JSON, default=list)  # [{kind, at, url, screenshot, text}]
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class AppSetting(Base):
    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[dict | list | str | int | float | bool | None] = mapped_column(JSON, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class TimingSample(Base):
    """Historical durations used for (honest) per-stage estimates."""

    __tablename__ = "timing_samples"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_type: Mapped[str] = mapped_column(String(60), index=True)
    units: Mapped[float] = mapped_column(Float)  # e.g. pages
    seconds: Mapped[float] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
