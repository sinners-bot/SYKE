"""Cosmetics: what people buy to show off on their profile pictures.

* **Backgrounds** replace the picture behind someone's wallet, profile banner and rank. SYKE ships his own
  (generated artwork in a mix of styles), admins upload their own to sell, and members can buy the right to use
  their own picture (staff approve it first, like personal emojis).
* **Avatar frames** go around their avatar everywhere SYKE draws it: the wallet, the banner, leaderboards, podiums.
  SYKE's own, plus see-through pictures admins upload (their middle is measured and lined up with the avatar).
* **Titles** sit under their name: ones admins sell, or a custom one.
* **Card colour** swaps the accent of their own pictures.

Anyone wearing something gets a banner on `!profile` and `!rank` too.

    backgrounds / frames / titles     what's for sale, as a gallery
    wardrobe                          what you own and wear        try <name>    see it on you before buying
    equip <name|#hex>                 wear something you own        unequip <background|frame|title|colour|all>
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import logging
import re
import time
from collections import OrderedDict

import discord
from discord.ext import commands

from .moderation import OK
from .money_style import embed, problem

log = logging.getLogger("syke.money.cosmetics")

SLOTS = ("background", "frame", "title", "accent")
KIND_NAMES = {"background": "Background", "frame": "Avatar frame", "title": "Title", "accent": "Card colour"}
SLOT_WORDS = {"background": "background", "bg": "background", "backgrounds": "background", "frame": "frame",
              "frames": "frame", "title": "title", "titles": "title", "colour": "accent", "color": "accent",
              "accent": "accent", "cardcolour": "accent", "all": "all", "everything": "all"}
BG_W, BG_H = 1000, 420
FRAME_SIZE = 512
MAX_UPLOAD = 8 * 1024 * 1024
TITLE_MAX = 24


class BadImage(ValueError):
    pass


def process_image(kind: str, data: bytes) -> tuple[bytes, bytes]:
    """An upload made ready to store: (picture, thumbnail). Raises BadImage with a reason people can act on."""
    from PIL import Image, ImageOps, UnidentifiedImageError
    from . import money_art as art
    if not data:
        raise BadImage("There's no picture.")
    if len(data) > MAX_UPLOAD:
        raise BadImage("That picture is over 8 MB.")
    try:
        img = Image.open(io.BytesIO(data))
        img.seek(0)
        img = ImageOps.exif_transpose(img.convert("RGBA"))
    except (UnidentifiedImageError, OSError, ValueError):
        raise BadImage("That isn't a picture SYKE can open (PNG, JPG, GIF or WebP).") from None
    if img.width < 64 or img.height < 64:
        raise BadImage("That picture is too small.")
    if kind == "background":
        if img.width < 400:
            raise BadImage("Backgrounds need to be at least 400 pixels wide.")
        out = art.cover(img, BG_W, BG_H).convert("RGB")
        buf = io.BytesIO()
        out.save(buf, "JPEG", quality=88, optimize=True)
        thumb = io.BytesIO()
        out.resize((300, 126), Image.LANCZOS).save(thumb, "JPEG", quality=72)
        return buf.getvalue(), thumb.getvalue()
    if kind == "frame":
        from PIL import ImageStat
        alpha = img.split()[3]
        w, h = img.size
        middle = alpha.crop((int(w * 0.35), int(h * 0.35), int(w * 0.65), int(h * 0.65)))
        if alpha.getextrema()[0] > 200 or ImageStat.Stat(middle).mean[0] > 128:
            raise BadImage("Frames need a see-through middle (a PNG with transparency) so the avatar shows.")
        canvas = Image.new("RGBA", (FRAME_SIZE, FRAME_SIZE), (0, 0, 0, 0))
        fitted = ImageOps.contain(img, (FRAME_SIZE, FRAME_SIZE), Image.LANCZOS)
        canvas.alpha_composite(fitted, ((FRAME_SIZE - fitted.width) // 2, (FRAME_SIZE - fitted.height) // 2))
        buf = io.BytesIO()
        canvas.save(buf, "PNG", optimize=True)
        thumb = io.BytesIO()
        canvas.resize((160, 160), Image.LANCZOS).save(thumb, "PNG")
        return buf.getvalue(), thumb.getvalue()
    raise BadImage("Only backgrounds and frames have pictures.")


def clean_title(text: str) -> str | None:
    from .money_shop import safe_text
    return safe_text(text, TITLE_MAX)


def parse_hex(text: str) -> int | None:
    m = re.fullmatch(r"#?([0-9a-fA-F]{6})", (text or "").strip())
    return int(m.group(1), 16) if m else None


class Closet:
    """The rows behind cosmetics: uploaded pictures, what people own and what they wear."""

    def __init__(self, storage) -> None:
        self.storage = storage
        self._images: OrderedDict[int, object] = OrderedDict()

    def save_asset(self, guild_id: int, kind: str, data: bytes, thumb: bytes) -> int:
        return self.storage._insert("INSERT INTO money_assets (guild_id, kind, data, thumb, at) VALUES (?, ?, ?, ?, ?)",
                                    (guild_id, kind, data, thumb, time.time()))

    def asset(self, asset_id: int) -> tuple[int, str, bytes] | None:
        rows = self.storage._read("SELECT guild_id, kind, data FROM money_assets WHERE id = ?", (asset_id,))
        return (rows[0][0], rows[0][1], bytes(rows[0][2])) if rows else None

    def thumb(self, asset_id: int) -> bytes | None:
        rows = self.storage._read("SELECT thumb FROM money_assets WHERE id = ?", (asset_id,))
        return bytes(rows[0][0]) if rows and rows[0][0] else None

    def image(self, asset_id: int, guild_id: int):
        """A stored picture as a PIL image (cached), only for the server it belongs to."""
        if asset_id in self._images:
            self._images.move_to_end(asset_id)
            return self._images[asset_id]
        found = self.asset(asset_id)
        if found is None or found[0] != guild_id:
            return None
        from PIL import Image
        img = Image.open(io.BytesIO(found[2])).convert("RGBA")
        if found[1] == "frame":
            from .money_art import fit_frame
            img = fit_frame(img)            # its see-through middle lined up with the avatar
        self._images[asset_id] = img
        while len(self._images) > 64:
            self._images.popitem(last=False)
        return img

    def owned(self, guild_id: int, user_id: int) -> list[dict]:
        rows = self.storage._read("SELECT item, kind, name, at FROM money_cosmetics WHERE guild_id = ? AND user_id = ? "
                                  "ORDER BY at", (guild_id, user_id))
        return [{"item": i, "kind": k, "name": n, "at": a} for i, k, n, a in rows]

    def owns(self, guild_id: int, user_id: int, item: str) -> bool:
        return bool(self.storage._read("SELECT 1 FROM money_cosmetics WHERE guild_id = ? AND user_id = ? AND item = ?",
                                       (guild_id, user_id, item)))

    def give(self, guild_id: int, user_id: int, item: str, kind: str, name: str) -> None:
        self.storage._write("INSERT OR IGNORE INTO money_cosmetics (guild_id, user_id, item, kind, name, at) VALUES "
                            "(?, ?, ?, ?, ?, ?)", (guild_id, user_id, item, kind, name[:60], time.time()))

    def take(self, guild_id: int, user_id: int, item: str) -> None:
        self.storage._write("DELETE FROM money_cosmetics WHERE guild_id = ? AND user_id = ? AND item = ?",
                            (guild_id, user_id, item))
        self.storage._write("DELETE FROM money_wear WHERE guild_id = ? AND user_id = ? AND item = ?",
                            (guild_id, user_id, item))

    def wearing(self, guild_id: int, user_id: int) -> dict[str, str]:
        rows = self.storage._read("SELECT slot, item FROM money_wear WHERE guild_id = ? AND user_id = ?",
                                  (guild_id, user_id))
        return dict(rows)

    def rename(self, renamed: dict[str, str]) -> int:
        """Move what people own and wear from old item keys to new ones (a key both map to is kept once)."""
        moved = 0
        with self.storage._lock:
            conn = self.storage._conn
            for old, new in renamed.items():
                moved += conn.execute("UPDATE OR IGNORE money_cosmetics SET item = ? WHERE item = ?", (new, old)).rowcount
                conn.execute("DELETE FROM money_cosmetics WHERE item = ?", (old,))
                moved += conn.execute("UPDATE money_wear SET item = ? WHERE item = ?", (new, old)).rowcount
            conn.commit()
        return moved

    def wear(self, guild_id: int, user_id: int, slot: str, item: str | None) -> None:
        if item is None:
            self.storage._write("DELETE FROM money_wear WHERE guild_id = ? AND user_id = ? AND slot = ?",
                                (guild_id, user_id, slot))
        else:
            self.storage._write("INSERT OR REPLACE INTO money_wear (guild_id, user_id, slot, item) VALUES (?, ?, ?, ?)",
                                (guild_id, user_id, slot, item))


class MoneyWardrobe(commands.Cog, name="MoneyWardrobe"):
    def __init__(self, bot) -> None:
        self.bot = bot
        self.closet = Closet(bot.storage)
        if bot.storage.run_once("cosmetic_art_2026_12"):
            from .money_art import RENAMED
            log.info("Moved %d owned or worn cosmetics to SYKE's new artwork", self.closet.rename(RENAMED))

    @property
    def money(self):
        return self.bot.get_cog("Money")

    # what's for sale

    def catalogue(self, guild) -> list[dict]:
        """Every cosmetic on sale here: SYKE's (when the admins have them on) and the admins' own."""
        from . import money_art as art
        from .money_shop import items_of, perk_conf
        conf = self.money.conf(guild.id)
        out = []
        bg = perk_conf(conf, "backgrounds")
        if bg["on"]:
            out += [{"key": f"bg:{k}", "kind": "background", "name": n, "price": bg["price"], "source": "syke"}
                    for k, n in art.BACKGROUNDS.items()]
        fr = perk_conf(conf, "frames")
        if fr["on"]:
            out += [{"key": f"frame:{k}", "kind": "frame", "name": n, "price": fr["price"], "source": "syke"}
                    for k, n in art.FRAMES.items()]
        for item in items_of(conf):
            kind = item.get("type")
            if kind in ("background", "frame", "title"):
                out.append({"key": f"item:{item.get('id')}", "kind": kind, "name": item["name"],
                            "price": int(item.get("price") or 0), "source": "item", "asset": item.get("asset"),
                            "title": item.get("title") or item["name"], "item": item,
                            "creator": int(item["creator"]) if str(item.get("creator") or "").isdigit() else None})
        return out

    def describe(self, guild, key: str) -> dict | None:
        """What an owned or sold cosmetic is, by its key."""
        for c in self.catalogue(guild):
            if c["key"] == key:
                return c
        if key.startswith("own:"):
            return {"key": key, "kind": "background", "name": "Your own picture", "asset": int(key[4:]), "source": "own"}
        if key.startswith("title:"):
            return {"key": key, "kind": "title", "name": key[6:], "title": key[6:], "source": "own"}
        if key.startswith("accent:"):
            return {"key": key, "kind": "accent", "name": key[7:], "source": "own"}
        from . import money_art as art
        if key.startswith("bg:") and key[3:] in art.BACKGROUNDS:
            return {"key": key, "kind": "background", "name": art.BACKGROUNDS[key[3:]], "source": "syke"}
        if key.startswith("frame:") and key[6:] in art.FRAMES:
            return {"key": key, "kind": "frame", "name": art.FRAMES[key[6:]], "source": "syke"}
        return None

    def find(self, guild, text: str, kind: str | None = None, pool: list[dict] | None = None) -> dict | None:
        want = (text or "").lower().strip().strip('"“”')
        if not want:
            return None
        pool = self.catalogue(guild) if pool is None else pool
        pool = [c for c in pool if kind is None or c["kind"] == kind]
        for c in pool:
            if c["name"].lower() == want or c["key"].split(":", 1)[-1] == want:
                return c
        hits = [c for c in pool if c["name"].lower().startswith(want) or want in c["name"].lower()]
        return hits[0] if len(want) >= 3 and hits else None

    # wearing

    def art_of(self, guild, item: str):
        """The thing to draw for a worn item: a picture, a frame key, a title or a colour."""
        from . import money_art as art
        info = self.describe(guild, item)
        if info is None:
            return None
        kind = info["kind"]
        if kind == "background":
            if item.startswith("bg:"):
                return art.builtin_background(item[3:])
            return self.closet.image(int(info["asset"]), guild.id) if info.get("asset") else None
        if kind == "frame":
            if item.startswith("frame:"):
                return item[6:]
            return self.closet.image(int(info["asset"]), guild.id) if info.get("asset") else None
        if kind == "title":
            return info.get("title") or info["name"]
        if kind == "accent":
            value = parse_hex(item[7:])
            return ((value >> 16) & 255, (value >> 8) & 255, value & 255) if value is not None else None
        return None

    async def wear_of(self, guild, user_id: int) -> dict:
        """What someone wears, ready to draw: {background, frame, title, accent}."""
        out = {}
        for slot, item in self.closet.wearing(guild.id, user_id).items():
            if not self.closet.owns(guild.id, user_id, item):
                continue
            value = await asyncio.to_thread(self.art_of, guild, item)
            if value is not None:
                out[slot] = value
        return out

    async def look_for(self, guild, wear: dict):
        """The server's look, in the member's card colour if they bought one."""
        from . import money_art as art
        look = await self.money.look(guild)
        if wear.get("accent"):
            return await asyncio.to_thread(art.make_look, look.style, wear["accent"])
        return look

    def frame_of(self, guild, user_id: int):
        item = self.closet.wearing(guild.id, user_id).get("frame")
        if not item or not self.closet.owns(guild.id, user_id, item):
            return None
        return self.art_of(guild, item)

    def equip(self, guild, user_id: int, item: str) -> str | None:
        """Wear an owned item. Returns the slot, or None."""
        info = self.describe(guild, item)
        if info is None or not self.closet.owns(guild.id, user_id, item):
            return None
        self.closet.wear(guild.id, user_id, info["kind"], item)
        return info["kind"]

    def grant(self, guild, user_id: int, item: str, kind: str, name: str, wear: bool = True) -> None:
        self.closet.give(guild.id, user_id, item, kind, name)
        if wear:
            self.closet.wear(guild.id, user_id, kind, item)

    async def banner(self, guild, member, line: str, bar=None) -> bytes | None:
        """The profile strip, for anyone wearing a background, frame or title (others keep the plain look)."""
        from . import money_art as art
        if self.money is None or not self.money.on(guild.id):
            return None
        wear = await self.wear_of(guild, member.id)
        if not any(wear.get(k) for k in ("background", "frame", "title")):
            return None
        look = await self.look_for(guild, wear)
        theme = self.money.theme(guild.id)
        badges = self.money.book.badges(guild.id, member.id)
        return await asyncio.to_thread(art.profile_banner, look, theme, None, guild.name, member.display_name,
                                       await self.money.avatar(member), wear, line, bar, badges)

    async def wallet_png(self, guild, member, wear: dict) -> bytes:
        from . import money_art as art
        from .money import season_label
        money = self.money
        w = money.wallet_of(guild.id, member.id)
        place, total = money.book.rank(guild.id, member.id)
        look = await self.look_for(guild, wear)
        theme = money.theme(guild.id)
        icon = await money.emoji_image(theme.icon)
        cards = self.bot.get_cog("MoneyCards")
        collected = await cards.progress(guild, member.id) if cards is not None else None
        return await asyncio.to_thread(
            art.wallet_card, look, theme, icon, guild.name,
            getattr(member, "display_name", None) or getattr(member, "name", "You"), await money.avatar(member),
            w["balance"], place if w["balance"] > 0 else None, total, w["season_earned"],
            season_label(money.season(guild.id)), w["earned"], money.book.badges(guild.id, member.id)[:4], collected,
            wear, w.get("bank", 0), money.streak_of(guild.id, member.id),
            _mult(money, guild.id, member.id))

    # commands

    async def gallery_of(self, ctx, kind: str, title: str) -> None:
        money = self.money
        if money is None or not await money.guard(ctx):
            return
        from . import money_art as art
        mine = {o["item"] for o in self.closet.owned(ctx.guild.id, ctx.author.id)}
        worn = set(self.closet.wearing(ctx.guild.id, ctx.author.id).values())
        items = [c for c in self.catalogue(ctx.guild) if c["kind"] == kind]
        items += [self.describe(ctx.guild, o) for o in mine if o.startswith("own:") and kind == "background"]
        if not items:
            await ctx.reply(embed=problem("Nothing for sale", "The admins haven't put any up yet."))
            return
        async with ctx.typing():
            entries = []
            for c in items[:24]:
                state = "wear" if c["key"] in worn else ("own" if c["key"] in mine else None)
                maker = ctx.guild.get_member(c["creator"]) if c.get("creator") else None
                entries.append((c["name"], c.get("price"), kind, await asyncio.to_thread(self.art_of, ctx.guild, c["key"])
                                if kind != "title" else None, state,
                                f"by {maker.display_name}" if maker is not None else ""))
            look, theme, icon = await money.kit(ctx.guild)
            png = await asyncio.to_thread(art.gallery, look, theme, icon, ctx.guild.name, title, entries)
        p = money.p(ctx)
        noun = {"background": "background", "frame": "frame", "title": "title"}[kind]
        card = discord.Embed(colour=discord.Colour.from_rgb(*look.accent))
        card.set_author(name=title)
        card.set_footer(text=f"{p}try <name> to see it on you  ·  {p}buy {noun} <name>  ·  {p}equip <name>")
        await money.picture(ctx, png, f"{noun}s.png", card)

    @commands.hybrid_command(name="backgrounds", with_app_command=False, aliases=["bgs"],
                             description="Profile backgrounds for sale")
    async def backgrounds(self, ctx: commands.Context) -> None:
        await self.gallery_of(ctx, "background", "Backgrounds")

    @commands.hybrid_command(name="frames", with_app_command=False, aliases=["avatarframes"],
                             description="Avatar frames for sale")
    async def frames(self, ctx: commands.Context) -> None:
        await self.gallery_of(ctx, "frame", "Avatar frames")

    @commands.hybrid_command(name="titles", with_app_command=False, description="Titles for sale")
    async def titles(self, ctx: commands.Context) -> None:
        money = self.money
        if money is None or not await money.guard(ctx):
            return
        from .money_shop import perk_conf
        theme = money.theme(ctx.guild.id)
        items = [c for c in self.catalogue(ctx.guild) if c["kind"] == "title"]
        lines = [f"**{c['title']}** · {theme.amount(c['price'])}" for c in items]
        custom = perk_conf(money.conf(ctx.guild.id), "title")
        if custom["on"]:
            lines.append(f"**Your own words** · {theme.amount(custom['price'])} · `{money.p(ctx)}buy title <words>`")
        await ctx.reply(embed=embed(f"🏷️ Titles at {theme.shop}", "\n".join(lines) or "None for sale yet."))

    @commands.hybrid_command(name="wardrobe", with_app_command=False, aliases=["cosmetics", "inventory", "inv"],
                             description="The cosmetics you own and wear")
    async def wardrobe(self, ctx: commands.Context, member: discord.Member | None = None) -> None:
        money = self.money
        if money is None or not await money.guard(ctx):
            return
        who = member or ctx.author
        owned = self.closet.owned(ctx.guild.id, who.id)
        worn = set(self.closet.wearing(ctx.guild.id, who.id).values())
        async with ctx.typing():
            wear = await self.wear_of(ctx.guild, who.id)
            png = await self.wallet_png(ctx.guild, who, wear)
            look = await self.look_for(ctx.guild, wear)
        groups: dict[str, list[str]] = {}
        for o in owned:
            info = self.describe(ctx.guild, o["item"])
            if info is None:
                continue
            mark = " ✓" if o["item"] in worn else ""
            groups.setdefault(info["kind"], []).append(f"{info['name']}{mark}")
        card = discord.Embed(colour=discord.Colour.from_rgb(*look.accent))
        card.set_author(name=f"{who.display_name}'s wardrobe")
        card.description = "\n".join(f"**{KIND_NAMES[k]}:** {', '.join(v)}" for k, v in groups.items()) or \
            f"Nothing yet. See `{money.p(ctx)}backgrounds` and `{money.p(ctx)}frames`."
        card.set_footer(text=f"✓ wearing  ·  {money.p(ctx)}equip <name>  ·  {money.p(ctx)}unequip <slot>")
        await money.picture(ctx, png, "wardrobe.png", card)

    @commands.hybrid_command(name="equip", with_app_command=False, aliases=["wear"],
                             description="Wear a cosmetic you own")
    async def equip_cmd(self, ctx: commands.Context, *, name: str) -> None:
        money = self.money
        if money is None or not await money.guard(ctx):
            return
        owned = [self.describe(ctx.guild, o["item"]) for o in self.closet.owned(ctx.guild.id, ctx.author.id)]
        owned = [o for o in owned if o]
        value = parse_hex(name)
        found = next((o for o in owned if o["kind"] == "accent" and parse_hex(o["name"]) == value), None) \
            if value is not None else self.find(ctx.guild, name, pool=owned)
        if found is None:
            await ctx.reply(embed=problem("You don't own that", f"See yours with `{money.p(ctx)}wardrobe`."))
            return
        slot = self.equip(ctx.guild, ctx.author.id, found["key"])
        await ctx.reply(embed=embed("Wearing it", f"**{found['name']}** is your {KIND_NAMES[slot].lower()} now.", OK))

    @commands.hybrid_command(name="unequip", with_app_command=False, aliases=["takeoff"],
                             description="Stop wearing a background, frame, title or card colour")
    async def unequip(self, ctx: commands.Context, slot: str) -> None:
        money = self.money
        if money is None or not await money.guard(ctx):
            return
        key = SLOT_WORDS.get(slot.lower().strip())
        if key is None:
            await ctx.reply(embed=problem("Which one?", "`background`, `frame`, `title`, `colour` or `all`."))
            return
        for s in (SLOTS if key == "all" else (key,)):
            self.closet.wear(ctx.guild.id, ctx.author.id, s, None)
        await ctx.reply(embed=embed("Taken off", "Back to the plain look." if key == "all"
                                    else f"No {KIND_NAMES[key].lower()} now. You still own it.", OK))

    # members' own designs

    @commands.hybrid_command(name="submit", with_app_command=False, aliases=["sell"],
                             description="Submit a background or frame you made; you earn a cut of every sale")
    async def submit(self, ctx: commands.Context, kind: str = "", price: str = "", *, name: str = "") -> None:
        money = self.money
        if money is None or not await money.guard(ctx):
            return
        from .money import clean_name, parse_amount
        from .money_shop import review_view
        shop = self.bot.get_cog("MoneyShop")
        conf = money.conf(ctx.guild.id)
        p = money.p(ctx)
        kind = {"bg": "background", "background": "background", "frame": "frame"}.get(kind.lower())
        value = parse_amount(price)
        name = clean_name(name, 40)
        if not conf.get("submissions", True):
            await ctx.reply(embed=problem("Submissions are off", "The admins aren't taking designs right now."))
            return
        if kind is None or value is None or not name:
            await ctx.reply(embed=problem("What are you submitting?", f"`{p}submit background 1500 Night City` or "
                                          f"`{p}submit frame 900 Thorny`, with your picture attached. You earn "
                                          f"{int(conf.get('royalty') or 0)}% of every sale."))
            return
        if not 50 <= value <= 1_000_000:
            await ctx.reply(embed=problem("Pick another price", "Somewhere from 50 to 1,000,000."))
            return
        channel = shop.review_channel(ctx.guild) if shop else None
        if channel is None:
            await ctx.reply(embed=problem("Not set up", "The admins need to pick a staff review channel first."))
            return
        if len([x for x in shop.perks(ctx.guild.id, ctx.author.id, "pending") if x["kind"] == "submission"]) >= 2:
            await ctx.reply(embed=problem("Waiting on staff", "You have two designs waiting already."))
            return
        attachment = next(iter(getattr(ctx.message, "attachments", []) or []), None)
        if attachment is None:
            await ctx.reply(embed=problem("Attach the picture", "Backgrounds: any picture at least 400 pixels wide. "
                                                               "Frames: a PNG with a see-through middle."))
            return
        try:
            data, thumb = await asyncio.to_thread(process_image, kind, await attachment.read())
        except BadImage as error:
            await ctx.reply(embed=problem("Can't use that picture", str(error)))
            return
        asset = self.closet.save_asset(ctx.guild.id, kind, data, thumb)
        pid = shop.record(ctx.guild.id, ctx.author.id, "submission", {"kind": kind, "name": name, "price": value,
                                                                       "asset": asset}, 0, "pending", 0)
        theme = money.theme(ctx.guild.id)
        card = embed(f"🎨 New {KIND_NAMES[kind].lower()} for the shop", f"{ctx.author.mention} made **{name}** and "
                     f"wants to sell it for {theme.amount(value)}. They'd get {int(conf.get('royalty') or 0)}% of "
                     "every sale.", OK)
        filename = "design.png" if kind == "frame" else "design.jpg"
        card.set_image(url=f"attachment://{filename}")
        try:
            await channel.send(embed=card, file=discord.File(io.BytesIO(data), filename=filename),
                               view=review_view(pid), allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            shop.update(pid, status="refunded")
            await ctx.reply(embed=problem("Couldn't send it", "SYKE couldn't post in the review channel."))
            return
        await ctx.reply(embed=embed("🎨 Sent to staff", f"**{name}** goes in the shop as soon as staff approve it. "
                                    f"You'll earn {int(conf.get('royalty') or 0)}% of every sale, and you get it "
                                    "free.", OK))

    @commands.hybrid_command(name="creations", with_app_command=False, aliases=["mycreations", "designs"],
                             description="Your designs in the shop and what they've earned")
    async def creations(self, ctx: commands.Context, member: discord.Member | None = None) -> None:
        money = self.money
        if money is None or not await money.guard(ctx):
            return
        from .money_shop import items_of
        who = member or ctx.author
        theme = money.theme(ctx.guild.id)
        mine = [i for i in items_of(money.conf(ctx.guild.id)) if str(i.get("creator") or "") == str(who.id)]
        lines = []
        for item in mine:
            sold = self.bot.storage._read("SELECT COUNT(*) FROM money_perks WHERE guild_id = ? AND kind = 'item' AND "
                                          "json_extract(data, '$.item') = ? AND user_id != ?",
                                          (ctx.guild.id, str(item.get("id")), who.id))[0][0]
            earned = self.bot.storage._read("SELECT COALESCE(SUM(amount), 0) FROM money_ledger WHERE guild_id = ? AND "
                                            "user_id = ? AND kind = 'royalty' AND note = ?",
                                            (ctx.guild.id, who.id, f"royalty item:{item.get('id')}"))[0][0]
            lines.append(f"**{item['name']}** · {theme.amount(int(item.get('price') or 0))} · sold {sold} · earned "
                         f"{theme.amount(earned)}")
        pending = [x for x in self.bot.get_cog("MoneyShop").perks(ctx.guild.id, who.id, "pending")
                   if x["kind"] == "submission"]
        lines += [f"**{x['data'].get('name')}** · waiting for staff" for x in pending]
        await ctx.reply(embed=embed(f"🎨 {who.display_name}'s designs", "\n".join(lines) or
                                    f"None yet. Make a background or frame and send it with `{money.p(ctx)}submit`."))

    @commands.hybrid_command(name="try", with_app_command=False, aliases=["preview", "tryon"],
                             description="See a cosmetic on you before buying it")
    async def try_on(self, ctx: commands.Context, *, name: str) -> None:
        money = self.money
        if money is None or not await money.guard(ctx):
            return
        value = parse_hex(name)
        found = {"key": f"accent:#{value:06x}", "kind": "accent", "name": f"#{value:06x}"} if value is not None \
            else self.find(ctx.guild, name)
        if found is None:
            await ctx.reply(embed=problem("Not in the shop", f"See `{money.p(ctx)}backgrounds`, `{money.p(ctx)}frames` "
                                                            f"and `{money.p(ctx)}titles`."))
            return
        async with ctx.typing():
            wear = await self.wear_of(ctx.guild, ctx.author.id)
            if found["kind"] == "accent":
                wear["accent"] = ((value >> 16) & 255, (value >> 8) & 255, value & 255)
            else:
                art_value = await asyncio.to_thread(self.art_of, ctx.guild, found["key"])
                if art_value is None:
                    await ctx.reply(embed=problem("Can't show that one", "Its picture is missing."))
                    return
                wear[found["kind"]] = art_value
            png = await self.wallet_png(ctx.guild, ctx.author, wear)
            look = await self.look_for(ctx.guild, wear)
        theme = money.theme(ctx.guild.id)
        card = discord.Embed(colour=discord.Colour.from_rgb(*look.accent))
        card.set_author(name=f"Trying on {found['name']}")
        owned = self.closet.owns(ctx.guild.id, ctx.author.id, found["key"])
        noun = {"background": "background", "frame": "frame", "title": "title", "accent": "accent"}[found["kind"]]
        card.set_footer(text="You own this: equip it to wear it" if owned else
                        f"{theme.amount(found['price'])}  ·  {money.p(ctx)}buy {noun} {found['name']}"
                        if found.get("price") is not None else f"{money.p(ctx)}buy {noun} {found['name']}")
        await money.picture(ctx, png, "try.png", card)


async def add_banner(bot, guild, member, embeds: list, line: str, bar=None) -> discord.File | None:
    """Put a member's profile banner on embeds (when they wear something). Returns the file to send, or None."""
    wardrobe = bot.get_cog("MoneyWardrobe") if hasattr(bot, "get_cog") else None
    if wardrobe is None or guild is None or member is None:
        return None
    try:
        png = await wardrobe.banner(guild, member, line, bar)
    except Exception:
        log.exception("Profile banner failed")
        return None
    if png is None:
        return None
    for e in embeds:
        with contextlib.suppress(Exception):
            e.set_image(url="attachment://banner.png")
    return discord.File(io.BytesIO(png), filename="banner.png")


def _mult(money, guild_id: int, user_id: int) -> float:
    from .money import streak_multiplier
    if not money.conf(guild_id).get("streaks", True):
        return 1.0
    return streak_multiplier(money.streak_of(guild_id, user_id))
