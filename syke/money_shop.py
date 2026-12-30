"""The shop: it sells the server itself, plus whatever the admins add.

Perks (admins switch each on or off and set its price and how long it lasts):

    colour    a name colour of your own (one colour, or a gradient on servers with enhanced role colours)
    role      a role with the name and colour you pick
    emoji     your own emoji in the server (staff approve the picture first)
    voice     rename one of the voice channels the admins picked, for a day
    sticky    your message stuck to the bottom of the channel the admins picked, for a day
    request   your song plays next
    pack      four trading cards (see `money_cards`)

Admins add their own items on the dashboard or with `economy item`: a name, a price, an optional role to hand out
(for good or for some days), stock and a one-each limit. Items without a role are announced in the review channel
so staff can deliver them.

    shop                    the shop picture and a menu to buy from
    buy <perk|item> […]     buy something; every purchase comes with a receipt
    perks                   your active perks and when they end

Money is taken first and given back if anything fails or staff turn a request down. Perks end on their own: roles
and emojis are deleted, channels get their old names back and stickies come off.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import io
import json
import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime

import discord
from discord.ext import commands, tasks

from .boosts import Style, apply_style, gradients_allowed, name_problem, parse_style
from .money import CONFIG, clean_name
from .moderation import DANGER, OK, WARN, embed, moderator, problem
from .slurs import count_slurs
from .style import CardView, result_card

log = logging.getLogger("syke.money.shop")

DAY = 86400
MAX_EMOJI_BYTES = 256 * 1024
STICKY_MAX = 300
VOICE_NAME_MAX = 40
INVITE = re.compile(r"discord(?:\.gg|(?:app)?\.com/invite)/\S+|https?://\S+", re.I)


@dataclass(frozen=True)
class Perk:
    key: str
    name: str
    about: str
    price: int
    days: float
    needs: str | None = None          # the permission SYKE needs
    review: bool = False
    usage: str = ""


PERKS: dict[str, Perk] = {p.key: p for p in (
    Perk("colour", "Name colour", "Your own name colour", 800, 7, "manage_roles", usage="colour #ff7ab6"),
    Perk("role", "Your own role", "A role with the name and colour you pick", 2000, 7, "manage_roles",
         usage="role <name> [#hex]"),
    Perk("emoji", "Personal emoji", "Your emoji in the server, after staff approve it", 3000, 7,
         "manage_emojis_and_stickers", review=True, usage="emoji <name> + attach the picture"),
    Perk("voice", "Name a voice channel", "Rename one of the voice channels", 600, 1, "manage_channels",
         usage="voice <new name>"),
    Perk("sticky", "Sticky message", "Your message stays at the bottom of a channel", 1000, 1, "manage_messages",
         usage="sticky <message>"),
    Perk("request", "Skip the line", "Your song plays next", 150, 0, usage="request <song>"),
    Perk("pack", "Card pack", "Four trading cards from this server", 150, 0, usage="pack"),
)}
ALIASES = {"color": "colour", "namecolour": "colour", "namecolor": "colour", "customrole": "role", "name": "role",
           "emote": "emoji", "vc": "voice", "channel": "voice", "stick": "sticky", "song": "request", "play": "request",
           "next": "request", "cards": "pack", "packs": "pack", "booster": "pack"}
DEFAULT_ON = {"colour", "role", "emoji", "voice", "sticky", "request", "pack"}


def perk_conf(conf: dict, key: str) -> dict:
    base = PERKS[key]
    mine = (conf.get("perks") or {}).get(key) or {}
    return {"on": bool(mine.get("on", key in DEFAULT_ON)), "price": int(mine.get("price") or base.price),
            "days": float(mine.get("days") if mine.get("days") is not None else base.days)}


def items_of(conf: dict) -> list[dict]:
    return [i for i in (conf.get("items") or []) if isinstance(i, dict) and i.get("name")]


def duration(days: float) -> str:
    if days <= 0:
        return ""
    if days < 1:
        return f"{round(days * 24)} hours"
    return "1 day" if days == 1 else f"{days:g} days"


def safe_text(text: str, limit: int) -> str | None:
    """Text members put on show (role and channel names, stickies): no links, pings or slurs. None if it's not ok."""
    text = INVITE.sub("", text or "")
    text = re.sub(r"<[@#&!][^>]*>|@everyone|@here", "", text)
    text = " ".join(text.split())[:limit]
    if not text or count_slurs(text):
        return None
    return text


@dataclass
class Outcome:
    ok: bool
    title: str
    body: str = ""
    item: str = ""
    price: int = 0
    balance: int = 0
    perk_id: int = 0


class ReviewButton(discord.ui.DynamicItem[discord.ui.Button], template=r"syke:money:review:(?P<pid>\d+):(?P<yes>[yn])"):
    """Staff approve or turn down a perk that needs a look first (personal emojis). Works after restarts."""

    def __init__(self, perk_id: int, yes: bool) -> None:
        super().__init__(discord.ui.Button(label="Approve" if yes else "Turn down",
                                           style=discord.ButtonStyle.success if yes else discord.ButtonStyle.danger,
                                           custom_id=f"syke:money:review:{perk_id}:{'y' if yes else 'n'}"))
        self.perk_id, self.yes = perk_id, yes

    @classmethod
    async def from_custom_id(cls, interaction, item, match: re.Match):
        return cls(int(match["pid"]), match["yes"] == "y")

    async def callback(self, interaction: discord.Interaction) -> None:
        cog = interaction.client.get_cog("MoneyShop")
        if cog is None:
            await interaction.response.send_message("The shop isn't running right now.", ephemeral=True)
            return
        await cog.review(interaction, self.perk_id, self.yes)


def review_view(perk_id: int) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    view.add_item(ReviewButton(perk_id, True))
    view.add_item(ReviewButton(perk_id, False))
    return view


class MoneyShop(commands.Cog, name="MoneyShop"):
    def __init__(self, bot) -> None:
        self.bot = bot

    async def cog_load(self) -> None:
        self.bot.add_dynamic_items(ReviewButton)
        self.expire_loop.start()

    async def cog_unload(self) -> None:
        self.expire_loop.cancel()

    # helpers

    @property
    def money(self):
        return self.bot.get_cog("Money")

    def conf(self, guild_id: int) -> dict:
        return self.money.conf(guild_id)

    def perks(self, guild_id: int, user_id: int | None = None, status: str = "active") -> list[dict]:
        sql = "SELECT id, guild_id, user_id, kind, data, price, status, at, until FROM money_perks WHERE guild_id = ? " \
              "AND status = ?"
        args: list = [guild_id, status]
        if user_id is not None:
            sql += " AND user_id = ?"
            args.append(user_id)
        rows = self.bot.storage._read(sql + " ORDER BY id", tuple(args))
        return [self._row(r) for r in rows]

    @staticmethod
    def _row(r) -> dict:
        try:
            data = json.loads(r[4] or "{}")
        except ValueError:
            data = {}
        return {"id": r[0], "guild_id": r[1], "user_id": r[2], "kind": r[3], "data": data, "price": r[5],
                "status": r[6], "at": r[7], "until": r[8]}

    def perk(self, perk_id: int) -> dict | None:
        rows = self.bot.storage._read("SELECT id, guild_id, user_id, kind, data, price, status, at, until FROM "
                                      "money_perks WHERE id = ?", (perk_id,))
        return self._row(rows[0]) if rows else None

    def record(self, guild_id: int, user_id: int, kind: str, data: dict, price: int, status: str, until: float) -> int:
        return self.bot.storage._insert(
            "INSERT INTO money_perks (guild_id, user_id, kind, data, price, status, at, until) VALUES (?, ?, ?, ?, ?, ?, "
            "?, ?)", (guild_id, user_id, kind, json.dumps(data), price, status, time.time(), until))

    def update(self, perk_id: int, **changes) -> None:
        if "data" in changes:
            changes["data"] = json.dumps(changes["data"])
        sets = ", ".join(f"{k} = ?" for k in changes)
        self.bot.storage._write(f"UPDATE money_perks SET {sets} WHERE id = ?", (*changes.values(), perk_id))

    def mine(self, guild_id: int, user_id: int, kind: str) -> dict | None:
        found = [p for p in self.perks(guild_id, user_id) if p["kind"] == kind]
        return found[-1] if found else None

    def channel_in_use(self, guild_id: int, kind: str, channel_id: int) -> dict | None:
        for p in self.perks(guild_id):
            if p["kind"] == kind and p["data"].get("channel") == channel_id:
                return p
        return None

    def review_channel(self, guild):
        cid = self.conf(guild.id).get("review_channel")
        channel = guild.get_channel(int(cid)) if cid else None
        if channel is None:
            return None
        perms = channel.permissions_for(guild.me)
        return channel if perms.send_messages and perms.attach_files else None

    def voice_channels(self, guild) -> list:
        ids = [int(i) for i in (self.conf(guild.id).get("voice_channels") or []) if str(i).isdigit()]
        return [c for c in (guild.get_channel(i) for i in ids)
                if c is not None and getattr(c, "type", None) == discord.ChannelType.voice]

    def sticky_channel(self, guild):
        cid = self.conf(guild.id).get("sticky_channel")
        channel = guild.get_channel(int(cid)) if cid else None
        return channel if getattr(channel, "type", None) in (discord.ChannelType.text, discord.ChannelType.news) else None

    def available(self, guild, key: str) -> tuple[bool, str]:
        """Can this perk be bought here right now? (ok, why not)."""
        perk = PERKS[key]
        pc = perk_conf(self.conf(guild.id), key)
        if not pc["on"]:
            return False, "Switched off here"
        me = getattr(guild, "me", None)
        perms = getattr(me, "guild_permissions", None)
        if perk.needs and perms is not None and not getattr(perms, perk.needs, False):
            return False, "SYKE needs a permission for this"
        if key == "emoji":
            if self.review_channel(guild) is None:
                return False, "Needs a review channel"
            if len(guild.emojis) >= guild.emoji_limit * 2 - 1:
                return False, "The server is out of emoji slots"
        if key == "voice" and not self.voice_channels(guild):
            return False, "No voice channels picked"
        if key == "sticky" and (self.sticky_channel(guild) is None or self.bot.get_cog("Notices") is None):
            return False, "No sticky channel picked"
        if key == "request":
            on = getattr(self.bot, "feature_on", None)
            if self.bot.get_cog("Music") is None or (on and not on(guild.id, "music")):
                return False, "Music is off here"
        if key == "pack" and self.bot.get_cog("MoneyCards") is None:
            return False, "Cards are off here"
        return True, ""

    def lines(self, guild) -> list[tuple]:
        """The shop's rows: (code, name, price, about, available)."""
        conf = self.conf(guild.id)
        out = []
        for key, perk in PERKS.items():
            pc = perk_conf(conf, key)
            if not pc["on"]:
                continue
            ok, why = self.available(guild, key)
            how_long = duration(pc["days"])
            about = perk.about + (f" for {how_long}" if how_long else "")
            out.append((key, perk.name, pc["price"], about if ok else why, ok))
        for i, item in enumerate(items_of(conf), 1):
            about = clean_name(item.get("about") or "", 80) or ("Comes with a role" if item.get("role") else "From the "
                                                                                                     "admins")
            if item.get("days"):
                about += f" · {duration(float(item['days']))}"
            if item.get("stock") is not None:
                about += f" · {max(0, int(item['stock']))} left"
            ok = item.get("stock") is None or int(item["stock"]) > 0
            out.append((f"item {i}", clean_name(item["name"], 40), int(item.get("price") or 0), about, ok))
        return out

    def find(self, guild, word: str) -> tuple[str, dict | None]:
        """('perk', None) for a perk key, ('item', item) for an admin item, ('', None) when nothing matches."""
        w = (word or "").lower().strip()
        key = ALIASES.get(w, w)
        if key in PERKS:
            return key, None
        items = items_of(self.conf(guild.id))
        m = re.fullmatch(r"(?:item\s*)?(\d+)", w)
        if m and 1 <= int(m.group(1)) <= len(items):
            return "item", items[int(m.group(1)) - 1]
        for item in items:
            if item["name"].lower() == w or item["name"].lower().startswith(w) and len(w) >= 3:
                return "item", item
        return "", None

    def charge(self, guild, member, price: int, what: str) -> int | None:
        return self.money.spend(guild.id, member.id, price, "shop", what)

    def give_back(self, guild_id: int, user_id: int, price: int, what: str) -> None:
        if price > 0:
            self.money.refund(guild_id, user_id, price, f"refund: {what}")

    def short_of(self, guild, member, price: int) -> Outcome:
        theme = self.money.theme(guild.id)
        have = self.money.wallet_of(guild.id, member.id)["balance"]
        return Outcome(False, "Not enough", f"That costs {theme.amount(price)} and you have {theme.amount(have)}.")

    async def place_role(self, guild, role) -> None:
        top = guild.me.top_role.position
        with contextlib.suppress(discord.HTTPException):
            await guild.edit_role_positions({role: max(1, top - 1)}, reason="SYKE shop: show the colour")

    # purchases

    async def buy_colour(self, guild, member, text: str) -> Outcome:
        pc = perk_conf(self.conf(guild.id), "colour")
        style = parse_style(text)
        if style is None:
            return Outcome(False, "Which colour?", "A hex code like `#ff7ab6`, a colour name, or two for a gradient.")
        if style.secondary is not None and not gradients_allowed(guild):
            style = Style(style.primary)
        current = self.mine(guild.id, member.id, "colour")
        role = guild.get_role(current["data"].get("role")) if current else None
        price = pc["price"]
        balance = self.charge(guild, member, price, "Name colour")
        if balance is None:
            return self.short_of(guild, member, price)
        try:
            if role is None:
                role = await guild.create_role(name=clean_name(member.display_name, 30) or "Colour",
                                               colour=discord.Colour(style.primary), permissions=discord.Permissions.none(),
                                               reason=f"SYKE shop: name colour for {member}")
                await self.place_role(guild, role)
            if style.secondary is not None or role.colour.value != style.primary:
                await apply_style(role, style, "SYKE shop: name colour")
            if role not in member.roles:
                await member.add_roles(role, reason="SYKE shop: name colour")
        except discord.HTTPException:
            self.give_back(guild.id, member.id, price, "Name colour")
            return Outcome(False, "Discord said no", "SYKE couldn't make the colour. Nothing was charged.")
        until = max(time.time(), current["until"] if current else 0) + pc["days"] * DAY
        if current:
            self.update(current["id"], until=until, data={**current["data"], "role": role.id})
            pid = current["id"]
        else:
            pid = self.record(guild.id, member.id, "colour", {"role": role.id}, price, "active", until)
        return Outcome(True, "Your colour is on", f"{role.mention} is yours until <t:{int(until)}:f>.",
                       f"Name colour ({duration(pc['days'])})", price, balance, pid)

    async def buy_role(self, guild, member, text: str) -> Outcome:
        pc = perk_conf(self.conf(guild.id), "role")
        words = (text or "").split()
        colours = []
        while words and re.fullmatch(r"#?[0-9a-fA-F]{6}|random", words[-1]) and len(colours) < 2:
            colours.insert(0, words.pop())
        name = safe_text(" ".join(words), 32)
        why = name_problem(name or "") if name else "Pick a name without links, pings or slurs."
        if why:
            return Outcome(False, "Pick another name", why)
        style = parse_style(" ".join(colours)) if colours else None
        if style is not None and style.secondary is not None and not gradients_allowed(guild):
            style = Style(style.primary)
        current = self.mine(guild.id, member.id, "role")
        role = guild.get_role(current["data"].get("role")) if current else None
        price = pc["price"]
        balance = self.charge(guild, member, price, "Own role")
        if balance is None:
            return self.short_of(guild, member, price)
        try:
            if role is None:
                role = await guild.create_role(name=name, colour=discord.Colour(style.primary if style else 0),
                                               permissions=discord.Permissions.none(),
                                               reason=f"SYKE shop: own role for {member}")
                await self.place_role(guild, role)
            else:
                await role.edit(name=name, reason="SYKE shop: own role renamed")
            if style is not None:
                await apply_style(role, style, "SYKE shop: own role colour")
            if role not in member.roles:
                await member.add_roles(role, reason="SYKE shop: own role")
        except discord.HTTPException:
            self.give_back(guild.id, member.id, price, "Own role")
            return Outcome(False, "Discord said no", "SYKE couldn't make the role. Nothing was charged.")
        until = max(time.time(), current["until"] if current else 0) + pc["days"] * DAY
        if current:
            self.update(current["id"], until=until, data={**current["data"], "role": role.id})
            pid = current["id"]
        else:
            pid = self.record(guild.id, member.id, "role", {"role": role.id}, price, "active", until)
        return Outcome(True, "Your role is ready", f"{role.mention} is yours until <t:{int(until)}:f>.",
                       f"Own role: {name}", price, balance, pid)

    async def buy_voice(self, guild, member, text: str) -> Outcome:
        pc = perk_conf(self.conf(guild.id), "voice")
        channels = self.voice_channels(guild)
        words = (text or "").split()
        channel = None
        if words:
            m = re.fullmatch(r"<#(\d+)>", words[0])
            pick = int(m.group(1)) if m else None
            for c in channels:
                if c.id == pick or (len(channels) > 1 and c.name.lower() == words[0].lower()):
                    channel = c
                    words = words[1:]
                    break
        if channel is None:
            free = [c for c in channels if not self.channel_in_use(guild.id, "voice", c.id)]
            channel = free[0] if free else None
        if channel is None:
            taken = min((p["until"] for p in self.perks(guild.id) if p["kind"] == "voice"), default=0)
            return Outcome(False, "All taken", f"Every voice channel for rent is taken. One frees up <t:{int(taken)}:R>."
                           if taken else "No voice channel is up for rent.")
        held = self.channel_in_use(guild.id, "voice", channel.id)
        if held:
            return Outcome(False, "Taken", f"{channel.mention} is rented until <t:{int(held['until'])}:t>.")
        name = safe_text(" ".join(words), VOICE_NAME_MAX)
        if not name:
            return Outcome(False, "Pick a name", "The new name, without links, pings or slurs.")
        price = pc["price"]
        balance = self.charge(guild, member, price, "Voice channel name")
        if balance is None:
            return self.short_of(guild, member, price)
        old = channel.name
        try:
            await channel.edit(name=name, reason=f"SYKE shop: renamed by {member}")
        except discord.HTTPException:
            self.give_back(guild.id, member.id, price, "Voice channel name")
            return Outcome(False, "Discord said no", "SYKE couldn't rename it (Discord limits renames to twice in 10 "
                                                     "minutes). Nothing was charged.")
        until = time.time() + max(pc["days"], 1 / 24) * DAY
        pid = self.record(guild.id, member.id, "voice", {"channel": channel.id, "old": old, "name": name}, price,
                          "active", until)
        return Outcome(True, "Renamed", f"{channel.mention} is **{name}** until <t:{int(until)}:t>.",
                       f"Voice channel: {name}", price, balance, pid)

    async def buy_sticky(self, guild, member, text: str) -> Outcome:
        pc = perk_conf(self.conf(guild.id), "sticky")
        channel = self.sticky_channel(guild)
        notices = self.bot.get_cog("Notices")
        if channel is None or notices is None:
            return Outcome(False, "No sticky channel", "The admins haven't picked one.")
        held = self.channel_in_use(guild.id, "sticky", channel.id)
        if held:
            return Outcome(False, "Taken", f"Someone's message is stuck there until <t:{int(held['until'])}:t>.")
        words = safe_text(text, STICKY_MAX)
        if not words:
            return Outcome(False, "What should it say?", "Your message, without links, pings or slurs.")
        price = pc["price"]
        balance = self.charge(guild, member, price, "Sticky message")
        if balance is None:
            return self.short_of(guild, member, price)
        stickies = notices.stickies(guild.id)
        prev = stickies.get(str(channel.id))
        stickies[str(channel.id)] = {"text": f"{words}\n\n-# from {clean_name(member.display_name, 32)}",
                                     "last": (prev or {}).get("last")}
        self.bot.storage.set_config(guild.id, "sticky", stickies)
        with contextlib.suppress(Exception):
            await notices._restick(guild, channel, delay=0)
        until = time.time() + max(pc["days"], 1 / 24) * DAY
        pid = self.record(guild.id, member.id, "sticky", {"channel": channel.id, "prev": prev}, price, "active", until)
        return Outcome(True, "Stuck", f"Your message stays at the bottom of {channel.mention} until "
                       f"<t:{int(until)}:t>.", "Sticky message", price, balance, pid)

    async def buy_item(self, guild, member, item: dict) -> Outcome:
        conf = self.conf(guild.id)
        price = int(item.get("price") or 0)
        name = clean_name(item["name"], 40)
        if item.get("stock") is not None and int(item["stock"]) <= 0:
            return Outcome(False, "Sold out", f"**{name}** is sold out.")
        if item.get("once"):
            had = self.bot.storage._read("SELECT COUNT(*) FROM money_perks WHERE guild_id = ? AND user_id = ? AND "
                                         "kind = 'item' AND json_extract(data, '$.item') = ? AND status != 'refunded'",
                                         (guild.id, member.id, str(item.get("id"))))[0][0]
            if had:
                return Outcome(False, "One each", f"You already bought **{name}**.")
        role = guild.get_role(int(item["role"])) if str(item.get("role") or "").isdigit() else None
        if item.get("role") and role is None:
            return Outcome(False, "Not available", "The role this comes with is gone. Tell an admin.")
        balance = self.charge(guild, member, price, name) if price else self.money.wallet_of(guild.id, member.id)["balance"]
        if balance is None:
            return self.short_of(guild, member, price)
        if role is not None and role not in member.roles:
            try:
                await member.add_roles(role, reason=f"SYKE shop: bought {name}")
            except discord.HTTPException:
                self.give_back(guild.id, member.id, price, name)
                return Outcome(False, "Discord said no", "SYKE couldn't give the role. Nothing was charged.")
        days = float(item.get("days") or 0)
        until = time.time() + days * DAY if days and role is not None else 0
        status = "active" if until else "done"
        pid = self.record(guild.id, member.id, "item", {"item": str(item.get("id")), "name": name,
                                                         "role": role.id if role else None}, price, status, until)
        if item.get("stock") is not None:
            items = [dict(i) for i in items_of(conf)]
            for i in items:
                if str(i.get("id")) == str(item.get("id")):
                    i["stock"] = max(0, int(i["stock"]) - 1)
            self.bot.storage.update_config(guild.id, CONFIG, items=items)
        if role is None:
            channel = self.review_channel(guild)
            if channel is not None:
                with contextlib.suppress(discord.HTTPException):
                    await channel.send(embed=embed("🛍️ Bought", f"{member.mention} bought **{name}**. Staff, it's "
                                                   "yours to hand over.", OK),
                                       allowed_mentions=discord.AllowedMentions.none())
        body = (f"You have {role.mention}" + (f" until <t:{int(until)}:f>." if until else ".")) if role else \
            "The staff have been told. They'll sort it out."
        return Outcome(True, f"Bought {name}", body, name, price, balance, pid)

    async def buy_emoji(self, guild, member, name: str, image: bytes, kind: str) -> Outcome:
        pc = perk_conf(self.conf(guild.id), "emoji")
        name = re.sub(r"[^a-zA-Z0-9_]", "", (name or "").replace(" ", "_"))[:32]
        if len(name) < 2 or count_slurs(name):
            return Outcome(False, "Pick a name", "2 to 32 letters, numbers or underscores.")
        if len(image) > MAX_EMOJI_BYTES:
            return Outcome(False, "Too big", "Emoji pictures can be up to 256 KB.")
        channel = self.review_channel(guild)
        if channel is None:
            return Outcome(False, "Not set up", "The admins need to pick a review channel first.")
        pending = [p for p in self.perks(guild.id, member.id, "pending") if p["kind"] == "emoji"]
        if pending:
            return Outcome(False, "Waiting on staff", "Your last emoji is still waiting for a yes or no.")
        price = pc["price"]
        balance = self.charge(guild, member, price, "Personal emoji")
        if balance is None:
            return self.short_of(guild, member, price)
        pid = self.record(guild.id, member.id, "emoji", {"name": name, "image": base64.b64encode(image).decode(),
                                                          "ext": kind}, price, "pending", 0)
        theme = self.money.theme(guild.id)
        card = embed("🖼️ Emoji request", f"{member.mention} wants **:{name}:** for {duration(pc['days'])}. "
                     f"They paid {theme.amount(price)}, which comes back if you turn it down.", WARN)
        card.set_image(url=f"attachment://request.{kind}")
        try:
            await channel.send(embed=card, file=discord.File(io.BytesIO(image), filename=f"request.{kind}"),
                               view=review_view(pid), allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            self.update(pid, status="refunded")
            self.give_back(guild.id, member.id, price, "Personal emoji")
            return Outcome(False, "Couldn't send it", "SYKE couldn't post in the review channel. Nothing was charged.")
        return Outcome(True, "Sent to staff", f"**:{name}:** goes live as soon as staff approve it. If they say no, "
                       "you get your money back.", f"Personal emoji :{name}: (pending)", price, balance, pid)

    async def review(self, interaction: discord.Interaction, perk_id: int, yes: bool) -> None:
        guild = interaction.guild
        perms = getattr(interaction.user, "guild_permissions", None)
        if guild is None or perms is None or not (perms.manage_guild or perms.manage_emojis_and_stickers):
            await interaction.response.send_message("Only staff who can manage the server or its emojis can decide.",
                                                    ephemeral=True)
            return
        perk = self.perk(perk_id)
        if perk is None or perk["guild_id"] != guild.id or perk["status"] != "pending":
            await interaction.response.edit_message(view=None)
            await interaction.followup.send("That request was already handled.", ephemeral=True)
            return
        theme = self.money.theme(guild.id)
        data = perk["data"]
        buyer = f"<@{perk['user_id']}>"
        if not yes:
            self.update(perk_id, status="denied", data={k: v for k, v in data.items() if k != "image"})
            self.give_back(guild.id, perk["user_id"], perk["price"], "emoji turned down")
            card = embed("Turned down", f"{buyer}'s **:{data.get('name')}:** was turned down by "
                         f"{interaction.user.mention}. They got their {theme.amount(perk['price'])} back.", DANGER)
            await interaction.response.edit_message(embed=card, view=None, attachments=[])
            await self.tell(guild, perk["user_id"], f"Staff turned down your emoji **:{data.get('name')}:**. "
                                                    f"Your {theme.amount(perk['price'])} are back in your wallet.")
            return
        await interaction.response.defer()
        days = perk_conf(self.conf(guild.id), "emoji")["days"]
        try:
            emoji = await guild.create_custom_emoji(name=data["name"], image=base64.b64decode(data["image"]),
                                                    reason=f"SYKE shop: approved by {interaction.user}")
        except (discord.HTTPException, KeyError, ValueError) as error:
            self.update(perk_id, status="refunded", data={k: v for k, v in data.items() if k != "image"})
            self.give_back(guild.id, perk["user_id"], perk["price"], "emoji failed")
            await interaction.edit_original_response(embed=embed("Couldn't add it", f"Discord refused the emoji "
                                                                 f"({getattr(error, 'text', '') or 'bad picture'}). "
                                                                 f"{buyer} got their money back.", DANGER), view=None)
            return
        until = time.time() + days * DAY
        self.update(perk_id, status="active", until=until, data={"name": data["name"], "emoji": emoji.id})
        await interaction.edit_original_response(embed=embed("Approved", f"{emoji} is live for {buyer} until "
                                                             f"<t:{int(until)}:f>. Approved by "
                                                             f"{interaction.user.mention}.", OK), view=None)
        await self.tell(guild, perk["user_id"], f"Your emoji {emoji} is live in **{guild.name}** until "
                                                f"<t:{int(until)}:f>.")

    async def tell(self, guild, user_id: int, text: str) -> None:
        member = guild.get_member(user_id)
        if member is not None:
            with contextlib.suppress(discord.HTTPException):
                await member.send(text)

    # endings

    @tasks.loop(minutes=2)
    async def expire_loop(self) -> None:
        rows = self.bot.storage._read("SELECT id, guild_id, user_id, kind, data, price, status, at, until FROM "
                                      "money_perks WHERE status = 'active' AND until > 0 AND until < ?", (time.time(),))
        for row in rows:
            perk = self._row(row)
            try:
                await self.end(perk)
            except Exception:
                log.exception("Couldn't end perk %s", perk["id"])
                self.update(perk["id"], status="done")

    @expire_loop.before_loop
    async def _before_expire(self) -> None:
        await self.bot.wait_until_ready()

    async def end(self, perk: dict) -> None:
        """Undo a perk whose time is up."""
        guild = self.bot.get_guild(perk["guild_id"])
        self.update(perk["id"], status="done")
        if guild is None:
            return
        data, kind = perk["data"], perk["kind"]
        if kind in ("colour", "role"):
            role = guild.get_role(data.get("role") or 0)
            if role is not None:
                with contextlib.suppress(discord.HTTPException):
                    await role.delete(reason="SYKE shop: time's up")
        elif kind == "emoji":
            emoji = discord.utils.get(guild.emojis, id=data.get("emoji"))
            if emoji is not None:
                with contextlib.suppress(discord.HTTPException):
                    await emoji.delete(reason="SYKE shop: time's up")
        elif kind == "voice":
            channel = guild.get_channel(data.get("channel") or 0)
            if channel is not None and data.get("old"):
                with contextlib.suppress(discord.HTTPException):
                    await channel.edit(name=data["old"], reason="SYKE shop: rental over")
        elif kind == "sticky":
            notices = self.bot.get_cog("Notices")
            channel = guild.get_channel(data.get("channel") or 0)
            if notices is not None and channel is not None:
                stickies = notices.stickies(guild.id)
                now = stickies.pop(str(channel.id), None)
                if data.get("prev"):
                    stickies[str(channel.id)] = {**data["prev"], "last": (now or {}).get("last")}
                self.bot.storage.set_config(guild.id, "sticky", stickies)
                if data.get("prev"):
                    with contextlib.suppress(Exception):
                        await notices._restick(guild, channel, delay=0)
                elif now and now.get("last"):
                    with contextlib.suppress(discord.HTTPException):
                        await channel.get_partial_message(now["last"]).delete()
        elif kind == "item":
            member = guild.get_member(perk["user_id"])
            role = guild.get_role(data.get("role") or 0)
            if member is not None and role is not None:
                with contextlib.suppress(discord.HTTPException):
                    await member.remove_roles(role, reason="SYKE shop: time's up")

    # showing results

    async def receipt(self, ctx_or_interaction, guild, member, out: Outcome) -> None:
        from . import money_art as art
        money = self.money
        look, theme, icon = await money.kit(guild)
        when = datetime.now(money.local_now(guild.id).tzinfo).strftime("%d %b %Y")
        png = await asyncio.to_thread(art.receipt, look, theme, icon, guild.name, theme.shop, out.item, out.price,
                                      out.balance, member.display_name, when, out.perk_id)
        card = discord.Embed(title=f"{theme.icon} {out.title}", description=out.body,
                             colour=discord.Colour.from_rgb(*look.accent))
        card.set_image(url="attachment://receipt.png")
        view = result_card(card, image_first=False)
        file = discord.File(io.BytesIO(png), filename="receipt.png")
        if isinstance(ctx_or_interaction, discord.Interaction):
            await ctx_or_interaction.followup.send(view=view, file=file, allowed_mentions=discord.AllowedMentions.none())
        else:
            await ctx_or_interaction.reply(view=view, file=file, allowed_mentions=discord.AllowedMentions.none())

    async def show(self, ctx, guild, member, out: Outcome) -> None:
        if out.ok and out.price:
            await self.receipt(ctx, guild, member, out)
        elif out.ok:
            await ctx.reply(embed=embed(out.title, out.body, OK), allowed_mentions=discord.AllowedMentions.none())
        else:
            await ctx.reply(embed=problem(out.title, out.body))

    # commands

    @commands.hybrid_command(name="shop", with_app_command=False, aliases=["store", "market"],
                             description="What you can buy with this server's money")
    async def shop(self, ctx: commands.Context) -> None:
        money = self.money
        if money is None or not await money.guard(ctx):
            return
        from . import money_art as art
        async with ctx.typing():
            look, theme, icon = await money.kit(ctx.guild)
            rows = self.lines(ctx.guild)
            bal = money.wallet_of(ctx.guild.id, ctx.author.id)["balance"]
            png = await asyncio.to_thread(art.shop_card, look, theme, icon, ctx.guild.name, rows, bal,
                                          ctx.author.display_name)
        p = money.p(ctx)
        card = discord.Embed(colour=discord.Colour.from_rgb(*look.accent))
        card.set_author(name=theme.shop)
        card.set_footer(text=f"Pick something below, or {p}buy <name>  ·  {p}perks shows what you have")
        card.set_image(url="attachment://shop.png")
        view = ShopView(self, ctx, rows, card)
        view.message = await ctx.reply(view=view, file=discord.File(io.BytesIO(png), filename="shop.png"),
                                       allowed_mentions=discord.AllowedMentions.none())

    @commands.hybrid_command(name="buy", with_app_command=False, aliases=["purchase"],
                             description="Buy something from the shop")
    async def buy(self, ctx: commands.Context, what: str = "", *, details: str = "") -> None:
        money = self.money
        if money is None or not await money.guard(ctx):
            return
        p = money.p(ctx)
        key, item = self.find(ctx.guild, what)
        if not key:
            await ctx.reply(embed=problem("Buy what?", f"See `{p}shop`, then `{p}buy colour #ff7ab6`, `{p}buy pack`, "
                                                      f"`{p}buy item 1`…"))
            return
        if key != "item":
            ok, why = self.available(ctx.guild, key)
            if not ok:
                await ctx.reply(embed=problem("Not available", why))
                return
        async with ctx.typing():
            out = await self.purchase(ctx, key, item, details)
        if out is not None:
            await self.show(ctx, ctx.guild, ctx.author, out)

    async def purchase(self, ctx, key: str, item: dict | None, details: str) -> Outcome | None:
        guild, member, p = ctx.guild, ctx.author, self.money.p(ctx)
        if key == "item":
            return await self.buy_item(guild, member, item)
        if key == "colour":
            return await self.buy_colour(guild, member, details)
        if key == "role":
            return await self.buy_role(guild, member, details)
        if key == "voice":
            return await self.buy_voice(guild, member, details)
        if key == "sticky":
            return await self.buy_sticky(guild, member, details)
        if key == "pack":
            cards = self.bot.get_cog("MoneyCards")
            await cards.open_pack(ctx)
            return None
        if key == "request":
            return await self.buy_request(ctx, details)
        if key == "emoji":
            attachment = next((a for a in getattr(ctx.message, "attachments", []) if (a.content_type or "").startswith(
                "image/")), None)
            words = details.split()
            name = words[0] if words else ""
            source = " ".join(words[1:]) if len(words) > 1 else ""
            image, ext = None, "png"
            m = re.search(r"<(a?):\w+:(\d+)>", source or details)
            if attachment is not None:
                if attachment.size > MAX_EMOJI_BYTES:
                    return Outcome(False, "Too big", "Emoji pictures can be up to 256 KB.")
                image = await attachment.read()
                ext = (attachment.filename.rsplit(".", 1)[-1] or "png").lower()[:4]
            elif m:
                ext = "gif" if m.group(1) else "png"
                image = await self.money.fetch(f"https://cdn.discordapp.com/emojis/{m.group(2)}.{ext}")
                if m and name.startswith("<"):
                    name = re.search(r":(\w+):", m.group(0)).group(1)
            if not image:
                return Outcome(False, "Attach the picture", f"`{p}buy emoji <name>` with a PNG, JPG or GIF attached "
                                                            f"(up to 256 KB), or `{p}buy emoji <name> <:emoji:from "
                                                            "another server>`.")
            return await self.buy_emoji(guild, member, name, image, ext if ext in ("png", "jpg", "jpeg", "gif", "webp")
                                        else "png")
        return Outcome(False, "Can't buy that", "")

    async def buy_request(self, ctx, query: str) -> Outcome | None:
        guild, member = ctx.guild, ctx.author
        music = self.bot.get_cog("Music")
        pc = perk_conf(self.conf(guild.id), "request")
        if not query.strip():
            return Outcome(False, "Which song?", f"`{self.money.p(ctx)}buy request <song or link>`")
        if getattr(getattr(member, "voice", None), "channel", None) is None:
            return Outcome(False, "Join voice first", "Hop in a voice channel so you can hear it.")
        vc = guild.voice_client
        if vc is not None and getattr(vc, "channel", None) is not None and vc.channel != member.voice.channel:
            return Outcome(False, "Wrong channel", f"SYKE is playing in {vc.channel.mention}. Join it first.")
        price = pc["price"]
        balance = self.charge(guild, member, price, "Skip the line")
        if balance is None:
            return self.short_of(guild, member, price)
        try:
            tracks, _ = await music.lookup(query, member.id)
        except Exception as error:
            self.give_back(guild.id, member.id, price, "Skip the line")
            return Outcome(False, "Couldn't find that", f"{error}. Nothing was charged.")
        pid = self.record(guild.id, member.id, "request", {"song": getattr(tracks[0], "title", query)[:100]}, price,
                          "done", 0)
        try:
            await music.enqueue(ctx, tracks[:1], None, front=True)
        except Exception:
            log.exception("Shop song request failed")
            self.update(pid, status="refunded")
            self.give_back(guild.id, member.id, price, "Skip the line")
            return Outcome(False, "Couldn't queue it", "Something went wrong with the player. Nothing was charged.")
        return Outcome(True, "Up next", f"**{getattr(tracks[0], 'title', query)}** plays next.",
                       "Skip the line", price, balance, pid)

    @commands.hybrid_command(name="perks", with_app_command=False, aliases=["myperks", "purchases"],
                             description="Your active perks and when they end")
    async def perks_cmd(self, ctx: commands.Context) -> None:
        money = self.money
        if money is None or not await money.guard(ctx):
            return
        active = self.perks(ctx.guild.id, ctx.author.id) + self.perks(ctx.guild.id, ctx.author.id, "pending")
        if not active:
            await ctx.reply(embed=embed("No perks right now", f"See what's for sale with `{money.p(ctx)}shop`."))
            return
        lines = []
        for perk in active:
            label = PERKS[perk["kind"]].name if perk["kind"] in PERKS else perk["data"].get("name", "Item")
            when = "waiting for staff" if perk["status"] == "pending" else (
                f"ends <t:{int(perk['until'])}:R>" if perk["until"] else "yours to keep")
            extra = ""
            if perk["data"].get("role"):
                extra = f" <@&{perk['data']['role']}>"
            elif perk["data"].get("channel"):
                extra = f" <#{perk['data']['channel']}>"
            lines.append(f"**{label}**{extra} · {when}")
        await ctx.reply(embed=embed("🛍️ Your perks", "\n".join(lines)), allowed_mentions=discord.AllowedMentions.none())


class ShopView(CardView):
    """The shop picture with a menu: things that need a detail open a short form, the rest buy on a confirm."""

    def __init__(self, cog: MoneyShop, ctx, rows: list[tuple], card: discord.Embed) -> None:
        super().__init__(timeout=300)
        self.cog, self.ctx, self.rows = cog, ctx, rows
        self.message = None
        options = [discord.SelectOption(label=f"{name}"[:100], value=code, description=f"{price:,}"[:100])
                   for code, name, price, about, ok in rows if ok][:25]
        if options:
            select = discord.ui.Select(placeholder="Buy something…", options=options)
            select.callback = self.picked
            self.select = select
            self.card = card
            self.clear_items()
            from .style import embed_layout
            self.add_item(embed_layout(card, rows=[discord.ui.ActionRow(select)], image_first=True))
        else:
            self.show(card, image_first=True)

    async def picked(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.ctx.author.id:
            await interaction.response.send_message(f"Open your own with `{self.cog.money.p(self.ctx)}shop`.",
                                                    ephemeral=True)
            return
        code = self.select.values[0]
        key, item = self.cog.find(self.ctx.guild, code)
        p = self.cog.money.p(self.ctx)
        if key in ("colour", "role", "voice", "sticky"):
            await interaction.response.send_modal(DetailModal(self.cog, self.ctx, key))
            return
        if key in ("emoji", "request", "pack"):
            await interaction.response.send_message(f"Use `{p}buy {PERKS[key].usage}`.", ephemeral=True)
            return
        if key == "item":
            await interaction.response.defer(ephemeral=True, thinking=True)
            out = await self.cog.buy_item(self.ctx.guild, self.ctx.author, item)
            if out.ok:
                await self.cog.receipt(interaction, self.ctx.guild, self.ctx.author, out)
            else:
                await interaction.followup.send(embed=problem(out.title, out.body), ephemeral=True)


class DetailModal(discord.ui.Modal):
    PROMPTS = {"colour": ("Colour", "#ff7ab6, or two for a gradient"),
               "role": ("Role name and colour", "Night Owl #6c5ce7"),
               "voice": ("New channel name", "movie night"),
               "sticky": ("Your message", "say hi to everyone")}

    def __init__(self, cog: MoneyShop, ctx, key: str) -> None:
        super().__init__(title=PERKS[key].name[:45], timeout=300)
        self.cog, self.ctx, self.key = cog, ctx, key
        label, hint = self.PROMPTS[key]
        self.field = discord.ui.TextInput(label=label, placeholder=hint, max_length=STICKY_MAX if key == "sticky"
                                          else 60, style=discord.TextStyle.paragraph if key == "sticky"
                                          else discord.TextStyle.short)
        self.add_item(self.field)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(thinking=True)
        guild, member = self.ctx.guild, self.ctx.author
        fn = {"colour": self.cog.buy_colour, "role": self.cog.buy_role, "voice": self.cog.buy_voice,
              "sticky": self.cog.buy_sticky}[self.key]
        out = await fn(guild, member, str(self.field.value))
        if out.ok:
            await self.cog.receipt(interaction, guild, member, out)
        else:
            await interaction.followup.send(embed=problem(out.title, out.body))


# admin: items

class ItemAdmin(commands.Cog, name="MoneyItems"):
    """`economy item …`: admins add and remove their own shop items from Discord."""

    def __init__(self, bot) -> None:
        self.bot = bot

    @commands.group(name="shopitem", aliases=["shopitems"], invoke_without_command=True, case_insensitive=True,
                    help="Admins: add or remove the shop's own items")
    @commands.guild_only()
    @moderator("manage_guild")
    async def shopitem(self, ctx: commands.Context) -> None:
        money = self.bot.get_cog("Money")
        conf = money.conf(ctx.guild.id)
        theme = money.theme(ctx.guild.id)
        items = items_of(conf)
        p = money.p(ctx)
        lines = [f"`{i}.` **{clean_name(it['name'], 40)}** · {theme.amount(int(it.get('price') or 0))}"
                 + (f" · <@&{it['role']}>" if it.get("role") else "")
                 + (f" · {duration(float(it['days']))}" if it.get("days") else "")
                 for i, it in enumerate(items, 1)] or ["No items yet."]
        lines += ["", f"`{p}shopitem add <price> <name> [@role] [7d]` · `{p}shopitem remove <number>`",
                  "-# Stock, one-each and descriptions are on the dashboard."]
        await ctx.reply(embed=embed(f"🛍️ {theme.shop}: items", "\n".join(lines)),
                        allowed_mentions=discord.AllowedMentions.none())

    @shopitem.command(name="add", help="Add an item: <price> <name> [@role] [7d]")
    @moderator("manage_guild")
    async def item_add(self, ctx: commands.Context, price: str, *, rest: str) -> None:
        from .money import parse_amount
        money = self.bot.get_cog("Money")
        value = parse_amount(price)
        if value is None:
            await ctx.reply(embed=problem("What price?", f"`{money.p(ctx)}shopitem add 500 Shoutout`"))
            return
        days = 0.0
        m = re.search(r"\b(\d{1,3})d\b", rest)
        if m:
            days = float(m.group(1))
            rest = (rest[:m.start()] + rest[m.end():]).strip()
        role = None
        m = re.search(r"<@&(\d+)>", rest)
        if m:
            role = ctx.guild.get_role(int(m.group(1)))
            rest = (rest[:m.start()] + rest[m.end():]).strip()
            if role is None or role >= ctx.guild.me.top_role or role.permissions.administrator or role.managed:
                await ctx.reply(embed=problem("Can't hand that role out", "Pick a role below SYKE's, without admin "
                                                                          "powers."))
                return
            if ctx.author.id != ctx.guild.owner_id and role >= ctx.author.top_role:
                await ctx.reply(embed=problem("Above you", "Pick a role below your own top role."))
                return
        name = clean_name(rest, 40)
        if not name:
            await ctx.reply(embed=problem("Name it", f"`{money.p(ctx)}shopitem add 500 Shoutout`"))
            return
        items = [dict(i) for i in items_of(money.conf(ctx.guild.id))]
        if len(items) >= 20:
            await ctx.reply(embed=problem("That's plenty", "A shop can have 20 items. Remove one first."))
            return
        items.append({"id": f"{int(time.time() * 1000):x}", "name": name, "price": value, "role": role.id if role else None,
                      "days": days or 0, "stock": None, "once": False, "about": ""})
        self.bot.storage.update_config(ctx.guild.id, CONFIG, items=items)
        await ctx.reply(embed=embed("Added", f"**{name}** is in the shop for {money.theme(ctx.guild.id).amount(value)}"
                                    + (f" and comes with {role.mention}" if role else "")
                                    + (f" for {duration(days)}" if days else "") + ".", OK),
                        allowed_mentions=discord.AllowedMentions.none())

    @shopitem.command(name="remove", aliases=["delete"], help="Remove an item by its number")
    @moderator("manage_guild")
    async def item_remove(self, ctx: commands.Context, number: int) -> None:
        money = self.bot.get_cog("Money")
        items = [dict(i) for i in items_of(money.conf(ctx.guild.id))]
        if not 1 <= number <= len(items):
            await ctx.reply(embed=problem("Which one?", f"See the numbers with `{money.p(ctx)}shopitem`."))
            return
        gone = items.pop(number - 1)
        self.bot.storage.update_config(ctx.guild.id, CONFIG, items=items)
        await ctx.reply(embed=embed("Removed", f"**{clean_name(gone['name'], 40)}** is out of the shop.", WARN))
