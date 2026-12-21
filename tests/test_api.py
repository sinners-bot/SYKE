"""The public dashboard API: login state, sessions, server lists, permission checks, nothing private."""

import time
import types
from urllib.parse import parse_qs, urlparse

import discord
import pytest
from aiohttp import web
from aiohttp.test_utils import make_mocked_request

from syke import api
from syke import web_auth as auth
from tests.test_serverbuild import GID, Guild, make_bot

NS = types.SimpleNamespace


def make_api(**extra):
    bot = make_bot()
    bot.settings = NS(web_secret="s3cret", dashboard_url="https://syke-dash.vercel.app", web_client_id="123",
                      web_client_secret="x", owner_ids=frozenset({1}), **extra)
    guild = Guild()
    guild.icon = None
    guild.members_map = {}
    bot.get_guild = lambda gid: guild if gid == GID else None
    bot.invite_url = lambda: "https://discord.com/oauth2/authorize?client_id=123"
    bot.prefix_for = lambda gid: "!"
    return api.PublicAPI(bot), bot, guild


def request(path, cookies=None, headers=None, method="GET", match=None):
    hdrs = dict(headers or {})
    if cookies:
        hdrs["Cookie"] = "; ".join(f"{k}={v}" for k, v in cookies.items())
    req = make_mocked_request(method, path, headers=hdrs, match_info=match or {})
    return req


def session(a, uid=5, name="Ada"):
    return {api.SESSION_COOKIE: auth.sign(a.secret, {"u": uid, "n": name, "a": None, "t": int(time.time())})}


def body(response):
    import json
    return json.loads(response.body)


async def test_login_sets_a_state_cookie_and_asks_for_guilds():
    a, *_ = make_api()
    with pytest.raises(web.HTTPFound) as found:
        await a.login(request("/api/v1/auth/login"))
    query = parse_qs(urlparse(found.value.location).query)
    assert query["scope"] == ["identify guilds"]
    assert query["redirect_uri"] == ["https://syke-dash.vercel.app/api/auth/callback"]
    cookie = found.value.cookies[api.STATE_COOKIE]
    assert cookie["httponly"] and cookie["secure"]
    assert auth.unsign(a.secret, query["state"][0])["n"] == cookie.value


async def test_callback_refuses_a_state_from_someone_else():
    a, *_ = make_api()
    state = auth.sign(a.secret, {"n": "mine", "t": int(time.time())})
    with pytest.raises(web.HTTPFound) as found:
        await a.callback(request(f"/api/v1/auth/callback?state={state}&code=x", cookies={api.STATE_COOKIE: "theirs"}))
    assert found.value.location == "/?login=expired"


async def test_not_ready_without_a_dashboard_url():
    a, *_ = make_api()
    a.settings.dashboard_url = ""
    assert (await a.login(request("/api/v1/auth/login"))).status == 503


async def test_sessions_are_separate_from_the_owner_dashboard():
    a, *_ = make_api()
    owner_token = auth.make_session("s3cret", 1, "owner")            # signed with the owner dashboard's key
    assert a.user(request("/", cookies={api.SESSION_COOKIE: owner_token})) is None
    me = body(await a.me(request("/api/v1/me", cookies=session(a))))
    assert me["user"]["name"] == "Ada" and me["user"]["avatar"].startswith("https://cdn.discordapp.com/")
    assert body(await a.me(request("/api/v1/me")))["user"] is None


async def test_servers_lists_mutual_and_addable():
    a, bot, guild = make_api()
    bot.storage.set_config(0, "dashuser:5", {"guilds": [
        {"id": str(GID), "name": "Cafe", "icon": None, "owner": False, "permissions": "0"},
        {"id": "555", "name": "My Server", "icon": "abc", "owner": True, "permissions": "0"},
        {"id": "556", "name": "Just Member", "icon": None, "owner": False, "permissions": "0"}]})
    data = body(await a.servers(request("/api/v1/servers", cookies=session(a))))
    assert [s["name"] for s in data["servers"]] == ["Cafe"] and data["servers"][0]["admin"] is False
    assert [s["name"] for s in data["addable"]] == ["My Server"]
    assert data["addable"][0]["invite"].endswith("&guild_id=555&disable_guild_select=true")
    assert (await a.servers(request("/api/v1/servers"))).status == 401


async def test_server_page_checks_permissions_live():
    a, bot, guild = make_api()
    bot.storage.set_config(0, "dashuser:5", {"guilds": [{"id": str(GID), "name": "Cafe", "owner": False,
                                                          "permissions": str(0x8)}]})   # says admin, but isn't
    bot.storage.update_config(GID, "tickets", channel=None)
    bot.storage.update_config(GID, "counting", channel=10, best=42)
    guild.channels.append(NS(id=10, name="counting", type=discord.ChannelType.text))
    member = NS(guild_permissions=discord.Permissions.none())
    guild.get_member = lambda uid: member if uid == 5 else None
    data = body(await a.server(request(f"/api/v1/servers/{GID}", cookies=session(a), match={"gid": str(GID)})))
    assert data["admin"] is False                                          # Discord said no, so no
    assert [s["key"] for s in data["systems"]] == ["counting"] and "detail" not in data["systems"][0]
    member.guild_permissions = discord.Permissions(manage_guild=True)
    a.perms.clear()
    data = body(await a.server(request(f"/api/v1/servers/{GID}", cookies=session(a), match={"gid": str(GID)})))
    counting = next(s for s in data["systems"] if s["key"] == "counting")
    assert data["admin"] is True and counting["detail"] == "#counting · best 42" and len(data["systems"]) > 10


async def test_a_server_you_are_not_in_is_hidden():
    a, bot, guild = make_api()
    bot.storage.set_config(0, "dashuser:5", {"guilds": []})
    response = await a.server(request(f"/api/v1/servers/{GID}", cookies=session(a), match={"gid": str(GID)}))
    assert response.status == 404


async def test_logout_needs_our_header_and_origin():
    a, *_ = make_api()
    assert (await a.logout(request("/api/v1/auth/logout", method="POST", cookies=session(a)))).status == 400
    evil = {"X-Syke-Request": "1", "Origin": "https://evil.example"}
    assert (await a.logout(request("/x", method="POST", headers=evil))).status == 400
    ok = await a.logout(request("/x", method="POST", headers={"X-Syke-Request": "1",
                                                              "Origin": "https://syke-dash.vercel.app"}))
    assert ok.status == 200 and ok.cookies[api.SESSION_COOKIE].value == ""


async def test_rate_limit():
    a, *_ = make_api()
    statuses = [(await a.me(request("/api/v1/me", headers={"X-Forwarded-For": "9.9.9.9"}))).status
                for _ in range(api.RATE[0] + 1)]
    assert statuses[-1] == 429 and statuses[0] == 200


async def test_callback_saves_the_server_list_and_logs_in(monkeypatch):
    a, bot, _ = make_api()

    class Resp:
        def __init__(self, data):
            self.data = data

        def raise_for_status(self):
            return self

        def json(self):
            return self.data

    class Client:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, url, data=None, headers=None):
            assert data["redirect_uri"] == "https://syke-dash.vercel.app/api/auth/callback"
            return Resp({"access_token": "tok"})

        async def get(self, url, headers=None):
            if url.endswith("/guilds"):
                return Resp([{"id": "1", "name": "A", "icon": None, "owner": True, "permissions": "8"}])
            return Resp({"id": "5", "username": "ada", "global_name": "Ada", "avatar": "a_x"})
    monkeypatch.setattr(api.httpx, "AsyncClient", Client)
    state = auth.sign(a.secret, {"n": "nonce", "t": int(time.time())})
    with pytest.raises(web.HTTPFound) as found:
        await a.callback(request(f"/api/v1/auth/callback?state={state}&code=abc",
                                 cookies={api.STATE_COOKIE: "nonce"}))
    assert found.value.location == "/servers"
    token = found.value.cookies[api.SESSION_COOKIE].value
    assert auth.unsign(a.secret, token)["u"] == 5
    assert bot.storage.get_config(0, "dashuser:5")["guilds"][0]["name"] == "A"
    assert "tok" not in str(bot.storage.get_config(0, "dashuser:5"))            # no Discord token kept
