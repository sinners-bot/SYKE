"""More ways to earn: money drops, role salaries, the bank and invite rewards.

* **Drops:** when a channel is busy (several people talking), SYKE now and then drops a bag of money with a Grab
  button. The first person to press it gets it. He stays quiet in quiet channels, waits between drops, and nobody
  can grab more than a few a day.
* **Role salaries:** admins give roles (Mods, VIPs, Boosters…) a daily or weekly pay. By default only people who
  were around that day or week get it.
* **The bank:** `deposit` and `withdraw` move money between your wallet and the bank. Banked money earns a little
  interest every week (capped), and it's safe from nothing but a season reset.
* **Invite rewards:** when someone you invited stays a week and actually chats, you get paid. Brand-new accounts,
  people who rejoin and people who never talk don't count, and nobody earns for more than a few invites a week.

    bank        your bank, its interest and your wallet         deposit <amount|all>    withdraw <amount|all>
    economy salary @role <amount> [daily|weekly] · economy salary @role off · economy salaries
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import random
import time
from collections import deque
from datetime import timedelta

import discord
from discord.ext import commands, tasks

from .money import parse_amount
from .moderation import OK, WARN, moderator
from .money_style import embed, problem
from .style import HERE, CardView, button, result_card

log = logging.getLogger("syke.money.income")

DROP_RATES = {"rare": (120, 0.03), "normal": (60, 0.06), "often": (25, 0.12)}   # minutes between, chance a message
DROP_WINDOW = 300            # seconds of chat looked at
DROP_MESSAGES = 8            # messages in the window…
DROP_PEOPLE = 3              # …from at least this many people
DROP_GRABS_A_DAY = 3
DROP_SECONDS = 45
DROP_AMOUNT = (40, 160)
INVITE_WAIT = 7 * 86400
INVITE_GIVE_UP = 14 * 86400
INVITES_A_WEEK = 5
PERIODS = {"day": "daily", "daily": "daily", "week": "weekly", "weekly": "weekly"}


class DropView(CardView):
    """A money bag: the first press takes it."""

    def __init__(self, cog: "MoneyIncome", guild, amount: int, theme) -> None:
        super().__init__(timeout=DROP_SECONDS)
        self.cog, self.guild, self.amount, self.theme = cog, guild, amount, theme
        self.taken = False
        self.message: discord.Message | None = None
        self.lock = asyncio.Lock()
        self.opened = time.time()
        self.card = embed(f"A bag of {theme.plural} dropped",
                          f"**{theme.amount(amount)}** for whoever grabs it first.\n"
                          f"-# Gone <t:{int(self.opened + DROP_SECONDS)}:R> if nobody does")
        self.show(self.card, button("Grab", discord.ButtonStyle.success, self.grab, emoji=_emoji(theme.icon)))

    async def grab(self, interaction: discord.Interaction) -> None:
        user = interaction.user
        async with self.lock:
            if self.taken:
                await interaction.response.send_message("Someone got there first.", ephemeral=True)
                return
            if getattr(user, "bot", False):
                return
            money = self.cog.money
            day = money.day(self.guild.id)
            if not money.book.daily(self.guild.id, user.id, day, "dropcount", 1, DROP_GRABS_A_DAY):
                await interaction.response.send_message(f"That's your {DROP_GRABS_A_DAY} bags for today. The rest are "
                                                        "for everyone else.", ephemeral=True)
                return
            self.taken = True
        got = money.earn(self.guild.id, user.id, "drop", self.amount, "grabbed a drop") or self.amount
        self.stop()
        seconds = max(0.0, time.time() - self.opened)
        bonus = f"\n-# Includes a streak bonus of {got - self.amount:,}" if got > self.amount else ""
        await interaction.response.edit_message(view=result_card(embed(
            "Grabbed", f"{user.mention} took **{self.theme.amount(got)}** in {seconds:.1f}s.{bonus}")))

    async def on_timeout(self) -> None:
        if self.taken or self.message is None:
            return
        HERE.set(self.guild)
        with contextlib.suppress(discord.HTTPException):
            await self.message.edit(view=result_card(embed(
                "Gone", f"Nobody grabbed the **{self.theme.amount(self.amount)}** in time.", WARN)))


def _emoji(icon: str):
    """The currency's icon as a button emoji (custom ones included), or nothing if Discord can't show it."""
    with contextlib.suppress(Exception):
        e = discord.PartialEmoji.from_str((icon or "").strip())
        if e.id or (e.name and not e.name.isascii()):
            return e
    return None


class MoneyIncome(commands.Cog, name="MoneyIncome"):
    def __init__(self, bot) -> None:
        self.bot = bot
        self._chat: dict[int, deque] = {}
        self._last_drop: dict[int, float] = {}
        self._dropping: set[int] = set()

    async def cog_load(self) -> None:
        self.payday_loop.start()

    async def cog_unload(self) -> None:
        self.payday_loop.cancel()

    @property
    def money(self):
        return self.bot.get_cog("Money")

    # drops

    def busy(self, channel_id: int, now: float) -> bool:
        seen = self._chat.get(channel_id)
        if not seen:
            return False
        while seen and now - seen[0][0] > DROP_WINDOW:
            seen.popleft()
        return len(seen) >= DROP_MESSAGES and len({who for _, who in seen}) >= DROP_PEOPLE

    def wants_drop(self, guild_id: int, channel_id: int, now: float, roll: float | None = None) -> bool:
        conf = self.money.conf(guild_id)
        if not conf.get("drops", True):
            return False
        allowed = [int(c) for c in conf.get("drop_channels") or []]
        if allowed and channel_id not in allowed:
            return False
        if not self.busy(channel_id, now):
            return False
        gap, chance = DROP_RATES.get(conf.get("drop_rate") or "normal", DROP_RATES["normal"])
        if now - self._last_drop.get(guild_id, 0) < gap * 60 or guild_id in self._dropping:
            return False
        return (random.random() if roll is None else roll) < chance

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        guild = message.guild
        money = self.money
        if guild is None or money is None or message.author.bot or not money.on(guild.id):
            return
        now = time.time()
        seen = self._chat.setdefault(message.channel.id, deque(maxlen=60))
        seen.append((now, message.author.id))
        if len(self._chat) > 5000:
            self._chat.clear()
        if self.wants_drop(guild.id, message.channel.id, now):
            await self.drop(guild, message.channel)

    async def drop(self, guild, channel) -> DropView | None:
        money = self.money
        self._dropping.add(guild.id)
        self._last_drop[guild.id] = time.time()
        try:
            rate = max(0.25, min(5.0, float(money.conf(guild.id).get("rate") or 1.0)))
            amount = max(1, round(random.randint(*DROP_AMOUNT) * rate))
            await asyncio.sleep(random.uniform(1.5, 4.0))
            HERE.set(guild)
            view = DropView(self, guild, amount, money.theme(guild.id))
            view.message = await channel.send(view=view)
            return view
        except discord.HTTPException:
            return None
        finally:
            self._dropping.discard(guild.id)

    # salaries, interest and invites

    @tasks.loop(minutes=15)
    async def payday_loop(self) -> None:
        for guild in list(getattr(self.bot, "guilds", [])):
            if self.money is None or not self.money.on(guild.id):
                continue
            HERE.set(guild)
            for step in (self.pay_salaries, self.pay_interest, self.check_invites):
                try:
                    await step(guild)
                except Exception:
                    log.exception("%s failed in %s", step.__name__, guild.id)

    @payday_loop.before_loop
    async def _before(self) -> None:
        await self.bot.wait_until_ready()

    def period(self, guild_id: int, kind: str) -> tuple[str, str]:
        """(this period's id, the first day in it) for 'daily' or 'weekly' pay."""
        today = self.money.local_now(guild_id).date()
        if kind == "weekly":
            year, week, _ = today.isocalendar()
            return f"{year}-W{week:02d}", (today - timedelta(days=today.weekday())).isoformat()
        return today.isoformat(), today.isoformat()

    def salaries(self, guild_id: int) -> list[dict]:
        out = []
        for s in self.money.conf(guild_id).get("salaries") or []:
            if isinstance(s, dict) and str(s.get("role") or "").isdigit() and int(s.get("amount") or 0) > 0:
                out.append({"role": int(s["role"]), "amount": int(s["amount"]),
                            "period": "weekly" if s.get("period") == "weekly" else "daily"})
        return out

    async def pay_salaries(self, guild) -> int:
        money = self.money
        active_only = bool(money.conf(guild.id).get("salary_active", True))
        paid = 0
        for s in self.salaries(guild.id):
            role = guild.get_role(s["role"])
            if role is None:
                continue
            pid, first_day = self.period(guild.id, s["period"])
            for member in list(getattr(role, "members", [])):
                if member.bot:
                    continue
                if active_only and not money.book.active_since(guild.id, member.id, first_day):
                    continue
                if money.book.once(guild.id, member.id, f"salary:{role.id}:{pid}"):
                    money.pay(guild.id, member.id, s["amount"], "salary", f"{role.name} pay")
                    paid += 1
        return paid

    async def pay_interest(self, guild) -> tuple[int, int] | None:
        money = self.money
        conf = money.conf(guild.id)
        week, _ = self.period(guild.id, "weekly")
        state = self.bot.storage.get_config(guild.id, "money_interest")
        if state.get("week") == week:
            return None
        self.bot.storage.update_config(guild.id, "money_interest", week=week)
        if not state.get("week"):
            return None              # the first week SYKE sees just starts the clock
        return money.book.pay_interest(guild.id, float(conf.get("interest") or 0), int(conf.get("interest_cap") or 0))

    @commands.Cog.listener()
    async def on_member_join(self, member) -> None:
        if member.bot or self.money is None:
            return
        storage = self.bot.storage
        with storage._lock:
            conn = storage._conn
            cur = conn.execute("INSERT OR IGNORE INTO money_invites (guild_id, user_id, first_join) VALUES (?, ?, ?)",
                               (member.guild.id, member.id, time.time()))
            if cur.rowcount == 0:     # they've been here before: rejoining never pays anyone
                conn.execute("UPDATE money_invites SET status = 'rejoined' WHERE guild_id = ? AND user_id = ? AND "
                             "status = 'pending'", (member.guild.id, member.id))
            conn.commit()

    def invite_status(self, guild, user_id: int, first_join: float, now: float) -> tuple[str, int]:
        """('paid'|'wait'|reason, inviter) for someone who joined a week or more ago."""
        money = self.money
        conf = money.conf(guild.id)
        member = guild.get_member(user_id)
        if member is None:
            return "left", 0
        join = self.bot.storage.join_of(guild.id, user_id)
        inviter_id = join[0] if join else None
        if not inviter_id or join[3] != "user" or inviter_id == user_id:
            return "no inviter", 0
        inviter = guild.get_member(inviter_id)
        if inviter is None or inviter.bot:
            return "inviter left", inviter_id
        created = getattr(member, "created_at", None)
        joined = getattr(member, "joined_at", None)
        min_age = int(conf.get("invite_min_age") or 0)
        if created is not None and joined is not None and (joined - created).days < min_age:
            return "new account", inviter_id
        need = int(conf.get("invite_messages") or 0)
        said = self.bot.storage._read("SELECT COUNT(*) FROM money_ledger WHERE guild_id = ? AND user_id = ? AND "
                                      "kind = 'chat' AND at >= ?", (guild.id, user_id, first_join))[0][0]
        late = now - first_join > INVITE_GIVE_UP
        if said < need:
            return ("quiet" if late else "wait"), inviter_id
        week = self.bot.storage._read("SELECT COUNT(*) FROM money_invites WHERE guild_id = ? AND inviter = ? AND "
                                      "status = 'paid' AND first_join >= ?", (guild.id, inviter_id, now - 14 * 86400))
        if week[0][0] >= INVITES_A_WEEK:
            return ("capped" if late else "wait"), inviter_id
        return "paid", inviter_id

    async def check_invites(self, guild, now: float | None = None) -> int:
        money = self.money
        now = time.time() if now is None else now
        reward = int(money.conf(guild.id).get("invite_reward") or 0)
        if reward <= 0:
            return 0
        rows = self.bot.storage._read("SELECT user_id, first_join FROM money_invites WHERE guild_id = ? AND "
                                      "status = 'pending' AND first_join <= ?", (guild.id, now - INVITE_WAIT))
        paid = 0
        for uid, first_join in rows:
            status, inviter_id = self.invite_status(guild, uid, first_join, now)
            if status == "wait":
                continue
            self.bot.storage._write("UPDATE money_invites SET status = ?, inviter = ? WHERE guild_id = ? AND "
                                    "user_id = ?", (status, inviter_id, guild.id, uid))
            if status != "paid":
                continue
            money.pay(guild.id, inviter_id, reward, "invite", f"invited {uid}", earned=True)
            paid += 1
            inviter, newcomer = guild.get_member(inviter_id), guild.get_member(uid)
            if inviter is not None:
                with contextlib.suppress(discord.HTTPException, AttributeError):
                    await inviter.send(f"**{getattr(newcomer, 'display_name', 'Someone')}**, who you invited to "
                                       f"**{guild.name}**, stuck around for a week. You got "
                                       f"**{money.theme(guild.id).amount(reward)}**.")
        return paid

    # the bank

    @commands.hybrid_command(name="bank", with_app_command=False, aliases=["savings"],
                             description="Your bank, its weekly interest and your wallet")
    async def bank(self, ctx: commands.Context) -> None:
        money = self.money
        if money is None or not await money.guard(ctx):
            return
        theme, conf = money.theme(ctx.guild.id), money.conf(ctx.guild.id)
        w = money.wallet_of(ctx.guild.id, ctx.author.id)
        rate, cap = float(conf.get("interest") or 0), int(conf.get("interest_cap") or 0)
        next_pay = min(cap, int(w["bank"] * rate / 100)) if rate > 0 else 0
        p = money.p(ctx)
        lines = [f"**Wallet:** {theme.amount(w['balance'])}", f"**Bank:** {theme.amount(w['bank'])}"]
        if rate > 0 and cap > 0:
            lines.append(f"\nThe bank pays **{rate:g}%** a week (up to {theme.amount(cap)}). Next week you'd get "
                         f"**{theme.amount(next_pay)}**.")
        else:
            lines.append("\nThis server's bank doesn't pay interest.")
        if conf.get("reset", True) and conf.get("season") != "off":
            lines.append("-# Banked money resets with the season like everything else.")
        lines.append(f"-# `{p}deposit <amount|all>` · `{p}withdraw <amount|all>`")
        await ctx.reply(embed=embed(f"🏦 {ctx.author.display_name}'s bank", "\n".join(lines)))

    @commands.hybrid_command(name="deposit", with_app_command=False, aliases=["dep"],
                             description="Put money in the bank")
    async def deposit(self, ctx: commands.Context, amount: str) -> None:
        money = self.money
        if money is None or not await money.guard(ctx):
            return
        theme = money.theme(ctx.guild.id)
        have = money.wallet_of(ctx.guild.id, ctx.author.id)["balance"]
        value = parse_amount(amount, have)
        if not value:
            await ctx.reply(embed=problem("How much?", f"`{money.p(ctx)}deposit 500` (or `all`, `half`)."))
            return
        done = money.book.deposit(ctx.guild.id, ctx.author.id, value, int(money.conf(ctx.guild.id).get("start") or 0))
        if done is None:
            await ctx.reply(embed=problem("Not enough", f"Your wallet has {theme.amount(have)}."))
            return
        await ctx.reply(embed=embed("🏦 Deposited", f"**{theme.amount(value)}** went into the bank.\n"
                                    f"-# Wallet {theme.amount(done[0])} · Bank {theme.amount(done[1])}", OK))

    @commands.hybrid_command(name="withdraw", with_app_command=False, aliases=["with", "wd"],
                             description="Take money out of the bank")
    async def withdraw(self, ctx: commands.Context, amount: str) -> None:
        money = self.money
        if money is None or not await money.guard(ctx):
            return
        theme = money.theme(ctx.guild.id)
        banked = money.wallet_of(ctx.guild.id, ctx.author.id)["bank"]
        value = parse_amount(amount, banked)
        if not value:
            await ctx.reply(embed=problem("How much?", f"`{money.p(ctx)}withdraw 500` (or `all`)."))
            return
        done = money.book.withdraw(ctx.guild.id, ctx.author.id, value)
        if done is None:
            await ctx.reply(embed=problem("Not enough", f"Your bank has {theme.amount(banked)}."))
            return
        await ctx.reply(embed=embed("🏦 Withdrawn", f"**{theme.amount(value)}** went back into your wallet.\n"
                                    f"-# Wallet {theme.amount(done[0])} · Bank {theme.amount(done[1])}", OK))

    # admin: salaries

    @commands.group(name="salary", aliases=["salaries", "rolepay"], invoke_without_command=True, case_insensitive=True,
                    help="Admins: daily or weekly pay for roles")
    @commands.guild_only()
    @moderator("manage_guild")
    async def salary(self, ctx: commands.Context, role: discord.Role | None = None, amount: str = "",
                     period: str = "daily") -> None:
        money = self.money
        p, theme = money.p(ctx), money.theme(ctx.guild.id)
        if role is None:
            rows = self.salaries(ctx.guild.id)
            lines = [f"<@&{s['role']}> · {theme.amount(s['amount'])} {s['period']}" for s in rows] or ["None yet."]
            only = money.conf(ctx.guild.id).get("salary_active", True)
            lines += ["", f"`{p}salary @role 100 daily` · `{p}salary @role 500 weekly` · `{p}salary @role off`",
                      "-# Only people who were around that day or week get paid." if only else
                      "-# Everyone with the role gets paid, active or not."]
            await ctx.reply(embed=embed("💼 Role salaries", "\n".join(lines)),
                            allowed_mentions=discord.AllowedMentions.none())
            return
        rows = [s for s in self.salaries(ctx.guild.id) if s["role"] != role.id]
        if amount.lower() in ("off", "remove", "none", "0"):
            self.bot.storage.update_config(ctx.guild.id, "money", salaries=rows)
            await ctx.reply(embed=embed("Salary removed", f"{role.mention} isn't paid any more.", WARN),
                            allowed_mentions=discord.AllowedMentions.none())
            return
        value = parse_amount(amount)
        kind = PERIODS.get(period.lower())
        if value is None or kind is None:
            await ctx.reply(embed=problem("Amount and how often", f"`{p}salary @Mods 100 daily` or `weekly`."))
            return
        if len(rows) >= 15:
            await ctx.reply(embed=problem("That's plenty", "Up to 15 roles can have a salary."))
            return
        rows.append({"role": role.id, "amount": value, "period": kind})
        self.bot.storage.update_config(ctx.guild.id, "money", salaries=rows)
        await ctx.reply(embed=embed("💼 Salary set", f"Everyone with {role.mention} gets **{theme.amount(value)}** "
                                    f"{'every day' if kind == 'daily' else 'every week'}.", OK),
                        allowed_mentions=discord.AllowedMentions.none())

