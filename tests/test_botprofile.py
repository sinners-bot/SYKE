"""Server admins can change SYKE's nickname and picture in their server only."""

import types

import discord
import pytest

from syke import botprofile
from syke.botprofile import BotProfile, safe_url, sniff_image

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def test_safe_url_blocks_internal_targets():
    assert safe_url("https://i.imgur.com/abc.png")
    assert safe_url("https://cdn.discordapp.com/attachments/1/2/a.gif")
    for bad in ("http://i.imgur.com/a.png",                 # not https
                "https://localhost/a.png", "https://127.0.0.1/a.png", "https://10.0.0.5/a.png",
                "https://169.254.169.254/latest/meta-data", "https://[::1]/a.png",
                "https://lavalink.railway.internal:2333/", "https://printer.local/x.png",
                "file:///etc/passwd", "https://nodot/a.png", "not a url"):
        assert not safe_url(bad), bad


def test_sniff_image_types():
    assert sniff_image(PNG) == "png"
    assert sniff_image(b"\xff\xd8\xff\xe0rest") == "jpeg"
    assert sniff_image(b"GIF89a....") == "gif"
    assert sniff_image(b"RIFF\x00\x00\x00\x00WEBPVP8 ") == "webp"
    assert sniff_image(b"<html>nope</html>") is None


class Perms:
    def __init__(self, **kw):
        self.administrator = False
        self.change_nickname = True
        self.__dict__.update(kw)


class Me:
    def __init__(self, perms=None):
        self.name, self.nick, self.guild_avatar, self.guild_banner = "SYKE", None, None, None
        self.guild_permissions = perms or Perms()
        self.display_avatar = types.SimpleNamespace(url="https://cdn.discordapp.com/avatars/1/a.png")
        self.edits = []

    @property
    def display_name(self):
        return self.nick or self.name

    async def edit(self, *, reason=None, **changes):
        self.edits.append(changes)
        if "nick" in changes:
            self.nick = changes["nick"]
        if "avatar" in changes:
            self.guild_avatar = "set" if changes["avatar"] else None
        if "banner" in changes:
            self.guild_banner = (types.SimpleNamespace(url="https://cdn.discordapp.com/banners/1/b.png")
                                 if changes["banner"] else None)
        return self


class Attachment:
    def __init__(self, data, size=None):
        self.data, self.size = data, size if size is not None else len(data)

    async def read(self):
        return self.data


class Typing:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


def _ctx(me, attachments=(), reference=None):
    replies = []

    async def reply(*a, **kw):
        replies.append(kw.get("embed"))

    ctx = types.SimpleNamespace(
        guild=types.SimpleNamespace(id=1, me=me), author=types.SimpleNamespace(id=9, __str__=lambda s: "admin"),
        message=types.SimpleNamespace(attachments=list(attachments), reference=reference),
        reply=reply, typing=lambda: Typing())
    return ctx, replies


class Store:
    def __init__(self):
        self.cfg = {}

    def get_config(self, gid, key):
        return dict(self.cfg.get((gid, key), {}))

    def update_config(self, gid, key, **changes):
        cur = self.cfg.setdefault((gid, key), {})
        for k, v in changes.items():
            if v is None:
                cur.pop(k, None)
            else:
                cur[k] = v


def _cog():
    return BotProfile(types.SimpleNamespace(prefix_for=lambda gid: "!", storage=Store()))


async def test_set_and_reset_nickname():
    cog, me = _cog(), Me()
    ctx, replies = _ctx(me)
    await cog.sp_name.callback(cog, ctx, name="Sykey")
    assert me.edits[-1] == {"nick": "Sykey"} and "Sykey" in replies[-1].description
    await cog.sp_name.callback(cog, ctx, name="reset")
    assert me.edits[-1] == {"nick": None} and me.nick is None


async def test_nickname_too_long_and_missing_permission():
    cog = _cog()
    me = Me()
    ctx, replies = _ctx(me)
    await cog.sp_name.callback(cog, ctx, name="x" * 33)
    assert not me.edits and "Too long" in replies[-1].title
    me2 = Me(Perms(change_nickname=False))
    ctx2, replies2 = _ctx(me2)
    await cog.sp_name.callback(cog, ctx2, name="Nope")
    assert not me2.edits and "Change Nickname" in replies2[-1].description


async def test_avatar_from_attachment_and_reset():
    cog, me = _cog(), Me()
    ctx, replies = _ctx(me, attachments=[Attachment(PNG)])
    await cog.sp_avatar.callback(cog, ctx)
    assert me.edits[-1] == {"avatar": PNG} and "Picture changed" in replies[-1].title
    ctx2, replies2 = _ctx(me)
    await cog.sp_avatar.callback(cog, ctx2, source="reset")
    assert me.edits[-1] == {"avatar": None} and "reset" in replies2[-1].title.lower()


async def test_avatar_rejects_non_images_and_bad_links(monkeypatch):
    cog, me = _cog(), Me()
    ctx, replies = _ctx(me, attachments=[Attachment(b"just text")])
    await cog.sp_avatar.callback(cog, ctx)
    assert not me.edits and "Not an image" in replies[-1].title
    ctx2, replies2 = _ctx(me)
    await cog.sp_avatar.callback(cog, ctx2, source="https://10.0.0.1/a.png")      # internal: refused, no fetch
    assert not me.edits and "isn't allowed" in replies2[-1].description


async def test_avatar_from_link(monkeypatch):
    cog, me = _cog(), Me()

    async def fake_fetch(url):
        assert url == "https://i.imgur.com/a.png"
        return PNG
    monkeypatch.setattr(botprofile, "fetch_image", fake_fetch)
    ctx, _ = _ctx(me)
    await cog.sp_avatar.callback(cog, ctx, source="<https://i.imgur.com/a.png>")
    assert me.edits[-1] == {"avatar": PNG}


async def test_avatar_from_replied_image():
    cog, me = _cog(), Me()
    ref_msg = discord.Message.__new__(discord.Message)
    ref_msg.attachments, ref_msg.embeds = [Attachment(PNG)], []
    ctx, _ = _ctx(me, reference=types.SimpleNamespace(resolved=ref_msg))
    await cog.sp_avatar.callback(cog, ctx)
    assert me.edits[-1] == {"avatar": PNG}


async def test_discord_rate_limit_is_explained():
    cog, me = _cog(), Me()

    async def limited(**kw):
        resp = types.SimpleNamespace(status=429, reason="Too Many Requests")
        raise discord.HTTPException(resp, "slow down")
    me.edit = limited
    ctx, replies = _ctx(me, attachments=[Attachment(PNG)])
    await cog.sp_avatar.callback(cog, ctx)
    assert "few minutes" in replies[-1].description


async def test_banner_from_attachment_and_reset():
    cog, me = _cog(), Me()
    ctx, replies = _ctx(me, attachments=[Attachment(b"GIF89a" + b"\x00" * 20)])
    await cog.sp_banner.callback(cog, ctx)
    assert me.edits[-1] == {"banner": b"GIF89a" + b"\x00" * 20}
    assert "Banner changed" in replies[-1].title and replies[-1].image.url.endswith("b.png")
    ctx2, replies2 = _ctx(me)
    await cog.sp_banner.callback(cog, ctx2, source="reset")
    assert me.edits[-1] == {"banner": None} and "reset" in replies2[-1].title.lower()


async def test_banner_hint_names_the_banner_command():
    cog, me = _cog(), Me()
    ctx, replies = _ctx(me)
    await cog.sp_banner.callback(cog, ctx)
    assert not me.edits and "serverprofile banner" in replies[-1].description


async def test_bio_set_shown_and_reset():
    cog, me = _cog(), Me()
    ctx, replies = _ctx(me)
    await cog.sp_bio.callback(cog, ctx, text="professional yapper")
    assert me.edits[-1] == {"bio": "professional yapper"} and "professional yapper" in replies[-1].description
    await cog.serverprofile.callback(cog, ctx)                      # status card remembers it
    assert "professional yapper" in replies[-1].description
    await cog.sp_bio.callback(cog, ctx, text="reset")
    assert me.edits[-1] == {"bio": None}
    await cog.serverprofile.callback(cog, ctx)
    assert "his normal bio" in replies[-1].description


async def test_bio_too_long():
    cog, me = _cog(), Me()
    ctx, replies = _ctx(me)
    await cog.sp_bio.callback(cog, ctx, text="x" * 191)
    assert not me.edits and "190" in replies[-1].description


async def test_reset_everything():
    cog, me = _cog(), Me()
    me.nick, me.guild_avatar = "Old", "set"
    ctx, replies = _ctx(me)
    await cog.sp_bio.callback(cog, ctx, text="hi")
    await cog.sp_reset.callback(cog, ctx)
    assert me.edits[-1] == {"avatar": None, "banner": None, "bio": None, "nick": None}
    assert "Back to normal" in replies[-1].title
    assert cog._saved_bio(1) is None
