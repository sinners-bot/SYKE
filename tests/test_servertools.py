"""Bump reminder and counter channels."""

import tempfile
import time
import types

import discord

from syke.servertools import DISBOARD_ID, ServerTools, count_for, counter_name, is_bump_done
from syke.storage import Storage


class Chan:
    def __init__(self, cid=10, name="general"):
        self.id, self.name, self.mention, self.sent, self.edits = cid, name, f"<#{cid}>", [], []

    async def send(self, content=None, embed=None, allowed_mentions=None, view=None):
        self.sent.append((content, embed if embed is not None else getattr(view, "card", None), allowed_mentions, view))

    async def edit(self, name=None, reason=None):
        self.edits.append(name)
        self.name = name


class Guild:
    def __init__(self, channels, members=()):
        self.id, self.member_count, self.premium_subscription_count = 1, 1234, 7
        self._channels = {c.id: c for c in channels}
        self.members, self.chunked = list(members), True
        self.roles = [object()] * 6
        self.role = types.SimpleNamespace(id=77, mention="<@&77>")
        self.name, self.people = "Test Server", {}

    def get_member(self, uid):
        return self.people.get(uid)

    channels = property(lambda self: list(self._channels.values()))

    def get_channel(self, cid):
        return self._channels.get(cid)

    def get_role(self, rid):
        return self.role if rid == 77 else None


def _cog(guild):
    st = Storage(tempfile.mktemp(suffix=".db"))
    return ServerTools(types.SimpleNamespace(storage=st, guilds=[guild], prefix_for=lambda gid: "!",
                                             user=types.SimpleNamespace(id=1))), st


def _disboard(guild, chan, bumper_id=7, text="Bump done! :thumbsup:"):
    return types.SimpleNamespace(
        guild=guild, channel=chan, content="", author=types.SimpleNamespace(id=DISBOARD_ID, bot=True, name="DISBOARD",
                                                                            display_name="DISBOARD"),
        embeds=[types.SimpleNamespace(title="DISBOARD: The Public Server List", description=text)],
        interaction_metadata=types.SimpleNamespace(user=types.SimpleNamespace(id=bumper_id, mention=f"<@{bumper_id}>")))


def test_bump_detection():
    g, ch = Guild([]), Chan()
    assert is_bump_done(_disboard(g, ch))
    assert not is_bump_done(_disboard(g, ch, text="Please wait another 1 hour until the server can be bumped"))
    fake = _disboard(g, ch)
    fake.author = types.SimpleNamespace(id=123)                  # someone pretending to be DISBOARD
    assert not is_bump_done(fake)


async def test_bump_flow():
    ch = Chan()
    g = Guild([ch])
    cog, st = _cog(g)
    await cog.on_message(_disboard(g, ch))
    assert ch.sent == []                                          # off by default
    st.update_config(1, "bump", enabled=True, role=77)
    await cog.on_message(_disboard(g, ch))
    assert "Thanks <@7>" in ch.sent[-1][1].description and ch.sent[-1][2].roles is False
    cfg = st.get_config(1, "bump")
    due = cfg["services"][str(DISBOARD_ID)]["next_at"]
    assert cfg["counts"] == {"7": 1} and due > time.time() + 7000
    assert await cog.remind_due(time.time()) == 0                 # not two hours yet
    assert await cog.remind_due(due + 1) == 1
    content, card, mentions, _ = ch.sent[-1]
    assert content == "<@&77>" and card.title == "Time to bump" and "DISBOARD" in card.description
    assert mentions.everyone is False
    assert await cog.remind_due(due + 100) == 0                   # reminded once only


def _other_bot(guild, chan, text, command="bump", bumper_id=8, bot_id=555, name="Discadia"):
    return types.SimpleNamespace(
        guild=guild, channel=chan, content="", author=types.SimpleNamespace(id=bot_id, bot=True, name=name,
                                                                            display_name=name),
        embeds=[types.SimpleNamespace(title=name, description=text, fields=[], footer=None)],
        interaction=types.SimpleNamespace(name=command),
        interaction_metadata=types.SimpleNamespace(user=types.SimpleNamespace(id=bumper_id, mention=f"<@{bumper_id}>",
                                                                             bot=False)))


async def test_other_listing_bots_and_their_waits():
    ch = Chan()
    g = Guild([ch])
    cog, st = _cog(g)
    st.update_config(1, "bump", enabled=True)
    now = time.time()
    await cog.on_message(_other_bot(g, ch, "Server bumped! You can bump again in 3 hours."))
    svc = st.get_config(1, "bump")["services"]["555"]
    assert svc["name"] == "Discadia" and abs(svc["next_at"] - (now + 3 * 3600)) < 60
    assert "on **Discadia**" in ch.sent[-1][1].description
    # a failed bump isn't counted, but its wait fixes the timer
    await cog.on_message(_other_bot(g, ch, "Please wait another 1h 30m before bumping again."))
    cfg = st.get_config(1, "bump")
    assert cfg["counts"] == {"8": 1} and abs(cfg["services"]["555"]["next_at"] - (now + 5400)) < 60
    # a bot answering some other command is ignored
    before = len(ch.sent)
    await cog.on_message(_other_bot(g, ch, "Here is your leaderboard", command="leaderboard", bot_id=556, name="Mee"))
    assert len(ch.sent) == before and "556" not in st.get_config(1, "bump")["services"]
    # admins can set a bot's wait
    bot_member = types.SimpleNamespace(id=555, bot=True, display_name="Discadia", mention="<@555>")
    ctx = types.SimpleNamespace(guild=g, replies=[])

    async def reply(*a, **kw):
        ctx.replies.append(kw.get("embed"))
    ctx.reply = reply
    await cog.bump_cooldown.callback(cog, ctx, bot_member, wait="24h")
    assert st.get_config(1, "bump")["services"]["555"]["cooldown"] == 86400


async def test_vote_reminders():
    ch = Chan()
    g = Guild([ch])
    cog, st = _cog(g)
    st.update_config(1, "bump", enabled=True)
    ctx = types.SimpleNamespace(guild=g, replies=[])

    async def reply(*a, **kw):
        ctx.replies.append(kw.get("embed") or getattr(kw.get("view"), "card", None))
    ctx.reply = reply
    await cog.vote_add.callback(cog, ctx, "topgg")
    site = st.get_config(1, "bump")["sites"][0]
    assert site["url"] == "https://top.gg/servers/1/vote" and site["cooldown"] == 12 * 3600
    # the bump thanks card carries the vote link and the I voted button
    await cog.on_message(_disboard(g, ch))
    view = ch.sent[-1][3]
    kids = list(view.walk_children())
    assert any(getattr(b, "url", None) == site["url"] for b in kids)
    assert any(isinstance(b, discord.ui.DynamicItem) and b.item.custom_id == "syke:vote:topgg" for b in kids)
    # pressing I voted: a DM when the vote is ready again
    dms = []

    class Member:
        id, mention = 7, "<@7>"

        async def send(self, **kw):
            dms.append(kw)
    g.people[7] = Member()
    said = cog.voted(g, g.people[7], "topgg", 10)
    assert "DM you" in said and "already" in cog.voted(g, g.people[7], "topgg", 10)
    assert await cog.vote_due(time.time()) == 0
    assert await cog.vote_due(time.time() + 12 * 3600 + 5) == 1 and dms
    assert await cog.vote_due(time.time() + 13 * 3600) == 0       # once only


def test_counts_and_names():
    members = [types.SimpleNamespace(bot=False)] * 3 + [types.SimpleNamespace(bot=True)] * 2
    g = Guild([Chan(1), Chan(2)], members)
    assert count_for(g, "members") == 1234 and count_for(g, "humans") == 3 and count_for(g, "bots") == 2
    assert count_for(g, "boosts") == 7 and count_for(g, "channels") == 2 and count_for(g, "roles") == 5
    assert counter_name("👥 Members: {count}", 1234) == "👥 Members: 1,234"


async def test_counters_refresh_only_when_changed_and_forget_deleted_channels():
    counter = Chan(20, "👥 Members: 1,000")
    g = Guild([counter])
    cog, st = _cog(g)
    st.update_config(1, "counters", items=[{"channel": 20, "kind": "members", "template": "👥 Members: {count}"},
                                           {"channel": 99, "kind": "bots", "template": "🤖 Bots: {count}"}])
    assert await cog.refresh(g) == 1 and counter.name == "👥 Members: 1,234"
    assert await cog.refresh(g) == 0                              # unchanged: no rename spent
    assert [i["channel"] for i in st.get_config(1, "counters")["items"]] == [20]
