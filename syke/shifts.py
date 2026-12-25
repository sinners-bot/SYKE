"""Shift mini-games for SYKE Inc.

* **Mailroom: the sorting conveyor.** Parcels arrive one at a time, each a little faster than the last. Tap the shelf
  whose tag matches before the next one shows up. Right answers in a row build a combo; higher titles sort more.
* **Break Room: barista memory.** The order shows for three seconds, then disappears. Build the drink by tapping
  the ingredients in order. Higher titles get longer orders.
* **Finance: the trading floor.** A SYKEX price ticks every two seconds. Buy once, sell once; your profit, measured
  against the best trade the market allowed, is your pay.
* **HR and Marketing** keep their one-question shifts.

Every game is one message that updates in place, and ends in a `Score` that the Company cog turns into pay and
performance points the same way for every department. After a good shift there's **overtime**: one more short round
that doubles the shift's pay if it's clean, or costs half of it if it isn't.
"""

from __future__ import annotations

import asyncio
import contextlib
import random
import time
from dataclasses import dataclass, field
from typing import Awaitable, Callable

import discord

from .moderation import BRAND, embed

# ── scores ─────────────────────────────────────────────────────────────────


@dataclass
class Score:
    factor: float                 # multiplies the department's pay
    xp: int                       # performance points
    verdict: str
    lines: list[str] = field(default_factory=list)
    perfect: bool = False
    won: bool = False             # a clean round, which is what overtime asks for
    detail: dict | None = None    # what happened, for the result picture (filled in by the game)


# ── the sorting conveyor ───────────────────────────────────────────────────

def conveyor_count(rank: int, overtime: bool = False) -> int:
    """Parcels in a shift: 4 for an Intern, up to 7 at the top. Overtime is a quick 3."""
    return 3 if overtime else 4 + rank // 2


def parcel_seconds(i: int, n: int, overtime: bool = False) -> float:
    """5 seconds for the first parcel down to 3 for the last; overtime runs 4 down to 2."""
    top, bottom = (4.0, 2.0) if overtime else (5.0, 3.0)
    return round(top - (top - bottom) * i / max(1, n - 1), 1)


def combo_bonus(best: int) -> float:
    return min(.25, .05 * max(0, best - 1))


def conveyor_parcels(rng: random.Random, n: int) -> list[tuple[str, list[str], int]]:
    """(desk tag, four shelf tags, index of the right one) for each parcel."""
    from .company import make_task            # company imports this module
    parcels = []
    for _ in range(n):
        question, options, right = make_task("mailroom", rng)
        parcels.append((options[right], options, right))
    return parcels


def grade_conveyor(hits: list[bool]) -> Score:
    n, right = len(hits), sum(hits)
    best = streak = 0
    for hit in hits:
        streak = streak + 1 if hit else 0
        best = max(best, streak)
    share = right / n if n else 0.0
    perfect = n > 0 and right == n
    factor = 0.0 if right == 0 else .25 + .9 * share + combo_bonus(best) + (.1 if perfect else 0)
    xp = 3 if perfect else 2 if share >= .75 else 1 if share >= .5 else 0
    verdict = ("Every parcel on the right shelf. The Board noticed." if perfect else
               "Solid sorting. A couple went astray." if share >= .75 else
               "Half the post is on the wrong shelf." if share >= .5 else
               "The mailroom is on fire. Metaphorically." if right else
               "Nothing got sorted. No pay this shift.")
    line = f"Sorted **{right}/{n}**" + (f" · best combo **×{best}**" if best > 1 else "")
    return Score(round(factor, 2), xp, verdict, [line], perfect, won=perfect)


# ── barista memory ─────────────────────────────────────────────────────────

INGREDIENTS = ["espresso", "steamed milk", "oat milk", "caramel", "vanilla", "cinnamon", "ice", "chocolate"]
DRINKS = ["Caramel Cloud", "Boardroom Brew", "Overtime Oat Latte", "Quarterly Mocha", "Synergy Cold Brew",
          "Merger Macchiato", "Intern's Iced Latte", "Golden Parachute", "Hostile Takeover", "Stock Option Spritz"]
MEMO_SECONDS = 3
BUILD_SECONDS = 25


def barista_length(rank: int, overtime: bool = False) -> int:
    """3 ingredients for an Intern, 5 at the top; overtime adds one."""
    return 3 + rank // 3 + (1 if overtime else 0)


def barista_order(rng: random.Random, length: int) -> tuple[str, str, list[str]]:
    from .company import COWORKERS
    return rng.choice(COWORKERS), rng.choice(DRINKS), rng.sample(INGREDIENTS, min(length, len(INGREDIENTS)))


def grade_barista(order: list[str], picks: list[str]) -> Score:
    right = 0
    for want, got in zip(order, picks):
        if want != got:
            break
        right += 1
    n = len(order)
    perfect = right == n
    share = right / n
    factor = 1.35 if perfect else 0.0 if right == 0 else .25 + .6 * share
    xp = 3 if perfect else 1 if share >= .5 else 0
    verdict = ("Perfect. They actually said thank you." if perfect else
               "Close. They drank it anyway, with a face." if share >= .5 else
               "They sent it back." if right else
               "Wrong from the first pour. No pay this shift.")
    lines = [f"The order: {' → '.join(order)}",
             f"You made: {' → '.join(picks)}" if picks else "You didn't make anything."]
    return Score(round(factor, 2), xp, verdict, lines, perfect, won=perfect)


# ── the trading floor ──────────────────────────────────────────────────────

TICKS = 10                       # price moves in a shift (so 11 prices)
OVERTIME_TICKS = 7
TICK_SECONDS = 2.0
BLOCKS = "▁▂▃▄▅▆▇█"


def best_trade(prices: list[int]) -> tuple[int, int, float]:
    """(buy index, sell index, gain as a share) of the best single trade."""
    best = (0, 0, 0.0)
    low = 0
    for i, price in enumerate(prices):
        if price < prices[low]:
            low = i
        gain = (price - prices[low]) / prices[low]
        if gain > best[2]:
            best = (low, i, gain)
    return best


def market_prices(rng: random.Random, moves: int = TICKS, start: int = 100) -> list[int]:
    """A wobbly price with at least a 4% trade in it somewhere."""
    while True:
        drift = rng.uniform(-.004, .012)
        prices = [start]
        for _ in range(moves):
            prices.append(max(20, round(prices[-1] * (1 + drift + rng.gauss(0, .035)))))
        if best_trade(prices)[2] >= .04:
            return prices


def sparkline(prices: list[int]) -> str:
    low, high = min(prices), max(prices)
    if high == low:
        return BLOCKS[3] * len(prices)
    return "".join(BLOCKS[round((p - low) / (high - low) * (len(BLOCKS) - 1))] for p in prices)


def grade_trade(prices: list[int], buy: int | None, sell: int | None) -> Score:
    if buy is None:
        return Score(0.0, 0, "You didn't trade. No pay this shift.", ["You never bought."])
    sell = len(prices) - 1 if sell is None else sell
    paid, got = prices[buy], prices[sell]
    gain = (got - paid) / paid
    best = best_trade(prices)[2]
    skill = min(1.0, gain / best) if best > 0 and gain > 0 else 0.0
    lines = [f"Bought at **{paid}**, sold at **{got}** · {gain:+.1%}", f"Best trade on offer: {best:+.1%}"]
    if gain <= 0:
        return Score(0.0, 0, "You lost money. Finance is reviewing your access." if gain < 0
                     else "Bought and sold at the same price. Bold strategy.", lines)
    perfect = skill >= .999
    xp = 3 if skill >= .8 else 2 if skill >= .4 else 1
    verdict = ("The best trade on the board. Are you SYKE?" if perfect else
               "Sharp trading." if skill >= .8 else "A tidy profit." if skill >= .4 else "Profit is profit.")
    return Score(round(.5 + .9 * skill, 2), xp, verdict, lines, perfect, won=True)


# ── the shared machinery ───────────────────────────────────────────────────

Done = Callable[["Score"], Awaitable[tuple]]


class Game(discord.ui.View):
    """One shift's game. It calls `end(score)` once; `done(score)` settles the pay and returns what to show in the
    same message: (card or cards, the overtime offer or None[, files])."""

    icon = "🏢"                    # the department's emoji in the card's title; the cog sets SYKE's own

    def __init__(self, owner: int, done: Done, *, timeout: float) -> None:
        super().__init__(timeout=timeout)
        self.owner, self.done = owner, done
        self.message: discord.Message | None = None
        self.over = False
        self.lock = asyncio.Lock()
        self.tasks: list[asyncio.Task] = []

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner:
            await interaction.response.send_message("This isn't your shift.", ephemeral=True)
            return False
        return True

    def card(self) -> discord.Embed:                      # pragma: no cover - every game draws its own
        raise NotImplementedError

    def timeout_score(self) -> Score:                     # pragma: no cover
        raise NotImplementedError

    async def start(self, message) -> None:
        self.message = message

    def later(self, delay: float, step: Callable[[], Awaitable[None]]) -> None:
        async def run() -> None:
            await asyncio.sleep(max(0.0, delay))
            async with self.lock:
                if not self.over:
                    await step()
        self.tasks.append(asyncio.create_task(run()))

    def cancel(self) -> None:
        current = asyncio.current_task()
        for task in self.tasks:
            if task is not current:
                task.cancel()

    async def show(self, interaction: discord.Interaction | None = None,
                   card: discord.Embed | list[discord.Embed] | None = None,
                   view: discord.ui.View | None | bool = True, files: list[discord.File] | None = None) -> None:
        kwargs = message_parts(card or self.card(), files)
        kwargs["view"] = self if view is True else view
        if interaction is not None and not interaction.response.is_done():
            await interaction.response.edit_message(**kwargs)
        elif self.message is not None:
            with contextlib.suppress(discord.HTTPException):
                await self.message.edit(**kwargs)

    def detail(self) -> dict | None:
        """What happened in this game, for the picture at the end."""
        return None

    async def end(self, score: Score, interaction: discord.Interaction | None = None) -> None:
        if self.over:
            return
        self.over = True
        self.stop()
        self.cancel()
        if score.detail is None:
            score.detail = self.detail()
        result = await self.done(score)
        card, after = result[0], result[1]
        files = result[2] if len(result) > 2 else None
        if after is not None:
            after.message = self.message
        await self.show(interaction, card, after, files)

    async def on_timeout(self) -> None:
        async with self.lock:
            await self.end(self.timeout_score())


class Conveyor(Game):
    """The Mailroom's sorting conveyor."""

    def __init__(self, owner: int, done: Done, parcels: list[tuple[str, list[str], int]], *,
                 overtime: bool = False) -> None:
        n = len(parcels)
        super().__init__(owner, done, timeout=sum(parcel_seconds(i, n, overtime) for i in range(n)) + 20)
        self.parcels, self.overtime = parcels, overtime
        self.i, self.hits, self.streak = 0, [], 0
        self.picked: list[str | None] = []
        self.note = ""
        self.deadline = time.time() + self.seconds(0)
        self.build()

    def seconds(self, i: int) -> float:
        return parcel_seconds(i, len(self.parcels), self.overtime)

    def build(self) -> None:
        self.clear_items()
        tag, options, _ = self.parcels[self.i]
        for k, label in enumerate(options):
            button = discord.ui.Button(label=label, style=discord.ButtonStyle.secondary)
            button.callback = self.picker(k, self.i)
            self.add_item(button)

    def card(self) -> discord.Embed:
        tag = self.parcels[self.i][0]
        lines = [f"Parcel **{self.i + 1}/{len(self.parcels)}** for desk **`{tag}`**",
                 f"Next parcel <t:{int(self.deadline) + 1}:R>"]
        if self.streak > 1:
            lines.append(f"🔥 Combo ×{self.streak}")
        if self.note:
            lines.insert(0, self.note)
        title = "⏱️ Overtime · sorting conveyor" if self.overtime else f"{self.icon} Mailroom · sorting conveyor"
        return embed(title, "\n".join(lines), BRAND)

    async def start(self, message) -> None:
        await super().start(message)
        index = self.i
        self.later(self.deadline - time.time(), lambda: self.advance(index, None, None))

    def picker(self, k: int, index: int):
        async def callback(interaction: discord.Interaction) -> None:
            async with self.lock:
                if self.over or self.i != index:
                    await interaction.response.defer()
                    return
                await self.advance(index, k, interaction)
        return callback

    async def pick(self, k: int) -> None:
        """Choose a shelf without a Discord button press (for tests)."""
        async with self.lock:
            await self.advance(self.i, k, None)

    async def advance(self, index: int, k: int | None, interaction) -> None:
        if self.over or self.i != index:
            return
        tag, options, right = self.parcels[index]
        hit = k == right
        self.hits.append(hit)
        self.picked.append(None if k is None else options[k])
        self.streak = self.streak + 1 if hit else 0
        self.note = "✅ Right shelf." if hit else (f"❌ Too slow: that was `{tag}`." if k is None
                                                  else f"❌ Wrong shelf: that was `{tag}`.")
        self.cancel()
        self.i += 1
        if self.i >= len(self.parcels):
            await self.end(grade_conveyor(self.hits), interaction)
            return
        self.deadline = time.time() + self.seconds(self.i)
        self.build()
        await self.show(interaction)
        nxt = self.i
        self.later(self.seconds(nxt), lambda: self.advance(nxt, None, None))

    def timeout_score(self) -> Score:
        return grade_conveyor(self.hits + [False] * (len(self.parcels) - len(self.hits)))

    def detail(self) -> dict:
        rows = []
        for i, (tag, _, _) in enumerate(self.parcels):
            picked = self.picked[i] if i < len(self.picked) else None
            rows.append((tag, picked, i < len(self.hits) and self.hits[i]))
        return {"parcels": rows}


class Barista(Game):
    """The Break Room's barista memory game."""

    def __init__(self, owner: int, done: Done, who: str, drink: str, order: list[str], rng: random.Random, *,
                 overtime: bool = False) -> None:
        super().__init__(owner, done, timeout=MEMO_SECONDS + BUILD_SECONDS + 15)
        self.who, self.drink, self.order, self.overtime = who, drink, order, overtime
        self.picks: list[str] = []
        self.building = False
        self.hide_at = time.time() + MEMO_SECONDS
        self.deadline = 0.0
        for name in rng.sample(INGREDIENTS, len(INGREDIENTS)):
            button = discord.ui.Button(label=name, style=discord.ButtonStyle.secondary, disabled=True)
            button.callback = self.picker(name)
            self.add_item(button)

    def card(self) -> discord.Embed:
        head = "⏱️ Overtime · barista" if self.overtime else f"{self.icon} Break Room · barista"
        if not self.building:
            body = (f"**{self.who}** wants a **{self.drink}**:\n**{' → '.join(self.order)}**\n"
                    f"The order disappears <t:{int(self.hide_at) + 1}:R>. Remember it.")
        else:
            made = " → ".join(self.picks) if self.picks else "nothing yet"
            body = (f"**{self.who}**'s **{self.drink}**. Build it in order.\n"
                    f"In the cup: **{made}** ({len(self.picks)}/{len(self.order)})\n"
                    f"It goes cold <t:{int(self.deadline) + 1}:R>")
        return embed(head, body, BRAND)

    async def start(self, message) -> None:
        await super().start(message)
        self.later(self.hide_at - time.time(), self.hide)

    async def hide(self) -> None:
        self.building = True
        self.deadline = time.time() + BUILD_SECONDS
        for child in self.children:
            child.disabled = False
        await self.show()
        self.later(BUILD_SECONDS, lambda: self.end(grade_barista(self.order, self.picks)))

    def picker(self, name: str):
        async def callback(interaction: discord.Interaction) -> None:
            async with self.lock:
                if self.over or not self.building:
                    await interaction.response.defer()
                    return
                await self.add(name, interaction)
        return callback

    async def pick(self, name: str) -> None:
        async with self.lock:
            if not self.building:
                await self.hide()
            await self.add(name, None)

    async def add(self, name: str, interaction) -> None:
        self.picks.append(name)
        wrong = self.order[len(self.picks) - 1] != name
        if wrong or len(self.picks) == len(self.order):
            await self.end(grade_barista(self.order, self.picks), interaction)
        else:
            await self.show(interaction)

    def timeout_score(self) -> Score:
        return grade_barista(self.order, self.picks)

    def detail(self) -> dict:
        return {"who": self.who, "drink": self.drink, "order": list(self.order), "picks": list(self.picks)}


class Trading(Game):
    """The Finance trading floor."""

    def __init__(self, owner: int, done: Done, prices: list[int], *, overtime: bool = False) -> None:
        super().__init__(owner, done, timeout=TICK_SECONDS * len(prices) + 20)
        self.prices, self.overtime = prices, overtime
        self.t = 0
        self.bought: int | None = None
        self.sold: int | None = None
        self.close_at = time.time() + TICK_SECONDS * (len(prices) - 1)
        self.buy_button = discord.ui.Button(label="Buy", style=discord.ButtonStyle.success)
        self.sell_button = discord.ui.Button(label="Sell", style=discord.ButtonStyle.danger, disabled=True)
        self.buy_button.callback = self.clicked(self.buy)
        self.sell_button.callback = self.clicked(self.sell)
        self.add_item(self.buy_button)
        self.add_item(self.sell_button)

    def card(self) -> discord.Embed:
        shown = self.prices[:self.t + 1]
        price, change = shown[-1], (shown[-1] - self.prices[0]) / self.prices[0]
        lines = [f"```\n{sparkline(shown)}\n```", f"**SYKEX** {price} ({change:+.1%})"]
        if self.bought is None:
            lines.append(f"Buy once, sell once. The market closes <t:{int(self.close_at) + 1}:R>.")
        else:
            paid = self.prices[self.bought]
            lines.append(f"Bought at **{paid}** · now {(price - paid) / paid:+.1%}. "
                         f"Sell before the close <t:{int(self.close_at) + 1}:R>.")
        head = "⏱️ Overtime · trading floor" if self.overtime else f"{self.icon} Finance · trading floor"
        return embed(head, "\n".join(lines), BRAND)

    async def start(self, message) -> None:
        await super().start(message)
        self.later(TICK_SECONDS, self.tick)

    async def tick(self) -> None:
        self.t += 1
        if self.t >= len(self.prices) - 1:
            await self.end(grade_trade(self.prices, self.bought, None))
            return
        await self.show()
        self.later(TICK_SECONDS, self.tick)

    def clicked(self, action):
        async def callback(interaction: discord.Interaction) -> None:
            async with self.lock:
                if self.over:
                    await interaction.response.defer()
                    return
                await action(interaction)
        return callback

    async def buy(self, interaction=None) -> None:
        if self.bought is not None:
            if interaction is not None:
                await interaction.response.defer()
            return
        self.bought = self.t
        self.buy_button.disabled = True
        self.sell_button.disabled = False
        await self.show(interaction)

    async def sell(self, interaction=None) -> None:
        if self.bought is None:
            if interaction is not None:
                await interaction.response.defer()
            return
        self.sold = self.t
        await self.end(grade_trade(self.prices, self.bought, self.t), interaction)

    def timeout_score(self) -> Score:
        return grade_trade(self.prices, self.bought, None)

    def detail(self) -> dict:
        return {"prices": list(self.prices), "buy": self.bought, "sell": self.sold}


class Quiz(Game):
    """HR's and Marketing's one-question shifts."""

    def __init__(self, owner: int, done: Done, title: str, question: str, options: list[str], right: int,
                 seconds: int, grade: Callable[[int | None, int, float], tuple[float, int, str]], *,
                 overtime: bool = False) -> None:
        super().__init__(owner, done, timeout=seconds)
        self.title, self.question, self.options, self.right = title, question, options, right
        self.seconds, self.grade, self.overtime = seconds, grade, overtime
        self.started = time.monotonic()
        self.deadline = time.time() + seconds
        for i, label in enumerate(options):
            button = discord.ui.Button(label=label[:80], style=discord.ButtonStyle.secondary)
            button.callback = self.picker(i)
            self.add_item(button)

    def card(self) -> discord.Embed:
        head = f"⏱️ Overtime · {self.title}" if self.overtime else self.title
        return embed(head, f"{self.question}\n\nTime's up <t:{int(self.deadline) + 1}:R>.", BRAND)

    def score(self, picked: int | None, took: float) -> Score:
        factor, xp, verdict = self.grade(picked, self.right, took)
        right = picked == self.right
        line = f"{'✅' if right else '❌'} The answer was **{self.options[self.right]}**."
        return Score(factor, xp, verdict, [self.question, line], perfect=right and factor >= 1.25, won=right)

    def picker(self, index: int):
        async def callback(interaction: discord.Interaction) -> None:
            async with self.lock:
                await self.end(self.score(index, time.monotonic() - self.started), interaction)
        return callback

    async def pick(self, index: int, took: float = 1.0) -> None:
        async with self.lock:
            await self.end(self.score(index, took))

    def timeout_score(self) -> Score:
        return self.score(None, float(self.seconds))


class Overtime(discord.ui.View):
    """The offer after a good shift: one more round for double the shift's pay, or half of it gone."""

    def __init__(self, owner: int, begin: Callable[[discord.Interaction | None], Awaitable[None]],
                 card: discord.Embed | list[discord.Embed]) -> None:
        super().__init__(timeout=45)
        self.owner, self.begin, self.card = owner, begin, card
        self.message: discord.Message | None = None
        self.taken = False
        go = discord.ui.Button(label="Overtime: ×2 or lose half", emoji="⏱️", style=discord.ButtonStyle.primary)
        out = discord.ui.Button(label="Clock out", style=discord.ButtonStyle.secondary)
        go.callback, out.callback = self.go, self.out
        self.add_item(go)
        self.add_item(out)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner:
            await interaction.response.send_message("This isn't your shift.", ephemeral=True)
            return False
        return True

    async def go(self, interaction: discord.Interaction | None) -> None:
        if self.taken:
            if interaction is not None:
                await interaction.response.defer()
            return
        self.taken = True
        self.stop()
        await self.begin(interaction)

    async def out(self, interaction: discord.Interaction) -> None:
        self.taken = True
        self.stop()
        await interaction.response.edit_message(**message_parts(self.card), view=None)

    async def on_timeout(self) -> None:
        if not self.taken and self.message is not None:
            with contextlib.suppress(discord.HTTPException):
                await self.message.edit(**message_parts(self.card), view=None)


def message_parts(card: discord.Embed | list[discord.Embed], files: list[discord.File] | None = None) -> dict:
    """Keyword arguments for editing a message to show one card or several (and, if given, replace its files)."""
    cards = card if isinstance(card, list) else [card]
    kwargs: dict = {"embed": cards[0]} if len(cards) == 1 else {"embeds": cards}
    if files is not None:
        kwargs["attachments"] = files
    return kwargs


def overtime_change(pay: int, won: bool) -> int:
    """What overtime adds (or takes): the shift's pay again if it was clean, otherwise half of it back."""
    return pay if won else -(pay // 2)
