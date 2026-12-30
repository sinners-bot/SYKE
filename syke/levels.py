"""Chat levels: XP for chatting, level-up messages and roles at set levels. Off until an admin switches it on.

A message earns 15-25 XP (times the server's rate), at most once a minute per person, so spamming doesn't pay.
Levels follow the usual curve: level n -> n+1 takes 5n² + 50n + 100 XP.

    rank [@member]                        your level, XP and place
    levels [page]                         the leaderboard
    levels reward <level> @role|off       a role at a level        levels stack on|off   keep lower reward roles
    levels channel here|dm|off|#channel   where level-ups go       levels message <text>|default
    levels noxp #channel|@role            no XP there / for them   levels rate 0.5-3
    levels set @member <level>            levels reset @member|everyone
    (the settings need Manage Server; `feature levels on` switches the whole thing on)
"""

from __future__ import annotations

import contextlib
import logging
import random
import re
import time

import discord
from discord.ext import commands

from .moderation import OK, embed, moderator, problem
from .style import BRAND, DOT

log = logging.getLogger("syke.levels")

CONFIG = "levels"
FEATURE = "levels"
COOLDOWN = 60
XP_RANGE = (15, 25)
RATES = (0.5, 1.0, 1.5, 2.0, 3.0)
DEFAULT_MESSAGE = "🎉 {mention} reached **level {level}**!"
MAX_LEVEL = 500
BAR = 12


def to_next(level: int) -> int:
    """XP needed to go from `level` to `level + 1`."""
    return 5 * level * level + 50 * level + 100


def total_for(level: int) -> int:
    """XP needed to reach `level` from zero."""
    return sum(to_next(n) for n in range(max(0, level)))


def level_of(xp: int) -> tuple[int, int, int]:
    """(level, XP into this level, XP this level needs)."""
    level, left = 0, max(0, int(xp))
    while level < MAX_LEVEL and left >= to_next(level):
        left -= to_next(level)
        level += 1
    return level, left, to_next(level)


def bar(done: int, need: int, width: int = BAR) -> str:
    filled = 0 if need <= 0 else max(0, min(width, round(width * done / need)))
    return "▰" * filled + "▱" * (width - filled)


def render(template: str, member, level: int) -> str:
    guild = getattr(member, "guild", None)
    values = {"mention": member.mention, "name": getattr(member, "display_name", member.name),
              "level": str(level), "server": getattr(guild, "name", "")}
    return re.sub(r"\{(mention|name|level|server)\}", lambda m: values[m.group(1)], template or DEFAULT_MESSAGE)[:1900]


def rewards_of(config: dict) -> dict[int, int]:
    """{level: role id}, from the stored {"5": 123} form."""
    out = {}
    for level, role in (config.get("rewards") or {}).items():
        with contextlib.suppress(TypeError, ValueError):
            out[int(level)] = int(role)
    return dict(sorted(out.items()))


class Levels(commands.Cog):
    def __init__(self, bot) -> None:
        self.bot = bot
        self._last: dict[tuple[int, int], float] = {}

    def config(self, guild_id: int) -> dict:
        return self.bot.storage.get_config(guild_id, CONFIG)

    def p(self, ctx) -> str:
        return self.bot.display_prefix(ctx.guild.id) if ctx.guild else "!"

    def on(self, guild_id: int) -> bool:
        feature_on = getattr(self.bot, "feature_on", None)
        return bool(feature_on(guild_id, FEATURE)) if feature_on else False

    # Earning XP

    def earns(self, message: discord.Message, config: dict) -> bool:
        if message.guild is None or message.author.bot or not message.content and not message.attachments:
            return False
        if not isinstance(message.author, discord.Member):
            return False
        if message.channel.id in set(config.get("noxp_channels") or []):
            return False
        parent = getattr(message.channel, "parent_id", None)
        if parent and parent in set(config.get("noxp_channels") or []):
            return False
        blocked = set(config.get("noxp_roles") or [])
        if blocked and any(r.id in blocked for r in message.author.roles):
            return False
        is_command = getattr(self.bot, "is_command_text", None)
        return not (is_command and message.content and is_command(message.guild.id, message.content))

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.guild is None or message.author.bot or not self.on(message.guild.id):
            return
        config = self.config(message.guild.id)
        if not self.earns(message, config):
            return
        key, now = (message.guild.id, message.author.id), time.time()
        if now - self._last.get(key, 0) < COOLDOWN:
            return
        self._last[key] = now
        rate = float(config.get("rate") or 1.0)
        before = self.bot.storage.level_row(message.guild.id, message.author.id)[0]
        after = self.bot.storage.add_xp(message.guild.id, message.author.id,
                                        round(random.randint(*XP_RANGE) * rate), now)
        old, new = level_of(before)[0], level_of(after)[0]
        if new > old:
            await self.level_up(message, new, config)

    async def level_up(self, message: discord.Message, level: int, config: dict) -> None:
        member = message.author
        await self.give_rewards(member, level, config)
        money = self.bot.get_cog("Money") if hasattr(self.bot, "get_cog") else None
        paid = money.level_reward(message.guild.id, member.id, level) if money is not None else 0
        where = str(config.get("announce") or "here")
        if where == "channel":
            where = str(config.get("announce_channel") or "here")
        if where == "off":
            return
        text = render(config.get("message") or DEFAULT_MESSAGE, member, level)
        if paid:
            text += f"\n-# +{money.theme(message.guild.id).amount(paid)}"
        mentions = discord.AllowedMentions(users=[member], roles=False, everyone=False)
        with contextlib.suppress(discord.HTTPException):
            if where == "dm":
                await member.send(f"{text}\n-# in {message.guild.name}")
            elif where.isdigit():
                channel = message.guild.get_channel(int(where))
                if channel is not None:
                    await channel.send(text, allowed_mentions=mentions)
            else:
                await message.channel.send(text, allowed_mentions=mentions)

    async def give_rewards(self, member: discord.Member, level: int, config: dict) -> list[discord.Role]:
        """Every reward role up to `level`; without stacking, only the highest one."""
        rewards = rewards_of(config)
        earned = [(lvl, member.guild.get_role(rid)) for lvl, rid in rewards.items() if lvl <= level]
        earned = [(lvl, role) for lvl, role in earned if role is not None and self.can_give(member.guild, role)]
        if not earned:
            return []
        keep = [role for _, role in earned] if config.get("stack", True) else [earned[-1][1]]
        drop = [role for _, role in earned if role not in keep and role in member.roles]
        add = [role for role in keep if role not in member.roles]
        with contextlib.suppress(discord.HTTPException):
            if add:
                await member.add_roles(*add, reason=f"SYKE level {level}")
            if drop:
                await member.remove_roles(*drop, reason=f"SYKE level {level}")
        return add

    @staticmethod
    def can_give(guild, role) -> bool:
        me = getattr(guild, "me", None)
        if me is None or role.is_default() or getattr(role, "managed", False):
            return False
        if not (me.guild_permissions.manage_roles or me.guild_permissions.administrator):
            return False
        return getattr(role, "position", 0) < getattr(getattr(me, "top_role", None), "position", 0)

    # Commands

    def rank_card(self, member: discord.Member) -> discord.Embed:
        xp, messages, _ = self.bot.storage.level_row(member.guild.id, member.id)
        level, into, need = level_of(xp)
        place, out_of = self.bot.storage.level_place(member.guild.id, member.id)
        card = discord.Embed(title=f"{member.display_name} {DOT} level {level}", colour=BRAND)
        card.description = (f"`{bar(into, need)}` **{into:,}** / {need:,} XP\n"
                            f"**{xp:,}** XP in total {DOT} "
                            + (f"**#{place}** of {out_of}" if xp else "no XP yet") + f" {DOT} {messages:,} messages")
        card.set_thumbnail(url=member.display_avatar.url)
        rewards = rewards_of(self.config(member.guild.id))
        upcoming = next(((lvl, rid) for lvl, rid in rewards.items() if lvl > level), None)
        if upcoming:
            card.set_footer(text=f"Next reward at level {upcoming[0]}")
        return card

    @commands.command(name="rank", aliases=["level", "xp"], help="Your chat level, XP and place: rank [@member]")
    @commands.guild_only()
    async def rank(self, ctx: commands.Context, member: discord.Member | None = None) -> None:
        member = member or ctx.author
        if member.bot:
            await ctx.reply(embed=problem("Bots don't level up", "Only people earn XP."))
            return
        card = self.rank_card(member)
        from .money_cosmetics import add_banner
        xp, _, _ = self.bot.storage.level_row(member.guild.id, member.id)
        level, into, need = level_of(xp)
        place, out_of = self.bot.storage.level_place(member.guild.id, member.id)
        line = f"Level {level}" + (f" {DOT} #{place} of {out_of}" if xp else "")
        banner = await add_banner(self.bot, member.guild, member, [card], line,
                                  (into / need if need else 0, f"{into:,} / {need:,} XP"))
        extra = {"file": banner} if banner is not None else {}
        await ctx.reply(embed=card, allowed_mentions=discord.AllowedMentions.none(), **extra)

    def board(self, guild, page: int = 1) -> discord.Embed:
        per = 10
        rows = self.bot.storage.level_board(guild.id, per, (page - 1) * per)
        card = discord.Embed(title=f"🏆 Levels in {guild.name}", colour=BRAND)
        if not rows:
            card.description = "Nobody has XP yet. Start chatting."
            return card
        medals = {1: "🥇", 2: "🥈", 3: "🥉"}
        lines = []
        for n, (uid, xp, _messages) in enumerate(rows, start=(page - 1) * per + 1):
            member = guild.get_member(uid)
            name = member.mention if member else f"<@{uid}>"
            lines.append(f"{medals.get(n, f'`{n:>2}`')} {name} {DOT} level **{level_of(xp)[0]}** {DOT} {xp:,} XP")
        card.description = "\n".join(lines)
        card.set_footer(text=f"Page {page}")
        return card

    @commands.group(name="levels", aliases=["leveling", "levelboard"], invoke_without_command=True, case_insensitive=True,
                    help="The level leaderboard, and level settings for admins")
    @commands.guild_only()
    async def levels(self, ctx: commands.Context, page: int = 1) -> None:
        await ctx.reply(embed=self.board(ctx.guild, max(1, page)), allowed_mentions=discord.AllowedMentions.none())

    def save(self, guild_id: int, **changes) -> dict:
        return self.bot.storage.update_config(guild_id, CONFIG, **changes)

    @levels.command(name="settings", aliases=["config"])
    @moderator("manage_guild")
    async def levels_settings(self, ctx: commands.Context) -> None:
        config, p = self.config(ctx.guild.id), self.p(ctx)
        where = str(config.get("announce") or "here")
        if where == "channel":
            where = str(config.get("announce_channel") or "here")
        where_text = {"here": "where they chat", "dm": "in DMs", "off": "nowhere"}.get(where, f"<#{where}>")
        rewards = rewards_of(config)
        lines = [
            f"**Switched:** {'on 🟢' if self.on(ctx.guild.id) else f'off (`{p}feature levels on`)'}",
            f"**Level-ups go:** {where_text}",
            f"**Message:** {config.get('message') or DEFAULT_MESSAGE}",
            f"**XP rate:** ×{float(config.get('rate') or 1.0):g}",
            "**Rewards:** " + (", ".join(f"level {lvl} → <@&{rid}>" for lvl, rid in rewards.items()) or "none")
            + ("" if config.get("stack", True) else " (only the highest is kept)"),
            "**No XP in:** " + (" ".join(f"<#{c}>" for c in config.get("noxp_channels") or []) or "—"),
            "**No XP for:** " + (" ".join(f"<@&{r}>" for r in config.get("noxp_roles") or []) or "—"),
        ]
        await ctx.reply(embed=embed("📈 Chat levels", "\n".join(lines)), ephemeral=True,
                        allowed_mentions=discord.AllowedMentions.none())

    @levels.command(name="reward", aliases=["role"])
    @moderator("manage_guild")
    async def levels_reward(self, ctx: commands.Context, level: int, *, role: str = "") -> None:
        rewards = {str(k): v for k, v in rewards_of(self.config(ctx.guild.id)).items()}
        if role.lower().strip() in ("off", "none", "remove", "clear"):
            rewards.pop(str(level), None)
            self.save(ctx.guild.id, rewards=rewards)
            await ctx.reply(embed=embed("Reward removed", f"Level {level} gives no role now.", OK), ephemeral=True)
            return
        try:
            target = await commands.RoleConverter().convert(ctx, role.strip())
        except commands.BadArgument:
            await ctx.reply(embed=problem("Which role?", f"`{self.p(ctx)}levels reward 10 @Regular`"), ephemeral=True)
            return
        if not 1 <= level <= MAX_LEVEL:
            await ctx.reply(embed=problem("Pick a level", f"1 to {MAX_LEVEL}."), ephemeral=True)
            return
        if not self.can_give(ctx.guild, target):
            await ctx.reply(embed=problem("SYKE can't give that role",
                                          "Drag SYKE's role above it, and make sure SYKE has **Manage Roles**."),
                            ephemeral=True)
            return
        rewards[str(level)] = target.id
        self.save(ctx.guild.id, rewards=rewards)
        await ctx.reply(embed=embed("Reward set", f"Reaching level **{level}** gives {target.mention}.", OK),
                        ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @levels.command(name="stack")
    @moderator("manage_guild")
    async def levels_stack(self, ctx: commands.Context, setting: str) -> None:
        on = setting.lower() in ("on", "yes", "true")
        self.save(ctx.guild.id, stack=on)
        await ctx.reply(embed=embed("Saved", "Members keep every reward role they earn." if on else
                                    "Members keep only their highest reward role.", OK), ephemeral=True)

    @levels.command(name="channel", aliases=["announce"])
    @moderator("manage_guild")
    async def levels_channel(self, ctx: commands.Context, *, where: str) -> None:
        text = where.lower().strip()
        if text in ("here", "dm", "off"):
            value = text
        else:
            try:
                value = str((await commands.TextChannelConverter().convert(ctx, where.strip())).id)
            except commands.BadArgument:
                await ctx.reply(embed=problem("Where?", "`here`, `dm`, `off` or a #channel."), ephemeral=True)
                return
        self.save(ctx.guild.id, announce=value)
        said = {"here": "in the channel where they level up", "dm": "in DMs", "off": "nowhere (silent)"}
        await ctx.reply(embed=embed("Saved", f"Level-ups go {said.get(value, f'to <#{value}>')}.", OK),
                        ephemeral=True)

    @levels.command(name="message", aliases=["text"])
    @moderator("manage_guild")
    async def levels_message(self, ctx: commands.Context, *, text: str) -> None:
        default = text.lower().strip() in ("default", "reset")
        self.save(ctx.guild.id, message=None if default else text[:1500])
        await ctx.reply(embed=embed("Saved", "Preview: " + render(None if default else text, ctx.author, 5), OK),
                        ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @levels.command(name="noxp", aliases=["ignore"])
    @moderator("manage_guild")
    async def levels_noxp(self, ctx: commands.Context, *, target: str) -> None:
        config = self.config(ctx.guild.id)
        for converter, key in ((commands.GuildChannelConverter(), "noxp_channels"),
                               (commands.RoleConverter(), "noxp_roles")):
            try:
                found = await converter.convert(ctx, target.strip())
            except commands.BadArgument:
                continue
            ids = list(config.get(key) or [])
            if found.id in ids:
                ids.remove(found.id)
                said = f"{found.mention} earns XP again."
            else:
                ids.append(found.id)
                said = f"{found.mention} earns no XP now."
            self.save(ctx.guild.id, **{key: ids})
            await ctx.reply(embed=embed("Saved", said, OK), ephemeral=True,
                            allowed_mentions=discord.AllowedMentions.none())
            return
        await ctx.reply(embed=problem("Which one?", "A #channel or an @role."), ephemeral=True)

    @levels.command(name="rate")
    @moderator("manage_guild")
    async def levels_rate(self, ctx: commands.Context, rate: float) -> None:
        rate = min(RATES, key=lambda r: abs(r - rate))
        self.save(ctx.guild.id, rate=rate)
        await ctx.reply(embed=embed("Saved", f"Members earn ×{rate:g} XP.", OK), ephemeral=True)

    @levels.command(name="set")
    @moderator("manage_guild")
    async def levels_set(self, ctx: commands.Context, member: discord.Member, level: int) -> None:
        level = max(0, min(level, MAX_LEVEL))
        self.bot.storage.set_xp(ctx.guild.id, member.id, total_for(level))
        await self.give_rewards(member, level, self.config(ctx.guild.id))
        await ctx.reply(embed=embed("Level set", f"{member.mention} is level **{level}** now.", OK),
                        allowed_mentions=discord.AllowedMentions.none())

    @levels.command(name="reset")
    @moderator("manage_guild")
    async def levels_reset(self, ctx: commands.Context, *, who: str) -> None:
        if who.lower().strip() in ("everyone", "all", "server"):
            gone = self.bot.storage.reset_levels(ctx.guild.id)
            await ctx.reply(embed=embed("Levels reset", f"Cleared XP for {gone} member(s).", OK))
            return
        try:
            member = await commands.MemberConverter().convert(ctx, who.strip())
        except commands.BadArgument:
            await ctx.reply(embed=problem("Who?", "`levels reset @member` or `levels reset everyone`."),
                            ephemeral=True)
            return
        self.bot.storage.reset_levels(ctx.guild.id, member.id)
        await ctx.reply(embed=embed("Level reset", f"{member.mention} starts from zero.", OK),
                        allowed_mentions=discord.AllowedMentions.none())
