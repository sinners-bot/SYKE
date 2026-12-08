"""Server backup & restore: rebuild what a nuke removed, never touch what exists."""

import itertools
import tempfile
import types

import discord

from syke.serverbackup import Restorer, ServerBackup, pack, plan, snapshot, summary, unpack
from syke.storage import Storage

ids = itertools.count(5000)


class Role:
    type = "role"

    def __init__(self, guild, rid, name, position, perms=0, default=False, managed=False):
        self.guild, self.id, self.name, self.position = guild, rid, name, position
        self.colour, self.hoist, self.mentionable = discord.Colour(0x112233), True, False
        self.permissions, self._default, self.managed = discord.Permissions(perms), default, managed

    def is_default(self):
        return self._default

    @property
    def members(self):
        return [m for m in self.guild.members.values() if self in m.roles]


class Member:
    def __init__(self, uid):
        self.id, self.roles = uid, []

    async def add_roles(self, role, reason=None):
        self.roles.append(role)


class Chan:
    def __init__(self, cid, name, ctype, position, category_id=None, overwrites=None, topic=""):
        self.id, self.name, self.type, self.position = cid, name, ctype, position
        self.category_id, self.overwrites, self.topic = category_id, overwrites or {}, topic
        self.nsfw, self.slowmode_delay = False, 0
        self.bitrate, self.user_limit = (64000, 5) if ctype == discord.ChannelType.voice else (None, None)


class Guild:
    def __init__(self):
        self.id, self.name, self.owner_id, self.chunked, self.bitrate_limit = 1, "Test", 999, True, 96000
        self.role_list, self.chan_list, self.members, self.calls = [], [], {}, []
        self.default_role = Role(self, 1, "@everyone", 0, default=True)
        self.me = types.SimpleNamespace(guild_permissions=discord.Permissions(administrator=True),
                                        top_role=types.SimpleNamespace(position=50))

    roles = property(lambda self: [self.default_role, *self.role_list])
    categories = property(lambda self: [c for c in self.chan_list if c.type == discord.ChannelType.category])
    channels = property(lambda self: [c for c in self.chan_list if c.type != discord.ChannelType.category])

    def get_role(self, rid):
        return next((r for r in self.roles if r.id == rid), None)

    def get_channel(self, cid):
        return next((c for c in self.chan_list if c.id == cid), None)

    def get_member(self, uid):
        return self.members.get(uid)

    async def create_role(self, name, permissions, colour, hoist, mentionable, reason=None):
        r = Role(self, next(ids), name, 1, permissions.value)
        self.role_list.append(r)
        self.calls.append(("role", name))
        return r

    async def edit_role_positions(self, positions, reason=None):
        self.calls.append(("positions", len(positions)))

    async def create_category(self, name, overwrites, position, reason=None):
        c = Chan(next(ids), name, discord.ChannelType.category, position, overwrites=overwrites)
        self.chan_list.append(c)
        self.calls.append(("category", name))
        return c

    async def create_text_channel(self, name, news=False, category=None, position=0, overwrites=None, reason=None,
                                  topic=None, nsfw=False, slowmode_delay=0):
        c = Chan(next(ids), name, discord.ChannelType.text, position, getattr(category, "id", None), overwrites,
                 "" if topic is discord.utils.MISSING else topic)
        self.chan_list.append(c)
        self.calls.append(("text", name))
        return c

    async def create_voice_channel(self, name, category=None, position=0, overwrites=None, reason=None, bitrate=None,
                                   user_limit=None):
        c = Chan(next(ids), name, discord.ChannelType.voice, position, getattr(category, "id", None), overwrites)
        c.bitrate, c.user_limit = bitrate, user_limit
        self.chan_list.append(c)
        self.calls.append(("voice", name))
        return c


def _server():
    g = Guild()
    mod = Role(g, 10, "Mod", 5, perms=discord.Permissions(kick_members=True).value)
    vip = Role(g, 11, "VIP", 3)
    g.role_list = [mod, vip, Role(g, 12, "BotRole", 4, managed=True)]
    for uid in (100, 101, 102):
        g.members[uid] = Member(uid)
    g.members[100].roles.append(mod)
    g.members[101].roles.append(vip)
    g.members[102].roles.append(vip)
    staff = Chan(20, "Staff", discord.ChannelType.category, 0, overwrites={
        g.default_role: discord.PermissionOverwrite(view_channel=False),
        mod: discord.PermissionOverwrite(view_channel=True)})
    g.chan_list = [staff, Chan(21, "general", discord.ChannelType.text, 1, topic="chat here"),
                   Chan(22, "mod-chat", discord.ChannelType.text, 2, category_id=20),
                   Chan(23, "Lounge", discord.ChannelType.voice, 3)]
    return g, mod, vip


async def test_snapshot_contents_and_packing():
    g, mod, vip = _server()
    data = await snapshot(g)
    assert [r["name"] for r in data["roles"]] == ["Mod", "VIP"]            # @everyone and managed roles skipped
    assert sorted(next(r for r in data["roles"] if r["name"] == "VIP")["members"]) == [101, 102]
    assert {c["name"] for c in data["channels"]} == {"general", "mod-chat", "Lounge"}
    staff = data["categories"][0]
    assert {(o["kind"], o["id"]) for o in staff["overwrites"]} == {("role", 1), ("role", 10)}
    assert unpack(pack(data)) == data and summary(data) == "2 roles · 1 categories · 3 channels"


async def test_restore_rebuilds_a_nuked_server_without_touching_survivors():
    g, mod, vip = _server()
    data = await snapshot(g)
    # the nuke: Mod role, the Staff category and two channels are gone; members lost the role
    g.role_list = [r for r in g.role_list if r.id != 10]
    g.members[100].roles = []
    g.chan_list = [c for c in g.chan_list if c.id in (21,)]
    survivor = g.get_channel(21)
    survivor.topic = "changed after the backup"
    missing = plan(g, data)
    assert missing == {"roles": ["Mod"], "categories": ["Staff"], "channels": ["mod-chat", "Lounge"]}
    result = await Restorer(g, data, "test").run()
    assert result["created"] == {"roles": 1, "categories": 1, "channels": 2, "memberships": 1}
    new_mod = next(r for r in g.role_list if r.name == "Mod")
    assert new_mod.permissions.kick_members and new_mod in g.members[100].roles      # role and member back
    staff = next(c for c in g.categories if c.name == "Staff")
    assert staff.overwrites[g.default_role].view_channel is False and staff.overwrites[new_mod].view_channel
    modchat = next(c for c in g.channels if c.name == "mod-chat")
    assert modchat.category_id == staff.id
    assert survivor.topic == "changed after the backup"                               # existing stuff untouched
    assert plan(g, data) == {"roles": [], "categories": [], "channels": []}


async def test_restoring_twice_creates_no_duplicates():
    g, mod, vip = _server()
    data = await snapshot(g)
    g.role_list = [r for r in g.role_list if r.id != 11]
    g.chan_list = [c for c in g.chan_list if c.id != 23]
    await Restorer(g, data, "first").run()
    calls = len(g.calls)
    second = await Restorer(g, data, "second").run()
    assert second["created"] == {"roles": 0, "categories": 0, "channels": 0, "memberships": 0}
    assert len(g.calls) == calls
    assert [r.name for r in g.role_list].count("VIP") == 1


async def test_non_admin_syke_only_grants_permissions_it_has():
    g, mod, vip = _server()
    data = await snapshot(g)
    g.role_list = [r for r in g.role_list if r.id != 10]
    g.me.guild_permissions = discord.Permissions(manage_roles=True, manage_channels=True)  # no Kick Members
    await Restorer(g, data, "t").run()
    assert not next(r for r in g.role_list if r.name == "Mod").permissions.kick_members


async def test_restore_and_delete_are_owner_only():
    g, mod, vip = _server()
    st = Storage(tempfile.mktemp(suffix=".db"))
    cog = ServerBackup(types.SimpleNamespace(storage=st, prefix_for=lambda gid: "!"))
    bid, _ = await cog.take(g, "manual", 5, "before event")
    replies = []

    async def reply(*a, **kw):
        replies.append(kw.get("embed"))
    admin = types.SimpleNamespace(guild=g, author=types.SimpleNamespace(id=5), reply=reply)
    await cog.sb_restore.callback(cog, admin, bid)
    assert "owner only" in replies[-1].title.lower()
    await cog.sb_delete.callback(cog, admin, bid)
    assert "owner only" in replies[-1].title.lower() and st.backups(1)
    await cog.sb_auto.callback(cog, admin, "off")
    assert "owner only" in replies[-1].title.lower()
    owner = types.SimpleNamespace(guild=g, author=types.SimpleNamespace(id=999), reply=reply)
    await cog.sb_restore.callback(cog, owner, bid)                       # nothing missing yet
    assert "Nothing to restore" in replies[-1].title
    await cog.sb_delete.callback(cog, owner, bid)
    assert st.backups(1) == []


async def test_backups_are_pruned():
    g, mod, vip = _server()
    st = Storage(tempfile.mktemp(suffix=".db"))
    cog = ServerBackup(types.SimpleNamespace(storage=st))
    for _ in range(9):
        await cog.take(g, "auto")
    assert len(st.backups(1)) == 7
