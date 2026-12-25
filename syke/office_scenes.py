"""The workspaces behind the employee badge: one per title, from an Intern's cubicle to SYKE's Favourite's penthouse.

`scene(rank, w, h)` returns the office as an RGBA image (at the casino art's 2x scale), drawn for that exact size.
Everything is sized from the height and repeated across the width, so the same office reads as a wide backdrop
behind the full badge and as a narrow slice beside the compact one. Cached per size.
"""

from __future__ import annotations

import math
import random
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFilter

from .casino_art import Canvas, gradient

WORKSPACES = ["Cubicle B-12", "Hot desk", "Window desk", "Team pod", "Private office", "Corner office",
              "Glass office", "The penthouse"]


def workspace(rank: int) -> str:
    return WORKSPACES[max(0, min(rank, len(WORKSPACES) - 1))]


# ── pieces ─────────────────────────────────────────────────────────────────

def _fill(cv: Canvas, top, bottom, box=None) -> None:
    x0, y0, x1, y1 = box or (0, 0, cv.w, cv.h)
    g = gradient(max(1, int((x1 - x0) * cv.S)), max(1, int((y1 - y0) * cv.S)), top, bottom)
    dx, dy = cv.p(x0, y0)
    cv.img.alpha_composite(g, (max(0, dx), max(0, dy)))


def _skyline(cv: Canvas, x0, x1, base, low, high, colour, lit, seed, glow=0.0, lit_share=.35) -> None:
    rng = random.Random(seed)
    x = x0 - rng.uniform(0, 30)
    while x < x1:
        bw = rng.uniform(.6, 1.4) * (high - low) * .45 + 14
        bh = rng.uniform(low, high)
        top = base - bh
        cv.rect((x, top, x + bw, base), fill=colour)
        if rng.random() < .3:                                   # a stepped crown or a spire
            cv.rect((x + bw * .2, top - bh * .08, x + bw * .8, top), fill=colour)
            if rng.random() < .5:
                cv.rect((x + bw * .48, top - bh * .22, x + bw * .52, top - bh * .08), fill=colour)
        if lit:
            step_x, step_y = max(5.0, bw / 5), max(6.0, (high - low) * .07)
            yy = top + step_y
            while yy < base - step_y:
                xx = x + step_x * .6
                while xx < x + bw - step_x * .5:
                    if rng.random() < lit_share:
                        cv.rect((xx, yy, xx + step_x * .45, yy + step_y * .45), fill=lit)
                    xx += step_x
                yy += step_y
        x += bw + rng.uniform(2, 10)


def _plant(cv: Canvas, cx, floor, size, pot=(70, 60, 52), leaf=(54, 110, 64), leaf2=(76, 140, 82), seed=3) -> None:
    rng = random.Random(seed)
    pw, ph = size * .34, size * .3
    for k in range(9):
        a = math.radians(-160 + k * 17 + rng.uniform(-6, 6))
        length = size * rng.uniform(.55, .85)
        tip = (cx + math.cos(a) * length * .7, floor - ph - size * .1 + math.sin(a) * length)
        mid = ((cx + tip[0]) / 2 + rng.uniform(-6, 6), (floor - ph + tip[1]) / 2)
        cv.line([(cx, floor - ph), mid, tip], fill=(leaf if k % 2 else leaf2) + (255,), width=size * .07)
        cv.ellipse((tip[0] - size * .09, tip[1] - size * .05, tip[0] + size * .09, tip[1] + size * .05),
                   fill=leaf2 if k % 2 else leaf)
    cv.polygon([(cx - pw / 2, floor - ph), (cx + pw / 2, floor - ph), (cx + pw * .38, floor), (cx - pw * .38, floor)],
               fill=pot)
    cv.rect((cx - pw * .55, floor - ph - size * .03, cx + pw * .55, floor - ph + size * .02), fill=pot)


def _palm(cv: Canvas, cx, floor, size, pot=(40, 40, 48), leaf=(40, 120, 96)) -> None:
    cv.line([(cx, floor - size * .2), (cx + size * .04, floor - size * .8)], fill=(110, 84, 54, 255), width=size * .05)
    top = (cx + size * .04, floor - size * .8)
    for k in range(7):
        a = math.radians(-180 + k * 30)
        tip = (top[0] + math.cos(a) * size * .45, top[1] + math.sin(a) * size * .3 + size * .12)
        cv.line([top, ((top[0] + tip[0]) / 2, top[1] - size * .06), tip], fill=leaf + (255,), width=size * .06)
    cv.rrect((cx - size * .14, floor - size * .2, cx + size * .14, floor), size * .03, fill=pot)


def _monitor(cv: Canvas, cx, desk, size, screen=(40, 120, 190), old=False) -> None:
    if old:                                                    # a beige box from another decade
        cv.rrect((cx - size * .5, desk - size * .9, cx + size * .5, desk - size * .1), size * .06, fill=(206, 196, 170))
        cv.rect((cx - size * .38, desk - size * .8, cx + size * .38, desk - size * .25), fill=(46, 74, 70))
        cv.rect((cx - size * .3, desk - size * .1, cx + size * .3, desk), fill=(186, 176, 150))
        return
    cv.rrect((cx - size * .55, desk - size * .85, cx + size * .55, desk - size * .22), size * .04, fill=(26, 28, 34))
    cv.rect((cx - size * .5, desk - size * .8, cx + size * .5, desk - size * .27), fill=screen)
    cv.rect((cx - size * .04, desk - size * .22, cx + size * .04, desk - size * .06), fill=(60, 62, 70))
    cv.rect((cx - size * .2, desk - size * .06, cx + size * .2, desk), fill=(60, 62, 70))


def _desk(cv: Canvas, x0, x1, top, floor, wood=(150, 112, 74), edge=(110, 80, 50), legs=(60, 60, 66)) -> None:
    th = (floor - top) * .08
    cv.rect((x0, top, x1, top + th), fill=wood)
    cv.rect((x0, top + th, x1, top + th * 1.6), fill=edge)
    cv.rect((x0 + th, top + th, x0 + th * 2, floor), fill=legs)
    cv.rect((x1 - th * 2, top + th, x1 - th, floor), fill=legs)


def _chair(cv: Canvas, cx, floor, size, colour=(34, 34, 40)) -> None:
    cv.rrect((cx - size * .3, floor - size * 1.05, cx + size * .3, floor - size * .5), size * .1, fill=colour)
    cv.rrect((cx - size * .34, floor - size * .52, cx + size * .34, floor - size * .4), size * .05, fill=colour)
    cv.rect((cx - size * .03, floor - size * .4, cx + size * .03, floor - size * .1), fill=(70, 70, 78))
    cv.line([(cx - size * .3, floor - size * .02), (cx + size * .3, floor - size * .02)], fill=(70, 70, 78, 255),
            width=size * .05)


def _ceiling_lights(cv: Canvas, y, spacing, w, h, colour=(250, 252, 240), glow=True) -> None:
    lights = cv.layer()
    x = spacing / 2
    while x < cv.w + w:
        lights.rect((x - w / 2, y, x + w / 2, y + h), fill=colour + (255,))
        x += spacing
    if glow:
        cv.blur_over(lights, h * 1.5)
    cv.over(lights)


def _pendants(cv: Canvas, spacing, drop, size, shade=(24, 24, 28), bulb=(255, 220, 150)) -> None:
    x = spacing / 2
    glow = cv.layer()
    while x < cv.w + size:
        cv.line([(x, 0), (x, drop)], fill=(30, 30, 34, 255), width=1.5)
        cv.polygon([(x - size * .2, drop), (x + size * .2, drop), (x + size * .5, drop + size * .45),
                    (x - size * .5, drop + size * .45)], fill=shade)
        glow.ellipse((x - size * .45, drop + size * .3, x + size * .45, drop + size * .75), fill=bulb + (200,))
        x += spacing
    cv.blur_over(glow, size * .35)


def _window(cv: Canvas, box, sky_top, sky_bottom, frame, mullion: float, seed: int, night=False,
            city=(120, 140, 170), lit=(255, 214, 120)) -> None:
    x0, y0, x1, y1 = box
    view = cv.sub(box)                                  # the city stays inside the frame
    _fill(view, sky_top, sky_bottom, box)
    hh = y1 - y0
    _skyline(view, x0, x1, y1, hh * .25, hh * .55, tuple(int(c * .8) for c in city), None, seed + 1)
    _skyline(view, x0, x1, y1, hh * .12, hh * .38, city, lit if night else None, seed, lit_share=.45 if night else 0)
    cv.over(view)
    fw = max(3.0, hh * .025)
    cv.rect((x0, y0, x1, y0 + fw), fill=frame)
    cv.rect((x0, y1 - fw, x1, y1), fill=frame)
    x = x0
    while x <= x1 + 1:
        cv.rect((x - fw / 2, y0, x + fw / 2, y1), fill=frame)
        x += mullion


# ── the eight offices ──────────────────────────────────────────────────────

def _cubicle(cv: Canvas) -> None:
    W, H = cv.w, cv.h
    k = H / 100
    _fill(cv, (186, 180, 162), (160, 154, 138))
    # the drop ceiling and its humming lights
    cv.rect((0, 0, W, 12 * k), fill=(212, 210, 200))
    for x in range(0, int(W) + 1, int(14 * k) or 1):
        cv.line([(x, 0), (x, 12 * k)], fill=(170, 168, 158, 255), width=1.2)
    cv.line([(0, 12 * k), (W, 12 * k)], fill=(150, 148, 138, 255), width=2)
    _ceiling_lights(cv, 3 * k, 42 * k, 18 * k, 5 * k, colour=(236, 248, 255))
    floor = 82 * k
    cv.rect((0, floor, W, H), fill=(88, 90, 96))
    # partitions, pinned with sticky notes
    seam = 46 * k
    x = 0.0
    rng = random.Random(4)
    while x < W:
        cv.rect((x, 24 * k, x + seam, floor), fill=(96, 108, 122))
        cv.rect((x, 22 * k, x + seam, 25 * k), fill=(170, 174, 180))
        cv.rect((x, 24 * k, x + 1.5, floor), fill=(70, 80, 92))
        for _ in range(3):
            nx, ny = x + rng.uniform(6 * k, seam - 12 * k), rng.uniform(30 * k, 48 * k)
            colour = rng.choice([(250, 226, 90), (255, 170, 120), (150, 220, 170), (250, 226, 90)])
            cv.rect((nx, ny, nx + 7 * k, ny + 7 * k), fill=colour)
        x += seam
    # a desk, an old monitor and a mug
    for cx in (W * .18, W * .62, W * 1.06):
        _desk(cv, cx - 30 * k, cx + 30 * k, 60 * k, floor, wood=(196, 186, 164), edge=(160, 150, 130))
        _monitor(cv, cx - 6 * k, 60 * k, 20 * k, old=True)
        cv.rrect((cx + 14 * k, 55 * k, cx + 19 * k, 60 * k), 1.5 * k, fill=(240, 240, 236))


def _hot_desk(cv: Canvas) -> None:
    W, H = cv.w, cv.h
    k = H / 100
    _fill(cv, (206, 210, 214), (188, 192, 198))
    cv.rect((0, 0, W, 8 * k), fill=(60, 62, 68))                           # exposed ceiling
    for x in range(0, int(W) + 1, int(9 * k) or 1):
        cv.line([(x, 0), (x, 8 * k)], fill=(46, 48, 54, 255), width=1.5)
    _window(cv, (0, 16 * k, W, 54 * k), (150, 196, 232), (214, 230, 242), (70, 74, 82), 30 * k, seed=7,
            city=(150, 168, 190))
    _pendants(cv, 38 * k, 12 * k, 12 * k)
    floor = 80 * k
    cv.rect((0, 54 * k, W, floor), fill=(214, 216, 220))
    cv.rect((0, floor, W, H), fill=(176, 146, 110))
    for i, x in enumerate(range(int(10 * k), int(W) + int(40 * k), int(40 * k) or 1)):
        _desk(cv, x - 16 * k, x + 16 * k, 64 * k, floor, wood=(236, 236, 232), edge=(206, 206, 202))
        _monitor(cv, x - 6 * k, 64 * k, 11 * k, screen=(52, 140, 200) if i % 2 else (40, 46, 60))
        _monitor(cv, x + 7 * k, 64 * k, 11 * k, screen=(40, 46, 60) if i % 2 else (52, 140, 200))
        _chair(cv, x, floor + 6 * k, 15 * k)


def _window_desk(cv: Canvas) -> None:
    W, H = cv.w, cv.h
    k = H / 100
    _fill(cv, (232, 226, 214), (214, 206, 192))
    _window(cv, (0, 0, W, 64 * k), (92, 160, 222), (196, 222, 244), (56, 58, 64), 34 * k, seed=11,
            city=(118, 146, 180))
    floor = 82 * k
    cv.rect((0, 64 * k, W, floor), fill=(226, 220, 206))
    cv.rect((0, 64 * k, W, 66 * k), fill=(196, 188, 172))
    cv.rect((0, floor, W, H), fill=(140, 104, 70))
    _desk(cv, W * .3, W * .7, 66 * k, floor)
    cv.rrect((W * .5 - 9 * k, 58 * k, W * .5 + 9 * k, 66 * k), 1 * k, fill=(190, 194, 202))     # a laptop
    cv.polygon([(W * .5 - 9 * k, 58 * k), (W * .5 + 9 * k, 58 * k), (W * .5 + 7 * k, 46 * k),
                (W * .5 - 7 * k, 46 * k)], fill=(170, 174, 184))
    for cx in (8 * k, W - 8 * k, W * .3 - 4 * k):
        _plant(cv, cx, floor, 34 * k, pot=(214, 206, 192), seed=int(cx))


def _team_pod(cv: Canvas) -> None:
    W, H = cv.w, cv.h
    k = H / 100
    _fill(cv, (236, 232, 222), (222, 216, 204))
    _pendants(cv, 44 * k, 4 * k, 11 * k, shade=(230, 230, 226), bulb=(255, 236, 190))
    # the whiteboard, full of plans
    half = min(W * .28, 60 * k)
    bx0, bx1 = W / 2 - half, W / 2 + half
    cv.rect((bx0 - 2 * k, 13 * k, bx1 + 2 * k, 56 * k), fill=(176, 180, 188))
    cv.rect((bx0, 15 * k, bx1, 54 * k), fill=(250, 250, 248))
    bw = bx1 - bx0
    for i, hgt in enumerate((10, 16, 13, 22, 28)):
        x = bx0 + bw * (.07 + i * .075)
        cv.rect((x, 48 * k - hgt * k, x + bw * .045, 48 * k), outline=(40, 90, 200), width=2)
    cv.line([(bx0 + bw * .07, 40 * k), (bx0 + bw * .24, 32 * k), (bx0 + bw * .42, 22 * k)], fill=(210, 40, 40, 255),
            width=2.5)
    cv.text((bx0 + bw * .74, 24 * k), "Q4 GOALS", "bold", min(6 * k, bw * .055), fill=(30, 120, 60))
    for i in range(3):
        cv.line([(bx0 + bw * .56, (32 + i * 7) * k), (bx0 + bw * .92, (32 + i * 7) * k)], fill=(60, 60, 70, 255),
                width=1.6)
    # a wall of sticky notes on either side
    rng = random.Random(9)
    for side in (0, 1):
        sx0 = 0 if side == 0 else bx1 + 10 * k
        sx1 = bx0 - 10 * k if side == 0 else W
        y = 12 * k
        while y < 54 * k:
            x = sx0 + 3 * k
            while x < sx1 - 8 * k:
                if rng.random() < .8:
                    colour = rng.choice([(255, 228, 92), (255, 160, 190), (140, 210, 250), (170, 230, 150)])
                    cv.rect((x, y, x + 8 * k, y + 8 * k), fill=colour)
                x += 11 * k
            y += 11 * k
    floor = 80 * k
    cv.rect((0, 60 * k, W, floor), fill=(228, 224, 214))
    cv.rect((0, floor, W, H), fill=(70, 96, 140))
    for x in range(int(6 * k), int(W) + int(36 * k), int(36 * k) or 1):
        _desk(cv, x - 15 * k, x + 15 * k, 64 * k, floor, wood=(214, 196, 160), edge=(180, 160, 124))
        _monitor(cv, x, 64 * k, 12 * k, screen=(60, 150, 120))


def _private_office(cv: Canvas) -> None:
    W, H = cv.w, cv.h
    k = H / 100
    _fill(cv, (52, 80, 78), (40, 64, 62))
    cv.rect((0, 0, W, 4 * k), fill=(212, 204, 186))                       # crown moulding
    cv.rect((0, 4 * k, W, 5.5 * k), fill=(160, 150, 130))
    floor = 82 * k
    cv.rect((0, 56 * k, W, floor), fill=(104, 70, 44))                    # wood panelling
    for x in range(0, int(W) + 1, int(16 * k) or 1):
        cv.rect((x + 2 * k, 59 * k, x + 14 * k, floor - 3 * k), outline=(84, 54, 32), width=1.5)
    cv.rect((0, floor, W, H), fill=(80, 40, 36))
    # a window with blinds in the middle
    wx0, wx1 = W / 2 - 34 * k, W / 2 + 34 * k
    _window(cv, (wx0, 12 * k, wx1, 50 * k), (240, 200, 140), (250, 230, 190), (220, 214, 198), 34 * k, seed=5,
            city=(200, 160, 120))
    blinds = cv.layer()
    for i in range(14):
        y = 13 * k + i * 2.7 * k
        blinds.rect((wx0, y, wx1, y + 1.3 * k), fill=(236, 230, 214, 230))
    cv.over(blinds)
    # bookshelves at both sides
    rng = random.Random(12)
    for sx0 in (0, W - 30 * k):
        cv.rect((sx0, 8 * k, sx0 + 30 * k, floor), fill=(78, 50, 30))
        for shelf in range(6):
            y = 12 * k + shelf * 11.5 * k
            x = sx0 + 2.5 * k
            while x < sx0 + 27 * k:
                bw = rng.uniform(1.6, 3.2) * k
                bh = rng.uniform(6.5, 9.5) * k
                cv.rect((x, y + 9.5 * k - bh, x + bw, y + 9.5 * k),
                        fill=rng.choice([(150, 40, 40), (40, 70, 120), (200, 170, 90), (50, 100, 70), (220, 210, 190)]))
                x += bw + .4 * k
            cv.rect((sx0, y + 9.5 * k, sx0 + 30 * k, y + 11 * k), fill=(56, 34, 20))
    # a framed diploma, the desk and a banker's lamp
    cv.rect((W / 2 + 44 * k, 18 * k, W / 2 + 60 * k, 31 * k), fill=(200, 168, 90))
    cv.rect((W / 2 + 45.5 * k, 19.5 * k, W / 2 + 58.5 * k, 29.5 * k), fill=(246, 240, 224))
    _desk(cv, W / 2 - 34 * k, W / 2 + 34 * k, 64 * k, floor, wood=(96, 58, 32), edge=(70, 40, 22), legs=(70, 40, 22))
    lamp = W / 2 - 22 * k
    cv.rect((lamp - .8 * k, 56 * k, lamp + .8 * k, 64 * k), fill=(200, 170, 90))
    cv.pieslice((lamp - 7 * k, 52 * k, lamp + 7 * k, 62 * k), 180, 360, fill=(30, 110, 70))


def _corner_office(cv: Canvas) -> None:
    W, H = cv.w, cv.h
    k = H / 100
    floor = 78 * k
    _window(cv, (0, 0, W, floor), (64, 50, 110), (246, 150, 96), (34, 30, 36), 26 * k, seed=21, night=True,
            city=(52, 40, 70), lit=(255, 200, 120))
    # the corner: the two walls of glass meet in the middle
    cv.rect((W / 2 - 2.2 * k, 0, W / 2 + 2.2 * k, floor), fill=(26, 22, 28))
    cv.rect((0, floor, W, H), fill=(58, 38, 28))
    cv.rect((0, floor, W, floor + 1.5 * k), fill=(30, 20, 16))
    cv.ellipse((W / 2 - 60 * k, floor + 4 * k, W / 2 + 60 * k, H + 14 * k), fill=(120, 40, 44))
    _desk(cv, W / 2 - 40 * k, W / 2 + 40 * k, 62 * k, floor + 6 * k, wood=(40, 26, 20), edge=(26, 16, 12),
          legs=(26, 16, 12))
    _chair(cv, W / 2, floor + 8 * k, 24 * k, colour=(70, 36, 24))


def _glass_office(cv: Canvas) -> None:
    W, H = cv.w, cv.h
    k = H / 100
    _fill(cv, (30, 34, 46), (22, 26, 36))
    # string lights along the ceiling
    lights = cv.layer()
    span = 40 * k
    x = 0.0
    while x < W:
        pts = [(x + span * t / 10, 6 * k + math.sin(math.pi * t / 10) * 6 * k) for t in range(11)]
        cv.line(pts, fill=(60, 60, 70, 255), width=1.2)
        for px, py in pts[1::2]:
            lights.circle(px, py + 1.5 * k, 1.6 * k, fill=(255, 214, 140, 255))
        x += span
    cv.blur_over(lights, 2.5 * k)
    cv.over(lights)
    # the neon sign
    sign = cv.layer()
    sx = W * .5 if W > 400 else W * .55
    sign.text((sx, 24 * k), "VIBES", "bold", 13 * k, fill=(255, 70, 170, 255))
    cv.blur_over(sign, 3 * k)
    cv.blur_over(sign, 1.2 * k)
    cv.text((sx, 24 * k), "VIBES", "bold", 13 * k, fill=(255, 200, 236))
    floor = 80 * k
    # glass walls: frosted band, reflections
    glass = cv.layer()
    for x0 in range(0, int(W) + 1, int(44 * k) or 1):
        glass.rect((x0, 36 * k, x0 + 44 * k, floor), fill=(120, 170, 200, 40))
        glass.rect((x0, 52 * k, x0 + 44 * k, 56 * k), fill=(220, 236, 246, 70))
        glass.polygon([(x0 + 8 * k, 36 * k), (x0 + 14 * k, 36 * k), (x0 + 4 * k, floor), (x0 - 2 * k, floor)],
                      fill=(255, 255, 255, 26))
    cv.over(glass)
    for x0 in range(0, int(W) + 1, int(44 * k) or 1):
        cv.rect((x0 - .6 * k, 36 * k, x0 + .6 * k, floor), fill=(150, 160, 176))
    cv.rect((0, floor, W, H), fill=(40, 44, 56))
    for cx in (9 * k, W - 9 * k, W * .32):
        _palm(cv, cx, floor + 2 * k, 40 * k)
    cv.ellipse((W * .62 - 12 * k, floor - 8 * k, W * .62 + 12 * k, floor + 4 * k), fill=(240, 160, 60))  # bean bag


def _penthouse(cv: Canvas) -> None:
    W, H = cv.w, cv.h
    k = H / 100
    floor = 80 * k
    _window(cv, (0, 0, W, floor), (10, 14, 34), (46, 34, 70), (170, 132, 60), 30 * k, seed=33, night=True,
            city=(26, 26, 48), lit=(255, 216, 130))
    moon = cv.layer()
    moon.circle(W * .82, 14 * k, 5 * k, fill=(250, 244, 220, 255))
    cv.blur_over(moon, 3 * k)
    cv.over(moon)
    # a dark panel with SYKE's portrait, and the chandelier
    from .company_art import _mark                     # SYKE himself, on the wall
    px0 = 4 * k
    cv.rect((0, 0, 30 * k, floor), fill=(26, 20, 16))
    cv.rect((px0, 14 * k, px0 + 22 * k, 40 * k), fill=(196, 156, 72))
    face = _mark(max(8, int(20 * k * cv.S))).convert("RGBA")
    square = Image.new("RGBA", face.size, (30, 24, 16, 255))
    square.alpha_composite(face)
    cv.img.alpha_composite(square.resize((int(20 * k * cv.S), int(24 * k * cv.S))),
                           (int((px0 + k) * cv.S), int(15 * k * cv.S)))
    cv.d = ImageDraw.Draw(cv.img)
    glow = cv.layer()
    cx = W * .7
    cv.line([(cx, 0), (cx, 8 * k)], fill=(196, 156, 72, 255), width=1.5)
    for r, y in ((10 * k, 12 * k), (6 * k, 16 * k)):
        cv.ellipse((cx - r, y - 1.2 * k, cx + r, y + 1.2 * k), outline=(220, 180, 90), width=1.5)
        for i in range(9):
            a = math.pi * 2 * i / 9
            glow.circle(cx + math.cos(a) * r, y + math.sin(a) * 1.2 * k, 1.2 * k, fill=(255, 220, 150, 255))
    cv.blur_over(glow, 2 * k)
    cv.over(glow)
    # marble floor, a bar cart
    cv.rect((0, floor, W, H), fill=(226, 222, 216))
    rng = random.Random(5)
    for _ in range(int(W / (20 * k)) + 4):
        x = rng.uniform(0, W)
        cv.line([(x, floor), (x + rng.uniform(-20, 20) * k, H)], fill=(190, 186, 180, 255), width=1)
    cv.rect((0, floor, W, floor + 1.2 * k), fill=(170, 132, 60))
    bx = W - 18 * k
    cv.rect((bx - 9 * k, floor - 16 * k, bx + 9 * k, floor - 14.5 * k), fill=(196, 156, 72))
    cv.rect((bx - 9 * k, floor - 6 * k, bx + 9 * k, floor - 4.5 * k), fill=(196, 156, 72))
    for i, colour in enumerate(((120, 30, 40), (40, 90, 60), (200, 160, 60))):
        x = bx - 6 * k + i * 5 * k
        cv.rrect((x - 1.4 * k, floor - 25 * k, x + 1.4 * k, floor - 16 * k), .8 * k, fill=colour)


SCENES = [_cubicle, _hot_desk, _window_desk, _team_pod, _private_office, _corner_office, _glass_office, _penthouse]


@lru_cache(maxsize=24)
def scene(rank: int, w: int, h: int, scale: int = 2, depth: float = 1.2) -> Image.Image:
    """The office for title `rank` at w x h (an RGBA image at `scale`x), softened a little so a card in front of
    it stands out. Don't change the returned image: it's cached."""
    cv = Canvas(w, h, scale, bg=(0, 0, 0, 255))
    SCENES[max(0, min(rank, len(SCENES) - 1))](cv)
    img = cv.img
    if depth:
        img = img.filter(ImageFilter.GaussianBlur(depth * scale))
    return img
