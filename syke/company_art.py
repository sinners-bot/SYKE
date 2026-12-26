"""SYKE Inc.'s paperwork, drawn with Pillow: the employee badge, the payslip and the company memo.

In SYKE's colours, the same as the dashboard and the embeds: deep plum, SYKE violet and lilac, mint for money coming
in, on lavender-white paper. Headings and figures are set in Big Shoulders; names and running text in Poppins.

Every renderer draws a full-size picture or, with `compact=True`, a low banner about half as tall; `festive=True`
adds December's snow and a Santa hat on the seal. All return PNG bytes and are safe to run in a worker thread.
"""

from __future__ import annotations

import hashlib
import io
import math
import random
import re
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageOps

from . import company_icons as icons
from .casino_art import Canvas, gradient, neon_text, shadow, star, tier_for

# ── the company palette: SYKE's own, the same as the dashboard's (dashboard/src/styles.css) ──
NOIR = (21, 12, 36)                 # --ink: the darkest background
ESPRESSO = (33, 21, 58)             # --plum: panels on the dark
ROAST = (43, 29, 74)                # --plum-2
BARK = (91, 77, 122)                # --dim: icons on paper
HOOD = (139, 92, 246)               # --violet: SYKE violet, rules and outlines
HOOD_LIGHT = (205, 189, 255)        # --lilac: text on the dark
GLOW = (167, 139, 250)              # neon violet, as in the casino
GLOW_HOT = (244, 239, 255)          # --bone: the bright core of the neon
AMBER = (108, 60, 220)              # violet that reads on paper
IVORY = (245, 241, 253)             # paper, a touch of lavender
IVORY_DEEP = (231, 224, 248)
RULE = (215, 206, 236)
INK = (28, 18, 46)                  # text on paper
MUTED = (112, 98, 146)
GREEN = (24, 140, 98)
RED = (196, 44, 74)
SIGNAL = (94, 240, 200)             # --signal: money coming in, on the dark
DANGER = (255, 122, 147)            # --danger
GOLD = (255, 201, 74)               # stars and gold things, as in the casino
WHITE = (255, 255, 255)
SNOW = (250, 252, 255)

# older names, kept for anything that imported them
PAPER, PAPER_EDGE, VIOLET, VIOLET_DEEP, PLUM = IVORY, IVORY_DEEP, AMBER, ROAST, ESPRESSO


# ── shared helpers ─────────────────────────────────────────────────────────

def _wrap(cv: Canvas, text: str, kind: str, size: float, width: float) -> list[str]:
    lines: list[str] = []
    for para in text.split("\n"):
        words, line = para.split(), ""
        if not words:
            lines.append("")
            continue
        for word in words:
            trial = f"{line} {word}".strip()
            if cv.text_width(trial, kind, size) <= width or not line:
                line = trial
            else:
                lines.append(line)
                line = word
        lines.append(line)
    return lines


def _fit(cv: Canvas, text: str, kind: str, size: float, width: float, floor: float = 12) -> float:
    while size > floor and cv.text_width(text, kind, size) > width:
        size -= 1
    return size


def _short(name: str, n: int = 24) -> str:
    return name if len(name) <= n else name[:n - 1] + "…"


def _paste_round(cv: Canvas, im: Image.Image, box, radius: float) -> None:
    x0, y0, x1, y1 = box
    size = (int((x1 - x0) * cv.S), int((y1 - y0) * cv.S))
    im = ImageOps.fit(im.convert("RGBA"), size, Image.LANCZOS)
    mask = Image.new("L", size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size[0] - 1, size[1] - 1), radius=int(radius * cv.S), fill=255)
    cv.img.paste(im, tuple(cv.p(x0, y0)), mask)
    cv.d = ImageDraw.Draw(cv.img)


def _avatar(cv: Canvas, data: bytes | None, box, radius: float, name: str, base=ROAST) -> None:
    """A member's picture in a rounded box, or their initial if there isn't one."""
    if data:
        try:
            _paste_round(cv, Image.open(io.BytesIO(data)), box, radius)
            return
        except Exception:
            pass
    x0, y0, x1, y1 = box
    cv.rrect(box, radius, fill=base)
    cv.text(((x0 + x1) / 2, (y0 + y1) / 2 + (y1 - y0) * .02), (name[:1] or "?").upper(), "display", (y1 - y0) * .55,
            fill=HOOD_LIGHT)


def _veil(cv: Canvas, draw) -> None:
    """Draw translucent shapes on their own layer and blend them in (drawing them straight on would replace the
    pixels instead of blending)."""
    layer = cv.layer()
    draw(layer)
    cv.over(layer)


def _barcode(cv: Canvas, x: float, y: float, w: float, h: float, seed: str, colour=INK) -> None:
    digest = hashlib.sha256(seed.encode()).digest()
    bits = "".join(f"{b:08b}" for b in digest)
    step = w / len(bits[:96])

    def bars(layer):
        for i, bit in enumerate(bits[:96]):
            if bit == "1":
                layer.rect((x + i * step, y, x + i * step + step * (1.6 if i % 5 == 0 else 0.9), y + h), fill=colour)
    _veil(cv, bars) if len(colour) == 4 else bars(cv)


def _signature(cv: Canvas, x: float, y: float, w: float, colour=(40, 28, 72)) -> None:
    pts = []
    for i in range(60):
        t = i / 59
        pts.append((x + t * w, y - math.sin(t * 9.5) * 10 * (1 - t * .6) * w / 170 - math.sin(t * 23) * 3))
    cv.line(pts, fill=colour + (235,), width=2.4)
    cv.line([(x + w * .1, y + 10), (x + w * .95, y + 4)], fill=colour + (210,), width=1.6)


def _stamp(cv: Canvas, cx: float, cy: float, text: str, colour, angle: float = -12, size: float = 30) -> None:
    w = cv.text_width(text, "display", size) + 44
    h = size * 1.9
    layer = Canvas(w + 20, h + 20, cv.S)
    layer.rrect((10, 10, w + 10, h + 10), 10, outline=colour + (220,), width=4)
    layer.rrect((17, 17, w + 3, h + 3), 7, outline=colour + (170,), width=1.6)
    layer.text(((w + 20) / 2, (h + 20) / 2 + 1), text, "display", size, fill=colour + (220,))
    rotated = layer.img.rotate(angle, resample=Image.BICUBIC, expand=True)
    cv.img.alpha_composite(rotated, (int(cx * cv.S - rotated.width / 2), int(cy * cv.S - rotated.height / 2)))
    cv.d = ImageDraw.Draw(cv.img)


def _guilloche(cv: Canvas, box, colour, alpha: int = 34, rows: int = 9, step: float = 5.0) -> None:
    """The fine wavy lines of security paper (payslips, cheques)."""
    x0, y0, x1, y1 = box

    def waves(layer):
        h = (y1 - y0) / rows
        for r in range(rows):
            for phase in (0, math.pi):
                pts, x = [], x0
                while x <= x1:
                    t = (x - x0) / 38
                    pts.append((x, y0 + h * (r + .5) + math.sin(t + phase) * h * .45 * math.cos(t * .23)))
                    x += step
                layer.line(pts, fill=colour + (alpha,), width=1)
    _veil(cv, waves)


@lru_cache(maxsize=8)
def _desk(w: int, h: int, scale: int, seed: int = 3) -> Image.Image:
    """The surface paperwork lies on: the dashboard's dark plum, lit violet from the top left (cached)."""
    W, H = w * scale, h * scale
    grain = Image.effect_noise((max(2, W // 3), max(2, H // 3)), 22).resize((W, H), Image.BICUBIC)
    wood = ImageOps.colorize(grain, (14, 8, 26), (32, 20, 54)).convert("RGBA")
    light = Image.new("L", (W, H), 0)
    ImageDraw.Draw(light).ellipse((-W * .45, -H * .7, W * .55, H * .55), fill=255)
    light = light.filter(ImageFilter.GaussianBlur(min(W, H) * .2)).point(lambda v: int(v * .32))
    violet = Image.new("RGBA", (W, H), HOOD + (0,))
    violet.putalpha(light)
    wood.alpha_composite(violet)
    shade = gradient(W, H, (0, 0, 0), (0, 0, 0))
    vignette = Image.new("L", (W, H), 0)
    ImageDraw.Draw(vignette).ellipse((-W * .25, -H * .4, W * 1.25, H * 1.4), fill=255)
    vignette = vignette.filter(ImageFilter.GaussianBlur(min(W, H) * .18)).point(lambda v: int((255 - v) * .7))
    shade.putalpha(vignette)
    wood.alpha_composite(shade)
    return wood


def desk(cv: Canvas, seed: int = 3) -> None:
    cv.img.alpha_composite(_desk(int(cv.w), int(cv.h), cv.S, seed))


MARK = Path(__file__).parent / "assets" / "brand" / "syke_mark.png"
MARK_RING = HOOD


@lru_cache(maxsize=8)
def _mark(px: int) -> Image.Image:
    """SYKE's avatar cut into a circle `px` wide, with a soft edge (cached per size)."""
    im = Image.open(MARK).convert("RGBA").resize((px, px), Image.LANCZOS)
    big = Image.new("L", (px * 4, px * 4), 0)
    ImageDraw.Draw(big).ellipse((0, 0, px * 4 - 1, px * 4 - 1), fill=255)
    im.putalpha(big.resize((px, px), Image.LANCZOS))
    return im


def _santa_hat(cv: Canvas, cx: float, cy: float, r: float) -> None:
    """A Santa hat, perched at an angle on the top of a round seal of radius r."""
    size = r * 2.6
    hat = Canvas(size, size, cv.S)
    c = size / 2
    hat.polygon([(c - r * .95, c), (c + r * .55, c - r * .06), (c + r * .62, c - r * .62), (c + r * .98, c - r * .98),
                 (c + r * .2, c - r * .9), (c - r * .45, c - r * .5)], fill=(200, 30, 40))
    hat.polygon([(c - r * .1, c - r * .55), (c + r * .62, c - r * .62), (c + r * .98, c - r * .98),
                 (c + r * .45, c - r * .82)], fill=(160, 20, 30))
    hat.rrect((c - r * 1.05, c - r * .16, c + r * .7, c + r * .2), r * .18, fill=SNOW)
    hat.circle(c + r * .98, c - r * .98, r * .2, fill=SNOW)
    im = hat.img.rotate(14, resample=Image.BICUBIC)
    cv.img.alpha_composite(im, (int((cx - c - r * .1) * cv.S), int((cy - r * .62 - c) * cv.S)))
    cv.d = ImageDraw.Draw(cv.img)


def _logo(cv: Canvas, cx: float, cy: float, r: float, ring=MARK_RING, hat: bool = False) -> None:
    """SYKE Inc.'s mark: SYKE himself, his avatar in a ringed circle (in a Santa hat in December)."""
    cv.circle(cx, cy, r + 2.5, fill=ring)
    px = int(2 * r * cv.S)
    cv.img.alpha_composite(_mark(px), (int(cx * cv.S - px / 2), int(cy * cv.S - px / 2)))
    cv.d = ImageDraw.Draw(cv.img)
    if hat:
        _santa_hat(cv, cx, cy, r)


def _snow(cv: Canvas, seed: int = 1, count: int | None = None, box=None) -> None:
    """Falling snow: far flakes soft and small, near ones bright."""
    x0, y0, x1, y1 = box or (0, 0, cv.w, cv.h)
    rng = random.Random(seed)
    count = count or int((x1 - x0) * (y1 - y0) / 2400)
    far, near = cv.layer(), cv.layer()
    for _ in range(count):
        x, y = rng.uniform(x0, x1), rng.uniform(y0, y1)
        if rng.random() < .55:
            far.circle(x, y, rng.uniform(1.2, 2.4), fill=SNOW + (rng.randint(120, 190),))
        else:
            near.circle(x, y, rng.uniform(1.8, 3.6), fill=SNOW + (rng.randint(200, 245),))
    cv.blur_over(far, 1.2)
    cv.over(near)


def _snow_cap(cv: Canvas, x0: float, x1: float, y: float, depth: float, seed: int = 2) -> None:
    """Snow piled along a top edge from x0 to x1 at height y, with a few drips."""
    rng = random.Random(seed)
    cap = cv.layer()
    cap.rrect((x0, y - depth * .25, x1, y + depth * .3), depth * .3, fill=SNOW + (255,))
    x = x0 + depth * .3
    while x < x1 - depth * .3:
        w = rng.uniform(1.4, 3.2) * depth
        w = min(w, x1 - depth * .3 - x)
        cap.ellipse((x - w * .1, y - depth * rng.uniform(.55, .9), x + w, y + depth * .25), fill=SNOW + (255,))
        if rng.random() < .35:
            dx = x + w * rng.uniform(.3, .7)
            cap.rrect((dx - depth * .14, y, dx + depth * .14, y + depth * rng.uniform(.6, 1.1)), depth * .14,
                      fill=SNOW + (255,))
        x += w * .8
    sh = cv.layer()
    sh.img.alpha_composite(cap.img)
    tinted = Image.new("RGBA", sh.img.size, (120, 130, 160, 0))
    tinted.putalpha(cap.img.getchannel("A").point(lambda v: v * 90 // 255))
    shadow_layer = cv.layer()
    shadow_layer.img.alpha_composite(tinted, (0, int(2 * cv.S)))
    cv.blur_over(shadow_layer, 2)
    cv.over(cap)


def _clearance_strip(cv: Canvas, box, radius: float, colour) -> None:
    """The bottom of a badge in its clearance colour, rounded to match the card."""
    x0, y0, x1, y1 = box
    strip = gradient(int((x1 - x0) * cv.S), int((y1 - y0) * cv.S), colour, tuple(max(0, int(c * .6)) for c in colour))
    mask = Image.new("L", strip.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, -int(radius * 2 * cv.S), strip.size[0] - 1, strip.size[1] - 1),
                                           radius=int(radius * cv.S), fill=255)
    cv.img.paste(strip, tuple(cv.p(x0, y0)), mask)
    cv.d = ImageDraw.Draw(cv.img)


def _band(cv: Canvas, box, radius: float) -> None:
    """The plum header band of a badge, rounded at the top, with a violet line under it."""
    x0, y0, x1, y1 = box
    band = gradient(int((x1 - x0) * cv.S), int((y1 - y0) * cv.S), ROAST, ESPRESSO)
    mask = Image.new("L", band.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, band.size[0] - 1, band.size[1] + int(radius * 2 * cv.S)),
                                           radius=int(radius * cv.S), fill=255)
    cv.img.paste(band, tuple(cv.p(x0, y0)), mask)
    cv.d = ImageDraw.Draw(cv.img)

    def stripes(layer):
        x = x0 - (y1 - y0)
        while x < x1:
            layer.polygon([(x, y1), (x + 10, y1), (x + 10 + (y1 - y0), y0), (x + (y1 - y0), y0)], fill=HOOD + (18,))
            x += 26
    stripe_layer = cv.sub(box)
    stripes(stripe_layer)
    stripe_mask = mask.crop((0, 0) + stripe_layer.img.size)
    stripe_layer.img.putalpha(Image.composite(stripe_layer.img.getchannel("A"), Image.new("L", stripe_mask.size, 0),
                                              stripe_mask))
    cv.over(stripe_layer)
    cv.rect((x0, y1 - 2, x1, y1), fill=HOOD)


def _dept_chip(cv: Canvas, x: float, cy: float, department: str, size: float) -> float:
    """A department pill (icon and name); returns its right edge."""
    label = department.upper()
    key = "dept_" + re.sub(r"[^a-z]", "", department.lower())
    has_icon = key in icons.SHAPES
    pad = size * .9
    w = cv.text_width(label, "display", size) + pad * 2 + (size * 1.3 if has_icon else 0)
    h = size * 2.05
    cv.rrect((x, cy - h / 2, x + w, cy + h / 2), h / 2, fill=ESPRESSO)
    tx = x + pad
    if has_icon:
        icons.paste(cv, key, tx + size * .5, cy, size * 1.15, HOOD_LIGHT)
        tx += size * 1.3
    cv.text((tx, cy + size * .04), label, "display", size, fill=HOOD_LIGHT, anchor="lm")
    return x + w


# ── the employee badge ─────────────────────────────────────────────────────

def _lanyard(cv: Canvas, cx: float, bottom: float, clip_y: float) -> None:
    for side in (-1, 1):
        cv.polygon([(cx + side * 64, 0), (cx + side * 34, 0), (cx + side * 12, bottom), (cx + side * 40, bottom)],
                   fill=HOOD + (255,))
        for k in range(4):
            y = 8 + k * (bottom - 12) / 4
            x = cx + side * (49 - (y / bottom) * 23)
            cv.text((x, y + 6), "SYKE", "display", 9, fill=ESPRESSO + (200,))
    cv.rrect((cx - 46, clip_y, cx + 46, clip_y + 28), 8, fill=(196, 190, 176), outline=(120, 114, 100), width=1.5)
    cv.rrect((cx - 20, clip_y + 20, cx + 20, clip_y + 52), 6, fill=(168, 162, 148), outline=(110, 104, 92), width=1.5)


def badge_card(*, name: str, title: str, department: str, cash: int, chips: int, bank: int, rank: int | None,
               employee_no: int, avatar: bytes | None = None, streak: int = 0, eotm: int = 0, title_rank: int = 0,
               compact: bool = False, festive: bool = False) -> bytes:
    """The employee badge, hanging in front of the holder's workspace (`title_rank`: 0 for an Intern's cubicle up to
    7 for the penthouse)."""
    from .office_scenes import scene, workspace
    W, H = (1000, 300) if compact else (1000, 620)
    cv = Canvas(W, H)
    cv.img.alpha_composite(scene(title_rank, W, H))
    _veil(cv, lambda layer: layer.rect((0, 0, W, H), fill=NOIR + (70,)))        # dim the office a little
    if festive:
        _snow(cv, seed=title_rank + 3)
    net = cash + chips + bank
    clearance, base, accent = tier_for(net)
    place = workspace(title_rank)
    shown = _short(name).upper()
    extras = []
    if rank:
        extras.append(f"#{rank} IN THE SYKE 500")
    if streak:
        extras.append(f"{streak}-DAY STREAK")
    money = (("SYKEBUCKS", cash, "cash"), ("CREDITS", chips, "chip"), ("OFFSHORE", bank, "bank"))

    if not compact:
        x0, y0, x1, y1 = 110, 136, W - 110, H - 24
        cx = W / 2
        _lanyard(cv, cx, 112, 96)
        shadow(cv, (x0, y0, x1, y1), 26, blur=18, offset=(0, 14), alpha=190)
        cv.rrect((x0, y0, x1, y1), 26, fill=IVORY)
        band_h = 100
        _band(cv, (x0, y0, x1, y0 + band_h), 26)
        cv.rrect((cx - 32, y0 + 13, cx + 32, y0 + 25), 6, fill=NOIR)              # the slot punched for the clip
        _logo(cv, x0 + 60, y0 + 54, 28, ring=HOOD, hat=festive)
        neon_text(cv, (x0 + 104, y0 + 48), "SYKE INC.", GLOW, 40, kind="display", anchor="lm", glow=5,
                  core=GLOW_HOT)
        cv.text((x0 + 105, y0 + 78), "EMPLOYEE IDENTIFICATION", "display_bold", 15, fill=HOOD_LIGHT, anchor="lm")
        cv.text((x1 - 34, y0 + 50), clearance, "display", _fit(cv, clearance, "display", 30, 230), fill=accent,
                anchor="rm")
        cv.text((x1 - 34, y0 + 78), "CLEARANCE", "display_bold", 15, fill=HOOD_LIGHT, anchor="rm")
        px0, py0, ps = x0 + 36, y0 + band_h + 24, 196
        cv.rrect((px0 - 6, py0 - 6, px0 + ps + 6, py0 + ps + 6), 22, fill=base)
        _avatar(cv, avatar, (px0, py0, px0 + ps, py0 + ps), 18, name)
        cv.text((px0 + ps / 2, py0 + ps + 24), f"No. {employee_no % 10**10:010d}", "display_bold", 17, fill=MUTED)
        tx = px0 + ps + 38
        right = x1 - 36
        width = right - tx
        cv.text((tx, py0 + 20), shown, "bold", _fit(cv, shown, "bold", 40, width), fill=INK, anchor="lm")
        cv.text((tx, py0 + 66), title, "display", _fit(cv, title, "display", 34, width), fill=AMBER, anchor="lm")
        end = _dept_chip(cv, tx, py0 + 110, department, 15)
        cv.text((end + 14, py0 + 111), f"WORKSPACE: {place.upper()}", "display_bold", 15, fill=MUTED, anchor="lm")
        line_y = py0 + 146
        if extras:
            cv.text((tx, line_y), "   ·   ".join(extras), "display_bold", 16, fill=MUTED, anchor="lm")
        if eotm:
            sx = tx + (cv.text_width("   ·   ".join(extras), "display_bold", 16) + 22 if extras else 0)
            for k in range(min(eotm, 5)):
                star(cv, sx + 9 + k * 22, line_y, 9, GOLD)
            cv.text((sx + min(eotm, 5) * 22 + 6, line_y + 1), f"EMPLOYEE OF THE MONTH ×{eotm}", "display_bold", 16,
                    fill=AMBER, anchor="lm")
        row_y = py0 + 192
        cv.line([(tx, row_y - 14), (right, row_y - 14)], fill=RULE + (255,), width=1.5)
        col_w = width / 3
        for i, (label, value, icon) in enumerate(money):
            x = tx + i * col_w
            icons.paste(cv, icon, x + 15, row_y + 18, 30, BARK)
            cv.text((x + 38, row_y + 6), label, "display_bold", 14, fill=MUTED, anchor="lm")
            text = f"{value:,}"
            cv.text((x + 38, row_y + 30), text, "display", _fit(cv, text, "display", 28, col_w - 46), fill=INK,
                    anchor="lm")
        sy = y1 - 58
        _clearance_strip(cv, (x0, sy, x1, y1), 26, base)
        cv.text((x0 + 36, sy + 30), f"NET WORTH  {net:,}", "display", 26, fill=WHITE, anchor="lm")
        _barcode(cv, x1 - 290, sy + 14, 250, 30, f"{employee_no}{name}", colour=(255, 255, 255, 230))
        if festive:
            _snow_cap(cv, x0 + 30, x1 - 30, y0 + 1, 12)
        return cv.png()

    # compact: the workspace to the left, the badge to the right
    x0, y0, x1, y1 = 196, 22 if festive else 16, W - 16, H - (10 if festive else 16)
    label = place.upper()
    lw = cv.text_width(label, "display", 13) + 22
    cv.rrect((16, H - 44, 16 + lw, H - 18), 13, fill=NOIR + (255,))
    cv.text((16 + lw / 2, H - 31), label, "display", 13, fill=HOOD_LIGHT)
    shadow(cv, (x0, y0, x1, y1), 22, blur=14, offset=(0, 10), alpha=190)
    cv.rrect((x0, y0, x1, y1), 22, fill=IVORY)
    band_h = 54
    _band(cv, (x0, y0, x1, y0 + band_h), 22)
    _logo(cv, x0 + 34, y0 + band_h / 2, 18, ring=HOOD, hat=festive)
    neon_text(cv, (x0 + 62, y0 + 22), "SYKE INC.", GLOW, 26, kind="display", anchor="lm", glow=4, core=GLOW_HOT)
    cv.text((x0 + 63, y0 + 42), "EMPLOYEE IDENTIFICATION", "display_bold", 11, fill=HOOD_LIGHT, anchor="lm")
    cv.text((x1 - 24, y0 + 22), clearance, "display", _fit(cv, clearance, "display", 22, 190), fill=accent,
            anchor="rm")
    cv.text((x1 - 24, y0 + 42), "CLEARANCE", "display_bold", 11, fill=HOOD_LIGHT, anchor="rm")
    ps = 124
    px0, py0 = x0 + 22, y0 + band_h + 14
    cv.rrect((px0 - 4, py0 - 4, px0 + ps + 4, py0 + ps + 4), 17, fill=base)
    _avatar(cv, avatar, (px0, py0, px0 + ps, py0 + ps), 14, name)
    cv.text((px0 + ps / 2, py0 + ps + 20), f"No. {employee_no % 10**10:010d}", "display_bold", 13, fill=MUTED)
    tx = px0 + ps + 24
    right = x1 - 24
    width = right - tx
    cv.text((tx, py0 + 13), shown, "bold", _fit(cv, shown, "bold", 30, width * .7), fill=INK, anchor="lm")
    cv.text((tx, py0 + 46), title, "display", _fit(cv, title, "display", 25, width * .6), fill=AMBER, anchor="lm")
    row = py0 + 78
    end = _dept_chip(cv, tx, row, department, 12)
    x = end + 12
    bits = ([f"EOTM ×{eotm}"] if eotm else []) + extras
    if bits:
        line = "  ·  ".join(bits)
        size = _fit(cv, line, "display_bold", 14, right - x)
        if eotm:
            star(cv, x + 7, row, 7, GOLD)
            x += 18
        cv.text((x, row + 1), line, "display_bold", size, fill=MUTED, anchor="lm")
    money_y = py0 + 116
    cv.line([(tx, money_y - 16), (right, money_y - 16)], fill=RULE + (255,), width=1.2)
    col_w = width / 4
    for i, (lab, value, icon) in enumerate(money + (("NET WORTH", net, None),)):
        cx = tx + i * col_w
        text_x = cx + (32 if icon else 0)
        if icon:
            icons.paste(cv, icon, cx + 12, money_y + 12, 24, BARK)
        cv.text((text_x, money_y + 1), lab, "display_bold", 12, fill=MUTED, anchor="lm")
        text = f"{value:,}"
        cv.text((text_x, money_y + 22), text, "display", _fit(cv, text, "display", 24, col_w - (text_x - cx) - 8),
                fill=AMBER if icon is None else INK, anchor="lm")
    _clearance_strip(cv, (x0, y1 - 12, x1, y1), 22, base)
    if festive:
        _snow_cap(cv, x0 + 24, x1 - 24, y0 + 1, 9)
    return cv.png()


# ── the payslip ────────────────────────────────────────────────────────────

def payslip(*, name: str, title: str, employee_no: int, base: int, streak: int, streak_pay: int, title_mult: float,
            bonus_mult: float, net: int, when: datetime, compact: bool = False, festive: bool = False) -> bytes:
    W, H = (1000, 290) if compact else (1000, 600)
    cv = Canvas(W, H)
    desk(cv, seed=5)
    if festive:
        _snow(cv, seed=5)
    rows = [("Base pay", f"{base:,}")]
    if streak > 1:
        rows.append((f"Loyalty bonus (day {streak} streak)", f"+{streak_pay:,}"))
    rows.append((f"Title multiplier ({title})", f"×{title_mult:g}"))
    if bonus_mult > 1:
        rows.append(("Surprise bonus (company memo)", f"×{bonus_mult:g}"))
    rows.append(("Morale deduction", "0 (this time)"))
    date = when.strftime("%d %B %Y").lstrip("0")
    amount = f"{net:,}"
    if not compact:
        x0, y0, x1, y1 = 60, 34, W - 60, H - 30
        shadow(cv, (x0, y0, x1, y1), 4, blur=16, offset=(0, 12), alpha=190)
        cv.rect((x0, y0, x1, y1), fill=IVORY)
        _guilloche(cv, (x0 + 10, y0 + 30, x1 - 10, y1 - 100), HOOD, alpha=26, rows=8)
        for k in range(int((x1 - x0) / 22)):                  # perforated top edge
            cv.circle(x0 + 11 + k * 22 + ((x1 - x0) % 22) / 2, y0, 5, fill=NOIR)
        cv.line([(x0, y0 + 22), (x1, y0 + 22)], fill=RULE + (255,), width=1)
        _logo(cv, x0 + 56, y0 + 74, 26, hat=festive)
        cv.text((x0 + 94, y0 + 62), "SYKE INC. PAYROLL", "display", 34, fill=INK, anchor="lm")
        cv.text((x0 + 95, y0 + 92), "Pay advice · not a cheque · do not cash at Syke Bank", "medium", 14, fill=MUTED,
                anchor="lm")
        cv.text((x1 - 40, y0 + 60), "PAYSLIP", "display", 42, fill=AMBER, anchor="rm")
        cv.text((x1 - 40, y0 + 92), date, "medium", 15, fill=MUTED, anchor="rm")
        ey = y0 + 128
        cv.rect((x0 + 36, ey, x1 - 36, ey + 64), fill=IVORY_DEEP)
        for i, (label, value) in enumerate((("EMPLOYEE", name), ("TITLE", title),
                                            ("EMPLOYEE NO.", f"{employee_no:010d}"))):
            x = x0 + 56 + i * 300
            cv.text((x, ey + 19), label, "display_bold", 14, fill=MUTED, anchor="lm")
            cv.text((x, ey + 44), value, "bold", _fit(cv, value, "bold", 20, 270), fill=INK, anchor="lm")
        ry = ey + 96
        cv.text((x0 + 56, ry), "EARNINGS", "display_bold", 15, fill=MUTED, anchor="lm")
        cv.text((x1 - 56, ry), "AMOUNT", "display_bold", 15, fill=MUTED, anchor="rm")
        ry += 16
        for label, value in rows:
            ry += 34
            cv.text((x0 + 56, ry), label, "medium", 19, fill=INK, anchor="lm")
            cv.text((x1 - 56, ry), value, "display", 24, fill=INK, anchor="rm")
            cv.line([(x0 + 56, ry + 17), (x1 - 56, ry + 17)], fill=RULE + (255,), width=1)
        ny = y1 - 92
        cv.rect((x0 + 36, ny, x1 - 36, y1 - 26), fill=ESPRESSO)
        cv.rect((x0 + 36, ny, x1 - 36, ny + 2), fill=HOOD)
        my = (ny + y1 - 26) / 2
        cv.text((x0 + 60, my), "NET PAY", "display_bold", 18, fill=HOOD_LIGHT, anchor="lm")
        neon_text(cv, (x0 + 160, my), amount, SIGNAL, 46, kind="display", anchor="lm", glow=6, core=(214, 255, 242))
        aw = cv.text_width(amount, "display", 46)
        icons.paste(cv, "cash", x0 + 176 + aw + 14, my, 26, HOOD_LIGHT)
        cv.text((x0 + 176 + aw + 34, my + 1), "SYKEBUCKS", "display_bold", 16, fill=HOOD_LIGHT, anchor="lm")
        _signature(cv, x1 - 250, my - 4, 150, colour=HOOD_LIGHT)
        cv.text((x1 - 60, my + 18), "SYKE, CEO", "display_bold", 13, fill=HOOD_LIGHT, anchor="rm")
        if festive:
            _snow_cap(cv, x0 + 6, x1 - 6, y0 - 3, 10)
        return cv.png()

    x0, y0, x1, y1 = 30, 22, W - 30, H - 20
    shadow(cv, (x0, y0, x1, y1), 4, blur=12, offset=(0, 10), alpha=190)
    cv.rect((x0, y0, x1, y1), fill=IVORY)
    _guilloche(cv, (x0 + 8, y0 + 12, x1 - 8, y1 - 80), HOOD, alpha=24, rows=5)
    for k in range(int((x1 - x0) / 18)):
        cv.circle(x0 + 9 + k * 18 + ((x1 - x0) % 18) / 2, y0, 4, fill=NOIR)
    _logo(cv, x0 + 40, y0 + 46, 21, hat=festive)
    cv.text((x0 + 72, y0 + 37), "SYKE INC. PAYROLL", "display", 26, fill=INK, anchor="lm")
    who = f"{name}  ·  {title}  ·  No. {employee_no:010d}"
    cv.text((x0 + 73, y0 + 63), who, "medium", _fit(cv, who, "medium", 14, 520), fill=MUTED, anchor="lm")
    cv.text((x1 - 30, y0 + 37), "PAYSLIP", "display", 30, fill=AMBER, anchor="rm")
    cv.text((x1 - 30, y0 + 63), date, "medium", 13, fill=MUTED, anchor="rm")
    cells = [("BASE PAY", f"{base:,}")]
    if streak > 1:
        cells.append((f"LOYALTY (DAY {streak})", f"+{streak_pay:,}"))
    cells.append(("TITLE", f"×{title_mult:g}"))
    if bonus_mult > 1:
        cells.append(("SURPRISE BONUS", f"×{bonus_mult:g}"))
    cells.append(("MORALE", "0"))
    ey0, ey1 = y0 + 86, y0 + 146
    cv.rect((x0 + 24, ey0, x1 - 24, ey1), fill=IVORY_DEEP)
    cell_w = (x1 - x0 - 48) / len(cells)
    for i, (label, value) in enumerate(cells):
        cx = x0 + 24 + i * cell_w
        if i:
            cv.line([(cx, ey0 + 12), (cx, ey1 - 12)], fill=RULE + (255,), width=1)
        cv.text((cx + 18, ey0 + 19), label, "display_bold", 13, fill=MUTED, anchor="lm")
        cv.text((cx + 18, ey0 + 42), value, "display", _fit(cv, value, "display", 26, cell_w - 30), fill=INK,
                anchor="lm")
    ny0, ny1 = ey1 + 20, y1 - 18
    cv.rect((x0 + 24, ny0, x1 - 24, ny1), fill=ESPRESSO)
    cv.rect((x0 + 24, ny0, x1 - 24, ny0 + 2), fill=HOOD)
    my = (ny0 + ny1) / 2 + 1
    cv.text((x0 + 46, my), "NET PAY", "display_bold", 15, fill=HOOD_LIGHT, anchor="lm")
    neon_text(cv, (x0 + 130, my), amount, SIGNAL, 36, kind="display", anchor="lm", glow=5, core=(214, 255, 242))
    aw = cv.text_width(amount, "display", 36)
    icons.paste(cv, "cash", x0 + 142 + aw + 12, my, 20, HOOD_LIGHT)
    cv.text((x0 + 142 + aw + 28, my + 1), "SYKEBUCKS", "display_bold", 13, fill=HOOD_LIGHT, anchor="lm")
    _signature(cv, x1 - 230, my - 3, 120, colour=HOOD_LIGHT)
    cv.text((x1 - 46, my + 13), "SYKE, CEO", "display_bold", 11, fill=HOOD_LIGHT, anchor="rm")
    if festive:
        _snow_cap(cv, x0 + 4, x1 - 4, y0 - 3, 8)
    return cv.png()


# ── the company memo ───────────────────────────────────────────────────────

STAMPS = {  # kind: (stamp text, colour)
    "bonus": ("APPROVED", GREEN),
    "pizza": ("FREE FOOD", (204, 96, 16)),
    "fun": ("MANDATORY", RED),
    "audit": ("UNDER AUDIT", RED),
    "restructure": ("RESTRUCTURED", WHITE),
    "market": ("MARKET UPDATE", (30, 100, 170)),
    "ipo": ("IPO", GREEN),
    "crash": ("CRASH", RED),
    "quiz": ("ALL HANDS", (40, 70, 160)),
    "eotm": ("EMPLOYEE OF THE MONTH", AMBER),
}
TIMESTAMP = re.compile(r"<t:(\d+)(?::[a-zA-Z])?>")

# Each kind of memo comes on its own paper: (paper, ink, muted, accent, the label at the top right)
MEMO_PAPER = {
    "memo": (IVORY, INK, MUTED, AMBER, "INTERNAL MEMO"),
    "bonus": ((234, 243, 230), (24, 44, 30), (88, 112, 92), GREEN, "BONUS NOTICE"),
    "pizza": ((255, 250, 240), INK, MUTED, (196, 40, 36), "PIZZA PARTY"),
    "fun": ((252, 246, 236), INK, MUTED, (196, 50, 110), "MANDATORY FUN"),
    "audit": ((234, 236, 238), (30, 32, 38), (100, 104, 112), RED, "NOTICE OF AUDIT"),
    "restructure": ((30, 62, 104), (238, 244, 255), (164, 192, 228), WHITE, "RESTRUCTURING PLAN"),
    "market": ((240, 237, 230), (28, 26, 24), (104, 100, 92), (30, 100, 170), "THE SYKEX DAILY"),
    "ipo": ((240, 237, 230), (28, 26, 24), (104, 100, 92), GREEN, "THE SYKEX DAILY"),
    "crash": ((240, 237, 230), (28, 26, 24), (104, 100, 92), RED, "THE SYKEX DAILY"),
    "quiz": ((252, 252, 246), (30, 34, 60), (110, 114, 136), (40, 70, 160), "POP QUIZ"),
    "eotm": (IVORY, INK, MUTED, AMBER, "EMPLOYEE OF THE MONTH"),
}


def plain(text: str, when: datetime | None = None) -> str:
    """Discord markdown to plain words: no bold markers, readable times, no raw mentions."""
    tz = when.tzinfo if when is not None else None

    def clock(m: re.Match) -> str:
        return datetime.fromtimestamp(int(m.group(1)), tz).strftime("%H:%M")

    text = TIMESTAMP.sub(clock, text)
    text = re.sub(r"<@&\d+>", "the role", text)
    text = re.sub(r"<@!?\d+>", "a colleague", text)
    text = re.sub(r"<#\d+>", "the channel", text)
    text = re.sub(r"<a?:(\w+):\d+>", "", text)
    return text.replace("**", "").replace("__", "").replace("`", "")


def _pizza(cv: Canvas, cx: float, cy: float, r: float) -> None:
    cv.circle(cx, cy, r, fill=(214, 150, 70))
    cv.circle(cx, cy, r * .86, fill=(222, 70, 40))
    cv.circle(cx, cy, r * .8, fill=(250, 214, 120))
    rng = random.Random(7)
    for _ in range(9):
        a, d = rng.uniform(0, math.tau), rng.uniform(.15, .62) * r
        cv.circle(cx + math.cos(a) * d, cy + math.sin(a) * d, r * .12, fill=(176, 40, 32))
    for k in range(6):
        a = math.radians(k * 60 + 15)
        cv.line([(cx, cy), (cx + math.cos(a) * r * .86, cy + math.sin(a) * r * .86)], fill=(214, 150, 70, 255),
                width=max(1.2, r * .04))
    cv.pieslice((cx - r * 1.02, cy - r * 1.02, cx + r * 1.02, cy + r * 1.02), 285, 345, fill=(255, 250, 240))


def _memo_paper(cv: Canvas, kind: str, box, z: float) -> None:
    """Paint one kind of memo's paper and its decorations inside `box`; z scales them (1 full, ~.7 compact)."""
    x0, y0, x1, y1 = box
    paper, ink, muted, accent, _ = MEMO_PAPER.get(kind, MEMO_PAPER["memo"])
    cv.rect(box, fill=paper)
    if kind == "bonus":
        _guilloche(cv, (x0, y0 + 10, x1, y1), GREEN, alpha=30, rows=int(10 * z) + 4)
        cv.rect((x0, y0, x1, y0 + 9 * z), fill=GREEN)
    elif kind == "pizza":
        sq = 13 * z
        for row, y in enumerate((y0, y1 - sq * 2)):
            for r in range(2):
                for i in range(int((x1 - x0) / sq) + 1):
                    if (i + r) % 2 == 0:
                        cv.rect((x0 + i * sq, y + r * sq, min(x1, x0 + (i + 1) * sq), y + (r + 1) * sq),
                                fill=(200, 40, 36))
    elif kind == "fun":
        rng = random.Random(11)

        def confetti(layer):
            for _ in range(int(70 * z)):
                x, y = rng.uniform(x0, x1), rng.uniform(y0, y1)
                if x0 + 40 * z < x < x1 - 40 * z and y0 + 100 * z < y < y1 - 30 * z:
                    continue                                     # keep the text clear
                colour = rng.choice([(236, 64, 122), (255, 196, 40), (60, 180, 230), (120, 200, 90), (150, 90, 230)])
                w, h = rng.uniform(4, 9) * z, rng.uniform(2, 4) * z
                a = rng.uniform(0, math.pi)
                pts = [(x + math.cos(a) * dx - math.sin(a) * dy, y + math.sin(a) * dx + math.cos(a) * dy)
                       for dx, dy in ((-w, -h), (w, -h), (w, h), (-w, h))]
                layer.polygon(pts, fill=colour + (230,))
        _veil(cv, confetti)
        flags = int((x1 - x0) / (34 * z))
        pts = [(x0 + (x1 - x0) * t / flags, y0 + 6 * z + math.sin(math.pi * t / flags) * 10 * z) for t in range(flags + 1)]
        cv.line(pts, fill=(120, 100, 80, 255), width=1.4)
        for i in range(flags):
            (ax, ay), (bx, by) = pts[i], pts[i + 1]
            colour = [(236, 64, 122), (255, 196, 40), (60, 180, 230), (120, 200, 90)][i % 4]
            cv.polygon([(ax + 3 * z, ay), (bx - 3 * z, by), ((ax + bx) / 2, (ay + by) / 2 + 18 * z)], fill=colour)
    elif kind == "audit":
        cv.rect((x0, y0, x1, y0 + 30 * z), fill=RED)
        cv.text((x0 + 20 * z, y0 + 15 * z), "OFFICIAL NOTICE · FORM 27-B/6", "display", 15 * z, fill=WHITE, anchor="lm")
        cv.text((x1 - 20 * z, y0 + 15 * z), "CASE NO. " + str(random.Random(int(x1)).randint(1000, 9999)), "display",
                15 * z, fill=WHITE, anchor="rm")
        cv.rect((x0 + 10 * z, y0 + 38 * z, x1 - 10 * z, y1 - 10 * z), outline=RED + (255,), width=1.2)
    elif kind == "restructure":
        def grid(layer):
            step = 22 * z
            x = x0
            while x < x1:
                layer.line([(x, y0), (x, y1)], fill=(255, 255, 255, 34 if round((x - x0) / step) % 4 else 60), width=1)
                x += step
            y = y0
            while y < y1:
                layer.line([(x0, y), (x1, y)], fill=(255, 255, 255, 34 if round((y - y0) / step) % 4 else 60), width=1)
                y += step
        _veil(cv, grid)
    elif kind in ("market", "ipo", "crash"):
        cv.rect((x0, y1 - 26 * z, x1, y1), fill=(28, 26, 24))
        moves = [("SYKE", 12.4), ("LOL", -3.1), ("VOX", .8), ("CHIP", 5.5), ("NITE", -1.9), ("DRMA", 9.9)]
        tape = cv.sub((x0, y1 - 26 * z, x1, y1))
        x = x0 + 12 * z
        while x < x1:
            for ticker, move in moves:
                move = -abs(move) if kind == "crash" else abs(move) if kind == "ipo" else move
                tape.text((x, y1 - 13 * z), ticker, "display_bold", 14 * z, fill=(230, 226, 214), anchor="lm")
                x += tape.text_width(ticker, "display_bold", 14 * z) + 6 * z
                change = f"{'+' if move >= 0 else '−'}{abs(move):.1f}%"
                tape.text((x, y1 - 13 * z), change, "display_bold", 14 * z,
                          fill=(110, 210, 140) if move >= 0 else (240, 110, 100), anchor="lm")
                x += tape.text_width(change, "display_bold", 14 * z) + 22 * z
        cv.over(tape)
        cv.rect((x0, y0, x1, y0 + 4 * z), fill=(28, 26, 24))
        cv.rect((x0, y0 + 7 * z, x1, y0 + 8.5 * z), fill=(28, 26, 24))
    elif kind == "quiz":
        def ruled(layer):
            y = y0 + 40 * z
            while y < y1:
                layer.line([(x0, y), (x1, y)], fill=(120, 160, 220, 110), width=1)
                y += 26 * z
            layer.line([(x0 + 30 * z, y0), (x0 + 30 * z, y1)], fill=(220, 70, 70, 150), width=1.4)
        _veil(cv, ruled)
    elif kind == "eotm":
        cv.rect((x0 + 8 * z, y0 + 8 * z, x1 - 8 * z, y1 - 8 * z), outline=AMBER + (255,), width=2.5 * z)
        cv.rect((x0 + 14 * z, y0 + 14 * z, x1 - 14 * z, y1 - 14 * z), outline=AMBER + (255,), width=1)
    else:
        cv.rect((x0, y0, x1, y0 + 9 * z), fill=AMBER)


def _memo_art(cv: Canvas, kind: str, cx: float, cy: float, z: float) -> None:
    """The picture in a memo's corner: a pizza, a magnifier, an org chart, a chart line…"""
    if kind == "pizza":
        _pizza(cv, cx, cy, 58 * z)
    elif kind == "audit":
        cv.circle(cx - 8 * z, cy - 8 * z, 30 * z, outline=(60, 64, 72), width=7 * z)
        cv.circle(cx - 8 * z, cy - 8 * z, 26 * z, fill=(200, 220, 236))
        cv.line([(cx + 14 * z, cy + 14 * z), (cx + 42 * z, cy + 42 * z)], fill=(60, 64, 72, 255), width=11 * z)
    elif kind == "restructure":
        c = (238, 244, 255)
        boxes = [(cx, cy - 40 * z), (cx - 48 * z, cy + 10 * z), (cx + 48 * z, cy + 10 * z), (cx - 48 * z, cy + 52 * z),
                 (cx + 48 * z, cy + 52 * z)]
        cv.line([boxes[0], (cx, cy - 15 * z), (cx - 48 * z, cy - 15 * z), boxes[1]], fill=c + (255,), width=1.6)
        cv.line([(cx, cy - 15 * z), (cx + 48 * z, cy - 15 * z), boxes[2]], fill=c + (255,), width=1.6)
        cv.line([boxes[1], boxes[3]], fill=c + (255,), width=1.6)
        cv.line([boxes[2], boxes[4]], fill=c + (255,), width=1.6)
        for i, (bx, by) in enumerate(boxes):
            cv.rect((bx - 22 * z, by - 10 * z, bx + 22 * z, by + 10 * z), fill=(30, 62, 104), outline=c, width=1.6)
        bx, by = boxes[4]
        cv.line([(bx - 26 * z, by - 14 * z), (bx + 26 * z, by + 14 * z)], fill=(255, 120, 110, 255), width=3 * z)
        cv.line([(bx - 26 * z, by + 14 * z), (bx + 26 * z, by - 14 * z)], fill=(255, 120, 110, 255), width=3 * z)
    elif kind in ("market", "ipo", "crash"):
        up = kind != "crash"
        colour = GREEN if up else RED
        pts = [(cx - 60 * z + i * 15 * z, cy + (20 - i * 6 if up else -20 + i * 6) * z + (6 if i % 2 else -4) * z)
               for i in range(9)]
        cv.line([(cx - 64 * z, cy + 42 * z), (cx + 66 * z, cy + 42 * z)], fill=(120, 116, 108, 255), width=1.2)
        cv.line(pts, fill=colour + (255,), width=4 * z)
        tip = pts[-1]
        d = 1 if up else -1
        cv.polygon([(tip[0] + 10 * z, tip[1] - 8 * z * d), (tip[0] - 8 * z, tip[1] - 6 * z * d),
                    (tip[0] + 4 * z, tip[1] + 10 * z * d)], fill=colour)
    elif kind == "quiz":
        cv.circle(cx, cy, 34 * z, outline=(220, 60, 60), width=3 * z)
        cv.text((cx, cy - 2 * z), "?", "didone", 46 * z, fill=(220, 60, 60))
    elif kind == "bonus":
        icons.paste(cv, "cash", cx, cy, 92 * z, GREEN + (200,))
    elif kind == "fun":
        for i, (dx, colour) in enumerate(((-24, (236, 64, 122)), (6, (255, 196, 40)), (34, (60, 180, 230)))):
            bx, by = cx + dx * z, cy - (10 if i == 1 else 0) * z
            cv.line([(bx, by + 26 * z), (bx + 4 * z, by + 64 * z)], fill=(120, 110, 100, 255), width=1.2)
            cv.ellipse((bx - 17 * z, by - 22 * z, bx + 17 * z, by + 24 * z), fill=colour)
            cv.ellipse((bx - 9 * z, by - 14 * z, bx - 3 * z, by - 4 * z), fill=(255, 255, 255, 160))
    elif kind == "eotm":
        for i in range(3):
            star(cv, cx - 30 * z + i * 30 * z, cy - (8 if i == 1 else 0) * z, 13 * z, GOLD)


def memo_card(*, title: str, kind: str, text: str, when: datetime, compact: bool = False,
              festive: bool = False) -> bytes:
    paper, ink, muted, accent, label = MEMO_PAPER.get(kind, MEMO_PAPER["memo"])
    body = plain(text, when)
    measure = Canvas(10, 10, 1)
    stamp, stamp_colour = STAMPS.get(kind, ("MEMO", AMBER))
    if not compact:
        W = 1000
        size = 21
        width = W - 360
        lines = _wrap(measure, body, "medium", size, width)
        while len(lines) > 9 and size > 15:
            size -= 1
            lines = _wrap(measure, body, "medium", size, width)
        lines = lines[:11]
        H = int(max(560, 340 + len(lines) * size * 1.5 + 160))
        cv = Canvas(W, H)
        desk(cv, seed=2)
        if festive:
            _snow(cv, seed=8)
        x0, y0, x1, y1 = 120, 30, W - 120, H - 24
        shadow(cv, (x0, y0, x1, y1), 4, blur=18, offset=(6, 14), alpha=200)
        _memo_paper(cv, kind, (x0, y0, x1, y1), 1.0)
        top = y0 + (34 if kind == "audit" else 22 if kind in ("pizza", "fun") else 6)
        _logo(cv, x0 + 58, top + 60, 26, hat=festive)
        cv.text((x0 + 96, top + 50), "SYKE INC.", "display", 32, fill=ink, anchor="lm")
        cv.text((x0 + 97, top + 78), "Office of the Chief Executive", "medium", 14, fill=muted, anchor="lm")
        head_kind = "didone" if kind in ("market", "ipo", "crash") else "italic" if kind == "quiz" else "display"
        cv.text((x1 - 40, top + 56), label, head_kind, _fit(cv, label, head_kind, 30, 330), fill=accent, anchor="rm")
        fields = [("TO", "All employees"), ("FROM", "SYKE, CEO"),
                  ("DATE", when.strftime("%d %B %Y, %H:%M").lstrip("0")), ("RE", title)]
        fy = top + 122
        art_space = 0 if kind == "memo" else 200
        for name, value in fields:
            cv.text((x0 + 44, fy), f"{name}:", "display_bold", 18, fill=muted, anchor="lm")
            cv.text((x0 + 120, fy), value, "bold" if name == "RE" else "medium",
                    _fit(cv, value, "bold", 18, x1 - x0 - 170 - art_space), fill=ink, anchor="lm")
            fy += 30
        _memo_art(cv, kind, x1 - 120, top + 168, 1.0)
        cv.line([(x0 + 44, fy - 6), (x1 - 44, fy - 6)], fill=ink + (255,), width=2)
        by = fy + 26
        for line in lines:
            cv.text((x0 + 48, by), line, "medium", size, fill=ink, anchor="lm")
            by += size * 1.5
        foot = y1 - (34 if kind in ("pizza", "market", "ipo", "crash") else 8)
        _signature(cv, x0 + 50, foot - 62, 170, colour=ink if kind != "restructure" else (220, 232, 255))
        cv.text((x0 + 50, foot - 28), "SYKE, Chief Executive Officer", "display_bold", 15, fill=muted, anchor="lm")
        if kind == "quiz":
            cv.text((x0 + 290, foot - 44), "Score:  ____ / 1", "italic", 22, fill=(40, 70, 160), anchor="lm")
        _stamp(cv, x1 - 170, foot - 72, stamp, stamp_colour, size=26 if len(stamp) < 14 else 19)
        if kind == "pizza":                                      # a grease ring, for authenticity
            _veil(cv, lambda l: l.circle(x0 + 120, y1 - 120, 44, outline=(205, 170, 120, 110), width=6))
        if festive:
            _snow_cap(cv, x0 + 4, x1 - 4, y0 - 2, 10)
        return cv.png()

    W = 1000
    x0, x1 = 36, W - 36
    size = 20
    width = x1 - x0 - (230 if kind == "memo" else 310)
    lines = _wrap(measure, body, "medium", size, width)
    while len(lines) > 5 and size > 14:
        size -= 1
        lines = _wrap(measure, body, "medium", size, width)
    if len(lines) > 7:                               # a banner stays a banner: the rest is in the message
        lines = lines[:7]
        lines[-1] = lines[-1].rstrip(".,;: ") + "…"
    lead = size * 1.45
    pad_top = 26 if kind == "audit" else 16 if kind in ("pizza", "fun") else 4
    pad_bottom = 22 if kind in ("pizza", "market", "ipo", "crash") else 0
    H = int(max(250, 156 + pad_top + pad_bottom + len(lines) * lead + 46))
    cv = Canvas(W, H)
    desk(cv, seed=2)
    if festive:
        _snow(cv, seed=8)
    y0, y1 = 16, H - 14
    shadow(cv, (x0, y0, x1, y1), 4, blur=12, offset=(4, 10), alpha=200)
    _memo_paper(cv, kind, (x0, y0, x1, y1), .7)
    top = y0 + pad_top
    _logo(cv, x0 + 40, top + 44, 21, hat=festive)
    cv.text((x0 + 72, top + 36), "SYKE INC.", "display", 25, fill=ink, anchor="lm")
    cv.text((x0 + 73, top + 60), "Office of the Chief Executive", "medium", 12, fill=muted, anchor="lm")
    head_kind = "didone" if kind in ("market", "ipo", "crash") else "italic" if kind == "quiz" else "display"
    cv.text((x1 - 32, top + 36), label, head_kind, _fit(cv, label, head_kind, 24, 300), fill=accent, anchor="rm")
    cv.text((x1 - 32, top + 60), when.strftime("%d %B %Y, %H:%M").lstrip("0"), "medium", 12, fill=muted, anchor="rm")
    ry = top + 94
    cv.text((x0 + 40, ry), "RE:", "display_bold", 16, fill=muted, anchor="lm")
    cv.text((x0 + 76, ry), title, "bold", _fit(cv, title, "bold", 18, x1 - x0 - 300), fill=ink, anchor="lm")
    cv.line([(x0 + 40, ry + 20), (x1 - 40, ry + 20)], fill=ink + (255,), width=1.6)
    by = ry + 20 + 14 + lead / 2
    for line in lines:
        cv.text((x0 + 42, by), line, "medium", size, fill=ink, anchor="lm")
        by += lead
    foot = y1 - pad_bottom
    cv.text((x0 + 42, foot - 20), "SYKE, Chief Executive Officer", "display_bold", 13, fill=muted, anchor="lm")
    if kind != "memo":
        _memo_art(cv, kind, x1 - 220, (ry + foot) / 2 + 12, .5)
    _stamp(cv, x1 - 112, foot - 34, stamp, stamp_colour, size=19 if len(stamp) < 14 else 14)
    if festive:
        _snow_cap(cv, x0 + 4, x1 - 4, y0 - 2, 8)
    return cv.png()
