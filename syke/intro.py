"""The hello card SYKE posts once when it's added to a server.

It goes in the server's system channel (or the first channel SYKE can talk in, or the owner's DMs if there's
nowhere), says what SYKE does, and has a "Start setup" button that opens the setup wizard for anyone with
Manage Server. The button is a dynamic item, so it still works after restarts. Each server is greeted once,
even if SYKE is removed and added again.
"""

from __future__ import annotations

import contextlib
import logging
import re
import time
import types

import discord
from discord.ext import commands

from .style import BRAND, DOT, controls, line, panel, subtext, text

log = logging.getLogger("syke.intro")
KEY = "intro"
PREFERRED = ("general", "chat", "main", "lounge", "welcome", "bot", "commands")


def can_post(channel, me) -> bool:
    perms = channel.permissions_for(me)
    return perms.view_channel and perms.send_messages


def pick_channel(guild):
    """Where to say hello: the system channel, a general-sounding channel, or any channel SYKE can post in."""
    me = guild.me
    system = getattr(guild, "system_channel", None)
    if system is not None and can_post(system, me):
        return system
    channels = [c for c in getattr(guild, "text_channels", []) if can_post(c, me)]
    for word in PREFERRED:
        for channel in channels:
            if word in channel.name.lower():
                return channel
    return channels[0] if channels else None


class SetupButton(discord.ui.DynamicItem[discord.ui.Button], template=r"syke:intro:setup"):
    def __init__(self) -> None:
        super().__init__(discord.ui.Button(label="Start setup", emoji="🧙", style=discord.ButtonStyle.success,
                                           custom_id="syke:intro:setup"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match: re.Match):
        return cls()

    async def callback(self, interaction: discord.Interaction) -> None:
        perms = getattr(interaction.user, "guild_permissions", None)
        if interaction.guild is None or perms is None or not (perms.manage_guild or perms.administrator):
            await interaction.response.send_message("Setup is for people with **Manage Server**.", ephemeral=True)
            return
        wizards = interaction.client.get_cog("Setup Wizard")
        if wizards is None:
            await interaction.response.send_message("The setup wizard is offline right now.", ephemeral=True)
            return
        from .setupwizard import SetupWizard
        ctx = types.SimpleNamespace(guild=interaction.guild, author=interaction.user, prefix=None)
        wizard = SetupWizard(wizards, ctx)
        await interaction.response.send_message(view=wizard, ephemeral=True)


def hello_card(bot, guild) -> discord.ui.LayoutView:
    p = bot.display_prefix(guild.id) if hasattr(bot, "display_prefix") else "!"
    intro = (f"## 👋 Hey, I'm SYKE\nThanks for adding me to **{discord.utils.escape_markdown(guild.name)}**. "
             "I get to know the people here, play music, run games and keep the place safe.")
    avatar = getattr(getattr(bot, "user", None), "display_avatar", None)
    top = (discord.ui.Section(text(intro), accessory=discord.ui.Thumbnail(str(avatar.url))) if avatar is not None
           else text(intro))
    steps = "\n".join([
        f"🧙 `{p}setupwizard` {DOT} logs, welcomes, auto-role and protection, with buttons",
        f"🖥️ `{p}dashboard` {DOT} run the server from your browser or phone",
        f"🔐 `{p}permcheck` {DOT} a quick security check of your roles",
        f"🪙 `{p}economy suggest` {DOT} give the server's money its own name and look",
        f"📖 `{p}help` {DOT} everything I can do",
    ])
    from .bot import PERMISSION_REASONS, missing_permissions
    from .moderation import pretty
    missing = missing_permissions(guild)
    warning = None
    if missing:
        listed = ", ".join(f"**{pretty(p)}** ({PERMISSION_REASONS[p]})" for p in missing[:8])
        more = f" and {len(missing) - 8} more" if len(missing) > 8 else ""
        warning = text(f"⚠️ I'm missing {listed}{more}, so those features won't work. Give my role those "
                       f"permissions, then run `{p}permcheck` to check.")
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(panel(
        top, warning, line(), text("**Get set up in a minute**\n" + steps),
        line(), controls(SetupButton()),
        text(subtext(f"Prefix `{p}` {DOT} slash commands work too {DOT} admins can change the prefix with "
                     f"`{p}prefix`")),
        colour=BRAND))
    return view


class Intro(commands.Cog, name="Intro"):
    def __init__(self, bot) -> None:
        self.bot = bot

    async def cog_load(self) -> None:
        self.bot.add_dynamic_items(SetupButton)

    @commands.Cog.listener()
    async def on_guild_join(self, guild: discord.Guild) -> None:
        await self.greet(guild)

    async def greet(self, guild) -> str | None:
        """Post the hello card once per server. Returns where it went ("channel", "dm") or None."""
        from .blacklist import is_server_blocked
        if is_server_blocked(guild):
            return None                                   # the blacklist says why and leaves instead
        if self.bot.storage.get_config(guild.id, KEY).get("at"):
            return None                                   # greeted before (SYKE was re-added)
        card = hello_card(self.bot, guild)
        where = None
        channel = pick_channel(guild)
        if channel is not None:
            with contextlib.suppress(discord.HTTPException):
                await channel.send(view=card, allowed_mentions=discord.AllowedMentions.none())
                where = "channel"
        if where is None:
            owner = getattr(guild, "owner", None)
            if owner is not None:
                with contextlib.suppress(discord.HTTPException):
                    await owner.send(view=hello_card(self.bot, guild))
                    where = "dm"
        if where is not None:
            self.bot.storage.update_config(guild.id, KEY, at=time.time(), where=where)
        log.info("Said hello in %s (%s): %s", getattr(guild, "name", "?"), guild.id, where or "nowhere")
        return where
