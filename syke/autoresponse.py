"""Autoresponders, reaction triggers and auto-react channels.

Autoresponders (Manage Server):
    autoresponder add "ip" play.server.net          reply when someone says the trigger
    autoresponder add hello, Hi {user.mention}!     a comma also ends the trigger
        flags: --exact (whole message) · --contains (anywhere, even inside words) · --start · --reply · --delete
    autoresponder remove ip · autoresponder list · autoresponder clear

Reaction triggers & auto-react (Manage Messages):
    reactiontrigger add dead 💀                     react when a word appears (up to 3 emojis)
    reactiontrigger remove dead · reactiontrigger list
    autoreact #suggestions 👍 👎                    react to every message in a channel
    autoreact off #suggestions · autoreact list

By default triggers match whole words ("hi" won't fire on "this"). Real commands always win over a trigger,
each trigger has a short per-channel cooldown, and replies never ping @everyone or roles. Replies can be embed
scripts (`{embed}$v{…}`) and use variables like {user.mention} and {guild.name}.
"""

from __future__ import annotations

import contextlib
import logging
import re
import time

import discord
from discord.ext import commands

from . import removed
from .embedscript import build_vars, render
from .moderation import BRAND, DANGER, OK, WARN, embed, moderator

log = logging.getLogger("syke.autoresponse")

AR_KEY = "autoresponders"
RT_KEY = "reactiontriggers"
MAX_RESPONDERS = 50
MAX_TRIGGERS = 30
MAX_REACT_CHANNELS = 10
MAX_EMOJIS = 3
MAX_TRIGGER = 100
MAX_RESPONSE = 4000
COOLDOWN = 5.0
MODES = ("word", "exact", "contains", "start")


def matches(content: str, trigger: str, mode: str = "word") -> bool:
    c, t = (content or "").strip().lower(), (trigger or "").strip().lower()
    if not c or not t:
        return False
    if mode == "exact":
        return c == t
    if mode == "contains":
        return t in c
    if mode == "start":
        return c.startswith(t)
    return re.search(r"(?<!\w)" + re.escape(t) + r"(?!\w)", c) is not None


def split_trigger(text: str) -> tuple[str, str]:
    """`"ip" rest` / `ip, rest` / `ip rest` → ('ip', 'rest')."""
    text = text.strip()
    if text.startswith('"'):
        end = text.find('"', 1)
        if end > 0:
            return text[1:end].strip(), text[end + 1:].strip()
    if "," in text:
        head, _, tail = text.partition(",")
        if head.strip():
            return head.strip(), tail.strip()
    head, _, tail = text.partition(" ")
    return head.strip(), tail.strip()


def pop_flags(text: str) -> tuple[str, set[str]]:
    """Take trailing `--flag` words off the end."""
    words = text.split(" ")
    flags = set()
    while words and words[-1].startswith("--") and len(words[-1]) > 2:
        flags.add(words.pop()[2:].lower())
    return " ".join(words).strip(), flags


class AutoResponse(commands.Cog, name="Autoresponders"):
    def __init__(self, bot) -> None:
        self.bot = bot
        self.storage = bot.storage
        self._last: dict[tuple[int, str], float] = {}

    def _p(self, ctx) -> str:
        return self.bot.prefix_for(ctx.guild.id) if hasattr(self.bot, "prefix_for") else "!"

    def _responders(self, gid: int) -> list[dict]:
        return list((self.storage.get_config(gid, AR_KEY) or {}).get("items") or [])

    def _rt(self, gid: int) -> dict:
        return self.storage.get_config(gid, RT_KEY) or {}

    def _cool(self, channel_id: int, key: str) -> bool:
        """True if this trigger fired in this channel too recently."""
        now = time.monotonic()
        if now - self._last.get((channel_id, key), 0) < COOLDOWN:
            return True
        self._last[(channel_id, key)] = now
        return False

    async def _is_command(self, message) -> bool:
        get_context = getattr(self.bot, "get_context", None)
        if get_context is None:
            return False
        with contextlib.suppress(Exception):
            ctx = await get_context(message)
            return bool(ctx.valid)
        return False

    # --- listener ---

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        guild, author = message.guild, message.author
        if guild is None:
            return
        rt = self._rt(guild.id)
        channel_emojis = (rt.get("channels") or {}).get(str(message.channel.id)) or []
        human = not (author.bot or message.webhook_id) and bool(message.content)
        responder, triggers = None, []
        if human:                                           # word triggers and replies are for people only
            responder = next((r for r in self._responders(guild.id)
                              if matches(message.content, r["trigger"], r.get("match", "word"))), None)
            triggers = [t for t in (rt.get("items") or [])
                        if matches(message.content, t["trigger"], t.get("match", "word"))]
        if not (responder or triggers or channel_emojis):
            return
        if (responder or triggers) and await self._is_command(message):
            return                                          # a real command: let it run, don't also respond
        emojis = list(dict.fromkeys([*channel_emojis, *(e for t in triggers[:3] for e in t["emojis"])]))
        for e in emojis[:6]:
            with contextlib.suppress(discord.HTTPException):
                await message.add_reaction(e)
        if responder and not self._cool(message.channel.id, responder["trigger"].lower()):
            await self._respond(message, responder)

    async def _respond(self, message, responder: dict) -> None:
        out = render(responder["response"], build_vars(message.author, message.guild, message.channel))
        if not (out.content or out.embed):
            return
        mentions = discord.AllowedMentions(users=True, everyone=False, roles=False, replied_user=True)
        try:
            if responder.get("reply"):
                await message.reply(content=out.content, embed=out.embed, view=out.view, allowed_mentions=mentions)
            else:
                await message.channel.send(content=out.content, embed=out.embed, view=out.view,
                                           allowed_mentions=mentions)
        except discord.HTTPException:
            return
        if responder.get("delete") and message.channel.permissions_for(message.guild.me).manage_messages:
            removed.mark(message.id)
            with contextlib.suppress(discord.HTTPException):
                await message.delete()

    # --- autoresponder commands ---

    @commands.group(name="autoresponder", aliases=["autoresponders", "autoreply", "autoresponse", "responder"],
                    invoke_without_command=True, case_insensitive=True,
                    help="Reply automatically when someone says a trigger")
    @commands.guild_only()
    @moderator("manage_guild")
    async def autoresponder(self, ctx: commands.Context) -> None:
        p = self._p(ctx)
        await ctx.reply(embed=embed("💬 Autoresponders", f"`{p}autoresponder add \"ip\" play.server.net`\n"
                                    f"`{p}autoresponder add hello, Hi {{user.mention}}!`\n"
                                    "Flags at the end: `--exact` `--contains` `--start` `--reply` `--delete`\n"
                                    f"`{p}autoresponder list` · `{p}autoresponder remove <trigger>` · "
                                    f"`{p}autoresponder test <text>`\nReplies can be embed scripts — see "
                                    f"`{p}embed`.", BRAND))

    @autoresponder.command(name="add", aliases=["create", "new"], help='Add one: add "trigger" response [--flags]')
    async def ar_add(self, ctx: commands.Context, *, text: str) -> None:
        body, flags = pop_flags(text)
        trigger, response = split_trigger(body)
        if not trigger or not response:
            await ctx.reply(embed=embed("Need a trigger and a reply",
                                        f'`{self._p(ctx)}autoresponder add "ip" play.server.net`', WARN))
            return
        if len(trigger) > MAX_TRIGGER or len(response) > MAX_RESPONSE:
            await ctx.reply(embed=embed("Too long", f"Triggers up to {MAX_TRIGGER} characters, replies up to "
                                        f"{MAX_RESPONSE}.", WARN))
            return
        mode = next((m for m in ("exact", "contains", "start") if m in flags), "word")
        items = [r for r in self._responders(ctx.guild.id) if r["trigger"].lower() != trigger.lower()]
        if len(items) >= MAX_RESPONDERS:
            await ctx.reply(embed=embed("Too many", f"Up to {MAX_RESPONDERS} autoresponders.", WARN))
            return
        items.append({"trigger": trigger, "response": response, "match": mode, "reply": "reply" in flags,
                      "delete": "delete" in flags})
        self.storage.update_config(ctx.guild.id, AR_KEY, items=items)
        how = {"word": "says", "exact": "says exactly", "contains": "types anything containing",
               "start": "starts a message with"}[mode]
        extras = [x for x, on in (("as a reply", "reply" in flags), ("deleting their message", "delete" in flags))
                  if on]
        await ctx.reply(embed=embed("✅ Autoresponder added", f"When someone {how} **{discord.utils.escape_markdown(trigger)}**"
                                    f", SYKE replies{' ' + ' and '.join(extras) if extras else ''}.", OK))

    @autoresponder.command(name="remove", aliases=["delete", "del"], help="Remove one by its trigger")
    async def ar_remove(self, ctx: commands.Context, *, trigger: str) -> None:
        trigger = trigger.strip().strip('"')
        items = self._responders(ctx.guild.id)
        kept = [r for r in items if r["trigger"].lower() != trigger.lower()]
        if len(kept) == len(items):
            await ctx.reply(embed=embed("Not found", "No autoresponder with that trigger.", DANGER))
            return
        self.storage.update_config(ctx.guild.id, AR_KEY, items=kept)
        await ctx.reply(embed=embed("✅ Removed", f"**{discord.utils.escape_markdown(trigger)}** won't get a reply.", OK))

    @autoresponder.command(name="list", aliases=["all"], help="Every autoresponder here")
    async def ar_list(self, ctx: commands.Context) -> None:
        items = self._responders(ctx.guild.id)
        lines = []
        for r in items[:MAX_RESPONDERS]:
            preview = r["response"].replace("\n", " ")
            preview = "(embed)" if preview.lower().startswith("{embed}") else preview[:60]
            tags = "".join(f" `{t}`" for t in (r.get("match") if r.get("match") != "word" else None,
                                                "reply" if r.get("reply") else None,
                                                "delete" if r.get("delete") else None) if t)
            lines.append(f"**{discord.utils.escape_markdown(r['trigger'])}** → {discord.utils.escape_markdown(preview)}{tags}")
        await ctx.reply(embed=embed(f"💬 Autoresponders ({len(items)})", "\n".join(lines) or "None yet.", BRAND),
                        allowed_mentions=discord.AllowedMentions.none())

    @autoresponder.command(name="test", aliases=["check"], help="Which autoresponder would answer this text")
    async def ar_test(self, ctx: commands.Context, *, text: str) -> None:
        hit = next((r for r in self._responders(ctx.guild.id) if matches(text, r["trigger"], r.get("match", "word"))),
                   None)
        await ctx.reply(embed=embed("🔎 Test", f"That would trigger **{discord.utils.escape_markdown(hit['trigger'])}**."
                                    if hit else "Nothing would answer that.", BRAND if hit else WARN))

    @autoresponder.command(name="clear", aliases=["reset"], help="Remove all autoresponders")
    async def ar_clear(self, ctx: commands.Context) -> None:
        self.storage.update_config(ctx.guild.id, AR_KEY, items=None)
        await ctx.reply(embed=embed("Cleared", "Every autoresponder is gone.", WARN))

    # --- reaction triggers ---

    async def _valid_emojis(self, ctx, raw: list[str]) -> list[str] | None:
        """Check each emoji by reacting to the command message with it. None if any is unusable."""
        good = []
        for e in raw[:MAX_EMOJIS]:
            try:
                await ctx.message.add_reaction(e)
            except (discord.HTTPException, TypeError):
                await ctx.reply(embed=embed("Can't use that emoji", f"SYKE can't react with `{e}` — use a normal "
                                            "emoji or one from this server.", DANGER))
                return None
            good.append(e)
        return good

    @commands.group(name="reactiontrigger", aliases=["reactiontriggers", "reacttrigger", "rt"],
                    invoke_without_command=True, case_insensitive=True,
                    help="React with an emoji when someone says a word")
    @commands.guild_only()
    @moderator("manage_messages")
    async def reactiontrigger(self, ctx: commands.Context) -> None:
        p = self._p(ctx)
        await ctx.reply(embed=embed("😀 Reaction triggers", f"`{p}reactiontrigger add dead 💀` · "
                                    f"`{p}reactiontrigger add \"good morning\" ☀️ 👋`\n"
                                    f"`{p}reactiontrigger list` · `{p}reactiontrigger remove <trigger>`\n"
                                    f"Every message in a channel: `{p}autoreact #channel 👍 👎`", BRAND))

    @reactiontrigger.command(name="add", aliases=["create", "new"], help="add <trigger> <emoji> [emoji] [emoji]")
    async def rt_add(self, ctx: commands.Context, *, text: str) -> None:
        body, flags = pop_flags(text)
        trigger, rest = split_trigger(body)
        raw = rest.split()
        if not trigger or not raw:
            await ctx.reply(embed=embed("Need a trigger and an emoji", f"`{self._p(ctx)}reactiontrigger add dead 💀`",
                                        WARN))
            return
        cfg = self._rt(ctx.guild.id)
        items = [t for t in (cfg.get("items") or []) if t["trigger"].lower() != trigger.lower()]
        if len(items) >= MAX_TRIGGERS:
            await ctx.reply(embed=embed("Too many", f"Up to {MAX_TRIGGERS} reaction triggers.", WARN))
            return
        emojis = await self._valid_emojis(ctx, raw)
        if emojis is None:
            return
        mode = next((m for m in ("exact", "contains", "start") if m in flags), "word")
        items.append({"trigger": trigger[:MAX_TRIGGER], "emojis": emojis, "match": mode})
        self.storage.update_config(ctx.guild.id, RT_KEY, items=items)
        await ctx.reply(embed=embed("✅ Reaction trigger added", f"**{discord.utils.escape_markdown(trigger)}** → "
                                    f"{' '.join(emojis)}", OK))

    @reactiontrigger.command(name="remove", aliases=["delete", "del"], help="Remove a reaction trigger")
    async def rt_remove(self, ctx: commands.Context, *, trigger: str) -> None:
        trigger = trigger.strip().strip('"')
        cfg = self._rt(ctx.guild.id)
        items = cfg.get("items") or []
        kept = [t for t in items if t["trigger"].lower() != trigger.lower()]
        if len(kept) == len(items):
            await ctx.reply(embed=embed("Not found", "No reaction trigger with that word.", DANGER))
            return
        self.storage.update_config(ctx.guild.id, RT_KEY, items=kept)
        await ctx.reply(embed=embed("✅ Removed", f"No more reactions for **{discord.utils.escape_markdown(trigger)}**.", OK))

    @reactiontrigger.command(name="list", aliases=["all"], help="Every reaction trigger")
    async def rt_list(self, ctx: commands.Context) -> None:
        cfg = self._rt(ctx.guild.id)
        lines = [f"**{discord.utils.escape_markdown(t['trigger'])}** → {' '.join(t['emojis'])}"
                 for t in (cfg.get("items") or [])]
        chans = [f"<#{cid}> → {' '.join(e)}" for cid, e in (cfg.get("channels") or {}).items()]
        body = "\n".join(lines) or "No word triggers."
        if chans:
            body += "\n\n**Auto-react channels**\n" + "\n".join(chans)
        await ctx.reply(embed=embed("😀 Reaction triggers", body, BRAND))

    # --- auto-react channels ---

    @commands.group(name="autoreact", aliases=["autoreaction", "autoreactions"], invoke_without_command=True,
                    case_insensitive=True, help="React to every message in a channel: autoreact #ch 👍 👎")
    @commands.guild_only()
    @moderator("manage_messages")
    async def autoreact(self, ctx: commands.Context, channel: discord.TextChannel | None = None, *emojis: str) -> None:
        if channel is None or not emojis:
            await self.rt_list(ctx)
            return
        cfg = self._rt(ctx.guild.id)
        chans = dict(cfg.get("channels") or {})
        if str(channel.id) not in chans and len(chans) >= MAX_REACT_CHANNELS:
            await ctx.reply(embed=embed("Too many", f"Auto-react is on in {MAX_REACT_CHANNELS} channels already.", WARN))
            return
        perms = channel.permissions_for(ctx.guild.me)
        if not (perms.add_reactions and perms.read_message_history):
            await ctx.reply(embed=embed("SYKE needs permissions there", f"Give SYKE **Add Reactions** and **Read "
                                        f"Message History** in {channel.mention}.", DANGER))
            return
        good = await self._valid_emojis(ctx, list(emojis))
        if good is None:
            return
        chans[str(channel.id)] = good
        self.storage.update_config(ctx.guild.id, RT_KEY, channels=chans)
        await ctx.reply(embed=embed("✅ Auto-react on", f"Every message in {channel.mention} gets {' '.join(good)}.", OK))

    @autoreact.command(name="off", aliases=["remove", "stop"], help="Stop auto-reacting in a channel")
    async def autoreact_off(self, ctx: commands.Context, channel: discord.TextChannel) -> None:
        cfg = self._rt(ctx.guild.id)
        chans = dict(cfg.get("channels") or {})
        chans.pop(str(channel.id), None)
        self.storage.update_config(ctx.guild.id, RT_KEY, channels=chans)
        await ctx.reply(embed=embed("Auto-react off", f"No more automatic reactions in {channel.mention}.", WARN))

    @autoreact.command(name="list", help="Auto-react channels")
    async def autoreact_list(self, ctx: commands.Context) -> None:
        await self.rt_list(ctx)
