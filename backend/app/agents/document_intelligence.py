"""Agent 1 — Document Intelligence.

Extracts text (with font size / bold / italic), images and tables from a PDF,
detects scanned or unreadable pages and OCRs only those, removes running
headers/footers and page numbers, and produces an analysis report.

Output: ``extracted/extraction.json`` plus one JSON file per page under
``extracted/pages/`` (these per-page files are the resume checkpoint).
The original PDF is never modified.
"""
from __future__ import annotations

import hashlib
import html
import io
import logging
import re
import statistics
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import pymupdf

from ..config import get_settings
from ..storage import read_json, sub, write_json_atomic

log = logging.getLogger("bookpilot.agents.doc")

EXTRACTION_VERSION = 3
MIN_TEXT_CHARS = 25          # fewer characters than this → page has no usable text layer
SCAN_IMAGE_COVERAGE = 0.40   # image covers ≥40% of the page → likely a scan
GARBLED_THRESHOLD = 0.25     # ≥25% junk characters → text layer is unreadable
LOW_OCR_CONFIDENCE = 60.0
MARGIN_FRACTION = 0.08       # top/bottom 8% of a page = header/footer zone

_PAGE_NUM_RE = re.compile(
    r"^\s*(?:page\s+)?(?:\d{1,4}|[ivxlcdm]{1,7})(?:\s*(?:of|/)\s*\d{1,4})?\s*$", re.IGNORECASE
)
_JUNK_CHARS = re.compile(r"[�-\x00-\x08\x0b\x0c\x0e-\x1f]")

STOPWORDS = {
    "en": {"the", "and", "of", "to", "in", "is", "that", "it", "was", "for", "with", "as", "his", "her", "on", "be"},
    "es": {"el", "la", "de", "que", "y", "en", "los", "se", "del", "las", "por", "un", "para", "con", "una", "es"},
    "fr": {"le", "la", "de", "et", "les", "des", "est", "un", "une", "du", "que", "dans", "qui", "pour", "pas", "en"},
    "de": {"der", "die", "und", "in", "den", "von", "zu", "das", "mit", "sich", "des", "auf", "für", "ist", "im", "nicht"},
    "it": {"il", "di", "che", "e", "la", "per", "un", "in", "non", "una", "del", "sono", "le", "con", "si", "della"},
    "pt": {"de", "que", "e", "o", "a", "do", "da", "em", "um", "para", "com", "não", "uma", "os", "no", "se"},
    "nl": {"de", "en", "het", "van", "een", "in", "is", "dat", "op", "te", "zijn", "met", "voor", "niet", "aan", "er"},
}


class PdfValidationError(Exception):
    pass


# --------------------------------------------------------------------------- validation
def validate_pdf(path: Path) -> dict[str, Any]:
    """Open the PDF and check it is a usable, unencrypted document."""
    with open(path, "rb") as f:
        head = f.read(1024)
    if b"%PDF-" not in head:
        raise PdfValidationError("This file is not a PDF (missing %PDF header).")
    try:
        doc = pymupdf.open(path)
    except Exception as e:  # noqa: BLE001
        raise PdfValidationError(f"The PDF could not be opened; it appears to be corrupted ({e}).") from e
    try:
        if doc.needs_pass:
            raise PdfValidationError(
                "The PDF is password-protected. Remove the password (you must own the rights) and upload again."
            )
        if doc.page_count == 0:
            raise PdfValidationError("The PDF contains no pages.")
        unreadable = []
        for i in range(doc.page_count):
            try:
                doc.load_page(i)
            except Exception:  # noqa: BLE001
                unreadable.append(i + 1)
        if unreadable and len(unreadable) == doc.page_count:
            raise PdfValidationError("None of the PDF's pages could be read; the file is corrupted.")
        meta = {k: v for k, v in (doc.metadata or {}).items() if v}
        return {
            "page_count": doc.page_count,
            "repaired": bool(getattr(doc, "is_repaired", False)),
            "unreadable_pages": unreadable,
            "pdf_metadata": meta,
            "pdf_version": head[head.find(b"%PDF-") + 5 : head.find(b"%PDF-") + 8].decode("latin-1", "ignore"),
            "has_outline": bool(doc.get_toc()),
            "permissions": doc.permissions,
        }
    finally:
        doc.close()


# --------------------------------------------------------------------------- helpers
def _junk_ratio(text: str) -> float:
    s = text.strip()
    if not s:
        return 0.0
    return len(_JUNK_CHARS.findall(s)) / len(s)


def _span_html(span: dict) -> str:
    text = html.escape(span["text"], quote=False)
    if not text.strip():
        return text
    flags = span.get("flags", 0)
    font = (span.get("font") or "").lower()
    bold = bool(flags & 16) or "bold" in font or "black" in font or "heavy" in font
    italic = bool(flags & 2) or "italic" in font or "oblique" in font
    lead = text[: len(text) - len(text.lstrip())]
    trail = text[len(text.rstrip()) :]
    core = text.strip()
    if italic:
        core = f"<em>{core}</em>"
    if bold:
        core = f"<strong>{core}</strong>"
    return lead + core + trail


def _is_bold(span: dict) -> bool:
    font = (span.get("font") or "").lower()
    return bool(span.get("flags", 0) & 16) or any(w in font for w in ("bold", "black", "heavy", "semibold"))


def _join_lines(parts: list[tuple[str, str]]) -> tuple[str, str]:
    """Join (plain, html) line pieces, de-hyphenating soft line-end hyphens."""
    plain, rich = "", ""
    for p, h in parts:
        p_stripped = p.strip()
        if not p_stripped:
            continue
        if not plain:
            plain, rich = p_stripped, h.strip()
            continue
        if plain.endswith("-") and p_stripped[:1].islower() and not plain.endswith(" -"):
            plain = plain[:-1] + p_stripped
            rich = re.sub(r"-(\s*(?:</[a-z]+>)*)\s*$", r"\1", rich) + h.strip()
        else:
            plain += " " + p_stripped
            rich += " " + h.strip()
    return re.sub(r"\s+", " ", plain), re.sub(r"\s+", " ", rich)


def _make_element(page_index: int, lines: list[dict], source: str) -> dict | None:
    pieces = [(ln["text"], ln["html"]) for ln in lines]
    plain, rich = _join_lines(pieces)
    if not plain.strip():
        return None
    chars = sum(len(ln["text"]) for ln in lines) or 1
    size = sum(ln["size"] * len(ln["text"]) for ln in lines) / chars
    bold_chars = sum(len(ln["text"]) for ln in lines if ln["bold"])
    return {
        "type": "text",
        "page": page_index,
        "text": plain,
        "html": rich,
        "size": round(size, 2),
        "bold": bold_chars / chars > 0.6,
        "line_count": len(lines),
        "x0": round(min(ln["bbox"][0] for ln in lines), 1),
        "y0": round(min(ln["bbox"][1] for ln in lines), 1),
        "x1": round(max(ln["bbox"][2] for ln in lines), 1),
        "y1": round(max(ln["bbox"][3] for ln in lines), 1),
        "centered": False,
        "source": source,
    }


def _inside(b: tuple, area: tuple, tol: float = 2.0) -> bool:
    cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
    return area[0] - tol <= cx <= area[2] + tol and area[1] - tol <= cy <= area[3] + tol


# --------------------------------------------------------------------------- text layer
def _text_elements(page: pymupdf.Page, page_index: int, exclude: list[tuple]) -> list[dict]:
    flags = pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES | pymupdf.TEXT_DEHYPHENATE
    data = page.get_text("dict", flags=flags, sort=True)
    elements: list[dict] = []
    width = page.rect.width
    for block in data.get("blocks", []):
        if block.get("type") != 0:
            continue
        if any(_inside(block["bbox"], ex) for ex in exclude):
            continue
        lines: list[dict] = []
        for line in block.get("lines", []):
            spans = [s for s in line.get("spans", []) if s.get("text")]
            if not spans:
                continue
            text = "".join(s["text"] for s in spans)
            if not text.strip():
                continue
            chars = sum(len(s["text"].strip()) for s in spans) or 1
            lines.append(
                {
                    "text": text,
                    "html": "".join(_span_html(s) for s in spans),
                    "size": sum(s["size"] * len(s["text"].strip()) for s in spans) / chars,
                    "bold": sum(len(s["text"].strip()) for s in spans if _is_bold(s)) / chars > 0.6,
                    "bbox": line["bbox"],
                }
            )
        # Split a block where font size or weight changes (heading glued to body text).
        group: list[dict] = []
        for ln in lines:
            if group and (abs(ln["size"] - group[-1]["size"]) > 1.0 or ln["bold"] != group[-1]["bold"]):
                el = _make_element(page_index, group, "text")
                if el:
                    elements.append(el)
                group = []
            group.append(ln)
        if group:
            el = _make_element(page_index, group, "text")
            if el:
                elements.append(el)
    for el in elements:
        mid = (el["x0"] + el["x1"]) / 2
        el["centered"] = abs(mid - width / 2) < width * 0.06 and (el["x1"] - el["x0"]) < width * 0.7
    return elements


# --------------------------------------------------------------------------- OCR
def _tesseract_cmd() -> str:
    """The Tesseract executable, looked up again if it was missing at startup.

    Installing Tesseract while BookPilot runs (e.g. with winget) does not change
    the PATH of the running server, so a bare "tesseract" that cannot be found is
    re-resolved against PATH and the standard install folders on every call.
    """
    import shutil

    from ..config import _default_tesseract

    s = get_settings()
    cmd = s.tesseract_cmd
    if cmd == "tesseract" and not shutil.which(cmd):
        found = _default_tesseract()
        if found != "tesseract":
            s.tesseract_cmd = cmd = found
    return cmd


def tesseract_status() -> dict[str, Any]:
    import pytesseract

    cmd = _tesseract_cmd()
    pytesseract.pytesseract.tesseract_cmd = cmd
    try:
        version = str(pytesseract.get_tesseract_version())
        langs = pytesseract.get_languages(config="")
        return {"available": True, "version": version, "languages": langs, "path": cmd}
    except Exception as e:  # noqa: BLE001
        return {"available": False, "error": str(e), "path": cmd}


def _ocr_page(page: pymupdf.Page, page_index: int) -> tuple[list[dict], float, int]:
    """OCR a page. Returns (elements, mean word confidence, word count)."""
    import pytesseract
    from PIL import Image

    s = get_settings()
    pytesseract.pytesseract.tesseract_cmd = _tesseract_cmd()
    dpi = s.ocr_dpi
    pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY)
    img = Image.open(io.BytesIO(pix.tobytes("png")))
    data = pytesseract.image_to_data(
        img, lang=s.ocr_languages, output_type=pytesseract.Output.DICT, timeout=s.ocr_page_timeout_s
    )
    scale = 72.0 / dpi
    paras: dict[tuple, dict[int, list[int]]] = defaultdict(lambda: defaultdict(list))
    confs: list[float] = []
    for i, word in enumerate(data["text"]):
        if not word or not word.strip():
            continue
        conf = float(data["conf"][i])
        if conf >= 0:
            confs.append(conf)
        paras[(data["block_num"][i], data["par_num"][i])][data["line_num"][i]].append(i)
    elements: list[dict] = []
    for _, line_map in sorted(paras.items()):
        lines = []
        for _, idxs in sorted(line_map.items()):
            words = [data["text"][i] for i in idxs]
            x0 = min(data["left"][i] for i in idxs) * scale
            y0 = min(data["top"][i] for i in idxs) * scale
            x1 = max(data["left"][i] + data["width"][i] for i in idxs) * scale
            y1 = max(data["top"][i] + data["height"][i] for i in idxs) * scale
            heights = sorted(data["height"][i] for i in idxs)
            # cap-height of the median word ≈ 0.7 × font size
            size = heights[len(heights) // 2] * scale / 0.7
            text = " ".join(words)
            lines.append({"text": text, "html": html.escape(text, quote=False), "size": size, "bold": False,
                          "bbox": (x0, y0, x1, y1)})
        el = _make_element(page_index, lines, "ocr")
        if el:
            elements.append(el)
    width = page.rect.width
    for el in elements:
        mid = (el["x0"] + el["x1"]) / 2
        el["centered"] = abs(mid - width / 2) < width * 0.06 and (el["x1"] - el["x0"]) < width * 0.7
    mean_conf = round(statistics.fmean(confs), 1) if confs else 0.0
    return elements, mean_conf, len(confs)


# --------------------------------------------------------------------------- images & tables
def _extract_images(doc: pymupdf.Document, page: pymupdf.Page, page_index: int, out_dir: Path,
                    skip_full_page: bool) -> list[dict]:
    results = []
    page_area = page.rect.width * page.rect.height
    seen = set()
    for info in page.get_image_info(xrefs=True):
        xref = info.get("xref")
        if not xref or xref in seen:
            continue
        seen.add(xref)
        bbox = info["bbox"]
        w_pt, h_pt = bbox[2] - bbox[0], bbox[3] - bbox[1]
        if w_pt * h_pt < 0.01 * page_area or w_pt < 30 or h_pt < 30:
            continue  # tiny decoration / bullet
        if skip_full_page and w_pt * h_pt > 0.6 * page_area:
            continue  # the scan itself — its content comes from OCR
        try:
            raw = doc.extract_image(xref)
        except Exception:  # noqa: BLE001
            continue
        if not raw or raw.get("width", 0) < 64 or raw.get("height", 0) < 64:
            continue
        ext = (raw.get("ext") or "").lower()
        data = raw["image"]
        needs_convert = ext not in ("jpeg", "jpg", "png") or raw.get("colorspace", 3) == 4 or raw.get("smask")
        if needs_convert:
            try:
                pix = pymupdf.Pixmap(doc, xref)
                if raw.get("smask"):
                    mask = pymupdf.Pixmap(doc, raw["smask"])
                    pix = pymupdf.Pixmap(pix, mask)
                if pix.colorspace and pix.colorspace.n > 3:
                    pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
                data, ext = pix.tobytes("png"), "png"
            except Exception:  # noqa: BLE001
                continue
        ext = "jpg" if ext == "jpeg" else ext
        digest = hashlib.sha1(data).hexdigest()[:16]
        fname = f"img_{digest}.{ext}"
        path = out_dir / fname
        if not path.exists():
            path.write_bytes(data)
        results.append(
            {
                "type": "image",
                "page": page_index,
                "file": fname,
                "digest": digest,
                "width": raw["width"],
                "height": raw["height"],
                "x0": round(bbox[0], 1), "y0": round(bbox[1], 1), "x1": round(bbox[2], 1), "y1": round(bbox[3], 1),
                "alt": "",
            }
        )
    return results


def _extract_tables(pdf_path: Path, page_index: int) -> list[dict]:
    import pdfplumber

    tables = []
    try:
        with pdfplumber.open(pdf_path, pages=[page_index + 1]) as pdf:
            p = pdf.pages[0]
            for t in p.find_tables():
                rows = t.extract()
                rows = [[(c or "").strip() for c in r] for r in rows if any((c or "").strip() for c in r)]
                if len(rows) < 2 or max(len(r) for r in rows) < 2:
                    continue
                x0, top, x1, bottom = t.bbox
                tables.append({"type": "table", "page": page_index, "rows": rows,
                               "x0": round(x0, 1), "y0": round(top, 1), "x1": round(x1, 1), "y1": round(bottom, 1)})
    except Exception as e:  # noqa: BLE001
        log.warning("table extraction failed on page %s: %s", page_index + 1, e)
    return tables


def _has_ruling_lines(page: pymupdf.Page) -> bool:
    try:
        drawings = page.get_drawings()
    except Exception:  # noqa: BLE001
        return False
    lines = 0
    for d in drawings:
        for item in d.get("items", []):
            if item[0] in ("l", "re"):
                lines += 1
                if lines >= 6:
                    return True
    return False


# --------------------------------------------------------------------------- per page
def analyze_page(doc: pymupdf.Document, pdf_path: Path, index: int, images_dir: Path,
                 ocr_available: bool) -> dict:
    page = doc.load_page(index)
    area = page.rect.width * page.rect.height or 1
    raw_text = page.get_text("text")
    text_chars = len(raw_text.strip())
    junk = _junk_ratio(raw_text)
    coverage = 0.0
    for info in page.get_image_info():
        b = pymupdf.Rect(info["bbox"]) & page.rect
        coverage += b.width * b.height / area
    coverage = min(coverage, 1.0)

    kind, ocr_reason = "text", None
    if text_chars < MIN_TEXT_CHARS:
        if coverage >= SCAN_IMAGE_COVERAGE:
            kind, ocr_reason = "scanned", "no text layer; page is an image"
        elif coverage > 0:
            kind = "image"
        else:
            kind = "empty"
    elif junk >= GARBLED_THRESHOLD:
        kind, ocr_reason = "garbled", f"text layer unreadable ({junk:.0%} invalid characters)"

    result: dict[str, Any] = {
        "index": index,
        "width": round(page.rect.width, 1),
        "height": round(page.rect.height, 1),
        "kind": kind,
        "text_chars": text_chars,
        "image_coverage": round(coverage, 3),
        "junk_ratio": round(junk, 3),
        "ocr": {"used": False, "reason": ocr_reason, "confidence": None, "words": 0, "error": None},
        "elements": [],
    }

    tables: list[dict] = []
    if kind == "text" and _has_ruling_lines(page):
        tables = _extract_tables(pdf_path, index)

    if ocr_reason:
        if not ocr_available:
            result["ocr"]["error"] = "Tesseract OCR is not installed; this page's text could not be recovered."
            result["missing_content"] = True
        else:
            try:
                elements, conf, words = _ocr_page(page, index)
                result["elements"] = elements
                result["ocr"].update(used=True, confidence=conf, words=words)
                if words == 0:
                    result["missing_content"] = True
                    result["ocr"]["error"] = "OCR found no readable text on this page."
            except RuntimeError as e:  # pytesseract timeout
                result["ocr"]["error"] = f"OCR failed: {e}"
                result["missing_content"] = True
    else:
        exclude = [(t["x0"], t["y0"], t["x1"], t["y1"]) for t in tables]
        result["elements"] = _text_elements(page, index, exclude)

    images = _extract_images(doc, page, index, images_dir, skip_full_page=kind in ("scanned", "garbled"))
    result["elements"].extend(images)
    result["elements"].extend(tables)
    result["elements"].sort(key=lambda e: (e["y0"], e["x0"]))
    return result


# --------------------------------------------------------------------------- whole document
def _detect_language(text: str) -> tuple[str, float]:
    words = re.findall(r"[a-zà-ÿ]+", text.lower()[:200_000])
    if not words:
        return "en", 0.0
    counts = Counter(words)
    scores = {lang: sum(counts[w] for w in sw) for lang, sw in STOPWORDS.items()}
    best = max(scores, key=scores.get)
    total = sum(scores.values()) or 1
    return best, round(scores[best] / total, 2)


def _remove_running_heads(pages: list[dict]) -> list[str]:
    """Drop repeated headers/footers and page numbers found in page margins."""
    counter: Counter = Counter()
    norm = lambda t: re.sub(r"\d+", "#", t.lower()).strip()  # noqa: E731
    for p in pages:
        h = p["height"]
        seen = set()
        for el in p["elements"]:
            if el["type"] != "text" or len(el["text"]) > 120:
                continue
            if el["y1"] <= h * MARGIN_FRACTION or el["y0"] >= h * (1 - MARGIN_FRACTION):
                key = norm(el["text"])
                if key not in seen:
                    counter[key] += 1
                    seen.add(key)
    threshold = max(3, int(0.3 * len(pages)))
    repeated = {k for k, c in counter.items() if c >= threshold}
    removed: Counter = Counter()
    for p in pages:
        h = p["height"]
        kept = []
        for el in p["elements"]:
            if el["type"] == "text":
                in_margin = el["y1"] <= h * MARGIN_FRACTION or el["y0"] >= h * (1 - MARGIN_FRACTION)
                if in_margin and (norm(el["text"]) in repeated or _PAGE_NUM_RE.match(el["text"])):
                    removed[norm(el["text"]) if norm(el["text"]) in repeated else "page numbers"] += 1
                    continue
            kept.append(el)
        p["elements"] = kept
    return [f"{k} (×{c})" for k, c in removed.most_common(20)]


def _drop_decorative_repeats(pages: list[dict]) -> int:
    """Images repeated on many pages (logos, ornaments) are decoration, not content."""
    counts = Counter(el["digest"] for p in pages for el in p["elements"] if el["type"] == "image")
    deco = {d for d, c in counts.items() if c >= max(4, int(0.25 * len(pages)))}
    dropped = 0
    for p in pages:
        before = len(p["elements"])
        p["elements"] = [e for e in p["elements"] if not (e["type"] == "image" and e["digest"] in deco)]
        dropped += before - len(p["elements"])
    return dropped


def body_font_size(pages: list[dict]) -> float:
    weights: Counter = Counter()
    for p in pages:
        for el in p["elements"]:
            if el["type"] == "text":
                weights[round(el["size"] * 2) / 2] += len(el["text"])
    return weights.most_common(1)[0][0] if weights else 11.0


def _cached_page_usable(page_file: Path, ocr_available: bool, fresh: bool) -> bool:
    """Whether a page result saved earlier can be reused instead of re-reading the page.

    Saved pages exist so an interrupted extraction can resume where it stopped.
    A re-run the user asks for (``fresh``) reads every page again. Otherwise a
    page is reused unless it was left unreadable for want of OCR that is
    available now, so installing Tesseract always recovers those pages.
    """
    if fresh or not page_file.exists():
        return False
    cached = read_json(page_file, {})
    if cached.get("_v") != EXTRACTION_VERSION:
        return False
    if ocr_available and cached.get("missing_content") and cached.get("kind") != "unreadable":
        return False
    return True


def run_extraction(ctx, project_id: str, pdf_path: Path, fresh: bool = False) -> dict:
    """Job body. ``ctx`` is a JobContext (progress, checkpoints, cancellation)."""
    out = sub(project_id, "extracted")
    pages_dir = out / "pages"
    pages_dir.mkdir(exist_ok=True)
    images_dir = sub(project_id, "images")

    info = validate_pdf(pdf_path)
    ocr = tesseract_status()
    if not ocr["available"]:
        ctx.log("Tesseract OCR is not available — scanned pages cannot be read until it is installed.", "warning")

    n = info["page_count"]
    doc = pymupdf.open(pdf_path)
    try:
        start = int(ctx.checkpoint.get("next_page", 0))
        if start:
            ctx.log(f"Resuming extraction at page {start + 1} of {n}")
        for i in range(start, n):
            ctx.check()
            page_file = pages_dir / f"{i:05d}.json"
            if _cached_page_usable(page_file, ocr["available"], fresh=fresh and start == 0):
                pass
            else:
                if i + 1 in info["unreadable_pages"]:
                    res = {"index": i, "kind": "unreadable", "elements": [], "width": 612, "height": 792,
                           "text_chars": 0, "image_coverage": 0, "junk_ratio": 0, "missing_content": True,
                           "ocr": {"used": False, "reason": None, "confidence": None, "words": 0,
                                   "error": "Page could not be loaded (corrupted)."}}
                else:
                    res = analyze_page(doc, pdf_path, i, images_dir, ocr["available"])
                res["_v"] = EXTRACTION_VERSION
                write_json_atomic(page_file, res)
            ctx.save_checkpoint(next_page=i + 1)
            ctx.progress(i + 1, n, f"Page {i + 1} of {n}")
        outline = doc.get_toc(simple=True)
    finally:
        doc.close()

    pages = [read_json(pages_dir / f"{i:05d}.json") for i in range(n)]
    removed = _remove_running_heads(pages)
    deco = _drop_decorative_repeats(pages)
    body = body_font_size(pages)
    all_text = "\n".join(el["text"] for p in pages for el in p["elements"] if el["type"] == "text")
    lang, lang_conf = _detect_language(all_text)
    words = len(all_text.split())

    kinds = Counter(p["kind"] for p in pages)
    ocr_pages = [p["index"] + 1 for p in pages if p["ocr"]["used"]]
    low_conf = [
        {"page": p["index"] + 1, "confidence": p["ocr"]["confidence"]}
        for p in pages
        if p["ocr"]["used"] and (p["ocr"]["confidence"] or 0) < LOW_OCR_CONFIDENCE
    ]
    missing = [{"page": p["index"] + 1, "reason": p["ocr"].get("error") or "no content"}
               for p in pages if p.get("missing_content")]
    image_count = sum(1 for p in pages for el in p["elements"] if el["type"] == "image")
    table_count = sum(1 for p in pages for el in p["elements"] if el["type"] == "table")
    conf_values = [p["ocr"]["confidence"] for p in pages if p["ocr"]["used"] and p["ocr"]["confidence"] is not None]

    analysis = {
        "page_count": n,
        "word_count": words,
        "text_pages": kinds.get("text", 0),
        "scanned_pages": kinds.get("scanned", 0),
        "garbled_pages": kinds.get("garbled", 0),
        "image_only_pages": kinds.get("image", 0),
        "empty_pages": [p["index"] + 1 for p in pages if p["kind"] == "empty"],
        "ocr_pages": ocr_pages,
        "ocr_mean_confidence": round(statistics.fmean(conf_values), 1) if conf_values else None,
        "low_confidence_pages": low_conf,
        "missing_content_pages": missing,
        "image_count": image_count,
        "table_count": table_count,
        "decorative_images_removed": deco,
        "running_heads_removed": removed,
        "body_font_size": body,
        "language": lang,
        "language_confidence": lang_conf,
        "outline_entries": len(outline),
        "pdf_metadata": info["pdf_metadata"],
        "pdf_repaired": info["repaired"],
        "tesseract": {k: v for k, v in ocr.items() if k != "languages"},
        "is_scanned_document": kinds.get("scanned", 0) > n * 0.5,
    }
    extraction = {
        "version": EXTRACTION_VERSION,
        "page_count": n,
        "body_font_size": body,
        "outline": outline,
        "pages": pages,
    }
    write_json_atomic(out / "extraction.json", extraction)
    return {"analysis": analysis, "extraction_path": str(out / "extraction.json")}
