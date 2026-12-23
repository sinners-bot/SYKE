"""Insights for the dashboard: small daily counters, and the numbers built from them.

SYKE counts, per server and per UTC day: messages per channel, per hour and per member, joins and leaves, commands
used, what SYKE said on its own (yaps), and security blocks. Counts are kept in memory and written once a minute,
so a busy chat costs one small write a minute, not one per message. Nothing here stores what anyone wrote.
Moderation numbers come from the mod cases SYKE already keeps; ticket numbers from the ticket history.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

import discord
from discord.ext import commands, tasks

log = logging.getLogger("syke.insights")

KEEP_DAYS = 400
KIND_NAMES = {"vanity": "Vanity link", "unknown": "Unknown", "discovery": "Server Discovery", "widget": "Widget",
              "oauth": "Bot invite"}
FLUSH_SECONDS = 60


def today(now: float | None = None) -> str:
    return datetime.fromtimestamp(now if now is not None else time.time(), timezone.utc).strftime("%Y-%m-%d")


def day_list(days: int, now: float | None = None) -> list[str]:
    end = datetime.fromtimestamp(now if now is not None else time.time(), timezone.utc).date()
    return [(end - timedelta(days=n)).isoformat() for n in range(days - 1, -1, -1)]


class Counts:
    """In-memory counts waiting to be written: (guild, day, metric, key) -> amount."""

    def __init__(self) -> None:
        self.pending: Counter = Counter()

    def add(self, guild_id: int, metric: str, key: str = "", amount: int = 1, now: float | None = None) -> None:
        if guild_id:
            self.pending[(int(guild_id), today(now), metric, str(key))] += amount

    def drain(self) -> list[tuple[int, str, str, str, int]]:
        rows = [(g, d, m, k, v) for (g, d, m, k), v in self.pending.items() if v]
        self.pending.clear()
        return rows


class Insights(commands.Cog):
    """Counts what happens. No commands: the dashboard shows the numbers."""

    def __init__(self, bot) -> None:
        self.bot = bot
        self.counts: Counts = getattr(bot, "stat_counts", None) or Counts()
        bot.stat_counts = self.counts
        self._pruned = ""

    async def cog_load(self) -> None:
        self.flush.start()

    async def cog_unload(self) -> None:
        self.flush.cancel()
        await asyncio.to_thread(self.write)

    def write(self) -> None:
        rows = self.counts.drain()
        if rows:
            try:
                self.bot.storage.bump_stats(rows)
            except Exception:
                log.warning("Couldn't save %d insight counts", len(rows), exc_info=True)
        day = today()
        if day != self._pruned:
            self._pruned = day
            cutoff = (datetime.now(timezone.utc).date() - timedelta(days=KEEP_DAYS)).isoformat()
            with contextlib.suppress(Exception):
                self.bot.storage.prune_stats(cutoff)

    @tasks.loop(seconds=FLUSH_SECONDS)
    async def flush(self) -> None:
        await asyncio.to_thread(self.write)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.guild is None or message.author.bot or getattr(message, "webhook_id", None):
            return
        gid, now = message.guild.id, time.time()
        self.counts.add(gid, "msg", str(message.channel.id), now=now)
        self.counts.add(gid, "hour", str(datetime.fromtimestamp(now, timezone.utc).hour), now=now)
        self.counts.add(gid, "user", str(message.author.id), now=now)

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        self.counts.add(member.guild.id, "join", "bot" if member.bot else "")

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member) -> None:
        self.counts.add(member.guild.id, "leave", "bot" if member.bot else "")

    @commands.Cog.listener()
    async def on_command_completion(self, ctx: commands.Context) -> None:
        if ctx.guild is not None and ctx.command is not None:
            root = ctx.command.root_parent or ctx.command
            self.counts.add(ctx.guild.id, "cmd", root.name)

    @commands.Cog.listener()
    async def on_app_command_completion(self, interaction: discord.Interaction, command) -> None:
        if interaction.guild is not None:
            root = getattr(command, "root_parent", None) or command
            self.counts.add(interaction.guild.id, "cmd", getattr(root, "name", "?"))


def count(bot, guild_id: int | None, metric: str, key: str = "", amount: int = 1) -> None:
    """Count something from anywhere in SYKE (a yap, a security block); a no-op without the Insights cog."""
    counts = getattr(bot, "stat_counts", None)
    if counts is not None and guild_id:
        counts.add(guild_id, metric, key, amount)


# --- what the dashboard shows ---------------------------------------------------------------------------------

def _series(rows, days: list[str], metric: str, key: str | None = None) -> list[int]:
    by_day: Counter = Counter()
    for day, m, k, v in rows:
        if m == metric and (key is None or k == key):
            by_day[day] += int(v)
    return [by_day.get(d, 0) for d in days]


def _change(series: list[int]) -> float | None:
    """This half of the range against the half before, as a fraction (None when there's nothing to compare)."""
    half = len(series) // 2
    before, after = sum(series[:half]), sum(series[half:])
    return None if before == 0 else round((after - before) / before, 3)


def build(bot, guild, days: int = 30, now: float | None = None) -> dict:
    """Everything the Overview page charts, for one server over the last `days` days."""
    now = time.time() if now is None else now
    days = max(7, min(int(days or 30), 90))
    span = day_list(days, now)
    # Counts not written yet count too, so a fresh server sees its first messages right away.
    pending = [(d, m, k, v) for (g, d, m, k), v in getattr(getattr(bot, "stat_counts", None), "pending", {}).items()
               if g == guild.id and d >= span[0]]
    rows = list(bot.storage.stats(guild.id, span[0])) + pending
    since = now - days * 86400
    tz_offset = 0
    with contextlib.suppress(Exception):
        tz_offset = int(datetime.now(bot.tz_for(guild.id)).utcoffset().total_seconds() // 3600)

    messages = _series(rows, span, "msg")
    hours_utc = Counter()
    channels: Counter = Counter()
    members: Counter = Counter()
    commands_used: Counter = Counter()
    yaps: Counter = Counter()
    security: Counter = Counter()
    for day, metric, key, value in rows:
        if metric == "hour":
            hours_utc[int(key)] += int(value)
        elif metric == "msg":
            channels[key] += int(value)
        elif metric == "user":
            members[key] += int(value)
        elif metric == "cmd":
            commands_used[key] += int(value)
        elif metric == "yap":
            yaps[key] += int(value)
        elif metric == "security":
            security[key] += int(value)
    hours = [hours_utc.get((h - tz_offset) % 24, 0) for h in range(24)]

    def channel_name(cid: str) -> str:
        channel = guild.get_channel(int(cid)) if cid.isdigit() else None
        return f"#{channel.name}" if channel is not None else "deleted channel"

    def person(uid: str) -> dict:
        member = guild.get_member(int(uid)) if uid.isdigit() else None
        avatar = getattr(getattr(member, "display_avatar", None), "url", None)
        return {"id": uid, "name": getattr(member, "display_name", None) or "Someone who left", "avatar": avatar}

    joins = _series(rows, span, "join", "")
    leaves = _series(rows, span, "leave", "")
    cases = bot.storage.mod_case_rows(guild.id, since)
    case_days: dict[str, Counter] = defaultdict(Counter)
    actions: Counter = Counter()
    automod: Counter = Counter()
    for action, at, _user in cases:
        day = today(at)
        kind = "automod" if action.startswith("automod") else action
        case_days[day][kind] += 1
        if kind == "automod":
            automod[action[action.find("(") + 1:action.rfind(")")] if "(" in action else "other"] += 1
        else:
            actions[action] += 1
    invites: Counter = Counter()
    names: dict[int, str] = {}
    for inviter_id, inviter_name, kind, _at in bot.storage.join_rows(guild.id, since):
        if inviter_id:
            invites[inviter_id] += 1
            names[inviter_id] = inviter_name
        elif kind:
            invites[kind] += 1

    tickets = bot.storage.ticket_rows(guild.id, since)
    responses = [t["first_response"] for t in tickets if t.get("first_response")]
    ratings = [t["rating"] for t in tickets if t.get("rating")]
    ticket_days = Counter(today(t["closed_at"]) for t in tickets)

    first = bot.storage.first_stats_day(guild.id)
    return {
        "days": span,
        "since": first,
        "timezone": str(bot.tz_for(guild.id)),
        "activity": {
            "messages": messages,
            "total": sum(messages),
            "change": _change(messages),
            "hours": hours,
            "channels": [{"name": channel_name(c), "count": n} for c, n in channels.most_common(8)],
            "members": [{**person(u), "count": n} for u, n in members.most_common(8)],
            "active_members": len(members),
        },
        "members": {
            "count": getattr(guild, "member_count", None) or len(getattr(guild, "members", []) or []),
            "joins": joins,
            "leaves": leaves,
            "net": sum(joins) - sum(leaves),
            "invites": [{"name": (names.get(k) or "Someone") if isinstance(k, int) else KIND_NAMES.get(k, k.title()),
                         "count": n} for k, n in invites.most_common(6)],
        },
        "moderation": {
            "cases": [sum(case_days[d].values()) for d in span],
            "total": len(cases),
            "actions": [{"name": a, "count": n} for a, n in actions.most_common()],
            "automod": [{"name": a, "count": n} for a, n in automod.most_common()],
            "security": [{"name": a, "count": n} for a, n in security.most_common()],
        },
        "syke": {
            "yaps": _series(rows, span, "yap"),
            "yap_kinds": [{"name": k, "count": n} for k, n in yaps.most_common()],
            "commands": [{"name": k, "count": n} for k, n in commands_used.most_common(8)],
            "command_total": sum(commands_used.values()),
            "tickets": {
                "closed": len(tickets),
                "per_day": [ticket_days.get(d, 0) for d in span],
                "first_response": round(sorted(responses)[len(responses) // 2]) if responses else None,
                "rating": round(sum(ratings) / len(ratings), 2) if ratings else None,
                "ratings": len(ratings),
            },
        },
    }
