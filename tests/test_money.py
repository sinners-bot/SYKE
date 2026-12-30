"""The economy's core: themes, the book, earning, seasons, wallets and the pictures."""

import time
import types
from datetime import datetime

import pytest

from money_fakes import GID, Ctx, Guild, Member, VoiceChannel, make_bot
from syke import money, money_art as art


def test_theme_names_and_amounts():
    theme = money.Theme.of({"singular": "Petal", "plural": "Petals", "icon": "🌸", "shop": "The Konbini",
                            "style": "pastel", "accent": 0xFF7AB6})
    assert theme.amount(1) == "1 Petal" and theme.amount(1250) == "1,250 Petals" and theme.short(5) == "🌸 5"
    assert theme.accent == (255, 122, 182) and theme.style == "pastel"
    assert money.Theme.of({"style": "nonsense"}).style == "auto"
    assert money.plural_of("Bean") == "Beans" and money.plural_of("Stardust") == "Stardust"
    assert money.plural_of("Penny") == "Pennies" and money.plural_of("Box") == "Boxes"
    assert money.clean_name("**Gold** <@123> https://x.y coins") == "Gold coins"


@pytest.mark.parametrize("text,have,want", [("500", None, 500), ("1.5k", None, 1500), ("2m", None, 2_000_000),
                                            ("1,000", None, 1000), ("all", 70, 70), ("half", 70, 35), ("0", None, None),
                                            ("-5", None, None), ("lots", None, None), ("all", None, None)])
def test_parse_amount(text, have, want):
    assert money.parse_amount(text, have) == want


def test_seasons():
    when = datetime(2026, 12, 30, 15, 0)
    assert money.season_id(when, "month") == "2026-12" and money.season_id(when, "quarter") == "2026-Q4"
    assert money.season_id(when, "off") == "all"
    assert money.season_label("2026-12") == "December 2026" and money.season_label("2026-Q4") == "Q4 2026"
    assert money.season_end(when, "month") == datetime(2027, 1, 1)
    assert money.season_end(datetime(2026, 2, 3), "quarter") == datetime(2026, 4, 1)
    assert money.season_end(when, "off") is None


def test_book_moves_money_through_the_ledger(tmp_path):
    from syke.storage import Storage
    book = money.Book(Storage(str(tmp_path / "b.db")))
    assert book.wallet(1, 10)["new"]
    assert book.credit(1, 10, 300, "chat", season="2026-12", start=100) == 400       # wallets open with the start
    assert book.debit(1, 10, 500, "shop") is None and book.balance(1, 10) == 400      # short: nothing changes
    assert book.debit(1, 10, 150, "shop") == 250
    assert book.transfer(1, 10, 11, 100) == 150 and book.balance(1, 11) == 100
    assert book.transfer(1, 10, 11, 1000) is None and book.transfer(1, 10, 10, 5) is None
    w = book.wallet(1, 10)
    assert w["earned"] == 300 and w["season_earned"] == 300 and w["season"] == "2026-12"
    book.credit(1, 10, 50, "chat", season="2027-01")                                  # a new season starts over
    assert book.wallet(1, 10)["season_earned"] == 50
    book.credit(1, 10, 999, "refund", earned=False)
    assert book.wallet(1, 10)["earned"] == 350                                        # refunds aren't earnings
    assert [e["kind"] for e in book.ledger(1, 10)][:2] == ["refund", "chat"]
    assert book.daily(1, 10, "d", "chat", 200, 300) == 200 and book.daily(1, 10, "d", "chat", 200, 300) == 100
    assert book.daily(1, 10, "d", "chat", 5, 300) == 0 and book.today(1, 10, "d") == 300
    assert book.top(1)[0][0] == 10 and book.rank(1, 11) == (2, 2)


def test_closing_a_season_gives_badges_and_resets(tmp_path):
    from syke.storage import Storage
    book = money.Book(Storage(str(tmp_path / "b.db")))
    for uid, amount in ((1, 500), (2, 900), (3, 100), (4, 50)):
        book.credit(9, uid, amount, "chat", season="2026-11")
    podium = book.close_season(9, "2026-11", reset=True, start=100)
    assert podium == [(2, 900), (1, 500), (3, 100)]
    assert book.badges(9, 2)[0]["place"] == 1 and book.badges(9, 2)[0]["label"] == "November 2026"
    assert book.badges(9, 4) == [] and book.balance(9, 2) == 100 and book.balance(9, 4) == 100
    assert book.wipe(9) == 4 and book.top(9) == []


def test_offline_theme_ideas_read_the_server():
    g = Guild(name="Sakura Anime Club")
    g.channels = [types.SimpleNamespace(name="manga-talk")]
    ideas = money.offline_themes(g)
    assert ideas[0]["plural"] == "Petals" and ideas[-1]["plural"] == "Coins"
    g2 = Guild(name="Night Owls")
    g2.channels = [types.SimpleNamespace(name="lofi-beats"), types.SimpleNamespace(name="studio")]
    from money_fakes import Emoji
    g2.emojis = [Emoji(5, "owlcoin", guild=g2)]
    best = money.offline_themes(g2)[0]
    assert best["plural"] == "Plays" and best["icon"] == "<:owlcoin:5>"              # the server's own money emoji


async def test_earning_follows_caps_rate_and_the_switch(tmp_path):
    bot, cogs = await make_bot(tmp_path)
    m = cogs["Money"]
    assert m.earn(GID, 7, "birthday") == 250 and m.earn(GID, 7, "birthday") == 0      # capped for the day
    bot.storage.update_config(GID, money.CONFIG, rate=2)
    assert m.earn(GID, 7, "quiz") == 40
    assert m.wallet_of(GID, 7)["balance"] == 100 + 250 + 40                            # the start, then earnings
    bot.storage.update_config(GID, "features", money=False)
    assert m.earn(GID, 7, "quiz") == 0


async def test_chat_pays_once_a_minute_and_skips_spam(tmp_path):
    bot, cogs = await make_bot(tmp_path)
    m = cogs["Money"]
    guild = Guild().add(Member(7))
    author = guild.get_member(7)
    channel = types.SimpleNamespace(id=10, parent_id=None)

    def msg(text, **kw):
        return types.SimpleNamespace(guild=guild, author=author, channel=channel, content=text, attachments=[],
                                     mentions=kw.get("mentions", []), reference=None, webhook_id=None)

    await m.on_message(msg("hi"))                                         # too short
    assert m.wallet_of(GID, 7)["earned"] == 0
    await m.on_message(msg("this counts as a real message"))
    first = m.wallet_of(GID, 7)["earned"]
    assert 2 <= first <= 5
    await m.on_message(msg("another real message right away"))           # cooldown
    assert m.wallet_of(GID, 7)["earned"] == first
    m._last_chat[(GID, 7)] = (time.time() - 120, hash("this counts as a real message"))
    await m.on_message(msg("this counts as a real message"))              # the same text again
    assert m.wallet_of(GID, 7)["earned"] == first
    bot.storage.update_config(GID, money.CONFIG, noearn_channels=[10])
    m._last_chat.clear()
    await m.on_message(msg("something brand new to say"))
    assert m.wallet_of(GID, 7)["earned"] == first


async def test_helping_newcomers_reactions_voice_and_events(tmp_path):
    bot, cogs = await make_bot(tmp_path)
    m = cogs["Money"]
    newbie, helper = Member(8, "Newbie", joined_days=1), Member(7, "Ada")
    guild = Guild().add(newbie, helper)
    message = types.SimpleNamespace(guild=guild, author=helper, mentions=[newbie], reference=None)
    await m.helped_newcomer(message)
    await m.helped_newcomer(message)                                      # once per newcomer a day
    assert m.book.today(GID, 7, m.day(GID)) == 15
    m.bot.get_guild = lambda gid: guild
    payload = types.SimpleNamespace(guild_id=GID, user_id=8, message_author_id=7, member=newbie)
    await m.on_raw_reaction_add(payload)
    payload.user_id = 7                                                    # own reactions don't count
    await m.on_raw_reaction_add(payload)
    assert m.book.today(GID, 7, m.day(GID)) == 16
    vc = VoiceChannel(30)
    newbie.voice = types.SimpleNamespace(self_deaf=False, deaf=False)
    helper.voice = types.SimpleNamespace(self_deaf=True, deaf=False)
    vc.members = [newbie, helper]
    guild.voice_channels = [vc]
    assert await m.voice_minute(guild) == 1                               # deafened people don't earn
    vc.members = [newbie]
    assert await m.voice_minute(guild) == 0                               # alone doesn't count
    await m.on_syke_earn(GID, helper, "promise")
    assert m.book.today(GID, 7, m.day(GID)) == 16 + 25


async def test_wallet_give_and_richest(tmp_path):
    bot, cogs = await make_bot(tmp_path)
    m = cogs["Money"]
    guild = Guild().add(Member(7, "Ada"), Member(8, "Bo"))
    ctx = Ctx(guild, guild.get_member(7))
    await m.bal.callback(m, ctx)
    assert ctx.sent[-1]["file"].filename == "wallet.png"
    await m.give.callback(m, ctx, guild.get_member(8), "60")
    assert "Sent" in ctx.replies[-1].title and m.wallet_of(GID, 8)["balance"] == 160
    await m.give.callback(m, ctx, guild.get_member(8), "5000")
    assert "Not enough" in ctx.replies[-1].title
    await m.give.callback(m, ctx, guild.get_member(7), "5")
    assert "someone else" in ctx.replies[-1].title
    await m.richest.callback(m, ctx)
    assert ctx.sent[-1]["file"].filename == "richest.png"
    await m.season_cmd.callback(m, ctx)
    assert "ends" in ctx.replies[-1].description


async def test_season_rolls_over_once(tmp_path):
    bot, cogs = await make_bot(tmp_path)
    m = cogs["Money"]
    guild = Guild().add(Member(7, "Ada"))
    assert await m.roll_season(guild) is None                             # the first look just notes the season
    m.earn(GID, 7, "birthday")
    sid = m.season(GID)
    real_season = m.season
    m.season = lambda gid: "2099-01"
    assert await m.roll_season(guild) is None                             # seen for days only: no podium yet
    assert m.book.balance(GID, 7) == 350 and m.book.badges(GID, 7) == []
    m.season = real_season
    bot.storage.update_config(GID, money.SEASON_KEY, current=sid, since=time.time() - 40 * 86400)
    m.season = lambda gid: "2099-01"
    podium = await m.roll_season(guild)
    assert podium == [(7, 250)] and m.book.badges(GID, 7)[0]["season"] == sid
    assert m.book.balance(GID, 7) == 100                                  # money reset to the start
    assert await m.roll_season(guild) is None


async def test_admin_theme_commands(tmp_path):
    bot, cogs = await make_bot(tmp_path)
    m = cogs["Money"]
    guild = Guild().add(Member(1, "Owner", admin=True))
    ctx = Ctx(guild, guild.get_member(1))
    await m.eco_name.callback(m, ctx, names="Bean")
    await m.eco_shop.callback(m, ctx, name="The Café")
    await m.eco_style.callback(m, ctx, "cozy")
    await m.eco_colour.callback(m, ctx, "#b0623a")
    theme = m.theme(GID)
    assert (theme.singular, theme.plural, theme.shop, theme.style, theme.accent) == \
        ("Bean", "Beans", "The Café", "cozy", (0xB0, 0x62, 0x3A))
    await m.eco_style.callback(m, ctx, "vaporwave")
    assert "Which style" in ctx.replies[-1].title
    await m.eco_add.callback(m, ctx, Member(5), "1k")
    assert m.wallet_of(GID, 5)["balance"] == 1100
    await m.eco_remove.callback(m, ctx, Member(5), "all")
    assert m.wallet_of(GID, 5)["balance"] == 0


def test_icon_accent_and_auto_style():
    from PIL import Image
    icon = Image.new("RGBA", (64, 64), (255, 255, 255, 255))
    for x in range(20, 44):
        for y in range(20, 44):
            icon.putpixel((x, y), (230, 40, 90, 255))
    accent = art.icon_accent(icon)
    assert accent[0] > 180 and accent[1] < 100
    assert art.auto_style((240, 200, 220)) == "pastel" and art.auto_style((120, 120, 120)) == "minimal"
    assert art.auto_style((40, 10, 20)) == "gothic" and art.auto_style((230, 40, 90)) == "neon"
    for style in art.STYLES:
        look = art.make_look(style, (230, 40, 90))
        assert art.contrast(look.text, look.bg) >= 4.5, style            # body text stays readable


def test_every_picture_draws_in_every_style():
    theme = money.Theme.of({"singular": "Petal", "plural": "Petals", "shop": "The Konbini"})
    card = {"kind": "lore", "name": "Main character", "rarity": "legendary", "text": "it's giving main character",
            "serial": 3, "sub": "first said by Bo"}
    for style in art.STYLES:
        look = art.make_look(style, (90, 160, 255))
        pngs = [art.wallet_card(look, theme, None, "Server", "Ada 🌸", None, 12, None, 0, 0, "December 2026", 0, [],
                                None),
                art.leaderboard(look, theme, None, "Server", "Richest", [("Ada", 10, None)]),
                art.shop_card(look, theme, None, "Server", [], 0, "Ada"),
                art.receipt(look, theme, None, "Server", "Shop", "Item", 5, 10, "Ada", "today", 1),
                art.pot_card(look, theme, None, "Server", "Goal", 5, 5, [], True),
                art.season_card(look, theme, None, "Server", "Season", [("Ada", 9, None)], "note"),
                art.bounty_board(look, theme, None, "Server", []),
                art.trading_card(look, theme, "Server", card),
                art.collection_card(look, theme, "Server", "Ada", None, [("Members", 1, 4)], {"rare": 1}, [card])]
        assert all(p[:8] == b"\x89PNG\r\n\x1a\n" for p in pngs), style
