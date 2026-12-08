"""Reminders: `remind 2h feed the cat` — SYKE pings you when the time's up, even after a restart.

    remind 2h feed the cat          also: `remind in 2 hours …`, `remind me 1h30m …`, `remind tomorrow …`
    remind list                     your reminders (or `reminders`)
    remind cancel <id>              drop one;  `remind clear` drops them all

Reminders live in SQLite; a loop delivers them in the channel they were set in, or by DM if that channel is gone
or SYKE can't post there. Works in DMs too.
"""

from __future__ import annotations

import contextlib
import logging
import re
import time

import discord
from discord.ext import commands, tasks

from .moderation import BRAND, DANGER, OK, WARN, embed, human_duration, parse_duration

log = logging.getLogger("syke.reminders")

MIN_SECONDS = 30
MAX_SECONDS = 365 * 86400
MAX_ACTIVE = 25
MAX_TEXT = 1000
LATE = 120                                   # a reminder this overdue says SYKE was offline
FILLER = {"in", "me", "to", "after", "about"}
EXTRA_UNITS = {"mo": 30 * 86400, "mos": 30 * 86400, "month": 30 * 86400, "months": 30 * 86400,
               "y": 365 * 86400, "yr": 365 * 86400, "yrs": 365 * 86400, "year": 365 * 86400, "years": 365 * 86400}
WORDS = {"tomorrow": 86400, "tmrw": 86400, "tonight": 6 * 3600, "later": 3600, "soon": 15 * 60}
_EXTRA = re.compile(r"(\d+)\s*([a-z]+)$")


def _one(token: str) -> int | None:
    token = token.lower().strip(",.")
    if token in WORDS:
        return WORDS[token]
    seconds = parse_duration(token)
    if seconds is not None:
        return seconds
    m = _EXTRA.fullmatch(token)
    if m and m.group(2) in EXTRA_UNITS:
        return int(m.group(1)) * EXTRA_UNITS[m.group(2)]
    return None


def parse_when(text: str) -> tuple[int | None, str]:
    """Split `in 2 hours feed the cat` into (7200, 'feed the cat'). Seconds is None if no time leads the text."""
    words = text.split()
    i = 0
    while i < len(words) and words[i].lower() in FILLER:
        i += 1
    total, found = 0, False
    while i < len(words):
        w = words[i]
        one = None
        if w.isdigit() and i + 1 < len(words):                       # "2 hours" written as two words
            one = _one(w + words[i + 1])
            if one is not None:
                i += 1
        if one is None:
            one = _one(w)                                            # a bare number still means minutes
        if one is None:
            break
        total += one
        found = True
        i += 1
        if i < len(words) and words[i].lower() in ("and", ","):
            i += 1
    while i < len(words) and words[i].lower() in ("to", "that", "-", "—"):
        i += 1
    return (total if found else None), " ".join(words[i:])


class Reminders(commands.Cog, name="Reminders"):
    def __init__(self, bot) -> None:
        self.bot = bot
        self.storage = bot.storage

    async def cog_load(self) -> None:
        self._deliver.start()

    def cog_unload(self) -> None:
        self._deliver.cancel()

    def _p(self, ctx) -> str:
        gid = ctx.guild.id if ctx.guild else None
        if gid and hasattr(self.bot, "prefix_for"):
            return self.bot.prefix_for(gid)
        return getattr(getattr(self.bot, "settings", None), "default_prefix", "!")

    # --- delivery ---

    def _card(self, text: str, created: float, jump: str, late: float) -> discord.Embed:
        card = discord.Embed(title="⏰ Reminder", description=text, colour=BRAND)
        bits = [f"set <t:{int(created)}:R>"] if created else []
        if jump:
            bits.append(f"[original message]({jump})")
        if late > LATE:
            bits.append(f"late by {human_duration(late)} — SYKE was offline")
        if bits:
            card.add_field(name="​", value=" · ".join(bits), inline=False)
        return card

    async def deliver_due(self, now: float | None = None) -> int:
        now = time.time() if now is None else now
        sent = 0
        for rid, uid, gid, cid, due, text, jump, created in self.storage.due_reminders(now):
            card = self._card(text, created, jump, now - due)
            delivered = False
            channel = self.bot.get_channel(cid) if cid else None
            if channel is not None and gid:
                perms = channel.permissions_for(channel.guild.me)
                if perms.send_messages and perms.embed_links:
                    with contextlib.suppress(discord.HTTPException):
                        await channel.send(content=f"<@{uid}>", embed=card,
                                           allowed_mentions=discord.AllowedMentions(users=[discord.Object(uid)],
                                                                                    everyone=False, roles=False))
                        delivered = True
            if not delivered:
                user = self.bot.get_user(uid)
                if user is None:
                    with contextlib.suppress(discord.HTTPException):
                        user = await self.bot.fetch_user(uid)
                if user is not None:
                    with contextlib.suppress(discord.HTTPException):
                        await user.send(embed=card)
                        delivered = True
            self.storage.delete_reminder(rid)            # delivered or undeliverable: never loop on it
            sent += delivered
        return sent

    @tasks.loop(seconds=10)
    async def _deliver(self) -> None:
        await self.deliver_due()

    @_deliver.before_loop
    async def _ready(self) -> None:
        await self.bot.wait_until_ready()

    # --- commands ---

    @commands.group(name="remind", aliases=["remindme", "reminder"], invoke_without_command=True,
                    case_insensitive=True, help="Get pinged later: remind 2h feed the cat")
    async def remind(self, ctx: commands.Context, *, request: str = "") -> None:
        p = self._p(ctx)
        seconds, text = parse_when(request)
        if seconds is None:
            await ctx.reply(embed=embed("⏰ Reminders", f"`{p}remind 2h feed the cat` · `{p}remind in 3 days call "
                                        f"mum` · `{p}remind tomorrow dentist`\n`{p}remind list` · "
                                        f"`{p}remind cancel <id>`", BRAND))
            return
        if not MIN_SECONDS <= seconds <= MAX_SECONDS:
            await ctx.reply(embed=embed("Pick another time", "Reminders go from 30 seconds to 1 year.", WARN))
            return
        text = (text.strip() or "(you didn't say what — but here's your reminder)")[:MAX_TEXT]
        if len(self.storage.reminders_of(ctx.author.id)) >= MAX_ACTIVE:
            await ctx.reply(embed=embed("Too many reminders", f"You have {MAX_ACTIVE} already. Drop one with "
                                        f"`{p}remind cancel <id>`.", WARN))
            return
        now = time.time()
        due = now + seconds
        rid = self.storage.add_reminder(ctx.author.id, ctx.guild.id if ctx.guild else 0, ctx.channel.id, due,
                                        text, getattr(ctx.message, "jump_url", "") or "", now)
        await ctx.reply(embed=embed("⏰ Got it", f"I'll remind you <t:{int(due)}:R> (<t:{int(due)}:f>):\n> "
                                    f"{discord.utils.escape_markdown(text)[:300]}\n\nCancel: `{p}remind cancel {rid}`",
                                    OK), allowed_mentions=discord.AllowedMentions.none())

    @remind.command(name="list", aliases=["all", "mine"], help="Your reminders")
    async def rm_list(self, ctx: commands.Context) -> None:
        rows = self.storage.reminders_of(ctx.author.id)
        lines = [f"`{rid}` <t:{int(due)}:R> — {discord.utils.escape_markdown(text)[:80]}"
                 for rid, _, _, due, text, _ in rows]
        await ctx.reply(embed=embed("⏰ Your reminders", "\n".join(lines) or "None set.", BRAND),
                        allowed_mentions=discord.AllowedMentions.none())

    @commands.command(name="reminders", help="Your reminders")
    async def reminders_cmd(self, ctx: commands.Context) -> None:
        await self.rm_list(ctx)

    @remind.command(name="cancel", aliases=["delete", "remove", "del"], help="Drop a reminder by its id")
    async def rm_cancel(self, ctx: commands.Context, reminder_id: int) -> None:
        if self.storage.cancel_reminder(ctx.author.id, reminder_id):
            await ctx.reply(embed=embed("✅ Cancelled", f"Reminder `{reminder_id}` is gone.", OK))
        else:
            await ctx.reply(embed=embed("Not found", f"You don't have a reminder `{reminder_id}`.", DANGER))

    @remind.command(name="clear", aliases=["cancelall"], help="Drop all your reminders")
    async def rm_clear(self, ctx: commands.Context) -> None:
        rows = self.storage.reminders_of(ctx.author.id)
        for rid, *_ in rows:
            self.storage.cancel_reminder(ctx.author.id, rid)
        await ctx.reply(embed=embed("✅ Cleared", f"Dropped {len(rows)} reminder{'s' if len(rows) != 1 else ''}.", OK))
