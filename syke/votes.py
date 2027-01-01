"""Votes for the server on listing sites: counted the moment they happen, thanked, rewarded, and reminded.

Like Vote Manager: each site sends SYKE a message (a webhook) every time someone votes. An admin runs
`vote setup topgg`, SYKE DMs them a link and a password, and they paste both into the site's webhook settings.
From then on every vote is counted with nobody pressing anything:

    * posted in a vote channel, with the running total
    * a reward role for a while (12 hours by default), bigger roles at vote milestones, and server money
    * a DM when the person can vote on that site again
    * `vote top`: who votes most

Sites that can't send votes keep the "I voted" button: people press it and get the same reminder.

Admins (Manage Server):
    vote setup <site> [vote link] [12h]   add a site; SYKE DMs the webhook link and password
    vote secret topgg whs_…               Top.gg's newer webhooks sign each vote with a secret it makes
    vote channel #votes · vote role @Voter 12h · vote money 100 · vote reward 10 @Regular
    vote remove <site> · vote settings
Everyone: `vote` (the links), `vote top`.
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import logging
import re
import secrets
import time

import discord
from discord.ext import commands, tasks

from . import bumps
from .moderation import BRAND, OK, WARN, embed
from .style import embed_layout

log = logging.getLogger("syke.votes")

KEY = "votes"
REMIND_KEY = "bump_votes"
MAX_SITES = 6
MAX_REWARDS = 10
HOOK_PATH = "/api/votes/{gid}/{site}"            # on the dashboard's address, which passes it on to SYKE

# Sites servers are listed on. (name, hours between votes, vote page when SYKE can work it out)
SITES = {
    "topgg": ("Top.gg", 12, "https://top.gg/servers/{gid}/vote"),
    "discordservers": ("Discord Servers", 12, None),
    "discordplace": ("discord.place", 24, "https://discord.place/servers/{gid}"),
    "discadia": ("Discadia", 24, None),
    "discordlist": ("Discord List", 24, None),
    "disurl": ("Disurl", 12, None),
    "discords": ("Discords", 12, None),
    "infinitybots": ("Infinity Bot List", 12, None),
    "guildsme": ("Guilds.me", 6, "https://guilds.me/servers/{gid}"),
}
ALIASES = {"top.gg": "topgg", "top": "topgg", "discordservers.com": "discordservers", "dsc": "discordservers",
           "discord.place": "discordplace", "place": "discordplace", "discadia.com": "discadia",
           "discordlist.gg": "discordlist", "disurl.me": "disurl", "discords.com": "discords",
           "infinity": "infinitybots", "ibl": "infinitybots", "guilds.me": "guildsme", "guilds": "guildsme",
           "guild": "guildsme"}


def site_key(name: str) -> str:
    low = (name or "").strip().lower()
    return ALIASES.get(low, bumps.site_key(low))


def from_link(url: str) -> tuple[str, str]:
    """A vote link on its own → (site key, site name), from its web address: guilds.me → guildsme, Guilds.me."""
    host = re.sub(r"^https?://", "", url.strip().lower()).split("/")[0].removeprefix("www.")
    key = ALIASES.get(host) or site_key(host.rsplit(".", 1)[0] if host.count(".") else host)
    preset = SITES.get(key)
    return key, preset[0] if preset else host[:24]


def voter_of(payload: dict) -> int | None:
    """The voter's Discord id, whichever shape the site sends."""
    candidates = [payload.get("user"), payload.get("userId"), payload.get("user_id"), payload.get("userID")]
    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    user = data.get("user") if isinstance(data.get("user"), dict) else {}
    candidates += [user.get("platform_id"), user.get("id"), data.get("user") if not user else None]
    voter = payload.get("voter") if isinstance(payload.get("voter"), dict) else {}
    candidates.append(voter.get("id"))
    if isinstance(payload.get("user"), dict):
        candidates.append(payload["user"].get("id"))
    for c in candidates:
        if isinstance(c, (str, int)) and str(c).isdigit() and 15 <= len(str(c)) <= 20:
            return int(c)
    return None


def is_test(payload: dict) -> bool:
    kind = str(payload.get("type") or "").lower()
    return kind in ("test", "webhook.test") or payload.get("test") is True or payload.get("isTest") is True


def server_of(payload: dict) -> int | None:
    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    project = data.get("project") if isinstance(data.get("project"), dict) else {}
    for c in (payload.get("guild"), payload.get("guild_id"), payload.get("server"), project.get("platform_id")):
        if isinstance(c, (str, int)) and str(c).isdigit():
            return int(c)
    return None


def signed_by_topgg(raw: bytes, header: str, secret: str, now: float) -> bool:
    """Top.gg's newer webhooks: `t=<unix>,v1=<hex HMAC-SHA256 of "<t>.<body>">`, at most 5 minutes old."""
    parts = dict(p.split("=", 1) for p in header.split(",") if "=" in p)
    stamp, sig = parts.get("t", ""), parts.get("v1", "")
    if not stamp.isdigit() or abs(now - int(stamp)) > 300 or not sig:
        return False
    want = hmac.new(secret.encode(), stamp.encode() + b"." + raw, hashlib.sha256).hexdigest()
    return hmac.compare_digest(want, sig)


class VoteButton(discord.ui.DynamicItem[discord.ui.Button], template=r"syke:vote:(?P<site>[a-z0-9]{1,24})"):
    """'I voted' (for sites that can't tell SYKE themselves): a reminder when they can vote again."""

    def __init__(self, site: str, label: str = "I voted") -> None:
        super().__init__(discord.ui.Button(label=label, style=discord.ButtonStyle.secondary,
                                           custom_id=f"syke:vote:{site}"))
        self.site = site

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["site"])

    async def callback(self, interaction: discord.Interaction) -> None:
        cog = interaction.client.get_cog("Votes")
        if cog is None or interaction.guild is None:
            await interaction.response.send_message("Vote reminders aren't running right now.", ephemeral=True)
            return
        await interaction.response.send_message(cog.voted(interaction.guild, interaction.user, self.site,
                                                          interaction.channel_id), ephemeral=True)


class Votes(commands.Cog, name="Votes"):
    def __init__(self, bot) -> None:
        self.bot = bot
        self.storage = bot.storage
        self._recent: dict[tuple[int, int, str], float] = {}

    async def cog_load(self) -> None:
        with contextlib.suppress(Exception):
            self.bot.add_dynamic_items(VoteButton)
        self._loop.start()

    def cog_unload(self) -> None:
        self._loop.cancel()

    def _p(self, gid: int) -> str:
        return self.bot.prefix_for(gid) if hasattr(self.bot, "prefix_for") else "!"

    # --- setup ---

    def conf(self, gid: int) -> dict:
        cfg = dict(self.storage.get_config(gid, KEY) or {})
        if "sites" not in cfg:                          # sites added from the bump reminder before votes had a home
            old = (self.storage.get_config(gid, "bump") or {}).get("sites") or []
            cfg["sites"] = [dict(s) for s in old]
        return cfg

    @staticmethod
    def _wait(site: dict) -> dict:
        """A known site's wait follows what SYKE knows of it, unless an admin set their own."""
        preset = SITES.get(site.get("key"))
        if preset and not site.get("custom"):
            site = dict(site, cooldown=preset[1] * 3600)
        return site

    def sites(self, guild) -> list[dict]:
        return [self._wait(s) for s in self.conf(guild.id).get("sites") or [] if s.get("url")][:MAX_SITES]

    def site(self, guild, key: str) -> dict | None:
        return next((self._wait(s) for s in self.conf(guild.id).get("sites") or [] if s.get("key") == key), None)

    def save_sites(self, gid: int, sites: list[dict]) -> None:
        self.storage.update_config(gid, KEY, sites=sites)

    def hook_url(self, gid: int, key: str) -> str:
        base = (getattr(getattr(self.bot, "settings", None), "dashboard_url", "") or "").rstrip("/")
        return f"{base}{HOOK_PATH.format(gid=gid, site=key)}" if base else ""

    def add_site(self, guild, name: str, url: str = "", wait: str = "") -> tuple[dict | None, str]:
        """Add or update a voting site. Returns (site, problem)."""
        if name.lower().startswith(("https://", "http://")):        # just a link: the site comes from it
            wait, url = f"{url} {wait}".strip(), name
            key, name = from_link(url)
        else:
            key = site_key(name)
        preset = SITES.get(key)
        if url and not url.startswith(("https://", "http://")):
            wait, url = f"{url} {wait}".strip(), ""
        old = self.site(guild, key) or {}
        url = url or old.get("url") or (preset[2].format(gid=guild.id) if preset and preset[2] else "")
        if not key or not url.startswith(("https://", "http://")) or len(url) > 300:
            p = self._p(guild.id)
            return None, (f"Paste the site's vote link: `{p}vote setup https://discadia.com/vote/yourserver` (the name "
                          f"in front is optional). Top.gg, discord.place and Guilds.me work with just the name, like "
                          f"`{p}vote setup topgg`.")
        chosen = bumps.duration(wait)
        custom = bool(chosen) or (bool(old.get("custom")) and not chosen)
        secs = chosen or (old.get("cooldown") if old.get("custom") else None) or ((preset[1] if preset else 12) * 3600)
        sites = [s for s in self.conf(guild.id).get("sites") or [] if s.get("key") != key]
        if len(sites) >= MAX_SITES:
            return None, f"Up to {MAX_SITES} voting sites."
        site = {"key": key, "name": preset[0] if preset else name[:24], "url": url, "cooldown": int(secs),
                "custom": custom or not preset, "secret": old.get("secret") or secrets.token_urlsafe(24),
                "signing": old.get("signing"), "live": old.get("live")}
        sites.append(site)
        self.save_sites(guild.id, sites)
        return site, ""

    # --- cards ---

    def rows(self, guild) -> list[discord.ui.ActionRow]:
        """A row per site: its vote link, plus 'I voted' when the site hasn't sent SYKE a vote yet."""
        rows = []
        for site in self.sites(guild):
            items = [discord.ui.Button(label=f"Vote on {site['name']}", style=discord.ButtonStyle.link,
                                       url=site["url"])]
            if not site.get("live"):
                items.append(VoteButton(site["key"]))
            rows.append(discord.ui.ActionRow(*items))
        return rows

    def card(self, guild, e: discord.Embed) -> discord.ui.LayoutView:
        view = discord.ui.LayoutView(timeout=None)
        view.card = e
        view.add_item(embed_layout(e, rows=self.rows(guild)))
        return view

    # --- votes ---

    def total(self, gid: int, uid: int) -> int:
        row = self.storage._read("SELECT COUNT(*) FROM votes_log WHERE guild_id = ? AND user_id = ?", (gid, uid))
        return int(row[0][0]) if row else 0

    def remind_at(self, guild, uid: int, key: str, at: float, channel_id: int | None) -> None:
        voters = dict(self.storage.get_config(guild.id, REMIND_KEY) or {})
        voters[f"{key}:{uid}"] = {"at": at, "channel": channel_id}
        self.storage.set_config(guild.id, REMIND_KEY, voters)

    def voted(self, guild, user, key: str, channel_id: int | None) -> str:
        """Someone pressed 'I voted'."""
        site = self.site(guild, key)
        if site is None:
            return "That voting site isn't set up here any more."
        prev = (self.storage.get_config(guild.id, REMIND_KEY) or {}).get(f"{key}:{user.id}") or {}
        if prev.get("at") and float(prev["at"]) > time.time() + 60:
            return f"I'll already remind you <t:{int(prev['at'])}:R> when you can vote on {site['name']} again."
        due = time.time() + int(site.get("cooldown") or 43200)
        self.remind_at(guild, user.id, key, due, channel_id)
        return f"Thanks for voting. I'll DM you <t:{int(due)}:R> when you can vote on {site['name']} again."

    async def receive(self, gid: int, key: str, headers, raw: bytes) -> tuple[int, str]:
        """A vote from a site's webhook. Returns (HTTP status, text)."""
        guild = self.bot.get_guild(gid) if hasattr(self.bot, "get_guild") else None
        site = self.site(guild, key) if guild is not None else None
        if guild is None or site is None:
            return 404, "Unknown server or site."
        signature = headers.get("x-topgg-signature") or ""
        if signature and site.get("signing"):
            ok = signed_by_topgg(raw, signature, site["signing"], time.time())
        else:
            # SYKE's own password, or the key the site made for itself (Guilds.me and others show one to copy)
            given = (headers.get("Authorization") or "").strip()
            if given.lower().startswith("bearer "):
                given = given[7:].strip()
            keys = [str(k) for k in (site.get("secret"), site.get("signing")) if k]
            ok = any(hmac.compare_digest(given.encode(), k.encode()) for k in keys)
        if not ok:
            log.info("Rejected a %s vote for %s: wrong password", key, gid)
            return 401, "Wrong authorization."
        try:
            payload = json.loads(raw.decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            return 400, "Not JSON."
        if not isinstance(payload, dict):
            return 400, "Bad payload."
        other = server_of(payload)
        if other is not None and other != gid:
            return 400, "That vote is for another server."
        if not site.get("live"):
            sites = [dict(s, live=True) if s.get("key") == key else s for s in self.conf(gid).get("sites") or []]
            self.save_sites(gid, sites)
        if is_test(payload):
            await self.log_vote(guild, site, None, test=True)
            return 200, "Test received."
        uid = voter_of(payload)
        if uid is None:
            log.warning("A %s vote for %s had no voter SYKE could read (fields: %s)", key, gid,
                        ", ".join(sorted(payload))[:300])
            return 400, "No voter in the payload."
        now = time.time()
        if now - self._recent.get((gid, uid, key), 0) < 120:       # the site retrying the same vote
            return 200, "Already counted."
        self._recent[(gid, uid, key)] = now
        self.storage._insert("INSERT INTO votes_log (guild_id, user_id, site, at) VALUES (?, ?, ?, ?)",
                             (gid, uid, key, now))
        wait = payload.get("vote_again")
        wait = float(wait) if isinstance(wait, (int, float)) and 60 <= wait <= 7 * 86400 else site.get("cooldown")
        self.remind_at(guild, uid, key, now + float(wait or 43200), None)
        member = guild.get_member(uid)
        if member is None:
            with contextlib.suppress(discord.HTTPException, AttributeError):
                member = await guild.fetch_member(uid)
        got = await self.reward(guild, member, uid) if member is not None else []
        await self.log_vote(guild, site, member or uid, got=got, wait=float(wait or 43200))
        return 200, "Counted."

    async def reward(self, guild, member, uid: int) -> list[str]:
        """The vote's rewards: a role for a while, milestone roles, money. Returns what they got, in words."""
        cfg, got = self.conf(guild.id), []
        total = self.total(guild.id, uid)
        role = guild.get_role(int(cfg.get("role") or 0))
        if role is not None:
            hours = float(cfg.get("role_hours") or 12)
            with contextlib.suppress(discord.HTTPException):
                if role not in member.roles:
                    await member.add_roles(role, reason="Voted for the server")
                self.storage.add_temp_role(guild.id, uid, role.id, time.time() + hours * 3600,
                                           getattr(getattr(self.bot, "user", None), "id", 0) or 0, "Voted")
                got.append(f"{role.mention} for {bumps.nice(hours * 3600)}")
        for step in cfg.get("rewards") or []:
            if int(step.get("votes") or 0) == total:
                milestone = guild.get_role(int(step.get("role") or 0))
                if milestone is not None and milestone not in member.roles:
                    with contextlib.suppress(discord.HTTPException):
                        await member.add_roles(milestone, reason=f"{total} votes for the server")
                        got.append(f"{milestone.mention} for reaching {total} votes")
        amount = int(cfg.get("money") or 0)
        money = self.bot.get_cog("Money") if hasattr(self.bot, "get_cog") else None
        if amount > 0 and money is not None and money.on(guild.id):
            paid = money.pay(guild.id, uid, amount, "vote", "voted for the server", earned=True)
            if paid:
                got.append(f"**{money.theme(guild.id).amount(amount)}**")
        return got

    async def log_vote(self, guild, site: dict, who, *, got=(), wait: float = 0, test: bool = False) -> None:
        cfg = self.conf(guild.id)
        channel = guild.get_channel(int(cfg.get("channel") or 0))
        if channel is None:
            return
        if test:
            e = embed("Votes are connected", f"{site['name']} just sent a test vote, so real votes will show up here.",
                      OK)
        else:
            mention = getattr(who, "mention", None) or f"<@{who}>"
            uid = getattr(who, "id", who)
            total = self.total(guild.id, uid)
            lines = [f"{mention} voted on **{site['name']}**. That's {total} vote{'s' if total != 1 else ''} from them."]
            if got:
                lines.append("They got " + ", ".join(got) + ".")
            lines.append(f"-# They can vote again <t:{int(time.time() + wait)}:R>. I'll DM them when it's time.")
            e = embed("Thanks for voting", "\n".join(lines), BRAND)
        from .style import HERE
        HERE.set(guild)
        with contextlib.suppress(discord.HTTPException):
            await channel.send(view=self.card(guild, e), allowed_mentions=discord.AllowedMentions.none())

    async def remind_due(self, now: float | None = None) -> int:
        now = time.time() if now is None else now
        sent = 0
        for guild in list(getattr(self.bot, "guilds", [])):
            voters = dict(self.storage.get_config(guild.id, REMIND_KEY) or {})
            ready = [(k, v) for k, v in voters.items() if float(v.get("at") or 0) <= now]
            if not ready:
                continue
            sites = {s["key"]: s for s in self.sites(guild)}
            for key, info in ready:
                voters.pop(key, None)
                site_key_, _, uid = key.partition(":")
                site = sites.get(site_key_)
                member = guild.get_member(int(uid)) if uid.isdigit() else None
                if site is None or member is None:
                    continue
                e = embed("You can vote again", f"Your vote for **{guild.name}** on {site['name']} is ready.", BRAND)
                view = discord.ui.LayoutView(timeout=None)
                items = [discord.ui.Button(label=f"Vote on {site['name']}", style=discord.ButtonStyle.link,
                                           url=site["url"])]
                if not site.get("live"):
                    items.append(VoteButton(site_key_))
                view.add_item(embed_layout(e, rows=[discord.ui.ActionRow(*items)]))
                try:
                    await member.send(view=view)
                    sent += 1
                except (discord.HTTPException, AttributeError):
                    channel = guild.get_channel(info.get("channel") or int(self.conf(guild.id).get("channel") or 0))
                    with contextlib.suppress(discord.HTTPException, AttributeError):
                        await channel.send(content=member.mention, view=view,
                                           allowed_mentions=discord.AllowedMentions(users=[member]))
                        sent += 1
            self.storage.set_config(guild.id, REMIND_KEY, voters)
        return sent

    @tasks.loop(seconds=30)
    async def _loop(self) -> None:
        await self.remind_due()

    @_loop.before_loop
    async def _ready(self) -> None:
        await self.bot.wait_until_ready()

    # --- commands ---

    def _admin(self, ctx) -> bool:
        perms = getattr(ctx.author, "guild_permissions", None)
        owners = getattr(getattr(self.bot, "settings", None), "owner_ids", ()) or ()
        return bool(perms and (perms.manage_guild or perms.administrator)) or ctx.author.id in owners

    async def _need_admin(self, ctx) -> bool:
        if self._admin(ctx):
            return True
        await ctx.reply(embed=embed("Admins only", "You need **Manage Server** for that.", WARN))
        return False

    @commands.group(name="vote", aliases=["voting", "votes"], invoke_without_command=True, case_insensitive=True,
                    help="Vote for this server on the sites it's listed on")
    @commands.guild_only()
    async def vote(self, ctx: commands.Context) -> None:
        sites = self.sites(ctx.guild)
        p = self._p(ctx.guild.id)
        if not sites:
            await ctx.reply(embed=embed("No voting sites yet", f"Admins can add them with `{p}vote setup topgg`.",
                                        WARN))
            return
        lines = [f"**{s['name']}** · every {bumps.nice(s.get('cooldown') or 43200)}" for s in sites]
        manual = any(not s.get("live") for s in sites)
        tail = ("\n-# Votes are counted the moment you vote, and I'll DM you when you can vote again."
                if not manual else "\n-# Press **I voted** after, where there's one, and I'll DM you when you can "
                "vote again.")
        await ctx.reply(view=self.card(ctx.guild, embed(f"Vote for {ctx.guild.name}", "\n".join(lines) + tail, BRAND)))

    @vote.command(name="setup", aliases=["add", "site"], help="setup <site> [vote link] [12h]")
    async def vote_setup(self, ctx: commands.Context, name: str = "", url: str = "", *, wait: str = "") -> None:
        if not await self._need_admin(ctx):
            return
        p = self._p(ctx.guild.id)
        if not name:
            known = ", ".join(f"`{k}`" for k in SITES)
            await ctx.reply(embed=embed("Set up a voting site", f"`{p}vote setup topgg` · `{p}vote setup Discadia "
                                        f"<vote link> 24h`\nSites SYKE knows: {known}. Others work too with their "
                                        "link.", BRAND))
            return
        site, problem = self.add_site(ctx.guild, name, url, wait)
        if site is None:
            await ctx.reply(embed=embed("Couldn't add it", problem, WARN))
            return
        hook = self.hook_url(ctx.guild.id, site["key"])
        steps = (f"**1.** Open **{site['name']}** and go to your server's settings, then **Webhooks**.\n"
                 f"**2.** Webhook URL:\n```{hook}```\n**3.** Authorization:\n```{site['secret']}```\n"
                 "**4.** Save, then press the site's **Test** button. A message in your vote channel means it works.")
        if site["key"] == "topgg":
            steps += (f"\n\nIf Top.gg instead gives *you* a secret starting with `whs_`, send it to me with "
                      f"`{p}vote secret topgg whs_…` (I'll delete your message).")
        else:
            steps += (f"\n\nIf {site['name']} shows its own key to copy (like **Webhook Authorisation**) instead of "
                      f"letting you type one, copy it and send it to me with `{p}vote secret {site['key']} <key>` "
                      "(I'll delete your message). Then paste only the Webhook URL above into the site.")
        if not hook:
            steps = "The bot's web address isn't set (SYKE_DASHBOARD_URL), so sites can't reach it yet."
        cfg = self.conf(ctx.guild.id)
        if not cfg.get("channel"):
            steps += f"\n\nPick where votes are posted with `{p}vote channel #votes`."
        try:
            await ctx.author.send(embed=embed(f"Connect {site['name']} to {ctx.guild.name}", steps, BRAND))
            where = "I've sent you the webhook details in DMs, since they include a password."
        except (discord.HTTPException, AttributeError):
            where = "I couldn't DM you the webhook details. Open your DMs and run this again."
        await ctx.reply(embed=embed(f"{site['name']} added", f"Vote link: {site['url']}\nPeople can vote every "
                                    f"{bumps.nice(site['cooldown'])}.\n{where}", OK))

    @vote.command(name="secret", aliases=["signing", "key"], help="secret <site> <key>: the key the site gives you")
    async def vote_secret(self, ctx: commands.Context, name: str, *, value: str) -> None:
        with contextlib.suppress(discord.HTTPException, AttributeError):
            await ctx.message.delete()
        if not await self._need_admin(ctx):
            return
        key = site_key(name)
        sites = self.conf(ctx.guild.id).get("sites") or []
        if not any(s.get("key") == key for s in sites):
            await ctx.send(embed=embed("Set it up first", f"`{self._p(ctx.guild.id)}vote setup {name}`", WARN))
            return
        self.save_sites(ctx.guild.id, [dict(s, signing=value.strip()[:200]) if s.get("key") == key else s
                                       for s in sites])
        await ctx.send(embed=embed("Saved", f"{ctx.author.mention}, votes from that site are now checked with its "
                                   "key. I deleted your message so nobody else saw it. Press the site's test or "
                                   "simulate button to check it works.", OK),
                       allowed_mentions=discord.AllowedMentions.none())

    @vote.command(name="remove", aliases=["delete", "del"], help="remove <site>")
    async def vote_remove(self, ctx: commands.Context, *, name: str) -> None:
        if not await self._need_admin(ctx):
            return
        key = site_key(name)
        sites = self.conf(ctx.guild.id).get("sites") or []
        kept = [s for s in sites if s.get("key") != key]
        self.save_sites(ctx.guild.id, kept)
        gone = len(kept) < len(sites)
        await ctx.reply(embed=embed("Removed" if gone else "Not found", f"**{name}** is gone, and its webhook "
                                    "password stops working." if gone else "No voting site with that name.",
                                    OK if gone else WARN))

    @vote.command(name="channel", help="channel #votes: where votes are posted")
    async def vote_channel(self, ctx: commands.Context, channel: discord.TextChannel | None = None) -> None:
        if not await self._need_admin(ctx):
            return
        self.storage.update_config(ctx.guild.id, KEY, channel=getattr(channel, "id", None))
        await ctx.reply(embed=embed("Saved", f"Votes are posted in {channel.mention}." if channel else
                                    "Votes aren't posted anywhere now.", OK))

    @vote.command(name="role", help="role @Voter [12h]: a role for a while after each vote")
    async def vote_role(self, ctx: commands.Context, role: discord.Role | None = None, *, wait: str = "") -> None:
        if not await self._need_admin(ctx):
            return
        if role is not None and (role.is_default() or role.managed or role >= ctx.guild.me.top_role):
            await ctx.reply(embed=embed("Pick another role", "Use a normal role below SYKE's.", WARN))
            return
        hours = (bumps.duration(wait) or 12 * 3600) / 3600
        self.storage.update_config(ctx.guild.id, KEY, role=getattr(role, "id", None), role_hours=hours)
        await ctx.reply(embed=embed("Saved", f"Voters get {role.mention} for {bumps.nice(hours * 3600)} after each "
                                    "vote." if role else "No vote role now.", OK),
                        allowed_mentions=discord.AllowedMentions.none())

    @vote.command(name="money", aliases=["coins", "pay"], help="money 100: server money for each vote")
    async def vote_money(self, ctx: commands.Context, amount: int = 0) -> None:
        if not await self._need_admin(ctx):
            return
        amount = max(0, min(1_000_000, amount))
        self.storage.update_config(ctx.guild.id, KEY, money=amount or None)
        await ctx.reply(embed=embed("Saved", f"Each vote pays **{amount:,}** of the server's money." if amount else
                                    "Votes don't pay money now.", OK))

    @vote.command(name="reward", aliases=["milestone"], help="reward 10 @Regular: a role at a vote count "
                                                             "(reward 10 off removes it)")
    async def vote_reward(self, ctx: commands.Context, votes: int, role: str) -> None:
        if not await self._need_admin(ctx):
            return
        steps = [s for s in self.conf(ctx.guild.id).get("rewards") or [] if int(s.get("votes") or 0) != votes]
        if role.lower() not in ("off", "none", "remove"):
            try:
                found = await commands.RoleConverter().convert(ctx, role)
            except commands.BadArgument:
                await ctx.reply(embed=embed("Pick a role", f"`{self._p(ctx.guild.id)}vote reward 10 @Regular`", WARN))
                return
            if len(steps) >= MAX_REWARDS or votes < 1:
                await ctx.reply(embed=embed("Can't add that", f"Up to {MAX_REWARDS} milestones, from 1 vote.", WARN))
                return
            steps.append({"votes": votes, "role": found.id})
        steps.sort(key=lambda s: s["votes"])
        self.storage.update_config(ctx.guild.id, KEY, rewards=steps)
        await ctx.reply(embed=embed("Saved", "\n".join(f"**{s['votes']} votes** → <@&{s['role']}>" for s in steps)
                                    or "No milestone roles.", OK), allowed_mentions=discord.AllowedMentions.none())

    @vote.command(name="top", aliases=["leaderboard", "lb"], help="Who votes for the server most")
    async def vote_top(self, ctx: commands.Context) -> None:
        rows = self.storage._read("SELECT user_id, COUNT(*) AS n FROM votes_log WHERE guild_id = ? GROUP BY user_id "
                                  "ORDER BY n DESC LIMIT 10", (ctx.guild.id,))
        lines = [f"`{i}.` <@{uid}> · {n} vote{'s' if n != 1 else ''}" for i, (uid, n) in enumerate(rows, 1)]
        await ctx.reply(embed=embed("Top voters", "\n".join(lines) or "No votes counted yet.", BRAND),
                        allowed_mentions=discord.AllowedMentions.none())

    @vote.command(name="settings", aliases=["status", "config"], help="How votes are set up here")
    async def vote_settings(self, ctx: commands.Context) -> None:
        if not await self._need_admin(ctx):
            return
        cfg, p = self.conf(ctx.guild.id), self._p(ctx.guild.id)
        site_lines = [f"**{s['name']}** · every {bumps.nice(s.get('cooldown') or 43200)} · "
                      f"{'votes arrive on their own' if s.get('live') else 'waiting for its first vote or test'}"
                      for s in map(self._wait, cfg.get("sites") or [])]
        role = f"<@&{cfg['role']}> for {bumps.nice(float(cfg.get('role_hours') or 12) * 3600)}" if cfg.get("role") \
            else "none"
        body = ("**Sites**\n" + ("\n".join(site_lines) or f"None. `{p}vote setup topgg`") +
                f"\n\n**Posted in:** {('<#' + str(cfg['channel']) + '>') if cfg.get('channel') else 'nowhere'}"
                f"\n**Role after voting:** {role}\n**Money per vote:** {int(cfg.get('money') or 0):,}"
                "\n**Milestones:** " + (", ".join(f"{s['votes']} → <@&{s['role']}>" for s in cfg.get("rewards") or [])
                                         or "none") +
                f"\n\n`{p}vote setup <site>` · `{p}vote channel #votes` · `{p}vote role @Voter 12h` · "
                f"`{p}vote money 100` · `{p}vote reward 10 @Regular`")
        await ctx.reply(embed=embed("Votes", body, BRAND), allowed_mentions=discord.AllowedMentions.none())
