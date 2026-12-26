"""SYKE Inc. — the server is a company, SYKE is its CEO, and everyone works for him.

Two currencies: **SykeBucks** (₷) you earn and spend, and **Credits** you play with in the company casino,
"Mandatory Fun". Departments and promotions live in `company.py`; this file has the wallet, payday, moonlighting,
the offshore account and the casino: the vending machine (slots), coin toss, the performance wheel (roulette),
Hi-Lo and a casino-accurate blackjack table played against the Board (see `cardgames.py` for the rules).

Every casino result is a custom-drawn image (`casino_art.py`) and SYKE uploads
its own emoji set (chips, cash, the vault…) as application emojis on startup,
falling back to standard emoji if Discord won't take them.

Bets come out of your Credits; if you're short, the Credit desk swaps the difference in
from your SykeBucks automatically (1:1, no fee) so a bet never fails just because you
forgot to buy Credits first. All money logic lives in plain functions up top, so
it's unit-tested — including a test proving every game keeps a house edge.

SYKE Inc. is open by default in every server; an admin can close it with `economy off`
(or from the dashboard).
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import logging
import math
import random
import re
import time
from datetime import datetime

import discord
from discord import app_commands
from discord.ext import commands

from . import casino_art as art
from .cardgames import Blackjack, HiLo, Shoe
from . import awareness
from .moderation import BRAND, OK, WARN, embed
from .style import GOLD as GOLD_RICH, controls, embed_layout, result_card as style_result_card

log = logging.getLogger("syke.economy")

# ── Currency & flavor ──────────────────────────────────────────────────────
CASH = "💵"
CHIP = "🪙"
BANK_EMOJI = "🏦"
CONFIG_KEY = "economy"          # per-guild config blob: {"open": bool, "happy_until": ts, "happy_mult": x}


def compact_pictures(storage, guild_id: int) -> bool:
    """True when the server wants SYKE Inc.'s pictures as low banners (on unless turned off on the dashboard)."""
    return bool(storage.get_config(guild_id, CONFIG_KEY).get("compact", True))


def seasonal_pictures(storage, guild_id: int) -> bool:
    """True when the server keeps December's decorations on SYKE Inc.'s pictures (on unless turned off)."""
    return bool(storage.get_config(guild_id, CONFIG_KEY).get("seasonal", True))


HOUSE_KEY = "strip_house"       # global owner settings, stored under guild id 0: {"banned": [...], "maintenance": bool}
HAPPY_MAX = 5.0

# Fallbacks for SYKE's own emoji set (used until/unless the custom ones upload).
EMOJI_FALLBACK = {"cash": CASH, "chip": CHIP, "bank": BANK_EMOJI, "coin": "🪙", "cards": "🃏",
                  "slots": "🎰", "roulette": "🎡", "crown": "👑", "dice": "🎲"}
EMOJI_PREFIX = "strip_"
# Emojis that were redrawn get a new name, so the new drawing uploads and the old one can go.
EMOJI_VERSIONS = {"cash": "3", "chip": "3", "bank": "3", "dept_mailroom": "2", "dept_breakroom": "2",
                  "dept_finance": "2", "dept_hr": "2", "dept_marketing": "2"}


def emoji_name(kind: str) -> str:
    return EMOJI_PREFIX + kind + EMOJI_VERSIONS.get(kind, "")

STARTING_CASH = 500             # granted once, on a player's first interaction

# Earning
DAILY_BASE = 250
DAILY_STREAK_STEP = 60          # extra per consecutive day
DAILY_STREAK_CAP = 10           # bonus stops growing past this many days
DAILY_COOLDOWN = 22 * 3600      # claimable a bit under 24h so timezones don't drift you out
STREAK_WINDOW = 48 * 3600       # claim within this of your last or the streak resets

WORK_COOLDOWN = 60 * 60
WORK_LOW, WORK_HIGH = 120, 340

HUSTLE_COOLDOWN = 20 * 60

PAY_TAX = 0.03                  # cut taken out of player-to-player transfers (a sink)
CONVERT_FEE = 0.0              # the cash cage is free: cash and chips swap 1:1

CHAT_REWARD = 3                 # trickle for being active
CHAT_COOLDOWN = 60

MIN_BET = 10
MAX_BET = 1_000_000

TABLE_TIMEOUT = 120             # seconds of inactivity before a blackjack hand auto-stands
HILO_TIMEOUT = 90

RULES_FOOTER = "6-deck shoe • Blackjack pays 3:2 • The Board stands on all 17s • Split any pair, 10s included"

# Things that happen on a shift (the department mini-games are in company.py).
WORK_JOBS = [
    "sat through a meeting that could have been an email",
    "renamed the same spreadsheet nine times",
    "pretended to understand the new org chart",
    "replied-all to the whole company by accident (twice)",
    "put a meeting in the calendar about scheduling meetings",
    "laughed at SYKE's joke in the elevator, loudly",
    "fixed the printer by threatening it",
    "updated a slide deck nobody will read",
    "stole a yogurt from the break room fridge and called it networking",
    "wrote 'circling back' in four emails before lunch",
]

HUSTLE_WINS = [
    "You sold your 'productivity course' to three interns for {amt}.",
    "You flipped office chairs from the storage room on Marketplace for {amt}.",
    "Your side-gig logo design for a dentist paid {amt}.",
    "You ghostwrote a LinkedIn post that went viral. {amt}.",
    "You ran the office fantasy league and kept the pot: {amt}.",
]
HUSTLE_FLOPS = [
    "You pitched your startup to a VC in the lift. He got off at floor 2. Nothing.",
    "Your Etsy shop got zero orders. Again.",
    "The client 'loved it' and paid in exposure.",
]
HUSTLE_BUSTS = [
    "HR caught you moonlighting on company Wi-Fi. Fined {amt}.",
    "You bought a 'business coaching' course. It was a PDF. Out {amt}.",
    "Your dropshipping store got chargebacks. Lost {amt}.",
]

# ── Slots ──────────────────────────────────────────────────────────────────
SLOT_SYMBOLS = ["🍒", "🔔", "🍋", "💎", "7️⃣", "🎰"]
SLOT_WEIGHTS = [34, 26, 24, 10, 4, 2]            # sum 100; rarer = richer
# Multipliers are the TOTAL returned on the bet (stake included); 0 means a loss.
SLOT_TRIPLE = {"🎰": 60, "7️⃣": 25, "💎": 12, "🔔": 7, "🍋": 5, "🍒": 5}
SLOT_TWO_CHERRY = 2

# ── Roulette (single-zero / European) ──────────────────────────────────────
ROULETTE_RED = {1, 3, 5, 7, 9, 12, 14, 16, 18, 19, 21, 23, 25, 27, 30, 32, 34, 36}
ROULETTE_OUTSIDE = ("red", "black", "even", "odd", "low", "high")
COINFLIP_MULT = 1.95


CURRENCY_NAME = {"cash": "SykeBucks", "chips": "Credits", "bank": "offshore"}


def currency_key(text: str) -> str:
    """'sykebucks', 'sb', 'cash' -> cash; 'credits', 'chips' -> chips; 'offshore', 'bank' -> bank."""
    t = (text or "").strip().lower()
    if t.startswith(("chip", "credit", "cred")):
        return "chips"
    if t.startswith(("bank", "offshore", "off")):
        return "bank"
    if t.startswith(("cash", "syke", "sb", "buck", "money")) or not t:
        return "cash"
    return t


def fmt(amount: int, emoji: str = CASH) -> str:
    """Pretty money, e.g. '💵 1,250'."""
    return f"{emoji} {int(amount):,}"


def daily_reward(streak: int) -> int:
    """Payout for a daily claim, where `streak` is the (new) consecutive-day count, 1-based."""
    steps = min(max(streak, 1) - 1, DAILY_STREAK_CAP)
    return DAILY_BASE + steps * DAILY_STREAK_STEP


def next_streak(last_at: float, now: float, streak: int) -> int:
    """The streak after a claim at `now`, given the previous claim time and streak."""
    if last_at and (now - last_at) <= STREAK_WINDOW:
        return max(1, streak) + 1
    return 1


def work_shift(rng: random.Random) -> tuple[str, int]:
    """A random themed shift: (what you did, how much you earned)."""
    return rng.choice(WORK_JOBS), rng.randint(WORK_LOW, WORK_HIGH)


def hustle(rng: random.Random, luck: float = 0.0, safe: bool = False) -> tuple[int, str]:
    """A risky earn: (delta, flavor). Delta can be negative on a bust, 0 on a flop.
    `luck` raises the win chance; `safe` turns a bust into a flop."""
    roll = rng.random()
    if roll < 0.55 + luck:
        amt = rng.randint(90, 280)
        return amt, rng.choice(HUSTLE_WINS).format(amt=fmt(amt))
    if safe or roll < 0.80 + luck / 2:
        return 0, rng.choice(HUSTLE_FLOPS)
    loss = rng.randint(40, 130)
    return -loss, rng.choice(HUSTLE_BUSTS).format(amt=fmt(loss))


def convert(amount: int, fee_rate: float = CONVERT_FEE) -> tuple[int, int]:
    """Credit desk conversion: returns (received, fee) for swapping `amount` of one currency
    for the other. The desk is free by default (fee 0); any fee rounds in the house's favor."""
    amount = max(0, int(amount))
    fee = math.ceil(amount * fee_rate)
    return max(0, amount - fee), fee


def slot_spin(rng: random.Random) -> list[str]:
    return rng.choices(SLOT_SYMBOLS, weights=SLOT_WEIGHTS, k=3)


def slot_multiplier(reels: list[str]) -> int:
    """Total-return multiplier for a set of reels (0 = loss)."""
    if reels[0] == reels[1] == reels[2]:
        return SLOT_TRIPLE.get(reels[0], 0)
    if reels.count("🍒") == 2:
        return SLOT_TWO_CHERRY
    return 0


def roulette_spin(rng: random.Random) -> int:
    return rng.randint(0, 36)


def roulette_multiplier(space: str, number: int) -> int:
    """Total-return multiplier for a bet on `space` given the winning `number` (0 = loss)."""
    space = space.strip().lower()
    if space.isdigit():
        return 36 if int(space) == number else 0
    if number == 0:
        return 0  # zero loses every outside bet — the house edge
    if space == "red":
        return 2 if number in ROULETTE_RED else 0
    if space == "black":
        return 2 if number not in ROULETTE_RED else 0
    if space == "even":
        return 2 if number % 2 == 0 else 0
    if space == "odd":
        return 2 if number % 2 == 1 else 0
    if space == "low":
        return 2 if 1 <= number <= 18 else 0
    if space == "high":
        return 2 if 19 <= number <= 36 else 0
    return 0


def valid_roulette_space(space: str) -> bool:
    space = (space or "").strip().lower()
    if space in ROULETTE_OUTSIDE:
        return True
    return space.isdigit() and 0 <= int(space) <= 36


def parse_amount(text: str, available: int) -> int | None:
    """Parse a bet/amount: a plain number, or all/max/half, or a k/m suffix. None if invalid."""
    if text is None:
        return None
    t = text.strip().lower().replace(",", "")
    if t in ("all", "max"):
        return available if available > 0 else None
    if t in ("half",):
        return available // 2 if available // 2 > 0 else None
    mult = 1
    if t.endswith("k"):
        mult, t = 1_000, t[:-1]
    elif t.endswith("m"):
        mult, t = 1_000_000, t[:-1]
    try:
        value = int(float(t) * mult)
    except ValueError:
        return None
    return value if value > 0 else None


async def render(fn, *args, filename: str, **kwargs) -> discord.File | None:
    """Render an image off the event loop. None (text-only fallback) if drawing fails."""
    try:
        data = await asyncio.to_thread(fn, *args, **kwargs)
    except Exception:
        log.exception("Casino art failed (%s); sending text only", getattr(fn, "__name__", fn))
        return None
    return discord.File(io.BytesIO(data), filename=filename)


class NotTheHouse(commands.CheckFailure):
    """Raised when someone who isn't a SYKE owner tries a House command."""


def house_only():
    """Only SYKE's owners (SYKE_OWNER_IDS) run the House."""
    async def predicate(ctx: commands.Context) -> bool:
        if ctx.author.id in ctx.bot.settings.owner_ids:
            return True
        raise NotTheHouse("Only SYKE's owners can run the House.")
    return commands.check(predicate)


# ── The cog ────────────────────────────────────────────────────────────────
class Economy(commands.Cog, name="Economy"):
    """SYKE Inc.: wallets, earning, the Credit desk, and the Mandatory Fun casino."""

    def __init__(self, bot) -> None:
        self.bot = bot
        self.rng = random.Random()
        self._chat_at: dict[tuple[int, int], float] = {}
        self.icons: dict[str, str] = dict(EMOJI_FALLBACK)
        self._emoji_task: asyncio.Task | None = None
        self.shoes: dict[int, Shoe] = {}                       # one blackjack shoe per server
        self.tables: dict[tuple[int, int], discord.ui.View] = {}  # live games by (guild, player)

    # -- custom emojis --
    def e(self, kind: str) -> str:
        return self.icons.get(kind) or EMOJI_FALLBACK.get(kind, "")

    def money(self, amount: int, kind: str = "cash") -> str:
        return f"{self.e(kind)} **{int(amount):,}**"

    def partial(self, kind: str) -> discord.PartialEmoji | str:
        value = self.e(kind)
        return discord.PartialEmoji.from_str(value) if value.startswith("<") else value

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        if self._emoji_task is None:
            self._emoji_task = asyncio.create_task(self.sync_emojis())

    async def sync_emojis(self) -> None:
        """Upload SYKE's economy emoji set (the casino's, the money and the departments) as application emojis,
        once; reused afterwards. A redrawn emoji uploads under its new name and the old drawing is deleted."""
        from . import company_icons
        kinds = tuple(art.EMOJI_NAMES) + tuple(k for k in company_icons.KINDS if k not in art.EMOJI_NAMES)
        try:
            existing = {e.name: e for e in await self.bot.fetch_application_emojis()}
            for kind in kinds:
                name = emoji_name(kind)
                emoji = existing.get(name)
                if emoji is None:
                    draw = company_icons.emoji if kind in company_icons.SHAPES else art.emoji_icon
                    data = await asyncio.to_thread(draw, kind)
                    emoji = await self.bot.create_application_emoji(name=name, image=data)
                    stale = re.compile(rf"{EMOJI_PREFIX}{kind}\d*")      # earlier drawings of the same emoji
                    for old_name, old in existing.items():
                        if old_name != name and stale.fullmatch(old_name):
                            with contextlib.suppress(Exception):
                                await old.delete()
                self.icons[kind] = str(emoji)
            log.info("Economy emojis ready (%d)", len(kinds))
        except Exception:
            log.warning("Couldn't sync the economy's custom emojis; using standard ones", exc_info=True)

    async def cog_unload(self) -> None:
        # Never strand chips on a table: refund anything still in play.
        for view in list(self.tables.values()):
            with contextlib.suppress(Exception):
                view.refund()
        self.tables.clear()
        if self._emoji_task is not None:
            self._emoji_task.cancel()

    # -- helpers --
    def _open(self, guild_id: int) -> bool:
        return bool(self.bot.storage.get_config(guild_id, CONFIG_KEY).get("open", True))   # on unless an admin turned it off

    def compact(self, guild_id: int) -> bool:
        """Draw the pictures as low banners (the default) instead of full size; servers switch it on the dashboard."""
        return compact_pictures(self.bot.storage, guild_id)

    def festive(self, guild_id: int) -> bool:
        """December's decorations (snow, and a Santa hat on the seal), unless the server turned them off."""
        if not seasonal_pictures(self.bot.storage, guild_id):
            return False
        try:
            tz_for = getattr(self.bot, "tz_for", None)
            return datetime.now(tz_for(guild_id) if tz_for else None).month == 12
        except Exception:
            return False

    def house(self) -> dict:
        """The owner's global settings (bans, casino maintenance)."""
        return self.bot.storage.get_config(0, HOUSE_KEY)

    def banned(self, user_id: int) -> bool:
        return user_id in (self.house().get("banned") or [])

    def happy(self, guild_id: int) -> float:
        """Earnings multiplier while a happy hour is running in this server (1.0 otherwise)."""
        cfg = self.bot.storage.get_config(guild_id, CONFIG_KEY)
        if cfg.get("happy_until", 0) > time.time():
            return float(cfg.get("happy_mult", 1.0))
        return 1.0

    def buffs(self, guild_id: int, user_id: int) -> dict[str, float]:
        return self.bot.storage.econ_buffs(guild_id, user_id, time.time())

    def work_boost(self, guild_id: int, user_id: int) -> float:
        """The pay boost from food and spa buffs (1.0 with none)."""
        from .stripworld import WORK_BUFFS
        boost = 1.0
        for buff in self.buffs(guild_id, user_id):
            boost *= WORK_BUFFS.get(buff, 1.0)
        return boost

    def starting_cash(self, guild_id: int) -> int:
        """What a new employee starts with here (an admin can change it in the dashboard)."""
        value = self.bot.storage.get_config(guild_id, CONFIG_KEY).get("start_cash")
        try:
            return max(0, min(1_000_000, int(STARTING_CASH if value is None else value)))
        except (TypeError, ValueError):
            return STARTING_CASH

    def audited(self, guild_id: int) -> float:
        """When a memo's audit unfreezes offshore accounts here (0 if they aren't frozen)."""
        until = float(self.bot.storage.get_config(guild_id, CONFIG_KEY).get("audit_until") or 0)
        return until if until > time.time() else 0.0

    def title_pay(self, w: dict) -> tuple[str, float]:
        from .company import title_for
        title = title_for(int(w.get("career_xp") or 0))
        return title.name, title.pay

    async def _unfrozen(self, ctx) -> bool:
        until = self.audited(ctx.guild.id)
        if until:
            await ctx.reply(embed=embed("🔍 Offshore accounts are frozen",
                                        f"The auditors are in. Deposits and withdrawals open again <t:{int(until)}:R>. "
                                        "Act natural.", WARN), ephemeral=True)
            return False
        return True

    async def _free(self, ctx, w: dict) -> bool:
        """Jailed players can't earn or gamble. Replies and returns False if they're locked up."""
        if w.get("jail_until", 0) > time.time():
            await ctx.reply(embed=embed("🗂️ You're in a meeting with HR",
                                        f"Out <t:{int(w['jail_until'])}:R>. Settle with `{self.p(ctx)}settle` "
                                        "(sign the NDA), or get a coworker to pay it.", WARN), ephemeral=True)
            return False
        return True

    async def _casino(self, ctx, w: dict) -> bool:
        """Shared gate for casino games: casino not under maintenance, player not jailed."""
        if self.house().get("maintenance"):
            await ctx.reply(embed=embed("🚧 Mandatory Fun is closed",
                                        "The casino is being redecorated. Work still pays — back soon.", WARN),
                            ephemeral=True)
            return False
        return await self._free(ctx, w)

    def p(self, ctx) -> str:
        return self.bot.display_prefix(ctx.guild.id)

    def casino_embed(self, title: str, body: str, colour, image: discord.File | None = None) -> discord.Embed:
        e = embed(title, body, colour)
        e.set_author(name="SYKE INC.  •  MANDATORY FUN")
        if image is not None:
            e.set_image(url=f"attachment://{image.filename}")
        return e

    async def send(self, ctx, e: discord.Embed, image: discord.File | None = None, view=None):
        """Post a result as a card: heading, the art, the text, and a table's buttons inside it."""
        if isinstance(view, TableView):
            view.compose(e)
            card = view
        else:
            card = result_card(e)
        kwargs = {"view": card}
        if image is not None:
            kwargs["file"] = image
        return await ctx.reply(**kwargs)

    async def _guard(self, ctx) -> dict | None:
        """Shared entry for player commands: ensures SYKE Inc. is open and returns the caller's
        wallet (seeding starting cash on first touch). Replies and returns None if closed."""
        if ctx.guild is None:
            await ctx.reply(embed=embed("Servers only", "SYKE Inc. only runs inside a server.",
                                        WARN), ephemeral=True)
            return None
        if not self._open(ctx.guild.id):
            await ctx.reply(embed=embed("🏢 SYKE Inc. is closed here",
                                        f"The office is dark. An admin can open it with "
                                        f"`{self.p(ctx)}economy on`.", WARN), ephemeral=True)
            return None
        if self.banned(ctx.author.id):
            await ctx.reply(embed=embed("🚫 You've been terminated",
                                        "The Board has fired you from SYKE Inc. Security will see you out.", WARN),
                            ephemeral=True)
            return None
        return self.bot.storage.econ_touch(ctx.guild.id, ctx.author.id, self.starting_cash(ctx.guild.id))

    def _net(self, w: dict) -> int:
        return w["cash"] + w["bank"] + w["chips"]

    async def _place_bet(self, ctx, w: dict, text: str) -> tuple[int, int] | None:
        """Validate and take a bet from chips (topped up from cash at the free cage).
        Returns (bet, cash_converted) — or replies with the problem and returns None."""
        bankroll = w["chips"] + w["cash"]
        value = parse_amount(text, min(bankroll, MAX_BET))
        problem = None
        if value is None:
            problem = (f"Bet a number of Credits — like `{self.p(ctx)}slots 100` — or `all` / `half`."
                       if bankroll else "You're broke! Collect `payday` or work a `shift` first.")
        elif value < MIN_BET:
            problem = f"The minimum bet is {self.money(MIN_BET, 'chip')}."
        elif value > MAX_BET:
            problem = f"The table limit is {self.money(MAX_BET, 'chip')}."
        elif value > bankroll:
            problem = (f"You've only got {self.money(w['chips'], 'chip')} Credits and {self.money(w['cash'])} "
                       f"SykeBucks on you.")
        if problem is None:
            staked = self.bot.storage.econ_stake(ctx.guild.id, ctx.author.id, value)
            if staked is None:
                problem = "You can't cover that bet right now."
            else:
                return value, staked[1]
        await ctx.reply(embed=embed("Bad bet", problem, WARN), ephemeral=True)
        return None

    def _cage_note(self, converted: int) -> str:
        return (f"\n*The Credit desk swapped {self.money(converted)} SykeBucks into Credits for this bet — no fee.*"
                if converted else "")

    def _pay(self, guild_id: int, user_id: int, chips: int) -> dict:
        if chips >= awareness.BIG_WIN:                      # SYKE notices the big ones
            guild = self.bot.get_guild(guild_id)
            member = guild.get_member(user_id) if guild is not None else None
            if member is not None:
                awareness.note(self.bot, guild_id, f"{member.display_name} just cashed out {chips:,} Credits "
                                                   "at the company casino")
        return self.bot.storage.econ_adjust(guild_id, user_id, chips=chips)

    # -- balance --
    @commands.hybrid_command(name="balance", with_app_command=False, aliases=["bal", "wallet", "badge", "payslip"],
                             description="Your employee badge: SykeBucks, Credits, offshore and net worth")
    @app_commands.describe(member="Whose badge to check (defaults to you)")
    async def balance(self, ctx: commands.Context, member: discord.Member | None = None) -> None:
        w = await self._guard(ctx)
        if w is None:
            return
        who = member or ctx.author
        if member is not None and not member.bot:
            w = self.bot.storage.econ_wallet(ctx.guild.id, member.id)
        rank = self.bot.storage.econ_rank(ctx.guild.id, who.id)
        avatar = None
        with contextlib.suppress(Exception):
            asset = who.display_avatar.with_size(256)
            avatar = await asyncio.wait_for(asset.read(), timeout=4)
        title, _ = self.title_pay(w)
        from .company import title_index
        rank_index = title_index(int(w.get("career_xp") or 0))
        company = self.bot.get_cog("Company")
        dept, wins = "Mailroom", 0
        if company is not None:
            from .company import DEPARTMENTS
            dept = DEPARTMENTS[company.department_of(ctx.guild.id, who.id)].name
            wins = int((company.cfg(ctx.guild.id).get("eotm_wins") or {}).get(str(who.id), 0))
        from . import company_art
        image = await render(company_art.badge_card, name=who.display_name, title=title, department=dept,
                             cash=w["cash"], chips=w["chips"], bank=w["bank"], rank=rank,
                             employee_no=int(f"{ctx.guild.id % 10**4}{who.id % 10**6}"), avatar=avatar,
                             compact=self.compact(ctx.guild.id), festive=self.festive(ctx.guild.id),
                             title_rank=rank_index, streak=w["streak"], eotm=wins, filename="employee-badge.png")
        tier = art.tier_for(self._net(w))[0].title()
        body = (f"**{title}** · {dept}" + (f" · 🏆 ×{wins}" if wins else "") + "\n"
                f"{self.money(w['cash'])} SykeBucks · {self.money(w['chips'], 'chip')} Credits · "
                f"{self.money(w['bank'], 'bank')} offshore\nNet worth {self.money(self._net(w))} · **{tier}** clearance")
        e = embed(f"{who.display_name}'s employee badge", body, BRAND)
        if image is not None:
            e.set_image(url=f"attachment://{image.filename}")
        await self.send(ctx, e, image)

    # -- daily --
    @commands.hybrid_command(name="daily", with_app_command=False, aliases=["payday", "salary"],
                             description="Payday: collect your daily pay (it grows with your title and streak)")
    async def daily(self, ctx: commands.Context) -> None:
        w = await self._guard(ctx)
        if w is None:
            return
        now = time.time()
        waited = now - w["daily_at"]
        if w["daily_at"] and waited < DAILY_COOLDOWN:
            ready = int(w["daily_at"] + DAILY_COOLDOWN)
            await ctx.reply(embed=embed("Already claimed",
                                        f"Come back <t:{ready}:R>.", WARN), ephemeral=True)
            return
        streak = next_streak(w["daily_at"], now, w["streak"])
        title, pay = self.title_pay(w)
        bonus = self.happy(ctx.guild.id)
        base = daily_reward(streak)
        amount = int(base * pay * bonus)
        self.bot.storage.econ_adjust(ctx.guild.id, ctx.author.id, cash=amount,
                                     daily_at=now, streak=streak)
        body = f"Payroll sent you {self.money(amount)}" + (f" ({title} pay ×{pay:g})." if pay > 1 else ".")
        lost = int(w["streak"]) if streak == 1 and w["daily_at"] else 0
        if lost >= 2:
            missed = daily_reward(min(lost + 1, DAILY_STREAK_CAP + 1)) - daily_reward(1)
            body += (f"\n💔 **You lost your {lost}-day streak.** That's {self.money(missed)} less than you'd have "
                     f"got today. Back to day 1.")
        elif streak > 1:
            body += f"\n🔥 **{streak}-day streak** — keep it going for bigger payouts."
        ready = int(now + DAILY_COOLDOWN)
        body += f"\nNext payday <t:{ready}:R> · collect within 2 days or the streak resets."
        e = embed(f"{self.e('cash')} Payday", body, OK)
        from . import company_art
        image = await render(company_art.payslip, name=ctx.author.display_name, title=title,
                             employee_no=int(f"{ctx.guild.id % 10**4}{ctx.author.id % 10**6}"),
                             compact=self.compact(ctx.guild.id), festive=self.festive(ctx.guild.id),
                             base=DAILY_BASE, streak=streak, streak_pay=base - DAILY_BASE, title_mult=pay,
                             bonus_mult=bonus, net=amount, when=datetime.now(self.bot.tz_for(ctx.guild.id)),
                             filename="payslip.png")
        if image is not None:
            e.set_image(url=f"attachment://{image.filename}")
        await self.send(ctx, e, image)

    # -- work --
    @commands.hybrid_command(name="work", with_app_command=False, aliases=["shift", "grindstone"],
                             description="Put in a quick shift at the office for SykeBucks (pays more as you get promoted)")
    async def work(self, ctx: commands.Context) -> None:
        w = await self._guard(ctx)
        if w is None or not await self._free(ctx, w):
            return
        now = time.time()
        if w["work_at"] and now - w["work_at"] < WORK_COOLDOWN:
            ready = int(w["work_at"] + WORK_COOLDOWN)
            await ctx.reply(embed=embed("On the clock already",
                                        f"You're beat. Next shift <t:{ready}:R>.", WARN),
                            ephemeral=True)
            return
        did, base = work_shift(self.rng)
        title, pay = self.title_pay(w)
        boost = self.happy(ctx.guild.id) * self.work_boost(ctx.guild.id, ctx.author.id)
        amount = int(base * pay * boost)
        self.bot.storage.econ_adjust(ctx.guild.id, ctx.author.id, cash=amount, work_at=now)
        company = self.bot.get_cog("Company")
        promoted = None
        if company is not None:
            from .company import WORK_XP
            _, promoted = company.gain(ctx.guild.id, ctx.author.id, WORK_XP)
        extra = f" *(×{boost * pay:.2f}: {title} pay" + (" and boosts)*" if boost > 1 else ")*") if boost * pay > 1 else ""
        card = embed("Shift done 🧾", f"You {did} and earned {self.money(amount)}.{extra}", OK)
        cards, files = [card], []
        if promoted is not None:
            card.add_field(name="🎉 Promoted", value=company.promotion_note(promoted, self.p(ctx)), inline=False)
            cert = await company.certificate(ctx.guild.id, ctx.author.display_name, promoted)
            if cert is not None:
                cards.append(cert[0])
                files.append(cert[1])
        from .shifts import message_parts
        await ctx.reply(**message_parts(cards), **({"files": files} if files else {}))

    # -- hustle --
    @commands.hybrid_command(name="hustle", with_app_command=False, aliases=["grind", "moonlight", "sidegig"],
                             description="Moonlight on a side gig — could pay off, could get you fined")
    async def hustle_cmd(self, ctx: commands.Context) -> None:
        w = await self._guard(ctx)
        if w is None or not await self._free(ctx, w):
            return
        now = time.time()
        buffs = self.buffs(ctx.guild.id, ctx.author.id)
        cooldown = HUSTLE_COOLDOWN / (2 if "chill" in buffs else 1)
        if w["hustle_at"] and now - w["hustle_at"] < cooldown:
            ready = int(w["hustle_at"] + cooldown)
            await ctx.reply(embed=embed("HR is watching",
                                        f"Keep your head down. Moonlight again <t:{ready}:R>.", WARN),
                            ephemeral=True)
            return
        delta, flavor = hustle(self.rng, luck=0.15 if "lucky" in buffs else 0.0, safe="foresight" in buffs)
        if delta > 0:
            delta = int(delta * self.happy(ctx.guild.id))
        self.bot.storage.econ_adjust(ctx.guild.id, ctx.author.id, cash=delta, hustle_at=now)
        colour = OK if delta > 0 else WARN
        await ctx.reply(embed=embed("🌙 Moonlighting", flavor.replace(CASH, self.e("cash")), colour))

    # -- pay --
    @commands.hybrid_command(name="pay", with_app_command=False, aliases=["give", "wire"],
                             description="Wire SykeBucks to a coworker (small processing fee)")
    @app_commands.describe(member="Who to pay", amount="How much (a number, or 'all'/'half')")
    async def pay(self, ctx: commands.Context, member: discord.Member, amount: str) -> None:
        w = await self._guard(ctx)
        if w is None:
            return
        if member.bot or member.id == ctx.author.id:
            await ctx.reply(embed=embed("Can't pay that", "Pick another (human) member.", WARN),
                            ephemeral=True)
            return
        value = parse_amount(amount, w["cash"])
        if value is None or value <= 0:
            await ctx.reply(embed=embed("How much?", "Give a number, like `pay @user 500`.", WARN),
                            ephemeral=True)
            return
        if value > w["cash"]:
            await ctx.reply(embed=embed("Not enough SykeBucks", f"You only have {self.money(w['cash'])}.", WARN),
                            ephemeral=True)
            return
        tax = math.ceil(value * PAY_TAX)
        self.bot.storage.econ_touch(ctx.guild.id, member.id, STARTING_CASH)
        if not self.bot.storage.econ_transfer(ctx.guild.id, ctx.author.id, member.id, value, tax):
            await ctx.reply(embed=embed("Not enough SykeBucks", f"You only have {self.money(w['cash'])}.", WARN),
                            ephemeral=True)
            return
        await ctx.reply(embed=embed(f"{self.e('cash')} Wire sent",
                                    f"{ctx.author.mention} → {member.mention}: {self.money(value - tax)} "
                                    f"(after a {self.money(tax)} processing fee).", OK))

    # -- bank --
    @commands.hybrid_command(name="deposit", with_app_command=False, aliases=["dep", "offshore"],
                             description="Hide SykeBucks in your offshore account (safe from expense fraud)")
    @app_commands.describe(amount="How much (a number, or 'all'/'half')")
    async def deposit(self, ctx: commands.Context, amount: str) -> None:
        w = await self._guard(ctx)
        if w is None or not await self._unfrozen(ctx):
            return
        value = parse_amount(amount, w["cash"])
        if value is None or value <= 0 or value > w["cash"]:
            await ctx.reply(embed=embed("Can't move that", f"You have {self.money(w['cash'])} on hand.",
                                        WARN), ephemeral=True)
            return
        self.bot.storage.econ_adjust(ctx.guild.id, ctx.author.id, cash=-value, bank=value)
        await ctx.reply(embed=embed(f"{self.e('bank')} Moved offshore", f"{self.money(value)} is in your offshore "
                                    "account. Nobody can file expenses against it.", OK))

    @commands.hybrid_command(name="withdraw", with_app_command=False, aliases=["wd"],
                             description="Bring SykeBucks back from your offshore account")
    @app_commands.describe(amount="How much (a number, or 'all'/'half')")
    async def withdraw(self, ctx: commands.Context, amount: str) -> None:
        w = await self._guard(ctx)
        if w is None or not await self._unfrozen(ctx):
            return
        value = parse_amount(amount, w["bank"])
        if value is None or value <= 0 or value > w["bank"]:
            await ctx.reply(embed=embed("Can't withdraw that", f"You have {self.money(w['bank'], 'bank')} "
                                        "offshore.", WARN), ephemeral=True)
            return
        self.bot.storage.econ_adjust(ctx.guild.id, ctx.author.id, cash=value, bank=-value)
        await ctx.reply(embed=embed(f"{self.e('cash')} Brought home", f"Took {self.money(value)} back onshore.", OK))

    # -- the cash cage: cash <-> chips, free --
    @commands.hybrid_command(name="chips", with_app_command=False, aliases=["cage", "buychips", "credits"],
                             description="The Credit desk: swap SykeBucks for casino Credits (free) — e.g. credits 500")
    @app_commands.describe(action="SykeBucks to swap for Credits — or 'buy'/'cash' then an amount",
                           amount="The amount, when you picked buy or cash")
    async def chips(self, ctx: commands.Context, action: str | None = None, amount: str | None = None) -> None:
        w = await self._guard(ctx)
        if w is None:
            return
        act = (action or "").strip().lower()
        if not act:
            p = self.p(ctx)
            await ctx.reply(embed=embed(f"{self.e('chip')} The Credit desk",
                                        f"You hold {self.money(w['cash'])} SykeBucks and "
                                        f"{self.money(w['chips'], 'chip')} Credits.\n\n"
                                        f"`{p}credits 500` — swap SykeBucks for Credits\n"
                                        f"`{p}cashout 500` — swap Credits back to SykeBucks\n\n"
                                        "The desk is **free** — 1 SykeBuck = 1 Credit, both ways. You don't even "
                                        "need to stop here: any bet tops itself up from your SykeBucks.", BRAND))
            return
        if act in ("cash", "sell", "out", "cashout"):
            await self._cash_out(ctx, w, amount or "all")
            return
        text = amount if act in ("buy", "in") else action
        value = parse_amount(text or "", w["cash"])
        if value is None or value > w["cash"]:
            await ctx.reply(embed=embed("Can't swap that", f"You have {self.money(w['cash'])} SykeBucks.", WARN),
                            ephemeral=True)
            return
        got, _ = convert(value)
        self.bot.storage.econ_adjust(ctx.guild.id, ctx.author.id, cash=-value, chips=got)
        await ctx.reply(embed=embed(f"{self.e('chip')} Credits bought",
                                    f"{self.money(value)} SykeBucks → {self.money(got, 'chip')} Credits. No fee.", OK))

    @commands.hybrid_command(name="cashout", with_app_command=False, aliases=["cashin"],
                             description="Swap your Credits back into SykeBucks (free)")
    @app_commands.describe(amount="How many Credits (a number, or 'all'/'half'; default all)")
    async def cashout(self, ctx: commands.Context, amount: str = "all") -> None:
        w = await self._guard(ctx)
        if w is None:
            return
        await self._cash_out(ctx, w, amount)

    async def _cash_out(self, ctx, w: dict, text: str) -> None:
        value = parse_amount(text, w["chips"])
        if value is None or value > w["chips"]:
            await ctx.reply(embed=embed("Nothing to cash out", f"You have {self.money(w['chips'], 'chip')} Credits.",
                                        WARN), ephemeral=True)
            return
        got, _ = convert(value)
        self.bot.storage.econ_adjust(ctx.guild.id, ctx.author.id, chips=-value, cash=got)
        await ctx.reply(embed=embed(f"{self.e('cash')} Cashed out",
                                    f"{self.money(value, 'chip')} Credits → {self.money(got)} SykeBucks. No fee.", OK))

    # -- casino: quick games --
    @commands.hybrid_command(name="slots", with_app_command=False, aliases=["slot", "vending"],
                             description="The break room vending machine: three of a kind pays")
    @app_commands.describe(bet="How many Credits to bet (number, or 'all'/'half')")
    async def slots(self, ctx: commands.Context, bet: str) -> None:
        w = await self._guard(ctx)
        if w is None or not await self._casino(ctx, w):
            return
        placed = await self._place_bet(ctx, w, bet)
        if placed is None:
            return
        value, converted = placed
        reels = slot_spin(self.rng)
        mult = slot_multiplier(reels)
        won = value * mult
        after = self._pay(ctx.guild.id, ctx.author.id, won)
        image = await render(art.slots_machine, reels, bet=value, won=won, multiplier=mult,
                             compact=self.compact(ctx.guild.id), filename="slots.png")
        line = " ".join(reels)
        if won > value:
            body, colour = f"{line}  —  **×{mult}**! You win {self.money(won - value, 'chip')}.", OK
        elif won == value:
            body, colour = f"{line}  —  push, your {self.money(value, 'chip')} comes back.", BRAND
        else:
            body, colour = f"{line}  —  the machine ate your {self.money(value, 'chip')}.", WARN
        body += f"\nCredits: {self.money(after['chips'], 'chip')}{self._cage_note(converted)}"
        await self.send(ctx, self.casino_embed(f"{self.e('slots')} Vending machine", body, colour, image), image)

    @commands.hybrid_command(name="flip", with_app_command=False, aliases=["coinflip", "cf", "toss", "cointoss"],
                             description="Coin toss for the corner office — heads or tails (pays 1.95×)")
    @app_commands.describe(side="heads or tails", bet="How many Credits to bet")
    async def flip(self, ctx: commands.Context, side: str, bet: str) -> None:
        w = await self._guard(ctx)
        if w is None or not await self._casino(ctx, w):
            return
        pick = side.strip().lower()
        if pick in ("h", "head", "heads"):
            pick = "heads"
        elif pick in ("t", "tail", "tails"):
            pick = "tails"
        else:
            await ctx.reply(embed=embed("Heads or tails?", f"Try `{self.p(ctx)}flip heads 100`.", WARN),
                            ephemeral=True)
            return
        placed = await self._place_bet(ctx, w, bet)
        if placed is None:
            return
        value, converted = placed
        result = self.rng.choice(["heads", "tails"])
        won = int(value * COINFLIP_MULT) if result == pick else 0
        after = self._pay(ctx.guild.id, ctx.author.id, won)
        image = await render(art.coin_flip, result, pick=pick, bet=value, won=won,
                             compact=self.compact(ctx.guild.id), filename="coinflip.png")
        if won:
            body, colour = f"**{result.title()}** — you called it, up {self.money(won - value, 'chip')}.", OK
        else:
            body, colour = f"**{result.title()}** — wrong call, down {self.money(value, 'chip')}.", WARN
        body += f"\nCredits: {self.money(after['chips'], 'chip')}{self._cage_note(converted)}"
        await self.send(ctx, self.casino_embed(f"{self.e('coin')} Coin toss", body, colour, image), image)

    @commands.hybrid_command(name="roulette", with_app_command=False, aliases=["roul", "wheel"],
                             description="The performance wheel: a number (0-36) or red/black/even/odd/low/high")
    @app_commands.describe(space="A number 0-36, or red/black/even/odd/low/high", bet="Credits to bet")
    async def roulette(self, ctx: commands.Context, space: str, bet: str) -> None:
        w = await self._guard(ctx)
        if w is None or not await self._casino(ctx, w):
            return
        if not valid_roulette_space(space):
            await ctx.reply(embed=embed("Pick a space",
                                        "Bet a number `0`-`36`, or `red`/`black`/`even`/`odd`/`low`/`high`.",
                                        WARN), ephemeral=True)
            return
        placed = await self._place_bet(ctx, w, bet)
        if placed is None:
            return
        value, converted = placed
        number = roulette_spin(self.rng)
        mult = roulette_multiplier(space, number)
        won = value * mult
        after = self._pay(ctx.guild.id, ctx.author.id, won)
        image = await render(art.roulette_wheel, number, space=space.strip().lower(), bet=value, won=won,
                             red=ROULETTE_RED, compact=self.compact(ctx.guild.id), filename="roulette.png")
        colour_name = "red" if number in ROULETTE_RED else ("green" if number == 0 else "black")
        head = f"The ball lands on **{number} {colour_name}**."
        if won > value:
            body, tone = f"{head} You win {self.money(won - value, 'chip')} (×{mult}).", OK
        else:
            body, tone = f"{head} Down {self.money(value, 'chip')}.", WARN
        body += f"\nCredits: {self.money(after['chips'], 'chip')}{self._cage_note(converted)}"
        await self.send(ctx, self.casino_embed(f"{self.e('roulette')} Performance wheel", body, tone, image), image)

    # -- casino: blackjack --
    def _busy(self, ctx) -> bool:
        return (ctx.guild.id, ctx.author.id) in self.tables

    async def _already_playing(self, ctx) -> None:
        await ctx.reply(embed=embed("You're already at a table",
                                    "Finish the hand you're playing first.", WARN), ephemeral=True)

    def shoe_for(self, guild_id: int) -> tuple[Shoe, bool]:
        """The server's shoe, reshuffled between rounds once the cut card has come out."""
        shoe = self.shoes.get(guild_id)
        if shoe is None:
            shoe = self.shoes[guild_id] = Shoe(rng=self.rng)
            return shoe, True
        if shoe.needs_shuffle:
            shoe.shuffle()
            return shoe, True
        return shoe, False

    @commands.hybrid_command(name="blackjack", with_app_command=False, aliases=["bj", "21"],
                             description="Blackjack against the Board — real casino rules")
    @app_commands.describe(bet="How many Credits to bet (number, or 'all'/'half')")
    async def blackjack(self, ctx: commands.Context, bet: str) -> None:
        w = await self._guard(ctx)
        if w is None or not await self._casino(ctx, w):
            return
        if self._busy(ctx):
            await self._already_playing(ctx)
            return
        placed = await self._place_bet(ctx, w, bet)
        if placed is None:
            return
        value, converted = placed
        view = BlackjackView(self, ctx.guild.id, ctx.author, value)
        self.tables[(ctx.guild.id, ctx.author.id)] = view   # before dealing: a natural settles (and frees it)
        view.start_round(converted)
        e, image = await view.frame()
        view.message = await self.send(ctx, e, image, view)

    # -- casino: hi-lo --
    @commands.hybrid_command(name="hilo", with_app_command=False, aliases=["hl", "higherlower", "stocktip"],
                             description="Higher or lower? Build a multiplier, cash out before you miss")
    @app_commands.describe(bet="How many Credits to bet (number, or 'all'/'half')")
    async def hilo(self, ctx: commands.Context, bet: str) -> None:
        w = await self._guard(ctx)
        if w is None or not await self._casino(ctx, w):
            return
        if self._busy(ctx):
            await self._already_playing(ctx)
            return
        placed = await self._place_bet(ctx, w, bet)
        if placed is None:
            return
        value, converted = placed
        view = HiLoView(self, ctx.guild.id, ctx.author, HiLo(value, self.rng), converted)
        self.tables[(ctx.guild.id, ctx.author.id)] = view
        e, image = await view.frame()
        view.message = await self.send(ctx, e, image, view)

    # -- leaderboard --
    @commands.hybrid_command(name="rich", with_app_command=False,
                             aliases=["baltop", "richest", "syke500", "top500"],
                             description="The SYKE 500: the richest people at SYKE Inc.")
    async def rich(self, ctx: commands.Context) -> None:
        w = await self._guard(ctx)
        if w is None:
            return
        top = self.bot.storage.econ_top(ctx.guild.id, 15)
        if not top:
            await ctx.reply(embed=embed("The SYKE 500",
                                        "Nobody's got a SykeBuck yet. Collect `payday` to get started.", BRAND))
            return
        medals = ["🥇", "🥈", "🥉"]
        lines = []
        for i, row in enumerate(top):
            tag = medals[i] if i < 3 else f"`#{i + 1}`"
            tier = art.tier_for(row["net"])[0].title()
            lines.append(f"{tag} <@{row['user_id']}> — {self.money(row['net'])} · {tier}")
        e = embed(f"{self.e('crown')} The SYKE 500", "\n".join(lines), GOLD_RICH)
        e.set_author(name="SYKE INC.")
        e.set_footer(text=f"Net worth = SykeBucks + Credits + offshore · `{self.p(ctx)}badge` for your badge")
        image = await self.cover(ctx.guild, top[:10])
        if image is not None:
            e.set_image(url=f"attachment://{image.filename}")
        await self.send(ctx, e, image)

    async def cover(self, guild, top: list[dict]) -> discord.File | None:
        """The SYKE 500 as a magazine cover starring the richest employee (and, as a banner, the top ten)."""
        from . import company_pictures
        compact = self.compact(guild.id)
        get_member = getattr(guild, "get_member", None) or (lambda _: None)
        members = [get_member(int(row["user_id"])) for row in top]
        company = self.bot.get_cog("Company")
        wanted = [m for i, m in enumerate(members) if m is not None and (compact or i == 0)]
        pictures: dict[int, bytes | None] = {}
        if company is not None and wanted:
            sizes = [1024 if not compact and m is members[0] else 256 if m is members[0] else 64 for m in wanted]
            got = await asyncio.gather(*(company.avatars([m], size) for m, size in zip(wanted, sizes)))
            pictures = {m.id: data[0] for m, data in zip(wanted, got)}
        entries = [{"name": m.display_name if m is not None else "A former employee", "net": row["net"],
                    "avatar": pictures.get(m.id) if m is not None else None,
                    "tier": art.tier_for(row["net"])[0].title()} for m, row in zip(members, top)]
        tz_for = getattr(self.bot, "tz_for", None)
        return await render(company_pictures.rich_cover, entries, when=datetime.now(tz_for(guild.id) if tz_for else None),
                            compact=compact, festive=self.festive(guild.id), filename="syke-500.png")

    # -- admin --
    @commands.hybrid_group(name="economy", fallback="status", case_insensitive=True,
                           description="Admins: open or close SYKE Inc. and manage wallets")
    @app_commands.default_permissions(administrator=True)
    @house_only()
    async def economy(self, ctx: commands.Context) -> None:
        state = "**open** 🟢" if self._open(ctx.guild.id) else "**closed** 🔴"
        circ = self.bot.storage.econ_circulation(ctx.guild.id)
        await ctx.reply(embed=embed(f"🏢 SYKE Inc. — {state}",
                                    f"{circ['players']} employees · {self.money(circ['cash'])} SykeBucks · "
                                    f"{self.money(circ['chips'], 'chip')} Credits · "
                                    f"{self.money(circ['bank'], 'bank')} offshore\n\n"
                                    f"`{self.p(ctx)}economy on` / `off` · `give` · `take` · `reset`", BRAND),
                        ephemeral=True)

    @economy.command(name="on", aliases=["open"], description="Open SYKE Inc. in this server")
    @house_only()
    async def economy_on(self, ctx: commands.Context) -> None:
        self.bot.storage.update_config(ctx.guild.id, CONFIG_KEY, open=True)
        p = self.p(ctx)
        await ctx.reply(embed=embed("🏢 SYKE Inc. is open for business",
                                    f"Everyone's hired, starting on {self.money(STARTING_CASH)}.\n"
                                    f"**Earn** `{p}payday` `{p}shift` `{p}moonlight` · **Career** `{p}career` "
                                    f"`{p}review` · **Casino** `{p}blackjack` `{p}roulette` `{p}slots` `{p}hilo`\n"
                                    f"**Store** `{p}store` · **Crime** `{p}espionage` `{p}fraud` `{p}takeover` · "
                                    f"**Subsidiaries** `{p}subsidiaries` — own a piece of the company.", OK))

    @economy.command(name="off", aliases=["close"], description="Close SYKE Inc. (balances are kept)")
    @house_only()
    async def economy_off(self, ctx: commands.Context) -> None:
        self.bot.storage.update_config(ctx.guild.id, CONFIG_KEY, open=False)
        await ctx.reply(embed=embed("🏢 SYKE Inc. is closed",
                                    "Commands are off, but everyone's balances are safe for when you reopen.",
                                    WARN))

    @economy.command(name="give", description="Add funds to a member's wallet")
    @app_commands.describe(member="Who", amount="How much", currency="sykebucks (default), credits or offshore")
    @house_only()
    async def economy_give(self, ctx: commands.Context, member: discord.Member, amount: int,
                           currency: str = "sykebucks") -> None:
        cur = currency_key(currency)
        if cur not in ("cash", "chips", "bank") or amount == 0:
            await ctx.reply(embed=embed("Check that", "Currency is `sykebucks`, `credits` or `offshore`, "
                                        "and amount can't be 0.", WARN), ephemeral=True)
            return
        self.bot.storage.econ_touch(ctx.guild.id, member.id, STARTING_CASH)
        self.bot.storage.econ_adjust(ctx.guild.id, member.id, **{cur: amount})
        verb = "Gave" if amount > 0 else "Took"
        kind = {"cash": "cash", "chips": "chip", "bank": "bank"}[cur]
        await ctx.reply(embed=embed("Done", f"{verb} {member.mention} {self.money(abs(amount), kind)} {CURRENCY_NAME[cur]}.", OK))

    @economy.command(name="take", description="Remove funds from a member's wallet")
    @app_commands.describe(member="Who", amount="How much", currency="sykebucks (default), credits or offshore")
    @house_only()
    async def economy_take(self, ctx: commands.Context, member: discord.Member, amount: int,
                           currency: str = "sykebucks") -> None:
        await self.economy_give(ctx, member, -abs(amount), currency)

    @economy.command(name="reset", description="Wipe a member's wallet (or 'all' for the whole server)")
    @app_commands.describe(member="Who to reset — omit and pass target 'all' to wipe everyone")
    @house_only()
    async def economy_reset(self, ctx: commands.Context, member: discord.Member | None = None,
                            target: str = "") -> None:
        if member is None and target.strip().lower() == "all":
            n = self.bot.storage.econ_reset_guild(ctx.guild.id)
            await ctx.reply(embed=embed("Wiped", f"Cleared {n} wallet(s) at SYKE Inc.", WARN))
            return
        if member is None:
            await ctx.reply(embed=embed("Who?", "Name a member, or pass `all` to wipe everyone.",
                                        WARN), ephemeral=True)
            return
        self.bot.storage.econ_reset(ctx.guild.id, member.id)
        await ctx.reply(embed=embed("Reset", f"{member.mention}'s wallet is wiped.", WARN))

    # -- the House: SYKE owners run the economy everywhere --
    def _where(self, ctx, server: str | None) -> int | None:
        if server and server.strip().isdigit():
            return int(server)
        return ctx.guild.id if ctx.guild else None

    def _server_name(self, gid: int) -> str:
        g = self.bot.get_guild(gid)
        return f"**{g.name}**" if g else f"server `{gid}`"

    async def _need_server(self, ctx) -> None:
        await ctx.reply(embed=embed("Which server?", "You're in DMs — add the server ID at the end.", WARN),
                        ephemeral=True)

    @commands.hybrid_group(name="house", fallback="status", case_insensitive=True,
                           description="SYKE owners: run the economy in every server")
    @app_commands.default_permissions(administrator=True)
    @house_only()
    async def house_cmd(self, ctx: commands.Context) -> None:
        g = self.bot.storage.econ_global()
        h = self.house()
        opened = sum(1 for cfg in self.bot.storage.configs(CONFIG_KEY).values() if cfg.get("open", True))
        lines = [f"**{g['players']:,}** employees in **{g['servers']}** servers · open in **{opened}**",
                 f"{self.money(g['cash'])} SykeBucks · {self.money(g['chips'], 'chip')} Credits · "
                 f"{self.money(g['bank'], 'bank')} offshore",
                 f"Casino: {'🚧 **maintenance**' if h.get('maintenance') else '🟢 open'} · "
                 f"Terminated: **{len(h.get('banned') or [])}**"]
        if ctx.guild:
            mult = self.happy(ctx.guild.id)
            lines.append(f"Here: {'🟢 open' if self._open(ctx.guild.id) else '🔴 closed'}"
                         + (f" · 🍸 happy hour ×{mult:g}" if mult > 1 else ""))
        p = self.p(ctx) if ctx.guild else "!"
        lines.append(f"\n`{p}house give/take/set/peek/reset <user>` · `open`/`close`/`wipe` · `ban`/`unban` · "
                     f"`jail`/`free` · `happyhour <x> [hours]` · `maintenance on/off`\n"
                     "*Add a server ID at the end to act on another server.*")
        await ctx.reply(embed=embed("🎩 The Board", "\n".join(lines), BRAND), ephemeral=True)

    @house_cmd.command(name="give", description="Add cash, chips or bank to anyone's wallet")
    @app_commands.describe(user="Who", amount="How much (negative takes)", currency="sykebucks, credits or offshore",
                           server="Server ID (defaults to this one)")
    @house_only()
    async def house_give(self, ctx: commands.Context, user: discord.User, amount: int, currency: str = "cash",
                         server: str | None = None) -> None:
        gid = self._where(ctx, server)
        cur = currency_key(currency)
        if gid is None:
            await self._need_server(ctx)
            return
        if cur not in ("cash", "chips", "bank") or amount == 0:
            await ctx.reply(embed=embed("Check that", "Currency is `sykebucks`, `credits` or `offshore`; amount can't be 0.",
                                        WARN), ephemeral=True)
            return
        self.bot.storage.econ_touch(gid, user.id, STARTING_CASH)
        w = self.bot.storage.econ_adjust(gid, user.id, **{cur: amount})
        kind = {"cash": "cash", "chips": "chip", "bank": "bank"}[cur]
        await ctx.reply(embed=embed("🎩 Done", f"{'Gave' if amount > 0 else 'Took'} {user.mention} "
                                    f"{self.money(abs(amount), kind)} {CURRENCY_NAME[cur]} in {self._server_name(gid)}. "
                                    f"They now have {self.money(w[cur], kind)}.", OK), ephemeral=True)

    @house_cmd.command(name="take", description="Remove cash, chips or bank from anyone's wallet")
    @app_commands.describe(user="Who", amount="How much", currency="sykebucks, credits or offshore",
                           server="Server ID (defaults to this one)")
    @house_only()
    async def house_take(self, ctx: commands.Context, user: discord.User, amount: int, currency: str = "cash",
                         server: str | None = None) -> None:
        await self.house_give.callback(self, ctx, user, -abs(amount), currency, server)

    @house_cmd.command(name="set", description="Set someone's cash, chips or bank to an exact amount")
    @app_commands.describe(user="Who", currency="sykebucks, credits or offshore", amount="New balance",
                           server="Server ID (defaults to this one)")
    @house_only()
    async def house_set(self, ctx: commands.Context, user: discord.User, currency: str, amount: int,
                        server: str | None = None) -> None:
        gid = self._where(ctx, server)
        cur = currency_key(currency)
        if gid is None:
            await self._need_server(ctx)
            return
        if cur not in ("cash", "chips", "bank") or amount < 0:
            await ctx.reply(embed=embed("Check that", "Currency is `sykebucks`, `credits` or `offshore`; amount ≥ 0.", WARN),
                            ephemeral=True)
            return
        self.bot.storage.econ_touch(gid, user.id, STARTING_CASH)
        self.bot.storage.econ_set(gid, user.id, **{cur: amount})
        await ctx.reply(embed=embed("🎩 Set", f"{user.mention}'s {CURRENCY_NAME[cur]} is now **{amount:,}** in "
                                    f"{self._server_name(gid)}.", OK), ephemeral=True)

    @house_cmd.command(name="peek", description="Look at anyone's wallet, items and timers")
    @app_commands.describe(user="Who", server="Server ID (defaults to this one)")
    @house_only()
    async def house_peek(self, ctx: commands.Context, user: discord.User, server: str | None = None) -> None:
        gid = self._where(ctx, server)
        if gid is None:
            await self._need_server(ctx)
            return
        w = self.bot.storage.econ_wallet(gid, user.id)
        items = self.bot.storage.econ_items(gid, user.id)
        now = time.time()
        lines = [f"{self.money(w['cash'])} cash · {self.money(w['chips'], 'chip')} chips · "
                 f"{self.money(w['bank'], 'bank')} bank · net **{self._net(w):,}**",
                 f"Rank #{self.bot.storage.econ_rank(gid, user.id) or '—'} · streak {w['streak']}"]
        if w["jail_until"] > now:
            lines.append(f"🗂️ With HR until <t:{int(w['jail_until'])}:t>")
        if items:
            lines.append("Items: " + ", ".join(f"{k}×{n}" for k, n in items.items()))
        if self.banned(user.id):
            lines.append("🚫 Terminated from SYKE Inc.")
        await ctx.reply(embed=embed(f"🎩 {user.display_name} in {self._server_name(gid).strip('*')}",
                                    "\n".join(lines), BRAND), ephemeral=True)

    @house_cmd.command(name="reset", description="Wipe one player's wallet")
    @app_commands.describe(user="Who", server="Server ID (defaults to this one)")
    @house_only()
    async def house_reset(self, ctx: commands.Context, user: discord.User, server: str | None = None) -> None:
        gid = self._where(ctx, server)
        if gid is None:
            await self._need_server(ctx)
            return
        self.bot.storage.econ_reset(gid, user.id)
        await ctx.reply(embed=embed("🎩 Reset", f"{user.mention}'s wallet in {self._server_name(gid)} is wiped.",
                                    WARN), ephemeral=True)

    @house_cmd.command(name="wipe", description="Wipe a whole server's economy (wallets, items, property)")
    @app_commands.describe(confirm="Type 'confirm' to really do it", server="Server ID (defaults to this one)")
    @house_only()
    async def house_wipe(self, ctx: commands.Context, confirm: str = "", server: str | None = None) -> None:
        gid = self._where(ctx, server)
        if gid is None:
            await self._need_server(ctx)
            return
        if confirm.strip().lower() != "confirm":
            await ctx.reply(embed=embed("Are you sure?", f"This erases every wallet, item and storefront in "
                                        f"{self._server_name(gid)}. Run it again with `confirm`.", WARN),
                            ephemeral=True)
            return
        n = self.bot.storage.econ_reset_guild(gid)
        shops = self.bot.storage.econ_reset_shops(gid)
        await ctx.reply(embed=embed("🎩 Wiped", f"Cleared {n} wallet(s) and {shops} storefront(s) in "
                                    f"{self._server_name(gid)}.", WARN), ephemeral=True)

    @house_cmd.command(name="open", description="Open SYKE Inc. in a server")
    @app_commands.describe(server="Server ID (defaults to this one)")
    @house_only()
    async def house_open(self, ctx: commands.Context, server: str | None = None) -> None:
        await self._house_toggle(ctx, server, True)

    @house_cmd.command(name="close", description="Close SYKE Inc. in a server (balances kept)")
    @app_commands.describe(server="Server ID (defaults to this one)")
    @house_only()
    async def house_close(self, ctx: commands.Context, server: str | None = None) -> None:
        await self._house_toggle(ctx, server, False)

    async def _house_toggle(self, ctx, server: str | None, state: bool) -> None:
        gid = self._where(ctx, server)
        if gid is None:
            await self._need_server(ctx)
            return
        self.bot.storage.update_config(gid, CONFIG_KEY, open=state)
        await ctx.reply(embed=embed("🎩 Done", f"SYKE Inc. is now {'open 🟢' if state else 'closed 🔴'} in "
                                    f"{self._server_name(gid)}.", OK), ephemeral=True)

    @house_cmd.command(name="ban", aliases=["86", "terminate"], description="Terminate someone: ban them from SYKE Inc. everywhere")
    @app_commands.describe(user="Who to ban")
    @house_only()
    async def house_ban(self, ctx: commands.Context, user: discord.User) -> None:
        banned = list(self.house().get("banned") or [])
        if user.id not in banned:
            banned.append(user.id)
        self.bot.storage.update_config(0, HOUSE_KEY, banned=banned)
        await ctx.reply(embed=embed("🚫 Terminated", f"{user.mention} is fired from SYKE Inc. in every server.", WARN),
                        ephemeral=True)

    @house_cmd.command(name="unban", aliases=["rehire"], description="Rehire someone who was terminated")
    @app_commands.describe(user="Who to let back in")
    @house_only()
    async def house_unban(self, ctx: commands.Context, user: discord.User) -> None:
        banned = [u for u in (self.house().get("banned") or []) if u != user.id]
        self.bot.storage.update_config(0, HOUSE_KEY, banned=banned)
        await ctx.reply(embed=embed("🎩 Rehired", f"{user.mention} is back on the payroll.", OK), ephemeral=True)

    @house_cmd.command(name="jail", aliases=["hr"], description="Send someone to HR for N minutes")
    @app_commands.describe(user="Who", minutes="How long", server="Server ID (defaults to this one)")
    @house_only()
    async def house_jail(self, ctx: commands.Context, user: discord.User, minutes: int,
                         server: str | None = None) -> None:
        gid = self._where(ctx, server)
        if gid is None:
            await self._need_server(ctx)
            return
        until = time.time() + max(1, minutes) * 60
        self.bot.storage.econ_touch(gid, user.id, STARTING_CASH)
        self.bot.storage.econ_adjust(gid, user.id, jail_until=until)
        await ctx.reply(embed=embed("🗂️ Sent to HR", f"{user.mention} is in a meeting with HR until <t:{int(until)}:t>.", WARN),
                        ephemeral=True)

    @house_cmd.command(name="free", description="Let someone out of their HR meeting")
    @app_commands.describe(user="Who", server="Server ID (defaults to this one)")
    @house_only()
    async def house_free(self, ctx: commands.Context, user: discord.User, server: str | None = None) -> None:
        gid = self._where(ctx, server)
        if gid is None:
            await self._need_server(ctx)
            return
        self.bot.storage.econ_adjust(gid, user.id, jail_until=0)
        await ctx.reply(embed=embed("🔓 Meeting over", f"{user.mention} is back at their desk.", OK), ephemeral=True)

    @house_cmd.command(name="happyhour", aliases=["boost"], description="Multiply everyone's earnings for a while")
    @app_commands.describe(multiplier="e.g. 2 for double (1 ends it)", hours="How long (default 1)",
                           server="Server ID (defaults to this one)")
    @house_only()
    async def house_happy(self, ctx: commands.Context, multiplier: float, hours: float = 1.0,
                          server: str | None = None) -> None:
        gid = self._where(ctx, server)
        if gid is None:
            await self._need_server(ctx)
            return
        mult = max(1.0, min(HAPPY_MAX, multiplier))
        if mult <= 1.0:
            self.bot.storage.update_config(gid, CONFIG_KEY, happy_until=None, happy_mult=None)
            await ctx.reply(embed=embed("🎉 Bonus over", f"The bonus is over in {self._server_name(gid)}.", OK),
                            ephemeral=True)
            return
        until = time.time() + max(0.1, min(hours, 72)) * 3600
        self.bot.storage.update_config(gid, CONFIG_KEY, happy_until=until, happy_mult=mult)
        await ctx.reply(embed=embed("🎉 Surprise bonus!", f"Pay ×{mult:g} in {self._server_name(gid)} until "
                                    f"<t:{int(until)}:t> — payday, shifts, moonlighting, espionage and chat.", OK))

    @house_cmd.command(name="maintenance", description="Close every casino table (earning keeps working)")
    @app_commands.describe(state="on or off")
    @house_only()
    async def house_maintenance(self, ctx: commands.Context, state: str) -> None:
        on = state.strip().lower() in ("on", "true", "yes", "1", "close", "closed")
        self.bot.storage.update_config(0, HOUSE_KEY, maintenance=on)
        await ctx.reply(embed=embed("🚧 Mandatory Fun closed" if on else "🎰 Mandatory Fun reopened",
                                    "Every casino table is closed." if on else "The tables are live again.",
                                    WARN if on else OK), ephemeral=True)

    # -- passive: a tiny trickle for being active --
    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.guild is None or message.author.bot or message.webhook_id:
            return
        if not (message.content or "").strip():
            return
        if message.content.startswith(self.bot.display_prefix(message.guild.id)):
            return
        if not self._open(message.guild.id):
            return
        key = (message.guild.id, message.author.id)
        now = time.time()
        if now - self._chat_at.get(key, 0) < CHAT_COOLDOWN:
            return
        self._chat_at[key] = now
        self.bot.storage.econ_touch(message.guild.id, message.author.id, STARTING_CASH)
        self.bot.storage.econ_adjust(message.guild.id, message.author.id,
                                     cash=int(CHAT_REWARD * self.happy(message.guild.id)))


# ── interactive tables ─────────────────────────────────────────────────────
def result_card(e: discord.Embed) -> discord.ui.LayoutView:
    """A finished result (slots, roulette, a Players Club card…) as a card, the art first."""
    return style_result_card(e, image_first=True)


class TableView(discord.ui.LayoutView):
    """Shared plumbing for a one-player casino table: owner-only buttons, a lock against
    double clicks, and refunds/settlement so chips are never stranded. The table is one card: the art, the hand,
    and the buttons inside it."""

    def __init__(self, cog: Economy, guild_id: int, player, timeout: float) -> None:
        super().__init__(timeout=timeout)
        self._rows: dict[int, list] = {}
        self.card: discord.Embed | None = None
        self.cog = cog
        self.guild_id = guild_id
        self.player = player
        self.message: discord.Message | None = None
        self.lock = asyncio.Lock()
        self.settled = False
        self.note = ""

    @property
    def key(self) -> tuple[int, int]:
        return (self.guild_id, self.player.id)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.player.id:
            p = self.cog.bot.display_prefix(self.guild_id)
            await interaction.response.send_message(
                f"This is {self.player.display_name}'s table — grab your own seat with `{p}blackjack <bet>` "
                f"or `{p}hilo <bet>`.", ephemeral=True)
            return False
        return True

    def button(self, label: str, style: discord.ButtonStyle, action: str, *, emoji=None,
               disabled: bool = False, row: int = 0) -> None:
        b = discord.ui.Button(label=label, style=style, emoji=emoji, disabled=disabled)

        async def callback(interaction: discord.Interaction, act=action) -> None:
            await self.press(interaction, act)

        b.callback = callback
        self._rows.setdefault(row, []).append(b)

    def clear_items(self):
        """Drop the table's buttons (the card is rebuilt around whatever buttons come next)."""
        self._rows = {}
        return super().clear_items()

    @property
    def buttons(self) -> list[discord.ui.Button]:
        return [b for n in sorted(self._rows) for b in self._rows[n]]

    def compose(self, e: discord.Embed) -> None:
        self.card = e
        discord.ui.LayoutView.clear_items(self)
        rows = [controls(*self._rows[n]) for n in sorted(self._rows) if self._rows[n]]
        self.add_item(embed_layout(e, rows=rows, image_first=True))

    async def press(self, interaction: discord.Interaction, action: str) -> None:
        raise NotImplementedError

    async def frame(self) -> tuple[discord.Embed, discord.File | None]:
        raise NotImplementedError

    async def redraw(self, interaction: discord.Interaction | None = None) -> None:
        e, image = await self.frame()
        self.compose(e)
        kwargs = {"attachments": [image] if image is not None else [], "view": self}
        if interaction is not None and not interaction.response.is_done():
            await interaction.response.edit_message(**kwargs)
        elif self.message is not None:
            with contextlib.suppress(discord.HTTPException):
                await self.message.edit(**kwargs)

    def release(self) -> None:
        if self.cog.tables.get(self.key) is self:
            self.cog.tables.pop(self.key, None)

    def refund(self) -> None:
        raise NotImplementedError


class BlackjackView(TableView):
    def __init__(self, cog: Economy, guild_id: int, player, bet: int) -> None:
        super().__init__(cog, guild_id, player, TABLE_TIMEOUT)
        self.bet = bet
        self.game: Blackjack | None = None
        self.shuffled = False

    @property
    def finished(self) -> bool:
        return self.game is not None and self.game.phase == "done"

    def start_round(self, converted: int) -> None:
        shoe, self.shuffled = self.cog.shoe_for(self.guild_id)
        self.game = Blackjack(self.bet, shoe)
        self.game.deal()
        self.settled = False
        self.note = self.cog._cage_note(converted)
        if self.finished:
            self.settle()
        self.rebuild()

    def rebuild(self) -> None:
        self.clear_items()
        g = self.game
        cog = self.cog
        if g.phase == "insurance":
            cost = g.cost("insurance")
            label = "Even money" if g.even_money else f"Insurance ({cost:,})"
            self.button(label, discord.ButtonStyle.success, "insurance", emoji=cog.partial("chip"))
            self.button("No thanks", discord.ButtonStyle.secondary, "no_insurance")
        elif g.phase == "player":
            acts = g.actions()
            self.button("Hit", discord.ButtonStyle.primary, "hit", emoji="👆")
            self.button("Stand", discord.ButtonStyle.secondary, "stand", emoji="✋")
            if "double" in acts:
                self.button(f"Double ({g.cost('double'):,})", discord.ButtonStyle.success, "double",
                            emoji=cog.partial("chip"))
            if "split" in acts:
                self.button(f"Split ({g.cost('split'):,})", discord.ButtonStyle.success, "split", emoji="✂️")
            if "surrender" in acts:
                self.button("Surrender", discord.ButtonStyle.danger, "surrender", emoji="🏳️", row=1)
        else:
            self.button(f"Deal again ({self.bet:,})", discord.ButtonStyle.success, "again", emoji=cog.partial("cards"))

    async def press(self, interaction: discord.Interaction, action: str) -> None:
        async with self.lock:
            g = self.game
            storage = self.cog.bot.storage
            if action == "again":
                if self.cog.tables.get(self.key) not in (None, self):
                    await interaction.response.send_message("Finish your other game first.", ephemeral=True)
                    return
                staked = storage.econ_stake(self.guild_id, self.player.id, self.bet)
                if staked is None:
                    await interaction.response.send_message(
                        f"You need {self.bet:,} Credits (or SykeBucks) to go again.", ephemeral=True)
                    return
                self.cog.tables[self.key] = self
                self.start_round(staked[1])
                await self.redraw(interaction)
                return
            available = g.actions()
            if action not in available:
                await interaction.response.send_message("That move isn't available right now.", ephemeral=True)
                return
            cost = g.cost(action)
            self.note = ""
            if cost:
                staked = storage.econ_stake(self.guild_id, self.player.id, cost)
                if staked is None:
                    await interaction.response.send_message(
                        f"You need {cost:,} more Credits (or SykeBucks) to {action.replace('_', ' ')}.", ephemeral=True)
                    return
                self.note = self.cog._cage_note(staked[1])
            if action == "insurance":
                g.decide_insurance(True)
            elif action == "no_insurance":
                g.decide_insurance(False)
            else:
                getattr(g, action)()
            if self.finished:
                self.settle()
            self.rebuild()
            await self.redraw(interaction)

    def settle(self) -> None:
        if self.settled or self.game is None:
            return
        self.settled = True
        if self.game.returned:
            self.cog._pay(self.guild_id, self.player.id, self.game.returned)
        self.release()

    def refund(self) -> None:
        if self.settled or self.game is None:
            return
        self.settled = True
        self.cog._pay(self.guild_id, self.player.id, self.game.wagered)
        self.release()

    async def on_timeout(self) -> None:
        async with self.lock:
            g = self.game
            if g is not None and g.phase != "done":
                if g.phase == "insurance":
                    g.decide_insurance(False)
                while g.phase == "player":
                    g.stand()
                self.settle()
                self.note = "\n*Timed out — remaining hands stood automatically.*"
            self.clear_items()
            self.stop()
            await self.redraw()

    def _summary(self) -> str:
        g = self.game
        cog = self.cog
        if g.phase == "insurance":
            return ("The Board shows an **Ace**. You have **blackjack** — take **even money** (a guaranteed 1:1 "
                    "payout) or play it out?" if g.even_money else
                    f"The Board shows an **Ace**. Insurance costs {cog.money(g.cost('insurance'), 'chip')} and pays 2:1 "
                    "if the Board has blackjack.")
        if g.phase == "player":
            h = g.hand
            where = f"Hand {g.active + 1} of {len(g.hands)} · " if len(g.hands) > 1 else ""
            soft = " (soft)" if h.soft and h.total < 21 else ""
            return f"{where}You have **{h.total}{soft}** against the Board's **{g.upcard}**. Your move."
        lines = []
        for i, h in enumerate(g.hands, 1):
            net = h.payout - h.bet
            label = {"blackjack": "Blackjack!", "win": "Win", "push": "Push", "lose": "Lose", "bust": "Bust",
                     "surrender": "Surrendered"}[h.outcome]
            prefix = f"**Hand {i}** · " if len(g.hands) > 1 else ""
            amount = f"+{net:,}" if net > 0 else f"{net:,}"
            lines.append(f"{prefix}{h.total} vs the Board {hand_total(g)} · {label} ({amount})")
        if g.insurance_bet:
            ins = g.insurance_payout - g.insurance_bet
            lines.append(f"Insurance · {'paid' if ins > 0 else 'lost'} ({'+' if ins > 0 else ''}{ins:,})")
        net = g.net
        result = (f"You're up {cog.money(net, 'chip')}" if net > 0 else
                  "Push — your bet comes back" if net == 0 else f"You're down {cog.money(-net, 'chip')}")
        chips = cog.bot.storage.econ_wallet(self.guild_id, self.player.id)["chips"]
        return "\n".join(lines) + f"\n\n**{result}.** Credits: {cog.money(chips, 'chip')}"

    async def frame(self) -> tuple[discord.Embed, discord.File | None]:
        g = self.game
        image = await render(art.blackjack_table, g, player_name=self.player.display_name,
                             shoe_left=g.shoe.remaining, compact=self.cog.compact(self.guild_id),
                             filename="blackjack.png")
        if g.phase == "done":
            colour = OK if g.net > 0 else (BRAND if g.net == 0 else WARN)
        else:
            colour = BRAND
        body = self._summary()
        if self.shuffled and g.phase != "done":
            body = "🔀 *Fresh shoe — the Board shuffled six decks.*\n" + body
        e = self.cog.casino_embed(f"{self.cog.e('cards')} Blackjack vs the Board · {self.bet:,} Credits", body + self.note,
                                  colour, image)
        e.set_footer(text=RULES_FOOTER)
        return e, image


def hand_total(g: Blackjack) -> str:
    from .cardgames import hand_value
    total = hand_value(g.dealer)[0]
    if len(g.dealer) == 2 and total == 21:
        return "blackjack"
    return "bust" if total > 21 else str(total)


class HiLoView(TableView):
    def __init__(self, cog: Economy, guild_id: int, player, game: HiLo, converted: int) -> None:
        super().__init__(cog, guild_id, player, HILO_TIMEOUT)
        self.game = game
        self.note = cog._cage_note(converted)
        self.rebuild()

    def rebuild(self) -> None:
        self.clear_items()
        g = self.game
        if g.done:
            return
        hi, lo = g.step_multiplier("higher"), g.step_multiplier("lower")
        self.button(f"Higher ×{hi:.2f}" if hi else "Higher", discord.ButtonStyle.success, "higher",
                    emoji="⬆️", disabled=not hi)
        self.button(f"Lower ×{lo:.2f}" if lo else "Lower", discord.ButtonStyle.danger, "lower",
                    emoji="⬇️", disabled=not lo)
        self.button(f"Cash out {int(g.bet * g.multiplier):,}", discord.ButtonStyle.secondary, "cash",
                    emoji=self.cog.partial("chip"), disabled=g.steps == 0)

    async def press(self, interaction: discord.Interaction, action: str) -> None:
        async with self.lock:
            g = self.game
            if g.done:
                await interaction.response.send_message("This round is over.", ephemeral=True)
                return
            self.note = ""
            if action == "cash":
                g.cash_out()
            else:
                try:
                    g.guess(action)
                except ValueError:
                    await interaction.response.send_message("You can't call that on this card.", ephemeral=True)
                    return
            if g.done:
                self.settle()
                self.stop()
            self.rebuild()
            await self.redraw(interaction)

    def settle(self) -> None:
        if self.settled:
            return
        self.settled = True
        if self.game.payout:
            self.cog._pay(self.guild_id, self.player.id, self.game.payout)
        self.release()

    def refund(self) -> None:
        if self.settled:
            return
        self.settled = True
        # Mid-run: pay out what they'd built up; before any call: hand the bet back.
        self.game.cash_out()
        self.cog._pay(self.guild_id, self.player.id, self.game.payout)
        self.release()

    async def on_timeout(self) -> None:
        async with self.lock:
            if not self.game.done:
                self.refund()
                self.note = "\n*Timed out — " + ("cashed out for you.*" if self.game.steps else "bet returned.*")
            self.clear_items()
            await self.redraw()

    async def frame(self) -> tuple[discord.Embed, discord.File | None]:
        g = self.game
        cog = self.cog
        image = await render(art.hilo_table, g, higher_mult=g.step_multiplier("higher") if not g.done else 0,
                             lower_mult=g.step_multiplier("lower") if not g.done else 0,
                             compact=cog.compact(self.guild_id), filename="hilo.png")
        if not g.done:
            body = (f"The card is **{g.current}**. Higher or lower? (Aces high, ties lose.)\n"
                    f"Multiplier **×{g.multiplier:.2f}** — cash out now for {cog.money(int(g.bet * g.multiplier), 'chip')}.")
            colour = BRAND
        elif g.won:
            body = f"Cashed out at **×{g.multiplier:.2f}** — up {cog.money(g.payout - g.bet, 'chip')}."
            colour = OK
        else:
            body = f"It was **{g.current}** — wrong call. Down {cog.money(g.bet, 'chip')}."
            colour = WARN
        if g.done:
            chips = cog.bot.storage.econ_wallet(self.guild_id, self.player.id)["chips"]
            body += f"\nCredits: {cog.money(chips, 'chip')}"
        e = cog.casino_embed(f"{cog.e('cards')} Stock tip (Hi-Lo) · {g.bet:,} Credits", body + self.note, colour, image)
        e.set_footer(text="Each correct call pays fair odds less 3% • Cash out any time after your first call")
        return e, image


def help_lines(prefix: str) -> list[str]:
    return [
        f"`{prefix}economy on` — open SYKE Inc. in your server (admin)",
        f"`{prefix}payday` / `{prefix}shift` / `{prefix}moonlight` — earn SykeBucks",
        f"`{prefix}blackjack` / `{prefix}slots` / `{prefix}roulette` / `{prefix}hilo` / `{prefix}flip` — Mandatory Fun",
        f"`{prefix}badge` — your employee badge · `{prefix}syke500` — the richest at SYKE Inc.",
    ]
