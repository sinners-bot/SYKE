"""Counting and word-chain channels: two simple games that keep a chat busy.

**Counting:** count up one at a time, never twice in a row. Sums work too (`4*5` counts as 20). A wrong number or a
double turn ruins the run and it starts again from 1. SYKE reacts ✅ on each count, 💯 every hundred and 🏆 when the
server beats its best, and calls out anyone who deletes or edits their number.

**Word chain:** each word starts with the last letter of the one before (`apple` → `egg` → `goat`), no repeats in a
chain, never twice in a row, and it has to be a real English word. A mistake ends the chain; any word starts a new one.

    counting #channel · counting off · counting top · counting reset   (setup needs Manage Channels)
    wordchain #channel · wordchain off · wordchain top · wordchain allow <word> · wordchain dictionary on|off

Other messages in these channels are left alone, so people can still chat there.
"""

from __future__ import annotations

import asyncio
import gzip
from array import array
import logging
import re
from pathlib import Path

import discord
from discord.ext import commands

from .learn import CalcError, calculate
from .moderation import OK, WARN, embed, moderator, problem
from .style import DOT

log = logging.getLogger("syke.chaingames")

COUNT_KEY = "counting"
WORD_KEY = "wordchain"
WORDS_DIR = Path(__file__).parent / "assets" / "words"
LEADING_SUM = re.compile(r"^\s*(\(?[0-9][0-9\s+\-*/×÷().^]*)")
WORD = re.compile(r"^[a-z]+(?:['-][a-z]+)*$")
MAX_USED = 2000                      # words remembered per chain
TOP = 10


# --- the dictionary ------------------------------------------------------------------------------------------------

class Dictionary:
    """172k words kept as one sorted bytes blob and searched by halves: a couple of MB instead of a big set."""

    def __init__(self) -> None:
        self._blob: bytes | None = None
        self._starts: array = array("I")
        self._extra: set[str] = set()

    def load(self) -> None:
        if self._blob is not None:
            return
        try:
            blob = gzip.decompress((WORDS_DIR / "enable1.txt.gz").read_bytes())
        except OSError:
            log.warning("Word list missing; word chain accepts any word")
            blob = b""
        self._blob = blob
        starts = array("I", [0]) if blob else array("I")
        at = blob.find(b"\n")
        while at != -1 and at + 1 < len(blob):
            starts.append(at + 1)
            at = blob.find(b"\n", at + 1)
        self._starts = starts
        try:
            self._extra = set((WORDS_DIR / "extra.txt").read_text().split())
        except OSError:
            self._extra = set()

    def _word(self, n: int) -> bytes:
        start = self._starts[n]
        end = self._blob.find(b"\n", start)
        return self._blob[start:end if end != -1 else len(self._blob)].strip()

    def __contains__(self, word: str) -> bool:
        self.load()
        if word in self._extra:
            return True
        if not self._starts:
            return True                                   # no list on this machine: don't block the game
        want = word.encode()
        lo, hi = 0, len(self._starts)
        while lo < hi:
            mid = (lo + hi) // 2
            if self._word(mid) < want:
                lo = mid + 1
            else:
                hi = mid
        return lo < len(self._starts) and self._word(lo) == want


WORDS = Dictionary()


# --- the rules (pure, so they're easy to test) ---------------------------------------------------------------------

def read_count(content: str) -> int | None:
    """The number a message counts: a plain number or a sum at the start (`57`, `50+7 nice`). None if it isn't one."""
    match = LEADING_SUM.match(content or "")
    if not match:
        return None
    expr = match[1].strip()
    if not expr:
        return None
    try:
        value = calculate(expr)
    except (CalcError, ValueError, TypeError, OverflowError):
        return None
    if isinstance(value, float):
        if not value.is_integer():
            return None
        value = int(value)
    return value if isinstance(value, int) else None


def judge_count(state: dict, author_id: int, value: int) -> str:
    """ok, twice (same person again) or wrong."""
    if state.get("last_user") == author_id:
        return "twice"
    return "ok" if value == int(state.get("next") or 1) else "wrong"


def read_word(content: str) -> str | None:
    word = (content or "").strip().lower()
    return word if WORD.match(word) and len(word) >= 2 else None


def judge_word(state: dict, author_id: int, word: str, check_dictionary: bool = True,
               allowed: set[str] | None = None) -> str:
    """ok, twice, letter (wrong first letter), used, or fake (not a word)."""
    last = state.get("last_word")
    if last and state.get("last_user") == author_id:
        return "twice"
    if last and word[0] != last[-1]:
        return "letter"
    if word in set(state.get("used") or []):
        return "used"
    if check_dictionary and word not in (allowed or set()) and word not in WORDS \
            and not all(part in WORDS for part in re.split(r"['-]", word)):
        return "fake"
    return "ok"


COUNT_RULES = ("🔢 Counting", "Count up from **1**, one number each.\n• You can't count twice in a row\n"
               "• A wrong number starts it again from 1\n• Sums work too: `4*5` counts as 20\n"
               "• Chatting is fine: only numbers count")
WORD_RULES = ("🔤 Word chain", "Each word starts with the **last letter** of the word before: `apple` → `egg` → "
              "`goat`.\n• One word per message, a real English word\n• No repeats in a chain, and not twice in a "
              "row\n• A mistake ends the chain; any word starts a new one")


async def begin(storage, guild_id: int, key: str, channel) -> bool:
    """Make `channel` the counting or word-chain channel (fresh run, scores kept) and post the rules."""
    fresh = {"next": 1, "last_user": None, "last_message": None} if key == COUNT_KEY else \
        {"last_word": None, "last_user": None, "used": [], "length": 0}
    storage.update_config(guild_id, key, channel=channel.id, **fresh)
    title, rules = COUNT_RULES if key == COUNT_KEY else WORD_RULES
    try:
        await channel.send(embed=embed(title, rules))
    except discord.HTTPException:
        return False
    return True


def bump(scores: dict, user_id: int) -> dict:
    out = dict(scores or {})
    out[str(user_id)] = int(out.get(str(user_id), 0)) + 1
    return out


def leaderboard(scores: dict) -> list[tuple[int, int]]:
    return sorted(((int(u), n) for u, n in (scores or {}).items()), key=lambda x: -x[1])[:TOP]


# --- the cog -------------------------------------------------------------------------------------------------------

class ChainGames(commands.Cog, name="Chain Games"):
    """Counting and word-chain channels."""

    def __init__(self, bot) -> None:
        self.bot = bot
        self.locks: dict[tuple[int, str], asyncio.Lock] = {}

    def p(self, ctx) -> str:
        return self.bot.prefix_for(ctx.guild.id) if hasattr(self.bot, "prefix_for") else "!"

    def lock(self, guild_id: int, game: str) -> asyncio.Lock:
        return self.locks.setdefault((guild_id, game), asyncio.Lock())

    def state(self, guild_id: int, key: str) -> dict:
        return self.bot.storage.get_config(guild_id, key)

    async def react(self, message, emoji: str) -> None:
        try:
            await message.add_reaction(emoji)
        except discord.HTTPException:
            pass

    async def say(self, channel, text: str) -> None:
        try:
            await channel.send(text, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            pass

    @commands.Cog.listener()
    async def on_message(self, message) -> None:
        if message.guild is None or message.author.bot or getattr(message, "webhook_id", None):
            return
        gid, cid = message.guild.id, message.channel.id
        counting = self.state(gid, COUNT_KEY)
        if counting.get("channel") == cid:
            await self.count(message)
            return
        words = self.state(gid, WORD_KEY)
        if words.get("channel") == cid:
            await self.chain(message)

    # counting

    async def count(self, message) -> None:
        value = read_count(message.content)
        if value is None:
            return
        gid = message.guild.id
        async with self.lock(gid, COUNT_KEY):
            state = self.state(gid, COUNT_KEY)
            verdict = judge_count(state, message.author.id, value)
            storage = self.bot.storage
            if verdict == "ok":
                best = int(state.get("best") or 0)
                storage.update_config(gid, COUNT_KEY, next=value + 1, last_user=message.author.id,
                                      last_message=message.id, best=max(best, value),
                                      scores=bump(state.get("scores"), message.author.id),
                                      total=int(state.get("total") or 0) + 1)
                beat = best >= 10 and value == best + 1                 # just passed the server's best
                await self.react(message, "🏆" if beat else "💯" if value % 100 == 0 else "✅")
                return
            reached = int(state.get("next") or 1) - 1
            storage.update_config(gid, COUNT_KEY, next=1, last_user=None, last_message=None,
                                  ruins=bump(state.get("ruins"), message.author.id))
        await self.react(message, "❌")
        why = "you can't count twice in a row" if verdict == "twice" else \
            f"the next number was **{reached + 1}**, not {value}"
        best = int(self.state(gid, COUNT_KEY).get("best") or 0)
        await self.say(message.channel, f"💥 {message.author.mention} ruined it at **{reached}**: {why}. "
                                        f"Start again from **1**. (Best: {best})")

    @commands.Cog.listener()
    async def on_raw_message_delete(self, payload) -> None:
        if payload.guild_id is None:
            return
        state = self.state(payload.guild_id, COUNT_KEY)
        if state.get("channel") != payload.channel_id or state.get("last_message") != payload.message_id:
            return
        channel = self.bot.get_channel(payload.channel_id) if hasattr(self.bot, "get_channel") else None
        if channel is not None:
            who = f"<@{state.get('last_user')}>" if state.get("last_user") else "Someone"
            await self.say(channel, f"🕵️ {who} deleted their number **{int(state.get('next') or 1) - 1}**. "
                                    f"The next number is **{state.get('next') or 1}**.")

    @commands.Cog.listener()
    async def on_raw_message_edit(self, payload) -> None:
        if payload.guild_id is None:
            return
        state = self.state(payload.guild_id, COUNT_KEY)
        if state.get("channel") != payload.channel_id or state.get("last_message") != payload.message_id:
            return
        content = (payload.data or {}).get("content")
        if content is None or read_count(content) == int(state.get("next") or 1) - 1:
            return
        channel = self.bot.get_channel(payload.channel_id) if hasattr(self.bot, "get_channel") else None
        if channel is not None:
            await self.say(channel, f"🕵️ <@{state.get('last_user')}> edited their number. It was "
                                    f"**{int(state.get('next') or 1) - 1}**; the next number is "
                                    f"**{state.get('next') or 1}**.")

    # word chain

    async def chain(self, message) -> None:
        word = read_word(message.content)
        if word is None:
            return
        gid = message.guild.id
        async with self.lock(gid, WORD_KEY):
            state = self.state(gid, WORD_KEY)
            allowed = set(state.get("allowed") or [])
            verdict = await asyncio.to_thread(judge_word, state, message.author.id, word,
                                              state.get("dictionary", True), allowed)
            storage = self.bot.storage
            if verdict == "ok":
                used = (list(state.get("used") or []) + [word])[-MAX_USED:]
                length = int(state.get("length") or 0) + 1
                best = int(state.get("best") or 0)
                storage.update_config(gid, WORD_KEY, last_word=word, last_user=message.author.id, used=used,
                                      length=length, best=max(best, length),
                                      scores=bump(state.get("scores"), message.author.id))
                await self.react(message, "🏆" if length > best and best >= 10 and length == best + 1
                                 else "🔥" if length % 25 == 0 else "✅")
                return
            length, last = int(state.get("length") or 0), state.get("last_word") or ""
            if verdict == "fake":
                await self.react(message, "❓")
                await self.say(message.channel, f"📖 **{word}** isn't in SYKE's dictionary. Try another word "
                                                f"starting with **{last[-1:].upper() or 'any letter'}**.")
                return
            storage.update_config(gid, WORD_KEY, last_word=None, last_user=None, used=[], length=0)
        await self.react(message, "❌")
        why = {"twice": "you can't go twice in a row",
               "letter": f"it had to start with **{last[-1:].upper()}**",
               "used": f"**{word}** was already used"}[verdict]
        await self.say(message.channel, f"💥 {message.author.mention} broke the chain at **{length}** words: {why}. "
                                        "Any word starts a new one.")

    # --- commands ---

    async def _board(self, ctx, key: str, title: str, unit: str) -> None:
        state = self.state(ctx.guild.id, key)
        rows = leaderboard(state.get("scores"))
        if not rows:
            await ctx.reply(embed=embed(title, "Nobody has played yet."))
            return
        medals = ["🥇", "🥈", "🥉"]
        lines = [f"{medals[i] if i < 3 else f'`{i + 1}.`'} <@{uid}> {DOT} **{n:,}** {unit}" for i, (uid, n) in
                 enumerate(rows)]
        best = int(state.get("best") or 0)
        await ctx.reply(embed=embed(title, "\n".join(lines) + f"\n\n🏆 Server best: **{best:,}**"),
                        allowed_mentions=discord.AllowedMentions.none())

    async def _setup(self, ctx, key: str, channel) -> None:
        other = WORD_KEY if key == COUNT_KEY else COUNT_KEY
        if self.state(ctx.guild.id, other).get("channel") == channel.id:
            await ctx.reply(embed=problem("That channel is taken", "It already runs the other game. Pick another."))
            return
        name = (COUNT_RULES if key == COUNT_KEY else WORD_RULES)[0]
        if not await begin(self.bot.storage, ctx.guild.id, key, channel):
            await ctx.reply(embed=problem("SYKE can't post there", f"Give SYKE Send Messages and Add Reactions in "
                                                                   f"{channel.mention}."))
            return
        await ctx.reply(embed=embed(f"{name} is on", f"In {channel.mention}.", OK))

    @commands.group(name="counting", aliases=["count"], invoke_without_command=True, case_insensitive=True,
                    help="The counting channel")
    @commands.guild_only()
    async def counting(self, ctx: commands.Context, channel: discord.TextChannel | None = None) -> None:
        if channel is not None:                      # `counting #channel` is `counting setup #channel`
            if await self.counting_setup.can_run(ctx):
                await ctx.invoke(self.counting_setup, channel=channel)
            return
        state = self.state(ctx.guild.id, COUNT_KEY)
        if not state.get("channel"):
            await ctx.reply(embed=problem("No counting channel", f"An admin can run `{self.p(ctx)}counting #channel`."))
            return
        await ctx.reply(embed=embed("🔢 Counting", f"In <#{state['channel']}> {DOT} next number **"
                                    f"{state.get('next') or 1}** {DOT} best **{int(state.get('best') or 0):,}**"))

    @counting.command(name="setup", aliases=["set", "channel"], help="Make a channel the counting channel")
    @moderator("manage_channels")
    async def counting_setup(self, ctx: commands.Context, channel: discord.TextChannel) -> None:
        await self._setup(ctx, COUNT_KEY, channel)

    @counting.command(name="top", aliases=["leaderboard", "lb"], help="Who counted the most")
    async def counting_top(self, ctx: commands.Context) -> None:
        await self._board(ctx, COUNT_KEY, "🔢 Top counters", "counts")

    @counting.command(name="reset", help="Start the count again from 1")
    @moderator("manage_channels")
    async def counting_reset(self, ctx: commands.Context) -> None:
        self.bot.storage.update_config(ctx.guild.id, COUNT_KEY, next=1, last_user=None, last_message=None)
        await ctx.reply(embed=embed("🔢 Reset", "The next number is **1**.", OK))

    @counting.command(name="off", aliases=["disable"], help="Switch counting off")
    @moderator("manage_channels")
    async def counting_off(self, ctx: commands.Context) -> None:
        self.bot.storage.update_config(ctx.guild.id, COUNT_KEY, channel=None)
        await ctx.reply(embed=embed("🔢 Counting off", "The scores are kept if you switch it on again.", WARN))

    @commands.group(name="wordchain", aliases=["wordchains", "chain"], invoke_without_command=True,
                    case_insensitive=True, help="The word-chain channel")
    @commands.guild_only()
    async def wordchain(self, ctx: commands.Context, channel: discord.TextChannel | None = None) -> None:
        if channel is not None:                      # `wordchain #channel` is `wordchain setup #channel`
            if await self.wordchain_setup.can_run(ctx):
                await ctx.invoke(self.wordchain_setup, channel=channel)
            return
        state = self.state(ctx.guild.id, WORD_KEY)
        if not state.get("channel"):
            await ctx.reply(embed=problem("No word-chain channel", f"An admin can run `{self.p(ctx)}wordchain "
                                                                   "#channel`."))
            return
        last = state.get("last_word")
        nxt = f"next word starts with **{last[-1].upper()}**" if last else "any word starts a chain"
        await ctx.reply(embed=embed("🔤 Word chain", f"In <#{state['channel']}> {DOT} {nxt} {DOT} chain "
                                    f"**{int(state.get('length') or 0)}** {DOT} best **{int(state.get('best') or 0)}**"))

    @wordchain.command(name="setup", aliases=["set", "channel"], help="Make a channel the word-chain channel")
    @moderator("manage_channels")
    async def wordchain_setup(self, ctx: commands.Context, channel: discord.TextChannel) -> None:
        await self._setup(ctx, WORD_KEY, channel)

    @wordchain.command(name="top", aliases=["leaderboard", "lb"], help="Who chained the most words")
    async def wordchain_top(self, ctx: commands.Context) -> None:
        await self._board(ctx, WORD_KEY, "🔤 Top chainers", "words")

    @wordchain.command(name="allow", aliases=["add"], help="Let a word count even if it's not in the dictionary")
    @moderator("manage_channels")
    async def wordchain_allow(self, ctx: commands.Context, word: str) -> None:
        word = word.strip().lower()
        if not WORD.match(word):
            await ctx.reply(embed=problem("Letters only", "Words are letters, with ' or - inside."))
            return
        allowed = set(self.state(ctx.guild.id, WORD_KEY).get("allowed") or [])
        allowed.add(word)
        self.bot.storage.update_config(ctx.guild.id, WORD_KEY, allowed=sorted(allowed)[:500])
        await ctx.reply(embed=embed("📖 Word allowed", f"**{word}** counts in the word chain now.", OK))

    @wordchain.command(name="dictionary", aliases=["dict"], help="Check words against the dictionary: on|off")
    @moderator("manage_channels")
    async def wordchain_dictionary(self, ctx: commands.Context, switch: str) -> None:
        on = switch.lower() in ("on", "yes", "true", "enable")
        self.bot.storage.update_config(ctx.guild.id, WORD_KEY, dictionary=on)
        await ctx.reply(embed=embed("📖 Dictionary " + ("on" if on else "off"),
                                    "Only real words count." if on else "Any word made of letters counts.", OK))

    @wordchain.command(name="off", aliases=["disable"], help="Switch the word chain off")
    @moderator("manage_channels")
    async def wordchain_off(self, ctx: commands.Context) -> None:
        self.bot.storage.update_config(ctx.guild.id, WORD_KEY, channel=None)
        await ctx.reply(embed=embed("🔤 Word chain off", "The scores are kept if you switch it on again.", WARN))
