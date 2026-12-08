"""Vanity / status roles: reward members who put the server's link in their custom status.

    vanityrole set /sinners @Supporter     anyone whose custom status contains "/sinners" gets @Supporter
    vanityrole channel #ch                 thank them there (optional; once a day per person)
    vanityrole message <text>              the thank-you ({user.mention} … or an embed script)
    vanityrole check                       re-check everyone online now
    vanityrole off                         stop

Needs Discord's **Presence intent**: turn on "Presence Intent" in the Developer Portal (Bot tab), then set
SYKE_PRESENCES=1. Without it Discord never tells SYKE anyone's status. Roles only change while someone is online —
offline members show no status, so they keep the role until SYKE sees them online without the text.
"""

from __future__ import annotations

import contextlib
import logging
import time

import discord
from discord.ext import commands, tasks

from .autorole import dangerous_perms
from .embedscript import build_vars, render
from .moderation import BRAND, DANGER, OK, WARN, bot_lacks, embed, moderator
from .temproles import role_problem

log = logging.getLogger("syke.vanityrole")

KEY = "vanityrole"
CACHE_SECONDS = 60
THANK_EVERY = 86400
DEFAULT_THANKS = "{user.mention} repped **{guild.name}** in their status 💜 Enjoy the perks!"


def custom_status(member) -> str:
    for act in getattr(member, "activities", None) or ():
        if isinstance(act, discord.CustomActivity) or getattr(act, "type", None) == discord.ActivityType.custom:
            parts = [x for x in (getattr(act, "state", None), getattr(act, "name", None)) if x]
            return " ".join(dict.fromkeys(parts))                # name and state are often the same text
    return ""


def has_text(member, text: str) -> bool:
    return bool(text) and text.lower() in custom_status(member).lower()


class VanityRole(commands.Cog, name="Vanity Role"):
    def __init__(self, bot) -> None:
        self.bot = bot
        self.storage = bot.storage
        self._cache: dict[int, tuple[float, dict]] = {}
        self._thanked: dict[tuple[int, int], float] = {}

    async def cog_load(self) -> None:
        if self._presences:
            self._sweep.start()

    def cog_unload(self) -> None:
        self._sweep.cancel()

    @property
    def _presences(self) -> bool:
        return bool(getattr(getattr(self.bot, "intents", None), "presences", False))

    def _cfg(self, gid: int) -> dict:
        hit = self._cache.get(gid)
        if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
            return hit[1]
        cfg = self.storage.get_config(gid, KEY) or {}
        self._cache[gid] = (time.monotonic(), cfg)
        return cfg

    def _save(self, gid: int, **changes) -> None:
        self.storage.update_config(gid, KEY, **changes)
        self._cache.pop(gid, None)

    def _p(self, ctx) -> str:
        return self.bot.prefix_for(ctx.guild.id) if hasattr(self.bot, "prefix_for") else "!"

    # --- applying ---

    async def apply(self, member) -> str | None:
        """Give or take the role based on the member's current status. Returns 'added', 'removed' or None."""
        if member.bot or getattr(member, "status", discord.Status.offline) == discord.Status.offline:
            return None
        guild = member.guild
        cfg = self._cfg(guild.id)
        role = guild.get_role(cfg.get("role") or 0)
        if role is None or not cfg.get("text") or bot_lacks(guild, "manage_roles") or role >= guild.me.top_role:
            return None
        repping, has_role = has_text(member, cfg["text"]), role in member.roles
        try:
            if repping and not has_role:
                await member.add_roles(role, reason="Vanity role: server link in their status")
                await self._thank(member, cfg)
                return "added"
            if not repping and has_role:
                await member.remove_roles(role, reason="Vanity role: link no longer in their status")
                return "removed"
        except discord.HTTPException:
            log.warning("Vanity role update failed in %s", guild.id, exc_info=True)
        return None

    async def _thank(self, member, cfg: dict) -> None:
        channel = member.guild.get_channel(cfg.get("channel") or 0)
        if channel is None:
            return
        key, now = (member.guild.id, member.id), time.time()
        if now - self._thanked.get(key, 0) < THANK_EVERY:
            return
        self._thanked[key] = now
        out = render(cfg.get("message") or DEFAULT_THANKS, build_vars(member, member.guild, channel))
        with contextlib.suppress(discord.HTTPException):
            await channel.send(content=out.content, embed=out.embed, view=out.view,
                               allowed_mentions=discord.AllowedMentions(users=[member], everyone=False, roles=False))

    @commands.Cog.listener()
    async def on_presence_update(self, before, after) -> None:
        if after.guild is None or not self._cfg(after.guild.id).get("role"):
            return
        if custom_status(before) == custom_status(after) and before.status == after.status:
            return
        await self.apply(after)

    async def check_guild(self, guild) -> dict:
        counts = {"added": 0, "removed": 0}
        for member in list(getattr(guild, "members", []) or []):
            result = await self.apply(member)
            if result:
                counts[result] += 1
        return counts

    @tasks.loop(minutes=30)
    async def _sweep(self) -> None:
        for guild in list(self.bot.guilds):
            if self._cfg(guild.id).get("role"):
                await self.check_guild(guild)

    @_sweep.before_loop
    async def _ready(self) -> None:
        await self.bot.wait_until_ready()

    # --- commands ---

    @commands.group(name="vanityrole", aliases=["statusrole", "vanity", "repperks"], invoke_without_command=True,
                    case_insensitive=True, help="A role for members with the server's link in their status")
    @commands.guild_only()
    @moderator("manage_guild")
    async def vanityrole(self, ctx: commands.Context) -> None:
        cfg, p = self._cfg(ctx.guild.id), self._p(ctx)
        role = ctx.guild.get_role(cfg.get("role") or 0)
        ch = ctx.guild.get_channel(cfg.get("channel") or 0)
        warn = ("" if self._presences else
                "\n\n⚠️ **SYKE can't see statuses yet.** Turn on **Presence Intent** in the Discord Developer Portal "
                "(Bot tab), then set `SYKE_PRESENCES=1` and restart SYKE.")
        await ctx.reply(embed=embed(
            "💜 Vanity role", f"**Status must contain:** {('`' + cfg['text'] + '`') if cfg.get('text') else 'not set'}\n"
            f"**Role:** {role.mention if role else 'not set'}\n**Thank-you channel:** {ch.mention if ch else 'off'}\n\n"
            f"`{p}vanityrole set /yourserver @role` · `{p}vanityrole channel #ch` · `{p}vanityrole message <text>` · "
            f"`{p}vanityrole check` · `{p}vanityrole off`{warn}", BRAND), allowed_mentions=discord.AllowedMentions.none())

    @vanityrole.command(name="set", aliases=["setup"], help="set <text> @role — e.g. set /sinners @Supporter")
    async def vr_set(self, ctx: commands.Context, text: str, *, role: discord.Role) -> None:
        text = text.strip()
        if not 2 <= len(text) <= 50:
            await ctx.reply(embed=embed("Pick other text", "Status text must be 2–50 characters, e.g. `/sinners` or "
                                        "`discord.gg/sinners`.", WARN))
            return
        if bot_lacks(ctx.guild, "manage_roles"):
            await ctx.reply(embed=embed("SYKE needs a permission", "Give SYKE **Manage Roles**.", DANGER))
            return
        problem = role_problem(ctx.guild, ctx.author, role, getattr(self.bot.settings, "owner_ids", frozenset())
                               if hasattr(self.bot, "settings") else frozenset())
        if problem is None and dangerous_perms(role):
            problem = f"{role.mention} has powerful permissions — use a perks role (colour, channel access) instead."
        if problem:
            await ctx.reply(embed=embed("Can't use that role", problem, DANGER),
                            allowed_mentions=discord.AllowedMentions.none())
            return
        self._save(ctx.guild.id, text=text, role=role.id)
        note = "" if self._presences else ("\n\n⚠️ It starts working once Presence Intent is on (see "
                                           f"`{self._p(ctx)}vanityrole`).")
        await ctx.reply(embed=embed("✅ Vanity role set", f"Members whose custom status contains `{text}` get "
                                    f"{role.mention} while it's there.{note}", OK),
                        allowed_mentions=discord.AllowedMentions.none())

    @vanityrole.command(name="channel", help="Where to thank new reppers (or `off`)")
    async def vr_channel(self, ctx: commands.Context, *, channel: str) -> None:
        if channel.strip().lower() in ("off", "none", "disable"):
            self._save(ctx.guild.id, channel=None)
            await ctx.reply(embed=embed("Thanks off", "SYKE won't post vanity thank-yous.", WARN))
            return
        ch = await commands.TextChannelConverter().convert(ctx, channel.strip())
        perms = ch.permissions_for(ctx.guild.me)
        if not (perms.send_messages and perms.embed_links):
            await ctx.reply(embed=embed("SYKE can't post there", f"Give SYKE **Send Messages** and **Embed Links** in "
                                        f"{ch.mention}.", DANGER))
            return
        self._save(ctx.guild.id, channel=ch.id)
        await ctx.reply(embed=embed("✅ Saved", f"New reppers get thanked in {ch.mention}.", OK))

    @vanityrole.command(name="message", aliases=["text"], help="The thank-you message (`reset` for default)")
    async def vr_message(self, ctx: commands.Context, *, text: str) -> None:
        reset = text.strip().lower() in ("reset", "default", "clear")
        self._save(ctx.guild.id, message=None if reset else text.strip()[:2000])
        await ctx.reply(embed=embed("✅ Saved", "Back to the default thank-you." if reset else "Thank-you updated.", OK))

    @vanityrole.command(name="check", aliases=["sync", "scan"], help="Re-check everyone who's online now")
    @commands.cooldown(1, 120, commands.BucketType.guild)
    async def vr_check(self, ctx: commands.Context) -> None:
        if not self._presences:
            await ctx.reply(embed=embed("Presence Intent is off", "SYKE can't see statuses — see `vanityrole`.", WARN))
            return
        async with ctx.typing():
            counts = await self.check_guild(ctx.guild)
        await ctx.reply(embed=embed("✅ Checked", f"Gave the role to **{counts['added']}** and took it from "
                                    f"**{counts['removed']}**.", OK))

    @vanityrole.command(name="off", aliases=["disable", "remove"], help="Stop the vanity role")
    async def vr_off(self, ctx: commands.Context) -> None:
        self._save(ctx.guild.id, text=None, role=None)
        await ctx.reply(embed=embed("Vanity role off", "SYKE stopped checking statuses. Members keep the role "
                                    "until you remove it.", WARN))
