"""Booster thanks and custom booster roles."""

import tempfile
import types
from datetime import datetime, timezone

import discord

from syke.boosts import Boosts, name_problem
from syke.storage import Storage


class Role:
    def __init__(self, rid, name="r", position=1):
        self.id, self.name, self.position, self.mention = rid, name, position, f"<@&{rid}>"
        self.deleted, self.edits = False, []

    async def delete(self, reason=None):
        self.deleted = True

    async def edit(self, **kw):
        self.edits.append(kw)


class Chan:
    def __init__(self, ok=True):
        self.id, self.mention, self.sent, self.ok = 50, "<#50>", [], ok

    def permissions_for(self, who):
        return types.SimpleNamespace(send_messages=self.ok, embed_links=self.ok)

    async def send(self, content=None, embed=None, **kw):
        self.sent.append((content, embed))


class Guild:
    def __init__(self):
        self.id, self.name, self.premium_subscription_count, self.premium_tier = 1, "Test", 7, 2
        self.chan, self.roles, self.positions = Chan(), {}, []
        self.premium_subscriber_role = Role(2, "Server Booster", 4)
        self.me = types.SimpleNamespace(top_role=types.SimpleNamespace(position=20),
                                        guild_permissions=types.SimpleNamespace(administrator=False, manage_roles=True))

    def get_channel(self, cid):
        return self.chan if cid == 50 else None

    def get_role(self, rid):
        return self.roles.get(rid)

    async def create_role(self, name, colour, permissions, hoist, mentionable, reason=None):
        assert permissions.value == 0                       # booster roles never carry permissions
        r = Role(900 + len(self.roles), name)
        r.colour = colour
        self.roles[r.id] = r
        return r

    async def edit_role_positions(self, positions, reason=None):
        self.positions.append(list(positions.values()))


def _member(g, uid=7, boosting=True):
    m = types.SimpleNamespace(id=uid, guild=g, mention=f"<@{uid}>", display_name="Ada",
                              display_avatar=types.SimpleNamespace(url="https://cdn/a.png"),
                              premium_since=datetime.now(timezone.utc) if boosting else None, added=[])

    async def add_roles(role, reason=None):
        m.added.append(role.id)
    m.add_roles = add_roles
    return m


def _setup():
    st = Storage(tempfile.mktemp(suffix=".db"))
    g = Guild()
    cog = Boosts(types.SimpleNamespace(storage=st, prefix_for=lambda gid: "!"))
    replies = []

    async def reply(*a, **kw):
        replies.append(kw.get("embed"))
    return cog, st, g, replies, reply


def test_name_rules():
    assert name_problem("Pink Panther") is None
    assert name_problem("modern art") is None
    for bad in ("Admin", "Server Mod", "Owner", "staff team", "SYKE", "a" * 33, "", "@everyone fan",
                "discord.gg/x"):
        assert name_problem(bad), bad


async def test_thanks_new_boosters():
    cog, st, g, replies, reply = _setup()
    st.update_config(1, "boosts", channel=50, roles=True)
    before, after = _member(g, boosting=False), _member(g)
    await cog.on_member_update(before, after)
    content, card = g.chan.sent[-1]
    assert content == "<@7>" and "**7** boosts (level 2)" in card.description
    assert "boostrole create" in card.fields[0].value
    await cog.on_member_update(after, after)                # still boosting: no second thank-you
    assert len(g.chan.sent) == 1


async def test_custom_role_lifecycle():
    cog, st, g, replies, reply = _setup()
    st.update_config(1, "boosts", roles=True)
    me = _member(g)
    ctx = types.SimpleNamespace(guild=g, author=me, reply=reply)
    await cog.br_create.callback(cog, ctx, request="Pink Panther #ff66cc")
    role = next(iter(g.roles.values()))
    assert role.name == "Pink Panther" and role.colour.value == 0xFF66CC and me.added == [role.id]
    assert g.positions == [[5]]                             # just above the Booster role (4)
    await cog.br_create.callback(cog, ctx, request="Second")
    assert "You have one" in replies[-1].title
    await cog.br_color.callback(cog, ctx, "#00ff00")
    assert role.edits[-1]["colour"].value == 0x00FF00
    await cog.br_name.callback(cog, ctx, name="Moderator")
    assert "staff role" in replies[-1].description
    # boost ends → role deleted
    await cog.on_member_update(me, _member(g, boosting=False))
    assert role.deleted and st.get_config(1, "boosts")["custom"] == {}


async def test_only_boosters_and_only_when_enabled():
    cog, st, g, replies, reply = _setup()
    ctx = types.SimpleNamespace(guild=g, author=_member(g), reply=reply)
    await cog.br_create.callback(cog, ctx, request="Cool")
    assert "off here" in replies[-1].title
    st.update_config(1, "boosts", roles=True)
    ctx.author = _member(g, boosting=False)
    await cog.br_create.callback(cog, ctx, request="Cool")
    assert "Boosters only" in replies[-1].title and g.roles == {}


async def test_role_removed_when_booster_leaves():
    cog, st, g, replies, reply = _setup()
    r = Role(950)
    g.roles[950] = r
    st.update_config(1, "boosts", custom={"7": 950})
    await cog.on_member_remove(_member(g))
    assert r.deleted


async def test_embed_script_thank_you():
    cog, st, g, replies, reply = _setup()
    st.update_config(1, "boosts", channel=50,
                     message="{embed}$v{title: 💎 {user.display_name} boosted!}$v{description: {boosts} boosts, level {level}}")
    await cog.on_member_update(_member(g, boosting=False), _member(g))
    content, card = g.chan.sent[-1]
    assert content is None and card.title == "💎 Ada boosted!" and card.description == "7 boosts, level 2"


def _admin(g, uid=1, roles=()):
    m = _member(g, uid, boosting=False)
    m.roles = list(roles)
    m.guild_permissions = types.SimpleNamespace(administrator=False, manage_guild=True)
    return m


async def test_admin_setup_with_custom_base_role():
    cog, st, g, replies, reply = _setup()
    vip = Role(30, "VIP", 8)
    g.roles[30] = vip
    ctx = types.SimpleNamespace(guild=g, author=_admin(g), reply=reply)
    await cog.br_setup.callback(cog, ctx, vip)
    cfg = st.get_config(1, "boosts")
    assert cfg["roles"] is True and cfg["base"] == 30 and "VIP" not in replies[-1].title
    # a non-booster holding the base role qualifies; their role goes above it
    holder = _member(g, uid=8, boosting=False)
    holder.roles = [vip]
    await cog.br_create.callback(cog, types.SimpleNamespace(guild=g, author=holder, reply=reply), request="Gold #ffd700")
    assert g.positions[-1] == [9] and st.get_config(1, "boosts")["custom"]
    # losing the base role (and not boosting) deletes the custom role
    after = _member(g, uid=8, boosting=False)
    after.roles = []
    await cog.on_member_update(holder, after)
    assert st.get_config(1, "boosts")["custom"] == {}


async def test_base_role_rules_and_reset():
    cog, st, g, replies, reply = _setup()
    ctx = types.SimpleNamespace(guild=g, author=_admin(g), reply=reply)
    everyone, high = Role(1, "@everyone", 0), Role(31, "Top", 25)
    await cog.br_setup.callback(cog, ctx, everyone)
    assert "Pick another" in replies[-1].title and not st.get_config(1, "boosts")
    await cog.br_setup.callback(cog, ctx, high)
    assert "above SYKE" in replies[-1].description
    st.update_config(1, "boosts", base=31)
    await cog.br_base.callback(cog, ctx, target="reset")
    assert "base" not in st.get_config(1, "boosts")
    assert cog.base_role(g) is g.premium_subscriber_role


async def test_admin_revoke_and_list():
    cog, st, g, replies, reply = _setup()
    r = Role(960, "Pink")
    g.roles[960] = r
    st.update_config(1, "boosts", custom={"7": 960})
    ctx = types.SimpleNamespace(guild=g, author=_admin(g), reply=reply)
    await cog.br_list.callback(cog, ctx)
    assert "<@7>" in replies[-1].description
    await cog.br_remove.callback(cog, ctx, _member(g))
    assert r.deleted and st.get_config(1, "boosts")["custom"] == {}
    cmd = cog.boostrole
    assert "br" in cmd.aliases and "boosterrole" in cmd.aliases
