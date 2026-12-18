from __future__ import annotations

import difflib
import re

from fastapi import APIRouter, Depends, HTTPException, Query
from lxml import etree
from lxml import html as lhtml
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import activity, services
from ..agents import structuring
from ..agents.xhtml import paragraphs, sanitize_fragment, word_count
from ..database import get_db
from ..jobs import record_milestone, runner
from ..models import Chapter, ChapterRevision, Project, utcnow
from ..storage import iso
from .projects import project_or_404

router = APIRouter(prefix="/api/projects/{pid}", tags=["manuscript"])


class ChapterUpdate(BaseModel):
    title: str | None = None
    content: str | None = None
    include: bool | None = None
    kind: str | None = None
    level: int | None = None
    note: str | None = None


class SplitRequest(BaseModel):
    block_index: int
    title: str = "New Chapter"


class ApplySuggestion(BaseModel):
    original: str
    replacement: str


def chapter_or_404(db: Session, pid: str, cid: str) -> Chapter:
    c = db.get(Chapter, cid)
    if c is None or c.project_id != pid:
        raise HTTPException(404, "Chapter not found")
    return c


def _unapprove(db: Session, p: Project, reason: str) -> None:
    if p.manuscript_approved_at:
        p.manuscript_approved_at = None
        activity.record(p.id, f"Manuscript approval reset: {reason}", level="warning", stage="manuscript_review")


def _snapshot(db: Session, c: Chapter, note: str) -> None:
    db.add(ChapterRevision(chapter_id=c.id, title=c.title, content=c.content, note=note))


def _renumber(db: Session, pid: str) -> None:
    for i, c in enumerate(services.chapters(db, pid)):
        c.position = i


@router.get("/chapters")
def list_chapters(pid: str, db: Session = Depends(get_db)):
    project_or_404(db, pid)
    return [services.chapter_dict(c, with_content=False) for c in services.chapters(db, pid)]


@router.get("/chapters/{cid}")
def get_chapter(pid: str, cid: str, db: Session = Depends(get_db)):
    c = chapter_or_404(db, pid, cid)
    d = services.chapter_dict(c)
    d["original_content"] = c.original_content
    return d


@router.put("/chapters/{cid}")
def update_chapter(pid: str, cid: str, body: ChapterUpdate, db: Session = Depends(get_db)):
    p = project_or_404(db, pid)
    c = chapter_or_404(db, pid, cid)
    changed = []
    if body.content is not None:
        clean = sanitize_fragment(body.content)
        if clean != c.content:
            _snapshot(db, c, body.note or "before edit")
            c.content = clean
            c.word_count = word_count(clean)
            changed.append("content")
    if body.title is not None and body.title.strip() and body.title.strip() != c.title:
        c.title = body.title.strip()[:500]
        changed.append("title")
    if body.include is not None and body.include != c.include:
        c.include = body.include
        changed.append("included" if body.include else "excluded")
    if body.kind in ("front", "chapter", "part", "back") and body.kind != c.kind:
        c.kind = body.kind
        changed.append("kind")
    if body.level in (1, 2) and body.level != c.level:
        c.level = body.level
        changed.append("level")
    if changed:
        c.updated_at = utcnow()
        _unapprove(db, p, f"'{c.title}' changed ({', '.join(changed)})")
    db.commit()
    return services.chapter_dict(c) | {"original_content": c.original_content, "changed": changed}


@router.post("/chapters")
def create_chapter(pid: str, after: str | None = None, title: str = "New Chapter", db: Session = Depends(get_db)):
    p = project_or_404(db, pid)
    chs = services.chapters(db, pid)
    pos = len(chs)
    if after:
        prev = chapter_or_404(db, pid, after)
        pos = prev.position + 1
        for c in chs:
            if c.position >= pos:
                c.position += 1
    c = Chapter(project_id=pid, position=pos, title=title, content="<p></p>", original_content="", word_count=0,
                detection={"method": "manual", "reason": "added by you"})
    db.add(c)
    _unapprove(db, p, "chapter added")
    db.commit()
    return services.chapter_dict(c)


@router.delete("/chapters/{cid}")
def delete_chapter(pid: str, cid: str, confirm: bool = Query(False), db: Session = Depends(get_db)):
    p = project_or_404(db, pid)
    c = chapter_or_404(db, pid, cid)
    if not confirm:
        raise HTTPException(400, "Deleting a chapter requires confirm=true. Consider excluding it instead.")
    title = c.title
    db.delete(c)
    db.flush()
    _renumber(db, pid)
    _unapprove(db, p, f"chapter '{title}' deleted")
    db.commit()
    activity.record(pid, f"Deleted chapter '{title}'", stage="manuscript_review")
    return {"deleted": True}


@router.post("/chapters/reorder")
def reorder(pid: str, order: list[str], db: Session = Depends(get_db)):
    p = project_or_404(db, pid)
    chs = {c.id: c for c in services.chapters(db, pid)}
    if set(order) != set(chs):
        raise HTTPException(400, "Order must list every chapter id exactly once.")
    for i, cid in enumerate(order):
        chs[cid].position = i
    _unapprove(db, p, "chapters reordered")
    db.commit()
    return [services.chapter_dict(c, False) for c in services.chapters(db, pid)]


def _blocks(fragment: str) -> list[str]:
    if not fragment.strip():
        return []
    root = lhtml.fragment_fromstring(fragment, create_parent="div")
    return [etree.tostring(el, method="xml", encoding="unicode", with_tail=False) for el in root
            if isinstance(el.tag, str)]


@router.post("/chapters/{cid}/split")
def split(pid: str, cid: str, body: SplitRequest, db: Session = Depends(get_db)):
    p = project_or_404(db, pid)
    c = chapter_or_404(db, pid, cid)
    blocks = _blocks(c.content)
    if not 0 < body.block_index < len(blocks):
        raise HTTPException(400, "Split point must be between the first and last block.")
    title = body.title.strip() or "New Chapter"
    first, second = blocks[:body.block_index], blocks[body.block_index:]
    # If the split starts at a heading, use it as the new chapter title.
    m = re.match(r"<h[234][^>]*>(.*?)</h[234]>", second[0], re.S)
    if m and body.title == "New Chapter":
        title = re.sub(r"<[^>]+>", "", m.group(1)).strip() or title
        second = second[1:]
    _snapshot(db, c, "before split")
    c.content = "\n".join(first)
    c.word_count = word_count(c.content)
    for other in services.chapters(db, pid):
        if other.position > c.position:
            other.position += 1
    new_content = "\n".join(second)
    new = Chapter(project_id=pid, position=c.position + 1, title=title[:500], level=c.level, kind=c.kind,
                  original_content=new_content, content=new_content, source_pages=c.source_pages,
                  word_count=word_count(new_content), detection={"method": "manual", "reason": "split by you"})
    db.add(new)
    _unapprove(db, p, f"'{c.title}' split")
    db.commit()
    return {"chapters": [services.chapter_dict(x, False) for x in services.chapters(db, pid)], "new_id": new.id}


@router.post("/chapters/{cid}/merge-next")
def merge_next(pid: str, cid: str, db: Session = Depends(get_db)):
    p = project_or_404(db, pid)
    c = chapter_or_404(db, pid, cid)
    chs = services.chapters(db, pid)
    nxt = next((x for x in chs if x.position == c.position + 1), None)
    if nxt is None:
        raise HTTPException(400, "There is no following chapter to merge.")
    _snapshot(db, c, "before merge")
    c.content = sanitize_fragment(f"{c.content}\n<h2>{nxt.title}</h2>\n{nxt.content}")
    c.original_content = f"{c.original_content}\n<h2>{nxt.title}</h2>\n{nxt.original_content}"
    c.word_count = word_count(c.content)
    c.source_pages = sorted(set((c.source_pages or []) + (nxt.source_pages or [])))
    db.delete(nxt)
    db.flush()
    _renumber(db, pid)
    _unapprove(db, p, f"'{nxt.title}' merged into '{c.title}'")
    db.commit()
    return [services.chapter_dict(x, False) for x in services.chapters(db, pid)]


@router.get("/chapters/{cid}/revisions")
def revisions(pid: str, cid: str, db: Session = Depends(get_db)):
    chapter_or_404(db, pid, cid)
    revs = db.scalars(select(ChapterRevision).where(ChapterRevision.chapter_id == cid)
                      .order_by(ChapterRevision.created_at.desc()).limit(50)).all()
    return [{"id": r.id, "title": r.title, "note": r.note, "created_at": iso(r.created_at),
             "word_count": word_count(r.content)} for r in revs]


@router.post("/chapters/{cid}/revisions/{rid}/restore")
def restore_revision(pid: str, cid: str, rid: int, db: Session = Depends(get_db)):
    p = project_or_404(db, pid)
    c = chapter_or_404(db, pid, cid)
    r = db.get(ChapterRevision, rid)
    if r is None or r.chapter_id != cid:
        raise HTTPException(404, "Revision not found")
    _snapshot(db, c, "before restore")
    c.content, c.title, c.word_count = r.content, r.title, word_count(r.content)
    _unapprove(db, p, f"'{c.title}' restored to an earlier version")
    db.commit()
    return services.chapter_dict(c) | {"original_content": c.original_content}


@router.post("/chapters/{cid}/restore-original")
def restore_original(pid: str, cid: str, db: Session = Depends(get_db)):
    p = project_or_404(db, pid)
    c = chapter_or_404(db, pid, cid)
    _snapshot(db, c, "before restoring original")
    c.content, c.word_count = c.original_content, word_count(c.original_content)
    _unapprove(db, p, f"'{c.title}' restored to extracted text")
    db.commit()
    return services.chapter_dict(c) | {"original_content": c.original_content}


@router.get("/chapters/{cid}/diff")
def diff(pid: str, cid: str, db: Session = Depends(get_db)):
    c = chapter_or_404(db, pid, cid)
    a, b = paragraphs(c.original_content), paragraphs(c.content)
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    ops = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            ops.append({"op": "equal", "count": i2 - i1, "original": a[i1:i2][:2], "edited": b[j1:j2][:2]})
        else:
            ops.append({"op": tag, "original": a[i1:i2], "edited": b[j1:j2]})
    return {"ops": ops, "original_words": word_count(c.original_content), "edited_words": c.word_count,
            "changed": c.content != c.original_content}


@router.post("/chapters/{cid}/suggestions")
def suggestions(pid: str, cid: str, use_ai: bool = True, db: Session = Depends(get_db)):
    p = project_or_404(db, pid)
    c = chapter_or_404(db, pid, cid)
    paras = paragraphs(c.content)
    lang = (p.analysis or {}).get("language", "en")
    rules = structuring.rule_suggestions(paras, lang)
    ai, ai_info = ([], {"used": False})
    if use_ai:
        ai, ai_info = structuring.ai_suggestions(paras)
    return {"suggestions": rules + ai, "ai": ai_info,
            "note": "Suggestions are never applied automatically. Review each one."}


@router.post("/chapters/{cid}/apply-suggestion")
def apply_suggestion(pid: str, cid: str, body: ApplySuggestion, db: Session = Depends(get_db)):
    p = project_or_404(db, pid)
    c = chapter_or_404(db, pid, cid)
    root = lhtml.fragment_fromstring(c.content or "<p></p>", create_parent="div")
    applied = False
    for el in root.iter():
        for attr in ("text", "tail"):
            val = getattr(el, attr)
            if el is root and attr == "tail":
                continue
            if val and body.original in val:
                setattr(el, attr, val.replace(body.original, body.replacement, 1))
                applied = True
                break
        if applied:
            break
    if not applied:
        raise HTTPException(409, "The text spans formatting (e.g. italics) or no longer exists; edit it manually.")
    _snapshot(db, c, f"before suggestion: {body.original[:40]}")
    c.content = sanitize_fragment("".join(etree.tostring(e, method="xml", encoding="unicode") for e in root))
    c.word_count = word_count(c.content)
    _unapprove(db, p, f"suggestion applied in '{c.title}'")
    db.commit()
    return services.chapter_dict(c) | {"original_content": c.original_content}


@router.post("/structure")
def restructure(pid: str, use_ai: bool = True, force: bool = False, db: Session = Depends(get_db)):
    project_or_404(db, pid)
    if services.chapters(db, pid) and not force:
        raise HTTPException(409, "Re-detecting chapters replaces your edits (a backup is kept). Pass force=true.")
    return {"task_id": runner.submit(pid, "structure", "Re-detect chapters", {"use_ai": use_ai, "force": force})}


@router.get("/toc")
def toc(pid: str, db: Session = Depends(get_db)):
    project_or_404(db, pid)
    out = []
    for c in services.chapters(db, pid):
        if not c.include:
            continue
        sections = [re.sub(r"<[^>]+>", "", m).strip() for m in re.findall(r"<h2[^>]*>(.*?)</h2>", c.content, re.S)]
        out.append({"id": c.id, "title": c.title, "kind": c.kind, "sections": sections})
    return out


class ApproveRequest(BaseModel):
    acknowledge_missing: bool = False


@router.post("/manuscript/approve")
def approve(pid: str, body: ApproveRequest, db: Session = Depends(get_db)):
    p = project_or_404(db, pid)
    chs = services.chapters(db, pid)
    if not any(c.include for c in chs):
        raise HTTPException(400, "Include at least one chapter.")
    empty = [c.title for c in chs if c.include and c.kind != "part" and c.word_count < 5 and "<img" not in c.content]
    if empty:
        raise HTTPException(400, f"These included chapters are empty: {', '.join(empty[:5])}")
    missing = (p.analysis or {}).get("missing_content_pages") or []
    if missing and not body.acknowledge_missing:
        raise HTTPException(409, {"message": f"{len(missing)} PDF page(s) could not be read. Confirm you have "
                                             "restored or intentionally omitted them.",
                                  "pages": [m["page"] for m in missing]})
    p.manuscript_approved_at = utcnow()
    p.status, p.current_stage = "manuscript_approved", "metadata"
    db.commit()
    record_milestone(pid, "manuscript_review", f"Manuscript approved ({sum(c.include for c in chs)} chapters, "
                                               f"{sum(c.word_count for c in chs if c.include)} words)")
    return {"approved_at": iso(p.manuscript_approved_at)}
