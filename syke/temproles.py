"""Temp roles: give someone a role that takes itself off when the time is up.

    temprole @user @role 7d [reason]   give it for 7 days (1m to 365d)
    temprole list [@user]              everything ticking, soonest first
    temprole remove @user @role        take it off now
    temprole keep @user @role          stop the timer; they keep the role

Timers live in SQLite and a background loop lifts them, so they survive restarts.
"""

from __future__ import annotations

import contextlib
import logging
import time

import discord
from discord.ext import commands, tasks

from .moderation import BRAND, DANGER, OK, WARN, bot_lacks, embed, human_duration, moderator, parse_duration

log = logging.getLogger("syke.temproles")

MIN_SECONDS = 60
MAX_SECONDS = 365 * 86400
LIST_LIMIT = 25


def role_problem(guild, author, role, owner_ids=frozenset()) -> str | None:
    """Why `author` (via SYKE) can't hand out `role`, or None if they can."""
    if role.is_default():
        return "That's @everyone — everyone has it already."
    if role.managed:
        return f"{role.mention} is managed by Discord or a bot (booster/integration role), so no one can give it out."
    me = guild.me
    if role >= me.top_role:
        return f"Drag SYKE's role above {role.mention} in Server Settings → Roles, then try again."
    boss = author.id == guild.owner_id or author.id in owner_ids
    if not boss and role >= author.top_role:
        return f"{role.mention} is at or above your own top role."
    if not boss and role.permissions.administrator and not author.guild_permissions.administrator:
        return f"{role.mention} has Administrator — only admins can hand that out."
    return None


class TempRoles(commands.Cog, name="Temp Roles"):
    def __init__(self, bot) -> None:
        self.bot = bot
        self.storage = bot.storage

    async def cog_load(self) -> None:
        self._expire.start()

    def cog_unload(self) -> None:
        self._expire.cancel()

    def _owner_ids(self):
        return getattr(getattr(self.bot, "settings", None), "owner_ids", frozenset())

    def _p(self, ctx) -> str:
        return self.bot.prefix_for(ctx.guild.id) if hasattr(self.bot, "prefix_for") else "!"

    # --- expiry ---

    async def expire_due(self, now: float | None = None) -> int:
        """Take off every role whose timer has run out. Returns how many records were settled."""
        now = time.time() if now is None else now
        settled = 0
        for gid, uid, rid in self.storage.due_temp_roles(now):
            guild = self.bot.get_guild(gid)
            role = guild.get_role(rid) if guild else None
            member = None
            if guild is not None and role is not None:
                member = guild.get_member(uid)
                if member is None:
                    with contextlib.suppress(discord.HTTPException):
                        member = await guild.fetch_member(uid)
            if member is not None and role in member.roles:
                try:
                    await member.remove_roles(role, reason="Temp role expired")
                except discord.Forbidden:
                    log.warning("Can't remove expired temp role %s in %s (no permission)", rid, gid)
                except discord.HTTPException:
                    continue                    # Discord hiccup: try again next round
            self.storage.remove_temp_role(gid, uid, rid)
            settled += 1
        return settled

    @tasks.loop(seconds=30)
    async def _expire(self) -> None:
        await self.expire_due()

    @_expire.before_loop
    async def _ready(self) -> None:
        await self.bot.wait_until_ready()

    # --- commands ---

    @commands.group(name="temprole", aliases=["temproles", "trole"], invoke_without_command=True,
                    case_insensitive=True, help="Give someone a role for a while: temprole @user @role 7d")
    @commands.guild_only()
    @moderator("manage_roles")
    async def temprole(self, ctx: commands.Context, member: discord.Member | None = None,
                       role: discord.Role | None = None, duration: str | None = None, *, reason: str = "") -> None:
        p = self._p(ctx)
        if member is None or role is None or duration is None:
            await ctx.reply(embed=embed("⏳ Temp roles", f"`{p}temprole @user @role 7d [reason]` — taken off "
                                        "automatically when the time is up (1m to 365d).\n"
                                        f"`{p}temprole list` · `{p}temprole remove @user @role` · "
                                        f"`{p}temprole keep @user @role`", BRAND))
            return
        seconds = parse_duration(duration)
        if seconds is None or not MIN_SECONDS <= seconds <= MAX_SECONDS:
            await ctx.reply(embed=embed("That's not a time SYKE can use",
                                        "Use something like `30m`, `12h`, `7d` or `2w` (1 minute to 365 days).", WARN))
            return
        if bot_lacks(ctx.guild, "manage_roles"):
            await ctx.reply(embed=embed("SYKE needs a permission", "Give SYKE **Manage Roles**.", DANGER))
            return
        problem = role_problem(ctx.guild, ctx.author, role, self._owner_ids())
        if problem:
            await ctx.reply(embed=embed("Can't give that role", problem, DANGER))
            return
        had_it = role in member.roles
        already_timed = any(r[1] == role.id for r in self.storage.temp_roles(ctx.guild.id, member.id))
        if not had_it:
            try:
                await member.add_roles(role, reason=f"Temp role for {human_duration(seconds)} by {ctx.author}"
                                       + (f": {reason}" if reason else ""))
            except discord.HTTPException:
                await ctx.reply(embed=embed("Discord said no", "SYKE couldn't give that role.", DANGER))
                return
        until = time.time() + seconds
        self.storage.add_temp_role(ctx.guild.id, member.id, role.id, until, ctx.author.id, reason[:300])
        if had_it and already_timed:
            lead = f"Timer reset: {member.mention} keeps {role.mention}"
        elif had_it:
            lead = f"{member.mention} already had {role.mention} — it now comes off"
        else:
            lead = f"{member.mention} got {role.mention}, which comes off"
        await ctx.reply(embed=embed("⏳ Temp role", f"{lead} <t:{int(until)}:R> (<t:{int(until)}:f>)."
                                    + (f"\n**Reason:** {discord.utils.escape_markdown(reason)}" if reason else ""), OK),
                        allowed_mentions=discord.AllowedMentions.none())

    @temprole.command(name="list", aliases=["active", "all"], help="Temp roles still ticking")
    async def tr_list(self, ctx: commands.Context, member: discord.Member | None = None) -> None:
        rows = self.storage.temp_roles(ctx.guild.id, member.id if member else None)
        lines = [f"<@{uid}> · <@&{rid}> · ends <t:{int(until)}:R>" for uid, rid, until, _, _ in rows[:LIST_LIMIT]]
        if len(rows) > LIST_LIMIT:
            lines.append(f"…and {len(rows) - LIST_LIMIT} more")
        await ctx.reply(embed=embed("⏳ Temp roles" + (f" — {member.display_name}" if member else ""),
                                    "\n".join(lines) or "None right now.", BRAND),
                        allowed_mentions=discord.AllowedMentions.none())

    @temprole.command(name="remove", aliases=["end", "take", "cancel"], help="Take a temp role off now")
    async def tr_remove(self, ctx: commands.Context, member: discord.Member, role: discord.Role) -> None:
        existed = self.storage.remove_temp_role(ctx.guild.id, member.id, role.id)
        if not existed:
            await ctx.reply(embed=embed("No timer", f"{member.mention} doesn't have {role.mention} as a temp role.",
                                        WARN), allowed_mentions=discord.AllowedMentions.none())
            return
        if role in member.roles:
            with contextlib.suppress(discord.HTTPException):
                await member.remove_roles(role, reason=f"Temp role ended early by {ctx.author}")
        await ctx.reply(embed=embed("✅ Removed", f"Took {role.mention} off {member.mention}.", OK),
                        allowed_mentions=discord.AllowedMentions.none())

    @temprole.command(name="keep", aliases=["permanent", "forever"], help="Stop the timer; they keep the role")
    async def tr_keep(self, ctx: commands.Context, member: discord.Member, role: discord.Role) -> None:
        if self.storage.remove_temp_role(ctx.guild.id, member.id, role.id):
            await ctx.reply(embed=embed("✅ Kept", f"{member.mention} keeps {role.mention} for good now.", OK),
                            allowed_mentions=discord.AllowedMentions.none())
        else:
            await ctx.reply(embed=embed("No timer", f"{member.mention} doesn't have {role.mention} as a temp role.",
                                        WARN), allowed_mentions=discord.AllowedMentions.none())
