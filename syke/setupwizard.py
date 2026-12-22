"""Setup wizard: one guided command that sets a community server up with buttons and pickers.

    setupwizard     (Manage Server) — aliases: wizard, quicksetup, setupsyke

Steps: staff role → staff logs → welcome channel → verification (none / button / ticket, optional lock) →
roles channel (pronouns, age range, pings) → colours channel → media-only channels → VoiceMaster → 18+ channels
(with Flash n Dash) → tickets → protection → review → Apply.
Each step can make the thing for you, use one you already have, or be skipped. Nothing changes until Apply, only the
person who started it can click, and every choice is written to that system's own settings, so `rolemenu`, `ticket`,
`verify`, `mediaonly`, `autodelete`, `voicemaster`, `logs`, `antinuke` and the rest show and change what it set.
The building itself is in serverbuild.py.
"""

from __future__ import annotations

import contextlib
import logging

import discord
from discord.ext import commands

from .autorole import dangerous_perms
from .moderation import BRAND, OK, WARN, embed, moderator
from . import serverbuild as sb
from .style import DOT, controls, line, panel, subtext, text
from .temproles import role_problem

log = logging.getLogger("syke.setupwizard")

TOGGLES = {  # key: (label, default, explanation)
    "antinuke": ("Anti-nuke", True, "stops a rogue admin or bot mass-deleting channels/roles or mass-banning"),
    "antiraid": ("Anti-raid", True, "kicks waves of accounts that join at once"),
    "antispam": ("Anti-spam", True, "deletes floods, duplicate spam and mass mentions"),
    "antiinvite": ("Block invite links", False, "deletes other servers' Discord invites"),
    "backups": ("Daily backups", True, "a daily snapshot of roles and channels to undo a nuke"),
}


def _can_post(channel, me) -> bool:
    p = channel.permissions_for(me)
    return p.view_channel and p.send_messages and p.embed_links


async def apply_setup(bot, guild, author, choices: dict) -> list[str]:
    """Write each chosen setting into its own system. Returns one line per thing done or skipped."""
    storage, done = bot.storage, []
    me = guild.me
    log_ch = guild.get_channel(choices.get("log_channel") or 0)
    if log_ch is not None:
        if _can_post(log_ch, me):
            storage.update_config(guild.id, "logs", messages=log_ch.id, members=log_ch.id)
            storage.set_modlog_channel(guild.id, log_ch.id)
            done.append(f"✅ Message logs and the mod log go to {log_ch.mention}")
        else:
            done.append(f"⚠️ Skipped logs — SYKE can't post in {log_ch.mention}")
    jl = guild.get_channel(choices.get("joinleave_channel") or 0)
    if jl is not None:
        if _can_post(jl, me):
            storage.update_config(guild.id, "memberlog", join_channel=jl.id, leave_channel=jl.id)
            done.append(f"✅ Join & leave announcements go to {jl.mention}")
        else:
            done.append(f"⚠️ Skipped join & leave — SYKE can't post in {jl.mention}")
    role = guild.get_role(choices.get("autorole") or 0)
    if role is not None:
        owner_ids = getattr(getattr(bot, "settings", None), "owner_ids", frozenset())
        problem = role_problem(guild, author, role, owner_ids) or (
            "it has powerful permissions" if dangerous_perms(role) else None)
        if problem:
            done.append(f"⚠️ Skipped auto-role {role.mention} — {problem}")
        else:
            storage.update_config(guild.id, "autorole", humans=[role.id])
            done.append(f"✅ New members get {role.mention}")
    toggles = choices.get("toggles") or {}
    security = {k: True for k in ("antinuke", "antiraid") if toggles.get(k)}
    if security:
        storage.update_config(guild.id, "security", **security)
    automod = {k: True for k in ("antispam", "antiinvite") if toggles.get(k)}
    if automod:
        storage.update_config(guild.id, "automod", **automod)
    for key in ("antinuke", "antiraid", "antispam", "antiinvite"):
        if toggles.get(key):
            done.append(f"✅ {TOGGLES[key][0]} on")
    if toggles.get("antinuke") and not me.guild_permissions.view_audit_log:
        done.append("⚠️ Anti-nuke needs SYKE to have **View Audit Log** to see who's nuking")
    if toggles.get("backups"):
        storage.update_config(guild.id, "serverbackup", auto=True)
        backup = bot.get_cog("Server Backup") if hasattr(bot, "get_cog") else None
        if backup is not None:
            with contextlib.suppress(Exception):
                bid, _ = await backup.take(guild, "manual", author.id, "taken by the setup wizard")
                done.append(f"✅ Daily backups on — first backup is **#{bid}**")
        if not any(line.startswith("✅ Daily backups") for line in done):
            done.append("✅ Daily backups on")
    return done or ["Nothing was chosen, so nothing changed."]


STEP_INFO = {  # step: (icon, title, explanation)
    "staff": ("🛡️", "Staff role", "Who's on your team? Staff see the logs and tickets, and can approve "
                                  "verification and NSFW requests."),
    "logs": ("📜", "Staff logs", "A **private staff channel**. SYKE posts deleted and edited messages, joins and "
                                "leaves, role changes and moderation there."),
    "welcome": ("👋", "Welcome channel", "Where new members land. SYKE pins a **Start here** guide pointing to the "
                                        "other channels, and greets people there."),
    "verify": ("✅", "Verification", "How new people get in.\n**Button:** they press Verify. "
                                    "**Ticket:** they open a ticket and staff press Approve."),
    "roles": ("🎭", "Roles channel", "Self-roles, ready to use. Change the buttons later with `rolemenu`."),
    "colors": ("🎨", "Colours channel", "24 name colours: a colour list picture and a dropdown with a swatch beside each one, plus "
                                      "Random and Remove. Add your own later with `color add`."),
    "media": ("📸", "Media channels", "Picture and video only: text gets removed, and every post gets a thread for "
                                     "comments. Pick the ones to make, and any you already have."),
    "fun": ("🎉", "Fun channels", "Channels that keep the chat busy, in a 🎉 FUN category. **Confessions:** anonymous "
                                 "posts with reply threads (staff can see who). **Counting** and **Word chain**: "
                                 "the classic chat games."),
    "voice": ("🔊", "VoiceMaster", "A **➕ Join to Create** channel: everyone who joins gets their own voice channel "
                                  "they can lock, rename and limit."),
    "nsfw": ("🔞", "18+ channels", "Age-restricted channels only the NSFW role sees. Members ask for it with a "
                                  "ticket, staff check they're 18+, then press Approve. Anyone with the **-18** "
                                  "role can't ask."),
    "tickets": ("🎫", "Tickets", "Each ticket gets its own private channel with staff. Verification and NSFW tickets "
                                   "go here too."),
    "protect": ("🛡️", "Protection", "Switch each one on or off. The recommended ones start on."),
}
FUN = {"confessions": ("💭", "Confessions"), "counting": ("🔢", "Counting"), "wordchain": ("🔤", "Word chain")}
TOGGLE_ICONS = {"antinuke": "💣", "antiraid": "🚨", "antispam": "🧹", "antiinvite": "🔗", "backups": "💾",
                "counter": "👥"}
CHANNEL_STEPS = {  # step: (name SYKE makes, category it goes in)
    "logs": ("📜・logs", sb.STAFF), "welcome": ("👋・welcome", sb.START), "roles": ("🎭・roles", sb.START),
    "colors": ("🎨・colors", sb.START), "tickets": ("🎫・tickets", sb.START),
}
MENUS = {"pronouns": "🏷️ Pronouns", "age": "🎂 Age range", "pings": "🔔 Pings"}
FLASH_CHOICES = [(0, "Off")] + [(k, v) for k, v in sb.FLASH_TIMES.items()]
NEEDED = (("manage_roles", "Manage Roles"), ("manage_channels", "Manage Channels"),
          ("manage_messages", "Manage Messages"), ("manage_threads", "Manage Threads"),
          ("create_private_threads", "Create Private Threads"), ("embed_links", "Embed Links"),
          ("view_audit_log", "View Audit Log"))
STAFF_NAMES = ("staff", "mod", "mods", "moderator", "moderators", "modteam", "admin", "admins")


def progress(step: int, total: int) -> str:
    return "".join("▰" if n < step else "▱" for n in range(total)) + f"  Step {step} of {total}"


def missing_perms(guild) -> list[str]:
    perms = getattr(getattr(guild, "me", None), "guild_permissions", None)
    if perms is None or getattr(perms, "administrator", False):
        return []
    return [name for attr, name in NEEDED if not getattr(perms, attr, False)]


def default_plan(guild) -> dict:
    staff = next((r for r in getattr(guild, "roles", []) if sb._norm(r.name) in STAFF_NAMES), None)
    return {
        "staff": {"how": "pick", "id": staff.id} if staff else {"how": "create"},
        "logs": {"how": "create"}, "welcome": {"how": "create"},
        "verify": {"how": "button", "role": None, "lock": False, "unverified": True}, "autorole": None,
        "roles": {"how": "create", "menus": list(MENUS)}, "colors": {"how": "create"},
        "media": {"create": ["selfies", "media", "memes"], "pick": []},
        "fun": {"on": list(FUN)},
        "voice": {"how": "create"},
        "nsfw": {"how": "skip", "role": None, "flash": 60, "media": True},
        "tickets": {"how": "create", "support": True},
        "toggles": {k: v[1] for k, v in TOGGLES.items()}, "counter": True,
    }


class SetupWizard(discord.ui.LayoutView):
    STEPS = ("intro", "staff", "logs", "welcome", "verify", "roles", "colors", "media", "fun", "voice", "nsfw",
             "tickets", "protect", "review")

    def __init__(self, cog, ctx) -> None:
        super().__init__(timeout=900)
        self.cog, self.ctx = cog, ctx
        self.step = 0
        self.plan = default_plan(ctx.guild)
        self.choices = self.plan                   # the old name, kept for anything that reads it
        self.message = None
        self.applied = False
        self.render()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.ctx.author.id:
            await interaction.response.send_message("Only the person who started the wizard can use it.",
                                                    ephemeral=True)
            return False
        return True

    @property
    def total(self) -> int:
        return len(self.STEPS) - 2

    # --- what each choice says ---

    def choice(self, step: str) -> str:
        """One line: what will happen for this step."""
        g, plan = self.ctx.guild, self.plan.get(step) or {}
        how = plan.get("how")
        if step == "staff":
            return {"create": "✨ SYKE makes a **🛡️ Staff** role", "pick": f"📌 <@&{plan.get('id')}>"}.get(
                how, "⏭️ No staff role (only Manage Server people count as staff)")
        if step == "roles" and how != "skip":
            menus = [MENUS[k] for k in MENUS if k in (plan.get("menus") or [])]
            return self._where(step, plan) + (" · " + ", ".join(menus) if menus else " · *no menus picked*")
        if step in CHANNEL_STEPS:
            if step == "tickets" and not self.tickets_needed():
                return "⏭️ Not needed: no ticket types are on"
            return self._where(step, plan)
        if step == "verify":
            how = plan.get("how")
            if how in (None, "skip"):
                role = self.plan.get("autorole")
                return "⏭️ No verification" + (f" · new members get <@&{role}>" if role else "")
            role = f"<@&{plan['role']}>" if plan.get("role") else "a new **✅ Verified** role"
            way = "a **Verify button**" if how == "button" else "a **verification ticket** staff approve"
            lock = " · 🔒 server hidden until verified" if plan.get("lock") else ""
            tag = " · new members get **Unverified**" if plan.get("unverified") or plan.get("lock") else ""
            return f"✅ {way} gives {role}{tag}{lock}"
        if step == "media":
            made = [sb.MEDIA_CHANNELS[k][0] for k in plan.get("create") or []]
            picked = [f"<#{c}>" for c in plan.get("pick") or []]
            return ("✨ " + " ".join(f"**#{n}**" for n in made) if made else "") + \
                   (" · 📌 " + " ".join(picked) if picked else "") or "⏭️ Skip"
        if step == "voice":
            return "✨ SYKE makes **➕ Join to Create**" if how == "create" else "⏭️ Skip"
        if step == "fun":
            on = [f"{FUN[k][0]} {FUN[k][1]}" for k in FUN if k in (plan.get("on") or [])]
            return ("✨ " + ", ".join(on)) if on else "⏭️ Skip"
        if step == "nsfw":
            if how != "create":
                return "⏭️ No 18+ channels"
            role = f"<@&{plan['role']}>" if plan.get("role") else "a new **🔞 NSFW** role"
            flash = sb.FLASH_TIMES.get(int(plan.get("flash") or 0))
            extra = ["#🔞・nsfw-chat"] + (["#🔞・nsfw-media"] if plan.get("media", True) else []) + (
                [f"#⚡・flash-n-dash ({flash})"] if flash else [])
            return f"🔞 {', '.join(f'**{e}**' for e in extra)} for {role}"
        return ""

    def _where(self, step: str, plan: dict) -> str:
        name, category = CHANNEL_STEPS[step]
        how = plan.get("how")
        if how == "pick" and plan.get("id"):
            return f"📌 <#{plan['id']}>"
        if how == "create":
            there = sb.find_channel(self.ctx.guild, name, kind=sb.TEXT)
            return f"📌 <#{there.id}> (already there)" if there else f"✨ SYKE makes **#{name}** in {category}"
        return "⏭️ Skip"

    def tickets_needed(self) -> bool:
        return bool(self.plan["tickets"].get("support") or self.plan["verify"].get("how") == "ticket"
                    or self.plan["nsfw"].get("how") == "create")

    def page(self) -> discord.Embed:
        """The step as a plain embed (title + text); the card is built from the same words."""
        s, g = self.STEPS[self.step], self.ctx.guild
        if s == "intro":
            missing = missing_perms(g)
            perms = ("\n⚠️ SYKE is missing **" + "**, **".join(missing) + "**: give its role those (or Administrator) "
                     "so it can build everything." if missing else "\n🟢 SYKE has every permission it needs.")
            return embed("🧙 SYKE setup", "Set up a community server in a few taps. Each step can **✨ make it for "
                         "you**, **📌 use what you already have**, or be **⏭️ skipped**.\n\n"
                         "🛡️ Staff · 📜 Logs · 👋 Welcome · ✅ Verification · 🎭 Roles · 🎨 Colours · 📸 Media · "
                         "🎉 Fun · 🔊 VoiceMaster · 🔞 18+ · 🎫 Tickets · 🛡️ Protection\n\n"
                         "**Nothing changes until you press Apply.**" + perms, BRAND)
        if s == "review":
            lines = [f"{STEP_INFO[k][0]} **{STEP_INFO[k][1]}** {DOT} {self.choice(k)}"
                     for k in self.STEPS[1:-2]]
            on = [TOGGLES[k][0] for k, v in self.plan["toggles"].items() if v] + (
                ["Member counter"] if self.plan.get("counter") else [])
            lines.append(f"🛡️ **Protection** {DOT} {', '.join(on) if on else '*none*'}")
            return embed("📋 Review", "\n".join(lines) + f"\n\nPress **Apply** to build it in **{g.name}**.", BRAND)
        icon, title, why = STEP_INFO[s]
        return embed(f"Step {self.step}/{self.total} · {title}", why, BRAND)

    # --- the card ---

    def render(self) -> None:
        self.clear_items()
        s = self.STEPS[self.step]
        page = self.page()
        if s == "intro":
            head = f"-# SYKE setup wizard\n## {page.title}\n{page.description}"
        elif s == "review":
            head = f"-# {progress(self.total, self.total)} · ready\n## {page.title}\n{page.description}"
        else:
            icon, title, why = STEP_INFO[s]
            head = f"-# {progress(self.step, self.total)}\n## {icon} {title}\n{why}"
        items = [text(head)]
        if s not in ("intro", "review"):
            items.append(line())
            items += getattr(self, f"_controls_{s}", self._controls_channel)(s)
        items += [line(), controls(*self._nav(s))]
        self.add_item(panel(*items, colour=BRAND))

    def _status(self, s: str):
        return text(f"**Plan** {DOT} {self.choice(s)}")

    def _how_buttons(self, s: str, create_label: str = "Create it for me") -> list:
        how = self.plan[s].get("how")
        return [self._button(create_label, discord.ButtonStyle.success if how == "create"
                             else discord.ButtonStyle.secondary, self._set_how(s, "create"), "✨"),
                self._button("Skip", discord.ButtonStyle.primary if how in (None, "skip")
                             else discord.ButtonStyle.secondary, self._set_how(s, "skip"), "⏭️")]

    def _set_how(self, s: str, how: str):
        async def handler(interaction):
            self.plan[s]["how"] = how
            if how != "pick":
                self.plan[s].pop("id", None)
            await self.refresh(interaction)
        return handler

    def _channel_picker(self, s: str, placeholder: str = "📌 …or use a channel you already have"):
        chosen = self.plan[s].get("id") if self.plan[s].get("how") == "pick" else None
        select = discord.ui.ChannelSelect(channel_types=[discord.ChannelType.text], min_values=0, max_values=1,
                                          placeholder=placeholder,
                                          default_values=[discord.Object(chosen)] if chosen else [])

        async def picked(interaction, select=select):
            if select.values:
                self.plan[s].update(how="pick", id=select.values[0].id)
            await self.refresh(interaction)
        select.callback = picked
        return select

    def _role_picker(self, placeholder: str, setter, current: int | None = None):
        select = discord.ui.RoleSelect(min_values=0, max_values=1, placeholder=placeholder,
                                       default_values=[discord.Object(current)] if current else [])

        async def picked(interaction, select=select):
            setter(select.values[0].id if select.values else None)
            await self.refresh(interaction)
        select.callback = picked
        return select

    def _toggle(self, label: str, emoji: str, on: bool, handler) -> discord.ui.Button:
        b = self._button(label, discord.ButtonStyle.success if on else discord.ButtonStyle.secondary, handler,
                         emoji if on else "⚪")
        b.toggle_label = label
        return b

    # one method per step that needs more than create / skip / pick

    def _controls_channel(self, s: str) -> list:
        return [self._status(s), controls(*self._how_buttons(s)), controls(self._channel_picker(s))]

    def _controls_staff(self, s: str) -> list:
        def setter(rid):
            if rid:
                self.plan["staff"].update(how="pick", id=rid)
        return [self._status(s), controls(*self._how_buttons(s, "Make a Staff role")),
                controls(self._role_picker("📌 …or use your staff role", setter,
                                           self.plan["staff"].get("id") if self.plan["staff"].get("how") == "pick"
                                           else None))]

    def _controls_verify(self, s: str) -> list:
        plan = self.plan["verify"]
        how = plan.get("how") or "skip"
        modes = []
        for key, label, emoji in (("skip", "None", "⏭️"), ("button", "Button", "✅"), ("ticket", "Ticket", "🎫")):
            async def pick_mode(interaction, key=key):
                self.plan["verify"]["how"] = key
                await self.refresh(interaction)
            modes.append(self._button(label, discord.ButtonStyle.success if how == key
                                      else discord.ButtonStyle.secondary, pick_mode, emoji))
        items = [self._status(s), controls(*modes)]
        if how == "skip":
            items.append(controls(self._role_picker("🎭 A role every new member gets (optional)",
                                                    lambda rid: self.plan.__setitem__("autorole", rid),
                                                    self.plan.get("autorole"))))
            return items

        async def lock(interaction):
            self.plan["verify"]["lock"] = not self.plan["verify"].get("lock")
            await self.refresh(interaction)

        async def unverified(interaction):
            self.plan["verify"]["unverified"] = not self.plan["verify"].get("unverified")
            await self.refresh(interaction)
        tagged = bool(plan.get("unverified") or plan.get("lock"))
        items.append(controls(self._role_picker("📌 …or use your own Verified role",
                                                lambda rid: self.plan["verify"].__setitem__("role", rid),
                                                plan.get("role"))))
        items.append(discord.ui.Section(
            text("🏷️ **New members get an Unverified role**\n-# Verifying takes it away. On with the lock below."),
            accessory=self._toggle("On" if tagged else "Off", "🏷️", tagged, unverified)))
        items.append(discord.ui.Section(
            text("🔒 **Hide the server until verified**\n-# New members only see 📌 START HERE. People already "
                 "here aren't affected."),
            accessory=self._toggle("On" if plan.get("lock") else "Off", "🔒", bool(plan.get("lock")), lock)))
        return items

    def _controls_roles(self, s: str) -> list:
        menus = self.plan["roles"].setdefault("menus", list(MENUS))
        toggles = []
        for key, label in MENUS.items():
            async def flip(interaction, key=key):
                chosen = self.plan["roles"]["menus"]
                if key in chosen:
                    chosen.remove(key)
                else:
                    chosen.append(key)
                await self.refresh(interaction)
            toggles.append(self._toggle(label.split(" ", 1)[1], label.split(" ", 1)[0], key in menus, flip))
        return [self._status(s), text(subtext("Menus to post")), controls(*toggles),
                controls(*self._how_buttons(s)), controls(self._channel_picker(s))]

    def _controls_media(self, s: str) -> list:
        chosen = self.plan["media"]["create"]
        make = discord.ui.Select(placeholder="✨ Channels SYKE makes", min_values=0, max_values=len(sb.MEDIA_CHANNELS),
                                 options=[discord.SelectOption(label=sb.MEDIA_CHANNELS[k][0], value=k,
                                                               description=sb.MEDIA_CHANNELS[k][1][:100],
                                                               default=k in chosen)
                                          for k in sb.MEDIA_CHANNELS])

        async def made(interaction, select=make):
            self.plan["media"]["create"] = list(select.values)
            await self.refresh(interaction)
        make.callback = made
        existing = discord.ui.ChannelSelect(channel_types=[discord.ChannelType.text], min_values=0, max_values=10,
                                            placeholder="📌 …and make channels you have media-only",
                                            default_values=[discord.Object(c) for c in self.plan["media"]["pick"]])

        async def picked(interaction, select=existing):
            self.plan["media"]["pick"] = [c.id for c in select.values]
            await self.refresh(interaction)
        existing.callback = picked
        return [self._status(s), controls(make), controls(existing)]

    def _controls_fun(self, s: str) -> list:
        chosen = self.plan["fun"].setdefault("on", [])
        toggles = []
        for key, (icon, label) in FUN.items():
            async def flip(interaction, key=key):
                picked = self.plan["fun"]["on"]
                if key in picked:
                    picked.remove(key)
                else:
                    picked.append(key)
                await self.refresh(interaction)
            toggles.append(self._toggle(label, icon, key in chosen, flip))
        return [self._status(s), controls(*toggles)]

    def _controls_voice(self, s: str) -> list:
        return [self._status(s), controls(*self._how_buttons(s, "Set it up"))]

    def _controls_nsfw(self, s: str) -> list:
        plan = self.plan["nsfw"]
        on = plan.get("how") == "create"

        async def flip(interaction):
            self.plan["nsfw"]["how"] = "skip" if self.plan["nsfw"].get("how") == "create" else "create"
            await self.refresh(interaction)
        items = [self._status(s), discord.ui.Section(text("🔞 **Add 18+ channels**\n-# 🔞・nsfw-chat, 🔞・nsfw-media "
                                                          "and ⚡ Flash n Dash, hidden from everyone else"),
                                                     accessory=self._toggle("On" if on else "Off", "🔞", on, flip))]
        if not on:
            return items
        flash = discord.ui.Select(placeholder="⚡ Flash n Dash: posts delete after…", min_values=1, max_values=1,
                                  options=[discord.SelectOption(label=f"⚡ Flash n Dash: {label}", value=str(secs),
                                                                default=int(plan.get("flash") or 0) == secs)
                                           for secs, label in FLASH_CHOICES])

        async def timer(interaction, select=flash):
            self.plan["nsfw"]["flash"] = int(select.values[0])
            await self.refresh(interaction)
        flash.callback = timer

        async def media(interaction):
            self.plan["nsfw"]["media"] = not self.plan["nsfw"].get("media", True)
            await self.refresh(interaction)
        items += [controls(flash),
                  discord.ui.Section(text("🖼️ **NSFW media channel**\n-# Pictures and videos only"),
                                     accessory=self._toggle("On" if plan.get("media", True) else "Off", "🖼️",
                                                            plan.get("media", True), media)),
                  controls(self._role_picker("📌 …or use your own NSFW role",
                                             lambda rid: self.plan["nsfw"].__setitem__("role", rid),
                                             plan.get("role")))]
        return items

    def _controls_tickets(self, s: str) -> list:
        support = bool(self.plan["tickets"].get("support"))

        async def flip(interaction):
            self.plan["tickets"]["support"] = not self.plan["tickets"].get("support")
            await self.refresh(interaction)
        kinds = ["🎫 Support"] * support + ["✅ Verification"] * (self.plan["verify"].get("how") == "ticket") + \
            ["🔞 NSFW access"] * (self.plan["nsfw"].get("how") == "create")
        create = self._button("Create it for me", discord.ButtonStyle.success if self.plan["tickets"].get("how") ==
                              "create" else discord.ButtonStyle.secondary, self._set_how(s, "create"), "✨")
        return [self._status(s),
                discord.ui.Section(text("🎫 **Support tickets**\n-# Questions, reports, anything for staff"),
                                   accessory=self._toggle("On" if support else "Off", "🎫", support, flip)),
                text(subtext("Panel buttons: " + (", ".join(kinds) if kinds else "none"))),
                controls(create), controls(self._channel_picker(s))]

    def _controls_protect(self, s: str) -> list:
        items = []
        rows = [(k, label, why, self.plan["toggles"][k]) for k, (label, _, why) in TOGGLES.items()]
        rows.append(("counter", "Member counter", "a 👥 Members: N channel at the top", bool(self.plan.get("counter"))))
        for key, label, why, on in rows:
            async def toggle(interaction, key=key):
                if key == "counter":
                    self.plan["counter"] = not self.plan.get("counter")
                else:
                    self.plan["toggles"][key] = not self.plan["toggles"][key]
                await self.refresh(interaction)
            switch = self._toggle("On" if on else "Off", "🟢", on, toggle)
            switch.toggle_key = key
            items.append(discord.ui.Section(text(f"{TOGGLE_ICONS[key]} **{label}**\n-# {why}"), accessory=switch))
        return items

    def _nav(self, s: str) -> list:
        buttons = []
        if 0 < self.step:
            buttons.append(self._button("Back", discord.ButtonStyle.secondary, self.back, "◀️"))
        if s == "review":
            buttons.append(self._button("Apply", discord.ButtonStyle.success, self.apply, "✅"))
        elif s == "intro":
            buttons.append(self._button("Start", discord.ButtonStyle.primary, self.next, "🚀"))
            buttons.append(self._button("Use the defaults", discord.ButtonStyle.secondary, self.to_review, "⚡"))
        else:
            buttons.append(self._button("Next", discord.ButtonStyle.primary, self.next, "▶️"))
        buttons.append(self._button("Cancel", discord.ButtonStyle.danger, self.cancel, None))
        return buttons

    def _button(self, label, style, handler, emoji) -> discord.ui.Button:
        b = discord.ui.Button(label=label, style=style, emoji=emoji)
        b.callback = handler
        return b

    def _final(self, title: str, body: str, colour) -> None:
        self.clear_items()
        self.add_item(panel(text(f"## {title}\n{body}"[:3900]), colour=colour))

    async def refresh(self, interaction) -> None:
        self.render()
        await interaction.response.edit_message(view=self)

    async def next(self, interaction) -> None:
        self.step = min(self.step + 1, len(self.STEPS) - 1)
        await self.refresh(interaction)

    async def back(self, interaction) -> None:
        self.step = max(self.step - 1, 0)
        await self.refresh(interaction)

    async def to_review(self, interaction) -> None:
        self.step = len(self.STEPS) - 1
        await self.refresh(interaction)

    async def cancel(self, interaction) -> None:
        self.stop()
        self._final("Setup cancelled", "Nothing was changed.", WARN)
        await interaction.response.edit_message(view=self)

    async def apply(self, interaction) -> None:
        if self.applied:
            return
        self.applied = True
        self.stop()
        self._final("⏳ Building your server…", "Making channels and roles and switching things on. "
                                               "This can take a minute.", BRAND)
        await interaction.response.edit_message(view=self)
        lines, made = await build_server(self.cog.bot, self.ctx.guild, self.ctx.author, self.plan)
        p = self.cog._p(self.ctx)
        summary = f"Made **{made['channels']}** channels and **{made['roles']}** roles.\n\n" if any(made.values()) else ""
        tips = subtext(f"Change anything later: `{p}rolemenu` {DOT} `{p}ticket` {DOT} `{p}verify` {DOT} "
                       f"`{p}mediaonly` {DOT} `{p}autodelete` {DOT} `{p}voicemaster` {DOT} `{p}setupwizard` again")
        self._final("✅ Your server is set up", summary + "\n".join(lines) + "\n\n" + tips, OK)
        with contextlib.suppress(discord.HTTPException):
            await interaction.edit_original_response(view=self)

    async def on_timeout(self) -> None:
        if self.message is not None and not self.applied:
            self._final("Setup timed out", "Nothing was changed. Run it again any time.", WARN)
            with contextlib.suppress(discord.HTTPException):
                await self.message.edit(view=self)


async def build_server(bot, guild, author, plan: dict) -> tuple[list[str], dict]:
    """Build the channels and roles, then switch on logs, greetings, auto-role and protection."""
    built = await sb.run(bot, guild, author, plan)
    logs, welcome = built.made.get("logs"), built.made.get("welcome")
    verifying = (plan.get("verify") or {}).get("how") in ("button", "ticket")
    choices = {"log_channel": logs.id if logs else None, "toggles": plan.get("toggles") or {},
               "autorole": None if verifying else plan.get("autorole")}
    choices["joinleave_channel"] = ((logs or welcome) if verifying else (welcome or logs) or None)
    choices["joinleave_channel"] = getattr(choices["joinleave_channel"], "id", None)
    if verifying and welcome is not None:
        bot.storage.update_config(guild.id, "welcome", channel=welcome.id,
                                  roles_channel=getattr(built.made.get("roles"), "id", None),
                                  colors_channel=getattr(built.made.get("colors"), "id", None))
        built.report.ok(f"Welcome cards in {welcome.mention} when someone gets verified")
    rest = await apply_setup(bot, guild, author, choices)
    lines = built.report.lines + [x for x in rest if not x.startswith("Nothing was chosen")]
    return lines or ["Nothing was chosen, so nothing changed."], built.report.made


class SetupWizardCog(commands.Cog, name="Setup Wizard"):
    def __init__(self, bot) -> None:
        self.bot = bot

    def _p(self, ctx) -> str:
        return self.bot.prefix_for(ctx.guild.id) if hasattr(self.bot, "prefix_for") else "!"

    @commands.command(name="setupwizard", aliases=["wizard", "quicksetup", "setupsyke"],
                      help="Set up a community server with buttons: staff, logs, welcome, verification, "
                           "role and colour menus, media channels, VoiceMaster, 18+ channels, tickets, protection")
    @commands.guild_only()
    @moderator("manage_guild")
    async def setupwizard(self, ctx: commands.Context) -> None:
        view = SetupWizard(self, ctx)
        view.message = await ctx.reply(view=view)

