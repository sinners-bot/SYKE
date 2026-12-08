"""Temp roles come off by themselves."""

import functools
import tempfile
import time
import types

import discord

from syke.storage import Storage
from syke.temproles import TempRoles, role_problem


@functools.total_ordering
class Role:
    def __init__(self, rid, position, admin=False, managed=False, default=False):
        self.id, self.position, self.managed, self._default = rid, position, managed, default
        self.mention = f"<@&{rid}>"
        self.permissions = types.SimpleNamespace(administrator=admin)

    def is_default(self):
        return self._default

    def __eq__(self, other):
        return isinstance(other, Role) and self.id == other.id

    def __hash__(self):
        return self.id

    def __lt__(self, other):
        return self.position < other.position


class Member:
    def __init__(self, uid, roles, admin=False):
        self.id, self.roles, self.mention, self.display_name = uid, list(roles), f"<@{uid}>", f"user{uid}"
        self.guild_permissions = types.SimpleNamespace(administrator=admin, manage_roles=True)
        self.removed, self.added = [], []

    @property
    def top_role(self):
        return max(self.roles)

    async def add_roles(self, role, reason=None):
        self.roles.append(role)
        self.added.append(role.id)

    async def remove_roles(self, role, reason=None):
        self.roles = [r for r in self.roles if r != role]
        self.removed.append(role.id)


EVERYONE = Role(1, 0, default=True)
VIP = Role(5, 3)
MODROLE = Role(6, 5)
ADMINROLE = Role(8, 4, admin=True)
SYKEROLE = Role(9, 10)


class Guild:
    def __init__(self, members):
        self.id, self.owner_id = 1, 999
        self.me = Member(1000, [EVERYONE, SYKEROLE])
        self.me.guild_permissions = types.SimpleNamespace(administrator=False, manage_roles=True)
        self._members = {m.id: m for m in members}
        self._roles = {r.id: r for r in (EVERYONE, VIP, MODROLE, ADMINROLE, SYKEROLE)}

    def get_member(self, uid):
        return self._members.get(uid)

    async def fetch_member(self, uid):
        raise discord.NotFound(types.SimpleNamespace(status=404, reason="nf"), "gone")

    def get_role(self, rid):
        return self._roles.get(rid)


def _setup():
    st = Storage(tempfile.mktemp(suffix=".db"))
    target = Member(7, [EVERYONE])
    mod = Member(2, [EVERYONE, MODROLE])
    g = Guild([target, mod])
    bot = types.SimpleNamespace(storage=st, prefix_for=lambda gid: "!", get_guild=lambda gid: g if gid == 1 else None,
                                settings=types.SimpleNamespace(owner_ids=frozenset()))
    replies = []

    async def reply(*a, **kw):
        replies.append(kw.get("embed"))
    ctx = types.SimpleNamespace(guild=g, author=mod, reply=reply)
    return TempRoles(bot), st, g, target, mod, ctx, replies


def test_role_problem_rules():
    _, _, g, target, mod, _, _ = _setup()
    assert role_problem(g, mod, VIP) is None
    assert "everyone" in role_problem(g, mod, EVERYONE)
    assert "managed" in role_problem(g, mod, Role(11, 2, managed=True))
    assert "above" in role_problem(g, mod, Role(12, 6))               # above the mod's top role
    assert "Drag SYKE" in role_problem(g, mod, Role(13, 11))          # above SYKE
    assert "Administrator" in role_problem(g, mod, ADMINROLE)
    owner = Member(999, [EVERYONE])
    assert role_problem(g, owner, Role(12, 6)) is None                # the owner outranks role order


async def test_give_then_expire():
    cog, st, g, target, mod, ctx, replies = _setup()
    await cog.temprole.callback(cog, ctx, target, VIP, "7d", reason="won the contest")
    assert target.added == [5] and "won the contest" in replies[-1].description
    (uid, rid, until, modid, reason), = st.temp_roles(1)
    assert (uid, rid, modid) == (7, 5, 2) and abs(until - (time.time() + 7 * 86400)) < 5
    assert await cog.expire_due(time.time()) == 0                     # not yet
    assert await cog.expire_due(until + 1) == 1
    assert target.removed == [5] and st.temp_roles(1) == []


async def test_bad_duration_and_refused_role():
    cog, st, g, target, mod, ctx, replies = _setup()
    await cog.temprole.callback(cog, ctx, target, VIP, "5s")
    assert "not a time" in replies[-1].title
    await cog.temprole.callback(cog, ctx, target, ADMINROLE, "1d")
    assert "Can't give" in replies[-1].title and st.temp_roles(1) == [] and target.added == []


async def test_already_had_it_and_keep_and_remove():
    cog, st, g, target, mod, ctx, replies = _setup()
    target.roles.append(VIP)
    await cog.temprole.callback(cog, ctx, target, VIP, "1d")
    assert target.added == [] and "already had" in replies[-1].description
    await cog.tr_keep.callback(cog, ctx, target, VIP)
    assert st.temp_roles(1) == [] and VIP in target.roles
    await cog.temprole.callback(cog, ctx, target, VIP, "1d")
    await cog.tr_remove.callback(cog, ctx, target, VIP)
    assert VIP not in target.roles and st.temp_roles(1) == []


async def test_expiry_cleans_up_when_member_or_role_is_gone():
    cog, st, g, target, mod, ctx, replies = _setup()
    st.add_temp_role(1, 404, 5, 10.0)          # member left
    st.add_temp_role(1, 7, 77, 10.0)           # role deleted
    st.add_temp_role(55, 7, 5, 10.0)           # SYKE left the server
    assert await cog.expire_due(100.0) == 3 and st.due_temp_roles(100.0) == []
