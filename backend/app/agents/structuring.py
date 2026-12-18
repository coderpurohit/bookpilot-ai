"""Agent 2 — Manuscript Structuring.

Turns extracted page elements into chapters. Decisions are made by rules
(PDF outline → heading typography → chapter-title patterns). If Ollama is
available it may *classify* heading candidates, but it never sees or writes
chapter text, so it cannot invent or rewrite content.
"""
from __future__ import annotations

import re
import statistics
from collections import Counter
from difflib import SequenceMatcher
from typing import Any

from . import llm
from .xhtml import esc, sanitize_fragment, word_count

CHAPTER_RE = re.compile(
    r"^(?:(?:chapter|part|book|section)\s+(?:\d+|[ivxlcdm]+|one|two|three|four|five|six|seven|eight|nine|ten|"
    r"eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty)\b|"
    # A bare word like "Notes" or "Index" is a heading only on its own or followed by ":" — not
    # "Notes on Making Things by Hand" (a subtitle) or "Notes to myself" (a section).
    r"(?:prologue|epilogue|introduction|preface|foreword|afterword|acknowledg\w*|appendix(?:\s+[a-z0-9]+)?|"
    r"conclusion|dedication|about the author|glossary|bibliography|references|notes|index|"
    r"contents|table of contents)\s*(?:[:.\-\u2013\u2014]\s*\S.*)?$)",
    re.IGNORECASE,
)
NUMBERED_RE = re.compile(r"^(?:\d{1,3}|[IVXLC]{1,6})[.:)]?\s+\S")
BACK_MATTER_RE = re.compile(r"^(?:acknowledg|about the author|appendix|glossary|bibliography|references|notes\b|index\b)",
                            re.IGNORECASE)
FRONT_MATTER_RE = re.compile(r"^(?:preface|foreword|dedication|contents|table of contents)", re.IGNORECASE)
TOC_RE = re.compile(r"^(?:contents|table of contents)$", re.IGNORECASE)
COPYRIGHT_RE = re.compile(r"copyright|all rights reserved|©|\(c\)\s*\d{4}|isbn", re.IGNORECASE)
TERMINAL = tuple('.!?:;"\'”’)…»')


def _page_body_sizes(pages: list[dict], doc_body: float) -> dict[int, float]:
    """Body size per page; OCR pages get their own scale (font size estimates differ)."""
    out = {}
    ocr_sizes = [el["size"] for p in pages for el in p["elements"]
                 if el["type"] == "text" and el.get("source") == "ocr" and len(el["text"]) > 150]
    ocr_body = statistics.median(ocr_sizes) if ocr_sizes else None
    for p in pages:
        texts = [el for el in p["elements"] if el["type"] == "text"]
        if texts and all(el.get("source") == "ocr" for el in texts):
            long = [el["size"] for el in texts if len(el["text"]) > 150]
            # short-line scanned pages (lists, notes): the typical line on the page is the body text
            out[p["index"]] = (statistics.median(long) if long else
                               ocr_body or (statistics.median(el["size"] for el in texts) if len(texts) >= 3 else doc_body))
        else:
            out[p["index"]] = doc_body
    return out


def _flatten(pages: list[dict]) -> list[dict]:
    items = []
    for p in pages:
        for el in p["elements"]:
            e = dict(el)
            e["page"] = p["index"]
            items.append(e)
    return items


def _heading_candidates(items: list[dict], body_sizes: dict[int, float]) -> list[int]:
    cands = []
    for i, el in enumerate(items):
        if el["type"] != "text":
            continue
        t = el["text"].strip()
        if not t or len(t) > 140 or el.get("line_count", 1) > 3:
            continue
        rel = el["size"] / (body_sizes.get(el["page"]) or 11)
        el["rel_size"] = round(rel, 2)
        pattern = bool(CHAPTER_RE.match(t))
        big = rel >= 1.25
        bold_short = el.get("bold") and len(t) <= 90 and rel >= 0.98 and not t.endswith((".", ","))
        if pattern and (big or el.get("bold") or el.get("centered") or len(t) <= 60):
            cands.append(i)
        elif big and not t.endswith(","):
            cands.append(i)
        elif bold_short:
            cands.append(i)
    return cands


def _assign_levels(items: list[dict], cands: list[int]) -> dict[int, int]:
    """Level 1 = chapter, level 2 = section. Based on size tiers and title patterns."""
    levels: dict[int, int] = {}
    tiers = Counter(round(items[i].get("rel_size", 1) * 4) / 4 for i in cands)
    # chapter tier: the largest relative size that occurs at least twice (one-offs are usually the title page)
    sizes_desc = sorted(tiers, reverse=True)
    chapter_tier = next((s for s in sizes_desc if tiers[s] >= 2), sizes_desc[0] if sizes_desc else None)
    # Title-page lines: one-off sizes on the first pages before the first real chapter heading.
    first_strong = next((i for i in cands if CHAPTER_RE.match(items[i]["text"].strip())
                         or round(items[i].get("rel_size", 1) * 4) / 4 == chapter_tier), None)
    for i in cands:
        el = items[i]
        t = el["text"].strip()
        tier = round(el.get("rel_size", 1) * 4) / 4
        if (first_strong is not None and i < first_strong and el["page"] < 3 and tier != chapter_tier
                and not CHAPTER_RE.match(t)):
            continue  # title page typography, not a heading
        if CHAPTER_RE.match(t) and not re.match(r"^section\b", t, re.I):
            levels[i] = 1
        elif chapter_tier is not None and tier >= chapter_tier:
            levels[i] = 1
        else:
            levels[i] = 2
    return levels


def _apply_outline(items: list[dict], outline: list, levels: dict[int, int]) -> tuple[dict[int, int], int]:
    """Use PDF bookmarks as authoritative chapter starts when present."""
    top = min((lvl for lvl, *_ in outline), default=1)
    entries = [(title, page - 1) for lvl, title, page, *_ in outline if lvl == top and page >= 1]
    if len(entries) < 2:
        return levels, 0
    new_levels = {i: (2 if l == 1 else l) for i, l in levels.items()}
    matched = 0
    for title, page in entries:
        best, best_score = None, 0.0
        for i, el in enumerate(items):
            if el["page"] != page or el["type"] != "text" or len(el["text"]) > 160:
                continue
            score = SequenceMatcher(None, el["text"].lower().strip(), title.lower().strip()).ratio()
            if score > best_score:
                best, best_score = i, score
        if best is None or best_score < 0.55:
            # Insert a synthetic heading at the top of the bookmarked page.
            first = next((i for i, el in enumerate(items) if el["page"] == page), None)
            if first is None:
                continue
            items.insert(first, {"type": "text", "page": page, "text": title, "html": esc(title), "size": 0,
                                 "synthetic": True, "y0": 0, "x0": 0})
            new_levels = {(k + 1 if k >= first else k): v for k, v in new_levels.items()}
            new_levels[first] = 1
        else:
            new_levels[best] = 1
        matched += 1
    return new_levels, matched


def _tier(el: dict) -> tuple:
    return (round(el.get("rel_size", 1) * 4) / 4, bool(el.get("bold")))


def _ai_refine(items: list[dict], levels: dict[int, int]) -> tuple[dict[int, int], dict]:
    """Ask the local model to classify heading candidates. Only labels are accepted."""
    if not levels or not llm.usable():
        return levels, {"used": False}
    ordered = sorted(levels)[:200]
    listing = [
        {"id": n, "text": items[i]["text"][:120], "page": items[i]["page"] + 1,
         "rel_size": items[i].get("rel_size"), "bold": items[i].get("bold", False), "rule_level": levels[i]}
        for n, i in enumerate(ordered)
    ]
    system = (
        "You classify heading candidates extracted from a book PDF. For each candidate decide if it is a "
        "'chapter' (starts a new chapter or front/back matter section), a 'section' (sub-heading inside a "
        "chapter), or 'none' (not a heading: e.g. a title page line, running text, caption, emphasis). "
        "Respond ONLY with JSON: {\"labels\": [{\"id\": <int>, \"label\": \"chapter|section|none\"}]}. "
        "Do not invent ids. Do not rewrite text."
    )
    import json as _json

    out = llm.chat_json(system, _json.dumps({"candidates": listing}, ensure_ascii=False), max_tokens=3000)
    if not isinstance(out, dict) or not isinstance(out.get("labels"), list):
        return levels, {"used": False, "error": "model returned no usable labels"}
    new = dict(levels)
    changed = 0
    valid = {"chapter": 1, "section": 2, "none": 0}
    tier_counts = Counter(_tier(items[i]) for i, lvl in levels.items() if lvl == 1)
    protected = {t for t, k in tier_counts.items() if k >= 3}
    for entry in out["labels"]:
        try:
            n, label = int(entry["id"]), str(entry["label"]).lower()
        except (KeyError, TypeError, ValueError):
            continue
        if 0 <= n < len(ordered) and label in valid:
            i = ordered[n]
            # Never let the model override an explicit "Chapter N" pattern.
            if CHAPTER_RE.match(items[i]["text"]) and valid[label] != 1:
                continue
            # Nor demote a heading set in the same type as the book's other chapter titles: a small model
            # often drops one-word titles like "Morning" although the typography says chapter.
            if levels.get(i) == 1 and valid[label] != 1 and _tier(items[i]) in protected:
                continue
            if valid[label] != new.get(i):
                changed += 1
                if valid[label] == 0:
                    new.pop(i, None)
                else:
                    new[i] = valid[label]
    return new, {"used": True, "changed": changed, "model": llm.source_label()}


def _element_html(el: dict) -> str:
    if el["type"] == "text":
        return f"<p>{el['html']}</p>"
    if el["type"] == "image":
        return f'<figure><img src="images/{el["file"]}" alt="{esc(el.get("alt", ""))}"/></figure>'
    if el["type"] == "table":
        rows = el["rows"]
        head = "".join(f"<th>{esc(c)}</th>" for c in rows[0])
        body = "".join("<tr>" + "".join(f"<td>{esc(c)}</td>" for c in r) + "</tr>" for r in rows[1:])
        return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"
    return ""


def _merge_page_breaks(items: list[dict]) -> int:
    """Join a paragraph split across a page break (no end punctuation + lowercase continuation)."""
    merged = 0
    i = 0
    while i < len(items) - 1:
        a = items[i]
        if a["type"] == "text" and not a.get("_heading"):
            j = i + 1
            while j < len(items) and items[j]["type"] == "image":
                j += 1  # a figure may sit between the halves
            if j < len(items):
                b = items[j]
                if (b["type"] == "text" and not b.get("_heading") and b["page"] == a["page"] + 1
                        and not a["text"].rstrip().endswith(TERMINAL) and b["text"][:1].islower()
                        and abs(a.get("size", 0) - b.get("size", 0)) < 1.0):
                    sep = "" if a["text"].endswith("-") else " "
                    if sep == "":
                        a["text"], a["html"] = a["text"][:-1], re.sub(r"-\s*$", "", a["html"])
                    a["text"] = a["text"] + sep + b["text"]
                    a["html"] = a["html"] + sep + b["html"]
                    del items[j]
                    merged += 1
                    continue
        i += 1
    return merged


def _drop_toc_entries(items: list[dict], levels: dict[int, int]) -> dict[int, int]:
    """Lines of a printed table of contents ("Chapter 1: …", "Chapter 2: …") look exactly like chapter
    headings. A page that follows a "Contents" heading, or that holds three or more chapter headings,
    is a contents page: its entries stay as text in that (excluded) Contents chapter."""
    toc_pages = {items[i]["page"] for i, lvl in levels.items() if lvl == 1 and TOC_RE.match(items[i]["text"].strip())}
    per_page = Counter(items[i]["page"] for i, lvl in levels.items() if lvl == 1)
    toc_pages |= {pg for pg, n in per_page.items() if n >= 3}
    out = {}
    for i, lvl in levels.items():
        t = items[i]["text"].strip()
        if items[i]["page"] in toc_pages and not TOC_RE.match(t):
            continue
        out[i] = lvl
    # When the book numbers its chapters ("Chapter 1", "Chapter 2", …), a big un-numbered line in
    # the middle (a scanned note's title, a pull quote) is a section, not a new chapter.
    numbered = [i for i, lvl in out.items() if lvl == 1 and re.match(r"^(?:chapter|part)\s+\S", items[i]["text"].strip(), re.I)]
    if len(numbered) >= 3:
        first, last = numbered[0], numbered[-1]
        for i, lvl in list(out.items()):
            t = items[i]["text"].strip()
            if lvl == 1 and first < i < last and not CHAPTER_RE.match(t):
                out[i] = 2
    return out


def structure(extraction: dict, *, use_ai: bool = True, fallback_title: str = "Chapter 1") -> dict[str, Any]:
    pages = extraction["pages"]
    doc_body = extraction.get("body_font_size") or 11.0
    body_sizes = _page_body_sizes(pages, doc_body)
    items = _flatten(pages)
    for el in items:
        if el["type"] == "text":
            el["text"] = re.sub(r"[ \t]{2,}", " ", el["text"]).strip()
            el["html"] = re.sub(r"[ \t]{2,}", " ", el["html"]).strip()

    cands = _heading_candidates(items, body_sizes)
    levels = _assign_levels(items, cands)
    method = "typography"
    outline_matched = 0
    if extraction.get("outline"):
        levels, outline_matched = _apply_outline(items, extraction["outline"], levels)
        if outline_matched:
            method = "pdf_outline"
    ai_info: dict = {"used": False}
    if use_ai and method != "pdf_outline":
        levels, ai_info = _ai_refine(items, levels)
        if ai_info.get("used"):
            method = "typography+local_ai"

    levels = _drop_toc_entries(items, levels)
    for i, lvl in levels.items():
        items[i]["_heading"] = lvl
    merged = _merge_page_breaks(items)

    chapters: list[dict] = []
    current: dict | None = None

    def start(title: str, page: int, kind: str, detection: dict) -> dict:
        ch = {"title": title, "level": 1, "kind": kind, "include": True, "blocks": [], "pages": {page},
              "detection": detection}
        chapters.append(ch)
        return ch

    for el in items:
        lvl = el.get("_heading")
        if lvl == 1:
            title = el["text"].strip()
            kind = "back" if BACK_MATTER_RE.match(title) else ("front" if FRONT_MATTER_RE.match(title) else "chapter")
            reason = "pdf bookmark" if method == "pdf_outline" else (
                "chapter-title pattern" if CHAPTER_RE.match(title) else "large heading typography")
            current = start(title, el["page"], kind, {"method": method, "reason": reason, "page": el["page"] + 1,
                                                      "rel_size": el.get("rel_size")})
            continue
        if current is None:
            current = start("Front Matter", el["page"], "front",
                            {"method": "position", "reason": "content before the first detected chapter",
                             "page": el["page"] + 1})
        current["pages"].add(el["page"])
        if lvl == 2:
            current["blocks"].append(f"<h2>{el['html']}</h2>")
        else:
            h = _element_html(el)
            if h:
                current["blocks"].append(h)

    # Front matter that is only a title page / copyright notice is replaced by generated pages.
    for ch in chapters:
        if ch["kind"] == "front" and ch["title"] == "Front Matter":
            text = " ".join(re.sub(r"<[^>]+>", " ", b) for b in ch["blocks"])
            if len(text.split()) < 150 or COPYRIGHT_RE.search(text):
                ch["include"] = False
                ch["detection"]["note"] = ("Looks like the PDF's title/copyright page. BookPilot generates "
                                           "these from your metadata; include it if you want the original too.")
        if TOC_RE.match(ch["title"]):
            ch["include"] = False
            ch["detection"]["note"] = ("Printed table of contents with page numbers — the ebook gets a linked, "
                                       "generated TOC instead. Include it only if you need it.")

    # "Part One: Upstream" on a page of its own, followed by chapters: a part divider, not an empty chapter.
    for n, ch in enumerate(chapters):
        words = len(re.sub(r"<[^>]+>", " ", " ".join(ch["blocks"])).split())
        if (words < 20 and n + 1 < len(chapters) and ch["kind"] == "chapter"
                and re.match(r"^(?:part|book|volume)\s+\S", ch["title"].strip(), re.I)):
            ch["kind"] = "part"
            ch["detection"]["note"] = "Part divider: a title page that groups the chapters after it."

    if not any(ch["kind"] != "front" or ch["title"] != "Front Matter" for ch in chapters):
        # No headings at all: keep everything in one chapter and tell the user.
        blocks = [b for ch in chapters for b in ch["blocks"]]
        pages_all = set().union(*[ch["pages"] for ch in chapters]) if chapters else set()
        chapters = [{"title": fallback_title, "level": 1, "kind": "chapter", "include": True, "blocks": blocks,
                     "pages": pages_all, "detection": {"method": "fallback", "reason":
                     "No chapter headings were detected. Use 'Split here' in the studio to create chapters."}}]

    result = []
    for ch in chapters:
        content = sanitize_fragment("\n".join(ch["blocks"]))
        result.append({
            "title": ch["title"][:500],
            "level": ch["level"],
            "kind": ch["kind"],
            "include": ch["include"],
            "content": content,
            "source_pages": sorted(p + 1 for p in ch["pages"]),
            "detection": ch["detection"],
            "word_count": word_count(content),
        })
    info = {
        "method": method,
        "outline_entries_matched": outline_matched,
        "heading_candidates": len(cands),
        "chapters": sum(1 for c in result if c["kind"] == "chapter"),
        "sections": sum(1 for lvl in levels.values() if lvl == 2),
        "fixes": {
            "page_break_paragraphs_merged": merged,
            "whitespace_normalized": True,
        },
        "ai": ai_info,
    }
    return {"chapters": result, "info": info}


# --------------------------------------------------------------------------- suggestions
_RULES = [
    (re.compile(r"\b(\w+)\s+\1\b", re.IGNORECASE), "Repeated word", lambda m: m.group(1)),
    (re.compile(r" {2,}"), "Multiple spaces", lambda m: " "),
    (re.compile(r"\s+([,.;:!?])(?=\s|$)"), "Space before punctuation", lambda m: m.group(1)),
    (re.compile(r"([,;:])(?=[A-Za-z])"), "Missing space after punctuation", lambda m: m.group(1) + " "),
    (re.compile(r"(?<=[.!?]\s)([a-z])"), "Sentence starts with lowercase", lambda m: m.group(1).upper()),
    (re.compile(r"(?<=\s)i(?=\s)"), "Lowercase pronoun 'i'", lambda m: "I"),
]
_ALLOWED_REPEATS = {"had", "that", "do", "very", "no", "bye", "so", "really", "ha", "ho", "go"}


def rule_suggestions(paragraph_texts: list[str], language: str = "en") -> list[dict]:
    out = []
    for pi, text in enumerate(paragraph_texts):
        for rx, reason, repl in _RULES:
            if reason == "Lowercase pronoun 'i'" and language != "en":
                continue
            for m in rx.finditer(text):
                if reason == "Repeated word" and m.group(1).lower() in _ALLOWED_REPEATS:
                    continue
                if reason == "Missing space after punctuation" and re.search(r"\d[,:]\d|https?:|www\.", text[max(0, m.start() - 6):m.end() + 2]):
                    continue
                start, end = max(0, m.start() - 25), min(len(text), m.end() + 25)
                # Anchor the edit with neighbouring words so it can be located unambiguously.
                a = text.rfind(" ", 0, max(0, m.start() - 1))
                a = 0 if a < 0 else a + 1
                b = text.find(" ", m.end() + 1)
                b = len(text) if b < 0 else b
                original = text[a:b]
                replacement = text[a:m.start()] + repl(m) + text[m.end():b]
                if original == replacement:
                    continue
                out.append({
                    "paragraph": pi, "original": original, "replacement": replacement, "reason": reason,
                    "context": text[start:end], "source": "rules",
                })
                if len(out) >= 200:
                    return out
    return out


def ai_suggestions(paragraph_texts: list[str]) -> tuple[list[dict], dict]:
    """Ask the local model for *obvious* typo fixes; reject anything not found verbatim."""
    if not llm.usable():
        return [], {"used": False, "reason": "Ollama not available"}
    system = (
        "You are a careful copy editor. Find only OBVIOUS errors: misspellings, OCR mistakes (e.g. 'rn' read "
        "as 'm'), doubled words, broken punctuation. Do NOT change style, word choice or meaning. Do NOT "
        "rewrite sentences. Respond ONLY with JSON {\"suggestions\": [{\"paragraph\": <int>, \"original\": "
        "\"<exact text from the paragraph, max 60 chars>\", \"replacement\": \"<corrected text>\", \"reason\": "
        "\"<short reason>\"}]}. Return an empty list if nothing is clearly wrong."
    )
    import json as _json

    results: list[dict] = []
    batch, size = [], 0
    batches = []
    for i, t in enumerate(paragraph_texts):
        batch.append({"paragraph": i, "text": t})
        size += len(t)
        if size > 5000:
            batches.append(batch)
            batch, size = [], 0
    if batch:
        batches.append(batch)
    rejected = 0
    for b in batches[:8]:
        out = llm.chat_json(system, _json.dumps({"paragraphs": b}, ensure_ascii=False), max_tokens=1200)
        if not isinstance(out, dict):
            continue
        for s in out.get("suggestions", []) if isinstance(out.get("suggestions"), list) else []:
            try:
                pi, orig, rep = int(s["paragraph"]), str(s["original"]), str(s["replacement"])
            except (KeyError, TypeError, ValueError):
                rejected += 1
                continue
            if not (0 <= pi < len(paragraph_texts)) or not orig or orig == rep or orig not in paragraph_texts[pi]:
                rejected += 1
                continue
            if len(rep) > len(orig) * 2 + 10:  # no rewrites
                rejected += 1
                continue
            text = paragraph_texts[pi]
            k = text.find(orig)
            results.append({"paragraph": pi, "original": orig, "replacement": rep,
                            "reason": str(s.get("reason", "Suggested correction"))[:120],
                            "context": text[max(0, k - 25):k + len(orig) + 25], "source": llm.source_label()})
    return results, {"used": True, "rejected_unverifiable": rejected}
