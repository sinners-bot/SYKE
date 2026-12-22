"""Auto-role: give roles to everyone who joins — one set for people, another for bots.

    autorole @role            new members get @role (up to 5 roles)
    autorole unverified [@role]   new members get an Unverified role, and verifying takes it away
    autorole bots @role       new bots get @role
    autorole remove @role     stop giving it
    autorole off              stop all of it
    autorole                  what's set

If the server uses Discord's membership screening (the rules gate), people get their roles once they accept the
rules, not before. Roles with dangerous permissions (Administrator, Ban Members, Manage Server …) are refused —
handing those to every stranger who joins would be a security hole.
"""

from __future__ import annotations

import logging

import discord
from discord.ext import commands

from .moderation import BRAND, DANGER, OK, WARN, bot_lacks, embed, moderator
from .temproles import role_problem

log = logging.getLogger("syke.autorole")

KEY = "autorole"
MAX_ROLES = 5
UNVERIFIED = "Unverified"
DANGEROUS = ("administrator", "manage_guild", "manage_roles", "manage_channels", "ban_members", "kick_members",
             "manage_messages", "mention_everyone", "manage_webhooks", "moderate_members", "manage_nicknames",
             "manage_expressions", "manage_events", "manage_threads")


def dangerous_perms(role) -> list[str]:
    return [p for p in DANGEROUS if getattr(role.permissions, p, False)]


class AutoRole(commands.Cog, name="Auto-role"):
    def __init__(self, bot) -> None:
        self.bot = bot
        self.storage = bot.storage

    def _cfg(self, gid: int) -> dict:
        return self.storage.get_config(gid, KEY) or {}

    def _p(self, ctx) -> str:
        return self.bot.prefix_for(ctx.guild.id) if hasattr(self.bot, "prefix_for") else "!"

    def _owner_ids(self):
        return getattr(getattr(self.bot, "settings", None), "owner_ids", frozenset())

    # --- giving roles ---

    async def give(self, member) -> list[int]:
        """Give this member their auto-roles now. Returns the role ids given."""
        guild = member.guild
        ids = self._cfg(guild.id).get("bots" if member.bot else "humans") or []
        roles = [r for r in (guild.get_role(rid) for rid in ids)
                 if r is not None and not r.managed and r < guild.me.top_role and r not in member.roles]
        if not roles or bot_lacks(guild, "manage_roles"):
            return []
        try:
            await member.add_roles(*roles, reason="Auto-role")
        except discord.HTTPException:
            log.warning("Auto-role failed in %s", guild.id, exc_info=True)
            return []
        return [r.id for r in roles]

    @commands.Cog.listener()
    async def on_member_join(self, member) -> None:
        if getattr(member, "pending", False) and not member.bot:
            return                                          # wait for them to accept the rules
        await self.give(member)

    @commands.Cog.listener()
    async def on_member_update(self, before, after) -> None:
        if getattr(before, "pending", False) and not getattr(after, "pending", False):
            await self.give(after)

    # --- commands ---

    def _check(self, ctx, role) -> str | None:
        problem = role_problem(ctx.guild, ctx.author, role, self._owner_ids())
        if problem:
            return problem
        bad = dangerous_perms(role)
        if bad:
            nice = ", ".join(p.replace("_", " ").title() for p in bad[:4])
            return (f"{role.mention} has powerful permissions ({nice}). SYKE won't hand that to everyone who "
                    "joins — use a plain member role.")
        return None

    async def _add(self, ctx, role, which: str) -> None:
        if bot_lacks(ctx.guild, "manage_roles"):
            await ctx.reply(embed=embed("SYKE needs a permission", "Give SYKE **Manage Roles**.", DANGER))
            return
        problem = self._check(ctx, role)
        if problem:
            await ctx.reply(embed=embed("Can't auto-give that role", problem, DANGER),
                            allowed_mentions=discord.AllowedMentions.none())
            return
        ids = list(self._cfg(ctx.guild.id).get(which) or [])
        if role.id not in ids:
            if len(ids) >= MAX_ROLES:
                await ctx.reply(embed=embed("Too many", f"Up to {MAX_ROLES} auto-roles each for people and bots.",
                                            WARN))
                return
            ids.append(role.id)
        self.storage.update_config(ctx.guild.id, KEY, **{which: ids})
        who = "new bots" if which == "bots" else "everyone who joins"
        await ctx.reply(embed=embed("✅ Auto-role on", f"{who.capitalize()} gets {role.mention}.", OK),
                        allowed_mentions=discord.AllowedMentions.none())

    @commands.group(name="autorole", aliases=["autoroles", "joinrole"], invoke_without_command=True,
                    case_insensitive=True, help="Give roles to everyone who joins: autorole @role")
    @commands.guild_only()
    @moderator("manage_roles")
    async def autorole(self, ctx: commands.Context, *, role: discord.Role | None = None) -> None:
        if role is not None:
            await self._add(ctx, role, "humans")
            return
        cfg, p = self._cfg(ctx.guild.id), self._p(ctx)

        def show(ids):
            return " ".join(f"<@&{r}>" for r in ids if ctx.guild.get_role(r)) or "none"
        await ctx.reply(embed=embed("🎭 Auto-role", f"**New members get:** {show(cfg.get('humans') or [])}\n"
                                    f"**New bots get:** {show(cfg.get('bots') or [])}\n\n"
                                    f"`{p}autorole @role` · `{p}autorole unverified` · `{p}autorole bots @role` · "
                                    f"`{p}autorole remove @role` · `{p}autorole off`", BRAND), allowed_mentions=discord.AllowedMentions.none())

    @autorole.command(name="unverified", aliases=["unverify", "pending", "newbie"],
                      help="New members get an Unverified role until they verify")
    async def ar_unverified(self, ctx: commands.Context, *, role: discord.Role | None = None) -> None:
        if bot_lacks(ctx.guild, "manage_roles"):
            await ctx.reply(embed=embed("SYKE needs a permission", "Give SYKE **Manage Roles**.", DANGER))
            return
        made = False
        if role is None:
            role = discord.utils.find(lambda r: r.name.lower() == UNVERIFIED.lower(), ctx.guild.roles)
        if role is None:
            try:
                role = await ctx.guild.create_role(name=UNVERIFIED, colour=discord.Colour(0x71717A),
                                                   permissions=discord.Permissions.none(),
                                                   reason=f"Unverified role for new members, by {ctx.author}")
            except discord.HTTPException:
                await ctx.reply(embed=embed("Couldn't make the role", "Check SYKE has **Manage Roles**.", DANGER))
                return
            made = True
        problem = self._check(ctx, role)
        if problem:
            await ctx.reply(embed=embed("Can't auto-give that role", problem, DANGER),
                            allowed_mentions=discord.AllowedMentions.none())
            return
        ids = list(self._cfg(ctx.guild.id).get("humans") or [])
        if role.id not in ids:
            if len(ids) >= MAX_ROLES:
                await ctx.reply(embed=embed("Too many", f"Up to {MAX_ROLES} auto-roles for people.", WARN))
                return
            ids.append(role.id)
        self.storage.update_config(ctx.guild.id, KEY, humans=ids)
        # Verifying (the button or an approved verification ticket) takes the role away again.
        verified_role, remove_role, *_ = self.storage.verification(ctx.guild.id)
        if remove_role != role.id:
            self.storage.update_verification(ctx.guild.id, remove_role_id=role.id)
        tickets = self.storage.get_config(ctx.guild.id, "tickets")
        kinds = {k: dict(v) for k, v in (tickets.get("kinds") or {}).items()}
        if (kinds.get("verify") or {}).get("on") and kinds["verify"].get("remove") != role.id:
            kinds["verify"]["remove"] = role.id
            self.storage.update_config(ctx.guild.id, "tickets", kinds=kinds)
        p = self._p(ctx)
        lines = [f"Everyone who joins now gets {role.mention}" + (" (a new role SYKE just made)." if made else "."),
                 "Verifying takes it away again, with the Verify button or an approved verification ticket.",
                 "People already here aren't touched."]
        if not verified_role and not (kinds.get("verify") or {}).get("on"):
            lines.append(f"⚠️ Verification isn't set up yet: `{p}verify role @Verified`, or `{p}setupwizard`.")
        lines.append(f"-# To hide channels from them: deny **View Channel** for {role.mention} on those channels, "
                     f"or let `{p}setupwizard` do it with *Hide the server until verified*.")
        await ctx.reply(embed=embed("🏷️ Unverified role on", "\n".join(lines), OK),
                        allowed_mentions=discord.AllowedMentions.none())

    @autorole.command(name="bots", aliases=["bot"], help="A role every new bot gets")
    async def ar_bots(self, ctx: commands.Context, *, role: discord.Role) -> None:
        await self._add(ctx, role, "bots")

    @autorole.command(name="remove", aliases=["delete", "del"], help="Stop auto-giving a role")
    async def ar_remove(self, ctx: commands.Context, *, role: discord.Role) -> None:
        cfg = self._cfg(ctx.guild.id)
        humans = [r for r in (cfg.get("humans") or []) if r != role.id]
        bots = [r for r in (cfg.get("bots") or []) if r != role.id]
        self.storage.update_config(ctx.guild.id, KEY, humans=humans, bots=bots)
        await ctx.reply(embed=embed("✅ Removed", f"New members no longer get {role.mention}.", OK),
                        allowed_mentions=discord.AllowedMentions.none())

    @autorole.command(name="off", aliases=["clear", "disable"], help="Stop all auto-roles")
    async def ar_off(self, ctx: commands.Context) -> None:
        self.storage.update_config(ctx.guild.id, KEY, humans=None, bots=None)
        await ctx.reply(embed=embed("Auto-role off", "New members don't get any roles from SYKE now.", WARN))
