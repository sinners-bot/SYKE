"""weekly, jobs, stocks, birthdays, AFK, Wrapped, vibe, catch-up, radio, song quiz and top songs."""

import random
import time
import types
from dataclasses import replace
from datetime import date, datetime
from zoneinfo import ZoneInfo

import discord
import pytest

from syke import economy as econ
from syke import music, music_lists as lists, social, strip_extras as sx, voicemail
from syke.bot import Syke
from syke.config import load_settings
from syke.music_sources import Track
from syke.tldr import Line
from test_economy import FakeCtx

NS = types.SimpleNamespace
GID = 42


@pytest.fixture()
def bot(tmp_path):
    settings = replace(load_settings(), db_path=str(tmp_path / "n.db"), ai_provider="none", web_enabled=False)
    b = Syke(settings)
    b._connection.user = NS(id=999, mention="<@999>", name="SYKE")
    return b


@pytest.fixture()
def strip(bot):
    eco = econ.Economy(bot)
    extras = sx.StripExtras(bot)
    bot.get_cog = lambda name: {"Economy": eco, "StripExtras": extras}.get(name)
    bot.storage.update_config(GID, econ.CONFIG_KEY, open=True)
    return eco, extras


# Weekly and daily streaks

async def test_weekly_pays_grows_and_breaks(strip):
    eco, extras = strip
    ctx = FakeCtx()
    await extras.weekly.callback(extras, ctx)
    first = bot_cash = eco.bot.storage.econ_wallet(GID, 1)["cash"]
    assert "Weekly collected" in ctx.replies[-1].title
    await extras.weekly.callback(extras, ctx)
    assert "Already claimed" in ctx.replies[-1].title and eco.bot.storage.econ_wallet(GID, 1)["cash"] == bot_cash
    eco.bot.storage.econ_adjust(GID, 1, week_at=time.time() - 7 * 86400)
    await extras.weekly.callback(extras, ctx)
    w = eco.bot.storage.econ_wallet(GID, 1)
    assert w["week_streak"] == 2 and w["cash"] - first == sx.weekly_reward(2)
    eco.bot.storage.econ_adjust(GID, 1, week_at=time.time() - 20 * 86400)
    await extras.weekly.callback(extras, ctx)
    assert "lost your 2-week streak" in ctx.replies[-1].description
    assert eco.bot.storage.econ_wallet(GID, 1)["week_streak"] == 1


async def test_losing_the_daily_streak_is_called_out(strip):
    eco, _ = strip
    ctx = FakeCtx()
    eco.bot.storage.econ_touch(GID, 1, econ.STARTING_CASH)
    eco.bot.storage.econ_adjust(GID, 1, daily_at=time.time() - 5 * 86400, streak=6)
    await eco.daily.callback(eco, ctx)
    assert "lost your 6-day streak" in ctx.replies[-1].description


# Jobs

@pytest.mark.parametrize("job", list(sx.JOBS))
def test_every_job_has_exactly_one_right_answer(job):
    rng = random.Random(7)
    for _ in range(40):
        question, options, right = sx.make_task(job, rng, year=2026)
        assert len(options) == 4 and len(set(options)) == 4 and 0 <= right < 4 and question
        if job == "dealer":
            cards = [c.strip("`")[:-1] for c in question.split("\n")[0].split(": ", 1)[1].split()]
            assert options[right] == str(sx.blackjack_total(cards))
        if job == "bouncer":
            ages = [2026 - int(o.rsplit(" ", 1)[1]) for o in options]
            assert [a < 21 for a in ages].count(True) == 1 and ages[right] < 21
        if job == "valet":
            plate = question.split("**`")[1].split("`**")[0]
            assert options[right] == plate


def test_shift_pay_rewards_right_and_fast():
    rng = random.Random(1)
    fast, _ = sx.shift_pay(100, 100, True, 3, rng)
    slow, _ = sx.shift_pay(100, 100, True, 15, rng)
    wrong, _ = sx.shift_pay(100, 100, False, 3, rng)
    assert fast > slow > wrong and sx.blackjack_total(["A", "A", "9"]) == 21


async def test_job_shift_pays_and_unlocks(strip):
    eco, extras = strip
    ctx = FakeCtx()
    eco.bot.storage.econ_touch(GID, 1, econ.STARTING_CASH)
    eco.bot.storage.econ_adjust(GID, 1, job_shifts=9)
    await extras.jobs.callback(extras, ctx, job="dealer")
    assert "Not yet" in ctx.replies[-1].title
    await extras.job.callback(extras, ctx)
    view = ctx.sent[-1].kwargs["view"]
    before = eco.bot.storage.econ_wallet(GID, 1)["cash"]
    card = await view.finish(0, 2.0)
    after = eco.bot.storage.econ_wallet(GID, 1)
    assert after["job_shifts"] == 10 and after["cash"] >= before
    assert any(f.name == "Unlocked" for f in card.fields)
    await extras.job.callback(extras, ctx)
    assert "Off the clock" in ctx.replies[-1].title
    await extras.jobs.callback(extras, ctx, job="card dealer")
    assert extras.job_of(GID, 1) == "dealer"


# Stocks

def test_prices_follow_activity():
    rng = random.Random(3)
    busy = [sx.next_price(100, 60, 20, rng) for _ in range(50)]
    quiet = [sx.next_price(100, 2, 20, rng) for _ in range(50)]
    assert sum(busy) / 50 > 100 > sum(quiet) / 50 and min(quiet) >= 1
    assert sx.sparkline([1, 2, 3, 4]) == "▁▃▅█" and sx.parse_shares("all", 7, 0) == 7


async def test_market_ticks_and_trading(strip):
    eco, extras = strip
    guild = NS(id=GID, voice_channels=[NS(members=[NS(bot=False), NS(bot=False)])])
    for _ in range(30):
        extras._count(GID, "LOL", 5)
    data = extras.tick(guild)
    assert set(data["prices"]) == set(sx.TICKERS) and len(data["history"]["LOL"]) == 1
    ctx = FakeCtx()
    eco.bot.storage.econ_touch(GID, 1, 5_000)
    price = data["prices"]["SYKE"]
    await extras.trade(ctx, "syke", "10", buying=True)
    assert "Bought" in ctx.replies[-1].title
    spent = 5_000 - eco.bot.storage.econ_wallet(GID, 1)["cash"]
    assert spent == pytest.approx(10 * price * 1.01, abs=1)
    assert extras.holdings(GID, 1)["SYKE"][0] == 10
    await extras.trade(ctx, "SYKE", "all", buying=False)
    assert "Sold" in ctx.replies[-1].title and extras.holdings(GID, 1) == {}
    await extras.trade(ctx, "NOPE", "1", buying=True)
    assert "Unknown" in ctx.replies[-1].title
    await extras.stocks.callback(extras, ctx)
    assert "Stock Exchange" in ctx.replies[-1].title


# Birthdays

@pytest.mark.parametrize("text,expected", [
    ("24.12", (12, 24)), ("24/12/1999", (12, 24)), ("24 december", (12, 24)), ("Dec 24th", (12, 24)),
    ("2000-02-29", (2, 29)), ("31.02", None), ("13.13", None), ("soon", None),
])
def test_parse_birthday(text, expected):
    assert social.parse_birthday(text) == expected


def test_birthday_dates():
    assert social.is_birthday(2, 29, date(2027, 2, 28)) and not social.is_birthday(2, 29, date(2028, 2, 28))
    assert social.days_until(12, 24, date(2026, 12, 20)) == 4
    assert social.days_until(1, 1, date(2026, 12, 31)) == 1


class Member:
    def __init__(self, uid, name="Ada"):
        self.id, self.display_name, self.mention = uid, name, f"<@{uid}>"
        self.roles = []
        self.display_avatar = NS(url="https://cdn/a.png")

    async def add_roles(self, *roles, reason=None):
        self.roles += list(roles)

    async def remove_roles(self, *roles, reason=None):
        self.roles = [r for r in self.roles if r not in roles]


async def test_birthdays_are_celebrated_once_and_the_role_expires(bot, strip):
    cog = social.Social(bot)
    sent = []

    async def send(content=None, **kwargs):
        sent.append((content, kwargs))

    role = NS(id=55)
    member = Member(7)
    guild = NS(id=GID, me=NS(guild_permissions=discord.Permissions.none()), get_member=lambda i: member if i == 7 else None,
               get_channel=lambda i: NS(send=send) if i == 10 else None, get_role=lambda i: role if i == 55 else None)
    bot.storage.set_config(GID, social.BDAY_KEY, {"channel": 10, "role": 55, "people": {"7": [11, 21]}})
    now = datetime(2026, 11, 21, 9, 0, tzinfo=ZoneInfo("Europe/Vienna"))
    assert await cog.celebrate(guild, now) == 1
    assert await cog.celebrate(guild, now) == 0           # only once a day
    assert role in member.roles and "Happy birthday" in sent[0][1]["embed"].title
    assert bot.storage.econ_wallet(GID, 7)["cash"] == social.BDAY_GIFT
    data = bot.storage.get_config(GID, social.BDAY_KEY)
    data["holders"]["7"] = time.time() - 1
    bot.storage.set_config(GID, social.BDAY_KEY, data)
    await cog.celebrate(guild, now)
    assert role not in member.roles


# AFK

async def test_afk_tells_pingers_and_welcomes_back(bot):
    cog = social.Social(bot)
    bot.display_prefix = lambda gid: "$"
    data = {"7": {"reason": "dinner", "since": time.time() - 3600, "pings": [], "nick": None}}
    bot.storage.set_config(GID, social.AFK_KEY, data)
    replies = []

    def message(author_id, content, mentions=()):
        async def reply(*args, **kwargs):
            replies.append(kwargs.get("view"))
        return NS(guild=NS(id=GID, get_member=lambda i: NS(id=i, display_name="Ada")),
                  author=NS(id=author_id, bot=False, display_name="Bo"), content=content, mentions=list(mentions),
                  reference=None, channel=NS(id=10), id=900 + author_id, reply=reply)

    def words(view):
        return "\n".join(i.content for i in view.walk_children() if hasattr(i, "content"))

    def ids(view):
        return [getattr(getattr(i, "item", i), "custom_id", None) for i in view.walk_children()]

    await cog.on_message(message(8, "hey <@7>", [NS(id=7)]))
    assert "Ada is AFK" in words(replies[-1]) and "dinner" in words(replies[-1])
    assert f"syke:vmail:{GID}:7" in ids(replies[-1])                                # 📞 Leave a message
    assert len(bot.storage.get_config(GID, social.AFK_KEY)["7"]["pings"]) == 1
    ok, said = voicemail.leave(bot.storage, GID, 7, NS(id=8, display_name="Bo"), "call me back about friday")
    assert ok and "beep" in said
    back = message(7, "im back")
    back.author.display_name = "Ada"
    await cog.on_message(back)
    card = words(replies[-1])
    assert "Welcome back" in card and "<@8>" in card and "**1 new message**" in card and "1 missed call" in card
    assert "syke:vmplay:7" in ids(replies[-1])                                        # ▶️ Play messages
    assert bot.storage.get_config(GID, social.AFK_KEY) == {}
    assert voicemail.leave(bot.storage, GID, 7, NS(id=8, display_name="Bo"), "hi")[0] is False   # they're back


def test_voicemail_rules_and_inbox(bot):
    bot.storage.set_config(GID, social.AFK_KEY, {"7": {"reason": "sleep", "since": time.time() - 60, "pings": []}})
    bo = NS(id=8, display_name="Bo")
    assert voicemail.leave(bot.storage, GID, 7, bo, "   ")[0] is False                 # nothing after the beep
    assert voicemail.leave(bot.storage, GID, 7, NS(id=7, display_name="Ada"), "me")[0] is False
    for n in range(3):
        assert voicemail.leave(bot.storage, GID, 7, bo, f"message {n} <@&1> @everyone")[0]
    ok, said = voicemail.leave(bot.storage, GID, 7, bo, "one more")
    assert not ok and "already left 3" in said                                        # 3 per caller
    saved = voicemail.inbox(bot.storage, GID, 7)
    assert "@everyone" not in saved[0]["text"] and voicemail.new_count(bot.storage, GID, 7) == 3
    box = voicemail.Inbox(bot.storage, GID, 7)
    text = "\n".join(i.content for i in box.walk_children() if hasattr(i, "content"))
    assert "**3 new**" in text and text.index("message 2") < text.index("message 0")   # newest first
    assert voicemail.new_count(bot.storage, GID, 7) == 0                              # played = heard
    assert "**0 new** · 3 saved" in "\n".join(i.content for i in voicemail.Inbox(bot.storage, GID, 7).walk_children()
                                                  if hasattr(i, "content"))


# Wrapped, vibe

def test_wrapped_stats_and_partners():
    tz = ZoneInfo("Europe/Vienna")
    base = datetime(2026, 3, 2, 22, 0, tzinfo=tz).timestamp()
    rows = [(i, 10, "blackjack again 😂 🔥 💀 blackjack", base + i * 86400, 2 if i == 3 else 0, 0) for i in range(5)]
    stats = social.wrapped_stats(rows, tz, (2, 10), [("Bo", 4)], {10: "casino"})
    assert stats["messages"] == 5 and stats["top_words"][0] == "blackjack" and stats["emoji"] == "🔥"
    assert stats["hour"] == 22 and stats["streak"] == 5 and stats["channel"] == "casino"
    assert stats["best_laughs"] == 2
    activity = [(10, 1, "Me", 0), (10, 2, "Bo", 30), (10, 1, "Me", 60), (10, 3, "Cy", 1000)]
    assert social.talk_partners(activity, 1) == [("Bo", 2)]
    png = social.render_wrapped("Ada", 2026, stats)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"


def test_wrapped_skips_crying_and_skull_emoji():
    rows = [(i, 1, "😭😭💀 <:skull_cry:55> <a:kekw:56> ok 🍕", 1.7e9, 0, 0) for i in range(6)]
    stats = social.wrapped_stats(rows, ZoneInfo("UTC"))
    assert stats["emoji"] == "🍕"


def test_top_words_drop_slang_and_favour_your_own_words():
    assert social.word_tokens("hahahaha lmaooo bro that pizza was sooooo good xddd 2024 tbh ngl") == ["pizza"]
    server = [f"arsenal game {i}" for i in range(400)] + ["pizza once"] * 10
    baseline = social.word_baseline(server)
    mine = [(i, 1, "arsenal pizza with friends, arsenal pizza", 1.7e9, 0, 0) for i in range(5)] + \
           [(9, 1, "arsenal arsenal arsenal", 1.7e9, 0, 0)] * 5
    stats = social.wrapped_stats(mine, ZoneInfo("UTC"), baseline=baseline)
    assert stats["top_words"][0] == "pizza"          # "arsenal" is said by everyone, "pizza" is theirs
    assert "arsenal" in stats["top_words"]              # still listed, just lower


def test_talks_to_most_counts_mentions_and_replies(tmp_path):
    from syke.storage import Storage
    store = Storage(str(tmp_path / "w.db"))
    store.add_corpus(GID, [(1, 10, 7, "yo", 1.7e9, "Me", 0, 0, 8), (2, 10, 7, "ok", 1.7e9, "Me", 0, 0, 8),
                           (3, 10, 7, "fine", 1.7e9, "Me", 0, 0, 9), (4, 10, 8, "hi", 1.7e9, "Bo", 0, 0, 7)])
    replies = store.reply_counts(GID, 7, 0)
    assert [tuple(r) for r in replies] == [(8, 2), (9, 1)]
    rows = [(5, 10, "<@9> <@!9> come here <@9>", 1.7e9, 0, 0), (6, 10, "<@9> again", 1.7e9, 0, 0),
            (7, 10, "<@666> <@7>", 1.7e9, 0, 0)]
    names = {8: "Bo", 9: "Cy", 666: "SomeBot"}
    assert social.mention_partners(rows, replies, 7, names, {666}) == [("Cy", 3), ("Bo", 2)]


def test_top_words_skip_chat_filler():
    words = social.word_tokens("heyyy hru hbu ill be there later, okayyy wyd gonna play valorant with kai "
                               "tryna get radiant lowkey, youre literally obsessed with arsenal")
    assert words == ["valorant", "kai", "radiant", "obsessed", "arsenal"]
    filler = [(i, 1, "hey hru ill wyd hbu sup imma", 1.7e9, 0, 0) for i in range(20)]
    assert social.wrapped_stats(filler, ZoneInfo("UTC"))["top_words"] == []


def test_ai_picks_top_words_from_the_pool(monkeypatch):
    import asyncio
    from dataclasses import replace
    from syke import ai
    from syke.config import load_settings
    seen = {}

    async def fake(s, system, user, temperature=1.0, timeout=30, model=None):
        seen["user"] = user
        return '{"words": ["arsenal", "made-up", "nobu", "arsenal", "valorant"]}'

    monkeypatch.setattr(ai, "_call_openai", fake)
    settings = replace(load_settings(), ai_provider="openai", openai_api_key="k")
    pool = [("arsenal", 30), ("nobu", 12), ("valorant", 9), ("sick", 8), ("stuff", 7), ("kai", 6)]
    rows = [(1, 1, "arsenal won again lets gooo", 1.7e9, 0, 0), (2, 1, "nobu sushi tonight", 1.7e9, 0, 0)]
    examples = social.word_examples(rows, [w for w, _ in pool])
    assert examples["arsenal"] == ["arsenal won again lets gooo"]
    picked = asyncio.run(ai.pick_top_words(settings, pool, examples))
    assert picked == ["arsenal", "nobu", "valorant"]          # only real candidates, no duplicates
    assert "- arsenal (30x): arsenal won again lets gooo" in seen["user"]


def test_wrapped_card_draws_badges():
    from PIL import Image
    import io
    stats = social.wrapped_stats([(1, 1, "pizza", 1.7e9, 0, 0)], ZoneInfo("UTC"))
    plain = Image.open(io.BytesIO(social.render_wrapped("Ada", 2026, stats)))
    icon = Image.new("RGBA", (72, 72), (255, 0, 0, 255))
    with_badges = Image.open(io.BytesIO(social.render_wrapped(
        "Ada", 2026, stats, badges=[("Night Owl", icon)] + [(f"Badge {i}", None) for i in range(7)])))
    assert with_badges.height > plain.height     # two rows of medals fit below the stats


def test_offline_vibe_reads_the_room():
    angry = [Line("A", "stfu you idiot", i) for i in range(20)]
    sweet = [Line("A", "love you guys, thanks ❤️", i) for i in range(20)]
    assert social.offline_vibe(angry)["scores"]["toxic"] > social.offline_vibe(sweet)["scores"]["toxic"]
    assert social.offline_vibe(sweet)["mood"] == "Wholesome" and social.bar(50, 10) == "█████░░░░░"


# Music: radio, quiz, top

def test_quiz_answers():
    assert music.quiz_match("dior", "Dior") and music.quiz_match("its munch", "Munch (Feelin' U)")
    assert music.quiz_match("bohemian rapsody", "Bohemian Rhapsody") and not music.quiz_match("rhapsody", "Africa")
    assert lists.resolve_genre("UK Drill") == "drill" and lists.resolve_genre("lo-fi") == "lofi"
    assert lists.resolve_genre("polka") is None


async def test_radio_fills_from_the_genre_without_repeats(bot):
    cog = music.Music(bot)
    player = music.Player(cog, NS(id=GID, voice_client=None))
    player.radio = "drill"
    await cog.radio_fill(player, 5)
    first = {t.label for t in player.queue}
    assert len(first) == 5 and all(t.query for t in player.queue)
    await cog.radio_fill(player, 5)
    assert len({t.label for t in player.queue}) == 10


async def test_plays_are_counted_for_the_charts(bot):
    cog = music.Music(bot)
    for title, who in [("A", 1), ("A", 2), ("B", 1)]:
        cog.record_play(GID, Track(title=title, url=f"https://youtu.be/{title}", requester=who))
    assert bot.storage.top_songs(GID, 0)[0][:3] == ("A", "https://youtu.be/A", 2)
    assert bot.storage.top_djs(GID, 0)[0] == (1, 2)
    ctx = FakeCtx()
    ctx.prefix = ctx.clean_prefix = "$"
    await cog.do_top(ctx, "songs", "week")
    assert "Most played this week" in ctx.replies[-1].title and "youtu.be/A" in ctx.replies[-1].description
    await cog.do_top(ctx, "djs", "all")
    assert "<@1>" in ctx.replies[-1].description


# Time machine and quote book

def test_parse_back():
    now = datetime(2026, 11, 21, 23, 0, tzinfo=ZoneInfo("Europe/Vienna"))
    assert social.parse_back("", now).date() == date(2025, 11, 21)
    assert social.parse_back("2y", now).date() == date(2024, 11, 21)
    assert social.parse_back("6m", now).date() == date(2026, 5, 25)
    assert social.parse_back("2 weeks ago", now).date() == date(2026, 11, 7)
    assert social.parse_back("21.11.2025", now).date() == date(2025, 11, 21)
    assert social.parse_back("31.02.2025", now) is None and social.parse_back("yesterday-ish", now) is None


def _store(bot, rows):
    bot.storage.add_corpus(GID, rows)


async def test_time_machine_recaps_that_day(bot):
    cog = social.Social(bot)
    tz = bot.tz_for(GID)
    year_ago = social.parse_back("", datetime.now(tz)).replace(hour=20, minute=0, second=0, microsecond=0)
    base = year_ago.timestamp()
    _store(bot, [(1000 + i, 10, 7 + i % 2, f"blackjack is rigged message {i}", base + i * 60,
                  "Ada" if i % 2 == 0 else "Bo", 3 if i == 4 else 0, 5 if i == 4 else 0) for i in range(12)])
    ctx = FakeCtx(gid=GID)
    ctx.typing = lambda: _nullcontext()
    await cog.timemachine(ctx, "")
    card = ctx.replies[-1]
    assert "Time machine" in card.title and "Messages" in [f.name for f in card.fields]
    assert any("message 4" in f.value for f in card.fields if f.name == "🔥 Biggest moments")
    await cog.timemachine(ctx, "3y")
    assert "Nothing back then" in ctx.replies[-1].title


class _nullcontext:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


async def test_quote_book_pages_through_the_most_reacted(bot):
    cog = social.Social(bot)
    _store(bot, [(2000 + i, 10, 7, f"quote number {i}", time.time() - i * 3600, "Ada", 0, i) for i in range(8)])
    bot.storage.bump_reactions(GID, 2001, 10, 4)             # live reactions count too
    ctx = FakeCtx(gid=GID)
    ctx.guild = NS(id=GID, get_member=lambda i: None, get_channel_or_thread=lambda i: None)
    await cog.quotebook(ctx, "all", None)
    view = ctx.sent[-1].kwargs["view"]
    first = ctx.replies[-1]
    assert "quote number 1" in first.description and "page 1 of 6" in first.footer.text   # 3+ reactions only
    assert view.jump.url.endswith("/10/2001") and view.back.disabled and not view.forward.disabled
    view.page = 5
    view._sync()
    assert view.forward.disabled and "quote number 3" in view.card().description
    await cog.quotebook(ctx, "decade", None)
    assert "Which pages" in ctx.replies[-1].title


def test_offline_persona_is_deterministic_and_reads_age_from_style():
    from syke import ai
    slangy = ["omg lmao 😭 fr", "ngl lowkey bruh 💀", "deadass istg", "lets gooo", "idk brb"] * 5
    formal = ["Good evening everyone.", "I believe that is correct.", "Thank you for clarifying.",
              "Let us discuss this further."] * 5
    young = ai.offline_persona("Ada", slangy, seed=7)
    old = ai.offline_persona("Bo", formal, seed=7)
    assert set(young) == {"sound_status", "status_blurb", "home_place", "place_blurb", "discord_age", "age_blurb"}
    assert young == ai.offline_persona("Ada", slangy, seed=7)        # deterministic
    assert young["discord_age"] < old["discord_age"]                 # slang reads younger than full sentences
    assert 13 <= young["discord_age"] <= 99


async def test_wrapped_persona_needs_ai_and_enough_messages():
    from syke import ai
    import types
    none = types.SimpleNamespace(ai_provider="none")
    assert await ai.wrapped_persona(none, "Ada", ["hi"] * 20) is None
    real = types.SimpleNamespace(ai_provider="openai")
    assert await ai.wrapped_persona(real, "Ada", ["hi"]) is None     # too few messages, no AI call


def test_persona_card_renders_without_tofu():
    import io
    from syke import social, voicemail
    from PIL import Image
    persona = {"sound_status": "Chronically Online 😭", "status_blurb": "never logs off",
               "home_place": "a 3am Waffle House", "place_blurb": "chaotic and comforting",
               "discord_age": 19, "age_blurb": "pure slang"}
    png = social.render_persona_card("Ging", 2026, persona, None, 892)
    img = Image.open(io.BytesIO(png))
    assert img.size == (1080, 1350) and img.format == "PNG"
    assert social._no_tofu("lmao 😭 fr 💀") == "lmao  fr"             # emoji stripped from drawn text


def test_wrapped_view_pages_with_buttons():
    import discord
    from syke import social
    pages = [{"bytes": b"a", "filename": "wrapped.png", "embed": discord.Embed(description="overview")},
             {"bytes": b"b", "filename": "vibe.png", "embed": discord.Embed(description="vibe")}]
    pages[0]["embed"].set_author(name="Ada's 2026 Wrapped · Overview")
    view = social.WrappedView(pages)
    assert view.counter.label == "Overview · 1/2" and view.prev.disabled and not view.next.disabled
    assert view.file().filename == "wrapped.png"
    view.index = 1
    view._sync()
    assert view.counter.label == "2/2" and not view.prev.disabled and view.next.disabled
    assert view.file().filename == "vibe.png"


def test_vibe_sample_dedupes_filters_and_spreads():
    from syke import social
    items = ["hi"] * 40 + [f"real message number {i} here" for i in range(200)] + ["dupe line"] * 15
    out = social.vibe_sample(items, k=50)
    assert len(out) == 50 and len(set(out)) == 50          # deduped
    assert all(len(x.split()) >= 2 for x in out)           # one-word noise dropped
    assert "real message number 0 here" in out[0] and "19" in out[-1]   # spread across the year
    assert social.vibe_sample(["one", "two", "ok go now"]) == ["ok go now"]   # short ones filtered


async def test_trackall_watches_every_readable_channel():
    import types
    from syke.bot import SykeCommands
    tracked = set()

    class Store:
        def track(self, gid, cid):
            new = cid not in tracked
            tracked.add(cid)
            return new
    cog = SykeCommands.__new__(SykeCommands)
    cog.bot = types.SimpleNamespace(storage=Store(),
                                    scanner=types.SimpleNamespace(invalidate=lambda gid: None))
    cog.p = lambda ctx: "$"

    def chan(cid, can):
        perms = types.SimpleNamespace(view_channel=can, read_message_history=can)
        return types.SimpleNamespace(id=cid, permissions_for=lambda m, p=perms: p)
    me = object()
    guild = types.SimpleNamespace(id=1, me=me, text_channels=[chan(10, True), chan(11, True), chan(12, False)])
    sent = []

    async def reply(*a, **k):
        sent.append(k.get("embed"))
    ctx = types.SimpleNamespace(guild=guild, reply=reply)
    await SykeCommands.trackall.callback(cog, ctx)
    assert tracked == {10, 11}                             # only the two readable ones
    body = sent[-1].description
    assert "**2** new channel" in body and "Skipped **1**" in body and "collect all" in body


async def test_voicemail_buttons_and_command(bot):
    cog = social.Social(bot)
    bot.storage.set_config(GID, social.AFK_KEY, {"7": {"reason": "gym", "since": time.time() - 60, "pings": []}})
    said = []

    class Response:
        async def send_message(self, content=None, **kw):
            said.append((content, kw))

        async def send_modal(self, modal):
            said.append(("modal", modal))
    guild = NS(id=GID, get_member=lambda i: NS(id=i, display_name="[AFK] Ada"))
    press = NS(user=NS(id=8, display_name="Bo"), guild=guild, client=bot, response=Response())
    await voicemail.LeaveButton(GID, 7).callback(press)
    form = said[-1][1]
    assert said[-1][0] == "modal" and form.title == "📞 Ada's voicemail"
    form.words._value = "are we still on for tonight"
    await form.on_submit(press)
    assert "beep" in said[-1][0] and said[-1][1]["ephemeral"]
    own = NS(user=NS(id=7), guild=guild, client=bot, response=Response())
    await voicemail.LeaveButton(GID, 7).callback(own)
    assert "your own voicemail" in said[-1][0]
    await voicemail.PlayButton(7).callback(press)                                    # not Bo's messages
    assert "aren't for you" in said[-1][0]
    await voicemail.PlayButton(7).callback(own)
    assert isinstance(said[-1][1]["view"], voicemail.Inbox) and said[-1][1]["ephemeral"]

    sent = []

    async def reply(*a, **kw):
        sent.append(kw)

    async def send(*a, **kw):
        sent.append(kw)
    me = NS()
    channel = NS(permissions_for=lambda m: NS(manage_messages=False))
    ctx = NS(guild=NS(id=GID, me=me), author=NS(id=9, display_name="Cy"), channel=channel, reply=reply, send=send,
             message=NS())
    await cog.voicemail_cmd.callback(cog, ctx, NS(id=7, display_name="[AFK] Ada"), message="call me")
    assert "Message left" in sent[-1]["embed"].title
    assert [m["name"] for m in voicemail.inbox(bot.storage, GID, 7)] == ["Bo", "Cy"]
    await cog.voicemail_cmd.callback(cog, NS(**{**ctx.__dict__, "author": NS(id=7)}))
    assert "syke:vmplay:7" in [getattr(getattr(i, "item", i), "custom_id", None) for i in sent[-1]["view"].walk_children()]
