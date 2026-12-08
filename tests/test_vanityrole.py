"""Vanity / status roles, and the presence-intent login fallback."""

import tempfile
import types

import discord

from syke.storage import Storage
from syke.vanityrole import VanityRole, custom_status, has_text
from tests.test_temproles import EVERYONE, MODROLE, SYKEROLE, Member, Role

PERK = Role(40, 2)


class Chan:
    def __init__(self):
        self.id, self.mention, self.sent = 50, "<#50>", []

    def permissions_for(self, who):
        return types.SimpleNamespace(send_messages=True, embed_links=True)

    async def send(self, content=None, embed=None, view=None, allowed_mentions=None):
        self.sent.append(content)


class Guild:
    def __init__(self, members=()):
        self.id, self.owner_id, self.name, self.member_count, self.icon = 1, 999, "Sinners", 10, None
        self.premium_subscription_count = self.premium_tier = 0
        self.me = Member(1000, [EVERYONE, SYKEROLE])
        self.me.guild_permissions = types.SimpleNamespace(administrator=False, manage_roles=True)
        self.chan, self.members = Chan(), list(members)

    def get_role(self, rid):
        return {40: PERK}.get(rid)

    def get_channel(self, cid):
        return self.chan if cid == 50 else None


def _member(g, status_text="", online=True, uid=7):
    m = Member(uid, [EVERYONE])
    m.guild, m.bot, m.name, m.display_name = g, False, "ada", "Ada"
    m.status = discord.Status.online if online else discord.Status.offline
    m.activities = [discord.CustomActivity(name=status_text)] if status_text else []
    m.display_avatar = types.SimpleNamespace(url="https://cdn/a.png")
    m.created_at = m.joined_at = None
    return m


def _cog(presences=True):
    st = Storage(tempfile.mktemp(suffix=".db"))
    bot = types.SimpleNamespace(storage=st, prefix_for=lambda gid: "!", intents=types.SimpleNamespace(presences=presences),
                                settings=types.SimpleNamespace(owner_ids=frozenset()))
    return VanityRole(bot), st


def test_status_detection():
    g = Guild()
    assert custom_status(_member(g, "rep discord.gg/Sinners 💜")) == "rep discord.gg/Sinners 💜"
    assert has_text(_member(g, "join /SINNERS"), "/sinners")
    assert not has_text(_member(g, "just vibing"), "/sinners") and not has_text(_member(g), "/sinners")


async def test_role_follows_the_status_while_online():
    cog, st = _cog()
    g = Guild()
    st.update_config(1, "vanityrole", text="/sinners", role=40, channel=50)
    m = _member(g, "/sinners on top")
    assert await cog.apply(m) == "added" and PERK in m.roles and "<@7>" in g.chan.sent[-1]
    m.activities = []
    assert await cog.apply(m) == "removed" and PERK not in m.roles
    m.activities = [discord.CustomActivity(name="/sinners")]
    await cog.apply(m)
    assert len(g.chan.sent) == 1                          # thanked once a day at most


async def test_offline_members_keep_their_role():
    cog, st = _cog()
    g = Guild()
    st.update_config(1, "vanityrole", text="/sinners", role=40)
    m = _member(g, online=False)
    m.roles.append(PERK)
    assert await cog.apply(m) is None and PERK in m.roles


async def test_presence_event_and_full_check():
    cog, st = _cog()
    a, b = _member(Guild(), "/sinners", uid=7), _member(Guild(), "nothing", uid=8)
    g = Guild([a, b])
    a.guild = b.guild = g
    b.roles.append(PERK)
    st.update_config(1, "vanityrole", text="/sinners", role=40)
    assert await cog.check_guild(g) == {"added": 1, "removed": 1}
    before = _member(g, "", uid=9)
    after = _member(g, "/sinners", uid=9)
    await cog.on_presence_update(before, after)
    assert PERK in after.roles


async def test_set_refuses_dangerous_roles_and_warns_without_presences():
    cog, st = _cog(presences=False)
    g = Guild()
    replies = []

    async def reply(*a, **kw):
        replies.append(kw.get("embed"))
    ctx = types.SimpleNamespace(guild=g, author=Member(2, [EVERYONE, MODROLE]), reply=reply)
    admin_role = Role(41, 2)
    admin_role.permissions = types.SimpleNamespace(administrator=False, ban_members=True)
    await cog.vr_set.callback(cog, ctx, "/sinners", role=admin_role)
    assert "powerful permissions" in replies[-1].description and not st.get_config(1, "vanityrole")
    await cog.vr_set.callback(cog, ctx, "/sinners", role=PERK)
    assert st.get_config(1, "vanityrole") == {"text": "/sinners", "role": 40}
    assert "Presence Intent" in replies[-1].description


def test_rejected_presence_intent_falls_back(monkeypatch, tmp_path):
    from dataclasses import replace

    from syke.bot import launch
    from syke.config import load_settings
    settings = replace(load_settings(), db_path=str(tmp_path / "t.db"), discord_token="t", ai_provider="none",
                       track_presences=True)
    seen = []

    def fake_run(self, token, **kwargs):
        seen.append((self.intents.presences, self.intents.members))
        if self.intents.presences:
            raise discord.PrivilegedIntentsRequired(None)
    monkeypatch.setattr("syke.bot.Syke.run", fake_run)
    launch(settings)
    assert seen == [(True, True), (False, True)]          # dropped presence only; members stayed on
