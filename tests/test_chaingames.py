"""Counting and word-chain channels."""

import types

from syke import chaingames as cg
from tests.test_serverbuild import GID, Guild, make_bot

NS = types.SimpleNamespace


def test_read_count():
    assert cg.read_count("57") == 57 and cg.read_count("50+7 nice") == 57 and cg.read_count("4*5") == 20
    assert cg.read_count("(2+3)*2") == 10 and cg.read_count("2^3") == 8
    assert cg.read_count("7/2") is None and cg.read_count("hello 5") is None and cg.read_count("") is None


def test_judge_count():
    state = {"next": 5, "last_user": 1}
    assert cg.judge_count(state, 2, 5) == "ok" and cg.judge_count(state, 2, 6) == "wrong"
    assert cg.judge_count(state, 1, 5) == "twice"
    assert cg.judge_count({}, 1, 1) == "ok"


def test_words_and_dictionary():
    assert cg.read_word("Apple") == "apple" and cg.read_word("two words") is None and cg.read_word("x") is None
    assert "zyzzyva" in cg.WORDS and "selfie" in cg.WORDS and "qwrtyx" not in cg.WORDS
    state = {"last_word": "apple", "last_user": 1, "used": ["apple"]}
    assert cg.judge_word(state, 2, "egg") == "ok"
    assert cg.judge_word(state, 1, "egg") == "twice"
    assert cg.judge_word(state, 2, "goat") == "letter"
    assert cg.judge_word({"last_word": "pine", "used": ["egg"]}, 2, "egg") == "used"
    assert cg.judge_word(state, 2, "eqqqx") == "fake"
    assert cg.judge_word(state, 2, "eqqqx", allowed={"eqqqx"}) == "ok"
    assert cg.judge_word(state, 2, "eqqqx", check_dictionary=False) == "ok"
    assert cg.judge_word({}, 2, "ever-green") == "ok"                              # hyphenated real words


class Channel:
    def __init__(self, ident):
        self.id, self.said = ident, []

    async def send(self, text, allowed_mentions=None):
        self.said.append(text)


class Message:
    def __init__(self, guild, channel, author, content, ident):
        self.guild, self.channel, self.content, self.id = guild, channel, content, ident
        self.author = NS(id=author, bot=False, mention=f"<@{author}>")
        self.webhook_id, self.reactions = None, []

    async def add_reaction(self, emoji):
        self.reactions.append(emoji)


async def test_counting_game_flow():
    bot, guild = make_bot(), Guild()
    channel = Channel(77)
    bot.storage.update_config(GID, cg.COUNT_KEY, channel=77)
    cog = cg.ChainGames(bot)
    n = 0

    async def say(author, text):
        nonlocal n
        n += 1
        msg = Message(guild, channel, author, text, n)
        await cog.on_message(msg)
        return msg
    assert (await say(1, "1")).reactions == ["✅"]
    assert (await say(2, "1+1")).reactions == ["✅"]
    assert (await say(2, "hello there")).reactions == []                           # chat is fine
    bad = await say(2, "3")
    assert bad.reactions == ["❌"] and "twice in a row" in channel.said[-1]
    assert cog.state(GID, cg.COUNT_KEY)["next"] == 1 and cog.state(GID, cg.COUNT_KEY)["best"] == 2
    await say(1, "1")
    wrong = await say(2, "5")
    assert wrong.reactions == ["❌"] and "next number was **2**" in channel.said[-1]
    scores = cog.state(GID, cg.COUNT_KEY)["scores"]
    assert scores == {"1": 2, "2": 1}
    assert cg.leaderboard(scores)[0] == (1, 2)


async def test_deleting_your_count_is_called_out():
    bot, guild = make_bot(), Guild()
    channel = Channel(77)
    bot.get_channel = lambda ident: channel
    bot.storage.update_config(GID, cg.COUNT_KEY, channel=77)
    cog = cg.ChainGames(bot)
    await cog.on_message(Message(guild, channel, 1, "1", 50))
    await cog.on_raw_message_delete(NS(guild_id=GID, channel_id=77, message_id=50))
    assert "deleted their number **1**" in channel.said[-1] and "next number is **2**" in channel.said[-1]


async def test_word_chain_flow():
    bot, guild = make_bot(), Guild()
    channel = Channel(88)
    bot.storage.update_config(GID, cg.WORD_KEY, channel=88)
    cog = cg.ChainGames(bot)
    n = 0

    async def say(author, text):
        nonlocal n
        n += 1
        msg = Message(guild, channel, author, text, n)
        await cog.on_message(msg)
        return msg
    assert (await say(1, "apple")).reactions == ["✅"]
    assert (await say(2, "Egg")).reactions == ["✅"]
    fake = await say(1, "gzzzzq")
    assert fake.reactions == ["❓"] and cog.state(GID, cg.WORD_KEY)["length"] == 2  # a typo doesn't end it
    assert (await say(1, "goat")).reactions == ["✅"]
    broke = await say(2, "egg")
    assert broke.reactions == ["❌"] and "start with **T**" in channel.said[-1]
    assert cog.state(GID, cg.WORD_KEY)["length"] == 0 and cog.state(GID, cg.WORD_KEY)["best"] == 3
    assert (await say(1, "zebra")).reactions == ["✅"]                              # any word starts again
