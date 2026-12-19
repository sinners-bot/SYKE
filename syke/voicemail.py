"""Voicemail for AFK: leave someone a message while they're away, like a real answering machine.

* When someone pings an AFK person, SYKE's "💤 Ada is AFK" card has a **📞 Leave a message** button. It opens a
  box ("after the beep…") and the message goes into Ada's voicemail. `voicemail @Ada <message>` does the same.
* When Ada comes back, the welcome-back card says how many new messages and missed calls (pings) she has, with
  **▶️ Play messages**, which shows them only to her.
* `voicemail` is your inbox any time: new messages first, then saved ones, with Delete all.

Messages are kept per server (up to 30 each, 500 characters, 3 per caller per AFK). The buttons are dynamic
items, so they still work after SYKE restarts. Blacklisted people can't leave messages.
"""

from __future__ import annotations

import re
import time

import discord

from . import blacklist
from .style import BRAND, DOT, OK, controls, line, panel, subtext, text

AFK_KEY = "afk"
INBOX_KEY = "voicemail"
MAX_LENGTH = 500
MAX_INBOX = 30
PER_CALLER = 3
PER_PAGE = 5


# --- storage ----------------------------------------------------------------------------------------------------

def inbox(storage, guild_id: int, user_id: int) -> list[dict]:
    return list((storage.get_config(guild_id, INBOX_KEY) or {}).get(str(user_id)) or [])


def save_inbox(storage, guild_id: int, user_id: int, messages: list[dict]) -> None:
    data = dict(storage.get_config(guild_id, INBOX_KEY) or {})
    if messages:
        data[str(user_id)] = messages[-MAX_INBOX:]
    else:
        data.pop(str(user_id), None)
    storage.set_config(guild_id, INBOX_KEY, data)


def new_count(storage, guild_id: int, user_id: int) -> int:
    return sum(1 for m in inbox(storage, guild_id, user_id) if not m.get("heard"))


def away_entry(storage, guild_id: int, user_id: int) -> dict | None:
    return (storage.get_config(guild_id, AFK_KEY) or {}).get(str(user_id))


def leave(storage, guild_id: int, to_id: int, caller, words: str) -> tuple[bool, str]:
    """Record a voicemail. Returns (ok, what to tell the caller)."""
    words = discord.utils.escape_mentions(" ".join((words or "").split()))[:MAX_LENGTH].strip()
    if not words:
        return False, "Say something after the beep."
    if blacklist.is_blocked(caller):
        return False, "You can't leave messages."
    if getattr(caller, "id", None) == to_id:
        return False, "You can't leave yourself a voicemail."
    entry = away_entry(storage, guild_id, to_id)
    if entry is None:
        return False, "They're not away any more, so just tell them."
    since = float(entry.get("since") or 0)
    messages = inbox(storage, guild_id, to_id)
    mine = [m for m in messages if m.get("from") == caller.id and m.get("at", 0) >= since]
    if len(mine) >= PER_CALLER:
        return False, f"You've already left {PER_CALLER} messages. Let them catch up first."
    messages.append({"from": caller.id, "name": getattr(caller, "display_name", "someone")[:40], "text": words,
                     "at": time.time(), "heard": False})
    save_inbox(storage, guild_id, to_id, messages)
    return True, "📼 *beep* — message saved. They'll get it when they're back."


# --- cards ------------------------------------------------------------------------------------------------------

class LeaveButton(discord.ui.DynamicItem[discord.ui.Button], template=r"syke:vmail:(?P<gid>\d+):(?P<uid>\d+)"):
    """📞 Leave a message (on the AFK notice)."""

    def __init__(self, guild_id: int, user_id: int) -> None:
        self.guild_id, self.user_id = guild_id, user_id
        super().__init__(discord.ui.Button(label="Leave a message", emoji="📞", style=discord.ButtonStyle.primary,
                                           custom_id=f"syke:vmail:{guild_id}:{user_id}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match: re.Match):
        return cls(int(match["gid"]), int(match["uid"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        storage = interaction.client.storage
        if interaction.user.id == self.user_id:
            await interaction.response.send_message("That's your own voicemail. 😅", ephemeral=True)
            return
        if away_entry(storage, self.guild_id, self.user_id) is None:
            await interaction.response.send_message("They're back now, so just tell them.", ephemeral=True)
            return
        member = interaction.guild.get_member(self.user_id) if interaction.guild else None
        name = (getattr(member, "display_name", None) or "their").removeprefix("[AFK] ")
        await interaction.response.send_modal(LeaveForm(self.guild_id, self.user_id, name))


class LeaveForm(discord.ui.Modal):
    def __init__(self, guild_id: int, user_id: int, name: str) -> None:
        super().__init__(title=f"📞 {name}'s voicemail"[:45], timeout=600)
        self.guild_id, self.user_id = guild_id, user_id
        self.words = discord.ui.TextInput(label="Leave a message after the beep 📟", style=discord.TextStyle.paragraph,
                                          max_length=MAX_LENGTH, placeholder="They'll hear it when they're back.")
        self.add_item(self.words)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        _, said = leave(interaction.client.storage, self.guild_id, self.user_id, interaction.user, self.words.value)
        await interaction.response.send_message(said, ephemeral=True)


class PlayButton(discord.ui.DynamicItem[discord.ui.Button], template=r"syke:vmplay:(?P<uid>\d+)"):
    """▶️ Play messages (on the welcome-back card) — only for the person they're for."""

    def __init__(self, user_id: int) -> None:
        self.user_id = user_id
        super().__init__(discord.ui.Button(label="Play messages", emoji="▶️", style=discord.ButtonStyle.success,
                                           custom_id=f"syke:vmplay:{user_id}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match: re.Match):
        return cls(int(match["uid"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("Those messages aren't for you. 👀", ephemeral=True)
            return
        player = Inbox(interaction.client.storage, interaction.guild.id, self.user_id)
        await interaction.response.send_message(view=player, ephemeral=True)


def notice_card(guild_id: int, member, entry: dict) -> discord.ui.LayoutView:
    """"💤 Ada is AFK" with the Leave a message button."""
    name = getattr(member, "display_name", "They").removeprefix("[AFK] ")
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(panel(
        text(f"## 💤 {discord.utils.escape_markdown(name)} is AFK\n{entry.get('reason') or 'AFK'} {DOT} since "
             f"<t:{int(entry.get('since', 0))}:R>"),
        line(),
        controls(LeaveButton(guild_id, member.id)),
        text(subtext("Your ping is saved as a missed call · leave a message and they'll hear it when they're back")),
        colour=BRAND))
    return view


def welcome_card(guild_id: int, member, away: str, pings: list, messages: int) -> discord.ui.LayoutView:
    """"👋 Welcome back" with new messages and missed calls."""
    head = [f"## 👋 Welcome back, {discord.utils.escape_markdown(member.display_name.removeprefix('[AFK] '))}",
            f"You were away **{away}**."]
    if messages:
        head.append(f"📬 You have **{messages} new message{'s' if messages != 1 else ''}**.")
    items = [text("\n".join(head))]
    if pings:
        lines = [f"📞 <@{uid}> {DOT} [jump](https://discord.com/channels/{guild_id}/{cid}/{mid}) {DOT} "
                 f"<t:{int(ts)}:R>" for uid, cid, mid, ts in pings[-10:]]
        more = f"\n-# …and {len(pings) - 10} more" if len(pings) > 10 else ""
        items += [line(), text(f"**{len(pings)} missed call{'s' if len(pings) != 1 else ''}**\n" + "\n".join(lines)
                               + more)]
    elif not messages:
        items.append(text(subtext("Nobody called.")))
    if messages:
        items += [line(), controls(PlayButton(member.id)),
                  text(subtext("Only you can play them · `voicemail` opens your inbox any time"))]
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(panel(*items, colour=OK))
    return view


class Inbox(discord.ui.LayoutView):
    """Your voicemail: new messages first, then saved. Opening it marks them heard."""

    def __init__(self, storage, guild_id: int, user_id: int) -> None:
        super().__init__(timeout=600)
        self.storage, self.guild_id, self.user_id = storage, guild_id, user_id
        self.page = 0
        messages = inbox(storage, guild_id, user_id)
        self.fresh = {i for i, m in enumerate(messages) if not m.get("heard")}
        if self.fresh:
            for m in messages:
                m["heard"] = True
            save_inbox(storage, guild_id, user_id, messages)
        self.render()

    def ordered(self) -> list[tuple[bool, dict]]:
        messages = inbox(self.storage, self.guild_id, self.user_id)
        new = [(True, m) for i, m in enumerate(messages) if i in self.fresh]
        old = [(False, m) for i, m in enumerate(messages) if i not in self.fresh]
        return list(reversed(new)) + list(reversed(old))

    def render(self) -> None:
        self.clear_items()
        rows = self.ordered()
        pages = max(1, -(-len(rows) // PER_PAGE))
        self.page = max(0, min(self.page, pages - 1))
        new = sum(1 for fresh, _ in rows if fresh)
        title = "## 📬 Voicemail"
        summary = (f"**{new} new** {DOT} {len(rows) - new} saved" if rows else "No messages. 📭")
        items = [text(f"{title}\n{summary}")]
        shown = rows[self.page * PER_PAGE:(self.page + 1) * PER_PAGE]
        if shown:
            blocks = []
            for fresh, m in shown:
                badge = "🆕 " if fresh else ""
                words = "\n> ".join(discord.utils.escape_markdown(m.get("text", "")).split("\n"))
                blocks.append(f"{badge}**{discord.utils.escape_markdown(m.get('name') or 'Someone')}** {DOT} "
                              f"<t:{int(m.get('at', 0))}:R>\n> {words}")
            items += [line(), text("\n\n".join(blocks))]
        buttons = []
        if pages > 1:
            back = discord.ui.Button(emoji="◀️", style=discord.ButtonStyle.secondary)
            nxt = discord.ui.Button(emoji="▶️", style=discord.ButtonStyle.secondary)
            back.callback, nxt.callback = self._back, self._next
            buttons += [back, nxt]
        if rows:
            wipe = discord.ui.Button(label="Delete all", emoji="🗑️", style=discord.ButtonStyle.danger)
            wipe.callback = self._wipe
            buttons.append(wipe)
        if pages > 1:
            items.append(text(subtext(f"Page {self.page + 1} of {pages}")))
        if buttons:
            items += [line(), controls(*buttons)]
        self.add_item(panel(*items, colour=BRAND))

    async def _back(self, interaction: discord.Interaction) -> None:
        self.page -= 1
        self.render()
        await interaction.response.edit_message(view=self)

    async def _next(self, interaction: discord.Interaction) -> None:
        self.page += 1
        self.render()
        await interaction.response.edit_message(view=self)

    async def _wipe(self, interaction: discord.Interaction) -> None:
        save_inbox(self.storage, self.guild_id, self.user_id, [])
        self.fresh = set()
        self.render()
        await interaction.response.edit_message(view=self)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.user_id
