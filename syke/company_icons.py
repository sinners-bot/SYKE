"""SYKE Inc.'s icon set: SykeBucks, Credits, offshore and the five departments.

Each icon is drawn once as a shape (a greyscale mask) and used two ways:

* `emoji(kind)`: a 128 x 128 Discord emoji in the white style of the server's role emojis (white with a soft glow,
  a faint warm shade at the bottom and a dark espresso hairline so it still shows on the light theme; no
  background).
* `paste(cv, kind, cx, cy, size, colour)`: the same shape in one colour on a picture, so the badge, payslip and the
  rest use the icons people see in chat.

Pure Pillow, cached, safe in a worker thread.
"""

from __future__ import annotations

import io
import math
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

FONT = Path(__file__).parent / "assets" / "fonts" / "BigShoulders-ExtraBold.ttf"
SS = 4                     # icons are drawn at 4x and scaled down
N = 128 * SS
WHITE, SOFT, HAIRLINE = (255, 255, 255), (238, 228, 206), (24, 17, 10)   # warm, as SYKE's avatar

CURRENCY = ("cash", "chip", "bank")
DEPARTMENTS = ("mailroom", "breakroom", "finance", "hr", "marketing")
KINDS = CURRENCY + tuple(f"dept_{d}" for d in DEPARTMENTS)


class _Pen:
    """Draws on a 512 px mask in 128-unit coordinates: `on` adds to the shape, `off` cuts out of it."""

    def __init__(self) -> None:
        self.mask = Image.new("L", (N, N), 0)
        self.d = ImageDraw.Draw(self.mask)

    @staticmethod
    def _p(*v: float) -> list[float]:
        return [x * SS for x in v]

    def rrect(self, box, r, on=True) -> None:
        self.d.rounded_rectangle(self._p(*box), radius=r * SS, fill=255 if on else 0)

    def ring_rrect(self, box, r, width, on=False) -> None:
        self.d.rounded_rectangle(self._p(*box), radius=r * SS, outline=255 if on else 0, width=int(width * SS))

    def circle(self, cx, cy, r, on=True) -> None:
        self.d.ellipse(self._p(cx - r, cy - r, cx + r, cy + r), fill=255 if on else 0)

    def ring(self, cx, cy, r, width, on=False) -> None:
        self.d.ellipse(self._p(cx - r, cy - r, cx + r, cy + r), outline=255 if on else 0, width=int(width * SS))

    def poly(self, pts, on=True) -> None:
        self.d.polygon([(x * SS, y * SS) for x, y in pts], fill=255 if on else 0)

    def line(self, pts, width, on=True) -> None:
        self.d.line([(x * SS, y * SS) for x, y in pts], fill=255 if on else 0, width=int(width * SS), joint="curve")
        for x, y in (pts[0], pts[-1]):                       # round ends
            r = width / 2
            self.d.ellipse(self._p(x - r, y - r, x + r, y + r), fill=255 if on else 0)

    def arc(self, box, start, end, width, on=True) -> None:
        self.d.arc(self._p(*box), start, end, fill=255 if on else 0, width=int(width * SS))

    def text(self, cx, cy, text, size, on=False) -> None:
        font = ImageFont.truetype(str(FONT), int(size * SS))
        self.d.text((cx * SS, cy * SS), text, font=font, fill=255 if on else 0, anchor="mm")


# ── the shapes ─────────────────────────────────────────────────────────────

def _cash(p: _Pen) -> None:
    """Two SykeBucks notes, the front one with a border and an S seal."""
    p.rrect((8, 26, 106, 80), 9)
    p.rrect((18, 40, 124, 100), 11, on=False)              # a gap between the notes
    p.rrect((22, 44, 120, 96), 9)
    p.ring_rrect((29, 51, 113, 89), 5, 3)
    p.circle(71, 70, 17, on=False)
    p.circle(71, 70, 13)
    p.text(71, 71, "S", 24)
    for x in (38, 104):
        p.circle(x, 70, 3.6, on=False)


def _chip(p: _Pen) -> None:
    """A Credits chip: the edge inlays, a ring, and S in the middle."""
    c = 64
    p.circle(c, c, 58)
    for k in range(8):
        a = math.radians(k * 45 + 22.5)
        pts = []
        for da, rr in ((-9, 58.5), (9, 58.5), (9, 43), (-9, 43)):
            b = a + math.radians(da)
            pts.append((c + math.cos(b) * rr, c + math.sin(b) * rr))
        p.poly(pts, on=False)
    p.ring(c, c, 37, 3.5)
    p.text(c, c + 1, "S", 44)


def _bank(p: _Pen) -> None:
    """The offshore vault: a door with a wheel."""
    p.rrect((10, 12, 118, 116), 16)
    for y in (32, 96):                                       # hinges
        p.rrect((6, y - 8, 16, y + 8), 3, on=False)
        p.rrect((8, y - 6, 15, y + 6), 2)
    p.circle(64, 64, 44, on=False)
    p.circle(64, 64, 39)
    p.ring(64, 64, 24, 5)
    for k in range(3):
        a = math.radians(k * 60 + 90)
        p.line([(64 + math.cos(a) * 30, 64 + math.sin(a) * 30), (64 - math.cos(a) * 30, 64 - math.sin(a) * 30)],
               5, on=False)
    p.circle(64, 64, 9)
    p.circle(64, 64, 4, on=False)


def _mailroom(p: _Pen) -> None:
    """A parcel in three-quarter view, taped, with a label."""
    top = [(64, 12), (118, 36), (64, 60), (10, 36)]
    left = [(10, 36), (64, 60), (64, 120), (10, 94)]
    right = [(64, 60), (118, 36), (118, 94), (64, 120)]
    p.poly(top)
    p.poly(left)
    p.poly(right)
    p.line([(10, 36), (64, 60), (118, 36)], 4, on=False)    # the edges between the faces
    p.line([(64, 60), (64, 120)], 4, on=False)
    p.poly([(36, 24), (48, 19), (102, 43), (90, 48)], on=False)      # tape across the lid
    p.poly([(90, 48), (102, 43), (102, 58), (90, 63)], on=False)
    p.poly([(74, 78), (108, 63), (108, 82), (74, 97)], on=False)     # the address label
    p.poly([(78, 82), (104, 70), (104, 79), (78, 91)])


def _breakroom(p: _Pen) -> None:
    """A coffee cup on a saucer, steaming."""
    p.poly([(22, 44), (94, 44), (87, 98), (29, 98)])
    p.rrect((20, 38, 96, 50), 5)
    p.ring(97, 68, 15, 7, on=True)
    p.circle(97, 68, 8, on=False)
    p.rrect((6, 104, 122, 116), 6)
    p.rrect((18, 98, 110, 106), 4, on=False)
    p.rrect((27, 92, 89, 102), 4)
    for x in (42, 58, 74):
        p.line([(x, 30), (x - 5, 22), (x + 3, 14), (x - 2, 5)], 5)


def _finance(p: _Pen) -> None:
    """Rising bars with an arrow over them."""
    for i, h in enumerate((30, 48, 66, 88)):
        x = 12 + i * 27
        p.rrect((x, 118 - h, x + 20, 118), 4)
    p.line([(10, 74), (42, 50), (64, 62), (104, 22)], 14, on=False)
    p.line([(10, 74), (42, 50), (64, 62), (104, 22)], 6)
    p.poly([(116, 10), (114, 40), (86, 14)])


def _hr(p: _Pen) -> None:
    """Two people, one in front of the other."""
    p.circle(42, 38, 17)
    p.rrect((12, 62, 72, 120), 26)
    p.circle(84, 46, 22, on=False)
    p.rrect((46, 72, 128, 132), 32, on=False)
    p.circle(84, 46, 18)
    p.rrect((52, 76, 118, 132), 28)
    p.rrect((0, 120, 128, 128), 0, on=False)


def _marketing(p: _Pen) -> None:
    """A megaphone with sound coming out of it."""
    p.poly([(14, 52), (70, 26), (70, 102), (14, 76)])
    p.rrect((6, 50, 22, 78), 5)
    p.rrect((66, 22, 80, 106), 6)
    p.poly([(26, 78), (44, 82), (40, 106), (28, 106)])
    p.rrect((24, 100, 44, 110), 4)
    for r, w in ((18, 7), (32, 7)):
        p.arc((86 - r, 64 - r, 86 + r, 64 + r), -48, 48, w)


SHAPES = {"cash": _cash, "chip": _chip, "bank": _bank, "dept_mailroom": _mailroom, "dept_breakroom": _breakroom,
          "dept_finance": _finance, "dept_hr": _hr, "dept_marketing": _marketing}


@lru_cache(maxsize=16)
def mask(kind: str) -> Image.Image:
    """The icon's shape as a 512 x 512 mask, scaled to fill a 116-unit box in the middle."""
    if kind not in SHAPES:
        raise ValueError(f"unknown icon {kind!r}")
    pen = _Pen()
    SHAPES[kind](pen)
    m = pen.mask
    box = m.getbbox()
    crop = m.crop(box)
    k = min(116 * SS / crop.width, 116 * SS / crop.height)
    crop = crop.resize((max(1, int(crop.width * k)), max(1, int(crop.height * k))), Image.LANCZOS)
    out = Image.new("L", (N, N), 0)
    out.paste(crop, ((N - crop.width) // 2, (N - crop.height) // 2))
    return out


# ── the white emoji ────────────────────────────────────────────────────────

def _style(shape: Image.Image) -> Image.Image:
    box = shape.getbbox() or (0, 0, N, N)
    edge = shape.filter(ImageFilter.MaxFilter(int(1.8 * SS) * 2 + 1))
    out = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    glow = Image.new("RGBA", (N, N), WHITE + (0,))
    glow.putalpha(edge.filter(ImageFilter.GaussianBlur(6 * SS)).point(lambda v: int(v * .45)))
    out.alpha_composite(glow)
    rim = Image.new("RGBA", (N, N), HAIRLINE + (0,))
    rim.putalpha(edge.point(lambda v: int(v * .9)))
    out.alpha_composite(rim)
    top, bottom = box[1], box[3]
    col = Image.new("RGB", (1, N))
    for y in range(N):
        t = min(1.0, max(0.0, (y - top) / max(1, bottom - top)))
        t = t * t * (3 - 2 * t)
        col.putpixel((0, y), tuple(int(WHITE[i] + (SOFT[i] - WHITE[i]) * t) for i in range(3)))
    fill = col.resize((N, N)).convert("RGBA")
    fill.putalpha(shape)
    out.alpha_composite(fill)
    shine = ImageChops.subtract(shape, shape.transform(shape.size, Image.AFFINE, (1, 0, 0, 0, 1, -3 * SS)))
    sheen = Image.new("RGBA", (N, N), WHITE + (0,))
    sheen.putalpha(shine.point(lambda v: int(v * .55)))
    out.alpha_composite(sheen)
    return out.resize((128, 128), Image.LANCZOS)


@lru_cache(maxsize=16)
def emoji(kind: str) -> bytes:
    """The icon as a 128 x 128 white Discord emoji (PNG bytes)."""
    buf = io.BytesIO()
    _style(mask(kind)).save(buf, "PNG")
    return buf.getvalue()


# ── the icon on a picture ──────────────────────────────────────────────────

@lru_cache(maxsize=128)
def _sized(kind: str, px: int) -> Image.Image:
    return mask(kind).resize((max(1, px), max(1, px)), Image.LANCZOS)


def paste(cv, kind: str, cx: float, cy: float, size: float, colour) -> None:
    """Draw the icon in one colour, `size` wide, centred on (cx, cy), on a casino_art Canvas."""
    px = max(1, int(size * cv.S))
    m = _sized(kind, px)
    if len(colour) == 4:
        m = m.point(lambda v, a=colour[3]: v * a // 255)
    solid = Image.new("RGBA", (px, px), tuple(colour[:3]) + (255,))
    solid.putalpha(m)
    cv.img.alpha_composite(solid, (int(cx * cv.S - px / 2), int(cy * cv.S - px / 2)))
    cv.d = ImageDraw.Draw(cv.img)
