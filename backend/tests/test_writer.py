"""Writer mode: plan → approval → section-by-section writing (with resume) → manuscript."""
from __future__ import annotations

import threading

import pytest

import fake_writer_ollama as fake


class Ctx:
    def __init__(self, pid, stop_after=None):
        self.project_id = pid
        self.checkpoint = {}
        self.labels = []
        self.stop_after = stop_after

    def check(self):
        pass

    def progress(self, current, total, label=None, force=False):
        self.labels.append(label)
        if self.stop_after is not None and current >= self.stop_after:
            raise KeyboardInterrupt("simulated crash")

    def save_checkpoint(self, **kw):
        self.checkpoint.update(kw)

    def log(self, *a, **k):
        pass


@pytest.fixture
def writer_model(monkeypatch):
    srv = fake.serve()
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    from app.agents import llm
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "ollama_url", f"http://127.0.0.1:{srv.server_port}")
    llm._status_cache = None
    fake.CALLS.clear()
    fake.SETTINGS.update(delay=0.0, fail_after=None, bad_plan_first=False)
    yield fake
    srv.shutdown()
    llm._status_cache = None


@pytest.fixture
def source_project(sample_pdf, db_ready, fake_ctx):
    from app.agents import document_intelligence as di
    from app.database import session_scope
    from app.models import Project

    def make(pid):
        res = di.run_extraction(fake_ctx(), pid, sample_pdf)
        with session_scope() as db:
            db.add(Project(id=pid, name="src", original_filename="s.pdf", original_pdf_path=str(sample_pdf),
                           pdf_sha256=pid.ljust(64, "0"), pdf_size_bytes=1, page_count=7,
                           extraction_path=res["extraction_path"], analysis=res["analysis"]))
        return pid
    return make


def test_writer_plans_writes_resumes_and_assembles(writer_model, source_project, monkeypatch):
    from app import writing
    from app.database import session_scope
    from app.jobs import runner
    from app import services

    monkeypatch.setattr(runner, "submit", lambda *a, **k: "task")  # chain jobs are run explicitly below
    pid = source_project("writer01")
    writing.save_settings(pid, {"length": "short", "tone": "reflective", "audience": "busy parents",
                                "author": "Asha Rao"})
    writer_model.SETTINGS["bad_plan_first"] = True  # first plan is unusable → retried
    out = writing.job_plan_book(Ctx(pid), {})
    plan = writing.plan_of(pid)
    assert len(plan["chapters"]) == 8 and plan["title"].startswith("The Light")
    assert plan["benchmark"] and out["estimate"]["words"] == 12000 and out["estimate"]["minutes"] > 0
    assert not plan["approved"]

    with pytest.raises(Exception, match="Approve the book plan"):
        writing.job_write_book(Ctx(pid), {})
    writing.approve_plan(pid, {"title": "Light at the Road's End"})

    # Crash after 5 sections, then resume: written sections are not rewritten.
    with pytest.raises(KeyboardInterrupt):
        writing.job_write_book(Ctx(pid, stop_after=5), {})
    done_before = writing.progress(pid)["sections_done"]
    assert done_before == 5
    calls_before = sum(1 for c in writer_model.CALLS if c["stream"] and not c["json"])
    info = writing.job_write_book(Ctx(pid), {})
    stream_calls = sum(1 for c in writer_model.CALLS if c["stream"] and not c["json"]) - calls_before
    assert stream_calls == 24 - 5, stream_calls   # 8 chapters × 3 sections, 5 already written
    assert info["chapters"] == 8 and info["words"] > 8000

    with session_scope() as db:
        chs = services.chapters(db, pid)
        m = services.metadata(db, pid)
        s = services.submission(db, pid)
        assert len(chs) == 8 and all(c.detection == "written by local AI" for c in chs)
        assert "<h2>" in chs[0].content and "<p>" in chs[0].content
        assert m.title == "Light at the Road's End" and m.author_last == "Rao" and m.author_first == "Asha"
        assert s.publishing_options["ai_used"] is True  # AI disclosure defaults to Yes
    # Prompts carried grounding and continuity
    prompts = [c["user_head"] for c in writer_model.CALLS if c["stream"] and not c["json"] and not c["user_head"].startswith("Write two")]
    assert all(p.startswith("BOOK: Light at the Road") for p in prompts)


def test_writer_failure_keeps_progress(writer_model, source_project, monkeypatch):
    from app import writing
    from app.jobs import UserFacingError, runner

    monkeypatch.setattr(runner, "submit", lambda *a, **k: "task")
    pid = source_project("writer02")
    writing.save_settings(pid, {"length": "short"})
    writing.job_plan_book(Ctx(pid), {})
    writing.approve_plan(pid)
    writer_model.SETTINGS["fail_after"] = len(writer_model.CALLS) + 4
    with pytest.raises(UserFacingError, match="sections are saved; Retry continues"):
        writing.job_write_book(Ctx(pid), {})
    assert writing.progress(pid)["sections_done"] >= 3


def test_no_model_gives_clear_error(source_project, db_ready, monkeypatch):
    from app import writing
    from app.agents import llm
    from app.jobs import UserFacingError

    llm._status_cache = None
    pid = source_project("writer03")
    writing.save_settings(pid, {"length": "short"})
    with pytest.raises(UserFacingError, match="Ollama is not running"):
        writing.job_plan_book(Ctx(pid), {})
    llm._status_cache = None


def test_clean_prose_and_copy_check():
    from app.agents import writer as W

    out = W.clean_prose("## The Hook\n\nSure! Here is the section.\n\n**Bold start** of a paragraph.\n\n"
                        "Second paragraph.\n\nSecond paragraph.", "The Hook")
    assert out == ["Bold start of a paragraph.", "Second paragraph."]
    src = ["the keeper climbed one hundred and twelve steps every evening to light the lamp for the boats"]
    assert W.copied_passages("He wrote that the keeper climbed one hundred and twelve steps every evening to "
                             "light the lamp.", src)
    assert not W.copied_passages("Each evening the keeper made the long climb to tend the lamp.", src)
    assert W.fit_length(200, 75) == "long" and W.fit_length(2, 75) is None


def test_topic_mode_brief_pdf_plan_and_rules(writer_model, db_ready, fake_ctx, tmp_path, monkeypatch):
    """A single word is enough: it becomes a brief PDF (the input), and the model writes without a source."""
    import fitz

    from app import writing
    from app.agents import document_intelligence as di
    from app.agents import writer as W
    from app.database import session_scope
    from app.jobs import runner
    from app.models import Project

    monkeypatch.setattr(runner, "submit", lambda *a, **k: "task")
    data = writing.topic_brief_pdf("Courage", {"length": "short"})
    assert "Courage" in fitz.open(stream=data)[0].get_text()
    pdf = tmp_path / "topic.pdf"
    pdf.write_bytes(data)
    assert di.validate_pdf(pdf)["page_count"] == 1

    pid = "topic01"
    res = di.run_extraction(fake_ctx(), pid, pdf)
    with session_scope() as db:
        db.add(Project(id=pid, name="topic", original_filename="topic.pdf", original_pdf_path=str(pdf),
                       pdf_sha256="t" * 64, pdf_size_bytes=len(data), page_count=1,
                       extraction_path=res["extraction_path"], analysis=res["analysis"]))
    writing.save_settings(pid, {"length": "short", "source": "topic", "topic": "Courage", "author": "Asha Rao"})
    assert W.is_topic(writing.settings_of(pid))

    writing.job_plan_book(Ctx(pid), {})  # a one-page brief is enough (no 150-word source minimum)
    plan_call = [c for c in writer_model.CALLS if c["json"]][-1]
    assert "gave only a TOPIC" in plan_call["system"]
    writing.approve_plan(pid, {})
    writer_model.CALLS.clear()
    info = writing.job_write_book(Ctx(pid), {})
    assert info["chapters"] == 8
    sections = [c for c in writer_model.CALLS if c["stream"] and not c["json"]]
    assert sections and all("on a topic the author chose" in c["system"] and "SOURCE NOTES" not in c["user_head"]
                         for c in sections)
    report = writing.state(pid)["report"]
    assert report["source"] == "topic"


def test_book_description_from_plan(writer_model):
    """Written books get a real sales description from the plan (not the first page of chapter 1)."""
    from app.agents import writer as W

    plan = {"title": "Courage", "premise": "Courage is built in small acts.",
            "chapters": [{"title": "The First Step", "goal": "Show where fear starts."},
                         {"title": "Carry It", "goal": "Make courage a habit."}]}
    html, src = W.blurb(plan, ["The First Step: fear is a signal."], {"audience": "young adults"},
                        "qwen2.5:1.5b-instruct")
    assert src == "local AI" and html.startswith("<p>") and 70 <= len(html.split()) <= 320
    call = [c for c in writer_model.CALLS if c["stream"] and not c["json"]][-1]
    assert "Amazon product description" in call["system"] and "TITLE: Courage" in call["user_head"]
    fb = W.blurb_fallback(plan, {"audience": "young adults"})
    assert "Courage is built in small acts." in fb and "Written for young adults" in fb and "Carry It" in fb


def test_author_is_remembered_from_the_last_book(db_ready):
    import uuid
    from app import services
    from app.database import session_scope
    from app.models import Project
    a, b = uuid.uuid4().hex, uuid.uuid4().hex
    with session_scope() as db:
        for pid in (a, b):
            db.add(Project(id=pid, name=pid, original_filename="x.pdf", original_pdf_path="/nonexistent.pdf",
                           pdf_sha256=pid.ljust(64, "0"), pdf_size_bytes=1, page_count=1))
        db.flush()
        m = services.metadata(db, a)
        m.author_first, m.author_last = "Bharat", "Kumar"
    with session_scope() as db:
        m2 = services.metadata(db, b)  # a PDF's own author must not be overwritten by the last book's
        assert (m2.author_first, m2.author_last) == ("", "")
        services.fill_author_if_missing(db, m2)  # only a book with no author of its own gets the last one
        assert m2.author_last == "Kumar"


def test_plan_falls_back_to_small_steps(monkeypatch):
    from app.agents import llm
    from app.agents import writer as W
    answers = iter([None,  # the whole plan fails (e.g. a slow or small model)
                    {"title": "Courage", "subtitle": "Small brave steps", "premise": "A short book.",
                     "chapters": [{"title": t, "goal": "A goal."} for t in
                                  ("First Light", "The Weight", "Old Roots", "Turning", "Daily Steps", "Others", "Falling", "Carry On")]}]
                   + [{"sections": [{"heading": f"Idea {i}{k}", "point": f"Point {i}{k}."} for k in "abc"]} for i in range(9)])
    monkeypatch.setattr(llm, "chat_json", lambda *a, **k: next(answers))
    settings = {"length": "short", "tone": "reflective", "source": "topic", "topic": "courage"}
    plan, stats = W.make_plan(["courage"], settings, "m")
    assert stats["method"] == "steps" and plan["title"] == "Courage" and len(plan["chapters"]) >= 8
    assert all(len(c["sections"]) >= 3 for c in plan["chapters"])


def test_repair_cut_off_json():
    from app.agents.llm import repair_json
    assert repair_json('{"a": [{"b": 1}, {"b": 2}], "c": "unfinish') == {"a": [{"b": 1}, {"b": 2}]}


def test_stop_timer_is_recorded_as_stopped_not_submitted(db_ready):
    import uuid
    from app.database import session_scope
    from app.models import Project
    from app.routers.workflow import stop_timer
    from app import workflow
    pid = uuid.uuid4().hex
    with session_scope() as db:
        db.add(Project(id=pid, name=pid, original_filename="x.pdf", original_pdf_path="/nonexistent.pdf",
                       pdf_sha256=pid.ljust(64, "0"), pdf_size_bytes=1, page_count=1))
    with session_scope() as db:
        st = stop_timer(pid, db)
        assert st["running"] is False and st["stopped_reason"] == "Stopped by you"
        first = st["elapsed_seconds"]
    with session_scope() as db:
        again = workflow.status(db, db.get(Project, pid))
        assert again["elapsed_seconds"] == first and again["stopped_reason"]
        assert db.get(Project, pid).status != "submitted"
