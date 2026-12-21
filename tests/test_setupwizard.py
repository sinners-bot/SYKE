"""Setup wizard writes each system's own settings."""

import tempfile
import types

import discord

from syke.setupwizard import SetupWizard, SetupWizardCog, apply_setup
from syke.storage import Storage
from tests.test_temproles import EVERYONE, MODROLE, SYKEROLE, Member, Role

MEMBER_ROLE = Role(30, 2)


class Chan:
    def __init__(self, cid, ok=True):
        self.id, self.mention, self.ok = cid, f"<#{cid}>", ok

    def permissions_for(self, who):
        return types.SimpleNamespace(view_channel=True, send_messages=self.ok, embed_links=self.ok)


class Guild:
    def __init__(self):
        self.id, self.owner_id, self.name = 1, 999, "Test"
        self.me = Member(1000, [EVERYONE, SYKEROLE])
        self.me.guild_permissions = types.SimpleNamespace(administrator=False, manage_roles=True, view_audit_log=False)
        self.chans = {50: Chan(50), 51: Chan(51), 52: Chan(52, ok=False)}

    def get_channel(self, cid):
        return self.chans.get(cid)

    def get_role(self, rid):
        return {30: MEMBER_ROLE, 31: BANNER}.get(rid)


BANNER = Role(31, 2)
BANNER.permissions = types.SimpleNamespace(administrator=False, ban_members=True)


def _bot():
    st = Storage(tempfile.mktemp(suffix=".db"))
    taken = []

    class Backup:
        async def take(self, guild, kind, author_id, note):
            taken.append(note)
            return 12, {}
    bot = types.SimpleNamespace(storage=st, get_cog=lambda name: Backup() if name == "Server Backup" else None,
                                settings=types.SimpleNamespace(owner_ids=frozenset()), prefix_for=lambda gid: "!")
    return bot, st, taken


async def test_apply_writes_every_system():
    bot, st, taken = _bot()
    g = Guild()
    admin = Member(2, [EVERYONE, MODROLE])
    lines = await apply_setup(bot, g, admin, {"log_channel": 50, "joinleave_channel": 51, "autorole": 30,
                                              "toggles": {"antinuke": True, "antiraid": True, "antispam": True,
                                                          "antiinvite": False, "backups": True}})
    assert st.get_config(1, "logs") == {"messages": 50, "members": 50} and st.modlog_channel(1) == 50
    assert st.get_config(1, "memberlog") == {"join_channel": 51, "leave_channel": 51}
    assert st.get_config(1, "autorole") == {"humans": [30]}
    assert st.get_config(1, "security") == {"antinuke": True, "antiraid": True}
    assert st.get_config(1, "automod") == {"antispam": True}
    assert st.get_config(1, "serverbackup") == {"auto": True} and taken == ["taken by the setup wizard"]
    text = "\n".join(lines)
    assert "first backup is **#12**" in text and "View Audit Log" in text


async def test_apply_skips_unsafe_choices():
    bot, st, _ = _bot()
    g = Guild()
    lines = await apply_setup(bot, g, Member(2, [EVERYONE, MODROLE]),
                              {"log_channel": 52, "autorole": 31, "toggles": {}})
    assert not st.get_config(1, "logs") and not st.get_config(1, "autorole")
    assert any("can't post" in line for line in lines) and any("powerful permissions" in line for line in lines)


async def test_nothing_chosen_changes_nothing():
    bot, st, _ = _bot()
    assert await apply_setup(bot, Guild(), Member(2, [EVERYONE]), {"toggles": {}}) == \
        ["Nothing was chosen, so nothing changed."]


async def test_wizard_pages_and_toggles():
    bot, st, _ = _bot()
    ctx = types.SimpleNamespace(guild=Guild(), author=types.SimpleNamespace(id=2))
    view = SetupWizard(SetupWizardCog(bot), ctx)
    edits = []

    def interaction():
        async def edit_message(embed=None, view=None):
            edits.append(view)
        return types.SimpleNamespace(user=types.SimpleNamespace(id=2),
                                     response=types.SimpleNamespace(edit_message=edit_message))

    def words(v):
        return "\n".join(i.content for i in v.walk_children() if isinstance(i, discord.ui.TextDisplay))

    def buttons(v):
        return [i for i in v.walk_children() if isinstance(i, discord.ui.Button)]
    assert view.page().title == "🧙 SYKE setup"
    assert [b.label for b in buttons(view)] == ["Start", "Use the defaults", "Cancel"]
    total = len(view.STEPS) - 2
    for _ in range(view.STEPS.index("protect")):
        await view.next(interaction())
    assert view.page().title == f"Step {total}/{total} · Protection" and f"Step {total} of {total}" in words(edits[-1])
    switch = next(b for b in buttons(view) if getattr(b, "toggle_key", None) == "antiinvite")
    assert switch.label == "Off"
    await switch.callback(interaction())
    assert view.choices["toggles"]["antiinvite"] is True
    await view.next(interaction())
    assert view.page().title == "📋 Review" and "Block invite links" in words(view)
    assert "Apply" in [b.label for b in buttons(view)]
