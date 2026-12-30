"""The economy's pictures, drawn in each server's own look.

A `Look` is one of seven styles (neon, pastel, gothic, luxury, minimal, Y2K, cozy) worked out from an accent colour:
the server icon's strongest colour, or one admins pick. Every picture is built from the same small kit (background,
panels, headings, big numbers, chips, bars, avatars), and each style draws those its own way, so a wallet, a
leaderboard, a shop, a receipt, a trading card, a pot, a season podium and a bounty board always match each other
and the server.
"""

from __future__ import annotations

import colorsys
import io
import math
import random
from dataclasses import dataclass
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFilter

from .drawing import Canvas, glow_shape, neon_text

STYLES = ("neon", "pastel", "gothic", "luxury", "minimal", "y2k", "cozy")
GOLD = (226, 190, 106)
SYKE_GOLD = (255, 199, 56)

RARITIES = ("common", "uncommon", "rare", "epic", "legendary", "mythic")
RARITY_NAMES = {"common": "Common", "uncommon": "Uncommon", "rare": "Rare", "epic": "Epic", "legendary": "Legendary",
                "mythic": "Mythic"}
# Frame colours by rarity (common and uncommon follow the server's own look).
RARITY_FRAMES = {"rare": ((142, 197, 255), (214, 226, 240)), "epic": ((168, 85, 247), (236, 72, 153)),
                 "legendary": ((253, 230, 138), (245, 158, 11)), "mythic": ((255, 110, 180), (90, 200, 255))}


# ── colour helpers ──────────────────────────────────────────────────────────

def hls(h: float, l: float, s: float) -> tuple[int, int, int]:
    r, g, b = colorsys.hls_to_rgb(h % 1.0, max(0.0, min(1.0, l)), max(0.0, min(1.0, s)))
    return int(r * 255), int(g * 255), int(b * 255)


def to_hls(rgb) -> tuple[float, float, float]:
    return colorsys.rgb_to_hls(*(c / 255 for c in rgb[:3]))


def mix(a, b, t: float) -> tuple[int, int, int]:
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def rgba(c, a: int = 255) -> tuple[int, int, int, int]:
    return (int(c[0]), int(c[1]), int(c[2]), int(a))


def luminance(c) -> float:
    def ch(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * ch(c[0]) + 0.7152 * ch(c[1]) + 0.0722 * ch(c[2])


def contrast(a, b) -> float:
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def icon_accent(img: Image.Image | None) -> tuple[int, int, int] | None:
    """The server icon's strongest colour: saturated, not too dark or pale, and used a fair bit."""
    if img is None:
        return None
    small = img.convert("RGBA").resize((40, 40))
    data = small.get_flattened_data() if hasattr(small, "get_flattened_data") else small.getdata()
    pixels = [p[:3] for p in data if p[3] > 140]
    if len(pixels) < 20:
        return None
    strip = Image.new("RGB", (len(pixels), 1))
    strip.putdata(pixels)
    q = strip.quantize(colors=8, method=Image.Quantize.MEDIANCUT)
    pal = q.getpalette() or []
    best, best_score = None, 0.0
    for count, idx in q.getcolors() or []:
        rgb = tuple(pal[idx * 3: idx * 3 + 3])
        h, light, sat = to_hls(rgb)
        if light < 0.16 or light > 0.9:
            continue
        score = (sat ** 1.2) * math.sqrt(count) * (1.15 - abs(light - 0.55))
        if score > best_score:
            best, best_score = rgb, score
    if best is None or to_hls(best)[2] < 0.12:
        # a black-and-white icon: keep its main tone
        counts = sorted(q.getcolors() or [], reverse=True)
        return tuple(pal[counts[0][1] * 3: counts[0][1] * 3 + 3]) if counts else None
    return best


def auto_style(accent) -> str:
    h, light, sat = to_hls(accent)
    if sat < 0.14:
        return "minimal"
    if light > 0.72:
        return "pastel"
    if light < 0.28:
        return "gothic"
    return "neon"


# ── the look ────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Look:
    style: str
    accent: tuple
    accent2: tuple
    bg: tuple
    bg2: tuple
    panel: tuple          # rgba
    line: tuple           # rgba
    text: tuple
    muted: tuple
    on_accent: tuple
    radius: float
    display: str          # font for headings
    numbers: str          # font for big numbers
    body: str
    dark: bool


def make_look(style: str, accent=None, icon: Image.Image | None = None) -> Look:
    base = tuple(accent) if accent else (icon_accent(icon) or SYKE_GOLD)
    if style not in STYLES:
        style = auto_style(base)
    h, light, sat = to_hls(base)
    sat_c = max(sat, 0.35) if sat > 0.1 else sat
    if style == "neon":
        acc = hls(h, max(0.58, min(light, 0.68)), max(sat_c, 0.85))
        return Look(style, acc, hls(h + 0.11, 0.62, 0.9), hls(h, 0.065, min(sat_c, 0.55)),
                    hls(h + 0.06, 0.13, min(sat_c, 0.6)), (255, 255, 255, 14), rgba(acc, 120), (250, 250, 253),
                    hls(h, 0.78, 0.3), (12, 10, 16), 16, "condensed", "condensed", "medium", True)
    if style == "pastel":
        acc = hls(h, 0.66, max(sat_c, 0.65))
        text = hls(h, 0.22, min(0.55, sat_c))
        return Look(style, acc, hls(h + 0.1, 0.76, 0.7), hls(h, 0.935, 0.65), hls(h + 0.09, 0.9, 0.6),
                    (255, 255, 255, 220), rgba(hls(h, 0.82, 0.55)), text, hls(h, 0.45, 0.22), text,
                    26, "bold", "bold", "medium", False)
    if style == "gothic":
        acc = hls(h, 0.42, max(0.45, min(sat_c, 0.7))) if sat > 0.1 else (150, 32, 48)
        return Look(style, acc, (196, 168, 118), hls(h, 0.045, 0.25), hls(h, 0.1, 0.3), (255, 255, 255, 9),
                    (196, 168, 118, 120), (236, 228, 214), (150, 138, 124), (236, 228, 214), 0,
                    "serif", "serif", "inter", True)
    if style == "luxury":
        deep = hls(h, 0.075, min(0.35, sat_c)) if sat > 0.1 else (16, 16, 18)
        return Look(style, GOLD, hls(h, 0.7, 0.5), deep, hls(h, 0.12, min(0.4, sat_c)), (255, 255, 255, 8),
                    (226, 190, 106, 150), (246, 239, 226), (174, 162, 140), (24, 18, 10), 6,
                    "serif-bold", "serif", "inter", True)
    if style == "minimal":
        acc = hls(h, 0.44, min(max(sat_c, 0.5), 0.8)) if sat > 0.1 else (32, 32, 36)
        return Look(style, acc, hls(h, 0.62, min(sat_c, 0.6)), (246, 246, 244), (240, 240, 237), (255, 255, 255, 255),
                    (0, 0, 0, 24), (22, 22, 26), (112, 112, 118), (255, 255, 255), 12, "bold", "bold", "inter", False)
    if style == "y2k":
        acc = hls(h, 0.55, 1.0)
        return Look(style, acc, hls(h + 0.5, 0.6, 1.0), hls(h, 0.8, 0.9), hls(h + 0.45, 0.82, 0.9),
                    (255, 255, 255, 150), (255, 255, 255, 235), hls(h, 0.2, 0.7), hls(h, 0.38, 0.4),
                    (255, 255, 255), 30, "bold", "bold", "medium", False)
    # cozy
    paper = mix((247, 238, 222), base, 0.07)
    warm = mix(base, (176, 98, 56), 0.55)
    return Look("cozy", warm, (112, 140, 92), paper, mix((238, 224, 200), base, 0.08), (255, 251, 243, 235),
                (110, 80, 58, 90), (70, 50, 36), (138, 110, 88), (255, 250, 240), 18, "serif-bold", "bold",
                "medium", False)


# ── text ────────────────────────────────────────────────────────────────────

def clean(text: str) -> str:
    """Drop what the fonts can't draw (emoji, exotic symbols) so a picture never shows boxes."""
    out = "".join(c for c in (text or "") if c == "\n" or 0x20 <= ord(c) < 0x2500 or c in "✦★")
    return " ".join(out.split()) or ""


def fit(cv: Canvas, text: str, kind: str, size: float, width: float, low: float = 12) -> float:
    while size > low and cv.text_width(text, kind, size) > width:
        size -= 1
    return size


def shorten(cv: Canvas, text: str, kind: str, size: float, width: float) -> str:
    if cv.text_width(text, kind, size) <= width:
        return text
    while text and cv.text_width(text + "…", kind, size) > width:
        text = text[:-1]
    return text.rstrip() + "…"


def wrap(cv: Canvas, text: str, kind: str, size: float, width: float, lines: int = 2) -> list[str]:
    out, line = [], ""
    for word in text.split():
        trial = f"{line} {word}".strip()
        if cv.text_width(trial, kind, size) <= width or not line:
            line = trial
        else:
            out.append(line)
            line = word
            if len(out) == lines:
                break
    if line and len(out) < lines:
        out.append(line)
    if len(out) == lines and " ".join(out) != " ".join(text.split()):
        out[-1] = shorten(cv, out[-1] + " …", kind, size, width)
    return out


# ── a canvas that blends ────────────────────────────────────────────────────

def _opaque(*colours) -> bool:
    return all(c is None or len(c) < 4 or c[3] >= 255 for c in colours)


def _bounds(pts, pad: float) -> tuple[float, float, float, float]:
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad


class BlendCanvas(Canvas):
    """Pillow writes a see-through colour straight into an RGBA picture (punching a hole) instead of blending it.
    This canvas draws anything see-through on a small layer and composites it, so panels and glows blend."""

    def soft(self, radius: float, draw) -> None:
        """Big blurry shapes (glows, blobs, vignettes), drawn and blurred at an eighth of the size: they look the
        same and cost a fraction."""
        low = Canvas(self.w, self.h, self.S / 8, origin=(self.ox, self.oy))
        draw(low)
        blurred = low.img.filter(ImageFilter.GaussianBlur(max(1.0, radius * self.S / 8)))
        self.img.alpha_composite(blurred.resize(self.img.size, Image.BILINEAR))

    def png(self) -> bytes:
        out = self.img.resize((int(self.w), int(self.h)), Image.LANCZOS)
        buf = io.BytesIO()
        out.save(buf, "PNG", compress_level=3)
        return buf.getvalue()

    def rrect(self, box, r, fill=None, outline=None, width=1.0) -> None:
        if _opaque(fill, outline):
            return Canvas.rrect(self, box, r, fill, outline, width)
        layer = self.sub(box, pad=width + 2)
        Canvas.rrect(layer, box, r, fill, outline, width)
        self.over(layer)

    def rect(self, box, fill=None, outline=None, width=1.0) -> None:
        if _opaque(fill, outline):
            return Canvas.rect(self, box, fill, outline, width)
        layer = self.sub(box, pad=width + 2)
        Canvas.rect(layer, box, fill, outline, width)
        self.over(layer)

    def ellipse(self, box, fill=None, outline=None, width=1.0) -> None:
        if _opaque(fill, outline):
            return Canvas.ellipse(self, box, fill, outline, width)
        layer = self.sub(box, pad=width + 2)
        Canvas.ellipse(layer, box, fill, outline, width)
        self.over(layer)

    def polygon(self, pts, fill=None, outline=None) -> None:
        if _opaque(fill, outline):
            return Canvas.polygon(self, pts, fill, outline)
        layer = self.sub(_bounds(pts, 2), pad=0)
        Canvas.polygon(layer, pts, fill, outline)
        self.over(layer)

    def line(self, pts, fill, width=1.0) -> None:
        if _opaque(fill):
            return Canvas.line(self, pts, fill, width)
        layer = self.sub(_bounds(pts, width + 2), pad=0)
        Canvas.line(layer, pts, fill, width)
        self.over(layer)

    def text(self, xy, text, kind="bold", size=20, fill=(255, 255, 255), anchor="mm", stroke=0.0,
             stroke_fill=None) -> None:
        if _opaque(fill, stroke_fill):
            return Canvas.text(self, xy, text, kind, size, fill, anchor, stroke, stroke_fill)
        w = self.text_width(text, kind, size) + size + stroke * 2
        x, y = xy
        layer = self.sub((x - w, y - size * 1.6, x + w, y + size * 1.6), pad=0)
        Canvas.text(layer, xy, text, kind, size, fill, anchor, stroke, stroke_fill)
        self.over(layer)


# ── drawing kit ─────────────────────────────────────────────────────────────

def _scaled(img: Image.Image, w: float, h: float, S: int) -> Image.Image:
    return img.convert("RGBA").resize((max(1, int(w * S)), max(1, int(h * S))), Image.LANCZOS)


def hgrad(w: int, h: int, left, right) -> Image.Image:
    row = Image.new("RGBA", (w, 1))
    for x in range(w):
        t = x / max(1, w - 1)
        row.putpixel((x, 0), rgba(mix(left, right, t), 255 if len(left) < 4 else left[3]))
    return row.resize((w, h))


@lru_cache(maxsize=64)
def _diag_small(a: tuple, b: tuple) -> Image.Image:
    small = Image.new("RGBA", (32, 32))
    px = small.load()
    for y in range(32):
        for x in range(32):
            px[x, y] = rgba(mix(a, b, (x + y) / 62))
    return small


def diag(w: int, h: int, a, b) -> Image.Image:
    """A diagonal two-colour gradient (top-left to bottom-right)."""
    return _diag_small(tuple(a[:3]), tuple(b[:3])).resize((w, h), Image.BILINEAR)


@lru_cache(maxsize=32)
def _noise(w: int, h: int, seed: int, alpha: int) -> Image.Image:
    rnd = random.Random(seed)
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    for _ in range(w * h // 900):
        x, y = rnd.randrange(w), rnd.randrange(h)
        d.point((x, y), fill=(0, 0, 0, rnd.randrange(alpha // 2, alpha)))
    return img


class Kit:
    """The look's way of drawing each part of a picture."""

    def __init__(self, look: Look, cv: Canvas) -> None:
        self.L, self.cv, self.S = look, cv, cv.S

    # backgrounds

    def background(self, seed: int = 7, frame: bool = True) -> None:
        L, cv, S = self.L, self.cv, self.S
        W, H = int(cv.w * S), int(cv.h * S)
        if L.style == "y2k":
            cv.img.alpha_composite(diag(W, H, L.bg, L.bg2))
        else:
            cv.img.alpha_composite(diag(W, H, L.bg, L.bg2) if L.style in ("neon", "pastel", "luxury", "gothic")
                                   else Image.new("RGBA", (W, H), rgba(L.bg)))
        rnd = random.Random(seed)
        if L.style == "neon":
            grid = cv.layer()
            for x in range(0, int(cv.w) + 1, 40):
                grid.line([(x, 0), (x, cv.h)], rgba(L.accent, 16), 1)
            for y in range(0, int(cv.h) + 1, 40):
                grid.line([(0, y), (cv.w, y)], rgba(L.accent, 16), 1)
            cv.over(grid)
            def glow(c):
                c.circle(cv.w * 0.85, cv.h * 0.1, cv.h * 0.55, fill=rgba(L.accent, 46))
                c.circle(cv.w * 0.08, cv.h * 1.0, cv.h * 0.5, fill=rgba(L.accent2, 34))
            self.soft(60, glow)
        elif L.style == "pastel":
            spots = [(rnd.uniform(0, cv.w), rnd.uniform(0, cv.h), rnd.uniform(0.15, 0.32) * cv.h * 1.6,
                      rnd.choice((L.accent, L.accent2))) for _ in range(5)]
            self.soft(50, lambda c: [c.circle(x, y, r, fill=rgba(col, 60)) for x, y, r, col in spots])
            dots = cv.layer()
            for x in range(14, int(cv.w), 28):
                for y in range(14, int(cv.h), 28):
                    dots.circle(x, y, 1.3, fill=(255, 255, 255, 120))
            cv.over(dots)
        elif L.style == "gothic":
            self.soft(80, lambda c: c.ellipse((-cv.w * 0.2, -cv.h * 0.4, cv.w * 1.2, cv.h * 1.4),
                                              fill=rgba(L.accent, 26)))
            if frame:
                self.frame_gothic((10, 10, cv.w - 10, cv.h - 10))
        elif L.style == "luxury":
            self.soft(30, lambda c: c.polygon([(cv.w * 0.55, 0), (cv.w * 0.75, 0), (cv.w * 0.45, cv.h),
                                               (cv.w * 0.25, cv.h)], fill=(255, 255, 255, 10)))
            if frame:
                cv.rect((14, 14, cv.w - 14, cv.h - 14), outline=rgba(GOLD, 150), width=1.2)
                cv.rect((20, 20, cv.w - 20, cv.h - 20), outline=rgba(GOLD, 60), width=1)
        elif L.style == "minimal":
            if frame:
                cv.rect((0, 0, 8, cv.h), fill=rgba(L.accent))
        elif L.style == "y2k":
            self.soft(20, lambda c: c.ellipse((-cv.w * 0.1, -cv.h * 0.9, cv.w * 1.1, cv.h * 0.45),
                                              fill=(255, 255, 255, 70)))
            for _ in range(9):
                self.sparkle(rnd.uniform(20, cv.w - 20), rnd.uniform(16, cv.h - 16), rnd.uniform(5, 12),
                             (255, 255, 255, rnd.randrange(150, 240)))
        elif L.style == "cozy":
            cv.img.alpha_composite(_noise(W, H, seed, 40))
            if frame:
                cv.rrect((12, 12, cv.w - 12, cv.h - 12), 22, outline=rgba(L.text, 50), width=1.2)

    def soft(self, radius: float, draw) -> None:
        cv = self.cv
        if hasattr(cv, "soft"):
            cv.soft(radius, draw)
        else:
            layer = cv.layer()
            draw(layer)
            cv.blur_over(layer, radius)

    def border(self) -> None:
        """Just the style's edge (for pictures drawn over a member's background)."""
        cv, L = self.cv, self.L
        if L.style == "gothic":
            self.frame_gothic((10, 10, cv.w - 10, cv.h - 10))
        elif L.style == "luxury":
            cv.rect((14, 14, cv.w - 14, cv.h - 14), outline=rgba(GOLD, 150), width=1.2)
        elif L.style == "minimal":
            cv.rect((0, 0, 8, cv.h), fill=rgba(L.accent))
        elif L.style == "cozy":
            cv.rrect((12, 12, cv.w - 12, cv.h - 12), 22, outline=rgba(L.text, 60), width=1.2)

    def frame_gothic(self, box) -> None:
        cv, L = self.cv, self.L
        x0, y0, x1, y1 = box
        cv.rect(box, outline=rgba(L.accent2, 120), width=1.2)
        cv.rect((x0 + 6, y0 + 6, x1 - 6, y1 - 6), outline=rgba(L.accent2, 60), width=1)
        for cx, cy in ((x0, y0), (x1, y0), (x0, y1), (x1, y1)):
            cv.polygon([(cx, cy - 7), (cx + 7, cy), (cx, cy + 7), (cx - 7, cy)], fill=rgba(L.accent2, 200))

    def sparkle(self, x, y, r, fill) -> None:
        self.cv.polygon([(x, y - r), (x + r * 0.22, y - r * 0.22), (x + r, y), (x + r * 0.22, y + r * 0.22),
                         (x, y + r), (x - r * 0.22, y + r * 0.22), (x - r, y), (x - r * 0.22, y - r * 0.22)],
                        fill=fill)

    # panels

    def panel(self, box, strong: bool = False, radius: float | None = None) -> None:
        L, cv = self.L, self.cv
        r = L.radius if radius is None else radius
        x0, y0, x1, y1 = box
        if L.style == "neon":
            cv.rrect(box, r, fill=(255, 255, 255, 24 if strong else 12))
            if strong:
                glow_shape(cv, box, 6, lambda c: c.rrect(box, r, outline=rgba(L.accent, 200), width=2))
            cv.rrect(box, r, outline=rgba(L.accent, 150 if strong else 60), width=1.2)
        elif L.style == "pastel":
            shadow = cv.sub(box, pad=24)
            shadow.rrect((x0, y0 + 6, x1, y1 + 6), r, fill=rgba(L.text, 34))
            cv.blur_over(shadow, 10)
            cv.rrect(box, r, fill=(255, 255, 255, 235 if strong else 205))
            if strong:
                cv.rrect(box, r, outline=rgba(L.accent, 255), width=2.4)
        elif L.style == "gothic":
            cv.rect(box, fill=(255, 255, 255, 16 if strong else 8))
            cv.rect(box, outline=rgba(L.accent2, 150 if strong else 70), width=1)
            if strong:
                cv.rect((x0 + 4, y0 + 4, x1 - 4, y1 - 4), outline=rgba(L.accent2, 60), width=1)
        elif L.style == "luxury":
            cv.rrect(box, r, fill=(255, 255, 255, 14 if strong else 7))
            cv.rrect(box, r, outline=rgba(GOLD, 170 if strong else 70), width=1)
        elif L.style == "minimal":
            cv.rrect(box, r, fill=(255, 255, 255, 255))
            cv.rrect(box, r, outline=(0, 0, 0, 40 if strong else 22), width=1)
            if strong:
                cv.rrect((x0, y0, x0 + 5, y1), min(r, 2.5), fill=rgba(L.accent))
        elif L.style == "y2k":
            cv.rrect(box, r, fill=(255, 255, 255, 175 if strong else 130))
            hi = cv.sub(box)
            hi.rrect((x0 + 6, y0 + 4, x1 - 6, y0 + (y1 - y0) * 0.45), max(4, r - 6), fill=(255, 255, 255, 90))
            cv.over(hi)
            cv.rrect(box, r, outline=(255, 255, 255, 255), width=2.2 if strong else 1.6)
            if strong:
                cv.rrect((x0 - 3, y0 - 3, x1 + 3, y1 + 3), r + 3, outline=rgba(L.accent, 200), width=1.6)
        else:  # cozy
            cv.rrect(box, r, fill=rgba(L.panel[:3], 245 if strong else 215))
            self.dashed_rrect((x0 + 5, y0 + 5, x1 - 5, y1 - 5), max(4, r - 5),
                              rgba(L.accent if strong else L.text, 120 if strong else 60))

    def dashed_rrect(self, box, r, colour) -> None:
        x0, y0, x1, y1 = box
        cv = self.cv
        dash, gap = 7, 5
        for a, b, fixed, horizontal in ((x0 + r, x1 - r, y0, True), (x0 + r, x1 - r, y1, True),
                                        (y0 + r, y1 - r, x0, False), (y0 + r, y1 - r, x1, False)):
            t = a
            while t < b:
                e = min(b, t + dash)
                cv.line([(t, fixed), (e, fixed)] if horizontal else [(fixed, t), (fixed, e)], colour, 1.3)
                t = e + gap

    # type

    def heading(self, xy, text, size, anchor="lm", colour=None, width: float = 0) -> None:
        L, cv = self.L, self.cv
        text = clean(text) or " "
        if width:
            size = fit(cv, text, L.display, size, width, size * 0.6)
            text = shorten(cv, text, L.display, size, width)
        if L.style == "neon":
            neon_text(cv, xy, text, colour or L.accent, size, kind=L.display, anchor=anchor, glow=size * 0.22)
        elif L.style == "y2k":
            x, y = xy
            cv.text((x + 2, y + 3), text, L.display, size, fill=rgba(L.accent, 150), anchor=anchor)
            cv.text(xy, text, L.display, size, fill=(255, 255, 255), anchor=anchor, stroke=size * 0.06,
                    stroke_fill=rgba(L.text))
        elif L.style == "luxury":
            cv.text(xy, text, L.display, size, fill=colour or GOLD, anchor=anchor)
        else:
            cv.text(xy, text, L.display, size, fill=colour or L.text, anchor=anchor)

    def number(self, xy, text, size, anchor="lm") -> float:
        """A big amount. Returns its width."""
        L, cv = self.L, self.cv
        w = cv.text_width(text, L.numbers, size)
        if L.style == "neon":
            neon_text(cv, xy, text, L.accent, size, kind=L.numbers, anchor=anchor, glow=size * 0.18,
                      core=(255, 255, 255))
        elif L.style == "luxury":
            self.foil_text(xy, text, size, anchor)
        elif L.style == "y2k":
            x, y = xy
            cv.text((x + 3, y + 4), text, L.numbers, size, fill=rgba(L.accent2, 170), anchor=anchor)
            self.gradient_text(xy, text, L.numbers, size, anchor, (255, 255, 255), mix(L.accent, (255, 255, 255), 0.3),
                               stroke=rgba(L.text))
        elif L.style == "gothic":
            cv.text(xy, text, L.numbers, size, fill=rgba(L.accent2), anchor=anchor)
        elif L.style == "pastel":
            x, y = xy
            cv.text((x + 2, y + 3), text, L.numbers, size, fill=rgba(L.accent, 140), anchor=anchor)
            cv.text(xy, text, L.numbers, size, fill=rgba(L.text), anchor=anchor)
        else:
            cv.text(xy, text, L.numbers, size, fill=rgba(L.text), anchor=anchor)
        return w

    def gradient_text(self, xy, text, kind, size, anchor, top, bottom, stroke=None) -> None:
        cv = self.cv
        mask = cv.layer()
        mask.text(xy, text, kind, size, fill=(255, 255, 255, 255), anchor=anchor)
        alpha = mask.img.split()[3]
        box = alpha.getbbox()
        if not box:
            return
        if stroke is not None:
            cv.text(xy, text, kind, size, fill=stroke, anchor=anchor, stroke=size * 0.07, stroke_fill=stroke)
        fill = Image.new("RGBA", mask.img.size, (0, 0, 0, 0))
        g = Image.new("RGBA", (1, max(1, box[3] - box[1])))
        for y in range(g.height):
            g.putpixel((0, y), rgba(mix(top, bottom, y / max(1, g.height - 1))))
        fill.paste(g.resize((box[2] - box[0], g.height)), (box[0], box[1]))
        fill.putalpha(alpha)
        cv.img.alpha_composite(fill)

    def foil_text(self, xy, text, size, anchor) -> None:
        self.gradient_text(xy, text, self.L.numbers, size, anchor, (255, 238, 186), (184, 134, 48))

    def label(self, xy, text, size=17, anchor="lm", colour=None, kind=None, width: float = 0) -> None:
        cv = self.cv
        kind = kind or self.L.body
        text = clean(text)
        if width:
            text = shorten(cv, text, kind, size, width)
        cv.text(xy, text, kind, size, fill=rgba(colour or self.L.muted), anchor=anchor)

    def body_text(self, xy, text, size=20, anchor="lm", colour=None, width: float = 0, kind=None) -> None:
        self.label(xy, text, size, anchor, colour or self.L.text, kind=kind or ("bold" if self.L.body in ("medium",)
                                                                                 else self.L.body), width=width)

    def chip(self, x, y, text, *, size=15, right: bool = False, filled: bool = False) -> float:
        """A small pill. (x, y) is its left (or right) middle. Returns its width."""
        L, cv = self.L, self.cv
        text = clean(text)
        kind = "bold" if L.style not in ("gothic", "luxury") else "inter"
        w = cv.text_width(text, kind, size) + size * 1.4
        h = size * 1.9
        x0 = x - w if right else x
        box = (x0, y - h / 2, x0 + w, y + h / 2)
        r = 0 if L.style == "gothic" else h / 2
        if filled:
            cv.rrect(box, r, fill=rgba(L.accent))
            colour = L.on_accent
        else:
            cv.rrect(box, r, fill=rgba(L.accent, 34 if L.dark else 46))
            cv.rrect(box, r, outline=rgba(L.accent, 140), width=1)
            colour = L.text if not L.dark else mix(L.accent, (255, 255, 255), 0.55)
        cv.text((x0 + w / 2, y), text, kind, size, fill=rgba(colour), anchor="mm")
        return w

    def rule(self, x0, x1, y) -> None:
        L = self.L
        if L.style == "gothic":
            mid = (x0 + x1) / 2
            self.cv.line([(x0, y), (mid - 10, y)], rgba(L.accent2, 110), 1)
            self.cv.line([(mid + 10, y), (x1, y)], rgba(L.accent2, 110), 1)
            self.cv.polygon([(mid, y - 5), (mid + 5, y), (mid, y + 5), (mid - 5, y)], fill=rgba(L.accent2, 200))
        else:
            self.cv.line([(x0, y), (x1, y)], rgba(L.line[:3], L.line[3] if len(L.line) > 3 else 120), 1)

    def bar(self, box, frac: float) -> None:
        L, cv = self.L, self.cv
        x0, y0, x1, y1 = box
        r = 0 if L.style == "gothic" else (y1 - y0) / 2
        frac = max(0.0, min(1.0, frac))
        cv.rrect(box, r, fill=rgba(L.text, 26) if not L.dark else (255, 255, 255, 22))
        if frac <= 0:
            return
        fill = (x0, y0, x0 + max(y1 - y0, (x1 - x0) * frac), y1)
        if L.style == "neon":
            glow_shape(cv, fill, 8, lambda c: c.rrect(fill, r, fill=rgba(L.accent, 210)))
        layer = cv.sub(fill)
        W, H = int(layer.w * layer.S), int(layer.h * layer.S)
        grad = hgrad(W, H, L.accent if L.style != "luxury" else (184, 134, 48),
                     L.accent2 if L.style != "luxury" else (255, 228, 160))
        maskc = cv.sub(fill)
        maskc.rrect(fill, r, fill=(255, 255, 255, 255))
        grad.putalpha(maskc.img.split()[3])
        layer.img.alpha_composite(grad)
        cv.over(layer)

    def avatar(self, img, cx, cy, r, ring: bool = True) -> None:
        L, cv, S = self.L, self.cv, self.S
        if ring:
            if L.style == "neon":
                glow_shape(cv, (cx - r - 4, cy - r - 4, cx + r + 4, cy + r + 4), 8,
                           lambda c: c.circle(cx, cy, r + 3, outline=rgba(L.accent, 230), width=3))
            ring_colour = {"luxury": GOLD, "gothic": L.accent2, "y2k": (255, 255, 255)}.get(L.style, L.accent)
            cv.circle(cx, cy, r + 4, fill=rgba(ring_colour))
        if img is None:
            cv.circle(cx, cy, r, fill=rgba(mix(L.accent, L.bg, 0.5)))
            return
        size = int(2 * r * S)
        face = img.convert("RGBA").resize((size, size), Image.LANCZOS)
        mask = Image.new("L", (size, size), 0)
        ImageDraw.Draw(mask).ellipse((0, 0, size - 1, size - 1), fill=255)
        face.putalpha(Image.composite(face.split()[3], Image.new("L", (size, size), 0), mask))
        cv.paste(face, cx - r, cy - r)

    def coin(self, img, cx, cy, size, letter: str = "") -> None:
        """The currency's icon, or a drawn coin when there's no picture."""
        L, cv = self.L, self.cv
        if img is not None:
            cv.paste(_scaled(img, size, size, self.S), cx - size / 2, cy - size / 2)
            return
        r = size / 2
        face = GOLD if L.style in ("luxury", "gothic") else L.accent
        cv.circle(cx, cy, r, fill=rgba(mix(face, (0, 0, 0), 0.25)))
        cv.circle(cx, cy - r * 0.06, r * 0.92, fill=rgba(face))
        cv.circle(cx, cy - r * 0.06, r * 0.7, outline=rgba(mix(face, (255, 255, 255), 0.4)), width=max(1, r * 0.08))
        if letter:
            cv.text((cx, cy - r * 0.06), letter[:1].upper(), "bold", r * 0.9, fill=rgba(mix(face, (0, 0, 0), 0.55)),
                    anchor="mm")

    def amount(self, x, y, value: int, icon, theme, size, anchor="lm") -> None:
        """Icon + number, as one unit, left- or right-aligned at x."""
        text = f"{value:,}"
        w = self.cv.text_width(text, self.L.numbers, size)
        isz = size * 0.8
        total = isz + size * 0.25 + w
        x0 = x - total if anchor == "rm" else (x - total / 2 if anchor == "mm" else x)
        self.coin(icon, x0 + isz / 2, y, isz, theme.singular)
        self.number((x0 + isz + size * 0.25, y), text, size, "lm")

    def medal(self, cx, cy, place: int, r: float = 15) -> None:
        colours = {1: (255, 208, 80), 2: (205, 212, 224), 3: (214, 148, 92)}
        c = colours.get(place, self.L.accent)
        self.cv.circle(cx, cy, r, fill=rgba(mix(c, (0, 0, 0), 0.3)))
        self.cv.circle(cx, cy - 1, r - 1.5, fill=rgba(c))
        self.cv.text((cx, cy - 1), str(place), "bold", r * 1.05, fill=(40, 30, 20), anchor="mm")


def canvas(look: Look, w: int, h: int, seed: int = 7, backdrop: Image.Image | None = None) -> tuple[Canvas, Kit]:
    cv = BlendCanvas(w, h, 2, bg=rgba(look.bg))
    kit = Kit(look, cv)
    if backdrop is not None:
        apply_backdrop(kit, backdrop)
        kit.border()
    else:
        kit.background(seed)
    return cv, kit


def brand(kit: Kit, server: str, right_text: str = "") -> None:
    """The small server line in the top corner every picture has."""
    cv = kit.cv
    kit.label((48, 40), server, 16, width=cv.w * 0.55)
    if right_text:
        kit.label((cv.w - 48, 40), right_text, 16, anchor="rm", width=cv.w * 0.35)


# ── pictures ────────────────────────────────────────────────────────────────

def wallet_card(look, theme, icon, server, name, avatar, balance, place, total, season_earned, season_name,
                earned_all, badges, collected, wear=None) -> bytes:
    wear = wear or {}
    cv, k = canvas(look, 1000, 420, seed=len(name), backdrop=wear.get("background"))
    brand(k, server, theme.shop)
    framed_avatar(k, avatar, 118, 182, 62, wear.get("frame"))
    k.heading((210, 150), name, 40, width=430)
    rank = f"#{place} of {total:,} by balance" if place else "No money yet"
    rx = 212
    if wear.get("title"):
        rx += k.chip(rx, 192, wear["title"], size=14, filled=True) + 10
    k.label((rx, 192), rank, 18, width=440 - (rx - 212))
    k.amount(210, 248, balance, icon, theme, 66)
    k.label((212, 296), theme.plural, 19, colour=look.text if not look.dark else None)
    # badges: top right
    y = 112
    for b in badges[:3]:
        k.chip(952, y, f"{['', '1st', '2nd', '3rd'][b['place']]} · {b['label']}", right=True, filled=b["place"] == 1)
        y += 38
    # stats strip
    box = (48, 330, 952, 392)
    k.panel(box)
    cells = [("This season", f"+{season_earned:,}", season_name), ("All time", f"{earned_all:,}", "earned")]
    if collected is not None:
        cells.append(("Cards", f"{collected[0]}/{collected[1]}", "collected"))
    width = (box[2] - box[0]) / len(cells)
    for i, (head, value, sub) in enumerate(cells):
        x = box[0] + 24 + width * i
        k.label((x, 349), head, 15)
        k.body_text((x, 374), value, 22, width=width * 0.5)
        vw = cv.text_width(clean(value), "bold" if look.body == "medium" else look.body, 22)
        k.label((x + vw + 10, 375), sub, 15, width=width - vw - 40)
        if i:
            cv.line([(box[0] + width * i, 344), (box[0] + width * i, 378)], rgba(look.line[:3], 70), 1)
    return cv.png()


def leaderboard(look, theme, icon, server, title, rows) -> bytes:
    n = len(rows)
    h = 168 + n * 70 + 24
    cv, k = canvas(look, 1000, h, seed=n)
    brand(k, server)
    k.heading((48, 96), title, 46, width=760)
    y = 150
    for i, row in enumerate(rows, 1):
        name, value, avatar = row[:3]
        frame = row[3] if len(row) > 3 else None
        box = (48, y, 952, y + 58)
        k.panel(box, strong=i <= 3)
        if i <= 3:
            k.medal(84, y + 29, i)
        else:
            k.label((84, y + 29), str(i), 20, anchor="mm", colour=look.muted, kind="bold")
        x = 120
        if avatar is not None or frame is not None:
            k.avatar(avatar, 140, y + 29, 19, ring=False)
            if frame is not None:
                draw_frame(cv, frame, 140, y + 29, 19, look.accent)
            x = 176
        k.body_text((x, y + 29), name, 22, width=480)
        k.amount(928, y + 29, value, icon, theme, 26, anchor="rm")
        y += 70
    return cv.png()


def shop_card(look, theme, icon, server, items, balance, buyer, tagline: str = "") -> bytes:
    """items: [(code, name, price, about, available)]; a row with code None is a section heading."""
    heads = sum(1 for row in items if row[0] is None)
    rows = len(items) - heads
    top = 156 + (30 if tagline else 0)
    h = top + max(1, rows) * 92 + heads * 50 + 26
    cv, k = canvas(look, 1000, h, seed=rows + 3)
    brand(k, server, f"{buyer}: {balance:,} {theme.plural}")
    k.heading((48, 100), theme.shop, 52, width=760)
    if tagline:
        k.label((50, 146), tagline, 18, colour=look.text if not look.dark else None, width=900)
    y = top
    for code, name, price, about, ok in items:
        if code is None:
            k.label((52, y + 26), name, 17, colour=look.text if not look.dark else mix(look.accent, (255, 255, 255), 0.5),
                    kind="bold")
            k.rule(52 + cv.text_width(clean(name), "bold", 17) + 16, 952, y + 27)
            y += 50
            continue
        box = (48, y, 952, y + 78)
        k.panel(box, strong=False)
        k.chip(72, y + 39, code, size=14, filled=ok)
        cw = cv.text_width(clean(code), "bold" if look.style not in ("gothic", "luxury") else "inter", 14) + 14 * 1.4
        x = 72 + cw + 18
        k.body_text((x, y + 27), name, 22, width=560 - cw)
        k.label((x, y + 55), about if ok else (about or "Not set up here yet"), 15, width=600 - cw)
        if price is None:
            k.label((928, y + 39), "Free", 20, anchor="rm", colour=look.text)
        else:
            k.amount(928, y + 39, price, icon, theme, 27, anchor="rm")
        if not ok:
            cv.rrect(box, look.radius, fill=rgba(look.bg, 120))
        y += 92
    if not rows:
        k.label((500, y + 30), "Nothing for sale yet.", 20, anchor="mm")
    return cv.png()


def receipt(look, theme, icon, server, shop, item, price, balance, buyer, when, number) -> bytes:
    W, H = 640, 600
    cv, k = canvas(look, W, H, seed=number)
    x0, x1, y0, y1 = 70, W - 70, 44, H - 54
    paper_fill = (255, 255, 255, 245) if not look.dark else (255, 255, 255, 22)
    # the slip with a torn bottom edge
    pts = [(x0, y0), (x1, y0), (x1, y1)]
    teeth = 18
    step = (x1 - x0) / teeth
    for i in range(teeth):
        pts += [(x1 - step * (i + 0.5), y1 + 12), (x1 - step * (i + 1), y1)]
    shadow = cv.layer()
    shadow.polygon([(x + 4, y + 8) for x, y in pts], fill=(0, 0, 0, 60))
    cv.blur_over(shadow, 10)
    cv.polygon(pts, fill=paper_fill)
    if look.style in ("gothic", "luxury"):
        cv.rect((x0 + 10, y0 + 10, x1 - 10, y1 - 12), outline=rgba(look.accent2 if look.style == "gothic" else GOLD,
                                                                     120), width=1)
    ink = look.text if look.dark else (30, 28, 30) if look.style == "minimal" else look.text
    mid = W / 2
    k.heading((mid, y0 + 58), shop, 32, anchor="mm", width=x1 - x0 - 60)
    k.label((mid, y0 + 92), server, 15, anchor="mm", width=x1 - x0 - 60)
    k.label((mid, y0 + 118), f"Receipt #{number:05d}  ·  {when}", 15, anchor="mm")
    y = y0 + 150
    for i in range(int((x1 - x0 - 60) / 10)):
        cv.line([(x0 + 30 + i * 10, y), (x0 + 35 + i * 10, y)], rgba(ink, 90), 1)
    y += 36
    k.label((x0 + 30, y), "Item", 15)
    k.label((x1 - 30, y), "Price", 15, anchor="rm")
    y += 34
    k.body_text((x0 + 30, y), item, 21, colour=ink, width=300)
    k.label((x1 - 30, y), f"{price:,}", 21, anchor="rm", colour=ink, kind="bold")
    y += 30
    k.label((x0 + 30, y), f"for {buyer}", 15, width=300)
    y += 44
    k.rule(x0 + 30, x1 - 30, y)
    y += 40
    k.label((x0 + 30, y), "Total", 18, colour=ink, kind="bold")
    k.amount(x1 - 30, y, price, icon, theme, 30, anchor="rm")
    y += 46
    k.label((x0 + 30, y), "Left in your wallet", 15)
    k.label((x1 - 30, y), theme.amount(balance), 15, anchor="rm", colour=ink)
    y += 56
    # a barcode, because it's a receipt
    rnd = random.Random(number)
    bx = mid - 110
    while bx < mid + 110:
        w = rnd.choice((1, 1, 2, 3))
        cv.rect((bx, y, bx + w, y + 38), fill=rgba(ink, 200))
        bx += w + rnd.choice((1, 2, 2, 3))
    k.label((mid, y + 58), "Thank you for shopping", 15, anchor="mm")
    return cv.png()


def pot_card(look, theme, icon, server, name, raised, target, givers, done) -> bytes:
    cv, k = canvas(look, 1000, 400, seed=target % 97)
    brand(k, server, "Done" if done else "Everyone can chip in")
    k.heading((48, 104), name, 50, width=900)
    frac = raised / target if target else 0
    k.amount(48, 186, raised, icon, theme, 58)
    tw = cv.text_width(f"{raised:,}", look.numbers, 58) + 58 * 1.05 + 16
    k.label((48 + tw, 192), f"of {target:,} {theme.plural}", 22, colour=look.text if not look.dark else None)
    k.label((952, 188), f"{min(100, int(frac * 100))}%", 30, anchor="rm", colour=look.text, kind="bold")
    k.bar((48, 236, 952, 268), frac)
    if givers:
        k.label((48, 306), "Top givers", 16)
        x = 48
        for i, (who, amount) in enumerate(givers[:4]):
            w = k.chip(x, 344, f"{clean(who)[:18] or 'Someone'}  {amount:,}", size=16, filled=i == 0)
            x += w + 12
            if x > 860:
                break
    else:
        k.label((48, 330), "Nobody has chipped in yet. Be the first.", 18)
    if done:
        stamp = cv.layer()
        stamp.rrect((700, 290, 950, 372), 8, outline=rgba(look.accent, 230), width=4)
        stamp.text((825, 331), "FUNDED", "bold", 36, fill=rgba(look.accent, 230), anchor="mm")
        rot = stamp.img.rotate(8, resample=Image.BICUBIC, center=(825 * cv.S, 331 * cv.S))
        cv.img.alpha_composite(rot)
    return cv.png()


def season_card(look, theme, icon, server, season_name, rows, note) -> bytes:
    cv, k = canvas(look, 1000, 540, seed=len(season_name))
    brand(k, server, "Season over")
    k.heading((500, 92), season_name, 54, anchor="mm", width=900)
    order = [(1, 500, 170), (2, 260, 220), (3, 740, 250)]
    for place, cx, top in order:
        if place > len(rows):
            continue
        name, earned, avatar = rows[place - 1][:3]
        frame = rows[place - 1][3] if len(rows[place - 1]) > 3 else None
        block = (cx - 110, top + 90, cx + 110, 486)
        k.panel(block, strong=place == 1)
        framed_avatar(k, avatar, cx, top + 30, 46 if place == 1 else 40, frame)
        k.medal(cx + 36, top + 62, place, 15)
        k.body_text((cx, top + 122), name, 22, anchor="mm", width=200)
        k.amount(cx, top + 162, earned, icon, theme, 28, anchor="mm")
        k.label((cx, top + 192), "earned", 15, anchor="mm")
    k.label((500, 514), note, 16, anchor="mm", width=900)
    return cv.png()


def bounty_board(look, theme, icon, server, rows) -> bytes:
    """rows: [(id, task, reward, what, poster)]."""
    n = max(1, len(rows))
    h = 166 + n * 108 + 24
    cv, k = canvas(look, 1000, h, seed=n + 11)
    brand(k, server, f"{len(rows)} open")
    k.heading((48, 96), "Bounties", 52)
    y = 146
    for bid, task, reward, what, poster in rows:
        box = (48, y, 952, y + 94)
        k.panel(box)
        k.chip(72, y + 28, f"#{bid}", size=14, filled=True)
        lines = wrap(cv, clean(task) or "A task", "bold" if look.body == "medium" else look.body, 21, 620, 2)
        ty = y + 28 if len(lines) == 1 else y + 22
        cw = cv.text_width(f"#{bid}", "bold", 14) + 14 * 1.4 + 16
        for i, line in enumerate(lines):
            k.body_text((72 + cw, ty + i * 26), line, 21, width=620)
        k.label((72, y + 72), f"{what}  ·  posted by {poster}", 15, width=640)
        k.amount(928, y + 47, reward, icon, theme, 30, anchor="rm")
        y += 108
    if not rows:
        k.label((500, y + 30), "No bounties right now.", 20, anchor="mm")
    return cv.png()


# ── trading cards ───────────────────────────────────────────────────────────

def _frame_colours(look: Look, rarity: str) -> tuple:
    if rarity in RARITY_FRAMES:
        return RARITY_FRAMES[rarity]
    if rarity == "uncommon":
        return look.accent, look.accent2
    neutral = (120, 120, 130) if look.dark else (190, 190, 196)
    return neutral, mix(neutral, (255, 255, 255), 0.35)


def trading_card(look, theme, server, card: dict) -> bytes:
    """card: {kind: member|emoji|lore|syke, name, rarity, image (PIL or None), text, serial, sub}."""
    W, H = 420, 600
    cv = BlendCanvas(W, H, 2)
    rarity = card.get("rarity", "common")
    a, b = _frame_colours(look, rarity)
    S = cv.S
    frame = diag(int(W * S), int(H * S), a, b)
    mask = Canvas(W, H, 2)
    mask.rrect((0, 0, W, H), 26, fill=(255, 255, 255, 255))
    frame.putalpha(mask.img.split()[3])
    cv.img.alpha_composite(frame)
    inner = (14, 14, W - 14, H - 14)
    sub = BlendCanvas(W - 28, H - 28, 2, bg=rgba(look.bg), origin=(14, 14))
    Kit(look, sub).background(seed=len(card.get("name", "")), frame=False)
    m2 = Canvas(W - 28, H - 28, 2, origin=(14, 14))
    m2.rrect(inner, 18, fill=(255, 255, 255, 255))
    sub.img.putalpha(m2.img.split()[3])
    cv.over(sub)
    k = Kit(look, cv)
    # name bar
    name = clean(card.get("name", "")) or "Someone"
    k.heading((34, 50), name, 30, width=W - 140)
    k.chip(W - 34, 50, RARITY_NAMES.get(rarity, "Common"), size=12, right=True, filled=rarity in ("legendary", "mythic",
                                                                                                    "epic"))
    # art window
    art = (30, 80, W - 30, 410)
    window = BlendCanvas(art[2] - art[0], art[3] - art[1], 2, origin=(art[0], art[1]))
    window.img.alpha_composite(diag(int(window.w * S), int(window.h * S), mix(a, look.bg, 0.55), mix(b, look.bg, 0.7)))
    img = card.get("image")
    kind = card.get("kind")
    if img is not None and kind in ("member", "syke"):
        face = img.convert("RGBA")
        side = min(face.size)
        face = face.crop(((face.width - side) // 2, (face.height - side) // 2, (face.width + side) // 2,
                          (face.height + side) // 2))
        ww, wh = int(window.w * S), int(window.h * S)
        big = max(ww, wh)
        face = face.resize((big, big), Image.LANCZOS).crop(((big - ww) // 2, (big - wh) // 2, (big - ww) // 2 + ww,
                                                            (big - wh) // 2 + wh))
        window.img.alpha_composite(face)
    elif img is not None:
        size = 190
        window.paste(_scaled(img, size, size, S), art[0] + (window.w - size) / 2, art[1] + (window.h - size) / 2)
    else:
        lines = wrap(window, f"“{clean(card.get('text') or name)}”", "serif-italic", 34, window.w - 50, 5)
        top = art[1] + window.h / 2 - len(lines) * 21
        for i, line in enumerate(lines):
            window.text(((art[0] + art[2]) / 2, top + i * 42 + 18), line, "serif-italic", 34,
                        fill=rgba(look.text), anchor="mm")
    m3 = Canvas(window.w, window.h, 2, origin=(art[0], art[1]))
    m3.rrect(art, 14, fill=(255, 255, 255, 255))
    window.img.putalpha(Image.composite(window.img.split()[3], Image.new("L", window.img.size, 0), m3.img.split()[3]))
    cv.over(window)
    cv.rrect(art, 14, outline=rgba(a, 230), width=2)
    # holo shine on the best cards
    if rarity in ("legendary", "mythic", "epic"):
        holo = cv.layer()
        for i, off in enumerate((0.15, 0.45, 0.8)):
            x = W * off
            holo.polygon([(x, 0), (x + 46, 0), (x - 120, H), (x - 166, H)],
                         fill=(255, 255, 255, 18 if i != 1 else 30))
        holo.img.putalpha(Image.composite(holo.img.split()[3], Image.new("L", holo.img.size, 0),
                                          mask.img.split()[3]))
        cv.blur_over(holo, 6)
    # text block
    k.label((34, 446), card.get("sub", ""), 16, colour=look.text, kind="bold", width=W - 68)
    set_name = {"member": "Members", "emoji": "Emojis", "lore": "Lore", "syke": "SYKE"}.get(kind, "Cards")
    k.label((34, 476), f"{set_name} set", 14, width=W - 160)
    k.label((W - 34, 476), f"#{int(card.get('serial') or 1):03d}", 14, anchor="rm")
    k.rule(34, W - 34, 506)
    k.label((34, 538), server, 14, width=W - 120)
    for i in range(RARITIES.index(rarity) + 1 if rarity in RARITIES else 1):
        k.sparkle(W - 40 - i * 18, 538, 6, rgba(a if rarity not in ("common",) else look.muted, 240))
    return cv.png()


def _open(png: bytes) -> Image.Image:
    import io
    return Image.open(io.BytesIO(png)).convert("RGBA")


def pack_card(look, theme, server, cards: list[dict]) -> bytes:
    n = max(1, len(cards))
    cw, ch, gap = 300, 428, 26
    W = n * cw + (n + 1) * gap
    H = ch + 2 * gap + 30
    cv, k = canvas(look, W, H, seed=n)
    for i, card in enumerate(cards):
        face = _open(trading_card(look, theme, server, card)).resize((cw * cv.S, ch * cv.S), Image.LANCZOS)
        x, y = gap + i * (cw + gap), gap + 24
        if card.get("rarity") in ("legendary", "mythic", "epic"):
            a, _ = _frame_colours(look, card["rarity"])
            glow_shape(cv, (x, y, x + cw, y + ch), 14, lambda c, a=a, x=x, y=y: c.rrect((x, y, x + cw, y + ch), 20,
                                                                                         fill=rgba(a, 200)))
        cv.paste(face, x, y)
        if card.get("new"):
            k.chip(x + cw / 2 - 26, y - 4, "NEW", size=12, filled=True)
    return cv.png()


def collection_card(look, theme, server, name, avatar, sets, counts, showcase) -> bytes:
    """sets: [(name, have, total)]; counts: {rarity: n}; showcase: card dicts (up to 4)."""
    W, H = 1000, 640
    cv, k = canvas(look, W, H, seed=len(name) + 5)
    brand(k, server, "Collection")
    k.avatar(avatar, 98, 128, 44)
    k.heading((160, 112), name, 38, width=500)
    total_have = sum(s[1] for s in sets)
    total = sum(s[2] for s in sets)
    k.label((162, 150), f"{total_have} of {total} cards collected", 18)
    y = 214
    for set_name, have, of in sets:
        k.label((48, y), set_name, 17, colour=look.text, kind="bold")
        k.label((952, y), f"{have}/{of}", 17, anchor="rm")
        k.bar((48, y + 18, 952, y + 32), have / of if of else 0)
        y += 58
    x = 48
    for rarity in RARITIES:
        if counts.get(rarity):
            x += k.chip(x, y + 6, f"{RARITY_NAMES[rarity]} {counts[rarity]}", size=14,
                        filled=rarity in ("legendary", "mythic")) + 10
    y += 40
    cw, ch = 150, 214
    for i, card in enumerate(showcase[:5]):
        face = _open(trading_card(look, theme, server, card)).resize((cw * cv.S, ch * cv.S), Image.LANCZOS)
        cv.paste(face, 48 + i * (cw + 34), y)
    if not showcase:
        k.label((500, y + 100), "No cards yet. Open a pack from the shop.", 20, anchor="mm")
    return cv.png()


def preview_all(look_args=((255, 122, 182),)) -> dict[str, bytes]:
    """A wallet in every style (used to check the looks)."""
    from types import SimpleNamespace
    theme = SimpleNamespace(singular="Petal", plural="Petals", shop="The Konbini",
                            amount=lambda n: f"{n:,} Petals")
    out = {}
    for style in STYLES:
        look = make_look(style, look_args[0])
        out[style] = wallet_card(look, theme, None, "Test Server", "Ada", None, 12500, 2, 48, 1200, "December 2026",
                                 9000, [{"place": 1, "label": "November 2026"}], (12, 40))
    return out



# ── cosmetics: SYKE's own backgrounds and avatar frames ─────────────────────

BACKGROUNDS = {"sunset": "Sunset", "midnight": "Midnight", "aurora": "Aurora", "sakura": "Sakura",
               "grid": "Synthwave", "marble": "Marble", "ocean": "Ocean", "static": "Static"}
FRAMES = {"gold": "Gold ring", "neon": "Neon", "petals": "Petals", "stars": "Starlight", "holo": "Holo",
          "thorns": "Thorns", "pixel": "Pixel", "halo": "Halo"}
BG_SIZE = (1000, 420)


def _vgrad(w: int, h: int, stops: list[tuple[float, tuple]]) -> Image.Image:
    col = Image.new("RGBA", (1, h))
    for y in range(h):
        t = y / max(1, h - 1)
        for (t0, c0), (t1, c1) in zip(stops, stops[1:]):
            if t0 <= t <= t1:
                col.putpixel((0, y), rgba(mix(c0, c1, (t - t0) / max(1e-6, t1 - t0))))
                break
    return col.resize((w, h))


@lru_cache(maxsize=16)
def builtin_background(key: str) -> Image.Image:
    """One of SYKE's own backgrounds, drawn in code (1000×420)."""
    W, H = BG_SIZE
    rnd = random.Random(key)
    img = Image.new("RGBA", (W, H), (0, 0, 0, 255))
    d = ImageDraw.Draw(img, "RGBA")
    if key == "sunset":
        img.alpha_composite(_vgrad(W, H, [(0, (52, 20, 84)), (0.45, (214, 72, 110)), (0.75, (255, 150, 90)),
                                          (1, (255, 206, 120))]))
        d = ImageDraw.Draw(img, "RGBA")
        d.ellipse((W * 0.62, H * 0.38, W * 0.62 + 230, H * 0.38 + 230), fill=(255, 226, 150, 235))
        for i in range(7):
            y = H * 0.66 + i * 16
            d.rectangle((0, y, W, y + 5 + i), fill=(52, 20, 84, 150))
    elif key == "midnight":
        img.alpha_composite(_vgrad(W, H, [(0, (6, 10, 30)), (1, (28, 30, 74))]))
        d = ImageDraw.Draw(img, "RGBA")
        for _ in range(260):
            x, y, r = rnd.uniform(0, W), rnd.uniform(0, H), rnd.choice((0.6, 0.8, 1.2, 1.8))
            d.ellipse((x - r, y - r, x + r, y + r), fill=(255, 255, 255, rnd.randrange(90, 255)))
        d.ellipse((W * 0.78, H * 0.12, W * 0.78 + 90, H * 0.12 + 90), fill=(240, 236, 220, 255))
        d.ellipse((W * 0.78 + 22, H * 0.12 - 8, W * 0.78 + 112, H * 0.12 + 82), fill=(10, 14, 40, 255))
    elif key == "aurora":
        img.alpha_composite(_vgrad(W, H, [(0, (4, 12, 24)), (1, (10, 26, 40))]))
        glow = Image.new("RGBA", (W // 4, H // 4), (0, 0, 0, 0))
        g = ImageDraw.Draw(glow, "RGBA")
        for colour, off in (((60, 255, 170), 0), ((80, 200, 255), 18), ((190, 110, 255), 34)):
            pts = [(x, glow.height * 0.45 + math.sin(x / 22 + off) * 18 - off * 0.6) for x in range(0, glow.width + 4, 4)]
            for w in range(10, 0, -2):
                g.line(pts, fill=(*colour, 18), width=w * 3)
        img.alpha_composite(glow.filter(ImageFilter.GaussianBlur(5)).resize((W, H), Image.BICUBIC))
        d = ImageDraw.Draw(img, "RGBA")
        for _ in range(90):
            x, y = rnd.uniform(0, W), rnd.uniform(0, H * 0.5)
            d.point((x, y), fill=(255, 255, 255, rnd.randrange(80, 220)))
    elif key == "sakura":
        img.alpha_composite(_vgrad(W, H, [(0, (255, 228, 238)), (1, (255, 196, 214))]))
        d = ImageDraw.Draw(img, "RGBA")
        for _ in range(70):
            x, y, s = rnd.uniform(0, W), rnd.uniform(0, H), rnd.uniform(6, 16)
            a = rnd.uniform(0, math.pi)
            pts = [(x + math.cos(a + t) * s * (0.5 if i % 2 else 1), y + math.sin(a + t) * s * (0.5 if i % 2 else 1))
                   for i, t in enumerate([k * math.pi / 3 for k in range(6)])]
            d.polygon(pts, fill=(255, 150, 184, rnd.randrange(110, 220)))
    elif key == "grid":
        img.alpha_composite(_vgrad(W, H, [(0, (24, 6, 48)), (0.55, (90, 20, 110)), (0.56, (12, 4, 30)), (1, (30, 6, 60))]))
        d = ImageDraw.Draw(img, "RGBA")
        d.ellipse((W / 2 - 130, H * 0.55 - 220, W / 2 + 130, H * 0.55 + 40), fill=(255, 120, 180, 230))
        d.rectangle((0, H * 0.56, W, H), fill=(14, 4, 34, 255))
        horizon = H * 0.56
        for i in range(-14, 15):
            d.line([(W / 2 + i * 18, horizon), (W / 2 + i * 140, H)], fill=(255, 80, 200, 170), width=2)
        y, step = horizon, 6
        while y < H:
            d.line([(0, y), (W, y)], fill=(255, 80, 200, 170), width=2)
            step *= 1.35
            y += step
    elif key == "marble":
        img.alpha_composite(_vgrad(W, H, [(0, (244, 242, 238)), (1, (226, 222, 216))]))
        veins = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        v = ImageDraw.Draw(veins, "RGBA")
        for _ in range(9):
            x, y = rnd.uniform(-100, W), rnd.uniform(-50, H)
            pts = []
            for _ in range(40):
                x += rnd.uniform(10, 40)
                y += rnd.uniform(-18, 22)
                pts.append((x, y))
            v.line(pts, fill=(150, 140, 132, rnd.randrange(60, 140)), width=rnd.choice((1, 2, 3)))
        img.alpha_composite(veins.filter(ImageFilter.GaussianBlur(1.2)))
    elif key == "ocean":
        img.alpha_composite(_vgrad(W, H, [(0, (120, 210, 240)), (0.5, (30, 120, 200)), (1, (6, 40, 90))]))
        d = ImageDraw.Draw(img, "RGBA")
        for i in range(9):
            y0 = H * 0.3 + i * 34
            pts = [(x, y0 + math.sin(x / 60 + i) * 8) for x in range(0, W + 10, 10)]
            d.line(pts, fill=(255, 255, 255, 50 + i * 6), width=3)
    else:  # static
        img.alpha_composite(_vgrad(W, H, [(0, (30, 30, 34)), (1, (60, 60, 66))]))
        d = ImageDraw.Draw(img, "RGBA")
        for y in range(0, H, 14):
            for x in range(0, W, 14):
                r = 1 + 4.5 * ((math.sin(x / 90) + math.cos(y / 70)) * 0.25 + 0.5)
                d.ellipse((x - r / 2, y - r / 2, x + r / 2, y + r / 2), fill=(230, 230, 236, 120))
    return img


def cover(img: Image.Image, w: int, h: int) -> Image.Image:
    """Crop and scale an image to fill w×h."""
    src = img.convert("RGBA")
    scale = max(w / src.width, h / src.height)
    nw, nh = max(1, int(src.width * scale + 0.5)), max(1, int(src.height * scale + 0.5))
    src = src.resize((nw, nh), Image.LANCZOS)
    x, y = (nw - w) // 2, (nh - h) // 2
    return src.crop((x, y, x + w, y + h))


def draw_frame(cv: Canvas, frame, cx: float, cy: float, r: float, accent=SYKE_GOLD) -> None:
    """An avatar frame around a circle of radius r: one of SYKE's (by key) or an uploaded see-through picture."""
    if isinstance(frame, Image.Image):
        size = r * 2 * 1.42
        cv.paste(_scaled(frame, size, size, cv.S), cx - size / 2, cy - size / 2)
        return
    if frame == "gold":
        cv.circle(cx, cy, r + 9, outline=(120, 84, 24, 255), width=10)
        cv.circle(cx, cy, r + 8, outline=(250, 214, 120, 255), width=6)
        cv.circle(cx, cy, r + 11, outline=(255, 240, 190, 255), width=1.5)
        for i in range(12):
            a = i * math.pi / 6
            x, y = cx + math.cos(a) * (r + 8), cy + math.sin(a) * (r + 8)
            cv.circle(x, y, 2.4, fill=(255, 246, 210, 255))
    elif frame == "neon":
        glow_shape(cv, (cx - r - 12, cy - r - 12, cx + r + 12, cy + r + 12), 9,
                   lambda c: c.circle(cx, cy, r + 6, outline=rgba(accent, 255), width=5))
        cv.circle(cx, cy, r + 6, outline=(255, 255, 255, 255), width=2)
        cv.circle(cx, cy, r + 12, outline=rgba(accent, 200), width=1.5)
    elif frame == "petals":
        for i in range(14):
            a = i * 2 * math.pi / 14
            x, y = cx + math.cos(a) * (r + 7), cy + math.sin(a) * (r + 7)
            pr = r * 0.2
            cv.ellipse((x - pr, y - pr * 0.7, x + pr, y + pr * 0.7), fill=(255, 170, 200, 255))
            cv.circle(x, y, pr * 0.28, fill=(255, 228, 120, 255))
        cv.circle(cx, cy, r + 2, outline=(255, 214, 228, 255), width=3)
    elif frame == "stars":
        cv.circle(cx, cy, r + 5, outline=(150, 170, 255, 255), width=3)
        rnd = random.Random(int(r))
        for i in range(9):
            a = i * 2 * math.pi / 9 + rnd.uniform(-0.15, 0.15)
            dist = r + rnd.uniform(9, 17)
            x, y, s = cx + math.cos(a) * dist, cy + math.sin(a) * dist, rnd.uniform(4, 8)
            cv.polygon([(x, y - s), (x + s * 0.25, y - s * 0.25), (x + s, y), (x + s * 0.25, y + s * 0.25), (x, y + s),
                        (x - s * 0.25, y + s * 0.25), (x - s, y), (x - s * 0.25, y - s * 0.25)], fill=(255, 205, 70, 255))
    elif frame == "holo":
        size = int((r + 12) * 2 * cv.S)
        ring = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        steps = 72
        dd = ImageDraw.Draw(ring)
        for i in range(steps):
            colour = hls(i / steps, 0.66, 0.95)
            dd.pieslice((0, 0, size - 1, size - 1), i * 360 / steps, (i + 1) * 360 / steps + 1, fill=rgba(colour))
        mask = Image.new("L", (size, size), 0)
        md = ImageDraw.Draw(mask)
        md.ellipse((0, 0, size - 1, size - 1), fill=255)
        inner = int(8 * cv.S)
        md.ellipse((inner, inner, size - 1 - inner, size - 1 - inner), fill=0)
        ring.putalpha(mask)
        cv.paste(ring, cx - r - 12, cy - r - 12)
        cv.circle(cx, cy, r + 12, outline=(255, 255, 255, 230), width=1.2)
    elif frame == "thorns":
        cv.circle(cx, cy, r + 5, outline=(40, 30, 34, 255), width=6)
        for i in range(16):
            a = i * 2 * math.pi / 16
            b1, b2 = a - 0.12, a + 0.12
            tip = r + 18 if i % 2 else r + 13
            cv.polygon([(cx + math.cos(b1) * (r + 6), cy + math.sin(b1) * (r + 6)),
                        (cx + math.cos(a) * tip, cy + math.sin(a) * tip),
                        (cx + math.cos(b2) * (r + 6), cy + math.sin(b2) * (r + 6))], fill=(40, 30, 34, 255))
        cv.circle(cx, cy, r + 3, outline=(150, 30, 50, 255), width=2)
    elif frame == "pixel":
        step = max(3.0, r / 9)
        for i in range(-12, 13):
            for j in range(-12, 13):
                x, y = i * step, j * step
                dist = math.hypot(x, y)
                if r + 2 <= dist <= r + 2 + step * 1.6:
                    shade = (255, 210, 80) if (i + j) % 2 else (240, 140, 40)
                    cv.rect((cx + x - step / 2, cy + y - step / 2, cx + x + step / 2, cy + y + step / 2),
                            fill=rgba(shade))
    elif frame == "halo":
        cv.circle(cx, cy, r + 4, outline=(255, 250, 230, 255), width=2.5)
        glow_shape(cv, (cx - r, cy - r * 1.55, cx + r, cy - r * 1.05), 8,
                   lambda c: c.ellipse((cx - r * 0.7, cy - r * 1.42, cx + r * 0.7, cy - r * 1.1),
                                       outline=(255, 226, 120, 255), width=5))
        cv.ellipse((cx - r * 0.7, cy - r * 1.42, cx + r * 0.7, cy - r * 1.1), outline=(255, 244, 200, 255), width=2.5)


def framed_avatar(kit: "Kit", img, cx, cy, r, frame=None) -> None:
    kit.avatar(img, cx, cy, r, ring=frame is None)
    if frame is not None:
        draw_frame(kit.cv, frame, cx, cy, r, kit.L.accent)


def apply_backdrop(kit: "Kit", backdrop: Image.Image) -> None:
    """A member's background, with a scrim so the writing on top stays readable."""
    cv, L = kit.cv, kit.L
    W, H = int(cv.w * cv.S), int(cv.h * cv.S)
    cv.img.alpha_composite(cover(backdrop, W, H))
    tint = (0, 0, 0) if L.dark else (255, 255, 255)
    strong, light = (165, 70) if L.dark else (150, 55)
    cv.img.alpha_composite(hgrad(W, H, rgba(tint, strong), rgba(tint, light)))


def gallery(look, theme, icon, server, title, entries) -> bytes:
    """A grid of cosmetics for sale. entries: [(name, price, kind, art, state)], art = image or frame key."""
    cols = 3
    rows = max(1, (len(entries) + cols - 1) // cols)
    cw, ch, gap = 284, 196, 24
    W = 48 * 2 + cols * cw + (cols - 1) * gap
    H = 150 + rows * (ch + gap) + 10
    cv, k = canvas(look, W, H, seed=len(entries) + 21)
    brand(k, server, theme.shop)
    k.heading((48, 96), title, 46, width=W - 96)
    for i, (name, price, kind, art, state) in enumerate(entries):
        x, y = 48 + (i % cols) * (cw + gap), 140 + (i // cols) * (ch + gap)
        k.panel((x, y, x + cw, y + ch), strong=state == "wear")
        tw, th = cw - 24, 112
        if kind == "background" and art is not None:
            thumb = cover(art, int(tw * cv.S), int(th * cv.S))
            mask = Image.new("L", thumb.size, 0)
            ImageDraw.Draw(mask).rounded_rectangle((0, 0, thumb.width - 1, thumb.height - 1), int(10 * cv.S), fill=255)
            thumb.putalpha(mask)
            cv.paste(thumb, x + 12, y + 12)
        elif kind == "frame":
            k.avatar(None, x + cw / 2, y + 12 + th / 2, 36, ring=False)
            draw_frame(cv, art, x + cw / 2, y + 12 + th / 2, 36, look.accent)
        else:
            k.label((x + cw / 2, y + 12 + th / 2), f"“{clean(name)}”", 22, anchor="mm", colour=look.text,
                    kind="serif-italic", width=tw)
        k.body_text((x + 14, y + 148), name, 19, width=cw - 120)
        if state:
            k.chip(x + cw - 14, y + 148, "Wearing" if state == "wear" else "Owned", size=12, right=True,
                   filled=state == "wear")
        elif price is not None:
            k.amount(x + cw - 14, y + 148, price, icon, theme, 20, anchor="rm")
        k.label((x + 14, y + 176), {"background": "Background", "frame": "Avatar frame", "title": "Title"}.get(kind, ""),
                13)
    if not entries:
        k.label((W / 2, 200), "Nothing here yet.", 20, anchor="mm")
    return cv.png()


def profile_banner(look, theme, icon, server, name, avatar, wear, line: str, bar=None, badges=()) -> bytes:
    """The strip a member's cosmetics put on their profile and rank: their background, framed avatar and title."""
    W, H = 1000, 300
    cv, k = canvas(look, W, H, seed=len(name), backdrop=wear.get("background") if wear else None)
    brand(k, server, theme.shop)
    framed_avatar(k, avatar, 130, 160, 70, (wear or {}).get("frame"))
    k.heading((240, 128), name, 42, width=560)
    x = 242
    if wear and wear.get("title"):
        x += k.chip(x, 172, wear["title"], size=15, filled=True) + 12
    k.label((x, 172), line, 17, width=W - x - 60)
    if bar is not None:
        frac, label = bar
        k.bar((242, 214, 900, 230), frac)
        k.label((900, 252), label, 15, anchor="rm")
    y = 108
    for b in list(badges)[:2]:
        k.chip(952, y, f"{['', '1st', '2nd', '3rd'][b['place']]} · {b['label']}", right=True, filled=b["place"] == 1,
               size=13)
        y += 32
    return cv.png()
