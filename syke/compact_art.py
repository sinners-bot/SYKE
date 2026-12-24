"""SYKE Inc.'s pictures as wide, low banners: the same art about half as tall, so a casino round, a badge or a
memo doesn't fill the chat.

Servers choose on the dashboard (economy config `compact`, on unless they turn it off). The full-size renderers in
`casino_art` and `company_art` take `compact=True` and hand over to the functions here, so callers never import
this module themselves. Everything returns PNG bytes and is safe to run in a worker thread.
"""

from __future__ import annotations

import io
import random
from datetime import datetime
from functools import lru_cache

from PIL import Image, ImageDraw

from . import casino_art as art
from . import company_art as paper
from .casino_art import (BRAND_SIGN, CYAN, FELT_IN, FELT_OUT, GOLD, GOLD_DEEP, INK, LOSS, OUTCOME_STYLE, PINK, PUSH,
                         WHITE, WIN, Canvas, betting_circle, chip_stack, fit, glow_shape, gradient, neon_text,
                         night_sky, pill, place_card, radial, shadow, short, slot_symbol, star)
from .cardgames import hand_value

BAR = 44                     # height of the slim sign strip across the top
SUBTLE = (200, 190, 230)
LABEL = (195, 182, 222)


def sign(cv: Canvas, title: str, right: str = "") -> None:
    """The neon sign strip, slimmed down: brand, game and a note on the right."""
    cv.rect((0, 0, cv.w, BAR), fill=(8, 4, 16, 235))
    cv.line([(0, BAR), (cv.w, BAR)], fill=GOLD_DEEP + (255,), width=1.5)
    neon_text(cv, (20, BAR / 2), BRAND_SIGN, PINK, 20, anchor="lm", glow=6)
    x = 20 + cv.text_width(BRAND_SIGN, "bold", 20) + 18
    cv.circle(x - 9, BAR / 2, 2.6, fill=GOLD)
    cv.text((x, BAR / 2 + 1), title, "bold", 16, fill=GOLD, anchor="lm")
    if right:
        cv.text((cv.w - 20, BAR / 2 + 1), right, "medium", 13, fill=SUBTLE, anchor="rm")


def _panel(cv: Canvas, box, r: float = 18) -> None:
    cv.rrect(box, r, fill=(12, 5, 20, 230), outline=GOLD_DEEP, width=2)


def _gold_frame(cv: Canvas, box, r: float) -> None:
    x0, y0, x1, y1 = box
    frame = gradient(int((x1 - x0) * cv.S), int((y1 - y0) * cv.S), (255, 226, 130), GOLD_DEEP)
    mask = Image.new("L", frame.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, frame.size[0] - 1, frame.size[1] - 1), radius=int(r * cv.S),
                                           fill=255)
    cv.img.paste(frame, tuple(cv.p(x0, y0)), mask)
    cv.d = ImageDraw.Draw(cv.img)


# ── slots ──────────────────────────────────────────────────────────────────

def slots_machine(reels: list[str], *, bet: int, won: int, multiplier: int, seed: int = 0) -> bytes:
    W, H = 1200, 360
    cv = Canvas(W, H)
    night_sky(cv, seed=11)
    sign(cv, "THE VENDING MACHINE", "3 REELS  •  1 LINE")
    # the cabinet, turned on its side: a gold frame around the reels
    cx0, cy0, cx1, cy1 = 24, BAR + 16, 724, H - 18
    shadow(cv, (cx0, cy0, cx1, cy1), 26, blur=14, offset=(0, 10), alpha=180)
    _gold_frame(cv, (cx0, cy0, cx1, cy1), 26)
    cv.rrect((cx0 + 10, cy0 + 10, cx1 - 10, cy1 - 10), 18, fill=(70, 12, 50))
    bulbs = cv.sub((cx0, cy0, cx1, cy1), pad=10)
    for side in (cx0 + 19, cx1 - 19):
        for i in range(7):
            y = cy0 + 26 + i * (cy1 - cy0 - 52) / 6
            bulbs.circle(side, y, 4, fill=((255, 236, 150) if i % 2 == 0 else PINK) + (255,))
    cv.blur_over(bulbs, 4)
    cv.over(bulbs)
    rx0, ry0, rx1, ry1 = cx0 + 40, cy0 + 22, cx1 - 40, cy1 - 22
    cv.rrect((rx0 - 8, ry0 - 8, rx1 + 8, ry1 + 8), 16, fill=(16, 6, 22), outline=GOLD_DEEP, width=2)
    rw = (rx1 - rx0 - 2 * 12) / 3
    rng = random.Random(hash(tuple(reels)) ^ seed)
    from .economy import SLOT_SYMBOLS  # local import: economy imports the art modules
    mid = (ry0 + ry1) / 2
    span = (ry1 - ry0) / 3
    for i, sym in enumerate(reels):
        x0 = rx0 + i * (rw + 12)
        reel = cv.sub((x0, ry0, x0 + rw, ry1))
        cyl, shade, mask = art._reel_parts(reel.img.size, cv.S)
        reel.img.alpha_composite(cyl)
        for k, (yc, symbol) in enumerate([(mid - span * 1.05, rng.choice(SLOT_SYMBOLS)), (mid, sym),
                                          (mid + span * 1.05, rng.choice(SLOT_SYMBOLS))]):
            slot_symbol(reel, symbol, x0 + rw / 2, yc, span * (.9 if k == 1 else .78))
        reel.img.alpha_composite(shade)
        reel.img.putalpha(Image.composite(reel.img.getchannel("A"), Image.new("L", mask.size, 0), mask))
        cv.over(reel)
    glow_shape(cv, (rx0 - 4, mid - 3, rx1 + 4, mid + 3), 5,
               lambda g: g.line([(rx0 - 4, mid), (rx1 + 4, mid)], fill=PINK + (255,), width=4))
    cv.line([(rx0 - 4, mid), (rx1 + 4, mid)], fill=(255, 170, 215, 230), width=1.6)
    # the result, beside the machine
    px0, py0, px1, py1 = 748, cy0, W - 24, cy1
    _panel(cv, (px0, py0, px1, py1), 20)
    mx = (px0 + px1) / 2
    if won > bet:
        neon_text(cv, (mx, py0 + 52), "BIG WIN" if multiplier >= 12 else "WINNER", WIN, 38, glow=9)
        cv.text((mx, py0 + 108), f"+{won - bet:,}", "bold", 34, fill=WHITE)
    elif won == bet:
        neon_text(cv, (mx, py0 + 52), "PUSH", PUSH, 38, glow=6)
        cv.text((mx, py0 + 108), "BET RETURNED", "bold", 22, fill=SUBTLE)
    else:
        neon_text(cv, (mx, py0 + 52), "NO WIN", LOSS, 36, glow=6)
        cv.text((mx, py0 + 108), f"-{bet:,}", "bold", 32, fill=(230, 200, 210))
    cv.line([(px0 + 30, py0 + 148), (px1 - 30, py0 + 148)], fill=GOLD_DEEP + (160,), width=1.2)
    for x, label, value, colour in ((px0 + (px1 - px0) * .28, "BET", f"{bet:,}", WHITE),
                                    (px0 + (px1 - px0) * .72, "PAYS", f"×{multiplier}" if multiplier else "—", GOLD)):
        cv.text((x, py0 + 178), label, "medium", 15, fill=LABEL)
        cv.text((x, py0 + 214), value, "bold", fit(cv, value, "bold", (px1 - px0) * .4, 28), fill=colour)
    return cv.png()


# ── roulette ───────────────────────────────────────────────────────────────

def roulette_wheel(number: int, *, space: str, bet: int, won: int, red: set[int]) -> bytes:
    W, H = 1200, 380
    cv = Canvas(W, H)
    night_sky(cv, seed=5)
    sign(cv, "THE PERFORMANCE WHEEL", "SINGLE ZERO")
    art.wheel(cv, 200, 218, 144, number, red)
    colour = (24, 160, 80) if number == 0 else ((214, 28, 48) if number in red else (30, 28, 36))
    nx, ny = 476, 196
    glow_shape(cv, (nx - 80, ny - 80, nx + 80, ny + 80), 20, lambda g: g.circle(nx, ny, 70, fill=colour + (255,)))
    cv.circle(nx, ny, 66, fill=colour, outline=GOLD, width=3.5)
    cv.text((nx, ny + 2), str(number), "bold", 62, fill=WHITE)
    name = "GREEN" if number == 0 else ("RED" if number in red else "BLACK")
    tags = [name] if number == 0 else [name, "EVEN" if number % 2 == 0 else "ODD",
                                       "LOW" if number <= 18 else "HIGH"]
    cv.text((nx, ny + 100), "  •  ".join(tags), "bold", 15, fill=(230, 222, 245))
    px0, py0, px1, py1 = 640, BAR + 30, W - 24, H - 30
    _panel(cv, (px0, py0, px1, py1))
    mx = (px0 + px1) / 2
    cv.text((mx, py0 + 40), f"YOUR BET  •  {space.upper()}", "medium", 16, fill=LABEL)
    cv.text((mx, py0 + 80), f"{bet:,} CHIPS", "bold", 26, fill=WHITE)
    cv.line([(px0 + 40, py0 + 118), (px1 - 40, py0 + 118)], fill=GOLD_DEEP + (160,), width=1.2)
    if won > bet:
        neon_text(cv, (mx, py0 + 178), f"WIN  +{won - bet:,}", WIN, 40, glow=9)
    else:
        neon_text(cv, (mx, py0 + 178), f"LOSE  -{bet:,}", LOSS, 38, glow=7)
    return cv.png()


# ── coin toss ──────────────────────────────────────────────────────────────

def coin_flip(result: str, *, pick: str, bet: int, won: int) -> bytes:
    W, H = 1000, 280
    cv = Canvas(W, H)
    night_sky(cv, seed=3)
    sign(cv, "COIN TOSS", "PAYS 1.95×")
    cx, cy, r = 190, 162, 94
    glow_shape(cv, (cx - r - 20, cy - r - 20, cx + r + 20, cy + r + 20), 26,
               lambda g: g.circle(cx, cy, r + 10, fill=GOLD + (110,)))
    art.coin(cv, cx, cy, r, result)
    mx = 650
    neon_text(cv, (mx, 102), result.upper(), GOLD, 50, glow=10)
    cv.text((mx, 150), f"YOU CALLED {pick.upper()}", "medium", 17, fill=(205, 192, 230))
    if won > 0:
        neon_text(cv, (mx, 204), f"+{won - bet:,}", WIN, 40, glow=9)
        cv.text((mx, 246), "CHIPS WON", "bold", 15, fill=(205, 240, 215))
    else:
        neon_text(cv, (mx, 204), f"-{bet:,}", LOSS, 40, glow=7)
        cv.text((mx, 246), "CHIPS LOST", "bold", 15, fill=(245, 205, 215))
    return cv.png()


# ── hi-lo (stock tip) ──────────────────────────────────────────────────────

def hilo_table(game, *, higher_mult: float, lower_mult: float) -> bytes:
    W, H = 1200, 380
    cv = Canvas(W, H)
    cv.img.alpha_composite(radial(*cv.img.size, (36, 30, 96), (10, 6, 30)))
    sign(cv, "STOCK TIP", "ACES HIGH  •  TIES LOSE")
    foot = H - 40
    # the card in play
    cw = 160
    ch = cw * 1.4
    cx0, cy0 = W / 2 - cw / 2, BAR + 22
    gbox = (cx0 - 8, cy0 - 8, cx0 + cw + 8, cy0 + ch + 8)
    gcol = (CYAN if not game.done else (WIN if game.won else LOSS)) + (150,)
    glow_shape(cv, gbox, 18, lambda g: g.rrect(gbox, 20, fill=gcol))
    place_card(cv, game.current, cx0, cy0, cw)
    # left: what came before
    history = game.cards[:-1][-7:]
    cv.text((40, BAR + 28), "PREVIOUS", "bold", 13, fill=(180, 170, 220), anchor="lm")
    if history:
        for i, c in enumerate(history):
            place_card(cv, c, 40 + i * 44, BAR + 44, 56)
    else:
        cv.text((40, BAR + 70), "First card of the round", "medium", 14, fill=(150, 140, 190), anchor="lm")
    # right: the multiplier
    mx0, mx1 = W - 420, W - 40
    _panel(cv, (mx0, BAR + 22, mx1, BAR + 112), 18)
    cv.text(((mx0 + mx1) / 2, BAR + 46), "MULTIPLIER", "medium", 14, fill=LABEL)
    neon_text(cv, ((mx0 + mx1) / 2, BAR + 84), f"×{game.multiplier:.2f}", GOLD, 32, glow=8)
    if not game.done:
        grey = (90, 90, 110)
        for (x0, x1), label, mult, colour in (((40, 420), "HIGHER", higher_mult, WIN),
                                              ((mx0, mx1), "LOWER", lower_mult, PINK)):
            on = mult > 0
            y0, y1 = BAR + 130, foot - 14
            cv.rrect((x0, y0, x1, y1), 18, fill=(12, 6, 26, 230), outline=colour if on else grey, width=2.5)
            ax, ay = x0 + 46, (y0 + y1) / 2
            tip = (ax, ay - 16) if label == "HIGHER" else (ax, ay + 16)
            base_y = ay + 9 if label == "HIGHER" else ay - 9
            cv.polygon([tip, (ax - 18, base_y), (ax + 18, base_y)], fill=colour if on else grey)
            cv.text((ax + 40, ay - 13), label, "bold", 22, fill=WHITE if on else (120, 120, 140), anchor="lm")
            cv.text((ax + 40, ay + 17), f"PAYS ×{mult:.2f}" if on else "NOT POSSIBLE", "bold", 15,
                    fill=GOLD if on else (120, 120, 140), anchor="lm")
        cv.rect((0, foot, W, H), fill=(6, 4, 12, 215))
        cv.text((W / 2, foot + 20), f"BET {game.bet:,}  •  CASH OUT NOW FOR {int(game.bet * game.multiplier):,}",
                "bold", 16, fill=(225, 220, 245))
    else:
        cv.rect((0, foot, W, H), fill=(6, 4, 12, 225))
        if game.won:
            neon_text(cv, (W / 2, foot + 20), f"CASHED OUT  +{game.payout - game.bet:,}", WIN, 22, glow=7)
        else:
            neon_text(cv, (W / 2, foot + 20), f"WRONG CALL  -{game.bet:,}", LOSS, 22, glow=7)
    return cv.png()


# ── blackjack ──────────────────────────────────────────────────────────────

@lru_cache(maxsize=2)
def _felt(W: int, H: int, S: int) -> Image.Image:
    cv = Canvas(W, H, S)
    cv.img.alpha_composite(radial(*cv.img.size, FELT_IN, FELT_OUT))
    cv.line([(W / 2, BAR + 30), (W / 2, H - 58)], fill=GOLD + (45,), width=1.2)
    return cv.img


def blackjack_table(game, *, player_name: str = "You", shoe_left: int | None = None,
                    reveal: bool | None = None) -> bytes:
    """A blackjack round side by side: the dealer on the left, your hand(s) on the right."""
    W, H = 1200, 370
    cv = Canvas(W, H)
    cv.img.alpha_composite(_felt(W, H, cv.S))
    sign(cv, "BLACKJACK VS THE BOARD", f"6 DECKS  •  {shoe_left} CARDS IN SHOE" if shoe_left is not None else "6 DECKS")
    done = game.phase == "done"
    show_hole = done if reveal is None else reveal
    top = BAR + 50
    # the dealer
    dealer = list(game.dealer)
    dw = 92
    dx = dw * .6
    n = len(dealer)
    x0 = W / 4 - (dw + dx * max(0, n - 1)) / 2
    cv.text((W / 4, BAR + 26), "DEALER", "bold", 16, fill=(232, 246, 236, 230))
    for i, c in enumerate(dealer):
        place_card(cv, c if (i != 1 or show_hole) else None, x0 + i * dx, top, dw)
    if dealer:
        total = hand_value(dealer)[0]
        if show_hole:
            label = "BLACKJACK" if (len(dealer) == 2 and total == 21) else art._total_label(dealer)
        else:
            label = "A" if dealer[0].rank == "A" else str(dealer[0].value)
        bust = show_hole and total > 21
        pill(cv, W / 4, top + dw * 1.4 + 26, label + (" BUST" if bust else ""), LOSS if bust else (8, 30, 20), 18)
    if game.insurance_bet:
        ix, iy = 70, top + 70
        betting_circle(cv, ix, iy, 24)
        chip_stack(cv, ix, iy + 5, game.insurance_bet, r=17)
        cv.text((ix, iy + 42), "INSURANCE", "bold", 11, fill=GOLD)
    # the player
    hands = game.hands
    count = len(hands)
    pw = {1: 96, 2: 84, 3: 70, 4: 60}[count]
    ph = pw * 1.4
    slot = (W / 2) / count
    cv.text((W * .75, BAR + 26), player_name.upper()[:24], "bold", 16, fill=(232, 246, 236, 230))
    for i, hand in enumerate(hands):
        cx = W / 2 + slot * i + slot / 2
        cards = hand.cards
        k = len(cards)
        room = slot - 28
        pdx = min(pw * .55, (room - pw) / max(1, k - 1)) if k > 1 else 0
        span = pw + pdx * max(0, k - 1)
        hx0 = cx - span / 2
        if not done and game.phase == "player" and i == game.active:
            box = (hx0 - 9, top - 9, hx0 + span + 9, top + ph + 9)
            glow_shape(cv, box, 7, lambda g, b=box: g.rrect(b, 14, outline=CYAN + (255,), width=4))
            cv.rrect(box, 14, outline=CYAN + (235,), width=1.8)
        for j, c in enumerate(cards):
            place_card(cv, c, hx0 + j * pdx, top, pw)
        if cards:
            label = "BLACKJACK" if hand.blackjack else art._total_label(cards)
            pill(cv, cx, top + ph + 26, label, LOSS if hand.busted else (8, 30, 20), 18 if count < 3 else 14)
        tags = [f"BET {short(hand.bet)}"]
        if hand.doubled:
            tags.append("DOUBLED")
        if count > 1:
            tags.append(f"HAND {i + 1}")
        if done and hand.outcome:
            text, bg, fg = OUTCOME_STYLE[hand.outcome]
            pill(cv, cx, top + ph + 60, text, bg, 18 if count < 3 else 14, text_colour=fg)
        cv.text((cx, top + ph + (88 if done and hand.outcome else 58)), "  •  ".join(tags), "medium",
                14 if count < 3 else 11, fill=(225, 242, 230, 215))
    # the status bar
    cv.rect((0, H - 40, W, H), fill=(6, 4, 12, 230))
    cv.line([(0, H - 40), (W, H - 40)], fill=GOLD_DEEP + (255,), width=1.5)
    cv.text((20, H - 19), "BLACKJACK PAYS 3 TO 2", "bold", 11, fill=GOLD + (170,), anchor="lm")
    cv.text((W - 20, H - 19), "DEALER STANDS ON 17", "bold", 11, fill=GOLD + (170,), anchor="rm")
    if done:
        net = game.net
        if net > 0:
            text, colour = f"YOU WIN  +{net:,}", WIN
        elif net == 0:
            text, colour = "PUSH  —  BET RETURNED", PUSH
        else:
            text, colour = f"DEALER WINS  {net:,}", LOSS
        neon_text(cv, (W / 2, H - 20), text, colour, 24, glow=7)
    else:
        hint = ("INSURANCE?  DEALER SHOWS AN ACE" if not game.even_money else "EVEN MONEY?") \
            if game.phase == "insurance" else f"{player_name.upper()} TO ACT"
        cv.text((W / 2, H - 19), hint, "bold", 18, fill=(225, 220, 245))
    return cv.png()


# ── the subsidiaries map ───────────────────────────────────────────────────

def _shop(cv: Canvas, x, y, w, h, store: dict) -> None:
    colour = tuple(store["colour"])
    owned = store.get("owner") is not None
    shadow(cv, (x, y, x + w, y + h), 12, blur=6, offset=(0, 4), alpha=160)
    cv.paste(art._facade(int(w), int(h), cv.S), x, y)
    sx0, sy0, sx1, sy1 = x + 8, y + 8, x + w - 8, y + 42
    cv.rrect((sx0, sy0, sx1, sy1), 8, fill=(10, 4, 14, 235))
    glow_shape(cv, (sx0, sy0, sx1, sy1), 4, lambda g: g.rrect((sx0, sy0, sx1, sy1), 8, outline=colour + (255,),
                                                              width=3))
    cv.rrect((sx0, sy0, sx1, sy1), 8, outline=tuple(min(255, c + 70) for c in colour), width=1.2)
    name = store["name"].upper()
    lit = colour if owned else tuple(int(c * .75) for c in colour)
    neon_text(cv, ((sx0 + sx1) / 2, (sy0 + sy1) / 2 + 1), name, lit, fit(cv, name, "bold", sx1 - sx0 - 14, 19),
              glow=4 if owned else 2)
    wx0, wy0, wx1, wy1 = x + 12, y + 50, x + w - 12, y + h - 60
    if owned:
        cv.img.alpha_composite(gradient(int((wx1 - wx0) * cv.S), int((wy1 - wy0) * cv.S), (255, 206, 128),
                                        (168, 82, 40)), tuple(cv.p(wx0, wy0)))
    else:
        cv.rect((wx0, wy0, wx1, wy1), fill=(26, 18, 30))
    cv.rect((wx0, wy0, wx1, wy1), outline=(20, 12, 18), width=2)
    dw = (wx1 - wx0) * .24
    cv.rect(((wx0 + wx1) / 2 - dw / 2, wy0 + 6, (wx0 + wx1) / 2 + dw / 2, wy1),
            fill=(30, 16, 22) if owned else (14, 8, 16), outline=(12, 6, 10), width=1.5)
    if not owned:
        px, py = (wx0 + wx1) / 2, (wy0 + wy1) / 2
        cv.rrect((px - 36, py - 11, px + 36, py + 10), 3, fill=(232, 36, 54), outline=WHITE, width=1.2)
        cv.text((px, py), "FOR SALE", "bold", 10, fill=WHITE)
    iy = y + h - 54
    cv.rrect((x + 6, iy, x + w - 6, y + h - 6), 8, fill=(8, 4, 12, 225))
    if owned:
        who = store["owner"][:18]
        cv.text((x + 14, iy + 15), who, "bold", fit(cv, who, "bold", w - 84, 15), fill=WHITE, anchor="lm")
        for k in range(5):
            star(cv, x + w - 62 + k * 11, iy + 15, 4.5, GOLD if k < store["level"] else (70, 60, 80))
        cv.text((x + 14, iy + 35), f"+{store['income']:,} / HR", "medium", 13, fill=(160, 240, 190), anchor="lm")
    else:
        cv.text((x + 14, iy + 15), f"{store['price']:,}", "bold", 16, fill=GOLD, anchor="lm")
        cv.text((x + 14, iy + 35), f"EARNS {store['income']:,} / HR", "medium", 12, fill=(200, 190, 220),
                anchor="lm")


def strip_map(stores: list[dict]) -> bytes:
    """The subsidiaries as two rows of shopfronts."""
    cols, gap, margin, th = 6, 12, 16, 186
    W = 1200
    H = int(BAR + 14 + 2 * th + gap + 14)
    cv = Canvas(W, H)
    night_sky(cv, seed=21)
    sign(cv, "SUBSIDIARIES", f"{sum(1 for s in stores if s.get('owner'))} / {len(stores)} OWNED")
    tw = (W - 2 * margin - (cols - 1) * gap) / cols
    tiles = list(stores) + [None]
    for i, store in enumerate(tiles[:cols * 2]):
        x = margin + (i % cols) * (tw + gap)
        y = BAR + 14 + (i // cols) * (th + gap)
        if store is None:      # the company's own sign fills the last lot
            box = (x + 10, y + 10, x + tw - 10, y + th - 10)
            glow_shape(cv, box, 12, lambda g, b=box: g.rrect(b, 16, outline=PINK + (200,), width=3))
            cv.rrect(box, 16, outline=(255, 150, 205, 220), width=1.4)
            neon_text(cv, (x + tw / 2, y + th / 2 - 22), BRAND_SIGN, PINK, 26, glow=8)
            for k in range(3):
                star(cv, x + tw / 2 - 22 + k * 22, y + th / 2 + 10, 6, GOLD)
            cv.text((x + tw / 2, y + th / 2 + 38), "OWN A PIECE OF IT", "bold", 11, fill=(225, 214, 245))
            continue
        _shop(cv, x, y, tw, th, store)
    return cv.png()


# ── the employee badge ─────────────────────────────────────────────────────

def badge_card(*, name: str, title: str, department: str, cash: int, chips: int, bank: int, rank: int | None,
               employee_no: int, avatar: bytes | None = None, streak: int = 0, eotm: int = 0) -> bytes:
    W, H = 1000, 300
    cv = Canvas(W, H)
    night_sky(cv, seed=11)
    net = cash + chips + bank
    clearance, base, accent = art.tier_for(net)
    x0, y0, x1, y1 = 24, 18, W - 24, H - 18
    shadow(cv, (x0, y0, x1, y1), 22, blur=14, offset=(0, 10), alpha=180)
    cv.rrect((x0, y0, x1, y1), 22, fill=paper.PAPER)
    band_h = 56
    band = gradient(int((x1 - x0) * cv.S), int(band_h * cv.S), (92, 50, 200), (48, 22, 108))
    mask = Image.new("L", band.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, band.size[0] - 1, band.size[1] + 40 * cv.S), radius=22 * cv.S,
                                           fill=255)
    cv.img.paste(band, tuple(cv.p(x0, y0)), mask)
    cv.d = ImageDraw.Draw(cv.img)
    paper._logo(cv, x0 + 36, y0 + band_h / 2, 18, ring=GOLD)
    neon_text(cv, (x0 + 64, y0 + 23), BRAND_SIGN, PINK, 22, anchor="lm", glow=5)
    cv.text((x0 + 65, y0 + 43), "EMPLOYEE IDENTIFICATION", "bold", 10, fill=(215, 200, 255), anchor="lm")
    cv.text((x1 - 26, y0 + 23), clearance, "bold", paper._fit(cv, clearance, "bold", 20, 200), fill=accent,
            anchor="rm")
    cv.text((x1 - 26, y0 + 43), "CLEARANCE", "medium", 10, fill=(215, 200, 255), anchor="rm")
    # the photo
    ps = 128
    px0, py0 = x0 + 26, y0 + band_h + 16
    cv.rrect((px0 - 4, py0 - 4, px0 + ps + 4, py0 + ps + 4), 18, fill=base)
    drawn = False
    if avatar:
        try:
            paper._paste_round(cv, Image.open(io.BytesIO(avatar)), (px0, py0, px0 + ps, py0 + ps), 15)
            drawn = True
        except Exception:
            drawn = False
    if not drawn:
        cv.rrect((px0, py0, px0 + ps, py0 + ps), 15, fill=paper.PLUM)
        cv.text((px0 + ps / 2, py0 + ps / 2 + 3), (name[:1] or "?").upper(), "bold", 62, fill=(205, 189, 255))
    cv.text((px0 + ps / 2, py0 + ps + 22), f"No. {employee_no % 10**10:010d}", "medium", 12, fill=paper.MUTED)
    # who
    tx = px0 + ps + 28
    right = x1 - 26
    width = right - tx
    shown = name.upper() if len(name) <= 24 else name.upper()[:23] + "…"
    cv.text((tx, py0 + 14), shown, "bold", paper._fit(cv, shown, "bold", 34, width * .62), fill=INK, anchor="lm")
    cv.text((tx, py0 + 49), title, "bold", paper._fit(cv, title, "bold", 22, width * .62), fill=paper.VIOLET,
            anchor="lm")
    row = py0 + 82
    dept = department.upper()
    dept_w = cv.text_width(dept, "bold", 12) + 24
    cv.rrect((tx, row - 12, tx + dept_w, row + 12), 12, fill=(236, 230, 252))
    cv.text((tx + dept_w / 2, row), dept, "bold", 12, fill=paper.VIOLET_DEEP)
    extras = []
    if rank:
        extras.append(f"#{rank} ON THE FORBES LIST")
    if streak:
        extras.append(f"{streak}-DAY STREAK")
    x = tx + dept_w + 14
    if extras:
        line = "  •  ".join(extras)
        cv.text((x, row), line, "bold", 13, fill=paper.MUTED, anchor="lm")
        x += cv.text_width(line, "bold", 13) + 18
    if eotm:
        star(cv, x + 8, row, 8, GOLD)
        label = f"EMPLOYEE OF THE MONTH ×{eotm}" if right - x > 250 else f"EOTM ×{eotm}"
        cv.text((x + 22, row + 1), label, "bold", 13, fill=GOLD_DEEP, anchor="lm")
    # money, with net worth as the last column
    money_y = py0 + 118
    cv.line([(tx, money_y - 16), (right, money_y - 16)], fill=paper.RULE + (255,), width=1.2)
    col_w = width / 4
    for i, (label, value, icon) in enumerate((("SYKEBUCKS", cash, "cash"), ("CREDITS", chips, "chip"),
                                              ("OFFSHORE", bank, "bank"), ("NET WORTH", net, None))):
        cx = tx + i * col_w
        text_x = cx + (34 if icon else 0)
        if icon:
            art._mini_icon(cv, icon, cx + 12, money_y + 12, 24)
        cv.text((text_x, money_y + 1), label, "bold", 11, fill=paper.MUTED, anchor="lm")
        value_text = f"{value:,}"
        cv.text((text_x, money_y + 22), value_text, "bold",
                paper._fit(cv, value_text, "bold", 21, col_w - (text_x - cx) - 8),
                fill=paper.VIOLET_DEEP if icon is None else INK, anchor="lm")
    # a strip in the clearance colour along the bottom edge
    strip = Image.new("L", (int((x1 - x0) * cv.S), int(22 * cv.S)), 0)
    ImageDraw.Draw(strip).rounded_rectangle((0, -30 * cv.S, strip.size[0] - 1, strip.size[1] - 1),
                                            radius=22 * cv.S, fill=255)
    cut = Image.new("L", strip.size, 0)
    cut.paste(255, (0, int(16 * cv.S), strip.size[0], strip.size[1]))
    cv.img.paste(Image.new("RGBA", strip.size, base + (255,)), tuple(cv.p(x0, y1 - 22)),
                 Image.composite(strip, Image.new("L", strip.size, 0), cut))
    cv.d = ImageDraw.Draw(cv.img)
    return cv.png()


# ── the payslip ────────────────────────────────────────────────────────────

def payslip(*, name: str, title: str, employee_no: int, base: int, streak: int, streak_pay: int, title_mult: float,
            bonus_mult: float, net: int, when: datetime) -> bytes:
    W, H = 1000, 290
    cv = Canvas(W, H)
    night_sky(cv, seed=5)
    x0, y0, x1, y1 = 30, 22, W - 30, H - 20
    shadow(cv, (x0, y0, x1, y1), 6, blur=12, offset=(0, 10), alpha=170)
    cv.rect((x0, y0, x1, y1), fill=paper.PAPER)
    for k in range(int((x1 - x0) / 18) + 1):
        cv.circle(x0 + 9 + k * 18, y0, 4, fill=(20, 10, 40))
    paper._logo(cv, x0 + 40, y0 + 46, 21)
    cv.text((x0 + 72, y0 + 38), "SYKE INC. PAYROLL", "bold", 20, fill=INK, anchor="lm")
    who = f"{name}  ·  {title}  ·  No. {employee_no:010d}"
    cv.text((x0 + 73, y0 + 62), who, "medium", paper._fit(cv, who, "medium", 14, 520), fill=paper.MUTED,
            anchor="lm")
    cv.text((x1 - 30, y0 + 38), "PAYSLIP", "bold", 22, fill=paper.VIOLET, anchor="rm")
    cv.text((x1 - 30, y0 + 62), when.strftime("%d %B %Y").lstrip("0"), "medium", 13, fill=paper.MUTED, anchor="rm")
    # earnings, side by side
    cells = [("BASE PAY", f"{base:,}")]
    if streak > 1:
        cells.append((f"LOYALTY (DAY {streak})", f"+{streak_pay:,}"))
    cells.append(("TITLE", f"×{title_mult:g}"))
    if bonus_mult > 1:
        cells.append(("SURPRISE BONUS", f"×{bonus_mult:g}"))
    cells.append(("MORALE", "0"))
    ey0, ey1 = y0 + 86, y0 + 146
    cv.rect((x0 + 24, ey0, x1 - 24, ey1), fill=(240, 236, 250))
    cell_w = (x1 - x0 - 48) / len(cells)
    for i, (label, value) in enumerate(cells):
        cx = x0 + 24 + i * cell_w
        if i:
            cv.line([(cx, ey0 + 12), (cx, ey1 - 12)], fill=paper.RULE + (255,), width=1)
        cv.text((cx + 18, ey0 + 19), label, "bold", 12, fill=paper.MUTED, anchor="lm")
        cv.text((cx + 18, ey0 + 42), value, "bold", paper._fit(cv, value, "bold", 22, cell_w - 30), fill=INK,
                anchor="lm")
    # net pay
    ny0, ny1 = ey1 + 20, y1 - 18
    cv.rect((x0 + 24, ny0, x1 - 24, ny1), fill=(30, 16, 64))
    my = (ny0 + ny1) / 2
    cv.text((x0 + 46, my), "NET PAY", "bold", 14, fill=(205, 189, 255), anchor="lm")
    amount = f"{net:,}"
    neon_text(cv, (x0 + 140, my), amount, (94, 240, 200), 32, anchor="lm", glow=5, core=(230, 255, 248))
    cv.text((x0 + 142 + cv.text_width(amount, "bold", 32) + 10, my + 4), "SYKEBUCKS", "bold", 12,
            fill=(205, 189, 255), anchor="lm")
    paper._signature(cv, x1 - 230, my - 2, 120, colour=(220, 210, 255))
    cv.text((x1 - 46, my + 14), "SYKE, CEO", "bold", 11, fill=(205, 189, 255), anchor="rm")
    return cv.png()


# ── the company memo ───────────────────────────────────────────────────────

def memo_card(*, title: str, kind: str, text: str, when: datetime) -> bytes:
    W = 1000
    x0, x1 = 36, W - 36
    body = paper.plain(text, when)
    measure = Canvas(10, 10, 1)
    size = 20
    width = x1 - x0 - 80
    lines = paper._wrap(measure, body, "medium", size, width)
    while len(lines) > 6 and size > 16:
        size -= 1
        lines = paper._wrap(measure, body, "medium", size, width)
    lines = lines[:9]
    lead = size * 1.45
    H = int(max(250, 150 + len(lines) * lead + 80))
    cv = Canvas(W, H)
    cv.img.alpha_composite(gradient(*cv.img.size, (44, 28, 22), (26, 16, 12)))        # the CEO's desk
    y0, y1 = 16, H - 14
    shadow(cv, (x0, y0, x1, y1), 4, blur=12, offset=(4, 10), alpha=190)
    cv.rect((x0, y0, x1, y1), fill=paper.PAPER)
    cv.rect((x0, y0, x1, y0 + 7), fill=paper.VIOLET)
    paper._logo(cv, x0 + 40, y0 + 46, 21)
    cv.text((x0 + 72, y0 + 38), "SYKE INC.", "bold", 21, fill=INK, anchor="lm")
    cv.text((x0 + 73, y0 + 61), "Office of the Chief Executive", "medium", 12, fill=paper.MUTED, anchor="lm")
    cv.text((x1 - 32, y0 + 38), "INTERNAL MEMO", "bold", 16, fill=paper.VIOLET, anchor="rm")
    cv.text((x1 - 32, y0 + 61), when.strftime("%d %B %Y, %H:%M").lstrip("0"), "medium", 12, fill=paper.MUTED,
            anchor="rm")
    ry = y0 + 96
    cv.text((x0 + 40, ry), "RE:", "bold", 14, fill=paper.MUTED, anchor="lm")
    cv.text((x0 + 76, ry), title, "bold", paper._fit(cv, title, "bold", 18, x1 - x0 - 120), fill=INK, anchor="lm")
    cv.line([(x0 + 40, ry + 20), (x1 - 40, ry + 20)], fill=INK + (255,), width=1.6)
    by = ry + 20 + 14 + lead / 2
    for line in lines:
        cv.text((x0 + 42, by), line, "medium", size, fill=(40, 34, 52), anchor="lm")
        by += lead
    cv.text((x0 + 42, y1 - 22), "— SYKE, Chief Executive Officer", "bold", 12, fill=paper.MUTED, anchor="lm")
    stamp, colour = paper.STAMPS.get(kind, ("MEMO", (90, 60, 200)))
    paper._stamp(cv, x1 - 130, y1 - 34, stamp, colour, size=17 if len(stamp) < 14 else 13)
    if kind == "pizza":                 # a grease ring, for authenticity
        cv.circle(x1 - 70, y0 + 120, 30, outline=(205, 170, 120, 120), width=5)
    return cv.png()
