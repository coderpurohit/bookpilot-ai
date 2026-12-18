"""Agent 8: Book Writer — writes a short book from a source PDF with a local model.

The PDF is the *source material* (notes, research, an article, a rough draft). The
writer drafts a plan (title, chapters, sections), which the user approves, then
writes the book one section at a time. Small local models stay coherent for a few
hundred words, so each call writes one section with:

* the approved plan and the book's premise,
* short summaries of the chapters already written (continuity),
* the end of the text written so far in this chapter,
* the passages of the source most relevant to this section (grounding).

Guard rails: facts, figures, names and quotations may only come from the source;
examples that are not in the source must be clearly hypothetical; the prose must
not copy the source (checked afterwards with an n-gram overlap test). Every call's
real token count and speed are recorded, so time estimates come from this machine.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any, Callable

from . import llm
from .xhtml import esc

WORDS_PER_PAGE = 250
TOKENS_PER_WORD = 1.4  # English prose with Qwen/Llama tokenizers, measured ~1.3–1.4

LENGTHS: dict[str, dict[str, Any]] = {
    "short": {"label": "Short read", "words": 12000, "chapters": 8},
    "standard": {"label": "Standard", "words": 24000, "chapters": 10},
    "long": {"label": "Full short book", "words": 40000, "chapters": 12},
}
TONES = {
    "reflective": "reflective and humane, with concrete images and quiet authority",
    "practical": "practical and direct, with clear steps and concrete examples",
    "narrative": "narrative and vivid, built around scenes and people from the source",
    "explanatory": "clear and explanatory, like a great teacher making hard ideas simple",
}

_STOP = set("""a an the and or but if of to in on at by for with from as is are was were be been being it its this
that these those he she they we you i his her their our your not no so than then there here what which who whom
whose when where why how all any each few more most other some such only own same too very can will just do does did
have has had into over under again further once about against between through during before after above below up
down out off also may might must would could should shall one two""".split())


# --------------------------------------------------------------------------- source handling
def source_passages(pages: list[dict], target_words: int = 140) -> list[str]:
    """Split the extracted source into passages of roughly ``target_words`` words."""
    paras: list[str] = []
    for p in pages:
        for el in p.get("elements", []):
            if el.get("type") == "text" and (el.get("text") or "").strip():
                paras.append(re.sub(r"\s+", " ", el["text"]).strip())
    out, cur, n = [], [], 0
    for para in paras:
        w = len(para.split())
        if cur and n + w > target_words * 1.4:
            out.append(" ".join(cur))
            cur, n = [], 0
        cur.append(para)
        n += w
        if n >= target_words:
            out.append(" ".join(cur))
            cur, n = [], 0
    if cur:
        out.append(" ".join(cur))
    return out


def _tokens(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z][a-z'-]+", text.lower()) if t not in _STOP and len(t) > 2]


class SourceIndex:
    """Tiny TF-IDF retriever: picks the passages most relevant to what is being written."""

    def __init__(self, passages: list[str]):
        self.passages = passages
        self.tf = [Counter(_tokens(p)) for p in passages]
        df = Counter(t for tf in self.tf for t in tf)
        n = max(len(passages), 1)
        self.idf = {t: math.log(1 + n / c) for t, c in df.items()}

    def top(self, query: str, k: int = 4, max_words: int = 650, exclude: set[int] | None = None) -> list[int]:
        q = Counter(_tokens(query))
        scored = []
        for i, tf in enumerate(self.tf):
            if exclude and i in exclude:
                continue
            s = sum(self.idf.get(t, 0) * min(tf[t], 3) * qn for t, qn in q.items() if t in tf)
            if s > 0:
                scored.append((s, i))
        scored.sort(reverse=True)
        out, words = [], 0
        for _, i in scored[:k * 2]:
            w = len(self.passages[i].split())
            if out and words + w > max_words:
                continue
            out.append(i)
            words += w
            if len(out) >= k:
                break
        return out

    def keywords(self, n: int = 25) -> list[str]:
        total = Counter()
        for tf in self.tf:
            total.update(tf)
        return [t for t, _ in sorted(total.items(), key=lambda kv: -kv[1] * self.idf.get(kv[0], 1))[:n]]


def source_digest(passages: list[str], max_words: int = 2600) -> str:
    """A compact view of the whole source for planning: evenly spaced passages."""
    if not passages:
        return ""
    total = sum(len(p.split()) for p in passages)
    if total <= max_words:
        return "\n\n".join(passages)
    step = total / max_words
    out, budget = [], max_words
    for i in range(0, len(passages), max(1, int(round(step)))):
        words = passages[i].split()
        take = min(len(words), 90, budget)
        if take <= 0:
            break
        out.append(" ".join(words[:take]) + ("…" if take < len(words) else ""))
        budget -= take
    return "\n\n".join(out)


# --------------------------------------------------------------------------- plan
PLAN_SYSTEM = (
    "You are an experienced book editor. From the SOURCE material, design a short, focused, impactful "
    "nonfiction book in the spirit of classics such as 'Man's Search for Meaning': one clear central idea, "
    "developed chapter by chapter. Use only ideas found in the source. Answer with JSON only."
)


PLAN_SYSTEM_TOPIC = (
    "You are an experienced book editor. The author gave only a TOPIC (a word, phrase or sentence), no source "
    "material. Design a short, focused, impactful nonfiction book about it in the spirit of classics such as "
    "'Man's Search for Meaning': one clear central idea, developed chapter by chapter, built on reflection, "
    "widely shared human experience and practical insight rather than specific facts. Answer with JSON only."
)


def is_topic(settings: dict | None) -> bool:
    return bool(settings) and settings.get("source") == "topic" and bool(settings.get("topic"))


def plan_prompt(digest: str, keywords: list[str], settings: dict) -> str:
    L = LENGTHS[settings["length"]]
    return (
        f"Design the book.\n"
        f"Target: about {L['words']:,} words in exactly {L['chapters']} chapters.\n"
        f"Reader: {settings.get('audience') or 'thoughtful general readers'}.\n"
        f"Tone: {TONES.get(settings.get('tone'), TONES['reflective'])}.\n"
        f"{'Author instructions: ' + settings['instructions'] + chr(10) if settings.get('instructions') else ''}"
        + (f"TOPIC FROM THE AUTHOR: \"{settings['topic']}\"\nIf the topic is a single word or short phrase, "
           "choose the most meaningful, human angle on it for a whole book.\n\n"
           if is_topic(settings) else f"Key terms in the source: {', '.join(keywords)}.\n\n") +
        "Return JSON: {\"title\": str (max 8 words), \"subtitle\": str (max 14 words), "
        "\"premise\": str (2 sentences: the book's central idea and promise to the reader), "
        "\"chapters\": [{\"title\": str, \"goal\": str (1 sentence), "
        "\"sections\": [{\"heading\": str (max 7 words), \"point\": str (1 sentence: what this section says)}]}]}\n"
        "Give each chapter 3 or 4 sections. The first chapter must hook the reader; the last must leave them "
        "with something to carry into their life.\n\n"
        + ("" if is_topic(settings) else f"SOURCE:\n{digest}")
    )


def tidy_title(title: str, subtitle: str) -> tuple[str, str]:
    """KDP shows "Title: Subtitle". A title that already carries its own subtitle after a colon would
    read "A: B: C" on Amazon, so the part after the colon becomes the subtitle (or is dropped if
    there is one already)."""
    from .metadata import split_title

    title, subtitle = title.strip(), subtitle.strip()
    main, rest = split_title(title)
    if rest:
        return main, subtitle or rest
    return title, subtitle


def normalize_plan(raw: Any, settings: dict, sections_per_chapter: int) -> dict:
    """Validate the model's plan and fill gaps so the rest of the pipeline can rely on its shape."""
    if not isinstance(raw, dict):
        raise ValueError("The model did not return a plan.")
    chapters = raw.get("chapters")
    if not isinstance(chapters, list) or len(chapters) < 3:
        raise ValueError("The plan has too few chapters.")
    want = LENGTHS[settings["length"]]["chapters"]
    chapters = chapters[:want + 2]
    out_ch = []
    for i, c in enumerate(chapters, 1):
        if not isinstance(c, dict):
            continue
        title = str(c.get("title") or f"Chapter {i}").strip()[:120]
        title = re.sub(r"^(chapter\s+\w+\s*[:.\-–—]\s*)", "", title, flags=re.I) or f"Chapter {i}"
        secs = []
        for j, s in enumerate(c.get("sections") or [], 1):
            if isinstance(s, dict):
                h, pt = str(s.get("heading") or "").strip(), str(s.get("point") or s.get("summary") or "").strip()
            else:
                h, pt = "", str(s).strip()
            if not (h or pt):
                continue
            secs.append({"heading": clean_heading(h or pt.split(".")[0]), "point": (pt or h)[:400]})
        while len(secs) < 2:
            secs.append({"heading": "", "point": str(c.get("goal") or title)})
        secs = secs[:max(sections_per_chapter + 1, 2)]
        out_ch.append({"title": title, "goal": str(c.get("goal") or "").strip()[:400], "sections": secs})
    if len(out_ch) < 3:
        raise ValueError("The plan has too few usable chapters.")
    title, subtitle = tidy_title(str(raw.get("title") or "Untitled"), str(raw.get("subtitle") or ""))
    return {
        "title": title[:120],
        "subtitle": subtitle[:160],
        "premise": " ".join(re.split(r"(?<=[.!?])\s+", str(raw.get("premise") or "").strip())[:3])[:600],
        "chapters": out_ch,
    }


# A book's arc: one role per chapter. Small local models plan far better when each chapter is
# given a distinct job, instead of inventing the whole structure at once.
ARC_ROLES = [
    "Opening: a vivid everyday moment that shows why this matters, and hooks the reader",
    "The problem: what holds people back, named honestly",
    "Roots: where it comes from, in us and in how we were raised",
    "The turning point: the shift in perspective at the heart of the book",
    "Practice: small daily habits that put the idea to work",
    "Other people: how it changes the way we treat those around us",
    "Setbacks: doubt, failure and how to keep going",
    "Work and purpose: living it in our choices and our work",
    "The wider world: what it means for families and communities",
    "Closing: what the reader carries forward into their own life",
]


def arc_for(n: int) -> list[str]:
    if n <= 1:
        return ARC_ROLES[:1]
    idx = sorted({round(i * (len(ARC_ROLES) - 1) / (n - 1)) for i in range(n)})
    while len(idx) < n:  # more chapters than roles: repeat the middle roles
        idx.insert(len(idx) // 2, idx[len(idx) // 2])
    return [ARC_ROLES[i] for i in idx[:n]]


def clean_heading(h: str) -> str:
    """'The Final Chapter: The Light of Hope' → 'The Light of Hope'; strips numbering and quotes."""
    h = re.sub(r"^\s*(section|part|chapter)?\s*\d+[.:)\-–—]\s*", "", h.strip(), flags=re.I).strip(" \"'*")
    if ":" in h:
        after = h.split(":", 1)[1].strip()
        if len(after.split()) >= 2:
            h = after
    return h[:80]


def _norm(t: str) -> str:
    """Comparison key: "The Fear of Vulnerability" and "fear of vulnerability" are the same heading."""
    k = re.sub(r"[^a-z0-9 ]+", "", (t or "").lower()).strip()
    return re.sub(r"^(?:the|a|an)\s+", "", re.sub(r"\s+", " ", k))


def plan_issues(plan: dict) -> list[str]:
    """Why a plan reads as repetitive or thin (empty = good)."""
    issues = []
    ch = plan.get("chapters") or []
    titles = [_norm(c.get("title", "")) for c in ch]
    if len(set(titles)) < len(titles):
        issues.append("repeated chapter titles")
    prefixes = [" ".join(t.split()[:3]) for t in titles if len(t.split()) >= 3]
    if prefixes and max(prefixes.count(x) for x in prefixes) > max(2, len(ch) // 3):
        issues.append("chapter titles all start the same way")
    heads, points = [], []
    for c, t in zip(ch, titles):
        for sec in c.get("sections") or []:
            h = _norm(sec.get("heading", ""))
            if h and (h == t or h in t or t in h):
                issues.append("section headings repeat the chapter title")
            heads.append(h)
            points.append(_norm(sec.get("point", ""))[:60])
        if len(c.get("sections") or []) < 3:
            issues.append("chapters with fewer than 3 sections")
    if "" in heads:
        issues.append("sections without headings")
    if len(heads) - len(set(heads)) > 2:
        issues.append("repeated section headings")
    if len(points) - len(set(points)) > 2:
        issues.append("the same point repeated across chapters")
    return sorted(set(issues))


def make_plan(passages: list[str], settings: dict, model: str) -> tuple[dict, dict]:
    """Plan the book with the local model.
    1. Ask for the whole plan at once; keep it only if it passes the quality check.
    2. Otherwise plan in steps along a chapter arc: the outline (each chapter has a role), then each
       chapter's sections, told what earlier chapters already cover so nothing repeats.
    Returns (plan, stats)."""
    idx = SourceIndex(passages)
    L = LENGTHS[settings["length"]]
    per_ch = max(2, round(L["words"] / L["chapters"] / 650))
    system = PLAN_SYSTEM_TOPIC if is_topic(settings) else PLAN_SYSTEM
    prompt = plan_prompt(source_digest(passages), idx.keywords(), settings)
    last_err = "no answer"
    raw = llm.chat_json(system, prompt, temperature=0.4, max_tokens=2500, model=model, num_ctx=8192)
    try:
        plan = dedupe_plan(fix_label_titles(normalize_plan(raw, settings, per_ch)))
        issues = plan_issues(plan)
        if not issues:
            return plan, {"method": "whole"}
        last_err = ", ".join(issues)
    except ValueError as e:
        last_err = llm.last_json_error or str(e)
    try:
        plan = dedupe_plan(normalize_plan(_plan_in_steps(system, prompt, settings, model), settings, per_ch))
        return plan, {"method": "steps", "whole_plan_problem": last_err, "remaining_issues": plan_issues(plan)}
    except ValueError as e:
        last_err = llm.last_json_error or str(e)
    raise llm.LLMError(f"The local model could not produce a usable book plan ({last_err}). "
                       "Check that Ollama is running, then click Retry. A larger model plans more reliably "
                       "(see the model list on this page).")


ROLE_LABELS = {_l.split(":")[0].strip().lower() for _l in ARC_ROLES}


def _role_job(role: str) -> str:
    return role.split(":", 1)[1].strip() if ":" in role else role


def _is_label_title(title: str) -> bool:
    """A chapter "title" that is only the planner's internal label ("The problem", "Practice", "Closing")."""
    k = _norm(title)
    return not k or k in {_norm(x) for x in ROLE_LABELS} or k in {"quietness", "opening", "introduction"} \
        or len(k.split()) == 1 and k in {"practice", "setbacks", "roots", "closing", "problem", "conclusion"}


def _outline(system: str, brief: str, n: int, roles: list[str], model: str, temperature: float):
    role_lines = "\n".join(f"{i}. {_role_job(r)}" for i, r in enumerate(roles, 1))
    return llm.chat_json(system, brief + (
        f"The book has exactly {n} chapters. Each chapter has this job:\n{role_lines}\n\n"
        "Give every chapter its own short, evocative title (2 to 6 words). Titles must all be different and "
        "must NOT share a pattern (do not start them all with the same words).\n"
        "Return JSON: {\"title\": str (max 8 words), \"subtitle\": str (max 14 words), "
        "\"premise\": str (exactly 2 sentences), "
        "\"chapters\": [{\"title\": str, \"goal\": str (1 sentence)}]}"),
        temperature=temperature, max_tokens=900, model=model, num_ctx=8192)


def _plan_in_steps(system: str, full_prompt: str, settings: dict, model: str) -> dict:
    L = LENGTHS[settings["length"]]
    n = L["chapters"]
    roles = arc_for(n)
    brief = full_prompt.split("Return JSON:")[0]
    outline = None
    for temp in (0.5, 0.75):
        o = _outline(system, brief, n, roles, model, temp)
        if not isinstance(o, dict) or not isinstance(o.get("chapters"), list) or len(o["chapters"]) < 3:
            continue
        o["chapters"] = [c if isinstance(c, dict) else {"title": str(c), "goal": ""} for c in o["chapters"]][:n]
        outline = o
        if not plan_issues({"chapters": [{**c, "sections": [{}, {}, {}]} for c in o["chapters"]]}):
            break
    if outline is None:
        raise ValueError("The model did not return a chapter outline.")
    all_titles = "; ".join(str(c.get("title", "")) for c in outline["chapters"])
    used: list[str] = []
    chapters = []
    for i, c in enumerate(outline["chapters"]):
        role = roles[i] if i < len(roles) else ""
        secs: list = []
        for temp in (0.4, 0.7, 0.9):
            if temp == 0.9 and secs:
                break  # a third try only when the chapter still has no sections at all
            ans = llm.chat_json(system, (
                f"Book: \"{outline.get('title', '')}\". {outline.get('premise', '')}\n"
                f"All chapters: {all_titles}\n"
                f"Now plan chapter {i + 1}: \"{c.get('title', '')}\". Its job: {_role_job(role)}. {c.get('goal', '')}\n"
                + (f"Headings already used in earlier chapters (do not repeat their ideas): {'; '.join(used[-12:])}\n" if used else "")
                + "Plan 3 or 4 sections for this chapter. Each heading is 2 to 6 words, different from the chapter "
                "title and from each other; each point is one concrete sentence saying what the section shows.\n"
                "Return JSON: {\"sections\": [{\"heading\": str, \"point\": str}]}"),
                temperature=temp, max_tokens=500, model=model, num_ctx=4096)
            got = ans.get("sections") if isinstance(ans, dict) else None
            if not isinstance(got, list):
                continue
            t = _norm(str(c.get("title", "")))
            got = [{"heading": clean_heading(str(x.get("heading", ""))), "point": str(x.get("point", "")).strip()}
                   for x in got if isinstance(x, dict) and (x.get("heading") or x.get("point"))]
            seen = {_norm(u) for u in used}
            fresh = [x for x in got if _norm(x["heading"]) and _norm(x["heading"]) != t and _norm(x["heading"]) not in seen]
            if len(fresh) >= 3:
                secs = fresh
                break
            # keep the best answer so far; never end up with nothing
            if len(fresh) > len(secs) or (not secs and got):
                secs = fresh if len(fresh) >= 2 else got
        secs = _unique_headings(secs, used, c.get("title", ""))
        used += [str(x.get("heading", "")) for x in secs]
        chapters.append({"title": c.get("title"), "goal": c.get("goal"), "sections": secs})
    return fix_label_titles({**outline, "chapters": chapters})


def fix_label_titles(plan: dict) -> dict:
    """Replace chapter titles that are only planner labels with a title drawn from the chapter itself:
    its goal, or its most distinctive section heading."""
    taken = {_norm(c.get("title", "")) for c in plan.get("chapters", []) if not _is_label_title(c.get("title", ""))}
    for c in plan.get("chapters", []):
        if not _is_label_title(c.get("title", "")):
            continue
        options = [x.get("heading", "") for x in c.get("sections", [])] + [_heading_from_point(c.get("goal", ""))]
        for o in options:
            if o and len(o.split()) >= 2 and _norm(o) not in taken and not _is_label_title(o):
                c["title"] = o[0].upper() + o[1:]
                taken.add(_norm(o))
                break
    return plan


_STOP_END = {"the", "a", "an", "of", "to", "and", "or", "in", "on", "is", "are", "for", "with", "that", "can", "be",
             "when", "we", "you", "our", "it", "they", "as", "by", "from", "how", "why", "what", "your", "us"}


_CUT = re.compile(r",|;|:| — | - |\b(?:is|are|was|were|can|could|has|have|will|would|often|helps?|means?|"
                  r"shows?|teaches?|leads?|becomes?|requires?|allows?|keeps?|makes?|gives?|brings?|turns?|holds?|"
                  r"changes?|fades?|builds?|lets?|takes?|creates?|grows?|starts?|ends?|matters?)\b", re.I)


def _heading_from_point(point: str, skip: int = 0) -> str:
    """A short heading from a section's one-line point: the phrase before its first verb or comma."""
    words = re.findall(r"[A-Za-z'’-]+", point)[skip:]
    phrase = _CUT.split(" ".join(words), maxsplit=1)[0].split()[:6]
    while phrase and phrase[-1].lower() in _STOP_END:
        phrase.pop()
    if len(phrase) < 2:
        return ""
    return " ".join(w if i else w.capitalize() for i, w in enumerate(phrase))


def dedupe_plan(plan: dict) -> dict:
    """Section headings unique across the whole book (after normalising), so the contents never repeat."""
    used: list[str] = []
    for ch in plan.get("chapters", []):
        ch["sections"] = _unique_headings(ch.get("sections", []), used, ch.get("title", ""))
        used += [x.get("heading", "") for x in ch["sections"]]
    return plan


def _unique_headings(secs: list[dict], used: list[str], chapter_title: str) -> list[dict]:
    """A small model often reuses headings like "The Power" in every chapter. Give each repeat a
    heading drawn from its own point so the table of contents reads as one book, not a loop."""
    seen = {_norm(u) for u in used} | {_norm(str(chapter_title))}
    out = []
    for x in secs:
        h = x.get("heading", "")
        if not _norm(h) or _norm(h) in seen:
            for alt in (_heading_from_point(x.get("point", "")), _heading_from_point(x.get("point", ""), skip=3)):
                if (alt and _norm(alt) not in seen and len(alt.split()) >= 3
                        and not re.match(r"(?i)^(?:this|these|that|those|it|its|be|is|are|was|were|they|we|you)\b", alt)):
                    h = alt
                    break
            else:
                if _norm(h) in seen and chapter_title:
                    h = f"{h}, Revisited" if _norm(f"{h}, Revisited") not in seen else f"{h} in {chapter_title}"
        seen.add(_norm(h))
        out.append({**x, "heading": h})
    return out


# --------------------------------------------------------------------------- writing
WRITE_SYSTEM = (
    "You are a gifted nonfiction author writing a short, impactful book. Write original, flowing prose in "
    "clear, warm, precise English.\n"
    "Rules:\n"
    "1. Facts, figures, names, dates and quotations may come ONLY from the SOURCE NOTES. Never invent "
    "statistics, studies, experts, quotations or events.\n"
    "2. Examples that are not in the source must be clearly hypothetical (e.g. 'Imagine…').\n"
    "3. Do not copy sentences from the source; express its ideas in your own words.\n"
    "4. No headings, no bullet lists, no markdown, no notes to the reader about what this section does.\n"
    "5. Output only paragraphs of prose separated by blank lines."
)


WRITE_SYSTEM_TOPIC = (
    "You are a gifted nonfiction author writing a short, impactful book on a topic the author chose. Write "
    "original, flowing prose in clear, warm, precise English, built on reflection, everyday human experience "
    "and practical insight.\n"
    "Rules:\n"
    "1. There is no source material. Never state specific statistics, percentages, dates, studies, surveys, "
    "named experts, quotations or historical events as fact. Stick to ideas any thoughtful reader would "
    "recognise as true.\n"
    "2. Illustrations must be clearly hypothetical (e.g. 'Imagine…', 'Picture someone who…').\n"
    "3. No headings, no bullet lists, no markdown, no notes to the reader about what this section does.\n"
    "4. Output only paragraphs of prose separated by blank lines."
)


def write_system(settings: dict) -> str:
    return WRITE_SYSTEM_TOPIC if is_topic(settings) else WRITE_SYSTEM


def section_prompt(plan: dict, settings: dict, ci: int, si: int, notes: list[str], prior: list[str],
                   chapter_so_far: str, words: int) -> str:
    ch = plan["chapters"][ci]
    sec = ch["sections"][si]
    first, last = si == 0, si == len(ch["sections"]) - 1
    lines = [
        f"BOOK: {plan['title']}" + (f" — {plan['subtitle']}" if plan.get("subtitle") else ""),
        f"CENTRAL IDEA: {plan.get('premise', '')}",
        f"READER: {settings.get('audience') or 'thoughtful general readers'}. "
        f"TONE: {TONES.get(settings.get('tone'), TONES['reflective'])}.",
    ]
    if settings.get("instructions"):
        lines.append(f"AUTHOR'S INSTRUCTIONS: {settings['instructions']}")
    if prior:
        lines.append("EARLIER CHAPTERS (summaries):\n" + "\n".join(f"- {p}" for p in prior[-6:]))
    lines += [
        f"NOW WRITING: Chapter {ci + 1} of {len(plan['chapters'])}, \"{ch['title']}\" — {ch.get('goal', '')}",
        f"THIS SECTION ({si + 1} of {len(ch['sections'])}): {sec['heading']}: {sec['point']}",
    ]
    if chapter_so_far:
        lines.append("THE CHAPTER SO FAR ENDS WITH:\n…" + " ".join(chapter_so_far.split()[-110:]))
    if is_topic(settings):
        lines.append(f"THE AUTHOR'S TOPIC: {settings['topic']}")
    else:
        lines.append("SOURCE NOTES:\n" + ("\n\n".join(notes) if notes else "(no specific notes; stay general "
                                                                           "and do not state facts)"))
    task = f"Write about {words} words for this section."
    if first:
        task += " Open the chapter with a strong, concrete hook."
    if last:
        task += " End the chapter with a resonant closing thought."
        if ci < len(plan["chapters"]) - 1:
            task += " Do not summarise; let it lead naturally onward."
    lines.append(task)
    return "\n\n".join(lines)


_MD = re.compile(r"^\s*(#{1,6}\s+|\*\*|__|[-*•]\s+|\d+\.\s+)")


def clean_prose(text: str, heading: str = "") -> list[str]:
    """Model output → clean paragraphs (markdown, echoed headings and meta lines removed)."""
    text = text.replace("\r", "")
    paras = [re.sub(r"\s+", " ", p).strip() for p in re.split(r"\n\s*\n|\n(?=[A-Z“\"'])", text)]
    out, seen = [], set()
    for p in paras:
        if not p:
            continue
        p = _MD.sub("", p).replace("**", "").replace("__", "").strip()
        p = re.sub(r"^\*|\*$", "", p).strip()
        low = p.lower().rstrip(":")
        if heading and low == heading.lower():
            continue
        if re.match(r"^(section|chapter)\s+\d+\b", low) and len(p.split()) < 12:
            continue
        if re.match(r"^(here is|here's|sure|certainly|in this section|this section)\b", low) and len(p.split()) < 30:
            continue
        key = re.sub(r"\W+", "", low)[:160]
        if key in seen:
            continue
        seen.add(key)
        out.append(p)
    return out


def section_html(heading: str, paras: list[str], show_heading: bool) -> str:
    head = f"<h2>{esc(heading)}</h2>" if show_heading and heading else ""
    return head + "".join(f"<p>{esc(p)}</p>" for p in paras)


def summarize(chapter_title: str, text: str, model: str) -> str:
    out = llm.chat_json(
        "Summarise book chapters for the author's continuity notes. JSON only.",
        f"Chapter \"{chapter_title}\":\n{' '.join(text.split()[:1800])}\n\n"
        "Return {\"summary\": \"2 sentences: the main point and the key image or example used\"}",
        temperature=0.1, max_tokens=160, model=model)
    if isinstance(out, dict) and out.get("summary"):
        return f"{chapter_title}: {str(out['summary']).strip()[:400]}"
    first = re.split(r"(?<=[.!?])\s+", " ".join(text.split()[:120]))
    return f"{chapter_title}: {' '.join(first[:2])}"


BLURB_SYSTEM = (
    "You write the Amazon product description for a short nonfiction book. Write 130-190 words in 3 short "
    "paragraphs: a hook that names the reader's problem or longing, what the book offers and how it is "
    "organised, and who it is for. Warm, concrete, honest. Rules: no headings, no bullet lists, no markdown; "
    "never use 'bestseller', 'free', reviews, awards, statistics, studies, quotations or other authors' names; "
    "do not invent anything that is not in the plan. Output only the paragraphs, separated by blank lines."
)


_NUM = ["no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve"]


def _chapters_line(chs: list[dict]) -> str:
    titles = [c["title"] for c in chs if c.get("title")]
    n = _NUM[len(titles)] if len(titles) < len(_NUM) else str(len(titles))
    pick = titles[1:-1][:3] if len(titles) > 4 else titles
    listed = ", ".join(f"“{t}”" for t in pick[:-1]) + (f" and “{pick[-1]}”" if len(pick) > 1 else f"“{pick[0]}”" if pick else "")
    return f"In {n} short chapters — among them {listed} — it offers a clear, humane way through the subject." if pick else ""


def blurb_fallback(plan: dict, settings: dict, opening: str = "") -> str:
    chs = plan.get("chapters") or []
    reader = settings.get("audience") or "readers who want to think more clearly about their own lives"
    paras = [opening or plan.get("premise") or plan.get("title", "")]
    line = _chapters_line(chs)
    if line:
        paras.append(line)
    paras.append(f"Written for {reader}, it is a short book to read slowly and return to.")
    return "".join(f"<p>{esc(p)}</p>" for p in paras if p)


def blurb(plan: dict, summaries: list[str], settings: dict, model: str) -> tuple[str, str]:
    """The book's Amazon description, from the approved plan and the chapter summaries.
    Returns (html, source) where source is "local AI" or "rules"."""
    prompt = "\n".join([
        f"TITLE: {plan.get('title', '')}" + (f" — {plan['subtitle']}" if plan.get("subtitle") else ""),
        f"CENTRAL IDEA: {plan.get('premise', '')}",
        f"READER: {settings.get('audience') or 'thoughtful general readers'}",
        "CHAPTERS:", *[f"- {c['title']}: {c.get('goal', '')}" for c in plan.get("chapters", [])],
        *(["WHAT THE CHAPTERS SAY:", *[f"- {x}" for x in summaries[:12]]] if summaries else []),
        "Write the description now, about 160 words.",
    ])
    best: list[str] = []
    for temp, extra in ((0.5, ""), (0.7, "\nWrite three paragraphs and at least 150 words.")):
        try:
            res = llm.chat_text(BLURB_SYSTEM, prompt + extra, model=model, temperature=temp, max_tokens=500)
        except llm.LLMError:
            break
        paras = [p for p in clean_prose(res["text"]) if not re.search(r"(?i)\b(bestsell|best-sell|free)\b", p)]
        words = sum(len(p.split()) for p in paras)
        if 100 <= words <= 320:
            return "".join(f"<p>{esc(p)}</p>" for p in paras[:4]), "local AI"
        if words > sum(len(p.split()) for p in best) and words <= 320:
            best = paras
    if sum(len(p.split()) for p in best) >= 40:
        # the model's own opening, rounded out with the chapters and the reader
        return blurb_fallback(plan, settings, opening=" ".join(best)), "local AI + rules"
    return blurb_fallback(plan, settings), "rules"


def write_section(plan: dict, settings: dict, idx: SourceIndex, ci: int, si: int, prior: list[str],
                  chapter_so_far: str, words: int, model: str, on_token: Callable[[int], None] | None = None,
                  used: set[int] | None = None) -> dict:
    ch = plan["chapters"][ci]
    sec = ch["sections"][si]
    q = f"{ch['title']} {ch.get('goal', '')} {sec['heading']} {sec['point']}"
    picks = [] if is_topic(settings) else idx.top(q, k=4, max_words=650, exclude=None)
    notes = [idx.passages[i] for i in picks]
    prompt = section_prompt(plan, settings, ci, si, notes, prior, chapter_so_far, words)
    s = settings_temperature(settings)
    res = llm.chat_text(write_system(settings), prompt, model=model, temperature=s,
                        max_tokens=int(words * TOKENS_PER_WORD * 1.5), on_token=on_token)
    paras = clean_prose(res["text"], sec["heading"])
    got = sum(len(p.split()) for p in paras)
    stats = [res]
    if got < words * 0.45:  # too short: ask once to continue
        more = llm.chat_text(write_system(settings), prompt + "\n\nYOUR DRAFT SO FAR:\n" + "\n\n".join(paras) +
                             f"\n\nContinue from where the draft stops, about {words - got} more words.",
                             model=model, temperature=s, max_tokens=int((words - got) * TOKENS_PER_WORD * 1.5),
                             on_token=on_token)
        paras += clean_prose(more["text"], sec["heading"])
        stats.append(more)
    if used is not None:
        used.update(picks)
    return {
        "heading": sec["heading"], "paragraphs": paras, "words": sum(len(p.split()) for p in paras),
        "source_passages": picks,
        "tokens": sum(x["tokens"] for x in stats), "seconds": round(sum(x["seconds"] for x in stats), 2),
        "tokens_per_s": stats[0]["tokens_per_s"],
    }


def settings_temperature(settings: dict) -> float:
    from ..config import get_settings

    return float(settings.get("temperature") or get_settings().writer_temperature)


# --------------------------------------------------------------------------- checks & estimates
def copied_passages(text: str, source_passages_: list[str], n: int = 12) -> list[str]:
    """Runs of ``n``+ words copied verbatim from the source (the writer must paraphrase)."""
    def grams(t: str) -> set[tuple[str, ...]]:
        w = re.findall(r"[a-z0-9']+", t.lower())
        return {tuple(w[i:i + n]) for i in range(len(w) - n + 1)}
    src: set[tuple[str, ...]] = set()
    for p in source_passages_:
        src |= grams(p)
    hits = [" ".join(g) for g in grams(text) & src]
    return sorted(hits)[:10]


def estimate(settings: dict, tokens_per_s: float | None) -> dict:
    L = LENGTHS[settings["length"]]
    tokens = L["words"] * TOKENS_PER_WORD * 1.08  # + continuations and summaries
    out = {"words": L["words"], "pages": round(L["words"] / WORDS_PER_PAGE), "chapters": L["chapters"],
           "tokens": int(tokens), "tokens_per_s": tokens_per_s}
    if tokens_per_s:
        out["minutes"] = round(tokens / tokens_per_s / 60 + L["chapters"] * 0.15, 1)
    return out


def fit_length(tokens_per_s: float, budget_minutes: float) -> str | None:
    """The longest length preset this machine can write within the budget, if any."""
    for key in ("long", "standard", "short"):
        if estimate({"length": key}, tokens_per_s)["minutes"] <= budget_minutes:
            return key
    return None
