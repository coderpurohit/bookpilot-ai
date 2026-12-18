"""Recovery, checkpoints, compliance rules and the local-AI guard rails."""
from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from app.agents import document_intelligence as di


def test_extraction_resumes_from_checkpoint(sample_pdf, db_ready, fake_ctx):
    pid = "resumetest01"
    crashing = fake_ctx(stop_after=3)
    with pytest.raises(KeyboardInterrupt):
        di.run_extraction(crashing, pid, sample_pdf)
    assert crashing.checkpoint["next_page"] == 3
    from app.storage import sub

    pages_dir = sub(pid, "extracted") / "pages"
    done = sorted(p.name for p in pages_dir.glob("*.json"))
    assert len(done) == 3
    mtimes = {p.name: p.stat().st_mtime for p in pages_dir.glob("*.json")}
    resumed = fake_ctx(checkpoint=crashing.checkpoint)
    res = di.run_extraction(resumed, pid, sample_pdf)
    assert any("Resuming extraction at page 4" in m for _, m in resumed.logs)
    assert res["analysis"]["page_count"] == 7
    for name, mt in mtimes.items():  # already-processed pages were not redone
        assert (pages_dir / name).stat().st_mtime == mt


def test_rerun_recovers_pages_after_ocr_is_installed(sample_pdf, db_ready, fake_ctx, monkeypatch):
    """A PDF read while Tesseract was missing gets its scanned page back on re-run."""
    pid = "ocrlater01"
    real_status = di.tesseract_status
    monkeypatch.setattr(di, "tesseract_status", lambda: {"available": False, "error": "not installed"})
    first = di.run_extraction(fake_ctx(), pid, sample_pdf)["analysis"]
    assert first["missing_content_pages"] and not first["ocr_pages"]

    monkeypatch.setattr(di, "tesseract_status", real_status)
    if not real_status()["available"]:
        pytest.skip("Tesseract is not installed here")
    # Neither a plain run (resume/retry) nor a user re-run may reuse the OCR-less page.
    second = di.run_extraction(fake_ctx(), pid, sample_pdf)["analysis"]
    assert not second["missing_content_pages"] and second["ocr_pages"]
    assert second["word_count"] > first["word_count"]
    third = di.run_extraction(fake_ctx(), pid, sample_pdf, fresh=True)["analysis"]
    assert third["ocr_pages"] == second["ocr_pages"]


def test_job_runner_marks_interrupted_and_resumes(db_ready):
    from app.database import session_scope
    from app.jobs import runner
    from app.models import Project, WorkflowTask

    with session_scope() as db:
        p = Project(name="r", original_filename="r.pdf", original_pdf_path="/nonexistent.pdf", pdf_sha256="x" * 64,
                    pdf_size_bytes=1)
        db.add(p)
        db.flush()
        t = WorkflowTask(project_id=p.id, stage="analysis", job_type="analyze_pdf", name="x", status="running",
                         checkpoint={"next_page": 5})
        db.add(t)
        db.flush()
        tid = t.id
    assert runner.recover_after_restart() >= 1
    with session_scope() as db:
        t = db.get(WorkflowTask, tid)
        assert t.status == "interrupted" and t.checkpoint == {"next_page": 5}


def test_week_start_is_sunday_utc():
    from app.kdp.rules import week_start

    ws = week_start(datetime(2026, 12, 17, 15, 0, tzinfo=timezone.utc))  # Thursday
    assert ws == datetime(2026, 12, 13, tzinfo=timezone.utc) and ws.weekday() == 6
    assert week_start(datetime(2026, 12, 13, 0, 5, tzinfo=timezone.utc)) == datetime(2026, 12, 13, tzinfo=timezone.utc)


def test_price_rules():
    from app.kdp.rules import estimate_royalty, load_rules, min_price_35

    rules = load_rules()
    assert min_price_35(rules, 2 * 1024 * 1024) == 0.99
    assert min_price_35(rules, 5 * 1024 * 1024) == 1.99
    assert min_price_35(rules, 12 * 1024 * 1024) == 2.99
    assert rules["pricing_usd"]["royalty_70"]["max"] == 12.99
    assert estimate_royalty(rules, 4.99, "70", 1024 * 1024) == round((4.99 - 0.15) * 0.7, 2)


def test_rules_override(db_ready):
    from app.database import session_scope
    from app.kdp.rules import OVERRIDE_KEY, load_rules
    from app.models import AppSetting

    with session_scope() as db:
        db.merge(AppSetting(key=OVERRIDE_KEY, value={"weekly_title_limits": {"ebook": {"submit": 5}}}))
    r = load_rules()
    assert r["weekly_title_limits"]["ebook"] == {"create": 2, "submit": 5} and r["_overridden"]
    with session_scope() as db:
        db.delete(db.get(AppSetting, OVERRIDE_KEY))


class _FakeOllama(BaseHTTPRequestHandler):
    reply: dict = {}

    def log_message(self, *a):
        pass

    def do_GET(self):
        body = json.dumps({"models": [{"name": "qwen2.5:3b-instruct"}]}).encode()
        self.send_response(200)
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        body = json.dumps({"message": {"content": json.dumps(_FakeOllama.reply)}}).encode()
        self.send_response(200)
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def fake_ollama(monkeypatch):
    srv = HTTPServer(("127.0.0.1", 0), _FakeOllama)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    from app.agents import llm
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "ollama_url", f"http://127.0.0.1:{srv.server_port}")
    llm._status_cache = None
    yield _FakeOllama
    srv.shutdown()
    llm._status_cache = None


def test_ai_suggestions_reject_hallucinations(fake_ollama):
    from app.agents import structuring

    fake_ollama.reply = {"suggestions": [
        {"paragraph": 0, "original": "teh", "replacement": "the", "reason": "typo"},
        {"paragraph": 0, "original": "words that do not exist", "replacement": "x", "reason": "invented"},
        {"paragraph": 0, "original": "lighthouse", "replacement": "a much longer rewritten sentence that changes "
                                                                 "the meaning entirely", "reason": "rewrite"},
        {"paragraph": 7, "original": "teh", "replacement": "the", "reason": "bad index"},
    ]}
    out, info = structuring.ai_suggestions(["She climbed teh lighthouse stairs."])
    assert [s["original"] for s in out] == ["teh"]
    assert info["rejected_unverifiable"] == 3


def test_ai_heading_labels_cannot_drop_chapter_patterns(fake_ollama):
    from app.agents import structuring

    def el(page, text, size, bold=True):
        return {"type": "text", "page": page, "text": text, "html": text, "size": size, "bold": bold,
                "line_count": 1, "x0": 72, "y0": 100, "x1": 300, "y1": 120, "source": "text"}

    body = "Body text " * 30
    ex = {"body_font_size": 11, "outline": [], "pages": [
        {"index": i, "height": 792, "elements": [el(i, f"Chapter {i + 1}", 20), el(i, body, 11, False)]}
        for i in range(3)]}
    fake_ollama.reply = {"labels": [{"id": 0, "label": "none"}, {"id": 1, "label": "section"},
                                    {"id": 2, "label": "chapter"}, {"id": 99, "label": "chapter"}]}
    res = structuring.structure(ex, use_ai=True)
    assert res["info"]["ai"]["used"]
    assert [c["title"] for c in res["chapters"]] == ["Chapter 1", "Chapter 2", "Chapter 3"]


def test_metadata_ai_output_is_clamped(fake_ollama):
    from app.agents import metadata

    fake_ollama.reply = {"title": "Light", "subtitle": "", "description": "d" * 5000,
                         "keywords": [f"k{i}" for i in range(12)] + ["x" * 80], "categories": ["A", "B", "C", "D"],
                         "target_audience": "adults", "reasoning": "r"}
    s, source = metadata.suggest({"chapters": [{"title": "c", "text": "t"}], "language": "en"})
    assert source.startswith("ollama:")
    assert len(s["description"]) <= 4000 and len(s["keywords"]) == 7 and len(s["categories"]) == 3
