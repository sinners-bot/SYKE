"""Colour roles like Color-Chan: a palette of name colours that members pick from a dropdown.

The colour channel shows the palette as a picture (numbered swatches with their names) and a dropdown with a real
colour swatch beside every colour, plus 🎲 Random and ✖️ Remove. Picking one swaps any other palette colour off.

    color                       show the palette and pick from it right there (aliases: colour, colors, colours)
    color <name or number>      take that colour            color random · color remove
    color setup [#channel]      (Manage Roles) make the default colours and post the panel
    color add <#hex> <name>     add a colour                color delete <name or number>   take one out
    color refresh               redraw the panel after renaming or recolouring the roles in server settings

The palette is the list of role IDs in the server's "colors" config, so names and colours always come from the
roles themselves. The dropdown swatches are SYKE application emojis (one per colour, made once, shared by every
server); without them the dropdown falls back to the nearest coloured circle.
"""

from __future__ import annotations

import asyncio
import colorsys
import contextlib
import io
import logging
import random
import re
from functools import lru_cache
from pathlib import Path

import discord
from discord.ext import commands
from PIL import Image, ImageDraw, ImageFont

from .moderation import OK, WARN, embed, moderator, problem
from .style import BRAND, DOT, controls, line, panel, subtext, text

log = logging.getLogger("syke.colors")

CONFIG = "colors"
MAX_COLOURS = 50                 # two dropdowns of 25
PER_SELECT = 25
FILE = "colours.png"
DEFAULTS = [  # name, hex: bright enough to read on Discord's dark theme, with a few for light mode
    ("Red", "#F04747"), ("Coral", "#FF7F6E"), ("Orange", "#FF9A3C"), ("Amber", "#FFC23C"),
    ("Yellow", "#FFE45C"), ("Lime", "#B5E853"), ("Green", "#43D17A"), ("Emerald", "#1FAE6B"),
    ("Mint", "#7DF0C8"), ("Teal", "#2EC4B6"), ("Cyan", "#4DD9F0"), ("Sky", "#6EC1FF"),
    ("Blue", "#4A7DFF"), ("Indigo", "#6C63FF"), ("Lavender", "#B9A6FF"), ("Purple", "#9B59F6"),
    ("Magenta", "#E052D8"), ("Pink", "#FF7EB6"), ("Rose", "#FF5C8A"), ("Peach", "#FFB59E"),
    ("Brown", "#B07A4F"), ("Silver", "#C7CDD6"), ("White", "#FFFFFF"), ("Black", "#111214"),
]
CIRCLES = [("🔴", (221, 46, 68)), ("🟠", (244, 144, 12)), ("🟡", (253, 203, 88)), ("🟢", (120, 177, 89)),
           ("🔵", (85, 172, 238)), ("🟣", (170, 142, 214)), ("🟤", (193, 105, 79)), ("⚫", (49, 55, 61)),
           ("⚪", (230, 231, 232))]
HEX = re.compile(r"^#?([0-9a-fA-F]{6})$")
FONT_DIR = Path(__file__).parent / "assets" / "fonts"


def rgb(value: int) -> tuple[int, int, int]:
    return (value >> 16) & 255, (value >> 8) & 255, value & 255


def hex_of(value: int) -> str:
    return f"#{value:06X}"


def parse_hex(raw: str) -> int | None:
    match = HEX.match((raw or "").strip())
    return int(match[1], 16) if match else None


def nearest_circle(value: int) -> str:
    r, g, b = rgb(value)
    return min(CIRCLES, key=lambda c: (c[1][0] - r) ** 2 + (c[1][1] - g) ** 2 + (c[1][2] - b) ** 2)[0]


def luminance(value: int) -> float:
    r, g, b = (c / 255 for c in rgb(value))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


# --- the palette ---------------------------------------------------------------------------------------------------

def config(storage, guild_id: int) -> dict:
    return storage.get_config(guild_id, CONFIG)


def palette(storage, guild) -> list:
    """The palette's roles in order, skipping any that were deleted."""
    roles = (guild.get_role(int(r)) for r in config(storage, guild.id).get("roles") or [])
    return [r for r in roles if r is not None]


def find(roles: list, query: str):
    """A palette role by number (1-based), exact name, or the start of a name."""
    query = (query or "").strip().lstrip("#").lower()
    if not query:
        return None
    if query.isdigit():
        n = int(query)
        return roles[n - 1] if 1 <= n <= len(roles) else None
    exact = [r for r in roles if r.name.lower() == query]
    return (exact or [r for r in roles if r.name.lower().startswith(query)] or [None])[0]


# --- pictures ------------------------------------------------------------------------------------------------------

@lru_cache(maxsize=16)
def _font(name: str, size: int):
    try:
        return ImageFont.truetype(str(FONT_DIR / name), size)
    except OSError:
        return ImageFont.load_default(size)


@lru_cache(maxsize=32)
def render(entries: tuple[tuple[str, int], ...], title: str = "Colour list") -> bytes:
    """The colour list: numbered tiles, each with a swatch, the name in its colour and the hex code. Two columns
    (three past 30 colours) with big type, so it still reads on a phone."""
    s = 2                                                   # drawn at 2x, scaled down for smooth edges
    cols = 3 if len(entries) > 30 else 2
    rows = max(1, -(-len(entries) // cols))
    tile_w, tile_h, gap, pad, head = 340, 74, 12, 24, 78
    width = pad * 2 + cols * tile_w + (cols - 1) * gap
    height = head + pad + rows * tile_h + (rows - 1) * gap
    img = Image.new("RGB", (width * s, height * s), (30, 31, 34))
    draw = ImageDraw.Draw(img)
    for y in range(height * s):                              # a faint violet glow at the top
        t = max(0.0, 1 - y / (height * s * 0.55))
        draw.line([(0, y), (width * s, y)], fill=(30 + int(14 * t), 31 + int(6 * t), 34 + int(30 * t)))
    draw.text((pad * s, 20 * s), title, font=_font("Poppins-Bold.ttf", 28 * s), fill=(242, 243, 245))
    count = f"{len(entries)} colours"
    cw = draw.textlength(count, font=_font("Poppins-Medium.ttf", 18 * s))
    draw.text((width * s - pad * s - cw, 29 * s), count, font=_font("Poppins-Medium.ttf", 18 * s),
              fill=(148, 155, 164))
    name_font, small = _font("Poppins-Bold.ttf", 24 * s), _font("Poppins-Medium.ttf", 16 * s)
    for i, (name, value) in enumerate(entries):
        col, row = i % cols, i // cols
        x = (pad + col * (tile_w + gap)) * s
        y = (head + row * (tile_h + gap)) * s
        draw.rounded_rectangle([x, y, x + tile_w * s, y + tile_h * s], radius=12 * s, fill=(43, 45, 49))
        colour = rgb(value)
        cx, cy, radius = x + 40 * s, y + tile_h * s // 2, 24 * s
        ring = (112, 116, 124) if luminance(value) < 0.25 else (24, 25, 28)   # dark colours get a light rim
        draw.ellipse([cx - radius - 2 * s, cy - radius - 2 * s, cx + radius + 2 * s, cy + radius + 2 * s], fill=ring)
        draw.ellipse([cx - radius, cy - radius, cx + radius, cy + radius], fill=colour)
        shine = tuple(min(255, int(c + (255 - c) * 0.35)) for c in colour)
        draw.ellipse([cx - radius * 0.55, cy - radius * 0.7, cx - radius * 0.05, cy - radius * 0.25], fill=shine)
        label = colour if luminance(value) >= 0.18 else (219, 222, 225)
        left = x + 78 * s
        draw.text((left, y + 13 * s), f"{i + 1}", font=small, fill=(148, 155, 164))
        number_w = draw.textlength(f"{i + 1}", font=small)
        draw.text((left + number_w + 9 * s, y + 5 * s), name[:16], font=name_font, fill=label)
        draw.text((left, y + 42 * s), hex_of(value), font=small, fill=(128, 132, 142))
    img = img.resize((width, height), Image.LANCZOS)
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


def swatch(value: int) -> bytes:
    """A round swatch for the dropdown emoji, with a soft ring so dark colours show on a dark menu."""
    size = 256
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    ring = (255, 255, 255, 90) if luminance(value) < 0.25 else (0, 0, 0, 70)
    draw.ellipse([4, 4, size - 4, size - 4], fill=ring)
    draw.ellipse([16, 16, size - 16, size - 16], fill=rgb(value) + (255,))
    h, light, sat = colorsys.rgb_to_hls(*(c / 255 for c in rgb(value)))
    shine = tuple(int(c * 255) for c in colorsys.hls_to_rgb(h, min(1, light + 0.18), sat)) + (150,)
    draw.ellipse([64, 46, 128, 98], fill=shine)
    img = img.resize((128, 128), Image.LANCZOS)
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


class Swatches:
    """Application emojis for the dropdown, one per colour (`sw_f04747`), shared by every server."""

    def __init__(self) -> None:
        self.known: dict[str, str] | None = None
        self.lock = asyncio.Lock()

    async def get(self, bot, values: list[int]) -> dict[int, str]:
        out = {v: nearest_circle(v) for v in values}
        if not hasattr(bot, "fetch_application_emojis"):
            return out
        async with self.lock:
            try:
                if self.known is None:
                    self.known = {e.name: str(e) for e in await bot.fetch_application_emojis()}
                for value in values:
                    name = f"sw_{value:06x}"
                    if name not in self.known:
                        made = await bot.create_application_emoji(name=name, image=await asyncio.to_thread(swatch, value))
                        self.known[name] = str(made)
                    out[value] = self.known[name]
            except (discord.HTTPException, AttributeError, TypeError):
                log.warning("Couldn't make colour swatch emojis; using circles", exc_info=True)
        return out


SWATCHES = Swatches()


# --- the panel -----------------------------------------------------------------------------------------------------

class PickColour(discord.ui.DynamicItem[discord.ui.Select], template=r"syke:color:pick:(?P<part>\d)"):
    def __init__(self, part: int, options: list[discord.SelectOption] | None = None, placeholder: str = "") -> None:
        super().__init__(discord.ui.Select(custom_id=f"syke:color:pick:{part}", min_values=1, max_values=1,
                                           placeholder=placeholder or "🎨 Pick a colour…",
                                           options=options or [discord.SelectOption(label="Colour", value="0")]))
        self.part = part

    @classmethod
    async def from_custom_id(cls, interaction, item, match: re.Match):
        return cls(int(match["part"]), list(item.options) or None)

    async def callback(self, interaction: discord.Interaction) -> None:
        value = self.item.values[0] if self.item.values else ""
        await answer(interaction, int(value) if value.isdigit() else None, "pick")


class ColourButton(discord.ui.DynamicItem[discord.ui.Button], template=r"syke:color:(?P<what>random|remove)"):
    def __init__(self, what: str) -> None:
        label, emoji, style = {"random": ("Random", "🎲", discord.ButtonStyle.secondary),
                               "remove": ("Remove my colour", "✖️", discord.ButtonStyle.secondary)}[what]
        super().__init__(discord.ui.Button(label=label, emoji=emoji, style=style, custom_id=f"syke:color:{what}"))
        self.what = what

    @classmethod
    async def from_custom_id(cls, interaction, item, match: re.Match):
        return cls(match["what"])

    async def callback(self, interaction: discord.Interaction) -> None:
        await answer(interaction, None, self.what)


def options_for(roles: list, emojis: dict[int, str]) -> list[list[discord.SelectOption]]:
    parts = []
    for start in range(0, min(len(roles), MAX_COLOURS), PER_SELECT):
        chunk = roles[start:start + PER_SELECT]
        parts.append([discord.SelectOption(label=f"{start + n + 1}. {r.name}"[:100], value=str(r.id),
                                           description=hex_of(r.colour.value),
                                           emoji=discord.PartialEmoji.from_str(emojis.get(r.colour.value)
                                                                               or nearest_circle(r.colour.value)))
                      for n, r in enumerate(chunk)])
    return parts


def panel_view(roles: list, emojis: dict[int, str], prefix: str = "!", *, title: str = "🎨 Pick your colour",
               closing: bool = True) -> discord.ui.LayoutView:
    """The colour channel's message: the picture, the dropdown(s), Random and Remove."""
    view = discord.ui.LayoutView(timeout=None)
    items = [text(f"## {title}\nYour name shows in the colour you pick. Pick another to switch, any time."),
             discord.ui.MediaGallery(discord.MediaGalleryItem(f"attachment://{FILE}"))]
    parts = options_for(roles, emojis)
    for n, options in enumerate(parts):
        first, last = n * PER_SELECT + 1, n * PER_SELECT + len(options)
        hint = "🎨 Pick a colour…" if len(parts) == 1 else f"🎨 Colours {first}–{last}…"
        items.append(controls(PickColour(n, options, hint)))
    items.append(controls(ColourButton("random"), ColourButton("remove")))
    if closing:
        items.append(text(subtext(f"Or type `{prefix}color red`, `{prefix}color 7` or `{prefix}color random`")))
    view.add_item(panel(*items, colour=BRAND))
    return view


async def build_panel(bot, guild, prefix: str = "!") -> tuple[discord.ui.LayoutView, discord.File] | None:
    roles = palette(bot.storage, guild)
    if not roles:
        return None
    emojis = await SWATCHES.get(bot, [r.colour.value for r in roles])
    image = await asyncio.to_thread(render, tuple((r.name, r.colour.value) for r in roles))
    return panel_view(roles, emojis, prefix), discord.File(io.BytesIO(image), filename=FILE)


async def post_panel(bot, guild, channel, prefix: str = "!") -> discord.Message | None:
    """Post (or replace) the server's colour panel in `channel`."""
    built = await build_panel(bot, guild, prefix)
    if built is None:
        return None
    view, file = built
    old = config(bot.storage, guild.id)
    if old.get("message"):
        old_channel = guild.get_channel(old.get("channel") or 0)
        if old_channel is not None:
            with contextlib.suppress(discord.HTTPException):
                await old_channel.get_partial_message(old["message"]).delete()
    sent = await channel.send(view=view, file=file)
    bot.storage.update_config(guild.id, CONFIG, channel=channel.id, message=sent.id)
    return sent


async def refresh_panel(bot, guild, prefix: str = "!") -> bool:
    """Redraw the posted panel in place (new picture and dropdown). False if there's nothing to redraw."""
    cfg = config(bot.storage, guild.id)
    channel = guild.get_channel(cfg.get("channel") or 0)
    if channel is None or not cfg.get("message"):
        return False
    built = await build_panel(bot, guild, prefix)
    if built is None:
        return False
    view, file = built
    try:
        await channel.get_partial_message(cfg["message"]).edit(view=view, attachments=[file])
    except discord.NotFound:
        return bool(await post_panel(bot, guild, channel, prefix))
    return True


# --- making the roles ----------------------------------------------------------------------------------------------

async def make_defaults(bot, guild) -> tuple[list, int]:
    """Make (or reuse, by name) the default colours, put them in the palette and lift them just under SYKE's
    role so they show over other coloured roles. Returns (palette roles, how many roles were new)."""
    from .rolemenus import live_positions, role_issue
    made, roles = 0, []
    existing = {r.name.lower(): r for r in guild.roles}
    for name, value in DEFAULTS:
        role = existing.get(name.lower())
        if role is None:
            role = await guild.create_role(name=name, colour=discord.Colour(parse_hex(value)),
                                           permissions=discord.Permissions.none(), reason="SYKE colour roles")
            made += 1
        roles.append(role)
    positions = await live_positions(guild)
    usable = [r for r in roles if not role_issue(r, guild, positions=positions)]
    cfg = config(bot.storage, guild.id)
    keep = [int(r) for r in cfg.get("roles") or [] if guild.get_role(int(r)) is not None]
    order = keep + [r.id for r in usable if r.id not in keep]
    bot.storage.update_config(guild.id, CONFIG, roles=order[:MAX_COLOURS])
    await lift(guild, usable, positions)
    return palette(bot.storage, guild), made


async def lift(guild, roles: list, positions: dict | None = None) -> None:
    """Move colour roles right under SYKE's top role, so they beat other coloured roles."""
    top = guild.me.top_role
    target = (positions or {}).get(top.id, top.position) - 1
    if target < 1 or not roles:
        return
    with contextlib.suppress(discord.HTTPException):
        await guild.edit_role_positions({r: target for r in roles}, reason="Colour roles show above others")


# --- picking -------------------------------------------------------------------------------------------------------

async def apply(storage, guild, member, role_id: int | None, how: str) -> tuple[str, int | None]:
    """Give a palette colour (swapping any other off), a random one, or none. Returns (what to say, colour)."""
    from .rolemenus import role_issue
    roles = palette(storage, guild)
    if not roles:
        return "This server has no colours yet. An admin can run `color setup`.", None
    ids = {r.id for r in roles}
    wearing = [r for r in getattr(member, "roles", []) if r.id in ids]
    if how == "remove":
        if not wearing:
            return "You don't have a colour on.", None
        try:
            await member.remove_roles(*wearing, reason="Colour removed")
        except discord.HTTPException:
            return "Discord refused. SYKE needs **Manage Roles** and to sit above the colour roles.", None
        return "Colour removed. Your name is back to normal.", None
    if how == "random":
        choices = [r for r in roles if r not in wearing] or roles
        role = random.choice(choices)
    else:
        role = next((r for r in roles if r.id == role_id), None)
        if role is None:
            return "That colour isn't in the list any more.", None
    if role in wearing and len(wearing) == 1:
        return f"You're already **{role.name}**.", role.colour.value
    issue = role_issue(role, guild)
    if issue:
        return f"SYKE can't hand out **{role.name}**: {issue}", None
    try:
        drop = [r for r in wearing if r.id != role.id]
        if drop:
            await member.remove_roles(*drop, reason="Colour swapped")
        await member.add_roles(role, reason="Colour picked")
    except discord.HTTPException:
        return "Discord refused. SYKE needs **Manage Roles** and to sit above the colour roles.", None
    said = f"🎨 You're **{role.name}** now" + (" (random pick)" if how == "random" else "") + "."
    others = [r for r in getattr(member, "roles", []) if r.id not in ids and getattr(r.colour, "value", 0)
              and r.position > role.position]
    if others:
        top = max(others, key=lambda r: r.position)
        said += (f"\n-# Your **{top.name}** role is higher and its colour shows instead. "
                 "An admin can drag SYKE's role (and the colours) above it.")
    return said, role.colour.value


def answer_card(said: str, value: int | None) -> discord.ui.LayoutView:
    view = discord.ui.LayoutView(timeout=None)
    colour = discord.Colour(value) if value else (discord.Colour(0x22C55E) if said.startswith("Colour removed")
                                                  else BRAND)
    view.add_item(panel(text(said), colour=colour))
    return view


async def answer(interaction: discord.Interaction, role_id: int | None, how: str) -> None:
    if interaction.guild is None:
        return
    await interaction.response.defer(ephemeral=True, thinking=True)
    said, value = await apply(interaction.client.storage, interaction.guild, interaction.user, role_id, how)
    await interaction.followup.send(view=answer_card(said, value), ephemeral=True)


# --- commands ------------------------------------------------------------------------------------------------------

class Colours(commands.Cog, name="Colours"):
    """Pick a name colour from the server's palette."""

    def __init__(self, bot) -> None:
        self.bot = bot

    async def cog_load(self) -> None:
        self.bot.add_dynamic_items(PickColour, ColourButton)

    async def cog_unload(self) -> None:
        self.bot.remove_dynamic_items(PickColour, ColourButton)

    def p(self, ctx) -> str:
        return self.bot.prefix_for(ctx.guild.id) if hasattr(self.bot, "prefix_for") else "!"

    @commands.group(name="color", aliases=["colour", "colors", "colours"], invoke_without_command=True,
                    case_insensitive=True, help="Pick a name colour from the server's list")
    @commands.guild_only()
    async def color(self, ctx: commands.Context, *, choice: str = "") -> None:
        roles = palette(self.bot.storage, ctx.guild)
        if not roles:
            await ctx.reply(embed=problem("No colours yet", f"An admin can run `{self.p(ctx)}color setup` to make "
                                                            "a colour list and a channel menu."))
            return
        if not choice:
            built = await build_panel(self.bot, ctx.guild, self.p(ctx))
            view, file = built
            await ctx.reply(view=view, file=file, allowed_mentions=discord.AllowedMentions.none())
            return
        role = find(roles, choice)
        if role is None:
            await ctx.reply(embed=problem("No such colour", f"Pick a name or number from `{self.p(ctx)}color`."))
            return
        said, value = await apply(self.bot.storage, ctx.guild, ctx.author, role.id, "pick")
        await ctx.reply(view=answer_card(said, value), allowed_mentions=discord.AllowedMentions.none())

    @color.command(name="random", aliases=["rand", "surprise"], help="Get a random colour from the list")
    async def color_random(self, ctx: commands.Context) -> None:
        said, value = await apply(self.bot.storage, ctx.guild, ctx.author, None, "random")
        await ctx.reply(view=answer_card(said, value), allowed_mentions=discord.AllowedMentions.none())

    @color.command(name="remove", aliases=["off", "clear", "none", "reset"], help="Take your colour off")
    async def color_remove(self, ctx: commands.Context) -> None:
        said, value = await apply(self.bot.storage, ctx.guild, ctx.author, None, "remove")
        await ctx.reply(view=answer_card(said, value), allowed_mentions=discord.AllowedMentions.none())

    @color.command(name="list", aliases=["palette", "all"], help="Show the colour list")
    async def color_list(self, ctx: commands.Context) -> None:
        await self.color(ctx, choice="")

    @color.command(name="setup", help="Make the default colours and post the colour menu")
    @moderator("manage_roles")
    async def color_setup(self, ctx: commands.Context, channel: discord.TextChannel | None = None) -> None:
        channel = channel or ctx.channel
        if not ctx.guild.me.guild_permissions.manage_roles:
            await ctx.reply(embed=problem("SYKE needs Manage Roles", "Give SYKE's role **Manage Roles** first."))
            return
        async with ctx.typing():
            try:
                roles, made = await make_defaults(self.bot, ctx.guild)
            except discord.HTTPException:
                await ctx.reply(embed=problem("Couldn't make the roles", "Discord refused. Check SYKE has "
                                                                         "**Manage Roles**."))
                return
            if not roles:
                await ctx.reply(embed=problem("Colours are above SYKE", "Drag SYKE's role above the colour roles, "
                                                                        "then run this again."))
                return
            sent = await post_panel(self.bot, ctx.guild, channel, self.p(ctx))
        if sent is None:
            await ctx.reply(embed=problem("Couldn't post it", f"Check SYKE can post in {channel.mention}."))
            return
        await ctx.reply(embed=embed("🎨 Colours ready", f"**{len(roles)}** colours ({made} new roles), menu in "
                                    f"{channel.mention}.\nAdd your own with `{self.p(ctx)}color add #ff8800 Tangerine`"
                                    f", take one out with `{self.p(ctx)}color delete <name>`.", OK))

    @color.command(name="add", aliases=["new", "create"], help="Add a colour: color add #ff8800 Tangerine")
    @moderator("manage_roles")
    async def color_add(self, ctx: commands.Context, hex_code: str, *, name: str = "") -> None:
        value = parse_hex(hex_code)
        if value is None:
            await ctx.reply(embed=problem("That's not a hex colour", f"Like `{self.p(ctx)}color add #ff8800 "
                                                                     "Tangerine`."))
            return
        ids = [int(r) for r in config(self.bot.storage, ctx.guild.id).get("roles") or []]
        if len(ids) >= MAX_COLOURS:
            await ctx.reply(embed=problem("The list is full", f"{MAX_COLOURS} colours at most. Delete one first."))
            return
        name = (name.strip() or hex_of(value))[:90]
        role = discord.utils.get(ctx.guild.roles, name=name)
        try:
            if role is None:
                role = await ctx.guild.create_role(name=name, colour=discord.Colour(value or 1),
                                                   permissions=discord.Permissions.none(), reason=f"Colour by {ctx.author}")
            else:
                await role.edit(colour=discord.Colour(value or 1), reason=f"Colour by {ctx.author}")
        except discord.HTTPException:
            await ctx.reply(embed=problem("Couldn't make the role", "Check SYKE has **Manage Roles**."))
            return
        if role.id not in ids:
            ids.append(role.id)
        self.bot.storage.update_config(ctx.guild.id, CONFIG, roles=ids)
        from .rolemenus import live_positions
        await lift(ctx.guild, [role], await live_positions(ctx.guild))
        redrawn = await refresh_panel(self.bot, ctx.guild, self.p(ctx))
        await ctx.reply(embed=embed("🎨 Colour added", f"**{role.name}** ({hex_of(value)}) is number **{len(ids)}**."
                                    + ("" if redrawn else f"\nPost the menu with `{self.p(ctx)}color setup #channel`."),
                                    discord.Colour(value or 1)))

    @color.command(name="delete", aliases=["del", "rm"], help="Take a colour out of the list (deletes its role)")
    @moderator("manage_roles")
    async def color_delete(self, ctx: commands.Context, *, choice: str) -> None:
        roles = palette(self.bot.storage, ctx.guild)
        role = find(roles, choice)
        if role is None:
            await ctx.reply(embed=problem("No such colour", f"Use a name or number from `{self.p(ctx)}color`."))
            return
        ids = [r.id for r in roles if r.id != role.id]
        self.bot.storage.update_config(ctx.guild.id, CONFIG, roles=ids)
        name = role.name
        with contextlib.suppress(discord.HTTPException):
            await role.delete(reason=f"Colour deleted by {ctx.author}")
        await refresh_panel(self.bot, ctx.guild, self.p(ctx))
        await ctx.reply(embed=embed("🗑️ Colour deleted", f"**{name}** is gone; {len(ids)} colours left.", WARN))

    @color.command(name="refresh", aliases=["update", "redraw"], help="Redraw the colour menu")
    @moderator("manage_roles")
    async def color_refresh(self, ctx: commands.Context) -> None:
        done = await refresh_panel(self.bot, ctx.guild, self.p(ctx))
        await ctx.reply(embed=embed("🎨 Menu redrawn", "It shows the roles' current names and colours.", OK)
                        if done else problem("No menu posted", f"Post one with `{self.p(ctx)}color setup #channel`."))
