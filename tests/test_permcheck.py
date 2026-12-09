"""Permission check report card."""

import types

import discord

from syke.permcheck import check, report_card


class Role:
    def __init__(self, rid, perms, members=(), default=False, managed=False):
        self.id, self.permissions, self.members = rid, perms, list(members)
        self.mention, self._default, self.managed = f"<@&{rid}>", default, managed

    def is_default(self):
        return self._default


def _guild(everyone_perms, roles=(), members=(), channels=(), mfa=discord.MFALevel.require_2fa,
           verification=discord.VerificationLevel.medium, content=discord.ContentFilter.all_members,
           syke_perms=None):
    everyone = Role(1, everyone_perms, default=True)
    me = types.SimpleNamespace(id=1000, guild_permissions=syke_perms or discord.Permissions.all())
    return types.SimpleNamespace(name="Test", default_role=everyone, roles=[everyone, *roles], members=list(members),
                                 channels=list(channels), mfa_level=mfa, verification_level=verification,
                                 explicit_content_filter=content, me=me)


def _member(uid, bot=False, admin=False):
    return types.SimpleNamespace(id=uid, bot=bot, display_name=f"bot{uid}",
                                 guild_permissions=discord.Permissions(administrator=admin))


def test_locked_down_server_gets_an_a():
    g = _guild(discord.Permissions(send_messages=True, read_message_history=True))
    result = check(g)
    assert result["grade"] == "A" and not (result["red"] or result["yellow"] or result["blue"])
    assert report_card(g, result).fields[0].name == "✅ All clear"


def test_wide_open_server_fails():
    admin_role = Role(5, discord.Permissions(administrator=True), members=[_member(i) for i in range(8)])
    channel = types.SimpleNamespace(mention="<#9>", overwrites={})
    g = _guild(discord.Permissions(mention_everyone=True, manage_webhooks=True, ban_members=True),
               roles=[admin_role], members=[_member(50, bot=True, admin=True), _member(1000, bot=True, admin=True)],
               channels=[channel], mfa=discord.MFALevel.disabled, verification=discord.VerificationLevel.none,
               content=discord.ContentFilter.disabled, syke_perms=discord.Permissions(send_messages=True))
    channel.overwrites = {g.default_role: discord.PermissionOverwrite(manage_webhooks=True)}
    result = check(g)
    red = " ".join(result["red"])
    assert "Ban Members" in red and "Mention Everyone" in red and "bot50" in red and "bot1000" not in red
    yellow = " ".join(result["yellow"])
    for needle in ("Administrator** and 8 members", "<#9> (Manage Webhooks)", "2FA", "Verification level",
                   "explicit media filter"):
        assert needle in yellow, needle
    assert any("View Audit Log" in b for b in result["blue"])
    assert result["grade"] == "F"
    card = report_card(g, result)
    assert card.description.startswith("## Grade: F") and [f.name for f in card.fields][0] == "🔴 Fix these"


def test_red_items_never_get_a_good_grade():
    g = _guild(discord.Permissions(mention_everyone=True))
    assert check(g)["grade"] == "C"
