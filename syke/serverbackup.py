"""Server backup & restore: a snapshot of roles, channels and permissions that can bring a nuked server back.

    serverbackup                     latest backups and status
    serverbackup create [note]       take a snapshot now (admins)
    serverbackup list                all snapshots
    serverbackup info <id>           what's inside one
    serverbackup auto on|off         a daily automatic snapshot (keeps the last 7)
    serverbackup restore <id>        bring back what's missing (server owner only, with a preview + confirm)
    serverbackup delete <id>         drop a snapshot (server owner only)

A snapshot holds roles (name, colour, permissions, hoist, mentionable, order, who had them), categories and channels
(type, name, topic, slowmode, NSFW, bitrate, user limit, order, permission overwrites).

Restore is deliberately non-destructive: it only **recreates roles, categories and channels that are missing** —
with their permissions — and gives recreated roles back to the members who had them. It never deletes or edits
anything that still exists, so it can undo a nuke without touching a healthy server, and running it twice doesn't
duplicate anything (things recreated earlier are matched by name).
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import logging
import time
import zlib

import discord
from discord.ext import commands, tasks

from .moderation import BRAND, DANGER, OK, WARN, embed, moderator

log = logging.getLogger("syke.serverbackup")

KEY = "serverbackup"
VERSION = 1
KEEP_MANUAL = 10
KEEP_AUTO = 7
AUTO_EVERY = 24 * 3600
MAX_MEMBERSHIPS = 50_000

TYPES = {discord.ChannelType.text: "text", discord.ChannelType.news: "news", discord.ChannelType.voice: "voice",
         discord.ChannelType.stage_voice: "stage", discord.ChannelType.forum: "forum"}
MEDIA = getattr(discord.ChannelType, "media", None)
if MEDIA is not None:
    TYPES[MEDIA] = "media"


# --- snapshot ---

def _overwrites(channel) -> list[dict]:
    out = []
    for target, ow in channel.overwrites.items():
        allow, deny = ow.pair()
        kind = "role" if isinstance(target, discord.Role) or getattr(target, "type", None) == "role" else "member"
        out.append({"kind": kind, "id": target.id, "allow": allow.value, "deny": deny.value})
    return out


async def snapshot(guild) -> dict:
    """Everything needed to rebuild the server's structure. Chunks the member list first so role membership is complete."""
    if not getattr(guild, "chunked", True):
        with contextlib.suppress(discord.HTTPException, asyncio.TimeoutError):
            await asyncio.wait_for(guild.chunk(cache=True), timeout=120)
    roles, memberships = [], 0
    for role in guild.roles:
        if role.is_default() or role.managed:
            continue
        members = [m.id for m in role.members][:max(0, MAX_MEMBERSHIPS - memberships)]
        memberships += len(members)
        roles.append({"id": role.id, "name": role.name, "colour": role.colour.value, "hoist": role.hoist,
                      "mentionable": role.mentionable, "permissions": role.permissions.value,
                      "position": role.position, "members": members})
    categories = [{"id": c.id, "name": c.name, "position": c.position, "overwrites": _overwrites(c)}
                  for c in guild.categories]
    channels = []
    for c in guild.channels:
        kind = TYPES.get(c.type)
        if kind is None:
            continue
        channels.append({
            "id": c.id, "type": kind, "name": c.name, "position": c.position,
            "category": c.category_id, "topic": getattr(c, "topic", None) or "",
            "nsfw": bool(getattr(c, "nsfw", False)), "slowmode": getattr(c, "slowmode_delay", 0) or 0,
            "bitrate": getattr(c, "bitrate", None), "user_limit": getattr(c, "user_limit", None),
            "overwrites": _overwrites(c)})
    return {"version": VERSION, "guild_id": guild.id, "name": guild.name, "created": time.time(),
            "everyone": guild.default_role.permissions.value, "roles": roles, "categories": categories,
            "channels": channels}


def pack(data: dict) -> str:
    return base64.b64encode(zlib.compress(json.dumps(data, separators=(",", ":")).encode(), 9)).decode()


def unpack(blob: str) -> dict:
    return json.loads(zlib.decompress(base64.b64decode(blob)).decode())


def summary(data: dict) -> str:
    return (f"{len(data['roles'])} roles · {len(data['categories'])} categories · "
            f"{len(data['channels'])} channels")


# --- plan & restore ---

def _match_role(guild, snap_role, snap_ids: set[int], used: set[int]):
    role = guild.get_role(snap_role["id"])
    if role is not None:
        return role
    for r in guild.roles:          # recreated by an earlier restore: same name, an id the snapshot never had
        if r.name == snap_role["name"] and r.id not in snap_ids and r.id not in used and not r.managed:
            return r
    return None


def _match_channel(guild, snap_ch, snap_ids: set[int], used: set[int], parent_id, is_category=False):
    ch = guild.get_channel(snap_ch["id"])
    if ch is not None:
        return ch
    pool = guild.categories if is_category else guild.channels
    for c in pool:
        if c.name != snap_ch["name"] or c.id in snap_ids or c.id in used:
            continue
        if is_category or (TYPES.get(c.type) == snap_ch["type"] and c.category_id == parent_id):
            return c
    return None


def plan(guild, data: dict) -> dict:
    """What a restore would recreate: names of missing roles, categories and channels."""
    role_ids = {r["id"] for r in data["roles"]}
    cat_ids = {c["id"] for c in data["categories"]}
    ch_ids = {c["id"] for c in data["channels"]}
    used: set[int] = set()
    roles = []
    for r in data["roles"]:
        hit = _match_role(guild, r, role_ids, used)
        if hit is None:
            roles.append(r["name"])
        else:
            used.add(hit.id)
    cats = []
    cat_map = {}
    for c in data["categories"]:
        hit = _match_channel(guild, c, cat_ids, used, None, is_category=True)
        if hit is None:
            cats.append(c["name"])
        else:
            used.add(hit.id)
            cat_map[c["id"]] = hit.id
    chans = []
    for c in data["channels"]:
        parent = cat_map.get(c["category"], c["category"])
        hit = _match_channel(guild, c, ch_ids, used, parent)
        if hit is None:
            chans.append(c["name"])
        else:
            used.add(hit.id)
    return {"roles": roles, "categories": cats, "channels": chans}


class Restorer:
    """Rebuilds what's missing from a snapshot. Never deletes or edits anything that already exists."""

    def __init__(self, guild, data: dict, reason: str, progress=None) -> None:
        self.guild, self.data, self.reason, self.progress = guild, data, reason, progress
        self.role_map: dict[int, object] = {}
        self.cat_map: dict[int, object] = {}
        self.created = {"roles": 0, "categories": 0, "channels": 0, "memberships": 0}
        self.failed: list[str] = []
        me = guild.me
        self.admin = me.guild_permissions.administrator
        self.my_perms = me.guild_permissions.value

    def _mask(self, value: int) -> int:
        """SYKE can only grant or deny permissions it has itself (unless it's an administrator)."""
        return value if self.admin else value & self.my_perms

    def _overwrites(self, items: list[dict]) -> dict:
        out = {}
        for o in items:
            if o["kind"] == "role":
                target = (self.guild.default_role if o["id"] == self.data["guild_id"]
                          else self.role_map.get(o["id"]) or self.guild.get_role(o["id"]))
            else:
                target = self.guild.get_member(o["id"])
            if target is None:
                continue
            out[target] = discord.PermissionOverwrite.from_pair(discord.Permissions(self._mask(o["allow"])),
                                                                discord.Permissions(self._mask(o["deny"])))
        return out

    async def _tick(self, text: str) -> None:
        if self.progress is not None:
            with contextlib.suppress(Exception):
                await self.progress(text)

    async def run(self) -> dict:
        g, data = self.guild, self.data
        role_ids = {r["id"] for r in data["roles"]}
        used: set[int] = set()
        new_roles = []
        await self._tick("Restoring roles…")
        for r in sorted(data["roles"], key=lambda x: x["position"]):
            hit = _match_role(g, r, role_ids, used)
            if hit is not None:
                used.add(hit.id)
                self.role_map[r["id"]] = hit
                continue
            try:
                role = await g.create_role(name=r["name"], permissions=discord.Permissions(self._mask(r["permissions"])),
                                           colour=discord.Colour(r["colour"]), hoist=r["hoist"],
                                           mentionable=r["mentionable"], reason=self.reason)
            except discord.HTTPException:
                self.failed.append(f"role {r['name']}")
                continue
            self.role_map[r["id"]] = role
            used.add(role.id)
            new_roles.append((role, r))
            self.created["roles"] += 1
        if new_roles:                                             # put recreated roles back in their old order
            top = g.me.top_role.position
            positions = {role: max(1, min(r["position"], top - 1)) for role, r in new_roles}
            with contextlib.suppress(discord.HTTPException):
                await g.edit_role_positions(positions, reason=self.reason)

        await self._tick("Restoring categories…")
        cat_ids = {c["id"] for c in data["categories"]}
        for c in sorted(data["categories"], key=lambda x: x["position"]):
            hit = _match_channel(g, c, cat_ids, used, None, is_category=True)
            if hit is not None:
                used.add(hit.id)
                self.cat_map[c["id"]] = hit
                continue
            try:
                cat = await g.create_category(c["name"], overwrites=self._overwrites(c["overwrites"]),
                                              position=c["position"], reason=self.reason)
            except discord.HTTPException:
                self.failed.append(f"category {c['name']}")
                continue
            self.cat_map[c["id"]] = cat
            used.add(cat.id)
            self.created["categories"] += 1

        await self._tick("Restoring channels…")
        ch_ids = {c["id"] for c in data["channels"]}
        for c in sorted(data["channels"], key=lambda x: x["position"]):
            category = self.cat_map.get(c["category"]) or (g.get_channel(c["category"]) if c["category"] else None)
            hit = _match_channel(g, c, ch_ids, used, getattr(category, "id", None))
            if hit is not None:
                used.add(hit.id)
                continue
            try:
                ch = await self._create_channel(c, category)
            except discord.HTTPException:
                self.failed.append(f"#{c['name']}")
                continue
            used.add(ch.id)
            self.created["channels"] += 1

        if new_roles:
            await self._tick("Giving recreated roles back to their members…")
            for role, r in new_roles:
                for uid in r["members"]:
                    member = g.get_member(uid)
                    if member is None or role in member.roles:
                        continue
                    try:
                        await member.add_roles(role, reason=self.reason)
                        self.created["memberships"] += 1
                    except discord.HTTPException:
                        pass
        return {"created": self.created, "failed": self.failed}

    async def _create_channel(self, c: dict, category):
        g, ows = self.guild, self._overwrites(c["overwrites"])
        kw = {"category": category, "position": c["position"], "overwrites": ows, "reason": self.reason}
        kind = c["type"]
        if kind in ("voice", "stage"):
            limit = getattr(g, "bitrate_limit", 96000)
            if c.get("bitrate"):
                kw["bitrate"] = min(int(c["bitrate"]), int(limit))
            if c.get("user_limit") is not None:
                kw["user_limit"] = int(c["user_limit"])
            maker = g.create_voice_channel if kind == "voice" else g.create_stage_channel
            return await maker(c["name"], **kw)
        if kind in ("forum", "media"):
            kw.pop("reason")
            return await g.create_forum(c["name"], topic=c["topic"] or discord.utils.MISSING, nsfw=c["nsfw"],
                                        slowmode_delay=c["slowmode"], media=(kind == "media"), reason=self.reason,
                                        **kw)
        kw.update(topic=c["topic"] or discord.utils.MISSING, nsfw=c["nsfw"], slowmode_delay=c["slowmode"])
        try:
            return await g.create_text_channel(c["name"], news=(kind == "news"), **kw)
        except discord.HTTPException:
            if kind != "news":
                raise
            return await g.create_text_channel(c["name"], **kw)        # not a Community server: plain text


# --- cog ---

class ConfirmRestore(discord.ui.View):
    def __init__(self, owner_id: int) -> None:
        super().__init__(timeout=60)
        self.owner_id = owner_id
        self.confirmed: bool | None = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Only the server owner can confirm a restore.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Restore", style=discord.ButtonStyle.danger)
    async def go(self, interaction: discord.Interaction, button) -> None:
        self.confirmed = True
        await interaction.response.edit_message(view=None)
        self.stop()

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button) -> None:
        self.confirmed = False
        await interaction.response.edit_message(view=None)
        self.stop()


class ServerBackup(commands.Cog, name="Server Backup"):
    def __init__(self, bot) -> None:
        self.bot = bot
        self.storage = bot.storage
        self._restoring: set[int] = set()

    async def cog_load(self) -> None:
        self._auto.start()

    def cog_unload(self) -> None:
        self._auto.cancel()

    def _p(self, ctx) -> str:
        return self.bot.prefix_for(ctx.guild.id) if hasattr(self.bot, "prefix_for") else "!"

    async def take(self, guild, kind: str = "manual", author_id: int = 0, note: str = "") -> tuple[int, dict]:
        data = await snapshot(guild)
        text = summary(data) + (f" · {note[:100]}" if note else "")
        bid = self.storage.add_backup(guild.id, data["created"], kind, author_id, text, pack(data))
        self.storage.prune_backups(guild.id, kind, KEEP_AUTO if kind == "auto" else KEEP_MANUAL)
        return bid, data

    @tasks.loop(hours=1)
    async def _auto(self) -> None:
        now = time.time()
        for guild in list(self.bot.guilds):
            if not (self.storage.get_config(guild.id, KEY) or {}).get("auto"):
                continue
            last = next((created for _, created, kind, _, _ in self.storage.backups(guild.id) if kind == "auto"), 0)
            if now - last >= AUTO_EVERY:
                with contextlib.suppress(Exception):
                    await self.take(guild, "auto")

    @_auto.before_loop
    async def _ready(self) -> None:
        await self.bot.wait_until_ready()

    def _is_owner(self, ctx) -> bool:
        return ctx.author.id == ctx.guild.owner_id

    async def _owner_only(self, ctx, what: str) -> bool:
        if self._is_owner(ctx):
            return True
        await ctx.reply(embed=embed("Server owner only", f"Only the server owner can {what}.", DANGER))
        return False

    def _line(self, row) -> str:
        bid, created, kind, author_id, text = row
        who = "auto" if kind == "auto" else (f"by <@{author_id}>" if author_id else "manual")
        return f"`#{bid}` <t:{int(created)}:R> · {who}\n  {text}"

    @commands.group(name="serverbackup", aliases=["backups", "snapshot", "srvbackup"], invoke_without_command=True,
                    case_insensitive=True, help="Back up the server's roles, channels and permissions")
    @commands.guild_only()
    @moderator("administrator")
    async def serverbackup(self, ctx: commands.Context) -> None:
        p, rows = self._p(ctx), self.storage.backups(ctx.guild.id)
        auto = (self.storage.get_config(ctx.guild.id, KEY) or {}).get("auto")
        body = "\n".join(self._line(r) for r in rows[:5]) or "No backups yet."
        await ctx.reply(embed=embed(
            "🗄️ Server backups", f"{body}\n\n**Daily auto-backup:** {'on' if auto else 'off'}\n\n"
            f"`{p}serverbackup create [note]` · `{p}serverbackup list` · `{p}serverbackup info <id>`\n"
            f"`{p}serverbackup auto on` · `{p}serverbackup restore <id>` *(owner)*", BRAND),
            allowed_mentions=discord.AllowedMentions.none())

    @serverbackup.command(name="create", aliases=["new", "take", "now"], help="Take a snapshot now")
    @commands.cooldown(1, 300, commands.BucketType.guild)
    async def sb_create(self, ctx: commands.Context, *, note: str = "") -> None:
        async with ctx.typing():
            bid, data = await self.take(ctx.guild, "manual", ctx.author.id, note)
        await ctx.reply(embed=embed("✅ Backup saved", f"Backup **#{bid}**: {summary(data)}.\nIf the server is ever "
                                    f"nuked, the owner can run `{self._p(ctx)}serverbackup restore {bid}`.", OK))

    @serverbackup.command(name="list", aliases=["all"], help="All snapshots")
    async def sb_list(self, ctx: commands.Context) -> None:
        rows = self.storage.backups(ctx.guild.id)
        await ctx.reply(embed=embed("🗄️ Server backups", "\n".join(self._line(r) for r in rows[:20]) or
                                    "No backups yet.", BRAND), allowed_mentions=discord.AllowedMentions.none())

    def _load(self, gid: int, bid: int) -> dict | None:
        blob = self.storage.backup_data(gid, bid)
        return unpack(blob) if blob else None

    @serverbackup.command(name="info", aliases=["show", "preview"], help="What's in a snapshot, and what's missing now")
    async def sb_info(self, ctx: commands.Context, backup_id: int) -> None:
        data = self._load(ctx.guild.id, backup_id)
        if data is None:
            await ctx.reply(embed=embed("Not found", f"There's no backup #{backup_id} for this server.", DANGER))
            return
        missing = plan(ctx.guild, data)
        n = sum(len(v) for v in missing.values())
        card = embed(f"🗄️ Backup #{backup_id}", f"Taken <t:{int(data['created'])}:f> · {summary(data)}.\n\n"
                     + (self._missing_text(missing) if n else "✅ Nothing from this backup is missing right now."),
                     BRAND)
        await ctx.reply(embed=card, allowed_mentions=discord.AllowedMentions.none())

    @staticmethod
    def _missing_text(missing: dict) -> str:
        parts = []
        for key, label in (("roles", "Roles"), ("categories", "Categories"), ("channels", "Channels")):
            names = missing[key]
            if names:
                shown = ", ".join(discord.utils.escape_markdown(x) for x in names[:15])
                more = f" +{len(names) - 15} more" if len(names) > 15 else ""
                parts.append(f"**{label} to recreate ({len(names)}):** {shown}{more}")
        return "\n".join(parts)

    @serverbackup.command(name="auto", help="Daily automatic backup: on or off")
    async def sb_auto(self, ctx: commands.Context, toggle: str) -> None:
        on = toggle.lower() in ("on", "yes", "true", "1")
        if not on and not await self._owner_only(ctx, "turn off automatic backups"):
            return
        self.storage.update_config(ctx.guild.id, KEY, auto=True if on else None)
        await ctx.reply(embed=embed("✅ Saved", "SYKE takes a snapshot every day and keeps the last 7." if on
                                    else "Daily backups are off. Existing backups are kept.", OK if on else WARN))

    @serverbackup.command(name="delete", aliases=["remove", "del"], help="Drop a snapshot (server owner)")
    async def sb_delete(self, ctx: commands.Context, backup_id: int) -> None:
        if not await self._owner_only(ctx, "delete backups"):
            return
        ok = self.storage.delete_backup(ctx.guild.id, backup_id)
        await ctx.reply(embed=embed("✅ Deleted" if ok else "Not found",
                                    f"Backup #{backup_id} {'is gone' if ok else 'does not exist here'}.",
                                    OK if ok else DANGER))

    @serverbackup.command(name="restore", aliases=["load", "rollback"],
                          help="Recreate what's missing from a snapshot (server owner)")
    async def sb_restore(self, ctx: commands.Context, backup_id: int) -> None:
        if not await self._owner_only(ctx, "restore a backup"):
            return
        data = self._load(ctx.guild.id, backup_id)
        if data is None:
            await ctx.reply(embed=embed("Not found", f"There's no backup #{backup_id} for this server.", DANGER))
            return
        me = ctx.guild.me.guild_permissions
        if not (me.administrator or (me.manage_roles and me.manage_channels)):
            await ctx.reply(embed=embed("SYKE needs permissions", "Restoring needs **Manage Roles** and **Manage "
                                        "Channels** (or Administrator).", DANGER))
            return
        if ctx.guild.id in self._restoring:
            await ctx.reply(embed=embed("Already restoring", "A restore is running for this server.", WARN))
            return
        missing = plan(ctx.guild, data)
        if not any(missing.values()):
            await ctx.reply(embed=embed("Nothing to restore", "Everything in that backup still exists.", OK))
            return
        view = ConfirmRestore(ctx.author.id)
        prompt = await ctx.reply(embed=embed(
            f"Restore backup #{backup_id}?", f"Taken <t:{int(data['created'])}:R>.\n\n{self._missing_text(missing)}"
            "\n\nRecreated roles go back to the members who had them. **Nothing that exists now is deleted or "
            "changed.**", WARN), view=view, allowed_mentions=discord.AllowedMentions.none())
        await view.wait()
        if not view.confirmed:
            with contextlib.suppress(discord.HTTPException):
                await prompt.edit(embed=embed("Restore cancelled", "Nothing was changed.", WARN), view=None)
            return
        self._restoring.add(ctx.guild.id)

        async def progress(text):
            await prompt.edit(embed=embed(f"⏳ Restoring backup #{backup_id}", text, BRAND), view=None)
        try:
            result = await Restorer(ctx.guild, data, f"Restore of backup #{backup_id} by {ctx.author}",
                                    progress).run()
        finally:
            self._restoring.discard(ctx.guild.id)
        c = result["created"]
        body = (f"Recreated **{c['roles']}** role(s), **{c['categories']}** categor(ies) and **{c['channels']}** "
                f"channel(s), and gave roles back **{c['memberships']}** time(s).")
        if result["failed"]:
            body += "\n\n⚠️ Couldn't recreate: " + ", ".join(result["failed"][:15]) + \
                    ("\nThis usually means SYKE's role is too low or it lacks a permission." if result["failed"] else "")
        with contextlib.suppress(discord.HTTPException):
            await prompt.edit(embed=embed(f"✅ Restored backup #{backup_id}", body, OK), view=None)
