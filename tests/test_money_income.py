"""Ways to earn: streaks, one-time rewards, drops, salaries, the bank, designs with royalties and invite rewards."""

import io
import time
import types
from datetime import datetime, timedelta, timezone

from PIL import Image

from money_fakes import GID, Ctx, Guild, Member, Role, TextChannel, make_bot
from syke import money
from syke.money import CONFIG


async def setup(tmp_path):
    bot, cogs = await make_bot(tmp_path)
    guild = Guild().add(Member(7, "Ada"), Member(8, "Bo"), Member(1, "Owner", admin=True))
    bot.get_guild = lambda gid: guild if gid == GID else None
    return bot, cogs, guild


def test_streak_tiers():
    assert [money.streak_multiplier(d) for d in (0, 2, 3, 6, 7, 13, 14, 29, 30, 99)] == \
        [1.0, 1.0, 1.2, 1.2, 1.5, 1.5, 1.75, 1.75, 2.0, 2.0]


async def test_streaks_grow_reset_and_raise_pay(tmp_path):
    bot, cogs, guild = await setup(tmp_path)
    m = cogs["Money"]
    book = m.book
    assert book.touch_streak(GID, 7, "2026-12-01", "2026-11-30") == (1, True)
    assert book.touch_streak(GID, 7, "2026-12-01", "2026-11-30") == (1, False)      # once a day
    for day in range(2, 8):
        count, _ = book.touch_streak(GID, 7, f"2026-12-{day:02d}", f"2026-12-{day - 1:02d}")
    assert count == 7 and book.streak(GID, 7, "2026-12-08", "2026-12-07") == 7
    assert book.streak(GID, 7, "2026-12-09", "2026-12-08") == 0                      # a missed day breaks it
    assert book.touch_streak(GID, 7, "2026-12-10", "2026-12-09") == (1, True)
    m.streak_of = lambda gid, uid: 7 if uid == 7 else 0
    assert m.earn(GID, 7, "promise") == round(25 * 1.5) and m.earn(GID, 8, "promise") == 25
    bot.storage.update_config(GID, CONFIG, streaks=False)
    assert m.earn(GID, 7, "quiz") == 20


async def test_level_badge_and_set_rewards_pay_once(tmp_path):
    bot, cogs, guild = await setup(tmp_path)
    m, cards = cogs["Money"], cogs["MoneyCards"]
    assert m.level_reward(GID, 7, 4) == 100 and m.level_reward(GID, 7, 4) == 0
    assert m.reward_once(GID, 7, "badge:x", 250, "badge") == 250 and m.reward_once(GID, 7, "badge:x", 250, "badge") == 0
    from money_fakes import Emoji
    guild.emojis = [Emoji(300 + i, f"e{i}", guild=guild) for i in range(3)]
    bot.storage.top_authors = lambda gid, limit=40: []
    pool = await cards.pool(guild)
    for key in [k for k in pool if k.startswith("e:")]:
        cards.give(GID, 7, pool[key])
    assert await cards.finished_sets(guild, 7) == [("Emojis", 1000)]
    assert await cards.finished_sets(guild, 7) == []
    before = m.wallet_of(GID, 7)["balance"]
    assert before == 100 + 100 + 250 + 1000


async def test_level_up_message_mentions_the_reward(tmp_path):
    bot, cogs, guild = await setup(tmp_path)
    from syke.levels import Levels
    levels = Levels(bot)
    channel = TextChannel(10)
    ada = guild.get_member(7)
    message = types.SimpleNamespace(guild=guild, author=ada, channel=channel)
    await levels.level_up(message, 3, {})
    assert "+75 Coins" in channel.sent[-1]["content"]
    await levels.level_up(message, 3, {"announce": "off"})                      # admins can turn messages off
    assert len(channel.sent) == 1


async def test_drops_only_in_busy_chats_and_one_winner(tmp_path):
    bot, cogs, guild = await setup(tmp_path)
    income, m = cogs["MoneyIncome"], cogs["Money"]
    now = time.time()
    assert not income.wants_drop(GID, 10, now, roll=0)                          # nobody's talking
    from collections import deque
    income._chat[10] = deque([(now - i, 7 if i % 2 else 8) for i in range(10)])
    assert not income.wants_drop(GID, 10, now, roll=0)                          # only two people
    income._chat[10].append((now, 1))
    assert income.wants_drop(GID, 10, now, roll=0) and not income.wants_drop(GID, 10, now, roll=0.99)
    income._last_drop[GID] = now
    assert not income.wants_drop(GID, 10, now, roll=0)                          # waits between drops
    bot.storage.update_config(GID, CONFIG, drops=False)
    income._last_drop.clear()
    assert not income.wants_drop(GID, 10, now, roll=0)

    from syke.money_income import DropView
    view = DropView(income, guild, 120, m.theme(GID))

    class Press:
        def __init__(self, user):
            self.user, self.said = user, []

            async def edit_message(**kw):
                self.said.append(("edit", kw))

            async def send_message(text, **kw):
                self.said.append(("send", text))
            self.response = types.SimpleNamespace(edit_message=edit_message, send_message=send_message)

    first, second = Press(guild.get_member(7)), Press(guild.get_member(8))
    await view.grab(first)
    await view.grab(second)
    assert first.said[0][0] == "edit" and "got there first" in second.said[0][1]
    assert "took **120 Coins**" in first.said[0][1]["view"].card.description
    assert m.wallet_of(GID, 7)["balance"] == 220 and m.wallet_of(GID, 8)["balance"] == 100


async def test_salaries_pay_once_a_period_to_active_people(tmp_path):
    bot, cogs, guild = await setup(tmp_path)
    income, m = cogs["MoneyIncome"], cogs["Money"]
    mods = Role("Mods", position=3)
    ada, bo = guild.get_member(7), guild.get_member(8)
    mods.members = [ada, bo]
    guild.roles = [mods]
    bot.storage.update_config(GID, CONFIG, salaries=[{"role": mods.id, "amount": 300, "period": "daily"}])
    m.earn(GID, 7, "quiz")                                                        # Ada was around today
    assert await income.pay_salaries(guild) == 1 and await income.pay_salaries(guild) == 0
    assert m.wallet_of(GID, 7)["balance"] == 100 + 20 + 300 and m.wallet_of(GID, 8)["balance"] == 100
    bot.storage.update_config(GID, CONFIG, salary_active=False)
    assert await income.pay_salaries(guild) == 1                                  # now Bo too
    ctx = Ctx(guild, guild.get_member(1))
    await income.salary.callback(income, ctx, mods, "500", "weekly")
    assert income.salaries(GID) == [{"role": mods.id, "amount": 500, "period": "weekly"}]
    await income.salary.callback(income, ctx, mods, "off")
    assert income.salaries(GID) == []


async def test_bank_interest_and_season_reset(tmp_path):
    bot, cogs, guild = await setup(tmp_path)
    income, m = cogs["MoneyIncome"], cogs["Money"]
    m.pay(GID, 7, 49_900, "admin")
    ctx = Ctx(guild, guild.get_member(7))
    await income.deposit.callback(income, ctx, "40000")
    w = m.wallet_of(GID, 7)
    assert (w["balance"], w["bank"]) == (10_000, 40_000)
    await income.withdraw.callback(income, ctx, "50000")
    assert "Not enough" in ctx.replies[-1].title
    assert await income.pay_interest(guild) is None                              # first week just starts the clock
    bot.storage.update_config(GID, "money_interest", week="1999-W01")
    await income.pay_interest(guild)
    assert m.wallet_of(GID, 7)["bank"] == 40_000 + 500                           # 2% is 800, capped at 500
    assert m.book.top(GID)[0] == (7, 50_500)                                     # richest counts the bank
    m.book.close_season(GID, "2026-12", reset=True, start=100)
    w = m.wallet_of(GID, 7)
    assert (w["balance"], w["bank"]) == (100, 0)
    await income.bank.callback(income, ctx)
    assert "2%" in ctx.replies[-1].description


def _png(hole=False) -> bytes:
    img = Image.new("RGBA", (800, 500) if not hole else (300, 300), (200, 60, 120, 255))
    if hole:
        for x in range(75, 225):
            for y in range(75, 225):
                img.putpixel((x, y), (0, 0, 0, 0))
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


async def _read(data):
    return data


async def test_member_designs_and_royalties(tmp_path):
    bot, cogs, guild = await setup(tmp_path)
    wardrobe, shop, m = cogs["MoneyWardrobe"], cogs["MoneyShop"], cogs["Money"]
    guild.channels = [TextChannel(50, "staff")]
    bot.storage.update_config(GID, CONFIG, review_channel=50)
    ada, bo = guild.get_member(7), guild.get_member(8)
    picture = types.SimpleNamespace(read=lambda: _read(_png()))
    ctx = Ctx(guild, ada, attachments=[picture])
    await wardrobe.submit.callback(wardrobe, ctx, "background", "2000", name="Night City")
    pending = shop.perks(GID, 7, "pending")[0]
    assert pending["kind"] == "submission" and guild.channels[0].sent

    from test_money_cosmetics import Press
    await shop.review(Press(guild, Member(1, "Owner", admin=True)), pending["id"], True)
    items = bot.storage.get_config(GID, CONFIG)["items"]
    assert items[-1]["creator"] == 7 and items[-1]["category"] == "Made by members"
    key = f"item:{items[-1]['id']}"
    assert wardrobe.closet.owns(GID, 7, key)                                      # the maker gets it free
    m.pay(GID, 8, 5000, "admin")
    out = await shop.buy_item(guild, bo, items[-1])
    assert out.ok and m.wallet_of(GID, 7)["balance"] == 100 + 600                # 30% of 2,000
    await wardrobe.creations.callback(wardrobe, ctx)
    assert "sold 1" in ctx.replies[-1].description and "600" in ctx.replies[-1].description
    bad = Ctx(guild, ada, attachments=[types.SimpleNamespace(read=lambda: _read(_png()))])
    await wardrobe.submit.callback(wardrobe, bad, "frame", "900", name="Solid")
    assert "see-through" in bad.replies[-1].description


async def test_invite_rewards_need_a_week_a_real_account_and_chat(tmp_path):
    bot, cogs, guild = await setup(tmp_path)
    income, m = cogs["MoneyIncome"], cogs["Money"]
    week_ago = time.time() - 8 * 86400
    newbie = Member(20, "Newbie", joined_days=8)
    newbie.created_at = datetime.now(timezone.utc) - timedelta(days=400)
    alt = Member(21, "Alt", joined_days=8)
    alt.created_at = datetime.now(timezone.utc) - timedelta(days=9)
    guild.add(newbie, alt)
    for who in (newbie, alt):
        await income.on_member_join(types.SimpleNamespace(bot=False, guild=guild, id=who.id))
        bot.storage._write("UPDATE money_invites SET first_join = ? WHERE user_id = ?", (week_ago, who.id))
        bot.storage.remember_join(GID, who.id, inviter_id=7, inviter_name="Ada", code="abc", kind="user",
                                  joined_at=week_ago)
    assert await income.check_invites(guild) == 0                                 # nobody has chatted yet
    for _ in range(5):
        m.book.credit(GID, 20, 3, "chat")
        m.book.credit(GID, 21, 3, "chat")
    assert await income.check_invites(guild) == 1
    assert m.wallet_of(GID, 7)["balance"] == 100 + 500
    status = dict(bot.storage._read("SELECT user_id, status FROM money_invites", ()))
    assert status == {20: "paid", 21: "new account"}
    await income.on_member_join(types.SimpleNamespace(bot=False, guild=guild, id=20))   # rejoining pays nobody
    assert await income.check_invites(guild) == 0


async def test_economy_cards_take_on_the_server_look(tmp_path):
    from syke import money_style
    from syke.style import HERE, WARN
    bot, cogs, guild = await setup(tmp_path)
    bot.storage.update_config(GID, CONFIG, singular="Petal", plural="Petals", icon="🌸", style="pastel",
                              accent=0xFF7AB6)
    plain = money_style.embed("🏦 Deposited", "**500 Petals** went in.")
    assert plain.title.startswith("✅") or plain.title == "🏦 Deposited"          # outside a server: as before
    token = HERE.set(guild)
    try:
        card = money_style.embed("🏦 Deposited!", "**500 Petals** went into the bank.")
        assert card.title == "♡ Deposited" and card.colour.value == 0xFF7AB6
        assert card.description == "🌸 **500 Petals** went into the bank."
        oops = money_style.problem("Not enough", "You have **1 Petal**.")
        assert oops.colour.value not in (0xFF7AB6, WARN.value) and oops.description.startswith("You have 🌸 **1 Petal**")
        bot.storage.update_config(GID, CONFIG, style="gothic")
        assert money_style.embed("Bought").title == "✠ Bought"
    finally:
        HERE.reset(token)
