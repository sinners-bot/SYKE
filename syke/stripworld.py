"""Life at SYKE Inc.: the company store, corporate crime and HR, and owning the company's subsidiaries.

Builds on the Economy cog (wallets, the treasury, HR checks) and the art module
(the subsidiaries map). Like economy.py, all the money math lives in plain
functions and catalogs up top so it's unit-testable; the `StripWorld` cog is a
thin Discord layer. (The class and file names are kept from the old days so
stored data and the slash commands keep working.)

* **The company store** — every subsidiary sells something: scratch cards and
  desk locks in the Company Store, lunch buffs at Syke Catering, luck from Syke
  Consulting, a custom nameplate colour from Syke Design, rare vinyl from Syke
  Records… `liquidate` sells things back to the Liquidation Dept.
* **Office crime** — `fraud` (expense fraud against a coworker's cash on hand;
  offshore money is safe, desk locks stop it), solo `espionage`, or a hostile
  `takeover` of a subsidiary's profits. Get caught and you're fined and sent to
  HR: no earning or gambling until you're out or someone `settle`s for you.
* **Subsidiaries** — 11 per server. Buy one, invest in it, and it earns profit
  every hour (holding up to a day). Owners also take a cut of everything sold
  there, so collect your `dividends` before someone takes it over.
"""

from __future__ import annotations

import asyncio
import contextlib
import math
import random
import re
import time
from dataclasses import dataclass

import discord
from discord import app_commands
from discord.ext import commands

from . import casino_art as art
from .moderation import BRAND, OK, WARN, embed
from .style import DOT, controls, line, panel, result_card, subtext, text

HOUR = 3600


# ── storefronts ────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Store:
    key: str
    name: str
    colour: tuple[int, int, int]
    price: int
    income: int          # cash per hour at level 1
    blurb: str


STORES = [
    Store("video", "SykeTube", (62, 230, 255), 8_000, 60, "Videos with an ad every four seconds."),
    Store("photo", "Syke Surveillance", (255, 214, 92), 9_000, 65, "Sees everything. Sells it."),
    Store("nails", "Syke Spa", (255, 62, 165), 12_000, 85, "Wellness for people who can't take a day off."),
    Store("records", "Syke Records", (176, 120, 255), 14_000, 100, "A label that owns your masters."),
    Store("general", "The Company Store", (255, 108, 64), 18_000, 130, "Swag, snacks and desk locks."),
    Store("rose", "Syke Consulting", (255, 96, 150), 20_000, 140, "Predicts the future. Bills by the hour."),
    Store("paint", "Syke Design", (80, 168, 255), 25_000, 175, "Nameplates, logos, rebrands."),
    Store("cash4less", "Syke Bank", (88, 230, 120), 30_000, 210, "Loans with feelings. Mostly regret."),
    Store("pawn", "Liquidation Dept.", (255, 172, 40), 35_000, 240, "Buys anything. Pays almost nothing."),
    Store("dragon", "Syke Catering", (255, 66, 66), 45_000, 300, "The cafeteria. The lasagne is a war crime."),
    Store("bail", "Syke Legal", (255, 222, 64), 60_000, 400, "Settlements, NDAs and very expensive pens."),
]
ALL_STORES = STORES
STORE_BY_KEY = {s.key: s for s in ALL_STORES}

MAX_LEVEL = 5
REGISTER_CAP_HOURS = 24        # a register holds a day's takings; collect or it stops filling
SELL_BACK = 0.6                # selling a storefront returns 60% of everything put into it
OWNER_CUT = 0.10               # store owners get 10% of what's sold in their store
BAIL_CUT = 0.25                # the Bail Bonds owner keeps 25% of bail paid


INCOME_MULT = 2.5   # 2026-11: storefronts were a poor investment (a Video 2000 took 5 days to pay back); now about two


def shop_income(store: Store, level: int) -> int:
    """Cash per hour at a given level (+50% per level above 1)."""
    return int(store.income * INCOME_MULT * (1 + 0.5 * (max(1, level) - 1)))


def upgrade_cost(store: Store, level: int) -> int:
    """What it costs to take a storefront from `level` to `level + 1`."""
    return int(store.price * 0.6 * level)


MARKUP_RANGE = (-0.25, 0.5)    # owners set their prices: 25% off up to 50% over


def demand(markup: float) -> float:
    """Walk-in trade at a price level: a sale brings more people in, a markup sends some away."""
    m = max(MARKUP_RANGE[0], min(MARKUP_RANGE[1], float(markup or 0)))
    return 1 - 0.8 * m


def pending(row: dict, store: Store, now: float) -> int:
    """Cash waiting in a storefront's register: tips plus hourly income (capped at a day), scaled by its prices."""
    hours = max(0.0, min(REGISTER_CAP_HOURS, (now - row["collected_at"]) / HOUR))
    return int(row["register"] + shop_income(store, row["level"]) * demand(row.get("markup", 0)) * hours)


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def _best(query: str, entries):
    """Match `query` against (key, name, obj) entries: exact, then prefix, then a word, then anywhere."""
    q = _norm(query)
    if not q:
        return None
    entries = list(entries)
    tests = (
        lambda k, n: q in (_norm(k), _norm(n)),
        lambda k, n: _norm(k).startswith(q) or _norm(n).startswith(q),
        lambda k, n: any(w.startswith(q) for w in re.findall(r"[a-z0-9]+", n.lower())),
        lambda k, n: q in _norm(n),
    )
    for test in tests:
        for key, name, obj in entries:
            if test(key, name):
                return obj
    return None


def find_store(text: str) -> Store | None:
    return _best(text, ((s.key, s.name, s) for s in STORES))


# ── items ──────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Item:
    key: str
    name: str
    emoji: str
    store: str
    price: int
    blurb: str
    buff: str | None = None
    hours: float = 0
    passive: bool = False      # works automatically from your inventory


ITEMS = [
    Item("scratch", "Scratch Card", "🎟️", "general", 100, "Scratch for a shot at 5,000."),
    Item("energy", "Energy Drink", "🥤", "general", 250, "Skip your shift cooldown."),
    Item("padlock", "Desk Lock", "🔒", "general", 800, "Stops the next expense fraud against you (automatic).",
         passive=True),
    Item("bag", "Swag Bag", "🛍️", "general", 400, "Could be anything from the company store."),
    Item("mug", "'World's Okayest Employee' Mug", "☕", "general", 120, "Halves your moonlighting cooldown for 1 hour.",
         "chill", 1),
    Item("cookie", "Fortune Cookie", "🥠", "dragon", 150, "A fortune and an hour of luck.", "lucky", 1),
    Item("lomein", "Cafeteria Lasagne", "🍝", "dragon", 300, "+25% shift pay for 2 hours.", "fed", 2),
    Item("set", "Spa Day", "💆", "nails", 500, "+15% shift pay for 3 hours (you look rested).", "glam", 3),
    Item("tarot", "Lawyer on Retainer", "💼", "bail", 600, "For an hour, getting caught can't send you to HR.",
         "foresight", 1),
    Item("charm", "Lucky Tie", "👔", "rose", 1_500, "6 hours of better odds on moonlighting and espionage.", "lucky", 6),
    Item("rental", "Remote Work Pass", "🏠", "video", 120, "Halves your moonlighting cooldown for 2 hours.", "chill", 2),
    Item("crate", "Mystery Merch Box", "📦", "records", 1_200, "Limited-edition vinyl from Syke Records: keep it or "
         "liquidate it."),
    Item("jailcard", "Signed NDA", "📝", "bail", 2_500, "Walk out of your HR meeting (use it while you're in one)."),
    Item("paintjob", "Custom Nameplate", "🎨", "paint", 20_000, "Your own name colour: `use paintjob #ff3ea5`."),
]
ITEM_BY_KEY = {i.key: i for i in ITEMS}

BUFF_INFO = {  # buff -> (emoji, label)
    "lucky": ("🍀", "Lucky — better odds on moonlighting, espionage and expense fraud"),
    "fed": ("🍝", "Well fed — +25% shift pay"),
    "glam": ("💆", "Rested — +15% shift pay"),
    "foresight": ("💼", "Lawyered up — getting caught can't send you to HR"),
    "chill": ("🏠", "Working from home — half the moonlighting cooldown"),
}
WORK_BUFFS = {"fed": 1.25, "glam": 1.15}
LUCK_BONUS = 0.10

# Collectible records from Mystery Merch Boxes: (key, title, rarity, value). Liquidated at 80% of value.
RECORDS = [
    ("rec_static", "The Interns — Unpaid (Demo)", "common", 400),
    ("rec_tapes", "Middle Management — Circling Back", "common", 400),
    ("rec_glass", "The Synergy Tapes — Side B", "common", 450),
    ("rec_casino", "Quarterly Earnings (Live at the All-Hands)", "uncommon", 900),
    ("rec_dragon", "HR Department — Hostile Work Environment", "uncommon", 950),
    ("rec_omens", "The Board — Restructuring", "rare", 2_600),
    ("rec_first", "SYKE — Hostile Takeover (First Pressing)", "epic", 7_500),
    ("rec_gold", "Gold Record: Golden Parachute", "legendary", 30_000),
]
RECORD_BY_KEY = {r[0]: r for r in RECORDS}
RARITY_WEIGHT = {"common": 60, "uncommon": 25, "rare": 10, "epic": 4, "legendary": 1}
RARITY_EMOJI = {"common": "⚪", "uncommon": "🟢", "rare": "🔵", "epic": "🟣", "legendary": "🟡"}
RECORD_PAWN = 0.8
ITEM_PAWN = 0.4

SCRATCH_TABLE = [(0.005, 5_000), (0.03, 1_000), (0.08, 250), (0.15, 100)]   # EV 90 on a 100 ticket
BAG_TABLE = [("scratch", 20), ("energy", 16), ("cookie", 14), ("rental", 12), ("mug", 8), ("lomein", 8), ("set", 6),
             ("padlock", 6), ("tarot", 4), ("crate", 3), ("charm", 1.5), ("jailcard", 0.5)]

FORTUNES = [
    "The house always wins. Today, you are the house.",
    "A promotion is coming. For someone else.",
    "Avoid the third floor printer after lunch.",
    "Your lucky number is 17. Black. Probably.",
    "Fortune favours the bold, and the people who move money offshore first.",
    "Someone is about to file expenses in your name. Lock your desk.",
    "The next card is higher. Or lower. Trust your gut, not your manager.",
    "SYKE will say your name in a meeting. Pray it's a good thing.",
]


def find_item(text: str) -> Item | None:
    return _best(text, ((i.key, i.name, i) for i in ITEMS))


def split_tail(text: str, pattern: str) -> tuple[str, str | None]:
    """Peel a trailing token (a quantity, 'all', a colour…) off free text: 'lo mein 2' -> ('lo mein', '2')."""
    m = re.match(rf"^(.*\S)\s+({pattern})$", (text or "").strip(), re.IGNORECASE)
    return (m.group(1), m.group(2)) if m else ((text or "").strip(), None)


def find_owned(text: str, held: dict[str, int]) -> str | None:
    """Resolve something the player holds — an item or a record — to its inventory key."""
    item = find_item(text)
    if item and held.get(item.key):
        return item.key
    owned = [(k, RECORD_BY_KEY[k][1], k) for k in held if k in RECORD_BY_KEY]
    rec = _best(text, owned)
    if rec:
        return rec
    return item.key if item else None


def label(key: str) -> str:
    if key in ITEM_BY_KEY:
        i = ITEM_BY_KEY[key]
        return f"{i.emoji} {i.name}"
    if key in RECORD_BY_KEY:
        _, title, rarity, _ = RECORD_BY_KEY[key]
        return f"{RARITY_EMOJI[rarity]} {title}"
    from . import strip_kitchen   # ingredients and dishes kept from the old catalogue
    return strip_kitchen.label(key)


def pawn_value(key: str) -> int:
    if key in RECORD_BY_KEY:
        return int(RECORD_BY_KEY[key][3] * RECORD_PAWN)
    if key in ITEM_BY_KEY:
        return int(ITEM_BY_KEY[key].price * ITEM_PAWN)
    from . import strip_kitchen
    return strip_kitchen.value(key)


def scratch(rng: random.Random) -> int:
    roll = rng.random()
    edge = 0.0
    for chance, prize in SCRATCH_TABLE:
        edge += chance
        if roll < edge:
            return prize
    return 0


def open_crate(rng: random.Random) -> str:
    tier = rng.choices(list(RARITY_WEIGHT), weights=list(RARITY_WEIGHT.values()))[0]
    return rng.choice([r[0] for r in RECORDS if r[2] == tier])


def open_bag(rng: random.Random) -> str:
    keys, weights = zip(*BAG_TABLE)
    return rng.choices(keys, weights=weights)[0]


HEX = re.compile(r"^#?([0-9a-fA-F]{6})$")


def parse_hex(text: str) -> int | None:
    m = HEX.match((text or "").strip())
    return int(m.group(1), 16) if m else None


# ── crime & jail ───────────────────────────────────────────────────────────
ROB_COOLDOWN = 2 * HOUR
CRIME_COOLDOWN = HOUR
HEIST_COOLDOWN = 3 * HOUR
ROB_MIN_CASH = 250             # both robber and target need this much on hand
ROB_CHANCE = 0.45
CRIME_CHANCE = 0.45
HEIST_CHANCE = 0.35
HEIST_MIN = 200                # a register needs at least this much to be worth hitting
ROB_JAIL_MIN = 30
HEIST_JAIL_MIN = 45

CRIMES = [
    "leaked MegaCorp LLC's Q3 roadmap to a journalist",
    "sold the CEO's Wi-Fi password to a rival",
    "photocopied the secret sauce recipe from Syke Catering",
    "faked a product launch and shorted the stock",
    "smuggled the office espresso machine out in a filing box",
    "forwarded the 'confidential' salary spreadsheet to everyone",
]
CAUGHT = [
    "security pulled the CCTV",
    "you hit reply-all on the confession",
    "your burner phone was still logged into Slack",
    "Syke Surveillance had you on camera. In focus, for once",
]


def odds(base: float, lucky: bool) -> float:
    return min(0.95, base + (LUCK_BONUS if lucky else 0.0))


def rob_take(rng: random.Random, target_cash: int) -> int:
    return min(25_000, int(target_cash * rng.uniform(0.10, 0.30)))


def rob_fine(robber_cash: int) -> int:
    return max(150, int(robber_cash * 0.15))


def crime_payout(rng: random.Random) -> int:
    return rng.randint(400, 1_200)


def crime_fine(rng: random.Random) -> int:
    return rng.randint(200, 500)


def crime_jail_minutes(rng: random.Random) -> int:
    return rng.randint(20, 45)


def bail_cost(seconds_left: float) -> int:
    """Bail: a flat bond plus a fee for every minute still on your sentence."""
    return 250 + 25 * math.ceil(max(0.0, seconds_left) / 60)


# ── the cog ────────────────────────────────────────────────────────────────
class StripWorld(commands.Cog, name="StripWorld"):
    """The company store, espionage, HR and the subsidiaries of SYKE Inc."""

    def __init__(self, bot) -> None:
        self.bot = bot
        self.rng = random.Random()

    @property
    def eco(self):
        return self.bot.get_cog("Economy")

    @property
    def db(self):
        return self.bot.storage

    def p(self, ctx) -> str:
        return self.bot.display_prefix(ctx.guild.id)

    async def no(self, ctx, title: str, body: str) -> None:
        await ctx.reply(embed=embed(title, body, WARN), ephemeral=True)

    def cash(self, n: int) -> str:
        return self.eco.money(n)

    def buffs(self, gid: int, uid: int) -> dict[str, float]:
        return self.db.econ_buffs(gid, uid, time.time())

    def tip_store(self, gid: int, store_key: str, amount: int, buyer: int) -> None:
        row = self.db.econ_shop(gid, store_key)
        if row and amount > 0:
            self.db.econ_shop_tip(gid, store_key, amount)

    def jail(self, gid: int, uid: int, minutes: float) -> float:
        until = time.time() + minutes * 60
        self.db.econ_adjust(gid, uid, jail_until=until)
        return until

    # ── shops ──
    @commands.hybrid_command(name="shop", with_app_command=False, aliases=["store", "market", "companystore"],
                             description="Browse the company store and the subsidiaries' shelves")
    @app_commands.describe(store="One shop to look inside (optional)")
    async def shop(self, ctx: commands.Context, *, store: str | None = None) -> None:
        w = await self.eco._guard(ctx)
        if w is None:
            return
        owned = self.db.econ_shops(ctx.guild.id)
        p = self.p(ctx)
        love = self.bot.get_cog("Love")   # the chapel's rings and gifts (love.py), when SYKE is linked to the game
        if store and love is not None and love.is_chapel(store):
            await love.chapel.catalog()
            await ctx.reply(embed=love.chapel_embed(p))
            return
        key = None
        if store:
            s = find_store(store)
            if s is None:
                await self.no(ctx, "Which shop?", f"Try `{p}store` to see them all.")
                return
            key = s.key
        menu = ShopMenu(self, ctx.author.id, ctx.guild.id, p, key)
        menu.message = await ctx.reply(view=menu)

    async def buy_from_shelf(self, interaction: discord.Interaction, item_key: str) -> None:
        """A Buy button on the shop card: the same checks and receipt as `buy <item>`, just for the presser."""
        await self.buy.callback(self, ButtonCtx(interaction), item=item_key)

    @commands.hybrid_command(name="buy", with_app_command=False, description="Buy an item from the company store")
    @app_commands.describe(item="What to buy, optionally followed by how many (e.g. 'scratch 5')")
    async def buy(self, ctx: commands.Context, *, item: str) -> None:
        w = await self.eco._guard(ctx)
        if w is None:
            return
        item, n = split_tail(item, r"\d+")
        qty = int(n) if n else 1
        it = find_item(item)
        if it is None:
            await self.no(ctx, "Never heard of it", f"See what's for sale with `{self.p(ctx)}store`.")
            return
        qty = max(1, min(qty, 50))
        total = it.price * qty
        if not self.db.econ_spend(ctx.guild.id, ctx.author.id, total):
            await self.no(ctx, "Not enough SykeBucks", f"{qty}× {it.name} costs {self.cash(total)} — you have "
                          f"{self.cash(w['cash'])} on hand.")
            return
        self.db.econ_item_add(ctx.guild.id, ctx.author.id, it.key, qty)
        self.tip_store(ctx.guild.id, it.store, int(total * OWNER_CUT), ctx.author.id)
        store = STORE_BY_KEY.get(it.store) or Store(it.store, it.store.title(), (255, 255, 255), 0, 0, "")
        how = "It works automatically." if it.passive else f"Use it with `{self.p(ctx)}use {it.key}`."
        await ctx.reply(embed=embed(f"{it.emoji} Bought", f"{qty}× **{it.name}** from {store.name} for "
                                    f"{self.cash(total)}. {how}", OK))

    @commands.hybrid_command(name="inventory", with_app_command=False, aliases=["inv", "items", "bag"], description="Your items and active buffs")
    @app_commands.describe(member="Whose inventory (defaults to you)")
    async def inventory(self, ctx: commands.Context, member: discord.Member | None = None) -> None:
        w = await self.eco._guard(ctx)
        if w is None:
            return
        who = member or ctx.author
        held = self.db.econ_items(ctx.guild.id, who.id)
        buffs = self.buffs(ctx.guild.id, who.id)
        lines = [f"{label(k)} ×{n}" for k, n in held.items()]
        worth = sum(pawn_value(k) * n for k, n in held.items())
        body = "\n".join(lines) if lines else "Empty pockets."
        if buffs:
            body += "\n\n**Active**\n" + "\n".join(
                f"{BUFF_INFO[b][0]} {BUFF_INFO[b][1]} · ends <t:{int(t)}:R>" for b, t in buffs.items() if b in BUFF_INFO)
        e = embed(f"🎒 {who.display_name}'s inventory", body, BRAND)
        e.set_author(name="SYKE INC.")
        e.set_footer(text=(f"Liquidation value ≈ {worth:,} SykeBucks · " if worth else "") + f"`{self.p(ctx)}use <item>` · "
                          f"`{self.p(ctx)}store` for more")
        await ctx.reply(view=result_card(e))

    @commands.hybrid_command(name="use", with_app_command=False, aliases=["open", "eat"], description="Use an item from your inventory")
    @app_commands.describe(item="What to use (add a colour for a paint job, e.g. 'paintjob #ff3ea5')")
    async def use(self, ctx: commands.Context, *, item: str, arg: str | None = None) -> None:
        w = await self.eco._guard(ctx)
        if w is None:
            return
        if arg is None:
            item, arg = split_tail(item, r"#?[0-9a-f]{6}")
        gid, uid = ctx.guild.id, ctx.author.id
        held = self.db.econ_items(gid, uid)
        key = find_owned(item, held)
        if key is None or not held.get(key):
            await self.no(ctx, "You don't have that", f"Check `{self.p(ctx)}inventory`, or buy one in the `store`.")
            return
        if key in RECORD_BY_KEY:
            await self.no(ctx, "It's a record", "Spin it at home — or `liquidate` it for SykeBucks.")
            return
        it = ITEM_BY_KEY[key]
        if it.passive:
            await self.no(ctx, "No need", f"Your {it.name} works automatically.")
            return
        now = time.time()
        if key == "paintjob":
            await self._paint(ctx, arg)
            return
        if key == "jailcard":
            if w["jail_until"] <= now:
                await self.no(ctx, "You're not locked up", "Save it for when you need it.")
                return
            self.db.econ_item_add(gid, uid, key, -1)
            self.db.econ_adjust(gid, uid, jail_until=0)
            await ctx.reply(embed=embed("📝 NDA signed", "HR reads it twice, sighs and lets you go back to your desk.", OK))
            return
        self.db.econ_item_add(gid, uid, key, -1)
        if key == "scratch":
            prize = scratch(self.rng)
            if prize:
                self.db.econ_adjust(gid, uid, cash=prize)
                await ctx.reply(embed=embed("🎟️ Winner!", f"You scratched off {self.cash(prize)}!", OK))
            else:
                await ctx.reply(embed=embed("🎟️ No luck", "Not a winner. The company store thanks you.", WARN))
        elif key == "energy":
            self.db.econ_adjust(gid, uid, work_at=0)
            await ctx.reply(embed=embed("🥤 Wired", "Cooldown gone — you're ready for another `shift`.", OK))
        elif key == "bag":
            got = open_bag(self.rng)
            self.db.econ_item_add(gid, uid, got, 1)
            await ctx.reply(embed=embed("🛍️ Swag Bag", f"Inside: **{label(got)}**!", OK))
        elif key == "crate":
            rec = open_crate(self.rng)
            self.db.econ_item_add(gid, uid, rec, 1)
            _, title, rarity, value = RECORD_BY_KEY[rec]
            await ctx.reply(embed=embed(f"📦 {rarity.title()} find!", f"{RARITY_EMOJI[rarity]} **{title}**\n"
                                        f"Worth about {self.cash(value)} — `liquidate` it for {self.cash(pawn_value(rec))}.",
                                        OK))
        elif it.buff:
            self.db.econ_buff(gid, uid, it.buff, now + it.hours * HOUR)
            extra = f"\n\n🥠 *“{self.rng.choice(FORTUNES)}”*" if key == "cookie" else ""
            emoji, text = BUFF_INFO[it.buff]
            await ctx.reply(embed=embed(f"{it.emoji} {it.name}", f"{emoji} **{text}** for "
                                        f"{it.hours:g} hour{'s' if it.hours != 1 else ''}.{extra}", OK))

    async def _paint(self, ctx, arg: str | None) -> None:
        colour = parse_hex(arg or "")
        if colour is None:
            await self.no(ctx, "Pick a colour", f"Give a hex colour, e.g. `{self.p(ctx)}use paintjob #ff3ea5`.")
            return
        guild, member = ctx.guild, ctx.author
        me = guild.me
        if me is None or not me.guild_permissions.manage_roles:
            await self.no(ctx, "Sherwin Williams is closed", "SYKE needs **Manage Roles** to paint names. "
                          "Your Paint Job is safe in your inventory.")
            return
        roles = self.db.get_config(guild.id, "paint_roles")
        role = guild.get_role(int(roles.get(str(member.id), 0) or 0))
        try:
            if role is None:
                role = await guild.create_role(name=f"🎨 {member.display_name}"[:100], colour=discord.Colour(colour),
                                               reason="SYKE Inc.: custom nameplate")
                self.db.update_config(guild.id, "paint_roles", **{str(member.id): role.id})
            else:
                await role.edit(colour=discord.Colour(colour), reason="SYKE Inc.: custom nameplate")
            with contextlib.suppress(discord.HTTPException):   # sit just under SYKE so the colour shows
                await role.edit(position=max(1, me.top_role.position - 1))
            if role not in member.roles:
                await member.add_roles(role, reason="SYKE Inc.: custom nameplate")
        except discord.HTTPException:
            await self.no(ctx, "The paint didn't take", "Discord refused the role change — your Paint Job is "
                          "still in your inventory.")
            return
        self.db.econ_item_add(guild.id, member.id, "paintjob", -1)
        await ctx.reply(embed=embed("🎨 New nameplate", f"Your name is now `#{colour:06x}`. Looking expensive.",
                                    discord.Colour(colour)))

    @commands.hybrid_command(name="pawn", with_app_command=False, aliases=["sell", "liquidate"],
                             description="Sell items or records to the Liquidation Dept.")
    @app_commands.describe(item="What to sell, optionally followed by how many or 'all'")
    async def pawn(self, ctx: commands.Context, *, item: str) -> None:
        w = await self.eco._guard(ctx)
        if w is None:
            return
        item, qty = split_tail(item, r"\d+|all")
        qty = qty or "1"
        gid, uid = ctx.guild.id, ctx.author.id
        held = self.db.econ_items(gid, uid)
        key = find_owned(item, held)
        have = held.get(key, 0) if key else 0
        if not have:
            await self.no(ctx, "You don't have that", f"Check `{self.p(ctx)}inventory`.")
            return
        n = have if qty.strip().lower() == "all" else (int(qty) if qty.strip().isdigit() else 0)
        if n <= 0 or n > have:
            await self.no(ctx, "How many?", f"You have {have}.")
            return
        each = pawn_value(key)
        total = each * n
        self.db.econ_item_add(gid, uid, key, -n)
        self.db.econ_adjust(gid, uid, cash=total)
        self.tip_store(gid, "pawn", int(total * OWNER_CUT), uid)
        await ctx.reply(embed=embed("🏷️ Liquidated", f"{n}× {label(key)} → {self.cash(total)}.", OK))

    # ── crime & jail ──
    async def _criminal(self, ctx, w: dict, field: str, cooldown: float, verb: str) -> bool:
        """Common gate for crimes: not with HR, off cooldown. Replies and returns False if not."""
        if not await self.eco._free(ctx, w):
            return False
        if w[field] and time.time() - w[field] < cooldown:
            await self.no(ctx, "Lay low", f"Too hot to {verb} again. Try <t:{int(w[field] + cooldown)}:R>.")
            return False
        return True

    @commands.hybrid_command(name="rob", with_app_command=False, aliases=["mug", "fraud", "expense"],
                             description="Expense fraud: file fake expenses in a coworker's name and pocket their SykeBucks")
    @app_commands.describe(member="Whose name goes on the expense report")
    async def rob(self, ctx: commands.Context, member: discord.Member) -> None:
        w = await self.eco._guard(ctx)
        if w is None or not await self._criminal(ctx, w, "rob_at", ROB_COOLDOWN, "rob"):
            return
        gid, uid = ctx.guild.id, ctx.author.id
        if member.bot or member.id == uid:
            await self.no(ctx, "Nice try", "Pick a real (other) person.")
            return
        t = self.db.econ_wallet(gid, member.id)
        if w["cash"] < ROB_MIN_CASH:
            await self.no(ctx, "You need settlement money", f"Carry at least {self.cash(ROB_MIN_CASH)} — if you get "
                          "caught, you pay a fine.")
            return
        if t["cash"] < ROB_MIN_CASH:
            await self.no(ctx, "Not worth it", f"{member.display_name} has barely anything on them. "
                          "(The bank's off-limits.)")
            return
        now = time.time()
        self.db.econ_adjust(gid, uid, rob_at=now)
        if self.db.econ_items(gid, member.id).get("padlock"):
            self.db.econ_item_add(gid, member.id, "padlock", -1)
            fine = self.db.econ_move(gid, uid, member.id, rob_fine(w["cash"]))
            await ctx.reply(embed=embed("🔒 Desk locked", f"{member.mention}'s desk was locked. You got spotted "
                                        f"rummaging and paid them {self.cash(fine)} to keep quiet.", WARN))
            return
        buffs = self.buffs(gid, uid)
        if self.rng.random() < odds(ROB_CHANCE, "lucky" in buffs):
            take = self.db.econ_move(gid, member.id, uid, rob_take(self.rng, t["cash"]))
            await ctx.reply(embed=embed("🧾 Expenses approved", f"Accounting reimbursed you {self.cash(take)} from {member.mention}'s budget. "
                                        "Should've banked it.", OK))
            return
        fine = self.db.econ_move(gid, uid, member.id, rob_fine(w["cash"]))
        note = ""
        if "foresight" not in buffs:
            until = self.jail(gid, uid, ROB_JAIL_MIN)
            note = f"\n🗂️ In a meeting with HR until <t:{int(until)}:t> — `{self.p(ctx)}settle` to get out early."
        await ctx.reply(embed=embed("🚨 Audit flagged you", f"{member.mention} spotted the fake receipts. You paid them "
                                    f"{self.cash(fine)}.{note}", WARN))

    @commands.hybrid_command(name="crime", with_app_command=False, aliases=["scheme", "espionage", "spy"],
                             description="Corporate espionage — a big payout, or a meeting with HR")
    async def crime(self, ctx: commands.Context) -> None:
        w = await self.eco._guard(ctx)
        if w is None or not await self._criminal(ctx, w, "crime_at", CRIME_COOLDOWN, "try espionage"):
            return
        gid, uid = ctx.guild.id, ctx.author.id
        self.db.econ_adjust(gid, uid, crime_at=time.time())
        buffs = self.buffs(gid, uid)
        job = self.rng.choice(CRIMES)
        if self.rng.random() < odds(CRIME_CHANCE, "lucky" in buffs):
            pay = int(crime_payout(self.rng) * self.eco.happy(gid))
            self.db.econ_adjust(gid, uid, cash=pay)
            await ctx.reply(embed=embed("🕶️ Smooth", f"You {job} and got paid {self.cash(pay)}.", OK))
            return
        fine = self.db.econ_move(gid, uid, None, crime_fine(self.rng))
        if "foresight" in buffs:
            await ctx.reply(embed=embed("💼 Lawyered up", f"You {job}… {self.rng.choice(CAUGHT)}, but your "
                                        f"lawyer got you off. Lost {self.cash(fine)} in fees.", WARN))
            return
        until = self.jail(gid, uid, crime_jail_minutes(self.rng))
        await ctx.reply(embed=embed("🚨 Busted", f"You {job}, but {self.rng.choice(CAUGHT)}. Fined "
                                    f"{self.cash(fine)} and in a meeting with HR until <t:{int(until)}:t>.", WARN))

    @commands.hybrid_command(name="heist", with_app_command=False, aliases=["takeover", "hostile"],
                             description="Hostile takeover: raid an owned subsidiary's profits")
    @app_commands.describe(store="Which subsidiary")
    async def heist(self, ctx: commands.Context, *, store: str) -> None:
        w = await self.eco._guard(ctx)
        if w is None or not await self._criminal(ctx, w, "heist_at", HEIST_COOLDOWN, "try a takeover"):
            return
        gid, uid = ctx.guild.id, ctx.author.id
        s = find_store(store)
        row = self.db.econ_shop(gid, s.key) if s else None
        if s is None or row is None:
            await self.no(ctx, "Nothing to take over", "Only owned subsidiaries hold profits. See `subsidiaries`.")
            return
        if row["owner_id"] == uid:
            await self.no(ctx, "That's yours", "Just collect your `dividends`.")
            return
        now = time.time()
        till = pending(row, s, now)
        if till < HEIST_MIN:
            await self.no(ctx, "Nothing worth taking", f"{s.name} only has {self.cash(till)} in profits. Not worth it.")
            return
        self.db.econ_adjust(gid, uid, heist_at=now)
        buffs = self.buffs(gid, uid)
        if self.rng.random() < odds(HEIST_CHANCE, "lucky" in buffs):
            take = till // 2
            # bank the register's accrual, then take half of it
            self.db.econ_shop_update(gid, s.key, register=till - take, collected_at=now)
            self.db.econ_adjust(gid, uid, cash=take)
            await ctx.reply(embed=embed("💼 Hostile takeover", f"You seized half of **{s.name}**'s profits: "
                                        f"{self.cash(take)}. <@{row['owner_id']}> won't be happy.", OK))
            return
        fine = self.db.econ_move(gid, uid, row["owner_id"], 300)
        note = ""
        if "foresight" not in buffs:
            until = self.jail(gid, uid, HEIST_JAIL_MIN)
            note = f" In a meeting with HR until <t:{int(until)}:t>."
        await ctx.reply(embed=embed("🚨 Takeover blocked", f"**{s.name}**'s lawyers stopped you. You paid the owner "
                                    f"{self.cash(fine)} in legal fees.{note}", WARN))

    @commands.hybrid_command(name="jail", with_app_command=False, aliases=["cell", "hr"],
                             description="Who's in a meeting with HR — or check one person")
    @app_commands.describe(member="Check someone (defaults to you)")
    async def jail_cmd(self, ctx: commands.Context, member: discord.Member | None = None) -> None:
        w = await self.eco._guard(ctx)
        if w is None:
            return
        who = member or ctx.author
        ww = self.db.econ_wallet(ctx.guild.id, who.id)
        now = time.time()
        if ww["jail_until"] > now:
            cost = bail_cost(ww["jail_until"] - now)
            await ctx.reply(embed=embed("🗂️ With HR", f"{who.mention} is out <t:{int(ww['jail_until'])}:R>. "
                                        f"The settlement is {self.cash(cost)} — `{self.p(ctx)}settle"
                                        f"{'' if who == ctx.author else ' @' + who.display_name}`.", WARN))
        else:
            await ctx.reply(embed=embed("🕊️ Clear", f"{who.mention} has a clean HR file. For now.", OK))

    @commands.hybrid_command(name="bail", with_app_command=False, aliases=["settle", "settlement"],
                             description="Pay a settlement to get out of HR — for you or a coworker")
    @app_commands.describe(member="Who to get out (defaults to you)")
    async def bail(self, ctx: commands.Context, member: discord.Member | None = None) -> None:
        w = await self.eco._guard(ctx)
        if w is None:
            return
        gid = ctx.guild.id
        who = member or ctx.author
        ww = self.db.econ_wallet(gid, who.id)
        now = time.time()
        if ww["jail_until"] <= now:
            await self.no(ctx, "Nobody to settle for", f"{who.display_name} isn't in a meeting with HR.")
            return
        cost = bail_cost(ww["jail_until"] - now)
        if not self.db.econ_spend(gid, ctx.author.id, cost):
            await self.no(ctx, "Can't afford it", f"The settlement is {self.cash(cost)}; you have {self.cash(w['cash'])}.")
            return
        self.db.econ_adjust(gid, who.id, jail_until=0)
        self.tip_store(gid, "bail", int(cost * BAIL_CUT), ctx.author.id)
        text = "Back to your desk." if who == ctx.author else f"{who.mention} is back at their desk, thanks to {ctx.author.mention}."
        await ctx.reply(embed=embed("📝 Settled", f"Paid {self.cash(cost)} to Syke Legal and signed the NDA. {text}", OK))

    # ── property ──
    def _map_rows(self, guild) -> list[dict]:
        owned = self.db.econ_shops(guild.id)
        rows = []
        for s in STORES:
            o = owned.get(s.key)
            name = None
            if o:
                m = guild.get_member(o["owner_id"])
                name = getattr(m, "display_name", None) or f"#{o['owner_id']}"
            rows.append({"name": s.name, "colour": s.colour, "owner": name, "level": o["level"] if o else 0,
                         "price": s.price, "income": shop_income(s, o["level"] if o else 1)})
        return rows

    @commands.hybrid_group(name="property", aliases=["prop", "estate", "realty", "subsidiaries", "subs"], fallback="map",
                           case_insensitive=True, description="Own a piece of the company: SYKE Inc.'s subsidiaries")
    async def property_group(self, ctx: commands.Context) -> None:
        w = await self.eco._guard(ctx)
        if w is None:
            return
        p = self.p(ctx)
        from .economy import compact_pictures, render
        image = await render(art.strip_map, self._map_rows(ctx.guild),
                             compact=compact_pictures(self.db, ctx.guild.id), filename="syke-inc.png")
        mine = [s.name for s in STORES if (self.db.econ_shop(ctx.guild.id, s.key) or {}).get("owner_id") == ctx.author.id]
        body = (f"Buy a subsidiary and it earns profit every hour (it holds a day's worth). "
                f"Owners also get 10% of everything it sells.\n`{p}subsidiaries buy <name>` · `{p}subsidiaries upgrade` · "
                f"`{p}dividends` · `{p}subsidiaries sell`")
        if mine:
            body += f"\n\nYou own: **{', '.join(mine)}**"
        e = embed("🏢 SYKE Inc. — Subsidiaries", body, BRAND)
        if image is not None:
            e.set_image(url=f"attachment://{image.filename}")
        await self.eco.send(ctx, e, image)

    @property_group.command(name="buy", description="Buy a subsidiary nobody owns")
    @app_commands.describe(store="Which subsidiary")
    async def property_buy(self, ctx: commands.Context, *, store: str) -> None:
        w = await self.eco._guard(ctx)
        if w is None:
            return
        s = find_store(store)
        if s is None:
            await self.no(ctx, "Which one?", f"See `{self.p(ctx)}subsidiaries` for the list.")
            return
        row = self.db.econ_shop(ctx.guild.id, s.key)
        if row:
            await self.no(ctx, "Already owned", f"<@{row['owner_id']}> owns {s.name}.")
            return
        if not self.db.econ_shop_buy(ctx.guild.id, s.key, ctx.author.id, s.price, time.time()):
            await self.no(ctx, "Not enough SykeBucks", f"{s.name} costs {self.cash(s.price)} — you have "
                          f"{self.cash(w['cash'])} on hand. (`withdraw` from offshore first.)")
            return
        await ctx.reply(embed=embed(f"🔑 {s.name} is yours", f"It earns {self.cash(shop_income(s, 1))}/hour in profit, "
                                    f"plus 10% of everything it sells. `{self.p(ctx)}dividends` to collect.",
                                    OK))

    def _mine(self, ctx, store: str) -> tuple[Store, dict] | None:
        s = find_store(store)
        row = self.db.econ_shop(ctx.guild.id, s.key) if s else None
        if s is None or row is None or row["owner_id"] != ctx.author.id:
            return None
        return s, row

    @property_group.command(name="upgrade", description="Invest in one of your subsidiaries (+50% profit per level)")
    @app_commands.describe(store="Which of your subsidiaries")
    async def property_upgrade(self, ctx: commands.Context, *, store: str) -> None:
        w = await self.eco._guard(ctx)
        if w is None:
            return
        found = self._mine(ctx, store)
        if found is None:
            await self.no(ctx, "Not yours", "You can only invest in subsidiaries you own.")
            return
        s, row = found
        if row["level"] >= MAX_LEVEL:
            await self.no(ctx, "Maxed out", f"{s.name} is already level {MAX_LEVEL}.")
            return
        cost = upgrade_cost(s, row["level"])
        if not self.db.econ_spend(ctx.guild.id, ctx.author.id, cost):
            await self.no(ctx, "Not enough SykeBucks", f"Investing in {s.name} costs {self.cash(cost)}.")
            return
        now = time.time()
        # lock in what the register earned at the old rate before the new rate kicks in
        self.db.econ_shop_update(ctx.guild.id, s.key, level=row["level"] + 1, invested=row["invested"] + cost,
                                 register=pending(row, s, now), collected_at=now)
        await ctx.reply(embed=embed(f"⭐ {s.name} → level {row['level'] + 1}",
                                    f"Now earns {self.cash(shop_income(s, row['level'] + 1))}/hour.", OK))

    @property_group.command(name="sell", description="Sell a subsidiary back to the company (60% of what you put in)")
    @app_commands.describe(store="Which of your subsidiaries")
    async def property_sell(self, ctx: commands.Context, *, store: str) -> None:
        w = await self.eco._guard(ctx)
        if w is None:
            return
        found = self._mine(ctx, store)
        if found is None:
            await self.no(ctx, "Not yours", "You can only sell subsidiaries you own.")
            return
        s, row = found
        value = int(row["invested"] * SELL_BACK) + pending(row, s, time.time())
        self.db.econ_shop_release(ctx.guild.id, s.key)
        self.db.econ_adjust(ctx.guild.id, ctx.author.id, cash=value)
        await ctx.reply(embed=embed("🏷️ Sold", f"{s.name} is back on the market. You got {self.cash(value)} "
                                    "(including its uncollected profit).", OK))

    @property_group.command(name="collect", description="Collect the profit of every subsidiary you own")
    async def property_collect(self, ctx: commands.Context) -> None:
        await self.cashup.callback(self, ctx)

    @commands.hybrid_command(name="cashup", with_app_command=False, aliases=["takings", "dividends"],
                             description="Collect your subsidiaries' profits")
    async def cashup(self, ctx: commands.Context) -> None:
        w = await self.eco._guard(ctx)
        if w is None:
            return
        now = time.time()
        lines, total = [], 0
        for key, row in self.db.econ_shops(ctx.guild.id).items():
            if row["owner_id"] != ctx.author.id:
                continue
            s = STORE_BY_KEY[key]
            amount = pending(row, s, now)
            self.db.econ_shop_update(ctx.guild.id, key, register=0, collected_at=now)
            total += amount
            lines.append(f"{s.name} · {self.cash(amount)}")
        if not lines:
            await self.no(ctx, "No subsidiaries", f"Buy one with `{self.p(ctx)}subsidiaries buy <name>`.")
            return
        self.db.econ_adjust(ctx.guild.id, ctx.author.id, cash=total)
        await ctx.reply(embed=embed("🧾 Dividends paid", "\n".join(lines) + f"\n\n**Total: {self.cash(total)}**", OK))


def help_lines(prefix: str) -> list[str]:
    return [
        f"`{prefix}store` / `{prefix}buy` / `{prefix}use` — the company store",
        f"`{prefix}fraud` / `{prefix}espionage` / `{prefix}takeover` — office crime (watch out for HR)",
        f"`{prefix}subsidiaries` — own a piece of SYKE Inc.",
    ]


class ButtonCtx:
    """Stands in for a command context when a button runs a command's code; every reply is private."""

    def __init__(self, interaction: discord.Interaction) -> None:
        self.interaction = interaction
        self.guild, self.author, self.channel = interaction.guild, interaction.user, interaction.channel

    async def reply(self, content=None, **kwargs):
        kwargs.pop("mention_author", None)
        kwargs["ephemeral"] = True
        if self.interaction.response.is_done():
            return await self.interaction.followup.send(content, **kwargs)
        return await self.interaction.response.send_message(content, **kwargs)

    send = reply


def shelf(store_key: str) -> list["Item"]:
    return [i for i in ITEMS if i.store == store_key]


class ShopMenu(discord.ui.LayoutView):
    """The company store as one card: every shop, then a shop's shelf with a Buy button beside each item."""

    def __init__(self, cog: "StripWorld", author_id: int, guild_id: int, prefix: str, store: str | None = None) -> None:
        super().__init__(timeout=300)
        self.cog, self.author_id, self.guild_id, self.p = cog, author_id, guild_id, prefix
        self.store = store
        self.message = None
        self.render()

    def render(self) -> None:
        self.clear_items()
        items = self._store_page() if self.store else self._front_page()
        self.add_item(panel(*items, controls(self._picker()), colour=BRAND))

    def _front_page(self) -> list:
        owned = self.cog.db.econ_shops(self.guild_id)
        rows = []
        for s in STORES:
            stock = shelf(s.key)
            if not stock:
                continue
            owner = owned.get(s.key)
            who = f" {DOT} owned by <@{owner['owner_id']}>" if owner else ""
            rows.append(f"**{s.name}** {DOT} {''.join(i.emoji for i in stock)} {DOT} from "
                        f"{min(i.price for i in stock):,}{who}")
        love = self.cog.bot.get_cog("Love")
        if love is not None and getattr(love, "chapel", None) is not None:
            rows.append(f"**💒 Little Chapel** {DOT} rings and gifts {DOT} `{self.p}shop chapel`")
        return [text("## 🏪 The company store\nPick a shop to look inside and buy straight off the shelf.\n"
                     + subtext(f"`{self.p}buy <item> <amount>` {DOT} `{self.p}use <item>` {DOT} "
                               f"`{self.p}liquidate <item>` {DOT} `{self.p}inventory`")),
                line(), text("\n".join(rows)), line(),
                text(subtext("Prices in SykeBucks · subsidiary owners get 10% of every sale"))]

    def _store_page(self) -> list:
        s = STORE_BY_KEY[self.store]
        owner = self.cog.db.econ_shops(self.guild_id).get(s.key)
        who = (f"Owned by <@{owner['owner_id']}>" if owner
               else f"For sale · {s.price:,} SykeBucks · `{self.p}subsidiaries buy {s.key}`")
        items: list = [text(f"-# 🏢 SYKE INC.\n## {s.name}\n*{s.blurb}*\n" + subtext(who)), line()]
        stock = shelf(s.key)
        for it in stock:
            buy = discord.ui.Button(label=f"{it.price:,}", emoji="🛒", style=discord.ButtonStyle.success,
                                    custom_id=f"shopbuy:{self.guild_id}:{it.key}")

            async def bought(interaction: discord.Interaction, key=it.key) -> None:
                await self.cog.buy_from_shelf(interaction, key)
            buy.callback = bought
            note = "works automatically" if it.passive else f"`{self.p}use {it.key}`"
            items.append(discord.ui.Section(text(f"{it.emoji} **{it.name}**\n-# {it.blurb} {DOT} {note}"),
                                            accessory=buy))
        if not stock:
            items.append(text("Nothing on the shelves — but you can own the place."))
        items += [line(), text(subtext(f"Buying more than one: `{self.p}buy <item> 5`"))]
        return items

    def _picker(self) -> discord.ui.Select:
        options = [discord.SelectOption(label="All shops", value="__all__", emoji="🏪", default=self.store is None)]
        for s in STORES:
            if shelf(s.key):
                options.append(discord.SelectOption(label=s.name[:100], value=s.key, description=s.blurb[:100],
                                                    default=s.key == self.store))
        select = discord.ui.Select(placeholder="🏪 Walk into a shop…", options=options)

        async def chosen(interaction: discord.Interaction) -> None:
            value = select.values[0]
            self.store = None if value == "__all__" else value
            self.render()
            await interaction.response.edit_message(view=self)
        select.callback = chosen
        return select

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if str((interaction.data or {}).get("custom_id", "")).startswith("shopbuy:"):
            return True            # anyone can buy off the shelf; only the opener walks between stores
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(f"Open your own with `{self.p}store`.", ephemeral=True)
            return False
        return True

    async def on_timeout(self) -> None:
        for item in self.walk_children():
            if isinstance(item, discord.ui.Select):
                item.disabled = True
        if self.message is not None:
            with contextlib.suppress(discord.HTTPException):
                await self.message.edit(view=self)
