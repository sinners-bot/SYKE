"""SYKE Inc.'s own look: the icon set, the offices behind the badge, and every company picture at both sizes."""

import io
import random
import types
from datetime import datetime

import pytest
from PIL import Image

from syke import company_art, company_icons, company_pictures as cp, office_scenes, shifts
from syke.company import TITLES

WHEN = datetime(2026, 12, 25, 9, 30)
FACE = company_art.MARK.read_bytes()


def pixels(im: Image.Image):
    return getattr(im, "get_flattened_data", im.getdata)()


def png(data: bytes) -> Image.Image:
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    return Image.open(io.BytesIO(data))


@pytest.mark.parametrize("kind", company_icons.KINDS)
def test_icons_are_white_transparent_emojis(kind):
    im = png(company_icons.emoji(kind))
    assert im.size == (128, 128) and im.mode == "RGBA"
    assert im.getpixel((0, 0))[3] == 0                                  # no background
    opaque = [px for px in pixels(im) if px[3] > 250]
    assert len(opaque) > 1500 and sum(sum(px[:3]) for px in opaque) / len(opaque) > 560     # mostly white
    assert len(company_icons.emoji(kind)) < 256 * 1024                  # Discord's emoji size limit


def test_icons_paste_in_one_colour():
    from syke.casino_art import Canvas
    cv = Canvas(60, 60)
    company_icons.paste(cv, "dept_finance", 30, 30, 40, (200, 10, 10))
    colours = {px[:3] for px in pixels(cv.img) if px[3] == 255}
    assert colours == {(200, 10, 10)}


def test_every_title_has_a_workspace():
    assert len(office_scenes.WORKSPACES) == len(TITLES)
    assert office_scenes.workspace(0) == "Cubicle B-12" and office_scenes.workspace(7) == "The penthouse"
    assert office_scenes.workspace(99) == "The penthouse"
    seen = set()
    for rank in range(len(TITLES)):
        im = office_scenes.scene(rank, 200, 120, 1, depth=0)
        assert im.size == (200, 120)
        seen.add(im.resize((8, 4)).tobytes())
    assert len(seen) == len(TITLES)                                     # eight different offices


def test_badge_shows_the_office_and_december():
    plain = png(company_art.badge_card(name="E", title="Intern", department="Mailroom", cash=1, chips=2, bank=3,
                                       rank=1, employee_no=42, title_rank=0))
    penthouse = png(company_art.badge_card(name="E", title="SYKE's Favourite", department="Mailroom", cash=1,
                                           chips=2, bank=3, rank=1, employee_no=42, title_rank=7))
    festive = png(company_art.badge_card(name="E", title="Intern", department="Mailroom", cash=1, chips=2, bank=3,
                                         rank=1, employee_no=42, title_rank=0, festive=True))
    assert plain.size == penthouse.size == festive.size == (1000, 620)
    assert plain.crop((0, 0, 1000, 60)).tobytes() != penthouse.crop((0, 0, 1000, 60)).tobytes()
    assert plain.tobytes() != festive.tobytes()


def test_memos_each_have_their_own_paper():
    tops = set()
    for kind in company_art.MEMO_PAPER:
        im = png(company_art.memo_card(title="Memo", kind=kind, text="Act natural.", when=WHEN, compact=True))
        tops.add(im.getpixel((500, 60))[:3])
    assert len(tops) >= 7


def _shift_details():
    prices = shifts.market_prices(random.Random(4))
    return {
        "finance": {"prices": prices, "buy": 2, "sell": 7},
        "breakroom": {"who": "Dana", "drink": "Caramel Cloud", "order": ["espresso", "oat milk", "caramel"],
                      "picks": ["espresso", "vanilla"]},
        "mailroom": {"parcels": [("SYK-4K-27R", "SYK-4K-27R", True), ("SYK-2B-11X", None, False)]},
    }


PICTURES = {
    "certificate": lambda c, f: cp.certificate(name="Echo", title="Middle Manager", pay=1.75, when=WHEN, compact=c,
                                               festive=f),
    "poster": lambda c, f: cp.eotm_poster(name="Echo", month="December 2026", points=1234, wins=2, avatar=FACE,
                                          compact=c, festive=f),
    "review": lambda c, f: cp.review_card(name="Echo", title="Team Lead", rating="On a performance plan", stars=1,
                                          note="Your stapler has been reassigned.", shifts=3, per_shift=.3, bonus=0,
                                          points=-5, when=WHEN, demoted="Associate", compact=c, festive=f),
    "cover": lambda c, f: cp.rich_cover([{"name": f"P{i}", "net": 10 ** (7 - i), "avatar": FACE if i == 0 else None,
                                          "tier": "Staff"} for i in range(10)], when=WHEN, compact=c, festive=f),
    "org": lambda c, f: cp.org_chart([{"title": t.name, "need": t.need, "count": 20 if i == 0 else i % 2,
                                       "members": [(f"M{k}", None) for k in range(12 if i == 0 else i % 2)]}
                                      for i, t in enumerate(TITLES)], server="Test", compact=c, festive=f),
    "sykex": lambda c, f: cp.sykex_board([{"ticker": t, "company": t.title(), "price": 100 + i,
                                           "history": [100, 101 + i, 99, 100 + i], "driver": "chat (lol, 😂)"}
                                          for i, t in enumerate(["SYKE", "LOL", "VOX", "CHIP", "NITE", "DRMA"])],
                                         updated=WHEN, compact=c, festive=f),
}
for _dept, _detail in _shift_details().items():
    PICTURES[f"shift-{_dept}"] = (lambda d, x: lambda c, f: cp.shift_result(d, x, pay=300, xp=2, verdict="Fine.",
                                                                            compact=c, festive=f))(_dept, _detail)


@pytest.mark.parametrize("name", list(PICTURES))
def test_every_company_picture_has_a_banner_version(name):
    draw = PICTURES[name]
    full, small = png(draw(False, False)), png(draw(True, True))
    assert small.width >= 1000, name
    assert small.height <= full.height * .6, (name, small.size, full.size)
    assert small.width / small.height >= 2.5, name                     # a banner, not a box


def test_pictures_cope_with_missing_data():
    """No avatar, nobody on the list, no trade, nothing poured, an empty market: still a picture."""
    assert png(cp.rich_cover([], when=WHEN)).size == (820, 1060)
    assert png(cp.eotm_poster(name="E", month="May 2026", points=None, avatar=b"junk")).size == (1000, 720)
    assert png(cp.shift_result("finance", {"prices": [100, 101, 99], "buy": None, "sell": None}, pay=0, xp=0,
                               verdict="No trade.")).size == (1000, 520)
    assert png(cp.shift_result("breakroom", {"order": ["ice"], "picks": []}, pay=0, xp=0, verdict="")).size
    assert png(cp.sykex_board([{"ticker": "SYKE", "company": "SYKE Inc.", "price": 100, "history": []}],
                              updated=None)).size == (1200, 640)


def test_games_remember_what_happened_for_the_picture():
    async def done(score):
        return types.SimpleNamespace(), None

    conveyor = shifts.Conveyor(1, done, [("A", ["A", "B", "C", "D"], 0), ("B", ["A", "B", "C", "D"], 1)])
    conveyor.picked, conveyor.hits = ["A"], [True]
    assert conveyor.detail() == {"parcels": [("A", "A", True), ("B", None, False)]}
    barista = shifts.Barista(1, done, "Dana", "Mocha", ["espresso", "ice"], random.Random(1))
    barista.picks = ["espresso"]
    assert barista.detail() == {"who": "Dana", "drink": "Mocha", "order": ["espresso", "ice"], "picks": ["espresso"]}
    trading = shifts.Trading(1, done, [100, 104, 99])
    trading.bought, trading.sold = 0, 1
    assert trading.detail() == {"prices": [100, 104, 99], "buy": 0, "sell": 1}


def test_message_parts_for_one_card_or_several():
    import discord
    one, two = discord.Embed(title="a"), discord.Embed(title="b")
    assert shifts.message_parts(one) == {"embed": one}
    assert shifts.message_parts([one, two], []) == {"embeds": [one, two], "attachments": []}
