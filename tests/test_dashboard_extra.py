"""Feature switches, chat levels, giveaways, ticket history and stats, insights and the new dashboard routes."""

import asyncio
import time
import types

import discord
import pytest

from syke import features, insights, levels
from syke.giveaways import Giveaways, card, can_host
from syke.tickets import staff_report
from tests.test_api_manage import call, setup
from tests.test_serverbuild import GID

NS = types.SimpleNamespace


# --- feature switches ------------------------------------------------------------------------------------------

def test_feature_defaults_and_command_map(tmp_path):
    from syke.storage import Storage
    st = Storage(str(tmp_path / "f.db"))
    assert features.enabled(st, GID, "yap") and not features.enabled(st, GID, "levels")   # levels start off
    features.set_enabled(st, GID, "levels", True)
    features.set_enabled(st, GID, "music", False)
    state = features.states(st, GID)
    assert state["levels"] and not state["music"] and state["games"]
    assert features.enabled(st, None, "music")                                               # DMs: always on
    mapping = features.command_map({"music": ["play", "skip"], "games": ["guess", "help"]})
    assert mapping["play"] == "music" and mapping["rank"] == "levels" and "help" not in mapping
    assert features.find("XP").key == "levels" and features.find("Chat levels").key == "levels"
    assert features.find("nothing") is None
    with pytest.raises(KeyError):
        features.set_enabled(st, GID, "nope", True)


async def test_switched_off_commands_are_refused():
    from syke.bot import Syke
    gate = Syke.feature_gate
    bot = NS(feature_on=lambda gid, key: key != "music", command_feature=lambda name: (
        features.BY_KEY["music"] if name == "play" else None))
    play = NS(name="play", root_parent=None)
    ctx = NS(guild=NS(id=GID), command=play)
    with pytest.raises(features.FeatureOff) as off:
        await gate(bot, ctx)
    assert off.value.feature.key == "music"
    assert await gate(bot, NS(guild=NS(id=GID), command=NS(name="help", root_parent=None)))
    assert await gate(bot, NS(guild=None, command=play))                                    # DMs pass


# --- chat levels -----------------------------------------------------------------------------------------------

def test_level_curve():
    assert levels.to_next(0) == 100 and levels.to_next(1) == 155
    assert levels.level_of(0) == (0, 0, 100)
    assert levels.level_of(99)[0] == 0 and levels.level_of(100)[0] == 1
    assert levels.total_for(5) == sum(levels.to_next(n) for n in range(5))
    assert levels.level_of(levels.total_for(12))[:2] == (12, 0)
    assert levels.bar(5, 10, 10) == "▰" * 5 + "▱" * 5
    member = NS(mention="<@5>", display_name="Ada", name="ada", guild=NS(name="Cafe"))
    assert levels.render("{name} hit {level} in {server} {mention}", member, 3) == "Ada hit 3 in Cafe <@5>"
    assert levels.rewards_of({"rewards": {"10": "77", "5": 66, "x": 1}}) == {5: 66, 10: 77}


class Role:
    def __init__(self, rid, position=1, name="r"):
        self.id, self.position, self.name, self.managed = rid, position, name, False
        self.mention = f"<@&{rid}>"

    def is_default(self):
        return False

    def __lt__(self, other):
        return self.position < other.position


async def test_levels_earn_xp_level_up_and_give_roles(tmp_path):
    from syke.storage import Storage
    st = Storage(str(tmp_path / "l.db"))
    sent, added, removed = [], [], []
    bot = NS(storage=st, feature_on=lambda gid, key: features.enabled(st, gid, key), is_command_text=lambda g, t: False)
    cog = levels.Levels(bot)
    regular, veteran = Role(50, 2), Role(51, 3)
    guild = NS(id=GID, name="Cafe", get_role={50: regular, 51: veteran}.get,
               me=NS(top_role=Role(99, 10), guild_permissions=discord.Permissions(manage_roles=True)))
    channel = NS(id=10, send=lambda text, **k: asyncio.sleep(0, sent.append(text)))

    class Member(discord.Member):
        __slots__ = ()
    author = NS(id=5, bot=False, roles=[], mention="<@5>", display_name="Ada", name="ada", guild=guild)

    async def add_roles(*roles, reason=None):
        added.extend(roles)
        author.roles += list(roles)

    async def remove_roles(*roles, reason=None):
        removed.extend(roles)
    author.add_roles, author.remove_roles = add_roles, remove_roles
    message = NS(guild=guild, author=author, channel=channel, content="hello there", attachments=[])
    cog.earns = lambda m, c: True                                           # the fake member isn't a discord.Member
    await cog.on_message(message)
    assert st.level_row(GID, 5)[0] == 0                                     # levels are off by default
    features.set_enabled(st, GID, "levels", True)
    st.update_config(GID, levels.CONFIG, rewards={"1": 50, "2": 51}, stack=False)
    st.set_xp(GID, 5, 95)
    await cog.on_message(message)
    assert st.level_row(GID, 5)[0] >= 110 and sent == ["🎉 <@5> reached **level 1**!"]
    assert added == [regular]
    await cog.on_message(message)                                           # inside the cooldown: no XP
    assert len(sent) == 1
    await cog.give_rewards(author, 2, st.get_config(GID, levels.CONFIG))
    assert veteran in added and regular in removed                          # no stacking: only the highest


# --- giveaways -------------------------------------------------------------------------------------------------

class Post:
    def __init__(self, mid):
        self.id, self.edits = mid, []

    async def edit(self, **kwargs):
        self.edits.append(kwargs)

    def to_reference(self, **kwargs):
        return None


async def test_giveaway_runs_and_picks_winners(tmp_path):
    from syke.storage import Storage
    st = Storage(str(tmp_path / "g.db"))
    posts, said = {}, []
    members = {uid: NS(id=uid, bot=False, roles=[]) for uid in (1, 2, 3, 4)}

    class Channel:
        id, mention = 10, "<#10>"

        def permissions_for(self, me):
            return discord.Permissions(send_messages=True, embed_links=True)

        async def send(self, *args, **kwargs):
            if kwargs.get("embed") is not None:
                post = Post(500 + len(posts))
                posts[post.id] = (post, kwargs)
                return post
            said.append(args[0] if args else kwargs.get("content"))

        async def fetch_message(self, mid):
            return posts[mid][0]
    channel = Channel()
    guild = NS(id=GID, me=NS(), get_member=members.get, get_channel=lambda cid: channel if cid == 10 else None)
    bot = NS(storage=st, get_guild=lambda gid: guild, add_dynamic_items=lambda *a: None)
    cog = Giveaways(bot)
    with pytest.raises(ValueError):
        await cog.create(guild, channel, NS(id=9), "Nitro", 5)              # too short
    row = await cog.create(guild, channel, NS(id=9), "Nitro", 3600, winners=2)
    post, sent = posts[row["message_id"]]
    assert sent["embed"].title == "🎉 Nitro" and sent["view"].children[0].custom_id == f"syke:gw:{row['id']}"
    for uid in (1, 2, 3):
        assert st.toggle_entry(row["id"], uid)
    assert not st.toggle_entry(row["id"], 3)                                 # pressing again leaves
    assert st.entry_count(row["id"]) == 2
    st.update_giveaway(row["id"], ends_at=time.time() - 1)
    due = st.due_giveaways(time.time())
    assert [g["id"] for g in due] == [row["id"]]
    winners = await cog.finish(due[0])
    assert sorted(winners) == [1, 2] and "Congratulations" in said[-1]
    done = st.giveaway(row["id"])
    assert done["ended"] == 1 and sorted(done["winner_ids"]) == [1, 2] and st.due_giveaways(time.time()) == []
    assert "Winners:" in card(done, 2).description
    st.toggle_entry(row["id"], 4)
    rerolled = await cog.finish(done, reroll=1)
    assert rerolled == [4] and "New winner" in said[-1]
    assert can_host(NS(guild_permissions=discord.Permissions(manage_events=True)))
    assert not can_host(NS(guild_permissions=discord.Permissions.none()))


# --- ticket history and stats ----------------------------------------------------------------------------------

def test_staff_report():
    now = time.time()
    rows = [
        {"number": 1, "opener_id": 5, "opened_at": now - 900, "closed_at": now, "first_response": 120,
         "responder_id": 30, "claimed_by": 30, "closed_by": 30, "rating": 5},
        {"number": 2, "opener_id": 6, "opened_at": now - 600, "closed_at": now, "first_response": 300,
         "responder_id": 31, "claimed_by": None, "closed_by": 6, "rating": 3},
        {"number": 3, "opener_id": 7, "opened_at": now - 60, "closed_at": now, "first_response": None,
         "responder_id": None, "claimed_by": None, "closed_by": 7, "rating": None},
    ]
    report = staff_report(rows)
    assert report["closed"] == 3 and report["rating"] == 4.0 and report["ratings"] == 2
    assert report["first_response"] == 300 and report["resolution"] == 600
    by_id = {r["id"]: r for r in report["staff"]}
    assert by_id[30]["handled"] == 1 and by_id[30]["rating"] == 5 and by_id[30]["first_response"] == 120
    assert by_id[31]["handled"] == 1 and 6 not in by_id and 7 not in by_id      # members closing their own


async def test_quiet_tickets_get_warned_then_closed(tmp_path):
    from tests.test_community_tools import GID, Channel, Guild, Member, make_bot
    from syke import tickets
    bot = make_bot(tmp_path)
    cog = tickets.Tickets(bot)
    panel_ch = Channel(10, "support")
    member = Member(5, "lu")
    guild = Guild([panel_ch], [], [member])
    guild.me = Member(999, "syke")
    bot._connection._guilds = {GID: guild}
    bot.storage.update_config(GID, tickets.CONFIG, channel=10, mode="threads", keep=True, autoclose=24)
    await cog.open_ticket(guild, member, "")
    thread = panel_ch.threads[0]
    guild.get_thread = lambda tid: thread if tid == thread.id else None
    now = time.time()
    assert await cog.close_quiet(now + 3600) == 0 and len(thread.sent) == 1     # not quiet long enough
    await cog.close_quiet(now + 25 * 3600)
    assert "Still need help?" in thread.sent[-1].kwargs["embed"].title
    assert await cog.close_quiet(now + 25 * 3600 + 1800) == 0                    # still inside the warning hour
    assert await cog.close_quiet(now + 26 * 3600 + 60) == 1
    assert cog.config(GID)["open"] == {}
    history = bot.storage.ticket_rows(GID)
    assert history[0]["number"] == 1 and history[0]["closed_by"] == 999


async def test_staff_reply_and_rating_are_recorded(tmp_path):
    from tests.test_community_tools import GID, Channel, Guild, Member, Role, make_bot
    from syke import tickets
    bot = make_bot(tmp_path)
    cog = tickets.Tickets(bot)
    panel_ch = Channel(10, "support")
    member, staff = Member(5, "lu"), Role(77, "Staff")
    mod = Member(30, "mod", roles=[staff])
    guild = Guild([panel_ch], [staff], [member, mod])
    bot.storage.update_config(GID, tickets.CONFIG, channel=10, staff=77, mode="threads", keep=True)
    await cog.open_ticket(guild, member, "")
    thread = panel_ch.threads[0]
    await cog.ticket_activity(NS(guild=guild, author=member, channel=thread))
    assert not cog.config(GID)["open"][str(thread.id)].get("first_at")          # the member themselves
    await cog.ticket_activity(NS(guild=guild, author=mod, channel=thread))
    ticket = cog.config(GID)["open"][str(thread.id)]
    assert ticket["first_at"] and ticket["responder"] == 30
    await cog.close_ticket(thread, mod, None)
    row = bot.storage.ticket_rows(GID)[0]
    assert row["responder_id"] == 30 and row["first_response"] is not None and row["closed_by"] == 30
    modal = []
    interaction = NS(user=member, response=NS(send_modal=lambda m: asyncio.sleep(0, modal.append(m)),
                                              send_message=lambda *a, **k: asyncio.sleep(0)))
    bot.get_guild = lambda gid: guild
    await cog.rate(interaction, GID, 1, 4)
    assert bot.storage.ticket_rows(GID)[0]["rating"] == 4 and modal
    stranger = NS(user=mod, response=NS(send_message=lambda *a, **k: asyncio.sleep(0, modal.append("no"))))
    await cog.rate(stranger, GID, 1, 1)
    assert modal[-1] == "no" and bot.storage.ticket_rows(GID)[0]["rating"] == 4


# --- insights --------------------------------------------------------------------------------------------------

def test_insights_counts_and_build(tmp_path):
    from syke.storage import Storage
    st = Storage(str(tmp_path / "i.db"))
    counts = insights.Counts()
    now = time.time()
    for _ in range(3):
        counts.add(GID, "msg", "10", now=now)
    counts.add(GID, "user", "5", now=now)
    counts.add(GID, "join", now=now)
    counts.add(GID, "cmd", "rank", now=now)
    st.bump_stats(counts.drain())
    counts.add(GID, "msg", "10", now=now)                                     # not written yet: still counted
    st.add_case(GID, 5, 30, "warn", "be nice")
    st.add_case(GID, 6, 999, "automod (filter)", "bad word")
    member = NS(display_name="Ada", display_avatar=NS(url="https://a"))
    guild = NS(id=GID, member_count=42, get_channel=lambda cid: NS(name="general") if cid == 10 else None,
               get_member=lambda uid: member if uid == 5 else None)
    bot = NS(storage=st, stat_counts=counts, tz_for=lambda gid: __import__("zoneinfo").ZoneInfo("UTC"))
    data = insights.build(bot, guild, 7, now)
    assert len(data["days"]) == 7 and data["activity"]["messages"][-1] == 4 and data["activity"]["total"] == 4
    assert data["activity"]["channels"] == [{"name": "#general", "count": 4}]
    assert data["activity"]["members"][0]["name"] == "Ada" and data["members"]["joins"][-1] == 1
    assert data["members"]["count"] == 42 and data["moderation"]["total"] == 2
    assert data["moderation"]["automod"] == [{"name": "filter", "count": 1}]
    assert data["moderation"]["actions"] == [{"name": "warn", "count": 1}]
    assert data["syke"]["commands"] == [{"name": "rank", "count": 1}]


# --- dashboard routes ------------------------------------------------------------------------------------------

async def test_features_route_switches_and_logs():
    a, bot, guild, general, logs, routes = setup()
    status, data = await call(a, routes, "GET", "/features")
    levels_row = next(f for f in data["features"] if f["key"] == "levels")
    assert status == 200 and levels_row["on"] is False and levels_row["icon"] == "trending-up"
    status, data = await call(a, routes, "PATCH", "/features", {"levels": True, "music": False})
    state = {f["key"]: f["on"] for f in data["features"]}
    assert state["levels"] and not state["music"]
    assert "Chat levels: **on**" in logs.sent[-1]["embed"].description
    assert (await call(a, routes, "PATCH", "/features", {"nope": True}))[0] == 422


async def test_yap_route_levels_channels_habits_and_custom():
    a, bot, guild, general, logs, routes = setup()
    general.permissions_for = lambda me: discord.Permissions(send_messages=True)
    general.is_nsfw = lambda: False
    general.category, general.category_id, general.position = None, None, 0
    guild.text_channels = [general]
    guild.stickers = [NS(id=900, name="wave", url="https://cdn/wave.png")]

    async def server_voice(gid):
        return NS(gifs=["https://tenor.com/view/a-1"])
    bot.server_voice, bot._voices = server_voice, {}
    bot.talk_level_of = lambda gid: bot.storage.get_config(gid, "yap").get("level")
    bot.freaky_level = lambda gid: bot.storage.get_config(gid, "freaky").get("level", 0)
    bot.edge_level = lambda gid: bot.storage.get_config(gid, "edge").get("level", 0)
    status, data = await call(a, routes, "GET", "/yap")
    assert status == 200 and data["talk"] == 4 and len(data["habits"]) == 7 and data["gifs"][0]["blocked"] is False
    status, data = await call(a, routes, "PATCH", "/yap", {"talk": 2, "freaky": 1, "edge": 3,
                                                          "habits": {"gifs": False}})
    assert data["talk"] == 2 and data["freaky"] == 1 and data["edge"] == 3
    assert next(h for h in data["habits"] if h["key"] == "gifs")["on"] is False
    assert (await call(a, routes, "PATCH", "/yap", {"talk": 9}))[0] == 422
    status, data = await call(a, routes, "POST", "/yap/block", {"gif": "https://tenor.com/view/a-1"})
    assert data["gifs"][0]["blocked"] is True
    status, data = await call(a, routes, "POST", "/yap/custom", {"kind": "lines", "value": "  who asked  "})
    assert data["custom"]["lines"] == ["who asked"]
    assert (await call(a, routes, "POST", "/yap/custom", {"kind": "gifs", "value": "https://evil.test/x"}))[0] == 422
    status, data = await call(a, routes, "POST", "/yap/custom", {"kind": "stickers", "value": "900"})
    assert data["stickers"][0]["added"] is True
    status, data = await call(a, routes, "DELETE", "/yap/custom", {"kind": "lines", "value": "who asked"})
    assert data["custom"]["lines"] == []
    bot.storage.add_corpus(GID, [(1001, 201, 5, "the pizza was mid honestly")])
    status, data = await call(a, routes, "GET", "/yap/lines")
    assert data["lines"][0]["text"] == "the pizza was mid honestly"
    status, data = await call(a, routes, "DELETE", "/yap/lines/{mid}", {}, {"mid": "1001"})
    assert status == 200 and bot.storage.corpus_lines(GID) == []
    bot.storage.add_corpus(GID, [(1001, 201, 5, "the pizza was mid honestly")])
    assert bot.storage.corpus_lines(GID) == []                                  # never collected again


async def test_levels_and_giveaways_routes():
    a, bot, guild, general, logs, routes = setup()
    role = await guild.create_role("Regular")
    status, data = await call(a, routes, "PUT", "/levels/rewards", {"rewards": [{"level": 5, "role": str(role.id)}]})
    assert status == 200 and data["rewards"][0]["name"] == "Regular" and data["on"] is False
    boss = await guild.create_role("Boss")
    boss.position = 60
    status, data = await call(a, routes, "PUT", "/levels/rewards", {"rewards": [{"level": 5, "role": str(boss.id)}]})
    assert status == 422 and "above" in data["error"]
    bot.storage.add_xp(GID, 5, 500, time.time())
    status, data = await call(a, routes, "GET", "/levels")
    assert data["board"][0]["level"] == 3 and data["board"][0]["xp"] == 500
    status, data = await call(a, routes, "POST", "/levels/reset", {"user": "everyone"})
    assert data["board"] == []

    created = []

    class Cog:
        async def create(self, guild_, channel, host, prize, seconds, winners, details, role_):
            gid_ = bot.storage.add_giveaway(GID, channel.id, host.id, prize, winners, time.time() + seconds, details)
            created.append((prize, seconds, winners))
            return bot.storage.giveaway(gid_)

        async def finish(self, row, reroll=0):
            bot.storage.update_giveaway(row["id"], ended=1)

        async def cancel(self, row):
            bot.storage.update_giveaway(row["id"], ended=2)
    bot.cogs["Giveaways"] = Cog()
    general.permissions_for = lambda me: discord.Permissions(send_messages=True, embed_links=True)
    status, data = await call(a, routes, "POST", "/giveaways", {"channel": "201", "prize": "Nitro", "seconds": 3600,
                                                                "winners": 2})
    assert status == 200 and created == [("Nitro", 3600, 2)] and data["giveaways"][0]["state"] == "running"
    gw = str(data["giveaways"][0]["id"])
    assert (await call(a, routes, "POST", "/giveaways/{gw}/{act}", {}, {"gw": gw, "act": "reroll"}))[0] == 422
    status, data = await call(a, routes, "POST", "/giveaways/{gw}/{act}", {}, {"gw": gw, "act": "end"})
    assert data["giveaways"][0]["state"] == "ended"
    bot.storage.update_config(GID, "features", giveaways=False)
    assert (await call(a, routes, "POST", "/giveaways", {"channel": "201", "prize": "x", "seconds": 60}))[0] == 422


async def test_ticket_stats_and_autoreplies_routes():
    a, bot, guild, general, logs, routes = setup()
    now = time.time()
    bot.storage.record_ticket(GID, 1, opener_id=6, opened_at=now - 600, closed_at=now, first_response=60,
                              responder_id=5, claimed_by=5, closed_by=5, messages=4)
    bot.storage.rate_ticket(GID, 1, 5, "quick")
    status, data = await call(a, routes, "GET", "/tickets/stats")
    assert status == 200 and data["closed"] == 1 and data["rating"] == 5 and data["staff"][0]["handled"] == 1
    assert data["feedback"][0]["comment"] == "quick" and sum(data["per_day"]) == 1

    bot.usable_reaction = lambda g, v: v if v in ("💀", "👍") else None
    status, data = await call(a, routes, "PUT", "/autoreplies/{kind}", {"items": [
        {"trigger": "dead", "emojis": ["💀"], "match": "word"}]}, {"kind": "triggers"})
    assert status == 200 and data["triggers"] == [{"trigger": "dead", "emojis": ["💀"], "match": "word",
                                                   "channels": []}]
    status, data = await call(a, routes, "PUT", "/autoreplies/{kind}", {"items": [
        {"trigger": "dead", "emojis": ["nope"]}]}, {"kind": "triggers"})
    assert status == 422
    status, data = await call(a, routes, "PUT", "/autoreplies/{kind}", {"items": [
        {"trigger": "ip", "response": "play.cafe.net", "match": "exact", "reply": True}]}, {"kind": "responders"})
    assert data["responders"][0]["match"] == "exact" and data["responders"][0]["reply"] is True
    # auto-react rules: several channels each, and only-pictures
    cid = str(general.id)
    general.permissions_for = lambda who: discord.Permissions(send_messages=True, add_reactions=True,
                                                             read_message_history=True)
    status, data = await call(a, routes, "PUT", "/autoreplies/{kind}", {"items": [
        {"emojis": ["👍", "💀"], "channels": [cid], "only": "media"}]}, {"kind": "rules"})
    assert status == 200 and data["rules"] == [{"emojis": ["👍", "💀"], "channels": [cid], "only": "media"}]
    status, data = await call(a, routes, "PUT", "/autoreplies/{kind}", {"items": [
        {"emojis": ["👍"], "channels": []}]}, {"kind": "rules"})
    assert status == 422                                          # an auto-react needs a channel
