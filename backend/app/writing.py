"""Writer mode: source PDF → approved plan → book written by the local model → existing pipeline.

State lives in files under ``projects/<id>/writer/`` (settings, plan, one file per written
section), so writing resumes exactly where it stopped after a crash or restart and no
database migration is needed. Chapters are written into the normal Chapter table when
the book is complete, so the Manuscript Studio, EPUB, QA and KDP steps work unchanged.
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from . import activity, services
from .agents import llm
from .agents import metadata as meta_agent
from .agents import writer as W
from .agents.xhtml import word_count
from .config import get_settings
from .database import session_scope
from .jobs import JobContext, JobSpec, UserFacingError, runner
from .models import Chapter, Project
from .storage import read_json, sub, write_json_atomic

MODES = ("publish", "write")


# --------------------------------------------------------------------------- state files
def _dir(pid: str) -> Path:
    return sub(pid, "writer")


def settings_of(pid: str) -> dict | None:
    f = _dir(pid) / "settings.json"
    return read_json(f) if f.exists() else None


def is_writer(pid: str) -> bool:
    return settings_of(pid) is not None


def save_settings(pid: str, settings: dict) -> dict:
    length = settings.get("length") if settings.get("length") in W.LENGTHS else "standard"
    tone = settings.get("tone") if settings.get("tone") in W.TONES else "reflective"
    clean = {
        "length": length, "tone": tone,
        "audience": str(settings.get("audience") or "").strip()[:200],
        "author": str(settings.get("author") or "").strip()[:120],
        "instructions": str(settings.get("instructions") or "").strip()[:800],
        "model": str(settings.get("model") or "").strip()[:80] or llm.writer_model(),
        "source": "topic" if settings.get("source") == "topic" else "pdf",
        "topic": str(settings.get("topic") or "").strip()[:500],
    }
    write_json_atomic(_dir(pid) / "settings.json", clean)
    return clean


def topic_brief_pdf(topic: str, opts: dict) -> bytes:
    """The input document for a topic-only book: a one-page brief PDF recording what the author asked for.
    It keeps the pipeline PDF-in (the brief) and is stored read-only as the project's original."""
    import fitz  # PyMuPDF

    L = W.LENGTHS.get(opts.get("length") or "", W.LENGTHS["standard"])
    rows = [("Topic", topic), ("Length", f"{L['label']} (about {L['words']:,} words, {L['chapters']} chapters)"),
            ("Tone", str(opts.get("tone") or "reflective").capitalize()),
            ("Reader", opts.get("audience") or "Thoughtful general readers"),
            ("Author", opts.get("author") or "Not given"),
            ("Instructions", opts.get("instructions") or "None"),
            ("Created", time.strftime("%Y-%m-%d %H:%M:%S %Z"))]
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)  # A4
    y = 72
    page.insert_text((72, y), "Book brief", fontsize=22, fontname="tibo")
    y += 34
    page.insert_text((72, y), "BookPilot AI will write a short book on this topic with a local AI model.",
                     fontsize=10.5, fontname="tiro", color=(0.35, 0.35, 0.35))
    y += 30
    for label, value in rows:
        page.insert_text((72, y), label.upper(), fontsize=8.5, fontname="hebo", color=(0.2, 0.45, 0.35))
        rect = fitz.Rect(72, y + 6, 523, y + 6 + 120)
        spare = page.insert_textbox(rect, str(value), fontsize=12, fontname="tiro")
        used = 120 - max(spare, 0) if spare >= 0 else 120
        y += 6 + used + 18
    doc.set_metadata({"title": topic[:120], "subject": "Book brief", "creator": "BookPilot AI"})
    data = doc.tobytes(garbage=3, deflate=True)
    doc.close()
    return data


def plan_of(pid: str) -> dict | None:
    f = _dir(pid) / "plan.json"
    return read_json(f) if f.exists() else None


def _section_file(pid: str, ci: int, si: int) -> Path:
    d = _dir(pid) / "sections"
    d.mkdir(exist_ok=True)
    return d / f"{ci:02d}_{si:02d}.json"


def _summary_file(pid: str, ci: int) -> Path:
    d = _dir(pid) / "summaries"
    d.mkdir(exist_ok=True)
    return d / f"{ci:02d}.json"


def _passages(pid: str) -> list[str]:
    with session_scope() as db:
        p = db.get(Project, pid)
        path = p.extraction_path if p else None
    if not path or not Path(path).exists():
        raise UserFacingError("Analyse the source PDF first.")
    ex = read_json(Path(path))
    passages = W.source_passages(ex.get("pages", []))
    if W.is_topic(settings_of(pid)):
        return passages  # the topic brief; the book is written from the topic, not from these pages
    if sum(len(x.split()) for x in passages) < 150:
        raise UserFacingError("The source PDF has too little readable text to write a book from "
                              "(fewer than 150 words). Use a PDF with notes, an article or a draft.")
    return passages


def progress(pid: str) -> dict:
    plan = plan_of(pid)
    if not plan:
        return {"sections_total": 0, "sections_done": 0, "words": 0}
    total = sum(len(c["sections"]) for c in plan["chapters"])
    done, words, secs, toks = 0, 0, 0.0, 0
    chapters = []
    for ci, c in enumerate(plan["chapters"]):
        cw, cd = 0, 0
        for si in range(len(c["sections"])):
            f = _section_file(pid, ci, si)
            if f.exists():
                s = read_json(f)
                done += 1
                cd += 1
                cw += s["words"]
                secs += s["seconds"]
                toks += s["tokens"]
        words += cw
        chapters.append({"title": c["title"], "sections": len(c["sections"]), "done": cd, "words": cw})
    tps = round(toks / secs, 2) if secs else None
    remaining = None
    if tps and done < total:
        per_section_tokens = toks / done
        remaining = round((total - done) * per_section_tokens / tps / 60, 1)
    return {"sections_total": total, "sections_done": done, "words": words, "tokens_per_s": tps,
            "minutes_remaining": remaining, "chapters": chapters}


def chapter_text(pid: str, ci: int) -> str:
    plan = plan_of(pid) or {"chapters": []}
    out = []
    for si in range(len(plan["chapters"][ci]["sections"])):
        f = _section_file(pid, ci, si)
        if f.exists():
            out.append("\n\n".join(read_json(f)["paragraphs"]))
    return "\n\n".join(out)


# --------------------------------------------------------------------------- jobs
def job_plan_book(ctx: JobContext, params: dict) -> dict:
    settings = settings_of(ctx.project_id)
    if settings is None:
        raise UserFacingError("This project is not in Writer mode.")
    model = settings.get("model") or llm.writer_model()
    passages = _passages(ctx.project_id)
    ctx.progress(0, 3, f"Checking the local model ({model})")
    # A short real generation: warms the model up and measures this machine's speed.
    try:
        bench = llm.chat_text("You write clear prose.", "Write two sentences about a lighthouse at dusk.",
                              model=model, temperature=0.5, max_tokens=80)
    except llm.LLMError as e:
        raise UserFacingError(str(e)) from e
    ctx.check()
    ctx.progress(1, 3, f"Designing the book from {len(passages)} source passages")
    try:
        plan, stats = W.make_plan(passages, settings, model)
    except llm.LLMError as e:
        raise UserFacingError(str(e)) from e
    budget = get_settings().writer_budget_minutes
    est = W.estimate(settings, bench["tokens_per_s"])
    plan.update(created_at=time.time(), approved=False, model=model, benchmark=bench["tokens_per_s"],
                estimate=est, budget_minutes=budget, suggested_length=W.fit_length(bench["tokens_per_s"], budget))
    write_json_atomic(_dir(ctx.project_id) / "plan.json", plan)
    with session_scope() as db:
        p = db.get(Project, ctx.project_id)
        p.status, p.current_stage = "plan_ready", "structuring"
    ctx.progress(3, 3, "Plan ready for your approval", force=True)
    activity.record(ctx.project_id, f"Book plan ready: “{plan['title']}”, {len(plan['chapters'])} chapters; "
                                    f"this machine writes ~{bench['tokens_per_s']} tokens/s "
                                    f"(estimate {est.get('minutes')} min)", stage="structuring")
    return {"chapters": len(plan["chapters"]), "tokens_per_s": bench["tokens_per_s"], "estimate": est}


def job_write_book(ctx: JobContext, params: dict) -> dict:
    pid = ctx.project_id
    settings, plan = settings_of(pid), plan_of(pid)
    if not plan or not plan.get("approved"):
        raise UserFacingError("Approve the book plan first.")
    model = plan.get("model") or llm.writer_model()
    passages = _passages(pid)
    idx = W.SourceIndex(passages)
    L = W.LENGTHS[settings["length"]]
    total_sections = sum(len(c["sections"]) for c in plan["chapters"])
    words_per_section = max(250, round(L["words"] / total_sections))
    with session_scope() as db:
        p = db.get(Project, pid)
        p.status, p.current_stage = "writing", "structuring"
    done = 0
    prior: list[str] = []
    started = time.monotonic()
    written_tokens = 0
    for ci, ch in enumerate(plan["chapters"]):
        chapter_so_far = ""
        for si in range(len(ch["sections"])):
            f = _section_file(pid, ci, si)
            if f.exists():  # resume: already written
                chapter_so_far += "\n\n" + "\n\n".join(read_json(f)["paragraphs"])
                done += 1
                continue
            ctx.check()
            rate = f" · {written_tokens / max(time.monotonic() - started, 1e-3):.1f} tokens/s" if written_tokens else ""
            ctx.progress(done, total_sections,
                         f"Chapter {ci + 1}/{len(plan['chapters'])} “{ch['title']}” — section {si + 1}/"
                         f"{len(ch['sections'])}{rate}", force=True)
            try:
                res = W.write_section(plan, settings, idx, ci, si, prior, chapter_so_far.strip(),
                                      words_per_section, model)
            except llm.LLMError as e:
                raise UserFacingError(f"{e} — {done} of {total_sections} sections are saved; "
                                      "Retry continues from here.") from e
            written_tokens += res["tokens"]
            write_json_atomic(f, res)
            chapter_so_far += "\n\n" + "\n\n".join(res["paragraphs"])
            done += 1
            ctx.save_checkpoint(sections_done=done)
        sf = _summary_file(pid, ci)
        if sf.exists():
            prior.append(read_json(sf)["summary"])
        else:
            summ = W.summarize(ch["title"], chapter_so_far, model)
            write_json_atomic(sf, {"summary": summ})
            prior.append(summ)
    ctx.progress(total_sections, total_sections, "Assembling the manuscript", force=True)
    info = assemble(pid)
    runner.submit(pid, "finish_written_book", "Prepare metadata, cover and EPUB for the written book")
    return info


def assemble(pid: str) -> dict:
    """Write the finished sections into the normal chapter table (replacing earlier chapters)."""
    plan, settings = plan_of(pid), settings_of(pid)
    passages = _passages(pid)
    chapters, total_words, copied = [], 0, []
    for ci, ch in enumerate(plan["chapters"]):
        parts, text_parts = [], []
        for si, sec in enumerate(ch["sections"]):
            f = _section_file(pid, ci, si)
            if not f.exists():
                raise UserFacingError(f"Chapter {ci + 1} is not finished yet.")
            s = read_json(f)
            parts.append(W.section_html(sec["heading"], s["paragraphs"], show_heading=si > 0))
            text_parts.append(" ".join(s["paragraphs"]))
        html = "".join(parts)
        hits = W.copied_passages(" ".join(text_parts), passages)
        if hits:
            copied.append({"chapter": ci + 1, "title": ch["title"], "examples": hits[:3], "count": len(hits)})
        chapters.append((ch["title"], html))
        total_words += word_count(html)
    with session_scope() as db:
        p = db.get(Project, pid)
        for c in services.chapters(db, pid):
            db.delete(c)
        db.flush()
        for i, (title, html) in enumerate(chapters):
            db.add(Chapter(project_id=pid, position=i, title=title, level=1, kind="chapter", include=True,
                           original_content=html, content=html, source_pages=[], detection="written by local AI",
                           word_count=word_count(html)))
        p.structure_info = {"chapters": len(chapters), "sections": sum(len(c["sections"]) for c in plan["chapters"]),
                            "method": "written", "fixes": {},
                            "ai": {"used": True, "model": plan.get("model"), "error": None},
                            "originality": {"chapters_with_copied_runs": copied}}
        p.status, p.current_stage = "structured", "manuscript_review"
        p.manuscript_approved_at = None
        m = services.metadata(db, pid)
        m.title, m.subtitle = plan["title"], plan.get("subtitle") or ""
        if settings.get("author"):
            parts = settings["author"].split()
            m.author_first, m.author_last = (" ".join(parts[:-1]), parts[-1]) if len(parts) > 1 else ("", parts[0])
        services.fill_author_if_missing(db, m)
        if settings.get("audience"):
            m.target_audience = settings["audience"][:300]
        m.approved, m.approved_at = False, None
        s = services.submission(db, pid, create=True)
        opts = dict(s.publishing_options or {})
        opts.setdefault("ai_used", True)  # Amazon requires disclosure of AI-generated text
        # Answers to KDP's AI follow-up questions (editable in the Publishing Centre).
        opts.setdefault("ai_text_level", "Entire work, with minimal or no editing")
        opts.setdefault("ai_images_level", "None")
        opts.setdefault("ai_translation_level", "None")
        opts.setdefault("ai_tool", f"Qwen 2.5 via Ollama ({plan.get('model')})")
        opts.setdefault("ai_details", f"Text: written with a local AI model ({plan.get('model')}) "
                                      + ("from a topic chosen by the publisher" if W.is_topic(settings)
                                         else "from the publisher's own source material")
                                      + ", then reviewed and edited by the publisher. "
                                      "Images: cover generated by BookPilot templates (not AI). Translations: none.")
        s.publishing_options = opts
    report = {"words": total_words, "chapters": len(chapters), "copied": copied,
              "source": "topic" if W.is_topic(settings) else "pdf"}
    write_json_atomic(_dir(pid) / "report.json", report)
    activity.record(pid, f"Book written: {len(chapters)} chapters, {total_words:,} words"
                         + (f"; {len(copied)} chapter(s) repeat source wording — review them" if copied else ""),
                    stage="structuring", level="warning" if copied else "info")
    return report


def job_finish_written_book(ctx: JobContext, params: dict) -> dict:
    """Autopilot after writing: metadata suggestions, a cover, the EPUB and validation."""
    from . import pipeline
    from .routers.design import CoverParams, generate_cover

    pid = ctx.project_id
    ctx.progress(0, 3, "Writing the book description, keywords and categories")
    plan, settings = plan_of(pid) or {}, settings_of(pid) or {}
    summaries = [read_json(f)["summary"] for f in sorted((_dir(pid) / "summaries").glob("*.json"))]
    with session_scope() as db:
        # a leftover short description (e.g. two sentences of the source PDF) does not count
        has_desc = meta_agent.description_words(services.metadata(db, pid).description) >= meta_agent.MIN_DESCRIPTION_WORDS
    if plan and not has_desc:
        html, source = W.blurb(plan, summaries, settings, plan.get("model") or llm.writer_model())
        with session_scope() as db:
            ctx_chapters = pipeline.metadata_context(db, pid)["chapters"]
            services.metadata(db, pid).description = meta_agent.complete_description(
                html, title=plan.get("title", ""), chapters=ctx_chapters, audience=settings.get("audience", ""))
        activity.record(pid, f"Book description written ({source})", stage="structuring")
    pipeline.job_metadata(ctx, {"use_ai": True, "overwrite": False})
    ctx.progress(1, 3, "Designing a cover")
    with session_scope() as db:
        if services.selected_cover(db, pid) is None:
            generate_cover(pid, CoverParams(style="midnight"), db)
    ctx.progress(2, 3, "Building and validating the EPUB")
    pipeline.job_build_epub(ctx, {})
    ctx.progress(3, 3, "Ready for your review", force=True)
    return {"ok": True}


def register_jobs() -> None:
    runner.register(JobSpec("plan_book", "structuring", job_plan_book, timeout_s=1800, resumable=False))
    runner.register(JobSpec("write_book", "structuring", job_write_book, timeout_s=6 * 3600))
    runner.register(JobSpec("finish_written_book", "structuring", job_finish_written_book, timeout_s=1800,
                            resumable=False))


def approve_plan(pid: str, edits: dict[str, Any] | None = None) -> dict:
    plan = plan_of(pid)
    if not plan:
        raise UserFacingError("No plan yet.")
    if edits:
        for k in ("title", "subtitle", "premise"):
            if isinstance(edits.get(k), str):
                plan[k] = edits[k].strip()[:800]
        plan["title"], plan["subtitle"] = W.tidy_title(plan.get("title", ""), plan.get("subtitle", ""))
        if isinstance(edits.get("chapters"), list) and edits["chapters"]:
            plan["chapters"] = W.normalize_plan({"chapters": edits["chapters"], "title": plan["title"]},
                                                settings_of(pid), 4)["chapters"]
    # A changed plan invalidates sections written for the old one.
    if plan.get("approved_fingerprint") and plan["approved_fingerprint"] != _plan_fp(plan):
        for f in (_dir(pid) / "sections").glob("*.json"):
            f.unlink()
        for f in (_dir(pid) / "summaries").glob("*.json"):
            f.unlink()
    plan["approved"] = True
    plan["approved_fingerprint"] = _plan_fp(plan)
    write_json_atomic(_dir(pid) / "plan.json", plan)
    return plan


def _plan_fp(plan: dict) -> str:
    import hashlib
    import json

    core = {"t": plan["title"], "p": plan.get("premise"), "c": plan["chapters"]}
    return hashlib.sha256(json.dumps(core, sort_keys=True).encode()).hexdigest()[:16]


def set_length(pid: str, length: str) -> dict:
    s = settings_of(pid) or {}
    s["length"] = length if length in W.LENGTHS else s.get("length", "standard")
    write_json_atomic(_dir(pid) / "settings.json", s)
    return s


def state(pid: str) -> dict[str, Any]:
    s = settings_of(pid)
    if s is None:
        return {"mode": "publish"}
    plan = plan_of(pid)
    rep_f = _dir(pid) / "report.json"
    return {
        "mode": "write", "settings": s, "plan": plan, "progress": progress(pid),
        "report": read_json(rep_f) if rep_f.exists() else None,
        "lengths": W.LENGTHS, "tones": W.TONES,
        "estimate": W.estimate(s, plan.get("benchmark") if plan else None),
        "model": s.get("model") or llm.writer_model(),
        "model_ready": llm.usable(s.get("model") or llm.writer_model()),
        "installed_models": llm.status().get("models_info") or [],
        "writer_models": [{"name": n, "download": d, "note": t} for n, d, t in llm.WRITER_MODELS],
        "budget_minutes": get_settings().writer_budget_minutes,
    }

