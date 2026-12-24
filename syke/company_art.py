"""SYKE Inc.'s paperwork, drawn with Pillow: the employee badge, the payslip and the company memo.

Built on the casino art's canvas and effects (`casino_art`), so it shares the fonts, the neon and the colours.
Every function returns PNG bytes and is safe to run in a worker thread.
"""

from __future__ import annotations

import hashlib
import io
import math
import re
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw

from .casino_art import (CREAM, GOLD, GOLD_DEEP, INK, PINK, PURPLE, WHITE, Canvas, _mini_icon, gradient, neon_text,
                         night_sky, shadow, star, tier_for)

VIOLET = (139, 92, 246)
VIOLET_DEEP = (64, 32, 140)
PLUM = (33, 21, 58)
PAPER = (250, 247, 240)
PAPER_EDGE = (226, 219, 204)
RULE = (214, 206, 190)
MUTED = (110, 100, 128)
GREEN = (30, 150, 96)
RED = (206, 40, 62)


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


def _paste_round(cv: Canvas, im: Image.Image, box, radius: float) -> None:
    x0, y0, x1, y1 = box
    size = (int((x1 - x0) * cv.S), int((y1 - y0) * cv.S))
    im = im.convert("RGBA").resize(size, Image.LANCZOS)
    mask = Image.new("L", size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size[0] - 1, size[1] - 1), radius=int(radius * cv.S), fill=255)
    cv.img.paste(im, tuple(cv.p(x0, y0)), mask)
    cv.d = ImageDraw.Draw(cv.img)


def _barcode(cv: Canvas, x: float, y: float, w: float, h: float, seed: str, colour=INK) -> None:
    digest = hashlib.sha256(seed.encode()).digest()
    bits = "".join(f"{b:08b}" for b in digest)
    step = w / len(bits[:96])
    for i, bit in enumerate(bits[:96]):
        if bit == "1":
            cv.rect((x + i * step, y, x + i * step + step * (1.6 if i % 5 == 0 else 0.9), y + h), fill=colour)


def _signature(cv: Canvas, x: float, y: float, w: float, colour=(40, 30, 90)) -> None:
    pts = []
    for i in range(60):
        t = i / 59
        pts.append((x + t * w, y - math.sin(t * 9.5) * 10 * (1 - t * .6) - math.sin(t * 23) * 3))
    cv.line(pts, fill=colour + (230,), width=2.4)
    cv.line([(x + w * .1, y + 10), (x + w * .95, y + 4)], fill=colour + (200,), width=1.6)


def _stamp(cv: Canvas, cx: float, cy: float, text: str, colour, angle: float = -12, size: float = 30) -> None:
    w = cv.text_width(text, "bold", size) + 44
    h = size * 2.1
    layer = Canvas(w + 20, h + 20, cv.S)
    layer.rrect((10, 10, w + 10, h + 10), 10, outline=colour + (215,), width=4)
    layer.rrect((17, 17, w + 3, h + 3), 7, outline=colour + (170,), width=1.6)
    layer.text(((w + 20) / 2, (h + 20) / 2 + 2), text, "bold", size, fill=colour + (215,))
    rotated = layer.img.rotate(angle, resample=Image.BICUBIC, expand=True)
    cv.img.alpha_composite(rotated, (int(cx * cv.S - rotated.width / 2), int(cy * cv.S - rotated.height / 2)))
    cv.d = ImageDraw.Draw(cv.img)


MARK = Path(__file__).parent / "assets" / "brand" / "syke_mark.png"
MARK_RING = (156, 130, 72)          # the khaki of his hood


@lru_cache(maxsize=8)
def _mark(px: int) -> Image.Image:
    """SYKE's avatar cut into a circle `px` wide, with a soft edge (cached per size)."""
    im = Image.open(MARK).convert("RGBA").resize((px, px), Image.LANCZOS)
    big = Image.new("L", (px * 4, px * 4), 0)
    ImageDraw.Draw(big).ellipse((0, 0, px * 4 - 1, px * 4 - 1), fill=255)
    im.putalpha(big.resize((px, px), Image.LANCZOS))
    return im


def _logo(cv: Canvas, cx: float, cy: float, r: float, ring=MARK_RING) -> None:
    """SYKE Inc.'s mark: SYKE himself, his avatar in a ringed circle."""
    cv.circle(cx, cy, r + 2.5, fill=ring)
    px = int(2 * r * cv.S)
    cv.img.alpha_composite(_mark(px), (int(cx * cv.S - px / 2), int(cy * cv.S - px / 2)))
    cv.d = ImageDraw.Draw(cv.img)


# ── the employee badge ─────────────────────────────────────────────────────

def badge_card(*, name: str, title: str, department: str, cash: int, chips: int, bank: int, rank: int | None,
               employee_no: int, avatar: bytes | None = None, streak: int = 0, eotm: int = 0,
               compact: bool = False) -> bytes:
    if compact:
        from . import compact_art
        return compact_art.badge_card(name=name, title=title, department=department, cash=cash, chips=chips, bank=bank,
                                      rank=rank, employee_no=employee_no, avatar=avatar, streak=streak, eotm=eotm)
    W, H = 1000, 620
    cv = Canvas(W, H)
    night_sky(cv, seed=11)
    net = cash + chips + bank
    clearance, base, accent = tier_for(net)
    x0, y0, x1, y1 = 70, 92, W - 70, H - 28
    # the lanyard and its clip
    cx = W / 2
    cv.polygon([(cx - 62, 0), (cx - 34, 0), (cx - 12, 60), (cx - 40, 60)], fill=VIOLET_DEEP + (255,))
    cv.polygon([(cx + 34, 0), (cx + 62, 0), (cx + 40, 60), (cx + 12, 60)], fill=VIOLET_DEEP + (255,))
    for k in range(0, 60, 12):
        cv.text((cx - 48 + k * .45, k + 6), "S", "bold", 9, fill=(190, 170, 255, 160))
        cv.text((cx + 48 - k * .45, k + 6), "S", "bold", 9, fill=(190, 170, 255, 160))
    shadow(cv, (x0, y0, x1, y1), 28, blur=18, offset=(0, 14), alpha=180)
    cv.rrect((cx - 46, 52, cx + 46, 80), 8, fill=(190, 192, 205), outline=(120, 122, 140), width=1.5)
    cv.rrect((cx - 20, 72, cx + 20, 104), 6, fill=(160, 162, 178), outline=(110, 112, 128), width=1.5)
    # the card
    cv.rrect((x0, y0, x1, y1), 28, fill=PAPER)
    band_h = 108
    band = gradient(int((x1 - x0) * cv.S), int(band_h * cv.S), (92, 50, 200), (48, 22, 108))
    mask = Image.new("L", band.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, band.size[0] - 1, band.size[1] + 40 * cv.S), radius=28 * cv.S,
                                           fill=255)
    cv.img.paste(band, tuple(cv.p(x0, y0)), mask)
    cv.d = ImageDraw.Draw(cv.img)
    cv.rrect((cx - 32, y0 + 14, cx + 32, y0 + 26), 6, fill=(30, 14, 70))          # the slot punched for the clip
    _logo(cv, x0 + 62, y0 + 62, 28, ring=GOLD)
    neon_text(cv, (x0 + 104, y0 + 54), "SYKE INC.", PINK, 34, anchor="lm", glow=7)
    cv.text((x0 + 106, y0 + 86), "EMPLOYEE IDENTIFICATION", "bold", 13, fill=(215, 200, 255), anchor="lm")
    cv.text((x1 - 36, y0 + 52), clearance, "bold", _fit(cv, clearance, "bold", 26, 220), fill=accent, anchor="rm")
    cv.text((x1 - 36, y0 + 82), "CLEARANCE", "medium", 13, fill=(215, 200, 255), anchor="rm")
    # the photo
    px0, py0, ps = x0 + 40, y0 + band_h + 28, 190
    cv.rrect((px0 - 6, py0 - 6, px0 + ps + 6, py0 + ps + 6), 22, fill=base)
    drawn = False
    if avatar:
        try:
            _paste_round(cv, Image.open(io.BytesIO(avatar)), (px0, py0, px0 + ps, py0 + ps), 18)
            drawn = True
        except Exception:
            drawn = False
    if not drawn:
        cv.rrect((px0, py0, px0 + ps, py0 + ps), 18, fill=PLUM)
        cv.text((px0 + ps / 2, py0 + ps / 2 + 4), (name[:1] or "?").upper(), "bold", 92, fill=(205, 189, 255))
    cv.text((px0 + ps / 2, py0 + ps + 30), f"No. {employee_no % 10**10:010d}", "medium", 15, fill=MUTED)
    # who
    tx = px0 + ps + 44
    width = x1 - 40 - tx
    shown = name.upper() if len(name) <= 24 else name.upper()[:23] + "…"
    cv.text((tx, py0 + 18), shown, "bold", _fit(cv, shown, "bold", 42, width), fill=INK, anchor="lm")
    cv.text((tx, py0 + 66), title, "bold", _fit(cv, title, "bold", 28, width), fill=VIOLET, anchor="lm")
    dept_w = cv.text_width(department.upper(), "bold", 14) + 30
    cv.rrect((tx, py0 + 92, tx + dept_w, py0 + 122), 15, fill=(236, 230, 252))
    cv.text((tx + dept_w / 2, py0 + 108), department.upper(), "bold", 14, fill=VIOLET_DEEP)
    extras = []
    if rank:
        extra_rank = f"#{rank} ON THE FORBES LIST"
        extras.append(extra_rank)
    if streak:
        extras.append(f"{streak}-DAY STREAK")
    if extras:
        cv.text((tx + dept_w + 16, py0 + 108), "  •  ".join(extras), "bold", 13, fill=MUTED, anchor="lm")
    # employee of the month stars
    if eotm:
        sx = tx
        for k in range(min(eotm, 6)):
            star(cv, sx + 14 + k * 30, py0 + 152, 12, GOLD)
        cv.text((sx + min(eotm, 6) * 30 + 8, py0 + 153), f"EMPLOYEE OF THE MONTH ×{eotm}", "bold", 14,
                fill=GOLD_DEEP, anchor="lm")
    # money
    row_y = py0 + 186
    cv.line([(tx, row_y - 14), (x1 - 40, row_y - 14)], fill=RULE + (255,), width=1.5)
    col_w = (x1 - 40 - tx) / 3
    for i, (label, value, icon) in enumerate((("SYKEBUCKS", cash, "cash"), ("CREDITS", chips, "chip"),
                                              ("OFFSHORE", bank, "bank"))):
        x = tx + i * col_w
        _mini_icon(cv, icon, x + 15, row_y + 18, 30)
        cv.text((x + 40, row_y + 6), label, "bold", 12, fill=MUTED, anchor="lm")
        value_text = f"{value:,}"
        cv.text((x + 40, row_y + 30), value_text, "bold", _fit(cv, value_text, "bold", 22, col_w - 48), fill=INK,
                anchor="lm")
    # the clearance strip at the bottom
    sy = y1 - 62
    strip = gradient(int((x1 - x0) * cv.S), int(62 * cv.S), base, tuple(max(0, int(c * .55)) for c in base))
    smask = Image.new("L", strip.size, 0)
    ImageDraw.Draw(smask).rounded_rectangle((0, -40 * cv.S, strip.size[0] - 1, strip.size[1] - 1), radius=28 * cv.S,
                                            fill=255)
    cv.img.paste(strip, tuple(cv.p(x0, sy)), smask)
    cv.d = ImageDraw.Draw(cv.img)
    cv.text((x0 + 40, sy + 31), f"NET WORTH  {net:,}", "bold", 22, fill=WHITE, anchor="lm")
    _barcode(cv, x1 - 300, sy + 14, 260, 34, f"{employee_no}{name}", colour=(255, 255, 255, 230))
    return cv.png()


# ── the payslip ────────────────────────────────────────────────────────────

def payslip(*, name: str, title: str, employee_no: int, base: int, streak: int, streak_pay: int, title_mult: float,
            bonus_mult: float, net: int, when: datetime, compact: bool = False) -> bytes:
    if compact:
        from . import compact_art
        return compact_art.payslip(name=name, title=title, employee_no=employee_no, base=base, streak=streak,
                                   streak_pay=streak_pay, title_mult=title_mult, bonus_mult=bonus_mult, net=net,
                                   when=when)
    W, H = 1000, 600
    cv = Canvas(W, H)
    night_sky(cv, seed=5)
    x0, y0, x1, y1 = 60, 34, W - 60, H - 30
    shadow(cv, (x0, y0, x1, y1), 6, blur=16, offset=(0, 12), alpha=170)
    cv.rect((x0, y0, x1, y1), fill=PAPER)
    # perforated top edge
    for k in range(int((x1 - x0) / 22) + 1):
        cv.circle(x0 + 11 + k * 22, y0, 5, fill=(20, 10, 40))
    cv.line([(x0, y0 + 22), (x1, y0 + 22)], fill=RULE + (255,), width=1)
    _logo(cv, x0 + 56, y0 + 72, 26)
    cv.text((x0 + 94, y0 + 60), "SYKE INC. PAYROLL", "bold", 26, fill=INK, anchor="lm")
    cv.text((x0 + 95, y0 + 90), "Pay advice · not a cheque · do not cash at Syke Bank", "medium", 14, fill=MUTED,
            anchor="lm")
    cv.text((x1 - 40, y0 + 60), "PAYSLIP", "bold", 30, fill=VIOLET, anchor="rm")
    cv.text((x1 - 40, y0 + 90), when.strftime("%d %B %Y").lstrip("0"), "medium", 15, fill=MUTED, anchor="rm")
    # the employee
    ey = y0 + 128
    cv.rect((x0 + 36, ey, x1 - 36, ey + 64), fill=(240, 236, 250))
    for i, (label, value) in enumerate((("EMPLOYEE", name), ("TITLE", title), ("EMPLOYEE NO.", f"{employee_no:010d}"))):
        x = x0 + 56 + i * 300
        cv.text((x, ey + 20), label, "bold", 12, fill=MUTED, anchor="lm")
        cv.text((x, ey + 44), value, "bold", _fit(cv, value, "bold", 20, 270), fill=INK, anchor="lm")
    # earnings
    rows = [("Base pay", f"{base:,}")]
    if streak > 1:
        rows.append((f"Loyalty bonus (day {streak} streak)", f"+{streak_pay:,}"))
    rows.append((f"Title multiplier ({title})", f"×{title_mult:g}"))
    if bonus_mult > 1:
        rows.append(("Surprise bonus (company memo)", f"×{bonus_mult:g}"))
    rows.append(("Morale deduction", "0 (this time)"))
    ry = ey + 96
    cv.text((x0 + 56, ry), "EARNINGS", "bold", 13, fill=MUTED, anchor="lm")
    cv.text((x1 - 56, ry), "AMOUNT", "bold", 13, fill=MUTED, anchor="rm")
    ry += 16
    for label, value in rows:
        ry += 34
        cv.text((x0 + 56, ry), label, "medium", 19, fill=INK, anchor="lm")
        cv.text((x1 - 56, ry), value, "bold", 19, fill=INK, anchor="rm")
        cv.line([(x0 + 56, ry + 17), (x1 - 56, ry + 17)], fill=RULE + (255,), width=1)
    # net pay
    ny = y1 - 92
    cv.rect((x0 + 36, ny, x1 - 36, y1 - 26), fill=(30, 16, 64))
    cv.text((x0 + 60, ny + 34), "NET PAY", "bold", 16, fill=(205, 189, 255), anchor="lm")
    neon_text(cv, (x0 + 170, ny + 33), f"{net:,}", (94, 240, 200), 38, anchor="lm", glow=6, core=(230, 255, 248))
    cv.text((x0 + 172 + cv.text_width(f"{net:,}", "bold", 38) + 12, ny + 38), "SYKEBUCKS", "bold", 14,
            fill=(205, 189, 255), anchor="lm")
    _signature(cv, x1 - 250, ny + 30, 150, colour=(220, 210, 255))
    cv.text((x1 - 60, ny + 50), "SYKE, CEO", "bold", 12, fill=(205, 189, 255), anchor="rm")
    return cv.png()


# ── the company memo ───────────────────────────────────────────────────────

STAMPS = {  # kind: (stamp text, colour)
    "bonus": ("APPROVED", GREEN),
    "pizza": ("FREE FOOD", (214, 110, 20)),
    "fun": ("MANDATORY", RED),
    "audit": ("UNDER AUDIT", RED),
    "restructure": ("RESTRUCTURED", (90, 60, 200)),
    "market": ("MARKET UPDATE", (24, 120, 190)),
    "ipo": ("IPO", GREEN),
    "crash": ("CRASH", RED),
    "quiz": ("ALL HANDS", (90, 60, 200)),
    "eotm": ("EMPLOYEE OF THE MONTH", GOLD_DEEP),
}
TIMESTAMP = re.compile(r"<t:(\d+)(?::[a-zA-Z])?>")


def plain(text: str, when: datetime | None = None) -> str:
    """Discord markdown to plain words: no bold markers, readable times, no raw mentions."""
    tz = when.tzinfo if when is not None else None

    def clock(m: re.Match) -> str:
        return datetime.fromtimestamp(int(m.group(1)), tz).strftime("%H:%M")

    text = TIMESTAMP.sub(clock, text)
    text = re.sub(r"<@&\d+>", "the role", text)
    text = re.sub(r"<@!?\d+>", "a colleague", text)
    text = re.sub(r"<#\d+>", "the channel", text)
    return text.replace("**", "").replace("__", "").replace("`", "")


def memo_card(*, title: str, kind: str, text: str, when: datetime, compact: bool = False) -> bytes:
    if compact:
        from . import compact_art
        return compact_art.memo_card(title=title, kind=kind, text=text, when=when)
    W = 1000
    body = plain(text, when)
    measure = Canvas(10, 10, 1)
    size = 21
    lines = _wrap(measure, body, "medium", size, W - 340)
    while len(lines) > 9 and size > 15:
        size -= 1
        lines = _wrap(measure, body, "medium", size, W - 340)
    lines = lines[:11]
    H = int(max(560, 330 + len(lines) * size * 1.5 + 150))
    cv = Canvas(W, H)
    cv.img.alpha_composite(gradient(*cv.img.size, (44, 28, 22), (26, 16, 12)))         # the CEO's desk
    x0, y0, x1, y1 = 120, 30, W - 120, H - 24
    shadow(cv, (x0, y0, x1, y1), 4, blur=18, offset=(6, 14), alpha=190)
    cv.rect((x0, y0, x1, y1), fill=PAPER)
    cv.rect((x0, y0, x1, y0 + 10), fill=VIOLET)
    _logo(cv, x0 + 58, y0 + 66, 26)
    cv.text((x0 + 96, y0 + 56), "SYKE INC.", "bold", 28, fill=INK, anchor="lm")
    cv.text((x0 + 97, y0 + 84), "Office of the Chief Executive", "medium", 14, fill=MUTED, anchor="lm")
    cv.text((x1 - 40, y0 + 62), "INTERNAL MEMO", "bold", 20, fill=VIOLET, anchor="rm")
    fields = [("TO", "All employees"), ("FROM", "SYKE, CEO"), ("DATE", when.strftime("%d %B %Y, %H:%M").lstrip("0")),
              ("RE", title)]
    fy = y0 + 122
    for label, value in fields:
        cv.text((x0 + 44, fy), f"{label}:", "bold", 16, fill=MUTED, anchor="lm")
        cv.text((x0 + 120, fy), value, "bold" if label == "RE" else "medium",
                _fit(cv, value, "bold", 18, x1 - x0 - 180), fill=INK, anchor="lm")
        fy += 30
    cv.line([(x0 + 44, fy - 6), (x1 - 44, fy - 6)], fill=INK + (255,), width=2)
    by = fy + 26
    for line in lines:
        cv.text((x0 + 48, by), line, "medium", size, fill=(40, 34, 52), anchor="lm")
        by += size * 1.5
    _signature(cv, x0 + 50, y1 - 70, 170)
    cv.text((x0 + 50, y1 - 36), "SYKE, Chief Executive Officer", "bold", 14, fill=MUTED, anchor="lm")
    stamp, colour = STAMPS.get(kind, ("MEMO", (90, 60, 200)))
    _stamp(cv, x1 - 170, y1 - 80, stamp, colour, size=24 if len(stamp) < 14 else 18)
    if kind == "pizza":                 # a grease ring, for authenticity
        cv.circle(x1 - 90, y0 + 150, 44, outline=(205, 170, 120, 120), width=6)
    return cv.png()
