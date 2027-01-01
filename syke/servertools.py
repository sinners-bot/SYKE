"""Bump and vote reminders, and member-count channels.

Bump reminder (Manage Server):
    bumpreminder on [@role] [#channel]   after someone bumps with DISBOARD or any other listing bot, SYKE thanks
                                         them and pings @role when that bot can be bumped again
    bumpreminder off · bumpreminder top · bumpreminder cooldown @Bot 3h · bumpreminder forget @Bot
    bumpreminder vote add topgg · vote add <name> <link> [12h] · vote remove <name>
Vote reminders: the thanks and reminder cards carry the server's voting links. Press "I voted" and SYKE DMs you when
you can vote on that site again. `vote` (anyone) posts the voting links.

Counters (Manage Channels):
    counter add members|humans|bots|boosts|channels|roles [name with {count}]
    counter remove #channel · counter list
Counters are locked voice channels whose name shows a live number, updated every 10 minutes (Discord allows only
two renames per channel per 10 minutes).
"""

from __future__ import annotations

import contextlib
import logging
import time

import discord
from discord.ext import commands, tasks

from . import bumps
from .moderation import BRAND, DANGER, OK, WARN, bot_lacks, embed, moderator

log = logging.getLogger("syke.servertools")

BUMP_KEY = "bump"
COUNTER_KEY = "counters"
DISBOARD_ID = bumps.DISBOARD_ID
BUMP_COOLDOWN = bumps.DEFAULT_COOLDOWN
MAX_SERVICES = 10
MAX_SITES = 4
MAX_COUNTERS = 5
TEMPLATES = {"members": "👥 Members: {count}", "humans": "🧑 Humans: {count}", "bots": "🤖 Bots: {count}",
             "boosts": "💎 Boosts: {count}", "channels": "💬 Channels: {count}", "roles": "🎭 Roles: {count}"}
KIND_ALIASES = {"member": "members", "users": "members", "people": "humans", "human": "humans", "bot": "bots",
                "boost": "boosts", "boosters": "boosts", "channel": "channels", "role": "roles"}


def is_bump_done(message) -> bool:
    if getattr(message.author, "id", None) != DISBOARD_ID:
        return False
    text = " ".join(f"{e.title or ''} {e.description or ''}" for e in message.embeds) + (message.content or "")
    return "bump done" in text.lower()


def bumper_of(message):
    return bumps.bumper(message)


class VoteButton(discord.ui.DynamicItem[discord.ui.Button], template=r"syke:vote:(?P<site>[a-z0-9]{1,24})"):
    """'I voted': SYKE reminds this person when they can vote on that site again. Works after restarts."""

    def __init__(self, site: str, label: str = "I voted") -> None:
        super().__init__(discord.ui.Button(label=label, style=discord.ButtonStyle.secondary,
                                           custom_id=f"syke:vote:{site}"))
        self.site = site

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["site"])

    async def callback(self, interaction: discord.Interaction) -> None:
        cog = interaction.client.get_cog("Server Tools")
        if cog is None or interaction.guild is None:
            await interaction.response.send_message("Vote reminders aren't running right now.", ephemeral=True)
            return
        await interaction.response.send_message(cog.voted(interaction.guild, interaction.user, self.site,
                                                          interaction.channel_id), ephemeral=True)


def answers_bump_or_known(message, known: bool) -> bool:
    """A bot's reply to a bump command, or any bump result from a bot SYKE already watches."""
    return bumps.answers_bump(message) or (known and bumps.outcome(message) is not None)


def count_for(guild, kind: str) -> int:
    members = getattr(guild, "members", []) or []
    if kind == "members":
        return guild.member_count or len(members)
    if kind == "humans":
        return sum(1 for m in members if not m.bot)
    if kind == "bots":
        return sum(1 for m in members if m.bot)
    if kind == "boosts":
        return guild.premium_subscription_count or 0
    if kind == "channels":
        return len(guild.channels)
    if kind == "roles":
        return max(0, len(guild.roles) - 1)
    return 0


def counter_name(template: str, count: int) -> str:
    return template.replace("{count}", f"{count:,}")[:100]


class ServerTools(commands.Cog, name="Server Tools"):
    def __init__(self, bot) -> None:
        self.bot = bot
        self.storage = bot.storage
        self._chunked: dict[int, float] = {}

    async def cog_load(self) -> None:
        with contextlib.suppress(Exception):
            self.bot.add_dynamic_items(VoteButton)
        self._bump_loop.start()
        self._counter_loop.start()

    def cog_unload(self) -> None:
        self._bump_loop.cancel()
        self._counter_loop.cancel()

    def _p(self, ctx) -> str:
        return self.bot.prefix_for(ctx.guild.id) if hasattr(self.bot, "prefix_for") else "!"

    # --- bump reminder ---

    def _bump(self, gid: int) -> dict:
        cfg = self.storage.get_config(gid, BUMP_KEY) or {}
        if cfg.get("next_at") and not cfg.get("services"):       # from before other bots were watched
            cfg["services"] = {str(DISBOARD_ID): {"name": "DISBOARD", "cooldown": BUMP_COOLDOWN,
                                                  "next_at": cfg["next_at"],
                                                  "remind_channel": cfg.get("remind_channel")}}
        return cfg

    def _services(self, gid: int) -> dict:
        return {k: dict(v) for k, v in (self._bump(gid).get("services") or {}).items()}

    def _sites(self, guild) -> list[dict]:
        """The server's voting sites with their links."""
        out = []
        for site in (self._bump(guild.id).get("sites") or [])[:MAX_SITES]:
            url = site.get("url") or ""
            if url:
                out.append(site)
        return out

    def _vote_rows(self, guild) -> list[discord.ui.ActionRow]:
        rows = []
        for site in self._sites(guild):
            rows.append(discord.ui.ActionRow(
                discord.ui.Button(label=f"Vote on {site['name']}", style=discord.ButtonStyle.link, url=site["url"]),
                VoteButton(site["key"])))
        return rows

    def _card(self, guild, e: discord.Embed) -> discord.ui.LayoutView:
        from .style import embed_layout
        view = discord.ui.LayoutView(timeout=None)
        view.card = e
        view.add_item(embed_layout(e, rows=self._vote_rows(guild)))
        return view

    @commands.Cog.listener()
    async def on_message(self, message) -> None:
        guild, author = message.guild, message.author
        if guild is None or not getattr(author, "bot", False) or author.id == getattr(self.bot.user, "id", None):
            return
        cfg = self._bump(guild.id)
        if not cfg.get("enabled"):
            return
        services = self._services(guild.id)
        known = str(author.id) in services
        disboard = is_bump_done(message)
        if not (disboard or answers_bump_or_known(message, known)):
            return
        result = "done" if disboard else bumps.outcome(message)
        if result is None:
            return
        now = time.time()
        text = bumps.text_of(message)
        svc = services.get(str(author.id)) or {"name": getattr(author, "display_name", None) or author.name}
        if not known and len(services) >= MAX_SERVICES:
            return
        told = bumps.wait_in(text, now)
        if result == "failed":
            if told and known:                                 # a failed bump still tells us the real wait
                svc["next_at"] = now + told
                services[str(author.id)] = svc
                self.storage.update_config(guild.id, BUMP_KEY, services=services, next_at=None)
            return
        cooldown = int(svc.get("cooldown") or told or bumps.known_cooldown(svc["name"]) or BUMP_COOLDOWN)
        due = now + (told or cooldown)
        who = bumper_of(message)
        counts = dict(cfg.get("counts") or {})
        if who is not None and not getattr(who, "bot", False):
            counts[str(who.id)] = counts.get(str(who.id), 0) + 1
        svc.update(cooldown=cooldown, next_at=due, remind_channel=cfg.get("channel") or message.channel.id,
                   last_by=getattr(who, "id", None))
        services[str(author.id)] = svc
        self.storage.update_config(guild.id, BUMP_KEY, services=services, counts=counts, next_at=None)
        role = f"<@&{cfg['role']}>" if cfg.get("role") else "everyone"
        lines = [(f"Thanks {who.mention} for bumping on **{svc['name']}**." if who else
                  f"Bumped on **{svc['name']}**."), f"I'll remind {role} <t:{int(due)}:R>."]
        if not known and not svc.get("cooldown_set"):
            lines.append(f"-# First bump on {svc['name']} here. If its wait isn't {bumps.nice(due - now)}, set it "
                         f"with `{self._p_gid(guild.id)}bumpreminder cooldown @{author.name} 3h`")
        if self._sites(guild):
            lines.append("While you're here, vote for the server too. Press **I voted** and I'll remind you when "
                         "you can vote again.")
        with contextlib.suppress(discord.HTTPException):
            await message.channel.send(view=self._card(guild, embed("Bump noted", "\n".join(lines), OK)),
                                       allowed_mentions=discord.AllowedMentions.none())

    def _p_gid(self, gid: int) -> str:
        return self.bot.prefix_for(gid) if hasattr(self.bot, "prefix_for") else "!"

    async def remind_due(self, now: float | None = None) -> int:
        now = time.time() if now is None else now
        sent = 0
        for guild in list(getattr(self.bot, "guilds", [])):
            cfg = self._bump(guild.id)
            if not cfg.get("enabled"):
                continue
            services = self._services(guild.id)
            due = [(k, s) for k, s in services.items() if s.get("next_at") and now >= float(s["next_at"])]
            if not due:
                continue
            for k, svc in due:
                svc["next_at"] = None
                services[k] = svc
            self.storage.update_config(guild.id, BUMP_KEY, services=services, next_at=None)
            channel = guild.get_channel(cfg.get("channel") or due[0][1].get("remind_channel") or
                                        cfg.get("remind_channel") or 0)
            if channel is None:
                continue
            role = guild.get_role(cfg.get("role") or 0)
            names = [s["name"] for _, s in due]
            where = names[0] if len(names) == 1 else ", ".join(names[:-1]) + f" and {names[-1]}"
            body = f"The server can be bumped on **{where}** again. Run `/bump` with {'it' if len(names) == 1 else 'each'}."
            if self._sites(guild):
                body += "\n-# Voting helps too. Press **I voted** after and I'll remind you when you can again."
            with contextlib.suppress(discord.HTTPException):
                await channel.send(content=role.mention if role else None,
                                   view=self._card(guild, embed("Time to bump", body, BRAND)),
                                   allowed_mentions=discord.AllowedMentions(roles=[role] if role else False,
                                                                            everyone=False, users=False))
                sent += 1
        return sent

    # --- voting ---

    def voted(self, guild, user, site_key: str, channel_id: int | None) -> str:
        """Someone pressed 'I voted': remember when they can vote again and say so."""
        site = next((s for s in self._sites(guild) if s["key"] == site_key), None)
        if site is None:
            return "That voting site isn't set up here any more."
        voters = dict(self.storage.get_config(guild.id, "bump_votes") or {})
        key = f"{site_key}:{user.id}"
        due = time.time() + int(site.get("cooldown") or 12 * 3600)
        prev = voters.get(key) or {}
        if prev.get("at") and float(prev["at"]) > time.time() + 60:
            return f"I'll already remind you <t:{int(prev['at'])}:R> when you can vote on {site['name']} again."
        voters[key] = {"at": due, "channel": channel_id}
        self.storage.set_config(guild.id, "bump_votes", voters)
        return f"Thanks for voting. I'll DM you <t:{int(due)}:R> when you can vote on {site['name']} again."

    async def vote_due(self, now: float | None = None) -> int:
        now = time.time() if now is None else now
        sent = 0
        for guild in list(getattr(self.bot, "guilds", [])):
            voters = dict(self.storage.get_config(guild.id, "bump_votes") or {})
            ready = [(k, v) for k, v in voters.items() if float(v.get("at") or 0) <= now]
            if not ready:
                continue
            sites = {s["key"]: s for s in self._sites(guild)}
            for key, info in ready:
                voters.pop(key, None)
                site_key, _, uid = key.partition(":")
                site = sites.get(site_key)
                member = guild.get_member(int(uid)) if uid.isdigit() else None
                if site is None or member is None:
                    continue
                e = embed("You can vote again", f"Your vote for **{guild.name}** on {site['name']} is ready.", BRAND)
                view = discord.ui.LayoutView(timeout=None)
                from .style import embed_layout
                view.add_item(embed_layout(e, rows=[discord.ui.ActionRow(
                    discord.ui.Button(label=f"Vote on {site['name']}", style=discord.ButtonStyle.link, url=site["url"]),
                    VoteButton(site_key))]))
                try:
                    await member.send(view=view)
                    sent += 1
                except (discord.HTTPException, AttributeError):
                    channel = guild.get_channel(info.get("channel") or 0)
                    with contextlib.suppress(discord.HTTPException, AttributeError):
                        await channel.send(content=member.mention, view=view,
                                           allowed_mentions=discord.AllowedMentions(users=[member]))
                        sent += 1
            self.storage.set_config(guild.id, "bump_votes", voters)
        return sent

    @tasks.loop(seconds=30)
    async def _bump_loop(self) -> None:
        await self.remind_due()
        await self.vote_due()

    @_bump_loop.before_loop
    async def _bump_ready(self) -> None:
        await self.bot.wait_until_ready()

    @commands.group(name="bumpreminder", aliases=["bump", "bumper", "disboard"], invoke_without_command=True,
                    case_insensitive=True, help="Bump and vote reminders for DISBOARD and other listing bots")
    @commands.guild_only()
    @moderator("manage_guild")
    async def bumpreminder(self, ctx: commands.Context) -> None:
        cfg, p = self._bump(ctx.guild.id), self._p(ctx)
        role = ctx.guild.get_role(cfg.get("role") or 0)
        ch = ctx.guild.get_channel(cfg.get("channel") or 0)
        svc_lines = []
        for sid, s in self._services(ctx.guild.id).items():
            when = f"bump <t:{int(s['next_at'])}:R>" if s.get("next_at") else "ready to bump"
            svc_lines.append(f"**{s['name']}** · every {bumps.nice(s.get('cooldown') or BUMP_COOLDOWN)} · {when}")
        site_lines = [f"**{s['name']}** · every {bumps.nice(s.get('cooldown') or 43200)}" for s in self._sites(ctx.guild)]
        body = (f"**Status:** {'on' if cfg.get('enabled') else 'off'}\n**Pings:** "
                f"{role.mention if role else 'nobody (just a message)'}\n**Channel:** "
                f"{ch.mention if ch else 'wherever the bump happened'}\n\n**Bump bots**\n"
                + ("\n".join(svc_lines) or "None yet. Bump with any listing bot and SYKE picks it up.")
                + "\n\n**Voting sites**\n" + ("\n".join(site_lines) or f"None. `{p}bumpreminder vote add topgg`")
                + f"\n\n`{p}bumpreminder on @Bumpers #bump` · `{p}bumpreminder cooldown @Bot 3h` · "
                f"`{p}bumpreminder vote add topgg` · `{p}bumpreminder top` · `{p}bumpreminder off`")
        await ctx.reply(embed=embed("Bump and vote reminders", body, BRAND),
                        allowed_mentions=discord.AllowedMentions.none())

    @bumpreminder.command(name="on", aliases=["enable", "setup"], help="on [@role] [#channel]")
    async def bump_on(self, ctx: commands.Context, *targets: str) -> None:
        role, channel = None, None
        for t in targets:
            with contextlib.suppress(commands.BadArgument):
                role = await commands.RoleConverter().convert(ctx, t)
                continue
            with contextlib.suppress(commands.BadArgument):
                channel = await commands.TextChannelConverter().convert(ctx, t)
        if role is not None and (role.is_default() or role.managed):
            await ctx.reply(embed=embed("Pick another role", "Use a normal role people can opt into, not @everyone.",
                                        WARN))
            return
        self.storage.update_config(ctx.guild.id, BUMP_KEY, enabled=True, role=getattr(role, "id", None),
                                   channel=getattr(channel, "id", None))
        await ctx.reply(embed=embed("Bump reminder on", "When someone bumps with DISBOARD or any other listing bot, "
                                    f"SYKE thanks them and {('pings ' + role.mention) if role else 'posts a reminder'} "
                                    f"when that bot can be bumped again{(' in ' + channel.mention) if channel else ''}."
                                    f"\n-# Add voting sites with `{self._p(ctx)}bumpreminder vote add topgg`", OK),
                        allowed_mentions=discord.AllowedMentions.none())

    @bumpreminder.command(name="off", aliases=["disable", "stop"], help="Turn the bump reminder off")
    async def bump_off(self, ctx: commands.Context) -> None:
        services = self._services(ctx.guild.id)
        for s in services.values():
            s["next_at"] = None
        self.storage.update_config(ctx.guild.id, BUMP_KEY, enabled=None, next_at=None, services=services)
        await ctx.reply(embed=embed("Bump reminder off", "No more bump reminders.", WARN))

    @bumpreminder.command(name="top", aliases=["leaderboard", "lb"], help="Who bumps the most")
    async def bump_top(self, ctx: commands.Context) -> None:
        counts = (self._bump(ctx.guild.id).get("counts") or {})
        ranked = sorted(counts.items(), key=lambda kv: kv[1], reverse=True)[:10]
        lines = [f"`{i}.` <@{uid}> — {n} bump{'s' if n != 1 else ''}" for i, (uid, n) in enumerate(ranked, 1)]
        await ctx.reply(embed=embed("Top bumpers", "\n".join(lines) or "No bumps counted yet.", BRAND),
                        allowed_mentions=discord.AllowedMentions.none())

    @bumpreminder.command(name="cooldown", aliases=["wait", "every"], help="cooldown @Bot 3h: how long until it "
                                                                            "can be bumped again")
    async def bump_cooldown(self, ctx: commands.Context, bot_user: discord.Member, *, wait: str) -> None:
        secs = bumps.duration(wait)
        if not getattr(bot_user, "bot", False) or secs is None:
            await ctx.reply(embed=embed("Pick a bot and a wait", f"`{self._p(ctx)}bumpreminder cooldown @DISBOARD 2h`",
                                        WARN))
            return
        services = self._services(ctx.guild.id)
        if str(bot_user.id) not in services and len(services) >= MAX_SERVICES:
            await ctx.reply(embed=embed("Too many", f"SYKE watches up to {MAX_SERVICES} bump bots.", WARN))
            return
        svc = services.get(str(bot_user.id)) or {"name": bot_user.display_name}
        svc.update(cooldown=secs, cooldown_set=True)
        services[str(bot_user.id)] = svc
        self.storage.update_config(ctx.guild.id, BUMP_KEY, services=services)
        await ctx.reply(embed=embed("Saved", f"{bot_user.mention} can be bumped every **{bumps.nice(secs)}**.", OK),
                        allowed_mentions=discord.AllowedMentions.none())

    @bumpreminder.command(name="forget", aliases=["removebot"], help="forget @Bot: stop watching a bump bot")
    async def bump_forget(self, ctx: commands.Context, bot_user: discord.Member) -> None:
        services = self._services(ctx.guild.id)
        gone = services.pop(str(bot_user.id), None)
        self.storage.update_config(ctx.guild.id, BUMP_KEY, services=services, next_at=None)
        await ctx.reply(embed=embed("Forgotten" if gone else "Not watched",
                                    f"No more reminders for {bot_user.mention}." if gone else
                                    f"SYKE wasn't watching {bot_user.mention}.", OK if gone else WARN),
                        allowed_mentions=discord.AllowedMentions.none())

    @bumpreminder.group(name="vote", aliases=["votes", "sites"], invoke_without_command=True, case_insensitive=True,
                        help="Voting sites: vote add topgg · vote add <name> <link> [12h] · vote remove <name>")
    async def bump_vote(self, ctx: commands.Context) -> None:
        await self.bumpreminder(ctx)

    @bump_vote.command(name="add", aliases=["set"], help="vote add topgg · vote add <name> <link> [12h]")
    async def vote_add(self, ctx: commands.Context, name: str, url: str = "", *, wait: str = "") -> None:
        key = bumps.site_key(name)
        preset = bumps.VOTE_SITES.get(key)
        if url and not url.startswith(("https://", "http://")):
            wait, url = f"{url} {wait}".strip(), ""
        if not url and preset and preset[2]:
            url = preset[2].format(gid=ctx.guild.id)
        if not key or not url.startswith(("https://", "http://")) or len(url) > 300:
            await ctx.reply(embed=embed("Need the vote link", f"`{self._p(ctx)}bumpreminder vote add topgg` works on "
                                        f"its own. For other sites: `{self._p(ctx)}bumpreminder vote add Discadia "
                                        "https://discadia.com/vote/yourserver 24h`", WARN))
            return
        secs = bumps.duration(wait) or (preset[1] if preset else 12 * 3600)
        cfg = self._bump(ctx.guild.id)
        sites = [s for s in (cfg.get("sites") or []) if s.get("key") != key]
        if len(sites) >= MAX_SITES:
            await ctx.reply(embed=embed("Too many", f"Up to {MAX_SITES} voting sites.", WARN))
            return
        label = preset[0] if preset else name[:24]
        sites.append({"key": key, "name": label, "url": url, "cooldown": secs})
        self.storage.update_config(ctx.guild.id, BUMP_KEY, sites=sites)
        await ctx.reply(embed=embed("Voting site added", f"**{label}** · vote every {bumps.nice(secs)}\n{url}\n-# Its "
                                    "link and an **I voted** button go on every bump card. People who press it get "
                                    "a DM when they can vote again.", OK))

    @bump_vote.command(name="remove", aliases=["delete", "del"], help="vote remove <name>")
    async def vote_remove(self, ctx: commands.Context, *, name: str) -> None:
        key = bumps.site_key(name)
        cfg = self._bump(ctx.guild.id)
        sites = cfg.get("sites") or []
        kept = [s for s in sites if s.get("key") != key]
        self.storage.update_config(ctx.guild.id, BUMP_KEY, sites=kept)
        await ctx.reply(embed=embed("Removed" if len(kept) < len(sites) else "Not found",
                                    f"**{name}** is off the bump cards." if len(kept) < len(sites) else
                                    "No voting site with that name.", OK if len(kept) < len(sites) else WARN))

    @commands.command(name="vote", aliases=["voting"], help="Vote for this server on the sites it's listed on")
    @commands.guild_only()
    async def vote(self, ctx: commands.Context) -> None:
        sites = self._sites(ctx.guild)
        if not sites:
            await ctx.reply(embed=embed("No voting sites yet", "Admins can add them with "
                                        f"`{self._p(ctx)}bumpreminder vote add topgg`.", WARN))
            return
        lines = [f"**{s['name']}** · every {bumps.nice(s.get('cooldown') or 43200)}" for s in sites]
        await ctx.reply(view=self._card(ctx.guild, embed(f"Vote for {ctx.guild.name}", "\n".join(lines) +
                                                         "\n-# Press **I voted** after and I'll DM you when you can "
                                                         "vote again.", BRAND)))

    # --- counters ---

    def _counters(self, gid: int) -> list[dict]:
        return list((self.storage.get_config(gid, COUNTER_KEY) or {}).get("items") or [])

    async def _ensure_members(self, guild) -> None:
        """humans/bots need the full member list; chunk it at most once an hour."""
        if getattr(guild, "chunked", True) or time.monotonic() - self._chunked.get(guild.id, -1e9) < 3600:
            return
        self._chunked[guild.id] = time.monotonic()
        with contextlib.suppress(Exception):
            await guild.chunk(cache=True)

    async def refresh(self, guild) -> int:
        items = self._counters(guild.id)
        if not items:
            return 0
        if any(i["kind"] in ("humans", "bots") for i in items):
            await self._ensure_members(guild)
        kept, renamed = [], 0
        for item in items:
            channel = guild.get_channel(item["channel"])
            if channel is None:
                continue                                    # deleted by hand: forget it
            kept.append(item)
            name = counter_name(item["template"], count_for(guild, item["kind"]))
            if channel.name != name:
                with contextlib.suppress(discord.HTTPException):
                    await channel.edit(name=name, reason="Counter update")
                    renamed += 1
        if len(kept) != len(items):
            self.storage.update_config(guild.id, COUNTER_KEY, items=kept)
        return renamed

    @tasks.loop(minutes=10)
    async def _counter_loop(self) -> None:
        for guild in list(self.bot.guilds):
            await self.refresh(guild)

    @_counter_loop.before_loop
    async def _counter_ready(self) -> None:
        await self.bot.wait_until_ready()

    @commands.group(name="counter", aliases=["counters", "membercount", "statschannel"], invoke_without_command=True,
                    case_insensitive=True, help="Channels whose name shows a live count")
    @commands.guild_only()
    @moderator("manage_channels")
    async def counter(self, ctx: commands.Context) -> None:
        await self.counter_list(ctx)

    @counter.command(name="add", aliases=["create", "new"], help="add members|humans|bots|boosts|channels|roles [name]")
    async def counter_add(self, ctx: commands.Context, kind: str, *, template: str | None = None) -> None:
        kind = KIND_ALIASES.get(kind.lower(), kind.lower())
        if kind not in TEMPLATES:
            await ctx.reply(embed=embed("Which count?", "`members`, `humans`, `bots`, `boosts`, `channels` or `roles`.",
                                        WARN))
            return
        items = self._counters(ctx.guild.id)
        if len(items) >= MAX_COUNTERS:
            await ctx.reply(embed=embed("Too many", f"Up to {MAX_COUNTERS} counters.", WARN))
            return
        if bot_lacks(ctx.guild, "manage_channels"):
            await ctx.reply(embed=embed("SYKE needs a permission", "Give SYKE **Manage Channels**.", DANGER))
            return
        template = (template or TEMPLATES[kind])[:90]
        if "{count}" not in template:
            template = template.rstrip() + ": {count}"
        if kind in ("humans", "bots"):
            await self._ensure_members(ctx.guild)
        overwrites = {ctx.guild.default_role: discord.PermissionOverwrite(connect=False, view_channel=True),
                      ctx.guild.me: discord.PermissionOverwrite(connect=True, view_channel=True, manage_channels=True)}
        try:
            channel = await ctx.guild.create_voice_channel(counter_name(template, count_for(ctx.guild, kind)),
                                                           overwrites=overwrites, position=0,
                                                           reason=f"Counter added by {ctx.author}")
        except discord.HTTPException:
            await ctx.reply(embed=embed("Couldn't create it", "Discord refused to make the channel.", DANGER))
            return
        items.append({"channel": channel.id, "kind": kind, "template": template})
        self.storage.update_config(ctx.guild.id, COUNTER_KEY, items=items)
        await ctx.reply(embed=embed("✅ Counter added", f"{channel.mention} updates every 10 minutes. People can see "
                                    "it but not join it.", OK))

    @counter.command(name="remove", aliases=["delete", "del"], help="Delete a counter channel")
    async def counter_remove(self, ctx: commands.Context, channel: discord.VoiceChannel) -> None:
        items = self._counters(ctx.guild.id)
        kept = [i for i in items if i["channel"] != channel.id]
        if len(kept) == len(items):
            await ctx.reply(embed=embed("Not a counter", f"{channel.mention} isn't one of SYKE's counters.", WARN))
            return
        self.storage.update_config(ctx.guild.id, COUNTER_KEY, items=kept)
        with contextlib.suppress(discord.HTTPException):
            await channel.delete(reason=f"Counter removed by {ctx.author}")
        await ctx.reply(embed=embed("✅ Counter removed", "The channel is gone.", OK))

    @counter.command(name="list", aliases=["all"], help="Counter channels")
    async def counter_list(self, ctx: commands.Context) -> None:
        items, p = self._counters(ctx.guild.id), self._p(ctx)
        lines = [f"<#{i['channel']}> — {i['kind']}" for i in items if ctx.guild.get_channel(i["channel"])]
        await ctx.reply(embed=embed("📊 Counters", ("\n".join(lines) or "None yet.") +
                                    f"\n\n`{p}counter add members` · `{p}counter add boosts 💎 {{count}} boosts` · "
                                    f"`{p}counter remove #channel`", BRAND))
