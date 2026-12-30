"""The economy's shop, trading cards, pot and bounties."""

import base64
import random
import time
import types

from money_fakes import GID, Ctx, Emoji, Guild, Member, TextChannel, VoiceChannel, make_bot
from syke import money_cards as mc
from syke.money import CONFIG
from syke.money_shop import PERKS, Outcome, perk_conf, safe_text


async def setup(tmp_path):
    bot, cogs = await make_bot(tmp_path)
    guild = Guild().add(Member(7, "Ada"), Member(8, "Bo"), Member(1, "Owner", admin=True))
    bot.get_guild = lambda gid: guild if gid == GID else None
    return bot, cogs, guild


def rich(cogs, uid, amount=10_000):
    cogs["Money"].pay(GID, uid, amount, "admin")


# ── the shop ────────────────────────────────────────────────────────────────

def test_perk_settings_and_safe_text():
    assert perk_conf({}, "colour") == {"on": True, "price": PERKS["colour"].price, "days": 7}
    assert perk_conf({"perks": {"colour": {"on": False, "price": 50, "days": 2}}}, "colour") == \
        {"on": False, "price": 50, "days": 2}
    assert safe_text("hi @everyone <@1> discord.gg/abc https://x.y there", 50) == "hi there"
    assert safe_text("   ", 50) is None


async def test_what_the_shop_offers_depends_on_setup(tmp_path):
    bot, cogs, guild = await setup(tmp_path)
    shop = cogs["MoneyShop"]
    assert shop.available(guild, "colour") == (True, "")
    assert shop.available(guild, "emoji")[1] == "Needs a review channel"
    assert shop.available(guild, "voice")[1] == "No voice channels picked"
    assert shop.available(guild, "sticky")[1] == "No sticky channel picked"
    bot.storage.update_config(GID, CONFIG, perks={"colour": {"on": False}})
    assert shop.available(guild, "colour")[1] == "Switched off here"
    bot.storage.update_config(GID, CONFIG, items=[{"id": "a", "name": "Shoutout", "price": 300}])
    codes = [row[0] for row in shop.lines(guild)]
    assert "colour" not in codes and "item 1" in codes
    assert shop.find(guild, "color") == ("colour", None) and shop.find(guild, "1")[0] == "item"
    assert shop.find(guild, "shout")[1]["name"] == "Shoutout" and shop.find(guild, "yacht") == ("", None)


async def test_name_colour_charges_makes_a_role_and_extends(tmp_path):
    bot, cogs, guild = await setup(tmp_path)
    shop, m = cogs["MoneyShop"], cogs["Money"]
    ada = guild.get_member(7)
    out = await shop.buy_colour(guild, ada, "#ff7ab6")
    assert not out.ok and out.title == "Not enough"                       # 100 to start, 800 to buy
    rich(cogs, 7)
    out = await shop.buy_colour(guild, ada, "#ff7ab6")
    assert out.ok and out.price == 800 and m.wallet_of(GID, 7)["balance"] == 10_100 - 800
    role = guild.roles[-1]
    assert role in ada.roles and role.position == 19                      # just under SYKE, so it shows
    first_until = shop.mine(GID, 7, "colour")["until"]
    out = await shop.buy_colour(guild, ada, "#00ff00")                    # again: same role, longer
    assert len(guild.roles) == 1 and shop.mine(GID, 7, "colour")["until"] > first_until + 6 * 86400
    out = await shop.buy_colour(guild, ada, "not a colour")
    assert not out.ok and "colour" in out.title.lower()
    perk = shop.mine(GID, 7, "colour")
    await shop.end(perk)
    assert role.deleted and shop.mine(GID, 7, "colour") is None


async def test_own_role_checks_the_name(tmp_path):
    bot, cogs, guild = await setup(tmp_path)
    shop = cogs["MoneyShop"]
    rich(cogs, 7)
    ada = guild.get_member(7)
    out = await shop.buy_role(guild, ada, "Head Admin #ff0000")
    assert not out.ok and "official" in out.body
    out = await shop.buy_role(guild, ada, "Night Owl #6c5ce7")
    assert out.ok and guild.roles[-1].name == "Night Owl" and guild.roles[-1] in ada.roles


async def test_voice_rental_renames_and_gives_back(tmp_path):
    bot, cogs, guild = await setup(tmp_path)
    shop = cogs["MoneyShop"]
    vc = VoiceChannel(30, "Lounge")
    guild.voice_channels = [vc]
    bot.storage.update_config(GID, CONFIG, voice_channels=[30])
    rich(cogs, 7)
    rich(cogs, 8)
    out = await shop.buy_voice(guild, guild.get_member(7), "movie night 🍿 @everyone")
    assert out.ok and vc.name == "movie night 🍿"
    out = await shop.buy_voice(guild, guild.get_member(8), "my room")
    assert not out.ok and out.title == "All taken"
    await shop.end(shop.mine(GID, 7, "voice"))
    assert vc.name == "Lounge"


async def test_sticky_goes_up_and_the_old_one_comes_back(tmp_path):
    bot, cogs, guild = await setup(tmp_path)
    shop = cogs["MoneyShop"]
    channel = TextChannel(40, "lobby")
    guild.channels = [channel]
    reposts = []

    class Notices:
        def stickies(self, gid):
            return bot.storage.get_config(gid, "sticky")

        async def _restick(self, g, ch, delay=0):
            reposts.append(self.stickies(g.id).get(str(ch.id), {}).get("text"))

    cogs["Notices"] = Notices()
    bot.storage.set_config(GID, "sticky", {"40": {"text": "Read the rules", "last": None}})
    bot.storage.update_config(GID, CONFIG, sticky_channel=40)
    rich(cogs, 7)
    out = await shop.buy_sticky(guild, guild.get_member(7), "come to movie night")
    assert out.ok and "come to movie night" in reposts[-1]
    await shop.end(shop.mine(GID, 7, "sticky"))
    assert reposts[-1] == "Read the rules"


async def test_items_roles_stock_and_one_each(tmp_path):
    bot, cogs, guild = await setup(tmp_path)
    shop = cogs["MoneyShop"]
    from money_fakes import Role
    vip = Role("VIP", position=3)
    guild.roles = [vip]
    review = TextChannel(50, "staff")
    guild.channels = [review]
    bot.storage.update_config(GID, CONFIG, review_channel=50, items=[
        {"id": "v", "name": "VIP", "price": 500, "role": vip.id, "days": 3},
        {"id": "s", "name": "Shoutout", "price": 200, "stock": 1, "once": True}])
    rich(cogs, 7)
    rich(cogs, 8)
    ada, bo = guild.get_member(7), guild.get_member(8)
    out = await shop.buy_item(guild, ada, shop.find(guild, "vip")[1])
    assert out.ok and vip in ada.roles and shop.mine(GID, 7, "item")["until"] > time.time() + 2 * 86400
    out = await shop.buy_item(guild, ada, shop.find(guild, "shoutout")[1])
    assert out.ok and "staff" in out.body and "Shoutout" in review.sent[-1]["embed"].description
    out = await shop.buy_item(guild, bo, shop.find(guild, "shoutout")[1])
    assert not out.ok and out.title == "Sold out"
    await shop.end(shop.mine(GID, 7, "item"))
    assert vip not in ada.roles


async def test_emoji_waits_for_staff_and_refunds_a_no(tmp_path):
    bot, cogs, guild = await setup(tmp_path)
    shop, m = cogs["MoneyShop"], cogs["Money"]
    guild.channels = [TextChannel(50, "staff")]
    bot.storage.update_config(GID, CONFIG, review_channel=50)
    rich(cogs, 7)
    ada = guild.get_member(7)
    before = m.wallet_of(GID, 7)["balance"]
    out = await shop.buy_emoji(guild, ada, "ada wave", b"\x89PNG fake", "png")
    assert out.ok and m.wallet_of(GID, 7)["balance"] == before - 3000
    pending = shop.perks(GID, 7, "pending")[0]
    assert pending["data"]["name"] == "ada_wave"
    out = await shop.buy_emoji(guild, ada, "again", b"x", "png")
    assert not out.ok and "Waiting" in out.title

    class Response:
        def __init__(self):
            self.edits = []

        async def edit_message(self, **kw):
            self.edits.append(kw)

        async def send_message(self, *a, **kw):
            self.edits.append(kw)

        async def defer(self, **kw):
            pass

    async def noop(**kw):
        return None

    staff = Member(1, "Owner", admin=True)
    press = types.SimpleNamespace(guild=guild, user=Member(8, "Bo"), response=Response(), followup=types.SimpleNamespace(
        send=noop), edit_original_response=noop)
    await shop.review(press, pending["id"], False)
    assert shop.perk(pending["id"])["status"] == "pending"                  # Bo isn't staff
    press.user = staff
    await shop.review(press, pending["id"], False)
    assert shop.perk(pending["id"])["status"] == "denied" and m.wallet_of(GID, 7)["balance"] == before
    out = await shop.buy_emoji(guild, ada, "ada", base64.b64decode(base64.b64encode(b"img")), "png")
    pid = out.perk_id
    await shop.review(press, pid, True)
    assert shop.perk(pid)["status"] == "active" and guild.made_emojis[-1].name == "ada"
    await shop.end(shop.perk(pid))
    assert guild.emojis == []


async def test_buy_command_and_receipt(tmp_path):
    bot, cogs, guild = await setup(tmp_path)
    shop = cogs["MoneyShop"]
    rich(cogs, 7)
    ctx = Ctx(guild, guild.get_member(7))
    await shop.buy.callback(shop, ctx, "colour", details="#123456")
    assert ctx.sent[-1]["file"].filename == "receipt.png"
    await shop.buy.callback(shop, ctx, "yacht")
    assert "Buy what" in ctx.replies[-1].title
    await shop.shop.callback(shop, ctx)
    assert ctx.sent[-1]["file"].filename == "shop.png"
    await shop.perks_cmd.callback(shop, ctx)
    assert "Name colour" in ctx.replies[-1].description
    assert isinstance(await shop.purchase(ctx, "emoji", None, "wave"), Outcome)   # no picture attached


# ── cards ───────────────────────────────────────────────────────────────────

def test_rarity_by_activity_and_pack_rolls():
    tiers = mc.member_rarities(100)
    assert tiers[:3] == ["legendary"] * 3 and tiers[3] == "epic" and tiers[-1] == "common"
    assert mc.member_rarities(3) == ["rare", "uncommon", "common"]
    pool = {f"c{i}": {"key": f"c{i}", "name": f"C{i}", "rarity": "common"} for i in range(6)}
    pool["u"] = {"key": "u", "name": "U", "rarity": "uncommon"}
    rng = random.Random(1)
    for _ in range(200):
        pulled = mc.roll(pool, rng)
        assert len(pulled) == 4 and any(c["rarity"] != "common" for c in pulled)   # always one better card


async def card_world(tmp_path):
    bot, cogs, guild = await setup(tmp_path)
    for uid in (7, 8, 9, 10, 11):
        guild.add(Member(uid, f"P{uid}")) if guild.get_member(uid) is None else None
    guild.emojis = [Emoji(301, "kek", guild=guild), Emoji(302, "dance", animated=True, guild=guild)]
    bot.storage.top_authors = lambda gid, limit=40: [(uid, f"P{uid}", 100 - uid) for uid in (7, 8, 9, 10, 11)]
    return bot, cogs, guild


async def test_pool_packs_and_collections(tmp_path):
    bot, cogs, guild = await card_world(tmp_path)
    cards = cogs["MoneyCards"]
    pool = await cards.pool(guild)
    assert {"m:7", "m:11", "e:301", "e:302", "syke"} <= set(pool) and pool["e:302"]["rarity"] == "rare"
    assert pool["syke"]["rarity"] == "mythic"
    ctx = Ctx(guild, guild.get_member(7))
    await cards.open_pack(ctx)
    assert "Not enough" in ctx.replies[-1].title                          # 100 to start, packs cost 150
    rich(cogs, 7)
    await cards.open_pack(ctx)
    assert ctx.sent[-1]["file"].filename == "pack.png" and len(cards.owned(GID, 7)) == 4
    assert min(c["serial"] for c in cards.owned(GID, 7)) == 1
    have, total = await cards.progress(guild, 7)
    assert 1 <= have <= 4 and total == len(pool)
    await cards.cards.callback(cards, ctx)
    assert ctx.sent[-1]["file"].filename == "cards.png"
    bot.storage.update_config(GID, CONFIG, card_optouts=[8])
    assert "m:8" not in await cards.pool(guild, fresh=True)


async def test_gift_trade_and_scrap(tmp_path):
    bot, cogs, guild = await card_world(tmp_path)
    cards, m = cogs["MoneyCards"], cogs["Money"]
    pool = await cards.pool(guild)
    ada, bo = guild.get_member(7), guild.get_member(8)
    a = cards.give(GID, 7, pool["e:301"])
    cards.give(GID, 7, pool["e:301"])
    b = cards.give(GID, 8, pool["e:302"])
    assert cards.find_owned(GID, 7, ":kek:")["key"] == "e:301" and cards.find_owned(GID, 7, "nope") is None
    ctx = Ctx(guild, ada)
    await cards.cards_trade.callback(cards, ctx, bo, deal=":kek: for dance")
    view = ctx.sent[-1]["view"]
    buttons = [i for i in view.walk_children() if hasattr(i, "label") and i.label == "Accept"]
    press = types.SimpleNamespace(user=bo, response=types.SimpleNamespace(edit_message=_async_none,
                                                                          send_message=_async_none))
    await buttons[0].callback(press)
    owners = {c["id"]: c for c in cards.owned(GID, 7)}
    assert b["id"] in owners and a["id"] not in owners and len(cards.owned(GID, 8)) == 1
    before = m.wallet_of(GID, 7)["balance"]
    await cards.cards_scrap.callback(cards, ctx, name="dupes")
    assert "Nothing to scrap" in ctx.replies[-1].title                    # kek + dance: no duplicates now
    cards.give(GID, 7, pool["e:302"])
    await cards.cards_scrap.callback(cards, ctx, name="dupes")
    assert m.wallet_of(GID, 7)["balance"] == before + mc.SCRAP["rare"]
    await cards.cards_gift.callback(cards, ctx, bo, name="kek")
    assert {c["key"] for c in cards.owned(GID, 8)} == {"e:301"}


async def _async_none(*a, **k):
    return None


# ── the pot and bounties ────────────────────────────────────────────────────

async def test_pot_fills_caps_and_refunds(tmp_path):
    bot, cogs, guild = await setup(tmp_path)
    goals, m = cogs["MoneyGoals"], cogs["Money"]
    owner, ada, bo = guild.get_member(1), guild.get_member(7), guild.get_member(8)
    rich(cogs, 7, 1000)
    rich(cogs, 8, 1000)
    await goals.pot_goal.callback(goals, Ctx(guild, owner), "1000", name="Movie night")
    ctx = Ctx(guild, ada)
    await goals.pot_give.callback(goals, ctx, "400")
    assert "Thanks" in ctx.replies[-1].title and goals.goal(GID)["raised"] == 400
    await goals.pot_give.callback(goals, Ctx(guild, bo), "900")              # only 600 fits
    assert goals.goal(GID) is None and goals.goal(GID, "done")["raised"] == 1000
    assert m.wallet_of(GID, 8)["balance"] == 1100 - 600
    await goals.pot_goal.callback(goals, Ctx(guild, owner), "500", name="Banner")
    await goals.pot_give.callback(goals, ctx, "100")
    await goals.pot_end.callback(goals, Ctx(guild, owner))
    assert m.wallet_of(GID, 7)["balance"] == 1100 - 400                      # the 100 came back
    await goals.pot.callback(goals, ctx)
    assert ctx.sent[-1]["file"].filename == "pot.png"


async def test_bounties_escrow_claim_and_cancel(tmp_path):
    bot, cogs, guild = await setup(tmp_path)
    goals, m = cogs["MoneyGoals"], cogs["Money"]
    ada, bo = guild.get_member(7), guild.get_member(8)
    rich(cogs, 7, 1000)
    ctx = Ctx(guild, ada)
    await goals.bounty_post.callback(goals, ctx, "300", task="Draw the mascot")
    assert m.wallet_of(GID, 7)["balance"] == 1100 - 300
    b = goals.open_bounties(GID)[0]
    await goals.bounty_claim.callback(goals, ctx, b["id"], proof="me")
    assert "yours" in ctx.replies[-1].title.lower()                         # can't claim your own
    bctx = Ctx(guild, bo)
    await goals.bounty_claim.callback(goals, bctx, b["id"], proof="here it is")
    press = types.SimpleNamespace(guild=guild, user=bo, response=types.SimpleNamespace(
        edit_message=_async_none, send_message=_async_none))
    await goals.decide(press, b["id"], 8, True)
    assert goals.bounty(b["id"])["status"] == "open"                         # Bo can't approve himself
    press.user = ada
    await goals.decide(press, b["id"], 8, True)
    assert goals.bounty(b["id"])["status"] == "done" and m.wallet_of(GID, 8)["balance"] == 400
    await goals.bounty_post.callback(goals, ctx, "200", task="Something else")
    b2 = goals.open_bounties(GID)[0]
    bo_ctx = Ctx(guild, bo)
    await goals.bounty_cancel.callback(goals, bo_ctx, b2["id"])
    assert "Not yours" in bo_ctx.replies[-1].title and goals.bounty(b2["id"])["status"] == "open"
    await goals.bounty_cancel.callback(goals, ctx, b2["id"])
    assert goals.bounty(b2["id"])["status"] == "cancelled" and m.wallet_of(GID, 7)["balance"] == 800
    await goals.bounty_cmd.callback(goals, ctx)
    assert ctx.sent[-1]["file"].filename == "bounties.png"


async def test_auto_bounties_pay_the_first_to_get_there(tmp_path):
    bot, cogs, guild = await setup(tmp_path)
    goals, m = cogs["MoneyGoals"], cogs["Money"]
    owner, ada, bo = guild.get_member(1), guild.get_member(7), guild.get_member(8)
    general = TextChannel(10)
    guild.channels = [general]
    await goals.bounty_auto.callback(goals, Ctx(guild, owner, general), "messages", 3, "250", general)
    b = goals.open_bounties(GID)[0]
    assert b["kind"] == "messages" and b["paid_by"] == "server"
    for _ in range(2):
        await goals.progress(guild, ada, "messages", 1, channel_id=10)
    await goals.progress(guild, bo, "messages", 1, channel_id=99)            # wrong channel
    await goals.progress(guild, ada, "voice", 1)                             # wrong kind
    assert goals.bounty(b["id"])["status"] == "open"
    await goals.progress(guild, ada, "messages", 1, channel_id=10)
    assert goals.bounty(b["id"])["winner"] == 7 and m.wallet_of(GID, 7)["balance"] == 350
    assert "Bounty" in general.sent[-1]["embed"].title
    # running out refunds poster-paid bounties
    rich(cogs, 8, 500)
    bid = goals.post(GID, 8, 200, "Old task", days=-1)
    m.spend(GID, 8, 200, "bounty")
    await goals.expire_loop.coro(goals)
    assert goals.bounty(bid)["status"] == "expired" and m.wallet_of(GID, 8)["balance"] == 600
