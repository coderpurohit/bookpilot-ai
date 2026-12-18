"""Metadata and cover endpoints."""
from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from PIL import Image
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import services
from ..agents import cover as cover_agent
from ..agents import metadata as meta_agent
from ..config import get_settings
from ..database import get_db
from ..jobs import record_milestone, runner
from ..models import CoverAsset, new_id, utcnow
from ..storage import iso, sub
from .projects import project_or_404

router = APIRouter(prefix="/api/projects/{pid}", tags=["design"])


class Contributor(BaseModel):
    role: str = "Editor"
    first: str = ""
    last: str = ""


class MetadataUpdate(BaseModel):
    title: str | None = None
    subtitle: str | None = None
    series_name: str | None = None
    series_number: str | None = None
    edition: str | None = None
    author_prefix: str | None = None
    author_first: str | None = None
    author_middle: str | None = None
    author_last: str | None = None
    contributors: list[Contributor] | None = None
    description: str | None = None
    keywords: list[str] | None = None
    categories: list[str] | None = None
    language: str | None = None
    publisher: str | None = None
    target_audience: str | None = None
    adult_content: bool | None = None
    publication_year: str | None = None


@router.get("/metadata")
def get_metadata(pid: str, db: Session = Depends(get_db)):
    project_or_404(db, pid)
    m = services.metadata(db, pid)
    db.commit()
    d = services.metadata_dict(m)
    d["issues"] = meta_agent.validate(d)
    return d


@router.put("/metadata")
def put_metadata(pid: str, body: MetadataUpdate, db: Session = Depends(get_db)):
    project_or_404(db, pid)
    m = services.metadata(db, pid)
    data = body.model_dump(exclude_unset=True)
    changed = False
    for k, v in data.items():
        if k == "keywords":
            v = [x.strip() for x in v if x.strip()]
        if k == "categories":
            v = [x.strip() for x in v if x.strip()]
        if isinstance(v, str):
            v = v.strip()
        if getattr(m, k) != v:
            setattr(m, k, v)
            changed = True
    if changed and m.approved:
        m.approved, m.approved_at = False, None
    db.commit()
    d = services.metadata_dict(m)
    d["issues"] = meta_agent.validate(d)
    return d


@router.post("/metadata/generate")
def generate_metadata(pid: str, use_ai: bool = True, overwrite: bool = False, db: Session = Depends(get_db)):
    project_or_404(db, pid)
    return {"task_id": runner.submit(pid, "generate_metadata", "Suggest book metadata",
                                     {"use_ai": use_ai, "overwrite": overwrite})}


@router.post("/metadata/approve")
def approve_metadata(pid: str, db: Session = Depends(get_db)):
    project_or_404(db, pid)
    m = services.metadata(db, pid)
    issues = meta_agent.validate(services.metadata_dict(m))
    errors = [i for i in issues if i["severity"] == "error"]
    if errors:
        raise HTTPException(400, {"message": "Fix these first", "issues": errors})
    m.approved, m.approved_at = True, utcnow()
    db.commit()
    record_milestone(pid, "metadata", f"Metadata approved: “{m.title}”")
    return services.metadata_dict(m)


# --------------------------------------------------------------------------- covers
class CoverParams(BaseModel):
    style: str = "midnight"
    title: str | None = None
    subtitle: str | None = None
    author: str | None = None
    title_scale: float = Field(1.0, ge=0.6, le=1.4)
    title_font: str | None = None
    color_bg: str | None = None
    color_bg2: str | None = None
    color_accent: str | None = None
    color_text: str | None = None


def _params(db: Session, pid: str, body: CoverParams) -> dict:
    m = services.metadata(db, pid)
    p = body.model_dump()
    if p["title"] is None:
        p["title"] = m.title or "Untitled"
    if p["subtitle"] is None:
        p["subtitle"] = m.subtitle
    if p["author"] is None:
        p["author"] = " ".join(x for x in (m.author_first, m.author_middle, m.author_last) if x)
    if p["style"] not in cover_agent.STYLES:
        raise HTTPException(400, "Unknown style")
    return p


def cover_dict(c: CoverAsset) -> dict:
    return {"id": c.id, "source": c.source, "style": c.style, "params": c.params, "width": c.width,
            "height": c.height, "size_bytes": c.size_bytes, "selected": c.selected, "validation": c.validation,
            "has_svg": bool(c.svg_path), "created_at": iso(c.created_at)}


@router.get("/covers/styles")
def styles(pid: str):
    return {
        "styles": [{"key": k, "label": v["label"], "description": v["description"], "palette": cover_agent.PALETTES[k]}
                   for k, v in cover_agent.STYLES.items()],
        "fonts": list(cover_agent.FONTS),
    }


@router.post("/covers/preview")
def preview(pid: str, body: CoverParams, db: Session = Depends(get_db)):
    project_or_404(db, pid)
    ops = cover_agent.layout(_params(db, pid, body))
    img = cover_agent.render_png(ops, scale=0.3)
    return Response(cover_agent.to_jpeg_bytes(img, 85), media_type="image/jpeg",
                    headers={"Cache-Control": "no-store"})


def _select(db: Session, pid: str, c: CoverAsset) -> None:
    for other in db.scalars(select(CoverAsset).where(CoverAsset.project_id == pid)):
        other.selected = other.id == c.id


@router.post("/covers/generate")
def generate_cover(pid: str, body: CoverParams, db: Session = Depends(get_db)):
    project_or_404(db, pid)
    params = _params(db, pid, body)
    ops = cover_agent.layout(params)
    img = cover_agent.render_png(ops)
    cid = new_id()
    d = sub(pid, "covers")
    jpg, svg = d / f"cover_{cid}.jpg", d / f"cover_{cid}.svg"
    jpg.write_bytes(cover_agent.to_jpeg_bytes(img))
    svg.write_text(cover_agent.render_svg(ops), encoding="utf-8")
    v = cover_agent.validate_cover_image(jpg)
    v["issues"] += cover_agent.thumbnail_check(ops)
    c = CoverAsset(id=cid, project_id=pid, source="generated", style=params["style"], params=params, path=str(jpg),
                   svg_path=str(svg), width=v["width"], height=v["height"], size_bytes=v["size_bytes"],
                   validation=v)
    db.add(c)
    db.flush()
    _select(db, pid, c)
    db.commit()
    record_milestone(pid, "cover", f"Cover generated ({cover_agent.STYLES[params['style']]['label']})")
    return cover_dict(c)


@router.post("/covers/upload")
async def upload_cover(pid: str, file: UploadFile = File(...), db: Session = Depends(get_db)):
    project_or_404(db, pid)
    with tempfile.NamedTemporaryFile(delete=False, dir=get_settings().data_dir) as tmp:
        size = 0
        while chunk := await file.read(1 << 20):
            size += len(chunk)
            if size > cover_agent.MAX_BYTES:
                raise HTTPException(413, "Cover must be under 50 MB.")
            tmp.write(chunk)
    try:
        try:
            with Image.open(tmp.name) as im:
                im.verify()
        except Exception:  # noqa: BLE001
            raise HTTPException(400, "Not a readable image (use JPEG, PNG or TIFF).")
        cid = new_id()
        dest = sub(pid, "covers") / f"cover_{cid}.jpg"
        orig = sub(pid, "covers") / f"upload_{cid}{Path(file.filename or 'x').suffix.lower()[:6]}"
        shutil.copy(tmp.name, orig)
        v = cover_agent.normalize_upload(Path(tmp.name), dest)
    finally:
        Path(tmp.name).unlink(missing_ok=True)
    c = CoverAsset(id=cid, project_id=pid, source="uploaded", style=None, params={"original": orig.name},
                   path=str(dest), width=v["width"], height=v["height"], size_bytes=v["size_bytes"], validation=v)
    db.add(c)
    db.flush()
    if v["ok"]:
        _select(db, pid, c)
    db.commit()
    if v["ok"]:
        record_milestone(pid, "cover", "Cover uploaded")
    return cover_dict(c)


@router.get("/covers")
def list_covers(pid: str, db: Session = Depends(get_db)):
    project_or_404(db, pid)
    return [cover_dict(c) for c in db.scalars(select(CoverAsset).where(CoverAsset.project_id == pid)
                                               .order_by(CoverAsset.created_at.desc()))]


def _cover(db: Session, pid: str, cid: str) -> CoverAsset:
    c = db.get(CoverAsset, cid)
    if c is None or c.project_id != pid:
        raise HTTPException(404, "Cover not found")
    return c


@router.post("/covers/{cid}/select")
def select_cover(pid: str, cid: str, db: Session = Depends(get_db)):
    c = _cover(db, pid, cid)
    if not (c.validation or {}).get("ok", False):
        raise HTTPException(400, "This cover does not meet KDP requirements.")
    _select(db, pid, c)
    db.commit()
    return cover_dict(c)


@router.get("/covers/{cid}/image")
def cover_image(pid: str, cid: str, thumb: bool = False, db: Session = Depends(get_db)):
    c = _cover(db, pid, cid)
    if thumb:
        with Image.open(c.path) as im:
            im.thumbnail((400, 640))
            return Response(cover_agent.to_jpeg_bytes(im.convert("RGB"), 85), media_type="image/jpeg")
    return FileResponse(c.path, media_type="image/jpeg", filename="cover.jpg")


@router.get("/covers/{cid}/svg")
def cover_svg(pid: str, cid: str, db: Session = Depends(get_db)):
    c = _cover(db, pid, cid)
    if not c.svg_path:
        raise HTTPException(404, "No SVG for uploaded covers")
    return FileResponse(c.svg_path, media_type="image/svg+xml", filename="cover.svg")
