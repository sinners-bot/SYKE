"""Auto-role on join."""

import tempfile
import types

from syke.autorole import AutoRole
from syke.storage import Storage
from tests.test_temproles import EVERYONE, MODROLE, SYKEROLE, Member, Role


class Guild:
    def __init__(self, roles):
        self.id, self.owner_id = 1, 999
        self.me = Member(1000, [EVERYONE, SYKEROLE])
        self.me.guild_permissions = types.SimpleNamespace(administrator=False, manage_roles=True)
        self._roles = {r.id: r for r in roles}

    def get_role(self, rid):
        return self._roles.get(rid)


MEMBER = Role(20, 2)
BOTROLE = Role(21, 2)
BANNER = Role(22, 2)
BANNER.permissions = types.SimpleNamespace(administrator=False, ban_members=True)


def _setup():
    st = Storage(tempfile.mktemp(suffix=".db"))
    g = Guild([EVERYONE, MEMBER, BOTROLE, BANNER, MODROLE, SYKEROLE])
    mod = Member(2, [EVERYONE, MODROLE])
    bot = types.SimpleNamespace(storage=st, prefix_for=lambda gid: "!",
                                settings=types.SimpleNamespace(owner_ids=frozenset()))
    replies = []

    async def reply(*a, **kw):
        replies.append(kw.get("embed"))
    return AutoRole(bot), st, g, types.SimpleNamespace(guild=g, author=mod, reply=reply), replies


def _joiner(g, uid=7, bot=False, pending=False):
    m = Member(uid, [EVERYONE])
    m.guild, m.bot, m.pending = g, bot, pending
    return m


async def test_people_and_bots_get_their_own_roles():
    cog, st, g, ctx, replies = _setup()
    await cog.autorole.callback(cog, ctx, role=MEMBER)
    await cog.ar_bots.callback(cog, ctx, role=BOTROLE)
    assert st.get_config(1, "autorole") == {"humans": [20], "bots": [21]}
    person, robot = _joiner(g), _joiner(g, 8, bot=True)
    await cog.on_member_join(person)
    await cog.on_member_join(robot)
    assert person.added == [20] and robot.added == [21]


async def test_waits_for_membership_screening():
    cog, st, g, ctx, replies = _setup()
    st.update_config(1, "autorole", humans=[20])
    pending = _joiner(g, pending=True)
    await cog.on_member_join(pending)
    assert pending.added == []
    accepted = _joiner(g)
    accepted.added = pending.added
    await cog.on_member_update(pending, accepted)
    assert accepted.added == [20]


async def test_refuses_dangerous_and_unreachable_roles():
    cog, st, g, ctx, replies = _setup()
    await cog.autorole.callback(cog, ctx, role=BANNER)
    assert "powerful permissions" in replies[-1].description and not st.get_config(1, "autorole")
    await cog.autorole.callback(cog, ctx, role=Role(30, 12))            # above SYKE
    assert "Drag SYKE" in replies[-1].description


async def test_remove_and_off():
    cog, st, g, ctx, replies = _setup()
    await cog.autorole.callback(cog, ctx, role=MEMBER)
    await cog.ar_remove.callback(cog, ctx, role=MEMBER)
    assert st.get_config(1, "autorole")["humans"] == []
    await cog.ar_bots.callback(cog, ctx, role=BOTROLE)
    await cog.ar_off.callback(cog, ctx)
    assert st.get_config(1, "autorole") == {}
    person = _joiner(g)
    await cog.on_member_join(person)
    assert person.added == []


async def test_unverified_role_on_join_and_taken_by_verifying():
    cog, st, g, ctx, replies = _setup()
    made = []

    async def create_role(name, colour=None, permissions=None, reason=None):
        role = Role(50, 1)
        role.name = name
        g._roles[50] = role
        g.roles.append(role)
        made.append(name)
        return role
    g.create_role = create_role
    g.roles = list(g._roles.values())
    for r in g.roles:
        r.name = getattr(r, "name", f"role{r.id}")
    st.update_verification(1, role_id=20)
    st.update_config(1, "tickets", kinds={"verify": {"on": True, "role": 20}})
    await cog.ar_unverified.callback(cog, ctx)
    assert made == ["Unverified"] and st.get_config(1, "autorole")["humans"] == [50]
    assert st.verification(1)[1] == 50                                     # the Verify button takes it away
    assert st.get_config(1, "tickets")["kinds"]["verify"]["remove"] == 50  # and so does an approved ticket
    assert "Unverified role on" in replies[-1].title
    person = _joiner(g)
    await cog.on_member_join(person)
    assert person.added == [50]
    await cog.ar_unverified.callback(cog, ctx)                             # again: reuses the role
    assert made == ["Unverified"] and st.get_config(1, "autorole")["humans"] == [50]
