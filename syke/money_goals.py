"""The shared pot and bounties.

**The pot:** admins set a goal ("Movie night", 5,000) and everyone chips in. When it's full SYKE posts it in the
economy channel and the admins deliver. Ending a goal early gives everyone their money back.

    pot                     the goal and who gave most      pot give <amount>
    pot goal <amount> <name>   admins: start a goal         pot end   admins: stop it and refund everyone

**Bounties:** small tasks with a reward.

* `bounty post <reward> <task>` uses your own money, held until someone finishes it (or it runs out after a week).
  Someone claims it with proof and you approve.
* Admins can post bounties the server pays for (`bounty server …`) and ones SYKE checks himself
  (`bounty auto <messages|voice|reactions|welcome> <goal> <reward> [#channel]`): the first person to get there wins.

    bounty                  the board                        bounty claim <id> [proof]
    bounty cancel <id>      the poster or an admin
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time

import discord
from discord.ext import commands, tasks

from .money import clean_name, parse_amount
from .moderation import OK, WARN, moderator
from .money_style import embed, problem

log = logging.getLogger("syke.money.goals")

WEEK = 7 * 86400
TASK_MAX = 200
MAX_OPEN_EACH = 3
MAX_OPEN = 15
AUTO = {"messages": ("message", "messages"), "voice": ("minute in voice", "minutes in voice"),
        "reactions": ("reaction", "reactions"), "welcome": ("newcomer helped", "newcomers helped")}
AUTO_WORDS = {"messages": "messages", "message": "messages", "msgs": "messages", "chat": "messages",
              "voice": "voice", "vc": "voice", "minutes": "voice", "reactions": "reactions", "reacts": "reactions",
              "reaction": "reactions", "welcome": "welcome", "newcomers": "welcome", "helping": "welcome"}


def auto_task(kind: str, goal: int, channel_id: int = 0) -> str:
    where = f" in <#{channel_id}>" if channel_id and kind == "messages" else ""
    return {"messages": f"Send {goal:,} messages{where}", "voice": f"Spend {goal:,} minutes in voice with people",
            "reactions": f"Get {goal:,} reactions on your messages", "welcome": f"Help {goal:,} newcomers"}[kind]


class ClaimButton(discord.ui.DynamicItem[discord.ui.Button],
                  template=r"syke:money:claim:(?P<bid>\d+):(?P<uid>\d+):(?P<yes>[yn])"):
    """The poster (or an admin) approves or turns down a bounty claim. Works after restarts."""

    def __init__(self, bounty_id: int, user_id: int, yes: bool) -> None:
        super().__init__(discord.ui.Button(label="Approve" if yes else "Not yet",
                                           style=discord.ButtonStyle.success if yes else discord.ButtonStyle.secondary,
                                           custom_id=f"syke:money:claim:{bounty_id}:{user_id}:{'y' if yes else 'n'}"))
        self.bounty_id, self.user_id, self.yes = bounty_id, user_id, yes

    @classmethod
    async def from_custom_id(cls, interaction, item, match: re.Match):
        return cls(int(match["bid"]), int(match["uid"]), match["yes"] == "y")

    async def callback(self, interaction: discord.Interaction) -> None:
        from .style import HERE
        HERE.set(interaction.guild)
        cog = interaction.client.get_cog("MoneyGoals")
        if cog is None:
            await interaction.response.send_message("Bounties aren't running right now.", ephemeral=True)
            return
        await cog.decide(interaction, self.bounty_id, self.user_id, self.yes)


def claim_view(bounty_id: int, user_id: int) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    view.add_item(ClaimButton(bounty_id, user_id, True))
    view.add_item(ClaimButton(bounty_id, user_id, False))
    return view


class MoneyGoals(commands.Cog, name="MoneyGoals"):
    def __init__(self, bot) -> None:
        self.bot = bot
        self._auto: dict[int, tuple[float, list[dict]]] = {}
        self._lock = asyncio.Lock()

    async def cog_load(self) -> None:
        self.bot.add_dynamic_items(ClaimButton)
        self.expire_loop.start()

    async def cog_unload(self) -> None:
        self.expire_loop.cancel()

    @property
    def money(self):
        return self.bot.get_cog("Money")

    @staticmethod
    def is_admin(member) -> bool:
        perms = getattr(member, "guild_permissions", None)
        return bool(perms and (perms.administrator or perms.manage_guild))

    # the pot

    def goal(self, guild_id: int, status: str = "open") -> dict | None:
        rows = self.bot.storage._read("SELECT id, name, target, raised, status, made_by, at, done_at FROM money_goals "
                                      "WHERE guild_id = ? AND status = ? ORDER BY id DESC LIMIT 1", (guild_id, status))
        if not rows:
            return None
        i, n, t, r, s, m, a, d = rows[0]
        return {"id": i, "name": n, "target": t, "raised": r, "status": s, "made_by": m, "at": a, "done_at": d}

    def givers(self, goal_id: int, limit: int = 5) -> list[tuple[int, int]]:
        return [(u, a) for u, a in self.bot.storage._read(
            "SELECT user_id, SUM(amount) FROM money_goal_gifts WHERE goal_id = ? GROUP BY user_id ORDER BY SUM(amount) "
            "DESC LIMIT ?", (goal_id, limit))]

    def start_goal(self, guild_id: int, name: str, target: int, made_by: int) -> int:
        return self.bot.storage._insert("INSERT INTO money_goals (guild_id, name, target, made_by, at) VALUES "
                                        "(?, ?, ?, ?, ?)", (guild_id, name, target, made_by, time.time()))

    def end_goal(self, guild_id: int, goal: dict) -> int:
        """Stop a goal early and give everyone their money back. Returns how much went back."""
        back = 0
        for uid, amount in self.givers(goal["id"], 10_000):
            self.money.refund(guild_id, uid, amount, f"pot ended: {goal['name']}")
            back += amount
        self.bot.storage._write("UPDATE money_goals SET status = 'cancelled', done_at = ? WHERE id = ?",
                                (time.time(), goal["id"]))
        return back

    def chip_in(self, guild_id: int, user_id: int, goal: dict, amount: int) -> tuple[int, int | None, bool]:
        """(taken, their balance or None if short, goal now full)."""
        room = max(0, goal["target"] - goal["raised"])
        take = min(amount, room)
        if take <= 0:
            return 0, self.money.wallet_of(guild_id, user_id)["balance"], True
        left = self.money.spend(guild_id, user_id, take, "pot", goal["name"])
        if left is None:
            return 0, None, False
        with self.bot.storage._lock:
            conn = self.bot.storage._conn
            conn.execute("INSERT INTO money_goal_gifts (goal_id, user_id, amount, at) VALUES (?, ?, ?, ?)",
                         (goal["id"], user_id, take, time.time()))
            conn.execute("UPDATE money_goals SET raised = raised + ? WHERE id = ?", (take, goal["id"]))
            raised = conn.execute("SELECT raised, target FROM money_goals WHERE id = ?", (goal["id"],)).fetchone()
            full = raised[0] >= raised[1]
            if full:
                conn.execute("UPDATE money_goals SET status = 'done', done_at = ? WHERE id = ? AND status = 'open'",
                             (time.time(), goal["id"]))
            conn.commit()
        return take, left, full

    async def pot_picture(self, guild, goal: dict):
        from . import money_art as art
        money = self.money
        look, theme, icon = await money.kit(guild)
        givers = []
        for uid, amount in self.givers(goal["id"], 4):
            member = guild.get_member(uid)
            givers.append((getattr(member, "display_name", None) or "Someone", amount))
        png = await asyncio.to_thread(art.pot_card, look, theme, icon, guild.name, goal["name"], goal["raised"],
                                      goal["target"], givers, goal["status"] == "done")
        return png, look, theme

    @commands.group(name="pot", aliases=["treasury", "fund"], invoke_without_command=True, case_insensitive=True,
                    help="The shared pot everyone chips into")
    @commands.guild_only()
    async def pot(self, ctx: commands.Context) -> None:
        money = self.money
        if money is None or not await money.guard(ctx):
            return
        p = money.p(ctx)
        goal = self.goal(ctx.guild.id) or self.goal(ctx.guild.id, "done")
        if goal is None:
            await ctx.reply(embed=embed("No goal right now", f"Admins start one with `{p}pot goal 5000 Movie night`."))
            return
        async with ctx.typing():
            png, look, theme = await self.pot_picture(ctx.guild, goal)
        card = discord.Embed(colour=discord.Colour.from_rgb(*look.accent))
        card.set_author(name=f"The pot: {goal['name']}")
        card.set_footer(text=f"{p}pot give <amount>" if goal["status"] == "open" else "Funded. Admins, over to you.")
        await money.picture(ctx, png, "pot.png", card)

    @pot.command(name="give", aliases=["add", "chip", "donate"], help="Chip in")
    async def pot_give(self, ctx: commands.Context, amount: str) -> None:
        money = self.money
        if money is None or not await money.guard(ctx):
            return
        theme = money.theme(ctx.guild.id)
        goal = self.goal(ctx.guild.id)
        if goal is None:
            await ctx.reply(embed=problem("No goal right now", "There's nothing to chip into yet."))
            return
        have = money.wallet_of(ctx.guild.id, ctx.author.id)["balance"]
        value = parse_amount(amount, have)
        if value is None:
            await ctx.reply(embed=problem("How much?", f"`{money.p(ctx)}pot give 250` (or `all`)."))
            return
        async with self._lock:
            goal = self.goal(ctx.guild.id)
            if goal is None:
                await ctx.reply(embed=problem("Too late", "That goal just closed."))
                return
            taken, left, full = self.chip_in(ctx.guild.id, ctx.author.id, goal, value)
        if left is None:
            await ctx.reply(embed=problem("Not enough", f"You have {theme.amount(have)}."))
            return
        goal = self.goal(ctx.guild.id, "done" if full else "open") or goal
        if not full:
            await ctx.reply(embed=embed(f"{theme.icon} Thanks", f"You put **{theme.amount(taken)}** in the pot for "
                                        f"**{goal['name']}**: {goal['raised']:,} of {goal['target']:,}.", OK))
            return
        png, look, _ = await self.pot_picture(ctx.guild, goal)
        card = discord.Embed(title=f"🎉 {goal['name']} is funded",
                             description=f"{ctx.author.mention} put in the last {theme.amount(taken)}. Admins, over to "
                                         "you.", colour=discord.Colour.from_rgb(*look.accent))
        channel = money.announce_channel(ctx.guild)
        await money.picture(ctx, png, "pot.png", card)
        if channel is not None and channel.id != ctx.channel.id:
            card2 = card.copy()
            with contextlib.suppress(discord.HTTPException):
                await money.picture(channel, png, "pot.png", card2, reply=False)

    @pot.command(name="goal", aliases=["start", "set"], help="Admins: start a goal: <amount> <name>")
    @moderator("manage_guild")
    async def pot_goal(self, ctx: commands.Context, amount: str, *, name: str) -> None:
        money = self.money
        value = parse_amount(amount)
        name = clean_name(name, 60)
        if value is None or not name:
            await ctx.reply(embed=problem("Amount and name", f"`{money.p(ctx)}pot goal 5000 Movie night`"))
            return
        if self.goal(ctx.guild.id) is not None:
            await ctx.reply(embed=problem("One at a time", f"End the current goal first with `{money.p(ctx)}pot end`."))
            return
        self.start_goal(ctx.guild.id, name, value, ctx.author.id)
        await ctx.reply(embed=embed("🎯 New goal", f"**{name}**: {money.theme(ctx.guild.id).amount(value)}. Everyone "
                                    f"can chip in with `{money.p(ctx)}pot give <amount>`.", OK))

    @pot.command(name="end", aliases=["cancel", "stop"], help="Admins: stop the goal and refund everyone")
    @moderator("manage_guild")
    async def pot_end(self, ctx: commands.Context) -> None:
        money = self.money
        goal = self.goal(ctx.guild.id)
        if goal is None:
            await ctx.reply(embed=problem("No goal running", "Nothing to end."))
            return
        back = self.end_goal(ctx.guild.id, goal)
        await ctx.reply(embed=embed("Goal ended", f"**{goal['name']}** is off. {money.theme(ctx.guild.id).amount(back)} "
                                    "went back to the people who gave.", WARN))

    # bounties

    def bounty(self, bounty_id: int) -> dict | None:
        rows = self.bot.storage._read("SELECT id, guild_id, poster, reward, task, kind, goal, channel_id, paid_by, status,"
                                      " winner, at, until FROM money_bounties WHERE id = ?", (bounty_id,))
        return self._b(rows[0]) if rows else None

    @staticmethod
    def _b(r) -> dict:
        keys = ("id", "guild_id", "poster", "reward", "task", "kind", "goal", "channel_id", "paid_by", "status",
                "winner", "at", "until")
        return dict(zip(keys, r))

    def open_bounties(self, guild_id: int) -> list[dict]:
        rows = self.bot.storage._read("SELECT id, guild_id, poster, reward, task, kind, goal, channel_id, paid_by, "
                                      "status, winner, at, until FROM money_bounties WHERE guild_id = ? AND status = "
                                      "'open' ORDER BY reward DESC, id", (guild_id,))
        return [self._b(r) for r in rows]

    def post(self, guild_id: int, poster: int, reward: int, task: str, *, kind: str = "manual", goal: int = 0,
             channel_id: int = 0, paid_by: str = "poster", days: float = 7) -> int:
        self._auto.pop(guild_id, None)
        return self.bot.storage._insert(
            "INSERT INTO money_bounties (guild_id, poster, reward, task, kind, goal, channel_id, paid_by, at, until) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (guild_id, poster, reward, task, kind, goal, channel_id, paid_by, time.time(), time.time() + days * 86400))

    def close(self, b: dict, status: str, winner: int = 0) -> bool:
        """Mark a bounty finished, once. Poster-paid rewards go back to the poster unless someone won."""
        n = self.bot.storage._write("UPDATE money_bounties SET status = ?, winner = ? WHERE id = ? AND status = 'open'",
                                    (status, winner, b["id"]))
        self._auto.pop(b["guild_id"], None)
        if n and status in ("cancelled", "expired") and b["paid_by"] == "poster":
            self.money.refund(b["guild_id"], b["poster"], b["reward"], f"bounty #{b['id']} {status}")
        return bool(n)

    def pay(self, b: dict, user_id: int) -> None:
        if self.close(b, "done", user_id):
            self.money.pay(b["guild_id"], user_id, b["reward"], "bounty", f"bounty #{b['id']}", earned=True)

    def auto_bounties(self, guild_id: int) -> list[dict]:
        hit = self._auto.get(guild_id)
        if hit and time.time() - hit[0] < 60:
            return hit[1]
        found = [b for b in self.open_bounties(guild_id) if b["kind"] in AUTO]
        self._auto[guild_id] = (time.time(), found)
        return found

    async def progress(self, guild, member, kind: str, n: int = 1, *, channel_id: int | None = None,
                       parent_id: int | None = None) -> None:
        """The economy tells us someone did something an auto bounty counts."""
        for b in self.auto_bounties(guild.id):
            if b["kind"] != kind or b["poster"] == member.id:
                continue
            if kind == "messages" and b["channel_id"] and b["channel_id"] not in (channel_id, parent_id):
                continue
            with self.bot.storage._lock:
                conn = self.bot.storage._conn
                conn.execute("INSERT INTO money_progress (bounty_id, user_id, value) VALUES (?, ?, ?) "
                             "ON CONFLICT(bounty_id, user_id) DO UPDATE SET value = value + ?", (b["id"], member.id, n, n))
                value = conn.execute("SELECT value FROM money_progress WHERE bounty_id = ? AND user_id = ?",
                                     (b["id"], member.id)).fetchone()[0]
                conn.commit()
            if value >= b["goal"]:
                self.pay(b, member.id)
                await self.announce_win(guild, b, member)

    async def announce_win(self, guild, b: dict, member) -> None:
        theme = self.money.theme(guild.id)
        channel = guild.get_channel(b["channel_id"]) if b["channel_id"] else None
        channel = channel or self.money.announce_channel(guild)
        if channel is None:
            return
        with contextlib.suppress(discord.HTTPException):
            await channel.send(embed=embed(f"🏆 Bounty #{b['id']} done", f"{member.mention} finished **{b['task']}** "
                                           f"and got **{theme.amount(b['reward'])}**.", OK),
                               allowed_mentions=discord.AllowedMentions(users=[member]))

    def what(self, guild, b: dict) -> str:
        if b["kind"] in AUTO:
            leader = self.bot.storage._read("SELECT user_id, value FROM money_progress WHERE bounty_id = ? ORDER BY "
                                            "value DESC LIMIT 1", (b["id"],))
            if leader:
                m = guild.get_member(leader[0][0])
                name = getattr(m, "display_name", None) or "someone"
                return f"SYKE counts it · {name} leads {leader[0][1]:,}/{b['goal']:,}"
            return "SYKE counts it · first to get there wins"
        claims = self.bot.storage._read("SELECT COUNT(*) FROM money_claims WHERE bounty_id = ? AND status = 'pending'",
                                        (b["id"],))[0][0]
        return f"Claim it with proof · {claims} waiting" if claims else "Claim it with proof"

    @commands.group(name="bounty", aliases=["bounties"], invoke_without_command=True, case_insensitive=True,
                    help="Small tasks with a reward")
    @commands.guild_only()
    async def bounty_cmd(self, ctx: commands.Context) -> None:
        money = self.money
        if money is None or not await money.guard(ctx):
            return
        from . import money_art as art
        p = money.p(ctx)
        rows = self.open_bounties(ctx.guild.id)[:8]
        async with ctx.typing():
            look, theme, icon = await money.kit(ctx.guild)
            shown = []
            for b in rows:
                poster = "the server" if b["paid_by"] == "server" else (
                    getattr(ctx.guild.get_member(b["poster"]), "display_name", None) or "someone")
                shown.append((b["id"], re.sub(r"<#(\d+)>", lambda m: "#" + getattr(ctx.guild.get_channel(int(m.group(1))),
                                                                                    "name", "channel"), b["task"]),
                              b["reward"], self.what(ctx.guild, b), poster))
            png = await asyncio.to_thread(art.bounty_board, look, theme, icon, ctx.guild.name, shown)
        card = discord.Embed(colour=discord.Colour.from_rgb(*look.accent))
        card.set_author(name="Bounties")
        card.set_footer(text=f"{p}bounty post <reward> <task>  ·  {p}bounty claim <id> [proof]")
        await money.picture(ctx, png, "bounties.png", card)

    @bounty_cmd.command(name="post", aliases=["add", "new"], help="Post a bounty paid from your wallet")
    async def bounty_post(self, ctx: commands.Context, reward: str, *, task: str) -> None:
        money = self.money
        if money is None or not await money.guard(ctx):
            return
        theme = money.theme(ctx.guild.id)
        value = parse_amount(reward)
        task = clean_name(task, TASK_MAX)
        if value is None or not task:
            await ctx.reply(embed=problem("Reward and task", f"`{money.p(ctx)}bounty post 300 Draw the server mascot`"))
            return
        mine = [b for b in self.open_bounties(ctx.guild.id) if b["poster"] == ctx.author.id]
        if len(mine) >= MAX_OPEN_EACH:
            await ctx.reply(embed=problem("That's enough for now", f"You can have {MAX_OPEN_EACH} open at once."))
            return
        left = money.spend(ctx.guild.id, ctx.author.id, value, "bounty", f"posted: {task[:60]}")
        if left is None:
            have = money.wallet_of(ctx.guild.id, ctx.author.id)["balance"]
            await ctx.reply(embed=problem("Not enough", f"You have {theme.amount(have)}."))
            return
        bid = self.post(ctx.guild.id, ctx.author.id, value, task, channel_id=ctx.channel.id)
        await ctx.reply(embed=embed(f"📌 Bounty #{bid}", f"**{task}** for **{theme.amount(value)}**. The money's held "
                                    f"until someone finishes it, or comes back to you in a week.\n"
                                    f"-# Claim it: `{money.p(ctx)}bounty claim {bid} <proof>`", OK))

    @bounty_cmd.command(name="server", help="Admins: a bounty the server pays for")
    @moderator("manage_guild")
    async def bounty_server(self, ctx: commands.Context, reward: str, *, task: str) -> None:
        money = self.money
        value = parse_amount(reward)
        task = clean_name(task, TASK_MAX)
        if value is None or not task:
            await ctx.reply(embed=problem("Reward and task", f"`{money.p(ctx)}bounty server 500 Make us a banner`"))
            return
        if len(self.open_bounties(ctx.guild.id)) >= MAX_OPEN:
            await ctx.reply(embed=problem("Board's full", f"{MAX_OPEN} open bounties is the limit."))
            return
        bid = self.post(ctx.guild.id, ctx.author.id, value, task, channel_id=ctx.channel.id, paid_by="server")
        await ctx.reply(embed=embed(f"📌 Bounty #{bid}", f"**{task}** for **{money.theme(ctx.guild.id).amount(value)}**,"
                                    " paid by the server.", OK))

    @bounty_cmd.command(name="auto", help="Admins: a bounty SYKE checks: <messages|voice|reactions|welcome> <goal> "
                                          "<reward> [#channel]")
    @moderator("manage_guild")
    async def bounty_auto(self, ctx: commands.Context, kind: str, goal: int, reward: str,
                          channel: discord.TextChannel | None = None) -> None:
        money = self.money
        key = AUTO_WORDS.get(kind.lower())
        value = parse_amount(reward)
        if key is None or value is None or not 1 <= goal <= 100_000:
            await ctx.reply(embed=problem("Which kind?", f"`{money.p(ctx)}bounty auto messages 50 300 #general`, or "
                                                        "`voice` (minutes), `reactions`, `welcome` (newcomers helped)."))
            return
        if len(self.open_bounties(ctx.guild.id)) >= MAX_OPEN:
            await ctx.reply(embed=problem("Board's full", f"{MAX_OPEN} open bounties is the limit."))
            return
        task = auto_task(key, goal, channel.id if channel else 0)
        bid = self.post(ctx.guild.id, ctx.author.id, value, task, kind=key, goal=goal,
                        channel_id=channel.id if channel else ctx.channel.id, paid_by="server")
        await ctx.reply(embed=embed(f"📌 Bounty #{bid}", f"**{task}** for **{money.theme(ctx.guild.id).amount(value)}**. "
                                    "SYKE counts it from now; the first to get there wins.", OK))

    @bounty_cmd.command(name="claim", help="Say you did it: claim <id> [proof]")
    async def bounty_claim(self, ctx: commands.Context, bounty_id: int, *, proof: str = "") -> None:
        money = self.money
        if money is None or not await money.guard(ctx):
            return
        b = self.bounty(bounty_id)
        if b is None or b["guild_id"] != ctx.guild.id or b["status"] != "open":
            await ctx.reply(embed=problem("No open bounty with that number", f"See them with `{money.p(ctx)}bounty`."))
            return
        if b["kind"] in AUTO:
            await ctx.reply(embed=problem("SYKE counts that one", "No need to claim it: the first to get there wins."))
            return
        if b["poster"] == ctx.author.id:
            await ctx.reply(embed=problem("That's yours", "You can't claim your own bounty."))
            return
        proof = clean_name(proof, 300)
        attachment = next(iter(getattr(ctx.message, "attachments", []) or []), None)
        self.bot.storage._write("INSERT OR REPLACE INTO money_claims (bounty_id, user_id, proof, status, at) VALUES "
                                "(?, ?, ?, 'pending', ?)", (b["id"], ctx.author.id, proof, time.time()))
        who = "an admin" if b["paid_by"] == "server" else f"<@{b['poster']}>"
        card = embed(f"✋ Claim on bounty #{b['id']}", f"{ctx.author.mention} says they did **{b['task']}**."
                     + (f"\n> {proof}" if proof else "") + f"\n\n{who}, approve it to pay "
                     f"**{money.theme(ctx.guild.id).amount(b['reward'])}**.")
        if attachment is not None and (attachment.content_type or "").startswith("image/"):
            card.set_image(url=attachment.url)
        await ctx.reply(embed=card, view=claim_view(b["id"], ctx.author.id),
                        allowed_mentions=discord.AllowedMentions(users=[discord.Object(b["poster"])]
                                                                 if b["paid_by"] != "server" else []))

    async def decide(self, interaction: discord.Interaction, bounty_id: int, user_id: int, yes: bool) -> None:
        b = self.bounty(bounty_id)
        if b is None or interaction.guild is None or b["guild_id"] != interaction.guild.id:
            await interaction.response.send_message("That bounty is gone.", ephemeral=True)
            return
        allowed = interaction.user.id == b["poster"] and b["paid_by"] != "server" or self.is_admin(interaction.user)
        if not allowed:
            await interaction.response.send_message("Only the poster (or an admin) can decide.", ephemeral=True)
            return
        if b["status"] != "open":
            await interaction.response.edit_message(view=None)
            return
        theme = self.money.theme(interaction.guild.id)
        if not yes:
            self.bot.storage._write("UPDATE money_claims SET status = 'declined' WHERE bounty_id = ? AND user_id = ?",
                                    (bounty_id, user_id))
            await interaction.response.edit_message(view=None, embed=embed(
                f"Bounty #{b['id']}: not yet", f"<@{user_id}>'s claim wasn't approved. The bounty stays open.", WARN))
            return
        self.bot.storage._write("UPDATE money_claims SET status = 'approved' WHERE bounty_id = ? AND user_id = ?",
                                (bounty_id, user_id))
        self.pay(b, user_id)
        await interaction.response.edit_message(view=None, embed=embed(
            f"🏆 Bounty #{b['id']} done", f"<@{user_id}> got **{theme.amount(b['reward'])}** for **{b['task']}**.", OK))

    @bounty_cmd.command(name="cancel", aliases=["remove", "delete"], help="Take a bounty down (poster or admin)")
    async def bounty_cancel(self, ctx: commands.Context, bounty_id: int) -> None:
        money = self.money
        if money is None or not await money.guard(ctx):
            return
        b = self.bounty(bounty_id)
        if b is None or b["guild_id"] != ctx.guild.id or b["status"] != "open":
            await ctx.reply(embed=problem("No open bounty with that number", f"See them with `{money.p(ctx)}bounty`."))
            return
        if b["poster"] != ctx.author.id and not self.is_admin(ctx.author):
            await ctx.reply(embed=problem("Not yours", "Only the poster or an admin can take it down."))
            return
        self.close(b, "cancelled")
        back = f" {money.theme(ctx.guild.id).amount(b['reward'])} went back to <@{b['poster']}>." \
            if b["paid_by"] == "poster" else ""
        await ctx.reply(embed=embed("Taken down", f"Bounty #{b['id']} is off.{back}", WARN),
                        allowed_mentions=discord.AllowedMentions.none())

    @tasks.loop(minutes=10)
    async def expire_loop(self) -> None:
        rows = self.bot.storage._read("SELECT id, guild_id, poster, reward, task, kind, goal, channel_id, paid_by, "
                                      "status, winner, at, until FROM money_bounties WHERE status = 'open' AND until < ?",
                                      (time.time(),))
        for r in rows:
            from .style import HERE
            HERE.set(self.bot.get_guild(r[1]))
            with contextlib.suppress(Exception):
                self.close(self._b(r), "expired")

    @expire_loop.before_loop
    async def _before(self) -> None:
        await self.bot.wait_until_ready()

