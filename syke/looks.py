"""How SYKE's panels look.

Every panel (the welcome card, the Verify panel, the ticket panel, the colour menu, the confessions panel and each
role menu) reads the same few settings: a title, the text, a colour, a big picture, a small picture in the corner
and a footer. The dashboard's embed studio edits them the same way for all of them.

An empty title, text or footer means SYKE's own words. `nofooter` hides the footer. The corner picture is a link,
or "icon" (the server's icon), "avatar" (the member's avatar, welcome cards only) or "none".
"""

from __future__ import annotations

import re

import discord

from .style import line as _line
from .style import subtext, text

KEYS = ("title", "text", "colour", "image", "thumbnail", "footer", "nofooter")
URL = re.compile(r"https?://[^\s<>\"']{4,1020}", re.I)
HEX = re.compile(r"#?([0-9a-fA-F]{6})")


def colour_of(value, default: int) -> int:
    """A colour from the settings (an int, or "#rrggbb"), or the default."""
    if isinstance(value, bool) or value is None:
        return default
    if isinstance(value, int):
        return value if 0 <= value <= 0xFFFFFF else default
    match = HEX.fullmatch(str(value).strip())
    return int(match.group(1), 16) if match else default


def picture(value) -> str | None:
    """A picture link, or None if it isn't one Discord can show."""
    value = str(value or "").strip()
    return value if URL.fullmatch(value) else None


def corner(value, *, guild=None, member=None, default: str = "none") -> str | None:
    """The small picture's link: a link, the server icon, the member's avatar, or nothing."""
    if value is None or value == "":
        value = default
    if value is True:                       # old welcome setting: "show their avatar"
        value = "avatar"
    if value is False or value == "none":
        return None
    if value == "avatar":
        return getattr(getattr(member, "display_avatar", None), "url", None)
    if value == "icon":
        return getattr(getattr(guild, "icon", None), "url", None)
    return picture(value)


def titled(title: str, emoji: str) -> str:
    """Put the panel's emoji in front of a title that starts with a letter, so a title with its own emoji keeps it."""
    title = (title or "").strip()
    return f"{emoji} {title}" if title[:1].isalnum() else title


def footer_of(look: dict, default: str) -> str | None:
    if look.get("nofooter"):
        return None
    return (look.get("footer") or "").strip() or default or None


def dress(embed: discord.Embed, look: dict, *, guild=None, member=None, thumb: str = "none",
          footer: str = "") -> discord.Embed:
    """Add the look's pictures and footer to an embed that already has its title, text and colour."""
    image = picture(look.get("image"))
    if image:
        embed.set_image(url=image)
    small = corner(look.get("thumbnail"), guild=guild, member=member, default=thumb)
    if small:
        embed.set_thumbnail(url=small)
    bottom = footer_of(look, footer)
    if bottom:
        embed.set_footer(text=bottom[:2048])
    return embed


def card(look: dict, *, title: str, body: str, controls: list, guild=None, thumb: str = "none", footer: str = "",
         extra: list | None = None, image: bool = True) -> list:
    """The inside of a card panel: the heading and text (with the corner picture beside them), the big picture,
    anything extra, a line, the panel's buttons, and the footer."""
    words = f"## {title}\n{body}" if title else body
    small = corner(look.get("thumbnail"), guild=guild, default=thumb)
    items: list = []
    if small:
        items.append(discord.ui.Section(text(words[:3900]), accessory=discord.ui.Thumbnail(small)))
    else:
        items.append(text(words[:3900]))
    big = picture(look.get("image")) if image else None
    if big:
        items.append(discord.ui.MediaGallery(discord.MediaGalleryItem(big)))
    items.extend(extra or [])
    if controls:
        items.append(_line())
        items.extend(controls)
    bottom = footer_of(look, footer)
    if bottom:
        items.append(text(subtext(bottom[:1000])))
    return items
