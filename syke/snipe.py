"""Snipe: see the last message someone deleted in this channel — with a remark from SYKE.

    snipe            the most recent deletion here
    snipe 3          the third most recent (up to 5)
    snipe clear      mods: forget this channel's deletions
    snipe off / on   admins: turn snipe off or on for the server (on by default)

Guard rails, so it's a joke and not a leak:
- only messages deleted in the last 15 minutes, kept in memory (gone on restart);
- never people who used `optout` (or are blacklisted), never bots;
- never something SYKE removed on purpose (automod, restrictions, media-only, autodelete, afflictions) and never
  bulk/purge deletions;
- if SYKE can read the audit log, never something a moderator deleted.
"""

from __future__ import annotations

import contextlib
import logging
import random
import time
from collections import deque
from datetime import datetime, timedelta, timezone

import discord
from discord.ext import commands

from . import removed
from .moderation import BRAND, OK, WARN, embed, moderator

log = logging.getLogger("syke.snipe")

KEY = "snipe"
KEEP = 5
WINDOW = 15 * 60
MOD_WINDOW = 30 * 60
QUIPS = (
    "Deleting it didn't make it disappear. It made it interesting.",
    "Bold of you to think delete means gone.",
    "Second thoughts? SYKE has a better memory than you.",
    "Delete button pressed. Evidence preserved.",
    "That was a whole sentence, and then it wasn't.",
    "Regret, captured in high definition.",
    "You can run, but you can't Ctrl+Z the group chat.",
    "Caught in 4K. Well, 720p. Still caught.",
    "Thought you were sneaky. You were not.",
    "SYKE saw that. Everyone else is about to.",
)


class Snipe(commands.Cog, name="Snipe"):
    def __init__(self, bot) -> None:
        self.bot = bot
        self.storage = bot.storage
        self._gone: dict[int, deque] = {}

    def _enabled(self, gid: int) -> bool:
        return (self.storage.get_config(gid, KEY) or {}).get("enabled", True)

    @commands.Cog.listener()
    async def on_message_delete(self, message) -> None:
        guild, author = message.guild, message.author
        if guild is None or author.bot or getattr(message, "webhook_id", None):
            return
        if removed.was_removed(message.id) or not self._enabled(guild.id):
            return
        if not (message.content or message.attachments):
            return
        if author.id in self.storage.optouts(guild.id):
            return
        self._gone.setdefault(message.channel.id, deque(maxlen=KEEP)).appendleft({
            "id": message.id, "author_id": author.id, "name": getattr(author, "display_name", author.name),
            "avatar": author.display_avatar.url, "content": message.content or "",
            "files": [a.filename for a in message.attachments][:10],
            "created": message.created_at.timestamp(), "deleted": time.time(),
        })

    def recent(self, channel_id: int, now: float | None = None) -> list[dict]:
        now = time.time() if now is None else now
        q = self._gone.get(channel_id)
        if not q:
            return []
        fresh = [e for e in q if now - e["deleted"] <= WINDOW]
        self._gone[channel_id] = deque(fresh, maxlen=KEEP)
        return fresh

    async def _mod_removed(self, channel, entry) -> bool:
        """Did a moderator (not the author) delete it? Only checkable with View Audit Log."""
        guild = channel.guild
        if not guild.me.guild_permissions.view_audit_log:
            return False
        since = datetime.fromtimestamp(entry["deleted"], tz=timezone.utc) - timedelta(seconds=MOD_WINDOW)
        with contextlib.suppress(discord.HTTPException):
            async for log_entry in guild.audit_logs(limit=15, action=discord.AuditLogAction.message_delete):
                if log_entry.created_at < since:
                    break
                extra_channel = getattr(getattr(log_entry, "extra", None), "channel", None)
                if getattr(log_entry.target, "id", None) == entry["author_id"] \
                        and getattr(extra_channel, "id", None) == channel.id:
                    return True
        return False

    @commands.group(name="snipe", invoke_without_command=True, case_insensitive=True,
                    help="See the last deleted message here: snipe [1-5]")
    @commands.guild_only()
    @commands.cooldown(1, 5, commands.BucketType.user)
    async def snipe(self, ctx: commands.Context, which: int = 1) -> None:
        if not self._enabled(ctx.guild.id):
            await ctx.reply(embed=embed("Snipe is off here", "The admins turned it off for this server.", WARN))
            return
        entries = self.recent(ctx.channel.id)
        if not 1 <= which <= KEEP:
            which = 1
        if len(entries) < which:
            await ctx.reply(embed=embed("Nothing to snipe", "No deleted messages here in the last 15 minutes. "
                                        "Everyone's behaving. Suspicious.", BRAND))
            return
        entry = entries[which - 1]
        if entry["author_id"] in self.storage.optouts(ctx.guild.id) or await self._mod_removed(ctx.channel, entry):
            self._gone[ctx.channel.id] = deque([e for e in entries if e is not entry], maxlen=KEEP)
            await ctx.reply(embed=embed("Not that one", "That message was removed for a reason — SYKE isn't "
                                        "bringing it back.", WARN))
            return
        card = discord.Embed(description=entry["content"][:4000] or "*(no text)*", colour=BRAND,
                             timestamp=datetime.fromtimestamp(entry["created"], tz=timezone.utc))
        card.set_author(name=entry["name"], icon_url=entry["avatar"])
        if entry["files"]:
            card.add_field(name="Attachments", value="\n".join(f"📎 {discord.utils.escape_markdown(f)}"
                                                               for f in entry["files"])[:1024], inline=False)
        card.add_field(name="​", value=f"deleted <t:{int(entry['deleted'])}:R>", inline=False)
        card.set_footer(text=random.choice(QUIPS))
        await ctx.reply(embed=card, allowed_mentions=discord.AllowedMentions.none())

    @snipe.command(name="clear", aliases=["wipe", "forget"], help="Forget this channel's deleted messages")
    @moderator("manage_messages")
    async def sn_clear(self, ctx: commands.Context) -> None:
        self._gone.pop(ctx.channel.id, None)
        await ctx.reply(embed=embed("🧽 Forgotten", "Nothing left to snipe in this channel.", OK))

    @snipe.command(name="off", aliases=["disable"], help="Turn snipe off for the server")
    @moderator("manage_guild")
    async def sn_off(self, ctx: commands.Context) -> None:
        self.storage.update_config(ctx.guild.id, KEY, enabled=False)
        for ch in [c for c in self._gone if ctx.guild.get_channel(c)]:
            self._gone.pop(ch, None)
        await ctx.reply(embed=embed("Snipe off", "Nobody can snipe deleted messages here now.", WARN))

    @snipe.command(name="on", aliases=["enable"], help="Turn snipe back on")
    @moderator("manage_guild")
    async def sn_on(self, ctx: commands.Context) -> None:
        self.storage.update_config(ctx.guild.id, KEY, enabled=None)
        await ctx.reply(embed=embed("Snipe on", "Deleted messages can be sniped for 15 minutes.", OK))
