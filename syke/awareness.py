"""What SYKE notices: the moment he's talking in, and the habits of the people he's talking to.

Two blocks go into every yap and reply prompt, built only from what SYKE already sees (no extra AI calls):

* RIGHT NOW — the time and day where the server is (late night, weekend, Christmas in 6 days), who's in voice
  and what SYKE is playing, how busy the chat is, birthdays today, what just happened in the last few hours
  (who joined or left, bans and timeouts, boosts, big casino wins, weddings, new polls, badges), and yesterday's
  diary entry so he remembers the day before.
* HABITS — for the person he's answering, from their stored messages: when they're usually around (night owl,
  "up way past their usual time"), how active they've been lately ("quiet this week", "never stops talking"),
  and who they talk with most.

Other cogs report moments with `note(bot, guild_id, text)`; the Awareness cog collects joins, leaves, bans,
timeouts and boosts itself. Moments live in memory for a few hours; nothing is announced.
"""

from __future__ import annotations

import collections
import contextlib
import logging
import time
from datetime import date, datetime, timedelta

import discord
from discord.ext import commands

log = logging.getLogger("syke.awareness")

MOMENT_TTL = 4 * 3600          # how long something counts as "just happened"
MOMENTS_KEPT = 30
MOMENTS_SHOWN = 6
HABIT_DAYS = 30
HABIT_CACHE = 3600
BIG_WIN = 5_000                 # chips: a casino payout worth talking about

# (month, day): name. Fixed-date days people actually talk about.
SPECIAL_DAYS = {
    (1, 1): "New Year's Day", (2, 14): "Valentine's Day", (3, 17): "St. Patrick's Day", (4, 1): "April Fools' Day",
    (4, 20): "4/20", (5, 4): "Star Wars Day (May the 4th)", (6, 21): "the longest day of the year",
    (10, 31): "Halloween", (12, 24): "Christmas Eve", (12, 25): "Christmas Day", (12, 26): "Boxing Day",
    (12, 31): "New Year's Eve",
}
COUNTDOWNS = ((12, 25, "Christmas"), (12, 31, "New Year's Eve"), (10, 31, "Halloween"), (2, 14, "Valentine's Day"))

_MOMENTS: dict[int, collections.deque] = collections.defaultdict(lambda: collections.deque(maxlen=MOMENTS_KEPT))
_HABITS: dict[tuple[int, int], tuple[float, str]] = {}


# --- moments ---------------------------------------------------------------------------------------------------

def note(bot, guild_id: int | None, text: str) -> None:
    """Remember that something just happened in a server (shown to SYKE for a few hours, never posted)."""
    if not guild_id or not text:
        return
    _MOMENTS[guild_id].append((time.time(), " ".join(str(text).split())[:160]))


def recent(guild_id: int, now: float | None = None) -> list[tuple[float, str]]:
    now = now or time.time()
    return [(at, text) for at, text in _MOMENTS.get(guild_id, ()) if now - at <= MOMENT_TTL]


def ago(seconds: float) -> str:
    minutes = int(seconds // 60)
    if minutes < 1:
        return "just now"
    if minutes < 60:
        return f"{minutes} min ago"
    hours = minutes // 60
    return f"{hours}h ago"


def name_of(member) -> str:
    return getattr(member, "display_name", None) or getattr(member, "name", None) or "someone"


# --- the moment ------------------------------------------------------------------------------------------------

def part_of_day(hour: int) -> str:
    if hour < 5:
        return "the middle of the night"
    if hour < 7:
        return "very early morning"
    if hour < 12:
        return "morning"
    if hour < 14:
        return "midday"
    if hour < 18:
        return "afternoon"
    if hour < 22:
        return "evening"
    return "late night"


def calendar_line(moment: datetime) -> str:
    """'Saturday 19 Dec, 02:17 — the middle of the night, weekend · Christmas in 6 days'."""
    bits = [f"{moment.strftime('%A')} {moment.day} {moment.strftime('%b')}, {moment.strftime('%H:%M')} — "
            f"{part_of_day(moment.hour)}"]
    weekday = moment.weekday()
    if weekday >= 5 or (weekday == 4 and moment.hour >= 17):
        bits.append("weekend")
    elif weekday == 0 and moment.hour < 12:
        bits.append("Monday morning")
    special = SPECIAL_DAYS.get((moment.month, moment.day))
    if special:
        bits.append(f"today is {special}")
    today = moment.date()
    for month, day, name in COUNTDOWNS:
        target = date(today.year, month, day)
        days = (target - today).days
        if 1 <= days <= 10:
            bits.append(f"{name} in {days} day{'s' if days != 1 else ''}")
            break
    return bits[0] + ("" if len(bits) == 1 else " · " + " · ".join(bits[1:]))


def voice_lines(bot, guild, limit: int = 3) -> list[str]:
    """Who's in voice right now (busiest channels first), and what SYKE is playing."""
    rooms = []
    for channel in getattr(guild, "voice_channels", None) or []:
        people = [m for m in getattr(channel, "members", []) if not getattr(m, "bot", False)]
        if people:
            names = []
            for m in people[:6]:
                state = getattr(m, "voice", None)
                tag = " (streaming)" if getattr(state, "self_stream", False) else (
                    " (muted)" if getattr(state, "self_mute", False) else "")
                names.append(name_of(m) + tag)
            more = f" +{len(people) - 6}" if len(people) > 6 else ""
            rooms.append((len(people), f"🔊 {channel.name}: {', '.join(names)}{more}"))
    lines = [text for _, text in sorted(rooms, key=lambda r: -r[0])[:limit]]
    music = bot.get_cog("Music") if hasattr(bot, "get_cog") else None
    player = getattr(music, "players", {}).get(getattr(guild, "id", 0)) if music else None
    track = getattr(player, "current", None)
    if track is not None:
        who = guild.get_member(track.requester) if getattr(track, "requester", None) else None
        by = f", picked by {name_of(who)}" if who is not None else ""
        lines.append(f"🎵 You're playing \"{track.label[:80]}\" in voice{by}"
                     + (f" ({len(player.queue)} more queued)" if getattr(player, "queue", None) else ""))
    return lines


def pace_line(channel, chat_times: list[float], now: float) -> str:
    """How busy this channel is: 'chat is busy', or 'it was dead for 3 hours before this'."""
    if not chat_times:
        return ""
    times = sorted(chat_times)
    if sum(1 for t in times if now - t <= 600) >= 12:
        return "chat is busy right now"
    if len(times) >= 2 and times[-1] - times[-2] >= 2 * 3600:
        return f"chat was dead for {int((times[-1] - times[-2]) // 3600)} hours before this"
    return ""


def birthdays_today(storage, guild_id: int, today: date) -> list[int]:
    people = (storage.get_config(guild_id, "birthdays") or {}).get("people") or {}
    out = []
    for uid, born in people.items():
        with contextlib.suppress(TypeError, ValueError, IndexError):
            if (int(born[0]), int(born[1])) == (today.month, today.day) and str(uid).isdigit():
                out.append(int(uid))
    return out


def yesterday_diary(storage, guild_id: int, today: date) -> str:
    day = (today - timedelta(days=1)).isoformat()
    with contextlib.suppress(Exception):
        rows = storage._read("SELECT text FROM persona_diary WHERE guild_id = ? AND day = ?", (guild_id, day))
        if rows and rows[0][0]:
            return " ".join(rows[0][0].split())[:320]
    return ""


def right_now(bot, guild, channel=None, chat_times: list[float] = (), now: float | None = None) -> str:
    """The RIGHT NOW block for a prompt. Never raises: anything it can't read is left out."""
    if guild is None:
        return ""
    now = now or time.time()
    lines = []
    with contextlib.suppress(Exception):
        tz = bot.tz_for(guild.id)
        moment = datetime.fromtimestamp(now, tz)
        lines.append(calendar_line(moment))
        members = getattr(guild, "member_count", None)
        joined = getattr(getattr(guild, "me", None), "joined_at", None)
        here = f"{guild.name}" + (f", {members:,} members" if members else "")
        if joined is not None:
            days = int((now - joined.timestamp()) // 86400)
            here += f", you've been here {days} day{'s' if days != 1 else ''}" if days >= 1 else ", you just got here"
        lines.append(here)
        pace = pace_line(channel, list(chat_times), now)
        if pace:
            lines.append(pace)
        lines += voice_lines(bot, guild)
        bdays = [guild.get_member(uid) for uid in birthdays_today(bot.storage, guild.id, moment.date())]
        bdays = [name_of(m) for m in bdays if m is not None]
        if bdays:
            lines.append("🎂 Birthday today: " + ", ".join(bdays[:4]))
        happened = recent(guild.id, now)[-MOMENTS_SHOWN:]
        if happened:
            lines.append("Just happened: " + "; ".join(f"{text} ({ago(now - at)})" for at, text in happened))
        diary = yesterday_diary(bot.storage, guild.id, moment.date())
        if diary:
            lines.append(f"Yesterday, from your diary: {diary}")
    return "\n".join(f"- {line}" for line in lines)


# --- habits ----------------------------------------------------------------------------------------------------

def describe_hours(hours: collections.Counter) -> str:
    total = sum(hours.values())
    if total < 20:
        return ""
    night = sum(hours[h] for h in (0, 1, 2, 3, 4))
    morning = sum(hours[h] for h in range(5, 11))
    if night / total >= 0.3:
        return "a night owl (lots of messages between midnight and 5am)"
    if morning / total >= 0.4:
        return "an early bird (mostly on in the morning)"
    peak = max(range(24), key=lambda h: hours[h] + hours[(h + 1) % 24])
    return f"usually around {peak:02d}:00–{(peak + 2) % 24:02d}:00"


def habits(bot, guild_id: int, user_id: int, now: float | None = None) -> str:
    """One line about someone's habits from their stored messages (cached for an hour)."""
    now = now or time.time()
    cached = _HABITS.get((guild_id, user_id))
    if cached and now - cached[0] < HABIT_CACHE:
        return cached[1]
    text = ""
    with contextlib.suppress(Exception):
        text = _habits(bot, guild_id, user_id, now)
    _HABITS[(guild_id, user_id)] = (now, text)
    return text


def _habits(bot, guild_id: int, user_id: int, now: float) -> str:
    storage = bot.storage
    rows = storage._read("SELECT created_at, reply_to FROM corpus WHERE guild_id = ? AND author_id = ? "
                         "AND COALESCE(created_at, 0) >= ?", (guild_id, user_id, now - HABIT_DAYS * 86400))
    times = [float(r[0]) for r in rows if r[0]]
    if len(times) < 10:
        return ""
    tz = bot.tz_for(guild_id)
    hours = collections.Counter(datetime.fromtimestamp(t, tz).hour for t in times)
    bits = []
    when = describe_hours(hours)
    if when:
        bits.append(when)
        hour = datetime.fromtimestamp(now, tz).hour
        share = (hours[hour] + hours[(hour - 1) % 24] + hours[(hour + 1) % 24]) / len(times)
        if share < 0.03 and len(times) >= 60:
            bits.append("it's an unusual time for them to be on")
    week = sum(1 for t in times if now - t <= 7 * 86400)
    before = sum(1 for t in times if 7 * 86400 < now - t <= 28 * 86400) / 3
    if before >= 20 and week <= before * 0.3:
        bits.append(f"much quieter than usual this week ({week} messages vs ~{int(before)} a week)")
    elif week >= 40 and week >= before * 2.5:
        bits.append(f"way more active than usual this week ({week} messages)")
    elif week >= 150:
        bits.append("one of the loudest people in the server lately")
    partners = collections.Counter(int(r[1]) for r in rows if r[1] and int(r[1]) != user_id)
    guild = bot.get_guild(guild_id) if hasattr(bot, "get_guild") else None
    friends = []
    for uid, _ in partners.most_common(4):
        member = guild.get_member(uid) if guild is not None else None
        if member is not None and not getattr(member, "bot", False):
            friends.append(name_of(member))
        if len(friends) == 3:
            break
    if friends:
        bits.append("talks with " + ", ".join(friends) + " the most")
    return "; ".join(bits)


# --- the cog: moments SYKE sees for himself ---------------------------------------------------------------------

class Awareness(commands.Cog, name="Awareness"):
    def __init__(self, bot) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        if not member.bot:
            note(self.bot, member.guild.id, f"{name_of(member)} just joined the server")

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member) -> None:
        if not member.bot:
            note(self.bot, member.guild.id, f"{name_of(member)} left the server")

    @commands.Cog.listener()
    async def on_member_ban(self, guild: discord.Guild, user) -> None:
        note(self.bot, guild.id, f"{name_of(user)} got banned")

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member) -> None:
        if before.premium_since is None and after.premium_since is not None:
            note(self.bot, after.guild.id, f"{name_of(after)} boosted the server")
        was = getattr(before, "timed_out_until", None)
        now = getattr(after, "timed_out_until", None)
        if now is not None and was != now and now > discord.utils.utcnow():
            minutes = int((now - discord.utils.utcnow()).total_seconds() // 60)
            note(self.bot, after.guild.id, f"{name_of(after)} got timed out ({minutes} min)")
