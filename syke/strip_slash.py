"""Slash commands for SYKE Inc., grouped as `/company …` and `/casino …`.

Discord caps a bot at 100 top-level slash commands, and SYKE is close to it. So
the economy's prefix commands stay flat (`!daily`, `!blackjack 100`) while their
slash versions live under two groups. Every subcommand here just builds a
context from the interaction and runs the exact same callback as the prefix
command, so the two can never drift apart.
"""

from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

from .company import DEPARTMENTS


class StripSlash(commands.Cog, name="StripSlash"):
    strip = app_commands.Group(name="company", description="SYKE Inc.: work, get promoted, shop, office crime and your badge",
                               guild_only=True)
    casino = app_commands.Group(name="casino", description="Mandatory Fun, the company casino: blackjack, slots, roulette, Hi-Lo",
                                guild_only=True)

    def __init__(self, bot) -> None:
        self.bot = bot

    async def run(self, interaction: discord.Interaction, cog: str, command: str, *args, **kwargs) -> None:
        target = self.bot.get_cog(cog)
        ctx = await commands.Context.from_interaction(interaction)
        await getattr(target, command).callback(target, ctx, *args, **kwargs)

    # ── /company ──
    @strip.command(name="balance", description="Your employee badge: SykeBucks, Credits, offshore and net worth")
    @app_commands.describe(member="Whose badge (defaults to you)")
    async def s_balance(self, interaction: discord.Interaction, member: discord.Member | None = None) -> None:
        await self.run(interaction, "Economy", "balance", member)

    @strip.command(name="daily", description="Payday: your daily pay (it grows with your title and streak)")
    async def s_daily(self, interaction: discord.Interaction) -> None:
        await self.run(interaction, "Economy", "daily")

    @strip.command(name="work", description="A quick shift at the office for SykeBucks")
    async def s_work(self, interaction: discord.Interaction) -> None:
        await self.run(interaction, "Economy", "work")

    @strip.command(name="hustle", description="Moonlight on a side gig — could pay off, could get you fined")
    async def s_hustle(self, interaction: discord.Interaction) -> None:
        await self.run(interaction, "Economy", "hustle_cmd")

    @strip.command(name="pay", description="Wire SykeBucks to a coworker (small processing fee)")
    @app_commands.describe(member="Who to pay", amount="How much (a number, or all/half)")
    async def s_pay(self, interaction: discord.Interaction, member: discord.Member, amount: str) -> None:
        await self.run(interaction, "Economy", "pay", member, amount)

    @strip.command(name="deposit", description="Move SykeBucks offshore (safe from expense fraud)")
    @app_commands.describe(amount="How much (a number, or all/half)")
    async def s_deposit(self, interaction: discord.Interaction, amount: str) -> None:
        await self.run(interaction, "Economy", "deposit", amount)

    @strip.command(name="withdraw", description="Bring SykeBucks back from your offshore account")
    @app_commands.describe(amount="How much (a number, or all/half)")
    async def s_withdraw(self, interaction: discord.Interaction, amount: str) -> None:
        await self.run(interaction, "Economy", "withdraw", amount)

    @strip.command(name="rich", description="The Forbes list: the richest employees here")
    async def s_rich(self, interaction: discord.Interaction) -> None:
        await self.run(interaction, "Economy", "rich")

    @strip.command(name="shop", description="The company store and the subsidiaries' shelves")
    @app_commands.describe(store="One shop to look inside (optional)")
    async def s_shop(self, interaction: discord.Interaction, store: str | None = None) -> None:
        await self.run(interaction, "StripWorld", "shop", store=store)

    @strip.command(name="buy", description="Buy something from the company store")
    @app_commands.describe(item="What to buy", qty="How many (default 1)")
    async def s_buy(self, interaction: discord.Interaction, item: str, qty: int = 1) -> None:
        await self.run(interaction, "StripWorld", "buy", item=f"{item} {max(1, qty)}")

    @strip.command(name="inventory", description="Your items and active buffs")
    @app_commands.describe(member="Whose inventory (defaults to you)")
    async def s_inventory(self, interaction: discord.Interaction, member: discord.Member | None = None) -> None:
        await self.run(interaction, "StripWorld", "inventory", member)

    @strip.command(name="use", description="Use an item from your inventory")
    @app_commands.describe(item="What to use", arg="Extra info, e.g. a colour for a custom nameplate")
    async def s_use(self, interaction: discord.Interaction, item: str, arg: str | None = None) -> None:
        await self.run(interaction, "StripWorld", "use", item=item, arg=arg)

    @strip.command(name="pawn", description="Sell items or records to the Liquidation Dept.")
    @app_commands.describe(item="What to sell", qty="How many, or all (default 1)")
    async def s_pawn(self, interaction: discord.Interaction, item: str, qty: str = "1") -> None:
        await self.run(interaction, "StripWorld", "pawn", item=f"{item} {qty}")

    @strip.command(name="rob", description="Expense fraud: file fake expenses in a coworker's name")
    @app_commands.describe(member="Whose name goes on the expense report")
    async def s_rob(self, interaction: discord.Interaction, member: discord.Member) -> None:
        await self.run(interaction, "StripWorld", "rob", member)

    @strip.command(name="crime", description="Corporate espionage — a big payout, or a meeting with HR")
    async def s_crime(self, interaction: discord.Interaction) -> None:
        await self.run(interaction, "StripWorld", "crime")

    @strip.command(name="heist", description="Hostile takeover: raid an owned subsidiary's profits")
    @app_commands.describe(store="Which subsidiary")
    async def s_heist(self, interaction: discord.Interaction, store: str) -> None:
        await self.run(interaction, "StripWorld", "heist", store=store)

    @strip.command(name="jail", description="Check who's in a meeting with HR")
    @app_commands.describe(member="Check someone (defaults to you)")
    async def s_jail(self, interaction: discord.Interaction, member: discord.Member | None = None) -> None:
        await self.run(interaction, "StripWorld", "jail_cmd", member)

    @strip.command(name="bail", description="Pay a settlement to get out of HR — for you or a coworker")
    @app_commands.describe(member="Who to get out (defaults to you)")
    async def s_bail(self, interaction: discord.Interaction, member: discord.Member | None = None) -> None:
        await self.run(interaction, "StripWorld", "bail", member)

    @strip.command(name="cashup", description="Collect your subsidiaries' profits (dividends)")
    async def s_cashup(self, interaction: discord.Interaction) -> None:
        await self.run(interaction, "StripWorld", "cashup")

    @strip.command(name="weekly", description="Claim your weekly bonus (claim every week for more)")
    async def s_weekly(self, interaction: discord.Interaction) -> None:
        await self.run(interaction, "StripExtras", "weekly")

    @strip.command(name="career", description="Your title, the promotion ladder, or switch department")
    @app_commands.describe(department="The department to move to (leave empty to see your career)")
    @app_commands.choices(department=[app_commands.Choice(name=d.name, value=d.key) for d in DEPARTMENTS.values()])
    async def s_jobs(self, interaction: discord.Interaction, department: str = "") -> None:
        await self.run(interaction, "Company", "career", department=department)

    @strip.command(name="job", description="Work a shift in your department: a quick mini-game")
    async def s_job(self, interaction: discord.Interaction) -> None:
        await self.run(interaction, "Company", "job")

    @strip.command(name="review", description="Your weekly performance review: a rating and maybe a bonus")
    async def s_review(self, interaction: discord.Interaction) -> None:
        await self.run(interaction, "Company", "review")

    @strip.command(name="stocks", description="SYKEX, the company stock exchange: prices move with the server")
    @app_commands.describe(action="See the market, buy, sell, or your portfolio", ticker="SYKE, LOL, VOX, CHIP, NITE, DRMA",
                           amount="Shares (a number, or all/half)", member="Whose portfolio")
    @app_commands.choices(action=[app_commands.Choice(name=n, value=n) for n in ("market", "buy", "sell", "portfolio")],
                          ticker=[app_commands.Choice(name=t, value=t) for t in
                                  ("SYKE", "LOL", "VOX", "CHIP", "NITE", "DRMA")])
    async def s_stocks(self, interaction: discord.Interaction, action: str = "market", ticker: str = "",
                       amount: str = "", member: discord.Member | None = None) -> None:
        cog = self.bot.get_cog("StripExtras")
        ctx = await commands.Context.from_interaction(interaction)
        if action in ("buy", "sell") and not ticker:
            await interaction.response.send_message("Pick a ticker to trade.", ephemeral=True)
            return
        if action == "buy":
            await cog.trade(ctx, ticker, amount or "1", buying=True)
        elif action == "sell":
            await cog.trade(ctx, ticker, amount or "all", buying=False)
        elif action == "portfolio":
            await cog.stocks_portfolio.callback(cog, ctx, member)
        else:
            await cog.stocks.callback(cog, ctx)

    # ── /casino ──
    @casino.command(name="blackjack", description="Blackjack against the Board — 3:2, dealer stands on 17")
    @app_commands.describe(bet="Credits to bet (a number, or all/half)")
    async def c_blackjack(self, interaction: discord.Interaction, bet: str) -> None:
        await self.run(interaction, "Economy", "blackjack", bet)

    @casino.command(name="slots", description="The vending machine: three reels of snacks and sevens")
    @app_commands.describe(bet="Credits to bet (a number, or all/half)")
    async def c_slots(self, interaction: discord.Interaction, bet: str) -> None:
        await self.run(interaction, "Economy", "slots", bet)

    @casino.command(name="roulette", description="The performance wheel: a number 0-36, or red/black/even/odd/low/high")
    @app_commands.describe(space="A number 0-36, or red/black/even/odd/low/high", bet="Credits to bet")
    async def c_roulette(self, interaction: discord.Interaction, space: str, bet: str) -> None:
        await self.run(interaction, "Economy", "roulette", space, bet)

    @casino.command(name="hilo", description="Stock tip: higher or lower? Cash out before you miss")
    @app_commands.describe(bet="Credits to bet (a number, or all/half)")
    async def c_hilo(self, interaction: discord.Interaction, bet: str) -> None:
        await self.run(interaction, "Economy", "hilo", bet)

    @casino.command(name="flip", description="Coin toss for the corner office — heads or tails, pays 1.95×")
    @app_commands.describe(side="heads or tails", bet="Credits to bet")
    @app_commands.choices(side=[app_commands.Choice(name="Heads", value="heads"),
                                app_commands.Choice(name="Tails", value="tails")])
    async def c_flip(self, interaction: discord.Interaction, side: str, bet: str) -> None:
        await self.run(interaction, "Economy", "flip", side, bet)

    @casino.command(name="chips", description="Swap SykeBucks for casino Credits (free)")
    @app_commands.describe(amount="SykeBucks to swap (a number, or all/half)")
    async def c_chips(self, interaction: discord.Interaction, amount: str) -> None:
        await self.run(interaction, "Economy", "chips", amount)

    @casino.command(name="cashout", description="Swap Credits back into SykeBucks (free)")
    @app_commands.describe(amount="Credits to swap (default all)")
    async def c_cashout(self, interaction: discord.Interaction, amount: str = "all") -> None:
        await self.run(interaction, "Economy", "cashout", amount)
