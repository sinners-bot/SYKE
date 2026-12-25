"""Role commands: role create, delete, rename, colour, hoist, pingable, move, clone, give, take, info, list."""

import asyncio
import functools
import types
from datetime import datetime, timezone

import discord

from syke import roletools as rt
from syke.roletools import RoleTools, find_role, move_target, parse_create, switch

NS = types.SimpleNamespace


@functools.total_ordering
class Role:
    def __init__(self, guild, rid, name, position, admin=False, managed=False, default=False):
        self.guild, self.id, self.name, self.position = guild, rid, name, position
        self.managed, self._default = managed, default
        self.colour, self.hoist, self.mentionable = discord.Colour(0), False, False
        self.permissions = discord.Permissions(administrator=admin)
        self.members, self.edits, self.deleted = [], [], False
        self.tags, self.display_icon = None, None
        self.created_at = datetime(2025, 1, 1, tzinfo=timezone.utc)

    @property
    def mention(self):
        return f"<@&{self.id}>"

    def is_default(self):
        return self._default

    def __eq__(self, other):
        return isinstance(other, Role) and self.id == other.id

    def __hash__(self):
        return self.id

    def __lt__(self, other):
        return self.position < other.position

    async def edit(self, reason=None, **changes):
        self.edits.append(changes)
        for key, value in changes.items():
            setattr(self, "colour" if key == "colour" else key, value)

    async def delete(self, reason=None):
        self.deleted = True
        self.guild.roles.remove(self)


class Member:
    def __init__(self, uid, roles, admin=False):
        self.id, self.roles, self.mention, self.display_name = uid, list(roles), f"<@{uid}>", f"user{uid}"
        self.guild_permissions = discord.Permissions(administrator=admin, manage_roles=True)

    @property
    def top_role(self):
        return max(self.roles)

    async def add_roles(self, role, reason=None):
        self.roles.append(role)
        role.members.append(self)

    async def remove_roles(self, role, reason=None):
        self.roles = [r for r in self.roles if r != role]
        role.members = [m for m in role.members if m is not self]


class Guild:
    def __init__(self):
        self.id, self.owner_id, self.features = 1, 999, []
        self.roles = []
        self.everyone = self._add(1, "@everyone", 0, default=True)
        self.vip = self._add(5, "VIP", 2)
        self.gamers = self._add(6, "Gamers", 3)
        self.mods = self._add(7, "Mods", 6)
        self.syke = self._add(9, "SYKE", 10, managed=True)
        self.me = Member(1000, [self.everyone, self.syke])
        self._next = 100

    def _add(self, rid, name, position, **kw):
        role = Role(self, rid, name, position, **kw)
        self.roles.append(role)
        return role

    async def create_role(self, name, colour=discord.Colour(0), hoist=False, mentionable=False, permissions=None,
                          reason=None):
        self._next += 1
        for r in self.roles:
            if r.position >= 1 and not r.is_default():
                r.position += 1
        role = self._add(self._next, name, 1)
        role.colour, role.hoist, role.mentionable = colour, hoist, mentionable
        if permissions is not None:
            role.permissions = permissions
        return role


class Ctx:
    def __init__(self, guild, author):
        self.guild, self.author, self.replies = guild, author, []
        self.message = NS(attachments=[])

    async def reply(self, embed=None, view=None, **kw):
        self.replies.append((embed, view))
        ctx = self

        class Sent:
            async def edit(self, embed=None, view=None):
                ctx.replies.append((embed, view))
        return Sent()


def setup():
    guild = Guild()
    mod = Member(50, [guild.everyone, guild.mods])
    bot = NS(prefix_for=lambda gid: "!", settings=NS(owner_ids=frozenset()))
    return RoleTools(bot), guild, mod, Ctx(guild, mod)


def run(coro):
    return asyncio.run(coro)


def test_create_reads_the_name_and_its_options():
    assert parse_create("Gamers") == ("Gamers", None, False, False)
    assert parse_create("Night Owls #ff0055 hoist pingable") == ("Night Owls", 0xFF0055, True, True)
    assert parse_create('"Red Team" #f00') == ("Red Team", 0xFF0000, False, False)
    assert parse_create("Hoist Fans")[0] == "Hoist Fans"            # only trailing words count as options
    assert parse_create("")[0] == ""


def test_roles_are_found_by_mention_id_or_name():
    guild = Guild()
    assert find_role(guild, "<@&6>") is guild.gamers and find_role(guild, "123456789012345678") is None
    assert find_role(guild, "Gamers") is guild.gamers and find_role(guild, "gamers") is guild.gamers
    assert find_role(guild, "gam") is guild.gamers                     # the only name starting with it
    assert find_role(guild, "@everyone") is None and find_role(guild, "nope") is None


def test_moving_next_to_another_role():
    a, b = NS(position=3), NS(position=7)
    assert move_target(a, b, "above") == 7 and move_target(a, b, "below") == 6
    assert move_target(b, a, "above") == 4 and move_target(b, a, "below") == 3
    assert switch(None, True) is False and switch("on", False) is True and switch("maybe", False) is None


def test_create_colour_rename_and_flags():
    cog, guild, mod, ctx = setup()
    run(RoleTools.create.callback(cog, ctx, text="Night Owls #ff0055 hoist"))
    made = next(r for r in guild.roles if r.name == "Night Owls")
    assert made.colour.value == 0xFF0055 and made.hoist and ctx.replies[-1][0].title.endswith("Role made")
    run(RoleTools.colour.callback(cog, ctx, made, value="hot pink"))
    assert made.colour.value == 0xFF69B4
    run(RoleTools.colour.callback(cog, ctx, made, value="none"))
    assert made.colour.value == 0
    run(RoleTools.rename.callback(cog, ctx, made, name="Early Birds"))
    assert made.name == "Early Birds"
    run(RoleTools.pingable.callback(cog, ctx, made, None))
    assert made.mentionable is True
    run(RoleTools.hoist.callback(cog, ctx, made, "off"))
    assert made.hoist is False


def test_nobody_touches_roles_at_or_above_their_own():
    cog, guild, mod, ctx = setup()
    run(RoleTools.rename.callback(cog, ctx, guild.mods, name="Hacked"))
    assert guild.mods.name == "Mods" and ctx.replies[-1][0].title.endswith("Can't change that role")
    run(RoleTools.colour.callback(cog, ctx, guild.syke, value="red"))
    assert guild.syke.colour.value == 0


def test_give_and_take():
    cog, guild, mod, ctx = setup()
    member = Member(60, [guild.everyone])
    run(RoleTools.give.callback(cog, ctx, member, target=guild.vip))
    assert guild.vip in member.roles and ctx.replies[-1][0].title.endswith("Role given")
    run(RoleTools.give.callback(cog, ctx, member, target=guild.vip))
    assert ctx.replies[-1][0].title.endswith("Nothing to do")
    run(RoleTools.take.callback(cog, ctx, member, target=guild.vip))
    assert guild.vip not in member.roles and ctx.replies[-1][0].title.endswith("Role taken")


def test_delete_asks_first(monkeypatch):
    cog, guild, mod, ctx = setup()

    async def answer(self):
        self.choice = choice
    monkeypatch.setattr(rt.ConfirmDelete, "wait", answer)
    choice = False
    run(RoleTools.delete.callback(cog, ctx, target=guild.vip))
    assert guild.vip in guild.roles and ctx.replies[-1][0].title.endswith("Kept it")
    choice = True
    run(RoleTools.delete.callback(cog, ctx, target=guild.vip))
    assert guild.vip.deleted and ctx.replies[-1][0].title.endswith("Role deleted")


def test_move_and_clone():
    cog, guild, mod, ctx = setup()
    run(RoleTools.move.callback(cog, ctx, guild.vip, "above", other="Gamers"))
    assert guild.vip.edits[-1] == {"position": 3}
    run(RoleTools.move.callback(cog, ctx, guild.vip, "above", other="Mods"))      # that's above the mod's own role
    assert ctx.replies[-1][0].title.endswith("Too high")
    guild.gamers.colour = discord.Colour(0x00FF00)
    guild.gamers.permissions = discord.Permissions(manage_messages=True)
    run(RoleTools.clone.callback(cog, ctx, guild.gamers, name=""))
    copy = next(r for r in guild.roles if r.name == "Gamers (copy)")
    assert copy.colour.value == 0x00FF00 and copy.permissions.manage_messages and ctx.replies[-1][0].title.endswith("Role copied")


def test_info_members_and_list():
    cog, guild, mod, ctx = setup()
    guild.mods.members = [mod]
    run(RoleTools.info.callback(cog, ctx, target=guild.mods))
    card = ctx.replies[-1][0]
    fields = {f.name: f.value for f in card.fields}
    assert fields["Members"] == "1" and fields["Position"] == "2 from the top" and "None" in fields["Powers"]
    run(RoleTools.members.callback(cog, ctx, target=guild.mods))
    assert "<@50>" in ctx.replies[-1][0].description
    run(RoleTools.list_.callback(cog, ctx))
    text = ctx.replies[-1][0].description
    assert text.index("<@&9>") < text.index("<@&7>") < text.index("<@&5>") and "<@&1>" not in text


def test_the_shortcut_gives_or_takes():
    cog, guild, mod, ctx = setup()
    ctx.bot = NS(settings=NS(owner_ids=frozenset()))
    member = Member(60, [guild.everyone])
    run(RoleTools.role.callback(cog, ctx, member, target="vip"))
    assert guild.vip in member.roles
    run(RoleTools.role.callback(cog, ctx, member, target="VIP"))
    assert guild.vip not in member.roles
    run(RoleTools.role.callback(cog, ctx))
    assert "role create" in ctx.replies[-1][0].description
