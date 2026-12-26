"""Animated GIF banners for the classic self-role menus: Pronouns, Age, Location and Pings.

Drawn in code like the rest of SYKE's art, in the dashboard's ink violet with one neon colour each, and served by
the dashboard as plain files (dashboard/public/banners/<key>.gif) so Discord can show them under any role menu.
The setup wizard's menus get them automatically; on the dashboard they're one tap in a role menu's Design.

Rebuild after changing a drawing: `python -m syke.menu_banners` (about half a minute).
"""

from __future__ import annotations

import io
import math
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from .casino_art import WHITE, Canvas, glow_shape, gradient, neon_text, radial

W, H = 800, 260
FRAMES, MS = 36, 70                   # a 2.5 second loop
S = 2

# SYKE's own colours, from his avatar: espresso dark, the khaki of his hood, the gold of his eyes, and ember.
INK = (16, 12, 9)
DEEP = (60, 44, 26)
LILAC = (208, 186, 130)
VIOLET = (255, 199, 56)
GOLD = (255, 200, 90)
MINT = (255, 226, 150)
PINK = (255, 138, 60)
SKY = (214, 184, 112)

OUT = Path(__file__).resolve().parent.parent / "dashboard" / "public" / "banners"
NAMES = {"pronouns": "Pronouns", "age": "Age", "location": "Location", "pings": "Pings", "games": "Games"}


def banner_url(base: str, key: str) -> str:
    """Where the dashboard serves a banner (empty when this copy of SYKE has no dashboard)."""
    return f"{base.rstrip('/')}/banners/{key}.gif" if base and key in NAMES else ""


def banners(base: str) -> list[dict]:
    """The banners for the dashboard's picture library."""
    return [{"key": k, "name": n, "url": banner_url(base, k)} for k, n in NAMES.items()] if base else []


@dataclass(frozen=True)
class Banner:
    title: str
    line: str
    accent: tuple
    still: Callable[[Canvas, tuple], None]          # drawn once, behind everything that moves
    move: Callable[[Canvas, float, tuple], None]    # drawn every frame; t runs 0..1 over the loop


def veil(cv: Canvas, draw: Callable[[Canvas], None]) -> None:
    """Draw something see-through on its own layer and blend it in. (Drawing a translucent colour straight onto
    the picture replaces the pixels instead of blending, which shows up as harsh lines once it's a GIF.)"""
    layer = cv.layer()
    draw(layer)
    cv.over(layer)


def wave(t: float, k: int = 1, phase: float = 0.0) -> float:
    """A sine that loops cleanly: k whole turns per loop."""
    return math.sin(2 * math.pi * (k * t + phase))


def sparkle(cv: Canvas, x: float, y: float, r: float, colour: tuple, alpha: float) -> None:
    if alpha <= 0.02 or r <= 0.5:
        return
    a = int(255 * min(1.0, alpha))
    pts = [(x, y - r), (x + r * .28, y - r * .28), (x + r, y), (x + r * .28, y + r * .28), (x, y + r),
           (x - r * .28, y + r * .28), (x - r, y), (x - r * .28, y - r * .28)]
    glow_shape(cv, (x - r, y - r, x + r, y + r), r * .6, lambda g: g.polygon(pts, fill=colour + (a,)))
    veil(cv, lambda v: v.polygon(pts, fill=tuple(min(255, c + 90) for c in colour) + (a,)))


def twinkles(cv: Canvas, t: float, spots: list[tuple], colours: list[tuple]) -> None:
    for i, (x, y, r, phase) in enumerate(spots):
        level = max(0.0, wave(t, 1, phase))
        sparkle(cv, x, y, r * (.4 + .6 * level), colours[i % len(colours)], level)


# ── pronouns: a name tag that cycles through the common pronouns ──────────

WORDS = ["he/him", "she/her", "they/them", "any/all"]


def pronouns_still(cv: Canvas, accent: tuple) -> None:
    pass


def pronouns_move(cv: Canvas, t: float, accent: tuple) -> None:
    tw, th, pad = 300, 172, 24
    tag = Canvas(tw + 2 * pad, th + 2 * pad, S)
    x0, y0 = pad, pad
    glow_shape(tag, (x0, y0 + 8, x0 + tw, y0 + th + 8), 10, lambda g: g.rrect((x0, y0 + 8, x0 + tw, y0 + th + 8), 18,
                                                                              fill=(0, 0, 0, 150)))
    tag.rrect((x0, y0, x0 + tw, y0 + th), 18, fill=(254, 252, 248))
    tag.rrect((x0, y0, x0 + tw, y0 + 64), 18, fill=accent)
    tag.rect((x0, y0 + 40, x0 + tw, y0 + 64), fill=accent)
    tag.text((x0 + tw / 2, y0 + 25), "HELLO", "bold", 27, fill=WHITE)
    tag.text((x0 + tw / 2, y0 + 51), "my pronouns are", "medium", 14, fill=(253, 248, 242))
    body = tag.sub((x0 + 6, y0 + 66, x0 + tw - 6, y0 + th - 8))
    n = len(WORDS)
    idx, local = int(t * n) % n, (t * n) % 1
    mid = y0 + 118
    ink = (109, 81, 41)
    if local < .2:                     # the old word slides up and out as the new one slides in
        e = local / .2
        e = e * e * (3 - 2 * e)
        body.text((x0 + tw / 2, mid - e * 40), WORDS[idx - 1], "bold", 46, fill=ink + (int(255 * (1 - e)),))
        body.text((x0 + tw / 2, mid + (1 - e) * 40), WORDS[idx], "bold", 46, fill=ink + (int(255 * e),))
    else:
        body.text((x0 + tw / 2, mid), WORDS[idx], "bold", 46, fill=ink)
    tag.over(body)
    tag.line([(x0 + 40, y0 + th - 24), (x0 + tw - 40, y0 + th - 24)], fill=(237, 229, 217), width=1.5)
    turned = tag.img.rotate(4 + 1.2 * wave(t, 1), resample=Image.BICUBIC, expand=True)
    cv.paste(turned, 612 - turned.width / (2 * S), 128 - turned.height / (2 * S))
    twinkles(cv, t, [(470, 52, 9, 0), (760, 70, 7, .3), (748, 214, 10, .55), (482, 210, 6, .8)], [PINK, MINT, LILAC])


# ── age: a two-tier birthday cake with flickering candles ─────────────────

CAKE_X = 612
CANDLES = [(612, 98), (589, 104), (635, 104)]   # (x, base y): the middle one stands further back, so it goes first
CANDLE_H = 30


def _mix(a: tuple, b: tuple, k: float) -> tuple:
    return tuple(int(a[i] + (b[i] - a[i]) * k) for i in range(3))


def _cylinder_side(cv: Canvas, cx: float, top: float, bottom: float, rx: float, ry: float, colour: tuple) -> None:
    """A tier's side, lit from the upper left: darker towards the edges, with a soft shine left of centre."""
    w, h = int(2 * rx * cv.S), int((bottom - top + ry) * cv.S)
    row = Image.new("RGBA", (w, 1))
    for x in range(w):
        u = (x + .5) / w * 2 - 1                         # -1 at the left edge, 1 at the right
        face = math.sqrt(max(0.0, 1 - u * u))
        light = .5 + .42 * face - .16 * u
        shine = .22 * math.exp(-((u + .42) / .16) ** 2)
        c = tuple(min(255, int(colour[i] * light + 255 * shine)) for i in range(3))
        row.putpixel((x, 0), c + (255,))
    side = row.resize((w, h), Image.NEAREST)
    mask = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(mask)
    d.rectangle((0, 0, w - 1, int((bottom - top) * cv.S)), fill=255)
    d.ellipse((0, int((bottom - top - ry) * cv.S), w - 1, h - 1), fill=255)
    side.putalpha(mask)
    cv.paste(side, cx - rx, top)


def _arc(cx: float, cy: float, rx: float, ry: float, a0: float, a1: float, n: int = 40) -> list[tuple[float, float]]:
    return [(cx + rx * math.cos(a0 + (a1 - a0) * i / n), cy + ry * math.sin(a0 + (a1 - a0) * i / n))
            for i in range(n + 1)]


def _tier(cv: Canvas, cx: float, top: float, bottom: float, rx: float, ry: float, side: tuple, coat: tuple,
          drips: list[tuple[float, float]], pearl: tuple) -> None:
    _cylinder_side(cv, cx, top, bottom, rx, ry, side)
    # the top coat, poured on: a band round the front edge with drips running down
    hi = _mix(coat, (255, 255, 255), .35)
    band = _arc(cx, top, rx, ry, 0, math.pi) + _arc(cx, top + 7, rx * .995, ry, math.pi, 0)
    cv.polygon(band, fill=coat)
    for angle, length in drips:
        x, y = cx + rx * math.cos(angle), top + ry * math.sin(angle)
        w = 4.8 * (.35 + .65 * math.sin(angle))
        cv.rrect((x - w, y, x + w, y + length), w, fill=coat)
        cv.circle(x, y + length - w * .2, w * 1.12, fill=coat)
        cv.line([(x - w * .45, y + 3), (x - w * .45, y + length - w)], fill=hi, width=max(.8, w * .4))
    cv.ellipse((cx - rx, top - ry, cx + rx, top + ry), fill=_mix(coat, (255, 255, 255), .08))
    veil(cv, lambda v: v.ellipse((cx - rx * .78, top - ry * .72, cx + rx * .1, top + ry * .05),
                                 fill=(255, 255, 255, 34)))
    # piped pearls round the bottom
    for i in range(15):
        angle = math.pi * (.04 + .92 * i / 14)
        x, y = cx + rx * math.cos(angle), bottom + ry * math.sin(angle)
        r = 3 + 1.6 * math.sin(angle)
        cv.circle(x, y, r, fill=_mix(pearl, (0, 0, 0), .18))
        cv.circle(x - r * .15, y - r * .2, r * .85, fill=pearl)
        cv.circle(x - r * .35, y - r * .4, r * .3, fill=(255, 255, 255))


def _rosette(cv: Canvas, x: float, y: float, r: float, cream: tuple) -> None:
    cv.circle(x, y + r * .25, r, fill=_mix(cream, (0, 0, 0), .2))
    cv.circle(x, y, r, fill=cream)
    swirl = [(x + r * .62 * (1 - k / 14) * math.cos(k * .9), y + r * .5 * (1 - k / 14) * math.sin(k * .9))
             for k in range(15)]
    cv.line(swirl, fill=_mix(cream, (112, 94, 67), .3), width=1.1)
    cv.circle(x - r * .35, y - r * .4, r * .22, fill=(255, 255, 255))


def _cherry(cv: Canvas, x: float, y: float) -> None:
    cv.line([(x, y - 5), (x + 4, y - 13)], fill=(70, 120, 50), width=1.6)
    cv.circle(x, y, 6.2, fill=(150, 10, 40))
    cv.circle(x - .6, y - .6, 5.4, fill=(214, 28, 62))
    cv.circle(x - 2.2, y - 2.4, 1.7, fill=(255, 190, 200))


def _candle(cv: Canvas, x: float, base: float, accent: tuple) -> None:
    top = base - CANDLE_H
    stick = Canvas(14, CANDLE_H + 6, S, origin=(x - 7, top - 3))
    stick.rrect((x - 5, top, x + 5, base + 2), 2, fill=(254, 252, 250))
    for k in range(-1, 6):                             # a spiral stripe
        y = top + k * 7
        stick.polygon([(x - 5, y + 6), (x + 5, y), (x + 5, y + 3.5), (x - 5, y + 9.5)],
                      fill=accent if k % 2 else PINK)
    veil(stick, lambda v: v.rect((x + 2.4, top, x + 5, base + 2), fill=(55, 43, 25, 46)))   # shade on the right
    cv.over(stick)
    cv.ellipse((x - 5, top - 1.8, x + 5, top + 1.8), fill=(255, 255, 255))
    cv.rrect((x - 5.4, top - .5, x - 2.4, top + 7), 1.5, fill=(255, 252, 240))  # a wax drip
    cv.line([(x, top - 1), (x + .6, top - 6)], fill=(50, 34, 30), width=1.4)


def age_still(cv: Canvas, accent: tuple) -> None:
    cx = CAKE_X
    # the stand: a white plate on a short stem
    cv.ellipse((cx - 44, 240, cx + 44, 254), fill=(210, 202, 190))
    cv.ellipse((cx - 44, 238, cx + 44, 250), fill=(244, 239, 232))
    cv.polygon([(cx - 10, 222), (cx + 10, 222), (cx + 16, 244), (cx - 16, 244)], fill=(227, 220, 209))
    cv.ellipse((cx - 142, 202, cx + 142, 236), fill=(206, 196, 182))
    cv.ellipse((cx - 142, 198, cx + 142, 230), fill=(251, 247, 242))
    veil(cv, lambda v: v.ellipse((cx - 124, 202, cx + 124, 228), fill=(65, 53, 35, 70)))        # the cake's shadow
    # the bottom tier: strawberry with chocolate drips and a gold ribbon
    _tier(cv, cx, 150, 206, 112, 19, (223, 186, 133), (96, 50, 40),
          [(.25, 18), (.55, 30), (.9, 14), (1.2, 26), (1.5, 20), (1.85, 31), (2.15, 16), (2.5, 27), (2.85, 13)],
          (253, 247, 238))
    ribbon = _arc(cx, 188, 112, 19, 0, math.pi) + _arc(cx, 196, 112, 19, math.pi, 0)
    cv.polygon(ribbon, fill=(232, 176, 70))
    cv.line(_arc(cx, 189, 111, 19, .05, math.pi - .05), fill=(255, 226, 150), width=1.2)
    sprinkles = [(-96, 156, MINT), (-84, 162, GOLD), (-60, 165, WHITE), (84, 163, PINK), (96, 157, MINT),
                 (70, 166, GOLD), (-30, 167, PINK), (36, 168, MINT), (0, 169, GOLD), (-104, 151, PINK), (104, 150, GOLD)]
    for i, (dx, y, colour) in enumerate(sprinkles):
        a = i * 1.3
        x0, y0 = cx + dx - 3.4 * math.cos(a), y - 1.6 * math.sin(a)
        cv.line([(x0, y0), (x0 + 6.8 * math.cos(a), y0 + 3.2 * math.sin(a))], fill=colour, width=2.4)
    # the top tier: lilac with cream drips
    _tier(cv, cx, 100, 150, 74, 13, (233, 202, 158), (251, 249, 245),
          [(.3, 12), (.7, 22), (1.1, 15), (1.45, 24), (1.8, 13), (2.2, 21), (2.7, 11)], (254, 253, 251))
    for k in range(9):                                 # rosettes round the back of the top
        angle = math.pi + math.pi * (k + .5) / 9
        _rosette(cv, cx + 66 * math.cos(angle), 100 + 11 * math.sin(angle), 5.2, (250, 237, 219))
    for x, base in CANDLES:
        _candle(cv, x, base, accent)
    for k in range(7):                                 # and round the front
        angle = math.pi * (k + .5) / 7
        _rosette(cv, cx + 68 * math.cos(angle), 100 + 12 * math.sin(angle), 6, (250, 237, 219))
    for angle in (math.pi * .22, math.pi * .5, math.pi * .78):
        _cherry(cv, cx + 52 * math.cos(angle), 104 + 9 * math.sin(angle))


def age_move(cv: Canvas, t: float, accent: tuple) -> None:
    for j, (x, base) in enumerate(CANDLES):
        root = base - CANDLE_H - 5
        grow = 1 + .14 * wave(t, 2, j * .31) + .07 * wave(t, 5, j * .17)
        sway = 2.4 * wave(t, 3, j * .23)
        h, w = 22 * grow, 6.8
        tip = (x + sway, root - h)
        glow_shape(cv, (x - 18, root - 34, x + 18, root + 6), 10,
                   lambda g, gx=x, gy=root - h * .3: g.circle(gx, gy, 12, fill=(255, 190, 80, 170)))
        flame = [tip, (x + w + sway * .3, root - 6), (x + w * .8, root - 1), (x, root + 2), (x - w * .8, root - 1),
                 (x - w + sway * .3, root - 6)]
        cv.polygon(flame, fill=(255, 172, 64))
        inner = [(x + sway * .6, root - h * .55), (x + 3.2, root - 4), (x, root), (x - 3.2, root - 4)]
        cv.polygon(inner, fill=(255, 246, 200))
        cv.circle(x, root + .5, 2, fill=(110, 150, 255))         # the blue at the base of a candle flame
    twinkles(cv, t, [(476, 60, 9, .1), (752, 48, 8, .45), (764, 168, 7, .7), (470, 172, 6, .9)], [GOLD, PINK, MINT])


# ── location: a turning globe with a dropped pin ──────────────────────────

GLOBE = (604, 136, 90)                 # centre x, centre y, radius
TILT = math.radians(22)


def _project(lat: float, lon: float) -> tuple[float, float, float]:
    cx, cy, r = GLOBE
    la, lo = math.radians(lat), math.radians(lon)
    x, y, z = math.cos(la) * math.sin(lo), math.sin(la), math.cos(la) * math.cos(lo)
    y2, z2 = y * math.cos(TILT) - z * math.sin(TILT), y * math.sin(TILT) + z * math.cos(TILT)
    return cx + r * x, cy - r * y2, z2


def _curve(cv: Canvas, points: list[tuple[float, float, float]], colour: tuple, back: int, front: int,
           width: float) -> None:
    for (x0, y0, z0), (x1, y1, z1) in zip(points, points[1:]):
        alpha = front if (z0 + z1) > 0 else back
        cv.line([(x0, y0), (x1, y1)], fill=colour + (alpha,), width=width)


def location_still(cv: Canvas, accent: tuple) -> None:
    cx, cy, r = GLOBE
    glow_shape(cv, (cx - r, cy - r, cx + r, cy + r), 14, lambda g: g.circle(cx, cy, r, outline=accent + (220,), width=5))
    disc = Canvas(2 * r, 2 * r, S, origin=(cx - r, cy - r))
    disc.img.alpha_composite(radial(int(2 * r * S), int(2 * r * S), (78, 60, 33), (36, 27, 14)))
    mask = Image.new("L", disc.img.size, 0)
    ImageDraw.Draw(mask).ellipse((0, 0, mask.width - 1, mask.height - 1), fill=255)
    disc.img.putalpha(mask)
    cv.over(disc)
    def latitudes(v: Canvas) -> None:
        for lat in (-60, -30, 0, 30, 60):
            _curve(v, [_project(lat, lon) for lon in range(0, 361, 6)], accent, 60, 215, 1.7)
    veil(cv, latitudes)
    cv.circle(cx, cy, r, outline=accent, width=2.2)


def location_move(cv: Canvas, t: float, accent: tuple) -> None:
    turn = t * 60                       # meridians every 30° and dots every 60° make the loop seamless
    def meridians(v: Canvas) -> None:
        for k in range(12):
            _curve(v, [_project(lat, k * 30 + turn) for lat in range(-90, 91, 6)], accent, 55, 235, 1.7)
    veil(cv, meridians)
    for k in range(6):
        for lat, lon in ((34, 8), (-22, 38)):
            x, y, z = _project(lat, lon + k * 60 + turn)
            if z > .12:
                glow_shape(cv, (x - 6, y - 6, x + 6, y + 6), 5, lambda g, gx=x, gy=y: g.circle(gx, gy, 4.5,
                                                                                            fill=PINK + (230,)))
                cv.circle(x, y, 2.6, fill=(251, 240, 224))
    # the pin, bouncing on its spot, with a ripple where it lands
    tx, ty = 640, 96
    phase = (2 * t) % 1
    ring = 6 + 34 * phase
    veil(cv, lambda v: v.ellipse((tx - ring, ty - ring * .42, tx + ring, ty + ring * .42),
                                 outline=PINK + (int(230 * (1 - phase)),), width=2.2))
    lift = 14 * abs(wave(t, 1))
    py = ty - lift
    head = (tx, py - 36)
    glow_shape(cv, (tx - 22, py - 60, tx + 22, py), 10, lambda g: g.circle(head[0], head[1], 17, fill=PINK + (170,)))
    cv.polygon([(tx - 15, py - 30), (tx + 15, py - 30), (tx, py)], fill=PINK)
    cv.circle(head[0], head[1], 17, fill=PINK)
    cv.circle(head[0], head[1], 6.5, fill=(253, 248, 242))
    twinkles(cv, t, [(482, 48, 8, .2), (756, 58, 9, .5), (760, 206, 7, .75), (474, 214, 6, 0)], [MINT, LILAC, PINK])


# ── pings: a ringing bell with a mention badge ────────────────────────────

BELL = (612, 52)                        # where the bell hangs from


def _bell_shape() -> list[tuple[float, float]]:
    left = []
    for i in range(15):
        u = i / 14
        y = 26 + 92 * u
        left.append((-(20 + 30 * u ** 1.5), y))
    left += [(-58, 122), (-64, 132)]
    dome = [(-20 * math.cos(math.radians(a)), 30 - 20 * math.sin(math.radians(a))) for a in range(0, 181, 15)]
    right = [(-x, y) for x, y in left]         # top to bottom down the right side
    return list(reversed(left)) + dome[1:-1] + right


SHAPE = _bell_shape()


def pings_still(cv: Canvas, accent: tuple) -> None:
    pass


def pings_move(cv: Canvas, t: float, accent: tuple) -> None:
    angle = 15 * wave(t, 2)
    # sound waves either side, strongest as the bell reaches each end of its swing
    cx, cy = BELL[0], BELL[1] + 84
    for side in (-1, 1):
        strength = max(0.0, side * -wave(t, 2))
        for k, r in enumerate((96, 118, 140)):
            a = int(230 * max(0.0, strength - k * .22))
            if a < 12:
                continue
            start, end = (150, 210) if side < 0 else (-30, 30)
            layer = cv.sub((cx - r - 10, cy - r - 10, cx + r + 10, cy + r + 10), pad=10)
            layer.d.arc(layer.p(cx - r, cy - r, cx + r, cy + r), start, end, fill=accent + (a,), width=int(5 * S))
            cv.blur_over(layer, 4)
            core = tuple(min(255, c + 70) for c in accent) + (a,)
            veil(cv, lambda v, r=r, start=start, end=end, core=core: v.d.arc(v.p(cx - r, cy - r, cx + r, cy + r),
                                                                          start, end, fill=core, width=int(2.2 * S)))
    # the bell, drawn hanging from (100, 16) on its own layer and turned about that point
    bell = Canvas(200, 190, S)
    px, py = 100, 16
    pts = [(px + x, py + y) for x, y in SHAPE]
    clap = (px - 5 * wave(t, 2, .08), py + 140)
    glow_shape(bell, (px - 70, py, px + 70, py + 150), 10, lambda g: g.polygon(pts, fill=accent + (160,)))
    bell.circle(*clap, 11, fill=(255, 214, 120))
    bell.polygon(pts, fill=accent)
    shine = [(px - 14, py + 34), (px - 24, py + 62), (px - 38, py + 112), (px - 28, py + 112), (px - 16, py + 62),
             (px - 8, py + 36)]
    bell.polygon(shine, fill=(248, 231, 207, 190))
    bell.rrect((px - 66, py + 126, px + 66, py + 136), 5, fill=tuple(max(0, c - 40) for c in accent))
    bell.circle(px, py + 6, 8, fill=(255, 214, 120))
    turned = bell.img.rotate(angle, resample=Image.BICUBIC, center=(px * S, py * S))
    cv.paste(turned, BELL[0] - px, BELL[1] - py)
    # the @ badge, popping each time the bell rings
    pop = 1 + .22 * max(0.0, wave(t, 2, .25)) ** 3
    bx, by, br = 676, 70, 21 * pop
    glow_shape(cv, (bx - br, by - br, bx + br, by + br), 8, lambda g: g.circle(bx, by, br, fill=(255, 70, 100, 200)))
    cv.circle(bx, by, br, fill=(240, 56, 88), outline=(255, 210, 220), width=2)
    cv.text((bx, by - 1), "@", "bold", 24 * pop, fill=WHITE)
    twinkles(cv, t, [(474, 56, 8, .15), (762, 140, 7, .5), (470, 200, 9, .7), (748, 218, 6, .95)], [PINK, LILAC, MINT])


# ── games: a controller, its buttons pressed in turn ──────────────────────

PAD = (612, 128)                        # the controller's centre


def _ellipse_pts(cx: float, cy: float, rx: float, ry: float, tilt: float, n: int = 48) -> list[tuple[float, float]]:
    c, s_ = math.cos(tilt), math.sin(tilt)
    return [(cx + rx * math.cos(a) * c - ry * math.sin(a) * s_, cy + rx * math.cos(a) * s_ + ry * math.sin(a) * c)
            for a in (2 * math.pi * i / n for i in range(n))]


def _button(cv: Canvas, x: float, y: float, r: float, colour: tuple, pressed: bool) -> None:
    if pressed:
        glow_shape(cv, (x - r * 2, y - r * 2, x + r * 2, y + r * 2), 9,
                   lambda g: g.circle(x, y, r * 1.3, fill=colour + (230,)))
    drop = 1.6 if pressed else 0
    cv.circle(x, y + 2.4, r, fill=tuple(int(c * .35) for c in colour))           # the side of the button
    face = colour if pressed else tuple(int(c * .78) for c in colour)
    cv.circle(x, y + drop, r, fill=face)
    cv.circle(x - r * .3, y - r * .35 + drop, r * .32, fill=tuple(min(255, c + 110) for c in face))


def _stick(cv: Canvas, x: float, y: float, dx: float, dy: float) -> None:
    cv.circle(x, y, 18, fill=(28, 22, 13))
    cv.circle(x, y, 18, outline=(104, 87, 64), width=1.4)
    cx, cy = x + dx, y + dy
    cv.circle(cx, cy + 2, 13, fill=(33, 26, 17))
    cv.circle(cx, cy, 13, fill=(94, 80, 60))
    cv.circle(cx, cy, 9.5, fill=(75, 63, 45))
    cv.circle(cx - 3.5, cy - 4, 3.4, fill=(162, 143, 116))


def games_still(cv: Canvas, accent: tuple) -> None:
    pass


def games_move(cv: Canvas, t: float, accent: tuple) -> None:
    # the controller is drawn on its own layer, then floats and tilts a little
    pad = Canvas(300, 210, S)
    cx, cy = 150, 100
    shape = [_ellipse_pts(cx - 82, cy + 22, 34, 52, math.radians(-24)),
             _ellipse_pts(cx + 82, cy + 22, 34, 52, math.radians(24))]
    mask = Image.new("L", pad.img.size, 0)
    md = ImageDraw.Draw(mask)
    md.rounded_rectangle(pad.p(cx - 100, cy - 52, cx + 100, cy + 30), radius=int(42 * S), fill=255)
    for pts in shape:
        md.polygon([tuple(pad.p(x, y)) for x, y in pts], fill=255)
    # a neon rim in the banner's colour, with its glow
    rim = mask.filter(ImageFilter.MaxFilter(5))
    halo = rim.filter(ImageFilter.GaussianBlur(9 * S)).point(lambda v: int(v * .7))
    pad.img.alpha_composite(Image.merge("RGBA", (*[Image.new("L", mask.size, c) for c in accent], halo)))
    pad.img.paste(Image.new("RGBA", mask.size, accent + (255,)), (0, 0), rim)
    pad.d = ImageDraw.Draw(pad.img)
    for side in (-1, 1):                    # the shoulder buttons, peeking out behind the top corners
        x = cx + side * 62
        pad.rrect((x - 24, cy - 61, x + 24, cy - 40), 9, fill=(75, 62, 43))
        pad.rrect((x - 22, cy - 59, x + 22, cy - 52), 4, fill=(123, 105, 79))
    body = gradient(mask.width, mask.height, (118, 99, 72), (52, 41, 26))
    pad.img.paste(body, (0, 0), mask)
    shine = Image.new("L", mask.size, 0)
    ImageDraw.Draw(shine).rounded_rectangle(pad.p(cx - 84, cy - 48, cx + 84, cy - 26), radius=int(18 * S),
                                            fill=26)
    pad.img.alpha_composite(Image.merge("RGBA", (*[Image.new("L", mask.size, 255)] * 3,
                                                 ImageChops.multiply(shine, mask))))
    pad.d = ImageDraw.Draw(pad.img)
    # the light bar and the two small menu buttons
    beat = .55 + .45 * (.5 + .5 * wave(t, 2))
    glow_shape(pad, (cx - 18, cy - 44, cx + 18, cy - 30), 6,
               lambda g: g.rrect((cx - 14, cy - 40, cx + 14, cy - 34), 3, fill=accent + (int(220 * beat),)))
    pad.rrect((cx - 14, cy - 40, cx + 14, cy - 34), 3, fill=tuple(min(255, int(c * (.6 + .4 * beat)) + 30)
                                                                   for c in accent))
    for side in (-1, 1):
        pad.rrect((cx + side * 18 - 6, cy - 22, cx + side * 18 + 6, cy - 17), 2.5, fill=(29, 23, 15))
    # the d-pad, pressed in turn
    dx, dy = cx - 60, cy - 12
    arms = {"up": (dx - 7, dy - 22, dx + 7, dy - 6), "down": (dx - 7, dy + 6, dx + 7, dy + 22),
            "left": (dx - 22, dy - 7, dx - 6, dy + 7), "right": (dx + 6, dy - 7, dx + 22, dy + 7)}
    pressed_dir = ["up", "right", "down", "left"][int(t * 4 + .5) % 4] if (t * 4 + .5) % 1 < .45 else None
    pad.rrect((dx - 7, dy - 22, dx + 7, dy + 22), 3, fill=(24, 19, 12))
    pad.rrect((dx - 22, dy - 7, dx + 22, dy + 7), 3, fill=(24, 19, 12))
    for name, box in arms.items():
        x0, y0, x1, y1 = box
        lit = name == pressed_dir
        pad.rrect((x0 + 1, y0 + 1, x1 - 1, y1 - 1), 2.5, fill=accent if lit else (104, 88, 66))
    pad.circle(dx, dy, 4, fill=(48, 40, 28))
    # the four face buttons, pressed one after another
    bx, by = cx + 60, cy - 12
    turn = int(t * 4) % 4
    down = (t * 4) % 1 < .45
    for k, ((ox, oy), colour) in enumerate(zip(((0, -17), (17, 0), (0, 17), (-17, 0)), (MINT, PINK, GOLD, VIOLET))):
        _button(pad, bx + ox, by + oy, 8.5, colour, down and k == turn)
    # thumbsticks: the right one circles, the left one twitches
    a = 2 * math.pi * t
    _stick(pad, cx - 30, cy + 16, 1.5 * wave(t, 3), 1.2 * wave(t, 2, .3))
    _stick(pad, cx + 30, cy + 16, 4.2 * math.cos(a), 4.2 * math.sin(a))
    # little shapes floating up at its sides, behind it
    for k, (x, colour, size) in enumerate(((472, MINT, 5), (490, GOLD, 4), (754, PINK, 5), (772, VIOLET, 4),
                                           (481, accent, 3.5), (763, MINT, 3.5))):
        p = (t + k / 6) % 1
        y = 210 - 150 * p
        alpha = int(230 * math.sin(math.pi * p))
        if alpha < 10:
            continue
        drift = 6 * math.sin(2 * math.pi * (p + k * .2))
        if k % 2:
            veil(cv, lambda v, x=x + drift, y=y, c=colour, a=alpha, z=size: (
                v.rect((x - z, y - z * .32, x + z, y + z * .32), fill=c + (a,)),
                v.rect((x - z * .32, y - z, x + z * .32, y + z), fill=c + (a,))))
        else:
            veil(cv, lambda v, x=x + drift, y=y, c=colour, a=alpha, z=size: v.rrect((x - z, y - z, x + z, y + z),
                                                                                  1.5, fill=c + (a,)))
    turned = pad.img.rotate(2.2 * wave(t, 1), resample=Image.BICUBIC, expand=True)
    lift = 5 * wave(t, 1, .25)
    cv.paste(turned, PAD[0] - turned.width / (2 * S), PAD[1] + lift - turned.height / (2 * S))
    twinkles(cv, t, [(478, 52, 8, .1), (758, 46, 9, .45), (764, 196, 7, .7), (472, 206, 6, .9)], [SKY, PINK, MINT])


BANNERS: dict[str, Banner] = {
    "pronouns": Banner("Pronouns", "Let people know how to refer to you", (255, 199, 56), pronouns_still, pronouns_move),
    "age": Banner("Age", "Pick your age range", (255, 222, 150), age_still, age_move),
    "location": Banner("Location", "Where in the world are you?", (204, 172, 100), location_still, location_move),
    "pings": Banner("Pings", "Choose what you get pinged for", (255, 138, 60), pings_still, pings_move),
    "games": Banner("Games", "Pick the games you play", (247, 236, 210), games_still, games_move),
}


def _base(b: Banner, lit: bool) -> Image.Image:
    cv = Canvas(W, H, S)
    cv.img.alpha_composite(radial(W * S, H * S, DEEP, INK))
    step = 22
    nx, ny = (W - 28) // step, (H - 28) // step
    x0, y0 = (W - nx * step) / 2, (H - ny * step) / 2           # the dot grid sits centred in the picture

    def dots(v: Canvas) -> None:
        for i in range(nx + 1):
            for j in range(ny + 1):
                v.circle(x0 + i * step, y0 + j * step, 1.2, fill=(255, 255, 255, 38))
    veil(cv, dots)
    glow_shape(cv, (470, 10, 760, 250), 50, lambda g: g.circle(612, 130, 92, fill=b.accent + (54,)))
    # a square border right along the picture's edges (PIL counts a box's far edge as inside it, hence the
    # one-pixel pull on the right and bottom, which keeps all four sides the same width)
    edge = 1 / S
    veil(cv, lambda v: v.rect((0, 0, W - edge, H - edge), outline=b.accent + (150,), width=2))
    colour = b.accent if lit else tuple(int(c * .55) for c in b.accent)
    neon_text(cv, (50, 110), b.title, colour, 66, anchor="lm", glow=12 if lit else 3,
              core=None if lit else tuple(int(c * .8) for c in b.accent))
    cv.text((53, 168), b.line, "medium", 19, fill=LILAC, anchor="lm")
    b.still(cv, b.accent)
    return cv.img


def _render(key: str) -> tuple[list[Image.Image], list[bool], dict[bool, Image.Image]]:
    """Every frame, whether the sign was lit in it, and the two still backgrounds (lit and flickered off)."""
    b = BANNERS[key]
    bases = {True: _base(b, True), False: _base(b, False)}
    flat = {lit: img.resize((W, H), Image.LANCZOS).convert("RGB") for lit, img in bases.items()}
    shots, lits = [], []
    for i in range(FRAMES):
        lit = i not in (27, 29)                         # the neon sign flickers once a loop
        cv = Canvas(W, H, S)
        cv.img = bases[lit].copy()
        cv.d = ImageDraw.Draw(cv.img)
        b.move(cv, i / FRAMES, b.accent)
        assert cv.img.getchannel("A").getextrema()[0] == 255, f"{key}: frame {i} has see-through pixels"
        shots.append(cv.img.resize((W, H), Image.LANCZOS).convert("RGB"))
        lits.append(lit)
    return shots, lits, flat


def frames(key: str) -> list[Image.Image]:
    return _render(key)[0]


def gif(key: str) -> bytes:
    """A GIF has 256 colours, so smooth shading would come out in stripes. The still parts are dithered once and
    reused in every frame (so they stay identical and cost nothing after the first frame); only what moves is
    coded plainly."""
    shots, lits, flat = _render(key)
    # the palette is picked from a few frames, with the picture side counted three times over so the art
    # gets more of the 256 colours than the plain background does
    picks = shots[::6]
    sample = Image.new("RGB", (W, H * len(picks) * 2))
    for k, shot in enumerate(picks):
        sample.paste(shot, (0, H * 2 * k))
        art = shot.crop((W - 360, 0, W, H))
        sample.paste(art, (0, H * (2 * k + 1)))
        sample.paste(art, (360, H * (2 * k + 1)))
    palette = sample.quantize(colors=255, method=Image.Quantize.MEDIANCUT, kmeans=1)
    still = {lit: img.quantize(palette=palette, dither=Image.Dither.FLOYDSTEINBERG) for lit, img in flat.items()}
    coded = []
    for shot, lit in zip(shots, lits):
        frame = shot.quantize(palette=palette, dither=Image.Dither.NONE)
        unchanged = ImageChops.difference(shot, flat[lit]).convert("L").point(lambda v: 255 if v == 0 else 0)
        frame.paste(still[lit], (0, 0), unchanged)
        coded.append(frame)
    buf = io.BytesIO()
    coded[0].save(buf, "GIF", save_all=True, append_images=coded[1:], duration=MS, loop=0, disposal=1)
    return buf.getvalue()


def main(keys: list[str]) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for key in keys or list(BANNERS):
        data = gif(key)
        (OUT / f"{key}.gif").write_bytes(data)
        print(f"{key}.gif  {len(data) // 1024} KB")


if __name__ == "__main__":
    main(sys.argv[1:])
