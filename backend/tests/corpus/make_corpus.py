"""Builds a set of realistic test manuscripts (all original text) covering the layouts BookPilot must
handle. Each PDF comes with the chapter titles a correct run must find (corpus_expect.json).
Run:  python tests/corpus/make_corpus.py <out_dir>"""
from __future__ import annotations

import io, json, random, sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, A5, letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas
from reportlab.platypus import (BaseDocTemplate, Frame, PageBreak, PageTemplate, Paragraph, Spacer, Table,
                                TableStyle, NextPageTemplate, Flowable)

FONTS = Path(__file__).resolve().parents[2] / "app" / "assets" / "fonts"
pdfmetrics.registerFont(TTFont("Lora", str(FONTS / "Lora.ttf")))
pdfmetrics.registerFont(TTFont("Play", str(FONTS / "PlayfairDisplay.ttf")))

SUBJ = ["The harbour master", "My grandmother", "The old teacher", "A young carpenter", "The night nurse",
        "Our neighbour", "The ferry pilot", "A tired farmer", "The baker's daughter", "The clockmaker"]
VERB = ["walked slowly past", "spoke quietly about", "remembered", "kept a careful record of", "returned each year to",
        "never forgot", "laughed gently at", "wrote long letters about", "stood for an hour beside", "painted"]
OBJ = ["the flooded field", "the lamp in the window", "a promise made in winter", "the empty schoolroom",
       "the last train of the evening", "the bridge over the river", "an unfinished garden", "the red door",
       "the market on Sunday", "a letter that never arrived"]
TAIL = ["and the town seemed to hold its breath.", "while the rain kept falling.", "as if nothing had changed.",
        "because it mattered more than anyone admitted.", "and nobody asked why.", "until the light was gone.",
        "though the reasons were never written down.", "with a patience that surprised everyone.",
        "and in that moment the work made sense.", "before the season turned again."]


def para(rnd: random.Random, n: int = 5) -> str:
    return " ".join(f"{rnd.choice(SUBJ)} {rnd.choice(VERB)} {rnd.choice(OBJ)} {rnd.choice(TAIL)}" for _ in range(n))


body = ParagraphStyle("b", fontName="Lora", fontSize=11, leading=16, firstLineIndent=14, spaceAfter=4, alignment=4)
h1c = ParagraphStyle("h1c", fontName="Play", fontSize=20, leading=26, alignment=1, spaceBefore=40, spaceAfter=18)
h1 = ParagraphStyle("h1", fontName="Play", fontSize=20, leading=26, spaceBefore=20, spaceAfter=12)
h2 = ParagraphStyle("h2", fontName="Play", fontSize=14, leading=19, spaceBefore=10, spaceAfter=6)
small = ParagraphStyle("s", fontName="Lora", fontSize=8.5, leading=12, textColor=colors.grey)
center = ParagraphStyle("c", parent=body, alignment=1, firstLineIndent=0)
bold_body = ParagraphStyle("bb", parent=body, firstLineIndent=0, fontName="Lora")


def doc(path, size=A5, onpage=None, **meta):
    d = BaseDocTemplate(str(path), pagesize=size, leftMargin=16 * mm, rightMargin=16 * mm, topMargin=20 * mm,
                        bottomMargin=18 * mm, **meta)
    fr = Frame(d.leftMargin, d.bottomMargin, d.width, d.height, id="f")
    d.addPageTemplates([PageTemplate("plain", [fr]), PageTemplate("body", [fr], onPage=onpage or (lambda c, dd: None))])
    return d


def title_page(title, sub, author):
    return [Spacer(1, 50 * mm), Paragraph(title, ParagraphStyle("t", parent=h1c, fontSize=28, leading=34)),
            Paragraph(sub, ParagraphStyle("st", parent=h2, alignment=1)), Spacer(1, 25 * mm), Paragraph(author, center),
            PageBreak(), Spacer(1, 110 * mm), Paragraph(f"Copyright © 2026 {author}. All rights reserved.", small),
            PageBreak()]


# 1 — classic novel: CHAPTER I … roman numerals, running heads that repeat the chapter title
def novel_roman(out: Path):
    rnd = random.Random(1)
    titles = ["The Lantern", "Low Tide", "A Letter Comes", "The Long Road", "Winter Fair", "The Bridge",
              "What the River Kept", "Homecoming"]
    romans = ["I", "II", "III", "IV", "V", "VI", "VII", "VIII"]
    state = {"ch": ""}

    def heads(c, d):
        c.saveState(); c.setFont("Lora", 8); c.setFillColor(colors.grey)
        w, h = A5
        c.drawCentredString(w / 2, h - 12 * mm, "THE LANTERN YEARS" if d.page % 2 == 0 else state["ch"].upper())
        c.drawCentredString(w / 2, 10 * mm, str(d.page)); c.restoreState()

    class SetCh(Flowable):
        def __init__(self, t): super().__init__(); self.t = t
        def wrap(self, *a): return (0, 0)
        def draw(self): state["ch"] = self.t

    s = title_page("The Lantern Years", "A Novel", "Mira Castell") + [NextPageTemplate("body")]
    for r, t in zip(romans, titles):
        s += [SetCh(t), Paragraph(f"CHAPTER {r}", h1c), Paragraph(t, ParagraphStyle("ct", parent=h2, alignment=1))]
        for _ in range(9):
            s.append(Paragraph(para(rnd, 6), body))
        s.append(Paragraph(f"“We should go back,” {rnd.choice(SUBJ).lower()} said. “Before the light goes.”", body))
        s.append(PageBreak())
    doc(out, onpage=heads, title="The Lantern Years", author="Mira Castell").build(s)
    return [f"CHAPTER {r}" for r in romans]


# 2 — numbered nonfiction: "1. Introduction", "1.1 …" subsections, "Page x" footers
def numbered(out: Path):
    rnd = random.Random(2)
    chs = ["Introduction", "Why Small Habits Last", "Starting the Day", "Working With Others", "Rest and Recovery",
           "Conclusion"]

    def foot(c, d):
        c.saveState(); c.setFont("Lora", 8); c.drawRightString(A4[0] - 20 * mm, 12 * mm, f"Page {d.page}"); c.restoreState()

    s = title_page("Small Habits, Long Life", "A Practical Guide", "Dev Anand Rao") + [NextPageTemplate("body")]
    for n, t in enumerate(chs, 1):
        s.append(Paragraph(f"{n}. {t}", h1))
        for k in range(1, 3):
            s.append(Paragraph(f"{n}.{k} {rnd.choice(['Notes on', 'Thinking about', 'Lessons from'])} {rnd.choice(OBJ)}", h2))
            for _ in range(4):
                s.append(Paragraph(para(rnd, 5), body))
        s.append(PageBreak())
    doc(out, size=A4, onpage=foot, title="Small Habits, Long Life", author="Dev Anand Rao").build(s)
    return [f"{n}. {t}" for n, t in enumerate(chs, 1)]


# 3 — bookmarks (PDF outline) with headings that are body-size bold — typography alone can't tell
def outlined(out: Path):
    rnd = random.Random(3)
    chs = ["Seed", "Root", "Stem", "Leaf", "Flower", "Fruit"]
    c = canvas.Canvas(str(out), pagesize=A5)
    c.setTitle("The Garden Year"); c.setAuthor("Lena Ortiz")
    w, h = A5
    c.setFont("Play", 24); c.drawCentredString(w / 2, h / 2, "The Garden Year"); c.showPage()
    for i, t in enumerate(chs):
        key = f"ch{i}"
        c.bookmarkPage(key); c.addOutlineEntry(t, key, level=0)
        y = h - 25 * mm
        c.setFont("Lora", 11); c.drawString(16 * mm, y, t); y -= 10 * mm
        for _ in range(3):
            p = Paragraph(para(rnd, 5), body)
            pw, ph = p.wrap(w - 32 * mm, h)
            if y - ph < 20 * mm:
                c.showPage(); y = h - 20 * mm
            p.drawOn(c, 16 * mm, y - ph); y -= ph + 4
        c.showPage()
    c.save()
    return chs


# 4 — no headings at all: one long essay
def no_headings(out: Path):
    rnd = random.Random(4)
    s = [Paragraph(para(rnd, 7), body) for _ in range(30)]
    doc(out, title="", author="").build(s)
    return None  # one chapter expected


# 5 — fully scanned book (image-only pages) with headings
def scanned(out: Path):
    rnd = random.Random(5)
    font = ImageFont.truetype(str(FONTS / "Lora.ttf"), 34)
    big = ImageFont.truetype(str(FONTS / "PlayfairDisplay.ttf"), 64)
    c = canvas.Canvas(str(out), pagesize=A5)
    w, h = A5
    titles = ["Chapter 1 The Mill", "Chapter 2 The Flood", "Chapter 3 The Return"]
    for t in titles:
        for page in range(2):
            im = Image.new("L", (1240, 1754), 245); d = ImageDraw.Draw(im); y = 160
            if page == 0:
                d.text((140, y), t, fill=20, font=big); y += 160
            words = para(rnd, 10).split()
            line = ""
            for wd in words:
                if d.textlength(line + " " + wd, font=font) > 960:
                    d.text((140, y), line.strip(), fill=25, font=font); y += 56; line = ""
                line += " " + wd
            d.text((140, y), line.strip(), fill=25, font=font)
            b = io.BytesIO(); im.save(b, "PNG"); b.seek(0)
            from reportlab.lib.utils import ImageReader
            c.drawImage(ImageReader(b), 0, 0, w, h); c.showPage()
    c.save()
    return titles


# 6 — parts and chapters
def parts(out: Path):
    rnd = random.Random(6)
    s = title_page("Two Rivers", "Stories", "Asha Menon") + [NextPageTemplate("body")]
    exp = []
    n = 1
    for part in ["Part One: Upstream", "Part Two: Downstream"]:
        s += [Paragraph(part, ParagraphStyle("p", parent=h1c, fontSize=24)), PageBreak()]
        for _ in range(3):
            t = f"Chapter {n}"
            s.append(Paragraph(t, h1)); exp.append(t); n += 1
            for _ in range(6):
                s.append(Paragraph(para(rnd, 5), body))
            s.append(PageBreak())
    doc(out).build(s)
    return exp  # parts may appear as their own (short) chapters; chapters must all be found


# 7 — plain word titles + a printed contents page with dot leaders and page numbers
def word_titles_toc(out: Path):
    rnd = random.Random(7)
    chs = ["Morning", "The Orchard", "Strangers", "Night Market", "Coming Home"]
    s = title_page("Orchard Days", "Essays", "Tomas Weller")
    s.append(Paragraph("Contents", h1))
    for i, t in enumerate(chs):
        s.append(Paragraph(f"{t} {'.' * 40} {5 + i * 3}", ParagraphStyle("toc", parent=body, firstLineIndent=0)))
    s += [PageBreak(), NextPageTemplate("body")]
    for t in chs:
        s.append(Paragraph(t, h1))
        for _ in range(7):
            s.append(Paragraph(para(rnd, 5), body))
        s.append(PageBreak())
    doc(out).build(s)
    return chs


# 8 — a big book (speed): 40 chapters, ~200 pages
def big_book(out: Path):
    rnd = random.Random(8)
    s = title_page("The Long Coast", "A Novel", "R. K. Bell") + [NextPageTemplate("body")]
    for i in range(1, 41):
        s.append(Paragraph(f"Chapter {i}", h1))
        for _ in range(14):
            s.append(Paragraph(para(rnd, 6), body))
        s.append(PageBreak())
    doc(out).build(s)
    return [f"Chapter {i}" for i in range(1, 41)]


BUILDERS = {"novel_roman": novel_roman, "numbered": numbered, "outlined": outlined, "no_headings": no_headings,
            "scanned": scanned, "parts": parts, "word_titles_toc": word_titles_toc, "big_book": big_book}

if __name__ == "__main__":
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "corpus_out"); out.mkdir(parents=True, exist_ok=True)
    exp = {}
    for name, fn in BUILDERS.items():
        exp[name] = fn(out / f"{name}.pdf")
        print("built", name)
    (out / "corpus_expect.json").write_text(json.dumps(exp, indent=1))
    # 9 — a broken file, which must be rejected with a clear message
    (out / "broken.pdf").write_bytes(b"%PDF-1.4\n1 0 obj << /Type /Catalog >> endobj\n%%garbage")
