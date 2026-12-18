"""Sanitize chapter HTML into a safe, EPUB-valid XHTML fragment."""
from __future__ import annotations

import html as htmllib
import re

from lxml import etree
from lxml import html as lhtml

ALLOWED = {
    "p": set(), "h2": {"id"}, "h3": {"id"}, "h4": {"id"}, "em": set(), "strong": set(), "br": set(),
    "ul": set(), "ol": set(), "li": set(), "blockquote": set(), "table": set(), "thead": set(), "tbody": set(),
    "tr": set(), "th": {"colspan", "rowspan"}, "td": {"colspan", "rowspan"}, "figure": set(), "figcaption": set(),
    "img": {"src", "alt"}, "a": {"href"}, "hr": set(), "sup": set(), "sub": set(), "u": set(), "s": set(),
    "pre": set(), "code": set(),
}
RENAME = {"b": "strong", "i": "em", "h1": "h2", "h5": "h4", "h6": "h4", "strike": "s", "del": "s"}
BLOCK = {"p", "h2", "h3", "h4", "ul", "ol", "blockquote", "table", "figure", "hr", "pre"}
DROP_WITH_CONTENT = {"script", "style", "iframe", "object", "embed", "head", "title", "meta", "link", "form",
                     "input", "button", "select", "textarea", "svg", "math", "noscript", "template"}
_IMG_SRC = re.compile(r"(?:^|/)images/([A-Za-z0-9_.-]+)$")


def _clean(el: etree._Element) -> None:
    for child in list(el):
        if not isinstance(child.tag, str):  # comments / processing instructions
            _remove_keep_tail(child)
            continue
        tag = child.tag.lower()
        if tag in DROP_WITH_CONTENT:
            _remove_keep_tail(child)
            continue
        tag = RENAME.get(tag, tag)
        if tag == "div":
            tag = "p" if not any(isinstance(c.tag, str) and c.tag.lower() in BLOCK | {"div"} for c in child) else "div"
        child.tag = tag
        _clean(child)
        if tag not in ALLOWED:
            child.drop_tag() if hasattr(child, "drop_tag") else _unwrap(child)
            continue
        for attr in list(child.attrib):
            if attr not in ALLOWED[tag]:
                del child.attrib[attr]
        if tag == "img":
            m = _IMG_SRC.search(child.get("src", ""))
            if not m:
                _remove_keep_tail(child)
                continue
            child.set("src", f"images/{m.group(1)}")
            child.set("alt", child.get("alt", ""))
        if tag == "a":
            href = child.get("href", "")
            if not (href.startswith(("http://", "https://", "mailto:")) or href.startswith("#")):
                _unwrap(child)


def _unwrap(el: etree._Element) -> None:
    parent = el.getparent()
    if parent is None:
        return
    idx = parent.index(el)
    text = el.text or ""
    if idx == 0:
        parent.text = (parent.text or "") + text
    else:
        prev = parent[idx - 1]
        prev.tail = (prev.tail or "") + text
    for i, c in enumerate(list(el)):
        parent.insert(idx + i, c)
    last_idx = idx + len(el) - 1 if len(el) else None
    tail = el.tail or ""
    parent.remove(el)
    if tail:
        if last_idx is not None and last_idx >= 0 and last_idx < len(parent):
            parent[last_idx].tail = (parent[last_idx].tail or "") + tail
        elif idx > 0:
            parent[idx - 1].tail = (parent[idx - 1].tail or "") + tail
        else:
            parent.text = (parent.text or "") + tail


def _remove_keep_tail(el: etree._Element) -> None:
    parent = el.getparent()
    if parent is None:
        return
    tail = el.tail
    prev = el.getprevious()
    parent.remove(el)
    if tail:
        if prev is not None:
            prev.tail = (prev.tail or "") + tail
        else:
            parent.text = (parent.text or "") + tail


def sanitize_fragment(fragment: str) -> str:
    """Return a well-formed XHTML fragment containing only allowed markup."""
    fragment = (fragment or "").strip()
    if not fragment:
        return ""
    root = lhtml.fragment_fromstring(fragment, create_parent="div")
    _clean(root)
    # flatten nested divs into the root
    for d in list(root.iter("div")):
        if d is not root:
            _unwrap(d)
    # wrap stray inline text/elements at root level in <p>
    out = etree.Element("div")
    current: etree._Element | None = None

    def para() -> etree._Element:
        nonlocal current
        if current is None:
            current = etree.SubElement(out, "p")
        return current

    if root.text and root.text.strip():
        para().text = root.text.strip()
    for child in list(root):
        tail = child.tail
        child.tail = None
        if child.tag in BLOCK:
            current = None
            out.append(child)
        elif child.tag == "br" and current is None:
            pass
        else:
            para().append(child)
        if tail and tail.strip():
            p = para()
            if len(p):
                p[-1].tail = (p[-1].tail or "") + tail
            else:
                p.text = (p.text or "") + tail
    # drop empty paragraphs
    for p in list(out.iter("p")):
        if not (p.text or "").strip() and len(p) == 0:
            out.remove(p) if p.getparent() is out else p.getparent().remove(p)
    parts = [etree.tostring(c, method="xml", encoding="unicode") for c in out]
    return "\n".join(parts)


def text_of(fragment: str) -> str:
    if not fragment.strip():
        return ""
    # Keep block boundaries as spaces: "<h2>Step</h2><p>In the…" must read "Step In the…", not "StepIn".
    fragment = re.sub(r"(</(?:p|h[1-6]|li|div|blockquote|tr|td|th|figcaption|pre)>|<br\s*/?>)", r"\1 ", fragment,
                      flags=re.I)
    root = lhtml.fragment_fromstring(fragment, create_parent="div")
    return re.sub(r"\s+", " ", root.text_content()).strip()


def word_count(fragment: str) -> int:
    return len(text_of(fragment).split())


def paragraphs(fragment: str) -> list[str]:
    """Plain-text blocks, used for original-vs-edited comparison."""
    if not fragment.strip():
        return []
    root = lhtml.fragment_fromstring(fragment, create_parent="div")
    blocks = []
    for el in root:
        if isinstance(el.tag, str):
            t = re.sub(r"\s+", " ", el.text_content()).strip()
            if el.tag == "figure" and not t:
                img = el.find(".//img")
                t = f"[image: {img.get('src')}]" if img is not None else "[figure]"
            if t:
                blocks.append(t)
    return blocks


def esc(text: str) -> str:
    return htmllib.escape(text, quote=False)
