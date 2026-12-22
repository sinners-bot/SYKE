import asyncio
import contextlib
import types
from dataclasses import replace

import discord
import pytest
from aiohttp.test_utils import TestClient, TestServer

from syke import web_auth as auth
from syke.bot import Syke
from syke.config import load_settings
from syke.moderation import Moderation
from syke.web import WebDashboard, esc


SECRET = "unit-test-secret"


class Channel:
    def __init__(self, cid, name, *, read=True, send=True):
        self.id = cid
        self.name = name
        self.mention = f"<#{cid}>"
        self.topic = None
        self.guild = None
        self._read = read
        self._send = send
        self.sent = []
        self.sent_kwargs = []

    def permissions_for(self, who):
        return discord.Permissions(read_message_history=self._read, send_messages=self._send, view_channel=True)

    async def history(self, limit=50, before=None, after=None, around=None, oldest_first=None):
        from datetime import datetime as _dt
        msgs = list(getattr(self, "_history", []))
        if around is not None:
            # A jump window: just hand back everything (newest first) so the target is present.
            for m in sorted(msgs, key=lambda m: m.id, reverse=True)[:limit]:
                yield m
            return

        def ok(m):
            for bound, lt in ((before, True), (after, False)):
                if bound is None:
                    continue
                if isinstance(bound, _dt):                       # a date bound, like Discord's before=/after=
                    if (m.created_at < bound) != lt:
                        return False
                else:                                            # a snowflake/id bound (message paging)
                    bid = getattr(bound, "id", bound)
                    if (m.id < bid) != lt:
                        return False
            return True

        msgs = [m for m in msgs if ok(m)]
        rev = True if oldest_first is None else (not oldest_first)   # default newest-first
        for m in sorted(msgs, key=lambda m: m.id, reverse=rev)[:limit]:
            yield m

    async def send(self, content=None, **kwargs):
        self.sent.append(content)
        self.sent_kwargs.append(kwargs)
        return types.SimpleNamespace(id=1)

    async def fetch_message(self, mid):
        for m in getattr(self, "_history", []):
            if m.id == mid:
                return m
        raise discord.NotFound(types.SimpleNamespace(status=404, reason="Not Found"), "missing")


class Member:
    def __init__(self, uid):
        self.id = uid
        self.display_name = f"user{uid}"
        self.bot = False
        self.roles = []
        self.timed_out = "unset"
        self.kicked = False

    async def timeout(self, until, reason=None):
        self.timed_out = until

    async def kick(self, reason=None):
        self.kicked = True

    async def add_roles(self, *roles, reason=None):
        self.roles.extend(roles)

    async def remove_roles(self, *roles, reason=None):
        self.roles = [r for r in self.roles if r not in roles]


class Guild:
    def __init__(self, gid=42):
        self.id = gid
        self.name = "Test Server"
        self.icon = None
        self.owner_id = 1
        self.owner = types.SimpleNamespace(display_name="Boss", id=1)
        self.me = types.SimpleNamespace(id=999)
        self.member_count = 10
        self.text_channels = [Channel(10, "general"), Channel(11, "locked", read=False, send=False)]
        self.channels = list(self.text_channels)
        for c in self.text_channels:
            c.guild = self
        self.members = {7: Member(7)}
        self.banned = []
        self.left = False

    def by_category(self):
        return [(None, list(self.text_channels))]

    def get_channel(self, cid):
        return next((c for c in self.text_channels if c.id == cid), None)

    def get_channel_or_thread(self, cid):
        return self.get_channel(cid)

    def get_member(self, uid):
        return self.members.get(uid)

    async def fetch_member(self, uid):
        if uid in self.members:
            return self.members[uid]
        raise discord.NotFound(types.SimpleNamespace(status=404, reason=""), "nope")

    async def ban(self, obj, reason=None, delete_message_seconds=0):
        self.banned.append(obj.id)

    async def leave(self):
        self.left = True


@pytest.fixture()
def dash(tmp_path):
    settings = replace(load_settings(), db_path=str(tmp_path / "w.db"), ai_provider="none",
                       web_enabled=True, web_client_id="cid", web_client_secret="csec",
                       web_secret=SECRET, owner_ids=frozenset({42}))
    bot = Syke(settings)
    guild = Guild()
    bot._guild = guild
    bot.get_guild = lambda gid: guild if gid == guild.id else None
    bot.guilds_list = [guild]
    type(bot).guilds = property(lambda self: [guild])
    web = WebDashboard(bot)
    return web, bot, guild


class serving:
    """`async with serving(dash) as (cl, web, bot, guild):` — a started aiohttp test client."""

    def __init__(self, dash):
        self.web, self.bot, self.guild = dash

    async def __aenter__(self):
        self.cl = TestClient(TestServer(self.web.app))
        await self.cl.start_server()
        return self.cl, self.web, self.bot, self.guild

    async def __aexit__(self, *exc):
        await self.cl.close()


def _session_cookie(uid=42):
    return {auth.SESSION_COOKIE: auth.make_session(SECRET, uid, "Owner")}


async def test_home_requires_login(dash):
    async with serving(dash) as (cl, web, bot, guild):
        resp = await cl.get("/", allow_redirects=False)
        assert resp.status == 200
        assert "Log in with Discord" in await resp.text()


async def test_login_redirects_to_discord(dash):
    async with serving(dash) as (cl, web, bot, guild):
        resp = await cl.get("/login", allow_redirects=False)
        assert resp.status == 302
        assert resp.headers["Location"].startswith(auth.OAUTH_AUTHORIZE)


async def test_non_owner_session_is_rejected(dash):
    async with serving(dash) as (cl, web, bot, guild):
        cl.session.cookie_jar.update_cookies({auth.SESSION_COOKIE: auth.make_session(SECRET, 999, "x")})
        resp = await cl.get("/", allow_redirects=False)
        assert "Log in with Discord" in await resp.text()  # treated as logged out


async def test_owner_sees_server_list(dash):
    async with serving(dash) as (cl, web, bot, guild):
        cl.session.cookie_jar.update_cookies(_session_cookie())
        resp = await cl.get("/")
        body = await resp.text()
        assert "Test Server" in body and "1 server ·" in body


async def test_server_page_and_channel_links(dash):
    async with serving(dash) as (cl, web, bot, guild):
        cl.session.cookie_jar.update_cookies(_session_cookie())
        resp = await cl.get(f"/g/{guild.id}")
        body = await resp.text()
        assert "#general" in body and "Moderate" in body and "Leave server" in body


async def test_say_requires_csrf(dash):
    async with serving(dash) as (cl, web, bot, guild):
        cl.session.cookie_jar.update_cookies(_session_cookie())
        # No CSRF token -> 403.
        resp = await cl.post(f"/g/{guild.id}/c/10/say", data={"content": "hi"}, allow_redirects=False)
        assert resp.status == 403
        # With CSRF -> sends.
        token = auth.csrf_token(SECRET, 42)
        resp = await cl.post(f"/g/{guild.id}/c/10/say", data={"content": "hello chat", "csrf": token},
                             allow_redirects=False)
        assert resp.status == 302
        assert guild.get_channel(10).sent == ["hello chat"]


async def test_moderation_timeout_and_kick(dash):
    async with serving(dash) as (cl, web, bot, guild):
        cl.session.cookie_jar.update_cookies(_session_cookie())
        token = auth.csrf_token(SECRET, 42)
        resp = await cl.post(f"/g/{guild.id}/mod",
                             data={"user_id": "7", "action": "timeout", "duration": "10m", "csrf": token},
                             allow_redirects=False)
        assert resp.status == 302
        assert guild.members[7].timed_out is not None and guild.members[7].timed_out != "unset"
        assert bot.storage.cases(guild.id, 7, "timeout")

        resp = await cl.post(f"/g/{guild.id}/mod", data={"user_id": "7", "action": "kick", "csrf": token},
                             allow_redirects=False)
        assert guild.members[7].kicked


async def test_moderation_restrict_writes_rows(dash):
    async with serving(dash) as (cl, web, bot, guild):
        await bot.add_cog(Moderation(bot))
        bot.get_cog("Moderation").expire.cancel()
        # ensure_role needs guild.create_role / get_role
        created = {}
        guild.get_role = lambda rid: created.get(rid)
        async def create_role(*, name, permissions, mentionable, reason):
            r = types.SimpleNamespace(id=500 + len(created), name=name, position=1, mention="<@&1>")
            created[r.id] = r
            return r
        guild.create_role = create_role
        guild.channels = guild.text_channels
        for ch in guild.text_channels:
            ch.overwrites_for = lambda role: discord.PermissionOverwrite()
            ch.set_permissions = lambda *a, **k: _noop()
        cl.session.cookie_jar.update_cookies(_session_cookie())
        token = auth.csrf_token(SECRET, 42)
        resp = await cl.post(f"/g/{guild.id}/mod",
                             data=[("user_id", "7"), ("action", "restrict"), ("kind", "images"),
                                   ("kind", "links"), ("csrf", token)], allow_redirects=False)
        assert resp.status == 302
        kinds = {row[1] for row in bot.storage.restrictions(guild.id, 7)}
        assert kinds == {"images", "links"}


async def test_change_prefix_and_leave(dash):
    async with serving(dash) as (cl, web, bot, guild):
        cl.session.cookie_jar.update_cookies(_session_cookie())
        token = auth.csrf_token(SECRET, 42)
        await cl.post(f"/g/{guild.id}/settings",
                      data={"field": "bulk", "prefix": "?", "timezone": "Europe/London", "csrf": token},
                      allow_redirects=False)
        assert bot.prefix_for(guild.id) == "?"
        assert bot.storage.timezone(guild.id) == "Europe/London"
        await cl.post(f"/g/{guild.id}/leave", data={"csrf": token}, allow_redirects=False)
        assert guild.left


async def test_clear_data(dash):
    async with serving(dash) as (cl, web, bot, guild):
        bot.storage.add_corpus(guild.id, [(1, 10, 7, "hi there friend", 1.0, "user7", 0, 0)])
        cl.session.cookie_jar.update_cookies(_session_cookie())
        token = auth.csrf_token(SECRET, 42)
        await cl.post(f"/g/{guild.id}/clear", data={"csrf": token}, allow_redirects=False)
        assert bot.storage.corpus_size(guild.id)[0] == 0


async def test_channel_view_renders_discord_style(dash):
    async with serving(dash) as (cl, web, bot, guild):
        cl.session.cookie_jar.update_cookies(_session_cookie())
        resp = await cl.get(f"/g/{guild.id}/c/10")
        assert resp.status == 200
        body = await resp.text()
        assert "dc-side" in body and "dc-msgs" in body          # sidebar + message pane
        assert "# general" in body or "#</span> general" in body  # channel header
        assert "Message #general as SYKE" in body                 # input bar
        assert "new WebSocket(" in body and "/ws'" in body        # live websocket


def _fake_message(mid, uid, name, content, ts):
    import types
    from datetime import datetime, timezone
    author = types.SimpleNamespace(id=uid, display_name=name, bot=False,
        display_avatar=types.SimpleNamespace(url=f"https://cdn/{uid}.png"),
        colour=types.SimpleNamespace(value=0))
    return types.SimpleNamespace(id=mid, author=author, clean_content=content, content=content, guild=None, stickers=[],
        created_at=datetime.fromtimestamp(ts, timezone.utc), reference=None,
        attachments=[], embeds=[], reactions=[])


async def test_history_paging_with_before(dash):
    async with serving(dash) as (cl, web, bot, guild):
        ch = guild.get_channel(10)
        ch._history = [_fake_message(100 + i, 7, "Ada", f"message {i}", 1_700_000_000 + i) for i in range(10)]
        cl.session.cookie_jar.update_cookies(_session_cookie())
        # Latest page: no 'before'
        latest = await (await cl.get(f"/g/{guild.id}/c/10/messages")).text()
        assert "data-mid='109'" in latest and "setInterval" not in latest
        # Older page: before the oldest shown
        older = await (await cl.get(f"/g/{guild.id}/c/10/messages?before=105")).text()
        assert "data-mid='104'" in older and "data-mid='105'" not in older
        # The channel page wires up scroll-back
        page = await (await cl.get(f"/g/{guild.id}/c/10")).text()
        assert "?before='+f.dataset.mid" in page and "addEventListener('scroll'" in page


def _comp(kind, **kw):
    return types.SimpleNamespace(type=types.SimpleNamespace(name=kind), **kw)


def _media(url):
    return types.SimpleNamespace(url=url, proxy_url=None)


def _fmbot_card():
    text = _comp("text_display", content="**Now playing** Song — Artist")
    thumb = _comp("thumbnail", media=_media("https://cdn/art.png"))
    section = _comp("section", children=[text], accessory=thumb)
    gallery = _comp("media_gallery", items=[types.SimpleNamespace(media=_media("https://cdn/g1.png"))])
    button = _comp("button", label="Open in Spotify", url="https://open.spotify.com/x")
    row = _comp("action_row", children=[button])
    return _comp("container", children=[section, gallery, row],
                 accent_colour=types.SimpleNamespace(value=0x1DB954))


def test_components_v2_render(dash):
    web, bot, guild = dash
    html = web._components_html([_fmbot_card()], guild, {})
    assert "Now playing" in html                 # text display
    assert "https://cdn/art.png" in html         # section thumbnail (the album art)
    assert "https://cdn/g1.png" in html          # media gallery
    assert "Open in Spotify" in html             # button label
    assert "border-left-color:#1db954" in html   # container accent


def _snapshot(content="", atts=(), embeds=(), stickers=(), comps=()):
    return types.SimpleNamespace(content=content, attachments=list(atts), embeds=list(embeds),
                                 stickers=list(stickers), components=list(comps))


def test_forwarded_message_renders_snapshot(dash):
    web, bot, guild = dash
    m = _fake_message(401, 7, "Charlie", "", 1_700_000_000)
    m.guild = guild
    # Discord forward: a forward-type reference + the real content in message_snapshots.
    m.reference = types.SimpleNamespace(type=types.SimpleNamespace(name="forward"),
                                        message_id=99, resolved=None)
    m.message_snapshots = [_snapshot(content="the forwarded text")]
    html = web._one_message(m, None)
    assert "Forwarded" in html and "the forwarded text" in html
    assert "(no text content)" not in html
    assert "Original message was deleted" not in html   # a forward is not a deletion


def test_unresolved_reply_is_not_called_deleted(dash):
    web, bot, guild = dash
    m = _fake_message(402, 7, "Ada", "hi", 1_700_000_000)
    m.guild = guild
    m.channel = types.SimpleNamespace(id=10)
    m.guild = types.SimpleNamespace(id=guild.id)
    m.reference = types.SimpleNamespace(message_id=12345, resolved=None)  # no type -> normal reply
    # Not in refs and not in the deleted set -> neutral stub, not a false "deleted".
    html = web._one_message(m, None, refs={}, deleted=set())
    assert "replying to a message" in html
    assert "Original message was deleted" not in html
    # When we *know* it's deleted, say so.
    html2 = web._one_message(m, None, refs={}, deleted={12345})
    assert "Original message was deleted" in html2


def test_one_message_shows_component_card_not_empty(dash):
    web, bot, guild = dash
    m = _fake_message(301, 7, "fmbot", "", 1_700_000_000)
    m.guild = guild
    m.components = [_fmbot_card()]
    html = web._one_message(m, None)
    assert "(no text content)" not in html
    assert "Now playing" in html and "https://cdn/art.png" in html


def test_result_text_uses_component_text(dash):
    web, bot, guild = dash
    m = _fake_message(1, 7, "b", "", 1)
    m.components = [_comp("container", children=[_comp("text_display", content="Now playing X")])]
    assert web._result_text(m) == "Now playing X"


def test_parse_search_operators():
    from syke.web import parse_search
    f = parse_search("from:<@111111111111111111> has:image has:video before:2025-06-01 hello world")
    assert 111111111111111111 in f.from_ids
    assert f.has == {"image", "video"}
    assert f.before is not None and f.after is None
    assert f.text == "hello world"
    assert f.structural and f.has_from
    g = parse_search("from:Ada just text")
    assert g.from_names == ["ada"] and g.text == "just text" and not g.structural
    assert parse_search("plain words").text == "plain words"
    assert parse_search("<@!999> hi") .text == "<@!999> hi"   # bare mention (no from:) is text
    h = parse_search("mentions:<@222222222222222222> in:#general hi")
    assert 222222222222222222 in h.mention_ids and h.in_names == ["general"] and h.has_in and h.text == "hi"
    assert 333333333333333333 in parse_search("in:<#333333333333333333>").in_ids


def _smsg(uid=7, name="Ada", content="", atts=(), embeds=(), stickers=(), ts=1_700_000_000):
    from datetime import datetime, timezone
    def att(ctype, fn="f"):
        return types.SimpleNamespace(content_type=ctype, filename=fn, url=f"https://cdn/{fn}")
    return types.SimpleNamespace(
        id=1, author=types.SimpleNamespace(id=uid, display_name=name, name=name),
        content=content, clean_content=content,
        attachments=[att(*a) if isinstance(a, tuple) else att(a) for a in atts],
        embeds=list(embeds), stickers=list(stickers),
        created_at=datetime.fromtimestamp(ts, timezone.utc))


def test_message_matches_filters():
    from syke.web import message_matches, parse_search
    img = _smsg(content="look at this", atts=[("image/png", "a.png")])
    assert message_matches(img, parse_search("has:image"))
    assert message_matches(img, parse_search("has:image look"))
    assert not message_matches(img, parse_search("has:video"))
    assert not message_matches(img, parse_search("has:image missing"))   # text must also match
    # from: by name and id
    assert message_matches(img, parse_search("from:ada"))
    assert not message_matches(img, parse_search("from:bob"))
    assert message_matches(_smsg(uid=111111111111111111), parse_search("from:111111111111111111"))
    # link detection from content
    assert message_matches(_smsg(content="see https://x.com"), parse_search("has:link"))
    # date window
    early = _smsg(ts=1_600_000_000)
    assert message_matches(early, parse_search("before:2021-01-01"))
    assert not message_matches(early, parse_search("after:2021-01-01"))
    # mentions:
    pinged = _smsg(content="hey")
    pinged.mentions = [types.SimpleNamespace(id=222222222222222222, display_name="Bob", name="Bob")]
    assert message_matches(pinged, parse_search("mentions:222222222222222222"))
    assert message_matches(pinged, parse_search("mentions:bob"))
    assert not message_matches(pinged, parse_search("mentions:alice"))
    # has:image from a component media gallery (fmbot-style card)
    carded = _smsg()
    carded.components = [_comp("container", children=[_comp("media_gallery",
                        items=[types.SimpleNamespace(media=_media("https://cdn/x.png"))])])]
    assert message_matches(carded, parse_search("has:image"))


def _embed(**kw):
    base = dict(title=None, description=None, url=None, author=None, fields=[], footer=None,
                timestamp=None, image=None, thumbnail=None, video=None, type="rich", colour=None)
    base.update(kw)
    return types.SimpleNamespace(**base)


def test_embed_html_renders_bot_card_fully(dash):
    web, bot, guild = dash
    e = _embed(
        title="User Info", description="an account",
        author=types.SimpleNamespace(name="Ada", icon_url="https://cdn/ic.png", url=None),
        fields=[types.SimpleNamespace(name="ID", value="123", inline=True),
                types.SimpleNamespace(name="Created", value="2020", inline=True)],
        footer=types.SimpleNamespace(text="bleed", icon_url=None),
        image=types.SimpleNamespace(url="https://cdn/img.png"),
        thumbnail=types.SimpleNamespace(url="https://cdn/th.png"),
        colour=types.SimpleNamespace(value=0xFF8800),
    )
    html = web._embed_html(e, guild, {})
    assert "Ada" in html and "https://cdn/ic.png" in html        # author + icon
    assert "User Info" in html                                   # title
    assert "ID" in html and "123" in html and "Created" in html  # fields
    assert "bleed" in html                                       # footer
    assert "https://cdn/img.png" in html                         # image
    assert "https://cdn/th.png" in html                          # thumbnail
    assert "border-left-color:#ff8800" in html                   # colour bar


def test_embed_html_avatar_card_without_title(dash):
    web, bot, guild = dash
    e = _embed(author=types.SimpleNamespace(name="Ada avatar", icon_url=None, url=None),
               image=types.SimpleNamespace(url="https://cdn/av.png"))
    html = web._embed_html(e, guild, {})
    assert "Ada avatar" in html and "https://cdn/av.png" in html


def test_embed_html_empty_is_skipped(dash):
    web, bot, guild = dash
    assert web._embed_html(_embed(), guild, {}) == ""


def _dm_channel(uid, name, history):
    async def hist(limit=50, before=None):
        for m in history:
            yield m
    return types.SimpleNamespace(
        recipient=types.SimpleNamespace(id=uid, name=name, global_name=name.title(),
                                        display_avatar=types.SimpleNamespace(url=f"https://cdn/{uid}.png")),
        history=hist)


def test_dm_channels_filter_and_sort(dash):
    web, bot, guild = dash
    monkey = [_dm_channel(2, "bob", []), _dm_channel(1, "ada", []),
              types.SimpleNamespace(recipient=None)]   # non-DM channel ignored
    saved = web.bot
    web.bot = types.SimpleNamespace(private_channels=monkey)
    try:
        got = web._dm_channels()
    finally:
        web.bot = saved
    assert [c.recipient.id for c in got] == [1, 2]   # real DMs only, sorted by name (ada, bob)


async def test_dm_messages_render(dash):
    web, bot, guild = dash
    ch = _dm_channel(7, "ada", [
        _fake_message(1, 7, "Ada", "hey SYKE", 1_700_000_000),
        _fake_message(2, 999, "SYKE", "hey Ada", 1_700_000_050),
    ])
    html = await web._dm_messages_html(ch)
    assert "hey SYKE" in html and "hey Ada" in html


def test_install_permissions_requires_administrator():
    from syke.bot import INVITE_PERMISSIONS, install_permissions, missing_permissions
    import types as _t
    assert install_permissions().administrator is True
    no_admin = _t.SimpleNamespace(me=_t.SimpleNamespace(guild_permissions=discord.Permissions(send_messages=True)))
    assert "manage_roles" in missing_permissions(no_admin) and len(INVITE_PERMISSIONS) > 25
    admin = _t.SimpleNamespace(me=_t.SimpleNamespace(guild_permissions=discord.Permissions(administrator=True)))
    assert missing_permissions(admin) == []


def test_announce_body_excludes_owner_features():
    from syke.web import ANNOUNCE_BODY
    low = ANNOUNCE_BODY.lower()
    assert "dashboard" not in low and "owner" not in low   # never leak owner-only stuff
    assert "moderation" in low and "text toys" in low      # but does cover public features


async def test_search_jump_link_is_in_dashboard(dash):
    async with serving(dash) as (cl, web, bot, guild):
        guild.get_channel(10)._history = [_fake_message(500, 7, "Ada", "hello world here", 1_700_000_000)]
        cl.session.cookie_jar.update_cookies(_session_cookie())
        body = await (await cl.get(f"/g/{guild.id}/c/10?q=hello")).text()
        assert f"/g/{guild.id}/c/10?to=500" in body      # internal jump
        assert "Jump →" in body
        assert "discord.com/channels" not in body         # no external redirect


async def test_channel_jump_sets_target(dash):
    async with serving(dash) as (cl, web, bot, guild):
        guild.get_channel(10)._history = [_fake_message(600, 7, "Ada", "hi", 1_700_000_000)]
        cl.session.cookie_jar.update_cookies(_session_cookie())
        body = await (await cl.get(f"/g/{guild.id}/c/10?to=600")).text()
        assert "var JUMP='600';" in body


async def test_announce_posts_embed(dash):
    async with serving(dash) as (cl, web, bot, guild):
        cl.session.cookie_jar.update_cookies(_session_cookie())
        token = auth.csrf_token(SECRET, 42)
        resp = await cl.post(f"/g/{guild.id}/announce",
                             data={"cid": "10", "title": "Big news", "body": "we shipped stuff", "csrf": token},
                             allow_redirects=False)
        assert resp.status == 302
        kwargs = guild.get_channel(10).sent_kwargs[-1]
        em = kwargs.get("embed")
        assert em is not None and em.title == "Big news" and "we shipped stuff" in em.description


def _img_msg(mid, url):
    m = _fake_message(mid, 7, "Ada", "", 1_700_000_000 + mid)
    m.attachments = [types.SimpleNamespace(url=url, content_type="image/png", filename="a.png", size=1024)]
    return m


def test_media_tiles_show_sender_and_freeze_gifs(dash):
    web, bot, guild = dash
    # A plain image: normal <img> tile with the sender's name in the caption.
    png = _fake_message(1, 7, "Ada", "", 1_700_000_000)
    png.attachments = [types.SimpleNamespace(url="https://cdn/x.png", content_type="image/png",
                                             filename="x.png", size=2048)]
    tiles = web._media_tiles(png)
    assert len(tiles) == 1
    assert "<img src='https://cdn/x.png'" in tiles[0] and "class='tile gif'" not in tiles[0]
    assert "Ada" in tiles[0] and "capav" in tiles[0]        # sender name + avatar in caption
    # A GIF attachment: frozen first frame on a canvas (no autoplay), opens animated in the viewer.
    gif = _fake_message(2, 8, "Bo", "", 1_700_000_100)
    gif.attachments = [types.SimpleNamespace(url="https://cdn.discordapp.com/attachments/1/2/y.gif",
                                             content_type="image/gif", filename="y.gif", size=4096)]
    gtiles = web._media_tiles(gif)
    assert "class='tile gif'" in gtiles[0] and "GIF" in gtiles[0]
    assert "canvas class='giffreeze'" in gtiles[0] and "<video" not in gtiles[0]   # frozen, not animating
    assert "data-gif='https://media.discordapp.net/attachments/1/2/y.gif'" in gtiles[0]   # CORS-friendly paint src
    assert "data-lb='https://cdn.discordapp.com/attachments/1/2/y.gif'" in gtiles[0]       # viewer plays the gif


async def test_media_scan_pages_through_full_history(dash, monkeypatch):
    web, bot, guild = dash
    import syke.web as webmod
    monkeypatch.setattr(webmod, "MEDIA_SCAN", 2)      # tiny window to force paging
    ch = guild.get_channel(10)
    ch._history = [_img_msg(i, f"https://cdn/{i}.png") for i in (1, 2, 3, 4, 5)]
    tiles, oldest, done = await web._media_scan(ch)                 # newest window: 5,4
    assert len(tiles) == 2 and oldest == 4 and done is False
    tiles2, oldest2, done2 = await web._media_scan(ch, before=oldest)   # 3,2
    assert len(tiles2) == 2 and oldest2 == 2 and done2 is False
    tiles3, _, done3 = await web._media_scan(ch, before=oldest2)        # 1 (end)
    assert len(tiles3) == 1 and done3 is True                      # exhausted history


async def test_media_html_has_infinite_scroll_scaffold(dash):
    web, bot, guild = dash
    ch = guild.get_channel(10)
    ch._history = [_img_msg(1, "https://cdn/1.png")]
    html = await web._media_html(ch)
    assert "id='mediagrid'" in html and "data-oldest='1'" in html and "data-done='1'" in html
    assert "https://cdn/1.png" in html


async def test_media_page_endpoint_returns_json(dash):
    async with serving(dash) as (cl, web, bot, guild):
        guild.get_channel(10)._history = [_img_msg(1, "https://cdn/1.png")]
        cl.session.cookie_jar.update_cookies(_session_cookie())
        j = await (await cl.get(f"/g/{guild.id}/c/10/media/page")).json()
        assert "https://cdn/1.png" in j["tiles"] and j["done"] is True and j["oldest"] == 1


def test_memory_body_lists_gifs_and_stickers(dash):
    web, bot, guild = dash
    from syke.yap import Voice
    voice = Voice(chain=None, gifs=["https://tenor.com/view/a-gif-1", "https://tenor.com/view/b-gif-2"])
    g = types.SimpleNamespace(id=42, name="G",
                              stickers=[types.SimpleNamespace(id=5, name="wave", url="https://cdn/s.png")])
    req = types.SimpleNamespace(query={})
    html = web._memory_body(g, voice, 777, req)
    assert "GIFs (2)" in html and "tenor.com/view/a-gif-1" in html and "data-gif=" in html
    assert "class='tile gif'" in html                       # gifs are frozen posters, not autoplaying
    assert "class='rm'" in html and "memory/remove" in html  # each tile has a remove (✕) control
    assert "giflabel" in html                                # tenor view-links fall back to a label
    assert "Stickers (1)" in html and "https://cdn/s.png" in html and "wave" in html


def test_strip_body_shows_state_and_leaderboard(dash):
    web, bot, guild = dash
    from syke.economy import CONFIG_KEY
    req = types.SimpleNamespace(query={})
    # A fresh server: the Strip is open by default, with no wallets yet.
    html = web._strip_body(guild, req)
    assert "THE STRIP" in html and "OPEN" in html and "No wallets yet" in html
    # An admin closed it.
    bot.storage.update_config(guild.id, CONFIG_KEY, open=False)
    assert "CLOSED" in web._strip_body(guild, req)
    # Reopen it and seed two wallets.
    bot.storage.update_config(guild.id, CONFIG_KEY, open=True)
    bot.storage.econ_adjust(guild.id, 7, cash=900, chips=100)   # net 1000
    bot.storage.econ_adjust(guild.id, 8, cash=200)              # net 200
    html = web._strip_body(guild, req)
    assert "OPEN" in html and "Richest on the Strip" in html
    assert "1,000" in html                                      # top player's net worth
    assert html.index("/u/7") < html.index("/u/8")             # richer player ranked first


def test_gif_image_url_resolves_only_loadable_links():
    from syke.web import gif_image_url, gif_label
    assert gif_image_url("https://tenor.com/view/happy-dance-gif-12345") is None   # page link, not an image
    assert gif_image_url("https://media.tenor.com/abc/x.gif") == "https://media.tenor.com/abc/x.gif"
    assert gif_image_url("https://giphy.com/gifs/cat-aBcD123456") == \
        "https://media.giphy.com/media/aBcD123456/giphy.gif"
    assert gif_label("https://tenor.com/view/happy-dance-gif-12345") == "dance happy"


def test_dashboard_css_is_mobile_friendly():
    from syke.web import STYLE
    assert "@media(max-width:820px)" in STYLE            # phone breakpoint exists
    assert ".dc-burger" in STYLE and ".dc.show-side .dc-side" in STYLE  # slide-in channel drawer


def test_channel_header_has_drawer_toggle(dash):
    web, bot, guild = dash
    h = web._channel_header(guild, guild.get_channel(10), "chat")
    assert "dc-burger" in h and "show-side" in h          # hamburger toggles the sidebar


def test_hour_histogram_and_peak_window():
    from datetime import datetime, timezone

    from syke.web import hour_histogram, peak_window
    tz = timezone.utc
    t14 = datetime(2026, 1, 1, 14, 0, tzinfo=tz).timestamp()
    t15 = datetime(2026, 1, 1, 15, 0, tzinfo=tz).timestamp()
    h = hour_histogram([t14, t14, t15], tz)
    assert h[14] == 2 and h[15] == 1 and sum(h) == 3
    assert peak_window([0] * 24) is None
    pk = peak_window(h)
    assert pk is not None and pk[0] in (13, 14)


def test_join_clusters_groups_bursts():
    from syke.web import join_clusters
    joins = [
        (1, None, "", "", "", 100.0), (2, None, "", "", "", 110.0), (3, None, "", "", "", 150.0),
        (9, None, "", "", "", 5000.0),   # lone, far apart
    ]
    assert join_clusters(joins, window=60, min_size=3) == [[1, 2, 3]]
    assert join_clusters(joins, window=5, min_size=3) == []   # too strict a window


def test_activity_html_renders_heatmap(dash):
    web, bot, guild = dash
    from datetime import datetime, timezone
    base = datetime(2026, 1, 1, 14, 0, tzinfo=timezone.utc).timestamp()
    bot.storage.member_post_times = lambda gid, uid, limit=5000: [base] * 6
    html = web._activity_html(guild, 7)
    assert "Activity by hour" in html and "hbf" in html and "Most active" in html


def test_activity_html_empty_when_no_data(dash):
    web, bot, guild = dash
    bot.storage.member_post_times = lambda gid, uid, limit=5000: []
    assert web._activity_html(guild, 7) == ""


def test_alts_body_flags_new_accounts_bursts_and_inviters(dash):
    web, bot, _ = dash
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)

    def mem(uid, days, avatar=True):
        return types.SimpleNamespace(id=uid, bot=False, display_name=f"u{uid}",
                                     created_at=now - timedelta(days=days),
                                     avatar=(object() if avatar else None),
                                     display_avatar=types.SimpleNamespace(url=f"https://cdn/{uid}.png"))

    members = [mem(1, 2, avatar=False), mem(2, 5), mem(3, 1000)]
    g = types.SimpleNamespace(id=42, name="G", members=members,
                              get_member=lambda uid: next((m for m in members if m.id == uid), None))
    joins = [(10, 99, "Inv", "abc", "normal", 1000.0), (11, 99, "Inv", "abc", "normal", 1010.0),
             (12, 99, "Inv", "abc", "normal", 1020.0)]
    bot.storage.joins_all = lambda gid: joins
    html = web._alts_body(g)
    assert "Newest accounts" in html and "no avatar" in html       # u1 (2d, no avatar)
    assert "u2" in html and "u3" not in html                       # young flagged, 1000d-old account isn't
    assert "Join bursts" in html and "3 joined together" in html
    assert "Top inviters" in html and "Inv" in html


def _reaction(emoji, who, count=None):
    async def users_fn(limit=100):
        for u in who:
            yield u
    return types.SimpleNamespace(emoji=emoji, count=count if count is not None else len(who), users=users_fn)


def _reactor(uid, name):
    return types.SimpleNamespace(id=uid, display_name=name,
                                 display_avatar=types.SimpleNamespace(url=f"https://cdn/{uid}.png"))


async def test_reactions_html_lists_who_reacted(dash):
    web, bot, guild = dash
    custom = types.SimpleNamespace(id=5, url="https://cdn/emo.png", name="pepe")
    msg = types.SimpleNamespace(reactions=[
        _reaction("🔥", [_reactor(7, "Ada"), _reactor(8, "Bo")]),
        _reaction(custom, [_reactor(7, "Ada")], count=3),
    ])
    html = await web._reactions_html(guild, msg)
    assert "Ada" in html and "Bo" in html
    assert "/g/42/u/7" in html and "/g/42/u/8" in html   # reactors link to profiles
    assert "🔥" in html and "https://cdn/emo.png" in html  # unicode + custom emoji
    assert "+2 more" in html                              # count 3, one user shown


async def test_reactions_html_empty(dash):
    web, bot, guild = dash
    html = await web._reactions_html(guild, types.SimpleNamespace(reactions=[]))
    assert "No reactions" in html


def test_one_message_reactions_are_clickable(dash):
    web, bot, guild = dash
    m = _fake_message(201, 7, "Ada", "hi", 1_700_000_000)
    m.guild = guild
    m.reactions = [_reaction("🔥", [], count=4)]
    html = web._one_message(m, None)
    assert "rx rxc" in html and "class='rxs'" in html and "See who reacted" in html


def test_rough_age():
    from datetime import datetime, timedelta, timezone

    from syke.web import rough_age
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    assert rough_age(now - timedelta(hours=3), now) == "today"
    assert rough_age(now - timedelta(days=5), now) == "5 days"
    assert rough_age(now - timedelta(days=60), now) == "2 months"
    assert rough_age(now - timedelta(days=800), now).startswith("2y")
    assert rough_age(None, now) == "—"


def test_intel_html_surfaces_badges_perms_and_new_account(dash):
    web, bot, guild = dash
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    created = now - timedelta(days=3)   # fresh account
    pf = types.SimpleNamespace(all=lambda: [types.SimpleNamespace(name="active_developer"),
                                            types.SimpleNamespace(name="early_supporter")])
    perms = types.SimpleNamespace(administrator=True)   # other KEY_PERMS default False via getattr
    member = types.SimpleNamespace(public_flags=pf, bot=False, guild_permissions=perms, premium_since=None)
    html = web._intel_html(guild, 7, member, created, now)
    assert "less than 14 days" in html
    assert "Active Developer" in html and "Early Supporter" in html
    assert "Administrator" in html
    assert "Also in" not in html        # bot shares no other server in this fixture


def _voice_member(uid, name, **vstate):
    voice = types.SimpleNamespace(mute=False, self_mute=False, deaf=False, self_deaf=False,
                                  self_stream=False, self_video=False)
    for k, v in vstate.items():
        setattr(voice, k, v)
    return types.SimpleNamespace(
        id=uid, display_name=name, voice=voice,
        display_avatar=types.SimpleNamespace(url=f"https://cdn/{uid}.png"))


def test_voice_block_lists_members_with_mute_state(dash):
    web, bot, guild = dash
    vc = types.SimpleNamespace(id=55, name="General Voice", members=[
        _voice_member(1, "Ada", self_mute=True),
        _voice_member(2, "Bo", self_deaf=True),
        _voice_member(3, "Cy", self_stream=True),
        _voice_member(4, "Di"),  # connected, unmuted
    ])
    html = web._voice_block(guild, vc)
    assert "General Voice" in html and ">4<" in html            # name + member count
    assert "Ada" in html and "Bo" in html and "Di" in html      # everyone shown
    assert "Muted" in html and "Deafened" in html and "LIVE" in html
    assert "/g/42/u/1" in html                                   # clickable to profile
    assert html.count("vc-m") >= 4                               # a row each


def test_voice_block_empty_channel_has_no_member_list(dash):
    web, bot, guild = dash
    vc = types.SimpleNamespace(id=56, name="AFK", members=[])
    html = web._voice_block(guild, vc)
    assert "AFK" in html and "vc-members" not in html


def _reply_to(msg, target_id, resolved=None):
    msg.reference = types.SimpleNamespace(message_id=target_id, resolved=resolved)
    return msg


async def test_reply_preview_shows_referenced_message(dash):
    async with serving(dash) as (cl, web, bot, guild):
        ch = guild.get_channel(10)
        orig = _fake_message(200, 7, "Ada", "the original question", 1_700_000_000)
        reply = _reply_to(_fake_message(201, 8, "Bob", "here is the answer", 1_700_000_050), 200)
        deleted = _reply_to(_fake_message(202, 8, "Bob", "answering a ghost", 1_700_000_060), 999)
        ch._history = [orig, reply, deleted]
        cl.session.cookie_jar.update_cookies(_session_cookie())
        body = await (await cl.get(f"/g/{guild.id}/c/10/messages")).text()
        # The reply points at the original and shows its author + a snippet.
        assert "data-jump='200'" in body
        assert "the original question" in body
        assert "Ada" in body
        # A reply to a message we can't resolve says so instead of crashing.
        assert "Original message was deleted" in body


async def test_resolve_refs_fetches_offpage_targets(dash):
    web, bot, guild = dash
    ch = guild.get_channel(10)
    orig = _fake_message(300, 7, "Ada", "older message", 1_700_000_000)
    reply = _reply_to(_fake_message(301, 8, "Bob", "reply", 1_700_000_050), 300)
    ch._history = [orig]  # original is fetchable but NOT in the page batch
    refs, deleted = await web._resolve_refs(ch, [reply])
    assert 300 in refs and refs[300].id == 300
    # A resolved payload is used directly without any fetch.
    reply2 = _reply_to(_fake_message(303, 8, "Bob", "r2", 1_700_000_060), 302, resolved=orig)
    refs2, _ = await web._resolve_refs(ch, [reply2])
    assert refs2[302].id == 300
    # A reply to a truly missing message is reported as deleted, not fetched forever.
    reply3 = _reply_to(_fake_message(305, 8, "Bob", "r3", 1_700_000_070), 999999)
    _, gone = await web._resolve_refs(ch, [reply3])
    assert 999999 in gone


async def test_channel_messages_endpoint(dash):
    async with serving(dash) as (cl, web, bot, guild):
        cl.session.cookie_jar.update_cookies(_session_cookie())
        resp = await cl.get(f"/g/{guild.id}/c/10/messages")
        assert resp.status == 200
        # Anonymous is refused.
        cl.session.cookie_jar.clear()
        resp = await cl.get(f"/g/{guild.id}/c/10/messages", allow_redirects=False)
        assert resp.status == 403


async def test_sidebar_has_search_and_media_tab(dash):
    async with serving(dash) as (cl, web, bot, guild):
        cl.session.cookie_jar.update_cookies(_session_cookie())
        body = await (await cl.get(f"/g/{guild.id}/c/10")).text()
        assert "id='chsearch'" in body and "id='chlist'" in body   # channel search box
        assert "/c/10/media" in body and ">Media<" in body          # media tab
        assert "chsearch" in body


async def test_media_endpoint(dash):
    async with serving(dash) as (cl, web, bot, guild):
        cl.session.cookie_jar.update_cookies(_session_cookie())
        resp = await cl.get(f"/g/{guild.id}/c/10/media")
        assert resp.status == 200
        assert "media-grid" in (await resp.text()) or "No media" in (await resp.text())


async def test_channel_message_search(dash):
    async with serving(dash) as (cl, web, bot, guild):
        bot.storage.track(guild.id, 10)
        now = 1_700_000_000.0
        bot.storage.add_corpus(guild.id, [
            (1001, 10, 7, "the quick brown fox jumps", now, "Ada", 0, 0),
            (1002, 10, 7, "nothing to see here", now + 1, "Ada", 0, 0),
            (1003, 10, 8, "another FOX appeared", now + 2, "Bo", 0, 0),
        ])
        cl.session.cookie_jar.update_cookies(_session_cookie())
        body = await (await cl.get(f"/g/{guild.id}/c/10?q=fox")).text()
        assert "2 results for" in body
        assert "<mark>" in body                    # highlighted match
        assert "quick brown" in body and "another" in body
        assert "nothing to see" not in body
        assert f"/g/{guild.id}/c/10?to=1001" in body   # in-dashboard jump link
        # value prefilled in the search box, poll disabled
        assert "value='fox'" in body and "setInterval(poll" not in body


def test_storage_search_escapes_wildcards(cog):
    now = 1.0
    cog.bot.storage.add_corpus(42, [
        (1, 5, 7, "100% sure about this", now, "Ada", 0, 0),
        (2, 5, 7, "fifty percent maybe", now + 1, "Ada", 0, 0),
    ])
    hits = cog.bot.storage.search_channel(42, 5, "100%")
    assert len(hits) == 1 and hits[0][0] == 1
    assert cog.bot.storage.search_channel(42, 5, "") == []


def test_attachment_previews_render_inline(dash):
    import types
    from datetime import datetime, timezone
    web = dash[0]
    def att(ct, url, name, size=1000):
        return types.SimpleNamespace(content_type=ct, url=url, filename=name, size=size)
    def emb(**k):
        base = dict(type="rich", url=None, title=None, description=None,
                    image=types.SimpleNamespace(url=None), thumbnail=types.SimpleNamespace(url=None),
                    video=types.SimpleNamespace(url=None))
        base.update(k)
        return types.SimpleNamespace(**base)
    author = types.SimpleNamespace(id=1, display_name="Ada", bot=False,
        display_avatar=types.SimpleNamespace(url="https://cdn/a.png"), colour=types.SimpleNamespace(value=0))
    m = types.SimpleNamespace(id=9, author=author, clean_content="", content="", guild=None, stickers=[], created_at=datetime(2026,11,13,tzinfo=timezone.utc),
        reference=None, reactions=[],
        attachments=[att("image/png","https://cdn/i.png","p.png"), att("video/mp4","https://cdn/v.mp4","v.mp4"),
                     att("audio/mpeg","https://cdn/s.mp3","s.mp3"), att("application/pdf","https://cdn/d.pdf","doc.pdf")],
        embeds=[emb(type="gifv", video=types.SimpleNamespace(url="https://cdn/g.mp4")),
                emb(title="Hello", image=types.SimpleNamespace(url="https://cdn/e.png"))])
    html = web._one_message(m, None)
    assert "att-media" in html and "src='https://cdn/v.mp4'" in html   # inline video
    assert "<audio" in html and "s.mp3" in html                        # inline audio
    assert "att-file" in html and "doc.pdf" in html                    # file card
    assert "emb-img" in html and "https://cdn/e.png" in html           # embed image
    assert "autoplay loop muted" in html and "https://cdn/g.mp4" in html  # gif as video


async def test_member_profile_page(dash):
    async with serving(dash) as (cl, web, bot, guild):
        bot.storage.add_corpus(guild.id, [
            (1, 10, 7, "hello world one", 1_700_000_000.0, "user7", 0, 0),
            (2, 10, 7, "hello world two", 1_700_000_100.0, "user7", 0, 0),
        ])
        bot.storage.add_case(guild.id, 7, 2, "warn", "being rude")
        cl.session.cookie_jar.update_cookies(_session_cookie())
        body = await (await cl.get(f"/g/{guild.id}/u/7")).text()
        assert "prof-top" in body                    # profile header
        assert "Stored messages" in body and "2" in body
        assert "Moderation history" in body and "being rude" in body
        assert f"action='/g/{guild.id}/mod'" in body  # quick actions prefilled
        assert "value='7'" in body


async def test_chat_has_member_list_and_clickable_authors(dash):
    async with serving(dash) as (cl, web, bot, guild):
        cl.session.cookie_jar.update_cookies(_session_cookie())
        body = await (await cl.get(f"/g/{guild.id}/c/10")).text()
        assert "dc-members" in body                   # right-hand member column
        assert f"/g/{guild.id}/u/7" in body           # member row links to profile


async def test_emoji_gallery(dash):
    import types
    async with serving(dash) as (cl, web, bot, guild):
        guild.emojis = [types.SimpleNamespace(name="pepe", url="https://cdn/e1.png", animated=False),
                        types.SimpleNamespace(name="dance", url="https://cdn/e2.gif", animated=True)]
        guild.stickers = []
        cl.session.cookie_jar.update_cookies(_session_cookie())
        body = await (await cl.get(f"/g/{guild.id}/emojis")).text()
        assert "Emojis (2)" in body
        assert ":pepe:" in body and ":dance:" in body and "GIF" in body
        assert "https://cdn/e1.png" in body
        # linked from the server page
        page = await (await cl.get(f"/g/{guild.id}")).text()
        assert f"/g/{guild.id}/emojis" in page


def test_inline_emoji_mentions_and_stickers(dash):
    import types
    from datetime import datetime, timezone
    web = dash[0]
    guild = types.SimpleNamespace(id=42,
        get_member=lambda i: types.SimpleNamespace(display_name="Ada") if i == 7 else None,
        get_channel=lambda i: types.SimpleNamespace(name="general") if i == 10 else None,
        get_role=lambda i: None)
    author = types.SimpleNamespace(id=1, display_name="Bo", bot=False,
        display_avatar=types.SimpleNamespace(url="x"), colour=types.SimpleNamespace(value=0))
    react = types.SimpleNamespace(id=9, url="https://cdn/r.png", name="pepe")
    m = types.SimpleNamespace(id=5, guild=guild, author=author,
        content="yo <:pog:123> <@7> see <#10>", clean_content="",
        created_at=datetime(2026, 11, 13, tzinfo=timezone.utc), reference=None,
        attachments=[], embeds=[], stickers=[types.SimpleNamespace(name="catjam", url="https://cdn/s.png")],
        reactions=[types.SimpleNamespace(emoji=react, count=3)])
    html = web._one_message(m, None)
    assert "cdn.discordapp.com/emojis/123.png" in html     # custom emoji inline
    assert "class='mention'>@Ada" in html                  # user mention chip
    assert "class='mention'>#general" in html              # channel mention chip
    assert "class='sticker'" in html and "https://cdn/s.png" in html  # sticker image
    assert "class='ie' src='https://cdn/r.png'" in html    # custom-emoji reaction as image


async def test_live_websocket_pushes_messages(dash):
    import types
    from datetime import datetime, timezone
    async with serving(dash) as (cl, web, bot, guild):
        cl.session.cookie_jar.update_cookies(_session_cookie())
        ws = await cl.ws_connect(f"/g/{guild.id}/c/10/ws")
        ch = guild.get_channel(10)
        author = types.SimpleNamespace(id=7, display_name="Ada", bot=False,
            display_avatar=types.SimpleNamespace(url="a"), colour=types.SimpleNamespace(value=0))
        msg = types.SimpleNamespace(id=777, guild=guild, channel=ch, author=author, content="live now",
            clean_content="live now", created_at=datetime(2026, 11, 13, tzinfo=timezone.utc),
            reference=None, attachments=[], embeds=[], stickers=[], reactions=[])
        await web.live.on_message(msg)
        data = await asyncio.wait_for(ws.receive_json(), timeout=2)
        assert data["t"] == "new" and data["mid"] == "777" and "live now" in data["html"]
        await web.live.on_raw_message_delete(types.SimpleNamespace(guild_id=guild.id, channel_id=10, message_id=777))
        gone = await asyncio.wait_for(ws.receive_json(), timeout=2)
        assert gone["t"] == "del" and gone["mid"] == "777"
        await ws.close()


async def test_websocket_requires_login(dash):
    async with serving(dash) as (cl, web, bot, guild):
        try:
            ws = await cl.ws_connect(f"/g/{guild.id}/c/10/ws")
            await ws.close()
            assert False, "should have refused"
        except Exception:
            pass


def test_mentions_resolve_without_members_intent(dash):
    import types
    from datetime import datetime, timezone
    web = dash[0]
    # guild cache is empty (Members intent off) — name must come from the message payload.
    guild = types.SimpleNamespace(id=42, get_member=lambda i: None, get_channel=lambda i: None,
                                  get_role=lambda i: None)
    author = types.SimpleNamespace(id=1, display_name="Bo", bot=False,
        display_avatar=types.SimpleNamespace(url="x"), colour=types.SimpleNamespace(value=0))
    pinged = types.SimpleNamespace(id=999, display_name="CoolGuy", name="coolguy")
    m = types.SimpleNamespace(id=5, guild=guild, author=author, content="yo <@999> look",
        clean_content="", created_at=datetime(2026, 11, 13, tzinfo=timezone.utc), reference=None,
        attachments=[], embeds=[], stickers=[], reactions=[],
        mentions=[pinged], channel_mentions=[], role_mentions=[])
    html = web._one_message(m, None)
    assert "@CoolGuy" in html
    assert ">@999<" not in html   # the raw id is not shown as the mention


def test_html_escaping_blocks_injection():
    assert esc("<script>alert(1)</script>") == "&lt;script&gt;alert(1)&lt;/script&gt;"


async def _noop():
    return None


# Every DM, not just the ones Discord has open this session

def test_dm_messages_are_recorded_both_ways(dash):
    web, bot, guild = dash
    bot._connection.user = types.SimpleNamespace(id=999, name="SYKE")
    ada = types.SimpleNamespace(id=7, name="ada", global_name="Ada", bot=False)
    when = types.SimpleNamespace(timestamp=lambda: 1_700_000_000)
    bot.note_dm(types.SimpleNamespace(author=ada, channel=types.SimpleNamespace(recipient=ada), created_at=when))
    syke = types.SimpleNamespace(id=999, name="SYKE", bot=True)
    later = types.SimpleNamespace(timestamp=lambda: 1_700_000_500)
    bot.note_dm(types.SimpleNamespace(author=syke, channel=types.SimpleNamespace(recipient=ada), created_at=later))
    other_bot = types.SimpleNamespace(id=5, name="otherbot", bot=True)
    bot.note_dm(types.SimpleNamespace(author=other_bot, channel=types.SimpleNamespace(recipient=other_bot),
                                      created_at=when))
    assert bot.storage.dm_contacts() == [(7, "Ada", 1_700_000_000, 1_700_000_500, 2)]


async def test_dm_list_survives_restarts_and_opens_any_dm(dash, monkeypatch):
    async with serving(dash) as (cl, web, bot, guild):
        cl.session.cookie_jar.update_cookies(_session_cookie())
        bot.storage.note_dm(7, "Ada", 1_700_000_000)                  # recorded before a restart
        bob = _dm_channel(8, "bob", [])
        monkeypatch.setattr(web, "_dm_channels", lambda: [bob])      # open this session
        body = await (await cl.get("/dms")).text()
        assert "Ada" in body and "Bob" in body and "href='/dm/7'" in body and "Find older DMs" not in body
        ada_dm = _dm_channel(7, "ada", [_fake_message(1, 7, "Ada", "hey SYKE", 1_700_000_000)])

        async def fetch_user(uid):
            return types.SimpleNamespace(id=uid, dm_channel=ada_dm, bot=False)

        monkeypatch.setattr(bot, "fetch_user", fetch_user)
        monkeypatch.setattr(bot, "get_user", lambda uid: None)        # not cached after the restart
        resp = await cl.get("/dm/7")
        assert resp.status == 200 and "hey SYKE" in await resp.text()


def test_no_mass_dm_search(dash):
    web, bot, guild = dash
    assert not hasattr(web, "_scan_dms") and not hasattr(web, "dms_scan")   # removed: looked like a spam bot



async def test_privacy_and_terms_are_public(dash):
    async with serving(dash) as (cl, web, bot, guild):
        for path, words in (("/privacy", ("What SYKE collects", "optout", "OpenAI", "never in DMs")),
                            ("/terms", ("Terms of Service", "Coins aren't money", "/privacy"))):
            resp = await cl.get(path)                       # no login needed
            body = await resp.text()
            assert resp.status == 200 and all(w in body for w in words), path
        assert "/privacy" in await (await cl.get("/")).text()
        web.bot.settings = __import__("dataclasses").replace(web.bot.settings, contact="help@syke.gg")
        assert "mailto:help@syke.gg" in await (await cl.get("/privacy")).text()


# The chat viewer: markdown, message actions, replies as SYKE and the DM view.

def test_render_content_does_discord_markdown_safely():
    from syke.web import render_content as r
    out = r("**b** *i* __u__ ~~s~~ ||sp|| `c *x*` snake_case_word", None)
    assert ("<strong>b</strong>" in out and "<em>i</em>" in out and "<u>u</u>" in out and "<s>s</s>" in out
            and "class='spoiler'" in out and "<code class='ic'>c *x*</code>" in out and "snake_case_word" in out)
    assert r("> one\n> two\nafter", None) == "<div class='bq'>one\ntwo</div>after"
    assert "class='h1'" in r("# Title", None) and "class='subtext'" in r("-# small", None)
    assert "class='li'" in r("- item", None)
    block = r("```py\n<b>x</b>\n```\nok", None)
    assert "<pre class='cb' data-lang='py'><code>&lt;b&gt;x&lt;/b&gt;</code></pre>ok" == block
    links = r("see https://a.com/x_y. and [site](https://b.com) <https://c.com>", None)
    assert links.count("<a class='lnk'") == 3 and "href='https://a.com/x_y'" in links and ">site</a>" in links
    assert "data-dts='1700000000' data-f='R'" in r("<t:1700000000:R>", None)
    assert r("<img src=x onerror=alert(1)> & 'q'", None) == "&lt;img src=x onerror=alert(1)&gt; &amp; &#x27;q&#x27;"
    assert "<a" not in r("[x](javascript:alert(1))", None)          # only http(s) links become links
    one_line = r("> quoted\n```\ncode\n```", None, inline=True)
    assert "<div" not in one_line and "<pre" not in one_line and "<code class='ic'>code</code>" in one_line


def test_messages_carry_actions_and_grouped_times(dash):
    web, bot, guild = dash
    a = _fake_message(1, 7, "Ada", "first", 1_700_000_000)
    b = _fake_message(2, 7, "Ada", "second", 1_700_000_030)
    a.channel = b.channel = types.SimpleNamespace(id=10)
    first, second = web._one_message(a, None), web._one_message(b, a)
    assert "data-act='reply'" in first and "data-act='id'" in first and "data-uid='7'" in first
    assert "discord.com/channels/@me/10/1" in first                    # no guild: a DM link
    assert "class='m grouped'" in second and "class='gts'" in second and "<img" not in second.split("acts")[0]


async def test_channel_page_has_reply_box_jump_pill_and_shared_script(dash):
    async with serving(dash) as (cl, web, bot, guild):
        guild.get_channel(10)._history = [_fake_message(100, 7, "Ada", "hi", 1_700_000_000)]
        cl.session.cookie_jar.update_cookies(_session_cookie())
        page = await (await cl.get(f"/g/{guild.id}/c/10")).text()
        assert "id='sayform'" in page and "name='reply_to'" in page and "id='replybar'" in page
        assert "id='jumpnow'" in page and "function seps()" in page and "data-act" in page
        assert "Members — " not in page or page.count("Members — ") == 1


async def test_reply_as_syke_sends_a_reference(dash):
    async with serving(dash) as (cl, web, bot, guild):
        cl.session.cookie_jar.update_cookies(_session_cookie())
        token = auth.csrf_token(SECRET, 42)
        await cl.post(f"/g/{guild.id}/c/10/say", data={"content": "fr", "csrf": token, "reply_to": "555",
                                                       "ping": "1"}, allow_redirects=False)
        kw = guild.get_channel(10).sent_kwargs[-1]
        assert kw["reference"].message_id == 555 and kw["allowed_mentions"].replied_user is True
        await cl.post(f"/g/{guild.id}/c/10/say", data={"content": "plain", "csrf": token, "reply_to": ""},
                      allow_redirects=False)
        kw = guild.get_channel(10).sent_kwargs[-1]
        assert kw["reference"] is None and kw["allowed_mentions"].replied_user is False


async def test_dm_view_pages_back_and_polls_forward(dash):
    history = [_fake_message(i, 7 if i % 2 else 999, "Ada" if i % 2 else "SYKE", f"line {i}",
                             1_700_000_000 + i * 60) for i in range(1, 9)]

    async def hist(limit=50, before=None, after=None):
        msgs = list(history)
        if before is not None:
            msgs = [m for m in msgs if m.id < before.id]
        if after is not None:
            msgs = [m for m in msgs if m.id > after.id]
        for m in sorted(msgs, key=lambda m: m.id, reverse=True)[:limit]:
            yield m
    ch = _dm_channel(7, "ada", history)
    ch.history = hist
    async with serving(dash) as (cl, web, bot, guild):
        type(bot).private_channels = property(lambda self: [ch])
        try:
            assert (await cl.get("/dm/7/messages?before=5", allow_redirects=False)).status == 302   # login first
            cl.session.cookie_jar.update_cookies(_session_cookie())
            page = await (await cl.get("/dm/7")).text()
            assert "line 8" in page and "id='jumpnow'" in page and "messages?after=" in page
            older = await (await cl.get("/dm/7/messages?before=5")).text()
            assert "line 4" in older and "line 5" not in older
            newer = await (await cl.get("/dm/7/messages?after=6")).text()
            assert "line 7" in newer and "line 6" not in newer
            assert (await cl.get("/dm/7/messages")).status == 400
        finally:
            del type(bot).private_channels


async def test_jump_to_a_message_keeps_its_full_id(dash):
    # Discord IDs (19 digits) don't fit a JavaScript number: written as one, 1548144080700800400 turns into
    # ...800000 in the browser, the message isn't found and the page lands at the bottom instead.
    target = 1548144080700800400
    async with serving(dash) as (cl, web, bot, guild):
        guild.get_channel(10)._history = [_fake_message(target, 7, "Ada", "found me", 1_700_000_000)]
        cl.session.cookie_jar.update_cookies(_session_cookie())
        page = await (await cl.get(f"/g/{guild.id}/c/10?to={target}")).text()
        assert f"var JUMP='{target}';" in page
        page = await (await cl.get(f"/g/{guild.id}/c/10")).text()
        assert "var JUMP=null;" in page


# Discord-style search: quoted phrases, AND terms, pinned:/on:, server-wide scope, sort and paging.

def test_parse_search_phrases_and_new_operators():
    from syke.web import parse_search
    f = parse_search('"exact phrase" loose words pinned:true on:2025-06-01')
    assert "exact phrase" in f.terms and "loose" in f.terms and "words" in f.terms
    assert f.pinned is True
    assert f.after is not None and f.before == f.after + 86400   # a single calendar day
    assert f.structural                                           # pinned: forces a live scan
    g = parse_search("just two words")
    assert g.terms == ["just", "two", "words"] and not g.structural
    assert parse_search("pinned:false").pinned is False
    assert parse_search("").empty and not parse_search("hi").empty


def test_message_matches_and_terms_and_pinned():
    from syke.web import message_matches, parse_search
    m = _smsg(content="the quick brown fox", ts=1_700_000_000)
    assert message_matches(m, parse_search("quick fox"))         # AND: both present, any order
    assert not message_matches(m, parse_search("quick zebra"))   # one missing -> no match
    assert message_matches(m, parse_search('"quick brown"'))     # phrase present
    assert not message_matches(m, parse_search('"brown quick"')) # phrase not contiguous
    pinned = _smsg(content="rules", ts=1_700_000_000)
    pinned.pinned = True
    assert message_matches(pinned, parse_search("pinned:true"))
    assert not message_matches(_smsg(content="x"), parse_search("pinned:true"))


async def test_search_is_server_wide_by_default(dash):
    async with serving(dash) as (cl, web, bot, guild):
        memes = Channel(12, "memes")
        memes.guild = guild
        guild.text_channels.append(memes)
        guild.channels = list(guild.text_channels)
        now = 1_700_000_000.0
        bot.storage.add_corpus(guild.id, [
            (2001, 10, 7, "fox in general", now, "Ada", 0, 0),
            (2002, 12, 8, "fox in memes", now + 1, "Bo", 0, 0),
        ])
        cl.session.cookie_jar.update_cookies(_session_cookie())
        body = await (await cl.get(f"/g/{guild.id}/c/10?q=fox")).text()
        assert "across the server" in body
        assert "#general" in body and "#memes" in body              # both channels represented
        assert f"/g/{guild.id}/c/12?to=2002" in body                # jump targets the right channel
        # "This channel" keeps it local
        here = await (await cl.get(f"/g/{guild.id}/c/10?q=fox&here=1")).text()
        assert "in this channel" in here and "#memes" not in here


async def test_search_sort_and_pagination(dash):
    async with serving(dash) as (cl, web, bot, guild):
        now = 1_700_000_000.0
        bot.storage.add_corpus(guild.id, [
            (3000 + i, 10, 7, f"needle number {i}", now + i, "Ada", 0, 0) for i in range(30)])
        cl.session.cookie_jar.update_cookies(_session_cookie())
        page1 = await (await cl.get(f"/g/{guild.id}/c/10?q=needle")).text()
        assert "30 results for" in page1
        assert "number 29" in page1 and "number 0" not in page1       # newest first, 25 shown
        assert "Load more (5 left)" in page1
        page2 = await (await cl.get(f"/g/{guild.id}/c/10?q=needle&skip=25")).text()
        assert "number 0" in page2
        oldest = await (await cl.get(f"/g/{guild.id}/c/10?q=needle&sort=old")).text()
        assert "number 0" in oldest and "number 29" not in oldest     # oldest first


async def test_search_box_has_filter_chips_and_scope_toggle(dash):
    async with serving(dash) as (cl, web, bot, guild):
        cl.session.cookie_jar.update_cookies(_session_cookie())
        body = await (await cl.get(f"/g/{guild.id}/c/10")).text()
        assert "class='srch-menu'" in body
        assert "data-op='has:image'" in body and "data-op='pinned:true'" in body
        assert "name='here'" in body


async def test_search_date_and_mentions_use_the_corpus(dash):
    async with serving(dash) as (cl, web, bot, guild):
        jan = 1_700_000_000.0
        bot.storage.add_corpus(guild.id, [
            (5001, 10, 7, "budget talk last year", jan, "Ada", 0, 0),
            (5002, 10, 7, "budget talk this week", jan + 400 * 86_400, "Ada", 0, 0),
            (5003, 10, 8, "hey <@7> about the budget", jan + 401 * 86_400, "Bo", 0, 0),
        ])
        cl.session.cookie_jar.update_cookies(_session_cookie())
        # a date-bounded keyword search returns the full corpus match, with no "partial" live-scan note
        early = await (await cl.get(f"/g/{guild.id}/c/10",
                                    params={"q": "budget before:2024-01-01"})).text()
        assert "1 result" in early                       # only the pre-2024 message, from the corpus
        assert "talk last year" in early and "this week" not in early   # "budget" itself is highlighted
        assert "results may be partial" not in early
        # mentions:@id finds the ping via the stored raw text, also from the corpus
        pinged = await (await cl.get(f"/g/{guild.id}/c/10",
                                     params={"q": "mentions:<@7>"})).text()
        assert "about the budget" in pinged and "results may be partial" not in pinged


async def test_search_date_live_scan_reaches_old_messages(dash):
    # A channel whose old messages were never stored (e.g. a bot #logs channel): in:#logs before:DATE must
    # still find them by fetching the slice before that date, not just the newest messages.
    async with serving(dash) as (cl, web, bot, guild):
        ch = guild.get_channel(10)
        old = _fake_message(100, 7, "LogBot", "role given long ago", 1_690_000_000)      # 2023-07
        recent = _fake_message(900, 7, "LogBot", "role given yesterday", 1_764_000_000)   # 2025-11
        ch._history = [old, recent]
        cl.session.cookie_jar.update_cookies(_session_cookie())
        body = await (await cl.get(f"/g/{guild.id}/c/10",
                                   params={"q": "in:<#10> before:2024-01-01", "here": "1"})).text()
        assert "role given long ago" in body and "yesterday" not in body


async def test_search_pinned_scans_live(dash):
    async with serving(dash) as (cl, web, bot, guild):
        ch = guild.get_channel(10)
        kept = _fake_message(4001, 7, "Ada", "read the rules", 1_700_000_000)
        kept.pinned = True
        normal = _fake_message(4002, 8, "Bo", "just chatting", 1_700_000_100)
        normal.pinned = False
        ch._history = [kept, normal]
        cl.session.cookie_jar.update_cookies(_session_cookie())
        body = await (await cl.get(f"/g/{guild.id}/c/10?q=pinned:true&here=1")).text()
        assert "read the rules" in body and "just chatting" not in body


def test_media_links_in_text_get_inline_previews():
    from syke.web import WebDashboard
    import types
    # A gif link pasted as text, plus a video link — both should preview inline.
    skip = WebDashboard._media_urls_shown(types.SimpleNamespace(attachments=[], embeds=[]))
    out = WebDashboard._media_in_text(
        "lol https://api-cdn.rule34.xxx/images/2141/abc.gif and https://x.com/clip.mp4", skip)
    assert len(out) == 2
    assert "<img src='https://api-cdn.rule34.xxx/images/2141/abc.gif'" in out[0]
    assert "<video" in out[1] and "clip.mp4" in out[1]
    # A signed Discord CDN link keeps its query string (needed to load).
    signed = "https://cdn.discordapp.com/attachments/1/2/STFU.gif?ex=abc&is=def&hm=99"
    out2 = WebDashboard._media_in_text(f"check {signed}", set())
    assert esc(signed) in out2[0] and "<img" in out2[0]   # query kept (HTML-escaped)
    # Non-media links are left alone.
    assert WebDashboard._media_in_text("see https://example.com/page", set()) == []


def test_media_preview_skips_what_is_already_shown():
    from syke.web import WebDashboard
    import types
    url = "https://cdn.discordapp.com/attachments/1/2/pic.gif"
    m = types.SimpleNamespace(
        attachments=[types.SimpleNamespace(url=url + "?ex=1", proxy_url=None)], embeds=[])
    skip = WebDashboard._media_urls_shown(m)
    # Same file already shown as an attachment -> no duplicate text preview.
    assert WebDashboard._media_in_text(f"here {url}?ex=1", skip) == []
    # An embed's image is skipped too.
    emb = types.SimpleNamespace(attachments=[], embeds=[types.SimpleNamespace(
        image=types.SimpleNamespace(url="https://img.site/a.png"), thumbnail=None, video=None, url=None)])
    assert WebDashboard._media_in_text("x https://img.site/a.png", WebDashboard._media_urls_shown(emb)) == []


def test_media_and_chat_images_open_in_the_lightbox(dash):
    web, bot, guild = dash
    img = types.SimpleNamespace(content_type="image/png", url="https://cdn/p.png", filename="p.png", size=1)
    assert "data-lb='https://cdn/p.png'" in web._attachment_html(img)
    assert "target='_blank'" not in web._attachment_html(img)        # opens in viewer, not a new tab
    out = web._media_in_text("look https://cdn/a.gif", set())
    assert "data-lb='https://cdn/a.gif'" in out[0]
    vid = _fake_message(9, 7, "Ada", "", 1_700_000_000)
    vid.attachments = [types.SimpleNamespace(url="https://cdn/v.mp4", content_type="video/mp4",
                                             filename="v.mp4", size=10)]
    assert "data-lb-type='video'" in web._media_tiles(vid)[0]


async def test_pages_include_the_lightbox_script(dash):
    async with serving(dash) as (cl, web, bot, guild):
        guild.get_channel(10)._history = [_fake_message(1, 7, "Ada", "hi", 1_700_000_000)]
        cl.session.cookie_jar.update_cookies(_session_cookie())
        for path in (f"/g/{guild.id}/c/10", f"/g/{guild.id}/c/10/media"):
            body = await (await cl.get(path)).text()
            assert ".lb-stage{" in body and "ArrowRight" in body


def test_embed_wraps_in_emb_main_and_renders_title_emoji(dash):
    web, bot, guild = dash
    field = types.SimpleNamespace(name="Given by", value="<@1408507539968229457>", inline=True)
    e = types.SimpleNamespace(
        author=None, url=None, title="<:roleGiven:1355563229593473197> Role Given",
        description="The <@&1355563229593473197> role was given to someone", fields=[field],
        video=None, image=None, thumbnail=None, type="rich", footer=None, timestamp=None,
        colour=types.SimpleNamespace(value=0x2ecc71))
    html = web._embed_html(e, guild, {})
    # One text column, not each part collapsing into its own sliver (the one-char-per-line bug).
    assert html.count("class='emb-main'") == 1 and html.index("emb-main") < html.index("Role Given")
    assert "<img class='ie'" in html                       # custom emoji in the title becomes an image
    assert "class='ed'" in html and "class='ef inline'" in html


def test_media_tiles_link_to_their_message_and_freeze_gifs(dash):
    web, bot, guild = dash
    m = _fake_message(55, 7, "Ada", "", 1_700_000_000)
    m.channel = types.SimpleNamespace(id=10)
    m.guild = types.SimpleNamespace(id=guild.id)
    m.attachments = [types.SimpleNamespace(url="https://cdn/p.png", content_type="image/png",
                                           filename="p.png", size=1)]
    tile = web._media_tiles(m)[0]
    assert f"/g/{guild.id}/c/10?to=55" in tile              # jump-to-message link
    assert "class='tilejump'" in tile and "data-lb-jump=" in tile   # jump button + viewer "go to message"


def test_search_matches_embeds_and_filenames():
    import tempfile
    from syke.storage import Storage
    st = Storage(tempfile.mktemp(suffix=".db"))
    st.track(1, 10)
    # human text message whose embed (not its content) holds the keyword
    st.add_corpus(1, [(100, 10, 7, "hello", 1_700_000_000.0, "Ada", 0, 0, 0, "hello Role Given special")])
    # a bot role-log: content empty, only an embed — never enters the main corpus
    st.add_searchable(1, 200, 10, 999, "LogBot", "", "Role Given the Pears Wife role was given", 1_700_000_100.0)
    # a caption-less media post indexed by its filename
    st.add_searchable(1, 300, 10, 8, "Bo", "", "cute_cat.gif", 1_700_000_200.0)
    found = lambda rows: sorted(r[0] for r in rows)
    assert found(st.search_guild(1, ["Role", "Given"], channel_ids=[10])) == [100, 200]
    assert found(st.search_guild(1, ["cat"], channel_ids=[10])) == [300]
    assert found(st.search_channel(1, 10, "role")) == [100, 200]
    # an embed-only result shows the embed text (not a blank), and SYKE never reads any of it
    bot_row = next(r for r in st.search_guild(1, ["Pears"], channel_ids=[10]) if r[0] == 200)
    assert "Pears Wife" in bot_row[4]
    assert sorted({a for a, _ in st.corpus(1)}) == [7]        # only the human author in SYKE's corpus


def test_authors_matching_suggests_posters_by_frequency():
    import tempfile
    from syke.storage import Storage
    st = Storage(tempfile.mktemp(suffix=".db"))
    st.track(1, 10)
    st.add_corpus(1, [(i, 10, 7, "hi", 1_700_000_000.0 + i, "Ada Lovelace", 0, 0) for i in range(5)])
    st.add_corpus(1, [(100 + i, 10, 8, "yo", 1_700_000_000.0 + i, "Adam", 0, 0) for i in range(2)])
    rows = st.authors_matching(1, "ada")
    assert [(aid, name) for aid, name, _ in rows] == [(7, "Ada Lovelace"), (8, "Adam")]   # busiest first
    assert rows[0][2] == 5
    assert st.authors_matching(1, "zzz") == []


async def test_search_suggest_endpoint(dash):
    async with serving(dash) as (cl, web, bot, guild):
        bot.storage.add_corpus(guild.id, [
            (900 + i, 10, 7, "hey", 1_700_000_000.0 + i, "Ada", 0, 0) for i in range(3)])
        cl.session.cookie_jar.update_cookies(_session_cookie())
        r = await cl.get(f"/g/{guild.id}/suggest", params={"f": "from", "q": "ad"})
        data = await r.json()
        assert data["items"] and data["items"][0]["value"] == "from:<@7>"
        assert data["items"][0]["label"] == "Ada" and "3 message" in data["items"][0]["sub"]
        # channel suggestions come from the live guild
        ch = await (await cl.get(f"/g/{guild.id}/suggest", params={"f": "in", "q": "gen"})).json()
        assert any(i["value"] == "in:<#10>" and i["label"] == "#general" for i in ch["items"])
        # a stranger gets nothing
        cl.session.cookie_jar.clear()
        assert (await cl.get(f"/g/{guild.id}/suggest", params={"f": "from", "q": "a"})).status in (302, 403)


def test_parse_search_quoted_filter_values():
    from syke.web import parse_search
    f = parse_search('from:"Ada Lovelace" mentions:<@7> in:<#10> cat')
    assert f.from_names == ["ada lovelace"]      # a display name with a space stays one token
    assert 7 in f.mention_ids and 10 in f.in_ids and f.terms == ["cat"]


def test_search_guild_date_range_and_mentions():
    import tempfile
    from syke.storage import Storage
    st = Storage(tempfile.mktemp(suffix=".db"))
    st.track(1, 10)
    jan = 1_700_000_000.0
    st.add_corpus(1, [
        (100, 10, 7, "old news here", jan, "Ada", 0, 0, 0, "old news here"),
        (200, 10, 7, "new news here", jan + 86_400, "Ada", 0, 0, 0, "new news here"),
        (300, 10, 8, "hey <@7> look at this news", jan + 2 * 86_400, "Bo", 0, 0, 0, "hey <@7> look at this news"),
        (400, 10, 8, "ping with bracket <@!7> news", jan + 3 * 86_400, "Bo", 0, 0, 0, "ping <@!7> news"),
    ])
    ids = lambda rows: sorted(r[0] for r in rows)
    # date range filters on stored created_at, no live scan needed
    assert ids(st.search_guild(1, ["news"], channel_ids=[10], after=jan + 1)) == [200, 300, 400]
    assert ids(st.search_guild(1, ["news"], channel_ids=[10], before=jan + 1)) == [100]
    assert ids(st.search_guild(1, ["news"], channel_ids=[10],
                               after=jan + 1, before=jan + 86_400 + 1)) == [200]
    # mentions: matches both <@id> and <@!id> in the stored raw text
    assert ids(st.search_guild(1, ["news"], channel_ids=[10], mention_ids=[7])) == [300, 400]
    assert ids(st.search_guild(1, [], channel_ids=[10], mention_ids=[7])) == [300, 400]


def test_to_msg_search_text_captures_embeds(dash):
    import types
    from syke.scanner import searchable_text
    msg = types.SimpleNamespace(
        content="check this", attachments=[types.SimpleNamespace(filename="meme.gif")],
        embeds=[types.SimpleNamespace(title="Role Given", description="given to Bob",
                                      author=None, footer=None,
                                      fields=[types.SimpleNamespace(name="By", value="Mod")])])
    text = searchable_text(msg)
    for part in ("check this", "meme.gif", "Role Given", "given to Bob", "By", "Mod"):
        assert part in text
