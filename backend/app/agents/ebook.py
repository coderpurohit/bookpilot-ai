"""Agent 5 — Ebook Production (EPUB3).

Builds a reflowable EPUB3 from the approved chapters, metadata and cover:
XHTML chapter files, EPUB3 navigation document + NCX (for older readers),
landmarks, embedded images and cover, Kindle-friendly CSS.
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ebooklib import epub
from lxml import html as lhtml

from .xhtml import esc, word_count

CSS = """@charset "utf-8";
/* Kindle-friendly: relative sizes, no forced body font, no fixed widths. */
body { margin: 0; padding: 0; orphans: 2; widows: 2; }
div.cover { margin: 0; padding: 0; text-align: center; height: 100%; }
div.cover img { max-width: 100%; max-height: 100vh; height: auto; }
p { margin: 0; text-indent: 1.25em; line-height: 1.45; }
h1 + p, h2 + p, h3 + p, h4 + p, figure + p, table + p, blockquote + p, hr + p, p.noindent { text-indent: 0; }
h1.part-title { font-size: 2em; font-weight: bold; text-align: center; margin: 35% 0 0 0; page-break-before: always; }
h1.chapter-title { font-size: 1.6em; font-weight: bold; text-align: center; margin: 2.5em 0 1.5em 0;
  page-break-before: always; line-height: 1.25; }
h2 { font-size: 1.25em; font-weight: bold; margin: 1.6em 0 0.6em 0; line-height: 1.3; page-break-after: avoid; }
h3 { font-size: 1.1em; font-weight: bold; margin: 1.3em 0 0.5em 0; page-break-after: avoid; }
h4 { font-size: 1em; font-weight: bold; font-style: italic; margin: 1.1em 0 0.4em 0; }
blockquote { margin: 1em 1.5em; font-style: italic; }
figure { margin: 1.2em 0; text-align: center; page-break-inside: avoid; }
figure img, img { max-width: 100%; height: auto; }
figcaption { font-size: 0.85em; font-style: italic; margin-top: 0.4em; text-indent: 0; }
table { border-collapse: collapse; margin: 1em auto; font-size: 0.9em; }
th, td { border: 1px solid #888; padding: 0.25em 0.5em; text-align: left; vertical-align: top; }
th { font-weight: bold; }
hr { border: 0; border-top: 1px solid #999; margin: 1.5em 25%; }
ul, ol { margin: 0.6em 0 0.6em 1.5em; }
.titlepage { text-align: center; margin-top: 30%; }
.titlepage h1 { font-size: 2em; margin-bottom: 0.4em; text-indent: 0; }
.titlepage .subtitle { font-size: 1.2em; font-style: italic; text-indent: 0; margin-bottom: 2.5em; }
.titlepage .author { font-size: 1.2em; text-indent: 0; }
.copyright { margin-top: 40%; font-size: 0.85em; }
.copyright p { text-indent: 0; margin-bottom: 0.8em; }
"""

LANG_NAMES = {"en": "English", "es": "Spanish", "fr": "French", "de": "German", "it": "Italian",
              "pt": "Portuguese", "nl": "Dutch", "ja": "Japanese"}


def fingerprint(chapters: list[dict], meta: dict, cover_id: str | None) -> str:
    payload = {
        "chapters": [{k: c.get(k) for k in ("id", "position", "title", "level", "kind", "include", "content")}
                     for c in chapters],
        "meta": {k: v for k, v in meta.items() if k not in ("approved", "approved_at", "updated_at", "suggestions")},
        "cover": cover_id,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


def _author_name(meta: dict) -> str:
    return " ".join(x for x in (meta.get("author_prefix"), meta.get("author_first"), meta.get("author_middle"),
                                meta.get("author_last")) if x).strip()


def _file_as(meta: dict) -> str:
    last, first = (meta.get("author_last") or "").strip(), (meta.get("author_first") or "").strip()
    return f"{last}, {first}".strip(", ") if last else first


def _xhtml_doc(title: str, body: str, lang: str, epub_type: str | None = None) -> str:
    et = f' epub:type="{epub_type}"' if epub_type else ""
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE html>\n'
        f'<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="{lang}" '
        f'xml:lang="{lang}"><head><title>{esc(title)}</title>'
        '<link rel="stylesheet" type="text/css" href="style/book.css"/></head>'
        f"<body><section{et}>{body}</section></body></html>"
    )


def _add_section_ids(content: str, prefix: str) -> tuple[str, list[tuple[str, str]]]:
    """Give each h2 an id so the TOC can link to sub-sections."""
    sections: list[tuple[str, str]] = []
    counter = 0

    def repl(m: re.Match) -> str:
        nonlocal counter
        counter += 1
        sid = f"{prefix}-s{counter}"
        inner = m.group(2)
        text = re.sub(r"<[^>]+>", "", inner).strip()
        sections.append((sid, lhtml.fromstring(f"<span>{text}</span>").text_content() if text else f"Section {counter}"))
        return f'<h2 id="{sid}">{inner}</h2>'

    content = re.sub(r"<h2(\s[^>]*)?>(.*?)</h2>", repl, content, flags=re.S)
    return content, sections


def build_epub(*, out_path: Path, project_id: str, chapters: list[dict], meta: dict, cover_path: Path | None,
               images_dir: Path, log: list[str]) -> dict[str, Any]:
    lang = meta.get("language") or "en"
    title = (meta.get("title") or "Untitled").strip()
    subtitle = (meta.get("subtitle") or "").strip()
    author = _author_name(meta) or "Unknown Author"
    book = epub.EpubBook()
    ident = f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_URL, f'bookpilot:{project_id}')}"
    book.set_identifier(ident)
    book.set_title(title)
    book.set_language(lang)
    book.add_author(author, file_as=_file_as(meta) or author, role="aut", uid="creator")
    for i, c in enumerate(meta.get("contributors") or []):
        name = " ".join(x for x in (c.get("first"), c.get("last")) if x).strip()
        if name:
            role = {"Editor": "edt", "Illustrator": "ill", "Translator": "trl", "Foreword": "aui",
                    "Introduction": "aui", "Narrator": "nrt", "Photographer": "pht"}.get(c.get("role"), "ctb")
            book.add_author(name, role=role, uid=f"contrib{i}")
    if meta.get("description"):
        book.add_metadata("DC", "description", re.sub(r"<[^>]+>", " ", meta["description"]).strip())
    if meta.get("publisher"):
        book.add_metadata("DC", "publisher", meta["publisher"])
    year = meta.get("publication_year") or str(datetime.now(timezone.utc).year)
    book.add_metadata("DC", "date", datetime.now(timezone.utc).strftime("%Y-%m-%d"))
    if subtitle:
        book.add_metadata(None, "meta", subtitle, {"property": "dcterms:alternative"})
    for kw in meta.get("keywords") or []:
        book.add_metadata("DC", "subject", kw)
    book.add_metadata(None, "meta", "", {"name": "generator", "content": "BookPilot AI"})
    log.append(f"Metadata: '{title}' by {author}, language={lang}")

    css = epub.EpubItem(uid="css", file_name="style/book.css", media_type="text/css", content=CSS.encode())
    book.add_item(css)

    cover_page = None
    if cover_path and cover_path.exists():
        # Cover image item + an explicit cover page that scales the image to the screen
        # (EbookLib's default page uses height:100% without a sized container).
        book.set_cover("images/cover.jpg", cover_path.read_bytes(), create_page=False)
        cover_page = epub.EpubHtml(uid="cover", title="Cover", file_name="cover.xhtml", lang=lang)
        cover_page.content = (
            '<div class="cover"><img src="images/cover.jpg" alt="Cover: ' + esc(title) + '"/></div>'
        ).encode()
        cover_page.add_item(css)
        cover_page.properties = []
        book.add_item(cover_page)
        log.append(f"Cover embedded ({cover_path.stat().st_size // 1024} KB)")
    else:
        log.append("WARNING: no cover selected — EPUB built without an embedded cover")

    # Title page
    tp_body = f'<div class="titlepage"><h1>{esc(title)}</h1>'
    if subtitle:
        tp_body += f'<p class="subtitle">{esc(subtitle)}</p>'
    tp_body += f'<p class="author">{esc(author)}</p></div>'
    titlepage = epub.EpubHtml(uid="titlepage", title="Title Page", file_name="titlepage.xhtml", lang=lang)
    titlepage.content = _xhtml_doc("Title Page", tp_body, lang, "titlepage")
    titlepage.add_item(css)
    book.add_item(titlepage)

    # Copyright page
    holder = meta.get("copyright_holder") or author
    cp = [f"<p>Copyright © {esc(year)} {esc(holder)}</p>", "<p>All rights reserved.</p>"]
    if meta.get("publisher"):
        cp.append(f"<p>Published by {esc(meta['publisher'])}</p>")
    if meta.get("edition"):
        cp.append(f"<p>Edition {esc(str(meta['edition']))}</p>")
    copyright_page = epub.EpubHtml(uid="copyright", title="Copyright", file_name="copyright.xhtml", lang=lang)
    copyright_page.content = _xhtml_doc("Copyright", f'<div class="copyright">{"".join(cp)}</div>', lang,
                                        "copyright-page")
    copyright_page.add_item(css)
    book.add_item(copyright_page)

    included = [c for c in sorted(chapters, key=lambda c: c["position"]) if c.get("include", True)]
    used_images: set[str] = set()
    toc: list = []
    spine_items = []
    total_words = 0
    first_text_item = None
    for n, ch in enumerate(included, start=1):
        fname = f"chap_{n:03d}.xhtml"
        content, sections = _add_section_ids(ch.get("content") or "", f"c{n}")
        used_images.update(re.findall(r'src="images/([^"]+)"', content))
        epub_type = {"front": "frontmatter", "back": "backmatter", "part": "part"}.get(ch.get("kind"), "chapter")
        h_cls = "part-title" if ch.get("kind") == "part" else "chapter-title"
        body = f'<h1 class="{h_cls}" id="c{n}">{esc(ch["title"])}</h1>\n{content}'
        item = epub.EpubHtml(uid=f"chap{n}", title=ch["title"], file_name=fname, lang=lang)
        item.content = _xhtml_doc(ch["title"], body, lang, epub_type)
        item.add_item(css)
        book.add_item(item)
        spine_items.append(item)
        words = word_count(ch.get("content") or "")
        total_words += words
        if first_text_item is None and ch.get("kind") == "chapter":
            first_text_item = item
        if sections:
            toc.append((epub.Section(ch["title"], href=fname),
                        [epub.Link(f"{fname}#{sid}", stitle, sid) for sid, stitle in sections]))
        else:
            toc.append(epub.Link(fname, ch["title"], f"chap{n}"))
        log.append(f"Chapter {n}: '{ch['title']}' — {words} words, {len(sections)} sub-sections")

    missing_images = []
    for img in sorted(used_images):
        p = images_dir / img
        if not p.exists():
            missing_images.append(img)
            continue
        mt = "image/jpeg" if img.lower().endswith((".jpg", ".jpeg")) else "image/png"
        book.add_item(epub.EpubItem(uid=f"img_{hashlib.md5(img.encode()).hexdigest()[:10]}",
                                    file_name=f"images/{img}", media_type=mt, content=p.read_bytes()))
    log.append(f"Images embedded: {len(used_images) - len(missing_images)}"
               + (f"; MISSING: {', '.join(missing_images)}" if missing_images else ""))

    book.toc = toc
    book.add_item(epub.EpubNcx())
    nav = epub.EpubNav(title="Contents")
    nav.add_item(css)
    book.add_item(nav)
    book.spine = ([cover_page] if cover_page else []) + [titlepage, copyright_page, "nav"] + spine_items
    start = first_text_item or (spine_items[0] if spine_items else titlepage)
    book.guide = [{"type": "toc", "href": "nav.xhtml", "title": "Contents"},
                  {"type": "text", "href": start.file_name, "title": "Start"}]
    if cover_page:
        book.guide.insert(0, {"type": "cover", "href": "cover.xhtml", "title": "Cover"})
    out_path.parent.mkdir(parents=True, exist_ok=True)
    epub.write_epub(str(out_path), book, {"epub3_landmark": True, "epub3_pages": False, "play_order": {"enabled": True}})
    log.append(f"EPUB written: {out_path.name} ({out_path.stat().st_size // 1024} KB)")
    return {
        "chapter_count": len(included),
        "word_count": total_words,
        "missing_images": missing_images,
        "identifier": ident,
        "language_name": LANG_NAMES.get(lang, lang),
    }
