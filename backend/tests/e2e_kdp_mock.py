"""End-to-end test of BookPilot against the MOCK KDP site (test fixture).

Starts the mock KDP server and a real BookPilot server (headless browser,
temporary data dir), then drives the whole workflow through the public API:
upload → analysis → approval → metadata → cover → EPUB → QA → KDP sign-in →
details → uploads → preview → pricing → explicit final approval → submission
→ bookshelf status. It also checks the safety rules: no publish click before
approval, wrong confirmation phrase rejected, duplicate submission blocked,
duplicate title detected on the bookshelf.

Run:  python tests/e2e_kdp_mock.py
This proves the automation mechanics. It does NOT prove the selectors match
Amazon's live KDP pages — only a real run with your account can do that.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent
MOCK = "http://127.0.0.1:8765"
API = "http://127.0.0.1:8011/api"


def wait_until(fn, timeout=120, interval=0.5, what="condition"):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = fn()
        if last:
            return last
        time.sleep(interval)
    raise AssertionError(f"timed out waiting for {what}; last={last!r}")


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="bookpilot-e2e-"))
    sys.path.insert(0, str(HERE / "fixtures"))
    from make_sample_pdf import build

    pdf = tmp / "sample.pdf"
    build(str(pdf))
    env = dict(os.environ, BOOKPILOT_DATA_DIR=str(tmp / "data"), BOOKPILOT_PORT="8011",
               BOOKPILOT_KDP_BASE_URL=f"{MOCK}/en_US", BOOKPILOT_KDP_HEADLESS="true",
               # rule-based metadata: the test must not depend on (or wait for) a local AI model
               BOOKPILOT_OLLAMA_URL="http://127.0.0.1:9")
    # Use a specific Chromium if the Playwright-bundled one is unavailable (e.g. CI sandboxes).
    if os.environ.get("E2E_CHROMIUM"):
        env["BOOKPILOT_KDP_BROWSER_EXECUTABLE"] = os.environ["E2E_CHROMIUM"]
    mock = subprocess.Popen([sys.executable, str(HERE / "kdp_mock" / "server.py")])
    srv = subprocess.Popen([sys.executable, "run.py"], cwd=BACKEND, env=env,
                           stdout=open(tmp / "server.log", "w"), stderr=subprocess.STDOUT)
    c = httpx.Client(timeout=60)
    try:
        wait_until(lambda: _ok(c, f"{API}/health") and _ok(c, f"{MOCK}/test/state"), 30, what="servers")
        pid = upload_and_prepare(c, pdf, "The Lantern Keeper's Almanac")
        kdp_flow(c, pid)
        duplicate_title_flow(c, pdf)
        print("\nALL E2E CHECKS PASSED (mock KDP)")
        return 0
    finally:
        srv.terminate()
        mock.terminate()
        print(f"server log: {tmp / 'server.log'}")


def _ok(c, url):
    try:
        return c.get(url).status_code == 200
    except httpx.HTTPError:
        return False


def step(msg):
    print(f"  ✔ {msg}")


def upload_and_prepare(c: httpx.Client, pdf: Path, title: str, allow_dup=False) -> str:
    r = c.post(f"{API}/projects", params={"allow_duplicate": allow_dup},
               files={"file": (pdf.name, pdf.read_bytes(), "application/pdf")})
    assert r.status_code == 200, r.text
    pid = r.json()["project"]["id"]
    wait_until(lambda: c.get(f"{API}/projects/{pid}/chapters").json(), 60, what="chapters")
    step(f"uploaded + analysed + structured ({pid[:8]})")
    assert c.post(f"{API}/projects/{pid}/manuscript/approve", json={}).status_code == 200
    c.put(f"{API}/projects/{pid}/metadata", json={
        "title": title, "subtitle": "A Novel", "author_first": "Test", "author_last": "Author",
        "keywords": ["lighthouse novel", "coastal fiction", "literary fiction"],
        # The second and third are names the local AI suggested in a real run; KDP has neither.
        "categories": ["Literature & Fiction > Literary Fiction", "Self-Help > Personal Growth",
                       "Psychology & Mental Health > Coping"],
        "description": "<p>" + "For eleven years she kept the light on a changing coast. " * 6 + "</p>"})
    r = c.post(f"{API}/projects/{pid}/metadata/approve")
    assert r.status_code == 200, r.text
    assert c.post(f"{API}/projects/{pid}/covers/generate", json={"style": "emerald"}).status_code == 200
    c.post(f"{API}/projects/{pid}/epub/build")
    qa = wait_until(lambda: (lambda d: d if d["validation"] and d["build"] and
                             d["validation"]["build_id"] == d["build"]["id"] else None)(
        c.get(f"{API}/projects/{pid}/qa").json()), 120, what="QA")
    assert qa["ready"], qa
    step(f"EPUB v{qa['build']['version']} built and validated (EPUBCheck {qa['validation']['epubcheck_version']})")
    r = c.put(f"{API}/projects/{pid}/kdp/options", json={
        "publishing_options": {"rights": "own_copyright", "ai_used": True, "drm": False, "kdp_select": False,
                               "ai_text_level": "Entire work, with minimal or no editing", "ai_images_level": "None",
                               "ai_translation_level": "None", "ai_tool": "Qwen 2.5 via Ollama",
                               "territories": "worldwide", "royalty_plan": "70", "price_usd": 4.99},
        "confirmations": {k: True for k in ("rights_holder", "content_policy", "account_ready",
                                            "metadata_accurate")}})
    assert r.json()["compliance"]["ok"], [x for x in r.json()["compliance"]["checks"] if x["status"] == "fail"]
    step("publishing options set; upload compliance checks pass")
    return pid


def kdp(c, pid):
    return c.get(f"{API}/projects/{pid}/kdp").json()


def kdp_flow(c: httpx.Client, pid: str) -> None:
    c.post(f"{API}/projects/{pid}/kdp/connect")
    s = wait_until(lambda: (lambda d: d if (d.get("manual_action") or {}).get("type") == "auth" else None)(
        kdp(c, pid)), 60, what="auth prompt")
    assert s["state"] == "awaiting_auth"
    step("browser opened; waiting for the user to sign in (no credentials handled by BookPilot)")
    c.get(f"{MOCK}/test/approve-login")  # simulates the human completing sign-in
    s = wait_until(lambda: (lambda d: d if d["state"] == "ready_for_upload" else None)(kdp(c, pid)), 30,
                   what="authenticated")
    step("sign-in detected automatically")
    c.get(f"{MOCK}/test/details-fail-once")  # KDP loses the description once, with an inline error
    c.post(f"{API}/projects/{pid}/kdp/start")
    # Every details field (description typed with real keys, categories picked in KDP's picker) is
    # verified on the page, so BookPilot saves the details page itself: no stop.
    s = wait_until(lambda: (lambda d: d if (d.get("manual_action") or {}).get("type") == "preview" else None)(
        kdp(c, pid)), 200, what="uploads + preview prompt")
    assert s["kdp_document_id"] and s["state"] == "awaiting_preview"
    st = c.get(f"{MOCK}/test/state").json()
    det = st["books"][s["kdp_document_id"]]["details"]
    assert det["description"].strip() and "eleven years" in det["description"], det  # registered by KDP's editor
    assert set(det["categories"].split(" | ")) == {"Literature & Fiction > Literary Fiction",
                                                   "Self-Help > Personal Transformation",
                                                   "Health, Fitness & Dieting > Mental Health > Emotions"}, det["categories"]
    assert not st["published"]
    content = {f["field"]: f["status"] for f in s["steps"]["content"]["details"]["fields"]}
    for f in ("drm", "ai_disclosure", "ai_texts", "ai_images", "ai_translations", "ai_texts_tool"):
        assert content.get(f) == "verified", content
    assert "Also set" not in " ".join(s["manual_action"]["instructions"]), s["manual_action"]
    step("AI question answered Yes with all follow-ups and the tool name before the preview stop")
    acts = " ".join(a.get("message", "") for a in c.get(f"{API}/projects/{pid}/activity").json())
    assert "not a KDP category; chose the closest" in acts
    assert "re-filled description" in acts, "the rejected details page was not diagnosed and re-filled"
    step("KDP rejected the details page once ('Enter a description'): BookPilot read the error, re-filled the "
         "description and KDP accepted it")
    step(f"details filled, verified and saved without stopping: description typed (KDP counter), "
         f"categories picked: {det['categories']}")
    uploads = st["uploads"]
    assert {u["kind"] for u in uploads} == {"manuscript", "cover"}, uploads
    step(f"draft {s['kdp_document_id']} saved; real EPUB + JPEG uploaded and accepted: "
         f"{[(u['name'], u['bytes']) for u in uploads]}")

    r = c.post(f"{API}/projects/{pid}/kdp/publish", json={"confirm_text": "PUBLISH", "acknowledgements": {}})
    assert r.status_code == 409, r.text
    step("publish refused before preview/pricing are complete")

    c.post(f"{API}/projects/{pid}/kdp/approve-preview")
    s = wait_until(lambda: (lambda d: d if (d.get("manual_action") or {}).get("type") == "content_save" else None)(
        kdp(c, pid)), 60, what="content answers prompt")
    text = " ".join(s["manual_action"]["instructions"])
    assert s["manual_action"].get("approve", {}).get("confirmation") == "authorize_kdp_attestation", s["manual_action"]
    assert "Approve" in text, text
    assert "Digital Rights Management" not in text and "'Did you use AI" not in text, text  # both set automatically
    assert "AI follow-up" not in text, text  # texts/images/translations answered automatically
    assert not c.get(f"{MOCK}/test/state").json().get("content_answers"), "saved before the user's attestation"
    step("DRM + AI answered automatically; stopped for a one-click approval of KDP's attestation (not ticked yet)")
    # What the Approve button does: authorise, then continue.
    r = c.put(f"{API}/projects/{pid}/kdp/options", json={"confirmations": {"authorize_kdp_attestation": True}})
    assert r.status_code == 200, r.text
    c.post(f"{API}/projects/{pid}/kdp/manual-done", json={"action_type": "content_save"})
    s = wait_until(lambda: (lambda d: d if d["state"] == "awaiting_final_approval" else None)(kdp(c, pid)), 60,
                   what="pricing done")
    answers = c.get(f"{MOCK}/test/state").json()["content_answers"]
    assert answers == {"drm": "n", "ai": "y", "ai_text": "Entire work, with minimal or no editing", "ai_img": "None",
                       "ai_tr": "None", "ai_text_tool": "Qwen 2.5 via Ollama"}, answers  # exactly the options above
    assert not c.get(f"{MOCK}/test/state").json()["published"], "published before approval!"
    step("pricing filled; waiting for final approval — Publish NOT clicked")

    acks = {k: True for k in s["final_acknowledgements"]}
    r = c.post(f"{API}/projects/{pid}/kdp/publish", json={"confirm_text": "publish please", "acknowledgements": acks})
    assert r.status_code == 400
    r = c.post(f"{API}/projects/{pid}/kdp/publish", json={"confirm_text": "PUBLISH",
                                                          "acknowledgements": {**acks, "irreversible": False}})
    assert r.status_code == 400
    step("wrong phrase / missing acknowledgement rejected")
    r = c.post(f"{API}/projects/{pid}/kdp/publish", json={"confirm_text": "PUBLISH", "acknowledgements": acks})
    assert r.status_code == 200, r.text
    s = wait_until(lambda: (lambda d: d if d["state"] == "under_review" else None)(kdp(c, pid)), 90,
                   what="submission")
    pub = c.get(f"{MOCK}/test/state").json()["published"]
    assert len(pub) == 1 and pub[0]["price"] == "4.99" and pub[0]["royalty"] == "70_PERCENT", pub
    assert s["submitted_at"] and s["state"] == "under_review" and s["kdp_status_text"] == "In review", s
    step(f"submitted after explicit approval; bookshelf verified: {s['kdp_status_text']}")

    r = c.post(f"{API}/projects/{pid}/kdp/publish", json={"confirm_text": "PUBLISH", "acknowledgements": acks})
    assert r.status_code == 409
    step("second submission blocked")

    # Read-only page survey of the saved draft: records the category picker, changes nothing.
    before = c.get(f"{MOCK}/test/state").json()
    c.post(f"{API}/projects/{pid}/kdp/survey")
    wait_until(lambda: (lambda d: d if (d.get("manual_action") or {}).get("type") == "survey_done" else None)(
        kdp(c, pid)), 60, what="page survey")
    after = c.get(f"{MOCK}/test/state").json()
    assert after["published"] == before["published"] and after["uploads"] == before["uploads"], "survey changed KDP"
    import io, zipfile
    names = zipfile.ZipFile(io.BytesIO(c.get(f"{API}/projects/{pid}/kdp/page-maps.zip").content)).namelist()
    picker = [n for n in names if "survey_categories_picker" in n]
    assert picker and any("survey_content" in n for n in names), names
    c.post(f"{API}/projects/{pid}/kdp/manual-done", json={"action_type": "survey_done"})
    step(f"read-only page survey recorded {len(names)} page maps incl. the category picker; KDP unchanged")

    c.get(f"{MOCK}/test/make-live/{s['kdp_document_id']}")
    c.post(f"{API}/projects/{pid}/kdp/check-status")
    s = wait_until(lambda: (lambda d: d if d["state"] == "published" else None)(kdp(c, pid)), 60, what="live")
    assert s["asin"] == "B0TESTASIN"
    shots = [e for e in s["evidence"] if e.get("screenshot")]
    assert len(shots) >= 5
    wf = c.get(f"{API}/projects/{pid}/workflow").json()
    assert wf["completed_at"] and not wf["running"]
    assert all(st["status"] == "completed" for st in wf["stages"]), [(x["key"], x["status"]) for x in wf["stages"]]
    step(f"status check → Live, ASIN {s['asin']}; {len(shots)} screenshots recorded; timer stopped at "
         f"{wf['elapsed_seconds']}s with all 13 stages complete")


def duplicate_title_flow(c: httpx.Client, pdf: Path) -> None:
    pid = upload_and_prepare(c, pdf, "The Lantern Keeper's Almanac", allow_dup=True)
    comp = c.get(f"{API}/projects/{pid}/kdp/compliance").json()
    dup = next(x for x in comp["checks"] if x["id"] == "duplicate")
    assert dup["status"] == "warn", dup
    c.post(f"{API}/projects/{pid}/kdp/connect")
    wait_until(lambda: kdp(c, pid)["state"] == "ready_for_upload", 30, what="auth (cookie reused)")
    c.post(f"{API}/projects/{pid}/kdp/start")
    s = wait_until(lambda: (lambda d: d if (d.get("manual_action") or {}).get("type") == "duplicate_found" else None)(
        kdp(c, pid)), 60, what="duplicate detection")
    assert c.get(f"{MOCK}/test/state").json()["books"].__len__() == 1
    step("second project with the same title: duplicate found on Bookshelf, no new draft created")


if __name__ == "__main__":
    sys.exit(main())
