"""Autoresponders, reaction triggers, auto-react."""

import tempfile
import types

import discord
import pytest

from syke import autoresponse
from syke.autoresponse import AutoResponse, matches, pop_flags, split_trigger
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
        {"trigger": "server ip", "response": "play.x.net", "match": "exact", "reply": True, "delete": False}]
    await cog.ar_remove.callback(cog, ctx, trigger="server ip")
    assert st.get_config(1, autoresponse.AR_KEY)["items"] == []
    await cog.rt_add.callback(cog, ctx, text="dead 💀 notanemoji")
    assert "Can't use that emoji" in replies[-1].title and not st.get_config(1, autoresponse.RT_KEY)
    await cog.rt_add.callback(cog, ctx, text="dead 💀")
    assert st.get_config(1, autoresponse.RT_KEY)["items"][0]["emojis"] == ["💀"]
