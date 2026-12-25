"""Server builder: the setup wizard's hands. Creates (or reuses) roles, categories and channels with the right
permissions, then switches on the SYKE systems that go with them.

Everything is found by name before it's made, so running the wizard twice doesn't duplicate anything. Roles SYKE
makes carry no permissions. Each `build_*` step writes into its own system's settings (mediaonly, autothread,
autodelete, rolemenus, tickets, verification, voicemaster, counters…), so those commands show and change it later.

Layout it builds:
  📌 START HERE   👋・welcome · ✅・verify · 🎭・roles · 🎨・colors · 🎫・tickets   (read-only)
  📸 MEDIA        📸・selfies (comment threads) · 🖼️・media · 😂・memes · 🐾・pets · 🎨・art · 🍔・food · 🎮・clips
  🔞 NSFW         age-restricted, only the NSFW role and staff see it: 🔞・nsfw-chat · 🔞・nsfw-media · ⚡・flash-n-dash
  🛠️ STAFF        📜・logs
  VoiceMaster's own "Voice Channels" category with ➕ Join to Create
"""

from __future__ import annotations

import contextlib
import logging
import time

import discord

log = logging.getLogger("syke.serverbuild")

START = "📌 START HERE"
MEDIA = "📸 MEDIA"
NSFW = "🔞 NSFW"
STAFF = "🛠️ STAFF"
FUN = "🎉 FUN"

MEDIA_CHANNELS = {  # key: (name, topic, comment threads)
    "selfies": ("📸・selfies", "Show your face 📸 Comment in the thread under each post.", True),
    "media": ("🖼️・media", "Pictures, videos and GIFs. Chat about them in the threads.", True),
    "memes": ("😂・memes", "Memes only. Text gets removed.", False),
    "pets": ("🐾・pets", "Show off your pets 🐶🐱", True),
    "art": ("🎨・art", "Your art, edits and creations.", True),
    "food": ("🍔・food", "What are you eating?", False),
    "clips": ("🎮・clips", "Game clips and highlights.", True),
}
MEDIA_LABELS = {"selfies": "📸 Selfies", "media": "🖼️ Media", "memes": "😂 Memes", "pets": "🐾 Pets", "art": "🎨 Art",
                "food": "🍔 Food", "clips": "🎮 Clips"}
FLASH_TIMES = {30: "30 seconds", 60: "1 minute", 300: "5 minutes", 3600: "1 hour"}
PRONOUNS = [("He/Him", "💙"), ("She/Her", "💗"), ("They/Them", "💜"), ("Any/Ask", "🤍")]
AGES = [("-18", "🧃"), ("18-24", "🎓"), ("25+", "🍷")]
PINGS = [("Announcements", "📣"), ("Events", "🎉"), ("Giveaways", "🎁"), ("Chat Revive", "💬")]
MINOR_ROLE = "-18"
OLD_MINOR_ROLE = "13-17"         # the name the first version used
WELCOME_TEXT = ("Welcome to **{server}** 👋\n\nStart here:\n{steps}\n\nBe nice, have fun, and say hi in chat!")


class Report:
    """What the build did, one line each (shown at the end of the wizard)."""

    def __init__(self) -> None:
        self.lines: list[str] = []
        self.made = {"roles": 0, "channels": 0}

    def ok(self, text: str) -> None:
        self.lines.append(f"✅ {text}")

    def warn(self, text: str) -> None:
        self.lines.append(f"⚠️ {text}")


# --- finding and making -----------------------------------------------------------------------------------------

def _norm(name: str) -> str:
    """Compare names without emoji, dots and case. + and - stay, so "-18", "18+" and "18-24" never match."""
    return "".join(ch for ch in (name or "").lower() if ch.isalnum() or ch in "+-")


def find_role(guild, name: str):
    want = _norm(name)
    return next((r for r in getattr(guild, "roles", []) if _norm(r.name) == want), None)


TEXT, VOICE, CATEGORY = discord.ChannelType.text, discord.ChannelType.voice, discord.ChannelType.category


def find_channel(guild, name: str, category=None, kind=None):
    """A channel with this name (ignoring emoji, dots and case), of this ChannelType, preferring this category."""
    want = _norm(name)
    found = [c for c in getattr(guild, "channels", []) or []
             if _norm(getattr(c, "name", "")) == want and (kind is None or getattr(c, "type", None) == kind)]
    if category is not None:
        found.sort(key=lambda c: getattr(c, "category_id", None) != category.id)
    return found[0] if found else None


async def ensure_role(guild, name: str, report: Report, colour: discord.Colour | None = None,
                      hoist: bool = False):
    role = find_role(guild, name)
    if role is not None:
        return role
    role = await guild.create_role(name=name, colour=colour or discord.Colour.default(), hoist=hoist,
                                   permissions=discord.Permissions.none(), reason="SYKE setup wizard")
    report.made["roles"] += 1
    return role


async def ensure_category(guild, name: str, report: Report, overwrites: dict | None = None):
    category = find_channel(guild, name, kind=CATEGORY)
    if category is not None:
        return category
    category = await guild.create_category(name, overwrites=overwrites or {}, reason="SYKE setup wizard")
    report.made["channels"] += 1
    return category


async def ensure_text(guild, name: str, report: Report, category=None, *, topic: str = "",
                      overwrites: dict | None = None, nsfw: bool = False):
    channel = find_channel(guild, name, category, kind=TEXT)
    if channel is not None:
        return channel
    kwargs = {"topic": topic[:1024], "nsfw": nsfw, "reason": "SYKE setup wizard"}
    if overwrites is not None:
        kwargs["overwrites"] = overwrites
    channel = await guild.create_text_channel(name, category=category, **kwargs)
    report.made["channels"] += 1
    return channel


# --- permissions ------------------------------------------------------------------------------------------------

def _allow(guild, **perms) -> discord.PermissionOverwrite:
    """An allow overwrite with only the permissions SYKE has itself (Discord refuses to let it grant others)."""
    mine = getattr(getattr(guild, "me", None), "guild_permissions", None)
    if mine is not None and not getattr(mine, "administrator", False):
        perms = {k: v for k, v in perms.items() if not v or getattr(mine, k, False)}
    return discord.PermissionOverwrite(**perms)


def _me(guild) -> dict:
    return {guild.me: _allow(guild, view_channel=True, send_messages=True, manage_messages=True, manage_channels=True,
                             manage_threads=True, embed_links=True, read_message_history=True, add_reactions=True,
                             create_private_threads=True, create_public_threads=True, send_messages_in_threads=True)}


def staff_only(guild, staff) -> dict:
    out = {guild.default_role: discord.PermissionOverwrite(view_channel=False), **_me(guild)}
    if staff is not None:
        out[staff] = _allow(guild, view_channel=True, send_messages=True, read_message_history=True)
    return out


def read_only(guild, staff, *, everyone_sees: bool = False) -> dict:
    """Members read, only SYKE and staff post. `everyone_sees` keeps it visible when the server is locked."""
    rule = _allow(guild, send_messages=False, add_reactions=True, create_public_threads=False,
                  create_private_threads=False)
    if everyone_sees:
        rule.view_channel = True
    out = {guild.default_role: rule, **_me(guild)}
    if staff is not None:
        out[staff] = _allow(guild, send_messages=True)
    return out


def nsfw_only(guild, nsfw_role, staff) -> dict:
    out = {guild.default_role: discord.PermissionOverwrite(view_channel=False), **_me(guild),
           nsfw_role: _allow(guild, view_channel=True, send_messages=True, attach_files=True, embed_links=True,
                             read_message_history=True)}
    if staff is not None:
        out[staff] = _allow(guild, view_channel=True, send_messages=True, manage_messages=True)
    return out


# --- SYKE systems ----------------------------------------------------------------------------------------------

def set_media_only(storage, guild_id: int, channel_id: int) -> None:
    channels = dict((storage.get_config(guild_id, "mediaonly") or {}).get("channels") or {})
    channels[str(channel_id)] = channels.get(str(channel_id)) or {"links": False, "warn": True}
    storage.update_config(guild_id, "mediaonly", channels=channels)


def set_comment_threads(storage, guild_id: int, channel_id: int) -> None:
    channels = dict((storage.get_config(guild_id, "autothread") or {}).get("channels") or {})
    channels[str(channel_id)] = channels.get(str(channel_id)) or {"archive": 1440, "name": "💬 {name}"}
    storage.update_config(guild_id, "autothread", channels=channels)


def set_auto_delete(storage, guild_id: int, channel_id: int, seconds: int) -> None:
    channels = dict((storage.get_config(guild_id, "autodelete") or {}).get("channels") or {})
    old = channels.get(str(channel_id)) or {}
    channels[str(channel_id)] = {"after": int(seconds), "mode": "humans", "since": old.get("since") or time.time()}
    storage.update_config(guild_id, "autodelete", channels=channels)


async def media_channel(guild, storage, key: str, report: Report, category, overwrites=None, nsfw: bool = False):
    name, topic, threads = MEDIA_CHANNELS[key]
    channel = await ensure_text(guild, name, report, category, topic=topic, overwrites=overwrites, nsfw=nsfw)
    set_media_only(storage, guild.id, channel.id)
    if threads:
        set_comment_threads(storage, guild.id, channel.id)
    return channel


async def role_menu(bot, guild, channel, key: str, title: str, text: str, items, *, exclusive: bool,
                    style: str = "buttons", colour: str | None = None) -> int | None:
    """Post a preset menu once. If the wizard already posted it, keep it, adding any roles it's missing (a menu
    that came out short or empty on an earlier run gets filled in); if its message is gone, post a new one."""
    from .rolemenus import menu_embed, menu_view, post_menu
    if not items:
        return None
    storage = bot.storage
    posted = dict(storage.get_config(guild.id, "wizard").get("menus") or {})
    data = storage.get_config(guild.id, "rolemenus")
    menus = data.get("menus") or {}
    number = posted.get(key)
    menu = menus.get(str(number)) if number else None
    if menu is not None and menu.get("channel") == channel.id:
        have = {i.get("role") for i in menu.get("items") or []}
        missing = [{"role": r.id, "emoji": e, "label": r.name} for r, e in items if r.id not in have]
        if not missing:
            return number
        menu["items"] = (menu.get("items") or []) + missing
        try:
            await channel.get_partial_message(menu["message"]).edit(embed=menu_embed(menu),
                                                                   view=menu_view(int(number), menu, guild))
            storage.set_config(guild.id, "rolemenus", data)
            return number
        except discord.NotFound:
            del menus[str(number)]                                     # its message is gone: post a new one
            storage.set_config(guild.id, "rolemenus", data)

    from .menu_banners import banner_url
    image = banner_url(getattr(getattr(bot, "settings", None), "dashboard_url", "") or "", key)
    number = await post_menu(storage, guild, channel, title, text, items, style=style, exclusive=exclusive,
                             colour=colour, image=image)
    if number:
        posted[key] = number
        storage.update_config(guild.id, "wizard", menus=posted)
    return number


# --- the steps ---------------------------------------------------------------------------------------------------

class Build:
    """One run of the builder: the guild, the plan from the wizard, what's been made so far, and the report."""

    def __init__(self, bot, guild, author, plan: dict) -> None:
        self.bot, self.guild, self.author, self.plan = bot, guild, author, plan
        self.storage = bot.storage
        self.report = Report()
        self.made: dict = {}          # name: channel / role / category

    def want(self, step: str) -> str:
        return (self.plan.get(step) or {}).get("how") or "skip"

    def picked(self, step: str, kind: str = "channel"):
        ident = (self.plan.get(step) or {}).get("id") or 0
        return self.guild.get_role(ident) if kind == "role" else self.guild.get_channel(ident)

    async def category(self, key: str):
        if key in self.made:
            return self.made[key]
        staff = self.made.get("staff")
        overwrites = {START: None, MEDIA: None, STAFF: staff_only(self.guild, staff)}.get(key)
        self.made[key] = await ensure_category(self.guild, key, self.report, overwrites)
        return self.made[key]

    async def channel(self, step: str, name: str, category: str, topic: str, overwrites=None):
        """The step's channel: the one the admin picked, or a new one SYKE makes, or None for skip."""
        how = self.want(step)
        if how == "pick":
            return self.picked(step)
        if how != "create":
            return None
        return await ensure_text(self.guild, name, self.report, await self.category(category), topic=topic,
                                 overwrites=overwrites)


async def step_staff(b: Build) -> None:
    how = b.want("staff")
    if how == "pick":
        b.made["staff"] = b.picked("staff", "role")
    elif how == "create":
        b.made["staff"] = await ensure_role(b.guild, "🛡️ Staff", b.report, discord.Colour(0x8B5CF6), hoist=True)
        b.report.ok(f"Staff role {b.made['staff'].mention} (no permissions yet: give it the ones your mods need)")


async def step_logs(b: Build) -> None:
    staff = b.made.get("staff")
    b.made["logs"] = await b.channel("logs", "📜・logs", STAFF, "SYKE's logs: deleted and edited messages, "
                                     "moderation, joins and leaves.", staff_only(b.guild, staff))


async def step_verify_roles(b: Build) -> None:
    plan = b.plan.get("verify") or {}
    if plan.get("how") in (None, "skip"):
        return
    b.made["verified"] = b.guild.get_role(plan.get("role") or 0) or await ensure_role(
        b.guild, "✅ Verified", b.report, discord.Colour(0x22C55E))
    if plan.get("lock") or plan.get("unverified"):
        unverified = await ensure_role(b.guild, "Unverified", b.report, discord.Colour(0x71717A))
        b.made["unverified"] = unverified
        autorole = dict(b.storage.get_config(b.guild.id, "autorole"))
        humans = [r for r in autorole.get("humans") or [] if r != unverified.id] + [unverified.id]
        b.storage.update_config(b.guild.id, "autorole", humans=humans)
        b.report.ok(f"New members get {unverified.mention}; verifying takes it away")


async def step_welcome(b: Build) -> None:
    lock = bool((b.plan.get("verify") or {}).get("lock"))
    b.made["welcome"] = await b.channel("welcome", "👋・welcome", START, "Say hi 👋 New members land here.",
                                        read_only(b.guild, b.made.get("staff"), everyone_sees=lock))


async def step_verify(b: Build) -> None:
    plan = b.plan.get("verify") or {}
    how, verified, unverified = plan.get("how"), b.made.get("verified"), b.made.get("unverified")
    if how == "button" and verified is not None:
        channel = (b.guild.get_channel(plan.get("channel") or 0)
                   or await ensure_text(b.guild, "✅・verify", b.report, await b.category(START),
                                        topic="Press Verify to get into the server.",
                                        overwrites=read_only(b.guild, b.made.get("staff"), everyone_sees=True)))
        b.made["verify"] = channel
        b.storage.update_verification(b.guild.id, role_id=verified.id,
                                      remove_role_id=unverified.id if unverified else None, channel_id=channel.id)
        from .verify import post_panel
        await post_panel(b.bot, b.guild, channel, b.bot.prefix_for(b.guild.id) if hasattr(b.bot, "prefix_for")
                         else "!")
        b.report.ok(f"Verify button in {channel.mention}: it gives {verified.mention}"
                    + (f" and takes {unverified.mention}" if unverified else ""))


async def step_roles(b: Build) -> None:
    plan = b.plan.get("roles") or {}
    menus = list(plan.get("menus") or [])
    channel = await b.channel("roles", "🎭・roles", START, "Pick your roles: press a button to add it, again to take "
                              "it off.", read_only(b.guild, b.made.get("staff"), everyone_sees=bool(
                                  (b.plan.get("verify") or {}).get("lock"))))
    if channel is None:
        return
    b.made["roles"] = channel
    posted = []
    presets = {"pronouns": ("🏷️ Pronouns", "Let people know how to refer to you.", PRONOUNS, False),
               "age": ("🎂 Age", "Pick one. **-18** can't get into the 18+ channels.", AGES, True),
               "pings": ("🔔 Pings", "Get pinged for the things you care about.", PINGS, False)}
    for key in ("pronouns", "age", "pings"):
        if key not in menus:
            continue
        title, words, names, exclusive = presets[key]
        from .rolemenus import live_positions, role_issue
        old = find_role(b.guild, OLD_MINOR_ROLE) if key == "age" else None
        if old is not None and find_role(b.guild, MINOR_ROLE) is None:
            await old.edit(name=MINOR_ROLE, reason="SYKE setup wizard: age role renamed")
        roles = [(await ensure_role(b.guild, name, b.report), icon) for name, icon in names]
        if key == "age":
            b.made["minor"] = roles[0][0]
        positions = await live_positions(b.guild)
        issues = {r.id: role_issue(r, b.guild, positions=positions) for r, _ in roles}
        for role, _ in roles:
            if issues[role.id]:
                b.report.warn(f"Left {role.mention} out of {title}: {issues[role.id]}")
        roles = [(r, icon) for r, icon in roles if not issues[r.id]]
        if not roles:
            continue
        number = await role_menu(b.bot, b.guild, channel, key, title, words, roles, exclusive=exclusive)
        if number:
            posted.append(f"{title} (#{number})")
        else:
            b.report.warn(f"Couldn't post the {title} menu in {channel.mention}")
    if posted:
        b.report.ok(f"Role menus in {channel.mention}: {', '.join(posted)}. Change them any time with `rolemenu`")


async def step_colors(b: Build) -> None:
    channel = await b.channel("colors", "🎨・colors", START, "Pick a name colour.", read_only(
        b.guild, b.made.get("staff"), everyone_sees=bool((b.plan.get("verify") or {}).get("lock"))))
    if channel is None:
        return
    b.made["colors"] = channel
    from . import colors
    roles, _ = await colors.make_defaults(b.bot, b.guild)
    if not roles:
        b.report.warn("Made the colour roles but couldn't use them: drag SYKE's role above them, then run "
                      "`color setup` in that channel")
        return
    await retire_old_colour_menu(b)
    prefix = b.bot.prefix_for(b.guild.id) if hasattr(b.bot, "prefix_for") else "!"
    cfg = colors.config(b.storage, b.guild.id)
    if cfg.get("channel") == channel.id and cfg.get("message") and await colors.refresh_panel(b.bot, b.guild, prefix):
        b.report.ok(f"Colour menu in {channel.mention} redrawn with {len(roles)} colours")
    elif await colors.post_panel(b.bot, b.guild, channel, prefix):
        b.report.ok(f"Colour menu in {channel.mention}: {len(roles)} colours in a dropdown. Add your own with "
                    "`color add #hex name`")
    else:
        b.report.warn(f"Couldn't post the colour menu in {channel.mention}")


async def retire_old_colour_menu(b: Build) -> None:
    """The first wizard posted colours as a plain role menu; the colour panel replaces it."""
    posted = dict(b.storage.get_config(b.guild.id, "wizard").get("menus") or {})
    number = posted.pop("colors", None)
    if number is None:
        return
    data = b.storage.get_config(b.guild.id, "rolemenus")
    menu = (data.get("menus") or {}).pop(str(number), None)
    if menu is not None:
        old = b.guild.get_channel(menu.get("channel") or 0)
        if old is not None and menu.get("message"):
            with contextlib.suppress(discord.HTTPException):
                await old.get_partial_message(menu["message"]).delete()
        b.storage.set_config(b.guild.id, "rolemenus", data)
    b.storage.update_config(b.guild.id, "wizard", menus=posted)


async def step_media(b: Build) -> None:
    plan = b.plan.get("media") or {}
    made, picked = [], []
    for key in [k for k in MEDIA_CHANNELS if k in (plan.get("create") or [])]:
        made.append(await media_channel(b.guild, b.storage, key, b.report, await b.category(MEDIA)))
    for cid in plan.get("pick") or []:
        channel = b.guild.get_channel(int(cid))
        if channel is not None and channel not in made:
            set_media_only(b.storage, b.guild.id, channel.id)
            set_comment_threads(b.storage, b.guild.id, channel.id)
            picked.append(channel)
    if made or picked:
        b.report.ok("Media-only with comment threads: " + " ".join(c.mention for c in made + picked))


async def step_nsfw(b: Build) -> None:
    plan = b.plan.get("nsfw") or {}
    if plan.get("how") != "create":
        return
    role = b.guild.get_role(plan.get("role") or 0) or await ensure_role(b.guild, "🔞 NSFW", b.report,
                                                                         discord.Colour(0xEF4444))
    b.made["nsfw_role"] = role
    staff = b.made.get("staff")
    hidden = nsfw_only(b.guild, role, staff)
    category = find_channel(b.guild, NSFW, kind=CATEGORY) or await ensure_category(
        b.guild, NSFW, b.report, hidden)
    made = [await ensure_text(b.guild, "🔞・nsfw-chat", b.report, category, topic="18+ chat.", overwrites=hidden,
                              nsfw=True)]
    if plan.get("media", True):
        channel = await ensure_text(b.guild, "🔞・nsfw-media", b.report, category, topic="18+ media only.",
                                    overwrites=hidden, nsfw=True)
        set_media_only(b.storage, b.guild.id, channel.id)
        made.append(channel)
    flash = int(plan.get("flash") or 0)
    if flash:
        channel = await ensure_text(b.guild, "⚡・flash-n-dash", b.report, category, overwrites=hidden, nsfw=True,
                                    topic=f"18+ media that deletes itself after {FLASH_TIMES.get(flash, flash)}. "
                                          "Screenshots are against the rules.")
        set_media_only(b.storage, b.guild.id, channel.id)
        set_auto_delete(b.storage, b.guild.id, channel.id, flash)
        made.append(channel)
        b.report.ok(f"⚡ Flash n Dash {channel.mention}: posts vanish after {FLASH_TIMES.get(flash, f'{flash}s')}")
    b.report.ok(f"18+ channels for {role.mention} only: " + " ".join(c.mention for c in made))


FUN_CHANNELS = {  # key: (name, topic)
    "confessions": ("💭・confessions", "Anonymous confessions: press Confess. Reply in the threads."),
    "counting": ("🔢・counting", "Count up one at a time. Never twice in a row."),
    "wordchain": ("🔤・word-chain", "Each word starts with the last letter of the one before."),
}


async def step_fun(b: Build) -> None:
    chosen = [k for k in FUN_CHANNELS if k in ((b.plan.get("fun") or {}).get("on") or [])]
    if not chosen:
        return
    category = await b.category(FUN)
    made = []
    for key in chosen:
        name, topic = FUN_CHANNELS[key]
        overwrites = read_only(b.guild, b.made.get("staff")) if key == "confessions" else None
        channel = await ensure_text(b.guild, name, b.report, category, topic=topic, overwrites=overwrites)
        b.made[key] = channel
        if key == "confessions":
            logs = b.made.get("logs")
            b.storage.update_config(b.guild.id, "confessions", channel=channel.id, log=logs.id if logs else None)
            cog = b.bot.get_cog("Confessions") if hasattr(b.bot, "get_cog") else None
            if cog is not None:
                await cog.post_panel(b.guild)
        else:
            from . import chaingames
            key_name = chaingames.COUNT_KEY if key == "counting" else chaingames.WORD_KEY
            if b.storage.get_config(b.guild.id, key_name).get("channel") != channel.id:
                await chaingames.begin(b.storage, b.guild.id, key_name, channel)
        made.append(channel.mention)
    b.report.ok("Fun channels: " + " ".join(made) + (" (who confessed what goes to the staff log)"
                                                     if "confessions" in chosen else ""))


async def step_tickets(b: Build) -> None:
    plan = b.plan.get("tickets") or {}
    verify_ticket = (b.plan.get("verify") or {}).get("how") == "ticket"
    nsfw_ticket = b.made.get("nsfw_role") is not None
    support = bool(plan.get("support"))
    if not (support or verify_ticket or nsfw_ticket):
        return
    lock = bool((b.plan.get("verify") or {}).get("lock"))
    channel = (b.picked("tickets") if b.want("tickets") == "pick" else None) or await ensure_text(
        b.guild, "🎫・tickets", b.report, await b.category(START), topic="Talk to staff privately.",
        overwrites=read_only(b.guild, b.made.get("staff"), everyone_sees=lock))
    b.made["tickets"] = channel
    from . import tickets as tk
    kinds = {"support": {"on": support}}
    if verify_ticket and b.made.get("verified") is not None:
        entry = {"on": True, "role": b.made["verified"].id}
        if b.made.get("unverified") is not None:
            entry["remove"] = b.made["unverified"].id
        kinds["verify"] = entry
    if nsfw_ticket:
        entry = {"on": True, "role": b.made["nsfw_role"].id}
        minor = b.made.get("minor") or find_role(b.guild, MINOR_ROLE) or find_role(b.guild, OLD_MINOR_ROLE)
        if minor is not None:
            entry["block"] = [minor.id]
        kinds["nsfw"] = entry
    staff, logs = b.made.get("staff"), b.made.get("logs")
    b.storage.update_config(b.guild.id, tk.CONFIG, channel=channel.id, staff=staff.id if staff else None,
                            log=logs.id if logs else None, kinds=kinds)
    cog = b.bot.get_cog("Tickets") if hasattr(b.bot, "get_cog") else None
    where = ""
    if cog is not None:
        await cog.repost_panel(b.guild)
        config = cog.config(b.guild.id)
        if not tk.uses_threads(config) and hasattr(b.guild, "create_category"):
            with contextlib.suppress(discord.HTTPException):           # made now so staff see where tickets go
                category = await cog.ticket_category(b.guild, config)
                where = f" (each ticket gets its own channel in **{category.name}**)"
    names = {"support": "🎫 support", "verify": "✅ verification", "nsfw": "🔞 NSFW access"}
    b.report.ok(f"Tickets in {channel.mention}: " + ", ".join(names[k] for k, v in kinds.items() if v.get("on"))
                + where)


async def step_voice(b: Build) -> None:
    if b.want("voice") != "create":
        return
    config = b.storage.get_config(b.guild.id, "voicemaster")
    hub = b.guild.get_channel(config.get("hub") or 0)
    if hub is None:
        category = find_channel(b.guild, "Voice Channels", kind=CATEGORY) or await ensure_category(
            b.guild, "🔊 Voice Channels", b.report)
        hub = find_channel(b.guild, "➕ Join to Create", kind=VOICE) or await category.create_voice_channel(
            "➕ Join to Create", reason="SYKE setup wizard")
        b.storage.update_config(b.guild.id, "voicemaster", hub=hub.id, category=category.id)
    b.report.ok(f"VoiceMaster: join {hub.mention} to get your own voice channel")


async def step_counter(b: Build) -> None:
    if not b.plan.get("counter"):
        return
    from .servertools import COUNTER_KEY, TEMPLATES, count_for, counter_name
    items = list(b.storage.get_config(b.guild.id, COUNTER_KEY).get("items") or [])
    if any(i.get("kind") == "members" and b.guild.get_channel(i.get("channel") or 0) for i in items):
        return
    overwrites = {b.guild.default_role: discord.PermissionOverwrite(connect=False, view_channel=True),
                  b.guild.me: discord.PermissionOverwrite(connect=True, view_channel=True, manage_channels=True)}
    channel = await b.guild.create_voice_channel(counter_name(TEMPLATES["members"], count_for(b.guild, "members")),
                                                 overwrites=overwrites, position=0, reason="SYKE setup wizard")
    items.append({"channel": channel.id, "kind": "members", "template": TEMPLATES["members"]})
    b.storage.update_config(b.guild.id, COUNTER_KEY, items=items)
    b.report.ok(f"Member counter {channel.mention} (updates every 10 minutes)")


async def step_lock(b: Build) -> None:
    """Hide everything but START HERE from the Unverified role (new members get it; verifying takes it away).
    Members who are already here keep seeing everything, because they never get Unverified."""
    unverified = b.made.get("unverified")
    if unverified is None:
        return
    start = b.made.get(START) or find_channel(b.guild, START, kind=CATEGORY)
    keep = {getattr(b.made.get(k), "id", None) for k in ("verify", "tickets", "welcome", "roles", "colors")}
    keep.add(getattr(start, "id", None))
    keep.discard(None)
    hidden = 0
    for channel in list(b.guild.channels):
        if channel.id in keep or getattr(channel, "category_id", None) in keep:
            continue
        current = channel.overwrites_for(unverified) if hasattr(channel, "overwrites_for") else None
        if current is not None and current.view_channel is False:
            continue
        with contextlib.suppress(discord.HTTPException):
            await channel.set_permissions(unverified, view_channel=False, reason="SYKE setup: lock until verified")
            hidden += 1
    b.report.ok(f"Locked: people with {unverified.mention} only see 📌 START HERE until they verify "
                f"({hidden} channels hidden from them). People already here aren't affected")


def guide_card(b: Build) -> discord.ui.LayoutView:
    from .style import line as _line, panel as _panel, subtext as _sub, text as _text
    steps = []
    for key, words in (("verify", "press **Verify** to get in"), ("tickets", "talk to staff, get verified or ask "
                                                                             "for 18+ access"),
                       ("roles", "pick your pronouns, age and pings"), ("colors", "pick a name colour"),
                       ("confessions", "say it anonymously"), ("counting", "count with everyone")):
        channel = b.made.get(key)
        if channel is not None:
            steps.append(f"{channel.mention} {words}")
    voice = b.guild.get_channel(b.storage.get_config(b.guild.id, "voicemaster").get("hub") or 0)
    if voice is not None and b.want("voice") == "create":
        steps.append(f"{voice.mention} join it to get your own voice channel")
    body = WELCOME_TEXT.format(server=b.guild.name, steps="\n".join(f"**{n}.** {s}" for n, s in enumerate(steps, 1))
                               or "Read the rules and say hi.")
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(_panel(_text(f"## 👋 Start here\n{body}"), _line(), _text(_sub("Set up with SYKE")),
                         colour=discord.Colour(0x8B5CF6)))
    return view


async def step_guide(b: Build) -> None:
    channel = b.made.get("welcome")
    if channel is None or b.want("welcome") != "create":
        return
    wizard = b.storage.get_config(b.guild.id, "wizard")
    if wizard.get("guide"):
        with contextlib.suppress(discord.HTTPException):
            await channel.get_partial_message(wizard["guide"]).delete()
    with contextlib.suppress(discord.HTTPException):
        sent = await channel.send(view=guide_card(b), allowed_mentions=discord.AllowedMentions.none())
        with contextlib.suppress(discord.HTTPException):
            await sent.pin(reason="SYKE setup wizard")
        b.storage.update_config(b.guild.id, "wizard", guide=sent.id)
        b.report.ok(f"Pinned a 👋 Start here guide in {channel.mention}")


STEPS = (("staff role", step_staff), ("logs", step_logs), ("verification roles", step_verify_roles),
         ("welcome", step_welcome), ("verification", step_verify), ("role menus", step_roles),
         ("colours", step_colors), ("media channels", step_media), ("fun channels", step_fun),
         ("18+ channels", step_nsfw),
         ("tickets", step_tickets), ("VoiceMaster", step_voice), ("member counter", step_counter),
         ("lock", step_lock), ("guide", step_guide))


async def run(bot, guild, author, plan: dict) -> Build:
    """Build everything in the plan. One failed step is reported and the rest still run."""
    b = Build(bot, guild, author, plan)
    for name, step in STEPS:
        try:
            await step(b)
        except discord.Forbidden:
            b.report.warn(f"Skipped {name}: Discord said SYKE isn't allowed (check its role and permissions)")
        except discord.HTTPException as error:
            b.report.warn(f"Skipped {name}: Discord refused ({getattr(error, 'text', '') or error.status})")
        except Exception:  # noqa: BLE001  one broken step shouldn't stop the rest
            log.exception("Setup step %s failed in %s", name, guild.id)
            b.report.warn(f"Skipped {name}: something went wrong")
    return b
