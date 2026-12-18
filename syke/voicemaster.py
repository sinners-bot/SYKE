"""VoiceMaster: Join-to-Create voice channels, like bleed's.

An admin points SYKE at a "Join to Create" hub voice channel (`voicemaster setup`). When anyone joins it, SYKE
makes them their own temporary voice channel, moves them in, hands them a control panel, and deletes the channel
when it empties. The owner can lock, hide, rename, set a user limit, permit/reject people, and claim an abandoned
channel.

`voicemaster hide @role` names a role (e.g. unverified) that is **completely unable to see or join** any created
channel — every temp channel denies that role View Channel and Connect, and changing the role re-applies it to the
live channels too.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time

import discord
from discord.ext import commands, tasks

from .style import controls, line, panel, subtext, text
from .moderation import BRAND, DANGER, OK, WARN, bot_lacks, embed, moderator

log = logging.getLogger("syke.voicemaster")

KEY = "voicemaster"
DEFAULT_NAME = "{user}'s channel"
CREATE_GAP = 8          # seconds a user must wait between spawning channels (anti-spam)
MANAGE = ("manage_channels", "move_members")


def _owner_overwrite() -> discord.PermissionOverwrite:
    return discord.PermissionOverwrite(view_channel=True, connect=True, speak=True, stream=True,
                                       use_voice_activation=True)


def _hidden_overwrite() -> discord.PermissionOverwrite:
    return discord.PermissionOverwrite(view_channel=False, connect=False)


class VoiceMaster(commands.Cog, name="VoiceMaster"):
    def __init__(self, bot) -> None:
        self.bot = bot
        self.storage = bot.storage
        self._last_create: dict[int, float] = {}       # user_id -> when they last spawned a channel
        self._busy: set[int] = set()                   # channels mid-delete, so cleanup doesn't double-fire

    async def cog_load(self) -> None:
        self._sweep.start()

    def cog_unload(self) -> None:
        self._sweep.cancel()

    # --- config helpers ---

    def _cfg(self, guild_id: int) -> dict:
        return self.storage.get_config(guild_id, KEY)

    def _owner_of(self, guild_id: int, channel_id: int) -> int | None:
        return (self._cfg(guild_id).get("channels") or {}).get(str(channel_id))

    def _set_owner(self, guild_id: int, channel_id: int, owner_id: int | None) -> None:
        channels = dict(self._cfg(guild_id).get("channels") or {})
        if owner_id is None:
            channels.pop(str(channel_id), None)
        else:
            channels[str(channel_id)] = owner_id
        self.storage.update_config(guild_id, KEY, channels=channels)

    # --- Join-to-Create ---

    @commands.Cog.listener()
    async def on_voice_state_update(self, member, before, after) -> None:
        if member.bot:
            return
        guild = member.guild
        cfg = self._cfg(guild.id)
        if not cfg.get("hub"):
            return
        if after.channel is not None and after.channel.id == cfg["hub"]:
            await self._create_for(member, cfg)
        if before.channel is not None and before.channel is not after.channel:
            await self._maybe_cleanup(before.channel)

    async def _create_for(self, member, cfg: dict) -> None:
        guild = member.guild
        now = time.time()
        if now - self._last_create.get(member.id, 0) < CREATE_GAP:
            return
        self._last_create[member.id] = now
        hub = guild.get_channel(cfg["hub"])
        category = guild.get_channel(cfg.get("category") or 0) or getattr(hub, "category", None)
        hidden = guild.get_role(cfg.get("hidden_role") or 0)
        overwrites = {
            member: _owner_overwrite(),
            guild.me: discord.PermissionOverwrite(view_channel=True, connect=True, move_members=True,
                                                  manage_channels=True),
        }
        if hidden is not None:
            overwrites[hidden] = _hidden_overwrite()
        name = (cfg.get("name") or DEFAULT_NAME).replace("{user}", member.display_name)[:100] or "voice channel"
        try:
            channel = await guild.create_voice_channel(
                name, category=category, overwrites=overwrites, user_limit=int(cfg.get("limit") or 0),
                reason=f"VoiceMaster: join-to-create for {member}")
            await member.move_to(channel, reason="VoiceMaster: into their new channel")
        except discord.HTTPException:
            log.warning("VoiceMaster create failed in %s", guild.id, exc_info=True)
            return
        self._set_owner(guild.id, channel.id, member.id)
        with contextlib.suppress(discord.HTTPException):
            await channel.send(view=panel_layout(self, member, channel), allowed_mentions=discord.AllowedMentions.none())

    async def _maybe_cleanup(self, channel) -> None:
        if channel.id in self._busy or self._owner_of(channel.guild.id, channel.id) is None:
            return
        if any(not m.bot for m in channel.members):
            return
        self._busy.add(channel.id)
        try:
            with contextlib.suppress(discord.HTTPException):
                await channel.delete(reason="VoiceMaster: channel empty")
            self._set_owner(channel.guild.id, channel.id, None)
        finally:
            self._busy.discard(channel.id)

    @tasks.loop(minutes=10)
    async def _sweep(self) -> None:
        """Delete temp channels left empty across a restart, and forget ones already gone."""
        for guild in list(self.bot.guilds):
            channels = (self._cfg(guild.id).get("channels") or {})
            for cid in list(channels):
                channel = guild.get_channel(int(cid))
                if channel is None:
                    self._set_owner(guild.id, int(cid), None)
                elif not any(not m.bot for m in channel.members):
                    await self._maybe_cleanup(channel)

    @_sweep.before_loop
    async def _before_sweep(self) -> None:
        await self.bot.wait_until_ready()

    # --- cards ---

    def _can_control(self, member, channel) -> bool:
        owner = self._owner_of(channel.guild.id, channel.id)
        perms = getattr(member, "guild_permissions", None)
        return member.id == owner or bool(perms and (perms.manage_channels or perms.administrator))

    async def apply_hidden_role(self, guild, role) -> int:
        """Deny (or, if role is None, clear) the hidden role on every live temp channel. Returns how many changed."""
        channels = (self._cfg(guild.id).get("channels") or {})
        old = guild.get_role((self._cfg(guild.id).get("hidden_role") or 0))
        changed = 0
        for cid in channels:
            channel = guild.get_channel(int(cid))
            if channel is None:
                continue
            with contextlib.suppress(discord.HTTPException):
                if old is not None and (role is None or old.id != role.id):
                    await channel.set_permissions(old, overwrite=None, reason="VoiceMaster: hidden role changed")
                if role is not None:
                    await channel.set_permissions(role, overwrite=_hidden_overwrite(),
                                                  reason="VoiceMaster: hidden role")
                changed += 1
        return changed

    # --- admin setup ---

    @commands.group(name="voicemaster", aliases=["vm", "jtc"], invoke_without_command=True,
                    case_insensitive=True, help="Set up Join-to-Create voice channels")
    @commands.guild_only()
    @moderator("manage_channels")
    async def voicemaster(self, ctx: commands.Context) -> None:
        cfg = self._cfg(ctx.guild.id)
        if not cfg.get("hub"):
            await ctx.reply(embed=embed(
                "🔊 VoiceMaster is off", f"Run `{self.bot.prefix_for(ctx.guild.id)}voicemaster setup` to create a "
                "Join-to-Create channel. Anyone who joins it gets their own temporary voice channel.", WARN))
            return
        hub = ctx.guild.get_channel(cfg["hub"])
        cat = ctx.guild.get_channel(cfg.get("category") or 0)
        hidden = ctx.guild.get_role(cfg.get("hidden_role") or 0)
        active = len(cfg.get("channels") or {})
        lines = [f"**Join-to-Create:** {hub.mention if hub else '⚠️ missing'}",
                 f"**Category:** {cat.name if cat else '—'}",
                 f"**Name:** `{cfg.get('name') or DEFAULT_NAME}`",
                 f"**Default limit:** {cfg.get('limit') or 'none'}",
                 f"**Hidden from:** {hidden.mention if hidden else '— (nobody)'}",
                 f"**Active channels:** {active}"]
        card = embed("🔊 VoiceMaster", "\n".join(lines), BRAND)
        p = self.bot.prefix_for(ctx.guild.id)
        card.set_footer(text=f"{p}voicemaster hide @role · name · limit · category · disable")
        await ctx.reply(embed=card)

    @voicemaster.command(name="setup", help="Create the Join-to-Create channel and category")
    async def vm_setup(self, ctx: commands.Context) -> None:
        missing = bot_lacks(ctx.guild, *MANAGE)
        if missing:
            await ctx.reply(embed=embed("I need more permissions",
                                        f"VoiceMaster needs **{', '.join(missing)}**.", DANGER))
            return
        try:
            category = await ctx.guild.create_category("Voice Channels", reason="VoiceMaster setup")
            hub = await category.create_voice_channel("➕ Join to Create", reason="VoiceMaster setup")
        except discord.HTTPException:
            await ctx.reply(embed=embed("Couldn't set up", "Discord refused to create the channels.", DANGER))
            return
        self.storage.update_config(ctx.guild.id, KEY, hub=hub.id, category=category.id)
        await ctx.reply(embed=embed(
            "✅ VoiceMaster ready", f"Join {hub.mention} and SYKE will spin up your own voice channel.\n"
            f"Hide the channels from a role with `{self.bot.prefix_for(ctx.guild.id)}voicemaster hide @role`.", OK))

    @voicemaster.command(name="hub", help="Use an existing voice channel as Join-to-Create")
    async def vm_hub(self, ctx: commands.Context, channel: discord.VoiceChannel) -> None:
        self.storage.update_config(ctx.guild.id, KEY, hub=channel.id,
                                   category=getattr(channel.category, "id", None))
        await ctx.reply(embed=embed("✅ Hub set", f"{channel.mention} is now Join-to-Create.", OK))

    @voicemaster.command(name="category", help="Where new channels are created")
    async def vm_category(self, ctx: commands.Context, category: discord.CategoryChannel) -> None:
        self.storage.update_config(ctx.guild.id, KEY, category=category.id)
        await ctx.reply(embed=embed("✅ Category set", f"New channels go under **{category.name}**.", OK))

    @voicemaster.command(name="hide", help="A role that can't see or join any created channel")
    async def vm_hide(self, ctx: commands.Context, role: discord.Role) -> None:
        if role.is_default():
            await ctx.reply(embed=embed("Not that role", "That would hide the channels from everyone.", WARN))
            return
        self.storage.update_config(ctx.guild.id, KEY, hidden_role=role.id)
        count = await self.apply_hidden_role(ctx.guild, role)
        await ctx.reply(embed=embed(
            "🙈 Hidden role set", f"{role.mention} can no longer see or join Join-to-Create channels"
            + (f" (updated {count} live channel{'s' if count != 1 else ''})." if count else "."), OK))

    @voicemaster.command(name="unhide", aliases=["unhidden"], help="Stop hiding channels from the role")
    async def vm_unhide(self, ctx: commands.Context) -> None:
        await self.apply_hidden_role(ctx.guild, None)
        self.storage.update_config(ctx.guild.id, KEY, hidden_role=None)
        await ctx.reply(embed=embed("👁️ Cleared", "Created channels are no longer hidden from any role.", OK))

    @voicemaster.command(name="name", help="Default name for new channels — use {user}")
    async def vm_name(self, ctx: commands.Context, *, template: str) -> None:
        self.storage.update_config(ctx.guild.id, KEY, name=template[:90])
        await ctx.reply(embed=embed("✅ Name set", f"New channels will be named `{template[:90]}`.", OK))

    @voicemaster.command(name="limit", help="Default user limit for new channels (0 = none)")
    async def vm_limit(self, ctx: commands.Context, limit: int) -> None:
        self.storage.update_config(ctx.guild.id, KEY, limit=max(0, min(99, limit)))
        await ctx.reply(embed=embed("✅ Limit set", f"New channels default to **{max(0, min(99, limit))}**.", OK))

    @voicemaster.command(name="disable", aliases=["off"], help="Turn VoiceMaster off")
    async def vm_disable(self, ctx: commands.Context) -> None:
        self.storage.update_config(ctx.guild.id, KEY, hub=None)
        await ctx.reply(embed=embed("VoiceMaster off", "Join-to-Create is disabled. Existing channels stay.", WARN))

    # --- owner controls (prefix fallback for the buttons) ---

    def _member_channel(self, ctx):
        channel = getattr(getattr(ctx.author, "voice", None), "channel", None)
        if channel is None or self._owner_of(ctx.guild.id, channel.id) is None:
            return None
        return channel

    @commands.group(name="voice", aliases=["vc"], invoke_without_command=True, case_insensitive=True,
                    help="Control your Join-to-Create channel: voice lock/unlock/hide/reveal/limit/name/claim")
    @commands.guild_only()
    async def voice(self, ctx: commands.Context) -> None:
        await ctx.reply(embed=embed(
            "🔊 Your voice channel", "While you're in your Join-to-Create channel:\n"
            "`voice lock` · `voice unlock` · `voice hide` · `voice reveal` · `voice limit <n>` · "
            "`voice name <text>` · `voice permit @user` · `voice reject @user` · `voice claim` · "
            "`voice transfer @user` · `voice kick @user`", BRAND))

    async def _guard(self, ctx):
        channel = self._member_channel(ctx)
        if channel is None:
            await ctx.reply(embed=embed("Not in your channel", "Join your own Join-to-Create channel first.", WARN))
            return None
        if not self._can_control(ctx.author, channel):
            owner = self._owner_of(ctx.guild.id, channel.id)
            await ctx.reply(embed=embed("Not your channel",
                                        f"This channel belongs to <@{owner}>. Try `voice claim` if they left.", WARN))
            return None
        return channel

    @voice.command(name="lock")
    async def voice_lock(self, ctx: commands.Context) -> None:
        channel = await self._guard(ctx)
        if channel:
            await channel.set_permissions(ctx.guild.default_role, connect=False, reason="VoiceMaster lock")
            await ctx.reply(embed=embed("🔒 Locked", "Nobody new can join.", OK))

    @voice.command(name="unlock")
    async def voice_unlock(self, ctx: commands.Context) -> None:
        channel = await self._guard(ctx)
        if channel:
            await channel.set_permissions(ctx.guild.default_role, connect=None, reason="VoiceMaster unlock")
            await ctx.reply(embed=embed("🔓 Unlocked", "Anyone can join again.", OK))

    @voice.command(name="hide")
    async def voice_hide(self, ctx: commands.Context) -> None:
        channel = await self._guard(ctx)
        if channel:
            await channel.set_permissions(ctx.guild.default_role, view_channel=False, reason="VoiceMaster hide")
            await ctx.reply(embed=embed("🙈 Hidden", "The channel is hidden from everyone else.", OK))

    @voice.command(name="reveal", aliases=["unhide", "show"])
    async def voice_reveal(self, ctx: commands.Context) -> None:
        channel = await self._guard(ctx)
        if channel:
            await channel.set_permissions(ctx.guild.default_role, view_channel=None, reason="VoiceMaster reveal")
            await ctx.reply(embed=embed("👁️ Revealed", "The channel is visible again.", OK))

    @voice.command(name="limit")
    async def voice_limit(self, ctx: commands.Context, limit: int) -> None:
        channel = await self._guard(ctx)
        if channel:
            await channel.edit(user_limit=max(0, min(99, limit)), reason="VoiceMaster limit")
            await ctx.reply(embed=embed("🔢 Limit set", f"User limit is now **{max(0, min(99, limit)) or 'off'}**.", OK))

    @voice.command(name="name", aliases=["rename"])
    async def voice_name(self, ctx: commands.Context, *, name: str) -> None:
        channel = await self._guard(ctx)
        if channel:
            await channel.edit(name=name[:100], reason="VoiceMaster rename")
            await ctx.reply(embed=embed("✏️ Renamed", f"Channel is now **{name[:100]}**.", OK))

    @voice.command(name="permit", aliases=["allow"])
    async def voice_permit(self, ctx: commands.Context, member: discord.Member) -> None:
        channel = await self._guard(ctx)
        if channel:
            await channel.set_permissions(member, view_channel=True, connect=True, reason="VoiceMaster permit")
            await ctx.reply(embed=embed("✅ Permitted", f"{member.mention} can join even when locked/hidden.", OK))

    @voice.command(name="reject", aliases=["deny", "block"])
    async def voice_reject(self, ctx: commands.Context, member: discord.Member) -> None:
        channel = await self._guard(ctx)
        if channel:
            await channel.set_permissions(member, view_channel=False, connect=False, reason="VoiceMaster reject")
            if member in channel.members:
                with contextlib.suppress(discord.HTTPException):
                    await member.move_to(None, reason="VoiceMaster reject")
            await ctx.reply(embed=embed("⛔ Rejected", f"{member.mention} can't see or join.", OK))

    @voice.command(name="kick")
    async def voice_kick(self, ctx: commands.Context, member: discord.Member) -> None:
        channel = await self._guard(ctx)
        if channel and member in channel.members:
            await member.move_to(None, reason="VoiceMaster kick")
            await ctx.reply(embed=embed("👢 Kicked", f"{member.mention} was removed (they can rejoin).", OK))

    @voice.command(name="transfer")
    async def voice_transfer(self, ctx: commands.Context, member: discord.Member) -> None:
        channel = await self._guard(ctx)
        if channel:
            self._set_owner(ctx.guild.id, channel.id, member.id)
            await channel.set_permissions(member, overwrite=_owner_overwrite(), reason="VoiceMaster transfer")
            await ctx.reply(embed=embed("👑 Transferred", f"{member.mention} now owns this channel.", OK))

    @voice.command(name="claim")
    async def voice_claim(self, ctx: commands.Context) -> None:
        channel = getattr(getattr(ctx.author, "voice", None), "channel", None)
        if channel is None or self._owner_of(ctx.guild.id, channel.id) is None:
            await ctx.reply(embed=embed("Nothing to claim", "Join a Join-to-Create channel first.", WARN))
            return
        owner_id = self._owner_of(ctx.guild.id, channel.id)
        if any(m.id == owner_id for m in channel.members):
            await ctx.reply(embed=embed("Owner's still here", "You can only claim a channel the owner has left.", WARN))
            return
        self._set_owner(ctx.guild.id, channel.id, ctx.author.id)
        await channel.set_permissions(ctx.author, overwrite=_owner_overwrite(), reason="VoiceMaster claim")
        await ctx.reply(embed=embed("👑 Claimed", f"{ctx.author.mention} now owns this channel.", OK))


class RenameModal(discord.ui.Modal, title="Rename channel"):
    new_name = discord.ui.TextInput(label="New name", max_length=100, required=True)

    def __init__(self, channel):
        super().__init__()
        self.channel = channel

    async def on_submit(self, interaction: discord.Interaction) -> None:
        with contextlib.suppress(discord.HTTPException):
            await self.channel.edit(name=str(self.new_name)[:100], reason="VoiceMaster rename")
        await interaction.response.send_message(f"✏️ Renamed to **{str(self.new_name)[:100]}**.", ephemeral=True)


class LimitModal(discord.ui.Modal, title="Set user limit"):
    value = discord.ui.TextInput(label="User limit (0 = no limit)", max_length=2, required=True)

    def __init__(self, channel):
        super().__init__()
        self.channel = channel

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            limit = max(0, min(99, int(str(self.value))))
        except ValueError:
            await interaction.response.send_message("That's not a number.", ephemeral=True)
            return
        with contextlib.suppress(discord.HTTPException):
            await self.channel.edit(user_limit=limit, reason="VoiceMaster limit")
        await interaction.response.send_message(f"🔢 Limit set to **{limit or 'off'}**.", ephemeral=True)


class ControlPanel(discord.ui.View):
    """The buttons in a created channel. Persistent: registered once at startup, so they work after a restart."""

    def __init__(self, cog) -> None:
        super().__init__(timeout=None)
        self.cog = cog

    async def _ok(self, interaction) -> bool:
        channel = interaction.channel
        if self.cog._owner_of(interaction.guild.id, channel.id) is None:
            await interaction.response.send_message("This isn't a VoiceMaster channel anymore.", ephemeral=True)
            return False
        if not self.cog._can_control(interaction.user, channel):
            owner = self.cog._owner_of(interaction.guild.id, channel.id)
            if not any(m.id == owner for m in channel.members):
                return True        # owner left: anyone may act (claim)
            await interaction.response.send_message("Only the channel owner can do that.", ephemeral=True)
            return False
        return True

    @discord.ui.button(emoji="🔒", style=discord.ButtonStyle.secondary, custom_id="vm:lock")
    async def lock(self, interaction, button) -> None:
        if not await self._ok(interaction):
            return
        await interaction.channel.set_permissions(interaction.guild.default_role, connect=False, reason="VoiceMaster")
        await interaction.response.send_message("🔒 Locked — nobody new can join.", ephemeral=True)

    @discord.ui.button(emoji="🔓", style=discord.ButtonStyle.secondary, custom_id="vm:unlock")
    async def unlock(self, interaction, button) -> None:
        if not await self._ok(interaction):
            return
        await interaction.channel.set_permissions(interaction.guild.default_role, connect=None, reason="VoiceMaster")
        await interaction.response.send_message("🔓 Unlocked.", ephemeral=True)

    @discord.ui.button(emoji="🙈", style=discord.ButtonStyle.secondary, custom_id="vm:hide")
    async def hide(self, interaction, button) -> None:
        if not await self._ok(interaction):
            return
        await interaction.channel.set_permissions(interaction.guild.default_role, view_channel=False,
                                                  reason="VoiceMaster")
        await interaction.response.send_message("🙈 Hidden from everyone else.", ephemeral=True)

    @discord.ui.button(emoji="👁️", style=discord.ButtonStyle.secondary, custom_id="vm:reveal")
    async def reveal(self, interaction, button) -> None:
        if not await self._ok(interaction):
            return
        await interaction.channel.set_permissions(interaction.guild.default_role, view_channel=None,
                                                  reason="VoiceMaster")
        await interaction.response.send_message("👁️ Revealed.", ephemeral=True)

    @discord.ui.button(emoji="🔢", style=discord.ButtonStyle.secondary, custom_id="vm:limit")
    async def limit(self, interaction, button) -> None:
        if await self._ok(interaction):
            await interaction.response.send_modal(LimitModal(interaction.channel))

    @discord.ui.button(emoji="✏️", style=discord.ButtonStyle.secondary, custom_id="vm:rename")
    async def rename(self, interaction, button) -> None:
        if await self._ok(interaction):
            await interaction.response.send_modal(RenameModal(interaction.channel))

    @discord.ui.button(emoji="👑", style=discord.ButtonStyle.primary, custom_id="vm:claim")
    async def claim(self, interaction, button) -> None:
        channel = interaction.channel
        owner = self.cog._owner_of(interaction.guild.id, channel.id)
        if owner is None:
            await interaction.response.send_message("This isn't a VoiceMaster channel.", ephemeral=True)
            return
        if any(m.id == owner for m in channel.members):
            await interaction.response.send_message("The owner is still here — you can't claim it.", ephemeral=True)
            return
        self.cog._set_owner(interaction.guild.id, channel.id, interaction.user.id)
        await channel.set_permissions(interaction.user, overwrite=_owner_overwrite(), reason="VoiceMaster claim")
        await interaction.response.send_message("👑 You own this channel now.", ephemeral=True)


PANEL_BUTTONS = (  # (method on ControlPanel, label) — same custom IDs, so the persistent panel answers after restarts
    (("lock", "Lock"), ("unlock", "Unlock"), ("hide", "Hide"), ("reveal", "Reveal")),
    (("limit", "Limit"), ("rename", "Rename"), ("claim", "Claim")),
)


def panel_layout(cog, owner, channel) -> discord.ui.LayoutView:
    """The card posted in a new voice channel: whose it is, and labelled controls."""
    persistent = ControlPanel(cog)
    view = discord.ui.LayoutView(timeout=None)
    rows = []
    for row in PANEL_BUTTONS:
        buttons = []
        for name, label in row:
            source = getattr(persistent, name)
            button = discord.ui.Button(label=label, emoji=source.emoji, style=source.style,
                                       custom_id=source.custom_id)
            button.callback = source.callback
            buttons.append(button)
        rows.append(controls(*buttons))
    view.add_item(panel(
        text(f"-# 🔊 VoiceMaster\n## {getattr(channel, 'name', 'Your channel')}\n"
             f"{owner.mention}, this channel is yours. It's deleted when everyone leaves."),
        line(), *rows,
        text(subtext("Only the owner and mods can use these · or type `voice lock`, `voice limit 5`, "
                     "`voice permit @user`…")),
        colour=BRAND))
    return view
