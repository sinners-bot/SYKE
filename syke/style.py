"""SYKE's look, in one place: the palette, status icons, and the helpers every embed and menu is built with.

Status embeds (success / warning / error) get a matching icon in front of the title when it doesn't already carry
an emoji, so every reply reads the same way at a glance. Menus are built with Discord's newer layout components
(`panel()`): a single card with an accent stripe, headings, separators and the controls inside it.
"""

from __future__ import annotations

import contextvars

import emoji as emoji_lib
import discord

# --- palette ---------------------------------------------------------------------------------------------------
BRAND = discord.Colour.from_str("#FFC738")      # SYKE gold: the glow of his eyes (his avatar)
OK = discord.Colour.from_str("#22C55E")
WARN = discord.Colour.from_str("#F2780C")      # orange, so it never reads as the brand gold
DANGER = discord.Colour.from_str("#EF4444")
INFO = discord.Colour.from_str("#3B82F6")
GOLD = discord.Colour.from_str("#F5B301")
PINK = discord.Colour.from_str("#EC4899")
TEAL = discord.Colour.from_str("#14B8A6")
SKY = discord.Colour.from_str("#0EA5E9")

# The server the card being built is for (set before each command and each button press), so cards can take on
# that server's look. See money_style.
HERE: contextvars.ContextVar = contextvars.ContextVar("syke_here_guild", default=None)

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


def _media_url(asset) -> str | None:
    url = getattr(asset, "url", None)
    return str(url) if url else None


def embed_layout(e: discord.Embed, *, rows=(), status: str = "", thumbnail: str | None = None,
                 colour: discord.Colour | None = None, image_first: bool = False,
                 ping: str = "") -> discord.ui.Container:
    """Turn an embed's content into a layout card, with the menu's controls inside it.

    Title becomes a heading (linked when the embed has a URL), the author line sits above it in small text,
    fields become labelled blocks, the footer becomes small text, and `rows` (action rows) go at the bottom.
    With `image_first` the embed's picture comes straight after the heading (for art-led cards).
    """
    head = [f"-# {ping}"] if ping else []          # mentions in a card ping, like message text
    author = getattr(e.author, "name", None)
    if author:
        head.append(f"-# {author}")
    if e.title:
        head.append(f"## [{e.title}]({e.url})" if e.url else f"## {e.title}")
    if status:
        head.append(f"> {status}")
    image = _media_url(e.image)
    body_after_image = bool(image_first and image and e.description)
    if e.description and not body_after_image:
        head.append(e.description)
    thumb = thumbnail or _media_url(e.thumbnail)
    items: list = []
    head_text = "\n".join(head)[:3000] or "\u200b"
    if thumb:
        items.append(discord.ui.Section(text(head_text), accessory=discord.ui.Thumbnail(thumb)))
    else:
        items.append(text(head_text))
    if image_first and image:
        items.append(discord.ui.MediaGallery(discord.MediaGalleryItem(image)))
        if body_after_image:
            items.append(text(e.description[:3000]))
        image = None
    if e.fields:
        blocks = []
        for f in e.fields:
            name, value = (f.name or "").strip(), (f.value or "").strip()
            if name in ("\u200b", "") and value in ("\u200b", ""):
                continue
            if not name or name == "\u200b":
                blocks.append(value)
            elif "\n" not in value and len(name) + len(value) <= 70:
                blocks.append(f"**{name}** {DOT} {value}")            # short values sit on one line
            else:
                blocks.append(f"**{name}**\n{value}")
        if blocks:
            joined, prev_long = "", False
            for block in blocks:                                       # one-liners stack; longer blocks get air
                is_long = "\n" in block
                joined += ("" if not joined else ("\n\n" if is_long or prev_long else "\n")) + block
                prev_long = is_long
            items += [line(), text(joined[:3000])]
    if image:
        items.append(discord.ui.MediaGallery(discord.MediaGalleryItem(image)))
    footer = getattr(e.footer, "text", None)
    rows = [r for r in rows if r is not None]
    if footer:
        items += [line(), text(subtext(footer))]
    elif rows:
        items.append(line())
    items += rows
    accent = colour or e.colour or BRAND
    return panel(*items, colour=accent)


def controls(*items) -> discord.ui.ActionRow:
    return discord.ui.ActionRow(*[i for i in items if i is not None])



class CardView(discord.ui.LayoutView):
    """A menu built from an embed: `show(embed, *buttons)` lays it out as a card with the buttons inside.
    `.card` keeps the embed, so code and tests can still read what the card says."""

    card: discord.Embed | None = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        HERE.set(interaction.guild)
        return True

    def show(self, e: discord.Embed, *buttons, image_first: bool = False, ping: str = "") -> "CardView":
        self.card = e
        self.clear_items()
        rows = [controls(*buttons)] if buttons else []
        self.add_item(embed_layout(e, rows=rows, image_first=image_first, ping=ping))
        return self


def result_card(e: discord.Embed, *, image_first: bool = False) -> discord.ui.LayoutView:
    """A finished result as a card with no controls (what a menu turns into when it's done)."""
    view = discord.ui.LayoutView(timeout=None)
    view.card = e
    view.add_item(embed_layout(e, image_first=image_first))
    return view


def button(label: str | None, style: discord.ButtonStyle, callback, emoji=None, disabled: bool = False):
    b = discord.ui.Button(label=label, style=style, emoji=emoji, disabled=disabled)
    b.callback = callback
    return b
