"""More ways to earn at SYKE Inc.: the weekly bonus and SYKEX, the company's stock exchange.

* `weekly`: a big bonus once a week. Claim every week and it grows; skip a week and the streak is gone.
* `stocks` / `sykex`: six made-up companies whose prices move with what actually happens in the server:
  chat volume, laughs, voice, casino action, late-night chatter, deleted messages. Buy low, sell high.
  Company memos (an IPO or a crash) can move the whole market at once.

Departments, shifts and promotions live in company.py. Everything pays in SykeBucks and needs the
company to be open (`economy on`).
"""

from __future__ import annotations

import asyncio
import io
import logging
import math
import random
import re
import time
from datetime import datetime

import discord
from discord.ext import commands, tasks

from .moderation import BRAND, OK, WARN, embed

log = logging.getLogger("syke.stocks")

# Weekly

WEEK_BASE = 2_000
WEEK_STEP = 500
WEEK_CAP = 8
WEEK_COOLDOWN = 6.5 * 86400
WEEK_WINDOW = 14 * 86400


def weekly_reward(streak: int) -> int:
    return WEEK_BASE + min(max(streak, 1) - 1, WEEK_CAP) * WEEK_STEP


def next_week_streak(last_at: float, now: float, streak: int) -> int:
    return max(1, streak) + 1 if last_at and now - last_at <= WEEK_WINDOW else 1


# Stocks

TICKERS = {
    # ticker: (company, icon, what moves it)
    "SYKE": ("SYKE Inc.", "🟣", "how busy the chat is"),
    "LOL": ("LOL Corp", "😂", "laughs (lol, lmao, 😂, 💀)"),
    "VOX": ("Vox Conference Calls", "🎙️", "people in voice channels"),
    "CHIP": ("Mandatory Fun Ltd", "🎰", "casino action"),
    "NITE": ("Night Shift Co.", "🦉", "late-night chatter"),
    "DRMA": ("HR Incidents plc", "🍿", "deleted and edited messages"),
}
TICK_SECONDS = 15 * 60
HISTORY = 96                    # 24h of ticks
START_PRICE = 100.0
FEE = 0.01
MAX_SHARES = 100_000
LAUGHS = re.compile(r"\b(lol+|lmf?ao+|haha+|ha(ha)+|xd+|dead|crying)\b|😂|🤣|💀|😭", re.I)
SPARK = "▁▂▃▄▅▆▇█"
STOCKS_KEY = "stocks"
HOLDINGS_KEY = "stock_holdings"


def sparkline(values: list[float], width: int = 16) -> str:
    if not values:
        return ""
    values = values[-width:]
    lo, hi = min(values), max(values)
    if hi - lo < 1e-9:
        return SPARK[3] * len(values)
    return "".join(SPARK[int((v - lo) / (hi - lo) * (len(SPARK) - 1))] for v in values)


def next_price(price: float, signal: float, baseline: float, rng: random.Random) -> float:
    """Move a price by how far this tick's activity is above or below its usual level."""
    ratio = (signal + 1) / (baseline + 1)
    drift = max(-0.12, min(0.12, 0.08 * math.log(ratio)))
    pull = (START_PRICE - price) / START_PRICE * 0.01     # a gentle pull back towards 100
    noise = rng.gauss(0, 0.012)
    return round(max(1.0, price * (1 + drift + pull + noise)), 2)


def parse_shares(text: str, held: int, affordable: int) -> int | None:
    text = (text or "").strip().lower()
    if text in ("all", "max"):
        return held if held else affordable
    if text == "half":
        return (held or affordable) // 2
    if text.isdigit():
        return int(text)
    return None


class StripExtras(commands.Cog, name="StripExtras"):
    def __init__(self, bot) -> None:
        self.bot = bot
        self.rng = random.Random()
        self.counts: dict[int, dict[str, float]] = {}

    async def cog_load(self) -> None:
        self.market_loop.start()

    async def cog_unload(self) -> None:
        self.market_loop.cancel()

    @property
    def eco(self):
        return self.bot.get_cog("Economy")

    def p(self, ctx) -> str:
        return ctx.clean_prefix if getattr(ctx, "prefix", None) and ctx.prefix != "/" else "/"

    # Weekly

    @commands.hybrid_command(name="weekly", aliases=["week"], with_app_command=False,
                             description="Claim your weekly bonus (claim every week for more)")
    async def weekly(self, ctx: commands.Context) -> None:
        eco = self.eco
        w = await eco._guard(ctx) if eco else None
        if w is None:
            return
        now = time.time()
        if w.get("week_at") and now - w["week_at"] < WEEK_COOLDOWN:
            await ctx.reply(embed=embed("Already claimed this week", f"Come back <t:{int(w['week_at'] + WEEK_COOLDOWN)}:R>.",
                                        WARN), ephemeral=True)
            return
        streak = next_week_streak(w.get("week_at") or 0, now, int(w.get("week_streak") or 0))
        amount = int(weekly_reward(streak) * eco.happy(ctx.guild.id))
        self.bot.storage.econ_adjust(ctx.guild.id, ctx.author.id, cash=amount, week_at=now, week_streak=streak)
        body = f"The Board approved a bonus of {eco.money(amount)}."
        lost = int(w.get("week_streak") or 0) if streak == 1 and w.get("week_at") else 0
        if lost >= 2:
            body += (f"\n💔 **You lost your {lost}-week streak.** That's "
                     f"{eco.money(weekly_reward(lost + 1) - weekly_reward(1))} less than you'd have got. Back to week 1.")
        elif streak > 1:
            body += f"\n🔥 **{streak}-week streak.** Next week pays {eco.money(weekly_reward(streak + 1))}."
        body += f"\nNext weekly <t:{int(now + WEEK_COOLDOWN)}:R> · miss a week and the streak resets."
        await ctx.reply(embed=embed(f"{eco.e('bank')} Weekly bonus", body, OK))

    # Stocks: activity counters

    def _count(self, guild_id: int, key: str, amount: float = 1.0) -> None:
        bucket = self.counts.setdefault(guild_id, {})
        bucket[key] = bucket.get(key, 0.0) + amount

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.guild is None or message.author.bot:
            return
        gid = message.guild.id
        self._count(gid, "SYKE")
        if LAUGHS.search(message.content or ""):
            self._count(gid, "LOL")
        hour = datetime.now(self.bot.tz_for(gid)).hour
        if hour < 5:
            self._count(gid, "NITE")

    @commands.Cog.listener()
    async def on_raw_reaction_add(self, payload) -> None:
        if payload.guild_id and str(payload.emoji) in ("😂", "🤣", "💀", "😭"):
            self._count(payload.guild_id, "LOL", 0.5)

    @commands.Cog.listener()
    async def on_raw_message_delete(self, payload) -> None:
        if payload.guild_id:
            self._count(payload.guild_id, "DRMA")

    @commands.Cog.listener()
    async def on_raw_message_edit(self, payload) -> None:
        if getattr(payload, "guild_id", None):
            self._count(payload.guild_id, "DRMA", 0.5)

    @commands.Cog.listener()
    async def on_command_completion(self, ctx: commands.Context) -> None:
        cog = getattr(ctx.command, "cog_name", "") or ""
        if ctx.guild and cog in ("Economy", "Casino", "CardGames"):
            self._count(ctx.guild.id, "CHIP")

    # Stocks: the market

    def market(self, guild_id: int) -> dict:
        data = self.bot.storage.get_config(guild_id, STOCKS_KEY)
        prices = data.get("prices") or {}
        for t in TICKERS:
            prices.setdefault(t, START_PRICE)
        data["prices"] = prices
        data.setdefault("base", {})
        data.setdefault("history", {})
        return data

    def tick(self, guild, now: float | None = None) -> dict:
        """Move every price once, from the activity counted since the last tick."""
        data = self.market(guild.id)
        counts = self.counts.pop(guild.id, {})
        counts["VOX"] = sum(sum(1 for m in getattr(vc, "members", []) if not m.bot)
                            for vc in getattr(guild, "voice_channels", []))
        for t in TICKERS:
            signal = float(counts.get(t, 0.0))
            base = float(data["base"].get(t, signal))
            data["prices"][t] = next_price(float(data["prices"][t]), signal, base, self.rng)
            data["base"][t] = round(base * 0.9 + signal * 0.1, 3)         # the usual level, slowly learned
            hist = list(data["history"].get(t) or [])
            hist.append(data["prices"][t])
            data["history"][t] = hist[-HISTORY:]
        data["updated"] = now or time.time()
        self.bot.storage.set_config(guild.id, STOCKS_KEY, data)
        return data

    def shock(self, guild_id: int, factor: float, tickers: list[str] | None = None) -> dict:
        """Move prices at once (a memo's IPO or crash): multiply by `factor`, recorded in the history."""
        data = self.market(guild_id)
        for t in tickers or list(TICKERS):
            price = round(max(1.0, float(data["prices"][t]) * factor), 2)
            data["prices"][t] = price
            hist = list(data["history"].get(t) or [])
            hist.append(price)
            data["history"][t] = hist[-HISTORY:]
        data["updated"] = time.time()
        self.bot.storage.set_config(guild_id, STOCKS_KEY, data)
        return data

    @tasks.loop(seconds=TICK_SECONDS)
    async def market_loop(self) -> None:
        eco = self.eco
        for guild in list(self.bot.guilds):
            if eco is not None and eco._open(guild.id):
                self.tick(guild)

    @market_loop.before_loop
    async def _before_market(self) -> None:
        await self.bot.wait_until_ready()

    def holdings(self, guild_id: int, user_id: int) -> dict:
        return dict((self.bot.storage.get_config(guild_id, HOLDINGS_KEY).get(str(user_id))) or {})

    def save_holdings(self, guild_id: int, user_id: int, held: dict) -> None:
        all_held = dict(self.bot.storage.get_config(guild_id, HOLDINGS_KEY))
        held = {t: v for t, v in held.items() if v and v[0] > 0}
        if held:
            all_held[str(user_id)] = held
        else:
            all_held.pop(str(user_id), None)
        self.bot.storage.set_config(guild_id, HOLDINGS_KEY, all_held)

    def market_card(self, guild_id: int) -> discord.Embed:
        data = self.market(guild_id)
        lines = []
        for t, (company, icon, driver) in TICKERS.items():
            price = data["prices"][t]
            hist = data["history"].get(t) or [price]
            first = hist[0] if hist else price
            change = (price - first) / first * 100 if first else 0.0
            arrow = "🟢" if change > 0.05 else ("🔴" if change < -0.05 else "⚪")
            lines.append(f"{icon} **{t}** · {company}\n`{sparkline(hist)}` **{price:,.2f}** "
                         f"{arrow} {change:+.1f}% · *moves with {driver}*")
        card = embed("📈 SYKEX — the SYKE Inc. stock exchange", "\n".join(lines), BRAND)
        updated = data.get("updated")
        card.set_footer(text="Prices move every 15 minutes with what happens in this server · last 24h shown"
                        + ("" if updated else " · market opens on the next tick"))
        return card

    @commands.group(name="stocks", aliases=["stock", "sx", "stonks", "sykex"], case_insensitive=True,
                    invoke_without_command=True,
                    description="SYKEX, the company stock exchange: prices move with what happens in the server")
    async def stocks(self, ctx: commands.Context) -> None:
        eco = self.eco
        if eco is None or await eco._guard(ctx) is None:
            return
        card = self.market_card(ctx.guild.id)
        p = self.p(ctx)
        card.description += (f"\n\n`{p}stocks buy SYKE 10` · `{p}stocks sell SYKE all` · `{p}stocks portfolio`")
        file = await self.board(ctx.guild.id)
        if file is not None:
            card.set_image(url=f"attachment://{file.filename}")
        await ctx.reply(embed=card, **({"file": file} if file else {}))

    async def board(self, guild_id: int) -> discord.File | None:
        """SYKEX as a picture: every company's last 24 hours on one board."""
        from . import company_pictures
        data = self.market(guild_id)
        stocks = [{"ticker": t, "company": company, "price": float(data["prices"][t]),
                   "history": list(data["history"].get(t) or [data["prices"][t]]), "driver": driver}
                  for t, (company, icon, driver) in TICKERS.items()]
        tz_for = getattr(self.bot, "tz_for", None)
        updated = (datetime.fromtimestamp(float(data["updated"]), tz_for(guild_id) if tz_for else None)
                   if data.get("updated") else None)
        eco = self.eco
        try:
            image = await asyncio.to_thread(company_pictures.sykex_board, stocks, updated=updated,
                                            compact=eco.compact(guild_id) if eco else True,
                                            festive=eco.festive(guild_id) if eco else False)
        except Exception:
            log.exception("SYKEX board failed")
            return None
        return discord.File(io.BytesIO(image), filename="sykex.png")

    @stocks.command(name="buy", aliases=["b"])
    async def stocks_buy(self, ctx: commands.Context, ticker: str, amount: str = "1") -> None:
        await self.trade(ctx, ticker, amount, buying=True)

    @stocks.command(name="sell", aliases=["s"])
    async def stocks_sell(self, ctx: commands.Context, ticker: str, amount: str = "all") -> None:
        await self.trade(ctx, ticker, amount, buying=False)

    async def trade(self, ctx: commands.Context, ticker: str, amount: str, *, buying: bool) -> None:
        eco = self.eco
        w = await eco._guard(ctx) if eco else None
        if w is None or not await eco._free(ctx, w):
            return
        t = ticker.upper().lstrip("$")
        if t not in TICKERS:
            await ctx.reply(embed=embed("Unknown stock", f"Tickers: {', '.join(TICKERS)}.", WARN), ephemeral=True)
            return
        price = float(self.market(ctx.guild.id)["prices"][t])
        held = self.holdings(ctx.guild.id, ctx.author.id)
        shares, cost = held.get(t, [0, 0.0])
        if buying:
            affordable = int(w["cash"] / (price * (1 + FEE)))
            qty = parse_shares(amount, 0, affordable)
            if not qty or qty <= 0:
                await ctx.reply(embed=embed("How many?", f"You can afford **{affordable:,}** {t} right now.", WARN),
                                ephemeral=True)
                return
            if shares + qty > MAX_SHARES:
                await ctx.reply(embed=embed("Too many", f"You can hold up to {MAX_SHARES:,} shares of {t}.", WARN),
                                ephemeral=True)
                return
            total = math.ceil(qty * price * (1 + FEE))
            if not self.bot.storage.econ_spend(ctx.guild.id, ctx.author.id, total):
                await ctx.reply(embed=embed("Not enough SykeBucks", f"{qty:,} {t} costs {eco.money(total)} with the fee.",
                                            WARN), ephemeral=True)
                return
            held[t] = [shares + qty, round(cost + total, 2)]
            self.save_holdings(ctx.guild.id, ctx.author.id, held)
            await ctx.reply(embed=embed("📈 Bought", f"**{qty:,} {t}** at {price:,.2f} for {eco.money(total)} "
                                                    f"(1% fee). You hold {shares + qty:,}.", OK))
            return
        qty = parse_shares(amount, shares, 0)
        if not qty or qty <= 0 or qty > shares:
            await ctx.reply(embed=embed("How many?", f"You hold **{shares:,}** {t}.", WARN), ephemeral=True)
            return
        gross = int(qty * price)
        fee = math.ceil(gross * FEE)
        paid_for = cost * qty / shares if shares else 0
        self.bot.storage.econ_adjust(ctx.guild.id, ctx.author.id, cash=gross - fee)
        held[t] = [shares - qty, round(cost - paid_for, 2)]
        self.save_holdings(ctx.guild.id, ctx.author.id, held)
        profit = gross - fee - paid_for
        await ctx.reply(embed=embed("📉 Sold", f"**{qty:,} {t}** at {price:,.2f} for {eco.money(gross - fee)}.\n"
                                              f"{'Profit' if profit >= 0 else 'Loss'}: {eco.money(abs(int(profit)))}",
                                    OK if profit >= 0 else WARN))

    @stocks.command(name="portfolio", aliases=["p", "mine", "holdings"])
    async def stocks_portfolio(self, ctx: commands.Context, member: discord.Member | None = None) -> None:
        eco = self.eco
        if eco is None or await eco._guard(ctx) is None:
            return
        who = member or ctx.author
        held = self.holdings(ctx.guild.id, who.id)
        prices = self.market(ctx.guild.id)["prices"]
        if not held:
            await ctx.reply(embed=embed(f"📊 {who.display_name}'s portfolio", "No shares yet."))
            return
        lines, value, paid = [], 0.0, 0.0
        for t, (shares, cost) in held.items():
            now_value = shares * float(prices.get(t, START_PRICE))
            value += now_value
            paid += cost
            diff = now_value - cost
            lines.append(f"{TICKERS[t][1]} **{t}** · {shares:,} shares · worth {eco.money(int(now_value))} "
                         f"({'+' if diff >= 0 else '-'}{abs(int(diff)):,})")
        total = value - paid
        card = embed(f"📊 {who.display_name}'s portfolio", "\n".join(lines), OK if total >= 0 else WARN)
        card.set_footer(text=f"Worth {int(value):,} · paid {int(paid):,} · {'up' if total >= 0 else 'down'} "
                             f"{abs(int(total)):,}")
        await ctx.reply(embed=card)
