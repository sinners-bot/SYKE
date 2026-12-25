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

from PIL import Image, ImageDraw

from .casino_art import WHITE, Canvas, glow_shape, neon_text, radial

W, H = 800, 260
FRAMES, MS = 36, 70                   # a 2.5 second loop
FRAME = 8                             # the thin border sits this far in from every edge
S = 2

INK = (21, 12, 36)
DEEP = (46, 26, 82)
LILAC = (205, 189, 255)
VIOLET = (167, 139, 250)
GOLD = (255, 200, 90)
MINT = (94, 240, 200)
PINK = (255, 105, 160)

OUT = Path(__file__).resolve().parent.parent / "dashboard" / "public" / "banners"
NAMES = {"pronouns": "Pronouns", "age": "Age", "location": "Location", "pings": "Pings"}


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
    tag.rrect((x0, y0, x0 + tw, y0 + th), 18, fill=(250, 247, 255))
    tag.rrect((x0, y0, x0 + tw, y0 + 64), 18, fill=accent)
    tag.rect((x0, y0 + 40, x0 + tw, y0 + 64), fill=accent)
    tag.text((x0 + tw / 2, y0 + 25), "HELLO", "bold", 27, fill=WHITE)
    tag.text((x0 + tw / 2, y0 + 51), "my pronouns are", "medium", 14, fill=(245, 240, 255))
    body = tag.sub((x0 + 6, y0 + 66, x0 + tw - 6, y0 + th - 8))
    n = len(WORDS)
    idx, local = int(t * n) % n, (t * n) % 1
    mid = y0 + 118
    ink = (58, 30, 120)
    if local < .2:                     # the old word slides up and out as the new one slides in
        e = local / .2
        e = e * e * (3 - 2 * e)
        body.text((x0 + tw / 2, mid - e * 40), WORDS[idx - 1], "bold", 46, fill=ink + (int(255 * (1 - e)),))
        body.text((x0 + tw / 2, mid + (1 - e) * 40), WORDS[idx], "bold", 46, fill=ink + (int(255 * e),))
    else:
        body.text((x0 + tw / 2, mid), WORDS[idx], "bold", 46, fill=ink)
    tag.over(body)
    tag.line([(x0 + 40, y0 + th - 24), (x0 + tw - 40, y0 + th - 24)], fill=(222, 214, 240), width=1.5)
    turned = tag.img.rotate(4 + 1.2 * wave(t, 1), resample=Image.BICUBIC, expand=True)
    cv.paste(turned, 612 - turned.width / (2 * S), 128 - turned.height / (2 * S))
    twinkles(cv, t, [(470, 52, 9, 0), (760, 70, 7, .3), (748, 214, 10, .55), (482, 210, 6, .8)], [PINK, MINT, LILAC])


# ── age: a birthday cake with flickering candles ──────────────────────────

CAKE_X = 612


def age_still(cv: Canvas, accent: tuple) -> None:
    cx = CAKE_X
    veil(cv, lambda v: v.ellipse((cx - 136, 200, cx + 136, 228), fill=(255, 255, 255, 16), outline=accent + (110,),
                                 width=2))
    for box, fill, icing in (((cx - 112, 138, cx + 112, 208), (62, 34, 100), (255, 128, 196)),
                             ((cx - 74, 92, cx + 74, 142), (78, 44, 124), LILAC)):
        glow_shape(cv, box, 8, lambda g, b=box: g.rrect(b, 14, outline=accent + (200,), width=4))
        cv.rrect(box, 14, fill=fill, outline=accent, width=2.2)
        x0, y0, x1, _ = box
        pts = [(x0 + 4, y0 + 2), (x1 - 4, y0 + 2)]
        drips = 7 if x1 - x0 > 200 else 5
        step = (x1 - x0 - 16) / drips
        for k in range(drips, -1, -1):        # wavy icing, right to left, with drips hanging down
            x = x0 + 8 + k * step
            deep = 16 if k % 2 else 9
            pts += [(x + step * .25, y0 + 10), (x, y0 + deep), (x - step * .25, y0 + 10)]
        cv.polygon(pts, fill=icing)
    sprinkles = [(-80, 176, MINT), (-46, 190, GOLD), (-10, 172, WHITE), (30, 188, MINT), (66, 174, GOLD),
                 (92, 192, PINK), (-40, 124, GOLD), (8, 130, MINT), (44, 122, PINK)]
    for dx, y, colour in sprinkles:
        cv.rrect((cx + dx - 5, y - 2, cx + dx + 5, y + 2), 2, fill=colour)
    for dx in (-40, 0, 40):
        x = cx + dx
        cv.rrect((x - 6, 58, x + 6, 94), 3, fill=(250, 246, 255))
        for k in range(3):
            y = 62 + k * 11
            cv.polygon([(x - 6, y + 4), (x + 6, y), (x + 6, y + 4), (x - 6, y + 8)], fill=accent if k % 2 else PINK)
        cv.line([(x, 50), (x, 58)], fill=(60, 40, 40), width=1.6)


def age_move(cv: Canvas, t: float, accent: tuple) -> None:
    for j, dx in enumerate((-40, 0, 40)):
        x = CAKE_X + dx
        grow = 1 + .14 * wave(t, 2, j * .31) + .07 * wave(t, 5, j * .17)
        sway = 2.4 * wave(t, 3, j * .23)
        h, w = 22 * grow, 7.5
        tip = (x + sway, 50 - h)
        flame = [tip, (x + w + sway * .3, 44), (x + w * .8, 49), (x, 52), (x - w * .8, 49), (x - w + sway * .3, 44)]
        glow_shape(cv, (x - 18, 22, x + 18, 58), 10, lambda g, gx=x, gh=h: g.circle(gx, 44 - gh * .25, 13,
                                                                                    fill=(255, 190, 80, 170)))
        cv.polygon(flame, fill=(255, 172, 64))
        inner = [(x + sway * .6, 50 - h * .55), (x + 3.4, 46), (x, 50), (x - 3.4, 46)]
        cv.polygon(inner, fill=(255, 246, 200))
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
    disc.img.alpha_composite(radial(int(2 * r * S), int(2 * r * S), (26, 62, 86), (10, 20, 40)))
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
                cv.circle(x, y, 2.6, fill=(255, 220, 236))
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
    cv.circle(head[0], head[1], 6.5, fill=(255, 240, 248))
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
    bell.polygon(shine, fill=(255, 200, 222, 190))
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


BANNERS: dict[str, Banner] = {
    "pronouns": Banner("Pronouns", "Let people know how to refer to you", VIOLET, pronouns_still, pronouns_move),
    "age": Banner("Age", "Pick your age range", GOLD, age_still, age_move),
    "location": Banner("Location", "Where in the world are you?", MINT, location_still, location_move),
    "pings": Banner("Pings", "Choose what you get pinged for", PINK, pings_still, pings_move),
}


def _base(b: Banner, lit: bool) -> Image.Image:
    cv = Canvas(W, H, S)
    cv.img.alpha_composite(radial(W * S, H * S, DEEP, INK))
    step = 22
    nx, ny = (W - 2 * FRAME - 8) // step, (H - 2 * FRAME - 8) // step
    x0, y0 = (W - nx * step) / 2, (H - ny * step) / 2           # the dot grid sits centred inside the frame

    def dots(v: Canvas) -> None:
        for i in range(nx + 1):
            for j in range(ny + 1):
                v.circle(x0 + i * step, y0 + j * step, 1.2, fill=(255, 255, 255, 38))
    veil(cv, dots)
    glow_shape(cv, (470, 10, 760, 250), 50, lambda g: g.circle(612, 130, 92, fill=b.accent + (54,)))
    # PIL counts a box's far edge as inside it, so pull the right and bottom in by one pixel of the big canvas
    # to keep the line the same distance from every edge
    edge = 1 / S
    veil(cv, lambda v: v.rrect((FRAME, FRAME, W - FRAME - edge, H - FRAME - edge), 22, outline=b.accent + (110,),
                               width=2))
    colour = b.accent if lit else tuple(int(c * .55) for c in b.accent)
    neon_text(cv, (50, 110), b.title, colour, 66, anchor="lm", glow=12 if lit else 3,
              core=None if lit else tuple(int(c * .8) for c in b.accent))
    cv.text((53, 168), b.line, "medium", 19, fill=LILAC, anchor="lm")
    b.still(cv, b.accent)
    return cv.img


def frames(key: str) -> list[Image.Image]:
    b = BANNERS[key]
    lit, dim = _base(b, True), _base(b, False)
    out = []
    for i in range(FRAMES):
        cv = Canvas(W, H, S)
        cv.img = (dim if i in (27, 29) else lit).copy()      # the neon sign flickers once a loop
        cv.d = ImageDraw.Draw(cv.img)
        b.move(cv, i / FRAMES, b.accent)
        assert cv.img.getchannel("A").getextrema()[0] == 255, f"{key}: frame {i} has see-through pixels"
        out.append(cv.img.resize((W, H), Image.LANCZOS).convert("RGB"))
    return out


def gif(key: str) -> bytes:
    shots = frames(key)
    sample = Image.new("RGB", (W, H * 6))
    for k, shot in enumerate(shots[::6]):
        sample.paste(shot, (0, H * k))
    palette = sample.quantize(colors=255, method=Image.Quantize.MEDIANCUT)
    coded = [s.quantize(palette=palette, dither=Image.Dither.NONE) for s in shots]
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
