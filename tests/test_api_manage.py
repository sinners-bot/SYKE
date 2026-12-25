"""Dashboard management pages: colours, role menus, embeds, open tickets."""

import json
import types

import discord
import pytest
from aiohttp import web
from aiohttp.test_utils import make_mocked_request

from syke import api, api_manage
from syke import web_auth as auth
from tests.test_api import Chan, make_api, session
from tests.test_serverbuild import GID

NS = types.SimpleNamespace


def setup():
    a, bot, guild = make_api()
    bot.storage.set_config(0, "dashuser:5", {"guilds": [{"id": str(GID), "name": "Cafe", "permissions": "0"}]})
    general, logs = Chan(201, "general"), Chan(202, "logs")
    guild.channels += [general, logs]
    admin = NS(id=5, guild_permissions=discord.Permissions(manage_guild=True), top_role=NS(position=20), roles=[])
    guild.get_member = lambda uid: admin if uid == 5 else None
    bot.storage.update_config(GID, "logs", messages=202)
    app = web.Application()
    a.add_routes(app)
    routes = {(r.method, r.resource.canonical): r.handler for r in app.router.routes()}
    return a, bot, guild, general, logs, routes


async def call(a, routes, method, path, payload=None, match=None):
    canonical = "/api/v1/servers/{gid}" + path
    handler = routes[(method, canonical)]
    headers = {"Cookie": f"{api.SESSION_COOKIE}=" + session(a)[api.SESSION_COOKIE], "X-Syke-Request": "1",
               "Origin": "https://syke-dash.vercel.app"}
    req = make_mocked_request(method, canonical.replace("{gid}", str(GID)), headers=headers,
                              match_info={"gid": str(GID), **(match or {})})
    if payload is not None:
        async def read():
            return payload
        req.json = read
        type(req).can_read_body = property(lambda self: True)
    response = await handler(req)
    return response.status, json.loads(response.body)


async def test_colours_add_delete_and_post():
    a, bot, guild, general, logs, routes = setup()
    status, data = await call(a, routes, "POST", "/colours", {"colour": "#ff8800", "name": "Tangerine"})
    assert status == 200 and [c["name"] for c in data["palette"]] == ["Tangerine"]
    assert "Added **Tangerine**" in logs.sent[-1]["embed"].description
    status, data = await call(a, routes, "POST", "/colours", {"colour": "#ff0000", "colour2": "#0000ff"})
    assert status == 422 and "Boost Level 2" in data["error"]
    status, data = await call(a, routes, "POST", "/colours", {"colour": "orange"})
    assert status == 422 and data["field"] == "colour"
    role_id = data and (await call(a, routes, "GET", "/colours"))[1]["palette"][0]["id"]
    status, data = await call(a, routes, "DELETE", "/colours/{role}", {}, {"role": role_id})
    assert status == 200 and data["palette"] == []
    status, data = await call(a, routes, "POST", "/colours/defaults", {})
    assert len(data["palette"]) == 24


async def test_role_menu_create_edit_delete():
    a, bot, guild, general, logs, routes = setup()
    from syke.rolemenus import RoleMenus
    bot.cogs["RoleMenus"] = RoleMenus(bot)
    gamer = await guild.create_role("Gamer")
    artist = await guild.create_role("Artist")
    status, data = await call(a, routes, "POST", "/rolemenus", {"channel": "201", "title": "Hobbies",
                                                                 "items": [{"role": str(gamer.id), "emoji": "🎮"}]})
    assert status == 200 and data["menus"][0]["title"] == "Hobbies" and general.sent
    number = str(data["menus"][0]["number"])
    status, data = await call(a, routes, "PATCH", "/rolemenus/{n}", {"items": [
        {"role": str(gamer.id), "emoji": "🎮"}, {"role": str(artist.id), "emoji": "🎨", "label": "Art"}],
        "exclusive": True}, {"n": number})
    menu = data["menus"][0]
    assert status == 200 and len(menu["items"]) == 2 and menu["exclusive"] and menu["items"][1]["label"] == "Art"
    status, data = await call(a, routes, "PATCH", "/rolemenus/{n}", {"items": [{"role": str(gamer.id),
                                                                                "emoji": "notanemoji"}]},
                              {"n": number})
    assert status == 422 and data["field"] == "items"
    guild.emojis = [NS(id=555, name="they_them", animated=False)]
    bot.get_emoji = lambda i: None
    status, data = await call(a, routes, "PATCH", "/rolemenus/{n}", {"items": [{"role": str(gamer.id),
                                                                                "emoji": "<:they_them:555>"}]},
                              {"n": number})
    assert status == 200 and data["menus"][0]["items"][0]["emoji"] == "<:they_them:555>"
    status, data = await call(a, routes, "PATCH", "/rolemenus/{n}", {"items": [{"role": str(gamer.id),
                                                                                "emoji": "<:elsewhere:999>"}]},
                              {"n": number})
    assert status == 422 and "isn't in" in data["error"]
    boss = await guild.create_role("Boss")
    boss.position = 60
    status, data = await call(a, routes, "PATCH", "/rolemenus/{n}", {"items": [{"role": str(boss.id)}]},
                              {"n": number})
    assert status == 422 and "above" in data["error"]
    status, data = await call(a, routes, "DELETE", "/rolemenus/{n}", {}, {"n": number})
    assert status == 200 and data["menus"] == []


def test_embed_builder_limits():
    content, built, view = api_manage.build_embed({"content": "hi @everyone", "embed": {
        "title": "Rules", "description": "Be nice", "colour": "#22c55e", "fields": [{"name": "1", "value": "x"}],
        "image": "https://x.y/a.png"}, "buttons": [{"label": "Site", "url": "https://x.y"}]})
    assert built.title == "Rules" and built.colour.value == 0x22C55E and len(built.fields) == 1
    assert view.children[0].url == "https://x.y"
    for bad, field in (({"embed": {"title": "x" * 300}}, "title"), ({"embed": {"image": "javascript:x"}}, "image"),
                       ({"buttons": [{"label": "x", "url": "ftp://x"}], "content": "x"}, "buttons"), ({}, None)):
        with pytest.raises(api_manage.Problem) as problem:
            api_manage.build_embed(bad)
        assert problem.value.field == field


async def test_embed_send_and_edit_only_own_messages():
    a, bot, guild, general, logs, routes = setup()
    guild.me.id = 999
    status, data = await call(a, routes, "POST", "/embeds/send", {"channel": "201", "content": "Hello @everyone",
                                                                   "embed": {"title": "News"}})
    sent = general.sent[-1]
    assert status == 200 and sent["embed"].title == "News" and sent["allowed_mentions"].everyone is False
    theirs = NS(author=NS(id=7), edit=None)

    async def fetch_message(mid):
        return theirs
    general.fetch_message = fetch_message
    link = f"https://discord.com/channels/{GID}/201/555"
    status, data = await call(a, routes, "POST", "/embeds/send", {"link": link, "content": "x"})
    assert status == 422 and "own messages" in data["error"]
    status, data = await call(a, routes, "POST", "/embeds/send", {"link": "https://discord.com/channels/1/2/3",
                                                                   "content": "x"})
    assert status == 422 and data["field"] == "link"
    status, data = await call(a, routes, "PUT", "/embeds/saved", {"saved": [{"name": "Rules", "data": {
        "content": "x"}}]})
    assert status == 200 and (await call(a, routes, "GET", "/embeds/saved"))[1]["saved"][0]["name"] == "Rules"


async def test_tickets_list_and_close():
    a, bot, guild, general, logs, routes = setup()
    closed = []

    class Cog:
        def config(self, gid):
            return bot.storage.get_config(gid, "tickets")

        async def close_ticket(self, thread, closer, reason):
            closed.append((thread.id, closer.id, reason))
            bot.storage.update_config(GID, "tickets", open={})
            return "Closed."
    bot.cogs["Tickets"] = Cog()
    bot.storage.update_config(GID, "tickets", channel=201, open={"700": {"user": 5, "n": 3, "topic": "help",
                                                                         "at": 10, "kind": "verify"}})
    guild.get_thread = lambda tid: NS(id=tid)
    status, data = await call(a, routes, "GET", "/tickets")
    assert status == 200 and data["open"][0]["number"] == 3 and data["open"][0]["kind"] == "verify"
    status, data = await call(a, routes, "POST", "/tickets/{thread}/close", {"reason": "sorted"},
                              {"thread": "700"})
    assert status == 200 and closed == [(700, 5, "sorted")] and data["open"] == []
    status, data = await call(a, routes, "POST", "/tickets/{thread}/close", {}, {"thread": "700"})
    assert status == 404


async def test_closed_ticket_channels_reopen_and_delete():
    a, bot, guild, general, logs, routes = setup()
    done = []

    class Cog:
        def config(self, gid):
            return bot.storage.get_config(gid, "tickets")

        async def reopen(self, channel, who):
            done.append(("reopen", channel.id, who.id))
            record = self.config(GID)["closed"].pop(str(channel.id))
            bot.storage.update_config(GID, "tickets", closed={}, open={str(channel.id): record})
            return "Reopened."

        async def delete_ticket(self, channel, who, delay=0):
            done.append(("delete", channel.id, who.id))
            bot.storage.update_config(GID, "tickets", closed={})
            return "Deleted."
    bot.cogs["Tickets"] = Cog()
    closed = {"800": {"user": 5, "n": 4, "topic": "refund", "at": 10, "closed_by": 5, "closed_at": 20,
                      "reason": "sorted"}}
    bot.storage.update_config(GID, "tickets", channel=201, closed=dict(closed))
    guild.get_thread = lambda tid: NS(id=tid)
    status, data = await call(a, routes, "GET", "/tickets")
    assert status == 200 and data["mode"] == "channels" and data["open"] == []
    assert data["closed"][0]["number"] == 4 and data["closed"][0]["reason"] == "sorted"
    assert (await call(a, routes, "POST", "/tickets/{thread}/delete", {}, {"thread": "999"}))[0] == 404
    assert (await call(a, routes, "POST", "/tickets/{thread}/reopen", {}, {"thread": "abc"}))[0] == 404
    status, data = await call(a, routes, "POST", "/tickets/{thread}/reopen", {}, {"thread": "800"})
    assert status == 200 and data["said"] == "Reopened." and data["open"][0]["number"] == 4 and data["closed"] == []
    assert (await call(a, routes, "POST", "/tickets/{thread}/delete", {}, {"thread": "800"}))[0] == 404  # open now
    bot.storage.update_config(GID, "tickets", open={}, closed=dict(closed))
    status, data = await call(a, routes, "POST", "/tickets/{thread}/delete", {}, {"thread": "800"})
    assert status == 200 and data["closed"] == [] and done == [("reopen", 800, 5), ("delete", 800, 5)]
    assert "Deleted ticket #0004" in logs.sent[-1]["embed"].description


async def test_members_cannot_use_manage_pages():
    a, bot, guild, general, logs, routes = setup()
    guild.get_member = lambda uid: NS(id=5, guild_permissions=discord.Permissions.none(), top_role=NS(position=1))
    assert (await call(a, routes, "GET", "/colours"))[0] == 403
    assert (await call(a, routes, "POST", "/embeds/send", {"channel": "201", "content": "x"}))[0] == 403
