"""Message and member logs."""

import tempfile
import types
from datetime import datetime, timezone

from syke import removed
from syke.messagelogs import MessageLogs
from syke.storage import Storage


class LogChan:
    def __init__(self, cid=99, ok=True):
        self.id, self.mention, self.posts, self.ok = cid, f"<#{cid}>", [], ok
        self.guild = None

    def permissions_for(self, who):
        return types.SimpleNamespace(send_messages=self.ok, embed_links=self.ok, attach_files=self.ok)

    async def send(self, embed=None, file=None, allowed_mentions=None):
        self.posts.append((embed, file))


class Guild:
    def __init__(self, logchan, audit=False):
        self.id, self.logchan = 1, logchan
        logchan.guild = self
        self.me = types.SimpleNamespace(guild_permissions=types.SimpleNamespace(view_audit_log=audit))

    def get_channel(self, cid):
        return self.logchan if cid == self.logchan.id else None


def _author(bot=False):
    return types.SimpleNamespace(id=7, bot=bot, mention="<@7>", name="ada", nick=None, __str__=lambda s: "ada",
                                 display_avatar=types.SimpleNamespace(url="https://cdn/a.png"))


def _msg(g, mid=1, content="hello", chan_id=10, bot=False, files=()):
    return types.SimpleNamespace(id=mid, guild=g, content=content, author=_author(bot),
                                 channel=types.SimpleNamespace(id=chan_id, mention=f"<#{chan_id}>"),
                                 created_at=datetime.now(timezone.utc), jump_url="https://discord.com/x",
                                 attachments=[types.SimpleNamespace(filename=f) for f in files])


def _setup():
    st = Storage(tempfile.mktemp(suffix=".db"))
    ch = LogChan()
    g = Guild(ch)
    st.update_config(1, "logs", messages=99, members=99)
    cog = MessageLogs(types.SimpleNamespace(storage=st, get_guild=lambda gid: g if gid == 1 else None))
    return cog, st, ch, g


async def test_deletes_and_syke_removals_are_marked():
    cog, st, ch, g = _setup()
    await cog.on_message_delete(_msg(g, 1, "oops", files=["pic.png"]))
    card = ch.posts[-1][0]
    assert card.title == "🗑️ Message deleted" and card.description == "oops"
    assert {f.name for f in card.fields} >= {"Channel", "Sent", "Attachments"}
    removed.mark(2)
    await cog.on_message_delete(_msg(g, 2, "slur"))
    assert any(f.name == "Removed by" for f in ch.posts[-1][0].fields)


async def test_skips_bots_ignored_channels_and_the_log_channel():
    cog, st, ch, g = _setup()
    await cog.on_message_delete(_msg(g, bot=True))
    st.update_config(1, "logs", ignore=[10])
    await cog.on_message_delete(_msg(g))
    await cog.on_message_delete(_msg(g, chan_id=99))
    assert ch.posts == []
    st.update_config(1, "logs", ignore=None, bots=True)
    await cog.on_message_delete(_msg(g, bot=True))
    assert len(ch.posts) == 1


async def test_edits_only_when_text_changed():
    cog, st, ch, g = _setup()
    await cog.on_message_edit(_msg(g, content="same"), _msg(g, content="same"))
    assert ch.posts == []
    await cog.on_message_edit(_msg(g, content="teh"), _msg(g, content="the"))
    card = ch.posts[-1][0]
    assert [f.value for f in card.fields] == ["teh", "the"]


async def test_bulk_purge_attaches_cached_text():
    cog, st, ch, g = _setup()
    payload = types.SimpleNamespace(guild_id=1, channel_id=10, message_ids={1, 2, 3},
                                    cached_messages=[_msg(g, 1, "a"), _msg(g, 2, "b")])
    await cog.on_raw_bulk_message_delete(payload)
    card, file = ch.posts[-1]
    assert "3 messages purged" in card.title and file.filename == "purge-10.txt"
    assert b"ada (7): a" in file.fp.read()


async def test_uncached_delete_is_still_noted():
    cog, st, ch, g = _setup()
    await cog.on_raw_message_delete(types.SimpleNamespace(cached_message=None, guild_id=1, channel_id=10,
                                                          message_id=1234567890123456789))
    assert "before SYKE last restarted" in ch.posts[-1][0].description


async def test_member_nick_and_roles():
    cog, st, ch, g = _setup()
    r1, r2 = types.SimpleNamespace(mention="<@&1>"), types.SimpleNamespace(mention="<@&2>")
    before = types.SimpleNamespace(**vars(_author()), roles=[r1], guild=g)
    after = types.SimpleNamespace(**vars(_author()), roles=[r2], guild=g)
    after.nick = "Ada L"
    await cog.on_member_update(before, after)
    nick, roles = ch.posts[0][0], ch.posts[1][0]
    assert "Ada L" in nick.description and "➕ <@&2>" in roles.description and "➖ <@&1>" in roles.description


async def test_set_requires_postable_channel():
    cog, st, ch, g = _setup()
    replies = []

    async def reply(*a, **kw):
        replies.append(kw.get("embed"))
    ctx = types.SimpleNamespace(guild=g, reply=reply)
    await cog._set(ctx, ("messages",), "off")
    assert st.get_config(1, "logs").get("messages") is None
