"""The blacklist: people SYKE ignores completely, in every server and in DMs.

A blacklisted user can't use any command (prefix, slash, buttons, menus or forms), and SYKE never replies to,
reacts to, yaps about, repeats or answers them: their messages never reach his listeners, and they're left out of
every chat he reads for context. Moderation still sees them, so the word filter, spam protection, raid
protection and mod logs keep working on them, and so does the owner dashboard: its chat view, live feed and DM
list show everything they say. Owners can't be blacklisted.

Servers can be blacklisted too: SYKE won't stay in them. When someone adds SYKE to a blacklisted server, it posts
a card saying the server is blacklisted (in the server, or by DM to whoever added it or the owner) and leaves.
Blacklisting a server SYKE is already in does the same straight away, and on startup SYKE leaves any blacklisted
server it's still in.

`blacklist add <user>`, `blacklist remove <user>`, `blacklist server <id> [reason]`, `blacklist server remove <id>`
and `blacklist` (the list) are for SYKE's owners only.
"""

from __future__ import annotations

import contextlib
import logging
import re
import time

import discord
from discord.ext import commands

from .owners import is_owner
from .style import DANGER, controls, line, panel, subtext, text

log = logging.getLogger("syke.blacklist")

GLOBAL = 0              # guild_kv row that isn't about one server
KEY = "blacklist"

_BLOCKED: set[int] = set()
_SERVERS: dict[int, dict] = {}      # server id -> {"reason", "name", "at", "by"}

# Cogs that still see a blacklisted user's messages and joins: moderation is not acknowledging someone.
MODERATION_COGS = {"Moderation", "Automod", "Security", "Isolation", "Music"}

# Events about a person, and how to find who: event name -> function(args) -> user id or None.
_WHO = {
    "message": lambda a: _id(getattr(a[0], "author", None)),
    "message_edit": lambda a: _id(getattr(a[1], "author", None)) if len(a) > 1 else None,
    "raw_message_edit": lambda a: _raw_edit_author(a[0]),
    "reaction_add": lambda a: _id(a[1]) if len(a) > 1 else None,
    "reaction_remove": lambda a: _id(a[1]) if len(a) > 1 else None,
    "raw_reaction_add": lambda a: getattr(a[0], "user_id", None),
    "raw_reaction_remove": lambda a: getattr(a[0], "user_id", None),
    "typing": lambda a: _id(a[1]) if len(a) > 1 else None,
    "member_join": lambda a: _id(a[0]),
    "member_update": lambda a: _id(a[1]) if len(a) > 1 else None,
    "voice_state_update": lambda a: _id(a[0]),
}


def _id(user) -> int | None:
    uid = getattr(user, "id", None)
    return uid if isinstance(uid, int) else None


def _raw_edit_author(payload) -> int | None:
    message = getattr(payload, "message", None)
    if message is not None:
        return _id(getattr(message, "author", None))
    author = (getattr(payload, "data", None) or {}).get("author") or {}
    return int(author["id"]) if str(author.get("id", "")).isdigit() else None


def is_blocked(user) -> bool:
    uid = getattr(user, "id", user)
    return isinstance(uid, int) and uid in _BLOCKED and not is_owner(uid)


def blocked_ids() -> set[int]:
    return {uid for uid in _BLOCKED if not is_owner(uid)}


def is_server_blocked(guild) -> bool:
    gid = getattr(guild, "id", guild)
    return isinstance(gid, int) and gid in _SERVERS


def blocked_servers() -> dict[int, dict]:
    return dict(_SERVERS)


def load(storage, seed=()) -> None:
    """Read the list from storage; `seed` ids are added once (and stay unless removed)."""
    data = storage.get_config(GLOBAL, KEY) or {}
    ids = {int(i) for i in data.get("ids", []) if str(i).isdigit()}
    seeded = {int(i) for i in data.get("seeded", []) if str(i).isdigit()}
    new = {int(i) for i in seed} - seeded
    if new:
        ids |= new
        storage.set_config(GLOBAL, KEY, {"ids": sorted(ids), "seeded": sorted(seeded | new)})
    _BLOCKED.clear()
    _BLOCKED.update(ids)
    _SERVERS.clear()
    for gid, info in (data.get("servers") or {}).items():
        if str(gid).isdigit():
            _SERVERS[int(gid)] = dict(info or {})


def _save(storage) -> None:
    data = storage.get_config(GLOBAL, KEY) or {}
    storage.set_config(GLOBAL, KEY, {**data, "ids": sorted(_BLOCKED),
                                     "servers": {str(gid): info for gid, info in sorted(_SERVERS.items())}})


def event_user(event: str, args: tuple) -> int | None:
    pick = _WHO.get(event)
    if pick is None:
        return None
    try:
        return pick(args)
    except (IndexError, AttributeError, TypeError, ValueError, KeyError):
        return None


def moderation_only(listener) -> bool:
    """Listeners that still get a blacklisted user's events: moderation, and watchers that only observe for the
    owner (the dashboard's live feed marks itself with `sees_blacklisted = True`)."""
    owner = getattr(listener, "__self__", None)
    return getattr(owner, "qualified_name", None) in MODERATION_COGS or getattr(owner, "sees_blacklisted", False)


def interaction_user(data: dict) -> int | None:
    user = (data.get("member") or {}).get("user") or data.get("user") or {}
    return int(user["id"]) if str(user.get("id", "")).isdigit() else None


def guard_interactions(bot) -> None:
    """Drop interactions from blacklisted users before discord.py sees them: no command, button, menu or form
    runs, and SYKE sends nothing back."""
    parsers = getattr(getattr(bot, "_connection", None), "parsers", None)
    if not isinstance(parsers, dict) or "INTERACTION_CREATE" not in parsers:
        return
    original = parsers["INTERACTION_CREATE"]
    if getattr(original, "_blacklist_guard", False):
        return

    def parse(data):
        if is_blocked(interaction_user(data or {})):
            return None
        return original(data)

    parse._blacklist_guard = True
    parsers["INTERACTION_CREATE"] = parse


def notice_card(guild_name: str, reason: str = "") -> discord.ui.LayoutView:
    """What SYKE says on its way out of a blacklisted server."""
    body = (f"## 🚫 This server is blacklisted\nSYKE can't be used in **{discord.utils.escape_markdown(guild_name)}**, "
            "so it's leaving now. Adding it again won't work.")
    if reason:
        body += f"\n> **Reason:** {discord.utils.escape_markdown(reason[:300])}"
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(panel(text(body), line(), text(subtext("Think this is a mistake? Contact SYKE's owners.")),
                        colour=DANGER))
    return view


async def _adder(guild):
    """Who added SYKE, from the audit log (needs View Audit Log; None when it can't tell)."""
    me = getattr(guild, "me", None)
    with contextlib.suppress(discord.HTTPException, AttributeError, TypeError):
        async for entry in guild.audit_logs(limit=5, action=discord.AuditLogAction.bot_add):
            if getattr(getattr(entry, "target", None), "id", None) == getattr(me, "id", None):
                return entry.user
    return None


async def refuse(guild) -> str | None:
    """Tell the blacklisted server why, then leave. Returns where the notice went ("channel", "dm") or None."""
    from .intro import pick_channel
    info = _SERVERS.get(guild.id) or {}
    reason = info.get("reason") or ""
    where = None
    channel = pick_channel(guild)
    if channel is not None:
        with contextlib.suppress(discord.HTTPException):
            await channel.send(view=notice_card(guild.name, reason), allowed_mentions=discord.AllowedMentions.none())
            where = "channel"
    if where is None:
        for person in (await _adder(guild), getattr(guild, "owner", None)):
            if person is None:
                continue
            with contextlib.suppress(discord.HTTPException):
                await person.send(view=notice_card(guild.name, reason))
                where = "dm"
                break
    with contextlib.suppress(discord.HTTPException):
        await guild.leave()
    log.info("Left blacklisted server %s (%s); told them by %s", guild.name, guild.id, where or "nothing")
    return where


async def blacklist_server(bot, gid: int, by: int, reason: str = "") -> str | None:
    """Put a server on the blacklist; if SYKE is in it, tell them and leave. Returns where the notice went."""
    guild = bot.get_guild(gid)
    name = getattr(guild, "name", None) or (_SERVERS.get(gid) or {}).get("name") or str(gid)
    _SERVERS[gid] = {"reason": (reason or "")[:300], "name": name, "at": time.time(), "by": by}
    _save(bot.storage)
    log.info("Blacklisted server %s (by %s)", gid, by)
    return await refuse(guild) if guild is not None else None


def _user_id(text: str) -> int | None:
    match = re.search(r"\d{15,21}", text or "")
    return int(match.group()) if match else None


class Blacklist(commands.Cog, name="Blacklist"):
    def __init__(self, bot) -> None:
        self.bot = bot

    async def cog_check(self, ctx: commands.Context) -> bool:
        return is_owner(ctx.author)

    async def _name(self, uid: int) -> str:
        user = self.bot.get_user(uid)
        if user is None:
            try:
                user = await self.bot.fetch_user(uid)
            except discord.HTTPException:
                user = None
        return f"**{discord.utils.escape_markdown(user.name)}** (`{uid}`)" if user else f"`{uid}`"

    @commands.group(name="blacklist", aliases=["bl"], invoke_without_command=True,
                    help="SYKE owners: people SYKE ignores completely, everywhere")
    async def blacklist(self, ctx: commands.Context) -> None:
        ids = sorted(blocked_ids())
        lines = [f"• {await self._name(uid)}" for uid in ids[:40]]
        card = discord.Embed(title=f"🚫 Blacklist · {len(ids)}", colour=discord.Colour.dark_red(),
                             description="\n".join(lines) or "Nobody.")
        if _SERVERS:
            card.add_field(name=f"Servers · {len(_SERVERS)}", value="\n".join(
                f"• {discord.utils.escape_markdown(i.get('name') or str(g))} (`{g}`)"
                for g, i in sorted(_SERVERS.items())[:15]), inline=False)
        card.set_footer(text="blacklist add/remove <user> · blacklist server <id> [reason] · "
                             "blacklist server remove <id>")
        await ctx.reply(embed=card, mention_author=False)

    @commands.Cog.listener()
    async def on_guild_join(self, guild: discord.Guild) -> None:
        if is_server_blocked(guild):
            await refuse(guild)

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        for guild in list(getattr(self.bot, "guilds", [])):
            if is_server_blocked(guild):           # blacklisted while SYKE was offline
                await refuse(guild)

    @blacklist.group(name="server", aliases=["guild", "srv"], invoke_without_command=True)
    async def server(self, ctx: commands.Context, target: str = "", *, reason: str = "") -> None:
        """blacklist server <id|here> [reason]: SYKE refuses that server, and leaves it if it's there."""
        if target.lower() in ("here", "this") and ctx.guild is not None:
            gid = ctx.guild.id
        else:
            gid = _user_id(target)
        if gid is None:
            await ctx.reply("Give a server ID (or `here`): `blacklist server <id> [reason]`.", mention_author=False)
            return
        guild = self.bot.get_guild(gid)
        name = getattr(guild, "name", None) or (_SERVERS.get(gid) or {}).get("name") or str(gid)
        if guild is not None and ctx.guild is not None and ctx.guild.id == gid:
            await ctx.reply(f"🚫 **{discord.utils.escape_markdown(name)}** is blacklisted. Leaving now.",
                            mention_author=False)
        where = await blacklist_server(self.bot, gid, ctx.author.id, reason)
        if guild is not None and ctx.guild is not None and ctx.guild.id == gid:
            return
        note = ""
        if guild is not None:
            note = " SYKE was in it, so it told them" + (" and left." if where else " nothing (no way to) and left.")
        await ctx.reply(f"🚫 Server **{discord.utils.escape_markdown(name)}** (`{gid}`) is blacklisted.{note} "
                        "If anyone adds SYKE there, it says so and leaves.", mention_author=False)

    @server.command(name="remove", aliases=["rm", "delete", "del", "lift"])
    async def server_remove(self, ctx: commands.Context, target: str) -> None:
        gid = _user_id(target)
        if gid is None or gid not in _SERVERS:
            await ctx.reply("That server isn't on the blacklist.", mention_author=False)
            return
        info = _SERVERS.pop(gid)
        _save(self.bot.storage)
        log.info("Unblacklisted server %s (by %s)", gid, ctx.author.id)
        await ctx.reply(f"✅ Server **{discord.utils.escape_markdown(info.get('name') or str(gid))}** (`{gid}`) is off "
                        "the blacklist. It can add SYKE again.", mention_author=False)

    @blacklist.command(name="servers", aliases=["guilds"])
    async def servers(self, ctx: commands.Context) -> None:
        lines = [f"• **{discord.utils.escape_markdown(info.get('name') or str(gid))}** (`{gid}`)"
                 + (f" — {discord.utils.escape_markdown(info['reason'][:80])}" if info.get("reason") else "")
                 for gid, info in sorted(_SERVERS.items())[:40]]
        card = discord.Embed(title=f"🚫 Blacklisted servers · {len(_SERVERS)}", colour=discord.Colour.dark_red(),
                             description="\n".join(lines) or "None.")
        card.set_footer(text="blacklist server <id> [reason] · blacklist server remove <id>")
        await ctx.reply(embed=card, mention_author=False)

    @blacklist.command(name="add")
    async def add(self, ctx: commands.Context, *, who: str) -> None:
        uid = _user_id(who)
        if uid is None:
            await ctx.reply("Give a user ID or mention.", mention_author=False)
            return
        if is_owner(uid) or uid == getattr(self.bot.user, "id", None):
            await ctx.reply("SYKE's owners (and SYKE) can't be blacklisted.", mention_author=False)
            return
        _BLOCKED.add(uid)
        _save(self.bot.storage)
        log.info("Blacklisted %s (by %s)", uid, ctx.author.id)
        await ctx.reply(f"🚫 {await self._name(uid)} is blacklisted. SYKE ignores them everywhere now.",
                        mention_author=False)

    @blacklist.command(name="remove", aliases=["rm", "delete", "del"])
    async def remove(self, ctx: commands.Context, *, who: str) -> None:
        uid = _user_id(who)
        if uid is None or uid not in _BLOCKED:
            await ctx.reply("They aren't on the blacklist.", mention_author=False)
            return
        _BLOCKED.discard(uid)
        _save(self.bot.storage)
        log.info("Unblacklisted %s (by %s)", uid, ctx.author.id)
        await ctx.reply(f"✅ {await self._name(uid)} is off the blacklist.", mention_author=False)
