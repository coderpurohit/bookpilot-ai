"""Generate a realistic test manuscript PDF.

All text here is original and written for testing, so it is safe to use for an
end-to-end publishing *dry run*. The generated book exercises: a title page,
copyright page, chapter headings, sub-headings, running headers, page numbers,
hyphenated line breaks, an embedded image, a ruled table, italic/bold spans,
and one scanned (image-only) page that requires OCR.

Usage:  python make_sample_pdf.py out.pdf
"""
from __future__ import annotations

import io
import sys
import textwrap

import pymupdf
from PIL import Image, ImageDraw, ImageFont

TITLE = "The Lantern Keeper's Almanac"
AUTHOR = "Test Author"

CHAPTERS = [
    ("Chapter 1: The Harbour at Dawn", [
        "The harbour woke before the town did. Gulls wheeled over the slate roofs while the first boats slipped their moorings, and the lantern keeper climbed the spiral stair for the last time that season.",
        "She had kept the light for eleven years. In that time the coast had changed its shape twice, once after the great storm and once after the engineers came with their concrete and their confident drawings.",
        "Nobody in the village remembered who had kept the light before her. The logbooks went back further than anyone's memory, written in a dozen different hands, each one careful, each one certain that the sea would be watched.",
    ]),
    ("Chapter 2: Tides and Tables", [
        "Every keeper learns the tides before learning anything else. The almanac on the desk listed them in neat columns, and she trusted it more than she trusted the radio.",
        "The table below is copied from the keeper's own notebook. It records the spring tides for the first week of the season.",
        "__TABLE__",
        "Reading the numbers aloud each morning had become a kind of prayer, though she would never have called it that.",
    ]),
    ("Chapter 3: The Engineer's Visit", [
        "He arrived on a Tuesday with a leather case and a theory. The light, he said, could be automated; a sensor and a timer would do what she had done by hand for a decade.",
        "__IMAGE__",
        "She showed him the logbooks. She showed him the entry from the night the fog came in so thick that the beam seemed to stop an arm's length from the glass.",
        "### What the Sensor Cannot See",
        "A sensor measures darkness. It does not measure *doubt*, the particular unease of a night that looks calm but is not.",
    ]),
    ("Chapter 4: The Last Entry", [
        "__SCANNED__",
    ]),
    ("Epilogue", [
        "The light still turns. Some nights, the villagers say, it hesitates for half a second before each sweep, as if someone were checking the horizon one more time.",
    ]),
]

SCANNED_TEXT = (
    "On the final night she wrote the last entry by hand. Wind from the west, "
    "moderate. Visibility good. All vessels accounted for. Then she closed "
    "the book, set it on the shelf beside the others, and went down the stairs "
    "without looking back."
)

BODY_FONT = "tiro"   # Times-Roman
BOLD_FONT = "tibo"   # Times-Bold
ITAL_FONT = "tiit"   # Times-Italic


def _make_illustration() -> bytes:
    img = Image.new("RGB", (800, 500), (20, 40, 70))
    d = ImageDraw.Draw(img)
    d.polygon([(380, 120), (420, 120), (440, 420), (360, 420)], fill=(230, 230, 220))
    d.rectangle([(370, 90), (430, 120)], fill=(250, 200, 60))
    for i in range(6):
        d.line([(400, 105), (800, 20 + i * 40)], fill=(250, 220, 120), width=2)
    d.rectangle([(0, 420), (800, 500)], fill=(30, 70, 110))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _make_scanned_page_image(heading: str, text: str) -> bytes:
    # 150 dpi letter page rendering of typed text, with slight noise like a scan.
    w, h = 1275, 1650
    img = Image.new("L", (w, h), 245)
    d = ImageDraw.Draw(img)
    f_head = f_body = None
    # DejaVu on Linux, the matching Windows serif fonts otherwise. The tiny bitmap default font
    # is a last resort only: Tesseract merges its tightly spaced words ("nightshe").
    for bold, regular in (("DejaVuSerif-Bold.ttf", "DejaVuSerif.ttf"), ("georgiab.ttf", "georgia.ttf"),
                          ("timesbd.ttf", "times.ttf")):
        try:
            f_head = ImageFont.truetype(bold, 44)
            f_body = ImageFont.truetype(regular, 30)
            break
        except OSError:
            continue
    if f_body is None:
        try:
            f_head, f_body = ImageFont.load_default(44), ImageFont.load_default(30)
        except TypeError:  # Pillow < 10.1
            f_head = f_body = ImageFont.load_default()
    d.text((150, 220), heading, fill=20, font=f_head)
    y = 360
    for line in textwrap.wrap(text, 58):
        d.text((150, y), line, fill=25, font=f_body)
        y += 50
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


class Writer:
    def __init__(self, doc: pymupdf.Document):
        self.doc = doc
        self.page = None
        self.y = 0
        self.page_no = 0

    def new_page(self, header: bool = True):
        self.page = self.doc.new_page(width=612, height=792)
        self.page_no += 1
        self.y = 90
        if header:
            self.page.insert_text((72, 40), TITLE, fontname=ITAL_FONT, fontsize=9)
            self.page.insert_text((300, 760), str(self.page_no), fontname=BODY_FONT, fontsize=9)

    def ensure(self, height: float):
        if self.y + height > 720:
            self.new_page()

    def paragraph(self, text: str, size: float = 11.5, font: str = BODY_FONT, gap: float = 10):
        lines = textwrap.wrap(text, 82)
        for ln in lines:
            self.ensure(size * 1.5)
            if "*" in ln:  # crude italic support for testing
                x = 72
                for i, part in enumerate(ln.split("*")):
                    fn = ITAL_FONT if i % 2 else font
                    self.page.insert_text((x, self.y), part, fontname=fn, fontsize=size)
                    x += pymupdf.get_text_length(part, fontname=fn, fontsize=size)
            else:
                self.page.insert_text((72, self.y), ln, fontname=font, fontsize=size)
            self.y += size * 1.45
        self.y += gap


def build(out_path: str) -> None:
    doc = pymupdf.open()
    w = Writer(doc)

    # Title page (no running head)
    w.new_page(header=False)
    w.page.insert_text((120, 300), TITLE, fontname=BOLD_FONT, fontsize=28)
    w.page.insert_text((230, 360), AUTHOR, fontname=BODY_FONT, fontsize=16)

    # Copyright page
    w.new_page(header=False)
    w.page.insert_text((72, 600), f"Copyright (c) 2026 {AUTHOR}. All rights reserved.", fontname=BODY_FONT, fontsize=9)
    w.page.insert_text((72, 615), "This sample manuscript was generated for software testing.", fontname=BODY_FONT, fontsize=9)

    for title, paras in CHAPTERS:
        if paras == ["__SCANNED__"]:
            w.new_page(header=False)
            png = _make_scanned_page_image(title, SCANNED_TEXT)
            w.page.insert_image(w.page.rect, stream=png)
            continue
        w.new_page()
        w.y = 160
        w.page.insert_text((72, w.y), title, fontname=BOLD_FONT, fontsize=22)
        w.y += 50
        for p in paras:
            if p == "__TABLE__":
                w.ensure(120)
                rows = [("Day", "High water", "Height (m)"), ("Monday", "05:42", "4.8"),
                        ("Tuesday", "06:30", "5.1"), ("Wednesday", "07:15", "5.3")]
                top = w.y
                for r, row in enumerate(rows):
                    for c, cell in enumerate(row):
                        rect = pymupdf.Rect(72 + c * 150, top + r * 22, 72 + (c + 1) * 150, top + (r + 1) * 22)
                        w.page.draw_rect(rect, color=(0, 0, 0), width=0.7)
                        w.page.insert_text((rect.x0 + 6, rect.y1 - 7), cell,
                                           fontname=BOLD_FONT if r == 0 else BODY_FONT, fontsize=10)
                w.y = top + len(rows) * 22 + 24
            elif p == "__IMAGE__":
                w.ensure(260)
                w.page.insert_image(pymupdf.Rect(136, w.y, 476, w.y + 212), stream=_make_illustration())
                w.y += 232
            elif p.startswith("### "):
                w.ensure(40)
                w.y += 6
                w.paragraph(p[4:], size=15, font=BOLD_FONT, gap=6)
            else:
                w.paragraph(p)
    doc.set_metadata({"title": TITLE, "author": AUTHOR})
    doc.save(out_path, garbage=3, deflate=True)
    doc.close()


if __name__ == "__main__":
    build(sys.argv[1] if len(sys.argv) > 1 else "sample_manuscript.pdf")
