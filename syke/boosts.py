"""Booster perks: thank people who boost the server, and let boosters make their own custom role.

Admins (Manage Server):
    boosts                      settings
    boosts channel #ch          thank boosters there (turns thanks on)
    boosts message <text>       custom thank-you ({mention} {name} {server} {boosts} {level}); `reset` for default
    boosts roles on|off         let boosters create a custom role (off by default)
    boosts test                 preview the thank-you here
    boosts off                  stop thanking

Boosters (`boostrole`, `boosterrole` or `br`):
    br create <name> [#hex]     your own role (colour + name only, no permissions)
    br name <name> · br color #hex · br delete

Admins (Manage Server):
    br setup [@role]            turn custom roles on; optionally say which role marks a booster
    br baserole @role|reset     which role counts as "booster" (default: Discord's Server Booster role)
    br list · br revoke @member · br off

Someone qualifies while they boost the server or hold the base role. Custom roles are placed just above the base
role.

Custom roles sit just above the server's Booster role so their colour shows, carry no permissions, refuse names that
impersonate staff, and are deleted automatically when the boost ends or the person leaves.
"""

from __future__ import annotations

import contextlib
import logging
import re

import discord
from discord.ext import commands, tasks

from .moderation import BRAND, DANGER, OK, WARN, bot_lacks, embed, moderator
from .embedscript import build_vars, is_script, render as render_script
from .welcome import fill, parse_colour

log = logging.getLogger("syke.boosts")

KEY = "boosts"
BOOST_COLOUR = discord.Colour.from_str("#F47FFF")
DEFAULT_MESSAGE = "{mention} just boosted **{server}** 💎 Thank you! We're on **{boosts}** boosts (level {level})."
MAX_NAME = 32
MAX_TEXT = 1500
RESERVED = re.compile(r"\b(admin|administrator|mod|moderator|owner|staff|support|helper|syke|discord|official|"
                      r"system|security|founder|developer|dev)s?\b", re.I)


def name_problem(name: str) -> str | None:
    name = name.strip()
    if not 1 <= len(name) <= MAX_NAME:
        return f"Role names are 1–{MAX_NAME} characters."
    if RESERVED.search(name):
        return "That name sounds like a staff role — pick something that doesn't look official."
    if "@" in name or "discord.gg" in name.lower():
        return "No mentions or invite links in role names."
    return None


class Boosts(commands.Cog, name="Boosts"):
    def __init__(self, bot) -> None:
        self.bot = bot
        self.storage = bot.storage

    async def cog_load(self) -> None:
        self._sweep.start()

    def cog_unload(self) -> None:
        self._sweep.cancel()

    def _cfg(self, gid: int) -> dict:
        return self.storage.get_config(gid, KEY) or {}

    def _p(self, ctx) -> str:
        return self.bot.prefix_for(ctx.guild.id) if hasattr(self.bot, "prefix_for") else "!"

    # --- thanks ---

    def thank_card(self, member, cfg: dict) -> discord.Embed:
        g = member.guild
        values = {"mention": member.mention, "name": discord.utils.escape_markdown(member.display_name),
                  "server": g.name, "boosts": str(g.premium_subscription_count or 0),
                  "level": str(g.premium_tier or 0)}
        card = discord.Embed(title="💎 New boost!", description=fill(cfg.get("message") or DEFAULT_MESSAGE, values)[:4000],
                             colour=BOOST_COLOUR)
        card.set_thumbnail(url=member.display_avatar.url)
        if cfg.get("roles"):
            p = self.bot.prefix_for(g.id) if hasattr(self.bot, "prefix_for") else "!"
            card.add_field(name="Your perk", value=f"Make your own role: `{p}boostrole create <name> #hexcolour`",
                           inline=False)
        return card

    def thank_message(self, member, cfg: dict, channel=None):
        """(content, embed, view): an embed script if the message is one, else SYKE's boost card."""
        if is_script(cfg.get("message")):
            g = member.guild
            out = render_script(cfg["message"], build_vars(member, g, channel, extra={
                "boosts": g.premium_subscription_count or 0, "level": g.premium_tier or 0}))
            return out.content, out.embed, out.view
        return member.mention, self.thank_card(member, cfg), None

    async def thank(self, member) -> bool:
        cfg = self._cfg(member.guild.id)
        channel = member.guild.get_channel(cfg.get("channel") or 0)
        if channel is None:
            return False
        perms = channel.permissions_for(member.guild.me)
        if not (perms.send_messages and perms.embed_links):
            return False
        content, card, view = self.thank_message(member, cfg, channel)
        try:
            await channel.send(content=content, embed=card, view=view,
                               allowed_mentions=discord.AllowedMentions(users=[member], everyone=False, roles=False))
        except discord.HTTPException:
            return False
        return True

    @commands.Cog.listener()
    async def on_member_update(self, before, after) -> None:
        was, now = getattr(before, "premium_since", None), getattr(after, "premium_since", None)
        if was is None and now is not None:
            await self.thank(after)
        if str(after.id) in self._custom(after.guild.id) and not self.eligible(after):
            await self.drop_role(after.guild, after.id, "No longer a booster")

    @commands.Cog.listener()
    async def on_member_remove(self, member) -> None:
        if str(member.id) in (self._cfg(member.guild.id).get("custom") or {}):
            await self.drop_role(member.guild, member.id, "Booster left the server")

    # --- custom roles ---

    def base_role(self, guild):
        """The role that marks a booster: the one admins picked, else Discord's Server Booster role."""
        rid = self._cfg(guild.id).get("base")
        role = guild.get_role(rid) if rid else None
        return role or getattr(guild, "premium_subscriber_role", None)

    def eligible(self, member) -> bool:
        if getattr(member, "premium_since", None) is not None:
            return True
        rid = self._cfg(member.guild.id).get("base")
        return bool(rid) and any(r.id == rid for r in getattr(member, "roles", None) or [])

    def _custom(self, gid: int) -> dict:
        return dict(self._cfg(gid).get("custom") or {})

    async def drop_role(self, guild, user_id: int, reason: str) -> None:
        custom = self._custom(guild.id)
        rid = custom.pop(str(user_id), None)
        if rid is None:
            return
        self.storage.update_config(guild.id, KEY, custom=custom)
        role = guild.get_role(rid)
        if role is not None:
            with contextlib.suppress(discord.HTTPException):
                await role.delete(reason=reason)

    @tasks.loop(hours=6)
    async def _sweep(self) -> None:
        """Catch boosts that ended (or boosters who left) while SYKE was offline."""
        for guild in list(self.bot.guilds):
            for uid in list(self._custom(guild.id)):
                member = guild.get_member(int(uid))
                if member is None:
                    with contextlib.suppress(discord.HTTPException):
                        member = await guild.fetch_member(int(uid))
                if member is None or not self.eligible(member):
                    await self.drop_role(guild, int(uid), "No longer a booster")

    @_sweep.before_loop
    async def _ready(self) -> None:
        await self.bot.wait_until_ready()

    def _position(self, guild) -> int:
        anchor = self.base_role(guild)
        top = guild.me.top_role.position
        want = (anchor.position + 1) if anchor is not None else 1
        return max(1, min(want, top - 1))

    async def _booster_guard(self, ctx) -> bool:
        if not self._cfg(ctx.guild.id).get("roles"):
            await ctx.reply(embed=embed("Custom roles are off here", "The admins haven't turned on booster roles.",
                                        WARN))
            return False
        if not self.eligible(ctx.author):
            await ctx.reply(embed=embed("Boosters only", "Boost the server to get your own custom role 💎", WARN))
            return False
        if bot_lacks(ctx.guild, "manage_roles"):
            await ctx.reply(embed=embed("SYKE needs a permission", "Give SYKE **Manage Roles**.", DANGER))
            return False
        return True

    def _own(self, ctx):
        rid = self._custom(ctx.guild.id).get(str(ctx.author.id))
        return ctx.guild.get_role(rid) if rid else None

    @commands.group(name="boostrole", aliases=["boosterrole", "br", "customrole", "boosterroles"],
                    invoke_without_command=True, case_insensitive=True, help="Boosters: make your own custom role")
    @commands.guild_only()
    async def boostrole(self, ctx: commands.Context) -> None:
        p, role, cfg = self._p(ctx), self._own(ctx), self._cfg(ctx.guild.id)
        mine = f"Your role: {role.mention}\n\n" if role else ""
        body = (f"{mine}`{p}br create <name> #hex` · `{p}br name <name>` · `{p}br color #hex` · `{p}br delete`")
        perms = getattr(ctx.author, "guild_permissions", None)
        if perms is not None and (perms.administrator or perms.manage_guild):
            base = self.base_role(ctx.guild)
            body += (f"\n\n**Admins**\nCustom roles: **{'on' if cfg.get('roles') else 'off'}** · "
                     f"base role: {base.mention if base else 'none'} · {len(cfg.get('custom') or {})} made\n"
                     f"`{p}br setup [@role]` · `{p}br baserole @role` · `{p}br list` · `{p}br revoke @member` · "
                     f"`{p}br off`")
        await ctx.reply(embed=embed("💎 Booster role", body, BRAND), allowed_mentions=discord.AllowedMentions.none())

    @boostrole.command(name="create", aliases=["claim", "make"], help="Create your custom role: <name> [#hex]")
    async def br_create(self, ctx: commands.Context, *, request: str) -> None:
        if not await self._booster_guard(ctx):
            return
        if self._own(ctx) is not None:
            await ctx.reply(embed=embed("You have one", f"Edit it with `{self._p(ctx)}br name` / `color`.", WARN))
            return
        words = request.split()
        colour = parse_colour(words[-1]) if len(words) > 1 else None
        name = " ".join(words[:-1] if colour is not None else words)
        problem = name_problem(name)
        if problem:
            await ctx.reply(embed=embed("Pick another name", problem, WARN))
            return
        try:
            role = await ctx.guild.create_role(name=name.strip(), colour=discord.Colour(colour or 0),
                                               permissions=discord.Permissions.none(), hoist=False, mentionable=False,
                                               reason=f"Booster role for {ctx.author}")
            with contextlib.suppress(discord.HTTPException):
                await ctx.guild.edit_role_positions({role: self._position(ctx.guild)}, reason="Booster role")
            await ctx.author.add_roles(role, reason="Booster role")
        except discord.HTTPException:
            await ctx.reply(embed=embed("Discord said no", "SYKE couldn't create the role.", DANGER))
            return
        custom = self._custom(ctx.guild.id)
        custom[str(ctx.author.id)] = role.id
        self.storage.update_config(ctx.guild.id, KEY, custom=custom)
        await ctx.reply(embed=embed("💎 Role created", f"You now have {role.mention}. It stays as long as you boost.",
                                    OK), allowed_mentions=discord.AllowedMentions.none())

    @boostrole.command(name="name", aliases=["rename"], help="Rename your custom role")
    async def br_name(self, ctx: commands.Context, *, name: str) -> None:
        role = self._own(ctx)
        if role is None or not await self._booster_guard(ctx):
            if role is None:
                await ctx.reply(embed=embed("No role yet", f"Create one: `{self._p(ctx)}br create <name>`", WARN))
            return
        problem = name_problem(name)
        if problem:
            await ctx.reply(embed=embed("Pick another name", problem, WARN))
            return
        with contextlib.suppress(discord.HTTPException):
            await role.edit(name=name.strip(), reason=f"Booster role renamed by {ctx.author}")
        await ctx.reply(embed=embed("✅ Renamed", f"Your role is now {role.mention}.", OK),
                        allowed_mentions=discord.AllowedMentions.none())

    @boostrole.command(name="color", aliases=["colour"], help="Recolour your custom role: #hex")
    async def br_color(self, ctx: commands.Context, colour: str) -> None:
        role = self._own(ctx)
        if role is None or not await self._booster_guard(ctx):
            if role is None:
                await ctx.reply(embed=embed("No role yet", f"Create one: `{self._p(ctx)}br create <name>`", WARN))
            return
        value = parse_colour(colour)
        if value is None:
            await ctx.reply(embed=embed("Not a colour", "Use a hex code like `#ff66cc`.", WARN))
            return
        with contextlib.suppress(discord.HTTPException):
            await role.edit(colour=discord.Colour(value), reason=f"Booster role recoloured by {ctx.author}")
        await ctx.reply(embed=embed("✅ Recoloured", f"{role.mention} is now `#{value:06x}`.", OK),
                        allowed_mentions=discord.AllowedMentions.none())

    @boostrole.command(name="delete", aliases=["remove"], help="Delete your custom role")
    async def br_delete(self, ctx: commands.Context) -> None:
        if self._own(ctx) is None and str(ctx.author.id) not in self._custom(ctx.guild.id):
            await ctx.reply(embed=embed("No role", "You don't have a booster role here.", WARN))
            return
        await self.drop_role(ctx.guild, ctx.author.id, f"Deleted by {ctx.author}")
        await ctx.reply(embed=embed("✅ Deleted", "Your booster role is gone.", OK))

    # --- admin: booster-role setup ---

    def _base_problem(self, guild, role) -> str | None:
        if role.id == guild.id:
            return "@everyone can't be the booster role — everyone would get a custom role."
        top = getattr(getattr(guild.me, "top_role", None), "position", 0)
        if role.position >= top:
            return (f"{role.mention} is above SYKE's highest role, so SYKE couldn't place custom roles over it. "
                    "Move SYKE's role higher first.")
        return None

    @boostrole.command(name="setup", aliases=["enable", "on"], help="Admins: turn booster roles on [@base role]")
    @moderator("manage_guild")
    async def br_setup(self, ctx: commands.Context, role: discord.Role | None = None) -> None:
        if role is not None:
            problem = self._base_problem(ctx.guild, role)
            if problem:
                await ctx.reply(embed=embed("Pick another role", problem, WARN),
                                allowed_mentions=discord.AllowedMentions.none())
                return
            self.storage.update_config(ctx.guild.id, KEY, roles=True, base=role.id)
        else:
            self.storage.update_config(ctx.guild.id, KEY, roles=True)
        base, p = self.base_role(ctx.guild), self._p(ctx)
        note = "" if not bot_lacks(ctx.guild, "manage_roles") else "\n\n⚠️ Give SYKE **Manage Roles** so it can make them."
        who = (f"anyone boosting the server or holding {base.mention}" if self._cfg(ctx.guild.id).get("base")
               else "anyone boosting the server")
        await ctx.reply(embed=embed("💎 Booster roles on",
                                    f"Who qualifies: {who}.\nNew roles go just above "
                                    f"{base.mention if base else 'the bottom of the list'}, carry no permissions, and "
                                    f"are deleted when the person stops qualifying.\n\nThey run "
                                    f"`{p}br create <name> #hex`.{note}", OK),
                        allowed_mentions=discord.AllowedMentions.none())

    @boostrole.command(name="baserole", aliases=["base", "role", "set"],
                       help="Admins: which role counts as booster (@role, or reset)")
    @moderator("manage_guild")
    async def br_base(self, ctx: commands.Context, *, target: str) -> None:
        if target.strip().lower() in ("reset", "default", "clear", "none"):
            self.storage.update_config(ctx.guild.id, KEY, base=None)
            await ctx.reply(embed=embed("✅ Reset", "Only people boosting the server qualify; roles go above "
                                        "Discord's Server Booster role.", OK))
            return
        try:
            role = await commands.RoleConverter().convert(ctx, target.strip())
        except commands.BadArgument:
            await ctx.reply(embed=embed("Role not found", "Mention it, or use its exact name or ID.", WARN))
            return
        problem = self._base_problem(ctx.guild, role)
        if problem:
            await ctx.reply(embed=embed("Pick another role", problem, WARN),
                            allowed_mentions=discord.AllowedMentions.none())
            return
        self.storage.update_config(ctx.guild.id, KEY, base=role.id)
        extra = "" if self._cfg(ctx.guild.id).get("roles") else f"\nTurn custom roles on: `{self._p(ctx)}br setup`."
        await ctx.reply(embed=embed("✅ Base role set", f"Anyone boosting or holding {role.mention} can make a custom "
                                    f"role, placed just above it.{extra}", OK),
                        allowed_mentions=discord.AllowedMentions.none())

    @boostrole.command(name="list", aliases=["all"], help="Admins: every custom booster role")
    @moderator("manage_guild")
    async def br_list(self, ctx: commands.Context) -> None:
        rows = []
        for uid, rid in self._custom(ctx.guild.id).items():
            role = ctx.guild.get_role(rid)
            rows.append(f"<@{uid}> — {role.mention if role else '*(role missing)*'}")
        await ctx.reply(embed=embed(f"💎 Booster roles ({len(rows)})", "\n".join(rows[:40]) or "None yet.", BRAND),
                        allowed_mentions=discord.AllowedMentions.none())

    @boostrole.command(name="revoke", aliases=["take", "strip"], help="Admins: delete a member's booster role")
    @moderator("manage_guild")
    async def br_remove(self, ctx: commands.Context, member: discord.Member) -> None:
        if str(member.id) not in self._custom(ctx.guild.id):
            await ctx.reply(embed=embed("No role", f"{member.mention} doesn't have a booster role.", WARN),
                            allowed_mentions=discord.AllowedMentions.none())
            return
        await self.drop_role(ctx.guild, member.id, f"Removed by {ctx.author}")
        await ctx.reply(embed=embed("✅ Removed", f"Deleted {member.mention}'s booster role.", OK),
                        allowed_mentions=discord.AllowedMentions.none())

    @boostrole.command(name="off", aliases=["disable"], help="Admins: stop new booster roles")
    @moderator("manage_guild")
    async def br_off(self, ctx: commands.Context) -> None:
        self.storage.update_config(ctx.guild.id, KEY, roles=None)
        await ctx.reply(embed=embed("Booster roles off", "No new custom roles. Existing ones stay until their owner "
                                    "stops qualifying — remove one with `br revoke @member`.", WARN))

    # --- admin settings ---

    @commands.group(name="boosts", aliases=["boostsettings", "boosters"], invoke_without_command=True,
                    case_insensitive=True, help="Thank boosters and give them custom roles")
    @commands.guild_only()
    @moderator("manage_guild")
    async def boosts(self, ctx: commands.Context) -> None:
        cfg, p = self._cfg(ctx.guild.id), self._p(ctx)
        ch = ctx.guild.get_channel(cfg.get("channel") or 0)
        await ctx.reply(embed=embed("💎 Booster perks", f"**Thank-you channel:** {ch.mention if ch else 'off'}\n"
                                    f"**Custom roles for boosters:** {'on' if cfg.get('roles') else 'off'} "
                                    f"({len(cfg.get('custom') or {})} made)\n"
                                    f"**Message:** {cfg.get('message') or DEFAULT_MESSAGE}\n\n"
                                    f"`{p}boosts channel #ch` · `{p}boosts message <text>` · `{p}boosts roles on` · "
                                    f"`{p}boosts test` · `{p}boosts off`", BRAND))

    @boosts.command(name="channel", help="Where SYKE thanks boosters")
    async def bs_channel(self, ctx: commands.Context, channel: discord.TextChannel) -> None:
        perms = channel.permissions_for(ctx.guild.me)
        if not (perms.send_messages and perms.embed_links):
            await ctx.reply(embed=embed("SYKE can't post there", f"Give SYKE **Send Messages** and **Embed Links** "
                                        f"in {channel.mention}.", DANGER))
            return
        self.storage.update_config(ctx.guild.id, KEY, channel=channel.id)
        await ctx.reply(embed=embed("✅ Thanks on", f"SYKE thanks new boosters in {channel.mention}.", OK))

    @boosts.command(name="message", aliases=["text"], help="Custom thank-you; `reset` for the default")
    async def bs_message(self, ctx: commands.Context, *, text: str) -> None:
        reset = text.strip().lower() in ("reset", "default", "clear")
        if not reset and len(text) > MAX_TEXT:
            await ctx.reply(embed=embed("Too long", f"Keep it under {MAX_TEXT} characters.", WARN))
            return
        self.storage.update_config(ctx.guild.id, KEY, message=None if reset else text.strip())
        await ctx.reply(embed=embed("✅ Saved", "Back to the default message." if reset else
                                    f"Preview with `{self._p(ctx)}boosts test`.", OK))

    @boosts.command(name="roles", aliases=["customroles"], help="Let boosters make custom roles: on or off")
    async def bs_roles(self, ctx: commands.Context, toggle: str) -> None:
        on = toggle.lower() in ("on", "yes", "true", "1")
        self.storage.update_config(ctx.guild.id, KEY, roles=True if on else None)
        await ctx.reply(embed=embed("✅ Saved", (f"Boosters can now run `{self._p(ctx)}boostrole create <name> #hex`. "
                                    "Their roles have no permissions and go away when the boost ends.") if on else
                                    "Boosters can't make new custom roles. Existing ones stay until their boost ends.",
                                    OK if on else WARN))

    @boosts.command(name="test", aliases=["preview"], help="Preview the thank-you here")
    async def bs_test(self, ctx: commands.Context) -> None:
        content, card, view = self.thank_message(ctx.author, self._cfg(ctx.guild.id), ctx.channel)
        await ctx.send(content=content, embed=card, view=view, allowed_mentions=discord.AllowedMentions.none())

    @boosts.command(name="off", aliases=["disable"], help="Stop thanking boosters")
    async def bs_off(self, ctx: commands.Context) -> None:
        self.storage.update_config(ctx.guild.id, KEY, channel=None)
        await ctx.reply(embed=embed("Thanks off", "SYKE won't post boost thank-yous.", WARN))
