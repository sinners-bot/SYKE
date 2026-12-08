"""Message & member logs: deletions, edits, purges, nickname and role changes, posted to a log channel.

    logs                        settings
    logs channel #ch            everything goes to #ch
    logs messages #ch | off     deleted / edited / purged messages
    logs members #ch | off      nickname and role changes
    logs ignore #ch             don't log a channel (run again to stop ignoring)
    logs bots on | off          include bot messages (off by default)
    logs off                    stop all logging

Logs cover everyone: they're a moderation record, so SYKE's `optout` (which is about SYKE reading people for
fun features) doesn't hide anyone from them. Things SYKE removed itself are marked. Mod actions (bans, warns,
timeouts) keep going to `modlog`.
"""

from __future__ import annotations

import contextlib
import io
import logging
from datetime import datetime, timedelta, timezone

import discord
from discord.ext import commands

from . import removed
from .moderation import BRAND, DANGER, OK, WARN, embed, moderator

log = logging.getLogger("syke.messagelogs")

KEY = "logs"
DELETE_COLOUR = discord.Colour.from_str("#EF4444")
EDIT_COLOUR = discord.Colour.from_str("#F59E0B")
MEMBER_COLOUR = discord.Colour.from_str("#3B82F6")
AUDIT_WINDOW = 15


def clip(text: str, limit: int = 1024) -> str:
    text = text or ""
    return text if len(text) <= limit else text[: limit - 1] + "…"


class MessageLogs(commands.Cog, name="Logs"):
    def __init__(self, bot) -> None:
        self.bot = bot
        self.storage = bot.storage

    def _cfg(self, gid: int) -> dict:
        return self.storage.get_config(gid, KEY) or {}

    def _p(self, ctx) -> str:
        return self.bot.prefix_for(ctx.guild.id) if hasattr(self.bot, "prefix_for") else "!"

    def _target(self, guild, cfg: dict, kind: str, source_channel_id: int | None = None):
        cid = cfg.get(kind)
        if not cid or (source_channel_id is not None and (source_channel_id == cid
                                                           or source_channel_id in (cfg.get("ignore") or []))):
            return None
        channel = guild.get_channel(cid)
        if channel is None:
            return None
        perms = channel.permissions_for(guild.me)
        return channel if perms.send_messages and perms.embed_links else None

    async def _post(self, channel, card: discord.Embed, file: discord.File | None = None) -> None:
        try:
            await channel.send(embed=card, file=file, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            log.warning("Couldn't post a log in %s", channel.guild.id, exc_info=True)

    def _skip_author(self, cfg: dict, author) -> bool:
        return (getattr(author, "bot", False) and not cfg.get("bots"))

    # --- messages ---

    def delete_card(self, message) -> discord.Embed:
        author = message.author
        card = discord.Embed(title="🗑️ Message deleted", colour=DELETE_COLOUR, timestamp=datetime.now(timezone.utc),
                             description=clip(message.content or "*(no text)*", 4000))
        card.set_author(name=f"{author} ({author.id})", icon_url=author.display_avatar.url)
        card.add_field(name="Channel", value=message.channel.mention, inline=True)
        card.add_field(name="Sent", value=f"<t:{int(message.created_at.timestamp())}:R>", inline=True)
        if message.attachments:
            card.add_field(name="Attachments", value=clip("\n".join(a.filename for a in message.attachments)),
                           inline=False)
        if removed.was_removed(message.id):
            card.add_field(name="Removed by", value="SYKE (automod / restrictions / channel rules)", inline=False)
        card.set_footer(text=f"Message {message.id}")
        return card

    @commands.Cog.listener()
    async def on_message_delete(self, message) -> None:
        guild = message.guild
        if guild is None:
            return
        cfg = self._cfg(guild.id)
        channel = self._target(guild, cfg, "messages", message.channel.id)
        if channel is None or self._skip_author(cfg, message.author):
            return
        await self._post(channel, self.delete_card(message))

    @commands.Cog.listener()
    async def on_raw_message_delete(self, payload) -> None:
        if payload.cached_message is not None or payload.guild_id is None:
            return                                              # cached ones are handled above
        guild = self.bot.get_guild(payload.guild_id)
        if guild is None:
            return
        cfg = self._cfg(guild.id)
        channel = self._target(guild, cfg, "messages", payload.channel_id)
        if channel is None:
            return
        card = discord.Embed(title="🗑️ Message deleted", colour=DELETE_COLOUR, timestamp=datetime.now(timezone.utc),
                             description=f"In <#{payload.channel_id}> — sent before SYKE last restarted, so its "
                                         "text wasn't in memory.")
        card.add_field(name="Sent", value=f"<t:{int(discord.utils.snowflake_time(payload.message_id).timestamp())}:R>")
        card.set_footer(text=f"Message {payload.message_id}")
        await self._post(channel, card)

    @commands.Cog.listener()
    async def on_raw_bulk_message_delete(self, payload) -> None:
        if payload.guild_id is None:
            return
        guild = self.bot.get_guild(payload.guild_id)
        if guild is None:
            return
        cfg = self._cfg(guild.id)
        channel = self._target(guild, cfg, "messages", payload.channel_id)
        if channel is None:
            return
        cached = sorted(payload.cached_messages, key=lambda m: m.id)
        card = discord.Embed(title=f"🧹 {len(payload.message_ids)} messages purged", colour=DELETE_COLOUR,
                             timestamp=datetime.now(timezone.utc),
                             description=f"In <#{payload.channel_id}>."
                             + (f" {len(cached)} were in memory — attached." if cached else ""))
        file = None
        if cached:
            lines = [f"[{m.created_at:%Y-%m-%d %H:%M}] {m.author.name} ({m.author.id}): {m.content}"
                     + "".join(f" [file: {a.filename}]" for a in m.attachments) for m in cached]
            file = discord.File(io.BytesIO("\n".join(lines).encode()), filename=f"purge-{payload.channel_id}.txt")
        await self._post(channel, card, file)

    def edit_card(self, before, after) -> discord.Embed:
        author = after.author
        card = discord.Embed(title="✏️ Message edited", colour=EDIT_COLOUR, timestamp=datetime.now(timezone.utc),
                             description=f"[Jump to message]({after.jump_url}) in {after.channel.mention}")
        card.set_author(name=f"{author} ({author.id})", icon_url=author.display_avatar.url)
        card.add_field(name="Before", value=clip(before.content or "*(no text)*"), inline=False)
        card.add_field(name="After", value=clip(after.content or "*(no text)*"), inline=False)
        card.set_footer(text=f"Message {after.id}")
        return card

    @commands.Cog.listener()
    async def on_message_edit(self, before, after) -> None:
        guild = after.guild
        if guild is None or before.content == after.content:
            return                                              # link previews loading aren't edits
        cfg = self._cfg(guild.id)
        channel = self._target(guild, cfg, "messages", after.channel.id)
        if channel is None or self._skip_author(cfg, after.author):
            return
        await self._post(channel, self.edit_card(before, after))

    # --- members ---

    async def _who(self, guild, target_id: int, action) -> str:
        if not guild.me.guild_permissions.view_audit_log:
            return ""
        since = datetime.now(timezone.utc) - timedelta(seconds=AUDIT_WINDOW)
        with contextlib.suppress(discord.HTTPException):
            async for entry in guild.audit_logs(limit=5, action=action):
                if entry.created_at >= since and getattr(entry.target, "id", None) == target_id:
                    return getattr(entry.user, "mention", "")
        return ""

    @commands.Cog.listener()
    async def on_member_update(self, before, after) -> None:
        guild = after.guild
        cfg = self._cfg(guild.id)
        channel = self._target(guild, cfg, "members")
        if channel is None or self._skip_author(cfg, after):
            return
        if before.nick != after.nick:
            card = discord.Embed(title="📝 Nickname changed", colour=MEMBER_COLOUR, timestamp=datetime.now(timezone.utc),
                                 description=f"{after.mention}\n**Before:** {discord.utils.escape_markdown(before.nick or before.name)}"
                                             f"\n**After:** {discord.utils.escape_markdown(after.nick or after.name)}")
            card.set_author(name=f"{after} ({after.id})", icon_url=after.display_avatar.url)
            who = await self._who(guild, after.id, discord.AuditLogAction.member_update)
            if who:
                card.add_field(name="By", value=who)
            await self._post(channel, card)
        added = [r for r in after.roles if r not in before.roles]
        lost = [r for r in before.roles if r not in after.roles]
        if added or lost:
            lines = [*(f"➕ {r.mention}" for r in added), *(f"➖ {r.mention}" for r in lost)]
            card = discord.Embed(title="🎭 Roles updated", colour=MEMBER_COLOUR, timestamp=datetime.now(timezone.utc),
                                 description=f"{after.mention}\n" + clip("\n".join(lines), 3900))
            card.set_author(name=f"{after} ({after.id})", icon_url=after.display_avatar.url)
            who = await self._who(guild, after.id, discord.AuditLogAction.member_role_update)
            if who:
                card.add_field(name="By", value=who)
            await self._post(channel, card)

    # --- commands ---

    @commands.group(name="logs", aliases=["logging", "messagelogs", "serverlogs"], invoke_without_command=True,
                    case_insensitive=True, help="Log deleted/edited messages and role/nickname changes")
    @commands.guild_only()
    @moderator("manage_guild")
    async def logs(self, ctx: commands.Context) -> None:
        cfg, p = self._cfg(ctx.guild.id), self._p(ctx)

        def where(k):
            ch = ctx.guild.get_channel(cfg.get(k) or 0)
            return ch.mention if ch else "off"
        ignored = " ".join(f"<#{c}>" for c in (cfg.get("ignore") or [])) or "none"
        audit = ctx.guild.me.guild_permissions.view_audit_log
        await ctx.reply(embed=embed(
            "📜 Logs", f"**Messages** (deleted, edited, purged): {where('messages')}\n"
            f"**Members** (nicknames, roles): {where('members')}\n**Ignored channels:** {ignored}\n"
            f"**Bot messages:** {'logged' if cfg.get('bots') else 'skipped'}\n\n"
            f"`{p}logs channel #ch` · `{p}logs messages #ch` · `{p}logs members #ch` · `{p}logs ignore #ch` · "
            f"`{p}logs off`" + ("" if audit else "\n\n*Give SYKE **View Audit Log** to see who changed roles "
                                             "and nicknames.*"), BRAND))

    async def _set(self, ctx, kinds: tuple[str, ...], text: str | None) -> None:
        if text and text.strip().lower() in ("off", "none", "disable", "stop"):
            self.storage.update_config(ctx.guild.id, KEY, **{k: None for k in kinds})
            await ctx.reply(embed=embed("Logging off", f"{' & '.join(kinds).capitalize()} logs stopped.", WARN))
            return
        try:
            channel = await commands.TextChannelConverter().convert(ctx, (text or "").strip())
        except commands.BadArgument:
            await ctx.reply(embed=embed("Which channel?", f"`{self._p(ctx)}logs {kinds[0] if len(kinds) == 1 else 'channel'} "
                                        "#channel` (or `off`)", WARN))
            return
        perms = channel.permissions_for(ctx.guild.me)
        if not (perms.send_messages and perms.embed_links and perms.attach_files):
            await ctx.reply(embed=embed("SYKE can't post there", f"Give SYKE **Send Messages**, **Embed Links** and "
                                        f"**Attach Files** in {channel.mention}.", DANGER))
            return
        self.storage.update_config(ctx.guild.id, KEY, **{k: channel.id for k in kinds})
        await ctx.reply(embed=embed("✅ Logging on", f"{' & '.join(kinds).capitalize()} logs go to {channel.mention}. "
                                    "Keep that channel private to staff.", OK))

    @logs.command(name="channel", aliases=["all", "set"], help="Send every log to one channel")
    async def logs_channel(self, ctx: commands.Context, *, channel: str) -> None:
        await self._set(ctx, ("messages", "members"), channel)

    @logs.command(name="messages", aliases=["message", "msgs"], help="Deleted/edited/purged messages: #ch or off")
    async def logs_messages(self, ctx: commands.Context, *, channel: str) -> None:
        await self._set(ctx, ("messages",), channel)

    @logs.command(name="members", aliases=["member", "roles"], help="Nickname and role changes: #ch or off")
    async def logs_members(self, ctx: commands.Context, *, channel: str) -> None:
        await self._set(ctx, ("members",), channel)

    @logs.command(name="ignore", aliases=["unignore", "skip"], help="Don't log a channel (toggle)")
    async def logs_ignore(self, ctx: commands.Context, channel: discord.TextChannel) -> None:
        ignored = list(self._cfg(ctx.guild.id).get("ignore") or [])
        if channel.id in ignored:
            ignored.remove(channel.id)
            msg = f"{channel.mention} is logged again."
        else:
            ignored.append(channel.id)
            msg = f"{channel.mention} won't be logged."
        self.storage.update_config(ctx.guild.id, KEY, ignore=ignored)
        await ctx.reply(embed=embed("✅ Saved", msg, OK))

    @logs.command(name="bots", help="Include bot messages: on or off")
    async def logs_bots(self, ctx: commands.Context, toggle: str) -> None:
        on = toggle.lower() in ("on", "yes", "true", "1")
        self.storage.update_config(ctx.guild.id, KEY, bots=True if on else None)
        await ctx.reply(embed=embed("✅ Saved", f"Bot messages are {'now' if on else 'no longer'} logged.", OK))

    @logs.command(name="off", aliases=["disable", "stop"], help="Stop all logging")
    async def logs_off(self, ctx: commands.Context) -> None:
        self.storage.update_config(ctx.guild.id, KEY, messages=None, members=None)
        await ctx.reply(embed=embed("Logging off", "SYKE won't post logs.", WARN))
