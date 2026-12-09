"""Tell server owners what's new in SYKE.

SYKE owners only:
    botupdate send <title> | <what changed>     preview + delivery plan, then a confirm button
    botupdate preview <title> | <what changed>  just show the card here
    botupdate list                              past updates

Server admins (Manage Server) choose how they hear about updates:
    updates                    current setting + the latest update
    updates channel #ch        post updates in a channel
    updates dm                 DM the server owner (the default)
    updates off                no update messages

Everyone:
    changelog [n]              the latest updates (n = how many, up to 5)

Owners of several servers get one DM covering all of them, never one per server. Every message says how to switch
to a channel or turn updates off.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from datetime import datetime, timezone

import discord
from discord.ext import commands

from .moderation import BRAND, DANGER, OK, WARN, embed, moderator
from .owners import is_owner

log = logging.getLogger("syke.botupdates")

KEY = "updates"
UPDATE_COLOUR = discord.Colour.from_str("#8B5CF6")
SEND_GAP = 1.0


def split_note(text: str) -> tuple[str, str]:
    title, sep, body = text.partition("|")
    if not sep:
        return "What's new in SYKE", text.strip()
    return title.strip()[:200] or "What's new in SYKE", body.strip()


def update_card(title: str, body: str, when: float | None = None, servers: list[str] | None = None,
                prefix: str = "!") -> discord.Embed:
    stamp = datetime.fromtimestamp(when or time.time(), tz=timezone.utc)
    card = discord.Embed(title=f"🆕 {title}"[:256], description=body[:4000], colour=UPDATE_COLOUR, timestamp=stamp)
    if servers:
        shown = ", ".join(f"**{discord.utils.escape_markdown(s)}**" for s in servers[:5])
        more = f" and {len(servers) - 5} more" if len(servers) > 5 else ""
        card.add_field(name="​", value=f"You're getting this because you own {shown}{more}, which use SYKE.",
                       inline=False)
    card.set_footer(text=f"SYKE update · Admins: {prefix}updates channel #ch to get these in a channel, "
                         f"or {prefix}updates off")
    return card


class ConfirmSend(discord.ui.View):
    def __init__(self, author_id: int) -> None:
        super().__init__(timeout=120)
        self.author_id = author_id
        self.confirmed: bool | None = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message("Only the SYKE owner who wrote it can send it.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Send to every server", style=discord.ButtonStyle.success)
    async def go(self, interaction: discord.Interaction, button) -> None:
        self.confirmed = True
        await interaction.response.edit_message(view=None)
        self.stop()

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button) -> None:
        self.confirmed = False
        await interaction.response.edit_message(view=None)
        self.stop()


class BotUpdates(commands.Cog, name="Updates"):
    def __init__(self, bot) -> None:
        self.bot = bot
        self.storage = bot.storage

    def _p(self, gid: int | None) -> str:
        if gid and hasattr(self.bot, "prefix_for"):
            return self.bot.prefix_for(gid)
        return getattr(getattr(self.bot, "settings", None), "default_prefix", "!")

    def _cfg(self, gid: int) -> dict:
        return self.storage.get_config(gid, KEY) or {}

    def plan(self) -> dict:
        """Where an update would go: {'channels': [(guild, channel)], 'owners': {owner_id: [guild]}, 'off': [guild]}."""
        channels, owners, off = [], {}, []
        for guild in list(self.bot.guilds):
            cfg = self._cfg(guild.id)
            mode = cfg.get("mode") or "dm"
            if mode == "off":
                off.append(guild)
                continue
            channel = guild.get_channel(cfg.get("channel") or 0) if mode == "channel" else None
            if channel is not None:
                perms = channel.permissions_for(guild.me)
                if perms.send_messages and perms.embed_links:
                    channels.append((guild, channel))
                    continue
            if guild.owner_id:                      # DM mode, or the update channel is gone/unpostable
                owners.setdefault(guild.owner_id, []).append(guild)
        return {"channels": channels, "owners": owners, "off": off}

    async def deliver(self, title: str, body: str, plan: dict) -> dict:
        result = {"channels": 0, "dms": 0, "failed": 0}
        for guild, channel in plan["channels"]:
            try:
                await channel.send(embed=update_card(title, body, prefix=self._p(guild.id)),
                                   allowed_mentions=discord.AllowedMentions.none())
                result["channels"] += 1
            except discord.HTTPException:
                result["failed"] += 1
            await asyncio.sleep(SEND_GAP)
        for owner_id, guilds in plan["owners"].items():
            user = self.bot.get_user(owner_id)
            if user is None:
                with contextlib.suppress(discord.HTTPException):
                    user = await self.bot.fetch_user(owner_id)
            if user is None:
                result["failed"] += 1
                continue
            try:
                await user.send(embed=update_card(title, body, servers=[g.name for g in guilds],
                                                  prefix=self._p(guilds[0].id)))
                result["dms"] += 1
            except discord.HTTPException:            # DMs closed
                result["failed"] += 1
            await asyncio.sleep(SEND_GAP)
        return result

    # --- SYKE owner ---

    @commands.group(name="botupdate", aliases=["postupdate", "announceupdate"], invoke_without_command=True,
                    case_insensitive=True, help="SYKE owners: tell server owners what's new")
    async def botupdate(self, ctx: commands.Context) -> None:
        if not is_owner(ctx.author):
            return
        p = self._p(ctx.guild.id if ctx.guild else None)
        await ctx.reply(embed=embed("📣 Bot updates", f"`{p}botupdate preview <title> | <what changed>`\n"
                                    f"`{p}botupdate send <title> | <what changed>`\n`{p}botupdate list`", BRAND))

    @botupdate.command(name="preview", aliases=["test"], help="Show the update card here")
    async def bu_preview(self, ctx: commands.Context, *, text: str) -> None:
        if not is_owner(ctx.author):
            return
        title, body = split_note(text)
        await ctx.reply(embed=update_card(title, body, prefix=self._p(ctx.guild.id if ctx.guild else None)))

    @botupdate.command(name="send", aliases=["post", "publish"], help="Send an update to every server")
    async def bu_send(self, ctx: commands.Context, *, text: str) -> None:
        if not is_owner(ctx.author):
            return
        title, body = split_note(text)
        if not body:
            await ctx.reply(embed=embed("What changed?", "Write it like `botupdate send New stuff | Details…`.", WARN))
            return
        plan = self.plan()
        reach = (f"**{len(plan['channels'])}** server channel(s) · **{len(plan['owners'])}** owner DM(s) · "
                 f"{len(plan['off'])} server(s) opted out")
        view = ConfirmSend(ctx.author.id)
        prompt = await ctx.reply(content=f"This goes to {reach}. Preview:", embed=update_card(title, body), view=view)
        await view.wait()
        if not view.confirmed:
            with contextlib.suppress(discord.HTTPException):
                await prompt.edit(content="Cancelled — nothing was sent.", view=None)
            return
        update_id = self.storage.add_bot_update(time.time(), title, body, ctx.author.id)
        async with ctx.typing():
            result = await self.deliver(title, body, plan)
        self.storage.mark_bot_update_sent(update_id, result["channels"] + result["dms"])
        await ctx.reply(embed=embed("✅ Update sent", f"Posted in **{result['channels']}** channel(s), DMed **"
                                    f"{result['dms']}** owner(s)" + (f", **{result['failed']}** couldn't be "
                                    "reached (DMs closed or channel gone)" if result["failed"] else "") + ".", OK))

    @botupdate.command(name="list", aliases=["history"], help="Past updates")
    async def bu_list(self, ctx: commands.Context) -> None:
        if not is_owner(ctx.author):
            return
        rows = self.storage.bot_updates(15)
        lines = [f"`#{uid}` <t:{int(created)}:d> **{discord.utils.escape_markdown(title)}** — reached {sent}"
                 for uid, created, title, _, sent in rows]
        await ctx.reply(embed=embed("📣 Past updates", "\n".join(lines) or "None yet.", BRAND))

    # --- everyone ---

    @commands.command(name="changelog", aliases=["whatsnew", "news", "patchnotes"], help="What's new in SYKE")
    async def changelog(self, ctx: commands.Context, count: int = 1) -> None:
        rows = self.storage.bot_updates(max(1, min(count, 5)))
        if not rows:
            await ctx.reply(embed=embed("🆕 Changelog", "No updates posted yet.", BRAND))
            return
        p = self._p(ctx.guild.id if ctx.guild else None)
        await ctx.reply(embeds=[update_card(title, body, created, prefix=p) for _, created, title, body, _ in rows])

    # --- server admins ---

    @commands.group(name="updates", aliases=["updatesettings"], invoke_without_command=True, case_insensitive=True,
                    help="How this server hears about SYKE updates")
    @commands.guild_only()
    @moderator("manage_guild")
    async def updates(self, ctx: commands.Context) -> None:
        cfg, p = self._cfg(ctx.guild.id), self._p(ctx.guild.id)
        mode = cfg.get("mode") or "dm"
        ch = ctx.guild.get_channel(cfg.get("channel") or 0)
        where = {"dm": "DMs to the server owner", "off": "off"}.get(mode, ch.mention if ch else "a deleted channel")
        latest = self.storage.bot_updates(1)
        last = f"\n**Latest:** {latest[0][2]} (<t:{int(latest[0][1])}:R>) — `{p}changelog`" if latest else ""
        await ctx.reply(embed=embed("🆕 SYKE updates", f"**Updates go to:** {where}{last}\n\n"
                                    f"`{p}updates channel #ch` · `{p}updates dm` · `{p}updates off`", BRAND))

    @updates.command(name="channel", help="Post SYKE updates in a channel")
    async def updates_channel(self, ctx: commands.Context, channel: discord.TextChannel) -> None:
        perms = channel.permissions_for(ctx.guild.me)
        if not (perms.send_messages and perms.embed_links):
            await ctx.reply(embed=embed("SYKE can't post there", f"Give SYKE **Send Messages** and **Embed Links** in "
                                        f"{channel.mention}.", DANGER))
            return
        self.storage.update_config(ctx.guild.id, KEY, mode="channel", channel=channel.id)
        await ctx.reply(embed=embed("✅ Saved", f"SYKE updates will be posted in {channel.mention}.", OK))

    @updates.command(name="dm", aliases=["owner"], help="DM SYKE updates to the server owner")
    async def updates_dm(self, ctx: commands.Context) -> None:
        self.storage.update_config(ctx.guild.id, KEY, mode=None, channel=None)
        await ctx.reply(embed=embed("✅ Saved", "The server owner gets SYKE updates by DM.", OK))

    @updates.command(name="off", aliases=["disable", "stop"], help="No SYKE update messages")
    async def updates_off(self, ctx: commands.Context) -> None:
        self.storage.update_config(ctx.guild.id, KEY, mode="off", channel=None)
        await ctx.reply(embed=embed("Updates off", f"No update messages. `{self._p(ctx.guild.id)}changelog` still "
                                    "shows what's new.", WARN))
