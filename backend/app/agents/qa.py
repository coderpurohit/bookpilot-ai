"""Agent 6 — Quality Assurance.

Runs EPUBCheck (W3C) on the built EPUB plus BookPilot's own structural and
content-integrity checks, and optionally Kindle Previewer's conversion when
installed. Each issue carries a suggested fix target for the UI.
"""
from __future__ import annotations

import json
import re
import subprocess
import tempfile
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import unquote, urldefrag

from lxml import etree
from PIL import Image

from ..config import get_settings

NS = {
    "opf": "http://www.idpf.org/2007/opf",
    "dc": "http://purl.org/dc/elements/1.1/",
    "c": "urn:oasis:names:tc:opendocument:xmlns:container",
    "x": "http://www.w3.org/1999/xhtml",
    "epub": "http://www.idpf.org/2007/ops",
}
KDP_MAX_MANUSCRIPT = 650 * 1024 * 1024


def _issue(severity, code, message, *, location=None, source="bookpilot", fix=None) -> dict:
    return {"severity": severity, "code": code, "message": message, "location": location, "source": source,
            "fix": fix}


# --------------------------------------------------------------------------- EPUBCheck
def epubcheck_status() -> dict[str, Any]:
    s = get_settings()
    cp = s.epubcheck_classpath()
    if not cp:
        return {"available": False, "reason": "EPUBCheck not found in tools/epubcheck. Run the setup script."}
    try:
        cmd = [s.java_cmd, "-jar", cp, "--version"] if cp.endswith(".jar") else \
              [s.java_cmd, "-cp", cp, "com.adobe.epubcheck.tool.Checker", "--version"]
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        m = re.search(r"EPUBCheck v([\d.]+)", out.stdout + out.stderr)
        if not m:
            return {"available": False, "reason": (out.stderr or out.stdout)[-300:]}
        return {"available": True, "version": m.group(1)}
    except FileNotFoundError:
        return {"available": False, "reason": "Java is not installed (EPUBCheck needs Java 11+)."}
    except Exception as e:  # noqa: BLE001
        return {"available": False, "reason": str(e)}


def run_epubcheck(epub_path: Path) -> tuple[list[dict], dict]:
    s = get_settings()
    st = epubcheck_status()
    if not st["available"]:
        return [_issue("warning", "EPUBCHECK-MISSING",
                       f"EPUBCheck could not run: {st['reason']} Only BookPilot's built-in checks were applied.",
                       source="epubcheck")], st
    cp = s.epubcheck_classpath()
    with tempfile.TemporaryDirectory() as td:
        report = Path(td) / "report.json"
        base = [s.java_cmd, "-jar", cp] if cp.endswith(".jar") else \
               [s.java_cmd, "-cp", cp, "com.adobe.epubcheck.tool.Checker"]
        proc = subprocess.run(base + [str(epub_path), "--json", str(report)], capture_output=True, text=True,
                              timeout=s.epubcheck_timeout_s)
        if not report.exists():
            return [_issue("error", "EPUBCHECK-FAILED", f"EPUBCheck did not produce a report: {proc.stderr[-400:]}",
                           source="epubcheck")], st
        data = json.loads(report.read_text(encoding="utf-8"))
    issues = []
    sev_map = {"FATAL": "error", "ERROR": "error", "WARNING": "warning", "USAGE": "info", "INFO": "info"}
    for m in data.get("messages", []):
        sev = sev_map.get(m.get("severity", "").upper(), "info")
        if sev == "info":
            continue
        locs = m.get("locations") or []
        loc = None
        if locs:
            l0 = locs[0]
            loc = f"{l0.get('path')}:{l0.get('line')}:{l0.get('column')}"
        fix = None
        if loc and "chap_" in loc:
            n = re.search(r"chap_(\d+)", loc)
            fix = {"action": "edit_chapter", "chapter_index": int(n.group(1)) - 1} if n else None
        issues.append(_issue(sev, m.get("ID", "EPUBCHECK"), m.get("message", ""), location=loc, source="epubcheck",
                             fix=fix))
    st["checker"] = {k: data.get("checker", {}).get(k) for k in ("nFatal", "nError", "nWarning", "nUsage")}
    return issues, st


# --------------------------------------------------------------------------- custom checks
def _resolve(base: str, href: str) -> str:
    href = unquote(urldefrag(href)[0])
    parts = []
    for p in (PurePosixPath(base).parent / href).parts:
        if p == "..":
            if parts:
                parts.pop()
        elif p != ".":
            parts.append(p)
    return "/".join(parts)


def custom_checks(epub_path: Path, *, expected_chapters: list[dict], meta: dict, analysis: dict | None) -> tuple[list[dict], dict]:
    issues: list[dict] = []
    stats: dict[str, Any] = {}
    size = epub_path.stat().st_size
    stats["size_bytes"] = size
    if size > KDP_MAX_MANUSCRIPT:
        issues.append(_issue("error", "KDP-SIZE", "EPUB exceeds KDP's 650 MB manuscript conversion limit."))
    elif size > 50 * 1024 * 1024:
        issues.append(_issue("warning", "KDP-SIZE-LARGE",
                             "Large file (> 50 MB): KDP conversion will be slow and 70% royalty delivery costs rise "
                             "with file size. Consider compressing images."))
    try:
        z = zipfile.ZipFile(epub_path)
    except zipfile.BadZipFile:
        return [_issue("error", "ZIP", "The EPUB is not a valid ZIP archive.", fix={"action": "rebuild"})], stats
    names = z.namelist()
    first = z.infolist()[0]
    if first.filename != "mimetype" or z.read("mimetype") != b"application/epub+zip" or first.compress_type != 0:
        issues.append(_issue("error", "MIMETYPE", "mimetype must be the first, uncompressed entry.",
                             fix={"action": "rebuild"}))
    try:
        container = etree.fromstring(z.read("META-INF/container.xml"))
        opf_path = container.find(".//c:rootfile", NS).get("full-path")
        opf = etree.fromstring(z.read(opf_path))
    except Exception as e:  # noqa: BLE001
        return issues + [_issue("error", "OPF", f"Package document unreadable: {e}", fix={"action": "rebuild"})], stats

    # metadata
    md = opf.find("opf:metadata", NS)
    for tag, label in (("title", "title"), ("language", "language"), ("identifier", "identifier"),
                       ("creator", "author")):
        el = md.find(f"dc:{tag}", NS)
        if el is None or not (el.text or "").strip():
            issues.append(_issue("error", f"META-{tag.upper()}", f"EPUB metadata is missing the {label}.",
                                 fix={"action": "edit_metadata", "field": tag}))
    if md.find("dc:description", NS) is None:
        issues.append(_issue("warning", "META-DESCRIPTION", "No description in EPUB metadata.",
                             fix={"action": "edit_metadata", "field": "description"}))

    manifest = {i.get("id"): i for i in opf.find("opf:manifest", NS)}
    hrefs = {_resolve(opf_path, i.get("href")): i for i in manifest.values()}
    for path, item in hrefs.items():
        if path not in names:
            issues.append(_issue("error", "MANIFEST-MISSING", f"Manifest item missing from archive: {path}",
                                 fix={"action": "rebuild"}))
    nav = [i for i in manifest.values() if "nav" in (i.get("properties") or "").split()]
    if not nav:
        issues.append(_issue("error", "NAV-MISSING", "EPUB3 navigation document (nav) is missing.",
                             fix={"action": "rebuild"}))
    cover_items = [i for i in manifest.values() if "cover-image" in (i.get("properties") or "").split()]
    if not cover_items:
        issues.append(_issue("warning", "COVER-MISSING", "No cover image embedded in the EPUB. KDP also needs a "
                                                         "separately uploaded cover.", fix={"action": "cover"}))
    else:
        cpath = _resolve(opf_path, cover_items[0].get("href"))
        try:
            with Image.open(z.open(cpath)) as im:
                w, h = im.size
            stats["cover"] = {"width": w, "height": h}
            if w < 625 or h < 1000:
                issues.append(_issue("error", "COVER-SMALL", f"Embedded cover is {w}×{h}px (minimum 625×1000).",
                                     fix={"action": "cover"}))
        except Exception as e:  # noqa: BLE001
            issues.append(_issue("error", "COVER-UNREADABLE", f"Cover image unreadable: {e}", fix={"action": "cover"}))

    spine = [manifest.get(r.get("idref")) for r in opf.find("opf:spine", NS)]
    if any(s is None for s in spine):
        issues.append(_issue("error", "SPINE", "Spine references an unknown manifest id.", fix={"action": "rebuild"}))
    spine = [s for s in spine if s is not None]

    # parse every XHTML, check links/images/emptiness, count words
    ids_by_file: dict[str, set] = {}
    links: list[tuple[str, str]] = []
    words_total = 0
    chapter_files = []
    for item in manifest.values():
        if item.get("media-type") != "application/xhtml+xml":
            continue
        path = _resolve(opf_path, item.get("href"))
        if path not in names:
            continue
        try:
            doc = etree.fromstring(z.read(path))
        except etree.XMLSyntaxError as e:
            n = re.search(r"chap_(\d+)", path)
            issues.append(_issue("error", "XHTML-INVALID", f"{path} is not well-formed XHTML: {e}", location=path,
                                 fix={"action": "edit_chapter", "chapter_index": int(n.group(1)) - 1} if n else None))
            continue
        ids_by_file[path] = {e.get("id") for e in doc.iter() if e.get("id")}
        for a in doc.iterfind(".//x:a[@href]", NS):
            links.append((path, a.get("href")))
        for img in doc.iterfind(".//x:img", NS):
            src = img.get("src", "")
            target = _resolve(path, src)
            if target not in names:
                issues.append(_issue("error", "IMG-MISSING", f"Image not found: {src}", location=path,
                                     fix={"action": "edit_chapter", "chapter_index": _chap_index(path)}))
            elif img.get("alt") is None:
                issues.append(_issue("warning", "IMG-ALT", f"Image without alt attribute: {src}", location=path))
        if "chap_" in path:
            body = doc.find(".//x:body", NS)
            text = re.sub(r"\s+", " ", "".join(body.itertext()) if body is not None else "").strip()
            n_words = len(text.split())
            words_total += n_words
            chapter_files.append(path)
            heading = doc.find(".//x:h1", NS)
            heading_words = len("".join(heading.itertext()).split()) if heading is not None else 0
            has_media = doc.find(".//x:img", NS) is not None or doc.find(".//x:table", NS) is not None
            is_part = heading is not None and "part-title" in (heading.get("class") or "")
            if n_words - heading_words < 15 and not has_media and not is_part:
                issues.append(_issue("warning", "EMPTY-CHAPTER", f"{path} has almost no text (possible empty page).",
                                     location=path, fix={"action": "edit_chapter", "chapter_index": _chap_index(path)}))
            junk = len(re.findall(r"[�-]", text))
            if text and junk / max(1, len(text)) > 0.01:
                issues.append(_issue("error", "UNREADABLE-TEXT",
                                     f"{path} contains {junk} unreadable characters (�). Fix in the studio.",
                                     location=path, fix={"action": "edit_chapter", "chapter_index": _chap_index(path)}))
    for src, href in links:
        if href.startswith(("http://", "https://", "mailto:")):
            continue
        target, frag = urldefrag(href)
        tpath = _resolve(src, target) if target else src
        if tpath not in names:
            issues.append(_issue("error", "LINK-BROKEN", f"Broken link {href} in {src}", location=src))
        elif frag and frag not in ids_by_file.get(tpath, set()):
            issues.append(_issue("error", "ANCHOR-BROKEN", f"Link target #{frag} not found ({href} in {src})",
                                 location=src))

    # navigation coverage
    if nav:
        npath = _resolve(opf_path, nav[0].get("href"))
        ndoc = etree.fromstring(z.read(npath))
        toc = [n for n in ndoc.iterfind(".//x:nav", NS) if n.get(f"{{{NS['epub']}}}type") == "toc"]
        toc_targets = {_resolve(npath, urldefrag(a.get("href"))[0]) for a in toc[0].iterfind(".//x:a", NS)} if toc else set()
        missing = [c for c in chapter_files if c not in toc_targets]
        if missing:
            issues.append(_issue("error", "TOC-INCOMPLETE", f"{len(missing)} chapter file(s) missing from the TOC.",
                                 fix={"action": "rebuild"}))
        stats["toc_entries"] = len(toc_targets)

    # content integrity against the approved manuscript
    included = [c for c in expected_chapters if c.get("include", True)]
    stats["chapters_expected"] = len(included)
    stats["chapters_in_epub"] = len(chapter_files)
    if len(chapter_files) != len(included):
        issues.append(_issue("error", "CHAPTER-COUNT",
                             f"EPUB has {len(chapter_files)} chapters but the manuscript has {len(included)}. "
                             "Rebuild the EPUB.", fix={"action": "rebuild"}))
    expected_words = sum(c.get("word_count", 0) for c in included)
    stats["words_in_epub"] = words_total
    stats["words_expected"] = expected_words
    if expected_words and words_total < expected_words * 0.97:
        issues.append(_issue("error", "WORDS-LOST",
                             f"EPUB contains {words_total} words, manuscript {expected_words} — content may be missing.",
                             fix={"action": "rebuild"}))
    if analysis:
        for m in analysis.get("missing_content_pages", [])[:50]:
            issues.append(_issue("error", "PDF-PAGE-MISSING",
                                 f"PDF page {m['page']}: content could not be recovered ({m['reason']}). "
                                 "Retype it in the studio or confirm the page was intentionally blank.",
                                 fix={"action": "edit_chapter_by_page", "page": m["page"]}))
        for lc in analysis.get("low_confidence_pages", [])[:50]:
            issues.append(_issue("warning", "OCR-LOW-CONFIDENCE",
                                 f"PDF page {lc['page']} was OCR'd with low confidence ({lc['confidence']}%). "
                                 "Proofread it in the studio.", fix={"action": "edit_chapter_by_page",
                                                                     "page": lc["page"]}))
    if not (meta.get("title") or "").strip():
        issues.append(_issue("error", "META-TITLE-EMPTY", "Book title is empty.", fix={"action": "edit_metadata"}))
    return issues, stats


def _chap_index(path: str) -> int | None:
    m = re.search(r"chap_(\d+)", path)
    return int(m.group(1)) - 1 if m else None


# --------------------------------------------------------------------------- Kindle Previewer (optional)
def run_kindle_previewer(epub_path: Path, out_dir: Path) -> tuple[list[dict], dict]:
    exe = get_settings().kindle_previewer()
    if not exe:
        return [], {"available": False}
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        proc = subprocess.run([exe, str(epub_path), "-convert", "-output", str(out_dir)], capture_output=True,
                              text=True, timeout=900)
    except Exception as e:  # noqa: BLE001
        return [_issue("warning", "KP-FAILED", f"Kindle Previewer could not run: {e}", source="kindle_previewer")], \
               {"available": True, "ran": False}
    issues = []
    log_text = proc.stdout + proc.stderr
    for f in out_dir.rglob("*.csv"):
        log_text += f.read_text(errors="ignore")
    for line in log_text.splitlines():
        low = line.lower()
        if "error" in low and "0 error" not in low:
            issues.append(_issue("error", "KP-ERROR", line.strip()[:300], source="kindle_previewer"))
        elif "warning" in low and "0 warning" not in low:
            issues.append(_issue("warning", "KP-WARNING", line.strip()[:300], source="kindle_previewer"))
    return issues[:100], {"available": True, "ran": True, "exit_code": proc.returncode}


def validate(epub_path: Path, *, expected_chapters: list[dict], meta: dict, analysis: dict | None,
             qa_dir: Path) -> dict[str, Any]:
    ec_issues, ec_status = run_epubcheck(epub_path)
    c_issues, stats = custom_checks(epub_path, expected_chapters=expected_chapters, meta=meta, analysis=analysis)
    kp_issues, kp_status = run_kindle_previewer(epub_path, qa_dir / "kindle_previewer")
    issues = ec_issues + c_issues + kp_issues
    errors = sum(1 for i in issues if i["severity"] == "error")
    warnings = sum(1 for i in issues if i["severity"] == "warning")
    stats["kindle_previewer"] = kp_status
    return {
        "issues": issues,
        "error_count": errors,
        "warning_count": warnings,
        "passed": errors == 0 and ec_status.get("available", False),
        "epubcheck": ec_status,
        "stats": stats,
    }
