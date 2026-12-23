"""Giveaways: a post with an Enter button, a timer, and random winners when it ends.

    giveaway start <time> [winners] <prize>      e.g. `giveaway start 2d 3w Nitro Classic`
    giveaway end <id> · giveaway reroll <id> [count] · giveaway cancel <id> · giveaway list
    (needs Manage Server or Manage Events; the dashboard can run them too)

Members press **Enter** to join and press it again to leave. A giveaway can ask for a role. Winners are picked
from people who are still in the server (and still have the role), announced in the channel, and SYKE checks
for finished giveaways every 15 seconds, also after a restart.
"""

from __future__ import annotations

import contextlib
import logging
import random
import re
import time

import discord
from discord.ext import commands, tasks

from .moderation import OK, embed, human_duration, parse_duration, problem
from .style import BRAND, DOT

log = logging.getLogger("syke.giveaways")

FEATURE = "giveaways"
MIN_SECONDS = 30
MAX_SECONDS = 60 * 86400
MAX_WINNERS = 20
ENTER_ID = r"syke:gw:(?P<gid>\d+)"
EDIT_GAP = 8                      # seconds between entry-count edits of the post


def can_host(member) -> bool:
    perms = getattr(member, "guild_permissions", None)
    return bool(perms and (perms.manage_guild or perms.manage_events or perms.administrator))


def card(row: dict, entries: int, guild=None) -> discord.Embed:
    """The giveaway post: running or finished."""
    ended = row["ended"]
    lines = []
    if row.get("details"):
        lines.append(row["details"][:800])
    if ended == 0:
        lines.append(f"**Ends** <t:{int(row['ends_at'])}:R> (<t:{int(row['ends_at'])}:f>)")
    elif ended == 2:
        lines.append("**Cancelled**")
    else:
        winners = row.get("winner_ids") or []
        lines.append("**Winner" + ("s" if len(winners) != 1 else "") + ":** "
                     + (", ".join(f"<@{w}>" for w in winners) if winners else "nobody entered"))
        lines.append(f"**Ended** <t:{int(row['ends_at'])}:R>")
    lines.append(f"**Winners:** {row['winners']} {DOT} **Entries:** {entries}")
    if row.get("required_role"):
        lines.append(f"**Needs** <@&{row['required_role']}> to enter")
    if row.get("host_id"):
        lines.append(f"Hosted by <@{row['host_id']}>")
    colour = BRAND if ended == 0 else (0x4f545c if ended == 2 else OK)
    out = discord.Embed(title=f"🎉 {row['prize']}", description="\n".join(lines), colour=colour)
    out.set_footer(text=f"Giveaway #{row['id']}" + (" · press Enter to join, again to leave" if ended == 0 else ""))
    return out


class EnterButton(discord.ui.DynamicItem[discord.ui.Button], template=ENTER_ID):
    """Persistent: works on every giveaway post, also after a restart."""

    def __init__(self, giveaway_id: int, *, disabled: bool = False) -> None:
        super().__init__(discord.ui.Button(label="Enter", emoji="🎉", style=discord.ButtonStyle.success,
                                           custom_id=f"syke:gw:{giveaway_id}", disabled=disabled))
        self.giveaway_id = giveaway_id

    @classmethod
    async def from_custom_id(cls, interaction, item, match: re.Match):
        return cls(int(match["gid"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        cog = interaction.client.get_cog("Giveaways")
        if cog is None:
            await interaction.response.send_message("Giveaways aren't running right now.", ephemeral=True)
            return
        await cog.enter(interaction, self.giveaway_id)


def view_for(giveaway_id: int, running: bool) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    view.add_item(EnterButton(giveaway_id, disabled=not running))
    return view


class Giveaways(commands.Cog):
    def __init__(self, bot) -> None:
        self.bot = bot
        self._edited: dict[int, float] = {}

    async def cog_load(self) -> None:
        self.bot.add_dynamic_items(EnterButton)
        self.tick.start()

    async def cog_unload(self) -> None:
        self.tick.cancel()

    def p(self, ctx) -> str:
        return self.bot.display_prefix(ctx.guild.id) if ctx.guild else "!"

    # Running

    async def create(self, guild, channel, host, prize: str, seconds: int, winners: int = 1, details: str = "",
                     required_role: int | None = None) -> dict:
        """Post a giveaway. Raises ValueError with a readable reason."""
        prize = (prize or "").strip()
        if not prize:
            raise ValueError("Say what the prize is.")
        if not MIN_SECONDS <= seconds <= MAX_SECONDS:
            raise ValueError("A giveaway runs from 30 seconds up to 60 days.")
        winners = max(1, min(int(winners or 1), MAX_WINNERS))
        perms = channel.permissions_for(guild.me) if hasattr(channel, "permissions_for") else None
        if perms is not None and not (perms.send_messages and perms.embed_links):
            raise ValueError(f"SYKE can't post in {channel.mention}: it needs Send Messages and Embed Links there.")
        gid = self.bot.storage.add_giveaway(guild.id, channel.id, getattr(host, "id", 0), prize, winners,
                                            time.time() + seconds, details, required_role)
        row = self.bot.storage.giveaway(gid)
        message = await channel.send(embed=card(row, 0), view=view_for(gid, True))
        self.bot.storage.update_giveaway(gid, message_id=message.id)
        row["message_id"] = message.id
        return row

    async def enter(self, interaction: discord.Interaction, giveaway_id: int) -> None:
        row = self.bot.storage.giveaway(giveaway_id)
        if row is None or row["ended"] != 0 or row["ends_at"] <= time.time():
            await interaction.response.send_message("This giveaway has ended.", ephemeral=True)
            return
        member = interaction.user
        if row.get("required_role") and not any(r.id == row["required_role"] for r in getattr(member, "roles", [])):
            await interaction.response.send_message(f"You need <@&{row['required_role']}> to enter this one.",
                                                    ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
            return
        joined = self.bot.storage.toggle_entry(giveaway_id, member.id)
        await interaction.response.send_message(
            "🎉 You're in. Good luck! Press **Enter** again to leave." if joined else "You left the giveaway.",
            ephemeral=True)
        await self.refresh(row, interaction.message)

    async def refresh(self, row: dict, message=None, force: bool = False) -> None:
        """Update the entry count on the post, at most every few seconds."""
        now = time.monotonic()
        if not force and now - self._edited.get(row["id"], 0) < EDIT_GAP:
            return
        self._edited[row["id"]] = now
        if message is None:
            message = await self.fetch_post(row)
        if message is None:
            return
        with contextlib.suppress(discord.HTTPException):
            await message.edit(embed=card(row, self.bot.storage.entry_count(row["id"])),
                               view=view_for(row["id"], row["ended"] == 0))

    async def fetch_post(self, row: dict):
        guild = self.bot.get_guild(row["guild_id"])
        channel = guild.get_channel(row["channel_id"]) if guild else None
        if channel is None or not row.get("message_id"):
            return None
        try:
            return await channel.fetch_message(row["message_id"])
        except discord.HTTPException:
            return None

    def eligible(self, row: dict, guild) -> list[int]:
        people = []
        for uid in self.bot.storage.entries(row["id"]):
            member = guild.get_member(uid) if guild else None
            if member is None or member.bot:
                continue
            if row.get("required_role") and not any(r.id == row["required_role"] for r in member.roles):
                continue
            people.append(uid)
        return people

    async def finish(self, row: dict, reroll: int = 0) -> list[int]:
        """End a giveaway (or pick new winners) and announce them."""
        guild = self.bot.get_guild(row["guild_id"])
        pool = self.eligible(row, guild)
        if reroll:
            pool = [u for u in pool if u not in (row.get("winner_ids") or [])] or pool
        count = reroll or row["winners"]
        winners = random.sample(pool, min(count, len(pool))) if pool else []
        if reroll:
            row["winner_ids"] = [w for w in (row.get("winner_ids") or []) if w in pool][:max(0, row["winners"]
                                                                                              - len(winners))] + winners
        else:
            row["winner_ids"] = winners
        row["ended"] = 1
        if not reroll:
            row["ends_at"] = min(row["ends_at"], time.time())
        self.bot.storage.update_giveaway(row["id"], ended=1, winner_ids=row["winner_ids"], ends_at=row["ends_at"])
        message = await self.fetch_post(row)
        await self.refresh(row, message, force=True)
        channel = guild.get_channel(row["channel_id"]) if guild else None
        if channel is not None:
            if winners:
                text = (f"🎉 {'New winner' + ('s' if len(winners) > 1 else '') if reroll else 'Congratulations'} "
                        f"{', '.join(f'<@{w}>' for w in winners)}! You won **{row['prize']}**.")
            else:
                text = f"Nobody could win **{row['prize']}**: no eligible entries."
            with contextlib.suppress(discord.HTTPException):
                await channel.send(text, reference=message.to_reference(fail_if_not_exists=False) if message else None,
                                   allowed_mentions=discord.AllowedMentions(users=True))
        return winners

    async def cancel(self, row: dict) -> None:
        row["ended"] = 2
        self.bot.storage.update_giveaway(row["id"], ended=2)
        await self.refresh(row, force=True)

    @tasks.loop(seconds=15)
    async def tick(self) -> None:
        for row in self.bot.storage.due_giveaways(time.time()):
            try:
                await self.finish(row)
            except Exception:
                log.exception("Couldn't finish giveaway %s", row["id"])
                self.bot.storage.update_giveaway(row["id"], ended=1)

    @tick.before_loop
    async def before_tick(self) -> None:
        await self.bot.wait_until_ready()

    # Commands

    def find(self, ctx, ident: str) -> dict | None:
        text = (ident or "").strip().lstrip("#")
        link = re.search(r"/(\d+)$", text)
        row = None
        if link:
            row = self.bot.storage.giveaway_by_message(int(link.group(1)))
        elif text.isdigit():
            row = self.bot.storage.giveaway(int(text)) or self.bot.storage.giveaway_by_message(int(text))
        return row if row and row["guild_id"] == ctx.guild.id else None

    @commands.group(name="giveaway", aliases=["gw", "giveaways"], invoke_without_command=True,
                    case_insensitive=True, help="Run giveaways: giveaway start 1d 2w Nitro")
    @commands.guild_only()
    async def giveaway(self, ctx: commands.Context) -> None:
        p = self.p(ctx)
        await ctx.reply(embed=embed("🎉 Giveaways", (
            f"`{p}giveaway start 1d Nitro` starts one here for a day.\n"
            f"`{p}giveaway start 2h 3w Steam keys` gives three winners.\n"
            f"`{p}giveaway list` · `{p}giveaway end <id>` · `{p}giveaway reroll <id>` · `{p}giveaway cancel <id>`\n"
            "Hosting needs **Manage Server** or **Manage Events**. The dashboard has a Giveaways page too.")),
            ephemeral=True)

    @giveaway.command(name="start", aliases=["create", "new"])
    @commands.guild_only()
    async def giveaway_start(self, ctx: commands.Context, length: str, *, rest: str = "") -> None:
        if not can_host(ctx.author):
            await ctx.reply(embed=problem("Hosts only", "You need **Manage Server** or **Manage Events**."),
                            ephemeral=True)
            return
        seconds = parse_duration(length)
        if seconds is None:
            await ctx.reply(embed=problem("How long?", f"Like `{self.p(ctx)}giveaway start 1d Nitro` "
                                                       "(30s, 10m, 2h, 3d, 1w)."), ephemeral=True)
            return
        winners = 1
        found = re.match(r"^\s*(\d{1,2})\s*w(?:inners?)?\b\s*", rest, re.I)
        if found:
            winners, rest = int(found.group(1)), rest[found.end():]
        try:
            await self.create(ctx.guild, ctx.channel, ctx.author, rest, seconds, winners)
        except ValueError as error:
            await ctx.reply(embed=problem("Can't start it", str(error)), ephemeral=True)
            return
        with contextlib.suppress(discord.HTTPException):
            await ctx.message.add_reaction("🎉")

    @giveaway.command(name="list", aliases=["running"])
    @commands.guild_only()
    async def giveaway_list(self, ctx: commands.Context) -> None:
        rows = self.bot.storage.giveaways(ctx.guild.id, 10)
        if not rows:
            await ctx.reply(embed=embed("🎉 Giveaways", "None yet."), ephemeral=True)
            return
        lines = []
        for row in rows:
            state = (f"ends <t:{int(row['ends_at'])}:R>" if row["ended"] == 0 else
                     "cancelled" if row["ended"] == 2 else "ended")
            link = f"https://discord.com/channels/{row['guild_id']}/{row['channel_id']}/{row['message_id']}"
            lines.append(f"`#{row['id']}` [{row['prize'][:60]}]({link}) {DOT} {state} {DOT} "
                         f"{self.bot.storage.entry_count(row['id'])} entries")
        await ctx.reply(embed=embed("🎉 Giveaways", "\n".join(lines)), ephemeral=True)

    async def _host_action(self, ctx, ident: str, action: str, count: int = 0) -> None:
        if not can_host(ctx.author):
            await ctx.reply(embed=problem("Hosts only", "You need **Manage Server** or **Manage Events**."),
                            ephemeral=True)
            return
        row = self.find(ctx, ident)
        if row is None:
            await ctx.reply(embed=problem("Which giveaway?", f"Use its number from `{self.p(ctx)}giveaway list`, or a "
                                                             "link to its post."), ephemeral=True)
            return
        if action == "end":
            if row["ended"] != 0:
                await ctx.reply(embed=problem("Already over", "That giveaway isn't running."), ephemeral=True)
                return
            winners = await self.finish(row)
            await ctx.reply(embed=embed("Ended", f"{len(winners)} winner(s) picked.", OK), ephemeral=True)
        elif action == "reroll":
            if row["ended"] != 1:
                await ctx.reply(embed=problem("Not finished", "Only finished giveaways can be rerolled."),
                                ephemeral=True)
                return
            winners = await self.finish(row, reroll=max(1, min(count or 1, MAX_WINNERS)))
            await ctx.reply(embed=embed("Rerolled", f"{len(winners)} new winner(s).", OK), ephemeral=True)
        elif action == "cancel":
            if row["ended"] != 0:
                await ctx.reply(embed=problem("Already over", "That giveaway isn't running."), ephemeral=True)
                return
            await self.cancel(row)
            await ctx.reply(embed=embed("Cancelled", f"Giveaway #{row['id']} won't pick winners.", OK),
                            ephemeral=True)

    @giveaway.command(name="end", aliases=["stop", "finish"])
    @commands.guild_only()
    async def giveaway_end(self, ctx: commands.Context, ident: str) -> None:
        await self._host_action(ctx, ident, "end")

    @giveaway.command(name="reroll")
    @commands.guild_only()
    async def giveaway_reroll(self, ctx: commands.Context, ident: str, count: int = 1) -> None:
        await self._host_action(ctx, ident, "reroll", count)

    @giveaway.command(name="cancel", aliases=["delete"])
    @commands.guild_only()
    async def giveaway_cancel(self, ctx: commands.Context, ident: str) -> None:
        await self._host_action(ctx, ident, "cancel")


def length_text(seconds: float) -> str:
    return human_duration(seconds)
