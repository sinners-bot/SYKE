"""Server profile: let a server's admins give SYKE his own nickname and profile picture in their server.

Discord lets a bot have a per-server profile (PATCH /guilds/{id}/members/@me), so this changes how SYKE looks
in that one server only — his global name and avatar, and every other server, stay untouched.

    serverprofile                 show SYKE's look here
    serverprofile name <text>     nickname here (`reset` to clear)
    serverprofile avatar [url]    picture from an attachment, a replied-to image, or a link (`reset` to clear)
    serverprofile banner [url]    profile banner, same sources (`reset` to clear)
    serverprofile bio <text>      "About me" here (`reset` to clear)
    serverprofile reset           back to his normal name, picture, banner and bio
"""

from __future__ import annotations

import ipaddress
import logging
from urllib.parse import urljoin, urlparse

import discord
import httpx
from discord.ext import commands

from .moderation import BRAND, DANGER, OK, WARN, bot_lacks, embed, moderator

log = logging.getLogger("syke.botprofile")

RESET_WORDS = {"reset", "clear", "none", "off", "default", "remove"}
MAX_NICK = 32
MAX_BIO = 190                         # Discord's "About me" limit
MAX_IMAGE = 8 * 1024 * 1024          # Discord takes up to ~10 MB; stay under it
MAX_REDIRECTS = 3
BLOCKED_SUFFIXES = (".internal", ".local", ".localhost", ".lan", ".home")


def sniff_image(data: bytes) -> str | None:
    """The image type from its first bytes (what Discord accepts for avatars), or None."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def safe_url(url: str) -> bool:
    """Only public https links: never localhost, private IPs or internal hostnames (the bot's own network)."""
    try:
        parts = urlparse(url.strip())
    except ValueError:
        return False
    host = (parts.hostname or "").lower().rstrip(".")
    if parts.scheme != "https" or not host or host == "localhost" or host.endswith(BLOCKED_SUFFIXES):
        return False
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return "." in host                     # a real public domain name
    return ip.is_global


async def fetch_image(url: str) -> bytes:
    """Download an image link safely: https only, re-checked on every redirect, size-capped. Raises ValueError."""
    async with httpx.AsyncClient(timeout=10, follow_redirects=False) as client:
        for _ in range(MAX_REDIRECTS + 1):
            if not safe_url(url):
                raise ValueError("That link isn't allowed — use a public `https://` image link.")
            async with client.stream("GET", url, headers={"User-Agent": "SYKE-bot"}) as resp:
                if resp.is_redirect and resp.headers.get("location"):
                    url = urljoin(url, resp.headers["location"])
                    continue
                if resp.status_code != 200:
                    raise ValueError(f"Couldn't download that image (HTTP {resp.status_code}).")
                size = int(resp.headers.get("content-length") or 0)
                if size > MAX_IMAGE:
                    raise ValueError("That image is over 8 MB.")
                data = bytearray()
                async for chunk in resp.aiter_bytes():
                    data += chunk
                    if len(data) > MAX_IMAGE:
                        raise ValueError("That image is over 8 MB.")
                return bytes(data)
        raise ValueError("That link redirects too many times.")


class BotProfile(commands.Cog, name="Server Profile"):
    def __init__(self, bot) -> None:
        self.bot = bot

    def _saved_bio(self, guild_id: int) -> str | None:
        """Discord doesn't send a member's bio back, so SYKE remembers the one he was given here."""
        storage = getattr(self.bot, "storage", None)
        return (storage.get_config(guild_id, "serverprofile") or {}).get("bio") if storage else None

    def _remember_bio(self, guild_id: int, bio: str | None) -> None:
        storage = getattr(self.bot, "storage", None)
        if storage:
            storage.update_config(guild_id, "serverprofile", bio=bio)

    def _p(self, ctx) -> str:
        prefix_for = getattr(self.bot, "prefix_for", None)
        return prefix_for(ctx.guild.id) if prefix_for else "!"

    def _card(self, title: str, body: str, me, colour=OK) -> discord.Embed:
        card = embed(title, body, colour)
        url = getattr(getattr(me, "display_avatar", None), "url", None)
        if url:
            card.set_thumbnail(url=url)
        card.set_footer(text="Only changes how SYKE looks in this server")
        return card

    async def _apply(self, ctx, **changes) -> object | None:
        """Edit SYKE's own member in this server; replies with a clear reason on failure."""
        try:
            updated = await ctx.guild.me.edit(reason=f"Server profile changed by {ctx.author} ({ctx.author.id})",
                                              **changes)
        except ValueError:                       # discord.py rejects image bytes it can't identify
            await ctx.reply(embed=embed("Not an image SYKE can use", "Use a PNG, JPEG, GIF or WebP.", DANGER))
            return None
        except discord.Forbidden:
            await ctx.reply(embed=embed("Discord said no",
                                        "SYKE isn't allowed to change that here — check his role permissions.",
                                        DANGER))
            return None
        except discord.HTTPException as err:
            if err.status == 429:
                msg = "Discord limits how often a bot can change its look. Give it a few minutes and try again."
            else:
                msg = f"Discord rejected it: {err.text or err}"
            await ctx.reply(embed=embed("Couldn't change it", msg[:900], DANGER))
            return None
        return updated or ctx.guild.me

    async def _image_from(self, ctx, source: str | None, what: str = "avatar") -> bytes | None:
        """The new picture: an attachment, the replied-to message's image, or a link. Replies itself on failure."""
        atts = list(ctx.message.attachments)
        ref = getattr(getattr(ctx.message, "reference", None), "resolved", None)
        if not atts and not source and isinstance(ref, discord.Message):
            atts = list(ref.attachments)
            if not atts:
                source = next((e.image.url or e.thumbnail.url for e in ref.embeds
                               if (e.image and e.image.url) or (e.thumbnail and e.thumbnail.url)), None)
        try:
            if atts:
                att = atts[0]
                if att.size > MAX_IMAGE:
                    raise ValueError("That image is over 8 MB.")
                data = await att.read()
            elif source:
                data = await fetch_image(source.strip("<>"))
            else:
                p = self._p(ctx)
                await ctx.reply(embed=embed(
                    "Which picture?", f"Attach an image to `{p}serverprofile {what}`, reply to an image with it, or "
                    f"give a link: `{p}serverprofile {what} https://…`.", WARN))
                return None
        except ValueError as err:
            await ctx.reply(embed=embed("Couldn't use that image", str(err), DANGER))
            return None
        except (httpx.HTTPError, discord.HTTPException):
            await ctx.reply(embed=embed("Couldn't download that image", "Try another link or attach it.", DANGER))
            return None
        if sniff_image(data) is None:
            await ctx.reply(embed=embed("Not an image SYKE can use", "Use a PNG, JPEG, GIF or WebP.", DANGER))
            return None
        return data

    @commands.group(name="serverprofile", aliases=["botprofile", "sykeprofile"], invoke_without_command=True,
                    case_insensitive=True, help="Admins: change SYKE's nickname and profile picture in this server")
    @moderator("manage_guild")
    async def serverprofile(self, ctx: commands.Context) -> None:
        me, p = ctx.guild.me, self._p(ctx)
        has_pic = getattr(me, "guild_avatar", None) is not None
        banner = getattr(me, "guild_banner", None)
        bio = self._saved_bio(ctx.guild.id)
        body = (f"**Name here:** {discord.utils.escape_markdown(me.display_name)}"
                f"{'' if me.nick else ' *(his normal name)*'}\n"
                f"**Picture here:** {'custom for this server' if has_pic else 'his normal picture'}\n"
                f"**Banner here:** {'custom for this server' if banner is not None else 'his normal banner'}\n"
                f"**Bio here:** {discord.utils.escape_markdown(bio) if bio else '*his normal bio*'}\n\n"
                f"`{p}serverprofile name <new name>` · `{p}serverprofile bio <text>`\n"
                f"`{p}serverprofile avatar` · `{p}serverprofile banner` (attach, reply, or link)\n"
                f"`{p}serverprofile reset` puts everything back.")
        card = self._card("🪪 SYKE's look in this server", body, me, BRAND)
        if banner is not None and getattr(banner, "url", None):
            card.set_image(url=banner.url)
        await ctx.reply(embed=card)

    @serverprofile.command(name="name", aliases=["nick", "nickname", "rename"],
                           help="SYKE's nickname in this server (`reset` to clear)")
    async def sp_name(self, ctx: commands.Context, *, name: str) -> None:
        missing = bot_lacks(ctx.guild, "change_nickname")
        if missing:
            await ctx.reply(embed=embed("SYKE needs a permission",
                                        "Give SYKE **Change Nickname** so he can rename himself.", DANGER))
            return
        name = name.strip()
        nick = None if name.lower() in RESET_WORDS else name
        if nick is not None and not 1 <= len(nick) <= MAX_NICK:
            await ctx.reply(embed=embed("Too long", f"Discord nicknames are 1–{MAX_NICK} characters.", WARN))
            return
        me = await self._apply(ctx, nick=nick)
        if me is not None:
            shown = discord.utils.escape_markdown(nick or me.name)
            await ctx.reply(embed=self._card("✅ Name changed" if nick else "✅ Name reset",
                                             f"SYKE is now **{shown}** in this server.", me))

    @serverprofile.command(name="avatar", aliases=["pfp", "picture", "icon", "pic"],
                           help="SYKE's profile picture in this server: attach, reply to an image, or link")
    @commands.cooldown(2, 60, commands.BucketType.guild)
    async def sp_avatar(self, ctx: commands.Context, *, source: str | None = None) -> None:
        if source and source.strip().lower() in RESET_WORDS:
            me = await self._apply(ctx, avatar=None)
            if me is not None:
                await ctx.reply(embed=self._card("✅ Picture reset", "SYKE uses his normal picture here again.", me))
            return
        data = await self._image_from(ctx, source)
        if data is None:
            return
        async with ctx.typing():
            me = await self._apply(ctx, avatar=data)
        if me is not None:
            await ctx.reply(embed=self._card("✅ Picture changed",
                                             "SYKE has a new profile picture in this server.", me))

    @serverprofile.command(name="banner", aliases=["cover", "header"],
                           help="SYKE's profile banner in this server: attach, reply to an image, or link")
    @commands.cooldown(2, 60, commands.BucketType.guild)
    async def sp_banner(self, ctx: commands.Context, *, source: str | None = None) -> None:
        if source and source.strip().lower() in RESET_WORDS:
            me = await self._apply(ctx, banner=None)
            if me is not None:
                await ctx.reply(embed=self._card("✅ Banner reset", "SYKE uses his normal banner here again.", me))
            return
        data = await self._image_from(ctx, source, "banner")
        if data is None:
            return
        async with ctx.typing():
            me = await self._apply(ctx, banner=data)
        if me is not None:
            card = self._card("✅ Banner changed", "SYKE has a new profile banner in this server.\n"
                              "*Best at 680×240 — GIFs animate.*", me)
            url = getattr(getattr(me, "guild_banner", None), "url", None)
            if url:
                card.set_image(url=url)
            await ctx.reply(embed=card)

    @serverprofile.command(name="bio", aliases=["about", "aboutme", "description"],
                           help="SYKE's About Me in this server (`reset` to clear)")
    async def sp_bio(self, ctx: commands.Context, *, text: str) -> None:
        text = text.strip()
        bio = None if text.lower() in RESET_WORDS else text
        if bio is not None and len(bio) > MAX_BIO:
            await ctx.reply(embed=embed("Too long", f"Discord bios are up to {MAX_BIO} characters "
                                        f"(that's {len(bio)}).", WARN))
            return
        me = await self._apply(ctx, bio=bio)
        if me is not None:
            self._remember_bio(ctx.guild.id, bio)
            if bio:
                await ctx.reply(embed=self._card("✅ Bio changed",
                                                 f"SYKE's About Me here:\n>>> {discord.utils.escape_markdown(bio)}", me))
            else:
                await ctx.reply(embed=self._card("✅ Bio reset", "SYKE uses his normal bio here again.", me))

    @serverprofile.command(name="reset", aliases=["clear", "default"],
                           help="Put SYKE's name, picture, banner and bio back to normal in this server")
    async def sp_reset(self, ctx: commands.Context) -> None:
        changes: dict = {"avatar": None, "banner": None, "bio": None}
        if ctx.guild.me.nick and not bot_lacks(ctx.guild, "change_nickname"):
            changes["nick"] = None
        me = await self._apply(ctx, **changes)
        if me is not None:
            self._remember_bio(ctx.guild.id, None)
            await ctx.reply(embed=self._card("✅ Back to normal",
                                             "SYKE's name, picture, banner and bio here are back to his usual ones.",
                                             me))
