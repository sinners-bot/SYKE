"""Snipe: see the last message someone deleted in this channel — with a remark from SYKE.

    snipe            the most recent deletion here
    snipe 3          the third most recent (up to 5)
    editsnipe [n]    the last edit here: what it said before and after
    reactionsnipe [n] the last reaction someone took back
    snipe clear      mods: forget this channel's deletions, edits and reactions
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
EDIT_QUIPS = (
    "Editing history doesn't erase it.",
    "The first draft was more honest.",
    "Ctrl+C, Ctrl+V, caught.",
    "Revisionist history, live.",
    "SYKE remembers the director's cut.",
)
REACT_QUIPS = (
    "Commitment issues, but make it emoji.",
    "Reacted, regretted, recorded.",
    "That reaction was real for a second.",
    "Took it back. SYKE didn't.",
)


class Snipe(commands.Cog, name="Snipe"):
    def __init__(self, bot) -> None:
        self.bot = bot
        self.storage = bot.storage
        self._gone: dict[int, deque] = {}
        self._edits: dict[int, deque] = {}
        self._reacts: dict[int, deque] = {}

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

    @staticmethod
    def _fresh(store: dict, channel_id: int, stamp: str, now: float | None = None) -> list[dict]:
        now = time.time() if now is None else now
        q = store.get(channel_id)
        if not q:
            return []
        fresh = [e for e in q if now - e[stamp] <= WINDOW]
        store[channel_id] = deque(fresh, maxlen=KEEP)
        return fresh

    def recent(self, channel_id: int, now: float | None = None) -> list[dict]:
        return self._fresh(self._gone, channel_id, "deleted", now)

    def recent_edits(self, channel_id: int, now: float | None = None) -> list[dict]:
        return self._fresh(self._edits, channel_id, "edited", now)

    def recent_reactions(self, channel_id: int, now: float | None = None) -> list[dict]:
        return self._fresh(self._reacts, channel_id, "removed", now)

    @commands.Cog.listener()
    async def on_message_edit(self, before, after) -> None:
        guild, author = after.guild, after.author
        if guild is None or author.bot or getattr(after, "webhook_id", None) or before.content == after.content:
            return
        if not before.content or not self._enabled(guild.id) or author.id in self.storage.optouts(guild.id):
            return
        self._edits.setdefault(after.channel.id, deque(maxlen=KEEP)).appendleft({
            "author_id": author.id, "name": getattr(author, "display_name", author.name),
            "avatar": author.display_avatar.url, "before": before.content, "after": after.content or "",
            "jump": after.jump_url, "edited": time.time()})

    @commands.Cog.listener()
    async def on_raw_reaction_remove(self, payload) -> None:
        if payload.guild_id is None:
            return
        guild = self.bot.get_guild(payload.guild_id) if hasattr(self.bot, "get_guild") else None
        if guild is None or not self._enabled(guild.id) or payload.user_id in self.storage.optouts(guild.id):
            return
        user = guild.get_member(payload.user_id) or (self.bot.get_user(payload.user_id)
                                                     if hasattr(self.bot, "get_user") else None)
        if user is None or user.bot:
            return
        self._reacts.setdefault(payload.channel_id, deque(maxlen=KEEP)).appendleft({
            "author_id": user.id, "name": getattr(user, "display_name", user.name),
            "avatar": user.display_avatar.url, "emoji": str(payload.emoji),
            "jump": f"https://discord.com/channels/{payload.guild_id}/{payload.channel_id}/{payload.message_id}",
            "removed": time.time()})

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

    async def _pick(self, ctx, entries: list[dict], which: int, what: str) -> dict | None:
        if not self._enabled(ctx.guild.id):
            await ctx.reply(embed=embed("Snipe is off here", "The admins turned it off for this server.", WARN))
            return None
        which = which if 1 <= which <= KEEP else 1
        if len(entries) < which or entries[which - 1]["author_id"] in self.storage.optouts(ctx.guild.id):
            await ctx.reply(embed=embed("Nothing to snipe", f"No {what} here in the last 15 minutes.", BRAND))
            return None
        return entries[which - 1]

    @commands.command(name="editsnipe", aliases=["esnipe", "es"], help="See what a message said before it was edited")
    @commands.guild_only()
    @commands.cooldown(1, 5, commands.BucketType.user)
    async def editsnipe(self, ctx: commands.Context, which: int = 1) -> None:
        entry = await self._pick(ctx, self.recent_edits(ctx.channel.id), which, "edited messages")
        if entry is None:
            return
        card = discord.Embed(colour=BRAND, description=f"[Jump to message]({entry['jump']})")
        card.set_author(name=entry["name"], icon_url=entry["avatar"])
        card.add_field(name="Before", value=entry["before"][:1024], inline=False)
        card.add_field(name="After", value=(entry["after"] or "*(no text)*")[:1024], inline=False)
        card.add_field(name="\u200b", value=f"edited <t:{int(entry['edited'])}:R>", inline=False)
        card.set_footer(text=random.choice(EDIT_QUIPS))
        await ctx.reply(embed=card, allowed_mentions=discord.AllowedMentions.none())

    @commands.command(name="reactionsnipe", aliases=["rsnipe", "rs"], help="See the last reaction someone took back")
    @commands.guild_only()
    @commands.cooldown(1, 5, commands.BucketType.user)
    async def reactionsnipe(self, ctx: commands.Context, which: int = 1) -> None:
        entry = await self._pick(ctx, self.recent_reactions(ctx.channel.id), which, "removed reactions")
        if entry is None:
            return
        card = discord.Embed(colour=BRAND, description=f"**{discord.utils.escape_markdown(entry['name'])}** took back "
                             f"{entry['emoji']} on [this message]({entry['jump']}) <t:{int(entry['removed'])}:R>.")
        card.set_author(name=entry["name"], icon_url=entry["avatar"])
        card.set_footer(text=random.choice(REACT_QUIPS))
        await ctx.reply(embed=card, allowed_mentions=discord.AllowedMentions.none())

    @snipe.command(name="clear", aliases=["wipe", "forget"], help="Forget this channel's deleted messages")
    @moderator("manage_messages")
    async def sn_clear(self, ctx: commands.Context) -> None:
        self._gone.pop(ctx.channel.id, None)
        self._edits.pop(ctx.channel.id, None)
        self._reacts.pop(ctx.channel.id, None)
        await ctx.reply(embed=embed("🧽 Forgotten", "Nothing left to snipe in this channel.", OK))

    @snipe.command(name="off", aliases=["disable"], help="Turn snipe off for the server")
    @moderator("manage_guild")
    async def sn_off(self, ctx: commands.Context) -> None:
        self.storage.update_config(ctx.guild.id, KEY, enabled=False)
        for store in (self._gone, self._edits, self._reacts):
            for ch in [c for c in store if ctx.guild.get_channel(c)]:
                store.pop(ch, None)
        await ctx.reply(embed=embed("Snipe off", "Nobody can snipe deleted messages here now.", WARN))

    @snipe.command(name="on", aliases=["enable"], help="Turn snipe back on")
    @moderator("manage_guild")
    async def sn_on(self, ctx: commands.Context) -> None:
        self.storage.update_config(ctx.guild.id, KEY, enabled=None)
        await ctx.reply(embed=embed("Snipe on", "Deleted messages can be sniped for 15 minutes.", OK))
