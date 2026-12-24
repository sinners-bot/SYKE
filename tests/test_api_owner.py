"""The dashboard's owner panel API: owners only, and the same things the old owner site shows."""

import time
import types

import pytest
from aiohttp.test_utils import TestClient, TestServer

from syke import api as public_api, web_auth as auth
from syke.api_owner import message_json
from test_web import _fake_message, dash as web_dash  # noqa: F401  (the fixture)

NS = types.SimpleNamespace
OWNER = 42


@pytest.fixture()
def dash(web_dash):
    """The owner site's test fixture, tidied up afterwards: it swaps the bot class's guild list for its own."""
    yield web_dash
    from syke.bot import Syke
    if "guilds" in Syke.__dict__:
        del Syke.guilds


class client:
    def __init__(self, dash, uid=OWNER):
        self.web, self.bot, self.guild = dash
        self.uid = uid

    async def __aenter__(self):
        self.bot.settings = types.SimpleNamespace(**{**vars(self.bot.settings),
                                                     "dashboard_url": "https://syke-dash.vercel.app"})
        self.bot.web = self.web
        self.api = public_api.PublicAPI(self.bot)
        if not getattr(self.web, "_owner_routes", False):
            self.api.add_routes(self.web.app)
            self.web._owner_routes = True
        self.cl = TestClient(TestServer(self.web.app))
        await self.cl.start_server()
        cookie = auth.sign(self.api.secret, {"u": self.uid, "n": "Owner", "a": None, "t": int(time.time())})
        self.cl.session.cookie_jar.update_cookies({public_api.SESSION_COOKIE: cookie})
        return self

    async def __aexit__(self, *exc):
        await self.cl.close()

    async def get(self, path):
        resp = await self.cl.get("/api/v1/owner" + path)
        return resp.status, await resp.json()

    async def post(self, path, payload=None):
        resp = await self.cl.post("/api/v1/owner" + path, json=payload or {},
                                  headers={"X-Syke-Request": "1", "Origin": "https://syke-dash.vercel.app"})
        return resp.status, await resp.json()


async def test_strangers_are_turned_away(dash):
    async with client(dash, uid=7) as c:
        status, data = await c.get("")
        assert status == 403 and "owner" in data["error"]


async def test_only_owners_get_in(dash):
    async with client(dash) as c:
        status, data = await c.get("")
        assert status == 200 and data["count"] == 1 and data["servers"][0]["name"] == "Test Server"
        resp = await c.cl.post("/api/v1/owner/servers/42/leave")             # no header: refused
        assert resp.status == 400


async def test_server_page_layout_and_settings(dash):
    async with client(dash) as c:
        status, data = await c.get("/servers/42")
        assert status == 200, data
        assert [ch["name"] for ch in data["channels"]] == ["general", "locked"]
        assert data["channels"][1]["readable"] is False and "activity" in data
        status, data = await c.get("/servers/42/layout")
        assert status == 200 and data["groups"][0]["channels"][0]["name"] == "general"
        status, data = await c.post("/servers/42/settings", {"track": "10"})
        assert status == 200 and 10 in c.bot.storage.tracked(42)
        status, data = await c.post("/servers/42/settings", {"prefix": "?", "timezone": "Europe/Vienna"})
        assert status == 200 and c.bot.display_prefix(42) == "?" and c.bot.storage.timezone(42) == "Europe/Vienna"
        status, data = await c.post("/servers/42/settings", {"timezone": "Mars/Base"})
        assert status == 422


async def test_moderation_and_leave(dash):
    async with client(dash) as c:
        status, data = await c.post("/servers/42/moderate", {"user": "7", "action": "kick", "reason": "bye"})
        assert status == 200 and c.guild.members[7].kicked
        status, data = await c.post("/servers/42/moderate", {"user": "7", "action": "warn", "reason": "spam"})
        assert status == 200 and c.bot.storage.cases(42, 7, "warn")
        status, data = await c.post("/servers/42/moderate", {"user": "nope", "action": "kick"})
        assert status == 422
        status, data = await c.post("/servers/42/leave")
        assert status == 200 and c.guild.left


async def test_messages_events_and_say(dash):
    async with client(dash) as c:
        general = c.guild.text_channels[0]
        general._history = [_fake_message(100 + i, 7, "user7", f"hi {i}", 1_700_000_000 + i) for i in range(3)]
        status, data = await c.get("/servers/42/channels/10/messages")
        assert status == 200, data
        assert [m["content"] for m in data["messages"]] == ["hi 0", "hi 1", "hi 2"]
        assert data["channel"]["canSend"] is True
        seq = data["seq"]
        new = _fake_message(200, 7, "user7", "fresh", time.time())
        new.channel = general
        c.web.live.log("msg", 42, 10, message_id=200, user_id=7, message=new)
        c.web.live.log("del", 42, 10, message_id=101)
        c.web.live.log("msg", 42, 11, message_id=300, user_id=7, message=new)   # another channel: not ours
        status, data = await c.get(f"/servers/42/channels/10/events?since={seq}")
        assert [e["t"] for e in data["events"]] == ["new", "del"] and data["events"][0]["message"]["content"] == "fresh"
        status, data = await c.get(f"/servers/42/channels/10/events?since={data['seq']}")
        assert data["events"] == []
        status, data = await c.post("/servers/42/channels/10/say", {"content": "hello", "reply_to": "101"})
        assert status == 200 and general.sent[-1] == "hello"
        assert general.sent_kwargs[-1]["reference"].message_id == 101
        status, data = await c.get("/servers/42/channels/11/messages")           # SYKE can't read it
        assert status == 200 and data["channel"]["readable"] is False


async def test_live_feed_and_pages(dash):
    async with client(dash) as c:
        c.web.live.log("join", 42, None, user_id=7, name="user7", avatar=None, age=2)
        c.web.live.log("voice", 42, 55, user_id=7, name="user7", avatar=None, what="joined", place="Lounge")
        status, data = await c.get("/live")
        assert status == 200 and [e["kind"] for e in data["events"]][-2:] == ["join", "voice"]
        status, data = await c.get(f"/live?guild=42&since={data['seq']}")
        assert data["events"] == [] and data["channels"][0]["name"] == "general"
        for path in ("/servers/42/emojis", "/servers/42/alts", "/servers/42/economy", "/servers/42/announce",
                     "/servers/42/members/7", "/dms"):
            status, data = await c.get(path)
            assert status == 200, (path, data)
        status, data = await c.get("/servers/42/members/7")
        assert data["name"] == "user7" and data["inServer"] is True
        status, data = await c.post("/servers/42/announce", {"channel": "10", "title": "New", "body": "Things"})
        assert status == 200 and c.guild.text_channels[0].sent_kwargs[-1]["embed"].title == "New"


def test_message_json_carries_replies_reactions_and_embeds():
    import discord
    m = _fake_message(5, 7, "user7", "look <@9>", 1_700_000_000)
    m.mentions = [NS(id=9, display_name="Nine")]
    target = _fake_message(4, 9, "Nine", "first", 1_699_999_999)
    m.reference = NS(type=NS(name="default"), message_id=4, resolved=target)
    m.reactions = [NS(emoji="🔥", count=3, me=False)]
    m.embeds = [discord.Embed(title="Card", description="text", colour=0x8B5CF6)]
    data = message_json(m)
    assert data["reply"]["author"]["name"] == "Nine" and data["reply"]["text"] == "first"
    assert data["mentions"]["users"] == {"9": "Nine"} and data["reactions"][0]["count"] == 3
    assert data["embeds"][0]["title"] == "Card" and data["embeds"][0]["colour"] == "#8b5cf6"
