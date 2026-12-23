"""Permission check: a read-only report card of risky permissions and settings in the server.

    permcheck        (Manage Server) — changes nothing, just reports

🔴 serious: @everyone with powerful permissions, bots with Administrator
🟡 worth a look: Administrator roles held by many people, roles that can ping everyone, risky channel overrides for
   @everyone, no 2FA requirement for moderators, low verification level, no explicit-content filter
🔵 SYKE: permissions SYKE is missing for its own features
"""

from __future__ import annotations

import discord
from discord.ext import commands

from .moderation import moderator

GRADE_COLOURS = {"A": 0x22C55E, "B": 0x84CC16, "C": 0xEAB308, "D": 0xF97316, "F": 0xEF4444}
EVERYONE_DANGER = ("administrator", "manage_guild", "manage_roles", "manage_channels", "ban_members", "kick_members",
                   "manage_webhooks", "manage_messages", "moderate_members", "mention_everyone", "manage_nicknames",
                   "manage_expressions", "manage_threads", "manage_events")
CHANNEL_DANGER = ("manage_webhooks", "mention_everyone", "manage_messages", "manage_channels", "manage_roles")
SYKE_NEEDS = {
    "view_audit_log": "anti-nuke, logs, kick/ban detection",
    "manage_roles": "auto-role, temp roles, verification, booster roles, lock/unlock",
    "moderate_members": "timeouts",
    "ban_members": "bans",
    "kick_members": "kicks",
    "manage_messages": "automod, purge, media-only, autodelete",
    "manage_channels": "VoiceMaster, slowmode, counters",
    "embed_links": "almost every reply",
    "attach_files": "images, Wrapped, charts",
    "manage_nicknames": "nickname cleanup",
}
MANY_ADMINS = 5


def nice_perm(name: str) -> str:
    return name.replace("_", " ").replace("guild", "server").title()


def check(guild, syke_member=None) -> dict:
    """Run every check. Returns {'red': [...], 'yellow': [...], 'blue': [...], 'grade': 'A'..'F'}."""
    red, yellow, blue = [], [], []
    everyone = guild.default_role
    bad = [p for p in EVERYONE_DANGER if getattr(everyone.permissions, p, False)]
    if bad:
        red.append(f"**@everyone** can {', '.join(nice_perm(p) for p in bad)} — any member, including a raider, "
                   "has these.")
    me_id = getattr(syke_member, "id", None) or getattr(guild.me, "id", None)
    admin_bots = [m for m in getattr(guild, "members", []) or []
                  if getattr(m, "bot", False) and m.id != me_id and m.guild_permissions.administrator]
    if admin_bots:
        names = ", ".join(discord.utils.escape_markdown(b.display_name) for b in admin_bots[:6])
        red.append(f"**Bots with Administrator:** {names}{' …' if len(admin_bots) > 6 else ''} — if one is "
                   "compromised it can wipe the server. Give bots only what they need.")
    for role in guild.roles:
        if role.is_default() or role.managed:
            continue
        holders = len(getattr(role, "members", []) or [])
        if role.permissions.administrator and holders > MANY_ADMINS:
            yellow.append(f"{role.mention} has **Administrator** and {holders} members — keep admin to a few people.")
        elif role.permissions.mention_everyone and not role.permissions.administrator and holders > MANY_ADMINS:
            yellow.append(f"{role.mention} can ping **@everyone** ({holders} members).")
    risky_channels = []
    for ch in getattr(guild, "channels", []):
        ow = ch.overwrites.get(everyone) if hasattr(ch, "overwrites") else None
        if ow is None:
            continue
        allowed = [p for p in CHANNEL_DANGER if getattr(ow, p, None) is True]
        if allowed:
            risky_channels.append(f"{ch.mention} ({', '.join(nice_perm(p) for p in allowed)})")
    if risky_channels:
        yellow.append("**@everyone** gets extra powers in: " + ", ".join(risky_channels[:6])
                      + (" …" if len(risky_channels) > 6 else ""))
    if getattr(guild, "mfa_level", None) == discord.MFALevel.disabled:
        yellow.append("Moderators don't need **2FA** — turn on *Require 2FA for moderation* in Server Settings → "
                      "Safety Setup so a stolen mod password can't be used to ban people.")
    if getattr(guild, "verification_level", None) in (discord.VerificationLevel.none, discord.VerificationLevel.low):
        yellow.append("**Verification level** is low — *Medium* (registered 5+ minutes) stops most throwaway raid "
                      "accounts.")
    if getattr(guild, "explicit_content_filter", None) == discord.ContentFilter.disabled:
        yellow.append("The **explicit media filter** is off — Discord can scan images from everyone for you.")
    me = syke_member or guild.me
    perms = me.guild_permissions
    if not perms.administrator:
        missing = [(p, why) for p, why in SYKE_NEEDS.items() if not getattr(perms, p, False)]
        for p, why in missing:
            blue.append(f"SYKE lacks **{nice_perm(p)}** — needed for {why}.")
    score = len(red) * 3 + len(yellow)
    grade = "A" if score == 0 else "B" if score <= 1 else "C" if score <= 3 else "D" if score <= 5 else "F"
    if red and grade in ("A", "B"):
        grade = "C"
    return {"red": red, "yellow": yellow, "blue": blue, "grade": grade}


def report_card(guild, result: dict) -> discord.Embed:
    grade = result["grade"]
    summary = {"A": "Locked down — nice.", "B": "Solid, with a small thing to look at.",
               "C": "A few risks worth fixing.", "D": "Several risks — fix the red ones first.",
               "F": "Wide open. Fix the red items now."}[grade]
    card = discord.Embed(title=f"🔐 Permission check — {guild.name}", colour=GRADE_COLOURS[grade],
                         description=f"## Grade: {grade}\n{summary}")
    for key, label in (("red", "🔴 Fix these"), ("yellow", "🟡 Worth a look"), ("blue", "🔵 SYKE's own permissions")):
        items = result[key]
        if not items:
            continue
        text = ""
        for item in items:
            if len(text) + len(item) + 3 > 1000:
                text += "\n…"
                break
            text += f"• {item}\n"
        card.add_field(name=label, value=text.strip(), inline=False)
    if not any(result[k] for k in ("red", "yellow", "blue")):
        card.add_field(name="✅ All clear", value="No risky permissions or settings found.", inline=False)
    card.set_footer(text="Read-only — nothing was changed. Member counts use SYKE's member cache.")
    return card


class PermCheck(commands.Cog, name="Permission Check"):
    def __init__(self, bot) -> None:
        self.bot = bot

    @commands.command(name="permcheck", aliases=["permissioncheck", "securitycheck", "permaudit", "audit"],
                      help="A read-only report card of risky permissions and settings")
    @commands.guild_only()
    @commands.cooldown(1, 30, commands.BucketType.guild)
    @moderator("manage_guild")
    async def permcheck(self, ctx: commands.Context) -> None:
        async with ctx.typing():
            result = check(ctx.guild)
        await ctx.reply(embed=report_card(ctx.guild, result), allowed_mentions=discord.AllowedMentions.none())

