"""Stand-ins for the Discord objects the economy touches."""

from __future__ import annotations

import types
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import discord

NS = types.SimpleNamespace
GID = 42


class Role:
    _next = 500

    def __init__(self, name="role", colour=0, position=1, guild=None):
        Role._next += 1
        self.id = Role._next
        self.name, self.colour, self.position, self.guild = name, discord.Colour(colour), position, guild
        self.managed = False
        self.permissions = discord.Permissions.none()
        self.mention = f"<@&{self.id}>"
        self.deleted = False

    async def edit(self, **kw):
        if "name" in kw:
            self.name = kw["name"]
        if "colour" in kw:
            self.colour = kw["colour"]

    async def delete(self, reason=None):
        self.deleted = True
        if self.guild is not None:
            self.guild.roles = [r for r in self.guild.roles if r is not self]

    def __ge__(self, other):
        return self.position >= other.position

    def __lt__(self, other):
        return self.position < other.position

    def is_default(self):
        return False


class Member:
    def __init__(self, uid, name="Ada", *, bot=False, joined_days=60, admin=False):
        self.id, self.display_name, self.name, self.bot = uid, name, name.lower(), bot
        self.mention = f"<@{uid}>"
        self.roles: list = []
        self.joined_at = datetime.now(timezone.utc) - timedelta(days=joined_days)
        self.voice = None
        self.top_role = Role("top", position=2)
        perms = discord.Permissions.all() if admin else discord.Permissions.none()
        self.guild_permissions = perms
        self.sent: list = []

    async def add_roles(self, *roles, reason=None):
        self.roles += [r for r in roles if r not in self.roles]

    async def remove_roles(self, *roles, reason=None):
        self.roles = [r for r in self.roles if r not in roles]

    async def send(self, text=None, **kw):
        self.sent.append(text)


class Emoji:
    def __init__(self, eid, name, animated=False, guild=None):
        self.id, self.name, self.animated, self.available, self.guild = eid, name, animated, True, guild

    def __str__(self):
        return f"<{'a' if self.animated else ''}:{self.name}:{self.id}>"

    async def delete(self, reason=None):
        self.guild.emojis = [e for e in self.guild.emojis if e is not self]


class Channel:
    def __init__(self, cid, name="general", kind="text"):
        self.id, self.name, self.kind = cid, name, kind
        self.type = discord.ChannelType.voice if kind == "voice" else discord.ChannelType.text
        self.mention = f"<#{cid}>"
        self.sent: list = []
        self.members: list = []
        self.parent_id = None
        self.overwrites: dict = {}

    def permissions_for(self, who):
        return discord.Permissions.all()

    async def send(self, content=None, **kw):
        self.sent.append({"content": content, **kw})
        return NS(id=len(self.sent))

    async def edit(self, **kw):
        if "name" in kw:
            self.name = kw["name"]

    def get_partial_message(self, mid):
        return NS(delete=_noop)

    def overwrites_for(self, who):
        return self.overwrites.get(who.id, discord.PermissionOverwrite())

    async def set_permissions(self, who, overwrite=None, reason=None):
        if overwrite is None:
            self.overwrites.pop(who.id, None)
        else:
            self.overwrites[who.id] = overwrite


class VoiceChannel(Channel):
    def __init__(self, cid, name="Lounge"):
        Channel.__init__(self, cid, name, "voice")


class TextChannel(Channel):
    def __init__(self, cid, name="general"):
        Channel.__init__(self, cid, name, "text")


async def _noop(*a, **k):
    return None


class Guild:
    def __init__(self, gid=GID, name="Sakura Lounge"):
        self.id, self.name = gid, name
        self.icon = None
        self.description = None
        self.features: list = []
        self.emojis: list = []
        self.emoji_limit = 50
        self.members: dict = {}
        self.roles: list = []
        self.channels: list = []
        self.voice_channels: list = []
        self.afk_channel = None
        self.voice_client = None
        self.owner_id = 1
        self.me = Member(999, "SYKE", bot=True, admin=True)
        self.me.top_role = Role("SYKE", position=20)
        self.made_emojis: list = []

    def add(self, *members):
        for m in members:
            self.members[m.id] = m
        return self

    def get_member(self, uid):
        return self.members.get(uid)

    def get_role(self, rid):
        return next((r for r in self.roles if r.id == rid), None)

    def get_channel(self, cid):
        return next((c for c in self.channels + self.voice_channels if c.id == cid), None)

    async def create_role(self, name="role", colour=None, permissions=None, reason=None, **kw):
        role = Role(name, getattr(colour, "value", 0), 5, guild=self)
        self.roles.append(role)
        return role

    async def edit_role_positions(self, positions, reason=None):
        for role, pos in positions.items():
            role.position = pos

    async def create_custom_emoji(self, name, image, reason=None):
        e = Emoji(9000 + len(self.emojis), name, guild=self)
        self.emojis.append(e)
        self.made_emojis.append(e)
        return e


class Ctx:
    def __init__(self, guild, author, channel=None, attachments=()):
        self.guild, self.author = guild, author
        self.channel = channel or TextChannel(10)
        self.message = NS(attachments=list(attachments))
        self.replies: list = []
        self.sent: list = []
        self.prefix = self.clean_prefix = "!"
        self.interaction = None

    def typing(self):
        class T:
            async def __aenter__(s):
                return s

            async def __aexit__(s, *a):
                return False
        return T()

    async def reply(self, content=None, **kw):
        card = kw.get("embed") or getattr(kw.get("view"), "card", None)
        self.replies.append(card if card is not None else content)
        self.sent.append(kw)
        return NS(id=len(self.sent), edit=_noop)

    send = reply


async def make_bot(tmp_path):
    from syke.bot import Syke
    from syke.config import load_settings
    from syke.money import Money
    from syke.money_cards import MoneyCards
    from syke.money_cosmetics import MoneyWardrobe
    from syke.money_income import MoneyIncome
    from syke.money_goals import MoneyGoals
    from syke.money_shop import MoneyShop
    settings = replace(load_settings(), db_path=str(tmp_path / "m.db"), ai_provider="none", web_enabled=False)
    bot = Syke(settings)
    bot._connection.user = NS(id=999, mention="<@999>", name="SYKE")
    cogs = {}
    bot.get_cog = lambda name: cogs.get(name)
    bot.dispatched = []
    bot.dispatch = lambda *a, **k: bot.dispatched.append(a)
    money = Money(bot)

    async def no_image(url):
        return None
    money.image = no_image
    cogs.update(Money=money, MoneyShop=MoneyShop(bot), MoneyCards=MoneyCards(bot), MoneyGoals=MoneyGoals(bot),
                MoneyWardrobe=MoneyWardrobe(bot), MoneyIncome=MoneyIncome(bot))
    return bot, cogs
