"""Support tickets, Ticketmaster-style: a panel button opens a private channel, staff claim it, closing locks
it with Transcript / Reopen / Delete buttons, and the transcript goes to the log channel and the member.

Flow:
1. `ticket setup #channel @staff #logs` posts a panel with an "Open a ticket" button.
2. A member presses it, says what they need in a short form, and gets their own channel (`ticket-0001-name`)
   in the 🎫 Tickets category. Only they, the staff role and admins can see it; staff are pinged.
3. Staff press **Claim** to take it. **Close** asks to confirm, saves an HTML transcript to the log channel,
   DMs a copy to the member, takes the member out of the channel and renames it `closed-0001-name`.
   Staff then get **Transcript**, **Reopen** and **Delete**.

In a ticket: `ticket add @member`, `ticket remove @member`, `ticket rename <name>`, `ticket claim`,
`ticket unclaim`, `ticket close [reason]`, `ticket reopen`, `ticket delete`.

Ticket types: besides support, a server can have **verification** tickets (staff check a newcomer, then
press Approve to give them the verified role) and **NSFW access** tickets (staff check the member is 18+,
then Approve gives the NSFW role; anyone holding an under-18 age role can't open one). Each type gets its own
button on the panel. `ticket type verify @Verified [@Unverified]`, `ticket type nsfw @NSFW [@-18]`,
`ticket type support on|off`, `ticket type <type> off`.

`ticket mode threads` switches new tickets back to private threads in the panel's channel (the old way);
tickets opened that way keep working either way.

Quality of life: staff can ask the member to confirm it's sorted (`ticket closerequest`); quiet tickets close by
themselves after a set time (`ticket autoclose 24`), with a warning an hour before; members rate their ticket 1-5
stars from the closing DM (`ticket ratings on|off`); `ticket stats` shows staff numbers (first reply time, tickets
handled, ratings), which the dashboard charts too.

The buttons use fixed custom ids and are registered as persistent views, so they keep working after
a restart. Open tickets live in the server's "tickets" config ("open"; closed channels wait in "closed").
"""

from __future__ import annotations

import asyncio
import contextlib
import html
import io
import logging
import re
import time
from datetime import datetime, timezone
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from .colors import parse_hex
from .owners import is_owner
from .moderation import BRAND, DANGER, OK, WARN, embed, moderator, problem
from .style import DOT, controls, line, panel, subtext, text

log = logging.getLogger("syke.tickets")

CONFIG = "tickets"
OPEN_ID = "syke:ticket:open"
CLAIM_ID = "syke:ticket:claim"
CLOSE_ID = "syke:ticket:close"
APPROVE_ID = "syke:ticket:approve"
DENY_ID = "syke:ticket:deny"
# type: (button label, emoji, style, name, panel line, first words in the ticket, channel prefix, card heading)
KINDS = {
    "support": ("Open a ticket", "🎫", discord.ButtonStyle.primary, "Support",
                "Questions, reports, problems: anything you need staff for.",
                "Tell us what you need and a staff member will be with you shortly.", "ticket", "opened a ticket"),
    "verify": ("Verify me", "✅", discord.ButtonStyle.success, "Verification",
               "Get verified by staff to unlock the rest of the server.",
               "Say hi and tell staff a little about yourself: how you found the server, what you're into.",
               "verify", "wants to be verified"),
    "nsfw": ("NSFW access", "🔞", discord.ButtonStyle.danger, "NSFW access",
             "Ask for the 18+ channels. Staff check your age first.",
             "Staff will check you're 18+ before giving access. Have something ready to show them.",
             "nsfw", "is asking for NSFW access"),
}
DEFAULT_TITLE = "Need help?"
DEFAULT_TEXT = ("Press a button below and a private channel opens for you and the staff team. "
                "Nobody else can see it.")
DELETE_AFTER = 10                         # seconds between closing a ticket and deleting it (unless kept)
PANEL_STYLE = 2                           # bumped when the panel's look changes; older panels get reposted once
CATEGORY_NAME = "🎫 Tickets"
CATEGORY_LIMIT = 50                       # Discord's channels-per-category limit
TRANSCRIPT_ID = "syke:ticket:transcript"
CR_CLOSE_ID = "syke:ticket:cr:close"
CR_KEEP_ID = "syke:ticket:cr:keep"
RATE_ID = r"syke:tkrate:(?P<g>\d+):(?P<n>\d+):(?P<s>[1-5])"
AUTOCLOSE_CHOICES = (0, 12, 24, 48, 72, 168)       # hours; 0 is off
AUTOCLOSE_WARNING = 3600                           # a quiet ticket gets this long after the warning
ACTIVITY_GAP = 60                                  # seconds between saving "last message" times
REOPEN_ID = "syke:ticket:reopen"
DELETE_ID = "syke:ticket:delete"
THREAD_TYPES = (discord.ChannelType.private_thread, discord.ChannelType.public_thread)
DEFAULT_LIMIT = 1
TRANSCRIPT_LIMIT = 5000
TOPIC_MAX = 300


def staff_ids(config: dict) -> set[int]:
    """Every role that handles tickets: the list admins pick, plus the single role from older setups."""
    ids = {int(r) for r in config.get("staff_roles") or [] if str(r).isdigit()}
    if config.get("staff"):
        ids.add(int(config["staff"]))
    return ids


def staff_roles(guild, config: dict) -> list:
    """The ticket roles that still exist, highest first."""
    found = [r for r in (guild.get_role(i) for i in staff_ids(config)) if r is not None]
    return sorted(found, key=lambda r: -getattr(r, "position", 0))


def pick_roles(guild, text: str) -> list:
    """Roles from @mentions, IDs or names (comma or space separated), in order, without @everyone."""
    found = []
    for ident in re.findall(r"<@&(\d+)>|\b(\d{15,21})\b", text or ""):
        role = guild.get_role(int(ident[0] or ident[1]))
        if role is not None and role not in found:
            found.append(role)
    rest = re.sub(r"<@&\d+>|\b\d{15,21}\b", " ", text or "")
    for name in [n.strip().lstrip("@") for n in re.split(r",", rest) if n.strip()]:
        role = discord.utils.find(lambda r: r.name.lower() == name.lower(), getattr(guild, "roles", []) or [])
        if role is None and " " in name:                    # space-separated single-word names
            for word in name.split():
                match = discord.utils.find(lambda r: r.name.lower() == word.lower(), getattr(guild, "roles", []) or [])
                if match is not None and match not in found:
                    found.append(match)
            continue
        if role is not None and role not in found:
            found.append(role)
    return [r for r in found if not (getattr(r, "is_default", lambda: False)())]


def unpingable(guild, roles) -> list:
    """Roles SYKE's mention won't notify: not mentionable, and SYKE can't mention everyone."""
    perms = getattr(getattr(guild, "me", None), "guild_permissions", None)
    if perms is not None and (perms.administrator or perms.mention_everyone):
        return []
    return [r for r in roles if not getattr(r, "mentionable", False)]


def is_staff(member, config: dict) -> bool:
    if is_owner(member):
        return True
    perms = getattr(member, "guild_permissions", None)
    if perms is not None and (perms.administrator or perms.manage_guild or perms.manage_threads):
        return True
    roles = {getattr(r, "id", None) for r in getattr(member, "roles", []) or []}
    return bool(staff_ids(config) & roles)


def thread_name(number: int, member, kind: str = "support") -> str:
    raw = (getattr(member, "name", "") or "member").lower()
    clean = re.sub(r"[^a-z0-9_-]+", "", raw)[:40] or "member"
    return f"{KINDS.get(kind, KINDS['support'])[6]}-{number:04d}-{clean}"


def kinds_on(config: dict) -> list[str]:
    """The ticket types this server offers. Servers set up before types existed have support only."""
    kinds = config.get("kinds")
    if not kinds:
        return ["support"]
    return [k for k in KINDS if (kinds.get(k) or {}).get("on")]


def kind_role(config: dict, kind: str) -> int | None:
    return ((config.get("kinds") or {}).get(kind) or {}).get("role")


def why_not(config: dict, kind: str, member) -> str | None:
    """Why this member can't open this type of ticket (None when they can)."""
    if kind not in kinds_on(config):
        return "That kind of ticket is switched off here."
    held = {getattr(r, "id", None) for r in getattr(member, "roles", []) or []}
    settings = (config.get("kinds") or {}).get(kind) or {}
    if kind == "nsfw" and held & {int(r) for r in settings.get("block") or []}:
        return "NSFW access is for adults (18+) only."
    role = settings.get("role")
    if kind in ("verify", "nsfw") and role and int(role) in held:
        return "You already have access. 🙂" if kind == "nsfw" else "You're already verified. 🙂"
    return None


def open_for(config: dict, user_id: int) -> list[str]:
    return [tid for tid, t in (config.get("open") or {}).items() if t.get("user") == user_id]


def duration(seconds: float) -> str:
    seconds = max(0, int(seconds))
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes = rest // 60
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes}m"
    return f"{max(1, minutes)}m"


# Transcripts

_MENTION = re.compile(r"<@!?(\d+)>|<@&(\d+)>|<#(\d+)>|<a?:(\w+):\d+>|<t:(\d+)(?::\w)?>")
_LINK = re.compile(r"(https?://[^\s<]+)")


def _render_content(text: str, names: dict[int, str]) -> str:
    def swap(m: re.Match) -> str:
        if m.group(1):
            return f"\x00@{names.get(int(m.group(1)), 'someone')}\x01"
        if m.group(2):
            return f"\x00@{names.get(int(m.group(2)), 'role')}\x01"
        if m.group(3):
            return f"\x00#{names.get(int(m.group(3)), 'channel')}\x01"
        if m.group(4):
            return f":{m.group(4)}:"
        stamp = datetime.fromtimestamp(int(m.group(5)), timezone.utc)
        return stamp.strftime("%d %b %Y %H:%M UTC")

    body = html.escape(_MENTION.sub(swap, text or ""))
    body = body.replace("\x00", '<span class="m">').replace("\x01", "</span>")
    body = _LINK.sub(r'<a href="\1">\1</a>', body)
    body = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", body)
    body = re.sub(r"`([^`\n]+)`", r"<code>\1</code>", body)
    body = re.sub(r"(^|\n)(?:&gt;){1,3} ?", r"\1", body)
    return body.replace("\n", "<br>")


def _plain_content(text: str, names: dict[int, str]) -> str:
    """Mentions and emojis as words, for the .txt transcript."""
    def word(m: re.Match) -> str:
        if m.group(1):
            return f"@{names.get(int(m.group(1)), 'someone')}"
        if m.group(2):
            return f"@{names.get(int(m.group(2)), 'role')}"
        if m.group(3):
            return f"#{names.get(int(m.group(3)), 'channel')}"
        if m.group(4):
            return f":{m.group(4)}:"
        return datetime.fromtimestamp(int(m.group(5)), timezone.utc).strftime("%d %b %Y %H:%M UTC")
    return _MENTION.sub(word, text or "")


def message_record(message) -> dict:
    names: dict[int, str] = {}
    for user in getattr(message, "mentions", []) or []:
        names[user.id] = getattr(user, "display_name", None) or user.name
    for role in getattr(message, "role_mentions", []) or []:
        names[role.id] = role.name
    for channel in getattr(message, "channel_mentions", []) or []:
        names[channel.id] = channel.name
    author = message.author
    avatar = getattr(getattr(author, "display_avatar", None), "url", "") or ""
    return {
        "author": getattr(author, "display_name", None) or author.name,
        "username": author.name,
        "avatar": str(avatar),
        "bot": bool(getattr(author, "bot", False)),
        "at": message.created_at,
        "content": _render_content(message.content or "", names),
        "plain": _plain_content(message.content or "", names),
        "attachments": [(a.filename, a.url) for a in getattr(message, "attachments", []) or []],
        "embeds": [(e.title or "", e.description or "") for e in getattr(message, "embeds", []) or []
                   if e.title or e.description],
    }


TRANSCRIPT_CSS = """
body{margin:0;background:#313338;color:#dbdee1;font:15px/1.4 'gg sans','Segoe UI',Helvetica,Arial,sans-serif}
header{background:#2b2d31;padding:20px 28px;border-bottom:1px solid #1f2023}
header h1{margin:0 0 4px;font-size:20px;color:#f2f3f5}header p{margin:0;color:#b5bac1;font-size:13px}
main{padding:12px 0}.msg{display:flex;gap:14px;padding:6px 28px}.msg:hover{background:#2e3035}
.msg .av{display:block;width:40px;height:40px;border-radius:50%;flex:none;background:#1e1f22}
.who{font-weight:600;color:#f2f3f5}.bot{background:#5865f2;color:#fff;font-size:10px;padding:1px 4px;
border-radius:3px;margin-left:5px;vertical-align:2px}.when{color:#949ba4;font-size:12px;margin-left:6px}
.text{word-wrap:break-word;white-space:normal}.m{background:#3c4270;color:#c9cdfb;border-radius:3px;padding:0 2px}
a{color:#00a8fc}.emb{border-left:4px solid #8b5cf6;background:#2b2d31;border-radius:4px;padding:8px 12px;
margin-top:6px;max-width:520px}.emb .et{display:block;font-weight:700;color:#f2f3f5}.file{margin-top:4px}
footer{color:#949ba4;font-size:12px;padding:16px 28px 28px}
code{background:#2b2d31;border-radius:3px;padding:1px 4px;font:13px Consolas,monospace}
img.pic{display:block;max-width:360px;max-height:260px;border-radius:6px;margin-top:6px}
"""


def transcript_html(title: str, subtitle: str, records: list[dict]) -> str:
    rows = []
    for r in records:
        when = r["at"].astimezone(timezone.utc).strftime("%d %b %Y %H:%M")
        bits = [f'<div class="text">{r["content"]}</div>'] if r["content"] else []
        for heading, desc in r["embeds"]:
            bits.append(f'<div class="emb"><span class="et">{html.escape(heading)}</span>{_render_content(desc, {})}</div>')
        for name, url in r["attachments"]:
            if name.lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".webp")):
                bits.append(f'<a href="{html.escape(url)}"><img class="pic" src="{html.escape(url)}" alt="{html.escape(name)}"></a>')
            bits.append(f'<div class="file">📎 <a href="{html.escape(url)}">{html.escape(name)}</a></div>')
        tag = '<span class="bot">BOT</span>' if r["bot"] else ""
        face = (f'<img class="av" src="{html.escape(r["avatar"])}" alt="">' if r["avatar"]
                else '<span class="av"></span>')
        rows.append(
            f'<div class="msg">{face}'
            f'<div><span class="who" title="@{html.escape(r["username"])}">{html.escape(r["author"])}</span>{tag}'
            f'<span class="when">{when} UTC</span>{"".join(bits)}</div></div>'
        )
    return (
        "<!DOCTYPE html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>{html.escape(title)}</title><style>{TRANSCRIPT_CSS}</style></head><body>"
        f"<header><h1>{html.escape(title)}</h1><p>{html.escape(subtitle)}</p></header>"
        f"<main>{''.join(rows) or '<p style=padding:0 28px>No messages.</p>'}</main>"
        f"<footer>{len(records)} message(s) · saved by SYKE</footer></body></html>"
    )


def transcript_text(title: str, subtitle: str, records: list[dict]) -> str:
    """The same conversation as plain text: Discord shows a .txt file readably, unlike a page's code."""
    lines = [title, subtitle, "─" * 40, ""]
    for r in records:
        when = r["at"].astimezone(timezone.utc).strftime("%d %b %H:%M")
        who = r["author"] + (" [BOT]" if r["bot"] else "")
        body = (r.get("plain") or "").strip()
        lines.append(f"[{when}] {who}: {body}" if body else f"[{when}] {who}:")
        for heading, desc in r["embeds"]:
            desc = re.sub(r"\*\*(.+?)\*\*", r"\1", _plain_content(desc, {})).replace("\n", " ")
            lines.append("    ▌ " + " · ".join(x for x in (heading, desc) if x))
        for name, url in r["attachments"]:
            lines.append(f"    📎 {name} {url}")
    lines += ["", f"{len(records)} message(s) · saved by SYKE"]
    return "\n".join(lines)


def transcript_link(bot, ident: str | None) -> str | None:
    base = (getattr(getattr(bot, "settings", None), "dashboard_url", "") or "").rstrip("/")
    return f"{base}/transcripts/{ident}" if base and ident else None


def link_view(url: str | None, label: str = "View transcript") -> discord.ui.View | None:
    if not url:
        return None
    view = discord.ui.View()
    view.add_item(discord.ui.Button(label=label, emoji="📄", url=url))
    return view


# Views

def keeps_closed(config: dict) -> bool:
    """Closed tickets are deleted a few seconds after closing, unless the server keeps them for review."""
    return bool(config.get("keep"))


def uses_threads(config: dict) -> bool:
    """New tickets open as private threads only when an admin chose `ticket mode threads`."""
    return config.get("mode") == "threads"


def is_thread(channel) -> bool:
    return getattr(channel, "type", None) in THREAD_TYPES


def member_overwrite() -> discord.PermissionOverwrite:
    return discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True,
                                       attach_files=True, embed_links=True, add_reactions=True)


def staff_overwrite() -> discord.PermissionOverwrite:
    return discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True,
                                       attach_files=True, embed_links=True, manage_messages=True)


def bot_overwrite() -> discord.PermissionOverwrite:
    return discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True,
                                       embed_links=True, attach_files=True, manage_channels=True,
                                       manage_messages=True)


class PanelView(discord.ui.View):
    def __init__(self, cog: "Tickets") -> None:
        super().__init__(timeout=None)
        self.cog = cog

    @discord.ui.button(label="Open a ticket", emoji="🎫", style=discord.ButtonStyle.primary, custom_id=OPEN_ID)
    async def open_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await open_clicked(self.cog, interaction)


async def open_clicked(cog: "Tickets", interaction: discord.Interaction, kind: str = "support") -> None:
    config = cog.config(interaction.guild.id)
    if not config.get("channel"):
        await interaction.response.send_message("Tickets are switched off here.", ephemeral=True)
        return
    refusal = why_not(config, kind, interaction.user)
    if refusal:
        await interaction.response.send_message(refusal, ephemeral=True)
        return
    existing = open_for(config, interaction.user.id)
    if len(existing) >= int(config.get("limit") or DEFAULT_LIMIT):
        await interaction.response.send_message(f"You already have a ticket open: <#{existing[0]}>", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True, thinking=True)      # no questions: the ticket opens right away
    ok, said = await cog.open_ticket(interaction.guild, interaction.user, "", kind)
    if not ok:
        await interaction.followup.send(embed=problem("No ticket", said), ephemeral=True)
        return
    view = discord.utils.MISSING
    channel_id = (open_for(cog.config(interaction.guild.id), interaction.user.id) or [None])[-1]
    if channel_id:
        view = discord.ui.View()
        view.add_item(discord.ui.Button(label="Go to your ticket", emoji="🎫",
                                        url=f"https://discord.com/channels/{interaction.guild.id}/{channel_id}"))
    await interaction.followup.send(embed=embed("Ticket opened 🎫", said, OK), view=view, ephemeral=True)


class KindButton(discord.ui.DynamicItem[discord.ui.Button], template=r"syke:ticket:open:(?P<kind>verify|nsfw)"):
    """The panel's Verify me / NSFW access buttons (support keeps the original Open a ticket id)."""

    def __init__(self, kind: str) -> None:
        self.kind = kind
        label, emoji, style = KINDS[kind][:3]
        super().__init__(discord.ui.Button(label=label, emoji=emoji, style=style, custom_id=f"syke:ticket:open:{kind}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match: re.Match):
        return cls(match["kind"])

    async def callback(self, interaction: discord.Interaction) -> None:
        cog = interaction.client.get_cog("Tickets")
        if cog is None:
            await interaction.response.send_message("Tickets are offline right now.", ephemeral=True)
            return
        await open_clicked(cog, interaction, self.kind)


class ConfirmClose(discord.ui.View):
    def __init__(self, cog: "Tickets") -> None:
        super().__init__(timeout=60)
        self.cog = cog

    @discord.ui.button(label="Close it", style=discord.ButtonStyle.danger)
    async def yes(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.edit_message(content="Closing… saving the transcript.", view=None)
        await self.cog.close_ticket(interaction.channel, interaction.user, None)

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def no(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.edit_message(content="Still open.", view=None)


class ControlView(discord.ui.View):
    def __init__(self, cog: "Tickets") -> None:
        super().__init__(timeout=None)
        self.cog = cog

    @discord.ui.button(label="Claim", emoji="🙋", style=discord.ButtonStyle.success, custom_id=CLAIM_ID)
    async def claim_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await claim_clicked(self.cog, interaction)

    @discord.ui.button(label="Close", emoji="🔒", style=discord.ButtonStyle.danger, custom_id=CLOSE_ID)
    async def close_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await close_clicked(self.cog, interaction)

    @discord.ui.button(label="Approve", emoji="✅", style=discord.ButtonStyle.success, custom_id=APPROVE_ID)
    async def approve_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await approve_clicked(self.cog, interaction)

    @discord.ui.button(label="Deny", emoji="✖️", style=discord.ButtonStyle.secondary, custom_id=DENY_ID)
    async def deny_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await deny_clicked(self.cog, interaction)

    @discord.ui.button(label="Transcript", emoji="📄", style=discord.ButtonStyle.secondary, custom_id=TRANSCRIPT_ID)
    async def transcript_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await transcript_clicked(self.cog, interaction)

    @discord.ui.button(label="Reopen", emoji="🔓", style=discord.ButtonStyle.success, custom_id=REOPEN_ID)
    async def reopen_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await reopen_clicked(self.cog, interaction)

    @discord.ui.button(label="Delete", emoji="⛔", style=discord.ButtonStyle.danger, custom_id=DELETE_ID)
    async def delete_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await delete_clicked(self.cog, interaction)

    @discord.ui.button(label="Yes, close it", emoji="✅", style=discord.ButtonStyle.success, custom_id=CR_CLOSE_ID)
    async def cr_close_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await close_request_clicked(self.cog, interaction, True)

    @discord.ui.button(label="Keep it open", style=discord.ButtonStyle.secondary, custom_id=CR_KEEP_ID)
    async def cr_keep_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await close_request_clicked(self.cog, interaction, False)


async def close_request_clicked(cog: "Tickets", interaction: discord.Interaction, close: bool) -> None:
    config, ticket = cog.ticket_of(interaction.channel)
    if ticket is None:
        await interaction.response.send_message("This ticket is already closed.", ephemeral=True)
        return
    if interaction.user.id != ticket.get("user") and not is_staff(interaction.user, config):
        await interaction.response.send_message("Only the person who opened the ticket can answer this.",
                                                ephemeral=True)
        return
    if not close:
        await interaction.response.edit_message(
            embed=embed("Staying open", f"{interaction.user.mention} kept the ticket open.", BRAND), view=None)
        return
    await interaction.response.edit_message(
        embed=embed("Closing", f"{interaction.user.mention} confirmed it's sorted.", OK), view=None)
    await cog.close_ticket(interaction.channel, interaction.user, "Sorted (close request accepted)")


class RateButton(discord.ui.DynamicItem[discord.ui.Button], template=RATE_ID):
    """A star in the closing DM. Works after restarts: the server and ticket are in the ID."""

    def __init__(self, guild_id: int, number: int, stars: int) -> None:
        super().__init__(discord.ui.Button(label="★" * stars, style=discord.ButtonStyle.secondary,
                                           custom_id=f"syke:tkrate:{guild_id}:{number}:{stars}"))
        self.guild_id, self.number, self.stars = guild_id, number, stars

    @classmethod
    async def from_custom_id(cls, interaction, item, match: re.Match):
        return cls(int(match["g"]), int(match["n"]), int(match["s"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        cog = interaction.client.get_cog("Tickets")
        if cog is None:
            await interaction.response.send_message("Ratings aren't available right now.", ephemeral=True)
            return
        await cog.rate(interaction, self.guild_id, self.number, self.stars)


class FeedbackModal(discord.ui.Modal):
    def __init__(self, cog: "Tickets", guild_id: int, number: int, stars: int) -> None:
        super().__init__(title=f"Thanks for the {stars}★")
        self.cog, self.guild_id, self.number, self.stars = cog, guild_id, number, stars
        self.comment = discord.ui.TextInput(label="Anything to add? (optional)", style=discord.TextStyle.paragraph,
                                            required=False, max_length=500,
                                            placeholder="What went well, or what could be better")
        self.add_item(self.comment)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        comment = str(self.comment.value or "").strip()
        if comment:
            self.cog.bot.storage.rate_ticket(self.guild_id, self.number, self.stars, comment)
            await self.cog.post_rating(self.guild_id, self.number, self.stars, comment, interaction.user)
        await interaction.response.edit_message(view=rated_view(self.stars, interaction.message))


def rating_view(guild_id: int, number: int, link: str | None) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    for stars in range(1, 6):
        view.add_item(RateButton(guild_id, number, stars))
    if link:
        view.add_item(discord.ui.Button(label="View transcript", emoji="📄", url=link, row=1))
    return view


def rated_view(stars: int, message) -> discord.ui.View:
    """After rating: a disabled row showing the stars, and the transcript link if there was one."""
    view = discord.ui.View(timeout=None)
    view.add_item(discord.ui.Button(label=f"You rated {'★' * stars}{'☆' * (5 - stars)}", disabled=True,
                                    style=discord.ButtonStyle.secondary))
    for row in getattr(message, "components", None) or []:
        for item in getattr(row, "children", []) or []:
            if getattr(item, "url", None):
                view.add_item(discord.ui.Button(label=item.label or "View transcript", url=item.url, emoji="📄"))
    return view


async def _closed_staff(cog: "Tickets", interaction: discord.Interaction) -> dict | None:
    config, ticket = cog.closed_of(interaction.channel)
    if ticket is None:
        await interaction.response.send_message("This ticket isn't closed.", ephemeral=True)
        return None
    if not is_staff(interaction.user, config):
        await interaction.response.send_message("Only staff can do that.", ephemeral=True)
        return None
    return ticket


async def transcript_clicked(cog: "Tickets", interaction: discord.Interaction) -> None:
    config, ticket = cog.closed_of(interaction.channel)
    if ticket is None:
        config, ticket = cog.ticket_of(interaction.channel)
    if ticket is None or not is_staff(interaction.user, config):
        await interaction.response.send_message("Only staff can get the transcript.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True, thinking=True)
    page, text, count = await cog.transcript(interaction.channel, ticket)
    link = ticket.get("transcript")                  # saved when it closed; open tickets get the text only
    files = cog.transcript_files(int(ticket.get("n") or 0), text, None if transcript_link(cog.bot, "x") else page)
    await interaction.followup.send(f"📄 {count} message(s) so far.", files=files, ephemeral=True,
                                    view=link_view(link) or discord.utils.MISSING)


async def reopen_clicked(cog: "Tickets", interaction: discord.Interaction) -> None:
    if await _closed_staff(cog, interaction) is None:
        return
    await interaction.response.defer(ephemeral=True, thinking=True)
    await interaction.followup.send(await cog.reopen(interaction.channel, interaction.user), ephemeral=True)


async def delete_clicked(cog: "Tickets", interaction: discord.Interaction) -> None:
    if await _closed_staff(cog, interaction) is None:
        return
    await interaction.response.send_message("⛔ Deleting this ticket in 5 seconds…")
    await cog.delete_ticket(interaction.channel, interaction.user, delay=5)


def closed_card(cog: "Tickets", number: int, closer, reason: str | None, deleting_in: float | None = None,
                note: str = "") -> discord.ui.LayoutView:
    """Posted in a channel ticket once it's closed. With deleting_in, the channel goes after a short countdown
    (Reopen stops it); without, staff decide what happens next."""
    view = discord.ui.LayoutView(timeout=None)
    head = f"## 🔒 Ticket #{number:04d} closed\nClosed by {closer.mention}" + (f": {reason}" if reason else ".")
    if deleting_in is not None:
        head += f"\nThis ticket is deleted <t:{int(time.time() + deleting_in)}:R>."
    if note:
        head += f"\n{note}"
    buttons = [_button("Transcript", "📄", discord.ButtonStyle.secondary, TRANSCRIPT_ID, transcript_clicked, cog),
               _button("Reopen", "🔓", discord.ButtonStyle.success, REOPEN_ID, reopen_clicked, cog)]
    if deleting_in is None:
        buttons.append(_button("Delete", "⛔", discord.ButtonStyle.danger, DELETE_ID, delete_clicked, cog))
    hint = ("Staff: Reopen keeps it" if deleting_in is not None else "Staff only") + " · the transcript went to the log channel" \
        " and the member"
    view.add_item(panel(text(head), line(), controls(*buttons), text(subtext(hint)), colour=DANGER))
    return view


async def approve_clicked(cog: "Tickets", interaction: discord.Interaction) -> None:
    await interaction.response.defer(ephemeral=True, thinking=True)
    said = await cog.decide(interaction.channel, interaction.user, True)
    await interaction.followup.send(said, ephemeral=True)


async def deny_clicked(cog: "Tickets", interaction: discord.Interaction) -> None:
    await interaction.response.defer(ephemeral=True, thinking=True)
    said = await cog.decide(interaction.channel, interaction.user, False)
    await interaction.followup.send(said, ephemeral=True)


async def claim_clicked(cog: "Tickets", interaction: discord.Interaction) -> None:
    text = await cog.claim(interaction.channel, interaction.user)
    await interaction.response.send_message(text, ephemeral=not text.startswith("🙋"))


async def close_clicked(cog: "Tickets", interaction: discord.Interaction) -> None:
    reason = cog.can_close(interaction.channel, interaction.user)
    if reason:
        await interaction.response.send_message(reason, ephemeral=True)
        return
    await interaction.response.send_message("Close this ticket?", view=ConfirmClose(cog), ephemeral=True)


def _button(label: str, emoji: str, style: discord.ButtonStyle, custom_id: str, handler, cog) -> discord.ui.Button:
    """A button with a fixed ID: the registered views answer it after restarts, this callback until then."""
    button = discord.ui.Button(label=label, emoji=emoji, style=style, custom_id=custom_id)

    async def clicked(interaction: discord.Interaction) -> None:
        await handler(cog, interaction)
    button.callback = clicked
    return button


def panel_embed(guild, config: dict) -> discord.Embed:
    """The public panel: a plain embed the server can restyle (title, text, colour, banner)."""
    kinds = kinds_on(config) or ["support"]
    title = config.get("title") or (DEFAULT_TITLE if kinds == ["support"] else "Talk to staff")
    body = config.get("text") or DEFAULT_TEXT
    card = discord.Embed(title=f"🎫 {title}"[:256], description=body[:4000],
                         colour=int(config.get("colour") or 0) or BRAND)
    if len(kinds) > 1:
        for kind in kinds:
            meta = KINDS[kind]
            card.add_field(name=f"{meta[1]} {meta[3]}", value=meta[4], inline=False)
    if config.get("image"):
        card.set_image(url=config["image"])
    icon = getattr(getattr(guild, "icon", None), "url", None)
    if icon:
        card.set_thumbnail(url=icon)
    card.set_footer(text=(config.get("footer") or "🔒 Private: only you and staff can see your ticket")[:2048])
    return card


def panel_view(cog: "Tickets", config: dict) -> discord.ui.View:
    """One button per ticket type. The IDs are persistent, so old panels keep working after restarts."""
    view = discord.ui.View(timeout=None)
    for kind in kinds_on(config) or ["support"]:
        if kind == "support":
            view.add_item(_button(*KINDS["support"][:3], OPEN_ID, open_clicked, cog))
        else:
            view.add_item(KindButton(kind))
    return view


def staff_report(rows: list[dict]) -> dict:
    """Totals and per-staff numbers from closed-ticket history rows."""
    def median(values):
        values = sorted(v for v in values if v)
        return round(values[len(values) // 2]) if values else None

    people: dict[int, dict] = {}

    def person(uid) -> dict | None:
        if not uid:
            return None
        return people.setdefault(int(uid), {"id": int(uid), "handled": 0, "claimed": 0, "closed": 0, "replies": [],
                                            "ratings": []})
    for row in rows:
        helper = row.get("claimed_by") or row.get("responder_id") or (
            row.get("closed_by") if row.get("closed_by") != row.get("opener_id") else None)
        if (p := person(helper)) is not None:
            p["handled"] += 1
            if row.get("rating"):
                p["ratings"].append(row["rating"])
        if (p := person(row.get("claimed_by"))) is not None:
            p["claimed"] += 1
        if (p := person(row.get("closed_by"))) is not None and row.get("closed_by") != row.get("opener_id"):
            p["closed"] += 1
        if (p := person(row.get("responder_id"))) is not None and row.get("first_response"):
            p["replies"].append(row["first_response"])
    staff = []
    for p in people.values():
        if not (p["handled"] or p["claimed"] or p["closed"]):
            continue
        staff.append({"id": p["id"], "handled": p["handled"], "claimed": p["claimed"], "closed": p["closed"],
                      "first_response": median(p["replies"]),
                      "rating": round(sum(p["ratings"]) / len(p["ratings"]), 2) if p["ratings"] else None,
                      "ratings": len(p["ratings"])})
    staff.sort(key=lambda r: (-r["handled"], -(r["rating"] or 0)))
    ratings = [r["rating"] for r in rows if r.get("rating")]
    resolved = [r["closed_at"] - r["opened_at"] for r in rows if r.get("opened_at") and r.get("closed_at")]
    return {"closed": len(rows), "first_response": median(r.get("first_response") for r in rows),
            "resolution": median(resolved), "rating": round(sum(ratings) / len(ratings), 2) if ratings else None,
            "ratings": len(ratings), "staff": staff}


KIND_COLOURS = {"support": BRAND, "verify": OK, "nsfw": DANGER}


def ticket_message(cog: "Tickets", number: int, member, topic: str, staff, kind: str = "support",
                   role=None) -> dict:
    """The first message inside a ticket: the pings (member and every ticket role) as plain text so they
    notify, the details as an embed, and the staff buttons."""
    meta = KINDS.get(kind, KINDS["support"])
    roles = list(staff or [])
    content = f"{member.mention}" + (" " + " ".join(r.mention for r in roles) if roles else "")
    name = getattr(member, "display_name", member.name)
    card = discord.Embed(title=f"{meta[1]} Ticket #{number:04d}", colour=KIND_COLOURS.get(kind, BRAND),
                         description=f"**{name}** {meta[7]}.\n" + (f">>> {topic[:TOPIC_MAX]}" if topic else meta[5]))
    avatar = getattr(getattr(member, "display_avatar", None), "url", None)
    if avatar:
        card.set_thumbnail(url=avatar)
    view = discord.ui.View(timeout=None)
    if kind == "support":
        buttons = [_button("Claim", "🙋", discord.ButtonStyle.success, CLAIM_ID, claim_clicked, cog),
                   _button("Close", "🔒", discord.ButtonStyle.danger, CLOSE_ID, close_clicked, cog)]
        hint = "Staff: press Claim to take it · anyone here can press Close when it's sorted"
    else:
        gives = f" (gives @{role.name})" if role is not None else ""
        buttons = [_button("Approve", "✅", discord.ButtonStyle.success, APPROVE_ID, approve_clicked, cog),
                   _button("Deny", "✖️", discord.ButtonStyle.secondary, DENY_ID, deny_clicked, cog),
                   _button("Claim", "🙋", discord.ButtonStyle.secondary, CLAIM_ID, claim_clicked, cog),
                   _button("Close", "🔒", discord.ButtonStyle.danger, CLOSE_ID, close_clicked, cog)]
        hint = (f"Staff: check they're 18+, then Approve{gives} · Deny closes it" if kind == "nsfw"
                else f"Staff: say hi, then Approve{gives} · Deny closes it")
    for button in buttons:
        view.add_item(button)
    card.set_footer(text=hint)
    return {"content": content, "embed": card, "view": view}


# The cog

class Tickets(commands.Cog):
    def __init__(self, bot) -> None:
        self.bot = bot
        self.closing: set[int] = set()
        self._restyle: asyncio.Task | None = None
        self._open_cache: dict[int, tuple[float, set[int]]] = {}
        self.delete_after = DELETE_AFTER
        self._tasks: set[asyncio.Task] = set()

    def _later(self, work) -> asyncio.Task:
        """Run a countdown deletion in the background (kept referenced so it isn't garbage collected)."""
        task = asyncio.create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def _delete_thread(self, thread, closer) -> None:
        await asyncio.sleep(self.delete_after)
        try:
            await thread.delete(reason=f"Ticket closed by {closer}")
        except discord.HTTPException:                   # no Manage Threads: archive and lock it instead
            with contextlib.suppress(discord.HTTPException):
                await thread.edit(archived=True, locked=True, reason=f"Ticket closed by {closer}")

    async def cog_load(self) -> None:
        self.bot.add_view(PanelView(self))
        self.bot.add_view(ControlView(self))
        self.bot.add_dynamic_items(KindButton, RateButton)
        self._quiet_task = asyncio.create_task(self._quiet_loop())

    async def cog_unload(self) -> None:
        task = getattr(self, "_quiet_task", None)
        if task is not None:
            task.cancel()

    # Activity: last message, first staff reply, auto-close

    def open_ids(self, guild_id: int) -> set[int]:
        """Open ticket channels of a server, cached for a few seconds (this runs on every message)."""
        hit = self._open_cache.get(guild_id)
        now = time.monotonic()
        if hit and now - hit[0] < 10:
            return hit[1]
        ids = {int(c) for c in (self.config(guild_id).get("open") or {})}
        self._open_cache[guild_id] = (now, ids)
        return ids

    @commands.Cog.listener("on_message")
    async def ticket_activity(self, message: discord.Message) -> None:
        if message.guild is None or message.author.bot or message.channel.id not in self.open_ids(message.guild.id):
            return
        config, ticket = self.ticket_of(message.channel)
        if ticket is None:
            return
        now = time.time()
        change = {}
        if message.author.id != ticket.get("user") and not ticket.get("first_at") and is_staff(message.author, config):
            change.update(first_at=now, responder=message.author.id)
        if ticket.get("warned"):
            change["warned"] = None
        if change or now - float(ticket.get("last_at") or 0) >= ACTIVITY_GAP:
            change["last_at"] = now
        if change:
            tickets = dict(config.get("open") or {})
            tickets[str(message.channel.id)] = {**ticket, **change}
            self.bot.storage.update_config(message.guild.id, CONFIG, open=tickets)

    async def _quiet_loop(self) -> None:
        await self.bot.wait_until_ready()
        while True:
            try:
                await self.close_quiet()
            except Exception:
                log.exception("Auto-close pass failed")
            await asyncio.sleep(300)

    async def close_quiet(self, now: float | None = None) -> int:
        """Warn about, then close, tickets nobody has written in for the server's auto-close time."""
        now = time.time() if now is None else now
        closed = 0
        for guild in list(getattr(self.bot, "guilds", []) or []):
            config = self.config(guild.id)
            hours = int(config.get("autoclose") or 0)
            if not hours or not config.get("open"):
                continue
            for channel_id, ticket in list((config.get("open") or {}).items()):
                channel = guild.get_channel(int(channel_id)) or (guild.get_thread(int(channel_id))
                                                                  if hasattr(guild, "get_thread") else None)
                if channel is None:
                    continue
                last = float(ticket.get("last_at") or ticket.get("at") or now)
                warned = float(ticket.get("warned") or 0)
                if warned and now - warned >= AUTOCLOSE_WARNING:
                    await self.close_ticket(channel, guild.me, f"No replies for {hours} hours")
                    closed += 1
                elif not warned and now - last >= hours * 3600:
                    tickets = dict(self.config(guild.id).get("open") or {})
                    if channel_id in tickets:
                        tickets[channel_id] = {**ticket, "warned": now}
                        self.bot.storage.update_config(guild.id, CONFIG, open=tickets)
                    opener = f"<@{ticket.get('user')}> " if ticket.get("user") else ""
                    with contextlib.suppress(discord.HTTPException):
                        await channel.send(opener, embed=embed(
                            "⏰ Still need help?", f"This ticket has been quiet for {hours} hours. It closes "
                            f"<t:{int(now + AUTOCLOSE_WARNING)}:R> unless someone replies.", WARN),
                            allowed_mentions=discord.AllowedMentions(users=True))
        return closed

    # Ratings

    async def rate(self, interaction: discord.Interaction, guild_id: int, number: int, stars: int) -> None:
        rows = [r for r in self.bot.storage.ticket_rows(guild_id) if r["number"] == number]
        if not rows or rows[0]["opener_id"] != interaction.user.id:
            await interaction.response.send_message("This rating isn't yours to give.", ephemeral=True)
            return
        self.bot.storage.rate_ticket(guild_id, number, stars)
        self._later(self.post_rating(guild_id, number, stars, "", interaction.user))
        await interaction.response.send_modal(FeedbackModal(self, guild_id, number, stars))

    async def post_rating(self, guild_id: int, number: int, stars: int, comment: str, user) -> None:
        guild = self.bot.get_guild(guild_id)
        channel = guild.get_channel(self.config(guild_id).get("log") or 0) if guild else None
        if channel is None:
            return
        card = embed(f"{'★' * stars}{'☆' * (5 - stars)} Ticket #{number:04d}",
                     (f"> {comment}\n" if comment else "") + f"Rated by {user.mention}", OK if stars >= 4 else
                     (WARN if stars == 3 else DANGER))
        with contextlib.suppress(discord.HTTPException):
            await channel.send(embed=card, allowed_mentions=discord.AllowedMentions.none())

    def config(self, guild_id: int) -> dict:
        return self.bot.storage.get_config(guild_id, CONFIG)

    def p(self, ctx) -> str:
        return ctx.clean_prefix if getattr(ctx, "prefix", None) and ctx.prefix != "/" else "/"

    def ticket_of(self, channel) -> tuple[dict, dict | None]:
        guild = getattr(channel, "guild", None)
        if guild is None:
            return {}, None
        config = self.config(guild.id)
        return config, (config.get("open") or {}).get(str(getattr(channel, "id", 0)))

    def closed_of(self, channel) -> tuple[dict, dict | None]:
        guild = getattr(channel, "guild", None)
        if guild is None:
            return {}, None
        config = self.config(guild.id)
        return config, (config.get("closed") or {}).get(str(getattr(channel, "id", 0)))

    async def ticket_category(self, guild, config: dict):
        """The 🎫 Tickets category (made the first time): hidden from everyone but staff and SYKE.
        Discord allows 50 channels in a category, so a full one spills into "🎫 Tickets 2", "🎫 Tickets 3"…"""
        category = guild.get_channel(config.get("category") or 0)
        if category is None:
            category = discord.utils.find(lambda c: c.name.lower() in (CATEGORY_NAME.lower(), "tickets"),
                                          getattr(guild, "categories", []) or [])
            if category is None:
                category = await self._new_category(guild, config, CATEGORY_NAME)
            self.bot.storage.update_config(guild.id, CONFIG, category=category.id)
        if len(getattr(category, "channels", []) or []) < CATEGORY_LIMIT:
            return category
        for n in range(2, 10):
            name = f"{CATEGORY_NAME} {n}"
            spill = discord.utils.find(lambda c: c.name == name, getattr(guild, "categories", []) or [])
            if spill is None:
                return await self._new_category(guild, config, name)
            if len(getattr(spill, "channels", []) or []) < CATEGORY_LIMIT:
                return spill
        return category                     # 450 tickets waiting: Discord refuses, and the member is told why

    async def _new_category(self, guild, config: dict, name: str):
        overwrites = {guild.default_role: discord.PermissionOverwrite(view_channel=False), guild.me: bot_overwrite()}
        for role in staff_roles(guild, config):
            overwrites[role] = staff_overwrite()
        return await guild.create_category(name, overwrites=overwrites, reason="SYKE tickets")

    async def log_event(self, guild, config: dict, card: discord.Embed) -> None:
        channel = guild.get_channel(config.get("log") or 0)
        if channel is not None:
            with contextlib.suppress(discord.HTTPException):
                await channel.send(embed=card, allowed_mentions=discord.AllowedMentions.none())

    async def open_ticket(self, guild, member, topic: str, kind: str = "support") -> tuple[bool, str]:
        config = self.config(guild.id)
        channel = guild.get_channel(config.get("channel") or 0)
        if channel is None:
            return False, "Tickets aren't set up here. An admin can run `ticket setup`."
        refusal = why_not(config, kind, member)
        if refusal:
            return False, refusal
        existing = open_for(config, member.id)
        if len(existing) >= int(config.get("limit") or DEFAULT_LIMIT):
            return False, f"You already have a ticket open: <#{existing[0]}>"
        number = int(config.get("counter") or 0) + 1
        staff = staff_roles(guild, config)
        try:
            if uses_threads(config):
                thread = await channel.create_thread(name=thread_name(number, member, kind),
                                                     type=discord.ChannelType.private_thread,
                                                     invitable=False, auto_archive_duration=10080,
                                                     reason=f"Ticket #{number} for {member}")
                await thread.add_user(member)
            else:
                category = await self.ticket_category(guild, config)
                overwrites = {guild.default_role: discord.PermissionOverwrite(view_channel=False),
                              guild.me: bot_overwrite()}
                for role in staff:
                    overwrites[role] = staff_overwrite()
                overwrites[member] = member_overwrite()      # last, so nothing above can replace it
                thread = await guild.create_text_channel(
                    thread_name(number, member, kind), category=category, overwrites=overwrites,
                    topic=f"{KINDS.get(kind, KINDS['support'])[3]} ticket #{number} for {member}"
                          + (f" · {topic[:200]}" if topic else ""), reason=f"Ticket #{number} for {member}")
        except discord.HTTPException:
            log.warning("Couldn't open a ticket in %s", guild.id, exc_info=True)
            return False, ("SYKE couldn't make the ticket. It needs **Create Private Threads** and **Manage Threads**."
                           if uses_threads(config) else
                           "SYKE couldn't make the ticket channel. It needs **Manage Channels** and **Manage Roles**, "
                           f"and the {CATEGORY_NAME} category may be full: staff can delete closed tickets.")
        if not is_thread(thread):
            await self.let_in(thread, member)
        tickets = dict(config.get("open") or {})
        tickets[str(thread.id)] = {"user": member.id, "n": number, "at": time.time(), "topic": topic[:TOPIC_MAX],
                                   "claimed": None, "kind": kind}
        self.bot.storage.update_config(guild.id, CONFIG, counter=number, open=tickets)
        self._open_cache.pop(guild.id, None)
        role = guild.get_role(kind_role(config, kind) or 0)
        with contextlib.suppress(discord.HTTPException):
            await thread.send(**ticket_message(self, number, member, topic, staff, kind, role),
                              allowed_mentions=discord.AllowedMentions(users=True, roles=True, everyone=False))
        opened = embed(f"🎫 Ticket #{number:04d} opened", f"{member.mention} {DOT} {thread.mention} {DOT} "
                       f"{KINDS.get(kind, KINDS['support'])[3]}" + (f"\n>>> {topic[:300]}" if topic else ""), BRAND)
        await self.log_event(guild, config, opened)
        return True, f"Your ticket is open: {thread.mention}"

    async def let_in(self, channel, member) -> None:
        """Make sure the member who opened a channel ticket can see it, whatever the category or other bots do."""
        current = channel.overwrites_for(member) if hasattr(channel, "overwrites_for") else None
        if current is not None and current.view_channel and current.send_messages:
            return
        try:
            await channel.set_permissions(member, overwrite=member_overwrite(), reason="Ticket opener")
        except discord.HTTPException:
            log.warning("Couldn't let %s into ticket %s", getattr(member, "id", "?"), channel.id, exc_info=True)

    def can_close(self, channel, user) -> str | None:
        config, ticket = self.ticket_of(channel)
        if ticket is None:
            return "This isn't an open ticket."
        if ticket.get("user") == user.id or is_staff(user, config):
            return None
        return "Only the person who opened it or staff can close it."

    async def claim(self, channel, user) -> str:
        config, ticket = self.ticket_of(channel)
        if ticket is None:
            return "This isn't an open ticket."
        if not is_staff(user, config):
            return "Only staff can claim tickets."
        if ticket.get("claimed"):
            return f"Already claimed by <@{ticket['claimed']}>."
        tickets = dict(config.get("open") or {})
        tickets[str(channel.id)] = {**ticket, "claimed": user.id}
        self.bot.storage.update_config(channel.guild.id, CONFIG, open=tickets)
        return f"🙋 {user.mention} has claimed this ticket and will help you out."

    @commands.Cog.listener()
    async def on_member_update(self, before, after) -> None:
        """Someone with NSFW access picks an under-18 age role: take the NSFW role away."""
        if getattr(before, "roles", None) == getattr(after, "roles", None):
            return
        gained = {r.id for r in after.roles} - {r.id for r in before.roles}
        if not gained:
            return
        nsfw = (self.config(after.guild.id).get("kinds") or {}).get("nsfw") or {}
        role = after.guild.get_role(nsfw.get("role") or 0)
        if role is None or role not in after.roles or not gained & {int(r) for r in nsfw.get("block") or []}:
            return
        with contextlib.suppress(discord.HTTPException):
            await after.remove_roles(role, reason="Picked an under-18 age role")

    async def repost_panel(self, guild, *, fresh: bool = False):
        """Bring the panel up to date: edit it in place, or post a new one (old card-style panels can't turn
        into embeds, and a deleted panel can't be edited). Returns the message, or None without a channel."""
        config = self.config(guild.id)
        channel = guild.get_channel(config.get("channel") or 0)
        if channel is None:
            return None
        card, view = panel_embed(guild, config), panel_view(self, config)
        old = config.get("panel")
        if old and not fresh and config.get("panel_style") == PANEL_STYLE:
            message = channel.get_partial_message(old)
            try:
                await message.edit(content=None, embed=card, view=view)
                return message
            except discord.HTTPException:
                pass
        if old:
            with contextlib.suppress(discord.HTTPException):
                await channel.get_partial_message(old).delete()
        panel = await channel.send(embed=card, view=view)
        self.bot.storage.update_config(guild.id, CONFIG, panel=panel.id, panel_style=PANEL_STYLE)
        return panel

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        if self._restyle is None:
            self._restyle = asyncio.create_task(self.restyle_panels())

    async def restyle_panels(self) -> None:
        """Panels posted before the embed style asked a question first: swap them for the new one, once."""
        for guild in list(getattr(self.bot, "guilds", []) or []):
            config = self.config(guild.id)
            if not config.get("channel") or not config.get("panel") or config.get("panel_style") == PANEL_STYLE:
                continue
            try:
                await self.repost_panel(guild)
            except discord.HTTPException:
                log.info("Couldn't restyle the ticket panel in %s", guild.id)
                self.bot.storage.update_config(guild.id, CONFIG, panel_style=PANEL_STYLE)   # don't retry forever
            await asyncio.sleep(2)

    async def decide(self, thread, staff_member, approve: bool) -> str:
        """Approve (give the type's role) or deny a verification / NSFW ticket, then close it."""
        config, ticket = self.ticket_of(thread)
        if ticket is None:
            return "This isn't an open ticket."
        if not is_staff(staff_member, config):
            return "Only staff can approve or deny."
        kind = ticket.get("kind") or "support"
        if kind == "support":
            return "Support tickets don't need approving. Close it when it's sorted."
        guild = thread.guild
        member = guild.get_member(ticket.get("user") or 0)
        if not approve:
            with contextlib.suppress(discord.HTTPException):
                await thread.send(embed=embed("✖️ Not approved", f"{staff_member.mention} closed this request.", WARN))
            await self.close_ticket(thread, staff_member, "Not approved")
            return "Denied and closed."
        if member is None:
            return "They've left the server."
        refusal = why_not(config, kind, member)
        if refusal and kind == "nsfw" and "18+" in refusal:
            return f"Can't approve: {member.mention} has an under-18 age role."
        settings = (config.get("kinds") or {}).get(kind) or {}
        role = guild.get_role(settings.get("role") or 0)
        if role is None:
            return f"The {kind} role is missing. Set it again with `ticket type {kind} @role`."
        try:
            await member.add_roles(role, reason=f"Ticket approved by {staff_member}")
            remove = guild.get_role(settings.get("remove") or 0)
            if remove is not None and remove in getattr(member, "roles", []):
                await member.remove_roles(remove, reason=f"Ticket approved by {staff_member}")
        except discord.HTTPException:
            return f"SYKE couldn't give {role.mention}. Move SYKE's role above it and check **Manage Roles**."
        with contextlib.suppress(discord.HTTPException):
            await thread.send(embed=embed("✅ Approved", f"{staff_member.mention} approved {member.mention}: "
                                                        f"they now have {role.mention}.", OK),
                              allowed_mentions=discord.AllowedMentions.none())
        if kind == "verify":                                  # welcome cards listen for this, like the Verify button
            dispatch = getattr(self.bot, "dispatch", None)
            if dispatch is not None:
                dispatch("syke_verified", member)
        await self.close_ticket(thread, staff_member, f"Approved: gave {role.name}")
        return f"Approved: {member.display_name} has {role.name} now."

    async def transcript(self, thread, ticket: dict) -> tuple[str, str, int]:
        """(web page, plain text, message count) of a ticket's conversation so far."""
        records = []
        async for message in thread.history(limit=TRANSCRIPT_LIMIT, oldest_first=True):
            records.append(message_record(message))
        opened = datetime.fromtimestamp(ticket.get("at") or time.time(), timezone.utc).strftime("%d %b %Y %H:%M UTC")
        title = f"Ticket #{ticket.get('n', 0):04d} · {thread.name}"
        subtitle = f"{thread.guild.name} · opened {opened}"
        return transcript_html(title, subtitle, records), transcript_text(title, subtitle, records), len(records)

    def keep_transcript(self, channel, ticket: dict, page: str, count: int) -> str | None:
        """Store the page for the dashboard's transcript viewer; the link, or None when there's no dashboard."""
        if not transcript_link(self.bot, "x"):
            return None
        try:
            ident = self.bot.storage.save_transcript(channel.guild.id, channel.id, int(ticket.get("n") or 0),
                                                     int(ticket.get("user") or 0), getattr(channel, "name", ""),
                                                     count, page)
        except Exception:                                # a full disk mustn't stop a ticket closing
            log.warning("Couldn't store a transcript in %s", channel.guild.id, exc_info=True)
            return None
        return transcript_link(self.bot, ident)

    @staticmethod
    def transcript_files(number: int, text: str, page: str | None = None) -> list[discord.File]:
        """The .txt reads well inside Discord. The page (code, in Discord's preview) only goes along when
        there's no dashboard link to read it on."""
        files = [discord.File(io.BytesIO(text.encode()), filename=f"transcript-{number:04d}.txt")]
        if page:
            files.append(discord.File(io.BytesIO(page.encode()), filename=f"transcript-{number:04d}.html"))
        return files

    async def close_ticket(self, thread, closer, reason: str | None) -> str:
        config, ticket = self.ticket_of(thread)
        if ticket is None:
            return "This isn't an open ticket."
        if thread.id in self.closing:
            return "Already closing."
        self.closing.add(thread.id)
        try:
            guild = thread.guild
            log_card = embed(f"Ticket #{ticket.get('n', 0):04d} closed", "", BRAND)
            log_card.add_field(name="Opened by", value=f"<@{ticket.get('user')}>")
            log_card.add_field(name="Closed by", value=closer.mention)
            if ticket.get("claimed"):
                log_card.add_field(name="Claimed by", value=f"<@{ticket['claimed']}>")
            log_card.add_field(name="Open for", value=duration(time.time() - (ticket.get("at") or time.time())))
            log_card.add_field(name="Topic", value=(ticket.get("topic") or "—")[:1024], inline=False)
            if reason:
                log_card.add_field(name="Reason", value=reason[:1024], inline=False)
            number = int(ticket.get("n") or 0)
            try:
                page, text, count = await self.transcript(thread, ticket)
            except discord.HTTPException:
                page, text, count = "", "", 0
            link = self.keep_transcript(thread, ticket, page, count) if page else None
            log_card.set_footer(text=f"{count} message(s) in the transcript")
            log_channel = guild.get_channel(config.get("log") or 0)
            saved = bool(link)                           # somewhere the transcript survives the channel
            if log_channel is not None and page:
                with contextlib.suppress(discord.HTTPException):
                    await log_channel.send(embed=log_card, view=link_view(link) or discord.utils.MISSING,
                                           files=self.transcript_files(number, text, None if link else page))
                    saved = True
            self.bot.storage.record_ticket(
                guild.id, number, kind=ticket.get("kind") or "support", opener_id=int(ticket.get("user") or 0),
                opened_at=float(ticket.get("at") or 0), closed_at=time.time(),
                first_response=(float(ticket["first_at"]) - float(ticket.get("at") or ticket["first_at"]))
                if ticket.get("first_at") else None, responder_id=ticket.get("responder"),
                claimed_by=ticket.get("claimed"), closed_by=getattr(closer, "id", None), messages=count,
                transcript_id=link.rsplit("/", 1)[1] if link else None)
            self._open_cache.pop(guild.id, None)
            opener = guild.get_member(ticket.get("user") or 0)
            if opener is None and ticket.get("user") and hasattr(guild, "fetch_member"):
                with contextlib.suppress(discord.HTTPException):
                    opener = await guild.fetch_member(int(ticket["user"]))
            if opener is not None and page:
                dm = embed(f"Your ticket in {guild.name} was closed", (reason or "Thanks for reaching out.") +
                           ("\nThe whole conversation is below, and behind **View transcript**." if link else ""), OK)
                rate = bool(config.get("ratings", True))
                if rate:
                    dm.add_field(name="How did we do?", value="Rate this ticket from 1 to 5 stars.", inline=False)
                view = rating_view(guild.id, number, link) if rate else link_view(link)
                with contextlib.suppress(discord.HTTPException, AttributeError):
                    await opener.send(embed=dm, view=view or discord.utils.MISSING,
                                      files=self.transcript_files(number, text, None if link else page))
                    saved = True
            delete = not keeps_closed(config) and (saved or not page)
            tickets = dict(config.get("open") or {})
            tickets.pop(str(thread.id), None)
            if is_thread(thread):
                self.bot.storage.update_config(guild.id, CONFIG, open=tickets)
                closed = embed("🔒 Ticket closed", f"Closed by {closer.mention}" + (f": {reason}" if reason else ".")
                               + (f"\nThis ticket is deleted <t:{int(time.time() + self.delete_after)}:R>."
                                  if delete else ""), DANGER)
                with contextlib.suppress(discord.HTTPException):
                    await thread.send(embed=closed)
                if delete:
                    self._later(self._delete_thread(thread, closer))
                    return "Closed. The ticket is deleted in a few seconds."
                with contextlib.suppress(discord.HTTPException):
                    await thread.edit(archived=True, locked=True, reason=f"Ticket closed by {closer}")
                return "Closed."
            done = dict(config.get("closed") or {})
            done[str(thread.id)] = {**ticket, "closed_by": closer.id, "closed_at": time.time(), "reason": reason,
                                    "transcript": link}
            self.bot.storage.update_config(guild.id, CONFIG, open=tickets, closed=done)
            if opener is not None:                       # the member leaves the channel; staff keep it
                with contextlib.suppress(discord.HTTPException):
                    await thread.set_permissions(opener, overwrite=None, reason=f"Ticket closed by {closer}")
            if not delete:
                with contextlib.suppress(discord.HTTPException):
                    await thread.edit(name=re.sub(r"^[a-z]+-", "closed-", thread.name, count=1)[:100],
                                      reason=f"Ticket closed by {closer}")
            note = ("" if delete or keeps_closed(config) else
                    "⚠️ Not deleted: the transcript couldn't be saved anywhere (no log channel, and the member's DMs "
                    "are closed). Delete it when you're done.")
            with contextlib.suppress(discord.HTTPException):
                await thread.send(view=closed_card(self, int(ticket.get("n") or 0), closer, reason,
                                                   self.delete_after if delete else None, note),
                                  allowed_mentions=discord.AllowedMentions.none())
            if delete:
                self._later(self.delete_ticket(thread, closer, delay=self.delete_after))
                return "Closed. The ticket is deleted in a few seconds."
            return "Closed."
        finally:
            self.closing.discard(thread.id)

    async def reopen(self, channel, staff_member) -> str:
        config, ticket = self.closed_of(channel)
        if ticket is None:
            return "This ticket isn't closed."
        guild = channel.guild
        done = dict(config.get("closed") or {})
        done.pop(str(channel.id), None)
        tickets = dict(config.get("open") or {})
        tickets[str(channel.id)] = {k: v for k, v in ticket.items()
                                    if k not in ("closed_by", "closed_at", "reason", "warned")}
        tickets[str(channel.id)]["last_at"] = time.time()
        self._open_cache.pop(guild.id, None)
        self.bot.storage.update_config(guild.id, CONFIG, open=tickets, closed=done)
        opener = guild.get_member(ticket.get("user") or 0)
        if opener is not None:
            with contextlib.suppress(discord.HTTPException):
                await channel.set_permissions(opener, overwrite=member_overwrite(), reason=f"Reopened by {staff_member}")
        prefix = KINDS.get(ticket.get("kind") or "support", KINDS["support"])[6]
        with contextlib.suppress(discord.HTTPException):
            await channel.edit(name=re.sub(r"^closed-", f"{prefix}-", channel.name, count=1)[:100])
        with contextlib.suppress(discord.HTTPException):
            await channel.send(embed=embed("🔓 Ticket reopened", f"By {staff_member.mention}. "
                                           + (f"{opener.mention} can see it again." if opener else ""), OK),
                               allowed_mentions=discord.AllowedMentions(users=True))
        return "Reopened."

    async def delete_ticket(self, channel, staff_member, delay: float = 0) -> str:
        if delay:
            await asyncio.sleep(delay)
        config, ticket = self.closed_of(channel)          # checked after the countdown: Reopen stops it
        if ticket is None:
            return "Only closed tickets can be deleted."
        done = dict(config.get("closed") or {})
        done.pop(str(channel.id), None)
        self.bot.storage.update_config(channel.guild.id, CONFIG, closed=done)
        with contextlib.suppress(discord.HTTPException):
            await channel.delete(reason=f"Ticket deleted by {staff_member}")
        return "Deleted."

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel) -> None:
        config = self.config(channel.guild.id)
        tickets, done = dict(config.get("open") or {}), dict(config.get("closed") or {})
        gone = tickets.pop(str(channel.id), None) is not None
        gone = done.pop(str(channel.id), None) is not None or gone
        if gone:
            self.bot.storage.update_config(channel.guild.id, CONFIG, open=tickets, closed=done)

    @commands.Cog.listener()
    async def on_raw_thread_delete(self, payload) -> None:
        config = self.config(payload.guild_id)
        tickets = dict(config.get("open") or {})
        if tickets.pop(str(payload.thread_id), None) is not None:
            self.bot.storage.update_config(payload.guild_id, CONFIG, open=tickets)

    # Commands

    @commands.hybrid_group(name="ticket", aliases=["tickets"], fallback="open", case_insensitive=True,
                           description="Open a private support ticket")
    @app_commands.describe(topic="What you need help with (optional)")
    @app_commands.guild_only()
    @commands.guild_only()
    async def ticket(self, ctx: commands.Context, *, topic: str = "") -> None:
        if not self.config(ctx.guild.id).get("channel"):
            await ctx.reply(embed=embed("🎫 Tickets", self.help_text(self.p(ctx))), ephemeral=True)
            return
        ok, text = await self.open_ticket(ctx.guild, ctx.author, topic)
        await ctx.reply(embed=embed("Ticket opened 🎫", text, OK) if ok else problem("No ticket", text), ephemeral=True)

    def help_text(self, p: str) -> str:
        return (f"Press a button on the ticket panel, or run `{p}ticket` (a topic is optional).\n"
                f"In a ticket: `{p}ticket close [reason]`, `{p}ticket add @member`, `{p}ticket remove @member`.\n"
                f"Staff: `{p}ticket claim`, `{p}ticket unclaim`, `{p}ticket rename <name>`, `{p}ticket reopen`, "
f"`{p}ticket delete`, `{p}ticket closerequest`, `{p}ticket stats`.\n"
                f"Admins: `{p}ticket setup #channel @staff #logs`, `{p}ticket staff @role @role`, "
                f"`{p}ticket panel title|text|colour|image`, "
                f"`{p}ticket settings`, "
                f"`{p}ticket autoclose 24|off`, `{p}ticket ratings on|off`, `{p}ticket autodelete on|off`, "
                f"`{p}ticket mode channels|threads`, `{p}ticket off`.")

    @ticket.command(name="setup", description="Post the ticket panel and pick who handles tickets")
    @app_commands.describe(channel="Where the panel goes",
                           staff="The role that handles tickets", logs="Where closed-ticket transcripts go")
    @moderator("manage_guild")
    async def ticket_setup(self, ctx: commands.Context, channel: discord.TextChannel,
                           staff: Optional[discord.Role] = None, logs: Optional[discord.TextChannel] = None) -> None:
        perms = channel.permissions_for(ctx.guild.me)
        mine = ctx.guild.me.guild_permissions
        needs = [("Send Messages", perms.send_messages), ("Embed Links", perms.embed_links)]
        if uses_threads(self.config(ctx.guild.id)):
            needs += [("Create Private Threads", perms.create_private_threads),
                      ("Send Messages in Threads", perms.send_messages_in_threads), ("Manage Threads", perms.manage_threads)]
        else:
            needs += [("Manage Channels", mine.manage_channels or mine.administrator),
                      ("Manage Roles", mine.manage_roles or mine.administrator)]
        missing = [name for name, ok in needs if not ok]
        if missing:
            await ctx.reply(embed=problem("SYKE needs more permissions",
                                          f"Give SYKE {', '.join(f'**{m}**' for m in missing)} in {channel.mention}."),
                            ephemeral=True)
            return
        change = {"channel": channel.id, "log": logs.id if logs else None}
        if staff is not None:
            change.update(staff=None, staff_roles=[staff.id])
        config = self.bot.storage.update_config(ctx.guild.id, CONFIG, **change)
        try:
            await self.repost_panel(ctx.guild, fresh=True)
        except discord.HTTPException:
            await ctx.reply(embed=problem("Couldn't post the panel", f"Check SYKE can post in {channel.mention}."),
                            ephemeral=True)
            return
        body = f"Panel posted in {channel.mention}. Members press a button and the ticket opens right away. " + (
            "Tickets open as private threads there." if uses_threads(config)
            else f"Each ticket gets its own private channel in **{CATEGORY_NAME}**.")
        roles = staff_roles(ctx.guild, config)
        body += (f"\nTicket roles (see and get pinged for every ticket): {' '.join(r.mention for r in roles)}"
                 f"\nAdd more with `{self.p(ctx)}ticket staff @role @role`." if roles else
                 f"\nNo ticket roles yet: pick them with `{self.p(ctx)}ticket staff @role @role`.")
        body += f"\nTranscripts go to {logs.mention}" if logs else "\nNo log channel: transcripts only go to the member."
        await ctx.reply(embed=embed("Tickets on 🎫", body, OK), ephemeral=True)

    @ticket.command(name="panel", description="Restyle the ticket panel: title, text, colour or banner")
    @app_commands.describe(part="title, text, colour, image or reset (empty: post it again)", value="The new value")
    @moderator("manage_guild")
    async def ticket_panel(self, ctx: commands.Context, part: str = "", *, value: str = "") -> None:
        config = self.config(ctx.guild.id)
        channel = ctx.guild.get_channel(config.get("channel") or 0)
        if channel is None:
            await ctx.reply(embed=problem("Not set up", f"Run `{self.p(ctx)}ticket setup #channel` first."), ephemeral=True)
            return
        part, value, p = part.lower().strip(), value.strip(), self.p(ctx)
        if part in ("title", "text", "description", "colour", "color", "image", "banner", "reset"):
            off = value.lower() in ("", "off", "none", "default")
            if part == "title":
                change = {"title": None if off else value[:200]}
            elif part in ("text", "description"):
                change = {"text": None if off else value.replace("\\n", "\n")[:2000]}
            elif part in ("colour", "color"):
                colour = None if off else parse_hex(value)
                if not off and colour is None:
                    await ctx.reply(embed=problem("Not a colour", f"Use a hex colour: `{p}ticket panel colour #8b5cf6`."),
                                    ephemeral=True)
                    return
                change = {"colour": colour}
            elif part in ("image", "banner"):
                link = (ctx.message.attachments[0].url if getattr(ctx, "message", None) and ctx.message.attachments
                        else value)
                if not off and not re.fullmatch(r"https?://\S+", link or ""):
                    await ctx.reply(embed=problem("Not a picture", f"Attach one or give a link: "
                                                                   f"`{p}ticket panel image https://…`."), ephemeral=True)
                    return
                change = {"image": None if off and not link else link}
            else:
                change = {"title": None, "text": None, "colour": None, "image": None}
            self.bot.storage.update_config(ctx.guild.id, CONFIG, **change)
        elif part:
            await ctx.reply(embed=embed("🎫 Ticket panel", f"`{p}ticket panel title <text>` {DOT} `{p}ticket panel text "
                                        f"<text>` {DOT} `{p}ticket panel colour #hex` {DOT} `{p}ticket panel image "
                                        f"<link>` {DOT} `{p}ticket panel reset`. `off` puts one part back."),
                            ephemeral=True)
            return
        message = await self.repost_panel(ctx.guild)
        link = f"https://discord.com/channels/{ctx.guild.id}/{channel.id}/{getattr(message, 'id', '')}"
        await ctx.reply(embed=embed("Panel updated", f"[See it in {channel.mention}]({link})", OK), ephemeral=True)

    @ticket.command(name="settings", description="How tickets are set up here")
    @moderator("manage_guild")
    async def ticket_settings(self, ctx: commands.Context) -> None:
        config = self.config(ctx.guild.id)
        if not config.get("channel"):
            await ctx.reply(embed=embed("🎫 Tickets are off", f"Turn them on with `{self.p(ctx)}ticket setup #channel "
                                                             f"@staff #logs`."), ephemeral=True)
            return
        roles = staff_roles(ctx.guild, config)
        staff = " ".join(r.mention for r in roles) if roles else "none yet (admins only)"
        quiet = unpingable(ctx.guild, roles)
        if quiet:
            staff += f"\n⚠️ {' '.join(r.mention for r in quiet)} won't be pinged: make them mentionable, or give SYKE " \
                     "**Mention @everyone, @here and All Roles**."
        logs = f"<#{config['log']}>" if config.get("log") else "DM only"
        where = ("private threads in the panel's channel" if uses_threads(config) else
                 f"private channels in <#{config['category']}>" if config.get("category") else
                 f"private channels in {CATEGORY_NAME} (made with the first ticket)")
        lines = [f"**Panel:** <#{config['channel']}>", f"**Tickets open as:** {where}", f"**Ticket roles:** {staff}",
                 f"**Transcripts:** {logs}", f"**Open now:** {len(config.get('open') or {})}",
                 "**Closed tickets:** " + ("kept for staff" if keeps_closed(config) else
                                           f"deleted {self.delete_after}s after closing"),
                 f"**Closed, waiting to be deleted:** {len(config.get('closed') or {})}",
                 f"**Tickets so far:** {config.get('counter') or 0}"]
        await ctx.reply(embed=embed("🎫 Tickets", "\n".join(lines)), ephemeral=True)

    @ticket.command(name="type", aliases=["kind", "types"], description="Turn a ticket type on or off")
    @app_commands.describe(kind="support, verify or nsfw", setting="on / off, or the role Approve gives (@role)",
                           extra="verify: role taken away on approval · nsfw: an under-18 role that can't apply")
    @moderator("manage_guild")
    async def ticket_type(self, ctx: commands.Context, kind: str = "", setting: str = "",
                          extra: Optional[discord.Role] = None) -> None:
        config = self.config(ctx.guild.id)
        kind, setting = kind.lower().strip(), setting.strip()
        if kind not in KINDS:
            on = ", ".join(kinds_on(config)) or "none"
            await ctx.reply(embed=embed("🎫 Ticket types", f"On here: **{on}**\n\n"
                                        f"`{self.p(ctx)}ticket type verify @Verified [@Unverified]`\n"
                                        f"`{self.p(ctx)}ticket type nsfw @NSFW [@-18]`\n"
                                        f"`{self.p(ctx)}ticket type support on|off` · `ticket type <type> off`"),
                            ephemeral=True)
            return
        kinds = {k: dict(v) for k, v in (config.get("kinds") or {"support": {"on": True}}).items()}
        if setting.lower() == "off":
            kinds.setdefault(kind, {})["on"] = False
            said = f"**{kind}** tickets are off."
        elif kind == "support":
            kinds.setdefault("support", {})["on"] = True
            said = "**Support** tickets are on."
        else:
            role = None
            if setting and setting.lower() != "on":
                with contextlib.suppress(commands.BadArgument):
                    role = await commands.RoleConverter().convert(ctx, setting)
            role = role or ctx.guild.get_role(kind_role(config, kind) or 0)
            if role is None:
                await ctx.reply(embed=problem("Which role?", f"Approve gives a role: `{self.p(ctx)}ticket type "
                                                             f"{kind} @role`."), ephemeral=True)
                return
            entry = {**kinds.get(kind, {}), "on": True, "role": role.id}
            if kind == "verify" and extra is not None:
                entry["remove"] = extra.id
            if kind == "nsfw" and extra is not None:
                entry["block"] = [extra.id]
            kinds[kind] = entry
            said = f"**{kind}** tickets are on. Approve gives {role.mention}" + (
                f" and takes {extra.mention}." if kind == "verify" and extra else
                f"; {extra.mention} can't apply." if extra else ".")
        if not any(v.get("on") for v in kinds.values()):
            kinds["support"] = {"on": True}
        self.bot.storage.update_config(ctx.guild.id, CONFIG, kinds=kinds)
        updated = False
        with contextlib.suppress(discord.HTTPException):
            updated = await self.repost_panel(ctx.guild) is not None
        await ctx.reply(embed=embed("🎫 Saved", said + ("\nThe panel shows it now." if updated else ""), OK),
                        ephemeral=True)

    @ticket.command(name="off", description="Switch tickets off (open tickets stay until closed)")
    @moderator("manage_guild")
    async def ticket_off(self, ctx: commands.Context) -> None:
        config = self.config(ctx.guild.id)
        channel = ctx.guild.get_channel(config.get("channel") or 0)
        if channel is not None and config.get("panel"):
            with contextlib.suppress(discord.HTTPException):
                await channel.get_partial_message(config["panel"]).delete()
        self.bot.storage.update_config(ctx.guild.id, CONFIG, channel=None, panel=None)
        await ctx.reply(embed=embed("Tickets off", "The panel is gone. Open tickets can still be closed.", WARN),
                        ephemeral=True)

    @ticket.command(name="close", description="Close this ticket and save a transcript")
    @app_commands.describe(reason="Why it's being closed")
    @app_commands.guild_only()
    @commands.guild_only()
    async def ticket_close(self, ctx: commands.Context, *, reason: str = "") -> None:
        problem_text = self.can_close(ctx.channel, ctx.author)
        if problem_text:
            await ctx.reply(problem_text, ephemeral=True)
            return
        if ctx.interaction:
            await ctx.reply("Closing… saving the transcript.", ephemeral=True)
        await self.close_ticket(ctx.channel, ctx.author, reason[:1000] or None)

    @ticket.command(name="claim", description="Take this ticket (staff)")
    @app_commands.guild_only()
    @commands.guild_only()
    async def ticket_claim(self, ctx: commands.Context) -> None:
        await ctx.reply(await self.claim(ctx.channel, ctx.author))

    async def _staff_in_ticket(self, ctx) -> tuple[dict, dict | None]:
        config, ticket = self.ticket_of(ctx.channel)
        if ticket is None:
            await ctx.reply("Use this inside an open ticket.", ephemeral=True)
            return config, None
        if not (is_staff(ctx.author, config) or ticket.get("user") == ctx.author.id):
            await ctx.reply("Only the ticket's owner or staff can do that.", ephemeral=True)
            return config, None
        return config, ticket

    @ticket.command(name="add", description="Add someone to this ticket")
    @app_commands.describe(member="Who to add")
    @app_commands.guild_only()
    @commands.guild_only()
    async def ticket_add(self, ctx: commands.Context, member: discord.Member) -> None:
        _, ticket = await self._staff_in_ticket(ctx)
        if ticket is None:
            return
        try:
            if is_thread(ctx.channel):
                await ctx.channel.add_user(member)
            else:
                await ctx.channel.set_permissions(member, overwrite=member_overwrite(), reason=f"Added by {ctx.author}")
        except discord.HTTPException:
            await ctx.reply("Couldn't add them. SYKE needs Manage Channels and Manage Roles.", ephemeral=True)
            return
        await ctx.reply(f"Added {member.mention} to the ticket.")

    @ticket.command(name="remove", description="Remove someone from this ticket")
    @app_commands.describe(member="Who to remove")
    @app_commands.guild_only()
    @commands.guild_only()
    async def ticket_remove(self, ctx: commands.Context, member: discord.Member) -> None:
        _, ticket = await self._staff_in_ticket(ctx)
        if ticket is None:
            return
        if member.id == ticket.get("user"):
            await ctx.reply("That's the person the ticket is for. Close it instead.", ephemeral=True)
            return
        try:
            if is_thread(ctx.channel):
                await ctx.channel.remove_user(member)
            else:
                await ctx.channel.set_permissions(member, overwrite=None, reason=f"Removed by {ctx.author}")
        except discord.HTTPException:
            await ctx.reply("Couldn't remove them. SYKE needs Manage Channels and Manage Roles.", ephemeral=True)
            return
        await ctx.reply(f"Removed {member.mention} from the ticket.")

    @ticket.command(name="rename", description="Rename this ticket (staff)")
    @app_commands.describe(name="The new name")
    @app_commands.guild_only()
    @commands.guild_only()
    async def ticket_rename(self, ctx: commands.Context, *, name: str) -> None:
        config, ticket = self.ticket_of(ctx.channel)
        if ticket is None or not is_staff(ctx.author, config):
            await ctx.reply("Staff can rename open tickets, from inside the ticket.", ephemeral=True)
            return
        slug = re.sub(r"[^a-z0-9_-]+", "-", name.lower()).strip("-")[:60] or "ticket"
        clean = f"{ticket.get('n', 0):04d}-{slug}"[:100] if is_thread(ctx.channel) else \
            f"ticket-{ticket.get('n', 0):04d}-{slug}"[:100]
        with contextlib.suppress(discord.HTTPException):
            await ctx.channel.edit(name=clean)
        await ctx.reply(f"Renamed to **{clean}**.")

    @ticket.command(name="unclaim", description="Give this ticket back (staff)")
    @app_commands.guild_only()
    @commands.guild_only()
    async def ticket_unclaim(self, ctx: commands.Context) -> None:
        config, ticket = self.ticket_of(ctx.channel)
        if ticket is None or not is_staff(ctx.author, config):
            await ctx.reply("Staff can unclaim open tickets, from inside the ticket.", ephemeral=True)
            return
        tickets = dict(config.get("open") or {})
        tickets[str(ctx.channel.id)] = {**ticket, "claimed": None}
        self.bot.storage.update_config(ctx.guild.id, CONFIG, open=tickets)
        await ctx.reply("Unclaimed. Any staff member can take it now.")

    @ticket.command(name="reopen", description="Reopen this closed ticket (staff)")
    @app_commands.guild_only()
    @commands.guild_only()
    async def ticket_reopen(self, ctx: commands.Context) -> None:
        config, ticket = self.closed_of(ctx.channel)
        if ticket is None or not is_staff(ctx.author, config):
            await ctx.reply("Staff can reopen closed tickets, from inside the ticket.", ephemeral=True)
            return
        await ctx.reply(await self.reopen(ctx.channel, ctx.author), ephemeral=True)

    @ticket.command(name="delete", description="Delete this closed ticket (staff)")
    @app_commands.guild_only()
    @commands.guild_only()
    async def ticket_delete(self, ctx: commands.Context) -> None:
        config, ticket = self.closed_of(ctx.channel)
        if ticket is None or not is_staff(ctx.author, config):
            await ctx.reply("Staff can delete closed tickets, from inside the ticket. Close it first.", ephemeral=True)
            return
        await ctx.reply("⛔ Deleting this ticket in 5 seconds…")
        await self.delete_ticket(ctx.channel, ctx.author, delay=5)

    @ticket.command(name="staff", aliases=["roles", "team"], description="Pick the roles that handle tickets")
    @app_commands.describe(roles="The roles that see every ticket and get pinged, or off")
    @moderator("manage_guild")
    async def ticket_staff(self, ctx: commands.Context, *, roles: str = "") -> None:
        p, said = self.p(ctx), roles.strip()
        roles = pick_roles(ctx.guild, said)
        if not roles and said.lower() in ("off", "none", "clear"):
            self.bot.storage.update_config(ctx.guild.id, CONFIG, staff=None, staff_roles=[])
            await ctx.reply(embed=embed("🎫 Saved", "No ticket roles: only admins see tickets now.", OK), ephemeral=True)
            return
        if not roles:
            current = staff_roles(ctx.guild, self.config(ctx.guild.id))
            await ctx.reply(embed=embed("🎫 Ticket roles", (" ".join(r.mention for r in current) or "None yet.") +
                                        f"\n\n`{p}ticket staff @Mods @Support` sets them: each sees every ticket and "
                                        f"is pinged when one opens. `{p}ticket staff off` clears them."), ephemeral=True)
            return
        self.bot.storage.update_config(ctx.guild.id, CONFIG, staff=None, staff_roles=[r.id for r in roles][:10])
        body = (f"{' '.join(r.mention for r in roles[:10])} now see every new ticket and get pinged when one opens. "
                "Tickets already open keep who could see them.")
        quiet = unpingable(ctx.guild, roles)
        if quiet:
            body += (f"\n⚠️ {' '.join(r.mention for r in quiet)} won't be pinged: make them mentionable, or give SYKE "
                     "**Mention @everyone, @here and All Roles**.")
        await ctx.reply(embed=embed("🎫 Saved", body, OK), ephemeral=True,
                        allowed_mentions=discord.AllowedMentions.none())

    @ticket.command(name="closerequest", aliases=["cr", "askclose"],
                    description="Ask the member to confirm their ticket is sorted (staff)")
    @app_commands.describe(reason="Why it looks done")
    @app_commands.guild_only()
    @commands.guild_only()
    async def ticket_closerequest(self, ctx: commands.Context, *, reason: str = "") -> None:
        config, ticket = self.ticket_of(ctx.channel)
        if ticket is None or not is_staff(ctx.author, config):
            await ctx.reply("Staff can send a close request from inside an open ticket.", ephemeral=True)
            return
        view = discord.ui.View(timeout=None)
        view.add_item(_button("Yes, close it", "✅", discord.ButtonStyle.success, CR_CLOSE_ID,
                              lambda cog, i: close_request_clicked(cog, i, True), self))
        view.add_item(_button("Keep it open", "💬", discord.ButtonStyle.secondary, CR_KEEP_ID,
                              lambda cog, i: close_request_clicked(cog, i, False), self))
        body = (f"{ctx.author.mention} thinks this is sorted" + (f": {reason[:300]}" if reason else ".")
                + "\nPress **Yes, close it** if you're all set, or **Keep it open** if you still need help.")
        await ctx.send(f"<@{ticket.get('user')}>", embed=embed("Can we close this ticket?", body, BRAND), view=view,
                       allowed_mentions=discord.AllowedMentions(users=True))

    @ticket.command(name="autoclose", description="Close tickets nobody has written in for a while")
    @app_commands.describe(hours="12, 24, 48, 72 or 168 hours, or off")
    @moderator("manage_guild")
    async def ticket_autoclose(self, ctx: commands.Context, hours: str = "") -> None:
        text = hours.lower().strip().rstrip("h")
        if text in ("off", "0", "no"):
            value = 0
        elif text.isdigit():
            value = min((c for c in AUTOCLOSE_CHOICES if c), key=lambda c: abs(c - int(text)))
        else:
            now = int(self.config(ctx.guild.id).get("autoclose") or 0)
            await ctx.reply(embed=embed("⏰ Auto-close", (f"Quiet tickets close after **{now} hours**." if now else
                                        "Quiet tickets stay open.") + f"\n`{self.p(ctx)}ticket autoclose 24` or "
                                        f"`off`. SYKE warns an hour before closing; any reply keeps it open."),
                            ephemeral=True)
            return
        self.bot.storage.update_config(ctx.guild.id, CONFIG, autoclose=value)
        await ctx.reply(embed=embed("⏰ Saved", f"Tickets with no messages for **{value} hours** get a warning, then "
                                    "close an hour later." if value else "Quiet tickets stay open.", OK),
                        ephemeral=True)

    @ticket.command(name="ratings", description="Ask members to rate their ticket when it closes")
    @app_commands.describe(setting="on or off")
    @moderator("manage_guild")
    async def ticket_ratings(self, ctx: commands.Context, setting: str = "") -> None:
        if setting.lower() not in ("on", "off"):
            now = "on" if self.config(ctx.guild.id).get("ratings", True) else "off"
            await ctx.reply(embed=embed("⭐ Ratings", f"Ratings are **{now}**. Members get 1-5 stars in the closing DM;"
                                        f" ratings show in the log channel and `{self.p(ctx)}ticket stats`."),
                            ephemeral=True)
            return
        self.bot.storage.update_config(ctx.guild.id, CONFIG, ratings=setting.lower() == "on")
        await ctx.reply(embed=embed("⭐ Saved", f"Ratings are {setting.lower()}.", OK), ephemeral=True)

    @ticket.command(name="stats", aliases=["leaderboard"], description="How staff handle tickets (30 days)")
    @app_commands.guild_only()
    @commands.guild_only()
    async def ticket_stats(self, ctx: commands.Context, days: int = 30) -> None:
        config = self.config(ctx.guild.id)
        if not is_staff(ctx.author, config):
            await ctx.reply("Ticket stats are for staff.", ephemeral=True)
            return
        days = max(1, min(days, 365))
        report = staff_report(self.bot.storage.ticket_rows(ctx.guild.id, time.time() - days * 86400))
        if not report["closed"]:
            await ctx.reply(embed=embed("📊 Ticket stats", f"No tickets closed in the last {days} days."),
                            ephemeral=True)
            return
        lines = [f"**{report['closed']}** closed {DOT} first reply in **{duration(report['first_response'])}** "
                 "(median)" if report["first_response"] else f"**{report['closed']}** closed",
                 (f"Rated **{report['rating']:.1f}★** from {report['ratings']} rating(s)" if report["rating"]
                  else "No ratings yet"), ""]
        for row in report["staff"][:10]:
            bits = [f"{row['handled']} handled"]
            if row["first_response"]:
                bits.append(f"replies in {duration(row['first_response'])}")
            if row["rating"]:
                bits.append(f"{row['rating']:.1f}★")
            lines.append(f"<@{row['id']}> {DOT} " + f" {DOT} ".join(bits))
        await ctx.reply(embed=embed(f"📊 Tickets, last {days} days", "\n".join(lines)), ephemeral=True,
                        allowed_mentions=discord.AllowedMentions.none())

    @ticket.command(name="autodelete", aliases=["keep"], description="Delete tickets when they're closed, or keep them")
    @app_commands.describe(setting="on: delete closed tickets (default) · off: keep them for staff to review")
    @moderator("manage_guild")
    async def ticket_autodelete(self, ctx: commands.Context, setting: str = "") -> None:
        setting = setting.lower().strip()
        if setting not in ("on", "off", "yes", "no", "true", "false"):
            now = "kept until staff delete them" if keeps_closed(self.config(ctx.guild.id)) else \
                f"deleted {self.delete_after} seconds after closing"
            await ctx.reply(embed=embed("🎫 Closed tickets", f"Right now they're **{now}**. The transcript is always "
                                        f"saved first.\n`{self.p(ctx)}ticket autodelete on` or `off`"), ephemeral=True)
            return
        keep = setting in ("off", "no", "false")
        self.bot.storage.update_config(ctx.guild.id, CONFIG, keep=keep)
        await ctx.reply(embed=embed("🎫 Saved", "Closed tickets stay, with **Reopen** and **Delete** buttons for staff."
                                    if keep else f"Closed tickets are deleted {self.delete_after} seconds after closing, "
                                    "once the transcript is saved. **Reopen** during the countdown keeps one.", OK),
                        ephemeral=True)

    @ticket.command(name="mode", description="Open tickets as private channels (default) or private threads")
    @app_commands.describe(mode="channels or threads")
    @moderator("manage_guild")
    async def ticket_mode(self, ctx: commands.Context, mode: str = "") -> None:
        mode = mode.lower().strip()
        if mode not in ("channels", "channel", "threads", "thread"):
            now = "private threads" if uses_threads(self.config(ctx.guild.id)) else "private channels"
            await ctx.reply(embed=embed("🎫 Ticket mode", f"New tickets open as **{now}**.\n"
                                        f"`{self.p(ctx)}ticket mode channels` or `{self.p(ctx)}ticket mode threads`"),
                            ephemeral=True)
            return
        threads = mode.startswith("thread")
        self.bot.storage.update_config(ctx.guild.id, CONFIG, mode="threads" if threads else "channels")
        await ctx.reply(embed=embed("🎫 Saved", "New tickets open as **private threads** in the panel's channel."
                                    if threads else f"New tickets open as **private channels** in {CATEGORY_NAME}.",
                                    OK), ephemeral=True)
