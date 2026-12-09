"""Bump reminder and member-count channels.

Bump reminder (Manage Server):
    bumpreminder on [@role] [#channel]   after someone runs DISBOARD's /bump, SYKE thanks them and pings
                                         @role two hours later when the server can be bumped again
    bumpreminder off · bumpreminder top · bumpreminder

Counters (Manage Channels):
    counter add members|humans|bots|boosts|channels|roles [name with {count}]
    counter remove #channel · counter list
Counters are locked voice channels whose name shows a live number, updated every 10 minutes (Discord allows only
two renames per channel per 10 minutes).
"""

from __future__ import annotations

import contextlib
import logging
import time

import discord
from discord.ext import commands, tasks

from .moderation import BRAND, DANGER, OK, WARN, bot_lacks, embed, moderator

log = logging.getLogger("syke.servertools")

BUMP_KEY = "bump"
COUNTER_KEY = "counters"
DISBOARD_ID = 302050872383242240
BUMP_COOLDOWN = 2 * 3600
MAX_COUNTERS = 5
TEMPLATES = {"members": "👥 Members: {count}", "humans": "🧑 Humans: {count}", "bots": "🤖 Bots: {count}",
             "boosts": "💎 Boosts: {count}", "channels": "💬 Channels: {count}", "roles": "🎭 Roles: {count}"}
KIND_ALIASES = {"member": "members", "users": "members", "people": "humans", "human": "humans", "bot": "bots",
                "boost": "boosts", "boosters": "boosts", "channel": "channels", "role": "roles"}


def is_bump_done(message) -> bool:
    if getattr(message.author, "id", None) != DISBOARD_ID:
        return False
    text = " ".join(f"{e.title or ''} {e.description or ''}" for e in message.embeds) + (message.content or "")
    return "bump done" in text.lower()


def bumper_of(message):
    meta = getattr(message, "interaction_metadata", None) or getattr(message, "interaction", None)
    return getattr(meta, "user", None)


def count_for(guild, kind: str) -> int:
    members = getattr(guild, "members", []) or []
    if kind == "members":
        return guild.member_count or len(members)
    if kind == "humans":
        return sum(1 for m in members if not m.bot)
    if kind == "bots":
        return sum(1 for m in members if m.bot)
    if kind == "boosts":
        return guild.premium_subscription_count or 0
    if kind == "channels":
        return len(guild.channels)
    if kind == "roles":
        return max(0, len(guild.roles) - 1)
    return 0


def counter_name(template: str, count: int) -> str:
    return template.replace("{count}", f"{count:,}")[:100]


class ServerTools(commands.Cog, name="Server Tools"):
    def __init__(self, bot) -> None:
        self.bot = bot
        self.storage = bot.storage
        self._chunked: dict[int, float] = {}

    async def cog_load(self) -> None:
        self._bump_loop.start()
        self._counter_loop.start()

    def cog_unload(self) -> None:
        self._bump_loop.cancel()
        self._counter_loop.cancel()

    def _p(self, ctx) -> str:
        return self.bot.prefix_for(ctx.guild.id) if hasattr(self.bot, "prefix_for") else "!"

    # --- bump reminder ---

    def _bump(self, gid: int) -> dict:
        return self.storage.get_config(gid, BUMP_KEY) or {}

    @commands.Cog.listener()
    async def on_message(self, message) -> None:
        if message.guild is None or not is_bump_done(message):
            return
        cfg = self._bump(message.guild.id)
        if not cfg.get("enabled"):
            return
        who = bumper_of(message)
        counts = dict(cfg.get("counts") or {})
        if who is not None:
            counts[str(who.id)] = counts.get(str(who.id), 0) + 1
        due = time.time() + BUMP_COOLDOWN
        self.storage.update_config(message.guild.id, BUMP_KEY, next_at=due, counts=counts,
                                   remind_channel=cfg.get("channel") or message.channel.id)
        thanks = (f"Thanks {who.mention} for bumping! " if who else "Bumped! ") + \
                 f"I'll remind {('<@&' + str(cfg['role']) + '>') if cfg.get('role') else 'everyone'} <t:{int(due)}:R>."
        with contextlib.suppress(discord.HTTPException):
            await message.channel.send(embed=embed("👊 Bump noted", thanks, OK),
                                       allowed_mentions=discord.AllowedMentions.none())

    async def remind_due(self, now: float | None = None) -> int:
        now = time.time() if now is None else now
        sent = 0
        for guild in list(getattr(self.bot, "guilds", [])):
            cfg = self._bump(guild.id)
            if not cfg.get("enabled") or not cfg.get("next_at") or now < float(cfg["next_at"]):
                continue
            self.storage.update_config(guild.id, BUMP_KEY, next_at=None)
            channel = guild.get_channel(cfg.get("remind_channel") or cfg.get("channel") or 0)
            if channel is None:
                continue
            role = guild.get_role(cfg.get("role") or 0)
            with contextlib.suppress(discord.HTTPException):
                await channel.send(content=role.mention if role else None,
                                   embed=embed("⏰ Time to bump!", "The server can be bumped again — run "
                                               "`/bump` with DISBOARD.", BRAND),
                                   allowed_mentions=discord.AllowedMentions(roles=[role] if role else False,
                                                                            everyone=False, users=False))
                sent += 1
        return sent

    @tasks.loop(seconds=30)
    async def _bump_loop(self) -> None:
        await self.remind_due()

    @_bump_loop.before_loop
    async def _bump_ready(self) -> None:
        await self.bot.wait_until_ready()

    @commands.group(name="bumpreminder", aliases=["bump", "bumper", "disboard"], invoke_without_command=True,
                    case_insensitive=True, help="Remind people to bump the server on DISBOARD")
    @commands.guild_only()
    @moderator("manage_guild")
    async def bumpreminder(self, ctx: commands.Context) -> None:
        cfg, p = self._bump(ctx.guild.id), self._p(ctx)
        role = ctx.guild.get_role(cfg.get("role") or 0)
        ch = ctx.guild.get_channel(cfg.get("channel") or 0)
        nxt = f"<t:{int(cfg['next_at'])}:R>" if cfg.get("next_at") else "after the next /bump"
        await ctx.reply(embed=embed(
            "👊 Bump reminder", f"**Status:** {'on' if cfg.get('enabled') else 'off'}\n**Pings:** "
            f"{role.mention if role else 'nobody (just a message)'}\n**Channel:** "
            f"{ch.mention if ch else 'wherever /bump was used'}\n**Next reminder:** {nxt}\n\n"
            f"`{p}bumpreminder on @Bumpers #bump` · `{p}bumpreminder off` · `{p}bumpreminder top`", BRAND),
            allowed_mentions=discord.AllowedMentions.none())

    @bumpreminder.command(name="on", aliases=["enable", "setup"], help="on [@role] [#channel]")
    async def bump_on(self, ctx: commands.Context, *targets: str) -> None:
        role, channel = None, None
        for t in targets:
            with contextlib.suppress(commands.BadArgument):
                role = await commands.RoleConverter().convert(ctx, t)
                continue
            with contextlib.suppress(commands.BadArgument):
                channel = await commands.TextChannelConverter().convert(ctx, t)
        if role is not None and (role.is_default() or role.managed):
            await ctx.reply(embed=embed("Pick another role", "Use a normal role people can opt into, not @everyone.",
                                        WARN))
            return
        self.storage.update_config(ctx.guild.id, BUMP_KEY, enabled=True, role=getattr(role, "id", None),
                                   channel=getattr(channel, "id", None))
        await ctx.reply(embed=embed("✅ Bump reminder on", "When someone runs DISBOARD's `/bump`, SYKE thanks them "
                                    f"and {('pings ' + role.mention) if role else 'posts a reminder'} two hours later"
                                    f"{(' in ' + channel.mention) if channel else ''}.", OK),
                        allowed_mentions=discord.AllowedMentions.none())

    @bumpreminder.command(name="off", aliases=["disable", "stop"], help="Turn the bump reminder off")
    async def bump_off(self, ctx: commands.Context) -> None:
        self.storage.update_config(ctx.guild.id, BUMP_KEY, enabled=None, next_at=None)
        await ctx.reply(embed=embed("Bump reminder off", "No more bump reminders.", WARN))

    @bumpreminder.command(name="top", aliases=["leaderboard", "lb"], help="Who bumps the most")
    async def bump_top(self, ctx: commands.Context) -> None:
        counts = (self._bump(ctx.guild.id).get("counts") or {})
        ranked = sorted(counts.items(), key=lambda kv: kv[1], reverse=True)[:10]
        lines = [f"`{i}.` <@{uid}> — {n} bump{'s' if n != 1 else ''}" for i, (uid, n) in enumerate(ranked, 1)]
        await ctx.reply(embed=embed("👊 Top bumpers", "\n".join(lines) or "No bumps counted yet.", BRAND),
                        allowed_mentions=discord.AllowedMentions.none())

    # --- counters ---

    def _counters(self, gid: int) -> list[dict]:
        return list((self.storage.get_config(gid, COUNTER_KEY) or {}).get("items") or [])

    async def _ensure_members(self, guild) -> None:
        """humans/bots need the full member list; chunk it at most once an hour."""
        if getattr(guild, "chunked", True) or time.monotonic() - self._chunked.get(guild.id, -1e9) < 3600:
            return
        self._chunked[guild.id] = time.monotonic()
        with contextlib.suppress(Exception):
            await guild.chunk(cache=True)

    async def refresh(self, guild) -> int:
        items = self._counters(guild.id)
        if not items:
            return 0
        if any(i["kind"] in ("humans", "bots") for i in items):
            await self._ensure_members(guild)
        kept, renamed = [], 0
        for item in items:
            channel = guild.get_channel(item["channel"])
            if channel is None:
                continue                                    # deleted by hand: forget it
            kept.append(item)
            name = counter_name(item["template"], count_for(guild, item["kind"]))
            if channel.name != name:
                with contextlib.suppress(discord.HTTPException):
                    await channel.edit(name=name, reason="Counter update")
                    renamed += 1
        if len(kept) != len(items):
            self.storage.update_config(guild.id, COUNTER_KEY, items=kept)
        return renamed

    @tasks.loop(minutes=10)
    async def _counter_loop(self) -> None:
        for guild in list(self.bot.guilds):
            await self.refresh(guild)

    @_counter_loop.before_loop
    async def _counter_ready(self) -> None:
        await self.bot.wait_until_ready()

    @commands.group(name="counter", aliases=["counters", "membercount", "statschannel"], invoke_without_command=True,
                    case_insensitive=True, help="Channels whose name shows a live count")
    @commands.guild_only()
    @moderator("manage_channels")
    async def counter(self, ctx: commands.Context) -> None:
        await self.counter_list(ctx)

    @counter.command(name="add", aliases=["create", "new"], help="add members|humans|bots|boosts|channels|roles [name]")
    async def counter_add(self, ctx: commands.Context, kind: str, *, template: str | None = None) -> None:
        kind = KIND_ALIASES.get(kind.lower(), kind.lower())
        if kind not in TEMPLATES:
            await ctx.reply(embed=embed("Which count?", "`members`, `humans`, `bots`, `boosts`, `channels` or `roles`.",
                                        WARN))
            return
        items = self._counters(ctx.guild.id)
        if len(items) >= MAX_COUNTERS:
            await ctx.reply(embed=embed("Too many", f"Up to {MAX_COUNTERS} counters.", WARN))
            return
        if bot_lacks(ctx.guild, "manage_channels"):
            await ctx.reply(embed=embed("SYKE needs a permission", "Give SYKE **Manage Channels**.", DANGER))
            return
        template = (template or TEMPLATES[kind])[:90]
        if "{count}" not in template:
            template = template.rstrip() + ": {count}"
        if kind in ("humans", "bots"):
            await self._ensure_members(ctx.guild)
        overwrites = {ctx.guild.default_role: discord.PermissionOverwrite(connect=False, view_channel=True),
                      ctx.guild.me: discord.PermissionOverwrite(connect=True, view_channel=True, manage_channels=True)}
        try:
            channel = await ctx.guild.create_voice_channel(counter_name(template, count_for(ctx.guild, kind)),
                                                           overwrites=overwrites, position=0,
                                                           reason=f"Counter added by {ctx.author}")
        except discord.HTTPException:
            await ctx.reply(embed=embed("Couldn't create it", "Discord refused to make the channel.", DANGER))
            return
        items.append({"channel": channel.id, "kind": kind, "template": template})
        self.storage.update_config(ctx.guild.id, COUNTER_KEY, items=items)
        await ctx.reply(embed=embed("✅ Counter added", f"{channel.mention} updates every 10 minutes. People can see "
                                    "it but not join it.", OK))

    @counter.command(name="remove", aliases=["delete", "del"], help="Delete a counter channel")
    async def counter_remove(self, ctx: commands.Context, channel: discord.VoiceChannel) -> None:
        items = self._counters(ctx.guild.id)
        kept = [i for i in items if i["channel"] != channel.id]
        if len(kept) == len(items):
            await ctx.reply(embed=embed("Not a counter", f"{channel.mention} isn't one of SYKE's counters.", WARN))
            return
        self.storage.update_config(ctx.guild.id, COUNTER_KEY, items=kept)
        with contextlib.suppress(discord.HTTPException):
            await channel.delete(reason=f"Counter removed by {ctx.author}")
        await ctx.reply(embed=embed("✅ Counter removed", "The channel is gone.", OK))

    @counter.command(name="list", aliases=["all"], help="Counter channels")
    async def counter_list(self, ctx: commands.Context) -> None:
        items, p = self._counters(ctx.guild.id), self._p(ctx)
        lines = [f"<#{i['channel']}> — {i['kind']}" for i in items if ctx.guild.get_channel(i["channel"])]
        await ctx.reply(embed=embed("📊 Counters", ("\n".join(lines) or "None yet.") +
                                    f"\n\n`{p}counter add members` · `{p}counter add boosts 💎 {{count}} boosts` · "
                                    f"`{p}counter remove #channel`", BRAND))
