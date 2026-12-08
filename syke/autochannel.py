"""Channel automation: autothread and autodelete, each set up with one command.

    autothread #channel [name]          every new message in #channel gets its own thread
    autothread off #channel             stop
    autothread archive #channel 1d      thread auto-archive: 1h, 1d, 3d or 1w
    autothread bots #channel on|off     also thread bot/webhook posts (off by default)

    autodelete #channel 10m [mode]      delete messages 10 minutes after they're sent
                                        mode: all (default) · humans · bots · text (keeps images/videos/files)
    autodelete off #channel             stop

    mediaonly #channel                  only images, videos, audio and GIF/video links; text gets removed
    mediaonly links #channel on|off     also allow any link
    mediaonly warn #channel on|off      the short "media only" note (on by default)
    mediaonly off #channel              stop

Media-only skips bots and mods (Manage Messages) and never touches threads, so pairing it with autothread gives
a clean gallery with the chat in each post's thread.

Autodelete only touches messages sent *after* it was turned on (enabling it never wipes a channel's history),
never deletes pinned messages, and catches up after a restart or outage with a periodic sweep.
"""

from __future__ import annotations

import asyncio
import contextlib
import heapq
import logging
import re
import time
from datetime import datetime, timezone

import discord
from discord.ext import commands, tasks

from .moderation import BRAND, DANGER, OK, WARN, bot_lacks, embed, human_duration, moderator, parse_duration
from . import removed

log = logging.getLogger("syke.autochannel")

THREAD_KEY = "autothread"
DELETE_KEY = "autodelete"
MEDIA_KEY = "mediaonly"
MEDIA_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".heic", ".heif", ".avif", ".tif", ".tiff",
             ".mp4", ".mov", ".webm", ".mkv", ".m4v", ".avi", ".mp3", ".wav", ".ogg", ".oga", ".flac", ".m4a", ".opus")
MEDIA_EMBEDS = {"image", "gifv", "video"}
URL_RE = re.compile(r"https?://\S+", re.I)
EMBED_WAIT = 3.0          # Discord adds link previews a moment after the message arrives
WARN_EVERY = 30           # seconds between "media only" notes for the same person
MAX_CHANNELS = 25
ARCHIVE = {"1h": 60, "1d": 1440, "3d": 4320, "1w": 10080}
ARCHIVE_NAMES = {60: "1 hour", 1440: "1 day", 4320: "3 days", 10080: "1 week"}
DEFAULT_THREAD_NAME = "{content}"
MIN_DELETE = 5
MAX_DELETE = 14 * 86400
BULK_LIMIT = 14 * 86400 - 3600         # Discord bulk-deletes only messages younger than 14 days
MODES = {"all": "all", "everything": "all", "humans": "humans", "users": "humans", "people": "humans",
         "bots": "bots", "text": "text", "textonly": "text", "nomedia": "text"}
MODE_TEXT = {"all": "every message", "humans": "messages from people (not bots)", "bots": "bot messages",
             "text": "text-only messages (images, videos and files stay)"}
CATCHUP_SCAN = 200
THREADABLE = (discord.MessageType.default, discord.MessageType.reply)


def thread_name(template: str, message) -> str:
    """A thread title from the template: {content} {name} {channel} {date}; never empty, max 100 chars."""
    first_line = (message.clean_content or "").strip().split("\n", 1)[0]
    content = first_line[:80] + ("…" if len(first_line) > 80 else "")
    author = getattr(message.author, "display_name", None) or message.author.name
    name = (template.replace("{content}", content).replace("{name}", author)
            .replace("{channel}", getattr(message.channel, "name", "")).replace(
                "{date}", datetime.now(timezone.utc).strftime("%Y-%m-%d"))).strip()
    return (name or f"{author}'s post")[:100]


def is_media_attachment(att) -> bool:
    ct = (getattr(att, "content_type", None) or "").lower()
    return ct.startswith(("image/", "video/", "audio/")) or (att.filename or "").lower().endswith(MEDIA_EXT)


def has_media(message, allow_links: bool = False) -> bool:
    """True if the message carries an image/video/audio file, a GIF/image/video link preview, or (when links are
    allowed) any link. Text alongside media is fine."""
    if any(is_media_attachment(a) for a in message.attachments):
        return True
    for e in message.embeds:
        if e.type in MEDIA_EMBEDS or (e.video and e.video.url) or (e.type != "rich" and e.image and e.image.url):
            return True
    return bool(allow_links and URL_RE.search(message.content or ""))


def matches_mode(message, mode: str) -> bool:
    is_bot = bool(message.author.bot or getattr(message, "webhook_id", None))
    if mode == "humans":
        return not is_bot
    if mode == "bots":
        return is_bot
    if mode == "text":
        return not (message.attachments or message.embeds or message.stickers)
    return True


class AutoChannels(commands.Cog, name="Auto Thread & Delete"):
    def __init__(self, bot) -> None:
        self.bot = bot
        self.storage = bot.storage
        self._queue: list[tuple[float, int, int]] = []     # (delete_at, channel_id, message_id)
        self._queued: set[int] = set()
        self._pins: dict[int, tuple[float, set[int]]] = {}
        self._warned: set[tuple[int, str]] = set()
        self._media_notes: dict[tuple[int, int], float] = {}

    async def cog_load(self) -> None:
        self._deleter.start()
        self._catchup.start()

    def cog_unload(self) -> None:
        self._deleter.cancel()
        self._catchup.cancel()

    def _threads(self, gid: int) -> dict:
        return dict(self.storage.get_config(gid, THREAD_KEY).get("channels") or {})

    def _deletes(self, gid: int) -> dict:
        return dict(self.storage.get_config(gid, DELETE_KEY).get("channels") or {})

    def _media(self, gid: int) -> dict:
        return dict(self.storage.get_config(gid, MEDIA_KEY).get("channels") or {})

    def _p(self, ctx) -> str:
        return self.bot.prefix_for(ctx.guild.id) if hasattr(self.bot, "prefix_for") else "!"

    def _me(self) -> int:
        return getattr(getattr(self.bot, "user", None), "id", 0)

    def _warn_once(self, gid: int, what: str) -> None:
        if (gid, what) not in self._warned:
            self._warned.add((gid, what))
            log.warning("Auto-channel %s failed in %s (missing permission?)", what, gid)

    # --- listener ---

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        guild = message.guild
        if guild is None or isinstance(message.channel, discord.Thread):
            return
        cid = str(message.channel.id)
        mo = self._media(guild.id).get(cid)
        if mo is not None and await self._media_only(message, mo):
            return                                          # removed: don't thread or queue it
        t = self._threads(guild.id).get(cid)
        if t:
            await self._autothread(message, t)
        d = self._deletes(guild.id).get(cid)
        if d:
            self._enqueue_if_due(message, d)

    async def _media_only(self, message, cfg: dict) -> bool:
        """Remove a non-media message from a media-only channel. True if it was removed."""
        author = message.author
        if author.id == self._me() or author.bot or message.webhook_id or message.type not in THREADABLE:
            return False
        perms = message.channel.permissions_for(author)
        if getattr(perms, "manage_messages", False) or getattr(perms, "administrator", False):
            return False                                        # mods can post notices
        if has_media(message, cfg.get("links", False)):
            return False
        if URL_RE.search(message.content or ""):                 # give Discord a moment to add the link preview
            await asyncio.sleep(EMBED_WAIT)
            with contextlib.suppress(discord.HTTPException):
                message = await message.channel.fetch_message(message.id)
                if has_media(message, cfg.get("links", False)):
                    return False
        removed.mark(getattr(message, "id", None))
        try:
            await message.delete()
        except discord.NotFound:
            return True
        except discord.HTTPException:
            self._warn_once(message.guild.id, "mediaonly")
            return False
        if cfg.get("warn", True):
            key, now = (message.channel.id, author.id), time.monotonic()
            if now - self._media_notes.get(key, 0) >= WARN_EVERY:
                self._media_notes[key] = now
                with contextlib.suppress(discord.HTTPException):
                    await message.channel.send(
                        f"{author.mention} this channel is **media only** — post an image or video, and chat in "
                        "its thread.", delete_after=6, allowed_mentions=discord.AllowedMentions(users=[author]))
        return True

    async def _autothread(self, message, cfg: dict) -> None:
        if message.author.id == self._me() or message.type not in THREADABLE:
            return
        if (message.author.bot or message.webhook_id) and not cfg.get("bots"):
            return
        if getattr(message, "thread", None) is not None:
            return
        try:
            await message.create_thread(name=thread_name(cfg.get("name") or DEFAULT_THREAD_NAME, message),
                                        auto_archive_duration=cfg.get("archive") or 1440,
                                        reason="Autothread")
        except discord.HTTPException:
            self._warn_once(message.guild.id, "autothread")

    def _enqueue_if_due(self, message, cfg: dict) -> None:
        if message.pinned or not matches_mode(message, cfg.get("mode", "all")):
            return
        created = message.created_at.timestamp()
        if created < float(cfg.get("since") or 0):
            return
        if message.id in self._queued:
            return
        self._queued.add(message.id)
        heapq.heappush(self._queue, (created + int(cfg["after"]), message.channel.id, message.id))

    # --- deleting ---

    async def _pinned(self, channel) -> set[int]:
        cached = self._pins.get(channel.id)
        if cached and time.monotonic() - cached[0] < 60:
            return cached[1]
        ids: set[int] = set()
        with contextlib.suppress(discord.HTTPException):
            ids = {m.id for m in await channel.pins()}
        self._pins[channel.id] = (time.monotonic(), ids)
        return ids

    async def flush_due(self, now: float | None = None) -> int:
        """Delete every queued message whose time is up. Returns how many deletions were attempted."""
        now = time.time() if now is None else now
        due: dict[int, list[int]] = {}
        while self._queue and self._queue[0][0] <= now:
            _, cid, mid = heapq.heappop(self._queue)
            self._queued.discard(mid)
            due.setdefault(cid, []).append(mid)
        done = 0
        for cid, mids in due.items():
            channel = self.bot.get_channel(cid)
            if channel is None:
                continue
            cfg = self._deletes(channel.guild.id).get(str(cid))
            if not cfg:                                    # autodelete was turned off meanwhile
                continue
            pinned = await self._pinned(channel)
            mids = [m for m in mids if m not in pinned]
            done += await self._delete(channel, mids, now)
        return done

    async def _delete(self, channel, mids: list[int], now: float) -> int:
        bulk = [m for m in mids if now - discord.utils.snowflake_time(m).timestamp() < BULK_LIMIT]
        single = [m for m in mids if m not in set(bulk)]
        try:
            for i in range(0, len(bulk), 100):
                chunk = bulk[i:i + 100]
                if len(chunk) == 1:
                    single.append(chunk[0])
                    continue
                await channel.delete_messages([discord.Object(id=m) for m in chunk], reason="Autodelete")
            for m in single:
                removed.mark(m)
                with contextlib.suppress(discord.NotFound):
                    await channel.get_partial_message(m).delete()
        except discord.NotFound:
            pass
        except discord.HTTPException:
            self._warn_once(channel.guild.id, "autodelete")
        return len(mids)

    @tasks.loop(seconds=5)
    async def _deleter(self) -> None:
        await self.flush_due()

    @tasks.loop(minutes=10)
    async def _catchup(self) -> None:
        """Pick up messages missed while SYKE was offline (or that skipped on_message), so nothing lingers."""
        for guild in list(self.bot.guilds):
            for cid, cfg in self._deletes(guild.id).items():
                channel = guild.get_channel(int(cid))
                if channel is not None:
                    await self.catch_up(channel, cfg)

    async def catch_up(self, channel, cfg: dict) -> None:
        if bot_lacks(channel.guild, "read_message_history", "manage_messages"):
            return
        since = datetime.fromtimestamp(float(cfg.get("since") or 0), tz=timezone.utc)
        with contextlib.suppress(discord.HTTPException):
            async for m in channel.history(limit=CATCHUP_SCAN, after=since, oldest_first=False):
                self._enqueue_if_due(m, cfg)

    @_deleter.before_loop
    @_catchup.before_loop
    async def _ready(self) -> None:
        await self.bot.wait_until_ready()

    # --- autothread commands ---

    @commands.group(name="autothread", aliases=["autothreads"], invoke_without_command=True,
                    case_insensitive=True, help="Give every message in a channel its own thread")
    @commands.guild_only()
    @moderator("manage_channels")
    async def autothread(self, ctx: commands.Context, channel: discord.TextChannel | None = None, *,
                         name: str | None = None) -> None:
        if channel is None:
            await self._thread_list(ctx)
            return
        channels = self._threads(ctx.guild.id)
        if str(channel.id) not in channels and len(channels) >= MAX_CHANNELS:
            await ctx.reply(embed=embed("Too many", f"Autothread is on in {MAX_CHANNELS} channels already.", WARN))
            return
        perms = channel.permissions_for(ctx.guild.me)
        if not (perms.view_channel and perms.create_public_threads and perms.send_messages_in_threads):
            await ctx.reply(embed=embed("SYKE needs permissions there",
                                        f"Give SYKE **Create Public Threads** and **Send Messages in Threads** in "
                                        f"{channel.mention}.", DANGER))
            return
        cfg = channels.get(str(channel.id)) or {"archive": 1440}
        if name:
            cfg["name"] = name.strip()[:100]
        channels[str(channel.id)] = cfg
        self.storage.update_config(ctx.guild.id, THREAD_KEY, channels=channels)
        p = self._p(ctx)
        await ctx.reply(embed=embed(
            "🧵 Autothread on", f"Every new message in {channel.mention} gets its own thread, named "
            f"`{cfg.get('name') or DEFAULT_THREAD_NAME}`.\n\n"
            f"Thread name: `{p}autothread #{channel.name} <name>` — use {{content}} {{name}} {{date}}\n"
            f"Archive after: `{p}autothread archive #{channel.name} 1h|1d|3d|1w` · "
            f"Bot posts too: `{p}autothread bots #{channel.name} on`\nStop: `{p}autothread off #{channel.name}`",
            OK))

    async def _thread_list(self, ctx) -> None:
        channels, p = self._threads(ctx.guild.id), self._p(ctx)
        lines = []
        for cid, cfg in channels.items():
            ch = ctx.guild.get_channel(int(cid))
            if ch is None:
                continue
            extra = [f"archive {ARCHIVE_NAMES.get(cfg.get('archive') or 1440, '1 day')}"]
            if cfg.get("bots"):
                extra.append("bots too")
            lines.append(f"{ch.mention} — `{cfg.get('name') or DEFAULT_THREAD_NAME}` · {' · '.join(extra)}")
        body = "\n".join(lines) or "Not on anywhere yet."
        await ctx.reply(embed=embed("🧵 Autothread", f"{body}\n\nTurn it on: `{p}autothread #channel`", BRAND))

    async def _thread_edit(self, ctx, channel, **changes) -> bool:
        channels = self._threads(ctx.guild.id)
        cfg = channels.get(str(channel.id))
        if cfg is None:
            await ctx.reply(embed=embed("Autothread isn't on there",
                                        f"Turn it on first: `{self._p(ctx)}autothread {channel.mention}`", WARN))
            return False
        cfg.update(changes)
        channels[str(channel.id)] = cfg
        self.storage.update_config(ctx.guild.id, THREAD_KEY, channels=channels)
        return True

    @autothread.command(name="off", aliases=["remove", "disable", "stop"], help="Stop autothread in a channel")
    async def at_off(self, ctx: commands.Context, channel: discord.TextChannel) -> None:
        channels = self._threads(ctx.guild.id)
        channels.pop(str(channel.id), None)
        self.storage.update_config(ctx.guild.id, THREAD_KEY, channels=channels)
        await ctx.reply(embed=embed("🧵 Autothread off", f"No more automatic threads in {channel.mention}.", WARN))

    @autothread.command(name="archive", help="When threads auto-archive: 1h, 1d, 3d or 1w")
    async def at_archive(self, ctx: commands.Context, channel: discord.TextChannel, after: str) -> None:
        minutes = ARCHIVE.get(after.lower().replace(" ", ""))
        if minutes is None:
            await ctx.reply(embed=embed("Pick one", "Discord allows `1h`, `1d`, `3d` or `1w`.", WARN))
            return
        if await self._thread_edit(ctx, channel, archive=minutes):
            await ctx.reply(embed=embed("✅ Archive set", f"Threads in {channel.mention} archive after "
                                        f"{ARCHIVE_NAMES[minutes]} of quiet.", OK))

    @autothread.command(name="bots", help="Also thread bot and webhook posts: on or off")
    async def at_bots(self, ctx: commands.Context, channel: discord.TextChannel, toggle: str) -> None:
        on = toggle.lower() in ("on", "yes", "true", "1")
        if await self._thread_edit(ctx, channel, bots=on):
            await ctx.reply(embed=embed("✅ Saved", f"Bot posts in {channel.mention} "
                                        f"{'now get' if on else 'no longer get'} threads.", OK))

    @autothread.command(name="list", help="Channels with autothread on")
    async def at_list(self, ctx: commands.Context) -> None:
        await self._thread_list(ctx)

    # --- autodelete commands ---

    @commands.group(name="autodelete", aliases=["autopurge", "autoclean"], invoke_without_command=True,
                    case_insensitive=True, help="Delete messages in a channel a set time after they're sent")
    @commands.guild_only()
    @moderator("manage_messages")
    async def autodelete(self, ctx: commands.Context, channel: discord.TextChannel | None = None,
                         after: str | None = None, mode: str = "all") -> None:
        p = self._p(ctx)
        if channel is None:
            await self._delete_list(ctx)
            return
        if after is None:
            cur = self._deletes(ctx.guild.id).get(str(channel.id))
            if cur:
                await ctx.reply(embed=embed("🧹 Autodelete", f"{channel.mention}: {MODE_TEXT[cur['mode']]} after "
                                            f"**{human_duration(cur['after'])}**.\nStop: `{p}autodelete off "
                                            f"#{channel.name}`", BRAND))
            else:
                await ctx.reply(embed=embed("How long?", f"`{p}autodelete #{channel.name} 10m` — any time from 5s "
                                            "to 14d.", WARN))
            return
        seconds = parse_duration(after)
        if seconds is None or not MIN_DELETE <= seconds <= MAX_DELETE:
            await ctx.reply(embed=embed("That's not a time SYKE can use",
                                        "Use something like `30s`, `10m`, `2h` or `1d` (5 seconds to 14 days).", WARN))
            return
        m = MODES.get(mode.lower())
        if m is None:
            await ctx.reply(embed=embed("Unknown mode", "Pick `all`, `humans`, `bots` or `text` "
                                        "(text deletes only messages without images, videos or files).", WARN))
            return
        perms = channel.permissions_for(ctx.guild.me)
        if not (perms.view_channel and perms.manage_messages and perms.read_message_history):
            await ctx.reply(embed=embed("SYKE needs permissions there",
                                        f"Give SYKE **Manage Messages** and **Read Message History** in "
                                        f"{channel.mention}.", DANGER))
            return
        channels = self._deletes(ctx.guild.id)
        if str(channel.id) not in channels and len(channels) >= MAX_CHANNELS:
            await ctx.reply(embed=embed("Too many", f"Autodelete is on in {MAX_CHANNELS} channels already.", WARN))
            return
        old = channels.get(str(channel.id)) or {}
        channels[str(channel.id)] = {"after": seconds, "mode": m, "since": old.get("since") or time.time()}
        self.storage.update_config(ctx.guild.id, DELETE_KEY, channels=channels)
        await ctx.reply(embed=embed(
            "🧹 Autodelete on", f"In {channel.mention}, SYKE deletes **{MODE_TEXT[m]}** "
            f"**{human_duration(seconds)}** after they're sent.\n\n"
            "• Only messages sent from now on — nothing older is touched.\n• Pinned messages are never deleted.\n"
            f"Stop: `{p}autodelete off #{channel.name}`", OK))

    async def _delete_list(self, ctx) -> None:
        p, lines = self._p(ctx), []
        for cid, cfg in self._deletes(ctx.guild.id).items():
            ch = ctx.guild.get_channel(int(cid))
            if ch is not None:
                lines.append(f"{ch.mention} — {MODE_TEXT[cfg['mode']]} after **{human_duration(cfg['after'])}**")
        body = "\n".join(lines) or "Not on anywhere yet."
        await ctx.reply(embed=embed("🧹 Autodelete", f"{body}\n\nTurn it on: `{p}autodelete #channel 10m` "
                                    "(modes: all · humans · bots · text)", BRAND))

    @autodelete.command(name="off", aliases=["remove", "disable", "stop"], help="Stop autodelete in a channel")
    async def ad_off(self, ctx: commands.Context, channel: discord.TextChannel) -> None:
        channels = self._deletes(ctx.guild.id)
        channels.pop(str(channel.id), None)
        self.storage.update_config(ctx.guild.id, DELETE_KEY, channels=channels)
        self._queue = [q for q in self._queue if q[1] != channel.id]
        heapq.heapify(self._queue)
        await ctx.reply(embed=embed("🧹 Autodelete off", f"Messages in {channel.mention} stay put now.", WARN))

    @autodelete.command(name="list", help="Channels with autodelete on")
    async def ad_list(self, ctx: commands.Context) -> None:
        await self._delete_list(ctx)

    # --- media-only commands ---

    @commands.group(name="mediaonly", aliases=["mediachannel", "imageonly", "imagesonly", "onlymedia"],
                    invoke_without_command=True, case_insensitive=True,
                    help="Only images, videos and GIFs in a channel; text gets removed")
    @commands.guild_only()
    @moderator("manage_messages")
    async def mediaonly(self, ctx: commands.Context, channel: discord.TextChannel | None = None) -> None:
        p = self._p(ctx)
        if channel is None:
            lines = []
            for cid, cfg in self._media(ctx.guild.id).items():
                ch = ctx.guild.get_channel(int(cid))
                if ch is not None:
                    extra = [x for x, on in (("links allowed", cfg.get("links")),
                                             ("no note", not cfg.get("warn", True))) if on]
                    lines.append(ch.mention + (f" — {' · '.join(extra)}" if extra else ""))
            body = "\n".join(lines) or "Not on anywhere yet."
            await ctx.reply(embed=embed("🖼️ Media-only channels", f"{body}\n\nTurn it on: `{p}mediaonly #channel`",
                                        BRAND))
            return
        channels = self._media(ctx.guild.id)
        if str(channel.id) not in channels and len(channels) >= MAX_CHANNELS:
            await ctx.reply(embed=embed("Too many", f"Media-only is on in {MAX_CHANNELS} channels already.", WARN))
            return
        perms = channel.permissions_for(ctx.guild.me)
        if not (perms.view_channel and perms.manage_messages and perms.read_message_history):
            await ctx.reply(embed=embed("SYKE needs permissions there",
                                        f"Give SYKE **Manage Messages** and **Read Message History** in "
                                        f"{channel.mention}.", DANGER))
            return
        channels[str(channel.id)] = channels.get(str(channel.id)) or {"links": False, "warn": True}
        self.storage.update_config(ctx.guild.id, MEDIA_KEY, channels=channels)
        threaded = str(channel.id) in self._threads(ctx.guild.id)
        tip = ("" if threaded else f"\n\n💡 Pair it with `{p}autothread #{channel.name}` so every post gets a thread "
                                   "for comments.")
        await ctx.reply(embed=embed(
            "🖼️ Media-only on", f"In {channel.mention}, messages need an image, video, audio file or a GIF/video "
            "link — captions are fine. Anything else is removed with a short note.\n"
            "Bots and mods (Manage Messages) are exempt, and threads aren't affected.\n\n"
            f"Allow any link: `{p}mediaonly links #{channel.name} on` · No note: `{p}mediaonly warn "
            f"#{channel.name} off` · Stop: `{p}mediaonly off #{channel.name}`{tip}", OK))

    async def _media_edit(self, ctx, channel, **changes) -> bool:
        channels = self._media(ctx.guild.id)
        cfg = channels.get(str(channel.id))
        if cfg is None:
            await ctx.reply(embed=embed("Media-only isn't on there",
                                        f"Turn it on first: `{self._p(ctx)}mediaonly {channel.mention}`", WARN))
            return False
        cfg.update(changes)
        channels[str(channel.id)] = cfg
        self.storage.update_config(ctx.guild.id, MEDIA_KEY, channels=channels)
        return True

    @mediaonly.command(name="off", aliases=["remove", "disable", "stop"], help="Stop media-only in a channel")
    async def mo_off(self, ctx: commands.Context, channel: discord.TextChannel) -> None:
        channels = self._media(ctx.guild.id)
        channels.pop(str(channel.id), None)
        self.storage.update_config(ctx.guild.id, MEDIA_KEY, channels=channels)
        await ctx.reply(embed=embed("🖼️ Media-only off", f"{channel.mention} accepts any message again.", WARN))

    @mediaonly.command(name="links", help="Also allow messages with any link: on or off")
    async def mo_links(self, ctx: commands.Context, channel: discord.TextChannel, toggle: str) -> None:
        on = toggle.lower() in ("on", "yes", "true", "1")
        if await self._media_edit(ctx, channel, links=on):
            await ctx.reply(embed=embed("✅ Saved", f"Links {'are allowed' if on else 'need a media preview'} in "
                                        f"{channel.mention}.", OK))

    @mediaonly.command(name="warn", aliases=["note", "notify"], help="The short 'media only' note: on or off")
    async def mo_warn(self, ctx: commands.Context, channel: discord.TextChannel, toggle: str) -> None:
        on = toggle.lower() in ("on", "yes", "true", "1")
        if await self._media_edit(ctx, channel, warn=on):
            await ctx.reply(embed=embed("✅ Saved", f"Removed messages in {channel.mention} "
                                        f"{'get' if on else 'no longer get'} a short note.", OK))

    @mediaonly.command(name="list", help="Media-only channels")
    async def mo_list(self, ctx: commands.Context) -> None:
        await self.mediaonly.callback(self, ctx, None)
