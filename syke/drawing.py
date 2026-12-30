"""The drawing kit behind SYKE's pictures: a supersampled Pillow canvas and a few shared effects.

Shapes are drawn at 2x and scaled down, so edges stay crisp at any Discord zoom level. Used by the role-menu
banners (`menu_banners`).
"""

from __future__ import annotations

import io
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

FONT_DIR = Path(__file__).parent / "assets" / "fonts"
FONTS = {"bold": "Poppins-Bold.ttf", "medium": "Poppins-Medium.ttf", "inter": "Inter-Regular.otf",
         "light": "Inter-Light.otf", "serif": "Playfair-Black.ttf", "serif-bold": "Playfair-Bold.ttf",
         "serif-italic": "Playfair-Italic.ttf", "condensed": "BigShoulders-ExtraBold.ttf",
         "condensed-bold": "BigShoulders-Bold.ttf"}
WHITE = (255, 255, 255)


@lru_cache(maxsize=256)
def font(kind: str, size: int) -> ImageFont.FreeTypeFont:
    try:
        return ImageFont.truetype(str(FONT_DIR / FONTS[kind]), size)
    except OSError:
        return ImageFont.load_default(size)


class Canvas:
    """An RGBA image drawn in logical (1x) units at `scale`x for anti-aliasing.

    A canvas can be a small *region* of a bigger one (`sub`): it keeps the parent's
    coordinate system (via an origin offset), so effects like blurred shadows and
    neon glows only process the pixels around them instead of the whole image.
    """

    def __init__(self, w: int, h: int, scale: int = 2, bg=(0, 0, 0, 0), origin=(0.0, 0.0)) -> None:
        self.w, self.h, self.S = w, h, scale
        self.ox, self.oy = origin
        self.img = Image.new("RGBA", (max(1, int(w * scale)), max(1, int(h * scale))), bg)
        self.d = ImageDraw.Draw(self.img)

    # coordinates (all inputs alternate x, y)
    def p(self, *vals: float) -> list[int]:
        return [int(round((v - (self.ox if i % 2 == 0 else self.oy)) * self.S)) for i, v in enumerate(vals)]

    def layer(self) -> "Canvas":
        return Canvas(self.w, self.h, self.S, origin=(self.ox, self.oy))

    def sub(self, box, pad: float = 0.0) -> "Canvas":
        """A transparent region canvas covering `box` (+pad), in this canvas's coordinates."""
        x0 = max(self.ox, box[0] - pad)
        y0 = max(self.oy, box[1] - pad)
        x1 = min(self.ox + self.w, box[2] + pad)
        y1 = min(self.oy + self.h, box[3] + pad)
        return Canvas(max(1.0, x1 - x0), max(1.0, y1 - y0), self.S, origin=(x0, y0))

    # primitives
    def rrect(self, box, r, fill=None, outline=None, width=1.0) -> None:
        self.d.rounded_rectangle(self.p(*box), radius=int(r * self.S), fill=fill, outline=outline,
                                 width=max(1, int(width * self.S)) if outline else 0)

    def rect(self, box, fill=None, outline=None, width=1.0) -> None:
        self.d.rectangle(self.p(*box), fill=fill, outline=outline,
                         width=max(1, int(width * self.S)) if outline else 0)

    def ellipse(self, box, fill=None, outline=None, width=1.0) -> None:
        self.d.ellipse(self.p(*box), fill=fill, outline=outline,
                       width=max(1, int(width * self.S)) if outline else 0)

    def circle(self, cx, cy, r, fill=None, outline=None, width=1.0) -> None:
        self.ellipse((cx - r, cy - r, cx + r, cy + r), fill, outline, width)

    def polygon(self, pts, fill=None, outline=None) -> None:
        self.d.polygon([tuple(self.p(x, y)) for x, y in pts], fill=fill, outline=outline)

    def line(self, pts, fill, width=1.0) -> None:
        self.d.line([tuple(self.p(x, y)) for x, y in pts], fill=fill, width=max(1, int(width * self.S)),
                    joint="curve")

    def pieslice(self, box, start, end, fill=None, outline=None, width=1.0) -> None:
        self.d.pieslice(self.p(*box), start, end, fill=fill, outline=outline,
                        width=max(1, int(width * self.S)) if outline else 0)

    def text(self, xy, text, kind="bold", size=20, fill=WHITE, anchor="mm", stroke=0.0,
             stroke_fill=None) -> None:
        self.d.text(tuple(self.p(*xy)), text, font=font(kind, int(size * self.S)), fill=fill,
                    anchor=anchor, stroke_width=int(stroke * self.S), stroke_fill=stroke_fill)

    def text_width(self, text, kind="bold", size=20) -> float:
        return font(kind, int(size * self.S)).getlength(text) / self.S

    # compositing
    def _dest(self, other: "Canvas") -> tuple[int, int]:
        return (int(round((other.ox - self.ox) * self.S)), int(round((other.oy - self.oy) * self.S)))

    def over(self, other: "Canvas") -> None:
        self.img.alpha_composite(other.img, self._dest(other))

    def paste(self, im: Image.Image, x: float, y: float) -> None:
        dx, dy = self.p(x, y)
        if dx < 0 or dy < 0:  # alpha_composite can't take negative offsets: crop instead
            im = im.crop((max(0, -dx), max(0, -dy), im.width, im.height))
            dx, dy = max(0, dx), max(0, dy)
        self.img.alpha_composite(im, (dx, dy))

    def blur_over(self, other: "Canvas", radius: float) -> None:
        self.img.alpha_composite(other.img.filter(ImageFilter.GaussianBlur(radius * self.S)), self._dest(other))

    def png(self) -> bytes:
        out = self.img.resize((int(self.w), int(self.h)), Image.LANCZOS)
        buf = io.BytesIO()
        out.save(buf, "PNG", compress_level=6)
        return buf.getvalue()



# ── shared effects ─────────────────────────────────────────────────────────

def _gradient(w: int, h: int, top, bottom) -> Image.Image:
    col = Image.new("RGBA", (1, h))
    for y in range(h):
        t = y / max(1, h - 1)
        col.putpixel((0, y), tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3)) + (255,))
    return col.resize((w, h))


def gradient(w: int, h: int, top, bottom) -> Image.Image:
    return _gradient(int(w), int(h), tuple(top), tuple(bottom)).copy()


@lru_cache(maxsize=16)
def _radial(w: int, h: int, inner, outer) -> Image.Image:
    mask = Image.radial_gradient("L").resize((w, h), Image.BICUBIC)
    return Image.composite(Image.new("RGBA", (w, h), outer + (255,)),
                           Image.new("RGBA", (w, h), inner + (255,)), mask)


def radial(w: int, h: int, inner, outer) -> Image.Image:
    return _radial(int(w), int(h), tuple(inner), tuple(outer)).copy()


@lru_cache(maxsize=8)
def _text_box(cv: Canvas, xy, text, kind, size, anchor) -> tuple[float, float, float, float]:
    w = cv.text_width(text, kind, size)
    x, y = xy
    x0 = x - w / 2 if anchor[0] == "m" else (x - w if anchor[0] == "r" else x)
    return x0, y - size, x0 + w, y + size


def neon_text(cv: Canvas, xy, text, colour, size, kind="bold", anchor="mm", glow=10.0, core=None) -> None:
    halo = cv.sub(_text_box(cv, xy, text, kind, size, anchor), pad=glow * 3)
    halo.text(xy, text, kind, size, fill=colour + (255,), anchor=anchor, stroke=size * .06,
              stroke_fill=colour + (255,))
    cv.blur_over(halo, glow)
    cv.blur_over(halo, glow / 3)
    cv.text(xy, text, kind, size, fill=core or tuple(min(255, c + 150) for c in colour), anchor=anchor)


def glow_shape(cv: Canvas, box, radius: float, draw) -> None:
    """Blur whatever `draw(layer)` paints inside `box` and composite it as a glow."""
    layer = cv.sub(box, pad=radius * 3)
    draw(layer)
    cv.blur_over(layer, radius)
