"""Background jobs wiring the agents to persistent project state."""
from __future__ import annotations

import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

from . import services
from .agents import document_intelligence as docint
from .agents import ebook as ebook_agent
from .agents import llm
from .agents import metadata as meta_agent
from .agents import qa as qa_agent
from .agents import structuring
from .agents.xhtml import text_of
from .database import session_scope
from .jobs import JobContext, JobSpec, UserFacingError, runner
from .models import Chapter, EpubBuild, Project, ValidationRun
from .storage import read_json, sha256_file, sub, write_json_atomic


def _project(db, pid: str) -> Project:
    p = db.get(Project, pid)
    if p is None:
        raise UserFacingError("Project not found.")
    return p


# --------------------------------------------------------------------------- analysis
def job_analyze(ctx: JobContext, params: dict) -> dict:
    with session_scope() as db:
        p = _project(db, ctx.project_id)
        pdf = Path(p.original_pdf_path)
        p.status, p.current_stage = "analyzing", "analysis"
    if not pdf.exists():
        raise UserFacingError("The original PDF is missing from storage.")
    try:
        res = docint.run_extraction(ctx, ctx.project_id, pdf, fresh=bool(params.get("fresh")))
    except docint.PdfValidationError as e:
        with session_scope() as db:
            _project(db, ctx.project_id).status = "failed"
        raise UserFacingError(str(e)) from e
    a = res["analysis"]
    with session_scope() as db:
        p = _project(db, ctx.project_id)
        p.analysis, p.extraction_path, p.page_count = a, res["extraction_path"], a["page_count"]
        p.status, p.current_stage = "analyzed", "structuring"
        has_chapters = bool(services.chapters(db, p.id))
        m = services.metadata(db, p.id)
        raw = a.get("pdf_metadata") or {}
        meta = {"title": meta_agent.clean_field(raw.get("title"), p.original_filename),
                "author": meta_agent.clean_field(raw.get("author"), p.original_filename)}
        if not m.title and meta.get("title"):
            m.title, sub_from_pdf = meta_agent.split_title(meta["title"][:300])
            if not m.subtitle:
                m.subtitle = sub_from_pdf[:300]
        if not (m.author_first or m.author_last) and meta.get("author"):
            parts = meta["author"].strip().split()
            m.author_first, m.author_last = " ".join(parts[:-1]), parts[-1] if parts else ""
            if len(parts) == 1:
                m.author_first, m.author_last = "", parts[0]
        if a.get("language") and a.get("language_confidence", 0) > 0.3:
            m.language = a["language"]
    if a["missing_content_pages"]:
        ctx.log(f"{len(a['missing_content_pages'])} page(s) could not be read; see the analysis report.", "warning")
    from . import writing

    if writing.is_writer(ctx.project_id):
        if not writing.plan_of(ctx.project_id):
            runner.submit(ctx.project_id, "plan_book", "Design the book from the source material")
    elif not has_chapters:
        runner.submit(ctx.project_id, "structure", "Detect chapters and structure manuscript",
                      {"use_ai": params.get("use_ai", True)})
    return {"_units": a["page_count"], "pages": a["page_count"], "words": a["word_count"],
            "ocr_pages": len(a["ocr_pages"]), "missing_pages": len(a["missing_content_pages"])}


def job_structure(ctx: JobContext, params: dict) -> dict:
    with session_scope() as db:
        p = _project(db, ctx.project_id)
        if not p.extraction_path:
            raise UserFacingError("Analyse the PDF first.")
        existing = services.chapters(db, p.id)
        if existing and not params.get("force"):
            raise UserFacingError("Chapters already exist. Re-detecting replaces your edits; confirm to continue.")
        extraction_path = Path(p.extraction_path)
        fallback = (services.metadata(db, p.id).title or "Chapter 1")
        if existing:
            backup = sub(p.id, "extracted") / f"chapters_backup_{datetime.now(timezone.utc):%Y%m%dT%H%M%S}.json"
            write_json_atomic(backup, [services.chapter_dict(c) | {"original_content": c.original_content}
                                       for c in existing])
    ctx.progress(0, 2, "Reading extraction")
    extraction = read_json(extraction_path)
    ctx.check()
    ctx.progress(1, 2, "Detecting chapters" + (" (with local AI)" if params.get("use_ai", True) else ""))
    result = structuring.structure(extraction, use_ai=params.get("use_ai", True), fallback_title=fallback)
    with session_scope() as db:
        p = _project(db, ctx.project_id)
        for c in services.chapters(db, p.id):
            db.delete(c)
        db.flush()
        for i, ch in enumerate(result["chapters"]):
            db.add(Chapter(project_id=p.id, position=i, title=ch["title"], level=ch["level"], kind=ch["kind"],
                           include=ch["include"], original_content=ch["content"], content=ch["content"],
                           source_pages=ch["source_pages"], detection=ch["detection"], word_count=ch["word_count"]))
        p.structure_info = result["info"]
        p.status, p.current_stage = "structured", "manuscript_review"
        p.manuscript_approved_at = None
        needs_metadata = services.metadata(db, p.id).suggestions is None
    ctx.progress(2, 2, "Done", force=True)
    info = result["info"]
    ctx.log(f"Detected {info['chapters']} chapters ({info['method']})")
    if needs_metadata:
        # Prepare editable suggestions in the background (fills empty fields only; never approves).
        runner.submit(ctx.project_id, "generate_metadata", "Suggest book metadata",
                      {"use_ai": params.get("use_ai", True), "overwrite": False, "background": True})
    return {"chapters": len(result["chapters"]), "method": info["method"], "ai_used": info["ai"].get("used", False)}


# --------------------------------------------------------------------------- metadata
def metadata_context(db, pid: str) -> dict:
    p = _project(db, pid)
    chs = [c for c in services.chapters(db, pid) if c.include]
    title_page = []
    try:
        if p.extraction_path:
            ex = read_json(Path(p.extraction_path))
            for pg in ex.get("pages", [])[:3]:
                for el in pg.get("elements", []):
                    if el.get("type") == "text":
                        title_page.append({"text": el["text"], "size": el.get("size", 0), "page": pg["index"]})
            title_page = [t for t in title_page if t["text"].strip()]
    except Exception:  # noqa: BLE001 — a missing extraction only loses the title-page guess
        title_page = []
    return {
        "project_name": p.original_filename or p.name,
        "title_page": title_page,
        "pdf_metadata": (p.analysis or {}).get("pdf_metadata") or {},
        "language": (p.analysis or {}).get("language", "en"),
        "chapters": [{"title": c.title, "text": text_of(c.content)} for c in chs],
    }


def job_metadata(ctx: JobContext, params: dict) -> dict:
    with session_scope() as db:
        context = metadata_context(db, ctx.project_id)
    if not context["chapters"]:
        raise UserFacingError("No chapters yet — analyse the manuscript first.")
    ctx.progress(0, 1, "Generating suggestions")
    suggestion, source = meta_agent.suggest(context, use_ai=params.get("use_ai", True))
    from . import writing  # written books: the description comes from the approved plan, not page one
    plan = writing.plan_of(ctx.project_id) if writing.is_writer(ctx.project_id) else None
    if plan and plan.get("approved") and params.get("use_ai", True):
        summaries = [read_json(f)["summary"] for f in sorted((writing._dir(ctx.project_id) / "summaries").glob("*.json"))]
        suggestion["description"], _ = writing.W.blurb(plan, summaries, writing.settings_of(ctx.project_id) or {},
                                                       plan.get("model") or llm.writer_model())
    if plan and plan.get("approved"):
        # A written book: title and subtitle are the book's own (from the approved plan), never the source PDF's.
        suggestion["title"] = plan.get("title") or suggestion.get("title")
        suggestion["subtitle"] = plan.get("subtitle") or ""
        if not params.get("use_ai", True):
            suggestion["description"] = writing.W.blurb_fallback(plan, writing.settings_of(ctx.project_id) or {})
    audience = suggestion.get("target_audience") or ((writing.settings_of(ctx.project_id) or {}).get("audience")
                                                     if plan is not None else "") or ""
    suggestion["description"] = meta_agent.complete_description(
        suggestion.get("description") or "", title=suggestion.get("title") or "",
        chapters=context["chapters"], audience=audience)
    if plan is not None and (writing.settings_of(ctx.project_id) or {}).get("tone") != "narrative":
        # A book written from a topic is nonfiction: never suggest fiction categories for it.
        cats = suggestion.get("categories") or []
        nonfiction = [c for c in cats if not re.search(r"(?i)\bfiction\b", c.get("category", ""))
                      or re.search(r"(?i)non-?fiction", c.get("category", ""))]
        suggestion["categories"] = nonfiction or meta_agent.fallback_categories(
            " ".join(c["text"] for c in context["chapters"]), fiction=False)
    if not suggestion.get("categories"):
        suggestion["categories"] = meta_agent.fallback_categories(" ".join(c["text"] for c in context["chapters"]))
    with session_scope() as db:
        m = services.metadata(db, ctx.project_id)
        m.suggestions, m.suggestion_source = suggestion, source
        overwrite = params.get("overwrite", False)
        if params.get("background") and m.approved:
            # Suggestions made in the background (after analysis) never undo metadata the user approved
            # in the meantime: they are kept as suggestions only.
            ctx.progress(1, 1, "Done (your approved metadata was kept)", force=True)
            return {"source": source, "kept_approved": True}
        for f in ("title", "subtitle", "description", "target_audience", "language"):
            if suggestion.get(f) and (overwrite or not getattr(m, f)):
                setattr(m, f, suggestion[f])
        # A leftover short description (e.g. two sentences from an earlier run) is replaced automatically.
        if (meta_agent.description_words(m.description) < meta_agent.MIN_DESCRIPTION_WORDS
                and meta_agent.description_words(suggestion.get("description")) > meta_agent.description_words(m.description)):
            m.description = suggestion["description"]
        if suggestion.get("keywords") and (overwrite or not m.keywords):
            m.keywords = suggestion["keywords"]
        if suggestion.get("categories") and (overwrite or not m.categories):
            m.categories = [c["category"] for c in suggestion["categories"]]
        if suggestion.get("author") and not (m.author_first or m.author_last):
            parts = suggestion["author"].split()
            m.author_first, m.author_last = " ".join(parts[:-1]), parts[-1]
        services.fill_author_if_missing(db, m)
        m.approved, m.approved_at = False, None
    ctx.progress(1, 1, "Done", force=True)
    return {"source": source}


# --------------------------------------------------------------------------- EPUB
def _slug(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", s).strip("-")[:60] or "book"


def job_build_epub(ctx: JobContext, params: dict) -> dict:
    with session_scope() as db:
        p = _project(db, ctx.project_id)
        chs = [services.chapter_dict(c) for c in services.chapters(db, p.id)]
        meta = services.metadata_dict(services.metadata(db, p.id))
        cover = services.selected_cover(db, p.id)
        cover_path = Path(cover.path) if cover else None
        cover_id = cover.id if cover else None
        last = services.latest_build(db, p.id)
        version = (last.version if last else 0) + 1
        fp = ebook_agent.fingerprint(chs, meta, cover_id)
        p.status, p.current_stage = "producing", "epub"
    if not any(c["include"] for c in chs):
        raise UserFacingError("No chapters are included in the book.")
    if not (meta.get("title") or "").strip():
        raise UserFacingError("Add a book title in the Metadata studio before building.")
    out_dir = sub(ctx.project_id, "builds") / f"v{version:03d}"
    out = out_dir / f"{_slug(meta['title'])}.epub"
    log: list[str] = []
    ctx.progress(0, 2, "Building EPUB3")
    try:
        info = ebook_agent.build_epub(out_path=out, project_id=ctx.project_id, chapters=chs, meta=meta,
                                      cover_path=cover_path, images_dir=sub(ctx.project_id, "images"), log=log)
    except Exception:
        shutil.rmtree(out_dir, ignore_errors=True)
        raise
    if cover_path:
        shutil.copy2(cover_path, out_dir / "cover.jpg")
    ctx.progress(1, 2, "Recording build")
    with session_scope() as db:
        b = EpubBuild(project_id=ctx.project_id, version=version, path=str(out), size_bytes=out.stat().st_size,
                      sha256=sha256_file(out), cover_id=cover_id, chapter_count=info["chapter_count"],
                      word_count=info["word_count"], log=log, content_fingerprint=fp)
        db.add(b)
        db.flush()
        build_id = b.id
    ctx.progress(2, 2, "Done", force=True)
    runner.submit(ctx.project_id, "validate_epub", f"Validate EPUB v{version}", {"build_id": build_id})
    return {"build_id": build_id, "version": version, "size_bytes": out.stat().st_size, **info}


def job_validate(ctx: JobContext, params: dict) -> dict:
    with session_scope() as db:
        p = _project(db, ctx.project_id)
        b = db.get(EpubBuild, params["build_id"]) if params.get("build_id") else services.latest_build(db, p.id)
        if b is None:
            raise UserFacingError("Build the EPUB first.")
        chs = [services.chapter_dict(c) for c in services.chapters(db, p.id)]
        meta = services.metadata_dict(services.metadata(db, p.id))
        analysis = p.analysis
        epub_path, build_id = Path(b.path), b.id
        p.current_stage = "qa"
    ctx.progress(0, 1, "Running EPUBCheck and content checks")
    res = qa_agent.validate(epub_path, expected_chapters=chs, meta=meta, analysis=analysis,
                            qa_dir=sub(ctx.project_id, "qa"))
    with session_scope() as db:
        v = ValidationRun(project_id=ctx.project_id, build_id=build_id,
                          epubcheck_available=res["epubcheck"].get("available", False),
                          epubcheck_version=res["epubcheck"].get("version"), issues=res["issues"],
                          error_count=res["error_count"], warning_count=res["warning_count"], passed=res["passed"],
                          stats=res["stats"])
        db.add(v)
        p = _project(db, ctx.project_id)
        if res["passed"]:
            p.status = "ready_to_publish"
    ctx.progress(1, 1, "Done", force=True)
    return {"passed": res["passed"], "errors": res["error_count"], "warnings": res["warning_count"]}


def register_jobs() -> None:
    runner.register(JobSpec("analyze_pdf", "analysis", job_analyze, timeout_s=4 * 3600))
    runner.register(JobSpec("structure", "structuring", job_structure, timeout_s=1800, resumable=False))
    runner.register(JobSpec("generate_metadata", "metadata", job_metadata, timeout_s=900, resumable=False))
    runner.register(JobSpec("build_epub", "epub", job_build_epub, timeout_s=1800, resumable=False))
    runner.register(JobSpec("validate_epub", "qa", job_validate, timeout_s=1800, resumable=False))
    from . import writing

    writing.register_jobs()
