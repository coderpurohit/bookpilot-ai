"""Amazon KDP publishing endpoints (drive the real browser agent)."""
from __future__ import annotations

import shutil
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import activity, services, writing
from ..config import get_settings
from ..database import get_db
from ..kdp import service as kdp_service
from ..kdp.automation import PUBLISH_ONLY, agent
from ..kdp.compliance import OPTIONAL_CONFIRMATIONS, REQUIRED_CONFIRMATIONS, evaluate
from ..kdp.rules import delivery_cost, estimate_royalty, load_rules, min_price_35
from ..models import AppSetting, utcnow
from ..storage import resolve_inside, sub
from .projects import project_or_404

router = APIRouter(prefix="/api/projects/{pid}/kdp", tags=["kdp"])
global_router = APIRouter(prefix="/api/kdp", tags=["kdp"])

FINAL_PHRASE = "PUBLISH"


AiLevel = Literal["None", "Some sections, with minimal or no editing", "Some sections, with extensive editing",
                  "Entire work, with minimal or no editing", "Entire work, with extensive editing"]


class Options(BaseModel):
    rights: Literal["own_copyright", "public_domain"] | None = None
    ai_used: bool | None = None
    ai_details: str | None = Field(None, max_length=1000)
    ai_text_level: AiLevel | None = None
    ai_images_level: AiLevel | None = None
    ai_translation_level: AiLevel | None = None
    ai_tool: str | None = Field(None, max_length=200)
    drm: bool | None = None
    kdp_select: bool | None = None
    territories: Literal["worldwide", "individual"] | None = None
    royalty_plan: Literal["35", "70"] | None = None
    price_usd: float | None = Field(None, ge=0, le=1000)


class OptionsUpdate(BaseModel):
    publishing_options: Options | None = None
    confirmations: dict[str, bool] | None = None


class ManualDone(BaseModel):
    action_type: str | None = None
    choice: Literal["adopt", "create_new", "dismiss"] | None = None


class PublishRequest(BaseModel):
    confirm_text: str
    acknowledgements: dict[str, bool]


FINAL_ACKS = {
    "reviewed_preview": "I inspected the book in KDP's previewer and I'm satisfied with it.",
    "reviewed_details": "I checked the title, author, description, categories and keywords in KDP.",
    "reviewed_pricing": "I checked the price, royalty plan, territories and KDP Select choice.",
    "understand_review": "I understand Amazon reviews the book and may take up to 72 hours or reject it.",
    "irreversible": "I understand that once published, the book goes on sale and some choices (e.g. DRM) are "
                    "permanent.",
}


def _state(db: Session, pid: str) -> dict:
    p = project_or_404(db, pid)
    s = services.submission(db, pid, create=True)
    writing.ensure_ai_disclosure(db, pid, s)  # a book written here answers KDP's AI question with Yes
    db.commit()
    out = kdp_service.to_dict(s, agent.status() if agent.project_id in (None, pid) else
                              {"browser_open": agent.status()["browser_open"], "active_project": agent.project_id})
    for_action = "publish" if s.state == "awaiting_final_approval" else "upload"
    out["compliance"] = evaluate(db, p, for_action=for_action)
    out["required_confirmations"] = REQUIRED_CONFIRMATIONS
    out["optional_confirmations"] = OPTIONAL_CONFIRMATIONS
    out["final_acknowledgements"] = FINAL_ACKS
    out["final_phrase"] = FINAL_PHRASE
    rules = load_rules()
    b = services.latest_build(db, pid)
    size = b.size_bytes if b else 0
    pr = rules["pricing_usd"]
    out["pricing_rules"] = {
        "royalty_70": pr["royalty_70"], "royalty_35_min": min_price_35(rules, size), "royalty_35_max":
            pr["royalty_35"]["max"], "delivery_cost_usd": delivery_cost(rules, size), "file_size_bytes": size,
        "source": pr["source"], "verified_on": rules["verified_on"],
    }
    opts = s.publishing_options or {}
    if opts.get("price_usd") and opts.get("royalty_plan"):
        out["royalty_estimate_usd"] = estimate_royalty(rules, float(opts["price_usd"]), opts["royalty_plan"], size)
    return out


@router.get("")
def get_state(pid: str, db: Session = Depends(get_db)):
    return _state(db, pid)


@router.put("/options")
def put_options(pid: str, body: OptionsUpdate, db: Session = Depends(get_db)):
    project_or_404(db, pid)
    s = services.submission(db, pid, create=True)
    if s.submitted_at:
        raise HTTPException(409, "This book was already submitted; change details directly in KDP.")
    if body.publishing_options is not None:
        opts = dict(s.publishing_options or {})
        opts.update({k: v for k, v in body.publishing_options.model_dump(exclude_unset=True).items()})
        s.publishing_options = opts
        if s.final_approved_at:
            s.final_approved_at = None  # any change invalidates the final approval
    if body.confirmations is not None:
        confs = dict(s.confirmations or {})
        allowed = set(REQUIRED_CONFIRMATIONS) | set(OPTIONAL_CONFIRMATIONS) | {"kdp_select_exclusive"}
        for k, v in body.confirmations.items():
            if k not in allowed:
                raise HTTPException(400, f"Unknown confirmation '{k}'")
            if v:
                confs[k] = utcnow().isoformat()
            else:
                confs.pop(k, None)
        s.confirmations = confs
    db.commit()
    return _state(db, pid)


@router.get("/compliance")
def compliance(pid: str, for_action: Literal["upload", "publish"] = "upload", db: Session = Depends(get_db)):
    return evaluate(db, project_or_404(db, pid), for_action=for_action)


@router.post("/connect")
def connect(pid: str, db: Session = Depends(get_db)):
    project_or_404(db, pid)
    if agent.project_id and agent.project_id != pid and agent.status()["busy"]:
        raise HTTPException(409, "The KDP browser is busy with another book. Wait for it to finish.")
    s = services.submission(db, pid, create=True)
    if s.state not in kdp_service.TERMINAL:
        s.state = "awaiting_auth"
    db.commit()
    agent.enqueue("connect", pid)
    activity.record(pid, "Opening a browser window for KDP sign-in", stage="kdp_auth")
    return _state(db, pid)


@router.post("/start")
def start(pid: str, db: Session = Depends(get_db)):
    p = project_or_404(db, pid)
    result = evaluate(db, p, for_action="upload")
    fails = [c for c in result["checks"] if c["blocking"] and c["status"] == "fail" and c["id"] not in PUBLISH_ONLY]
    if fails:
        raise HTTPException(409, {"message": "Resolve the publishing checklist first.", "checks": fails})
    agent.enqueue("continue", pid)
    return _state(db, pid)


@router.post("/manual-done")
def manual_done(pid: str, body: ManualDone, db: Session = Depends(get_db)):
    project_or_404(db, pid)
    if body.choice == "dismiss":
        # Closing an informational notice needs no browser.
        kdp_service.set_manual(pid, None)
        db.expire_all()
        return _state(db, pid)
    agent.enqueue("manual_done", pid, action_type=body.action_type, choice=body.choice)
    return _state(db, pid)


@router.post("/retry")
def retry(pid: str, db: Session = Depends(get_db)):
    project_or_404(db, pid)
    kdp_service.set_manual(pid, None)
    agent.enqueue("retry_step", pid)
    return _state(db, pid)


@router.post("/approve-preview")
def approve_preview(pid: str, db: Session = Depends(get_db)):
    project_or_404(db, pid)
    s = services.submission(db, pid, create=True)
    if (s.steps or {}).get("content", {}).get("status") not in ("done", "manual"):
        raise HTTPException(409, "Upload the manuscript and cover to KDP before approving the preview.")
    agent.enqueue("manual_done", pid, action_type="preview")
    return _state(db, pid)


@router.post("/publish")
def publish(pid: str, body: PublishRequest, db: Session = Depends(get_db)):
    """Final, explicit user approval. Only this endpoint can trigger the Publish click."""
    p = project_or_404(db, pid)
    s = services.submission(db, pid, create=True)
    if s.submitted_at:
        raise HTTPException(409, "Already submitted — duplicate submissions are blocked.")
    if s.state != "awaiting_final_approval":
        raise HTTPException(409, f"Not ready for final approval (current state: {kdp_service.STATES[s.state]}).")
    if body.confirm_text.strip() != FINAL_PHRASE:
        raise HTTPException(400, f"Type {FINAL_PHRASE} to confirm.")
    missing = [k for k in FINAL_ACKS if not body.acknowledgements.get(k)]
    if missing:
        raise HTTPException(400, {"message": "Tick every confirmation.", "missing": missing})
    result = evaluate(db, p, for_action="publish")
    if not result["ok"]:
        fails = [c for c in result["checks"] if c["blocking"] and c["status"] == "fail"]
        raise HTTPException(409, {"message": "The publishing checklist is not complete.", "checks": fails})
    s.final_approved_at = utcnow()
    conf = dict(s.confirmations or {})
    conf["final_acknowledgements"] = {k: utcnow().isoformat() for k in FINAL_ACKS}
    s.confirmations = conf
    db.commit()
    activity.record(pid, "You approved the final submission to Amazon KDP", stage="kdp_submit")
    agent.enqueue("publish", pid)
    return _state(db, pid)


@router.post("/check-status")
def check_status(pid: str, db: Session = Depends(get_db)):
    project_or_404(db, pid)
    agent.enqueue("check_status", pid)
    return _state(db, pid)


@router.post("/survey")
def survey(pid: str, db: Session = Depends(get_db)):
    """Record the structure of the saved KDP draft's pages (read-only)."""
    project_or_404(db, pid)
    if agent.project_id and agent.project_id != pid and agent.status()["busy"]:
        raise HTTPException(409, "The KDP browser is busy with another book. Wait for it to finish.")
    agent.enqueue("survey", pid)
    activity.record(pid, "Recording the KDP page layout (read-only)", stage="kdp")
    return _state(db, pid)


@router.get("/page-maps.zip")
def page_maps(pid: str, db: Session = Depends(get_db)):
    """The recorded page maps (structure only, no typed values) as one file to send for fixes."""
    import io
    import zipfile

    from fastapi.responses import Response

    from ..storage import sub as project_sub

    project_or_404(db, pid)
    folder = project_sub(pid, "kdp")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(folder.glob("*.formmap.json")):
            z.write(f, f.name)
    if not buf.getbuffer().nbytes or len(zipfile.ZipFile(io.BytesIO(buf.getvalue())).namelist()) == 0:
        raise HTTPException(404, "No page maps recorded yet. Use 'Record KDP page layout' first.")
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": 'attachment; filename="kdp-page-maps.zip"'})


@router.post("/close")
def close(pid: str, db: Session = Depends(get_db)):
    project_or_404(db, pid)
    agent.enqueue("close", pid)
    return _state(db, pid)


@router.get("/evidence/{name}")
def evidence(pid: str, name: str, db: Session = Depends(get_db)):
    project_or_404(db, pid)
    try:
        path = resolve_inside(sub(pid, "kdp"), name)
    except ValueError:
        raise HTTPException(400, "bad path")
    if not path.exists():
        raise HTTPException(404, "not found")
    return FileResponse(path, media_type="image/png")


# --------------------------------------------------------------------------- global
@global_router.get("/rules")
def rules():
    return load_rules()


@global_router.put("/rules")
def override_rules(body: dict[str, Any], db: Session = Depends(get_db)):
    """Override KDP limits (e.g. if Amazon changed them). Send {} to clear overrides."""
    s = db.get(AppSetting, "kdp_rules_override") or AppSetting(key="kdp_rules_override")
    s.value = body or None
    db.merge(s)
    db.commit()
    activity.record(None, "KDP rule overrides updated", level="warning", details=body)
    return load_rules()


@global_router.get("/browser")
def browser_status():
    return agent.status()


@global_router.post("/forget-session")
def forget_session(confirm: bool = False):
    """Sign out locally: close the browser and delete its stored cookies/profile."""
    if not confirm:
        raise HTTPException(400, "Pass confirm=true to delete the local KDP browser profile.")
    agent.enqueue("close", None)
    import time

    time.sleep(2)
    shutil.rmtree(get_settings().kdp_profile_dir, ignore_errors=True)
    activity.record(None, "Deleted the local KDP browser profile (signed out)", level="warning")
    return {"deleted": True}
