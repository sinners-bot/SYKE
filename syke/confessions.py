"""Anonymous confessions: members post through SYKE without their name, and people reply in a thread.

Members press **📝 Confess** (on the channel's panel and under every confession) and type into a private form; SYKE
posts it as "💭 Confession #12" with a thread for replies. **💬 Reply anonymously** answers inside that thread without
a name, and **🚩 Report** tells staff. Members can't see who posted, but staff can: every confession and anonymous
reply goes to the staff log with its author, and `confess who <number>` looks one up.

    confess setup #channel [#staff-log]   (Manage Server) post the panel; the log defaults to SYKE's log channel
    confess who <number> · confess delete <number> · confess ban @member · confess unban @member   (Manage Messages)
    confess images on|off · confess cooldown <seconds> · confess off · confess settings

Confessions skip pings (no @everyone, no mentions), respect the server's blocked-word filter, block invite links and
have a per-member cooldown. Records keep the last MAX_RECORDS posts.
"""

from __future__ import annotations

import contextlib
import io
import logging
import re
import time

import discord
from discord.ext import commands

from . import looks
from .moderation import OK, WARN, embed, moderator, problem
from .style import BRAND, DOT, controls, line, panel, subtext, text

log = logging.getLogger("syke.confessions")

CONFIG = "confessions"
MAX_LENGTH = 1500
MAX_RECORDS = 1000
DEFAULT_COOLDOWN = 60
MAX_IMAGE = 8 * 1024 * 1024
INVITE = re.compile(r"(discord\.gg|discord(?:app)?\.com/invite)/\S+", re.I)
ACCENTS = [0x8B5CF6, 0xEC4899, 0x14B8A6, 0x3B82F6, 0xF59E0B, 0x22C55E, 0xEF4444, 0x6366F1]


def settings(storage, guild_id: int) -> dict:
    return storage.get_config(guild_id, CONFIG)


def why_not(storage, guild_id: int, member, words: str, now: float | None = None) -> str | None:
    """Why this member can't post this right now (None when they can)."""
    cfg = settings(storage, guild_id)
    if not cfg.get("channel"):
        return "Confessions are switched off here."
    if getattr(member, "id", None) in set(cfg.get("banned") or []):
        return "You can't post confessions here."
    if not words.strip():
        return "Write something first."
    if INVITE.search(words):
        return "No invite links in confessions."
    automod = storage.get_config(guild_id, "automod")
    if automod.get("filter_on"):
        from .automod import filter_hit
        if filter_hit(words, automod.get("words") or []):
            return "That has a word this server blocks."
    now = time.time() if now is None else now
    last = (cfg.get("last") or {}).get(str(member.id), 0)
    wait = int(cfg.get("cooldown", DEFAULT_COOLDOWN)) - (now - last)
    if wait > 0:
        return f"Slow down: you can post again in {int(wait) + 1}s."
    return None


def record(storage, guild_id: int, member_id: int, kind: str, message_id: int, number: int, now: float) -> None:
    cfg = settings(storage, guild_id)
    posts = dict(cfg.get("posts") or {})
    posts[str(message_id)] = {"n": number, "user": member_id, "kind": kind, "at": int(now)}
    if len(posts) > MAX_RECORDS:
        for old in sorted(posts, key=lambda k: posts[k]["at"])[:len(posts) - MAX_RECORDS]:
            del posts[old]
    last = dict(cfg.get("last") or {})
    last[str(member_id)] = now
    storage.update_config(guild_id, CONFIG, posts=posts, last=last)


def lookup(storage, guild_id: int, number: int) -> tuple[str, dict] | None:
    """The confession post (message id, record) with this number."""
    for mid, rec in (settings(storage, guild_id).get("posts") or {}).items():
        if rec.get("kind") == "post" and rec.get("n") == number:
            return mid, rec
    return None


# --- cards ---------------------------------------------------------------------------------------------------------

def confession_card(number: int, words: str, image: str | None = None, *, buttons: bool = True
                    ) -> discord.ui.LayoutView:
    view = discord.ui.LayoutView(timeout=None)
    items = [text(f"## 💭 Confession #{number}\n>>> {words[:MAX_LENGTH]}")]
    if image:
        items.append(discord.ui.MediaGallery(discord.MediaGalleryItem(f"attachment://{image}")))
    if buttons:
        items += [line(), controls(ConfessButton("new"), ConfessButton("reply"), ConfessButton("report")),
                  text(subtext("Anonymous · reply in the thread, or press Reply anonymously"))]
    view.add_item(panel(*items, colour=discord.Colour(ACCENTS[number % len(ACCENTS)])))
    return view


def reply_card(number: int, words: str) -> discord.ui.LayoutView:
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(panel(text(f"-# 🕶️ Anonymous reply\n{words[:MAX_LENGTH]}"),
                        controls(ConfessButton("reply"), ConfessButton("report")),
                        colour=discord.Colour(ACCENTS[number % len(ACCENTS)])))
    return view


PANEL_TITLE = "💭 Confessions"
PANEL_FOOTER = "🔒 Members can't see who posted. Staff can, if a confession breaks the rules."


def panel_text(cfg: dict) -> str:
    images = " You can add a picture." if cfg.get("images") else ""
    return ("Say what you can't say with your name on it. Press **Confess**, type it in, and SYKE posts it without "
            f"your name.{images} People reply in the thread under it.")


def panel_card(cfg: dict, guild=None) -> discord.ui.LayoutView:
    look = cfg.get("look") or {}
    view = discord.ui.LayoutView(timeout=None)
    items = looks.card(look, title=(look.get("title") or PANEL_TITLE)[:256], body=look.get("text") or panel_text(cfg),
                       controls=[controls(ConfessButton("new"))], guild=guild, footer=PANEL_FOOTER)
    view.add_item(panel(*items, colour=discord.Colour(looks.colour_of(look.get("colour"), BRAND.value))))
    return view


def log_card(kind: str, number: int, member, words: str, jump: str) -> discord.Embed:
    title = f"💭 Confession #{number}" if kind == "post" else f"🕶️ Anonymous reply on #{number}"
    card = embed(title, f"**By** {member.mention} (`{member.id}`)\n>>> {words[:1500]}", BRAND)
    card.add_field(name="Message", value=f"[Jump]({jump})")
    return card


# --- the form ------------------------------------------------------------------------------------------------------

class ConfessForm(discord.ui.Modal):
    def __init__(self, guild_id: int, *, reply_to: int | None = None, images: bool = False) -> None:
        super().__init__(title="🕶️ Anonymous reply" if reply_to else "💭 New confession", timeout=900)
        self.guild_id, self.reply_to = guild_id, reply_to
        self.words = discord.ui.TextInput(
            label="Your reply" if reply_to else "Your confession", style=discord.TextStyle.paragraph,
            max_length=MAX_LENGTH, placeholder="Nobody but staff will know it was you.")
        self.add_item(self.words)
        self.upload = None
        if images and not reply_to:
            self.upload = discord.ui.FileUpload(required=False, max_values=1)
            self.add_item(discord.ui.Label(text="A picture (optional)", component=self.upload))

    async def on_submit(self, interaction: discord.Interaction) -> None:
        cog = interaction.client.get_cog("Confessions")
        if cog is None:
            await interaction.response.send_message("Confessions are offline right now.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        image = (list(getattr(self.upload, "values", None) or [])[:1] or [None])[0] if self.upload else None
        if self.reply_to:
            said = await cog.reply(interaction.guild, interaction.user, self.reply_to, str(self.words.value))
        else:
            said = await cog.post(interaction.guild, interaction.user, str(self.words.value), image)
        await interaction.followup.send(said, ephemeral=True)


class ConfessButton(discord.ui.DynamicItem[discord.ui.Button], template=r"syke:confess:(?P<what>new|reply|report)"):
    LOOK = {"new": ("Confess", "📝", discord.ButtonStyle.primary),
            "reply": ("Reply anonymously", "💬", discord.ButtonStyle.secondary),
            "report": ("Report", "🚩", discord.ButtonStyle.secondary)}

    def __init__(self, what: str) -> None:
        label, emoji, style = self.LOOK[what]
        super().__init__(discord.ui.Button(label=label, emoji=emoji, style=style, custom_id=f"syke:confess:{what}"))
        self.what = what

    @classmethod
    async def from_custom_id(cls, interaction, item, match: re.Match):
        return cls(match["what"])

    async def callback(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        if guild is None:
            return
        storage = interaction.client.storage
        cfg = settings(storage, guild.id)
        found = (cfg.get("posts") or {}).get(str(interaction.message.id)) if interaction.message else None
        if self.what == "new":
            refusal = why_not(storage, guild.id, interaction.user, "-")
            if refusal:
                await interaction.response.send_message(refusal, ephemeral=True)
                return
            await interaction.response.send_modal(ConfessForm(guild.id, images=bool(cfg.get("images"))))
        elif self.what == "reply":
            if found is None:
                await interaction.response.send_message("That confession is too old to reply to anonymously.",
                                                        ephemeral=True)
                return
            refusal = why_not(storage, guild.id, interaction.user, "-")
            if refusal:
                await interaction.response.send_message(refusal, ephemeral=True)
                return
            await interaction.response.send_modal(ConfessForm(guild.id, reply_to=int(found["n"])))
        else:
            cog = interaction.client.get_cog("Confessions")
            await interaction.response.defer(ephemeral=True, thinking=True)
            said = await cog.report(guild, interaction.user, interaction.message, found) if cog else "Offline."
            await interaction.followup.send(said, ephemeral=True)


# --- the cog -------------------------------------------------------------------------------------------------------

class Confessions(commands.Cog, name="Confessions"):
    """Anonymous confessions with replies, reports and a staff log."""

    def __init__(self, bot) -> None:
        self.bot = bot

    async def cog_load(self) -> None:
        self.bot.add_dynamic_items(ConfessButton)

    async def cog_unload(self) -> None:
        self.bot.remove_dynamic_items(ConfessButton)

    def p(self, ctx) -> str:
        return self.bot.prefix_for(ctx.guild.id) if hasattr(self.bot, "prefix_for") else "!"

    def log_channel(self, guild):
        cfg = settings(self.bot.storage, guild.id)
        channel = guild.get_channel(cfg.get("log") or 0)
        if channel is None:
            logs = self.bot.storage.get_config(guild.id, "logs")
            channel = guild.get_channel(logs.get("messages") or 0)
        return channel

    async def _log(self, guild, card: discord.Embed) -> None:
        channel = self.log_channel(guild)
        if channel is not None:
            with contextlib.suppress(discord.HTTPException):
                await channel.send(embed=card, allowed_mentions=discord.AllowedMentions.none())

    async def post(self, guild, member, words: str, image=None, now: float | None = None) -> str:
        storage, now = self.bot.storage, time.time() if now is None else now
        refusal = why_not(storage, guild.id, member, words, now)
        if refusal:
            return refusal
        cfg = settings(storage, guild.id)
        channel = guild.get_channel(cfg.get("channel") or 0)
        if channel is None:
            return "The confessions channel is gone. Ask an admin to run `confess setup`."
        file = None
        if image is not None and cfg.get("images"):
            if not (getattr(image, "content_type", "") or "").startswith("image/"):
                return "Only pictures can go with a confession."
            if (getattr(image, "size", 0) or 0) > MAX_IMAGE:
                return "That picture is too big (8 MB at most)."
            name = "confession" + (re.search(r"\.\w+$", image.filename or "") or [".png"])[0].lower()
            file = discord.File(io.BytesIO(await image.read()), filename=name)
        number = int(cfg.get("counter") or 0) + 1
        storage.update_config(guild.id, CONFIG, counter=number)
        try:
            kwargs = {"file": file} if file else {}
            sent = await channel.send(view=confession_card(number, words, file.filename if file else None),
                                      allowed_mentions=discord.AllowedMentions.none(), **kwargs)
        except discord.HTTPException:
            return "SYKE couldn't post in the confessions channel. Ask an admin to check its permissions."
        record(storage, guild.id, member.id, "post", sent.id, number, now)
        with contextlib.suppress(discord.HTTPException):
            await sent.create_thread(name=f"💬 Confession #{number}", auto_archive_duration=1440,
                                     reason="Confession replies")
        await self._log(guild, log_card("post", number, member, words, sent.jump_url))
        return f"Posted as **Confession #{number}**. Nobody but staff can see it was you."

    async def reply(self, guild, member, number: int, words: str, now: float | None = None) -> str:
        storage, now = self.bot.storage, time.time() if now is None else now
        refusal = why_not(storage, guild.id, member, words, now)
        if refusal:
            return refusal
        found = lookup(storage, guild.id, number)
        channel = guild.get_channel(settings(storage, guild.id).get("channel") or 0)
        if found is None or channel is None:
            return "That confession is gone."
        thread = guild.get_thread(int(found[0])) if hasattr(guild, "get_thread") else None
        if thread is None:
            try:
                thread = await channel.get_partial_message(int(found[0])).create_thread(
                    name=f"💬 Confession #{number}", auto_archive_duration=1440)
            except discord.HTTPException:
                return "SYKE couldn't open the replies thread."
        try:
            if getattr(thread, "archived", False):
                await thread.edit(archived=False)
            sent = await thread.send(view=reply_card(number, words), allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            return "SYKE couldn't post your reply."
        record(storage, guild.id, member.id, "reply", sent.id, number, now)
        await self._log(guild, log_card("reply", number, member, words, sent.jump_url))
        return f"Replied anonymously on **Confession #{number}**."

    async def report(self, guild, reporter, message, found: dict | None) -> str:
        if found is None:
            return "That one is too old to report here. Tell a staff member."
        what = f"Confession #{found['n']}" if found.get("kind") == "post" else f"an anonymous reply on #{found['n']}"
        card = embed(f"🚩 Reported: {what}", f"**Reported by** {reporter.mention}\n**Written by** <@{found['user']}> "
                                              f"(`{found['user']}`)", WARN)
        if message is not None:
            card.add_field(name="Message", value=f"[Jump]({message.jump_url})")
        await self._log(guild, card)
        return "Thanks. Staff will take a look."

    # --- commands ---

    @commands.group(name="confess", aliases=["confession", "confessions"], invoke_without_command=True,
                    case_insensitive=True, help="Anonymous confessions")
    @commands.guild_only()
    async def confess(self, ctx: commands.Context) -> None:
        cfg = settings(self.bot.storage, ctx.guild.id)
        channel = ctx.guild.get_channel(cfg.get("channel") or 0)
        if channel is None:
            await ctx.reply(embed=problem("Confessions are off", f"An admin can run `{self.p(ctx)}confess setup "
                                                                 "#channel`."))
            return
        await ctx.reply(embed=embed("💭 Confessions", f"Press **📝 Confess** in {channel.mention}. You type it into a "
                                    "private form, so nobody sees you write it."))

    @confess.command(name="setup", help="Post the confessions panel: confess setup #channel [#staff-log]")
    @moderator("manage_guild")
    async def confess_setup(self, ctx: commands.Context, channel: discord.TextChannel,
                            log_channel: discord.TextChannel | None = None) -> None:
        self.bot.storage.update_config(ctx.guild.id, CONFIG, channel=channel.id,
                                       log=log_channel.id if log_channel else None)
        await self.post_panel(ctx.guild)
        where = self.log_channel(ctx.guild)
        await ctx.reply(embed=embed("💭 Confessions on", f"Panel posted in {channel.mention}. " + (
            f"Who wrote what goes to {where.mention}." if where else
            f"No staff log yet: add one with `{self.p(ctx)}confess setup {channel.mention} #log`."), OK))

    async def post_panel(self, guild):
        cfg = settings(self.bot.storage, guild.id)
        channel = guild.get_channel(cfg.get("channel") or 0)
        if channel is None:
            return None
        if cfg.get("panel"):
            with contextlib.suppress(discord.HTTPException):
                await channel.get_partial_message(cfg["panel"]).delete()
        sent = await channel.send(view=panel_card(cfg, guild))
        self.bot.storage.update_config(guild.id, CONFIG, panel=sent.id)
        return sent

    async def refresh_panel(self, guild) -> bool:
        """Redraw the posted panel in place, after its look changed. False if there's no panel to redraw."""
        cfg = settings(self.bot.storage, guild.id)
        channel = guild.get_channel(cfg.get("channel") or 0)
        if channel is None or not cfg.get("panel"):
            return False
        try:
            await channel.get_partial_message(cfg["panel"]).edit(view=panel_card(cfg, guild))
        except discord.NotFound:
            return bool(await self.post_panel(guild))
        return True

    @confess.command(name="who", aliases=["author"], help="Who wrote a confession (staff only)")
    @moderator("manage_messages")
    async def confess_who(self, ctx: commands.Context, number: int) -> None:
        found = lookup(self.bot.storage, ctx.guild.id, number)
        if found is None:
            await ctx.reply(embed=problem("Not found", f"No record of confession #{number}."))
            return
        replies = [r for r in (settings(self.bot.storage, ctx.guild.id).get("posts") or {}).values()
                   if r.get("kind") == "reply" and r.get("n") == number]
        extra = f"\n{len(replies)} anonymous replies: " + ", ".join(sorted({f"<@{r['user']}>" for r in replies})) \
            if replies else ""
        await ctx.reply(embed=embed(f"🔎 Confession #{number}", f"Written by <@{found[1]['user']}> "
                                    f"(`{found[1]['user']}`) <t:{found[1]['at']}:R>.{extra}"),
                        allowed_mentions=discord.AllowedMentions.none())

    @confess.command(name="delete", aliases=["del", "remove"], help="Delete a confession")
    @moderator("manage_messages")
    async def confess_delete(self, ctx: commands.Context, number: int) -> None:
        found = lookup(self.bot.storage, ctx.guild.id, number)
        channel = ctx.guild.get_channel(settings(self.bot.storage, ctx.guild.id).get("channel") or 0)
        if found is None or channel is None:
            await ctx.reply(embed=problem("Not found", f"No record of confession #{number}."))
            return
        with contextlib.suppress(discord.HTTPException):
            await channel.get_partial_message(int(found[0])).delete()
        await ctx.reply(embed=embed("🗑️ Deleted", f"Confession #{number} is gone.", OK))

    @confess.command(name="ban", aliases=["block"], help="Stop someone posting confessions")
    @moderator("manage_messages")
    async def confess_ban(self, ctx: commands.Context, member: discord.Member) -> None:
        banned = set(settings(self.bot.storage, ctx.guild.id).get("banned") or [])
        banned.add(member.id)
        self.bot.storage.update_config(ctx.guild.id, CONFIG, banned=sorted(banned))
        await ctx.reply(embed=embed("🚫 Blocked", f"{member.mention} can't post confessions or anonymous replies.",
                                    OK), allowed_mentions=discord.AllowedMentions.none())

    @confess.command(name="unban", aliases=["unblock"], help="Let someone post confessions again")
    @moderator("manage_messages")
    async def confess_unban(self, ctx: commands.Context, member: discord.Member) -> None:
        banned = set(settings(self.bot.storage, ctx.guild.id).get("banned") or [])
        banned.discard(member.id)
        self.bot.storage.update_config(ctx.guild.id, CONFIG, banned=sorted(banned))
        await ctx.reply(embed=embed("✅ Unblocked", f"{member.mention} can post confessions again.", OK),
                        allowed_mentions=discord.AllowedMentions.none())

    @confess.command(name="images", aliases=["pictures", "pics"], help="Allow a picture with confessions: on|off")
    @moderator("manage_guild")
    async def confess_images(self, ctx: commands.Context, switch: str) -> None:
        on = switch.lower() in ("on", "yes", "true", "enable")
        self.bot.storage.update_config(ctx.guild.id, CONFIG, images=on)
        await self.post_panel(ctx.guild)
        await ctx.reply(embed=embed("🖼️ Pictures " + ("on" if on else "off"), "Members can add one picture to a "
                                    "confession." if on else "Confessions are text only.", OK))

    @confess.command(name="cooldown", aliases=["slowmode"], help="Seconds between confessions per member")
    @moderator("manage_guild")
    async def confess_cooldown(self, ctx: commands.Context, seconds: int) -> None:
        seconds = max(0, min(seconds, 86400))
        self.bot.storage.update_config(ctx.guild.id, CONFIG, cooldown=seconds)
        await ctx.reply(embed=embed("⏱️ Cooldown set", f"One confession or reply every **{seconds}s** per member.",
                                    OK))

    @confess.command(name="settings", aliases=["status"], help="How confessions are set up")
    @moderator("manage_messages")
    async def confess_settings(self, ctx: commands.Context) -> None:
        cfg = settings(self.bot.storage, ctx.guild.id)
        where = self.log_channel(ctx.guild)
        lines = [f"**Channel** {DOT} " + (f"<#{cfg['channel']}>" if cfg.get("channel") else "off"),
                 f"**Staff log** {DOT} " + (where.mention if where else "none"),
                 f"**Posted** {DOT} {int(cfg.get('counter') or 0)}",
                 f"**Pictures** {DOT} {'on' if cfg.get('images') else 'off'}",
                 f"**Cooldown** {DOT} {int(cfg.get('cooldown', DEFAULT_COOLDOWN))}s",
                 f"**Blocked** {DOT} {len(cfg.get('banned') or [])}"]
        await ctx.reply(embed=embed("💭 Confessions", "\n".join(lines)))

    @confess.command(name="off", aliases=["disable"], help="Switch confessions off")
    @moderator("manage_guild")
    async def confess_off(self, ctx: commands.Context) -> None:
        cfg = settings(self.bot.storage, ctx.guild.id)
        channel = ctx.guild.get_channel(cfg.get("channel") or 0)
        if channel is not None and cfg.get("panel"):
            with contextlib.suppress(discord.HTTPException):
                await channel.get_partial_message(cfg["panel"]).delete()
        self.bot.storage.update_config(ctx.guild.id, CONFIG, channel=None, panel=None)
        await ctx.reply(embed=embed("💭 Confessions off", "Old confessions stay; nobody can post new ones.", WARN))
