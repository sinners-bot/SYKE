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


# --- admin settings ---------------------------------------------------------------------------------------------

import json as _json

from syke import api_settings as sa


class Chan:
    def __init__(self, ident, name, postable=True):
        self.id, self.name, self.type, self.position, self.category = ident, name, discord.ChannelType.text, ident, None
        self.postable = postable
        self.mention = f"<#{ident}>"
        self.sent = []

    def permissions_for(self, who):
        return discord.Permissions(send_messages=self.postable, embed_links=self.postable)

    async def send(self, **kwargs):
        self.sent.append(kwargs)

        async def add_reaction(emoji):
            pass

        async def edit(**kw):
            pass

        async def delete():
            pass
        return NS(id=9000 + len(self.sent), jump_url=f"https://discord.com/channels/1/{self.id}/{len(self.sent)}",
                  add_reaction=add_reaction, edit=edit, delete=delete)

    def get_partial_message(self, ident):
        async def edit(**kw):
            self.sent.append({"edited": ident, **kw})

        async def delete():
            self.sent.append({"deleted": ident})
        return NS(id=ident, edit=edit, delete=delete)


def admin_setup():
    a, bot, guild = make_api()
    bot.storage.set_config(0, "dashuser:5", {"guilds": [{"id": str(GID), "name": "Cafe", "permissions": "0"}]})
    general, logs, closed = Chan(201, "general"), Chan(202, "logs"), Chan(203, "staff-only", postable=False)
    guild.channels += [general, logs, closed]
    top = NS(position=20)
    admin = NS(id=5, guild_permissions=discord.Permissions(manage_guild=True), top_role=top, roles=[])
    guild.get_member = lambda uid: admin if uid == 5 else None
    guild.owner_id = 7
    return a, bot, guild, general, logs, closed


def patch(a, section, payload, origin="https://syke-dash.vercel.app"):
    req = make_mocked_request("PATCH", f"/api/v1/servers/{GID}/settings/{section}",
                              headers={"Cookie": f"{api.SESSION_COOKIE}=" + session(a)[api.SESSION_COOKIE],
                                       "X-Syke-Request": "1", "Origin": origin, "Content-Type": "application/json"},
                              match_info={"gid": str(GID), "section": section})

    async def read_json():
        return payload
    req.json = read_json
    return a.settings_save(req)


async def test_settings_lists_sections_and_pickers():
    a, bot, guild, *_ = admin_setup()
    data = body(await a.settings_get(request(f"/api/v1/servers/{GID}/settings", cookies=session(a),
                                             match={"gid": str(GID)})))
    keys = [s["key"] for s in data["sections"]]
    assert keys[:3] == ["general", "welcome", "verify"] and "tickets" in keys and "protection" in keys
    names = {c["name"]: c["postable"] for c in data["channels"]}
    assert names["general"] and names["staff-only"] is False
    assert all(r["id"] != str(GID) for r in data["roles"])                       # never @everyone
    assert data["emojis"] == []


def test_server_emojis_for_the_picker():
    guild = NS(emojis=[NS(id=1, name="blob", animated=False, available=True),
                       NS(id=2, name="dance", animated=True, available=True),
                       NS(id=3, name="lost", animated=False, available=False)])
    assert sa.server_emojis(guild) == [
        {"id": "1", "name": "blob", "tag": "<:blob:1>", "url": "https://cdn.discordapp.com/emojis/1.png?size=64",
         "animated": False},
        {"id": "2", "name": "dance", "tag": "<a:dance:2>", "url": "https://cdn.discordapp.com/emojis/2.gif?size=64",
         "animated": True}]


async def test_saving_checks_values_and_posts_an_audit():
    a, bot, guild, general, logs, closed = admin_setup()
    bot.storage.update_config(GID, "logs", messages=202)
    response = await patch(a, "welcome", {"channel": "201", "title": "Hi {name}", "ping": False})
    data = body(response)
    assert response.status == 200 and data["changed"] == 3
    assert bot.storage.get_config(GID, "welcome") == {"channel": 201, "title": "Hi {name}", "ping": False}
    audit = logs.sent[-1]["embed"]
    assert "Welcome cards changed" in audit.title and "<@5>" in audit.description and "<#201>" in audit.description
    bad = await patch(a, "welcome", {"channel": "203"})
    assert bad.status == 422 and body(bad)["field"] == "channel" and "can't post" in body(bad)["error"]
    assert (await patch(a, "welcome", {"title": "hey @everyone"})).status == 422
    assert (await patch(a, "welcome", {"nope": 1})).status == 422
    assert (await patch(a, "confessions", {"cooldown": 999999})).status == 422


async def test_roles_must_be_below_syke_and_the_admin():
    a, bot, guild, *_ = admin_setup()
    low = await guild.create_role("Member")
    high = await guild.create_role("Boss")
    high.position = 60                                                             # above SYKE (50)
    mod = await guild.create_role("Mods")
    mod.permissions = discord.Permissions(ban_members=True)
    assert (await patch(a, "autorole", {"humans": [str(low.id)]})).status == 200
    assert bot.storage.get_config(GID, "autorole")["humans"] == [low.id]
    assert "above" in body(await patch(a, "autorole", {"humans": [str(high.id)]}))["error"]
    assert "moderator" in body(await patch(a, "autorole", {"humans": [str(mod.id)]}))["error"]


async def test_ticket_types_from_the_dashboard():
    a, bot, guild, *_ = admin_setup()
    verified = await guild.create_role("Verified")
    await patch(a, "tickets", {"channel": "201", "support": False, "verify_role": str(verified.id)})
    kinds = bot.storage.get_config(GID, "tickets")["kinds"]
    assert kinds["support"]["on"] is False and kinds["verify"] == {"on": True, "role": verified.id}
    await patch(a, "tickets", {"verify_role": None})
    kinds = bot.storage.get_config(GID, "tickets")["kinds"]
    assert kinds["support"]["on"] is True                                           # never left with nothing on


async def test_ticket_roles_can_be_any_role():
    a, bot, guild, *_ = admin_setup()
    bot.storage.update_config(GID, "tickets", channel=201, staff=999)              # from an older setup
    mods = await guild.create_role("Mods")
    mods.permissions = discord.Permissions(ban_members=True)                       # mod powers are fine here
    boss = await guild.create_role("Owners")
    boss.position = 60                                                             # above SYKE is fine too
    response = await patch(a, "tickets", {"staff_roles": [str(mods.id), str(boss.id)]})
    assert response.status == 200
    config = bot.storage.get_config(GID, "tickets")
    assert config["staff_roles"] == [mods.id, boss.id] and config.get("staff") is None
    field = next(f for f in body(response)["section"]["fields"] if f["key"] == "staff_roles")
    assert field["anyRole"] is True and set(field["value"]) == {str(mods.id), str(boss.id)}
    guild_role = guild.get_role(GID)
    if guild_role is not None and guild_role.is_default():
        assert (await patch(a, "tickets", {"staff_roles": [str(GID)]})).status == 422


async def test_members_and_strangers_cannot_change_anything():
    a, bot, guild, *_ = admin_setup()
    guild.get_member = lambda uid: NS(id=5, guild_permissions=discord.Permissions.none(), top_role=NS(position=1))
    assert (await patch(a, "welcome", {"ping": False})).status == 403
    a.perms.clear()
    assert (await patch(a, "welcome", {"ping": False}, origin="https://evil.example")).status == 400
    response = await a.settings_get(request(f"/api/v1/servers/{GID}/settings", cookies=session(a),
                                            match={"gid": str(GID)}))
    assert response.status == 403


async def test_general_section_clears_the_prefix_cache():
    a, bot, guild, *_ = admin_setup()
    bot._prefixes = {GID: "!"}
    assert (await patch(a, "general", {"prefix": "?", "timezone": "Europe/Vienna"})).status == 200
    assert bot.storage.prefix(GID) == "?" and bot.storage.timezone(GID) == "Europe/Vienna" and GID not in bot._prefixes
    assert "timezone" in body(await patch(a, "general", {"timezone": "Mars/Base"}))["error"]


async def test_every_field_reads_on_an_empty_server():
    a, bot, guild, *_ = admin_setup()
    for section in sa.SECTIONS:
        sa.section_json(bot.storage, guild, section)                                # no crashes on defaults
    assert set(sa.SYSTEM_SECTION) >= {"welcome", "tickets", "logs", "automod", "security", "counting"}


# --- member pages -----------------------------------------------------------------------------------------------

async def test_my_page_shows_only_my_things_and_changes_my_colour():
    a, bot, guild = make_api()
    from syke import colors
    roles, _ = await colors.make_defaults(bot, guild)
    me_member = NS(id=5, roles=[], guild_permissions=discord.Permissions.none(), top_role=NS(position=1))

    async def add_roles(*r, reason=None):
        me_member.roles += list(r)

    async def remove_roles(*r, reason=None):
        me_member.roles = [x for x in me_member.roles if x not in r]
    me_member.add_roles, me_member.remove_roles = add_roles, remove_roles
    guild.get_member = lambda uid: me_member if uid == 5 else None

    async def fetch_member(uid):
        return me_member
    guild.fetch_member = fetch_member
    bot.storage.update_config(GID, "counting", scores={"5": 12, "6": 99})
    bot.storage.update_config(GID, "voicemail", **{"5": [{"from": 6, "name": "Bo", "text": "call me", "at": 10}],
                                                   "6": [{"from": 5, "name": "Ada", "text": "secret", "at": 11}]})
    page = body(await a.my_page(request(f"/api/v1/servers/{GID}/me", cookies=session(a), match={"gid": str(GID)})))
    assert page["games"]["counting"] == 12 and len(page["colour"]["palette"]) == 24
    assert [m["text"] for m in page["voicemail"]] == ["call me"]                       # not someone else's inbox
    assert page["colour"]["current"] is None and page["birthday"] is None

    def colour_req(payload):
        req = make_mocked_request("POST", "/x", headers={"Cookie": f"{api.SESSION_COOKIE}=" +
                                                          session(a)[api.SESSION_COOKIE], "X-Syke-Request": "1"},
                                  match_info={"gid": str(GID)})

        async def read():
            return payload
        req.json = read
        return req
    out = body(await a.my_colour(colour_req({"role": str(roles[2].id)})))
    assert out["colour"]["current"]["name"] == "Orange" and "Orange" in out["said"]
    out = body(await a.my_colour(colour_req({"role": None})))
    assert out["colour"]["current"] is None


async def test_birthday_from_the_dashboard():
    a, bot, guild = make_api()
    guild.get_member = lambda uid: NS(id=5, roles=[])

    def put(payload):
        req = make_mocked_request("PUT", "/x", headers={"Cookie": f"{api.SESSION_COOKIE}=" +
                                                        session(a)[api.SESSION_COOKIE], "X-Syke-Request": "1"},
                                  match_info={"gid": str(GID)})

        async def read():
            return payload
        req.json = read
        return a.my_birthday(req)
    assert body(await put({"month": 12, "day": 24}))["birthday"] == {"month": 12, "day": 24}
    assert (await put({"month": 2, "day": 30})).status == 422
    assert body(await put({"clear": True}))["birthday"] is None


async def test_strangers_get_no_member_page():
    a, bot, guild = make_api()
    guild.get_member = lambda uid: None

    async def fetch_member(uid):
        raise discord.NotFound(NS(status=404, reason="x"), "Unknown Member")
    guild.fetch_member = fetch_member
    response = await a.my_page(request(f"/api/v1/servers/{GID}/me", cookies=session(a), match={"gid": str(GID)}))
    assert response.status == 404


# --- public leaderboards ------------------------------------------------------------------------------------------

async def test_leaderboards_only_when_public_and_without_opted_out_members():
    a, bot, guild = make_api()
    people = {5: NS(display_name="Ada", display_avatar=NS(url="https://a/5.png")),
              6: NS(display_name="Bo", display_avatar=NS(url="https://a/6.png")),
              8: NS(display_name="Cy", display_avatar=NS(url="https://a/8.png"))}
    guild.get_member = lambda uid: people.get(uid)

    async def fetch_member(uid):
        raise discord.NotFound(NS(status=404, reason="x"), "gone")
    guild.fetch_member = fetch_member
    bot.storage.update_config(GID, "counting", scores={"5": 40, "6": 90, "8": 10, "9": 99})   # 9 left the server
    req = lambda: request(f"/api/v1/public/{GID}", match={"gid": str(GID)})               # noqa: E731
    assert (await a.public_boards(req())).status == 404                                  # private by default
    bot.storage.update_config(GID, "dashboard", public=True)
    bot.storage.set_optout(GID, 8, True)
    data = body(await a.public_boards(req()))
    counting = next(b for b in data["boards"] if b["title"] == "Top counters")
    assert [(r["rank"], r["name"], r["value"]) for r in counting["rows"]] == [(1, "Bo", 90), (2, "Ada", 40)]
    assert "id" not in counting["rows"][0]                                                # no user IDs exposed


async def test_new_field_types_validate():
    a, bot, guild, general, logs, closed = admin_setup()
    voice = NS(id=301, name="Lounge", type=discord.ChannelType.voice, position=1, category=None)
    guild.channels.append(voice)
    ok = await patch(a, "voicemaster", {"hub": "301"})
    assert ok.status == 200 and bot.storage.get_config(GID, "voicemaster")["hub"] == 301
    assert (await patch(a, "voicemaster", {"hub": "201"})).status == 422            # a text channel isn't voice
    assert (await patch(a, "channels", {"mediaonly": ["201"]})).status == 200
    assert bot.storage.get_config(GID, "mediaonly")["channels"] == {"201": {"links": False, "warn": True}}
    assert (await patch(a, "welcome", {"colour": "#ff8800", "image": "https://x.y/a.gif"})).status == 200
    assert bot.storage.get_config(GID, "welcome")["colour"] == 0xFF8800
    assert (await patch(a, "welcome", {"image": "javascript:alert(1)"})).status == 422
    assert (await patch(a, "automod", {"filter_action": "explode"})).status == 422
    assert (await patch(a, "starboard", {"emoji": "not an emoji"})).status == 422
    assert (await patch(a, "starboard", {"emoji": "🔥", "threshold": 5})).status == 200
    data = body(await a.settings_get(request(f"/api/v1/servers/{GID}/settings", cookies=session(a),
                                             match={"gid": str(GID)})))
    welcome = next(s for s in data["sections"] if s["key"] == "welcome")
    assert next(f for f in welcome["fields"] if f["key"] == "colour")["value"] == "#ff8800"


async def test_login_returns_to_the_transcript_it_started_from():
    a, *_ = make_api()
    with pytest.raises(web.HTTPFound) as found:
        await a.login(request("/api/v1/auth/login?next=/transcripts/abcdefgh12"))
    state = auth.unsign(a.secret, parse_qs(urlparse(found.value.location).query)["state"][0])
    assert state["r"] == "/transcripts/abcdefgh12"
    for bad in ("https://evil.test/x", "//evil.test", "/transcripts/../../x", "/javascript:alert(1)"):
        with pytest.raises(web.HTTPFound) as found:
            await a.login(request(f"/api/v1/auth/login?next={bad}"))
        state = auth.unsign(a.secret, parse_qs(urlparse(found.value.location).query)["state"][0])
        assert "r" not in state


async def test_transcripts_are_for_the_opener_and_staff_only():
    a, bot, guild = make_api()
    bot.storage.update_config(GID, "tickets", staff_roles=[77])
    tid = bot.storage.save_transcript(GID, 700, 9, 5, "ticket-0009-lu", 2,
                                      "<!DOCTYPE html><html><body>the conversation</body></html>")
    members = {6: NS(id=6, guild_permissions=discord.Permissions.none(), roles=[NS(id=77)]),
               8: NS(id=8, guild_permissions=discord.Permissions.none(), roles=[])}
    guild.get_member = members.get
    guild.owner_id = 1234

    def page(uid=None, ident=tid):
        return a.transcript_page(request(f"/api/v1/transcripts/{ident}", match={"tid": ident},
                                         cookies=session(a, uid) if uid else None))
    out = await page()
    assert out.status == 401 and f"/api/auth/login?next=/transcripts/{tid}" in out.text
    opener = await page(5)
    assert opener.status == 200 and "the conversation" in opener.text
    assert "default-src 'none'" in opener.headers["Content-Security-Policy"]                # no scripts run
    assert (await page(6)).status == 200                                                   # a ticket role
    stranger = await page(8)
    assert stranger.status == 403 and "the conversation" not in stranger.text
    assert (await page(5, "nope-not-real")).status == 404
    assert (await page(5, "<script>")).status == 404
    assert bot.storage.transcripts(GID)[0]["number"] == 9
