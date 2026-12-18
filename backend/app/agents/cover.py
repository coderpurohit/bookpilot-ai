"""Agent 4 — Cover Design.

Each style is a layout function that emits draw operations. The same ops
render to a KDP-ready JPEG (Pillow, authoritative) and to an editable SVG.
No image-generation APIs are used: covers are typographic designs.
"""
from __future__ import annotations

import io
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from ..config import ASSETS_DIR

W, H = 1600, 2560  # KDP recommended ebook cover: 2560 px tall × 1600 px wide (1.6:1)
MIN_W, MIN_H = 625, 1000
MAX_BYTES = 50 * 1024 * 1024

FONTS = {
    "playfair": ("PlayfairDisplay.ttf", "Playfair Display"),
    "montserrat": ("Montserrat.ttf", "Montserrat"),
    "oswald": ("Oswald.ttf", "Oswald"),
    "lora": ("Lora.ttf", "Lora"),
    "cormorant": ("CormorantGaramond.ttf", "Cormorant Garamond"),
}
WEIGHT_NAMES = {300: "Light", 400: "Regular", 500: "Medium", 600: "SemiBold", 700: "Bold", 800: "ExtraBold", 900: "Black"}

_font_cache: dict[tuple, ImageFont.FreeTypeFont] = {}


def font(key: str, size: int, weight: int = 400) -> ImageFont.FreeTypeFont:
    ck = (key, size, weight)
    if ck in _font_cache:
        return _font_cache[ck]
    f = ImageFont.truetype(str(ASSETS_DIR / "fonts" / FONTS[key][0]), size)
    try:
        names = [n.decode() if isinstance(n, bytes) else n for n in f.get_variation_names()]
        target = WEIGHT_NAMES.get(weight, "Regular")
        if target not in names:  # closest available weight
            order = sorted(WEIGHT_NAMES, key=lambda w: abs(w - weight))
            target = next((WEIGHT_NAMES[w] for w in order if WEIGHT_NAMES[w] in names), names[0])
        f.set_variation_by_name(target)
    except (OSError, AttributeError):
        pass
    _font_cache[ck] = f
    return f


def hex_rgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


@dataclass
class Text:
    lines: list[str]
    font_key: str
    weight: int
    size: int
    color: str
    x0: int
    x1: int
    y: int  # top of first line
    align: str = "center"
    line_height: float = 1.15
    tracking: int = 0  # extra px between letters

    def height(self) -> int:
        return int(self.size * self.line_height * len(self.lines))


@dataclass
class Ops:
    ops: list[tuple] = field(default_factory=list)

    def rect(self, x0, y0, x1, y1, fill, opacity=1.0):
        self.ops.append(("rect", x0, y0, x1, y1, fill, opacity))

    def gradient(self, x0, y0, x1, y1, c1, c2, angle=90):
        self.ops.append(("grad", x0, y0, x1, y1, c1, c2, angle))

    def circle(self, cx, cy, r, fill, opacity=1.0):
        self.ops.append(("circle", cx, cy, r, fill, opacity))

    def ring(self, cx, cy, r, width, color, opacity=1.0):
        self.ops.append(("ring", cx, cy, r, width, color, opacity))

    def line(self, x0, y0, x1, y1, color, width, opacity=1.0):
        self.ops.append(("line", x0, y0, x1, y1, color, width, opacity))

    def text(self, t: Text):
        self.ops.append(("text", t))


def _text_width(s: str, f: ImageFont.FreeTypeFont, tracking: int) -> float:
    return f.getlength(s) + tracking * max(0, len(s) - 1)


def wrap_fit(text: str, font_key: str, weight: int, max_size: int, min_size: int, width: int,
             max_lines: int, tracking: int = 0, upper: bool = False) -> tuple[list[str], int]:
    """Largest font size at which ``text`` wraps into ≤ max_lines lines of ≤ width px."""
    text = (text.upper() if upper else text).strip()
    if not text:
        return [], min_size
    words = text.split()
    size = max_size
    while size >= min_size:
        f = font(font_key, size, weight)
        lines, cur = [], ""
        ok = True
        for w in words:
            trial = f"{cur} {w}".strip()
            if _text_width(trial, f, tracking) <= width:
                cur = trial
            else:
                if cur:
                    lines.append(cur)
                cur = w
                if _text_width(w, f, tracking) > width:
                    ok = False
        if cur:
            lines.append(cur)
        if ok and len(lines) <= max_lines:
            return _balance(lines, f, width, tracking), size
        size -= 4
    # Could not fit: hard-truncate at min size
    f = font(font_key, min_size, weight)
    return _balance(lines[:max_lines], f, width, tracking), min_size


def _balance(lines: list[str], f, width: int, tracking: int) -> list[str]:
    """Avoid a lonely last word by rebalancing two-line titles."""
    if len(lines) == 2 and len(lines[1].split()) == 1 and len(lines[0].split()) > 2:
        a = lines[0].split()
        cand = [" ".join(a[:-1]), f"{a[-1]} {lines[1]}"]
        if all(_text_width(c, f, tracking) <= width for c in cand):
            return cand
    return lines


# --------------------------------------------------------------------------- styles
PALETTES = {
    "midnight": {"bg": "#0b1a33", "bg2": "#132b52", "accent": "#d4af37", "text": "#f5efe0"},
    "emerald": {"bg": "#05392d", "bg2": "#0b5e49", "accent": "#7ee2b8", "text": "#f2fbf7"},
    "ivory": {"bg": "#f4efe6", "bg2": "#e9e1d3", "accent": "#8a1c1c", "text": "#1d1b19"},
    "bold": {"bg": "#111418", "bg2": "#e4572e", "accent": "#e4572e", "text": "#ffffff"},
    "sunset": {"bg": "#2b1b4a", "bg2": "#e2725b", "accent": "#ffd28a", "text": "#fff7ec"},
    "editorial": {"bg": "#fbfaf7", "bg2": "#10b981", "accent": "#0f766e", "text": "#0f172a"},
}

STYLES = {
    "midnight": {"label": "Midnight Classic", "description": "Navy gradient, gold frame, elegant serif.",
                 "fonts": ("playfair", "montserrat")},
    "emerald": {"label": "Emerald Modern", "description": "Deep green, geometric rings, bold sans.",
                "fonts": ("montserrat", "montserrat")},
    "ivory": {"label": "Ivory Minimal", "description": "Light literary look with fine rules.",
              "fonts": ("cormorant", "montserrat")},
    "bold": {"label": "Bold Block", "description": "High-contrast colour block, condensed caps.",
             "fonts": ("oswald", "oswald")},
    "sunset": {"label": "Sunset Horizon", "description": "Warm gradient with a rising sun.",
               "fonts": ("lora", "montserrat")},
    "editorial": {"label": "Editorial Band", "description": "Clean white with a strong colour band.",
                  "fonts": ("playfair", "montserrat")},
}


def _colors(params: dict) -> dict:
    base = dict(PALETTES[params.get("style", "midnight")])
    for k in ("bg", "bg2", "accent", "text"):
        v = params.get(f"color_{k}")
        if isinstance(v, str) and v.startswith("#") and len(v) in (4, 7):
            base[k] = v
    return base


def layout(params: dict) -> Ops:
    style = params.get("style", "midnight")
    if style not in STYLES:
        raise ValueError(f"unknown cover style '{style}'")
    c = _colors(params)
    title = (params.get("title") or "Untitled").strip()
    subtitle = (params.get("subtitle") or "").strip()
    author = (params.get("author") or "").strip()
    scale = float(params.get("title_scale", 1.0))
    scale = min(1.4, max(0.6, scale))
    tfont, sfont = STYLES[style]["fonts"]
    if params.get("title_font") in FONTS:
        tfont = params["title_font"]
    o = Ops()

    def title_block(y, x0, x1, align, weight, max_size, max_lines=4, upper=False, tracking=0, color=None,
                    max_h=None):
        size_cap = int(max_size * scale)
        while True:
            lines, size = wrap_fit(title, tfont, weight, size_cap, 60, x1 - x0, max_lines, tracking, upper)
            t = Text(lines, tfont, weight, size, color or c["text"], x0, x1, y, align, 1.08, tracking)
            if max_h is None or t.height() <= max_h or size_cap <= 64:
                break
            size_cap = size - 8
        o.text(t)
        return t

    def small(text, y, x0, x1, align, size, weight=500, upper=True, tracking=8, color=None, fkey=None, lines=2):
        if not text:
            return None
        ls, sz = wrap_fit(text, fkey or sfont, weight, size, 28, x1 - x0, lines, tracking, upper)
        t = Text(ls, fkey or sfont, weight, sz, color or c["text"], x0, x1, y, align, 1.25, tracking)
        o.text(t)
        return t

    if style == "midnight":
        o.gradient(0, 0, W, H, c["bg"], c["bg2"], 90)
        o.rect(70, 70, W - 70, 74, c["accent"]); o.rect(70, H - 74, W - 70, H - 70, c["accent"])
        o.rect(70, 70, 74, H - 70, c["accent"]); o.rect(W - 74, 70, W - 70, H - 70, c["accent"])
        o.ring(W // 2, 560, 120, 3, c["accent"], 0.9)
        o.circle(W // 2, 560, 14, c["accent"])
        t = title_block(860, 180, W - 180, "center", 700, 190)
        y = t.y + t.height() + 60
        o.line(W // 2 - 140, y, W // 2 + 140, y, c["accent"], 4)
        if subtitle:
            small(subtitle, y + 70, 220, W - 220, "center", 64, 400, upper=False, tracking=0, fkey="playfair", lines=3)
        small(author, H - 330, 180, W - 180, "center", 80, 600, tracking=14, color=c["accent"])
    elif style == "emerald":
        o.gradient(0, 0, W, H, c["bg"], c["bg2"], 45)
        for i, r in enumerate((700, 540, 380)):
            o.ring(W - 120, 520, r, 6, c["accent"], 0.18 + 0.12 * i)
        o.circle(W - 120, 520, 140, c["accent"], 0.85)
        o.rect(140, 1180, 320, 1196, c["accent"])
        t = title_block(1260, 140, W - 140, "left", 800, 200, max_lines=4)
        if subtitle:
            small(subtitle, t.y + t.height() + 50, 140, W - 220, "left", 64, 400, upper=False, tracking=0, lines=3)
        small(author, H - 300, 140, W - 140, "left", 84, 700, tracking=10, color=c["accent"])
    elif style == "ivory":
        o.rect(0, 0, W, H, c["bg"])
        o.rect(110, 110, W - 110, H - 110, c["bg2"], 0.35)
        o.line(200, 420, W - 200, 420, c["text"], 3); o.line(200, 432, W - 200, 432, c["text"], 1)
        o.line(200, H - 520, W - 200, H - 520, c["text"], 1); o.line(200, H - 508, W - 200, H - 508, c["text"], 3)
        t = title_block(760, 200, W - 200, "center", 600, 210)
        if subtitle:
            small(subtitle, t.y + t.height() + 70, 240, W - 240, "center", 70, 400, upper=False, tracking=0,
                  fkey="cormorant", color=c["accent"], lines=3)
        small(author, H - 420, 200, W - 200, "center", 64, 500, tracking=16)
    elif style == "bold":
        o.rect(0, 0, W, H, c["bg"])
        o.rect(0, 0, W, int(H * 0.62), c["bg2"])
        o.rect(0, int(H * 0.62), W, int(H * 0.62) + 24, c["text"])
        t = title_block(260, 120, W - 120, "left", 700, 300, max_lines=4, upper=True, tracking=4,
                        max_h=int(H * 0.62) - 380)
        if subtitle:
            small(subtitle, int(H * 0.62) + 120, 120, W - 120, "left", 70, 400, upper=False, tracking=0, lines=3)
        small(author, H - 300, 120, W - 120, "left", 110, 600, tracking=12, color=c["accent"])
    elif style == "sunset":
        o.gradient(0, 0, W, H, c["bg"], c["bg2"], 90)
        o.circle(W // 2, int(H * 0.70), 420, c["accent"], 0.85)
        o.rect(0, int(H * 0.70), W, H, c["bg"], 0.88)
        for i in range(5):
            y = int(H * 0.70) + 40 + i * 46
            o.line(W // 2 - 380 + i * 50, y, W // 2 + 380 - i * 50, y, c["accent"], 6, 0.5 - i * 0.08)
        t = title_block(360, 160, W - 160, "center", 700, 200)
        if subtitle:
            small(subtitle, t.y + t.height() + 60, 200, W - 200, "center", 66, 400, upper=False, tracking=0,
                  fkey="lora", lines=3)
        small(author, H - 300, 160, W - 160, "center", 76, 600, tracking=14, color=c["accent"])
    elif style == "editorial":
        o.rect(0, 0, W, H, c["bg"])
        o.rect(0, 0, 260, H, c["bg2"])
        o.rect(260, 0, 276, H, c["accent"])
        o.rect(400, 380, 560, 396, c["accent"])
        t = title_block(470, 400, W - 140, "left", 900, 200, max_lines=5)
        if subtitle:
            small(subtitle, t.y + t.height() + 60, 400, W - 160, "left", 64, 400, upper=False, tracking=0, lines=3)
        small(author, H - 320, 400, W - 140, "left", 80, 600, tracking=10, color=c["accent"])
    return o


# --------------------------------------------------------------------------- renderers
def _line_x(t: Text, line: str, f) -> float:
    w = _text_width(line, f, t.tracking)
    if t.align == "center":
        return t.x0 + (t.x1 - t.x0 - w) / 2
    if t.align == "right":
        return t.x1 - w
    return t.x0


def render_png(ops: Ops, scale: float = 1.0) -> Image.Image:
    img = Image.new("RGB", (W, H), (0, 0, 0))
    for op in ops.ops:
        kind = op[0]
        if kind == "grad":
            _, x0, y0, x1, y1, c1, c2, angle = op
            a, b = hex_rgb(c1), hex_rgb(c2)
            grad = Image.new("RGB", (x1 - x0, y1 - y0))
            gw, gh = grad.size
            rad = math.radians(angle)
            # project each pixel onto the gradient direction using a small image then upscale
            small = Image.new("RGB", (64, 64))
            px = small.load()
            for yy in range(64):
                for xx in range(64):
                    tval = ((xx / 63) * math.cos(rad) + (yy / 63) * math.sin(rad))
                    tval = tval / (abs(math.cos(rad)) + abs(math.sin(rad)) or 1)
                    tval = min(1, max(0, tval))
                    px[xx, yy] = tuple(int(a[i] + (b[i] - a[i]) * tval) for i in range(3))
            grad = small.resize((gw, gh), Image.BICUBIC)
            img.paste(grad, (x0, y0))
            continue
        overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(overlay)
        if kind == "rect":
            _, x0, y0, x1, y1, fill, op_ = op
            d.rectangle([x0, y0, x1, y1], fill=hex_rgb(fill) + (int(255 * op_),))
        elif kind == "circle":
            _, cx, cy, r, fill, op_ = op
            d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=hex_rgb(fill) + (int(255 * op_),))
        elif kind == "ring":
            _, cx, cy, r, width, color, op_ = op
            d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=hex_rgb(color) + (int(255 * op_),), width=width)
        elif kind == "line":
            _, x0, y0, x1, y1, color, width, op_ = op
            d.line([x0, y0, x1, y1], fill=hex_rgb(color) + (int(255 * max(0, op_)),), width=width)
        elif kind == "text":
            t: Text = op[1]
            f = font(t.font_key, t.size, t.weight)
            y = t.y
            for line in t.lines:
                x = _line_x(t, line, f)
                if t.tracking:
                    for ch in line:
                        d.text((x, y), ch, font=f, fill=hex_rgb(t.color) + (255,))
                        x += f.getlength(ch) + t.tracking
                else:
                    d.text((x, y), line, font=f, fill=hex_rgb(t.color) + (255,))
                y += int(t.size * t.line_height)
        img = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
    if scale != 1.0:
        img = img.resize((int(W * scale), int(H * scale)), Image.LANCZOS)
    return img


def render_svg(ops: Ops) -> str:
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">']
    defs, gid = [], 0
    for op in ops.ops:
        kind = op[0]
        if kind == "grad":
            _, x0, y0, x1, y1, c1, c2, angle = op
            gid += 1
            rad = math.radians(angle)
            defs.append(
                f'<linearGradient id="g{gid}" x1="0" y1="0" x2="{abs(math.cos(rad)):.3f}" y2="{abs(math.sin(rad)):.3f}">'
                f'<stop offset="0" stop-color="{c1}"/><stop offset="1" stop-color="{c2}"/></linearGradient>')
            parts.append(f'<rect x="{x0}" y="{y0}" width="{x1 - x0}" height="{y1 - y0}" fill="url(#g{gid})"/>')
        elif kind == "rect":
            _, x0, y0, x1, y1, fill, o_ = op
            parts.append(f'<rect x="{x0}" y="{y0}" width="{x1 - x0}" height="{y1 - y0}" fill="{fill}" opacity="{o_}"/>')
        elif kind == "circle":
            _, cx, cy, r, fill, o_ = op
            parts.append(f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{fill}" opacity="{o_}"/>')
        elif kind == "ring":
            _, cx, cy, r, width, color, o_ = op
            parts.append(f'<circle cx="{cx}" cy="{cy}" r="{r - width / 2}" fill="none" stroke="{color}" '
                         f'stroke-width="{width}" opacity="{o_}"/>')
        elif kind == "line":
            _, x0, y0, x1, y1, color, width, o_ = op
            parts.append(f'<line x1="{x0}" y1="{y0}" x2="{x1}" y2="{y1}" stroke="{color}" stroke-width="{width}" '
                         f'opacity="{max(0, o_)}"/>')
        elif kind == "text":
            t: Text = op[1]
            family = FONTS[t.font_key][1]
            anchor = {"center": "middle", "left": "start", "right": "end"}[t.align]
            x = {"center": (t.x0 + t.x1) / 2, "left": t.x0, "right": t.x1}[t.align]
            f = font(t.font_key, t.size, t.weight)
            ascent = f.getmetrics()[0]
            y = t.y + ascent
            for line in t.lines:
                parts.append(
                    f'<text x="{x:.0f}" y="{y:.0f}" font-family="\'{family}\', serif" font-size="{t.size}" '
                    f'font-weight="{t.weight}" letter-spacing="{t.tracking}" fill="{t.color}" '
                    f'text-anchor="{anchor}">{escape(line)}</text>')
                y += int(t.size * t.line_height)
    if defs:
        parts.insert(1, "<defs>" + "".join(defs) + "</defs>")
    parts.append("</svg>")
    return "\n".join(parts)


def to_jpeg_bytes(img: Image.Image, quality: int = 92) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=quality, optimize=True, progressive=False, dpi=(300, 300))
    return buf.getvalue()


def validate_cover_image(path: Path) -> dict[str, Any]:
    """Check a cover file against KDP eBook cover guidelines."""
    issues = []
    size = path.stat().st_size
    try:
        with Image.open(path) as im:
            fmt, (w, h), mode = im.format, im.size, im.mode
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "issues": [{"severity": "error", "message": f"Not a readable image: {e}"}]}
    if fmt not in ("JPEG", "TIFF"):
        issues.append({"severity": "error", "message": f"KDP requires JPEG or TIFF covers (this is {fmt})."})
    if w < MIN_W or h < MIN_H:
        issues.append({"severity": "error", "message": f"Too small: {w}×{h}px. Minimum is {MIN_W}×{MIN_H}px."})
    elif h < 2500:
        issues.append({"severity": "warning",
                       "message": f"{w}×{h}px is accepted, but KDP recommends 1600×2560px for high-definition devices."})
    if w > 10000 or h > 10000:
        issues.append({"severity": "error", "message": "Images over 10,000px on a side are rejected."})
    ratio = h / w if w else 0
    if ratio and abs(ratio - 1.6) > 0.1:
        issues.append({"severity": "warning", "message": f"Aspect ratio {ratio:.2f}:1 — KDP's ideal is 1.6:1."})
    if size > MAX_BYTES:
        issues.append({"severity": "error", "message": "Cover file must be under 50 MB."})
    if mode not in ("RGB", "L"):
        issues.append({"severity": "warning", "message": f"Colour mode {mode}; KDP expects RGB."})
    return {"ok": not any(i["severity"] == "error" for i in issues), "issues": issues, "width": w, "height": h,
            "format": fmt, "size_bytes": size, "mode": mode}


def thumbnail_check(ops: Ops) -> list[dict]:
    """Titles must stay legible on Amazon's small thumbnails (~ 160px wide)."""
    out = []
    for op in ops.ops:
        if op[0] == "text":
            t: Text = op[1]
            px_at_thumb = t.size * 160 / W
            if t is next((o[1] for o in ops.ops if o[0] == "text"), None) and px_at_thumb < 9:
                out.append({"severity": "warning",
                            "message": "The title is small at thumbnail size; consider a shorter title line or larger scale."})
            break
    return out


def normalize_upload(src: Path, dest: Path) -> dict[str, Any]:
    """Convert an uploaded cover (JPEG/PNG/TIFF/WebP) to an RGB JPEG; never upscale."""
    with Image.open(src) as im:
        im.load()
        if im.mode in ("RGBA", "LA", "P"):
            bg = Image.new("RGB", im.size, (255, 255, 255))
            im_rgba = im.convert("RGBA")
            bg.paste(im_rgba, mask=im_rgba.split()[-1])
            im = bg
        elif im.mode != "RGB":
            im = im.convert("RGB")
        dest.write_bytes(to_jpeg_bytes(im, 94))
    return validate_cover_image(dest)
