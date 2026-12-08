"""Embed scripts: bleed-style text that builds a rich message.

    {embed}$v{title: Welcome {user.name}}$v{description: You're member #{guild.count}}$v{color: #8b5cf6}
    $v{thumbnail: {user.avatar}}$v{footer: Read the rules && {guild.icon}}$v{button: Rules && https://…}

Sections are separated by `$v`; parameters inside one are separated by `&&`. Anything not starting with
`{embed}` is plain text. Supported: title, description, color/colour, url, author (name && icon && url),
footer (text && icon), image, thumbnail, field (name && value && inline), timestamp, content (the text above the
embed), button (label && url — link buttons, up to 5).

Variables are filled in *after* the script is split into sections, so a member whose name contains `$v` or `&&`
can't inject anything into the message.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone

import discord

MAX_BUTTONS = 5
HEX = re.compile(r"#?([0-9a-fA-F]{6}|[0-9a-fA-F]{3})")
NAMED = {"red": 0xEF4444, "orange": 0xF97316, "yellow": 0xEAB308, "green": 0x22C55E, "blue": 0x3B82F6,
         "purple": 0x8B5CF6, "pink": 0xEC4899, "white": 0xFFFFFF, "black": 0x010101, "grey": 0x6B7280,
         "gray": 0x6B7280, "blurple": 0x5865F2, "invisible": 0x2B2D31}
URL = re.compile(r"https?://\S+", re.I)
VARIABLE = re.compile(r"\{([a-z_]+(?:\.[a-z_]+)?)\}", re.I)

VARIABLE_HELP = (
    "{user} {user.mention} {user.name} {user.display_name} {user.id} {user.avatar} {user.created_at} "
    "{user.joined_at} · {guild.name} {guild.id} {guild.count} {guild.icon} {guild.boost_count} {guild.boost_tier} "
    "· {channel} {channel.name} · {date} {time}"
)


@dataclass
class Rendered:
    content: str | None
    embed: discord.Embed | None
    view: discord.ui.View | None


def is_script(text: str | None) -> bool:
    return bool(text) and text.lstrip().lower().startswith("{embed}")


def parse_colour(text: str) -> int | None:
    t = (text or "").strip().lower()
    if t in NAMED:
        return NAMED[t]
    m = HEX.fullmatch(t)
    if not m:
        return None
    h = m.group(1)
    if len(h) == 3:                                   # #f0a → #ff00aa
        h = "".join(c * 2 for c in h)
    return int(h, 16)


def build_vars(member=None, guild=None, channel=None, extra: dict | None = None) -> dict[str, str]:
    """The values for {variables}. Old-style SYKE placeholders ({mention}, {name}, {server}, {count}) work too."""
    now = datetime.now(timezone.utc)
    v: dict[str, str] = {"date": now.strftime("%Y-%m-%d"), "time": now.strftime("%H:%M UTC")}
    guild = guild or getattr(member, "guild", None)
    if member is not None:
        avatar = getattr(getattr(member, "display_avatar", None), "url", "") or ""
        created = getattr(member, "created_at", None)
        joined = getattr(member, "joined_at", None)
        v.update({
            "user": getattr(member, "mention", ""), "user.mention": getattr(member, "mention", ""),
            "user.name": getattr(member, "name", ""), "user.id": str(getattr(member, "id", "")),
            "user.display_name": getattr(member, "display_name", "") or getattr(member, "name", ""),
            "user.avatar": avatar,
            "user.created_at": f"<t:{int(created.timestamp())}:R>" if created else "",
            "user.joined_at": f"<t:{int(joined.timestamp())}:R>" if joined else "",
            "mention": getattr(member, "mention", ""),
            "name": getattr(member, "display_name", "") or getattr(member, "name", ""),
            "username": getattr(member, "name", ""),
        })
    if guild is not None:
        icon = getattr(getattr(guild, "icon", None), "url", "") or ""
        v.update({
            "guild": guild.name, "guild.name": guild.name, "guild.id": str(guild.id), "server": guild.name,
            "guild.count": f"{getattr(guild, 'member_count', 0) or 0:,}",
            "count": f"{getattr(guild, 'member_count', 0) or 0:,}",
            "guild.icon": icon, "guild.boost_count": str(getattr(guild, "premium_subscription_count", 0) or 0),
            "guild.boost_tier": str(getattr(guild, "premium_tier", 0) or 0),
        })
    if channel is not None:
        v.update({"channel": getattr(channel, "mention", ""), "channel.mention": getattr(channel, "mention", ""),
                  "channel.name": getattr(channel, "name", "")})
    for k, val in (extra or {}).items():
        v[k] = "" if val is None else str(val)
    return v


def fill(text: str, variables: dict[str, str]) -> str:
    """Swap {variables}. Unknown ones are left as typed."""
    return VARIABLE.sub(lambda m: variables.get(m.group(1).lower(), m.group(0)), text or "")


def _sections(script: str) -> list[tuple[str, str]]:
    body = script.lstrip()[len("{embed}"):]
    out = []
    for raw in body.split("$v"):
        raw = raw.strip()
        if not (raw.startswith("{") and raw.endswith("}")):
            continue
        inner = raw[1:-1]
        key, _, value = inner.partition(":")
        out.append((key.strip().lower(), value.strip()))
    return out


def _url(value: str) -> str | None:
    value = value.strip()
    return value if URL.fullmatch(value) else None


def render(script: str, variables: dict[str, str] | None = None) -> Rendered:
    """Turn a script (or plain text) into content + embed + link buttons, filling variables safely."""
    variables = variables or {}
    if not is_script(script):
        return Rendered(fill(script, variables)[:2000] or None, None, None)
    card = discord.Embed()
    content, buttons, has_body = None, [], False
    for key, value in _sections(script):
        parts = [fill(p.strip(), variables) for p in value.split("&&")]
        first = parts[0] if parts else ""
        if key == "title":
            card.title, has_body = first[:256], True
        elif key in ("description", "desc"):
            card.description, has_body = first[:4096], True
        elif key in ("color", "colour"):
            colour = parse_colour(first)
            if colour is not None:
                card.colour = discord.Colour(colour)
        elif key == "url" and _url(first):
            card.url = first
        elif key == "author" and first:
            card.set_author(name=first[:256], icon_url=_url(parts[1]) if len(parts) > 1 else None,
                            url=_url(parts[2]) if len(parts) > 2 else None)
            has_body = True
        elif key == "footer" and first:
            card.set_footer(text=first[:2048], icon_url=_url(parts[1]) if len(parts) > 1 else None)
            has_body = True
        elif key == "image" and _url(first):
            card.set_image(url=first)
            has_body = True
        elif key == "thumbnail" and _url(first):
            card.set_thumbnail(url=first)
            has_body = True
        elif key == "field" and len(parts) >= 2 and len(card.fields) < 25:
            inline = len(parts) > 2 and parts[2].strip().lower() in ("true", "yes", "inline", "1")
            card.add_field(name=first[:256] or "​", value=parts[1][:1024] or "​", inline=inline)
            has_body = True
        elif key == "timestamp":
            card.timestamp = datetime.now(timezone.utc)
        elif key in ("content", "message"):
            content = value and fill(value, variables)[:2000]
        elif key == "button" and len(parts) >= 2 and _url(parts[1]) and len(buttons) < MAX_BUTTONS:
            buttons.append(discord.ui.Button(label=first[:80] or "Link", url=parts[1].strip()))
    view = None
    if buttons:
        view = discord.ui.View(timeout=None)
        for b in buttons:
            view.add_item(b)
    _trim(card)
    return Rendered(content or None, card if has_body else None, view)


def _trim(card: discord.Embed) -> None:
    """Keep an embed inside Discord's 6000-character total."""
    while len(card) > 6000 and card.fields:
        card.remove_field(-1)
    if len(card) > 6000 and card.description:
        card.description = card.description[: max(0, len(card.description) - (len(card) - 6000))]


# --- commands ---

from discord.ext import commands  # noqa: E402

from .moderation import BRAND, DANGER, OK, WARN, embed as card_embed, moderator  # noqa: E402

EXAMPLE = ("{embed}$v{title: Welcome to {guild.name}}$v{description: Hey {user.mention}, read the rules!}"
           "$v{color: #8b5cf6}$v{thumbnail: {user.avatar}}$v{footer: Member #{guild.count}}"
           "$v{button: Rules && https://discord.com}")


class EmbedTools(commands.Cog, name="Embeds"):
    def __init__(self, bot) -> None:
        self.bot = bot

    def _p(self, ctx) -> str:
        return self.bot.prefix_for(ctx.guild.id) if hasattr(self.bot, "prefix_for") else "!"

    @commands.group(name="embed", aliases=["embeds", "embedscript", "createembed"], invoke_without_command=True,
                    case_insensitive=True, help="Build rich messages with embed scripts")
    @commands.guild_only()
    @moderator("manage_messages")
    async def embed_group(self, ctx: commands.Context) -> None:
        p = self._p(ctx)
        await ctx.reply(embed=card_embed(
            "🧱 Embed scripts", "Write `{embed}` then sections joined by `$v`:\n"
            "`title` `description` `color` `url` `author: name && icon && url` `footer: text && icon` `image` "
            "`thumbnail` `field: name && value && inline` `timestamp` `content` `button: label && url`\n\n"
            f"**Example:**\n```{EXAMPLE}```\n`{p}embed preview <script>` · `{p}embed send #channel <script>` · "
            f"`{p}embed variables`\nScripts also work in `welcome`, `joinleave`, `boosts` and `autoresponder` "
            "messages.", BRAND))

    @embed_group.command(name="variables", aliases=["vars", "placeholders"], help="Variables you can use")
    async def embed_vars(self, ctx: commands.Context) -> None:
        await ctx.reply(embed=card_embed("🧱 Variables", VARIABLE_HELP.replace(" · ", "\n"), BRAND))

    @embed_group.command(name="preview", aliases=["test", "show"], help="Preview a script here")
    async def embed_preview(self, ctx: commands.Context, *, script: str) -> None:
        out = render(script, build_vars(ctx.author, ctx.guild, ctx.channel))
        if not (out.content or out.embed):
            await ctx.reply(embed=card_embed("Nothing to show", "That script has no visible parts.", WARN))
            return
        await ctx.send(content=out.content, embed=out.embed, view=out.view,
                       allowed_mentions=discord.AllowedMentions.none())

    @embed_group.command(name="send", aliases=["post"], help="Post a script in a channel")
    async def embed_send(self, ctx: commands.Context, channel: discord.TextChannel, *, script: str) -> None:
        mine = channel.permissions_for(ctx.author)
        if not (mine.view_channel and mine.send_messages):
            await ctx.reply(embed=card_embed("Not your channel", f"You can't post in {channel.mention}.", DANGER))
            return
        theirs = channel.permissions_for(ctx.guild.me)
        if not (theirs.send_messages and theirs.embed_links):
            await ctx.reply(embed=card_embed("SYKE can't post there", f"Give SYKE **Send Messages** and **Embed "
                                             f"Links** in {channel.mention}.", DANGER))
            return
        out = render(script, build_vars(ctx.author, ctx.guild, channel))
        if not (out.content or out.embed):
            await ctx.reply(embed=card_embed("Nothing to send", "That script has no visible parts.", WARN))
            return
        sent = await channel.send(content=out.content, embed=out.embed, view=out.view,
                                  allowed_mentions=discord.AllowedMentions(users=True, everyone=False, roles=False))
        await ctx.reply(embed=card_embed("✅ Sent", f"[Posted in {channel.mention}]({sent.jump_url})", OK))
