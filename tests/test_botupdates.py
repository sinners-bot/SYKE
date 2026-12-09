"""Bot update announcements to server owners."""

import tempfile
import types

import discord
import pytest

from syke import botupdates
from syke.botupdates import BotUpdates, split_note, update_card
from syke.storage import Storage


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    monkeypatch.setattr(botupdates, "SEND_GAP", 0)


class Chan:
    def __init__(self, cid, ok=True):
        self.id, self.ok, self.sent = cid, ok, []

    def permissions_for(self, who):
        return types.SimpleNamespace(send_messages=self.ok, embed_links=self.ok)

    async def send(self, embed=None, **kw):
        self.sent.append(embed)


def _guild(gid, owner, chan=None):
    return types.SimpleNamespace(id=gid, name=f"Server{gid}", owner_id=owner, me=object(),
                                 get_channel=lambda cid: chan if chan and cid == chan.id else None)


class User:
    def __init__(self, uid, closed=False):
        self.id, self.dms, self.closed = uid, [], closed

    async def send(self, embed=None, **kw):
        if self.closed:
            raise discord.Forbidden(types.SimpleNamespace(status=403, reason="closed"), "Cannot send to this user")
        self.dms.append(embed)


def _setup():
    st = Storage(tempfile.mktemp(suffix=".db"))
    ch = Chan(50)
    gone = Chan(60, ok=False)
    guilds = [_guild(1, 100), _guild(2, 100), _guild(3, 200, ch), _guild(4, 300), _guild(5, 400, gone)]
    users = {100: User(100), 200: User(200), 300: User(300, closed=True), 400: User(400)}
    bot = types.SimpleNamespace(storage=st, guilds=guilds, get_user=users.get, prefix_for=lambda gid: "!")
    st.update_config(3, "updates", mode="channel", channel=50)
    st.update_config(4, "updates", mode="off")
    st.update_config(5, "updates", mode="channel", channel=60)        # SYKE can't post there any more
    return BotUpdates(bot), st, ch, users


def test_split_note():
    assert split_note("Big update | New learn channels") == ("Big update", "New learn channels")
    assert split_note("just text") == ("What's new in SYKE", "just text")


def test_plan_groups_owners_and_respects_choices():
    cog, st, ch, users = _setup()
    plan = cog.plan()
    assert [(g.id, c.id) for g, c in plan["channels"]] == [(3, 50)]
    assert {o: [g.id for g in gs] for o, gs in plan["owners"].items()} == {100: [1, 2], 400: [5]}
    assert [g.id for g in plan["off"]] == [4]


async def test_delivery_one_dm_per_owner():
    cog, st, ch, users = _setup()
    result = await cog.deliver("Big update", "New stuff", cog.plan())
    assert result == {"channels": 1, "dms": 2, "failed": 0}
    dm = users[100].dms[0]
    assert dm.title == "🆕 Big update" and "**Server1**, **Server2**" in dm.fields[0].value
    assert "updates off" in dm.footer.text and ch.sent[0].description == "New stuff"
    assert users[300].dms == []                                      # opted out, never contacted


async def test_closed_dms_are_counted_not_fatal():
    cog, st, ch, users = _setup()
    st.update_config(4, "updates", mode=None)                         # owner 300 has DMs closed
    result = await cog.deliver("x", "y", cog.plan())
    assert result["failed"] == 1 and result["dms"] == 2


async def test_owner_only_and_changelog(monkeypatch):
    cog, st, ch, users = _setup()
    replies = []

    async def reply(*a, **kw):
        replies.append(kw)
    ctx = types.SimpleNamespace(author=types.SimpleNamespace(id=5), guild=None, reply=reply)
    monkeypatch.setattr(botupdates, "is_owner", lambda user: False)
    await cog.bu_send.callback(cog, ctx, text="x | y")
    assert replies == [] and st.bot_updates() == []                  # strangers get silence
    st.add_bot_update(1.0, "Learn pack", "Facts, trivia…", 1)
    await cog.changelog.callback(cog, ctx)
    assert replies[-1]["embeds"][0].title == "🆕 Learn pack"
    assert update_card("t", "b").footer.text.startswith("SYKE update")
