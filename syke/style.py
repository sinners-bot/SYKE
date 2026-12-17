"""SYKE's look, in one place: the palette, status icons, and the helpers every embed and menu is built with.

Status embeds (success / warning / error) get a matching icon in front of the title when it doesn't already carry
an emoji, so every reply reads the same way at a glance. Menus are built with Discord's newer layout components
(`panel()`): a single card with an accent stripe, headings, separators and the controls inside it.
"""

from __future__ import annotations

import emoji as emoji_lib
import discord

# --- palette ---------------------------------------------------------------------------------------------------
BRAND = discord.Colour.from_str("#8B5CF6")      # SYKE violet
OK = discord.Colour.from_str("#22C55E")
WARN = discord.Colour.from_str("#F59E0B")
DANGER = discord.Colour.from_str("#EF4444")
INFO = discord.Colour.from_str("#3B82F6")
GOLD = discord.Colour.from_str("#F5B301")
PINK = discord.Colour.from_str("#EC4899")
TEAL = discord.Colour.from_str("#14B8A6")
SKY = discord.Colour.from_str("#0EA5E9")

ICONS = {OK.value: "✅", WARN.value: "⚠️", DANGER.value: "❌"}

DOT = "·"
BULLET = "›"


def has_emoji(text: str) -> bool:
    """True when the text already shows an emoji (standard or custom), so no icon is added."""
    if not text:
        return False
    return emoji_lib.emoji_count(text) > 0 or "<:" in text or "<a:" in text


def titled(title: str, colour: discord.Colour | int | None) -> str:
    """The title with its status icon in front (✅ ⚠️ ❌), unless it already has an emoji."""
    value = colour.value if isinstance(colour, discord.Colour) else colour
    icon = ICONS.get(value)
    if not title or icon is None or has_emoji(title):
        return title
    return f"{icon} {title}"


def card(title: str, body: str = "", colour: discord.Colour = BRAND) -> discord.Embed:
    """The standard SYKE embed: status icon, accent colour, body text."""
    return discord.Embed(title=titled(title, colour) or None, description=(body or None) and body[:4096],
                         colour=colour)


def subtext(text: str) -> str:
    """Small grey text (Discord's `-#`), for hints and footers inside menus."""
    return "\n".join(f"-# {line}" if line.strip() else line for line in text.split("\n"))


def keycap(command: str, prefix: str = "") -> str:
    return f"`{prefix}{command}`"


# --- layout menus (Components V2) --------------------------------------------------------------------------------

def text(content: str) -> discord.ui.TextDisplay:
    return discord.ui.TextDisplay(content[:4000])


def line(large: bool = False) -> discord.ui.Separator:
    return discord.ui.Separator(visible=True, spacing=discord.SeparatorSpacing.large if large
                                else discord.SeparatorSpacing.small)


def gap(large: bool = False) -> discord.ui.Separator:
    return discord.ui.Separator(visible=False, spacing=discord.SeparatorSpacing.large if large
                                else discord.SeparatorSpacing.small)


def header(title: str, body: str = "", thumbnail: str | None = None):
    """A heading block; with a thumbnail it becomes a section with the picture on the right."""
    content = f"## {title}" + (f"\n{body}" if body else "")
    if thumbnail:
        return discord.ui.Section(text(content), accessory=discord.ui.Thumbnail(thumbnail))
    return text(content)


def panel(*items, colour: discord.Colour = BRAND) -> discord.ui.Container:
    """One card holding a whole menu."""
    return discord.ui.Container(*[i for i in items if i is not None], accent_colour=colour)
