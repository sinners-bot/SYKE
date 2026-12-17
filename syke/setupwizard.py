"""Setup wizard: one guided command that turns SYKE's main systems on with buttons and pickers.

    setupwizard     (Manage Server) — aliases: wizard, quicksetup

Steps: staff log channel (message logs + mod log) → join/leave channel → auto-role → protection toggles
(anti-nuke, anti-raid, block invite links, anti-spam, daily backups) → review → Apply.
Nothing changes until Apply, only the person who started it can click, and every choice is written to that system's
own settings — so `logs`, `antinuke`, `automod` and the rest show (and can change) exactly what the wizard set.
"""

from __future__ import annotations

import contextlib
import logging

import discord
from discord.ext import commands

from .autorole import dangerous_perms
from .moderation import BRAND, OK, WARN, embed, moderator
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
    "logs": ("📜", "Staff logs", "Pick a **private staff channel**. SYKE posts deleted and edited messages, role "
                                "changes and moderation actions there."),
    "joinleave": ("👋", "Join & leave", "Pick a channel to announce when people join and leave — account age, who "
                                       "invited them, how long they stayed."),
    "autorole": ("🎭", "Auto-role", "Pick a role every new member gets: a plain member role, not one with mod "
                                   "powers. Skip it if you use verification instead."),
    "protect": ("🛡️", "Protection", "Switch each one on or off. The recommended ones start on."),
}
TOGGLE_ICONS = {"antinuke": "💣", "antiraid": "🚨", "antispam": "🧹", "antiinvite": "🔗", "backups": "💾"}


def progress(step: int, total: int) -> str:
    return "".join("▰" if n < step else "▱" for n in range(total)) + f"  Step {step} of {total}"


class SetupWizard(discord.ui.LayoutView):
    STEPS = ("intro", "logs", "joinleave", "autorole", "protect", "review")

    def __init__(self, cog, ctx) -> None:
        super().__init__(timeout=600)
        self.cog, self.ctx = cog, ctx
        self.step = 0
        self.choices: dict = {"toggles": {k: v[1] for k, v in TOGGLES.items()}}
        self.message = None
        self.applied = False
        self.render()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.ctx.author.id:
            await interaction.response.send_message("Only the person who started the wizard can use it.",
                                                    ephemeral=True)
            return False
        return True

    # --- pages ---

    def page(self) -> discord.Embed:
        """The step as a plain embed (title + text) — the layout card is built from the same words."""
        s, c, g = self.STEPS[self.step], self.choices, self.ctx.guild
        total = len(self.STEPS) - 2
        if s == "intro":
            return embed("🧙 SYKE setup", "A few quick steps to set SYKE up for this server:\n"
                         "📜 A private staff channel for logs\n👋 Where to announce joins and leaves\n"
                         "🎭 A role for new members\n🛡️ Protection\n\n**Nothing changes until you press Apply.** "
                         "Skip anything you don't want.", BRAND)
        if s in STEP_INFO:
            icon, title, why = STEP_INFO[s]
            body = why
            if s in ("logs", "joinleave"):
                body += "\n\n" + self._picked("log_channel" if s == "logs" else "joinleave_channel")
            elif s == "autorole":
                body += "\n\n" + (f"**Picked:** <@&{c['autorole']}>" if c.get("autorole") else "*Nothing picked.*")
            elif s == "protect":
                body += "\n\n" + "\n".join(f"{'🟢' if c['toggles'][k] else '⚪'} **{label}** — {why}"
                                             for k, (label, _, why) in TOGGLES.items())
            return embed(f"Step {self.step}/{total} · {title}", body, BRAND)
        lines = []
        for key, label, icon in (("log_channel", "Staff logs", "📜"), ("joinleave_channel", "Join & leave", "👋")):
            lines.append(f"{icon} **{label}** {('<#' + str(c[key]) + '>') if c.get(key) else '*skip*'}")
        lines.append(f"🎭 **Auto-role** {('<@&' + str(c['autorole']) + '>') if c.get('autorole') else '*skip*'}")
        on = [TOGGLES[k][0] for k, v in c["toggles"].items() if v]
        lines.append(f"🛡️ **Protection** {', '.join(on) if on else '*none*'}")
        return embed("📋 Review", "\n".join(lines) + f"\n\nPress **Apply** to switch these on in **{g.name}**.", BRAND)

    def _picked(self, key: str) -> str:
        cid = self.choices.get(key)
        return f"**Picked:** <#{cid}>" if cid else "*Nothing picked yet.*"

    # --- the card ---

    def render(self) -> None:
        self.clear_items()
        s = self.STEPS[self.step]
        page = self.page()
        total = len(self.STEPS) - 2
        if s == "intro":
            head = f"-# SYKE setup wizard\n## {page.title}\n{page.description}"
        elif s == "review":
            head = f"-# {progress(total, total)} · ready\n## {page.title}\n{page.description}"
        else:
            icon, title, why = STEP_INFO[s]
            head = f"-# {progress(self.step, total)}\n## {icon} {title}\n{why}"
        items = [text(head)]
        if s in ("logs", "joinleave", "autorole"):
            key = {"logs": "log_channel", "joinleave": "joinleave_channel", "autorole": "autorole"}[s]
            picked = self.choices.get(key)
            mention = (f"<@&{picked}>" if s == "autorole" else f"<#{picked}>") if picked else None
            items += [line(), text(f"**Picked** {DOT} {mention}" if mention else "*Nothing picked yet — "
                                                                                  "skip if you don't want this.*")]
            items.append(controls(self._picker(s, key)))
        elif s == "protect":
            items.append(line())
            for key, (label, _, why) in TOGGLES.items():
                on = self.choices["toggles"][key]
                switch = discord.ui.Button(label="On" if on else "Off", emoji="🟢" if on else "⚪",
                                           style=discord.ButtonStyle.success if on else discord.ButtonStyle.secondary)

                async def toggle(interaction, key=key):
                    self.choices["toggles"][key] = not self.choices["toggles"][key]
                    await self.refresh(interaction)
                switch.callback = toggle
                switch.toggle_key, switch.toggle_label = key, label
                items.append(discord.ui.Section(text(f"{TOGGLE_ICONS[key]} **{label}**\n-# {why}"), accessory=switch))
        items += [line(), controls(*self._nav(s))]
        self.add_item(panel(*items, colour=BRAND))

    def _picker(self, step: str, key: str):
        if step == "autorole":
            select = discord.ui.RoleSelect(min_values=0, max_values=1, placeholder="🎭 Pick a role…")
        else:
            select = discord.ui.ChannelSelect(channel_types=[discord.ChannelType.text], min_values=0, max_values=1,
                                              placeholder="# Pick a channel…")

        async def picked(interaction, select=select, key=key):
            self.choices[key] = select.values[0].id if select.values else None
            await self.refresh(interaction)
        select.callback = picked
        return select

    def _nav(self, s: str) -> list:
        buttons = []
        if 0 < self.step:
            buttons.append(self._button("Back", discord.ButtonStyle.secondary, self.back, "◀️"))
        if s == "review":
            buttons.append(self._button("Apply", discord.ButtonStyle.success, self.apply, "✅"))
        elif s == "intro":
            buttons.append(self._button("Start", discord.ButtonStyle.primary, self.next, "🚀"))
        else:
            picked = s == "protect" or self.choices.get(
                {"logs": "log_channel", "joinleave": "joinleave_channel", "autorole": "autorole"}[s])
            buttons.append(self._button("Next" if picked else "Skip", discord.ButtonStyle.primary, self.next, "▶️"))
        buttons.append(self._button("Cancel", discord.ButtonStyle.danger, self.cancel, None))
        return buttons

    def _button(self, label, style, handler, emoji) -> discord.ui.Button:
        b = discord.ui.Button(label=label, style=style, emoji=emoji)
        b.callback = handler
        return b

    def _final(self, title: str, body: str, colour) -> None:
        self.clear_items()
        self.add_item(panel(text(f"## {title}\n{body}"), colour=colour))

    async def refresh(self, interaction) -> None:
        self.render()
        await interaction.response.edit_message(view=self)

    async def next(self, interaction) -> None:
        self.step = min(self.step + 1, len(self.STEPS) - 1)
        await self.refresh(interaction)

    async def back(self, interaction) -> None:
        self.step = max(self.step - 1, 0)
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
        self._final("⏳ Applying…", "Setting things up.", BRAND)
        await interaction.response.edit_message(view=self)
        lines = await apply_setup(self.cog.bot, self.ctx.guild, self.ctx.author, self.choices)
        p = self.cog._p(self.ctx)
        tips = subtext(f"Next: `{p}permcheck` security report {DOT} `{p}welcome` welcome cards {DOT} "
                       f"`{p}learn facts #ch` a facts channel {DOT} `{p}help` everything")
        self._final("✅ SYKE is set up", "\n".join(lines) + "\n" + tips, OK)
        with contextlib.suppress(discord.HTTPException):
            await interaction.edit_original_response(view=self)

    async def on_timeout(self) -> None:
        if self.message is not None and not self.applied:
            self._final("Setup timed out", "Nothing was changed — run it again any time.", WARN)
            with contextlib.suppress(discord.HTTPException):
                await self.message.edit(view=self)


class SetupWizardCog(commands.Cog, name="Setup Wizard"):
    def __init__(self, bot) -> None:
        self.bot = bot

    def _p(self, ctx) -> str:
        return self.bot.prefix_for(ctx.guild.id) if hasattr(self.bot, "prefix_for") else "!"

    @commands.command(name="setupwizard", aliases=["wizard", "quicksetup", "setupsyke"],
                      help="A guided setup with buttons: logs, join/leave, auto-role, protection")
    @commands.guild_only()
    @moderator("manage_guild")
    async def setupwizard(self, ctx: commands.Context) -> None:
        view = SetupWizard(self, ctx)
        view.message = await ctx.reply(view=view)

