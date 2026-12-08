"""Reminders fire later, survive restarts, and fall back to DMs."""

import tempfile
import time
import types

import pytest

from syke.reminders import Reminders, parse_when
from syke.storage import Storage


@pytest.mark.parametrize("text,seconds,rest", [
    ("2h feed the cat", 7200, "feed the cat"),
    ("in 2 hours feed the cat", 7200, "feed the cat"),
    ("me in 5 minutes to stretch", 300, "stretch"),
    ("1h30m call back", 5400, "call back"),
    ("1 hour 30 minutes call back", 5400, "call back"),
    ("tomorrow dentist", 86400, "dentist"),
    ("3mo renew domain", 90 * 86400, "renew domain"),
    ("1y anniversary", 365 * 86400, "anniversary"),
    ("feed the cat", None, "feed the cat"),
    ("2h", 7200, ""),
])
def test_parse_when(text, seconds, rest):
    assert parse_when(text) == (seconds, rest)


class Chan:
    def __init__(self, cid, can_send=True):
        self.id, self.sent = cid, []
        self.guild = types.SimpleNamespace(me=object())
        self._ok = can_send

    def permissions_for(self, who):
        return types.SimpleNamespace(send_messages=self._ok, embed_links=self._ok)

    async def send(self, content=None, embed=None, **kw):
        self.sent.append((content, embed))


class User:
    def __init__(self):
        self.dms = []

    async def send(self, embed=None, **kw):
        self.dms.append(embed)


def _setup():
    st = Storage(tempfile.mktemp(suffix=".db"))
    chans = {10: Chan(10), 11: Chan(11, can_send=False)}
    user = User()
    bot = types.SimpleNamespace(storage=st, prefix_for=lambda gid: "!", get_channel=chans.get,
                                get_user=lambda uid: user, settings=types.SimpleNamespace(default_prefix="!"))
    replies = []

    async def reply(*a, **kw):
        replies.append(kw.get("embed"))
    ctx = types.SimpleNamespace(guild=types.SimpleNamespace(id=1), channel=types.SimpleNamespace(id=10),
                                author=types.SimpleNamespace(id=7), reply=reply,
                                message=types.SimpleNamespace(jump_url="https://discord.com/channels/1/10/5"))
    return Reminders(bot), st, chans, user, ctx, replies


async def test_set_list_and_deliver_in_channel():
    cog, st, chans, user, ctx, replies = _setup()
    await cog.remind.callback(cog, ctx, request="in 2 hours feed the cat")
    (rid, gid, cid, due, text, jump), = st.reminders_of(7)
    assert (gid, cid, text) == (1, 10, "feed the cat") and abs(due - time.time() - 7200) < 5
    assert f"remind cancel {rid}" in replies[-1].description
    assert await cog.deliver_due(time.time()) == 0
    assert await cog.deliver_due(due + 1) == 1
    content, card = chans[10].sent[-1]
    assert content == "<@7>" and card.description == "feed the cat" and st.reminders_of(7) == []


async def test_falls_back_to_dm_and_marks_late():
    cog, st, chans, user, ctx, replies = _setup()
    st.add_reminder(7, 1, 11, 100.0, "can't post there", "", 50.0)      # SYKE can't post in #11
    st.add_reminder(7, 1, 99, 100.0, "channel deleted", "", 50.0)
    assert await cog.deliver_due(100.0 + 3600) == 2
    assert [c.description for c in user.dms] == ["can't post there", "channel deleted"]
    assert "SYKE was offline" in user.dms[0].fields[0].value
    assert st.due_reminders(10**12) == []


async def test_limits_and_cancel():
    cog, st, chans, user, ctx, replies = _setup()
    await cog.remind.callback(cog, ctx, request="5s too soon")
    assert "another time" in replies[-1].title and st.reminders_of(7) == []
    await cog.remind.callback(cog, ctx, request="no time here")
    assert "Reminders" in replies[-1].title
    await cog.remind.callback(cog, ctx, request="1d x")
    rid = st.reminders_of(7)[0][0]
    await cog.rm_cancel.callback(cog, ctx, rid + 999)
    assert "Not found" in replies[-1].title
    await cog.rm_cancel.callback(cog, ctx, rid)
    assert st.reminders_of(7) == []
    for _ in range(25):
        st.add_reminder(7, 1, 10, time.time() + 999, "x", "", 0.0)
    await cog.remind.callback(cog, ctx, request="1h one more")
    assert "Too many" in replies[-1].title
