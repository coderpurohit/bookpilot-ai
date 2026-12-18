"""KDP compliance & eligibility checker.

Runs before any upload and again before final submission. ``fail`` items block
the action; ``warn`` items are shown but do not block; ``manual`` items are
things only the user can verify in their KDP account (we never assume them).
"""
from __future__ import annotations

from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import services
from ..agents import metadata as meta_agent
from ..agents.cover import validate_cover_image
from ..models import KdpSubmission, Project
from ..storage import as_utc
from .rules import load_rules, min_price_35, week_start

REQUIRED_CONFIRMATIONS = {
    "rights_holder": "I own the copyright or hold the necessary publishing rights to this manuscript and cover.",
    "content_policy": "The book complies with KDP Content Guidelines (no infringing, illegal, or misleading content).",
    "account_ready": "My KDP account's tax interview, payment details and identity verification are complete.",
    "metadata_accurate": "The title, author and description accurately represent the book (no misleading metadata).",
}

# Optional: lets the automation tick KDP's own "I confirm that my answers are accurate" box on the
# content page, which KDP shows after every upload. Without it BookPilot stops and asks you to tick it.
OPTIONAL_CONFIRMATIONS = {
    "authorize_kdp_attestation": "Tick KDP's \"I confirm that my answers are accurate\" box for me on the content "
                                 "page (my answers above are accurate). Never the final Publish.",
}


def _check(cid, label, status, message, *, blocking=None, source=None, stage=None) -> dict:
    return {"id": cid, "label": label, "status": status, "message": message,
            "blocking": status == "fail" if blocking is None else blocking, "source": source, "stage": stage}


def weekly_counts(db: Session) -> dict:
    start = week_start()
    submitted = db.scalar(select(func.count()).select_from(KdpSubmission)
                          .where(KdpSubmission.submitted_at.is_not(None), KdpSubmission.submitted_at >= start)) or 0
    created = db.scalar(select(func.count()).select_from(KdpSubmission)
                        .where(KdpSubmission.kdp_document_id.is_not(None), KdpSubmission.created_at >= start)) or 0
    return {"week_start": start.isoformat(), "submitted": submitted, "drafts_created": created}


def evaluate(db: Session, project: Project, *, for_action: str = "upload") -> dict:
    """for_action: 'upload' (before automation starts) or 'publish' (before final submit)."""
    rules = load_rules()
    checks: list[dict] = []
    pid = project.id
    sub = services.submission(db, pid, create=False)
    opts = (sub.publishing_options if sub else {}) or {}
    confs = (sub.confirmations if sub else {}) or {}
    from .. import writing
    written_here = writing.is_written(pid)

    # --- manuscript & production readiness
    checks.append(_check("manuscript_approved", "Manuscript reviewed and approved",
                         "pass" if project.manuscript_approved_at else "fail",
                         "Approved." if project.manuscript_approved_at else "Approve the manuscript in the Studio.",
                         stage="manuscript_review"))
    m = services.metadata(db, pid)
    mdict = services.metadata_dict(m)
    md_issues = meta_agent.validate(mdict)
    md_errors = [i for i in md_issues if i["severity"] == "error"]
    if md_errors:
        checks.append(_check("metadata_valid", "Metadata meets KDP requirements", "fail",
                             "; ".join(i["message"] for i in md_errors), source=rules["metadata"]["source"],
                             stage="metadata"))
    else:
        warn = [i for i in md_issues if i["severity"] == "warning"]
        checks.append(_check("metadata_valid", "Metadata meets KDP requirements", "warn" if warn else "pass",
                             "; ".join(i["message"] for i in warn) or "Valid.", source=rules["metadata"]["source"],
                             stage="metadata"))
    checks.append(_check("metadata_approved", "Metadata approved by you", "pass" if m.approved else "fail",
                         "Approved." if m.approved else "Review and approve the metadata.", stage="metadata"))

    cover = services.selected_cover(db, pid)
    if not cover:
        checks.append(_check("cover", "Cover meets KDP specifications", "fail", "Select or upload a cover.",
                             stage="cover"))
    else:
        v = validate_cover_image(Path(cover.path))
        errs = [i["message"] for i in v["issues"] if i["severity"] == "error"]
        warns = [i["message"] for i in v["issues"] if i["severity"] == "warning"]
        checks.append(_check("cover", "Cover meets KDP specifications", "fail" if errs else ("warn" if warns else "pass"),
                             "; ".join(errs or warns) or f"{v['width']}×{v['height']} {v['format']}, "
                             f"{v['size_bytes'] // 1024} KB.", source=rules["cover"]["source"], stage="cover"))

    build = services.latest_build(db, pid)
    current = services.build_is_current(db, pid)
    if not build:
        checks.append(_check("epub", "EPUB generated from the latest manuscript", "fail", "Generate the EPUB.",
                             stage="epub"))
    elif not current:
        checks.append(_check("epub", "EPUB generated from the latest manuscript", "fail",
                             "The manuscript, metadata or cover changed after the last build. Rebuild the EPUB.",
                             stage="epub"))
    else:
        checks.append(_check("epub", "EPUB generated from the latest manuscript", "pass", f"Version {build.version}.",
                             stage="epub"))
        if build.size_bytes > rules["manuscript"]["max_bytes"]:
            checks.append(_check("file_size", "Manuscript within KDP size limit", "fail",
                                 f"{build.size_bytes / 1e6:.0f} MB exceeds 650 MB.", source=rules["manuscript"]["source"]))
        else:
            checks.append(_check("file_size", "Manuscript within KDP size limit", "pass",
                                 f"{build.size_bytes / 1e6:.2f} MB (limit 650 MB).", source=rules["manuscript"]["source"]))
    val = services.latest_validation(db, pid, build.id if build else None) if build else None
    if not val:
        checks.append(_check("qa", "Quality checks passed (EPUBCheck + content integrity)", "fail",
                             "Run validation in the QA Centre.", stage="qa"))
    else:
        checks.append(_check("qa", "Quality checks passed (EPUBCheck + content integrity)",
                             "pass" if val.passed else "fail",
                             f"{val.error_count} errors, {val.warning_count} warnings."
                             + ("" if val.epubcheck_available else " EPUBCheck was not available."), stage="qa"))

    # --- account limits
    counts = weekly_counts(db)
    lim = rules["weekly_title_limits"]["ebook"]
    this_submitted = bool(sub and sub.submitted_at)
    this_has_draft = bool(sub and sub.kdp_document_id)
    if not this_has_draft and counts["drafts_created"] >= lim["create"]:
        checks.append(_check("weekly_create_limit", "Weekly new-title creation limit", "fail",
                             f"{counts['drafts_created']} eBook titles were created through BookPilot this week; KDP's "
                             f"limit is {lim['create']} per format per week (resets {rules['weekly_title_limits']['reset']}).",
                             source=rules["weekly_title_limits"]["source"]))
    else:
        checks.append(_check("weekly_create_limit", "Weekly new-title creation limit", "pass",
                             f"{counts['drafts_created']} of {lim['create']} used this week via BookPilot.",
                             source=rules["weekly_title_limits"]["source"]))
    if not this_submitted and counts["submitted"] >= lim["submit"]:
        checks.append(_check("weekly_submit_limit", "Weekly new-title submission limit", "fail",
                             f"{counts['submitted']} eBooks were submitted through BookPilot this week; KDP allows "
                             f"{lim['submit']} new eBook submissions per week. Wait for the reset "
                             f"({rules['weekly_title_limits']['reset']}).", source=rules["weekly_title_limits"]["source"]))
    else:
        checks.append(_check("weekly_submit_limit", "Weekly new-title submission limit", "pass",
                             f"{counts['submitted']} of {lim['submit']} used this week via BookPilot.",
                             source=rules["weekly_title_limits"]["source"]))
    checks.append(_check("weekly_external", "Titles created outside BookPilot", "manual",
                         "BookPilot can only count titles it created. If you created or submitted eBooks directly in "
                         "KDP this week, they also count toward the limit.", blocking=False,
                         source=rules["weekly_title_limits"]["source"]))

    # --- duplicates
    if this_submitted:
        checks.append(_check("duplicate", "Not already submitted", "fail",
                             f"This project was already submitted on {as_utc(sub.submitted_at):%Y-%m-%d %H:%M} UTC. "
                             "Use 'Check KDP status' instead of resubmitting."))
    else:
        same = db.scalars(select(KdpSubmission).join(Project, Project.id == KdpSubmission.project_id)
                          .where(KdpSubmission.project_id != pid, KdpSubmission.submitted_at.is_not(None))).all()
        dup = [s for s in same if (services.metadata(db, s.project_id).title or "").strip().lower()
               == (m.title or "").strip().lower() and m.title]
        checks.append(_check("duplicate", "Not a duplicate of another submitted title", "warn" if dup else "pass",
                             "Another BookPilot project with the same title was already submitted." if dup else
                             "No duplicate found in BookPilot's records."))

    # --- rights, AI disclosure, pricing (user choices)
    rights = opts.get("rights")
    if rights not in ("own_copyright", "public_domain"):
        checks.append(_check("rights", "Publishing rights declared", "fail",
                             "Choose whether this is your copyrighted work or a public-domain work."))
    elif rights == "public_domain":
        checks.append(_check("rights", "Publishing rights declared", "warn",
                             "Public-domain works must be differentiated (e.g. translated, annotated, illustrated) "
                             "and are limited to the 35% royalty.", source=rules["pricing_usd"]["source"]))
    else:
        checks.append(_check("rights", "Publishing rights declared", "pass", "You declared you hold the copyright."))

    if opts.get("ai_used") is None and written_here:
        opts = {**opts, "ai_used": True}
    if opts.get("ai_used") is False and written_here:
        checks.append(_check("ai_disclosure", "AI-content disclosure answered", "warn",
                             "You answered No, but BookPilot's AI wrote this book. Amazon requires AI-generated text "
                             "to be disclosed: choose Yes."))
    elif opts.get("ai_used") is None:
        checks.append(_check("ai_disclosure", "AI-content disclosure answered", "fail",
                             "KDP asks whether AI tools generated text, images or translations. Answer it yourself."))
    else:
        checks.append(_check("ai_disclosure", "AI-content disclosure answered", "pass",
                             "Yes — details provided." if opts["ai_used"] else "No AI-generated content declared."))

    if opts.get("drm") is None:
        checks.append(_check("drm", "DRM choice made", "fail", "Choose whether to apply DRM (cannot be changed later)."))
    else:
        checks.append(_check("drm", "DRM choice made", "pass", "DRM on." if opts["drm"] else "DRM off."))

    plan, price = str(opts.get("royalty_plan") or ""), opts.get("price_usd")
    pr = rules["pricing_usd"]
    size = build.size_bytes if build else 0
    if plan not in ("35", "70") or not isinstance(price, (int, float)):
        checks.append(_check("pricing", "Royalty plan and list price valid", "fail", "Choose a royalty plan and price.",
                             source=pr["source"]))
    else:
        lo, hi = (pr["royalty_70"]["min"], pr["royalty_70"]["max"]) if plan == "70" else \
                 (min_price_35(rules, size), pr["royalty_35"]["max"])
        if plan == "70" and rights == "public_domain":
            checks.append(_check("pricing", "Royalty plan and list price valid", "fail",
                                 "Public-domain works are only eligible for the 35% royalty.", source=pr["source"]))
        elif not lo <= float(price) <= hi:
            checks.append(_check("pricing", "Royalty plan and list price valid", "fail",
                                 f"For the {plan}% plan the Amazon.com list price must be ${lo:.2f}–${hi:.2f}.",
                                 source=pr["source"]))
        else:
            checks.append(_check("pricing", "Royalty plan and list price valid", "pass",
                                 f"${float(price):.2f} on the {plan}% plan (range ${lo:.2f}–${hi:.2f}, rules verified "
                                 f"{rules['verified_on']}).", source=pr["source"]))
    if opts.get("kdp_select"):
        checks.append(_check("kdp_select", "KDP Select exclusivity acknowledged",
                             "pass" if confs.get("kdp_select_exclusive") else "fail",
                             "Enrolled. While enrolled, the ebook must be exclusive to Amazon." if confs.get(
                                 "kdp_select_exclusive") else "Confirm you will not sell this ebook elsewhere while "
                                                              "enrolled in KDP Select."))
    if opts.get("territories") not in ("worldwide", "individual"):
        checks.append(_check("territories", "Territory rights chosen", "fail",
                             "Choose worldwide rights or individual territories."))
    else:
        checks.append(_check("territories", "Territory rights chosen", "pass",
                             "Worldwide rights." if opts["territories"] == "worldwide" else
                             "Individual territories — you will select them in KDP (guided step)."))

    for key, text in REQUIRED_CONFIRMATIONS.items():
        ok = bool(confs.get(key))
        if not ok and key == "account_ready" and for_action != "publish":
            # KDP lets an account create drafts and upload files before the tax interview,
            # payment details and identity verification are done; it only blocks publishing.
            checks.append(_check(f"confirm_{key}", text, "warn",
                                 "Needed before final submission. KDP lets you create the draft and upload "
                                 "files first; complete these under Your Account in KDP, then tick this box.",
                                 blocking=False))
            continue
        checks.append(_check(f"confirm_{key}", text, "pass" if ok else "fail",
                             "Confirmed." if ok else "Confirmation required."))

    if for_action == "publish":
        steps = (sub.steps if sub else {}) or {}
        for step, label in (("details", "Book details saved in KDP"), ("content", "Manuscript and cover uploaded"),
                            ("pricing", "Rights and pricing saved in KDP")):
            st = steps.get(step, {}).get("status")
            checks.append(_check(f"kdp_{step}", label, "pass" if st in ("done", "manual") else "fail",
                                 "Completed." if st == "done" else ("Completed manually (your confirmation)." if st ==
                                                                    "manual" else "Not completed yet.")))
        checks.append(_check("kdp_preview", "Kindle preview reviewed", "pass" if sub and sub.preview_approved_at else "fail",
                             "Reviewed." if sub and sub.preview_approved_at else "Inspect the book in KDP's previewer."))

    blocking = [c for c in checks if c["blocking"] and c["status"] == "fail"]
    return {"checks": checks, "ok": not blocking, "blocking_count": len(blocking), "weekly": counts,
            "rules_verified_on": rules["verified_on"], "rules_overridden": bool(rules.get("_overridden"))}
