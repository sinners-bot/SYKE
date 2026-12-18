"""VoiceMaster: Join-to-Create channels, with a role that can't see them."""

import tempfile
import types

import discord
import pytest

from syke.storage import Storage
from syke.voicemaster import VoiceMaster, _hidden_overwrite


def _cog():
    bot = types.SimpleNamespace(storage=Storage(tempfile.mktemp(suffix=".db")), guilds=[],
                                prefix_for=lambda gid: "$")
    cog = VoiceMaster.__new__(VoiceMaster)
    cog.bot = bot
    cog.storage = bot.storage
    cog._last_create = {}
    cog._busy = set()
    return cog


def test_owner_tracking_roundtrips():
    cog = _cog()
    cog._set_owner(1, 100, 7)
    assert cog._owner_of(1, 100) == 7
    cog._set_owner(1, 100, None)
    assert cog._owner_of(1, 100) is None


def test_can_control_owner_and_mods():
    cog = _cog()
    cog._set_owner(1, 100, 7)
    ch = types.SimpleNamespace(id=100, guild=types.SimpleNamespace(id=1))
    owner = types.SimpleNamespace(id=7, guild_permissions=types.SimpleNamespace(manage_channels=False, administrator=False))
    mod = types.SimpleNamespace(id=9, guild_permissions=types.SimpleNamespace(manage_channels=True, administrator=False))
    rando = types.SimpleNamespace(id=8, guild_permissions=types.SimpleNamespace(manage_channels=False, administrator=False))
    assert cog._can_control(owner, ch) and cog._can_control(mod, ch) and not cog._can_control(rando, ch)


class Obj:          # hashable stand-in (SimpleNamespace isn't, so it can't be an overwrite key)
    def __init__(self, **kw):
        self.__dict__.update(kw)


async def test_join_to_create_makes_a_channel_hidden_from_the_role():
    cog = _cog()
    created = {}

    class Chan:
        def __init__(self, cid, overwrites=None, **kw):
            self.id, self.overwrites, self.members = cid, overwrites or {}, []
            self.sent = []
        async def send(self, **kw):
            self.sent.append(kw)

    role = Obj(id=555, name="unverified", is_default=lambda: False)
    moved = []

    class Guild:
        id = 1
        me = Obj(id=999)
        def get_channel(self, cid):
            return hub if cid == 50 else (cat if cid == 60 else None)
        def get_role(self, rid):
            return role if rid == 555 else None
        async def create_voice_channel(self, name, *, category, overwrites, user_limit, reason):
            ch = Chan(123, overwrites); created["ch"] = ch; created["name"] = name
            created["overwrites"] = overwrites; return ch

    cat = types.SimpleNamespace(id=60)
    hub = types.SimpleNamespace(id=50, category=cat)
    guild = Guild()
    async def move_to(channel, reason=""):
        moved.append(channel.id)
    member = Obj(id=7, bot=False, display_name="Ada", guild=guild, move_to=move_to, mention="<@7>")
    cfg = {"hub": 50, "category": 60, "hidden_role": 555}
    cog.storage.update_config(1, "voicemaster", **cfg)
    await cog._create_for(member, cfg)

    assert created["name"] == "Ada's channel" and moved == [123]        # created and moved in
    assert cog._owner_of(1, 123) == 7                                   # ownership recorded
    ov = created["overwrites"]
    assert role in ov and ov[role].view_channel is False and ov[role].connect is False   # the role can't see it
    assert member in ov and ov[member].connect is True
    assert created["ch"].sent                                                   # control panel posted
    card = created["ch"].sent[0]["view"]
    ids = {getattr(i, "custom_id", None) for i in card.walk_children()}
    assert {"vm:lock", "vm:unlock", "vm:hide", "vm:reveal", "vm:limit", "vm:rename", "vm:claim"} <= ids
    labels = {getattr(i, "label", None) for i in card.walk_children()}
    assert {"Lock", "Hide", "Limit", "Rename", "Claim"} <= labels               # labelled, not just emoji
    assert all(i.callback is not None for i in card.walk_children() if isinstance(i, discord.ui.Button))


async def test_cleanup_deletes_an_empty_channel():
    cog = _cog()
    cog._set_owner(1, 123, 7)
    deleted = []

    class Chan:
        id = 123
        guild = types.SimpleNamespace(id=1)
        members = []        # empty
        async def delete(self, reason=""):
            deleted.append(self.id)
    await cog._maybe_cleanup(Chan())
    assert deleted == [123] and cog._owner_of(1, 123) is None


async def test_cleanup_keeps_a_busy_channel():
    cog = _cog()
    cog._set_owner(1, 123, 7)
    deleted = []

    class Chan:
        id = 123
        guild = types.SimpleNamespace(id=1)
        members = [types.SimpleNamespace(bot=False)]     # someone still there
        async def delete(self, reason=""):
            deleted.append(self.id)
    await cog._maybe_cleanup(Chan())
    assert deleted == [] and cog._owner_of(1, 123) == 7
