"""Role commands: make, change and hand out roles without opening Server Settings.

    role                                   the list of role commands
    role @member @role                     give it, or take it off if they have it
    role create <name> [#colour] [hoist] [pingable]
    role delete @role                      asks first, because it can't be undone
    role rename @role <new name>
    role colour @role <#hex | name | none>
    role icon @role <emoji | picture | none>
    role hoist @role [on|off]              show it on its own in the member list
    role pingable @role [on|off]           let everyone @mention it
    role move @role above|below @other     or: top, bottom
    role clone @role [new name]            a copy with the same colour and permissions
    role give @member @role                role take @member @role
    role info @role · role members @role · role list

Prefix-only (SYKE's slash commands are full). Anyone can look things up with info, members and list; the rest need
Manage Roles, and nobody can touch a role at or above their own top role, or SYKE's.
"""

from __future__ import annotations

import re
import shlex

import discord
from discord.ext import commands

from .colours import colour_word
from .moderation import BRAND, DANGER, OK, WARN, _mod_predicate, bot_lacks, embed, moderator
from .temproles import role_problem

LIST_LIMIT = 60
MEMBER_LIMIT = 50
CHOICE_ON = {"on", "yes", "true", "1", "enable", "enabled"}
CHOICE_OFF = {"off", "no", "false", "0", "disable", "disabled"}
HOIST_WORDS = {"hoist", "hoisted", "separate", "separately", "display"}
PING_WORDS = {"pingable", "mentionable", "ping", "mention"}
KEY_PERMS = [("administrator", "Administrator"), ("manage_guild", "Manage Server"), ("manage_roles", "Manage Roles"),
             ("manage_channels", "Manage Channels"), ("ban_members", "Ban"), ("kick_members", "Kick"),
             ("moderate_members", "Timeout"), ("manage_messages", "Manage Messages"),
             ("mention_everyone", "@everyone"), ("manage_webhooks", "Webhooks")]


def parse_create(text: str) -> tuple[str, int | None, bool, bool]:
    """`Gamers #ff0055 hoist pingable` -> (name, colour, hoist, pingable). A name in quotes can hold any words."""
    text = (text or "").strip()
    try:
        words = shlex.split(text)
    except ValueError:                   # an unclosed quote: take the words as they are
        words = text.split()
    colour, hoist, ping = None, False, False
    while words:                          # options come after the name
        last = words[-1].lower()
        if last in HOIST_WORDS:
            hoist = True
        elif last in PING_WORDS:
            ping = True
        elif re.fullmatch(r"(#|0x)[0-9a-f]{3}([0-9a-f]{3})?", last):
            colour = colour_word(last)
        else:
            break
        words.pop()
    return " ".join(words).strip()[:100], colour, hoist, ping


def find_role(guild, text: str) -> discord.Role | None:
    """A role by mention, ID or name: exact first, then ignoring case, then the one name that starts with it."""
    text = (text or "").strip()
    match = re.fullmatch(r"<@&(\d+)>|(\d{15,21})", text)
    roles = [r for r in getattr(guild, "roles", []) if not r.is_default()]
    if match:
        rid = int(match.group(1) or match.group(2))
        return next((r for r in roles if r.id == rid), None)
    for test in (lambda r: r.name == text, lambda r: r.name.lower() == text.lower()):
        found = [r for r in roles if test(r)]
        if found:
            return max(found, key=lambda r: r.position)
    starts = [r for r in roles if r.name.lower().startswith(text.lower())] if text else []
    return starts[0] if len(starts) == 1 else None


class RoleArg(commands.Converter):
    async def convert(self, ctx: commands.Context, argument: str) -> discord.Role:
        role = find_role(ctx.guild, argument)
        if role is None:
            raise commands.RoleNotFound(argument[:60])
        return role


def move_target(role, other, where: str) -> int:
    """The position that puts `role` straight above or below `other` (Discord shifts the roles in between)."""
    if where == "above":
        return other.position if role.position < other.position else other.position + 1
    return other.position if role.position > other.position else other.position - 1


def switch(value: str | None, current: bool) -> bool | None:
    """on/off, or flip it when nothing was said. None when the word isn't one of those."""
    if value is None:
        return not current
    value = value.lower()
    return True if value in CHOICE_ON else False if value in CHOICE_OFF else None


def key_perms(role) -> str:
    perms = role.permissions
    if perms.administrator:
        return "**Administrator** (everything)"
    have = [label for name, label in KEY_PERMS if getattr(perms, name, False)]
    return ", ".join(have) if have else "None of the powerful ones"


class ConfirmDelete(discord.ui.View):
    def __init__(self, author_id: int) -> None:
        super().__init__(timeout=30)
        self.author_id = author_id
        self.choice: bool | None = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message("Only the person who asked can answer this.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Delete it", style=discord.ButtonStyle.danger)
    async def yes(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.choice = True
        await interaction.response.defer()
        self.stop()

    @discord.ui.button(label="Keep it", style=discord.ButtonStyle.secondary)
    async def no(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.choice = False
        await interaction.response.defer()
        self.stop()


class RoleTools(commands.Cog, name="Roles"):
    def __init__(self, bot) -> None:
        self.bot = bot

    def _p(self, ctx) -> str:
        return self.bot.prefix_for(ctx.guild.id) if hasattr(self.bot, "prefix_for") else "!"

    def _owners(self):
        return getattr(getattr(self.bot, "settings", None), "owner_ids", frozenset())

    async def _can(self, ctx, role) -> bool:
        """Checks SYKE and the author may change this role, and says why not."""
        if bot_lacks(ctx.guild, "manage_roles"):
            await ctx.reply(embed=embed("SYKE needs a permission", "Give SYKE **Manage Roles**.", DANGER))
            return False
        issue = role_problem(ctx.guild, ctx.author, role, self._owners())
        if issue:
            await ctx.reply(embed=embed("Can't change that role", issue, DANGER))
            return False
        return True

    def _why(self, ctx) -> str:
        return f"{ctx.author} via SYKE"

    async def _failed(self, ctx, error: discord.HTTPException) -> None:
        text = "Discord didn't allow that."
        if getattr(error, "code", None) == 30005:
            text = "This server has 250 roles, Discord's limit. Delete one first."
        elif getattr(error, "status", None) == 403:
            text = "SYKE isn't allowed to do that here. Check its role is high enough and has **Manage Roles**."
        await ctx.reply(embed=embed("That didn't work", text, DANGER))

    # --- the group ---

    @commands.group(name="role", invoke_without_command=True, case_insensitive=True,
                    help="Make, change and give roles: role create, delete, colour, give, take, info…")
    @commands.guild_only()
    async def role(self, ctx: commands.Context, member: discord.Member | None = None, *, target: str = "") -> None:
        if member is not None and target:                 # the shortcut: role @member @role gives it or takes it off
            await _mod_predicate("manage_roles")(ctx)
            found = find_role(ctx.guild, target)
            if found is None:
                raise commands.RoleNotFound(target[:60])
            command = self.take if found in member.roles else self.give
            await command.callback(self, ctx, member, target=found)
            return
        p = self._p(ctx)
        await ctx.reply(embed=embed("🎭 Role commands", "\n".join([
            f"`{p}role @member @role` give it, or take it off if they have it",
            f"`{p}role create <name> [#colour] [hoist] [pingable]` make a role",
            f"`{p}role delete @role` delete one (asks first)",
            f"`{p}role rename @role <name>` · `{p}role colour @role <#hex, name or none>`",
            f"`{p}role icon @role <emoji, picture or none>` (boost level 2)",
            f"`{p}role hoist @role [on/off]` show it on its own in the member list",
            f"`{p}role pingable @role [on/off]` let everyone @mention it",
            f"`{p}role move @role above/below @other` (or `top` / `bottom`)",
            f"`{p}role clone @role [name]` a copy with the same colour and permissions",
            f"`{p}role give @member @role` · `{p}role take @member @role`",
            f"`{p}role info @role` · `{p}role members @role` · `{p}role list`",
            "",
            "Changing roles needs **Manage Roles**. Roles at or above your top role, or SYKE's, are off limits.",
        ]), BRAND))

    @role.command(name="create", aliases=["make", "new"], help="Make a role: name [#colour] [hoist] [pingable]")
    @moderator("manage_roles")
    async def create(self, ctx: commands.Context, *, text: str = "") -> None:
        name, colour, hoist, ping = parse_create(text)
        if not name:
            await ctx.reply(embed=embed("Give it a name", f"`{self._p(ctx)}role create Gamers #ff0055 hoist`", WARN))
            return
        if bot_lacks(ctx.guild, "manage_roles"):
            await ctx.reply(embed=embed("SYKE needs a permission", "Give SYKE **Manage Roles**.", DANGER))
            return
        try:
            made = await ctx.guild.create_role(name=name, colour=discord.Colour(colour or 0), hoist=hoist,
                                               mentionable=ping, reason=self._why(ctx))
        except discord.HTTPException as error:
            await self._failed(ctx, error)
            return
        extras = [x for x, on in ((f"colour `#{colour:06x}`" if colour is not None else "", colour is not None),
                                  ("shown on its own", hoist), ("anyone can @mention it", ping)) if on]
        await ctx.reply(embed=embed("Role made", f"{made.mention} is ready" + (f": {', '.join(extras)}." if extras
                                    else ".") + " It has no permissions, and sits at the bottom of the list. "
                                    f"Move it with `{self._p(ctx)}role move`.", OK))

    @role.command(name="delete", aliases=["del"], help="Delete a role (asks first)")
    @moderator("manage_roles")
    async def delete(self, ctx: commands.Context, *, target: RoleArg) -> None:
        if not await self._can(ctx, target):
            return
        count = len(getattr(target, "members", []) or [])
        view = ConfirmDelete(ctx.author.id)
        ask = await ctx.reply(embed=embed(f"Delete {target.name}?", f"{target.mention} goes for good: "
                                          f"{count} member{'' if count == 1 else 's'} lose{'s' if count == 1 else ''} "
                                          "it, and it can't be brought back.", WARN), view=view)
        await view.wait()
        if not view.choice:
            await ask.edit(embed=embed("Kept it", f"{target.mention} wasn't deleted.", BRAND), view=None)
            return
        name = target.name
        try:
            await target.delete(reason=self._why(ctx))
        except discord.HTTPException as error:
            await ask.edit(view=None)
            await self._failed(ctx, error)
            return
        await ask.edit(embed=embed("Role deleted", f"**{discord.utils.escape_markdown(name)}** is gone.", OK),
                       view=None)

    @role.command(name="rename", aliases=["name"], help="Rename a role")
    @moderator("manage_roles")
    async def rename(self, ctx: commands.Context, target: RoleArg, *, name: str = "") -> None:
        name = name.strip()[:100]
        if not name:
            await ctx.reply(embed=embed("What should it be called?", f"`{self._p(ctx)}role rename @role New name`",
                                        WARN))
            return
        if not await self._can(ctx, target):
            return
        old = target.name
        try:
            await target.edit(name=name, reason=self._why(ctx))
        except discord.HTTPException as error:
            await self._failed(ctx, error)
            return
        await ctx.reply(embed=embed("Renamed", f"**{discord.utils.escape_markdown(old)}** is now {target.mention}.",
                                    OK))

    @role.command(name="colour", aliases=["color"], help="Change a role's colour: #hex, a name, or none")
    @moderator("manage_roles")
    async def colour(self, ctx: commands.Context, target: RoleArg, *, value: str = "") -> None:
        value = value.strip()
        if value.lower() in ("none", "reset", "default", "clear", "off"):
            new = 0
        else:
            new = colour_word(value)
        if new is None:
            await ctx.reply(embed=embed("That isn't a colour SYKE knows",
                                        "Use a hex code like `#ff66cc`, a name like `hot pink`, or `none`.", WARN))
            return
        if not await self._can(ctx, target):
            return
        try:
            await target.edit(colour=discord.Colour(new), reason=self._why(ctx))
        except discord.HTTPException as error:
            await self._failed(ctx, error)
            return
        said = "no colour" if new == 0 else f"`#{new:06x}`"
        await ctx.reply(embed=embed("Colour changed", f"{target.mention} now has {said}.",
                                    discord.Colour(new) if new else OK))

    @role.command(name="icon", help="Give a role an icon: an emoji, a picture, or none (boost level 2)")
    @moderator("manage_roles")
    async def icon(self, ctx: commands.Context, target: RoleArg, *, value: str = "") -> None:
        if "ROLE_ICONS" not in getattr(ctx.guild, "features", []):
            await ctx.reply(embed=embed("Role icons need boost level 2",
                                        "Discord only allows role icons once a server reaches level 2.", WARN))
            return
        if not await self._can(ctx, target):
            return
        value = value.strip()
        icon: bytes | str | None
        custom = re.fullmatch(r"<a?:\w+:(\d+)>", value)
        attachment = ctx.message.attachments[0] if getattr(ctx.message, "attachments", None) else None
        if attachment is not None:
            icon = await attachment.read()
        elif value.lower() in ("none", "remove", "clear", "off"):
            icon = None
        elif custom:
            emoji = discord.PartialEmoji.from_str(value)
            try:
                icon = await emoji.read()
            except (discord.HTTPException, ValueError):
                await ctx.reply(embed=embed("Couldn't use that emoji", "Try another one, or attach a picture.", WARN))
                return
        elif value:
            icon = value                  # a standard emoji
        else:
            await ctx.reply(embed=embed("Pick an icon", f"`{self._p(ctx)}role icon @role 🎮`, attach a picture, "
                                        "or `none` to remove it.", WARN))
            return
        try:
            await target.edit(display_icon=icon, reason=self._why(ctx))
        except discord.HTTPException as error:
            await self._failed(ctx, error)
            return
        await ctx.reply(embed=embed("Icon changed" if icon is not None else "Icon removed",
                                    f"{target.mention} {'has its new icon' if icon is not None else 'has no icon'}.",
                                    OK))

    @role.command(name="hoist", aliases=["separate", "display"], help="Show a role on its own in the member list")
    @moderator("manage_roles")
    async def hoist(self, ctx: commands.Context, target: RoleArg, value: str | None = None) -> None:
        on = switch(value, target.hoist)
        if on is None:
            await ctx.reply(embed=embed("On or off?", f"`{self._p(ctx)}role hoist @role on`", WARN))
            return
        if not await self._can(ctx, target):
            return
        try:
            await target.edit(hoist=on, reason=self._why(ctx))
        except discord.HTTPException as error:
            await self._failed(ctx, error)
            return
        await ctx.reply(embed=embed("Done", f"{target.mention} is {'now' if on else 'no longer'} shown on its own "
                                    "in the member list.", OK))

    @role.command(name="pingable", aliases=["mentionable", "ping"], help="Let everyone @mention a role")
    @moderator("manage_roles")
    async def pingable(self, ctx: commands.Context, target: RoleArg, value: str | None = None) -> None:
        on = switch(value, target.mentionable)
        if on is None:
            await ctx.reply(embed=embed("On or off?", f"`{self._p(ctx)}role pingable @role on`", WARN))
            return
        if not await self._can(ctx, target):
            return
        try:
            await target.edit(mentionable=on, reason=self._why(ctx))
        except discord.HTTPException as error:
            await self._failed(ctx, error)
            return
        await ctx.reply(embed=embed("Done", f"Everyone {'can' if on else 'can no longer'} @mention {target.mention}.",
                                    OK))

    @role.command(name="move", aliases=["position"], help="Move a role: above/below @other, top or bottom")
    @moderator("manage_roles")
    async def move(self, ctx: commands.Context, target: RoleArg, where: str = "", *, other: str = "") -> None:
        where = where.lower()
        p = self._p(ctx)
        if where not in ("above", "below", "top", "bottom"):
            await ctx.reply(embed=embed("Where to?", f"`{p}role move @role above @other`, `below @other`, `top` "
                                        "(as high as you can) or `bottom`.", WARN))
            return
        if not await self._can(ctx, target):
            return
        me_top = ctx.guild.me.top_role.position
        boss = ctx.author.id == ctx.guild.owner_id or ctx.author.id in self._owners()
        ceiling = me_top if boss else min(me_top, ctx.author.top_role.position)
        if where in ("above", "below"):
            anchor = find_role(ctx.guild, other)
            if anchor is None:
                await ctx.reply(embed=embed("Couldn't find that", f"There's no role called **{other[:60]}**.", WARN))
                return
            if anchor.id == target.id:
                await ctx.reply(embed=embed("Pick another role", "A role can't move next to itself.", WARN))
                return
            spot = move_target(target, anchor, where)
        elif where == "top":
            spot = ceiling - 1 if target.position < ceiling else target.position
        else:
            spot = 1
        if spot >= ceiling:
            await ctx.reply(embed=embed("Too high", "That spot is at or above your top role or SYKE's.", DANGER))
            return
        spot = max(1, spot)
        try:
            await target.edit(position=spot, reason=self._why(ctx))
        except discord.HTTPException as error:
            await self._failed(ctx, error)
            return
        await ctx.reply(embed=embed("Moved", f"{target.mention} is now at position {spot} "
                                    f"(of {len(ctx.guild.roles) - 1}, counting up from the bottom).", OK))

    @role.command(name="clone", aliases=["copy", "duplicate"], help="Copy a role's colour and permissions")
    @moderator("manage_roles")
    async def clone(self, ctx: commands.Context, target: RoleArg, *, name: str = "") -> None:
        if not await self._can(ctx, target):
            return
        name = (name.strip() or f"{target.name} (copy)")[:100]
        try:
            made = await ctx.guild.create_role(name=name, permissions=target.permissions, colour=target.colour,
                                               hoist=target.hoist, mentionable=target.mentionable,
                                               reason=self._why(ctx))
            if target.position > 1:
                await made.edit(position=max(1, target.position - 1), reason=self._why(ctx))
        except discord.HTTPException as error:
            await self._failed(ctx, error)
            return
        await ctx.reply(embed=embed("Role copied", f"{made.mention} has {target.mention}'s colour and permissions, "
                                    "and sits right below it. Nobody has it yet.", OK))

    @role.command(name="give", aliases=["add", "grant"], help="Give someone a role")
    @moderator("manage_roles")
    async def give(self, ctx: commands.Context, member: discord.Member, *, target: RoleArg) -> None:
        if not await self._can(ctx, target):
            return
        if target in member.roles:
            await ctx.reply(embed=embed("Nothing to do", f"{member.mention} already has {target.mention}.", BRAND))
            return
        try:
            await member.add_roles(target, reason=self._why(ctx))
        except discord.HTTPException as error:
            await self._failed(ctx, error)
            return
        await ctx.reply(embed=embed("Role given", f"{member.mention} now has {target.mention}.", OK))

    @role.command(name="take", aliases=["remove", "revoke"], help="Take a role off someone")
    @moderator("manage_roles")
    async def take(self, ctx: commands.Context, member: discord.Member, *, target: RoleArg) -> None:
        if not await self._can(ctx, target):
            return
        if target not in member.roles:
            await ctx.reply(embed=embed("Nothing to do", f"{member.mention} doesn't have {target.mention}.", BRAND))
            return
        try:
            await member.remove_roles(target, reason=self._why(ctx))
        except discord.HTTPException as error:
            await self._failed(ctx, error)
            return
        await ctx.reply(embed=embed("Role taken", f"{member.mention} no longer has {target.mention}.", OK))

    @role.command(name="info", aliases=["about", "show"], help="Everything about a role")
    async def info(self, ctx: commands.Context, *, target: RoleArg) -> None:
        count = len(getattr(target, "members", []) or [])
        from_top = sum(1 for r in ctx.guild.roles if r.position > target.position) + 1
        made = int(target.created_at.timestamp())
        kind = ("a bot's role" if getattr(target.tags, "bot_id", None) else
                "the booster role" if getattr(target.tags, "premium_subscriber", False) else
                "an integration's role") if target.managed else "a normal role"
        colour = target.colour.value
        card = embed(f"🎭 {target.name}", f"{target.mention} · `{target.id}`", discord.Colour(colour) if colour
                     else BRAND)
        card.add_field(name="Members", value=f"{count:,}")
        card.add_field(name="Colour", value=f"`#{colour:06x}`" if colour else "None")
        card.add_field(name="Position", value=f"{from_top} from the top")
        card.add_field(name="Shown on its own", value="Yes" if target.hoist else "No")
        card.add_field(name="Anyone can @mention it", value="Yes" if target.mentionable else "No")
        card.add_field(name="Made", value=f"<t:{made}:D>")
        card.add_field(name="Powers", value=key_perms(target), inline=False)
        card.add_field(name="Type", value=kind.capitalize(), inline=False)
        icon = getattr(target, "display_icon", None)
        if isinstance(icon, discord.Asset):
            card.set_thumbnail(url=icon.url)
        await ctx.reply(embed=card)

    @role.command(name="members", aliases=["inrole", "who"], help="Who has a role")
    async def members(self, ctx: commands.Context, *, target: RoleArg) -> None:
        people = sorted(getattr(target, "members", []) or [], key=lambda m: m.display_name.lower())
        if not people:
            await ctx.reply(embed=embed(f"Nobody has {target.name}", f"{target.mention} has no members yet.", BRAND))
            return
        shown = ", ".join(m.mention for m in people[:MEMBER_LIMIT])
        more = f"\n…and {len(people) - MEMBER_LIMIT:,} more." if len(people) > MEMBER_LIMIT else ""
        await ctx.reply(embed=embed(f"{len(people):,} with {target.name}", shown + more,
                                    target.colour if target.colour.value else BRAND),
                        allowed_mentions=discord.AllowedMentions.none())

    @role.command(name="list", aliases=["all"], help="Every role, top to bottom, with how many have it")
    async def list_(self, ctx: commands.Context) -> None:
        roles = sorted((r for r in ctx.guild.roles if not r.is_default()), key=lambda r: -r.position)
        if not roles:
            await ctx.reply(embed=embed("No roles yet", "This server only has @everyone.", BRAND))
            return
        lines = [f"{r.mention} · {len(getattr(r, 'members', []) or []):,}" for r in roles[:LIST_LIMIT]]
        more = f"\n…and {len(roles) - LIST_LIMIT} more." if len(roles) > LIST_LIMIT else ""
        await ctx.reply(embed=embed(f"🎭 {len(roles)} roles", "\n".join(lines) + more, BRAND),
                        allowed_mentions=discord.AllowedMentions.none())
