"""`servers`: every server SYKE is in, for SYKE's owners — with IDs, search, and a page per server.

The list shows each server's name, ID, members and when SYKE joined, biggest first, ten to a page. Search by
name or ID (`servers chill`, or the Search button). Opening a server shows its details with **Copy ID** (sends
the bare ID on its own, easy to copy on a phone) and **Blacklist** (asks first; SYKE then tells the server why
and leaves).
"""

from __future__ import annotations

import contextlib

import discord

from .style import BRAND, DANGER, DOT, controls, line, panel, subtext, text

PER_PAGE = 10


def find(guilds, query: str = "") -> list:
    """Servers matching a name fragment or ID (all of them when the query is empty), biggest first."""
    q = (query or "").strip().lower()
    hits = [g for g in guilds if not q or q in (g.name or "").lower() or q == str(g.id) or (q.isdigit() and
                                                                                         q in str(g.id))]
    return sorted(hits, key=lambda g: g.member_count or 0, reverse=True)


def _when(moment, style: str = "d") -> str:
    return f"<t:{int(moment.timestamp())}:{style}>" if moment is not None else "?"


class SearchForm(discord.ui.Modal):
    def __init__(self, menu: "ServersMenu") -> None:
        super().__init__(title="Find a server", timeout=300)
        self.menu = menu
        self.query = discord.ui.TextInput(label="Name or ID", placeholder="e.g. chill, or 1269553296054685706",
                                          max_length=40, required=False)
        self.add_item(self.query)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        self.menu.query, self.menu.page, self.menu.opened = self.query.value.strip(), 0, None
        await self.menu.show(interaction)


class ServersMenu(discord.ui.LayoutView):
    def __init__(self, bot, author_id: int, query: str = "") -> None:
        super().__init__(timeout=600)
        self.bot, self.author_id, self.query = bot, author_id, query
        self.page = 0
        self.opened: int | None = None          # a server's ID while its page is open
        self.confirming = False
        self.message = None
        self.render()

    # --- pages ---

    def matches(self) -> list:
        return find(self.bot.guilds, self.query)

    def render(self) -> None:
        self.clear_items()
        guild = self.bot.get_guild(self.opened) if self.opened else None
        if guild is not None:
            self.add_item(panel(*self._detail(guild), colour=DANGER if self.confirming else BRAND))
        else:
            self.opened = None
            self.add_item(panel(*self._list(), colour=BRAND))

    def _list(self) -> list:
        count, members = self.bot.reach()
        hits = self.matches()
        pages = max(1, -(-len(hits) // PER_PAGE))
        self.page = max(0, min(self.page, pages - 1))
        shown = hits[self.page * PER_PAGE:(self.page + 1) * PER_PAGE]
        tracked = self.bot.storage.tracked_counts()
        head = f"## 🌐 SYKE is in {count:,} server{'s' if count != 1 else ''}\n{members:,} members in total"
        if self.query:
            head += f"\n> 🔎 {len(hits)} match{'es' if len(hits) != 1 else ''} for **{discord.utils.escape_markdown(self.query[:40])}**"
        if self.bot.app_public is False:
            head += "\n-# ⚠️ Public Bot is off: only you can add SYKE (Developer Portal → Bot → Public Bot)."
        rows = []
        for n, g in enumerate(shown, self.page * PER_PAGE + 1):
            joined = _when(getattr(getattr(g, "me", None), "joined_at", None))
            rows.append(f"`{n:>2}.` **{discord.utils.escape_markdown(g.name or '?')[:40]}** {DOT} "
                        f"{g.member_count or 0:,} members {DOT} joined {joined}\n"
                        + subtext(f"🆔 {g.id} {DOT} {tracked.get(g.id, 0)} channels watched"))
        items = [text(head), line(), text("\n".join(rows) if rows else "No servers match that.")]
        items += [line(), text(subtext(f"Page {self.page + 1} of {pages} {DOT} open a server for its ID, owner "
                                       "and a Blacklist button"))]
        if shown:
            options = [discord.SelectOption(label=(g.name or str(g.id))[:100], value=str(g.id),
                                            description=f"{g.id} · {g.member_count or 0:,} members"[:100])
                       for g in shown]
            pick = discord.ui.Select(placeholder="🔎 Open a server…", options=options)

            async def opened(interaction: discord.Interaction) -> None:
                self.opened, self.confirming = int(pick.values[0]), False
                await self.show(interaction)
            pick.callback = opened
            items.append(controls(pick))
        back = self._button(None, "◀️", discord.ButtonStyle.secondary, self._prev, disabled=pages == 1)
        nxt = self._button(None, "▶️", discord.ButtonStyle.secondary, self._next, disabled=pages == 1)
        search = self._button("Search", "🔎", discord.ButtonStyle.primary, self._search)
        row = [back, nxt, search]
        if self.query:
            row.append(self._button("Show all", "✖️", discord.ButtonStyle.secondary, self._clear))
        items.append(controls(*row))
        return items

    def _detail(self, g) -> list:
        from . import blacklist
        owner = getattr(g, "owner", None)
        owner_line = (f"{owner.mention} ({discord.utils.escape_markdown(owner.name)})" if owner is not None
                      else (f"<@{g.owner_id}>" if getattr(g, "owner_id", None) else "?"))
        tracked = self.bot.storage.tracked_counts().get(g.id, 0)
        head = f"-# 🌐 SYKE's servers\n## {discord.utils.escape_markdown(g.name or '?')}"
        facts = "\n".join([
            f"🆔 **ID** `{g.id}`",
            f"👑 **Owner** {owner_line}",
            f"👥 **Members** {g.member_count or 0:,}",
            f"📅 **Created** {_when(getattr(g, 'created_at', None), 'D')}",
            f"➕ **SYKE joined** {_when(getattr(getattr(g, 'me', None), 'joined_at', None), 'R')}",
            f"👁️ **Watched channels** {tracked}",
        ])
        icon = getattr(getattr(g, "icon", None), "url", None)
        top = (discord.ui.Section(text(head), accessory=discord.ui.Thumbnail(str(icon))) if icon else text(head))
        items = [top, line(), text(facts)]
        if self.confirming:
            items += [line(), text(f"**Blacklist {discord.utils.escape_markdown(g.name or '?')}?** SYKE will post "
                                   "why in the server, leave, and refuse to stay if it's added again. "
                                   "You can lift it later with `blacklist server remove`.")]
            items.append(controls(
                self._button("Yes, blacklist and leave", "🚫", discord.ButtonStyle.danger, self._blacklist),
                self._button("Cancel", None, discord.ButtonStyle.secondary, self._cancel)))
        else:
            blocked = blacklist.is_server_blocked(g.id)
            items.append(controls(
                self._button("Copy ID", "📋", discord.ButtonStyle.primary, self._copy),
                self._button("Blacklisted" if blocked else "Blacklist", "🚫", discord.ButtonStyle.danger,
                             self._ask, disabled=blocked),
                self._button("Back", "↩️", discord.ButtonStyle.secondary, self._back)))
        return items

    def _button(self, label, emoji, style, handler, disabled: bool = False) -> discord.ui.Button:
        b = discord.ui.Button(label=label, emoji=emoji, style=style, disabled=disabled)
        b.callback = handler
        return b

    # --- actions ---

    async def show(self, interaction: discord.Interaction) -> None:
        self.render()
        await interaction.response.edit_message(view=self)

    async def _prev(self, interaction) -> None:
        self.page -= 1
        pages = max(1, -(-len(self.matches()) // PER_PAGE))
        self.page %= pages
        await self.show(interaction)

    async def _next(self, interaction) -> None:
        self.page += 1
        pages = max(1, -(-len(self.matches()) // PER_PAGE))
        self.page %= pages
        await self.show(interaction)

    async def _search(self, interaction) -> None:
        await interaction.response.send_modal(SearchForm(self))

    async def _clear(self, interaction) -> None:
        self.query, self.page = "", 0
        await self.show(interaction)

    async def _copy(self, interaction) -> None:
        await interaction.response.send_message(str(self.opened), ephemeral=True)   # just the ID, easy to copy

    async def _ask(self, interaction) -> None:
        self.confirming = True
        await self.show(interaction)

    async def _cancel(self, interaction) -> None:
        self.confirming = False
        await self.show(interaction)

    async def _back(self, interaction) -> None:
        self.opened, self.confirming = None, False
        await self.show(interaction)

    async def _blacklist(self, interaction) -> None:
        from . import blacklist
        gid = self.opened
        guild = self.bot.get_guild(gid) if gid else None
        name = getattr(guild, "name", None) or str(gid)
        self.opened, self.confirming = None, False
        await interaction.response.defer()
        where = await blacklist.blacklist_server(self.bot, gid, interaction.user.id)
        told = {"channel": "told them in the server", "dm": "told them by DM"}.get(where, "couldn't tell them")
        self.query = ""
        self.render()
        with contextlib.suppress(discord.HTTPException):
            await interaction.edit_original_response(view=self)
        await interaction.followup.send(f"🚫 **{discord.utils.escape_markdown(name)}** (`{gid}`) is blacklisted. "
                                        f"SYKE {told} and left.", ephemeral=True)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message("This list is for SYKE's owners.", ephemeral=True)
            return False
        return True

    async def on_timeout(self) -> None:
        for item in self.walk_children():
            if hasattr(item, "disabled"):
                item.disabled = True
        if self.message is not None:
            with contextlib.suppress(discord.HTTPException):
                await self.message.edit(view=self)
