"""Cosmetics: backgrounds, frames, titles and card colours, admin items of every kind, and where they show."""

import io
import json
import math
import types

import pytest
from aiohttp import streams
from aiohttp.test_utils import make_mocked_request
from PIL import Image

from money_fakes import GID, Ctx, Guild, Member, Role, TextChannel, make_bot
from syke import api
from syke.money import CONFIG
from syke.money_cosmetics import BadImage, add_banner, process_image


def picture(size=(800, 500), colour=(40, 120, 220, 255), hole=False) -> bytes:
    img = Image.new("RGBA", size, colour)
    if hole:
        w, h = size
        for x in range(w // 4, 3 * w // 4):
            for y in range(h // 4, 3 * h // 4):
                img.putpixel((x, y), (0, 0, 0, 0))
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


async def setup(tmp_path):
    bot, cogs = await make_bot(tmp_path)
    guild = Guild().add(Member(7, "Ada"), Member(8, "Bo"), Member(1, "Owner", admin=True))
    bot.get_guild = lambda gid: guild if gid == GID else None
    for uid in (7, 8):
        cogs["Money"].pay(GID, uid, 10_000, "admin")
    return bot, cogs, guild


class Press:
    def __init__(self, guild, user):
        self.guild, self.user = guild, user
        self.edits = []

        async def edit_message(**kw):
            self.edits.append(kw)

        async def send_message(*a, **kw):
            self.edits.append(kw)

        async def defer(**kw):
            pass
        self.response = types.SimpleNamespace(edit_message=edit_message, send_message=send_message, defer=defer)

        async def noop(**kw):
            return None
        self.followup = types.SimpleNamespace(send=noop)
        self.edit_original_response = noop


def test_uploads_are_checked_and_resized():
    data, thumb = process_image("background", picture())
    img = Image.open(io.BytesIO(data))
    assert img.size == (1000, 420) and img.format == "JPEG" and Image.open(io.BytesIO(thumb)).size == (300, 126)
    frame, _ = process_image("frame", picture((300, 300), hole=True))
    assert Image.open(io.BytesIO(frame)).size == (512, 512)
    with pytest.raises(BadImage, match="see-through"):
        process_image("frame", picture((300, 300)))
    with pytest.raises(BadImage, match="400 pixels"):
        process_image("background", picture((300, 200)))
    with pytest.raises(BadImage, match="isn't a picture"):
        process_image("background", b"not an image at all")


def ring(size, centre, hole, band, colour=(230, 180, 60, 255)) -> Image.Image:
    """A see-through picture with a ring in it (hole radius `hole`, ring `band` wide)."""
    from PIL import ImageDraw
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    cx, cy = centre
    ImageDraw.Draw(img).ellipse((cx - hole - band, cy - hole - band, cx + hole + band, cy + hole + band), fill=colour)
    ImageDraw.Draw(img).ellipse((cx - hole, cy - hole, cx + hole, cy + hole), fill=(0, 0, 0, 0))
    return img


def test_syke_art_is_all_there():
    from syke import money_art as art
    for key in art.BACKGROUNDS:
        assert art.builtin_background(key).size == (1200, 504), key
    for key in art.FRAMES:
        img = art.builtin_frame(key)
        assert img.size == (512, 512) and img.mode == "RGBA", key
        a = img.getchannel("A")
        hole = art.FRAME_HOLE * 512
        assert a.getpixel((256, 256)) == 0 and a.getpixel((256 + int(hole * 0.85), 256)) == 0, key
        # the frame starts right at the hole, all the way round
        hits = 0
        for i in range(8):
            t = i * math.tau / 8
            hits += max(a.getpixel((int(256 + math.cos(t) * r), int(256 + math.sin(t) * r)))
                        for r in range(int(hole) - 6, int(hole) + 16)) > 100
        assert hits >= 6, (key, hits)
    # every old key points at something that still exists
    for old, new in art.RENAMED.items():
        kind, key = new.split(":")
        assert key in (art.BACKGROUNDS if kind == "bg" else art.FRAMES), old


def test_uploaded_frames_line_up_with_the_avatar():
    from syke import money_art as art
    # an off-centre ring with a small hole, in a wide picture
    fitted = art.fit_frame(ring((900, 700), (480, 330), 150, 60))
    a = fitted.getchannel("A")
    hole = art.FRAME_HOLE * 512
    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        assert a.getpixel((int(256 + dx * (hole - 6)), int(256 + dy * (hole - 6)))) == 0
        assert a.getpixel((int(256 + dx * (hole + 8)), int(256 + dy * (hole + 8)))) > 200
    # no clear round middle: it keeps the size uploads always had
    blob = Image.new("RGBA", (400, 400), (0, 0, 0, 0))
    blob.paste((200, 30, 30, 255), (0, 0, 400, 60))
    kept = art.fit_frame(blob)
    assert kept.size == (512, 512) and kept.getbbox() is not None


async def test_old_cosmetic_keys_carry_over(tmp_path):
    bot, cogs, guild = await setup(tmp_path)
    from syke.money_art import RENAMED
    closet = cogs["MoneyWardrobe"].closet
    closet.give(GID, 7, "bg:sunset", "background", "Sunset")
    closet.give(GID, 7, "bg:lakeside", "background", "Lakeside")      # both become the harbour: kept once
    closet.give(GID, 7, "frame:crystal", "frame", "Crystal")
    closet.wear(GID, 7, "frame", "frame:crystal")
    assert closet.rename(RENAMED) >= 2
    assert [o["item"] for o in closet.owned(GID, 7)] == ["bg:harbour", "frame:frost"]
    assert closet.wearing(GID, 7)["frame"] == "frame:frost"


async def test_buying_wearing_and_trying_on(tmp_path):
    bot, cogs, guild = await setup(tmp_path)
    shop, wardrobe, money = cogs["MoneyShop"], cogs["MoneyWardrobe"], cogs["Money"]
    ada = guild.get_member(7)
    keys = {c["key"] for c in wardrobe.catalogue(guild)}
    assert {"bg:beach", "frame:laurel", "bg:cavern", "frame:dragon"} <= keys
    out = await shop.buy_named_cosmetic(guild, ada, "background", "sun")
    assert out.ok and money.wallet_of(GID, 7)["balance"] == 10_100 - 1500
    out = await shop.buy_named_cosmetic(guild, ada, "background", "Sunset")
    assert out.ok and out.title == "You already own it" and money.wallet_of(GID, 7)["balance"] == 10_100 - 1500
    await shop.buy_named_cosmetic(guild, ada, "frame", "frost")
    out = await shop.buy_title(guild, ada, "Night Owl @everyone")
    assert out.ok and wardrobe.closet.owns(GID, 7, "title:Night Owl")
    out = await shop.buy_accent(guild, ada, "#ff7ab6")
    assert out.ok
    wear = await wardrobe.wear_of(guild, 7)
    assert wear["frame"] == "frost" and wear["title"] == "Night Owl" and wear["accent"] == (255, 122, 182)
    assert wear["background"].size == (1200, 504)
    ctx = Ctx(guild, ada)
    await wardrobe.unequip.callback(wardrobe, ctx, "frame")
    assert "frame" not in await wardrobe.wear_of(guild, 7)
    await wardrobe.equip_cmd.callback(wardrobe, ctx, name="frost")
    assert (await wardrobe.wear_of(guild, 7))["frame"] == "frost"
    await wardrobe.equip_cmd.callback(wardrobe, ctx, name="castle")
    assert "don't own" in ctx.replies[-1].title
    await wardrobe.try_on.callback(wardrobe, ctx, name="castle")
    assert ctx.sent[-1]["file"].filename == "try.png"
    await wardrobe.wardrobe.callback(wardrobe, ctx)
    assert ctx.sent[-1]["file"].filename == "wardrobe.png" and "Frost ✓" in ctx.replies[-1].description
    await wardrobe.backgrounds.callback(wardrobe, ctx)
    assert ctx.sent[-1]["file"].filename == "backgrounds.png"
    await money.bal.callback(money, ctx)
    assert ctx.sent[-1]["file"].filename == "wallet.png"
    bot.storage.update_config(GID, CONFIG, perks={"backgrounds": {"on": False}})
    assert not any(c["key"].startswith("bg:") for c in wardrobe.catalogue(guild))
    assert (await wardrobe.wear_of(guild, 7)).get("background") is not None       # what you bought stays yours


async def test_admin_items_of_every_kind(tmp_path):
    bot, cogs, guild = await setup(tmp_path)
    shop, wardrobe = cogs["MoneyShop"], cogs["MoneyWardrobe"]
    ada = guild.get_member(7)
    lounge = TextChannel(60, "lounge")
    guild.channels = [lounge, TextChannel(50, "staff")]
    data, thumb = process_image("background", picture())
    asset = wardrobe.closet.save_asset(GID, "background", data, thumb)
    bot.storage.update_config(GID, CONFIG, review_channel=50, shop_tagline="Fresh drops", items=[
        {"id": "l", "name": "Lounge pass", "type": "channel", "channel": 60, "price": 800, "days": 30},
        {"id": "b", "name": "Night City", "type": "background", "asset": asset, "price": 2000, "category": "Art"},
        {"id": "t", "name": "OG", "type": "title", "title": "Original Gangster", "price": 300}])
    rows = shop.lines(guild)
    heads = [r[1] for r in rows if r[0] is None]
    assert heads[:2] == ["Perks", "Cosmetics"] and "Channels" in heads and "Art" in heads
    out = await shop.buy_item(guild, ada, shop.find(guild, "lounge")[1])
    assert out.ok and lounge.overwrites[7].view_channel and lounge.overwrites[7].send_messages
    await shop.end(next(p for p in shop.perks(GID, 7) if p["data"].get("channel") == 60))
    assert 7 not in lounge.overwrites
    out = await shop.buy_item(guild, ada, shop.find(guild, "night city")[1])
    assert out.ok and wardrobe.closet.owns(GID, 7, "item:b")
    assert (await wardrobe.wear_of(guild, 7))["background"].size == (1000, 420)
    await shop.buy_item(guild, ada, shop.find(guild, "og")[1])
    assert (await wardrobe.wear_of(guild, 7))["title"] == "Original Gangster"
    ctx = Ctx(guild, ada)
    await shop.buy.callback(shop, ctx, "sakura")                          # a cosmetic by its own name
    assert wardrobe.closet.owns(GID, 7, "bg:sakura")


async def test_own_background_waits_for_staff(tmp_path):
    bot, cogs, guild = await setup(tmp_path)
    shop, wardrobe, money = cogs["MoneyShop"], cogs["MoneyWardrobe"], cogs["Money"]
    guild.channels = [TextChannel(50, "staff")]
    bot.storage.update_config(GID, CONFIG, review_channel=50)
    ada = guild.get_member(7)
    out = await shop.buy_own_background(guild, ada, picture())
    assert out.ok and money.wallet_of(GID, 7)["balance"] == 10_100 - 4000
    pending = shop.perks(GID, 7, "pending")[0]
    await shop.review(Press(guild, Member(1, "Owner", admin=True)), pending["id"], True)
    item = f"own:{pending['data']['asset']}"
    assert wardrobe.closet.owns(GID, 7, item) and wardrobe.closet.wearing(GID, 7)["background"] == item
    out = await shop.buy_own_background(guild, ada, picture())
    pending = shop.perks(GID, 7, "pending")[0]
    await shop.review(Press(guild, Member(1, "Owner", admin=True)), pending["id"], False)
    assert money.wallet_of(GID, 7)["balance"] == 10_100 - 4000
    assert wardrobe.closet.asset(pending["data"]["asset"]) is None


async def test_banners_only_for_people_wearing_something(tmp_path):
    bot, cogs, guild = await setup(tmp_path)
    ada = guild.get_member(7)
    page = types.SimpleNamespace(image=None, set_image=lambda url: setattr(page, "image", url))
    assert await add_banner(bot, guild, ada, [page], "Level 3") is None and page.image is None
    await cogs["MoneyShop"].buy_named_cosmetic(guild, ada, "frame", "laurel")
    file = await add_banner(bot, guild, ada, [page], "Level 3", (0.5, "50 / 100 XP"))
    assert file.filename == "banner.png" and page.image == "attachment://banner.png"
    shown = []
    for uid in (7, 8):
        shown.append(cogs["MoneyWardrobe"].frame_of(guild, uid))
    assert shown == ["laurel", None]


async def test_shop_item_commands(tmp_path):
    bot, cogs, guild = await setup(tmp_path)
    from syke.money_shop import ItemAdmin
    admin = ItemAdmin(bot)
    owner = guild.get_member(1)
    vip = Role("VIP", position=3)
    guild.roles = [vip]
    lounge = TextChannel(60, "lounge")
    guild.channels = [lounge]
    await admin.item_add.callback(admin, Ctx(guild, owner), "800", rest="Lounge pass <#60> 30d")
    attachment = types.SimpleNamespace(read=lambda: _bytes(picture((300, 300), hole=True)))
    ctx = Ctx(guild, owner, attachments=[attachment])
    await admin.item_frame.callback(admin, ctx, "1000", name="Thorny")
    await admin.item_title.callback(admin, Ctx(guild, owner), "300", title="Night Owl")
    await admin.item_category.callback(admin, Ctx(guild, owner), 1, section="VIP stuff")
    stored = bot.storage.get_config(GID, CONFIG)["items"]
    assert [i["type"] for i in stored] == ["channel", "frame", "title"] and stored[0]["category"] == "VIP stuff"
    assert stored[0]["channel"] == 60 and stored[0]["days"] == 30 and stored[1]["asset"]
    bad = Ctx(guild, owner, attachments=[types.SimpleNamespace(read=lambda: _bytes(picture((300, 300))))])
    await admin.item_frame.callback(admin, bad, "1000", name="Solid")
    assert "see-through" in bad.replies[-1].description


async def _bytes(data):
    return data


async def test_dashboard_uploads_items_and_your_look(tmp_path):
    from tests.test_money_api import with_economy
    from tests.test_api import session
    from tests.test_api_manage import call
    from syke.money_cosmetics import MoneyWardrobe
    a, bot, guild, logs, routes, cogs = with_economy()
    cogs["MoneyWardrobe"] = MoneyWardrobe(bot)
    canonical = "/api/v1/servers/{gid}/economy/assets"
    handler = routes[("POST", canonical)]

    class Proto:
        _reading_paused = False

        def pause_reading(self):
            pass

        def resume_reading(self):
            pass
    import asyncio
    reader = streams.StreamReader(Proto(), 2 ** 16, loop=asyncio.get_running_loop())
    reader.feed_data(picture())
    reader.feed_eof()
    headers = {"Cookie": f"{api.SESSION_COOKIE}=" + session(a)[api.SESSION_COOKIE], "X-Syke-Request": "1",
               "Origin": "https://syke-dash.vercel.app", "Content-Type": "image/png"}
    req = make_mocked_request("POST", f"/api/v1/servers/{guild.id}/economy/assets?kind=background", headers=headers,
                              match_info={"gid": str(guild.id)}, payload=reader)
    response = await handler(req)
    done = json.loads(response.body)
    assert response.status == 200 and done["thumb"].startswith("data:image/jpeg")
    status, data = await call(a, routes, "PUT", "/economy/items", {"items": [
        {"name": "Night City", "type": "background", "asset": done["asset"], "price": 2000, "category": "Art"},
        {"name": "OG", "type": "title", "title": "Original", "price": 300}]})
    assert status == 200 and data["items"][0]["thumb"].startswith("data:image/jpeg")
    assert data["items"][1]["title"] == "Original"
    status, data = await call(a, routes, "PUT", "/economy/items", {"items": [
        {"name": "Ghost", "type": "background", "asset": 999, "price": 5}]})
    assert status == 422
    status, data = await call(a, routes, "PUT", "/economy/items", {"items": [
        {"name": "Lounge", "type": "channel", "channel": "123", "price": 5}]})
    assert status == 422
