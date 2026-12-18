"""Agent tests on a real generated PDF (no mocks of the processing itself)."""
from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pymupdf
import pytest

from app.agents import cover, document_intelligence as di, ebook, metadata, qa, structuring
from app.agents.xhtml import sanitize_fragment, word_count


@pytest.fixture(scope="module")
def extraction(sample_pdf, db_ready, fake_ctx):
    res = di.run_extraction(fake_ctx(), "agenttest01", sample_pdf)
    return res["analysis"], json.loads(Path(res["extraction_path"]).read_text())


def test_validate_rejects_non_pdf(tmp_path):
    p = tmp_path / "x.pdf"
    p.write_bytes(b"hello world")
    with pytest.raises(di.PdfValidationError):
        di.validate_pdf(p)


def test_validate_rejects_corrupt_pdf(tmp_path):
    p = tmp_path / "bad.pdf"
    p.write_bytes(b"%PDF-1.7\n" + b"\x00garbage" * 50)
    with pytest.raises(di.PdfValidationError):
        di.validate_pdf(p)


def test_validate_rejects_encrypted_pdf(tmp_path):
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "secret")
    p = tmp_path / "enc.pdf"
    doc.save(p, encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="o", user_pw="u")
    with pytest.raises(di.PdfValidationError, match="password"):
        di.validate_pdf(p)


def test_analysis_report(extraction):
    a, _ = extraction
    assert a["page_count"] == 7
    assert a["scanned_pages"] == 1 and a["ocr_pages"] == [6]
    assert a["ocr_mean_confidence"] > 80
    assert a["image_count"] == 1 and a["table_count"] == 1
    assert a["language"] == "en"
    assert a["running_heads_removed"], "running header should be detected"
    assert not a["missing_content_pages"]


def test_ocr_text_recovered(extraction):
    _, ex = extraction
    ocr_text = " ".join(e["text"] for e in ex["pages"][5]["elements"] if e["type"] == "text")
    assert "final night she wrote the last entry" in ocr_text


def test_structuring(extraction):
    _, ex = extraction
    res = structuring.structure(ex, use_ai=False)
    titles = [c["title"] for c in res["chapters"] if c["include"]]
    assert titles == ["Chapter 1: The Harbour at Dawn", "Chapter 2: Tides and Tables",
                      "Chapter 3: The Engineer's Visit", "Chapter 4: The Last Entry", "Epilogue"]
    front = res["chapters"][0]
    assert front["kind"] == "front" and not front["include"]
    ch3 = res["chapters"][3]["content"]
    assert "<h2>" in ch3 and "<em>doubt</em>" in ch3 and "<img" in ch3
    assert "<table>" in res["chapters"][2]["content"]
    # running header text must not leak into chapter bodies
    assert all("Almanac" not in c["content"] for c in res["chapters"][1:])


def test_structuring_merges_split_paragraphs():
    def el(page, text):
        return {"type": "text", "page": page, "text": text, "html": text, "size": 11, "bold": False,
                "line_count": 3, "x0": 72, "y0": 100, "x1": 500, "y1": 140, "source": "text"}

    ex = {"body_font_size": 11, "outline": [], "pages": [
        {"index": 0, "height": 792, "elements": [el(0, "The keeper walked slowly toward the")]},
        {"index": 1, "height": 792, "elements": [el(1, "stairs and did not look back.")]},
    ]}
    res = structuring.structure(ex, use_ai=False)
    assert res["info"]["fixes"]["page_break_paragraphs_merged"] == 1
    assert "toward the stairs and did not look back." in res["chapters"][0]["content"]


def test_sanitizer_removes_unsafe_markup():
    out = sanitize_fragment('<div>Hello <b>bold</b><script>alert(1)</script></div><p onclick="x()">Para</p>'
                            '<img src="http://localhost:8000/api/projects/x/images/img_1.png" onerror="y">'
                            '<a href="javascript:alert(1)">bad</a>')
    assert "script" not in out and "onclick" not in out and "onerror" not in out and "javascript" not in out
    assert "<strong>bold</strong>" in out
    assert 'src="images/img_1.png"' in out


def test_rule_suggestions_anchor_context():
    s = structuring.rule_suggestions(["She said that that was the the end. and i left."])
    reasons = {x["reason"] for x in s}
    assert "Repeated word" in reasons and "Lowercase pronoun 'i'" in reasons
    for x in s:
        assert x["original"] in "She said that that was the the end. and i left."


def test_metadata_rules_and_validation():
    ctx = {"project_name": "my_book", "pdf_metadata": {"title": "Sea Lights", "author": "Ada Writer"},
           "language": "en", "chapters": [{"title": "One", "text": "The lighthouse keeper watched the sea. " * 40}]}
    s, source = metadata.suggest(ctx, use_ai=False)
    assert source == "rules" and s["title"] == "Sea Lights" and len(s["keywords"]) <= 7
    issues = metadata.validate({"title": "Free Bestseller", "keywords": ["x" * 60] + ["k"] * 7,
                                "description": "", "language": "en"})
    msgs = " ".join(i["message"] for i in issues)
    assert "prohibit" in msgs and "at most 7" in msgs and "Description is required" in msgs
    assert "author" in msgs.lower()


@pytest.mark.parametrize("style", list(cover.STYLES))
def test_cover_styles_render_to_kdp_spec(style, tmp_path):
    ops = cover.layout({"style": style, "title": "A Very Long Title That Must Wrap Across Several Lines",
                        "subtitle": "With a subtitle", "author": "Jane Q. Author"})
    img = cover.render_png(ops)
    p = tmp_path / "c.jpg"
    p.write_bytes(cover.to_jpeg_bytes(img))
    v = cover.validate_cover_image(p)
    assert v["ok"] and (v["width"], v["height"]) == (1600, 2560) and v["format"] == "JPEG"
    assert "<svg" in cover.render_svg(ops)
    # text must stay inside the canvas
    for op in ops.ops:
        if op[0] == "text":
            t = op[1]
            assert t.y + t.height() < cover.H


def test_cover_upload_validation(tmp_path):
    from PIL import Image

    small = tmp_path / "small.png"
    Image.new("RGBA", (400, 600), (10, 20, 30, 255)).save(small)
    v = cover.normalize_upload(small, tmp_path / "out.jpg")
    assert not v["ok"] and any("Too small" in i["message"] for i in v["issues"])


def test_epub_build_and_qa(extraction, tmp_path):
    _, ex = extraction
    chs = structuring.structure(ex, use_ai=False)["chapters"]
    for i, c in enumerate(chs):
        c["position"], c["id"] = i, str(i)
    cov = tmp_path / "cover.jpg"
    cov.write_bytes(cover.to_jpeg_bytes(cover.render_png(cover.layout({"style": "ivory", "title": "T"}))))
    out = tmp_path / "book.epub"
    meta = {"title": "The Lantern Keeper", "author_first": "Test", "author_last": "Author", "language": "en",
            "description": "<p>desc</p>", "keywords": ["sea"]}
    from app.storage import sub

    info = ebook.build_epub(out_path=out, project_id="agenttest01", chapters=chs, meta=meta, cover_path=cov,
                            images_dir=sub("agenttest01", "images"), log=[])
    assert info["chapter_count"] == 5 and not info["missing_images"]
    z = zipfile.ZipFile(out)
    assert z.namelist()[0] == "mimetype"
    res = qa.validate(out, expected_chapters=chs, meta=meta, analysis=None, qa_dir=tmp_path / "qa")
    if not res["epubcheck"]["available"]:
        pytest.skip("EPUBCheck not installed")
    assert res["passed"], res["issues"]
    assert res["stats"]["chapters_in_epub"] == 5


def test_qa_detects_broken_epub(extraction, tmp_path):
    _, ex = extraction
    chs = structuring.structure(ex, use_ai=False)["chapters"]
    for i, c in enumerate(chs):
        c["position"], c["id"] = i, str(i)
    chs[1]["content"] += '<p><a href="#missing-anchor">x</a></p><figure><img src="images/nope.png" alt=""/></figure>'
    out = tmp_path / "broken.epub"
    from app.storage import sub

    ebook.build_epub(out_path=out, project_id="agenttest01", chapters=chs, meta={"title": "T", "language": "en"},
                     cover_path=None, images_dir=sub("agenttest01", "images"), log=[])
    res = qa.validate(out, expected_chapters=chs + [{"include": True, "word_count": 10}], meta={"title": "T"},
                      analysis={"missing_content_pages": [{"page": 9, "reason": "OCR failed"}],
                                "low_confidence_pages": []}, qa_dir=tmp_path / "qa")
    codes = {i["code"] for i in res["issues"]}
    assert {"ANCHOR-BROKEN", "IMG-MISSING", "CHAPTER-COUNT", "PDF-PAGE-MISSING", "COVER-MISSING"} <= codes
    assert not res["passed"]


def test_description_always_complete_and_honest():
    from app.agents import metadata as m

    chs = [{"title": "Front Matter", "text": "Copyright notice."},
           {"title": "The Lamp", "text": "The keeper climbed the stairs every night at dusk. He trimmed the wick."},
           {"title": "The Storm", "text": "When the storm came the bell rang for three days and nights."},
           {"title": "Morning", "text": "In the morning the sea was flat and silver as a spoon."}]
    d = m.complete_description("<p>A short tale.</p>", title="The Light", chapters=chs, audience="young adults")
    words = m.description_words(d)
    assert words >= m.MIN_DESCRIPTION_WORDS, (words, d)
    assert "The keeper climbed the stairs every night at dusk." in d  # quoted from the book, not invented
    assert "Front Matter" not in d and "young adults" in d
    assert not any(w in d.lower() for w in ("bestseller", "award", "review"))
    long = "<p>" + "word " * 200 + "</p>"
    assert m.complete_description(long, title="T", chapters=chs) == long  # a full description is left alone


def test_short_description_warning_names_word_count():
    from app.agents import metadata as m

    issues = m.validate({"title": "T", "author_last": "X", "description": "<p>" + "w " * 60 + "</p>"})
    warn = [i for i in issues if i["field"] == "description"]
    assert warn and warn[0]["severity"] == "warning" and "60 words" in warn[0]["message"]
