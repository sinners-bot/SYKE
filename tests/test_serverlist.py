"""`servers`: the owners' server browser — IDs, search, details, Copy ID and Blacklist."""

import asyncio
import tempfile
import types

import discord

from syke import blacklist as bl
from syke.serverlist import PER_PAGE, ServersMenu, find
from syke.storage import Storage

NS = types.SimpleNamespace


def run(coro):
    return asyncio.run(coro)


class Guild:
    def __init__(self, gid, name, members):
        self.id, self.name, self.member_count, self.left = gid, name, members, False
        self.me = NS(id=999, joined_at=None)
        self.owner, self.owner_id, self.icon, self.created_at = None, 42, None, None
        self.system_channel, self.text_channels = None, []

    async def leave(self):
        self.left = True

    def audit_logs(self, **kw):
        raise discord.Forbidden(NS(status=403, reason="no"), "no")


def _bot(n=3):
    guilds = [Guild(1_000_000_000_000_000_000 + i, f"Server {i}", 10 * i) for i in range(1, n + 1)]
    bot = NS(guilds=guilds, storage=Storage(tempfile.mktemp(suffix=".db")), app_public=True,
             get_guild=lambda gid: next((g for g in guilds if g.id == gid), None))
    bot.reach = lambda: (len(guilds), sum(g.member_count for g in guilds))
    return bot, guilds


def words(view):
    return "\n".join(i.content for i in view.walk_children() if isinstance(i, discord.ui.TextDisplay))


def buttons(view):
    return {b.label: b for b in view.walk_children() if isinstance(b, discord.ui.Button)}


class Press:
    def __init__(self, uid=7):
        self.user = NS(id=uid)
        self.views, self.private = [], []
        self.response = NS(edit_message=self._edit, send_message=self._send, defer=self._defer)
        self.followup = NS(send=self._send)

    async def _edit(self, view=None, **kw):
        self.views.append(view)

    async def _send(self, content=None, **kw):
        self.private.append((content, kw))

    async def _defer(self, **kw):
        pass

    async def edit_original_response(self, view=None, **kw):
        self.views.append(view)


def test_find_by_name_or_id():
    bot, guilds = _bot()
    assert [g.name for g in find(guilds)] == ["Server 3", "Server 2", "Server 1"]     # biggest first
    assert [g.name for g in find(guilds, "server 2")] == ["Server 2"]
    assert [g.name for g in find(guilds, str(guilds[0].id))] == ["Server 1"]
    assert find(guilds, "nope") == []


def test_pages_hold_ten_and_show_ids():
    bot, guilds = _bot(23)
    menu = ServersMenu(bot, 7)
    assert f"🆔 {guilds[-1].id}" in words(menu) and "Page 1 of 3" in words(menu)
    assert sum(1 for line in words(menu).split("\n") if "🆔" in line) == PER_PAGE
    run(menu._next(Press()))
    assert "Page 2 of 3" in words(menu)


def test_open_a_server_copy_its_id_and_blacklist_it():
    bot, guilds = _bot()
    target = guilds[1]
    menu = ServersMenu(bot, 7)
    menu.opened = target.id
    menu.render()
    assert f"`{target.id}`" in words(menu) and "## Server 2" in words(menu)
    press = Press()
    run(buttons(menu)["Copy ID"].callback(press))
    assert press.private[-1] == (str(target.id), {"ephemeral": True})               # the bare ID, nothing else
    run(buttons(menu)["Blacklist"].callback(press))                                 # asks first
    assert "Blacklist Server 2?" in words(menu) and not bl.is_server_blocked(target.id)
    run(buttons(menu)["Yes, blacklist and leave"].callback(press))
    assert bl.is_server_blocked(target.id) and target.left
    assert "is blacklisted" in press.private[-1][0]
    bl._SERVERS.clear()


def test_only_the_owner_who_opened_it_can_use_it():
    bot, _ = _bot()
    menu = ServersMenu(bot, 7)
    stranger = Press(uid=8)
    assert not run(menu.interaction_check(stranger)) and stranger.private
