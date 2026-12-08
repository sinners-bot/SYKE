"""Join & leave announcements in a chosen channel."""

import tempfile
import time
import types
from datetime import datetime, timedelta, timezone

import discord
import pytest

from syke import memberlog
from syke.memberlog import MemberLog, ago
from syke.storage import Storage


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    monkeypatch.setattr(memberlog, "INVITE_WAIT", 0)
    monkeypatch.setattr(memberlog, "AUDIT_WAIT", 0)


class Perms:
    def __init__(self, **kw):
        self.view_channel = self.send_messages = self.embed_links = True
        self.view_audit_log = False
        self.administrator = False
        self.__dict__.update(kw)


class Channel:
    def __init__(self, cid=50, perms=None):
        self.id, self.mention, self.sent, self._perms = cid, f"<#{cid}>", [], perms or Perms()
        self.guild = None

    def permissions_for(self, who):
        return self._perms

    async def send(self, embed=None, content=None, **kw):
        self.sent.append(embed)
        self.contents = getattr(self, "contents", []) + [content]


class Role:
    def __init__(self, rid):
        self.id, self.mention = rid, f"<@&{rid}>"


class Guild:
    def __init__(self, channel, audit=()):
        self.id, self.name, self.member_count = 1, "Test Server", 42
        self.me = types.SimpleNamespace(guild_permissions=Perms())
        self.channel, self._audit = channel, list(audit)
        channel.guild = self

    def get_channel(self, cid):
        return self.channel if cid == self.channel.id else None

    async def audit_logs(self, limit=5, action=None):
        for e in self._audit:
            if e.action == action:
                yield e


def _member(guild, uid=7, created_days=400, joined_days=30, bot=False, roles=()):
    now = datetime.now(timezone.utc)
    return types.SimpleNamespace(
        id=uid, name="ada", display_name="Ada", mention=f"<@{uid}>", bot=bot, guild=guild,
        created_at=now - timedelta(days=created_days), joined_at=now - timedelta(days=joined_days),
        display_avatar=types.SimpleNamespace(url="https://cdn.discordapp.com/a.png"),
        roles=[Role(1), *roles])


def _cog():
    st = Storage(tempfile.mktemp(suffix=".db"))
    bot = types.SimpleNamespace(storage=st, prefix_for=lambda gid: "!", intents=types.SimpleNamespace(members=True))
    return MemberLog(bot), st


def test_ago():
    assert ago(30) == "a few seconds"
    assert ago(3 * 86400) == "3 days"
    assert ago(400 * 86400) == "1 year"


async def test_join_announced_with_inviter_and_new_account_flag():
    cog, st = _cog()
    ch = Channel()
    g = Guild(ch)
    st.update_config(1, memberlog.KEY, join_channel=50)
    m = _member(g, created_days=2, joined_days=0)
    st.remember_join(1, 7, inviter_id=99, inviter_name="Bob", code="abc", kind="user",
                     joined_at=m.joined_at.timestamp())
    await cog.on_member_join(m)
    card = ch.sent[-1]
    assert card.title == "📥 Member joined" and "<@7>" in card.description and "#42" in card.description
    fields = {f.name: f.value for f in card.fields}
    assert "new account" in fields["Account created"] and fields["Invited by"] == "<@99>"


async def test_stale_invite_record_is_not_shown():
    cog, st = _cog()
    ch = Channel()
    g = Guild(ch)
    st.update_config(1, memberlog.KEY, join_channel=50)
    m = _member(g, joined_days=0)
    st.remember_join(1, 7, inviter_id=99, inviter_name="Bob", code="abc", kind="user",
                     joined_at=time.time() - 90 * 86400)          # from a previous visit
    await cog.on_member_join(m)
    assert "Invited by" not in {f.name for f in ch.sent[-1].fields}


async def test_leave_announced_with_stay_and_roles():
    cog, st = _cog()
    ch = Channel()
    g = Guild(ch)
    st.update_config(1, memberlog.KEY, leave_channel=50)
    await cog.on_member_remove(_member(g, joined_days=40, roles=[Role(5)]))
    card = ch.sent[-1]
    assert card.title == "📤 Member left" and "Ada" in card.description and "42" in card.description
    fields = {f.name: f.value for f in card.fields}
    assert fields["Was here for"].startswith("1 month") and "<@&5>" in fields["Roles (1)"]


async def test_leave_says_kicked_when_audit_log_shows_it():
    cog, st = _cog()
    ch = Channel()
    entry = types.SimpleNamespace(action=discord.AuditLogAction.kick, target=types.SimpleNamespace(id=7),
                                  created_at=datetime.now(timezone.utc), user=types.SimpleNamespace(mention="<@3>"),
                                  reason="spam")
    g = Guild(ch, audit=[entry])
    g.me.guild_permissions.view_audit_log = True
    st.update_config(1, memberlog.KEY, leave_channel=50)
    await cog.on_member_remove(_member(g))
    card = ch.sent[-1]
    assert card.title == "👢 Member kicked"
    assert {f.name: f.value for f in card.fields}["By"] == "<@3> — spam"


async def test_custom_lines_and_off_and_unpostable_channel():
    cog, st = _cog()
    ch = Channel()
    g = Guild(ch)
    st.update_config(1, memberlog.KEY, join_channel=50, leave_channel=50,
                     join_text="hi {name} from {server} ({age} old)", leave_text="bye {mention} after {stayed}")
    await cog.on_member_join(_member(g, created_days=10))
    await cog.on_member_remove(_member(g, joined_days=3))
    assert ch.sent[-2].description == "hi Ada from Test Server (1 week old)"
    assert ch.sent[-1].description == "bye <@7> after 3 days"
    st.update_config(1, memberlog.KEY, join_channel=None, leave_channel=None)        # off: nothing posted
    await cog.on_member_join(_member(g))
    assert len(ch.sent) == 2
    blocked = Channel(perms=Perms(send_messages=False))
    g2 = Guild(blocked)
    st.update_config(1, memberlog.KEY, join_channel=50)
    await cog.on_member_join(_member(g2))                           # can't post there: silently skipped
    assert blocked.sent == []


async def test_bot_joins_are_labelled():
    cog, st = _cog()
    ch = Channel()
    g = Guild(ch)
    st.update_config(1, memberlog.KEY, join_channel=50)
    await cog.on_member_join(_member(g, bot=True))
    assert ch.sent[-1].title == "🤖 Bot added"


async def test_setting_a_channel_checks_permissions():
    cog, st = _cog()
    replies = []

    async def reply(*a, **kw):
        replies.append(kw.get("embed"))
    blocked = Channel(perms=Perms(embed_links=False))
    g = Guild(blocked)
    ctx = types.SimpleNamespace(guild=g, reply=reply)
    await cog._set_channel(ctx, ("join_channel", "leave_channel"), blocked, "Join & leave")
    assert "can't post" in replies[-1].title and not st.get_config(1, memberlog.KEY)
    ok = Channel(cid=51)
    g.channel = ok
    await cog._set_channel(ctx, ("join_channel", "leave_channel"), ok, "Join & leave")
    assert st.get_config(1, memberlog.KEY) == {"join_channel": 51, "leave_channel": 51}
    assert "View Audit Log" in replies[-1].description          # tip, since SYKE can't read it here


async def test_embed_script_join_and_leave_lines():
    cog, st = _cog()
    ch = Channel()
    g = Guild(ch)
    st.update_config(1, memberlog.KEY, join_channel=50, leave_channel=50,
                     join_text="{embed}$v{title: Welcome {user.display_name}}$v{description: invited by {inviter}, "
                               "account {age} old}$v{content: hi {user.mention}}",
                     leave_text="{embed}$v{description: {user.name} left after {stayed}}")
    await cog.on_member_join(_member(g, created_days=10))
    await cog.on_member_remove(_member(g, joined_days=3))
    join, leave = ch.sent[-2], ch.sent[-1]
    assert join.title == "Welcome Ada" and join.description == "invited by someone, account 1 week old"
    assert leave.description == "ada left after 3 days"
