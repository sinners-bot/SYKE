"""Autoresponders, reaction triggers, auto-react."""

import tempfile
import types

import discord
import pytest

from syke import autoresponse
from syke.autoresponse import AutoResponse, matches, pop_channels, pop_flags, react_rules, split_trigger
from syke.storage import Storage


@pytest.mark.parametrize("content,trigger,mode,hit", [
    ("hi there", "hi", "word", True), ("this is it", "hi", "word", False), ("HI!", "hi", "word", True),
    ("what's the ip?", "ip", "word", True), ("ip", "ip", "exact", True), ("the ip", "ip", "exact", False),
    ("this", "hi", "contains", True), ("ip please", "ip", "start", True), ("my ip", "ip", "start", False),
    ("good morning all", "good morning", "word", True),
])
def test_matching(content, trigger, mode, hit):
    assert matches(content, trigger, mode) is hit


def test_parsing():
    assert split_trigger('"server ip" play.x.net') == ("server ip", "play.x.net")
    assert split_trigger("hello, Hi there!") == ("hello", "Hi there!")
    assert split_trigger("ip play.x.net") == ("ip", "play.x.net")
    assert pop_flags("Hi there --exact --reply") == ("Hi there", {"exact", "reply"})


class Chan:
    def __init__(self):
        self.id, self.mention, self.name, self.sent = 10, "<#10>", "general", []
        self.manage = True

    def permissions_for(self, who):
        return types.SimpleNamespace(manage_messages=self.manage, add_reactions=True, read_message_history=True)

    async def send(self, content=None, embed=None, view=None, allowed_mentions=None):
        self.sent.append((content, embed, allowed_mentions))


def _setup(command=False):
    st = Storage(tempfile.mktemp(suffix=".db"))

    async def get_context(message):
        return types.SimpleNamespace(valid=command)
    cog = AutoResponse(types.SimpleNamespace(storage=st, prefix_for=lambda gid: "!", get_context=get_context))
    chan = Chan()
    guild = types.SimpleNamespace(id=1, name="Test", member_count=10, icon=None, me=object(),
                                  premium_subscription_count=0, premium_tier=0)
    return cog, st, chan, guild


def _msg(guild, chan, content, bot=False, mid=1):
    m = types.SimpleNamespace(id=mid, guild=guild, channel=chan, content=content, webhook_id=None, reactions=[],
                              deleted=False, replied=[],
                              author=types.SimpleNamespace(id=7, bot=bot, name="ada", display_name="Ada",
                                                           mention="<@7>", display_avatar=None,
                                                           created_at=None, joined_at=None))

    async def add_reaction(e):
        m.reactions.append(e)

    async def delete():
        m.deleted = True

    async def reply(content=None, embed=None, view=None, allowed_mentions=None):
        m.replied.append(content)
    m.add_reaction, m.delete, m.reply = add_reaction, delete, reply
    return m


async def test_autoresponder_replies_with_variables_and_no_mass_pings():
    cog, st, chan, g = _setup()
    st.update_config(1, autoresponse.AR_KEY, items=[{"trigger": "ip", "response": "{user.mention} join play.x.net",
                                                     "match": "word"}])
    await cog.on_message(_msg(g, chan, "what's the ip"))
    content, _, mentions = chan.sent[-1]
    assert content == "<@7> join play.x.net" and mentions.everyone is False and mentions.roles is False
    await cog.on_message(_msg(g, chan, "ip?"))                  # cooldown: no second reply right away
    assert len(chan.sent) == 1
    await cog.on_message(_msg(g, chan, "this shipping", mid=3))  # not a whole word
    assert len(chan.sent) == 1


async def test_reply_delete_and_embed_script():
    cog, st, chan, g = _setup()
    st.update_config(1, autoresponse.AR_KEY, items=[{"trigger": "rules", "response": "{embed}$v{title: Rules of {guild.name}}",
                                                     "match": "exact", "reply": True, "delete": True}])
    m = _msg(g, chan, "rules")
    await cog.on_message(m)
    assert m.replied == [None] and m.deleted


async def test_commands_win_and_bots_are_ignored():
    cog, st, chan, g = _setup(command=True)
    st.update_config(1, autoresponse.AR_KEY, items=[{"trigger": "!ip", "response": "x", "match": "exact"}])
    await cog.on_message(_msg(g, chan, "!ip"))
    assert chan.sent == []
    cog2, st2, chan2, g2 = _setup()
    st2.update_config(1, autoresponse.AR_KEY, items=[{"trigger": "ip", "response": "x"}])
    await cog2.on_message(_msg(g2, chan2, "ip", bot=True))
    assert chan2.sent == []


async def test_reaction_triggers_and_autoreact_channels():
    cog, st, chan, g = _setup()
    st.update_config(1, autoresponse.RT_KEY, items=[{"trigger": "dead", "emojis": ["💀"], "match": "word"}],
                     channels={"10": ["👍", "👎"]})
    m = _msg(g, chan, "im dead lol")
    await cog.on_message(m)
    assert m.reactions == ["👍", "👎", "💀"]
    botpost = _msg(g, chan, "New suggestion: more emojis", bot=True)
    await cog.on_message(botpost)
    assert botpost.reactions == ["👍", "👎"]                  # auto-react covers bot posts, triggers don't


async def test_add_commands():
    cog, st, chan, g = _setup()
    replies = []

    async def reply(*a, **kw):
        replies.append(kw.get("embed"))
    reacted = []

    async def add_reaction(e):
        if e == "notanemoji":
            raise discord.HTTPException(types.SimpleNamespace(status=400, reason="bad"), "Unknown Emoji")
        reacted.append(e)
    ctx = types.SimpleNamespace(guild=g, reply=reply, message=types.SimpleNamespace(add_reaction=add_reaction))
    await cog.ar_add.callback(cog, ctx, text='"server ip" play.x.net --exact --reply')
    assert st.get_config(1, autoresponse.AR_KEY)["items"] == [
        {"trigger": "server ip", "response": "play.x.net", "match": "exact", "reply": True, "delete": False,
         "channels": []}]
    await cog.ar_remove.callback(cog, ctx, trigger="server ip")
    assert st.get_config(1, autoresponse.AR_KEY)["items"] == []
    await cog.rt_add.callback(cog, ctx, text="dead 💀 notanemoji")
    assert "Can't use that emoji" in replies[-1].title and not st.get_config(1, autoresponse.RT_KEY)
    await cog.rt_add.callback(cog, ctx, text="dead 💀")
    assert st.get_config(1, autoresponse.RT_KEY)["items"][0]["emojis"] == ["💀"]


def test_channel_options_in_commands():
    text, ids = pop_channels('"ip" play.x.net --in <#111111111111111111> <#222222222222222222> --reply')
    assert text == '"ip" play.x.net --reply' and ids == ["111111111111111111", "222222222222222222"]
    assert pop_channels("see <#111111111111111111> for rules") == ("see <#111111111111111111> for rules", [])
    # older servers' one-list-per-channel auto-react turns into rules
    assert react_rules({"channels": {"10": ["👍"]}}) == [{"emojis": ["👍"], "channels": ["10"], "only": "all"}]


async def test_many_auto_react_rules_and_channel_limits():
    cog, st, chan, g = _setup()
    other = Chan()
    other.id = 20
    thread = Chan()
    thread.id, thread.parent_id = 30, 20
    st.update_config(1, autoresponse.RT_KEY, rules=[
        {"emojis": ["🔥"], "channels": ["10", "20"], "only": "all"},
        {"emojis": ["😂"], "channels": ["20"], "only": "all"},
        {"emojis": ["🎨"], "channels": ["10"], "only": "media"}],
        items=[{"trigger": "dead", "emojis": ["💀"], "match": "word", "channels": ["20"]}])
    st.update_config(1, autoresponse.AR_KEY, items=[{"trigger": "ip", "response": "play.x.net", "channels": ["20"]}])
    m = _msg(g, chan, "im dead")
    m.attachments, m.stickers, m.embeds = [], [], []
    await cog.on_message(m)
    assert m.reactions == ["🔥"] and chan.sent == []            # no picture, and the trigger and reply live in #20
    pic = _msg(g, chan, "look", mid=2)
    pic.attachments, pic.stickers, pic.embeds = [object()], [], []
    await cog.on_message(pic)
    assert pic.reactions == ["🔥", "🎨"]
    m2 = _msg(g, other, "im dead, what's the ip", mid=3)
    m2.attachments, m2.stickers, m2.embeds = [], [], []
    await cog.on_message(m2)
    assert m2.reactions == ["🔥", "😂", "💀"] and other.sent[-1][0] == "play.x.net"
    m3 = _msg(g, thread, "hello", mid=4)                          # a thread counts as its channel
    m3.attachments, m3.stickers, m3.embeds = [], [], []
    await cog.on_message(m3)
    assert m3.reactions == ["🔥", "😂"]


async def test_autoreact_command_makes_rules_for_several_channels():
    cog, st, chan, g = _setup()
    other = Chan()
    other.id, other.mention = 20, "<#20>"
    g.me = object()
    replies, reacted = [], []

    async def reply(*a, **kw):
        replies.append(kw.get("embed"))

    async def add_reaction(e):
        reacted.append(e)
    ctx = types.SimpleNamespace(guild=g, reply=reply, message=types.SimpleNamespace(add_reaction=add_reaction))
    from discord.ext import commands

    async def convert(self, ctx, token):
        found = {"#general": chan, "#art": other}.get(token)
        if found is None:
            raise commands.BadArgument("no")
        return found
    orig = commands.GuildChannelConverter.convert
    commands.GuildChannelConverter.convert = convert
    try:
        await cog.autoreact.callback(cog, ctx, text="#general #art 🔥 😂 --media")
    finally:
        commands.GuildChannelConverter.convert = orig
    rules = st.get_config(1, autoresponse.RT_KEY)["rules"]
    assert rules == [{"emojis": ["🔥", "😂"], "channels": ["10", "20"], "only": "media"}]
    await cog.autoreact_off.callback(cog, ctx, chan)
    assert st.get_config(1, autoresponse.RT_KEY)["rules"][0]["channels"] == ["20"]
    await cog.autoreact_remove.callback(cog, ctx, 1)
    assert st.get_config(1, autoresponse.RT_KEY)["rules"] == []


async def test_manager_lists_everything_and_builds_its_forms():
    from syke.autoresponse import Manager, ReplyForm, RuleForm, TriggerForm
    cog, st, chan, g = _setup()
    g.get_channel = lambda cid: chan if cid == 10 else None
    st.update_config(1, autoresponse.RT_KEY, rules=[{"emojis": ["🔥"], "channels": ["10"], "only": "all"}],
                     items=[{"trigger": "dead", "emojis": ["💀"], "match": "word", "channels": []}])
    st.update_config(1, autoresponse.AR_KEY, items=[{"trigger": "ip", "response": "play.x.net", "channels": ["10"]}])
    view = Manager(cog, g, 7).render()
    assert [v for v, _, _ in view.entries()] == ["rule:0", "trigger:0", "reply:0"]
    assert "#general" in view.entries()[0][2] and "Auto-react" in view.card.description
    for form, index in ((RuleForm, 0), (TriggerForm, 0), (ReplyForm, 0), (RuleForm, None)):
        built = form(view, index)
        assert len(built.children) >= 3
    cog.remove(1, "trigger", 0)
    assert st.get_config(1, autoresponse.RT_KEY)["items"] == []


def test_emojis_however_they_are_typed():
    from syke.autoresponse import split_emojis
    class Emoji:
        id, name = 123456789012345678, "pog"

        def __str__(self):
            return "<:pog:123456789012345678>"
    guild = types.SimpleNamespace(emojis=[Emoji()])
    assert split_emojis("🔥😂👍", guild) == (["🔥", "😂", "👍"], [])
    assert split_emojis("🔥, 😂  👍", guild) == (["🔥", "😂", "👍"], [])
    assert split_emojis(":fire: :pog: <:pog:123456789012345678>❤️", guild) == (
        ["🔥", "<:pog:123456789012345678>", "❤️"], [])
    assert split_emojis("👨‍👩‍👧 🏳️‍🌈", guild)[0] == ["👨‍👩‍👧", "🏳️‍🌈"]            # joined emojis stay whole
    assert split_emojis("🔥 hello", guild)[1] == ["hello"]


async def test_adding_to_the_same_channels_adds_to_their_emojis():
    cog, st, chan, g = _setup()
    g.me = object()
    replies = []

    async def reply(*a, **kw):
        replies.append(kw.get("embed"))

    async def add_reaction(e):
        pass
    ctx = types.SimpleNamespace(guild=g, reply=reply, message=types.SimpleNamespace(add_reaction=add_reaction))
    from discord.ext import commands

    async def convert(self, ctx, token):
        if token == "#general":
            return chan
        raise commands.BadArgument("no")
    orig = commands.GuildChannelConverter.convert
    commands.GuildChannelConverter.convert = convert
    try:
        await cog.autoreact.callback(cog, ctx, text="#general 👍👎")
        await cog.autoreact.callback(cog, ctx, text="#general 🔥 :heart:")
    finally:
        commands.GuildChannelConverter.convert = orig
    rules = st.get_config(1, autoresponse.RT_KEY)["rules"]
    assert rules == [{"emojis": ["👍", "👎", "🔥", "❤️"], "channels": ["10"], "only": "all"}]
    m = _msg(g, chan, "hi")
    m.attachments, m.stickers, m.embeds = [], [], []
    await cog.on_message(m)
    assert m.reactions == ["👍", "👎", "🔥", "❤️"]
