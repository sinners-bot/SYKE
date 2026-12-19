"""The blacklist: SYKE ignores the person completely; only moderation still sees them."""

import asyncio
import types
from dataclasses import replace

import discord
import pytest
from discord.ext import commands

from syke import blacklist as bl
from syke.bot import BLACKLIST_SEED, Syke
from syke.config import load_settings

NS = types.SimpleNamespace
BAD = 1413573321798455386
OWNER = 987654321098765432
OK = 123456789012345678


@pytest.fixture
def bot(tmp_path):
    settings = replace(load_settings(), db_path=str(tmp_path / "bl.db"), ai_provider="none", web_enabled=False,
                       owner_ids=frozenset({OWNER}))
    yield Syke(settings)
    bl._BLOCKED.clear()
    bl._SERVERS.clear()


def test_the_requested_user_is_blacklisted_from_the_start_and_removal_sticks(bot):
    assert BAD in BLACKLIST_SEED and bl.is_blocked(BAD) and bl.is_blocked(NS(id=BAD))
    assert not bl.is_blocked(OK) and not bl.is_blocked(None)
    bl._BLOCKED.discard(BAD)
    bl._save(bot.storage)
    bl.load(bot.storage, seed=BLACKLIST_SEED)           # a restart doesn't put them back once lifted
    assert not bl.is_blocked(BAD)


def test_owners_can_never_be_blocked(bot):
    bl._BLOCKED.add(OWNER)
    assert not bl.is_blocked(OWNER) and OWNER not in bl.blocked_ids()


async def test_their_events_reach_only_moderation(bot):
    await bot._async_setup_hook()                        # gives the bot its event loop, as login does
    heard = []

    class Fun(commands.Cog, name="Social"):
        @commands.Cog.listener()
        async def on_message(self, message):
            heard.append(("social", message.author.id))

    class Mod(commands.Cog, name="Automod"):
        @commands.Cog.listener()
        async def on_message(self, message):
            heard.append(("automod", message.author.id))

        @commands.Cog.listener()
        async def on_raw_reaction_add(self, payload):
            heard.append(("automod-react", payload.user_id))

    await bot.add_cog(Fun())
    await bot.add_cog(Mod())
    called = []

    async def on_message(message):
        called.append(message.author.id)
    bot.on_message = on_message                          # SYKE's own handler: commands, replies, yaps
    bot.dispatch("message", NS(author=NS(id=BAD)))
    bot.dispatch("message", NS(author=NS(id=OK)))
    bot.dispatch("raw_reaction_add", NS(user_id=BAD))
    await asyncio.sleep(0.05)
    assert ("automod", BAD) in heard and ("social", BAD) not in heard and ("automod-react", BAD) in heard
    assert ("social", OK) in heard and ("automod", OK) in heard
    assert called == [OK]


def test_their_interactions_are_dropped_before_anything_runs(bot):
    parsers = bot._connection.parsers
    seen = []
    original = parsers["INTERACTION_CREATE"]
    try:
        parsers["INTERACTION_CREATE"] = lambda data: seen.append(data)
        bl.guard_interactions(bot)
        parsers["INTERACTION_CREATE"]({"type": 2, "member": {"user": {"id": str(BAD)}}})
        parsers["INTERACTION_CREATE"]({"type": 3, "user": {"id": str(BAD)}})           # a button in DMs
        parsers["INTERACTION_CREATE"]({"type": 2, "member": {"user": {"id": str(OK)}}})
        assert [bl.interaction_user(d) for d in seen] == [OK]
    finally:
        parsers["INTERACTION_CREATE"] = original
    assert getattr(original, "_blacklist_guard", False)                               # wired at startup


def test_left_out_of_what_syke_reads_and_off_limits_to_commands(bot):
    assert Syke.turn_text(NS(author=NS(id=BAD), content="yo syke", attachments=[], stickers=[], embeds=[])) == ""
    assert BAD in bot.storage.optouts(42)        # yaps, wrapped, profiles, roasts skip people who opted out


async def test_only_owners_can_manage_it(bot):
    cog = bl.Blacklist(bot)
    replies = []

    async def reply(text=None, **kw):
        replies.append(text or kw.get("embed").description)
    owner = NS(author=NS(id=OWNER), reply=reply)
    assert await cog.cog_check(owner) and not await cog.cog_check(NS(author=NS(id=OK)))
    bot.get_user = lambda uid: NS(name=f"user{uid}")
    await cog.add.callback(cog, owner, who=f"<@{OK}>")
    assert bl.is_blocked(OK) and "blacklisted" in replies[-1]
    await cog.add.callback(cog, owner, who=str(OWNER))
    assert "can't be blacklisted" in replies[-1] and not bl.is_blocked(OWNER)
    await cog.remove.callback(cog, owner, who=str(OK))
    assert not bl.is_blocked(OK) and bot.storage.get_config(0, "blacklist")["ids"] == [BAD]


async def test_the_owner_dashboard_still_sees_everything_they_say(bot):
    from syke.web_live import LiveHub
    await bot._async_setup_hook()
    assert LiveHub.sees_blacklisted
    heard = []

    class Watcher:                       # like the dashboard's live feed
        sees_blacklisted = True

        async def on_message(self, message):
            heard.append(message.author.id)
    bot.add_listener(Watcher().on_message, "on_message")
    noted = []
    bot.note_dm = lambda message: noted.append(message.author.id)
    bot.dispatch("message", NS(author=NS(id=BAD), guild=NS(id=1)))
    bot.dispatch("message", NS(author=NS(id=BAD), guild=None))          # a DM to SYKE
    await asyncio.sleep(0.05)
    assert heard == [BAD, BAD] and noted == [BAD]                        # seen by the owner, never answered


def test_blacklisted_messages_are_searchable_but_not_read_by_syke(bot):
    st = bot.storage
    st.track(1, 10)
    st.add_corpus(1, [(100, 10, 7, "pizza party tonight", 1_700_000_000.0, "Ada", 0, 0, 0)])
    st.add_blacklisted_message(1, 200, 10, BAD, "BadGuy", "pizza is overrated", 1_700_000_100.0)
    # The dashboard search sees both.
    got = {r[0] for r in st.search_guild(1, ["pizza"], channel_ids=[10])}
    assert got == {100, 200}
    assert {r[0] for r in st.search_channel(1, 10, "pizza")} == {100, 200}
    # SYKE's own corpus (yaps, Wrapped, profiles) never includes the blacklisted author.
    assert BAD not in {aid for aid, _ in st.corpus(1)}
    assert "overrated" not in " ".join(c for _, c in st.corpus(1))


async def test_dispatch_stores_blacklisted_guild_messages_for_search(bot):
    await bot._async_setup_hook()
    bot.storage.track(55, 10)
    stored = []
    bot.storage.add_blacklisted_message = lambda *a: stored.append(a)
    ch = NS(id=10)
    bot.dispatch("message", NS(author=NS(id=BAD, display_name="BadGuy", name="bad"), guild=NS(id=55),
                               channel=ch, id=777, content="find me later",
                               created_at=NS(timestamp=lambda: 1.0)))
    bot.dispatch("message", NS(author=NS(id=BAD, display_name="BadGuy", name="bad"), guild=NS(id=55),
                               channel=NS(id=11), id=778, content="untracked channel",
                               created_at=NS(timestamp=lambda: 2.0)))   # not a tracked channel: skipped
    await asyncio.sleep(0.02)
    assert len(stored) == 1 and stored[0][1] == 777 and stored[0][5] == "find me later"


# ── servers ─────────────────────────────────────────────────────────────────
class Chan:
    def __init__(self, ok=True):
        self.ok, self.sent, self.name = ok, [], "general"

    def permissions_for(self, me):
        return NS(view_channel=self.ok, send_messages=self.ok)

    async def send(self, **kw):
        self.sent.append(kw)


class Server:
    def __init__(self, gid=1555000000000000555, channel=None):
        self.id, self.name, self.me, self.left = gid, "Spam Palace", NS(id=999), False
        self.system_channel, self.text_channels = channel, [channel] if channel else []
        self.owner = NS(dms=[], send=None)

        async def dm(**kw):
            self.owner.dms.append(kw)
        self.owner.send = dm

    async def leave(self):
        self.left = True

    def audit_logs(self, **kw):
        raise discord.Forbidden(NS(status=403, reason="no"), "no audit log")


def _words(view):
    return "\n".join(i.content for i in view.walk_children() if isinstance(i, discord.ui.TextDisplay))


async def test_blacklisted_server_is_told_and_left_when_it_adds_syke(bot):
    cog = bl.Blacklist(bot)
    replies = []

    async def reply(text=None, **kw):
        replies.append(text)
    owner = NS(author=NS(id=OWNER), guild=None, reply=reply)
    bot.get_guild = lambda gid: None
    await cog.server.callback(cog, owner, "1555000000000000555", reason="raid server")
    assert bl.is_server_blocked(1555000000000000555) and "blacklisted" in replies[-1]
    bl.load(bot.storage)                                          # survives a restart
    assert bl.blocked_servers()[1555000000000000555]["reason"] == "raid server"

    channel = Chan()
    guild = Server(1555000000000000555, channel)
    await cog.on_guild_join(guild)                               # someone adds SYKE there
    card = _words(channel.sent[0]["view"])
    assert "This server is blacklisted" in card and "**Spam Palace**" in card and "raid server" in card
    assert guild.left

    quiet = Server(1555000000000000555, Chan(ok=False))                           # nowhere to post: the owner gets a DM
    await cog.on_guild_join(quiet)
    assert quiet.owner.dms and quiet.left
    fine = Server(1777000000000000777, Chan())
    await cog.on_guild_join(fine)
    assert not fine.left and not fine.system_channel.sent         # other servers are untouched


async def test_blacklisting_a_server_syke_is_in_leaves_it_and_lifting_works(bot):
    from syke import intro
    cog = bl.Blacklist(bot)
    replies = []

    async def reply(text=None, **kw):
        replies.append(text)
    owner = NS(author=NS(id=OWNER), guild=None, reply=reply)
    guild = Server(1555000000000000555, Chan())
    bot.get_guild = lambda gid: guild if gid == 1555000000000000555 else None
    await cog.server.callback(cog, owner, "1555000000000000555")
    assert guild.left and "told them and left" in replies[-1]
    hello = intro.Intro(bot)
    assert await hello.greet(Server(1555000000000000555, Chan())) is None         # no welcome card for a blacklisted server
    await cog.server_remove.callback(cog, owner, "1555000000000000555")
    assert not bl.is_server_blocked(1555000000000000555) and "off the blacklist" in replies[-1]
    await cog.servers.callback(cog, NS(author=NS(id=OWNER), reply=lambda **kw: asyncio.sleep(0)))
