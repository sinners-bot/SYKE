"""Autoresponders, reaction triggers and auto-react.

The easy way: `autoreact` (or `triggers`) opens a manager where you add, change and remove all three with forms and
channel pickers. Everything can be limited to channels you pick, and a server can have many of each.

Auto-react (Manage Messages): react to every message in the channels you pick. Make as many as you like, each with
its own channels, emojis and whether it's every message or only ones with pictures and videos.
    autoreact                                       the manager
    autoreact #memes #art 🔥 😂 [--media]           one rule for both channels
    autoreact off #memes · autoreact remove 2 · autoreact list

Reaction triggers (Manage Messages):
    reactiontrigger add dead 💀 [--in #general #memes]   react when a word appears (up to 3 emojis)
    reactiontrigger remove dead · reactiontrigger list

Autoresponders (Manage Server):
    autoresponder add "ip" play.server.net [--in #minecraft]
    autoresponder add hello, Hi {user.mention}!     a comma also ends the trigger
        flags: --exact (whole message) · --contains (anywhere, even inside words) · --start · --reply · --delete
    autoresponder remove ip · autoresponder list · autoresponder clear

By default triggers match whole words ("hi" won't fire on "this") and work in every channel. Real commands always
win over a trigger, each trigger has a short per-channel cooldown, and replies never ping @everyone or roles.
Replies can be embed scripts (`{embed}$v{…}`) and use variables like {user.mention} and {guild.name}.
"""

from __future__ import annotations

import contextlib
import logging
import re
import time

import emoji as emoji_lib

import discord
from discord.ext import commands

from . import removed
from .embedscript import build_vars, render
from .moderation import BRAND, DANGER, OK, WARN, embed, moderator
from .style import CardView, button

log = logging.getLogger("syke.autoresponse")

AR_KEY = "autoresponders"
RT_KEY = "reactiontriggers"
MAX_RESPONDERS = 50
MAX_TRIGGERS = 30
MAX_REACT_CHANNELS = 25            # auto-react rules
MAX_RULE_CHANNELS = 25
MAX_EMOJIS = 3
MAX_RULE_EMOJIS = 10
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


def react_rules(cfg: dict) -> list[dict]:
    """Auto-react rules: [{emojis, channels, only}]. Older servers kept one emoji list per channel."""
    if cfg.get("rules") is not None:
        return [dict(r) for r in cfg["rules"]]
    return [{"emojis": list(e), "channels": [str(cid)], "only": "all"} for cid, e in (cfg.get("channels") or {}).items()]


def in_scope(item: dict, channel) -> bool:
    """Whether a trigger, reply or rule works in this channel (no channels picked = everywhere). Threads count as
    their channel."""
    ids = [str(c) for c in (item.get("channels") or [])]
    if not ids:
        return True
    return str(getattr(channel, "id", "")) in ids or str(getattr(channel, "parent_id", None) or "") in ids


def has_media(message) -> bool:
    if getattr(message, "attachments", None) or getattr(message, "stickers", None):
        return True
    return any(getattr(e, "type", "") in ("image", "video", "gifv") or getattr(getattr(e, "image", None), "url", None)
               for e in getattr(message, "embeds", None) or [])


def pop_channels(text: str) -> tuple[str, list[str]]:
    """Take `--in #a #b` out of a command's text: (text without it, channel ids)."""
    m = re.search(r"\s--in((?:\s+(?:<#\d+>|\d{15,20}))+)", " " + text)
    if not m:
        return text, []
    ids = re.findall(r"\d{15,20}", m.group(1))
    start, end = m.start() - 1, m.end() - 1
    return (text[:max(0, start)] + text[end:]).strip(), list(dict.fromkeys(ids))


def where(item: dict) -> str:
    ids = item.get("channels") or []
    return "everywhere" if not ids else " ".join(f"<#{c}>" for c in ids[:8]) + (" …" if len(ids) > 8 else "")


_CUSTOM = re.compile(r"<a?:\w+:\d+>")
_SHORT = re.compile(r":([\w+-]{2,32}):")


def split_emojis(text: str, guild=None) -> tuple[list[str], list[str]]:
    """Every emoji in some text, however it's typed: with or without spaces (🔥😂👍), server emojis
    (<:pog:123>), or by name (:fire:, :pog:) the way people type them in forms. Returns (emojis, what wasn't one)."""
    found: list[tuple[int, str]] = []
    bad: list[str] = []
    by_name = {e.name.lower(): str(e) for e in getattr(guild, "emojis", ()) or ()}

    def take(m):
        found.append((m.start(), m.group(0)))
        return " " * len(m.group(0))
    rest = _CUSTOM.sub(take, text or "")

    def name(m):
        key = m.group(1).lower()
        value = by_name.get(key) or emoji_lib.emojize(f":{key}:", language="alias")
        if value != f":{key}:":
            found.append((m.start(), value))
            return " " * len(m.group(0))
        return m.group(0)
    rest = _SHORT.sub(name, rest)
    for item in emoji_lib.emoji_list(rest):
        found.append((item["match_start"], item["emoji"]))
        rest = rest[:item["match_start"]] + " " * (item["match_end"] - item["match_start"]) + rest[item["match_end"]:]
    for leftover in re.split(r"[\s,]+", rest):
        cleaned = leftover.replace("\ufe0f", "").replace("\u200d", "")
        if cleaned:
            bad.append(leftover)
    found.sort(key=lambda x: x[0])
    return list(dict.fromkeys(e for _, e in found)), bad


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
        channel_emojis = [e for r in react_rules(rt) if in_scope(r, message.channel) and r.get("channels")
                          and (r.get("only", "all") == "all" or has_media(message)) for e in r["emojis"]]
        human = not (author.bot or message.webhook_id) and bool(message.content)
        responder, triggers = None, []
        if human:                                           # word triggers and replies are for people only
            responder = next((r for r in self._responders(guild.id) if in_scope(r, message.channel)
                              and matches(message.content, r["trigger"], r.get("match", "word"))), None)
            triggers = [t for t in (rt.get("items") or []) if in_scope(t, message.channel)
                        and matches(message.content, t["trigger"], t.get("match", "word"))]
        if not (responder or triggers or channel_emojis):
            return
        if (responder or triggers) and await self._is_command(message):
            return                                          # a real command: let it run, don't also respond
        emojis = list(dict.fromkeys([*channel_emojis, *(e for t in triggers[:3] for e in t["emojis"])]))
        for e in emojis[:MAX_RULE_EMOJIS + MAX_EMOJIS]:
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
        await self.manager(ctx)

    @autoresponder.command(name="add", aliases=["create", "new"], help='Add one: add "trigger" response [--flags]')
    async def ar_add(self, ctx: commands.Context, *, text: str) -> None:
        text, channels = pop_channels(text)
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
        channels = [c for c in channels if ctx.guild.get_channel(int(c))][:MAX_RULE_CHANNELS]
        items.append({"trigger": trigger, "response": response, "match": mode, "reply": "reply" in flags,
                      "delete": "delete" in flags, "channels": channels})
        self.storage.update_config(ctx.guild.id, AR_KEY, items=items)
        how = {"word": "says", "exact": "says exactly", "contains": "types anything containing",
               "start": "starts a message with"}[mode]
        extras = [x for x, on in (("as a reply", "reply" in flags), ("deleting their message", "delete" in flags))
                  if on]
        await ctx.reply(embed=embed("✅ Autoresponder added", f"When someone {how} **{discord.utils.escape_markdown(trigger)}**"
                                    f" {'in ' + where({'channels': channels}) if channels else 'anywhere'}, SYKE replies"
                                    f"{' ' + ' and '.join(extras) if extras else ''}.", OK))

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
            lines.append(f"**{discord.utils.escape_markdown(r['trigger'])}** → {discord.utils.escape_markdown(preview)}{tags}"
                         + (f" · {where(r)}" if r.get("channels") else ""))
        await ctx.reply(embed=embed(f"💬 Autoresponders ({len(items)})", "\n".join(lines) or "None yet.", BRAND),
                        allowed_mentions=discord.AllowedMentions.none())

    @autoresponder.command(name="test", aliases=["check"], help="Which autoresponder would answer this text")
    async def ar_test(self, ctx: commands.Context, *, text: str) -> None:
        hit = next((r for r in self._responders(ctx.guild.id) if in_scope(r, ctx.channel)
                    and matches(text, r["trigger"], r.get("match", "word"))), None)
        await ctx.reply(embed=embed("🔎 Test", f"That would trigger **{discord.utils.escape_markdown(hit['trigger'])}**."
                                    if hit else "Nothing would answer that.", BRAND if hit else WARN))

    @autoresponder.command(name="clear", aliases=["reset"], help="Remove all autoresponders")
    async def ar_clear(self, ctx: commands.Context) -> None:
        self.storage.update_config(ctx.guild.id, AR_KEY, items=None)
        await ctx.reply(embed=embed("Cleared", "Every autoresponder is gone.", WARN))

    def remove(self, gid: int, kind: str, index: int) -> None:
        if kind == "rule":
            rules = react_rules(self._rt(gid))
            if 0 <= index < len(rules):
                rules.pop(index)
            self.save_rules(gid, rules)
        elif kind == "trigger":
            items = list(self._rt(gid).get("items") or [])
            if 0 <= index < len(items):
                items.pop(index)
            self.storage.update_config(gid, RT_KEY, items=items)
        else:
            items = self._responders(gid)
            if 0 <= index < len(items):
                items.pop(index)
            self.storage.update_config(gid, AR_KEY, items=items)

    # --- reaction triggers ---

    async def _valid_emojis(self, ctx, raw: list[str], limit: int = MAX_EMOJIS) -> list[str] | None:
        """Check each emoji by reacting to the command message with it. None if any is unusable."""
        good = []
        found, bad = split_emojis(" ".join(raw), ctx.guild)
        if bad:
            await ctx.reply(embed=embed("Can't use that emoji", f"`{bad[0][:40]}` isn't an emoji. Use normal emojis or "
                                        "ones from this server, with or without spaces between them.", DANGER))
            return None
        if len(found) > limit:
            await ctx.reply(embed=embed("Too many emojis", f"Up to {limit} here.", WARN))
            return None
        for e in found:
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
        await self.manager(ctx)

    @reactiontrigger.command(name="add", aliases=["create", "new"], help="add <trigger> <emoji> [emoji] [emoji]")
    async def rt_add(self, ctx: commands.Context, *, text: str) -> None:
        text, channels = pop_channels(text)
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
        channels = [c for c in channels if ctx.guild.get_channel(int(c))][:MAX_RULE_CHANNELS]
        items.append({"trigger": trigger[:MAX_TRIGGER], "emojis": emojis, "match": mode, "channels": channels})
        self.storage.update_config(ctx.guild.id, RT_KEY, items=items)
        await ctx.reply(embed=embed("✅ Reaction trigger added", f"**{discord.utils.escape_markdown(trigger)}** → "
                                    f"{' '.join(emojis)} · {where({'channels': channels})}", OK))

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

    @reactiontrigger.command(name="list", aliases=["all"], help="Every reaction trigger and auto-react rule")
    async def rt_list(self, ctx: commands.Context) -> None:
        await ctx.reply(embed=self.overview(ctx.guild), allowed_mentions=discord.AllowedMentions.none())

    def overview(self, guild) -> discord.Embed:
        cfg = self._rt(guild.id)
        rules = react_rules(cfg)
        parts = []
        lines = [f"`{i}.` {where(r)} → {' '.join(r['emojis'])}{' · pictures and videos only' if r.get('only') == 'media' else ''}"
                 for i, r in enumerate(rules, 1)]
        parts.append("**Auto-react**\n" + ("\n".join(lines) or "None yet."))
        lines = [f"**{discord.utils.escape_markdown(t['trigger'])}** → {' '.join(t['emojis'])} · {where(t)}"
                 for t in (cfg.get("items") or [])]
        parts.append("**Reaction triggers**\n" + ("\n".join(lines) or "None yet."))
        replies = self._responders(guild.id)
        lines = [f"**{discord.utils.escape_markdown(r['trigger'])}** · {where(r)}" for r in replies]
        parts.append("**Auto-replies**\n" + ("\n".join(lines) or "None yet."))
        body = "\n\n".join(parts)
        if len(body) > 3900:
            body = body[:3900] + "\n…"
        return embed("Auto-react and triggers", body, BRAND)

    # --- the manager ---

    async def manager(self, ctx: commands.Context) -> None:
        view = Manager(self, ctx.guild, ctx.author.id)
        view.message = await ctx.reply(view=view.render(), allowed_mentions=discord.AllowedMentions.none())

    @commands.command(name="triggers", aliases=["autoreplies", "reactions"], help="Manage auto-react, reaction "
                                                                                  "triggers and auto-replies")
    @commands.guild_only()
    @moderator("manage_messages")
    async def triggers_cmd(self, ctx: commands.Context) -> None:
        await self.manager(ctx)

    def usable(self, guild, raw: str, limit: int) -> list[str] | None:
        """The emojis in some text that SYKE can react with (None if one can't be used)."""
        found, bad = split_emojis(raw, guild)
        if bad:
            return None
        out = []
        check = getattr(self.bot, "usable_reaction", None)
        for token in found:
            value = check(guild, token) if check else token
            if value is None:
                return None
            out.append(value)
        return list(dict.fromkeys(out))[:limit]

    def save_rules(self, gid: int, rules: list[dict]) -> None:
        self.storage.update_config(gid, RT_KEY, rules=rules, channels=None)

    # --- auto-react ---

    @commands.group(name="autoreact", aliases=["autoreaction", "autoreactions"], invoke_without_command=True,
                    case_insensitive=True, help="React to every message in channels you pick: "
                                                "autoreact #memes #art 🔥 😂")
    @commands.guild_only()
    @moderator("manage_messages")
    async def autoreact(self, ctx: commands.Context, *, text: str = "") -> None:
        if not text.strip():
            await self.manager(ctx)
            return
        body, flags = pop_flags(text)
        channels, emojis = [], []
        for token in body.split():
            found = None
            with contextlib.suppress(commands.BadArgument):
                found = await commands.GuildChannelConverter().convert(ctx, token)
            if found is not None and not isinstance(found, discord.CategoryChannel):
                channels.append(found)
            else:
                emojis.append(token)
        if not channels or not emojis:
            await ctx.reply(embed=embed("Pick channels and emojis", f"`{self._p(ctx)}autoreact #memes #art 🔥 😂` · "
                                        f"or just `{self._p(ctx)}autoreact` for the manager", WARN))
            return
        for channel in channels:
            perms = channel.permissions_for(ctx.guild.me)
            if not (perms.add_reactions and perms.read_message_history):
                await ctx.reply(embed=embed("SYKE needs permissions there", f"Give SYKE **Add Reactions** and **Read "
                                            f"Message History** in {channel.mention}.", DANGER))
                return
        good = await self._valid_emojis(ctx, emojis, MAX_RULE_EMOJIS)
        if good is None:
            return
        rules = react_rules(self._rt(ctx.guild.id))
        only = "media" if flags & {"media", "images", "pictures"} else "all"
        ids = sorted(str(c.id) for c in channels)
        same = next((r for r in rules if sorted(r["channels"]) == ids and r.get("only", "all") == only), None)
        if same is not None:                          # the same channels again: add to their emojis
            same["emojis"] = list(dict.fromkeys([*same["emojis"], *good]))[:MAX_RULE_EMOJIS]
            self.save_rules(ctx.guild.id, rules)
            await ctx.reply(embed=embed("✅ Auto-react updated", f"{' '.join(c.mention for c in channels)} now gets "
                                        f"{' '.join(same['emojis'])}.", OK))
            return
        if len(rules) >= MAX_REACT_CHANNELS:
            await ctx.reply(embed=embed("Too many", f"Up to {MAX_REACT_CHANNELS} auto-react rules.", WARN))
            return
        rules.append({"emojis": good, "channels": [str(c.id) for c in channels][:MAX_RULE_CHANNELS], "only": only})
        self.save_rules(ctx.guild.id, rules)
        what = "Every message with a picture or video" if only == "media" else "Every message"
        await ctx.reply(embed=embed("✅ Auto-react on", f"{what} in {' '.join(c.mention for c in channels)} gets "
                                    f"{' '.join(good)}.", OK))

    @autoreact.command(name="off", aliases=["stop"], help="off #channel: stop auto-reacting there")
    async def autoreact_off(self, ctx: commands.Context, channel: discord.abc.GuildChannel) -> None:
        rules = react_rules(self._rt(ctx.guild.id))
        kept = []
        for r in rules:
            r["channels"] = [c for c in r["channels"] if c != str(channel.id)]
            if r["channels"]:
                kept.append(r)
        self.save_rules(ctx.guild.id, kept)
        await ctx.reply(embed=embed("Auto-react off", f"No more automatic reactions in {channel.mention}.", WARN))

    @autoreact.command(name="remove", aliases=["delete", "del"], help="remove <number>: delete an auto-react rule")
    async def autoreact_remove(self, ctx: commands.Context, number: int) -> None:
        rules = react_rules(self._rt(ctx.guild.id))
        if not 1 <= number <= len(rules):
            await ctx.reply(embed=embed("Not found", f"Pick a number from `{self._p(ctx)}autoreact list`.", WARN))
            return
        gone = rules.pop(number - 1)
        self.save_rules(ctx.guild.id, rules)
        await ctx.reply(embed=embed("Removed", f"{where(gone)} → {' '.join(gone['emojis'])} is gone.", OK))

    @autoreact.command(name="list", help="Every auto-react rule")
    async def autoreact_list(self, ctx: commands.Context) -> None:
        await self.rt_list(ctx)


# --- the manager: add, change and remove everything with forms -------------------------------------------------

MATCH_LABELS = {"word": "Has the word", "exact": "Is exactly", "contains": "Contains", "start": "Starts with"}
CHANNEL_TYPES = [discord.ChannelType.text, discord.ChannelType.news, discord.ChannelType.forum,
                 discord.ChannelType.voice, discord.ChannelType.stage_voice]


def _channel_picker(current: list[str], required: bool) -> discord.ui.ChannelSelect:
    return discord.ui.ChannelSelect(channel_types=CHANNEL_TYPES, min_values=1 if required else 0,
                                    max_values=MAX_RULE_CHANNELS, required=required,
                                    placeholder="Pick channels" if required else "Every channel",
                                    default_values=[discord.Object(int(c)) for c in current[:MAX_RULE_CHANNELS]
                                                    if str(c).isdigit()])


def _server_emoji_picker(guild, current: list[str], limit: int) -> discord.ui.Select | None:
    """A list of the server's own emojis to tick (the 25 newest), or None when it has none."""
    emojis = sorted(getattr(guild, "emojis", ()) or (), key=lambda e: e.id, reverse=True)[:25]
    if not emojis:
        return None
    return discord.ui.Select(min_values=0, max_values=min(limit, len(emojis)), required=False,
                             placeholder="None", options=[
                                 discord.SelectOption(label=e.name[:100], value=str(e), emoji=e,
                                                      default=str(e) in current) for e in emojis])


def _picked(form_text: str, picker, guild, cog, limit: int) -> list[str] | None:
    """Emojis from a form: the typed ones then the ticked server ones. None if a typed one can't be used."""
    typed = cog.usable(guild, form_text or "", 50) if (form_text or "").strip() else []
    if typed is None:
        return None
    ticked = list(picker.values) if picker is not None else []
    return list(dict.fromkeys([*typed, *ticked]))[:limit]


def _match_picker(current: str) -> discord.ui.Select:
    return discord.ui.Select(options=[discord.SelectOption(label=label, value=value, default=value == current)
                                      for value, label in MATCH_LABELS.items()])


class Manager(CardView):
    """Everything in one card: pick one to change it, or add a new one."""

    def __init__(self, cog: AutoResponse, guild, owner: int) -> None:
        super().__init__(timeout=600)
        self.cog, self.guild, self.owner = cog, guild, owner
        self.message = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        await super().interaction_check(interaction)
        if interaction.user.id != self.owner:
            await interaction.response.send_message("Only the person who opened this can use it.", ephemeral=True)
            return False
        return True

    def entries(self) -> list[tuple[str, str, str]]:
        """(value, label, description) for every rule, trigger and reply."""
        cfg = self.cog._rt(self.guild.id)
        out = []
        for i, r in enumerate(react_rules(cfg)):
            names = [f"#{getattr(self.guild.get_channel(int(c)), 'name', 'deleted')}" for c in r["channels"][:3]]
            out.append((f"rule:{i}", f"Auto-react {' '.join(r['emojis'])}"[:100],
                        (", ".join(names) + (" …" if len(r["channels"]) > 3 else ""))[:100]))
        for i, t in enumerate(cfg.get("items") or []):
            out.append((f"trigger:{i}", f"“{t['trigger']}” → {' '.join(t['emojis'])}"[:100], "Reaction trigger"))
        for i, r in enumerate(self.cog._responders(self.guild.id)):
            out.append((f"reply:{i}", f"“{r['trigger']}”"[:100], f"Auto-reply: {r['response'][:80]}"[:100]))
        return out[:25]

    def render(self, note: str = "") -> "Manager":
        from .style import controls, embed_layout
        e = self.cog.overview(self.guild)
        if note:
            e.description = f"{note}\n\n{e.description}"
        self.card = e
        self.clear_items()
        rows = []
        entries = self.entries()
        if entries:
            pick = discord.ui.Select(placeholder="Change or remove one…", options=[
                discord.SelectOption(label=label, value=value, description=desc or None)
                for value, label, desc in entries])
            pick.callback = lambda i: self.picked(i, pick.values[0])
            rows.append(controls(pick))
        rows.append(controls(button("New auto-react", discord.ButtonStyle.success, self.new_rule),
                             button("New reaction trigger", discord.ButtonStyle.secondary, self.new_trigger),
                             button("New auto-reply", discord.ButtonStyle.secondary, self.new_reply)))
        self.add_item(embed_layout(e, rows=rows))
        return self

    async def refresh(self, interaction: discord.Interaction, note: str) -> None:
        await interaction.response.edit_message(view=self.render(note), allowed_mentions=discord.AllowedMentions.none())

    async def new_rule(self, interaction):
        await interaction.response.send_modal(RuleForm(self))

    async def new_trigger(self, interaction):
        await interaction.response.send_modal(TriggerForm(self))

    async def new_reply(self, interaction):
        await interaction.response.send_modal(ReplyForm(self))

    async def picked(self, interaction, value: str) -> None:
        kind, _, n = value.partition(":")
        index = int(n)
        from .style import controls, embed_layout
        cfg = self.cog._rt(self.guild.id)
        if kind == "rule":
            item = react_rules(cfg)[index]
            body = (f"{where(item)} → {' '.join(item['emojis'])}\n"
                    f"{'Only messages with pictures or videos' if item.get('only') == 'media' else 'Every message'}")
            title = "Auto-react"
        elif kind == "trigger":
            item = (cfg.get("items") or [])[index]
            body = (f"{MATCH_LABELS.get(item.get('match', 'word'))} **{discord.utils.escape_markdown(item['trigger'])}**"
                    f" → {' '.join(item['emojis'])}\n{where(item)}")
            title = "Reaction trigger"
        else:
            item = self.cog._responders(self.guild.id)[index]
            body = (f"{MATCH_LABELS.get(item.get('match', 'word'))} **{discord.utils.escape_markdown(item['trigger'])}**"
                    f"\n> {item['response'][:300]}\n{where(item)}")
            title = "Auto-reply"
        e = embed(title, body, BRAND)
        self.card = e
        self.clear_items()

        async def edit(i):
            form = {"rule": RuleForm, "trigger": TriggerForm, "reply": ReplyForm}[kind](self, index)
            await i.response.send_modal(form)

        async def remove(i):
            self.cog.remove(self.guild.id, kind, index)
            await self.refresh(i, f"Removed that {title.lower()}.")

        async def back(i):
            await self.refresh(i, "")

        self.add_item(embed_layout(e, rows=[controls(button("Change", discord.ButtonStyle.primary, edit),
                                                     button("Remove", discord.ButtonStyle.danger, remove),
                                                     button("Back", discord.ButtonStyle.secondary, back))]))
        await interaction.response.edit_message(view=self, allowed_mentions=discord.AllowedMentions.none())


class RuleForm(discord.ui.Modal):
    def __init__(self, manager: Manager, index: int | None = None) -> None:
        super().__init__(title="Auto-react" if index is None else "Change auto-react")
        self.manager, self.index = manager, index
        rule = react_rules(manager.cog._rt(manager.guild.id))[index] if index is not None else {}
        current = rule.get("emojis") or []
        self.server = _server_emoji_picker(manager.guild, current, MAX_RULE_EMOJIS)
        ticked = {o.value for o in self.server.options} if self.server else set()
        typed = [e for e in current if e not in ticked]
        self.emojis = discord.ui.TextInput(default=" ".join(typed) or None, placeholder="🔥😂👍 or :fire: :heart:",
                                           max_length=400, required=self.server is None)
        self.channels = _channel_picker(rule.get("channels") or [], True)
        self.only = discord.ui.Select(options=[
            discord.SelectOption(label="Every message", value="all", default=rule.get("only", "all") == "all"),
            discord.SelectOption(label="Only messages with pictures or videos", value="media",
                                 default=rule.get("only") == "media")])
        self.add_item(discord.ui.Label(text="React with", description=f"Up to {MAX_RULE_EMOJIS} emojis in all. Type "
                                       "or paste them, spaces or not", component=self.emojis))
        if self.server is not None:
            self.add_item(discord.ui.Label(text="This server's emojis", description="Tick as many as you like",
                                           component=self.server))
        self.add_item(discord.ui.Label(text="In these channels", component=self.channels))
        self.add_item(discord.ui.Label(text="Which messages", component=self.only))

    async def on_submit(self, interaction: discord.Interaction) -> None:
        m = self.manager
        emojis = _picked(self.emojis.value, self.server, m.guild, m.cog, MAX_RULE_EMOJIS)
        if not emojis:
            await interaction.response.send_message("SYKE can't react with one of those, or none were picked. Use "
                                                    "normal emojis or ones from this server.", ephemeral=True)
            return
        me = m.guild.me
        blocked = [c for c in self.channels.values
                   if not (lambda p: p.add_reactions and p.read_message_history)(
                       m.guild.get_channel(c.id).permissions_for(me) if m.guild.get_channel(c.id) else
                       discord.Permissions.none())]
        if blocked:
            await interaction.response.send_message(f"SYKE needs **Add Reactions** in {blocked[0].mention}.",
                                                    ephemeral=True)
            return
        rule = {"emojis": emojis, "channels": [str(c.id) for c in self.channels.values],
                "only": (self.only.values or ["all"])[0]}
        rules = react_rules(m.cog._rt(m.guild.id))
        if self.index is None:
            if len(rules) >= MAX_REACT_CHANNELS:
                await interaction.response.send_message(f"Up to {MAX_REACT_CHANNELS} auto-react rules.", ephemeral=True)
                return
            rules.append(rule)
        else:
            rules[self.index] = rule
        m.cog.save_rules(m.guild.id, rules)
        await m.refresh(interaction, f"Saved: {where(rule)} → {' '.join(emojis)}")


class TriggerForm(discord.ui.Modal):
    def __init__(self, manager: Manager, index: int | None = None) -> None:
        super().__init__(title="Reaction trigger" if index is None else "Change reaction trigger")
        self.manager, self.index = manager, index
        item = (manager.cog._rt(manager.guild.id).get("items") or [])[index] if index is not None else {}
        self.word = discord.ui.TextInput(default=item.get("trigger"), placeholder="good morning", max_length=MAX_TRIGGER)
        current = item.get("emojis") or []
        self.server = _server_emoji_picker(manager.guild, current, MAX_EMOJIS)
        ticked = {o.value for o in self.server.options} if self.server else set()
        self.emojis = discord.ui.TextInput(default=" ".join(e for e in current if e not in ticked) or None,
                                           placeholder="☀️👋 or :sunny:", max_length=200,
                                           required=self.server is None)
        self.match = _match_picker(item.get("match", "word"))
        self.channels = _channel_picker(item.get("channels") or [], False)
        self.add_item(discord.ui.Label(text="When a message…", component=self.match))
        self.add_item(discord.ui.Label(text="Word or phrase", component=self.word))
        self.add_item(discord.ui.Label(text="React with", description=f"Up to {MAX_EMOJIS} emojis in all",
                                       component=self.emojis))
        if self.server is not None:
            self.add_item(discord.ui.Label(text="This server's emojis", component=self.server))
        self.add_item(discord.ui.Label(text="Only in these channels", description="Leave empty for every channel",
                                       component=self.channels))

    async def on_submit(self, interaction: discord.Interaction) -> None:
        m = self.manager
        word = self.word.value.strip()
        emojis = _picked(self.emojis.value, self.server, m.guild, m.cog, MAX_EMOJIS)
        if not word or not emojis:
            await interaction.response.send_message("Give it a word and emojis SYKE can use.", ephemeral=True)
            return
        cfg = m.cog._rt(m.guild.id)
        items = list(cfg.get("items") or [])
        item = {"trigger": word, "emojis": emojis, "match": (self.match.values or ["word"])[0],
                "channels": [str(c.id) for c in self.channels.values]}
        others = [t for i, t in enumerate(items) if i != self.index]
        if any(t["trigger"].lower() == word.lower() for t in others):
            await interaction.response.send_message(f"There's already a trigger for “{word}”.", ephemeral=True)
            return
        if self.index is None:
            if len(items) >= MAX_TRIGGERS:
                await interaction.response.send_message(f"Up to {MAX_TRIGGERS} reaction triggers.", ephemeral=True)
                return
            items.append(item)
        else:
            items[self.index] = item
        m.cog.storage.update_config(m.guild.id, RT_KEY, items=items)
        await m.refresh(interaction, f"Saved: “{word}” → {' '.join(emojis)} · {where(item)}")


class ReplyForm(discord.ui.Modal):
    def __init__(self, manager: Manager, index: int | None = None) -> None:
        super().__init__(title="Auto-reply" if index is None else "Change auto-reply")
        self.manager, self.index = manager, index
        item = manager.cog._responders(manager.guild.id)[index] if index is not None else {}
        self.word = discord.ui.TextInput(default=item.get("trigger"), placeholder="ip", max_length=MAX_TRIGGER)
        self.reply = discord.ui.TextInput(style=discord.TextStyle.paragraph, default=item.get("response"),
                                          placeholder="play.yourserver.net", max_length=MAX_RESPONSE)
        self.match = _match_picker(item.get("match", "word"))
        self.channels = _channel_picker(item.get("channels") or [], False)
        self.extras = discord.ui.Select(min_values=0, max_values=2, required=False, placeholder="Nothing extra",
                                        options=[discord.SelectOption(label="Answer as a reply", value="reply",
                                                                      default=bool(item.get("reply"))),
                                                 discord.SelectOption(label="Delete their message", value="delete",
                                                                      default=bool(item.get("delete")))])
        self.add_item(discord.ui.Label(text="When a message…", component=self.match))
        self.add_item(discord.ui.Label(text="Trigger", component=self.word))
        self.add_item(discord.ui.Label(text="SYKE answers", description="Can use {user.mention}, {guild.name} or an "
                                       "embed script", component=self.reply))
        self.add_item(discord.ui.Label(text="Only in these channels", description="Leave empty for every channel",
                                       component=self.channels))
        self.add_item(discord.ui.Label(text="Extras", component=self.extras))

    async def on_submit(self, interaction: discord.Interaction) -> None:
        m = self.manager
        word, text = self.word.value.strip(), self.reply.value.strip()
        if not word or not text:
            await interaction.response.send_message("Give it a trigger and an answer.", ephemeral=True)
            return
        items = m.cog._responders(m.guild.id)
        others = [r for i, r in enumerate(items) if i != self.index]
        if any(r["trigger"].lower() == word.lower() for r in others):
            await interaction.response.send_message(f"There's already an auto-reply for “{word}”.", ephemeral=True)
            return
        extras = set(self.extras.values)
        item = {"trigger": word, "response": text, "match": (self.match.values or ["word"])[0],
                "reply": "reply" in extras, "delete": "delete" in extras,
                "channels": [str(c.id) for c in self.channels.values]}
        if self.index is None:
            if len(items) >= MAX_RESPONDERS:
                await interaction.response.send_message(f"Up to {MAX_RESPONDERS} auto-replies.", ephemeral=True)
                return
            items.append(item)
        else:
            items[self.index] = item
        m.cog.storage.update_config(m.guild.id, AR_KEY, items=items)
        await m.refresh(interaction, f"Saved: “{word}” · {where(item)}")
