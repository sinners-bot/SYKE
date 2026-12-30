"""SYKE's own cosmetics, drawn as pixel art: ten background scenes and ten avatar frames.

Each scene is painted pixel by pixel on a 250×105 canvas and scaled up four times without smoothing, so every picture
reads as hand-made pixel art (and matches the top-down adventure game style). Frames are 64×64 sprites with a
see-through middle for the avatar. All of it is original and drawn in code, so nothing needs downloading.
"""

from __future__ import annotations

import math
import random
from functools import lru_cache

from PIL import Image, ImageDraw

W, H = 250, 105
SCALE = 4
FS = 64                     # frame sprite size; the avatar fills the middle 45 pixels

SCENES = {"meadow": "Meadow", "forest": "Deep Forest", "lakeside": "Lakeside", "city": "Night City",
          "beach": "Beach Sunset", "sakura": "Blossom Bridge", "snowfall": "Snowfall", "cavern": "Treasure Cavern",
          "desert": "Desert Ruins", "starfield": "Starfield"}
FRAME_NAMES = {"laurel": "Golden Laurel", "vines": "Wild Vines", "blossom": "Blossom", "flames": "Flames",
               "frost": "Frost", "crown": "Royal Crown", "hearts": "Hearts", "starlight": "Starlight",
               "crystal": "Crystal", "retro": "Retro Screen"}


def hexc(value: str, a: int = 255) -> tuple[int, int, int, int]:
    value = value.lstrip("#")
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16), a


# ── painting helpers ────────────────────────────────────────────────────────

def bands(img: Image.Image, colours: list[str], y0: int = 0, y1: int | None = None) -> None:
    """A stepped sky: flat bands with a dithered seam between each, the classic pixel-art gradient."""
    d = ImageDraw.Draw(img)
    y1 = img.height if y1 is None else y1
    n = len(colours)
    step = (y1 - y0) / n
    for i, c in enumerate(colours):
        top, bot = int(y0 + i * step), int(y0 + (i + 1) * step)
        d.rectangle((0, top, img.width, bot), fill=hexc(c))
    for i in range(1, n):
        seam = int(y0 + i * step)
        nxt, prev = hexc(colours[i]), hexc(colours[i - 1])
        for x in range(img.width):
            if x % 2 == seam % 2:
                d.point((x, seam - 1), fill=nxt)
            if x % 4 == 0:
                d.point((x, seam - 2), fill=nxt)
            if x % 2 != seam % 2:
                d.point((x, seam), fill=prev)


def ridge(d, base: float, amp: float, colour, seed: int, freq: float = 0.04, rough: int = 0) -> list[int]:
    rnd = random.Random(seed)
    p1, p2 = rnd.uniform(0, 6.3), rnd.uniform(0, 6.3)
    tops = []
    for x in range(W):
        y = base - amp * (0.62 * math.sin(x * freq + p1) + 0.38 * math.sin(x * freq * 2.7 + p2))
        y -= rnd.randint(0, rough) if rough else 0
        d.line([(x, int(y)), (x, H)], fill=colour)
        tops.append(int(y))
    return tops


def mountains(d, base: int, peaks: list[tuple[int, int, int]], body, light, snow=None, snowline: int = 6) -> None:
    """Peaks as (x, height, half-width); the lit side gets a lighter colour, the tops get snow."""
    for x in range(W):
        best, side = None, 0
        for px, ph, hw in peaks:
            y = base - ph + abs(x - px) * ph / hw
            if y < base and (best is None or y < best):
                best, side = y, (1 if x < px else 0)
        if best is None:
            continue
        top = int(best)
        d.line([(x, top), (x, base)], fill=light if side else body)
        if snow is not None:
            for px, ph, hw in peaks:
                if abs(x - px) < hw * snowline / ph and top <= base - ph + snowline + 1:
                    d.line([(x, top), (x, top + max(1, snowline - abs(x - px) // 2))], fill=snow)
                    break


def pine(d, x: int, ground: int, h: int, dark, light, trunk=hexc("4a2f22"), snow=None) -> None:
    tiers = max(2, h // 6)
    th = h / tiers
    for i in range(tiers):
        top = ground - h + int(i * th * 0.8)
        w = 2 + int((i + 1) * h / (tiers * 2.4))
        d.polygon([(x, top), (x - w, top + th + 2), (x + w, top + th + 2)], fill=dark)
        d.line([(x, top + 1), (x + w - 1, top + th + 1)], fill=light)
        if snow is not None:
            d.line([(x - w + 1, top + th + 1), (x - 1, top + 2)], fill=snow)
    d.rectangle((x - 1, ground - 2, x, ground), fill=trunk)


def round_tree(d, x: int, ground: int, r: int, dark, mid, light, trunk=hexc("5a3a26")) -> None:
    d.rectangle((x - 1, ground - r - 2, x + 1, ground), fill=trunk)
    cy = ground - r - r // 2 - 2
    d.ellipse((x - r, cy - r, x + r, cy + r), fill=dark)
    d.ellipse((x - r + 1, cy - r, x + r - 2, cy + r - 2), fill=mid)
    d.ellipse((x - r // 2 - 1, cy - r + 1, x + r // 4, cy - r // 4), fill=light)


def cloud(d, x: int, y: int, w: int, body, shade) -> None:
    h = max(4, w // 3)
    d.ellipse((x, y, x + w // 2, y + h), fill=body)
    d.ellipse((x + w // 4, y - h // 2, x + 3 * w // 4, y + h), fill=body)
    d.ellipse((x + w // 2, y + 1, x + w, y + h), fill=body)
    d.rectangle((x + w // 6, y + h // 2, x + 5 * w // 6, y + h), fill=body)
    d.line([(x + w // 6, y + h), (x + 5 * w // 6, y + h)], fill=shade)


def specks(d, n: int, box, colours, seed: int, size: int = 1) -> None:
    rnd = random.Random(seed)
    x0, y0, x1, y1 = box
    for _ in range(n):
        x, y = rnd.randint(x0, x1), rnd.randint(y0, y1)
        c = rnd.choice(colours)
        if size == 1:
            d.point((x, y), fill=c)
        else:
            d.rectangle((x, y, x + size - 1, y + size - 1), fill=c)


def twinkle(d, x: int, y: int, c) -> None:
    d.point((x, y), fill=c)
    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        d.point((x + dx, y + dy), fill=(c[0], c[1], c[2], 150))


def reflect(img: Image.Image, horizon: int, tint, shimmer, seed: int, mix: float = 0.58) -> None:
    """Water below the horizon: the scene above, flipped, tinted and broken up by shimmer lines."""
    above = img.crop((0, max(0, 2 * horizon - H), W, horizon)).transpose(Image.FLIP_TOP_BOTTOM)
    water = Image.new("RGBA", (W, H - horizon), tint)
    flipped = above.resize((W, H - horizon))
    water = Image.blend(flipped, water, mix)
    img.paste(water, (0, horizon))
    d = ImageDraw.Draw(img)
    rnd = random.Random(seed)
    for y in range(horizon + 1, H, 2):
        for _ in range(4 + (y - horizon) // 3):
            x = rnd.randint(0, W)
            d.line([(x, y), (x + rnd.randint(2, 6 + (y - horizon) // 4), y)], fill=shimmer)


# ── the scenes ──────────────────────────────────────────────────────────────

def _meadow(img, d):
    bands(img, ["5fb6ff", "77c4ff", "92d1ff", "acddff", "c6e8ff"], 0, 70)
    d.ellipse((196, 9, 214, 27), fill=hexc("fff1a8"))
    d.ellipse((199, 12, 211, 24), fill=hexc("fff8d2"))
    cloud(d, 22, 14, 34, hexc("ffffff"), hexc("d4e8f7"))
    cloud(d, 92, 24, 24, hexc("ffffff"), hexc("d4e8f7"))
    cloud(d, 148, 10, 40, hexc("ffffff"), hexc("d4e8f7"))
    ridge(d, 66, 6, hexc("8fc7b6"), 3, 0.05)
    ridge(d, 74, 6, hexc("6fbf73"), 5, 0.035)
    ridge(d, 84, 5, hexc("58ad4f"), 8, 0.03)
    d.rectangle((0, 90, W, H), fill=hexc("4c9e3f"))
    for x in range(0, W, 3):
        d.point((x, 90 + (x * 7) % 3), fill=hexc("6cc25a"))
    d.polygon([(118, H), (132, 84), (138, 84), (156, H)], fill=hexc("d9b07a"))
    d.line([(132, 84), (138, 84)], fill=hexc("c49a63"))
    for x, g, r in ((34, 92, 8), (60, 90, 6), (196, 93, 9), (224, 90, 6)):
        round_tree(d, x, g, r, hexc("2f7a36"), hexc("3f9442"), hexc("67b85a"))
    specks(d, 70, (0, 92, W, H - 1), [hexc("ff6b6b"), hexc("ffe066"), hexc("ffffff"), hexc("c77dff")], 11)
    d.line([(84, 30), (86, 29), (88, 30)], fill=hexc("3a3a4a"))
    d.line([(96, 34), (98, 33), (100, 34)], fill=hexc("3a3a4a"))


def _forest(img, d):
    bands(img, ["0f2a24", "153a2f", "1d4a39", "275c45", "336e50"])
    rnd = random.Random(21)
    for layer, (dark, light, base, h) in enumerate(((hexc("2c5e48"), hexc("3b735a"), 70, 34),
                                                    (hexc("21483a"), hexc("2f5d4b"), 82, 44),
                                                    (hexc("153328"), hexc("214a3a"), 98, 58))):
        x = -4 + layer * 5
        while x < W + 8:
            pine(d, x, base + rnd.randint(-2, 2), h + rnd.randint(-6, 6), dark, light)
            x += rnd.randint(9, 15)
    rays = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    r = ImageDraw.Draw(rays)
    for x0 in (40, 95, 150, 205):
        r.polygon([(x0, 0), (x0 + 10, 0), (x0 - 20, H), (x0 - 36, H)], fill=(255, 244, 190, 34))
    img.alpha_composite(rays)
    d.rectangle((0, 98, W, H), fill=hexc("2a2418"))
    d.polygon([(110, H), (122, 96), (130, 96), (146, H)], fill=hexc("6b5537"))
    specks(d, 26, (0, 20, W, 92), [hexc("f4ff9a"), hexc("d7ff6a")], 7)
    for x in (52, 180):
        d.rectangle((x, 96, x + 2, 98), fill=hexc("efe3c4"))
        d.rectangle((x - 2, 94, x + 4, 96), fill=hexc("d9443b"))
        d.point((x, 94), fill=hexc("ffffff"))


def _lakeside(img, d):
    bands(img, ["2b1b4f", "51296b", "8a3a78", "c9506f", "f07b5f", "ffae6b"], 0, 62)
    d.ellipse((112, 44, 138, 70), fill=hexc("ffd48a"))
    d.ellipse((116, 48, 134, 66), fill=hexc("ffe8b8"))
    mountains(d, 62, [(40, 34, 44), (96, 26, 36), (170, 38, 48), (228, 28, 34)], hexc("3d2a5c"), hexc("56407a"),
              snow=hexc("f3e3f0"), snowline=6)
    ridge(d, 62, 2, hexc("2a2045"), 9, 0.08)
    reflect(img, 63, hexc("3a2a66", 255), hexc("ffd2a0", 200), 4)
    d = ImageDraw.Draw(img)
    for x in range(0, 46, 6):
        pine(d, x + 2, 66 + (x % 3), 14 + (x % 5), hexc("1b1830"), hexc("2a2648"))
    for x in range(204, W + 2, 6):
        pine(d, x, 66 + (x % 3), 13 + (x % 4), hexc("1b1830"), hexc("2a2648"))
    d.polygon([(0, 64), (50, 66), (40, 69), (0, 70)], fill=hexc("1d1a34"))
    d.polygon([(W, 64), (198, 66), (210, 69), (W, 70)], fill=hexc("1d1a34"))
    d.rectangle((0, 98, W, H), fill=hexc("1d2a24"))
    rnd = random.Random(44)
    for x in range(0, W, 3):
        d.line([(x, 98), (x + rnd.randint(-1, 1), 98 - rnd.randint(2, 7))], fill=hexc("2f4a32"))
    d.line([(0, 98), (W, 98)], fill=hexc("2a3d2c"))


def _city(img, d):
    bands(img, ["0b0d26", "121640", "1b1f57", "28276a", "3a2c78"], 0, 80)
    specks(d, 60, (0, 0, W, 50), [hexc("ffffff"), hexc("c9d4ff"), hexc("ffe9a8")], 5)
    d.ellipse((24, 10, 40, 26), fill=hexc("f4f1dc"))
    d.ellipse((29, 8, 45, 24), fill=hexc("121640"))
    rnd = random.Random(8)
    for layer, (body, lit, base, lo, hi) in enumerate(((hexc("232655"), hexc("51558f"), 86, 18, 40),
                                                       (hexc("181a3c"), hexc("ffd27a"), 92, 26, 58),
                                                       (hexc("0e0f26"), hexc("ffe9a8"), 98, 16, 42))):
        x = rnd.randint(-6, 0)
        while x < W:
            w, h = rnd.randint(10, 22), rnd.randint(lo, hi)
            d.rectangle((x, base - h, x + w, H), fill=body)
            if layer and rnd.random() < 0.3:
                d.rectangle((x + w // 2, base - h - 6, x + w // 2, base - h), fill=body)
                d.point((x + w // 2, base - h - 7), fill=hexc("ff4d6d"))
            for wy in range(base - h + 3, base - 2, 4):
                for wx in range(x + 2, x + w - 1, 3):
                    if rnd.random() < (0.35 if layer else 0.15):
                        d.rectangle((wx, wy, wx + 1, wy + 1), fill=lit)
            if layer == 1 and rnd.random() < 0.25:
                sign = rnd.choice([hexc("ff4fa3"), hexc("3df5ff"), hexc("b16bff")])
                d.rectangle((x + 2, base - h + 6, x + 4, base - h + 14), fill=sign)
            x += w + rnd.randint(0, 3)
    d.rectangle((0, 98, W, H), fill=hexc("15152b"))
    for x in range(6, W, 24):
        d.line([(x, 92), (x, 98)], fill=hexc("3b3b5e"))
        d.rectangle((x - 1, 91, x + 2, 92), fill=hexc("ffe9a8"))
    for x in range(0, W, 10):
        d.line([(x, 102), (x + 5, 102)], fill=hexc("6b6b8f"))


def _beach(img, d):
    bands(img, ["3d2a7a", "7b3d8f", "c8508a", "f27a72", "ffa86b", "ffd38a"], 0, 60)
    d.ellipse((150, 40, 190, 80), fill=hexc("fff0b0"))
    d.ellipse((156, 46, 184, 74), fill=hexc("fff8d8"))
    reflect(img, 60, hexc("1d5fae", 255), hexc("ffe0a0", 220), 12, mix=0.82)
    d = ImageDraw.Draw(img)
    for y in range(61, 80, 3):
        d.line([(162 - (y - 60), y), (178 + (y - 60), y)], fill=hexc("ffd98a"))
    d.polygon([(0, 84), (60, 80), (140, 84), (W, 80), (W, H), (0, H)], fill=hexc("f2cf8a"))
    d.line([(0, 84), (60, 80), (140, 84), (W, 80)], fill=hexc("fff1c9"))
    specks(d, 50, (0, 86, W, H - 1), [hexc("e0b36a"), hexc("fbe2a8")], 3)

    def palm(x, ground, h, lean):
        for i in range(h):
            d.rectangle((x + int(lean * i * i / h), ground - i, x + int(lean * i * i / h) + 1, ground - i),
                        fill=hexc("3a2440"))
        tx, ty = x + int(lean * h), ground - h
        for ang in (-150, -110, -60, -20, 20, 160, 200):
            a = math.radians(ang)
            for k in range(1, 13):
                px = tx + int(math.cos(a) * k)
                py = ty + int(math.sin(a) * k * 0.6 + (k * k) / 18)
                d.point((px, py), fill=hexc("2a1c36"))
                d.point((px, py + 1), fill=hexc("2a1c36"))
    palm(28, 90, 34, 0.18)
    palm(48, 92, 26, -0.12)
    palm(222, 88, 32, -0.2)
    for x, y in ((110, 22), (122, 18), (210, 26)):
        d.line([(x - 2, y - 1), (x, y), (x + 2, y - 1)], fill=hexc("2a1c36"))


def _sakura(img, d):
    bands(img, ["ffd6e6", "ffe1ec", "ffeaf1", "fff2f6"], 0, 70)
    mountains(d, 72, [(70, 30, 60)], hexc("c9b6d8"), hexc("d9c9e6"), snow=hexc("ffffff"), snowline=8)
    ridge(d, 76, 4, hexc("b8d6a8"), 4, 0.05)
    d.rectangle((0, 84, W, H), fill=hexc("9ccf8f"))
    d.polygon([(100, H), (112, 84), (150, 84), (166, H)], fill=hexc("7fc6e8"))
    for y in range(86, H, 3):
        d.line([(114 - (y - 84) // 2 + 6, y), (124 - (y - 84) // 2 + 6, y)], fill=hexc("bfe6f7"))
    for i in range(46):
        a = math.pi * i / 45
        x, y = 100 + i * 66 / 45, 84 - math.sin(a) * 12
        d.rectangle((int(x), int(y), int(x) + 1, int(y) + 2), fill=hexc("d6453d"))
    for x in range(104, 166, 8):
        y = 84 - math.sin(math.pi * (x - 100) / 66) * 12
        d.line([(x, int(y) - 5), (x, int(y))], fill=hexc("b23a33"))
    d.line([(102, 79), (164, 79)], fill=hexc("00000000"))
    rnd = random.Random(31)

    def blossom_tree(x, ground, r):
        d.line([(x, ground), (x, ground - r)], fill=hexc("5b3a3a"), width=2)
        d.line([(x, ground - r // 2), (x - r // 2, ground - r)], fill=hexc("5b3a3a"))
        d.line([(x, ground - r // 2), (x + r // 2, ground - r - 2)], fill=hexc("5b3a3a"))
        for _ in range(14):
            cx, cy = x + rnd.randint(-r, r), ground - r - rnd.randint(0, r)
            s = rnd.randint(4, 7)
            d.ellipse((cx - s, cy - s // 1.4, cx + s, cy + s // 1.4), fill=rnd.choice([hexc("ff9cc2"), hexc("ffb3d1"),
                                                                                       hexc("ff86b4")]))
        specks(d, 30, (x - r, ground - 2 * r, x + r, ground - r // 2), [hexc("ffd6e6"), hexc("ffffff")], x)
    for x, g, r in ((30, 90, 16), (72, 88, 12), (196, 92, 18), (232, 88, 12)):
        blossom_tree(x, g, r)
    specks(d, 60, (0, 0, W, H - 1), [hexc("ff9cc2"), hexc("ffc2da")], 17, size=2)


def _snowfall(img, d):
    bands(img, ["10183a", "182452", "22336b", "2e4682", "3d5a99"], 0, 76)
    ridge(d, 70, 6, hexc("8aa3d1"), 2, 0.04)
    ridge(d, 80, 5, hexc("b9cbef"), 6, 0.03)
    d.rectangle((0, 88, W, H), fill=hexc("e8f0ff"))
    for x in range(0, W, 4):
        d.point((x, 88 + (x * 5) % 2), fill=hexc("ffffff"))
    d.rectangle((150, 72, 182, 92), fill=hexc("6a3f2a"))
    for y in range(74, 92, 3):
        d.line([(150, y), (182, y)], fill=hexc("553222"))
    d.polygon([(146, 73), (166, 58), (186, 73)], fill=hexc("eef4ff"))
    d.polygon([(148, 74), (166, 61), (184, 74)], fill=hexc("8c5a3c"))
    d.polygon([(146, 73), (166, 58), (186, 73), (184, 70), (166, 57), (148, 70)], fill=hexc("ffffff"))
    d.rectangle((155, 78, 162, 85), fill=hexc("ffd27a"))
    d.rectangle((170, 80, 176, 92), fill=hexc("3a2216"))
    d.rectangle((176, 54, 180, 64), fill=hexc("5a3a2a"))
    for i, (x, y) in enumerate(((178, 50), (180, 45), (177, 40), (181, 35))):
        d.ellipse((x - 2 - i, y - 2 - i, x + 2 + i, y + 2 + i), fill=(200, 210, 230, 160 - i * 30))
    for x, g, h in ((20, 92, 26), (40, 90, 20), (64, 93, 30), (100, 90, 22), (210, 92, 28), (232, 90, 20)):
        pine(d, x, g, h, hexc("1e4a3e"), hexc("2c6253"), snow=hexc("ffffff"))
    specks(d, 140, (0, 0, W, H - 1), [hexc("ffffff"), hexc("dbe6ff")], 23)
    specks(d, 30, (0, 0, W, H - 1), [hexc("ffffff")], 29, size=2)


def _cavern(img, d):
    d.rectangle((0, 0, W, H), fill=hexc("1b1622"))
    rnd = random.Random(41)
    for row, y in enumerate(range(0, 84, 7)):
        off = 0 if row % 2 else 7
        for x in range(-off, W, 14):
            shade = rnd.choice(["2a2333", "2f2738", "262030"])
            d.rectangle((x, y, x + 13, y + 6), fill=hexc(shade))
            d.line([(x, y), (x + 13, y)], fill=hexc("3a3145"))
    d.rectangle((0, 84, W, H), fill=hexc("2d2535"))
    for x in range(0, W, 12):
        d.line([(x, 84), (x, H)], fill=hexc("241d2b"))
        d.line([(x, 84), (x + 11, 84)], fill=hexc("40364c"))
    d.line([(0, 94), (W, 94)], fill=hexc("241d2b"))
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    g = ImageDraw.Draw(glow)
    for x in (40, 210):
        for r, a in ((34, 26), (24, 34), (14, 46)):
            g.ellipse((x - r, 40 - r, x + r, 40 + r), fill=(255, 150, 60, a))
    for cx in (120,):
        for r, a in ((30, 26), (18, 40)):
            g.ellipse((cx - r, 80 - r, cx + r, 80 + r), fill=(120, 200, 255, a))
    img.alpha_composite(glow)
    d = ImageDraw.Draw(img)
    for x in (40, 210):
        d.rectangle((x - 1, 42, x + 1, 54), fill=hexc("5a3a26"))
        d.rectangle((x - 3, 40, x + 3, 42), fill=hexc("7a7a8a"))
        d.polygon([(x - 3, 40), (x, 28), (x + 3, 40)], fill=hexc("ff7a2a"))
        d.polygon([(x - 2, 40), (x, 32), (x + 2, 40)], fill=hexc("ffd23a"))
        d.point((x, 37), fill=hexc("ffffff"))
    for x, h, c, l in ((70, 12, "7a4dff", "b79bff"), (78, 8, "6a3dea", "a98bff"), (176, 14, "3dc2ff", "a8ecff"),
                       (186, 9, "2aa8e6", "8fe0ff")):
        d.polygon([(x - 3, 84), (x, 84 - h), (x + 3, 84)], fill=hexc(c))
        d.line([(x, 84 - h + 1), (x - 1, 83)], fill=hexc(l))
    d.rectangle((108, 70, 132, 84), fill=hexc("7a4a22"))
    d.rectangle((108, 64, 132, 70), fill=hexc("9a5f2c"))
    d.line([(108, 70), (132, 70)], fill=hexc("4a2c12"))
    for x in (108, 131):
        d.line([(x, 64), (x, 84)], fill=hexc("e0b84a"))
    d.line([(108, 64), (132, 64)], fill=hexc("e0b84a"))
    d.rectangle((118, 68, 122, 73), fill=hexc("e0b84a"))
    d.point((120, 71), fill=hexc("4a2c12"))
    specks(d, 10, (110, 58, 130, 66), [hexc("fff1a8"), hexc("ffffff")], 3)
    for x in range(10, W, 30):
        d.polygon([(x, 0), (x + 4, 0), (x + 2, 6 + (x % 5))], fill=hexc("2f2738"))


def _desert(img, d):
    bands(img, ["ff9f5a", "ffb26b", "ffc580", "ffd89a", "ffe9b8"], 0, 70)
    d.rectangle((0, 70, W, 90), fill=hexc("f2b36e"))
    d.ellipse((30, 14, 62, 46), fill=hexc("fff3c4"))
    d.ellipse((34, 18, 58, 42), fill=hexc("fffbe6"))
    ridge(d, 70, 5, hexc("f2b36e"), 4, 0.03)
    for x, h in ((150, 30), (166, 24), (182, 34), (198, 20)):
        d.rectangle((x, 72 - h, x + 7, 74), fill=hexc("d9a066"))
        d.rectangle((x - 1, 72 - h, x + 8, 72 - h + 2), fill=hexc("c48a52"))
        for y in range(72 - h + 5, 72, 5):
            d.line([(x, y), (x + 7, y)], fill=hexc("c48a52"))
    d.rectangle((146, 42, 186, 44), fill=hexc("c48a52"))
    ridge(d, 82, 6, hexc("e8a55a"), 9, 0.025)
    ridge(d, 94, 5, hexc("dd9548"), 12, 0.035)
    d.rectangle((0, 98, W, H), fill=hexc("cf8640"))

    def cactus(x, ground, h):
        d.rectangle((x, ground - h, x + 3, ground), fill=hexc("3f8a4a"))
        d.line([(x + 1, ground - h + 1), (x + 1, ground - 1)], fill=hexc("5aab5e"))
        d.rectangle((x - 4, ground - h + 6, x - 1, ground - h + 8), fill=hexc("3f8a4a"))
        d.rectangle((x - 4, ground - h + 2, x - 3, ground - h + 8), fill=hexc("3f8a4a"))
        d.rectangle((x + 4, ground - h + 9, x + 7, ground - h + 11), fill=hexc("3f8a4a"))
        d.rectangle((x + 6, ground - h + 5, x + 7, ground - h + 11), fill=hexc("3f8a4a"))
    cactus(84, 96, 18)
    cactus(228, 99, 14)
    specks(d, 40, (0, 84, W, H - 1), [hexc("f2b36e"), hexc("b8752f")], 6)


def _starfield(img, d):
    bands(img, ["05030f", "0a0720", "120b33", "1a1045", "221356"])
    neb = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    n = ImageDraw.Draw(neb)
    rnd = random.Random(51)
    for colour, cx, cy, sx, sy, count in (((150, 60, 200), 80, 50, 34, 16, 2600), ((230, 80, 160), 96, 44, 20, 10, 1400),
                                          ((80, 110, 240), 60, 60, 26, 12, 1200)):
        for _ in range(count):
            x, y = int(rnd.gauss(cx, sx)), int(rnd.gauss(cy, sy))
            n.point((x, y), fill=(*colour, rnd.randint(40, 110)))
    img.alpha_composite(neb)
    d = ImageDraw.Draw(img)
    specks(d, 160, (0, 0, W, H - 1), [hexc("ffffff"), hexc("c9d4ff"), hexc("ffe9c8")], 9)
    for x, y in ((30, 20), (120, 12), (200, 80), (160, 30), (60, 88)):
        twinkle(d, x, y, hexc("ffffff"))
    d.ellipse((168, 34, 206, 72), fill=hexc("e07a4a"))
    for y in range(38, 70, 4):
        d.line([(170, y), (204, y)], fill=hexc("c9603a"))
    d.ellipse((168, 34, 206, 72), outline=hexc("00000000"))
    d.ellipse((150, 49, 224, 58), outline=hexc("f2d9a0"))
    d.ellipse((152, 50, 222, 57), outline=hexc("c9a870"))
    d.ellipse((176, 36, 190, 48), fill=hexc("f29a6a"))
    d.ellipse((226, 14, 236, 24), fill=hexc("c9c9d9"))
    d.point((229, 17), fill=hexc("9a9aaa"))


PAINTERS = {"meadow": _meadow, "forest": _forest, "lakeside": _lakeside, "city": _city, "beach": _beach,
            "sakura": _sakura, "snowfall": _snowfall, "cavern": _cavern, "desert": _desert, "starfield": _starfield}


@lru_cache(maxsize=12)
def scene(key: str) -> Image.Image:
    """A background scene at full size (1000×420)."""
    img = Image.new("RGBA", (W, H), (0, 0, 0, 255))
    d = ImageDraw.Draw(img)
    PAINTERS.get(key, _meadow)(img, d)
    return img.resize((W * SCALE, H * SCALE), Image.NEAREST)


# ── frames ──────────────────────────────────────────────────────────────────

C = FS / 2


def at(angle: float, r: float) -> tuple[float, float]:
    return C + math.cos(angle) * r, C + math.sin(angle) * r


def leaf(d, angle: float, r: float, outward: float, colour, light=None) -> None:
    """A little diamond leaf on the ring at `angle`, leaning outward."""
    bx, by = at(angle, r)
    tx, ty = at(angle + outward, r + 5)
    nx, ny = -(ty - by) * 0.35, (tx - bx) * 0.35
    d.polygon([(bx, by), ((bx + tx) / 2 + nx, (by + ty) / 2 + ny), (tx, ty), ((bx + tx) / 2 - nx, (by + ty) / 2 - ny)],
              fill=colour)
    if light is not None:
        d.line([(bx, by), ((bx + tx) / 2, (by + ty) / 2)], fill=light)


def ring(d, r: float, width: int, colour) -> None:
    d.ellipse((C - r - width, C - r - width, C + r + width, C + r + width), outline=colour, width=width)


def heart(d, x: int, y: int, colour, light) -> None:
    rows = ["0110110", "1111111", "1111111", "0111110", "0011100", "0001000"]
    for j, row in enumerate(rows):
        for i, ch in enumerate(row):
            if ch == "1":
                d.point((x + i - 3, y + j - 3), fill=colour)
    d.point((x - 2, y - 2), fill=light)


def star(d, x: int, y: int, colour, size: int = 2) -> None:
    d.point((x, y), fill=colour)
    for k in range(1, size + 1):
        for dx, dy in ((k, 0), (-k, 0), (0, k), (0, -k)):
            d.point((x + dx, y + dy), fill=colour)
    d.point((x + 1, y + 1), fill=colour)
    d.point((x - 1, y - 1), fill=colour)
    d.point((x + 1, y - 1), fill=colour)
    d.point((x - 1, y + 1), fill=colour)


def _laurel(d):
    gold, deep, light, stem = hexc("f2c14e"), hexc("9a6a1c"), hexc("fff1a8"), hexc("b8862c")
    for side in (-1, 1):
        pts = [at(math.radians(90 + side * a), 26) for a in range(12, 172, 4)]
        d.line(pts, fill=stem, width=1)
        for k in range(11):
            a = math.radians(90 + side * (18 + k * 14.5))
            r = 28.2 if k % 2 else 23.8
            cx, cy = at(a, r)
            ta = a + side * math.pi / 2          # leaves point up along the branch
            tx, ty = cx + math.cos(ta) * 3.2, cy + math.sin(ta) * 3.2
            bx, by = cx - math.cos(ta) * 2.4, cy - math.sin(ta) * 2.4
            nx, ny = -math.sin(ta) * 1.6, math.cos(ta) * 1.6
            poly = [(bx, by), (cx + nx, cy + ny), (tx, ty), (cx - nx, cy - ny)]
            d.polygon(poly, fill=gold, outline=deep)
            d.point((cx + math.cos(ta) * 0.8, cy + math.sin(ta) * 0.8), fill=light)
    for dx in (-5, -3, 3, 5):
        d.line([(C, C + 27), (C + dx, C + 31)], fill=hexc("d6453d"), width=2)
    d.rectangle((C - 2, C + 25, C + 1, C + 28), fill=hexc("e85a4f"))


def _vines(d):
    stem, darkleaf, leafc, light = hexc("2f6b2f"), hexc("2f7a36"), hexc("4fae4a"), hexc("8fdc6a")
    ring(d, 25, 2, stem)
    for k in range(24):
        a = math.radians(k * 15)
        leaf(d, a, 26, (0.7 if k % 2 else -0.7), leafc if k % 3 else darkleaf, light)
    for k in range(6):
        x, y = at(math.radians(k * 60 + 20), 28)
        petal = hexc("ffffff") if k % 2 else hexc("ff9cc2")
        for dx, dy in ((0, -1), (1, 0), (0, 1), (-1, 0)):
            d.rectangle((x + dx * 2 - 1, y + dy * 2 - 1, x + dx * 2, y + dy * 2), fill=petal)
        d.point((x, y), fill=hexc("ffd23a"))


def _blossom(d):
    branch = hexc("5b3a3a")
    rnd = random.Random(5)
    for start, end in ((200, 340), (20, 160)):
        pts = [at(math.radians(a), 26 + math.sin(a / 13) * 1.5) for a in range(start, end, 4)]
        d.line(pts, fill=branch, width=2)
    for k in range(16):
        a = math.radians(rnd.uniform(0, 360))
        if 160 < math.degrees(a) % 360 < 200 or math.degrees(a) % 360 > 340 or math.degrees(a) % 360 < 20:
            continue
        x, y = at(a, 26 + rnd.uniform(-1, 3))
        for j in range(5):
            pa = j * 2 * math.pi / 5 + a
            px, py = x + math.cos(pa) * 2.2, y + math.sin(pa) * 2.2
            d.ellipse((px - 1.4, py - 1.4, px + 1.4, py + 1.4), fill=rnd.choice([hexc("ff9cc2"), hexc("ffb3d1")]))
        d.point((x, y), fill=hexc("ffe066"))
    for k in range(8):
        x, y = at(math.radians(rnd.uniform(0, 360)), 30)
        d.point((x, y), fill=hexc("ff86b4"))


def _flames(d):
    rnd = random.Random(9)
    ring(d, 24, 2, hexc("c2361e"))
    for k in range(28):
        a = math.radians(k * 360 / 28)
        top = max(0.0, -math.sin(a))
        length = 4 + 5 * top + rnd.uniform(0, 2.5)
        for colour, scale, wid in ((hexc("d9341e"), 1.0, 0.32), (hexc("ff7a1a"), 0.75, 0.24), (hexc("ffd23a"), 0.45,
                                                                                               0.14)):
            bx1, by1 = at(a - wid, 24)
            bx2, by2 = at(a + wid, 24)
            tx, ty = at(a + rnd.uniform(-0.05, 0.05), 24 + length * scale + 1)
            d.polygon([(bx1, by1), (tx, ty), (bx2, by2)], fill=colour)
    ring(d, 23, 1, hexc("ffb43a"))


def _frost(d):
    ring(d, 24, 3, hexc("7cc8f2"))
    ring(d, 23, 1, hexc("e6f7ff"))
    for k in range(12):
        a = math.radians(k * 30 + 15)
        length = 7 if k % 2 else 4
        bx1, by1 = at(a - 0.09, 26)
        bx2, by2 = at(a + 0.09, 26)
        tx, ty = at(a, 26 + length)
        d.polygon([(bx1, by1), (tx, ty), (bx2, by2)], fill=hexc("bfe8ff"))
        d.line([at(a, 26), (tx, ty)], fill=hexc("ffffff"))
    for k in range(6):
        x, y = at(math.radians(k * 60), 30)
        twinkle(d, int(x), int(y), hexc("ffffff"))


def _crown(d):
    gold, deep, light = hexc("f2c14e"), hexc("a8741f"), hexc("fff1a8")
    ring(d, 24, 4, deep)
    ring(d, 24, 2, gold)
    ring(d, 27, 1, light)
    gems = [hexc("e8384f"), hexc("3d8bff"), hexc("3ddc84"), hexc("b16bff")]
    for k in range(8):
        if k == 6:
            continue
        x, y = at(math.radians(k * 45), 25.5)
        d.rectangle((x - 1, y - 1, x + 1, y + 1), fill=gems[k % 4])
        d.point((x - 1, y - 1), fill=hexc("ffffff"))
    base = C - 28
    d.polygon([(C - 12, base + 6), (C - 12, base - 3), (C - 7, base + 2), (C, base - 6), (C + 7, base + 2),
               (C + 12, base - 3), (C + 12, base + 6)], fill=gold)
    d.line([(C - 12, base + 6), (C + 12, base + 6)], fill=deep)
    d.line([(C - 12, base + 4), (C + 12, base + 4)], fill=light)
    for x, y, g in ((C - 12, base - 4, 0), (C, base - 7, 1), (C + 12, base - 4, 2)):
        d.rectangle((x - 1, y - 1, x + 1, y + 1), fill=gems[g])
    d.rectangle((C - 1, base, C + 1, base + 2), fill=gems[0])


def _hearts(d):
    ring(d, 25, 1, hexc("ff86b4"))
    for k in range(12):
        x, y = at(math.radians(k * 30 - 90), 27)
        colour = hexc("ff4d7a") if k % 2 else hexc("ff9cc2")
        heart(d, int(round(x)), int(round(y)), colour, hexc("ffffff"))


def _starlight(d):
    ring(d, 25, 5, hexc("1b1f57"))
    ring(d, 25, 1, hexc("2e3480"))
    rnd = random.Random(13)
    for _ in range(40):
        x, y = at(math.radians(rnd.uniform(0, 360)), rnd.uniform(21.5, 29.5))
        d.point((x, y), fill=rnd.choice([hexc("ffffff"), hexc("c9d4ff"), hexc("ffe9a8")]))
    for ang in (-60, 30, 150, 230):
        x, y = at(math.radians(ang), 26)
        star(d, int(x), int(y), hexc("ffd23a"), 2)
    for i in range(10):
        x, y = at(math.radians(-110 + i * 4), 31 - i * 0.15)
        d.point((x, y), fill=(255, 240, 200, 255 - i * 22))
    x, y = at(math.radians(-110), 31)
    d.rectangle((x - 1, y - 1, x + 1, y + 1), fill=hexc("ffffff"))


def _crystal(d):
    ring(d, 23, 2, hexc("3d1f6b"))
    rnd = random.Random(17)
    for k in range(15):
        a = math.radians(k * 24 + rnd.uniform(-5, 5))
        length = rnd.uniform(6, 10)
        wid = 0.13
        b1, b2 = at(a - wid, 24), at(a + wid, 24)
        tip = at(a, 24 + length)
        mid1, mid2 = at(a - wid * 0.9, 24 + length * 0.6), at(a + wid * 0.9, 24 + length * 0.6)
        colour = rnd.choice([hexc("9b5cff"), hexc("7a3dea"), hexc("b98bff")])
        d.polygon([b1, mid1, tip, mid2, b2], fill=colour)
        d.line([b1, tip], fill=hexc("e2d2ff"))
    ring(d, 22, 1, hexc("b98bff"))


def _retro(d):
    dark, mid, light = hexc("1a1a2e"), hexc("3a3a5c"), hexc("8a8ab0")
    d.rectangle((0, 0, FS - 1, FS - 1), fill=dark)
    d.rectangle((2, 2, FS - 3, FS - 3), outline=mid, width=2)
    d.rectangle((4, 4, FS - 5, FS - 5), outline=light)
    for x, y in ((3, 3), (FS - 4, 3), (3, FS - 4), (FS - 4, FS - 4)):
        d.rectangle((x - 1, y - 1, x + 1, y + 1), fill=hexc("c9c9e0"))
    d.ellipse((C - 23, C - 23, C + 23, C + 23), outline=light, width=1)
    for i in range(3):
        heart(d, 11 + i * 8, 9, hexc("ff4d6d"), hexc("ffffff"))
    d.rectangle((14, FS - 9, FS - 14, FS - 6), fill=mid)
    d.rectangle((15, FS - 8, FS - 26, FS - 7), fill=hexc("3ddc84"))
    d.rectangle((FS - 11, 6, FS - 7, 12), fill=hexc("ffd23a"))
    d.point((FS - 9, 8), fill=dark)
    d.point((FS - 9, 10), fill=dark)


FRAME_PAINTERS = {"laurel": _laurel, "vines": _vines, "blossom": _blossom, "flames": _flames, "frost": _frost,
                  "crown": _crown, "hearts": _hearts, "starlight": _starlight, "crystal": _crystal, "retro": _retro}


@lru_cache(maxsize=12)
def frame(key: str) -> Image.Image:
    """An avatar frame sprite, scaled up without smoothing (512×512, see-through middle)."""
    img = Image.new("RGBA", (FS, FS), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    FRAME_PAINTERS.get(key, _laurel)(d)
    hole = Image.new("L", (FS, FS), 255)
    ImageDraw.Draw(hole).ellipse((C - 22.5, C - 22.5, C + 22.5, C + 22.5), fill=0)
    alpha = img.split()[3]
    img.putalpha(Image.composite(alpha, Image.new("L", (FS, FS), 0), hole))
    return img.resize((FS * 8, FS * 8), Image.NEAREST)
