"""Snipe shows recent deletions, but never ones it shouldn't."""

import tempfile
import time
import types
from datetime import datetime, timezone

import discord
import pytest

from syke import removed
from syke.snipe import QUIPS, Snipe
from syke.storage import Storage


@pytest.fixture(autouse=True)
def _clean_registry():
    removed._removed.clear()          # other tests mark fake message ids as removed
    yield
    removed._removed.clear()


class Guild:
    def __init__(self, audit=()):
        self.id = 1
        self.me = types.SimpleNamespace(guild_permissions=types.SimpleNamespace(view_audit_log=bool(audit)))
        self._audit = list(audit)

    def get_channel(self, cid):
        return types.SimpleNamespace(id=cid) if cid == 10 else None

    async def audit_logs(self, limit=15, action=None):
        for e in self._audit:
            yield e


def _deleted(guild, mid, author_id=7, content="oops wrong chat", bot=False, files=()):
    return types.SimpleNamespace(
        id=mid, guild=guild, channel=types.SimpleNamespace(id=10), content=content, webhook_id=None,
        attachments=[types.SimpleNamespace(filename=f) for f in files],
        created_at=datetime.now(timezone.utc),
        author=types.SimpleNamespace(id=author_id, bot=bot, name="ada", display_name="Ada",
                                     display_avatar=types.SimpleNamespace(url="https://cdn/a.png")))


def _setup(audit=()):
    st = Storage(tempfile.mktemp(suffix=".db"))
    g = Guild(audit)
    replies = []

    async def reply(*a, **kw):
        replies.append(kw.get("embed"))
    ctx = types.SimpleNamespace(guild=g, channel=types.SimpleNamespace(id=10, guild=g), reply=reply)
    return Snipe(types.SimpleNamespace(storage=st)), st, g, ctx, replies


async def test_snipes_latest_and_nth():
    cog, st, g, ctx, replies = _setup()
    await cog.on_message_delete(_deleted(g, 1, content="first"))
    await cog.on_message_delete(_deleted(g, 2, content="second", files=["pic.png"]))
    await cog.snipe.callback(cog, ctx)
    card = replies[-1]
    assert card.description == "second" and card.author.name == "Ada" and card.footer.text in QUIPS
    assert "pic.png" in card.fields[0].value
    await cog.snipe.callback(cog, ctx, 2)
    assert replies[-1].description == "first"
    await cog.snipe.callback(cog, ctx, 3)
    assert "Nothing to snipe" in replies[-1].title


async def test_never_bots_optouts_or_syke_removals():
    cog, st, g, ctx, replies = _setup()
    await cog.on_message_delete(_deleted(g, 1, bot=True))
    st.set_optout(1, 8, True)
    await cog.on_message_delete(_deleted(g, 2, author_id=8))
    removed.mark(3)                                      # automod / media-only / autodelete took it down
    await cog.on_message_delete(_deleted(g, 3))
    assert cog.recent(10) == []


async def test_old_deletions_expire():
    cog, st, g, ctx, replies = _setup()
    await cog.on_message_delete(_deleted(g, 1))
    assert len(cog.recent(10)) == 1
    assert cog.recent(10, now=time.time() + 16 * 60) == []


async def test_mod_deletions_are_not_resurfaced():
    entry = types.SimpleNamespace(created_at=datetime.now(timezone.utc), target=types.SimpleNamespace(id=7),
                                  extra=types.SimpleNamespace(channel=types.SimpleNamespace(id=10)))
    cog, st, g, ctx, replies = _setup(audit=[entry])
    await cog.on_message_delete(_deleted(g, 1, content="slur"))
    await cog.snipe.callback(cog, ctx)
    assert "Not that one" in replies[-1].title and cog.recent(10) == []


async def test_server_toggle():
    cog, st, g, ctx, replies = _setup()
    st.update_config(1, "snipe", enabled=False)
    await cog.on_message_delete(_deleted(g, 1))
    assert cog.recent(10) == []
    await cog.snipe.callback(cog, ctx)
    assert "off here" in replies[-1].title


# --- editsnipe / reactionsnipe ---

def _edited(guild, before="teh", after="the", author_id=7, bot=False):
    author = types.SimpleNamespace(id=author_id, bot=bot, name="ada", display_name="Ada",
                                   display_avatar=types.SimpleNamespace(url="https://cdn/a.png"))
    chan = types.SimpleNamespace(id=10)
    b = types.SimpleNamespace(content=before)
    a = types.SimpleNamespace(content=after, guild=guild, author=author, channel=chan, webhook_id=None,
                              jump_url="https://discord.com/channels/1/10/5")
    return b, a


async def test_editsnipe():
    cog, st, g, ctx, replies = _setup()
    await cog.on_message_edit(*_edited(g, "same", "same"))          # no text change: ignored
    await cog.on_message_edit(*_edited(g, "i hate mondays", "i love mondays"))
    await cog.editsnipe.callback(cog, ctx)
    card = replies[-1]
    assert [f.value for f in card.fields[:2]] == ["i hate mondays", "i love mondays"]
    st.set_optout(1, 8, True)
    await cog.on_message_edit(*_edited(g, "x", "y", author_id=8))
    await cog.on_message_edit(*_edited(g, "x", "y", bot=True))
    assert len(cog.recent_edits(10)) == 1


async def test_reactionsnipe():
    cog, st, g, ctx, replies = _setup()
    user = types.SimpleNamespace(id=7, bot=False, name="ada", display_name="Ada",
                                 display_avatar=types.SimpleNamespace(url="https://cdn/a.png"))
    g.get_member = lambda uid: user if uid == 7 else None
    cog.bot.get_guild = lambda gid: g
    cog.bot.get_user = lambda uid: None
    await cog.on_raw_reaction_remove(types.SimpleNamespace(guild_id=1, channel_id=10, message_id=5, user_id=7,
                                                           emoji="😂"))
    await cog.on_raw_reaction_remove(types.SimpleNamespace(guild_id=1, channel_id=10, message_id=5, user_id=404,
                                                           emoji="😂"))                    # unknown user: skipped
    await cog.reactionsnipe.callback(cog, ctx)
    assert "took back 😂" in replies[-1].description
    await cog.sn_clear.callback(cog, ctx)
    assert cog.recent_reactions(10) == []
