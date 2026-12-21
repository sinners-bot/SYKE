"""Anonymous confessions: posting, replies, reports, staff log, limits."""

import types

import discord

from syke import confessions as cf
from tests.test_serverbuild import GID, Guild, make_bot

NS = types.SimpleNamespace


class Thread:
    def __init__(self, ident):
        self.id, self.sent, self.archived = ident, [], False

    async def send(self, **kwargs):
        msg = NS(id=len(self.sent) + 9000, jump_url=f"https://discord.com/x/{len(self.sent)}", kwargs=kwargs)
        self.sent.append(msg)
        return msg

    async def edit(self, archived=False):
        self.archived = archived


async def setup():
    bot, guild = make_bot(), Guild()
    channel = await guild.create_text_channel("confessions")
    logs = await guild.create_text_channel("logs")
    threads = {}

    async def create_thread(self, name, auto_archive_duration=1440, reason=None):
        threads[self.id] = Thread(self.id)
        return threads[self.id]
    from tests.test_serverbuild import Msg
    Msg.create_thread = create_thread
    Msg.jump_url = property(lambda self: f"https://discord.com/c/{self.id}")
    guild.get_thread = lambda ident: threads.get(ident)
    bot.storage.update_config(GID, cf.CONFIG, channel=channel.id, log=logs.id, cooldown=0)
    cog = cf.Confessions(bot)
    return bot, guild, channel, logs, threads, cog


def words(view):
    return "".join(i.content for i in view.walk_children() if isinstance(i, discord.ui.TextDisplay))


async def test_post_is_anonymous_but_logged():
    bot, guild, channel, logs, threads, cog = await setup()
    ada = NS(id=11, mention="<@11>")
    said = await cog.post(guild, ada, "i still sleep with a nightlight @everyone", now=1000)
    assert "Confession #1" in said
    post = channel.sent[-1]
    assert "Confession #1" in words(post.kwargs["view"]) and "<@11>" not in words(post.kwargs["view"])
    assert post.kwargs["allowed_mentions"].everyone is False                      # no pings
    assert post.id in threads                                                      # thread for replies
    log = logs.sent[-1].kwargs["embed"]
    assert "<@11>" in log.description and "Confession #1" in log.title             # staff can see who
    ids = {getattr(getattr(i, "item", i), "custom_id", None) for i in post.kwargs["view"].walk_children()}
    assert {"syke:confess:new", "syke:confess:reply", "syke:confess:report"} <= ids
    assert cf.lookup(bot.storage, GID, 1)[1]["user"] == 11


async def test_replies_go_in_the_thread_and_are_logged():
    bot, guild, channel, logs, threads, cog = await setup()
    await cog.post(guild, NS(id=11, mention="<@11>"), "first", now=1000)
    said = await cog.reply(guild, NS(id=12, mention="<@12>"), 1, "same honestly", now=1001)
    thread = threads[channel.sent[-1].id]
    assert "Replied anonymously" in said and "same honestly" in words(thread.sent[-1].kwargs["view"])
    assert "reply on #1" in logs.sent[-1].kwargs["embed"].title and "<@12>" in logs.sent[-1].kwargs["embed"].description
    assert "gone" in await cog.reply(guild, NS(id=12), 99, "hi", now=1002)


async def test_limits_ban_cooldown_filter_and_invites():
    bot, guild, channel, logs, threads, cog = await setup()
    st = bot.storage
    bot.storage.update_config(GID, cf.CONFIG, cooldown=60, banned=[13])
    st.update_config(GID, "automod", filter_on=True, words=["badword"])
    assert cf.why_not(st, GID, NS(id=13), "hi") == "You can't post confessions here."
    assert "word this server blocks" in cf.why_not(st, GID, NS(id=1), "this has a badword in it")
    assert cf.why_not(st, GID, NS(id=1), "join discord.gg/abc") == "No invite links in confessions."
    await cog.post(guild, NS(id=1, mention="<@1>"), "ok", now=1000)
    assert "Slow down" in await cog.post(guild, NS(id=1, mention="<@1>"), "again", now=1010)
    assert "Confession #2" in await cog.post(guild, NS(id=1, mention="<@1>"), "later", now=1100)
    st.update_config(GID, cf.CONFIG, channel=None)
    assert cf.why_not(st, GID, NS(id=1), "x") == "Confessions are switched off here."


async def test_report_tells_staff_who_wrote_it():
    bot, guild, channel, logs, threads, cog = await setup()
    await cog.post(guild, NS(id=11, mention="<@11>"), "spicy", now=1000)
    found = bot.storage.get_config(GID, cf.CONFIG)["posts"][str(channel.sent[-1].id)]
    said = await cog.report(guild, NS(id=20, mention="<@20>"), channel.sent[-1], found)
    card = logs.sent[-1].kwargs["embed"]
    assert said.startswith("Thanks") and "Reported" in card.title and "<@11>" in card.description


async def test_records_are_capped(monkeypatch):
    bot = make_bot()
    monkeypatch.setattr(cf, "MAX_RECORDS", 3)
    for n in range(5):
        cf.record(bot.storage, GID, 1, "post", 100 + n, n + 1, now=n)
    posts = bot.storage.get_config(GID, cf.CONFIG)["posts"]
    assert sorted(posts) == ["102", "103", "104"]


async def test_picture_upload_only_when_on():
    bot, guild, channel, logs, threads, cog = await setup()

    class Pic:
        content_type, size, filename = "image/png", 1000, "me.PNG"

        async def read(self):
            return b"\x89PNG"
    bot.storage.update_config(GID, cf.CONFIG, images=True)
    await cog.post(guild, NS(id=1, mention="<@1>"), "look", Pic(), now=1000)
    assert channel.sent[-1].kwargs["file"].filename == "confession.png"
    Pic.content_type = "application/zip"
    assert "Only pictures" in await cog.post(guild, NS(id=2, mention="<@2>"), "x", Pic(), now=1000)
    form = cf.ConfessForm(GID, images=True)
    assert any(isinstance(i, discord.ui.Label) for i in form.children)
    assert not any(isinstance(i, discord.ui.Label) for i in cf.ConfessForm(GID, images=False).children)
