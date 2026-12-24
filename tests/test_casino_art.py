"""The casino art renders at the right size, with real transparency where it matters."""

import io
import random

import pytest
from PIL import Image

from syke import casino_art as art
from syke.cardgames import Blackjack, Card, HiLo, Shoe
from syke.economy import ROULETTE_RED


def png(data: bytes) -> Image.Image:
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    return Image.open(io.BytesIO(data))


def C(text: str) -> Card:
    return Card(text[:-1], text[-1])


def test_fonts_are_bundled():
    for name in art.FONTS.values():
        assert (art.FONT_DIR / name).is_file()
    assert art.font("bold", 20).getname()[0] == "Poppins"


@pytest.mark.parametrize("cards", [
    ["10S", "6H", "8D", "AC"],          # mid-hand
    ["AS", "9H", "KD", "7C"],           # natural, settled
    ["10S", "AH", "8D", "6C"],          # insurance offer
])
def test_blackjack_table_renders(cards):
    g = Blackjack(250, Shoe.stacked([C(c) for c in cards]))
    g.deal()
    im = png(art.blackjack_table(g, player_name="Tester", shoe_left=300))
    assert im.size == (art.BJ_W, art.BJ_H)


def test_blackjack_table_with_four_split_hands():
    g = Blackjack(100, Shoe.stacked([C(c) for c in
                                     ["8S", "6H", "8D", "10C", "8H", "8C", "8S", "2D", "3D", "4D", "5D", "KD"]]))
    g.deal()
    for _ in range(3):
        g.split()
    assert len(g.hands) == 4
    png(art.blackjack_table(g))


def test_other_games_render():
    assert png(art.slots_machine(["7️⃣", "7️⃣", "7️⃣"], bet=100, won=2500, multiplier=25)).size == (1100, 700)
    assert png(art.roulette_wheel(0, space="red", bet=10, won=0, red=ROULETTE_RED)).size == (1200, 700)
    assert png(art.coin_flip("tails", pick="heads", bet=10, won=0)).size == (1000, 560)
    h = HiLo(100, random.Random(2))
    assert png(art.hilo_table(h, higher_mult=1.5, lower_mult=2.0)).size == (1200, 700)


def test_clearance_levels_and_company_paperwork():
    from datetime import datetime
    from syke import company_art
    assert art.tier_for(0)[0] == "VISITOR"
    assert art.tier_for(10_000)[0] == "CONFIDENTIAL"
    assert art.tier_for(5_000_000)[0] == "BOARD ONLY"
    im = png(company_art.badge_card(name="Ekoramm", title="Intern", department="Mailroom", cash=1, chips=2, bank=3,
                                    rank=1, employee_no=42, avatar=b"not an image", eotm=2))
    assert im.size == (1000, 620)
    slip = png(company_art.payslip(name="E", title="Intern", employee_no=1, base=250, streak=3, streak_pay=120,
                                   title_mult=1.0, bonus_mult=2.0, net=740, when=datetime(2026, 12, 24)))
    assert slip.size == (1000, 600)
    memo = png(company_art.memo_card(title="Audit", kind="audit", text="Frozen until <t:1800000000:t>. **Act natural.**",
                                     when=datetime(2026, 12, 24)))
    assert memo.size[0] == 1000 and memo.size[1] >= 560
    assert company_art.plain("**Hi** <@1> at <t:0:t>", datetime(2026, 1, 1)).startswith("Hi a colleague at ")


def test_compact_pictures_are_about_half_as_tall():
    """Every picture has a compact banner version; the full-size ones keep their size."""
    from datetime import datetime
    from syke import company_art
    from syke.stripworld import STORES, shop_income
    bj = Blackjack(250, Shoe.stacked([C(c) for c in ["10S", "6H", "8D", "AC"]]))
    bj.deal()
    hilo = HiLo(100, random.Random(2))
    stores = [{"name": s.name, "colour": s.colour, "owner": "Echo" if i % 2 else None, "level": 2, "price": s.price,
               "income": shop_income(s, 2)} for i, s in enumerate(STORES)]
    when = datetime(2026, 12, 24)
    pictures = {
        "blackjack": lambda c: art.blackjack_table(bj, player_name="Echo", shoe_left=300, compact=c),
        "slots": lambda c: art.slots_machine(["🍒", "🔔", "💎"], bet=10, won=0, multiplier=0, compact=c),
        "roulette": lambda c: art.roulette_wheel(17, space="red", bet=10, won=0, red=ROULETTE_RED, compact=c),
        "coin": lambda c: art.coin_flip("heads", pick="heads", bet=10, won=19, compact=c),
        "hilo": lambda c: art.hilo_table(hilo, higher_mult=1.2, lower_mult=3.0, compact=c),
        "map": lambda c: art.strip_map(stores, compact=c),
        "badge": lambda c: company_art.badge_card(name="Echo", title="Intern", department="Mailroom", cash=1, chips=2,
                                                  bank=3, rank=1, employee_no=42, eotm=1, streak=3, compact=c),
        "payslip": lambda c: company_art.payslip(name="E", title="Intern", employee_no=1, base=250, streak=3,
                                                 streak_pay=120, title_mult=1.0, bonus_mult=2.0, net=740, when=when,
                                                 compact=c),
        "memo": lambda c: company_art.memo_card(title="Audit", kind="audit", text="Act natural. " * 30, when=when,
                                                compact=c),
    }
    for name, draw in pictures.items():
        full, small = png(draw(False)), png(draw(True))
        assert small.width >= 1000, name
        assert small.height <= full.height * .6, (name, small.size, full.size)
        assert small.width / small.height >= 2.5, name          # a banner, not a box


def test_the_company_mark_is_syke_himself():
    """The logo on the badge, payslip and memo is SYKE's avatar, cut round, and it ships with the package."""
    import tomllib
    from syke import company_art
    assert company_art.MARK.is_file()
    mark = company_art._mark(104)
    assert mark.size == (104, 104) and mark.mode == "RGBA"
    assert mark.getpixel((0, 0))[3] == 0 and mark.getpixel((52, 52))[3] == 255
    eye_glow = max(sum(mark.getpixel((x, y))[:3]) for x in range(30, 80) for y in range(40, 75))
    assert eye_glow > 500                                  # his eyes and grin glow gold
    with open(company_art.MARK.parents[3] / "pyproject.toml", "rb") as f:
        assert "assets/brand/*" in tomllib.load(f)["tool"]["setuptools"]["package-data"]["syke"]


@pytest.mark.parametrize("kind", art.EMOJI_NAMES)
def test_emoji_icons_are_transparent_128px(kind):
    im = png(art.emoji_icon(kind)).convert("RGBA")
    assert im.size == (128, 128)
    assert im.getpixel((0, 0))[3] == 0                         # corners stay see-through
    assert len(art.emoji_icon(kind)) < 256 * 1024              # Discord's emoji size limit


def test_card_images_are_cached():
    a = art.card_image(Card("Q", "H"), 100)
    b = art.card_image(Card("Q", "H"), 100)
    assert a is b


def test_region_canvas_keeps_parent_coordinates():
    cv = art.Canvas(200, 100, scale=1)
    sub = cv.sub((50, 20, 80, 40))
    sub.rect((50, 20, 80, 40), fill=(255, 0, 0, 255))
    cv.over(sub)
    assert cv.img.getpixel((60, 30))[:3] == (255, 0, 0)
    assert cv.img.getpixel((10, 10))[3] == 0
