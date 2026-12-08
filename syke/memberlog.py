"""Join & leave announcements: SYKE posts in a chosen channel whenever someone joins or leaves the server.

Separate from `welcome` (which greets people *after they verify*): this is a plain log of every arrival and
departure. A join card shows account age (flagging brand-new accounts), the member count and — when SYKE's
invite tracking caught it — who invited them. A leave card shows how long they stayed and, when SYKE can read
the audit log, whether they were kicked or banned rather than leaving on their own.

    joinleave                         settings
    joinleave channel #ch             joins *and* leaves go to #ch
    joinleave join #ch | off          just joins
    joinleave leave #ch | off         just leaves
    joinleave joinmessage <text>      custom join line ({mention} {name} {server} {count} {inviter} …)
    joinleave leavemessage <text>     custom leave line
    joinleave test                    preview both here
    joinleave off                     stop both
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from datetime import datetime, timezone

import discord
from discord.ext import commands

from .moderation import BRAND, DANGER, OK, WARN, embed, moderator
from .embedscript import build_vars, is_script, render as render_script
from .welcome import fill

log = logging.getLogger("syke.memberlog")

KEY = "memberlog"
JOIN_COLOUR = discord.Colour.from_str("#22C55E")
LEAVE_COLOUR = discord.Colour.from_str("#EF4444")
DEFAULT_JOIN = "{mention} joined **{server}** — member **#{count}**."
DEFAULT_LEAVE = "**{name}** left **{server}**. Down to **{count}** members."
TEXT_LIMIT = 1500
NEW_ACCOUNT_DAYS = 7
INVITE_WAIT = 3.0           # let SYKE's invite tracking settle so the card can name the inviter
AUDIT_WAIT = 1.5            # audit-log entries for kicks/bans show up a moment after the leave
AUDIT_WINDOW = 20           # seconds: a kick/ban this recent explains the leave
PLACEHOLDERS = ("{mention}", "{name}", "{username}", "{server}", "{count}", "{inviter}", "{age}", "{stayed}",
                "— or a full `{embed}` script (see `embed`)")


def ago(seconds: float) -> str:
    """'3 days', '2 months', '1 year' — a rough human span."""
    s = max(0, int(seconds))
    for unit, size in (("year", 365 * 86400), ("month", 30 * 86400), ("week", 7 * 86400), ("day", 86400),
                       ("hour", 3600), ("minute", 60)):
        if s >= size:
            n = s // size
            return f"{n} {unit}{'s' if n != 1 else ''}"
    return "a few seconds"


def _ts(dt) -> float | None:
    return dt.timestamp() if dt is not None and hasattr(dt, "timestamp") else None


class MemberLog(commands.Cog, name="Join & Leave"):
    def __init__(self, bot) -> None:
        self.bot = bot
        self.storage = bot.storage

    def _cfg(self, guild_id: int) -> dict:
        return self.storage.get_config(guild_id, KEY) or {}

    def _p(self, ctx) -> str:
        return self.bot.prefix_for(ctx.guild.id) if hasattr(self.bot, "prefix_for") else "!"

    # --- cards ---

    def _inviter(self, guild, member) -> str:
        record = self.storage.join_of(guild.id, member.id) if hasattr(self.storage, "join_of") else None
        if not record:
            return ""
        inviter_id, inviter_name, code, kind, joined_at = record
        joined = _ts(getattr(member, "joined_at", None))
        if joined and joined_at and abs(joined_at - joined) > 120:      # an old record from a previous visit
            return ""
        if kind == "vanity":
            return "the server's vanity link"
        if inviter_id:
            return f"<@{inviter_id}>"
        return inviter_name or ""

    def join_card(self, member, config: dict, inviter: str = "") -> discord.Embed:
        guild = member.guild
        now = datetime.now(timezone.utc).timestamp()
        created = _ts(getattr(member, "created_at", None)) or now
        age = now - created
        values = {"mention": member.mention, "name": discord.utils.escape_markdown(member.display_name),
                  "username": discord.utils.escape_markdown(member.name), "server": guild.name,
                  "count": f"{guild.member_count or 0:,}", "inviter": inviter or "someone",
                  "age": ago(age), "stayed": ""}
        title = "🤖 Bot added" if member.bot else "📥 Member joined"
        card = discord.Embed(title=title, description=fill(config.get("join_text") or DEFAULT_JOIN, values)[:4000],
                             colour=JOIN_COLOUR, timestamp=datetime.now(timezone.utc))
        card.set_thumbnail(url=member.display_avatar.url)
        new = age < NEW_ACCOUNT_DAYS * 86400
        card.add_field(name="Account created", value=f"<t:{int(created)}:R>{'  ⚠️ **new account**' if new else ''}",
                       inline=True)
        if inviter:
            card.add_field(name="Invited by", value=inviter, inline=True)
        card.set_footer(text=f"{member.name} · ID {member.id}")
        return card

    def leave_card(self, member, config: dict, how: tuple[str, str] | None = None) -> discord.Embed:
        guild = member.guild
        now = datetime.now(timezone.utc).timestamp()
        joined = _ts(getattr(member, "joined_at", None))
        stayed = ago(now - joined) if joined else "a while"
        values = {"mention": member.mention, "name": discord.utils.escape_markdown(member.display_name),
                  "username": discord.utils.escape_markdown(member.name), "server": guild.name,
                  "count": f"{guild.member_count or 0:,}", "inviter": "", "age": "", "stayed": stayed}
        title = "📤 Member left"
        if how:
            action, by = how
            title = "🔨 Member banned" if action == "ban" else "👢 Member kicked"
        card = discord.Embed(title=title, description=fill(config.get("leave_text") or DEFAULT_LEAVE, values)[:4000],
                             colour=LEAVE_COLOUR, timestamp=datetime.now(timezone.utc))
        card.set_thumbnail(url=member.display_avatar.url)
        if joined:
            card.add_field(name="Was here for", value=f"{stayed} (joined <t:{int(joined)}:d>)", inline=True)
        roles = [r.mention for r in reversed(getattr(member, "roles", [])[1:])][:10]   # skip @everyone
        if roles:
            card.add_field(name=f"Roles ({len(member.roles) - 1})", value=" ".join(roles)[:1024], inline=False)
        if how and how[1]:
            card.add_field(name="By", value=how[1], inline=True)
        card.set_footer(text=f"{member.name} · ID {member.id}")
        return card

    # --- events ---

    def _channel(self, guild, config: dict, which: str):
        channel = guild.get_channel(config.get(which) or 0)
        if channel is None:
            return None
        perms = channel.permissions_for(guild.me)
        return channel if perms.send_messages and perms.embed_links else None

    def join_message(self, member, config: dict, inviter: str = ""):
        """(content, embed, view): an embed script if the join line is one, else SYKE's join card."""
        text = config.get("join_text")
        if is_script(text):
            created = getattr(member, "created_at", None)
            age = ago(datetime.now(timezone.utc).timestamp() - created.timestamp()) if created else ""
            out = render_script(text, build_vars(member, member.guild, extra={"inviter": inviter or "someone",
                                                                              "age": age}))
            return out.content, out.embed, out.view
        return None, self.join_card(member, config, inviter), None

    def leave_message(self, member, config: dict, how=None):
        text = config.get("leave_text")
        if is_script(text):
            joined = _ts(getattr(member, "joined_at", None))
            stayed = ago(datetime.now(timezone.utc).timestamp() - joined) if joined else "a while"
            out = render_script(text, build_vars(member, member.guild, extra={"stayed": stayed}))
            return out.content, out.embed, out.view
        return None, self.leave_card(member, config, how), None

    async def _send(self, channel, card, content=None, view=None) -> None:
        if card is None and not content:
            return
        try:
            await channel.send(content=content, embed=card, view=view, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            log.warning("Couldn't post a join/leave card in %s", channel.guild.id, exc_info=True)

    @commands.Cog.listener()
    async def on_member_join(self, member) -> None:
        config = self._cfg(member.guild.id)
        channel = self._channel(member.guild, config, "join_channel")
        if channel is None:
            return
        await asyncio.sleep(INVITE_WAIT)
        content, card, view = self.join_message(member, config, self._inviter(member.guild, member))
        await self._send(channel, card, content, view)

    async def _how_they_left(self, member) -> tuple[str, str] | None:
        """('kick'|'ban', 'by @mod') if the audit log shows SYKE a fresh kick or ban of them; else None."""
        guild = member.guild
        if not guild.me.guild_permissions.view_audit_log:
            return None
        await asyncio.sleep(AUDIT_WAIT)
        now = datetime.now(timezone.utc)
        for action, name in ((discord.AuditLogAction.ban, "ban"), (discord.AuditLogAction.kick, "kick")):
            with contextlib.suppress(discord.HTTPException):
                async for entry in guild.audit_logs(limit=5, action=action):
                    if getattr(entry.target, "id", None) == member.id \
                            and (now - entry.created_at).total_seconds() <= AUDIT_WINDOW:
                        by = f"{entry.user.mention}" if entry.user else ""
                        if entry.reason:
                            by += f" — {discord.utils.escape_markdown(entry.reason)[:200]}"
                        return name, by
        return None

    @commands.Cog.listener()
    async def on_member_remove(self, member) -> None:
        config = self._cfg(member.guild.id)
        channel = self._channel(member.guild, config, "leave_channel")
        if channel is None:
            return
        how = await self._how_they_left(member)
        content, card, view = self.leave_message(member, config, how)
        await self._send(channel, card, content, view)

    # --- commands ---

    @commands.group(name="joinleave", aliases=["memberlog", "joinlog", "leavelog"], invoke_without_command=True,
                    case_insensitive=True, help="Announce joins and leaves in a channel")
    @commands.guild_only()
    @moderator("manage_guild")
    async def joinleave(self, ctx: commands.Context) -> None:
        cfg, p, g = self._cfg(ctx.guild.id), self._p(ctx), ctx.guild

        def where(key):
            ch = g.get_channel(cfg.get(key) or 0)
            return ch.mention if ch else "off"
        lines = [f"**Joins:** {where('join_channel')}", f"**Leaves:** {where('leave_channel')}",
                 f"**Join line:** {cfg.get('join_text') or DEFAULT_JOIN}",
                 f"**Leave line:** {cfg.get('leave_text') or DEFAULT_LEAVE}", "",
                 f"`{p}joinleave channel #ch` both · `{p}joinleave join #ch` · `{p}joinleave leave #ch`",
                 f"`{p}joinleave joinmessage <text>` · `{p}joinleave leavemessage <text>` · `{p}joinleave test`",
                 f"Placeholders: {' '.join(PLACEHOLDERS)}"]
        if not getattr(self.bot.intents, "members", True):
            lines.append("\n⚠️ SYKE's **Server Members** intent is off, so Discord won't tell him about joins/leaves.")
        await ctx.reply(embed=embed("📋 Join & leave announcements", "\n".join(lines), BRAND))

    async def _set_channel(self, ctx, keys: tuple[str, ...], channel, label: str) -> None:
        if channel is None:
            self.storage.update_config(ctx.guild.id, KEY, **{k: None for k in keys})
            await ctx.reply(embed=embed(f"{label} announcements off", "SYKE won't post them anymore.", WARN))
            return
        perms = channel.permissions_for(ctx.guild.me)
        if not (perms.view_channel and perms.send_messages and perms.embed_links):
            await ctx.reply(embed=embed("SYKE can't post there", f"Give SYKE **Send Messages** and **Embed Links** "
                                        f"in {channel.mention}.", DANGER))
            return
        self.storage.update_config(ctx.guild.id, KEY, **{k: channel.id for k in keys})
        extra = ("" if ctx.guild.me.guild_permissions.view_audit_log or "leave_channel" not in keys
                 else "\n*Tip: give SYKE **View Audit Log** so leave cards can say when someone was kicked or "
                      "banned.*")
        await ctx.reply(embed=embed(f"✅ {label} announcements on", f"They'll go to {channel.mention}. "
                                    f"Preview with `{self._p(ctx)}joinleave test`.{extra}", OK))

    @joinleave.command(name="channel", aliases=["both", "set"], help="Joins and leaves both go here")
    async def jl_channel(self, ctx: commands.Context, channel: discord.TextChannel) -> None:
        await self._set_channel(ctx, ("join_channel", "leave_channel"), channel, "Join & leave")

    @joinleave.command(name="join", aliases=["joins"], help="Where join announcements go (or `off`)")
    async def jl_join(self, ctx: commands.Context, *, channel: str) -> None:
        await self._set_channel(ctx, ("join_channel",), await self._parse(ctx, channel), "Join")

    @joinleave.command(name="leave", aliases=["leaves"], help="Where leave announcements go (or `off`)")
    async def jl_leave(self, ctx: commands.Context, *, channel: str) -> None:
        await self._set_channel(ctx, ("leave_channel",), await self._parse(ctx, channel), "Leave")

    async def _parse(self, ctx, text: str):
        if text.strip().lower() in ("off", "none", "disable", "stop"):
            return None
        return await commands.TextChannelConverter().convert(ctx, text.strip())

    async def _set_text(self, ctx, key: str, text: str, label: str) -> None:
        text = text.strip()
        if text.lower() in ("reset", "default", "clear"):
            self.storage.update_config(ctx.guild.id, KEY, **{key: None})
            await ctx.reply(embed=embed(f"✅ {label} line reset", "Back to SYKE's default.", OK))
            return
        if len(text) > TEXT_LIMIT:
            await ctx.reply(embed=embed("Too long", f"Keep it under {TEXT_LIMIT} characters.", WARN))
            return
        self.storage.update_config(ctx.guild.id, KEY, **{key: text})
        await ctx.reply(embed=embed(f"✅ {label} line set", f"{text}\n\nPreview with "
                                    f"`{self._p(ctx)}joinleave test`.", OK))

    @joinleave.command(name="joinmessage", aliases=["jointext", "joinmsg"], help="Custom join line (`reset` to undo)")
    async def jl_joinmessage(self, ctx: commands.Context, *, text: str) -> None:
        await self._set_text(ctx, "join_text", text, "Join")

    @joinleave.command(name="leavemessage", aliases=["leavetext", "leavemsg"],
                       help="Custom leave line (`reset` to undo)")
    async def jl_leavemessage(self, ctx: commands.Context, *, text: str) -> None:
        await self._set_text(ctx, "leave_text", text, "Leave")

    @joinleave.command(name="test", aliases=["preview"], help="Preview the join and leave cards here")
    async def jl_test(self, ctx: commands.Context) -> None:
        cfg = self._cfg(ctx.guild.id)
        for content, card, view in (self.join_message(ctx.author, cfg, self._inviter(ctx.guild, ctx.author)),
                                    self.leave_message(ctx.author, cfg)):
            await ctx.send(content=content, embed=card, view=view, allowed_mentions=discord.AllowedMentions.none())

    @joinleave.command(name="off", aliases=["disable", "stop"], help="Stop all join and leave announcements")
    async def jl_off(self, ctx: commands.Context) -> None:
        self.storage.update_config(ctx.guild.id, KEY, join_channel=None, leave_channel=None)
        await ctx.reply(embed=embed("Join & leave announcements off", "SYKE won't post joins or leaves.", WARN))
