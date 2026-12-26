"""SYKE Inc.'s moments, drawn: shift results, promotion certificates, Employee of the Month, performance reviews,
the SYKE 500, the org chart and the SYKEX board.

All in SYKE's colours, the same as the dashboard (`company_art`'s palette and fonts). Every renderer draws a full-size picture or, with
`compact=True`, a low banner about half as tall, and returns PNG bytes. Safe to run in a worker thread.
"""

from __future__ import annotations

import io
import math
import random
import re
from datetime import datetime

from PIL import Image, ImageDraw, ImageOps

from . import company_icons as icons
from .casino_art import Canvas, arc_text, font, gradient, shadow, star
from .company_art import (AMBER, BARK, DANGER, ESPRESSO, GLOW, GLOW_HOT, GOLD, GREEN, HOOD, HOOD_LIGHT, INK, IVORY,
                          MUTED, NOIR, RED, ROAST, RULE, SIGNAL, WHITE, _avatar, _fit, _guilloche, _logo, _mark,
                          _short, _signature, _snow, _snow_cap, _stamp, _veil, _wrap, desk)

UP = SIGNAL                         # gains, on the dark screens (the dashboard's --signal)
DOWN = DANGER                       # losses (--danger)
SCREEN_TEXT = GLOW_HOT              # --bone
SCREEN_MUTED = (165, 151, 198)      # --muted
FRAME = (74, 56, 116)               # panel outlines on the dark


# ── shared pieces ──────────────────────────────────────────────────────────

def _screen(cv: Canvas, title: str, right: str = "", z: float = 1.0, hat: bool = False) -> float:
    """A dark company screen, like the dashboard: plum with a faint grid and a header bar. Returns its height."""
    _dashboard(cv)

    def grid(layer):
        step = 28 * z
        x = 0.0
        while x < cv.w:
            layer.line([(x, 0), (x, cv.h)], fill=HOOD + (16,), width=1)
            x += step
        y = 0.0
        while y < cv.h:
            layer.line([(0, y), (cv.w, y)], fill=HOOD + (16,), width=1)
            y += step
    _veil(cv, grid)
    bar = 42 * z
    _veil(cv, lambda layer: layer.rect((0, 0, cv.w, bar), fill=NOIR + (200,)))
    cv.rect((0, bar - 1.5, cv.w, bar), fill=HOOD)
    _logo(cv, 24 * z, bar / 2, 13 * z, hat=hat)
    cv.text((46 * z, bar / 2 + 1), "SYKE INC.", "display", 20 * z, fill=GLOW_HOT, anchor="lm")
    x = 46 * z + cv.text_width("SYKE INC.", "display", 20 * z) + 12 * z
    cv.circle(x, bar / 2, 2.4 * z, fill=HOOD)
    cv.text((x + 10 * z, bar / 2 + 1), title, "display_bold", 18 * z, fill=HOOD_LIGHT, anchor="lm")
    if right:
        cv.text((cv.w - 20 * z, bar / 2 + 1), right, "display_bold", 15 * z, fill=SCREEN_MUTED, anchor="rm")
    return bar


def _dashboard(cv: Canvas) -> None:
    """The dashboard's background: deep plum with SYKE violet glowing in from the top left."""
    cv.img.alpha_composite(gradient(*cv.img.size, NOIR, NOIR))
    glow = cv.layer()
    glow.ellipse((-cv.w * .35, -cv.h * .9, cv.w * .55, cv.h * .7), fill=HOOD + (78,))
    cv.blur_over(glow, min(cv.w, cv.h) * .22)


def _check(cv: Canvas, cx: float, cy: float, s: float, colour, width: float | None = None) -> None:
    cv.line([(cx - s * .45, cy + s * .02), (cx - s * .12, cy + s * .34), (cx + s * .5, cy - s * .36)],
            fill=colour + (255,), width=width or s * .2)


def _cross(cv: Canvas, cx: float, cy: float, s: float, colour, width: float | None = None) -> None:
    w = width or s * .2
    cv.line([(cx - s * .38, cy - s * .38), (cx + s * .38, cy + s * .38)], fill=colour + (255,), width=w)
    cv.line([(cx - s * .38, cy + s * .38), (cx + s * .38, cy - s * .38)], fill=colour + (255,), width=w)


def _badge(cv: Canvas, cx: float, cy: float, r: float, good: bool) -> None:
    cv.circle(cx, cy, r + 2, fill=NOIR)
    cv.circle(cx, cy, r, fill=(22, 168, 128) if good else (224, 72, 104))
    (_check if good else _cross)(cv, cx, cy + (r * .04 if good else 0), r * 1.1, WHITE, r * .26)


def _pill(cv: Canvas, x: float, cy: float, text: str, fill, colour, size: float, anchor: str = "l") -> float:
    w = cv.text_width(text, "display_bold", size) + size * 1.2
    h = size * 1.7
    x0 = x if anchor == "l" else x - w if anchor == "r" else x - w / 2
    cv.rrect((x0, cy - h / 2, x0 + w, cy + h / 2), h / 2, fill=fill)
    cv.text((x0 + w / 2, cy + size * .05), text, "display_bold", size, fill=colour)
    return w


def _results_panel(cv: Canvas, x0: float, y0: float, y1: float, big: str, big_colour, label: str, lines: list[str],
                   pay: int, xp: int, verdict: str, z: float) -> None:
    """The right-hand column of a shift result: the headline figure, details, the pay and the verdict."""
    x1 = cv.w - 22 * z
    _veil(cv, lambda layer: layer.rrect((x0, y0, x1, y1), 16 * z, fill=NOIR + (150,)))
    cv.rrect((x0, y0, x1, y1), 16 * z, outline=FRAME, width=1.2)
    px = x0 + 20 * z
    width = x1 - px - 18 * z
    y = y0 + 22 * z
    cv.text((px, y), label, "display_bold", 14 * z, fill=SCREEN_MUTED, anchor="lm")
    y += 30 * z
    size = _fit(cv, big, "display", 50 * z, width)
    cv.text((px, y), big, "display", size, fill=big_colour, anchor="lm")
    y += 34 * z
    for line in lines:
        cv.text((px, y), line, "display_bold", 15 * z, fill=SCREEN_TEXT, anchor="lm")
        y += 21 * z
    y += 8 * z
    cv.line([(px, y), (x1 - 18 * z, y)], fill=HOOD + (110,), width=1)
    y += 22 * z
    icons.paste(cv, "cash", px + 12 * z, y, 24 * z, SIGNAL if pay else SCREEN_MUTED)
    amount = f"+{pay:,}" if pay else "0"
    cv.text((px + 32 * z, y + 1), amount, "display", 28 * z, fill=SIGNAL if pay else SCREEN_TEXT, anchor="lm")
    if xp:
        cv.text((x1 - 18 * z, y + 2), f"+{xp} POINT{'S' if xp != 1 else ''}", "display_bold", 15 * z,
                fill=HOOD_LIGHT, anchor="rm")
    y += 26 * z
    for line in _wrap(cv, verdict, "medium", 13 * z, width)[:3 if z > 1 else 2]:
        cv.text((px, y), line, "medium", 13 * z, fill=SCREEN_TEXT, anchor="lm")
        y += 18 * z


def _foil(cv: Canvas, xy, text: str, kind: str, size: float, anchor: str = "mm", top=(176, 150, 255),
          bottom=(88, 44, 196)) -> None:
    """Text in violet foil: a vertical gradient through the letters, with a thin dark edge under them."""
    f = font(kind, int(size * cv.S))
    x, y = cv.p(*xy)
    box = cv.d.textbbox((x, y), text, font=f, anchor=anchor)
    w, h = box[2] - box[0] + 4, box[3] - box[1] + 4
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).text((x - box[0] + 2, y - box[1] + 2), text, font=f, fill=255, anchor=anchor)
    edge = Image.new("RGBA", (w, h), (36, 16, 84, 0))
    edge.putalpha(mask.point(lambda v: v * 150 // 255))
    cv.img.alpha_composite(edge, (box[0] - 2, box[1] - 2 + max(1, int(cv.S))))
    fill = gradient(w, h, top, bottom).convert("RGBA")
    fill.putalpha(mask)
    cv.img.alpha_composite(fill, (box[0] - 2, box[1] - 2))
    cv.d = ImageDraw.Draw(cv.img)


def _medallion(cv: Canvas, cx: float, cy: float, r: float, text: str = "SYKE INC. · SEAL OF APPROVAL · ",
               hat: bool = False) -> None:
    """A violet seal with ribbons, SYKE in the middle."""
    for side in (-1, 1):
        a = cv.layer()
        pts = [(cx + side * r * .18, cy + r * .2), (cx + side * r * .72, cy + r * .3),
               (cx + side * r * .95, cy + r * 1.75), (cx + side * r * .7, cy + r * 1.52),
               (cx + side * r * .48, cy + r * 1.82)]
        a.polygon(pts, fill=ESPRESSO + (255,))
        a.line([(cx + side * r * .45, cy + r * .3), (cx + side * r * .68, cy + r * 1.6)], fill=HOOD + (255,),
               width=r * .08)
        cv.over(a)
    shadow(cv, (cx - r, cy - r, cx + r, cy + r), r, blur=r * .15, offset=(0, r * .06), alpha=120)
    for k in range(30):
        ang = math.tau * k / 30
        cv.circle(cx + math.cos(ang) * r * .93, cy + math.sin(ang) * r * .93, r * .12, fill=AMBER)
    cv.circle(cx, cy, r * .96, fill=AMBER)
    disc = gradient(int(r * 1.8 * cv.S), int(r * 1.8 * cv.S), HOOD_LIGHT, HOOD).convert("RGBA")
    m = Image.new("L", disc.size, 0)
    ImageDraw.Draw(m).ellipse((0, 0, disc.size[0] - 1, disc.size[1] - 1), fill=255)
    disc.putalpha(m)
    cv.img.alpha_composite(disc, (int((cx - r * .9) * cv.S), int((cy - r * .9) * cv.S)))
    cv.d = ImageDraw.Draw(cv.img)
    cv.circle(cx, cy, r * .86, outline=(70, 36, 156), width=max(1.0, r * .025))
    cv.circle(cx, cy, r * .56, outline=(70, 36, 156), width=max(1.0, r * .025))
    arc_text(cv, text, cx, cy, r * .71, r * .14, (48, 22, 112), kind="display", spread=1.0)
    _logo(cv, cx, cy, r * .46, ring=(70, 36, 156), hat=hat)


def _dt(when: datetime) -> str:
    return when.strftime("%d %B %Y").lstrip("0")


def _png(cv: Canvas) -> bytes:
    return cv.png()


# ── shift results ──────────────────────────────────────────────────────────

INGREDIENT_COLOURS = {
    "espresso": (64, 38, 22), "steamed milk": (246, 240, 228), "oat milk": (226, 206, 168),
    "caramel": (204, 128, 36), "vanilla": (244, 222, 150), "cinnamon": (156, 82, 40),
    "ice": (206, 232, 246), "chocolate": (94, 52, 30),
}


def _trading(cv: Canvas, top: float, detail: dict, z: float) -> tuple[str, tuple, list[str]]:
    from .shifts import best_trade
    prices = list(detail.get("prices") or [100, 100])
    buy, sell = detail.get("buy"), detail.get("sell")
    if buy is not None and sell is None:
        sell = len(prices) - 1
    n = len(prices)
    x0, y0, x1, y1 = 28 * z, top + 30 * z, cv.w - 336 * z, cv.h - 30 * z
    lo, hi = min(prices), max(prices)
    pad = max(1.0, (hi - lo) * .15)
    lo, hi = lo - pad, hi + pad

    def X(i):
        return x0 + (x1 - x0) * i / max(1, n - 1)

    def Y(p):
        return y1 - (p - lo) / (hi - lo) * (y1 - y0)

    for k in range(5):
        price = lo + (hi - lo) * k / 4
        y = Y(price)
        _veil(cv, lambda layer, y=y: layer.line([(x0, y), (x1, y)], fill=HOOD + (40,), width=1))
        cv.text((x1 + 8 * z, y), f"{price:.0f}", "display_bold", 12 * z, fill=SCREEN_MUTED, anchor="lm")
    bi, si, best = best_trade(prices)
    if best > 0:
        _veil(cv, lambda layer: layer.rect((X(bi), y0, X(si), y1), fill=HOOD + (36,)))
        cv.text(((X(bi) + X(si)) / 2, y0 - 12 * z), f"BEST TRADE {best:+.1%}", "display_bold", 13 * z,
                fill=HOOD_LIGHT)
    pts = [(X(i), Y(p)) for i, p in enumerate(prices)]
    _veil(cv, lambda layer: layer.polygon(pts + [(x1, y1), (x0, y1)], fill=HOOD + (44,)))
    cv.line(pts, fill=GLOW + (255,), width=3 * z)
    for p in pts:
        cv.circle(*p, 2.6 * z, fill=GLOW_HOT)

    def marker(i, label, colour, above):
        x, y = pts[i]
        cv.circle(x, y, 10 * z, fill=IVORY)
        cv.circle(x, y, 7.5 * z, fill=colour)
        ly = y - 24 * z if above else y + 24 * z
        ly = min(max(ly, y0 + 4 * z), y1 - 4 * z)
        _pill(cv, x, ly, f"{label} {prices[i]}", colour, NOIR, 13 * z, anchor="c")

    if buy is not None:
        if sell is not None and sell != buy:
            _veil(cv, lambda layer: layer.line([pts[buy], pts[sell]], fill=IVORY + (120,), width=1.5))
        marker(buy, "BUY", UP, above=False)
        if sell is not None:
            marker(sell, "SELL", DOWN, above=True)
        gain = (prices[sell] - prices[buy]) / prices[buy]
        colour = UP if gain > 0 else DOWN if gain < 0 else SCREEN_TEXT
        return f"{gain:+.1%}", colour, [f"BOUGHT {prices[buy]} · SOLD {prices[sell]}", f"BEST ON OFFER {best:+.1%}"]
    return "NO TRADE", SCREEN_TEXT, ["YOU NEVER BOUGHT", f"BEST ON OFFER {best:+.1%}"]


def _glass(cv: Canvas, cx: float, base: float, w: float, h: float, layers: list[str], wrong: int | None,
           planned: int, z: float) -> None:
    """A tall glass, filled from the bottom with what was actually poured."""
    x0, x1, top = cx - w / 2, cx + w / 2, base - h
    inner = (x0 + 6 * z, top + 8 * z, x1 - 6 * z, base - 8 * z)
    cv.ellipse((cx - w * .62, base - 6 * z, cx + w * .62, base + 8 * z), fill=(0, 0, 0, 255))   # its shadow
    _veil(cv, lambda layer: layer.rrect((x0, top, x1, base), 12 * z, fill=(255, 255, 255, 40)))
    cv.circle(x1 + 14 * z, (top + base) / 2, 26 * z, outline=(230, 236, 240), width=7 * z)
    ix0, iy0, ix1, iy1 = inner
    step = (iy1 - iy0) * .94 / max(1, planned)
    y = iy1
    rng = random.Random(len(layers))
    iced = "ice" in layers
    for i, name in enumerate(layers):
        colour = INGREDIENT_COLOURS.get(name, (180, 170, 150))
        ly0 = y - step
        if name == "ice":
            cv.rect((ix0, ly0, ix1, y), fill=(196, 222, 236))
        elif name == "cinnamon":
            cv.rect((ix0, ly0, ix1, y), fill=(214, 176, 132))
            for _ in range(int(40 * z)):
                px, py = rng.uniform(ix0, ix1), rng.uniform(ly0, y)
                cv.circle(px, py, rng.uniform(.8, 1.8) * z, fill=colour)
        elif name == "caramel":
            cv.rect((ix0, ly0, ix1, y), fill=(232, 196, 140))
            wave = [(ix0 + (ix1 - ix0) * t / 12, ly0 + step * .35 + math.sin(t * 1.3) * step * .18) for t in range(13)]
            cv.polygon([(ix0, y), (ix0, ly0 + step * .5)] + wave + [(ix1, y)], fill=colour)
        else:
            cv.rect((ix0, ly0, ix1, y), fill=colour)
        if i == wrong:
            cv.rect((ix0 - 2 * z, ly0, ix1 + 2 * z, y), outline=DOWN + (255,), width=3 * z)
            _badge(cv, ix0 - 22 * z, (ly0 + y) / 2, 11 * z, False)
        y = ly0
    if iced and layers:
        for k in range(6):
            bx = ix0 + 6 * z + (k % 3) * (ix1 - ix0 - 30 * z) / 2
            by = iy1 - 18 * z - (k // 3) * 30 * z - rng.uniform(0, 30) * z
            if by > y:
                _veil(cv, lambda layer, bx=bx, by=by: layer.rrect((bx, by, bx + 20 * z, by + 20 * z), 4 * z,
                                                                  fill=(255, 255, 255, 120),
                                                                  outline=(255, 255, 255, 200), width=1.2))
    if layers and not iced:
        for k in range(3):
            sx = cx - 18 * z + k * 18 * z
            steam = [(sx + math.sin(t * .9 + k) * 5 * z, top - 6 * z - t * 7 * z) for t in range(7)]
            _veil(cv, lambda layer, s=steam: layer.line(s, fill=(255, 255, 255, 120), width=3 * z))
    _veil(cv, lambda layer: layer.rrect((x0 + 10 * z, top + 14 * z, x0 + 18 * z, base - 20 * z), 4 * z,
                                        fill=(255, 255, 255, 90)))
    cv.rrect((x0, top, x1, base), 12 * z, outline=(236, 242, 246), width=3 * z)


def _barista(cv: Canvas, top: float, detail: dict, z: float) -> tuple[str, tuple, list[str], int]:
    order = list(detail.get("order") or [])
    picks = list(detail.get("picks") or [])
    who, drink = detail.get("who", "A colleague"), detail.get("drink", "Coffee")
    W, H = cv.w, cv.h
    counter = H - 46 * z
    # the break room: tiles and a counter
    tiles = cv.sub((0, top, W - 300 * z, counter))
    tiles.rect((0, top, W, counter), fill=(232, 224, 206))
    tw, th = 40 * z, 20 * z
    row = 0
    y = top
    while y < counter:
        x = -tw / 2 if row % 2 else 0
        while x < W:
            tiles.rect((x + 1, y + 1, x + tw - 1, y + th - 1), fill=(240, 233, 218))
            x += tw
        y += th
        row += 1
    cv.over(tiles)
    cv.img.alpha_composite(gradient(int((W - 300 * z) * cv.S), int((H - counter) * cv.S), BARK, ROAST),
                           (0, int(counter * cv.S)))
    cv.rect((0, counter, W - 300 * z, counter + 4 * z), fill=HOOD)
    # the order ticket, hanging from its rail
    tx0, tx1 = 26 * z, 26 * z + 250 * z
    ty0, ty1 = top + 14 * z, counter - 16 * z
    cv.rect((10 * z, ty0 - 4 * z, tx1 + 30 * z, ty0 + 2 * z), fill=(160, 164, 172))
    shadow(cv, (tx0, ty0, tx1, ty1), 2, blur=6, offset=(2, 5), alpha=110)
    teeth = [(tx0, ty0), (tx1, ty0), (tx1, ty1)]
    k = 0
    x = tx1
    while x > tx0:
        teeth.append((x - 6 * z, ty1 - (5 * z if k % 2 == 0 else 0)))
        x -= 6 * z
        k += 1
    teeth.append((tx0, ty1))
    cv.polygon(teeth, fill=IVORY)
    px = tx0 + 14 * z
    y = ty0 + 18 * z
    cv.text((px, y), "ORDER", "display_bold", 13 * z, fill=MUTED, anchor="lm")
    cv.text((tx1 - 14 * z, y), f"FOR {who.upper()}", "display_bold", 13 * z, fill=MUTED, anchor="rm")
    y += 22 * z
    cv.text((px, y), drink, "display", _fit(cv, drink, "display", 22 * z, tx1 - tx0 - 28 * z), fill=INK, anchor="lm")
    y += 18 * z
    cv.line([(px, y), (tx1 - 14 * z, y)], fill=RULE + (255,), width=1.2)
    rows = max(len(order), 1)
    step = min(22 * z, (ty1 - 14 * z - y) / rows)
    y += step * .75
    wrong = None
    for i, want in enumerate(order):
        got = picks[i] if i < len(picks) else None
        ok = got == want
        if got is not None and not ok and wrong is None:
            wrong = i
        cv.text((px, y), f"{i + 1}. {want}", "medium", min(13 * z, step * .62), fill=INK, anchor="lm")
        mx = tx1 - 22 * z
        if got is None:
            cv.line([(mx - 6 * z, y), (mx + 6 * z, y)], fill=MUTED + (255,), width=2 * z)
        elif ok:
            _check(cv, mx, y, step * .7, GREEN)
        else:
            _cross(cv, mx, y, step * .62, RED)
            cv.text((mx - 14 * z, y), got, "medium", min(12 * z, step * .55), fill=RED, anchor="rm")
        y += step
    # the drink itself
    gx = (tx1 + W - 300 * z) / 2
    gh = counter - top - 46 * z
    _glass(cv, gx, counter + 2 * z, min(118 * z, gh * .62), gh, picks, wrong, len(order), z)
    right = 0
    for want, got in zip(order, picks):
        if want != got:
            break
        right += 1
    stars = 5 if order and right == len(order) else 3 if order and right / len(order) >= .5 else 2 if right else 1
    return f"{right}/{len(order)}", UP if right == len(order) else SCREEN_TEXT, \
        [f"{drink.upper()}", "CUSTOMER RATING"], stars


def _parcel(cv: Canvas, cx: float, base: float, s: float, tag: str) -> None:
    d = s * .22
    x0, x1, y0 = cx - s / 2, cx + s / 2 - d, base - s * .72
    cv.polygon([(x0, y0), (x0 + d, y0 - d), (x1 + d, y0 - d), (x1, y0)], fill=(218, 176, 118))
    cv.polygon([(x1, y0), (x1 + d, y0 - d), (x1 + d, base - d), (x1, base)], fill=(160, 118, 72))
    cv.rect((x0, y0, x1, base), fill=(198, 152, 98))
    tape = (x0 + x1) / 2
    cv.polygon([(tape - s * .07, y0), (tape + s * .07, y0), (tape + s * .07 + d, y0 - d), (tape - s * .07 + d, y0 - d)],
               fill=(232, 210, 160))
    cv.rect((tape - s * .07, y0, tape + s * .07, y0 + s * .12), fill=(232, 210, 160))
    lx0, lx1 = x0 + s * .07, x1 - s * .07
    ly0, ly1 = y0 + s * .2, base - s * .1
    cv.rect((lx0, ly0, lx1, ly1), fill=IVORY)
    cv.text(((lx0 + lx1) / 2, (ly0 + ly1) / 2 + 1), tag, "display", _fit(cv, tag, "display", s * .2, lx1 - lx0 - 6),
            fill=INK)


def _conveyor(cv: Canvas, top: float, detail: dict, z: float) -> tuple[str, tuple, list[str]]:
    parcels = list(detail.get("parcels") or [])
    W, H = cv.w, cv.h
    area_x1 = W - 300 * z
    # pigeonholes along the top wall
    holes = cv.sub((0, top, area_x1, top + 48 * z))
    hx = 6 * z
    while hx < area_x1:
        holes.rect((hx, top + 8 * z, hx + 34 * z, top + 40 * z), fill=(14, 8, 26))
        if random.Random(int(hx)).random() < .6:
            holes.rect((hx + 6 * z, top + 22 * z, hx + 28 * z, top + 38 * z), fill=(226, 214, 190))
        hx += 40 * z
    cv.over(holes)
    belt = H - 64 * z
    cv.rect((10 * z, belt, area_x1 - 10 * z, belt + 16 * z), fill=(46, 44, 48))
    tread = cv.sub((10 * z, belt, area_x1 - 10 * z, belt + 16 * z))
    x = 10 * z
    while x < area_x1:
        tread.line([(x, belt + 16 * z), (x + 10 * z, belt)], fill=(70, 68, 74, 255), width=2)
        x += 14 * z
    cv.over(tread)
    x = 24 * z
    while x < area_x1 - 16 * z:
        cv.circle(x, belt + 22 * z, 7 * z, fill=(96, 96, 104))
        cv.circle(x, belt + 22 * z, 2.5 * z, fill=(40, 40, 44))
        x += 36 * z
    n = max(1, len(parcels))
    slot = (area_x1 - 40 * z) / n
    size = min(slot * .86, (belt - top - 96 * z) * .9, 130 * z)
    best = streak = right = 0
    for i, (tag, picked, hit) in enumerate(parcels):
        cx = 20 * z + slot * (i + .5)
        _parcel(cv, cx, belt, size, tag)
        _badge(cv, cx - size * .11, belt - size * .72 - size * .22 - 18 * z, 13 * z, bool(hit))
        label = "TOO SLOW" if picked is None else picked
        cv.text((cx, H - 14 * z), label, "display_bold", _fit(cv, label, "display_bold", 13 * z, slot - 8 * z),
                fill=UP if hit else DOWN)
        streak = streak + 1 if hit else 0
        best = max(best, streak)
        right += 1 if hit else 0
    lines = [f"BEST COMBO ×{best}" if best > 1 else "NO COMBO", f"{len(parcels) - right} ON THE WRONG SHELF"
             if right < len(parcels) else "EVERY SHELF RIGHT"]
    return f"{right}/{len(parcels)}", UP if right == len(parcels) else SCREEN_TEXT, lines


def shift_result(department: str, detail: dict, *, pay: int, xp: int, verdict: str, overtime: bool = False,
                 compact: bool = False, festive: bool = False) -> bytes:
    """The picture at the end of a shift: the Mailroom's conveyor, the Break Room's drink or the Finance chart."""
    W, H = (1000, 300) if compact else (1000, 520)
    z = 1.0 if compact else 1.3
    cv = Canvas(W, H)
    title = {"mailroom": "MAILROOM · SORTING REPORT", "breakroom": "BREAK ROOM · ORDER UP",
             "finance": "FINANCE · TRADING FLOOR"}.get(department, "SHIFT REPORT")
    top = _screen(cv, title, "OVERTIME" if overtime else "SHIFT DONE", z, hat=festive)
    panel_x = W - 286 * z
    if department == "finance":
        big, colour, lines = _trading(cv, top, detail, z)
        label = "YOUR TRADE"
    elif department == "breakroom":
        big, colour, lines, stars = _barista(cv, top, detail, z)
        label = "MADE RIGHT"
    else:
        big, colour, lines = _conveyor(cv, top, detail, z)
        label = "SORTED"
    _results_panel(cv, panel_x, top + 14 * z, H - 14 * z, big, colour, label, lines, pay, xp, verdict, z)
    if department == "breakroom":
        sx = panel_x + 20 * z + cv.text_width(lines[1], "display_bold", 15 * z) + 16 * z
        for k in range(5):
            star(cv, sx + k * 18 * z, top + 14 * z + 22 * z + 30 * z + 34 * z + 21 * z, 7 * z,
                 GOLD if k < stars else (70, 58, 100))
    if festive:
        _snow(cv, seed=17, count=int(W * H / 5200))
    return _png(cv)


# ── the promotion certificate ──────────────────────────────────────────────

def _border(cv: Canvas, box, z: float) -> None:
    x0, y0, x1, y1 = box
    cv.rect(box, outline=AMBER + (255,), width=3 * z)
    band = 20 * z
    _guilloche(cv, (x0 + 6 * z, y0 + 6 * z, x1 - 6 * z, y0 + 6 * z + band), HOOD, alpha=120, rows=2, step=3)
    _guilloche(cv, (x0 + 6 * z, y1 - 6 * z - band, x1 - 6 * z, y1 - 6 * z), HOOD, alpha=120, rows=2, step=3)
    cv.rect((x0 + 10 * z + band, y0 + 10 * z + band, x1 - 10 * z - band, y1 - 10 * z - band), outline=AMBER + (255,),
            width=1.2)
    for cx, cy in ((x0, y0), (x1, y0), (x0, y1), (x1, y1)):
        ix = cx + (16 * z if cx == x0 else -16 * z)
        iy = cy + (16 * z if cy == y0 else -16 * z)
        cv.polygon([(ix, iy - 11 * z), (ix + 11 * z, iy), (ix, iy + 11 * z), (ix - 11 * z, iy)], fill=AMBER)
        cv.circle(ix, iy, 3.5 * z, fill=IVORY)


def certificate(*, name: str, title: str, pay: float, when: datetime, compact: bool = False,
                festive: bool = False) -> bytes:
    """A framed certificate for a promotion."""
    W, H = (1100, 430) if compact else (1100, 780)
    cv = Canvas(W, H)
    desk(cv, seed=9)
    if festive:
        _snow(cv, seed=4)
    name = _short(name, 28)
    if not compact:
        box = (60, 40, W - 60, H - 40)
        shadow(cv, box, 2, blur=18, offset=(0, 14), alpha=200)
        cv.rect(box, fill=IVORY)
        warm = cv.layer()
        warm.ellipse((200, 120, W - 200, H - 120), fill=(255, 250, 236, 140))
        cv.blur_over(warm, 60)
        _border(cv, box, 1.3)
        cx = W / 2
        cv.text((cx, 128), "SYKE INC.", "display", 24, fill=AMBER)
        cv.text((cx, 196), "Certificate of Promotion", "didone", 58, fill=INK)
        cv.text((cx, 262), "This certifies that", "italic", 24, fill=MUTED)
        size = _fit(cv, name, "didone_bold", 66, W - 260)
        cv.text((cx, 334), name, "didone_bold", size, fill=INK)
        nw = cv.text_width(name, "didone_bold", size)
        cv.line([(cx - nw / 2 - 30, 378), (cx + nw / 2 + 30, 378)], fill=AMBER + (255,), width=1.5)
        cv.text((cx, 414), "has been promoted to the position of", "italic", 24, fill=MUTED)
        _foil(cv, (cx, 476), title.upper(), "display", _fit(cv, title.upper(), "display", 64, W - 300))
        cv.text((cx, 530), f"with pay ×{pay:g}, effective {_dt(when)}", "medium", 17, fill=MUTED)
        _signature(cv, 190, 640, 200, colour=INK)
        cv.line([(170, 662), (420, 662)], fill=INK + (255,), width=1.2)
        cv.text((295, 682), "SYKE, Chief Executive Officer", "display_bold", 16, fill=MUTED)
        cv.text((W - 295, 640), _dt(when), "italic", 24, fill=INK)
        cv.line([(W - 420, 662), (W - 170, 662)], fill=INK + (255,), width=1.2)
        cv.text((W - 295, 682), "DATE", "display_bold", 16, fill=MUTED)
        _medallion(cv, cx, 622, 62, hat=festive)
        if festive:
            _snow_cap(cv, box[0] + 4, box[2] - 4, box[1] - 2, 12)
        return _png(cv)
    box = (28, 22, W - 28, H - 22)
    shadow(cv, box, 2, blur=14, offset=(0, 10), alpha=200)
    cv.rect(box, fill=IVORY)
    _border(cv, box, .8)
    cx = (box[0] + W - 230) / 2
    cv.text((cx, 76), "CERTIFICATE OF PROMOTION", "display", 22, fill=AMBER)
    size = _fit(cv, name, "didone_bold", 54, W - 360)
    cv.text((cx, 136), name, "didone_bold", size, fill=INK)
    cv.text((cx, 190), "has been promoted to", "italic", 20, fill=MUTED)
    _foil(cv, (cx, 240), title.upper(), "display", _fit(cv, title.upper(), "display", 50, W - 380))
    cv.text((cx, 284), f"with pay ×{pay:g}, effective {_dt(when)}", "medium", 15, fill=MUTED)
    _signature(cv, cx - 110, 340, 150, colour=INK)
    cv.line([(cx - 130, 356), (cx + 130, 356)], fill=INK + (255,), width=1.2)
    cv.text((cx, 374), "SYKE, Chief Executive Officer", "display_bold", 13, fill=MUTED)
    _medallion(cv, W - 160, 170, 74, hat=festive)
    if festive:
        _snow_cap(cv, box[0] + 4, box[2] - 4, box[1] - 2, 9)
    return _png(cv)


# ── Employee of the Month ──────────────────────────────────────────────────

def _panelled_wall(cv: Canvas) -> None:
    cv.img.alpha_composite(gradient(*cv.img.size, (44, 28, 74), (18, 10, 32)))
    plank = 58
    x = 0.0
    while x < cv.w:
        _veil(cv, lambda layer, x=x: layer.line([(x, 0), (x, cv.h)], fill=(0, 0, 0, 90), width=2))
        x += plank
    light = cv.layer()
    light.polygon([(cv.w * .36, 0), (cv.w * .64, 0), (cv.w * .86, cv.h), (cv.w * .14, cv.h)], fill=(214, 196, 255, 40))
    cv.blur_over(light, 40)


def _frame(cv: Canvas, box, z: float) -> None:
    x0, y0, x1, y1 = box
    b = 26 * z
    shadow(cv, (x0 - b, y0 - b, x1 + b, y1 + b), 4, blur=16 * z, offset=(0, 14 * z), alpha=200)
    outer = gradient(int((x1 - x0 + 2 * b) * cv.S), int((y1 - y0 + 2 * b) * cv.S), GLOW_HOT, (150, 96, 14))
    cv.img.alpha_composite(outer.convert("RGBA"), (int((x0 - b) * cv.S), int((y0 - b) * cv.S)))
    cv.d = ImageDraw.Draw(cv.img)
    for k, colour in ((b * .2, (196, 140, 34)), (b * .55, (240, 196, 90)), (b * .8, (130, 82, 12))):
        cv.rect((x0 - b + k, y0 - b + k, x1 + b - k, y1 + b - k), outline=colour + (255,), width=1.6 * z)
    for cx, cy in ((x0 - b / 2, y0 - b / 2), (x1 + b / 2, y0 - b / 2), (x0 - b / 2, y1 + b / 2),
                   (x1 + b / 2, y1 + b / 2)):
        cv.circle(cx, cy, b * .34, fill=(250, 220, 130))
        cv.circle(cx, cy, b * .18, fill=(170, 110, 20))
    cv.rect((x0 - 3 * z, y0 - 3 * z, x1 + 3 * z, y1 + 3 * z), fill=(40, 26, 10))


def _plaque(cv: Canvas, box, lines: list[tuple[str, str, float]], z: float) -> None:
    """The nameplate under the portrait: a plum panel with a violet rim, like the dashboard's cards."""
    x0, y0, x1, y1 = box
    shadow(cv, box, 12 * z, blur=10 * z, offset=(0, 6 * z), alpha=170)
    panel = gradient(int((x1 - x0) * cv.S), int((y1 - y0) * cv.S), ROAST, ESPRESSO).convert("RGBA")
    m = Image.new("L", panel.size, 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, panel.size[0] - 1, panel.size[1] - 1), radius=int(12 * z * cv.S),
                                        fill=255)
    panel.putalpha(m)
    cv.img.alpha_composite(panel, (int(x0 * cv.S), int(y0 * cv.S)))
    cv.d = ImageDraw.Draw(cv.img)
    cv.rrect(box, 12 * z, outline=HOOD, width=1.6 * z)
    cv.rect((x0 + 24 * z, y0, x1 - 24 * z, y0 + 2 * z), fill=HOOD_LIGHT)
    colours = [HOOD_LIGHT, GLOW_HOT, SCREEN_MUTED]
    total = sum(size * 1.25 for _, _, size in lines)
    y = (y0 + y1) / 2 - total / 2
    for i, (text, kind, size) in enumerate(lines):
        y += size * .62
        size = _fit(cv, text, kind, size, x1 - x0 - 60 * z)
        cv.text(((x0 + x1) / 2, y), text, kind, size, fill=colours[min(i, len(colours) - 1)])
        y += size * .63


def eotm_poster(*, name: str, month: str, points: int | None, wins: int = 1, avatar: bytes | None = None,
                compact: bool = False, festive: bool = False) -> bytes:
    """Employee of the Month: their portrait in a gold frame on SYKE's plum wall, with a nameplate."""
    W, H = (1000, 380) if compact else (1000, 720)
    cv = Canvas(W, H)
    _panelled_wall(cv)
    if festive:
        _snow(cv, seed=6)
    name = _short(name, 26)
    lines = [("EMPLOYEE OF THE MONTH", "display", 22), (name, "didone_bold", 40),
             (f"{month.upper()} · {points:,} POINTS" if points else month.upper(), "display", 19)]
    if not compact:
        ps = 330
        fx0, fy0 = (W - ps) / 2, 70
        _frame(cv, (fx0, fy0, fx0 + ps, fy0 + ps), 1.2)
        _avatar(cv, avatar, (fx0, fy0, fx0 + ps, fy0 + ps), 0, name)
        _plaque(cv, (W / 2 - 280, 506, W / 2 + 280, 650), lines, 1.15)
        for k in range(min(wins, 9)):
            star(cv, W / 2 - (min(wins, 9) - 1) * 15 + k * 30, 680, 9, GOLD)
        _ribbon_rosette(cv, fx0 + ps + 10, fy0 + ps - 20, 34)
        if festive:
            _snow_cap(cv, fx0 - 32, fx0 + ps + 32, fy0 - 30, 12)
        return _png(cv)
    ps = 250
    fx0, fy0 = 70, (H - ps) / 2
    _frame(cv, (fx0, fy0, fx0 + ps, fy0 + ps), .8)
    _avatar(cv, avatar, (fx0, fy0, fx0 + ps, fy0 + ps), 0, name)
    _ribbon_rosette(cv, fx0 + ps + 6, fy0 + ps - 14, 26)
    _plaque(cv, (430, H / 2 - 82, W - 50, H / 2 + 82), lines, 1.0)
    for k in range(min(wins, 9)):
        star(cv, (430 + W - 50) / 2 - (min(wins, 9) - 1) * 13 + k * 26, H / 2 + 112, 8, GOLD)
    if festive:
        _snow_cap(cv, fx0 - 22, fx0 + ps + 22, fy0 - 20, 9)
    return _png(cv)


def _ribbon_rosette(cv: Canvas, cx: float, cy: float, r: float) -> None:
    for side in (-1, 1):
        cv.polygon([(cx + side * r * .2, cy), (cx + side * r * .7, cy + r * 1.6), (cx + side * r * .35, cy + r * 1.4),
                    (cx, cy + r * 1.7), (cx - side * r * .05, cy + r * .2)], fill=(92, 50, 200))
    for k in range(16):
        a = math.tau * k / 16
        cv.circle(cx + math.cos(a) * r * .8, cy + math.sin(a) * r * .8, r * .3, fill=(116, 70, 230))
    cv.circle(cx, cy, r * .72, fill=HOOD)
    cv.circle(cx, cy, r * .5, fill=GOLD)
    cv.text((cx, cy + r * .04), "1", "didone", r * .7, fill=(60, 30, 130))


# ── the performance review ─────────────────────────────────────────────────

GRADES = {"Exceeds expectations": ("A+", GREEN), "Meets expectations": ("B", AMBER),
          "Needs improvement": ("C−", (210, 110, 20)), "On a performance plan": ("F", RED)}


def review_card(*, name: str, title: str, rating: str, stars: int, note: str, shifts: int, per_shift: float,
                bonus: int, points: int, when: datetime, promoted: str | None = None, demoted: str | None = None,
                compact: bool = False, festive: bool = False) -> bytes:
    """The weekly performance review as an HR report card: a grade in red pen, the numbers and a comment."""
    W, H = (1000, 300) if compact else (1000, 560)
    cv = Canvas(W, H)
    desk(cv, seed=12)
    if festive:
        _snow(cv, seed=12)
    grade, colour = GRADES.get(rating, ("B", AMBER))
    pen = (200, 36, 40)
    rows = [("SHIFTS REVIEWED", f"{shifts}"), ("POINTS A SHIFT", f"{per_shift:.1f}"),
            ("PERFORMANCE BONUS", f"{bonus:,}" if bonus else "None"),
            ("CAREER POINTS", f"{points:+d}" if points else "±0")]
    z = 1.0 if compact else 1.3
    box = (30 * z, 22 * z, W - 30 * z, H - 20 * z) if compact else (60, 34, W - 60, H - 30)
    x0, y0, x1, y1 = box
    shadow(cv, box, 4, blur=14, offset=(0, 10), alpha=200)
    cv.rect(box, fill=IVORY)
    cv.rect((x0, y0, x1, y0 + 8 * z), fill=AMBER)
    _logo(cv, x0 + 40 * z, y0 + 44 * z, 20 * z, hat=festive)
    cv.text((x0 + 70 * z, y0 + 36 * z), "PERFORMANCE REVIEW", "display", 26 * z, fill=INK, anchor="lm")
    cv.text((x0 + 71 * z, y0 + 60 * z), f"{name} · {title} · week ending {_dt(when)}", "medium",
            _fit(cv, f"{name} · {title} · week ending {_dt(when)}", "medium", 13 * z, x1 - x0 - 380 * z),
            fill=MUTED, anchor="lm")
    for k in range(5):
        star(cv, x1 - 30 * z - (4 - k) * 26 * z, y0 + 40 * z, 10 * z, GOLD if k < stars else RULE)
    cv.text((x1 - 30 * z, y0 + 62 * z), rating.upper(), "display_bold", 13 * z, fill=colour, anchor="rm")
    top = y0 + 84 * z
    cv.line([(x0 + 24 * z, top), (x1 - 24 * z, top)], fill=RULE + (255,), width=1.2)
    # the grade, circled in red pen
    gx, gy = x0 + 90 * z, (top + y1) / 2
    gr = min(56 * z, (y1 - top) * .38)
    ring = [(gx + math.cos(t / 30 * math.tau * 1.08) * gr * (1 + .04 * math.sin(t)),
             gy + math.sin(t / 30 * math.tau * 1.08) * gr * .92) for t in range(33)]
    cv.line(ring, fill=pen + (230,), width=3.2 * z)
    cv.text((gx, gy + 2 * z), grade, "didone", gr * 1.05, fill=pen)
    # the numbers
    tx0 = gx + gr + 34 * z
    tx1 = x0 + (x1 - x0) * .58
    row_h = min(36 * z, (y1 - top - 24 * z) / len(rows))
    y = max(top + 14 * z + row_h / 2, gy - row_h * (len(rows) - 1) / 2)
    for label, value in rows:
        cv.text((tx0, y), label, "display_bold", 14 * z, fill=MUTED, anchor="lm")
        cv.text((tx1, y), value, "display", 22 * z, fill=INK, anchor="rm")
        cv.line([(tx0, y + row_h / 2), (tx1, y + row_h / 2)], fill=RULE + (255,), width=1)
        y += row_h
    # the comment, in the manager's hand
    cx0 = tx1 + 30 * z
    cw = x1 - 26 * z - cx0
    cv.text((cx0, top + 22 * z), "MANAGER'S COMMENT", "display_bold", 13 * z, fill=MUTED, anchor="lm")
    size = 19 * z
    words = _wrap(cv, f"“{note}”", "italic", size, cw)
    while len(words) > (3 if compact else 5) and size > 13:
        size -= 1
        words = _wrap(cv, f"“{note}”", "italic", size, cw)
    y = top + 48 * z
    for line in words[:5]:
        cv.text((cx0, y), line, "italic", size, fill=pen, anchor="lm")
        y += size * 1.35
    if not compact:
        _signature(cv, cx0, y1 - 62, 150, colour=INK)
        cv.text((cx0, y1 - 32), "SYKE, Chief Executive Officer", "display_bold", 14, fill=MUTED, anchor="lm")
    if promoted or demoted:
        word = "PROMOTED" if promoted else "DEMOTED"
        _stamp(cv, x1 - 120 * z, y1 - 44 * z, word, GREEN if promoted else RED, angle=-10, size=22 * z)
    if festive:
        _snow_cap(cv, x0 + 4, x1 - 4, y0 - 2, 10 * z)
    return _png(cv)


# ── the SYKE 500 ───────────────────────────────────────────────────────────

def _money(n: int) -> str:
    n = int(n)
    if n >= 1_000_000_000:
        return f"{n / 1e9:.1f}B".replace(".0B", "B")
    if n >= 1_000_000:
        return f"{n / 1e6:.1f}M".replace(".0M", "M")
    if n >= 10_000:
        return f"{n / 1e3:.0f}K"
    return f"{n:,}"


def _cover(cv: Canvas, box, entries: list[dict], when: datetime, z: float) -> None:
    """The magazine cover: the richest employee's picture, the masthead and cover lines."""
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    top = entries[0] if entries else {"name": "Nobody yet", "net": 0, "avatar": None}
    photo = None
    if top.get("avatar"):
        try:
            photo = ImageOps.fit(Image.open(io.BytesIO(top["avatar"])).convert("RGBA"),
                                 (int(w * cv.S), int(h * cv.S)), Image.LANCZOS, centering=(.5, .35))
        except Exception:
            photo = None
    if photo is None:
        photo = gradient(int(w * cv.S), int(h * cv.S), BARK, NOIR).convert("RGBA")
        face = _mark(int(w * .8 * cv.S))
        photo.alpha_composite(face, (int(w * .1 * cv.S), int(h * .2 * cv.S)))
    cv.img.alpha_composite(photo, (int(x0 * cv.S), int(y0 * cv.S)))
    shade = gradient(int(w * cv.S), int(h * .55 * cv.S), (0, 0, 0), (0, 0, 0)).convert("RGBA")
    alpha = Image.linear_gradient("L").resize(shade.size).point(lambda v: int(v * .85))
    shade.putalpha(alpha)
    cv.img.alpha_composite(shade, (int(x0 * cv.S), int((y1 - h * .55) * cv.S)))
    topshade = Image.new("RGBA", (int(w * cv.S), int(h * .3 * cv.S)), (0, 0, 0, 0))
    topshade.putalpha(Image.linear_gradient("L").rotate(180).resize(topshade.size).point(lambda v: int(v * .6)))
    cv.img.alpha_composite(topshade, (int(x0 * cv.S), int(y0 * cv.S)))
    cv.d = ImageDraw.Draw(cv.img)
    cv.text((x0 + 22 * z, y0 + 22 * z), "THE RICHEST PEOPLE AT SYKE INC.", "display", 15 * z, fill=HOOD_LIGHT,
            anchor="lm")
    cv.text((x1 - 22 * z, y0 + 22 * z), when.strftime("%B %Y").upper(), "display", 15 * z, fill=IVORY, anchor="rm")
    mast = "SYKE 500"
    size = _fit(cv, mast, "didone", 200 * z, w - 36 * z)
    cv.text(((x0 + x1) / 2, y0 + 40 * z + size * .42 + 3 * z), mast, "didone", size, fill=(0, 0, 0, 120))
    cv.text(((x0 + x1) / 2, y0 + 40 * z + size * .42), mast, "didone", size, fill=IVORY)
    by = y1 - 30 * z
    net = f"Worth {_money(top.get('net', 0))} SykeBucks"
    cv.text((x0 + 26 * z, by - 4 * z), net, "display", 24 * z, fill=IVORY, anchor="ls")
    name = _short(top.get("name", ""), 20)
    nsize = _fit(cv, name, "didone_bold", 58 * z, w - 60 * z)
    cv.text((x0 + 24 * z, by - 34 * z), name, "didone_bold", nsize, fill=IVORY, anchor="ls")
    cv.text((x0 + 22 * z, by - 34 * z - nsize * 1.05), "#1", "display", 64 * z, fill=GLOW, anchor="ls")


def rich_cover(entries: list[dict], *, when: datetime, compact: bool = False, festive: bool = False) -> bytes:
    """The SYKE 500: a magazine cover starring the richest employee, with the rest of the list.
    `entries`: [{name, net, avatar (bytes or None)}], richest first."""
    if not compact:
        W, H = 820, 1060
        cv = Canvas(W, H)
        _cover(cv, (0, 0, W, H), entries, when, 1.3)
        others = entries[1:5]
        if others:
            y = 330
            cv.text((W - 30, y), "ALSO RICHER THAN YOU", "display", 22, fill=HOOD_LIGHT, anchor="rm")
            y += 34
            for i, e in enumerate(others, 2):
                cv.text((W - 30, y + 10), f"#{i} {_short(e['name'], 16)}", "bold", 24, fill=IVORY, anchor="rm")
                cv.text((W - 30, y + 40), _money(e["net"]), "display", 24, fill=HOOD_LIGHT, anchor="rm")
                y += 74
        bx0, by0 = W - 190, H - 120
        cv.rect((bx0, by0, W - 30, H - 30), fill=WHITE)
        from .company_art import _barcode
        _barcode(cv, bx0 + 12, by0 + 10, 136, 50, "SYKE500" + when.strftime("%Y%m"), colour=INK)
        cv.text((bx0 + 80, H - 44), "SB 9.99 · ISSUE " + when.strftime("%m"), "display_bold", 14, fill=INK)
        if festive:
            _snow(cv, seed=3)
        return _png(cv)
    W, H = 1200, 440
    cv = Canvas(W, H)
    _dashboard(cv)
    cw = 330
    _cover(cv, (0, 0, cw, H), entries, when, .55)
    cv.rect((cw, 0, cw + 3, H), fill=HOOD)
    lx0 = cw + 40
    cv.text((lx0, 46), "THE SYKE 500", "didone", 34, fill=IVORY, anchor="lm")
    cv.text((W - 36, 48), f"NET WORTH · {when.strftime('%B %Y').upper()}", "display_bold", 16, fill=SCREEN_MUTED,
            anchor="rm")
    cv.line([(lx0, 78), (W - 36, 78)], fill=HOOD + (140,), width=1.2)
    col_w = (W - 36 - lx0) / 2
    row_h = 64
    for i, e in enumerate(entries[:10]):
        col, row = divmod(i, 5)
        x = lx0 + col * col_w
        y = 112 + row * row_h
        cv.text((x + 18, y), f"{i + 1}", "display", 30, fill=GOLD if i < 3 else SCREEN_MUTED)
        _avatar(cv, e.get("avatar"), (x + 42, y - 22, x + 86, y + 22), 22, e.get("name", "?"))
        cv.text((x + 100, y - 9), _short(e.get("name", "?"), 18), "bold", 18, fill=IVORY, anchor="lm")
        cv.text((x + 100, y + 14), e.get("tier", ""), "display_bold", 13, fill=SCREEN_MUTED, anchor="lm")
        cv.text((x + col_w - 24, y), _money(e.get("net", 0)), "display", 26, fill=HOOD_LIGHT, anchor="rm")
    if festive:
        _snow(cv, seed=3, count=120)
    return _png(cv)


# ── the org chart ──────────────────────────────────────────────────────────

def org_chart(tiers: list[dict], *, server: str, compact: bool = False, festive: bool = False) -> bytes:
    """SYKE Inc. in this server: SYKE at the top and everyone who's worked a shift under their title.
    `tiers`: one per title, lowest first: [{title, need, members: [(name, avatar bytes or None)], count}]."""
    W, H = (1200, 380) if compact else (1200, 640)
    z = 1.0 if compact else 1.15
    cv = Canvas(W, H)
    top = _screen(cv, "ORG CHART", _short(server, 40).upper(), z, hat=festive)
    # SYKE at the top
    ceo_y = top + 46 * z
    cv.rrect((W / 2 - 150 * z, ceo_y - 30 * z, W / 2 + 150 * z, ceo_y + 30 * z), 14 * z, fill=ESPRESSO,
             outline=HOOD + (255,), width=1.6)
    _logo(cv, W / 2 - 118 * z, ceo_y, 21 * z, hat=festive)
    cv.text((W / 2 - 88 * z, ceo_y - 9 * z), "SYKE", "display", 24 * z, fill=GLOW_HOT, anchor="lm")
    cv.text((W / 2 - 88 * z, ceo_y + 14 * z), "CHIEF EXECUTIVE OFFICER", "display_bold", 13 * z, fill=HOOD_LIGHT,
            anchor="lm")
    n = len(tiers)
    margin = 24 * z
    col_w = (W - 2 * margin) / n
    bus = ceo_y + 54 * z
    plate_y = bus + 26 * z
    cv.line([(W / 2, ceo_y + 30 * z), (W / 2, bus)], fill=HOOD + (255,), width=2)
    cv.line([(margin + col_w / 2, bus), (W - margin - col_w / 2, bus)], fill=HOOD + (255,), width=2)
    per_row = 3 if compact else 2
    av = min(36 * z if compact else 54.0, (col_w - 26 * z) / per_row - 6 * z)
    gap = (col_w - per_row * av) / (per_row + 1)
    max_rows = max(1, int((H - (plate_y + 40 * z) - 26 * z) // (av + 8 * z)))
    for i, tier in enumerate(tiers):
        cx = margin + col_w * (i + .5)
        cv.line([(cx, bus), (cx, plate_y - 20 * z)], fill=HOOD + (255,), width=2)
        filled = bool(tier["count"])
        cv.rrect((cx - col_w / 2 + 6 * z, plate_y - 20 * z, cx + col_w / 2 - 6 * z, plate_y + 20 * z), 10 * z,
                 fill=ROAST if filled else NOIR, outline=(HOOD if filled else FRAME) + (255,), width=1.2)
        name = tier["title"].upper()
        cv.text((cx, plate_y - 5 * z), name, "display", _fit(cv, name, "display", 16 * z, col_w - 22 * z),
                fill=HOOD_LIGHT if filled else SCREEN_MUTED)
        count = tier["count"]
        cv.text((cx, plate_y + 11 * z), f"{count} {'PERSON' if count == 1 else 'PEOPLE'} · {tier['need']}+ PTS",
                "display_bold", 11 * z, fill=SCREEN_MUTED)
        members = tier["members"]
        room = per_row * max_rows
        shown = members[:room - 1] if len(members) > room else members
        y = plate_y + 34 * z
        for k, (who, pic) in enumerate(shown):
            r, c = divmod(k, per_row)
            x = cx - col_w / 2 + gap + c * (av + gap)
            yy = y + r * (av + 8 * z)
            cv.circle(x + av / 2, yy + av / 2, av / 2 + 2 * z, fill=GOLD if i == n - 1 else HOOD)
            _avatar(cv, pic, (x, yy, x + av, yy + av), av / 2, who)
        if len(members) > room:
            r, c = divmod(room - 1, per_row)
            x = cx - col_w / 2 + gap + c * (av + gap)
            yy = y + r * (av + 8 * z)
            cv.circle(x + av / 2, yy + av / 2, av / 2, fill=ESPRESSO)
            cv.text((x + av / 2, yy + av / 2 + 1), f"+{tier['count'] - room + 1}", "display", av * .4,
                    fill=HOOD_LIGHT)
        if not filled:
            cv.text((cx, y + 16 * z), "Vacant", "italic", 14 * z, fill=SCREEN_MUTED)
    if festive:
        _snow(cv, seed=21, count=int(W * H / 5200))
    return _png(cv)


# ── the SYKEX board ────────────────────────────────────────────────────────

def sykex_board(stocks: list[dict], *, updated: datetime | None, compact: bool = False,
                festive: bool = False) -> bytes:
    """The stock exchange: every company's last 24 hours on one board.
    `stocks`: [{ticker, company, price, history (list of prices), driver}]."""
    W, H = (1200, 380) if compact else (1200, 640)
    z = 1.0 if compact else 1.2
    cv = Canvas(W, H)
    when = f"LAST 24 HOURS · UPDATED {updated.strftime('%H:%M')}" if updated else "THE MARKET OPENS ON THE NEXT TICK"
    top = _screen(cv, "SYKEX · THE STOCK EXCHANGE", when, z, hat=festive)
    cols, rows = 3, 2
    pad = 16 * z
    pw = (W - pad * (cols + 1)) / cols
    ph = (H - top - pad * (rows + 1)) / rows
    for i, s in enumerate(stocks[:cols * rows]):
        c, r = i % cols, i // cols
        x0, y0 = pad + c * (pw + pad), top + pad + r * (ph + pad)
        x1, y1 = x0 + pw, y0 + ph
        _veil(cv, lambda layer, b=(x0, y0, x1, y1): layer.rrect(b, 14 * z, fill=NOIR + (170,)))
        cv.rrect((x0, y0, x1, y1), 14 * z, outline=FRAME, width=1.2)
        hist = [float(v) for v in (s.get("history") or [s["price"]])]
        if len(hist) < 2:
            hist = [hist[0], hist[0]]
        first, price = hist[0], float(s["price"])
        change = (price - first) / first if first else 0.0
        colour = UP if change > .0005 else DOWN if change < -.0005 else SCREEN_TEXT
        cv.text((x0 + 18 * z, y0 + 26 * z), s["ticker"], "display", 30 * z, fill=IVORY, anchor="lm")
        cv.text((x0 + 18 * z + cv.text_width(s["ticker"], "display", 30 * z) + 10 * z, y0 + 28 * z),
                _short(s["company"], 22), "medium", 12 * z, fill=SCREEN_MUTED, anchor="lm")
        cv.text((x1 - 18 * z, y0 + 24 * z), f"{price:,.2f}", "display", 28 * z, fill=IVORY, anchor="rm")
        sign = "+" if change >= 0 else "−"
        _pill(cv, x1 - 18 * z, y0 + 52 * z, f"{sign}{abs(change) * 100:.1f}%", colour, NOIR, 13 * z, anchor="r")
        gx0, gy0, gx1, gy1 = x0 + 16 * z, y0 + 70 * z, x1 - 16 * z, y1 - (34 * z if not compact else 14 * z)
        lo, hi = min(hist), max(hist)
        if hi - lo < 1e-9:
            lo, hi = lo - 1, hi + 1
        pts = [(gx0 + (gx1 - gx0) * k / (len(hist) - 1), gy1 - (v - lo) / (hi - lo) * (gy1 - gy0))
               for k, v in enumerate(hist)]
        base_y = gy1 - (first - lo) / (hi - lo) * (gy1 - gy0)
        x = gx0
        while x < gx1:
            _veil(cv, lambda layer, x=x: layer.line([(x, base_y), (min(x + 6 * z, gx1), base_y)],
                                                    fill=SCREEN_MUTED + (120,), width=1))
            x += 12 * z
        _veil(cv, lambda layer, p=pts, col=colour: layer.polygon(p + [(gx1, gy1), (gx0, gy1)], fill=col + (40,)))
        cv.line(pts, fill=colour + (255,), width=2.2 * z)
        cv.circle(*pts[-1], 3.5 * z, fill=colour)
        if not compact:
            driver = re.sub(r"(,\s*)+\)", ")", re.sub(r"[^\x00-\u024f]", "", s.get("driver", "")))
            cv.text((x0 + 18 * z, y1 - 17 * z), f"Moves with {driver}", "medium", 12 * z, fill=SCREEN_MUTED,
                    anchor="lm")
    if festive:
        _snow(cv, seed=9, count=int(W * H / 5200))
    return _png(cv)
