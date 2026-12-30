"""The economy's messages in each server's own look.

Every economy reply is a card in the server's accent colour (the one its pictures use: from the server icon, or one
admins pick). The title carries the style's mark instead of an emoji (♡ for pastel, ✠ for gothic, ◆ for luxury…),
and amounts of money show the server's currency icon. Problems use a darker shade of the same colour, so they still
read as problems without breaking the look.

Which server a card is for comes from `style.HERE`, set before each command and each button press, and by the
background jobs (drops, salaries, seasons) for the server they're working on. Without it a card looks like any
other SYKE card.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass

import discord
import emoji as emoji_lib

from .style import BRAND, DANGER, HERE, WARN, card

BOT = None          # set by the Money cog when it loads
MARKS = {"neon": "▸", "pastel": "♡", "gothic": "✠", "luxury": "◆", "minimal": "", "y2k": "✦", "cozy": "❦"}
_LEADING = re.compile(r"^(?:<a?:\w+:\d+>|\s)+")
_pending: set[int] = set()


@dataclass(frozen=True)
class Here:
    theme: object
    style: str
    accent: tuple[int, int, int] | None


def here() -> Here | None:
    """The server this card is for, with its money theme, style and colour (None outside the economy)."""
    guild = HERE.get()
    money = BOT.get_cog("Money") if BOT is not None else None
    if guild is None or money is None:
        return None
    theme = money.theme(guild.id)
    hit = getattr(money, "_looks", {}).get(guild.id)
    if hit is not None:
        look = hit[1]
        return Here(theme, look.style, tuple(look.accent[:3]))
    from .money_art import auto_style
    accent = theme.accent
    if accent is None and guild.id not in _pending and getattr(guild, "icon", None) is not None:
        _pending.add(guild.id)                       # work the colour out from the icon for next time
        try:
            task = asyncio.get_running_loop().create_task(money.look(guild))
            task.add_done_callback(lambda _t, gid=guild.id: _pending.discard(gid))
        except RuntimeError:
            _pending.discard(guild.id)
    style = theme.style if theme.style != "auto" else (auto_style(accent) if accent else "minimal")
    return Here(theme, style, accent)


def mark(style: str) -> str:
    return MARKS.get(style, "")


def tidy_title(title: str, h: Here) -> str:
    """No emoji or exclamation marks; the style's mark in front."""
    text = (title or "").strip()
    while text:
        stripped = _LEADING.sub("", text)
        icon = getattr(h.theme, "icon", "")
        if icon and stripped.startswith(icon):
            stripped = stripped[len(icon):]
        first = emoji_lib.emoji_list(stripped[:4])
        if first and first[0]["match_start"] == 0:
            stripped = stripped[first[0]["match_end"]:]
        stripped = stripped.lstrip()
        if stripped == text:
            break
        text = stripped
    text = text.rstrip("!").rstrip()
    m = mark(h.style)
    return f"{m} {text}" if m and text else text


def with_icons(body: str, theme) -> str:
    """Bold amounts of the server's money get its icon in front: '🌸 **1,200 Petals**'."""
    icon = getattr(theme, "icon", "")
    names = {getattr(theme, "singular", ""), getattr(theme, "plural", "")} - {""}
    if not body or not icon or not names:
        return body
    words = "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True))
    pattern = re.compile(rf"(?<!{re.escape(icon)} )\*\*([+-]?[\d,]+ (?:{words}))\*\*")
    return pattern.sub(lambda m: f"{icon} **{m.group(1)}**", body)


def tone(colour, accent) -> discord.Colour:
    """The card colour: the server's accent, a darker shade of it for problems, red for anything destructive."""
    value = colour.value if isinstance(colour, discord.Colour) else int(colour or 0)
    if accent is None:
        return colour if isinstance(colour, discord.Colour) else BRAND
    if value == DANGER.value:
        return DANGER
    r, g, b = accent
    if value == WARN.value:
        grey = (r + g + b) / 3
        r, g, b = (int((c * 0.55 + grey * 0.45) * 0.72) for c in (r, g, b))
    return discord.Colour.from_rgb(r, g, b)


def embed(title: str, body: str = "", colour: discord.Colour = BRAND) -> discord.Embed:
    """An economy card in this server's look (or a plain SYKE card outside a server)."""
    h = here()
    if h is None:
        return card(title, body, colour)
    title = tidy_title(title, h)
    body = with_icons(body or "", h.theme)
    return discord.Embed(title=title or None, description=body[:4096] or None, colour=tone(colour, h.accent))


def problem(title: str, body: str) -> discord.Embed:
    return embed(title, body, WARN)
