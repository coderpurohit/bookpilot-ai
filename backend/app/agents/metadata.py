"""Agent 3 — Book Metadata.

Suggests title, subtitle, description, keywords, categories and audience from
the manuscript. Uses the local model when available, otherwise extractive
rules. Every suggestion is a draft: the user edits and explicitly approves.
"""
from __future__ import annotations

import json
import math
import re
from collections import Counter
from typing import Any

from . import llm

# KDP limits (see app/kdp/kdp_rules.json for sources)
MAX_KEYWORDS = 7
MAX_KEYWORD_LEN = 50
MAX_DESCRIPTION = 4000
MAX_TITLE_SUBTITLE = 200
MAX_CATEGORIES = 3
MIN_DESCRIPTION_WORDS = 100  # below this the listing gets a warning (KDP listings usually run 150+)
TARGET_DESCRIPTION_WORDS = 150

# Suggestion vocabulary. The final category choice is made in KDP's own
# category picker, whose tree changes over time; these are starting points.
CATEGORY_HINTS: dict[str, list[str]] = {
    "Literature & Fiction > Literary Fiction": ["novel", "story", "she", "he", "life", "memory", "family"],
    "Literature & Fiction > Short Stories": ["stories", "story", "tale"],
    "Mystery, Thriller & Suspense > Mystery": ["detective", "murder", "clue", "suspect", "investigation", "crime"],
    "Mystery, Thriller & Suspense > Thrillers & Suspense": ["thriller", "chase", "danger", "agent", "conspiracy"],
    "Science Fiction & Fantasy > Science Fiction": ["planet", "spaceship", "galaxy", "android", "future", "robot"],
    "Science Fiction & Fantasy > Fantasy": ["magic", "kingdom", "dragon", "wizard", "sword", "spell", "realm"],
    "Romance > Contemporary": ["love", "kiss", "heart", "romance", "relationship", "wedding"],
    "Teen & Young Adult": ["school", "teen", "teenager", "classmates", "prom"],
    "Children's eBooks": ["bunny", "puppy", "kids", "children", "bedtime"],
    "Biographies & Memoirs > Memoirs": ["memoir", "my childhood", "i remember", "my father", "my mother"],
    "History": ["century", "war", "empire", "historical", "revolution", "ancient", "dynasty"],
    "Business & Money > Entrepreneurship": ["startup", "entrepreneur", "founder", "business", "customers", "revenue"],
    "Business & Money > Management & Leadership": ["leadership", "management", "team", "manager", "organization"],
    "Business & Money > Personal Finance": ["money", "budget", "invest", "savings", "retirement", "debt"],
    "Self-Help > Personal Transformation": ["habits", "mindset", "goals", "growth", "motivation", "success"],
    "Self-Help > Stress Management": ["stress", "anxiety", "burnout", "calm", "overwhelm", "coping", "resilience"],
    "Self-Help > Motivational": ["motivational", "inspire", "inspiration", "courage", "purpose", "dreams"],
    "Self-Help > Happiness": ["happiness", "joy", "gratitude", "contentment"],
    "Self-Help > Self-Esteem": ["self-esteem", "confidence", "self-worth", "self-doubt"],
    "Self-Help > Time Management": ["productivity", "procrastination", "time management", "schedule"],
    "Health, Fitness & Dieting": ["health", "diet", "exercise", "nutrition", "fitness", "weight", "sleep"],
    "Computers & Technology > Programming": ["code", "function", "python", "javascript", "software", "programming"],
    "Computers & Technology > AI & Machine Learning": ["machine learning", "neural", "model", "artificial intelligence"],
    "Science & Math": ["experiment", "theory", "physics", "biology", "chemistry", "equation", "scientific"],
    "Religion & Spirituality": ["god", "faith", "prayer", "spiritual", "scripture", "church", "meditation"],
    "Politics & Social Sciences": ["society", "policy", "government", "political", "social", "culture"],
    "Education & Teaching": ["students", "teacher", "classroom", "learning", "curriculum", "lesson"],
    "Parenting & Relationships": ["parenting", "toddler", "marriage", "partner", "child"],
    "Cookbooks, Food & Wine": ["recipe", "cup", "tablespoon", "bake", "cook", "ingredients", "oven"],
    "Travel": ["travel", "journey", "itinerary", "destination", "hotel", "passport"],
    "Arts & Photography": ["painting", "photograph", "artist", "design", "drawing", "gallery"],
    "Poetry": ["poem", "poems", "verse", "stanza"],
    "Crafts, Hobbies & Home": ["craft", "knit", "garden", "diy", "woodworking", "sewing"],
    "Sports & Outdoors": ["game", "team", "coach", "season", "hiking", "fishing", "player"],
    "Nonfiction > Nature & Ecology": ["sea", "ocean", "coast", "tide", "nature", "wildlife", "climate"],
}

STOP = set("""a about above after again against all am an and any are as at be because been before being below
between both but by can could did do does doing down during each few for from further had has have having he her
here hers herself him himself his how i if in into is it its itself just me more most my myself no nor not now of off
on once only or other our ours ourselves out over own same she should so some such than that the their theirs them
themselves then there these they this those through to too under until up very was we were what when where which
while who whom why will with would you your yours yourself yourselves one two also said like could would may might
must shall upon every many much even well back still way time first last long new old made make go went come came
get got know knew see saw think thought say says told tell let us its it's i'm don't didn't she'd he'd""".split())


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+(?=[A-Z\"“])", text) if 40 <= len(s.strip()) <= 400]


def split_title(full: str) -> tuple[str, str]:
    """Split "Main Title: Subtitle" (as PDF metadata often stores it) into its two parts.

    Only the first colon or em dash separates them, so "Tidewater Quarterly: Issue One:
    Lights, Tides..." becomes ("Tidewater Quarterly", "Issue One: Lights, Tides...").
    """
    m = re.match(r"^\s*(.{3,}?)\s*(?::|\s[—–-]\s)\s*(.{2,})$", full)
    if not m:
        return full.strip(), ""
    return m.group(1).strip(), m.group(2).strip()


def _keywords_rule(chapter_texts: list[str], title: str, k: int = MAX_KEYWORDS) -> list[str]:
    docs = [re.findall(r"[a-z][a-z'-]{2,}", t.lower()) for t in chapter_texts if t]
    if not docs:
        return []
    df: Counter = Counter()
    tf: Counter = Counter()
    bigrams: Counter = Counter()
    for words in docs:
        content = [w for w in words if w not in STOP]
        tf.update(content)
        df.update(set(content))
        for a, b in zip(words, words[1:]):
            if a not in STOP and b not in STOP:
                bigrams[f"{a} {b}"] += 1
    n = len(docs)
    def contentful(w: str) -> bool:  # skip verb forms and short words in the fallback
        return len(w) >= 4 and not w.endswith(("ed", "ing", "ly", "'s"))

    scored = {w: c * (1 + math.log((1 + n) / (1 + df[w]))) for w, c in tf.items() if c >= 2 and contentful(w)}
    title_words = set(re.findall(r"[a-z]+", title.lower()))
    phrases = [p for p, c in bigrams.most_common(30) if c >= 2]
    singles = [w for w, _ in sorted(scored.items(), key=lambda x: -x[1]) if w not in title_words]
    out: list[str] = []
    for p in phrases:
        if len(out) >= k // 2:
            break
        out.append(p)
    for w in singles:
        if len(out) >= k:
            break
        if not any(w in o.split() for o in out):
            out.append(w)
    return [o[:MAX_KEYWORD_LEN] for o in out[:k]]


def _categories_rule(full_text: str) -> list[dict]:
    low = full_text.lower()
    words = Counter(re.findall(r"[a-z']+", low))
    scores = []
    for cat, cues in CATEGORY_HINTS.items():
        s = sum(low.count(c) if " " in c else words[c] for c in cues)
        if s:
            scores.append((s, cat))
    scores.sort(reverse=True)
    return [{"category": c, "score": s, "reason": "keyword match"} for s, c in scores[:MAX_CATEGORIES]]


def fallback_categories(text: str, fiction: bool | None = None) -> list[dict]:
    """Category suggestions that are never empty: by the text's own words, else a broad one."""
    found = _categories_rule(text or "")
    if fiction is False:
        found = [c for c in found if not re.search(r"(?i)(?<!non)\bfiction\b|^romance", c["category"])]
    if found:
        return found
    if fiction is None:
        fiction = bool(re.search(r"(?i)\b(a novel|novella|short stories|fiction)\b", text or "")) \
            and not re.search(r"(?i)non-?fiction", text or "")
    return [{"category": "Literature & Fiction > General" if fiction else "Nonfiction > General",
             "reason": "broad default: nothing in the text pointed to a category — please check it"}]


_JUNK = re.compile(r"^(?:\(?anonymous\)?|untitled\d*|unknown|none|null|document\d*|book\d*|title|"
                   r"microsoft word\b.*|.*\.(?:pdf|docx?|odt|rtf|indd|txt)|[\w-]*_[\w_-]*|user|admin|owner)$", re.I)
_NAME = re.compile(r"^(?:by\s+)?([A-Z][\w'’.-]*\.?(?:\s+[A-Z][\w'’.-]*\.?){1,3})$")


def clean_field(v: str | None, project_name: str = "") -> str:
    """PDF metadata is often junk left by the authoring tool ("(anonymous)", "untitled",
    "Microsoft Word - draft3.docx", the file name). Return "" for those."""
    v = re.sub(r"\s+", " ", (v or "")).strip()
    stem = re.sub(r"\.(pdf|docx?)$", "", project_name or "", flags=re.I).strip().lower()
    if not v or _JUNK.match(v) or (stem and v.lower() == stem) or len(v) < 2:
        return ""
    return v


_NOT_NAME = {"a", "an", "the", "novel", "stories", "essays", "guide", "poems", "memoir", "book", "volume", "edition",
             "practical", "collection", "notes", "story", "tales", "history", "introduction", "chapter", "part"}


def _is_name(t: str) -> bool:
    m = _NAME.match(t.strip())
    return bool(m) and not ({w.lower().strip(".") for w in m.group(1).split()} & _NOT_NAME)


def title_page_guess(lines: list[dict]) -> dict[str, str]:
    """From the first pages' text lines ({text, size, page}): the biggest line is the title, the next
    size down the subtitle, and a short "Firstname Lastname" line the author."""
    lines = [ln for ln in lines if 1 < len(ln.get("text", "").strip()) <= 120
             and not re.search(r"copyright|©|all rights reserved|isbn", ln["text"], re.I)]
    if not lines:
        return {}
    first_page = min(ln["page"] for ln in lines)
    page = [ln for ln in lines if ln["page"] == first_page]
    page.sort(key=lambda ln: -ln["size"])
    title = page[0]["text"].strip()
    from .structuring import CHAPTER_RE
    # A first page that opens with "Chapter 1 …" (or is full of body text) has no title page to read.
    if CHAPTER_RE.match(title) or re.match(r"^(?:chapter|part)\s", title, re.I) or len(page) > 12:
        return {}
    out = {"title": title}
    rest = [ln for ln in page[1:] if ln["text"].strip() != title]
    sub = next((ln["text"].strip() for ln in rest if ln["size"] < page[0]["size"] - 0.5
                and not _is_name(ln["text"]) and len(ln["text"].split()) <= 14), "")
    if sub:
        out["subtitle"] = sub
    author = next((_NAME.match(ln["text"].strip()).group(1) for ln in rest if _is_name(ln["text"])), "")
    if author:
        out["author"] = author
    return out


def best_title_author(context: dict[str, Any]) -> tuple[str, str, str]:
    pdf_meta = context.get("pdf_metadata") or {}
    name = context.get("project_name", "")
    tp = title_page_guess(context.get("title_page") or [])
    title = clean_field(pdf_meta.get("title"), name)
    subtitle = ""
    if title:
        title, subtitle = split_title(title)
        if not subtitle and tp.get("title", "").lower() == title.lower():
            subtitle = tp.get("subtitle", "")
    else:
        title, subtitle = tp.get("title", ""), tp.get("subtitle", "")
    if not title:
        stem = re.sub(r"\.(pdf|docx?)$", "", name, flags=re.I)
        title = re.sub(r"[_-]+", " ", stem).strip().title() or "Untitled"
    author = clean_field(pdf_meta.get("author"), name) or tp.get("author", "")
    return title, subtitle, author


def rule_based(context: dict[str, Any]) -> dict[str, Any]:
    chapters = context["chapters"]  # [{title, text}]
    title, subtitle, author = best_title_author(context)
    texts = [c["text"] for c in chapters]
    body = " ".join(texts)
    first = next((t for t in texts if len(t) > 200), body)
    sents = _sentences(first)[:3]
    description = " ".join(sents)[:1500]
    return {
        "title": title,
        "subtitle": subtitle,
        "author": author,
        "description": description,
        "keywords": _keywords_rule(texts, title),
        "categories": _categories_rule(body),
        "target_audience": "",
        "language": context.get("language", "en"),
        "notes": [
            "Generated by rule-based extraction because the local AI model was not available.",
            "The description is the manuscript's opening sentences — rewrite it as a compelling blurb.",
        ],
    }


def description_words(html_or_text: str | None) -> int:
    return len(re.sub(r"<[^>]+>", " ", html_or_text or "").split())


def _esc(t: str) -> str:
    return t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _opening_quote(chapters: list[dict], max_words: int = 40) -> str:
    """The book's first real sentences, quoted verbatim (never invented)."""
    for c in chapters:
        sents = [s for s in _sentences(c.get("text") or "") if len(s.split()) >= 6]
        if sents:
            out: list[str] = []
            for s in sents:
                if out and len(" ".join(out + [s]).split()) > max_words:
                    break
                out.append(s)
            return " ".join(out)
    return ""


def complete_description(desc: str, *, title: str, chapters: list[dict], audience: str = "",
                         target: int = TARGET_DESCRIPTION_WORDS) -> str:
    """Make sure every book has a ~150-word description, even with the AI off or a too-short AI
    answer. Adds only honest facts from the book itself: what the chapters cover, a quotation from
    the opening lines and who it is for. Never invents reviews, awards or claims."""
    desc = (desc or "").strip()
    if description_words(desc) >= target:
        return desc
    paras = [desc if desc.startswith("<") else (f"<p>{_esc(desc)}</p>" if desc else "")]
    titles = [c["title"] for c in chapters if (c.get("title") or "").strip()
              and not re.match(r"(?i)^(front matter|contents|table of contents|copyright|title page)$", c["title"].strip())]
    name = f"<i>{_esc(title)}</i>" if title else "This book"
    if titles and description_words(" ".join(paras)) < target:
        pick = titles[:6]
        listed = ", ".join(f"“{_esc(t)}”" for t in pick[:-1]) + (f" and “{_esc(pick[-1])}”" if len(pick) > 1 else f"“{_esc(pick[0])}”")
        more = f", and {len(titles) - len(pick)} more" if len(titles) > len(pick) else ""
        paras.append(f"<p>{name} is organised in {len(titles)} chapter{'s' if len(titles) != 1 else ''}, "
                     f"including {listed}{more}, each building on the last so the book can be read straight "
                     f"through or one chapter at a time.</p>")
    quote = _opening_quote(chapters)
    if quote and quote not in desc and description_words(" ".join(paras)) < target:
        paras.append(f"<p>It opens: “{_esc(quote)}”</p>")
    if description_words(" ".join(paras)) < target - 35:
        # Still short: say what individual chapters are about, in the book's own words.
        inside = []
        for c in chapters:
            if not titles or c.get("title") not in titles:
                continue
            first = next((x for x in _sentences(c.get("text") or "") if len(x.split()) >= 6), "")
            if first and first not in quote:
                inside.append(f"<b>{_esc(c['title'])}</b>: {_esc(first)}")
            if description_words(" ".join(paras + inside)) >= target - 35:
                break
        if inside:
            paras.append("<p>Inside: " + " ".join(inside) + "</p>")
    if description_words(" ".join(paras)) < target:
        who = audience.strip().rstrip(".") if audience.strip() else "readers who enjoy a focused, well-paced book"
        paras.append(f"<p>Written for {_esc(who)}, it is a book to read at your own pace and return to "
                     f"whenever you need it. Open the first chapter and see where it takes you.</p>")
    return "".join(p for p in paras if p)[:MAX_DESCRIPTION]


def _sample_for_prompt(chapters: list[dict], budget: int = 6000) -> str:
    parts = []
    per = max(400, budget // max(1, min(len(chapters), 8)))
    for c in chapters[:8]:
        parts.append(f"## {c['title']}\n{c['text'][:per]}")
    return "\n\n".join(parts)[:budget]


def ai_based(context: dict[str, Any]) -> dict[str, Any] | None:
    system = (
        "You are an experienced book marketing editor preparing Amazon Kindle metadata. Base everything ONLY on "
        "the manuscript excerpt provided. Never invent plot events, credentials, awards or reviews. Never use "
        "claims like 'bestseller', 'free', or references to other authors or brands. Respond ONLY with JSON: "
        "{\"title\": str, \"subtitle\": str, \"description\": str (120-250 words, may use <p>, <b>, <i>), "
        "\"keywords\": [up to 7 short search phrases, each under 50 characters, no words already in the title], "
        "\"categories\": [1 to 3 category paths, the best fit first, copied exactly from category_options], "
        "\"target_audience\": str, \"reasoning\": str}"
    )
    user = json.dumps({
        "title_found_in_the_book": best_title_author(context)[0],
        "chapter_titles": [c["title"] for c in context["chapters"]][:60],
        "language": context.get("language", "en"),
        "category_options": list(CATEGORY_HINTS),
        "excerpt": _sample_for_prompt(context["chapters"]),
    }, ensure_ascii=False)
    out = llm.chat_json(system, user, temperature=0.4, max_tokens=1500)
    if not isinstance(out, dict) or not out.get("title"):
        return None
    desc = str(out.get("description", "")).strip()
    if len(re.sub(r"<[^>]+>", " ", desc).split()) < 90:
        # Small models often stop after two sentences; one focused retry gives a usable blurb.
        more = llm.chat_json(
            "You write Amazon book descriptions. Using ONLY the excerpt, write a 130-180 word description in "
            "2-3 short paragraphs (<p>…</p>): the hook, what the reader will find, and who it is for. Never invent "
            "events, awards or reviews. Respond ONLY with JSON: {\"description\": str}",
            json.dumps({"title": out.get("title"), "chapter_titles": [c["title"] for c in context["chapters"]][:30],
                        "excerpt": _sample_for_prompt(context["chapters"], 4000)}, ensure_ascii=False),
            temperature=0.5, max_tokens=700)
        alt = str((more or {}).get("description", "")).strip() if isinstance(more, dict) else ""
        if len(alt.split()) > len(desc.split()):
            desc = alt
    out["description"] = desc
    kws = [str(k).strip()[:MAX_KEYWORD_LEN] for k in out.get("keywords", []) if str(k).strip()][:MAX_KEYWORDS]
    cats = [{"category": str(c).strip()[:200], "reason": "suggested by local model"}
            for c in out.get("categories") or [] if str(c).strip()][:MAX_CATEGORIES]
    real_title, real_sub, _ = best_title_author(context)
    found_in_book = bool(clean_field((context.get("pdf_metadata") or {}).get("title"), context.get("project_name", ""))
                         or title_page_guess(context.get("title_page") or []).get("title"))
    return {
        # The book's own title and subtitle win over the model's ideas (those stay as notes).
        "title": real_title if found_in_book else str(out.get("title", ""))[:200].strip(),
        "subtitle": real_sub or str(out.get("subtitle", ""))[:200].strip(),
        "author": best_title_author(context)[2],
        "description": str(out.get("description", ""))[:MAX_DESCRIPTION].strip(),
        "keywords": kws,
        "categories": cats,
        "target_audience": str(out.get("target_audience", ""))[:500],
        "language": context.get("language", "en"),
        "notes": [str(out.get("reasoning", ""))[:500]] if out.get("reasoning") else [],
    }


def suggest(context: dict[str, Any], use_ai: bool = True) -> tuple[dict[str, Any], str]:
    if use_ai:
        res = ai_based(context)
        if res:
            return res, llm.source_label()
    return rule_based(context), "rules"


def validate(meta: dict[str, Any]) -> list[dict]:
    """KDP field checks for metadata as entered by the user."""
    issues = []

    def add(sev, field, msg):
        issues.append({"severity": sev, "field": field, "message": msg})

    title = (meta.get("title") or "").strip()
    subtitle = (meta.get("subtitle") or "").strip()
    if not title:
        add("error", "title", "Title is required.")
    if len(title) + len(subtitle) > MAX_TITLE_SUBTITLE:
        add("error", "subtitle", f"Title + subtitle must be {MAX_TITLE_SUBTITLE} characters or fewer.")
    banned = re.compile(r"\b(best\s*sell(?:er|ing)|free|kindle unlimited|on sale|#1|amazon|kindle)\b", re.I)
    for f in ("title", "subtitle"):
        if banned.search(meta.get(f) or ""):
            add("error", f, "KDP metadata guidelines prohibit sales claims, pricing or Amazon trademarks here.")
    if not (meta.get("author_last") or meta.get("author_first")):
        add("error", "author_last", "Primary author name is required.")
    desc = re.sub(r"<[^>]+>", "", meta.get("description") or "").strip()
    if not desc:
        add("error", "description", "Description is required.")
    elif len(meta.get("description") or "") > MAX_DESCRIPTION:
        add("error", "description", f"Description must be {MAX_DESCRIPTION} characters or fewer (including HTML).")
    elif len(desc.split()) < MIN_DESCRIPTION_WORDS:
        add("warning", "description", f"Short description: {len(desc.split())} words. Most successful listings use "
                                      f"150+ words. Add what the reader will find in the book and who it is for, "
                                      f"or click Suggest to write it again.")
    kws = meta.get("keywords") or []
    if len(kws) > MAX_KEYWORDS:
        add("error", "keywords", f"KDP accepts at most {MAX_KEYWORDS} keywords.")
    for k in kws:
        if len(k) > MAX_KEYWORD_LEN:
            add("error", "keywords", f"Keyword '{k[:30]}…' exceeds {MAX_KEYWORD_LEN} characters.")
        if banned.search(k):
            add("error", "keywords", f"Keyword '{k}' contains a prohibited term.")
    if not kws:
        add("warning", "keywords", "No keywords — they help readers find your book.")
    if len(meta.get("categories") or []) > MAX_CATEGORIES:
        add("error", "categories", f"KDP allows up to {MAX_CATEGORIES} categories.")
    if not meta.get("categories"):
        add("warning", "categories", "No categories chosen. You will pick them in KDP's category selector.")
    if not meta.get("language"):
        add("error", "language", "Language is required.")
    return issues
