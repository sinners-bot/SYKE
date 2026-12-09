"""Bump reminder and counter channels."""

import tempfile
import time
import types

import discord

from syke.servertools import DISBOARD_ID, ServerTools, count_for, counter_name, is_bump_done
from syke.storage import Storage


class Chan:
    def __init__(self, cid=10, name="general"):
        self.id, self.name, self.mention, self.sent, self.edits = cid, name, f"<#{cid}>", [], []

    async def send(self, content=None, embed=None, allowed_mentions=None):
        self.sent.append((content, embed, allowed_mentions))

    async def edit(self, name=None, reason=None):
        self.edits.append(name)
        self.name = name


class Guild:
    def __init__(self, channels, members=()):
        self.id, self.member_count, self.premium_subscription_count = 1, 1234, 7
        self._channels = {c.id: c for c in channels}
        self.members, self.chunked = list(members), True
        self.roles = [object()] * 6
        self.role = types.SimpleNamespace(id=77, mention="<@&77>")

    channels = property(lambda self: list(self._channels.values()))

    def get_channel(self, cid):
        return self._channels.get(cid)

    def get_role(self, rid):
        return self.role if rid == 77 else None


def _cog(guild):
    st = Storage(tempfile.mktemp(suffix=".db"))
    return ServerTools(types.SimpleNamespace(storage=st, guilds=[guild], prefix_for=lambda gid: "!")), st


def _disboard(guild, chan, bumper_id=7, text="Bump done! :thumbsup:"):
    return types.SimpleNamespace(
        guild=guild, channel=chan, content="", author=types.SimpleNamespace(id=DISBOARD_ID),
        embeds=[types.SimpleNamespace(title="DISBOARD: The Public Server List", description=text)],
        interaction_metadata=types.SimpleNamespace(user=types.SimpleNamespace(id=bumper_id, mention=f"<@{bumper_id}>")))


def test_bump_detection():
    g, ch = Guild([]), Chan()
    assert is_bump_done(_disboard(g, ch))
    assert not is_bump_done(_disboard(g, ch, text="Please wait another 1 hour until the server can be bumped"))
    fake = _disboard(g, ch)
    fake.author = types.SimpleNamespace(id=123)                  # someone pretending to be DISBOARD
    assert not is_bump_done(fake)


async def test_bump_flow():
    ch = Chan()
    g = Guild([ch])
    cog, st = _cog(g)
    await cog.on_message(_disboard(g, ch))
    assert ch.sent == []                                          # off by default
    st.update_config(1, "bump", enabled=True, role=77)
    await cog.on_message(_disboard(g, ch))
    assert "Thanks <@7>" in ch.sent[-1][1].description and ch.sent[-1][2].roles is False
    cfg = st.get_config(1, "bump")
    assert cfg["counts"] == {"7": 1} and cfg["next_at"] > time.time() + 7000
    assert await cog.remind_due(time.time()) == 0                 # not two hours yet
    assert await cog.remind_due(cfg["next_at"] + 1) == 1
    content, card, mentions = ch.sent[-1]
    assert content == "<@&77>" and card.title == "⏰ Time to bump!" and mentions.everyone is False
    assert await cog.remind_due(cfg["next_at"] + 100) == 0        # reminded once only


def test_counts_and_names():
    members = [types.SimpleNamespace(bot=False)] * 3 + [types.SimpleNamespace(bot=True)] * 2
    g = Guild([Chan(1), Chan(2)], members)
    assert count_for(g, "members") == 1234 and count_for(g, "humans") == 3 and count_for(g, "bots") == 2
    assert count_for(g, "boosts") == 7 and count_for(g, "channels") == 2 and count_for(g, "roles") == 5
    assert counter_name("👥 Members: {count}", 1234) == "👥 Members: 1,234"


async def test_counters_refresh_only_when_changed_and_forget_deleted_channels():
    counter = Chan(20, "👥 Members: 1,000")
    g = Guild([counter])
    cog, st = _cog(g)
    st.update_config(1, "counters", items=[{"channel": 20, "kind": "members", "template": "👥 Members: {count}"},
                                           {"channel": 99, "kind": "bots", "template": "🤖 Bots: {count}"}])
    assert await cog.refresh(g) == 1 and counter.name == "👥 Members: 1,234"
    assert await cog.refresh(g) == 0                              # unchanged: no rename spent
    assert [i["channel"] for i in st.get_config(1, "counters")["items"]] == [20]
