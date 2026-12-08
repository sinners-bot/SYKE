"""Autothread and autodelete."""

import tempfile
import time
import types
from datetime import datetime, timezone

import discord
import pytest

from syke import autochannel
from syke.autochannel import AutoChannels, matches_mode, thread_name
from syke.storage import Storage

SYKE_ID = 1000


def _snowflake(ts: float) -> int:
    return discord.utils.time_snowflake(datetime.fromtimestamp(ts, tz=timezone.utc))


class Perms:
    def __init__(self, **kw):
        self.view_channel = self.create_public_threads = self.send_messages_in_threads = True
        self.manage_messages = self.read_message_history = True
        self.administrator = False
        self.__dict__.update(kw)


class Chan:
    def __init__(self, cid=10, perms=None):
        self.id, self.name, self.mention = cid, "media", f"<#{cid}>"
        self._perms = perms or Perms()
        self.deleted, self.bulk, self.history_msgs, self.pinned_ids = [], [], [], set()
        self.guild = None

    def permissions_for(self, who):
        return self._perms

    async def pins(self):
        return [types.SimpleNamespace(id=i) for i in self.pinned_ids]

    async def delete_messages(self, objs, reason=None):
        self.bulk.append([o.id for o in objs])

    def get_partial_message(self, mid):
        chan = self

        class P:
            async def delete(self):
                chan.deleted.append(mid)
        return P()

    async def history(self, limit=100, after=None, oldest_first=None):
        for m in self.history_msgs:
            if after is None or m.created_at > after:
                yield m


class Guild:
    def __init__(self, chan):
        self.id, self.chan = 1, chan
        chan.guild = self
        self.me = types.SimpleNamespace(guild_permissions=Perms())

    def get_channel(self, cid):
        return self.chan if cid == self.chan.id else None


def _msg(chan, mid=None, ts=None, author_bot=False, content="hello there", pinned=False, attachments=(),
         author_id=7, mtype=discord.MessageType.default, webhook_id=None):
    ts = time.time() if ts is None else ts
    threads = []

    async def create_thread(name, auto_archive_duration, reason=None):
        threads.append((name, auto_archive_duration))
    m = types.SimpleNamespace(
        id=mid or _snowflake(ts), guild=chan.guild, channel=chan, type=mtype, webhook_id=webhook_id,
        author=types.SimpleNamespace(id=author_id, bot=author_bot, name="ada", display_name="Ada",
                                     mention=f"<@{author_id}>"),
        content=content, clean_content=content, created_at=datetime.fromtimestamp(ts, tz=timezone.utc),
        pinned=pinned, attachments=list(attachments), embeds=[], stickers=[], thread=None,
        create_thread=create_thread)
    m.threads = threads
    return m


def _cog():
    st = Storage(tempfile.mktemp(suffix=".db"))
    chan = Chan()
    guild = Guild(chan)
    bot = types.SimpleNamespace(storage=st, prefix_for=lambda gid: "!", user=types.SimpleNamespace(id=SYKE_ID),
                                get_channel=lambda cid: chan if cid == chan.id else None, guilds=[guild])
    return AutoChannels(bot), st, chan, guild


def test_thread_name_template():
    chan = Chan()
    Guild(chan)
    m = _msg(chan, content="first line of a long post\nsecond line")
    assert thread_name("{content}", m) == "first line of a long post"
    assert thread_name("{name}: {content}", m) == "Ada: first line of a long post"
    assert thread_name("{content}", _msg(chan, content="")) == "Ada's post"           # never empty
    assert len(thread_name("{content}", _msg(chan, content="x" * 300))) <= 100


def test_matches_mode():
    chan = Chan()
    Guild(chan)
    human, bot = _msg(chan), _msg(chan, author_bot=True)
    pic = _msg(chan, attachments=[object()])
    assert matches_mode(human, "humans") and not matches_mode(bot, "humans")
    assert matches_mode(bot, "bots") and not matches_mode(human, "bots")
    assert matches_mode(human, "text") and not matches_mode(pic, "text")
    assert matches_mode(pic, "all")


async def test_autothread_threads_people_not_bots_by_default():
    cog, st, chan, g = _cog()
    st.update_config(1, autochannel.THREAD_KEY, channels={"10": {"archive": 60, "name": "{name}: {content}"}})
    m = _msg(chan, content="look at this")
    await cog.on_message(m)
    assert m.threads == [("Ada: look at this", 60)]
    b = _msg(chan, author_bot=True)
    await cog.on_message(b)
    assert b.threads == []
    mine = _msg(chan, author_id=SYKE_ID)                 # never threads SYKE's own messages
    await cog.on_message(mine)
    assert mine.threads == []
    sysmsg = _msg(chan, mtype=discord.MessageType.pins_add)
    await cog.on_message(sysmsg)
    assert sysmsg.threads == []
    st.update_config(1, autochannel.THREAD_KEY, channels={"10": {"archive": 60, "bots": True}})
    b2 = _msg(chan, author_bot=True)
    await cog.on_message(b2)
    assert len(b2.threads) == 1


async def test_autodelete_deletes_after_delay_and_respects_mode_and_pins():
    cog, st, chan, g = _cog()
    now = time.time()
    st.update_config(1, autochannel.DELETE_KEY, channels={"10": {"after": 600, "mode": "text", "since": now - 5}})
    keep_pic = _msg(chan, ts=now, attachments=[object()])
    text1, text2 = _msg(chan, ts=now), _msg(chan, ts=now + 1)
    pinned_later = _msg(chan, ts=now + 2)
    for m in (keep_pic, text1, text2, pinned_later):
        await cog.on_message(m)
    assert len(cog._queue) == 3                                     # the picture isn't queued in text mode
    assert await cog.flush_due(now + 60) == 0                       # not yet
    chan.pinned_ids = {pinned_later.id}                             # pinned after it was sent
    await cog.flush_due(now + 700)
    assert chan.bulk == [[text1.id, text2.id]] and pinned_later.id not in chan.deleted
    assert not cog._queue


async def test_autodelete_never_touches_messages_from_before_it_was_turned_on():
    cog, st, chan, g = _cog()
    now = time.time()
    st.update_config(1, autochannel.DELETE_KEY, channels={"10": {"after": 60, "mode": "all", "since": now}})
    old = _msg(chan, ts=now - 3600)
    new = _msg(chan, ts=now + 1)
    chan.history_msgs = [old, new]
    await cog.catch_up(chan, st.get_config(1, autochannel.DELETE_KEY)["channels"]["10"])   # e.g. after a restart
    await cog.flush_due(now + 3600)
    assert [new.id] in chan.bulk or new.id in chan.deleted
    assert old.id not in chan.deleted and all(old.id not in b for b in chan.bulk)


async def test_turning_autodelete_off_stops_pending_deletes():
    cog, st, chan, g = _cog()
    now = time.time()
    st.update_config(1, autochannel.DELETE_KEY, channels={"10": {"after": 30, "mode": "all", "since": now - 1}})
    await cog.on_message(_msg(chan, ts=now))
    st.update_config(1, autochannel.DELETE_KEY, channels={})
    await cog.flush_due(now + 100)
    assert chan.deleted == [] and chan.bulk == []


async def test_single_due_message_is_deleted_individually():
    cog, st, chan, g = _cog()
    now = time.time()
    st.update_config(1, autochannel.DELETE_KEY, channels={"10": {"after": 30, "mode": "all", "since": now - 1}})
    m = _msg(chan, ts=now)
    await cog.on_message(m)
    await cog.flush_due(now + 100)
    assert chan.deleted == [m.id] and chan.bulk == []


def _ctx(guild):
    replies = []

    async def reply(*a, **kw):
        replies.append(kw.get("embed"))
    return types.SimpleNamespace(guild=guild, reply=reply), replies


async def test_setup_commands_save_and_validate():
    cog, st, chan, g = _cog()
    ctx, replies = _ctx(g)
    await cog.autodelete.callback(cog, ctx, chan, "10m", "humans")
    saved = st.get_config(1, autochannel.DELETE_KEY)["channels"]["10"]
    assert saved["after"] == 600 and saved["mode"] == "humans" and saved["since"] > 0
    assert "Autodelete on" in replies[-1].title and "Pinned messages are never deleted" in replies[-1].description
    await cog.autodelete.callback(cog, ctx, chan, "1s")                     # too short
    assert "not a time" in replies[-1].title
    await cog.autodelete.callback(cog, ctx, chan, "10m", "sideways")
    assert "Unknown mode" in replies[-1].title
    await cog.ad_off.callback(cog, ctx, chan)
    assert st.get_config(1, autochannel.DELETE_KEY)["channels"] == {}

    await cog.autothread.callback(cog, ctx, chan, name="{name}'s pic")
    assert st.get_config(1, autochannel.THREAD_KEY)["channels"]["10"] == {"archive": 1440, "name": "{name}'s pic"}
    await cog.at_archive.callback(cog, ctx, chan, "1w")
    assert st.get_config(1, autochannel.THREAD_KEY)["channels"]["10"]["archive"] == 10080
    await cog.at_off.callback(cog, ctx, chan)
    assert st.get_config(1, autochannel.THREAD_KEY)["channels"] == {}


async def test_setup_refuses_without_permissions():
    cog, st, chan, g = _cog()
    chan._perms = Perms(manage_messages=False, create_public_threads=False)
    ctx, replies = _ctx(g)
    await cog.autodelete.callback(cog, ctx, chan, "10m")
    assert "Manage Messages" in replies[-1].description and not st.get_config(1, autochannel.DELETE_KEY)
    await cog.autothread.callback(cog, ctx, chan)
    assert "Create Public Threads" in replies[-1].description and not st.get_config(1, autochannel.THREAD_KEY)


# --- media-only ---

from syke.autochannel import has_media  # noqa: E402


def _att(name, ct=None):
    return types.SimpleNamespace(filename=name, content_type=ct)


def _emb(kind, image=None, video=None):
    return types.SimpleNamespace(type=kind, image=types.SimpleNamespace(url=image),
                                 video=types.SimpleNamespace(url=video))


def test_has_media_rules():
    chan = Chan()
    Guild(chan)
    assert has_media(_msg(chan, attachments=[_att("cat.png", "image/png")]))
    assert has_media(_msg(chan, attachments=[_att("clip.MOV")]))                     # by extension
    assert not has_media(_msg(chan, attachments=[_att("notes.pdf", "application/pdf")]))
    gif = _msg(chan, content="https://tenor.com/x")
    gif.embeds = [_emb("gifv")]
    assert has_media(gif)
    article = _msg(chan, content="https://news.example/story")
    article.embeds = [_emb("rich", image="https://news.example/thumb.png")]
    assert not has_media(article)
    assert has_media(article, allow_links=True)
    assert not has_media(_msg(chan, content="just talking"))


class MemberPerms:
    def __init__(self, manage=False):
        self.manage_messages, self.administrator = manage, False


def _media_chan(cog, st, chan, **cfg):
    st.update_config(1, autochannel.MEDIA_KEY, channels={"10": {"links": False, "warn": True, **cfg}})
    chan.notes = []

    async def send(content=None, **kw):
        chan.notes.append(content)
    chan.send = send
    chan.member_perms = MemberPerms()
    chan.permissions_for = lambda who: chan.member_perms if getattr(who, "id", None) == 7 else chan._perms


def _deletable(m):
    m.deleted = False

    async def delete():
        m.deleted = True
    m.delete = delete
    return m


async def test_mediaonly_removes_text_and_keeps_media(monkeypatch):
    monkeypatch.setattr(autochannel, "EMBED_WAIT", 0)
    cog, st, chan, g = _cog()
    _media_chan(cog, st, chan)
    st.update_config(1, autochannel.THREAD_KEY, channels={"10": {"archive": 60}})
    text = _deletable(_msg(chan, content="lol"))
    await cog.on_message(text)
    assert text.deleted and text.threads == [] and "media only" in chan.notes[-1]
    pic = _deletable(_msg(chan, content="look", attachments=[_att("a.jpg", "image/jpeg")]))
    await cog.on_message(pic)
    assert not pic.deleted and len(pic.threads) == 1                           # kept, and still autothreaded
    again = _deletable(_msg(chan, content="hello?"))
    await cog.on_message(again)
    assert again.deleted and len(chan.notes) == 1                              # note throttled per person


async def test_mediaonly_waits_for_link_previews(monkeypatch):
    monkeypatch.setattr(autochannel, "EMBED_WAIT", 0)
    cog, st, chan, g = _cog()
    _media_chan(cog, st, chan)
    link = _deletable(_msg(chan, content="https://giphy.com/gifs/abc"))
    with_preview = _msg(chan, mid=link.id, content=link.content)
    with_preview.embeds = [_emb("gifv")]

    async def fetch_message(mid):
        return with_preview
    chan.fetch_message = fetch_message
    await cog.on_message(link)
    assert not link.deleted


async def test_mediaonly_exempts_mods_bots_and_respects_options(monkeypatch):
    monkeypatch.setattr(autochannel, "EMBED_WAIT", 0)
    cog, st, chan, g = _cog()
    _media_chan(cog, st, chan, links=True, warn=False)
    chan.member_perms = MemberPerms(manage=True)
    mod = _deletable(_msg(chan, content="rules: post pics"))
    await cog.on_message(mod)
    assert not mod.deleted
    chan.member_perms = MemberPerms()
    bot = _deletable(_msg(chan, content="beep", author_bot=True))
    await cog.on_message(bot)
    assert not bot.deleted

    async def fetch_message(mid):
        raise discord.NotFound(types.SimpleNamespace(status=404, reason="nf"), "gone")
    chan.fetch_message = fetch_message
    link = _deletable(_msg(chan, content="https://example.com/page"))
    await cog.on_message(link)
    assert not link.deleted                                                   # links allowed
    text = _deletable(_msg(chan, content="words"))
    await cog.on_message(text)
    assert text.deleted and chan.notes == []                                  # note turned off


async def test_mediaonly_setup_command():
    cog, st, chan, g = _cog()
    ctx, replies = _ctx(g)
    await cog.mediaonly.callback(cog, ctx, chan)
    assert st.get_config(1, autochannel.MEDIA_KEY)["channels"]["10"] == {"links": False, "warn": True}
    assert "Media-only on" in replies[-1].title and "autothread" in replies[-1].description
    await cog.mo_links.callback(cog, ctx, chan, "on")
    assert st.get_config(1, autochannel.MEDIA_KEY)["channels"]["10"]["links"] is True
    await cog.mo_off.callback(cog, ctx, chan)
    assert st.get_config(1, autochannel.MEDIA_KEY)["channels"] == {}
    chan._perms = Perms(manage_messages=False)
    await cog.mediaonly.callback(cog, ctx, chan)
    assert "Manage Messages" in replies[-1].description
