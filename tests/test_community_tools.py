"""Tickets, quote cards, starboard, sticky messages, scheduled announcements and role menus."""

import asyncio
import io
import types
from dataclasses import replace
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import discord
import pytest
from PIL import Image

from syke import notices, quotes, rolemenus, starboard, tickets
from syke.bot import Syke
from syke.config import load_settings

GID = 42
NS = types.SimpleNamespace


def make_bot(tmp_path):
    settings = replace(load_settings(), db_path=str(tmp_path / "c.db"), ai_provider="none", web_enabled=False)
    bot = Syke(settings)
    bot._connection.user = NS(id=999, mention="<@999>", name="SYKE")
    return bot


class Sent:
    def __init__(self, ident, channel=None, **kwargs):
        self.id = ident
        self.channel = channel
        self.kwargs = kwargs
        self.deleted = False
        self.edits = []

    async def delete(self):
        self.deleted = True

    async def edit(self, **kwargs):
        self.edits.append(kwargs)


class Channel:
    _next = 1000

    def __init__(self, ident=10, name="general", guild=None):
        self.id, self.name, self.guild = ident, name, guild
        self.mention = f"<#{ident}>"
        self.sent: list[Sent] = []
        self.partials: dict[int, Sent] = {}
        self.threads: list = []
        self.messages: dict[int, object] = {}

    def is_nsfw(self):
        return False

    def permissions_for(self, who):
        return discord.Permissions.all()

    async def send(self, content=None, **kwargs):
        Channel._next += 1
        msg = Sent(Channel._next, self, content=content, **kwargs)
        self.sent.append(msg)
        self.partials[msg.id] = msg
        return msg

    def get_partial_message(self, ident):
        return self.partials.setdefault(ident, Sent(ident, self))

    async def fetch_message(self, ident):
        return self.messages[ident]

    async def create_thread(self, **kwargs):
        thread = Thread(5000 + len(self.threads), kwargs["name"], self.guild)
        thread.kwargs = kwargs
        self.threads.append(thread)
        return thread


class Thread(Channel):
    def __init__(self, ident, name, guild):
        super().__init__(ident, name, guild)
        self.type = discord.ChannelType.private_thread
        self.users, self.edits, self.history_messages = [], [], []

    async def add_user(self, user):
        self.users.append(user)

    async def edit(self, **kwargs):
        self.edits.append(kwargs)

    async def history(self, limit=None, oldest_first=False):
        for m in self.history_messages:
            yield m


class Member:
    def __init__(self, ident, name="member", roles=(), perms=None, top=1):
        self.id, self.name, self.display_name = ident, name, name.title()
        self.mention = f"<@{ident}>"
        self.roles = list(roles)
        self.guild_permissions = perms or discord.Permissions.none()
        self.top_role = NS(position=top)
        self.bot = False
        self.dms = []
        self.display_avatar = NS(url=f"https://cdn/{ident}.png")

    async def send(self, *args, **kwargs):
        self.dms.append((args, kwargs))

    async def add_roles(self, *roles, reason=None):
        self.roles += [r for r in roles if r not in self.roles]

    async def remove_roles(self, *roles, reason=None):
        self.roles = [r for r in self.roles if r not in roles]


class Role:
    def __init__(self, ident, name="role", position=5, perms=None):
        self.id, self.name, self.position = ident, name, position
        self.permissions = perms or discord.Permissions.none()
        self.managed = False
        self.mention = f"<@&{ident}>"

    def is_default(self):
        return False


class Guild:
    def __init__(self, channels=(), roles=(), members=()):
        self.id, self.name, self.owner_id = GID, "Test Server", 1
        self.channels = {c.id: c for c in channels}
        for c in channels:
            c.guild = self
        self.role_map = {r.id: r for r in roles}
        self.members = {m.id: m for m in members}
        self.me = NS(id=999, top_role=NS(position=50), guild_permissions=discord.Permissions.all())

    def get_channel(self, ident):
        return self.channels.get(ident)

    get_channel_or_thread = get_channel

    def get_role(self, ident):
        return self.role_map.get(ident)

    def get_member(self, ident):
        return self.members.get(ident)

    def get_emoji(self, ident):
        return None


# Tickets

def test_ticket_helpers():
    assert tickets.thread_name(7, NS(name="Lucky.Lu!!")) == "ticket-0007-luckylu"
    assert tickets.duration(59) == "1m" and tickets.duration(3700) == "1h 1m" and tickets.duration(90000) == "1d 1h"
    staff = Member(5, roles=[Role(77)])
    assert tickets.is_staff(staff, {"staff": 77})
    assert not tickets.is_staff(Member(6), {"staff": 77})
    assert tickets.is_staff(Member(6, perms=discord.Permissions(manage_threads=True)), {})


def test_transcript_escapes_and_names_mentions():
    author = Member(5, "lu")
    msg = NS(author=author, content="hey <@6> look <script>alert(1)</script> **bold** https://x.y/z",
             mentions=[Member(6, "bo")], role_mentions=[], channel_mentions=[], attachments=[
                 NS(filename="a.png", url="https://cdn/a.png")], embeds=[], created_at=datetime.now(timezone.utc))
    page = tickets.transcript_html("Ticket #0001", "Server", [tickets.message_record(msg)])
    assert "<script>" not in page and "&lt;script&gt;" in page
    assert "@Bo" in page and "<b>bold</b>" in page and 'href="https://x.y/z"' in page
    assert "a.png" in page and "1 message(s)" in page


async def test_ticket_open_limit_and_close(tmp_path):
    bot = make_bot(tmp_path)
    cog = tickets.Tickets(bot)
    panel, logs = Channel(10, "support"), Channel(11, "ticket-logs")
    member, staff_role = Member(5, "lu"), Role(77, "Staff")
    guild = Guild([panel, logs], [staff_role], [member])
    bot.storage.update_config(GID, tickets.CONFIG, channel=10, staff=77, log=11, mode="threads", keep=True)

    ok, text = await cog.open_ticket(guild, member, "my bet didn't pay")
    assert ok and "<#5000>" in text
    thread = panel.threads[0]
    assert thread.kwargs["type"] == discord.ChannelType.private_thread and thread.users == [member]
    first = thread.sent[0].kwargs
    assert first["content"] == "<@5> <@&77>" and "my bet didn't pay" in first["embed"].description  # pings as text
    assert first["allowed_mentions"].roles is True
    ids = {getattr(i, "custom_id", None) for i in first["view"].children}
    assert {tickets.CLAIM_ID, tickets.CLOSE_ID} <= ids                                   # same IDs as before restarts
    assert (await cog.open_ticket(guild, member, "again"))[0] is False  # one open ticket each

    thread.history_messages = [NS(author=member, content="hello", mentions=[], role_mentions=[], channel_mentions=[],
                                  attachments=[], embeds=[], created_at=datetime.now(timezone.utc))]
    stranger = Member(9)
    assert cog.can_close(thread, stranger)
    assert cog.can_close(thread, member) is None
    await cog.close_ticket(thread, member, "sorted")
    names = [f.filename for f in logs.sent[-1].kwargs["files"]]
    assert names == ["transcript-0001.txt", "transcript-0001.html"]        # no dashboard here: the page goes too
    assert member.dms and thread.edits[-1]["archived"] and thread.edits[-1]["locked"]
    assert cog.config(GID)["open"] == {}
    assert (await cog.open_ticket(guild, member, "new problem"))[0]  # closed, so a new one is fine


# Quote cards

def test_clean_text_and_tokens():
    msg = NS(content="**hey** <@5> look at <#7> 😭 <:pog:123> ~~old~~", mentions=[Member(5, "lu")], role_mentions=[],
             channel_mentions=[NS(id=7, name="memes")])
    text = quotes.clean_text(msg)
    assert text == "hey @Lu look at #memes 😭 <:pog:123> old"
    tokens = quotes.tokenize(text)
    emojis = [v for k, v in tokens if k == "emoji"]
    assert emojis[0].endswith("/1f62d.png") and emojis[1] == "https://cdn.discordapp.com/emojis/123.png?size=96"
    assert ("word", "hey") in tokens and ("word", "@Lu") in tokens


def test_twemoji_codes():
    assert quotes.twemoji_code("❤️") == "2764"  # the variation selector is dropped…
    assert quotes.twemoji_code("👩‍💻") == "1f469-200d-1f4bb"  # …but kept in ZWJ sequences


@pytest.mark.parametrize("flip,colour", [(False, False), (True, True)])
def test_quote_card_renders(flip, colour):
    avatar = io.BytesIO()
    Image.new("RGB", (256, 256), (200, 100, 50)).save(avatar, "PNG")
    tokens = quotes.tokenize("the slot machines know me by name 😭")
    smile = Image.new("RGBA", (72, 72), (255, 200, 0, 255))
    png = quotes.render_quote(tokens, "Lucky Lu", "luckylu", avatar.getvalue(),
                              {quotes.emoji_urls(tokens)[0]: smile}, colour=colour, flip=flip)
    card = Image.open(io.BytesIO(png))
    assert card.size == (1200, 630)
    face_x = 1000 if flip else 100
    r, g, b = card.convert("RGB").getpixel((face_x, 300))
    assert (r != g) == colour  # black and white unless colour is on


def test_long_quotes_shrink_and_cut():
    size, lines = quotes.fit(quotes.tokenize("word " * 400))
    assert size == quotes.MIN_SIZE and lines[-1][-1] == ("word", "…")
    size, _ = quotes.fit(quotes.tokenize("hi"))
    assert size == quotes.MAX_SIZE


# Starboard

class Reaction:
    def __init__(self, emoji, users):
        self.emoji, self._users = emoji, users

    async def users(self, limit=None):
        for u in self._users:
            yield u


async def test_starboard_posts_updates_and_removes(tmp_path):
    bot = make_bot(tmp_path)
    cog = starboard.Starboard(bot)
    source, board = Channel(10, "general"), Channel(20, "hall")
    guild = Guild([source, board])
    author = Member(5, "lu")
    fans = [Member(i) for i in range(6, 9)]
    msg = NS(id=77, author=author, content="peak comedy", attachments=[], embeds=[], reference=None, channel=source,
             created_at=datetime.now(timezone.utc), jump_url="https://discord.com/channels/42/10/77",
             reactions=[Reaction("⭐", [author] + fans[:2])])
    source.messages[77] = msg
    config = {"channel": 20, "threshold": 3}
    await cog._update(guild, board, source, 77, "⭐", config)
    assert not board.sent  # the author's own star doesn't count: 2 of 3
    msg.reactions = [Reaction("⭐", [author] + fans)]
    await cog._update(guild, board, source, 77, "⭐", config)
    assert len(board.sent) == 1 and "**3**" in board.sent[0].kwargs["content"]
    msg.reactions = [Reaction("⭐", fans + [Member(i) for i in range(10, 20)])]
    await cog._update(guild, board, source, 77, "⭐", config)
    assert len(board.sent) == 1 and "🌟 **13**" in board.sent[0].edits[-1]["content"]
    msg.reactions = [Reaction("⭐", fans[:1])]
    await cog._update(guild, board, source, 77, "⭐", config)
    assert board.sent[0].deleted and cog.posts(GID) == {}


def test_starboard_emoji_keys():
    assert starboard.emoji_key("⭐") == "⭐"
    assert starboard.emoji_key(discord.PartialEmoji(name="pog", id=123)) == "123"
    assert starboard.star_tier(3) == "⭐" and starboard.star_tier(10) == "🌟" and starboard.star_tier(30) == "💫"


# Announcements and sticky messages

VIENNA = ZoneInfo("Europe/Vienna")
NOW = datetime(2026, 11, 20, 23, 55, tzinfo=VIENNA)  # a Friday


@pytest.mark.parametrize("text,expected", [
    ("in 2h", datetime(2026, 11, 21, 1, 55, tzinfo=VIENNA)),
    ("2h30m", datetime(2026, 11, 21, 2, 25, tzinfo=VIENNA)),
    ("18:00", datetime(2026, 11, 21, 18, 0, tzinfo=VIENNA)),
    ("6pm", datetime(2026, 11, 21, 18, 0, tzinfo=VIENNA)),
    ("tomorrow 6:30pm", datetime(2026, 11, 21, 18, 30, tzinfo=VIENNA)),
    ("fri 20:00", datetime(2026, 11, 27, 20, 0, tzinfo=VIENNA)),
    ("saturday at 9am", datetime(2026, 11, 21, 9, 0, tzinfo=VIENNA)),
    ("24.12 18:00", datetime(2026, 12, 24, 18, 0, tzinfo=VIENNA)),
    ("1.1", datetime(2027, 1, 1, 9, 0, tzinfo=VIENNA)),
    ("2027-01-05 08:30", datetime(2027, 1, 5, 8, 30, tzinfo=VIENNA)),
    ("18", None), ("25:00", None), ("whenever", None), ("31.02 10:00", None),
])
def test_parse_when(text, expected):
    assert notices.parse_when(text, NOW) == expected


def test_repeats():
    jan31 = datetime(2027, 1, 31, 18, 0, tzinfo=VIENNA)
    assert notices.next_time(jan31, "monthly", jan31) == datetime(2027, 2, 28, 18, 0, tzinfo=VIENNA)
    assert notices.next_time(jan31, "once", jan31) is None
    assert notices.next_time(jan31, "daily", datetime(2027, 2, 3, 12, tzinfo=VIENNA)).day == 3
    assert notices.split_repeat("fri 20:00 weekly") == ("fri 20:00", "weekly")
    assert notices.split_repeat("tomorrow 6pm every day") == ("tomorrow 6pm", "daily")
    assert notices.split_repeat("in 2h") == ("in 2h", "once")


async def test_announce_loop_posts_and_reschedules(tmp_path):
    bot = make_bot(tmp_path)
    cog = notices.Notices(bot)
    news = Channel(10, "news")
    guild = Guild([news])
    bot.get_guild = lambda gid: guild if gid == GID else None
    now = datetime.now(bot.tz_for(GID)).timestamp()
    items = {
        "1": {"channel": 10, "text": "once", "at": now - 5, "repeat": "once"},
        "2": {"channel": 10, "text": "daily", "at": now - 5, "repeat": "daily"},
        "3": {"channel": 10, "text": "missed", "at": now - 7200, "repeat": "once"},
        "4": {"channel": 10, "text": "later", "at": now + 3600, "repeat": "once"},
    }
    bot.storage.set_config(GID, notices.ANNOUNCE, {"next": 5, "items": items})
    await notices.Notices.announce_loop.coro(cog)
    assert [m.kwargs["content"] for m in news.sent] == ["once", "daily"]
    left = bot.storage.get_config(GID, notices.ANNOUNCE)["items"]
    assert set(left) == {"2", "4"} and left["2"]["at"] > now + 80000


async def test_schedule_respects_everyone_permission(tmp_path):
    bot = make_bot(tmp_path)
    cog = notices.Notices(bot)
    guild = Guild([Channel(10)])
    card = cog.schedule(guild, Member(5), guild.get_channel(10), NOW, "weekly", "@everyone game night")
    assert "#1" in card.title
    item = bot.storage.get_config(GID, notices.ANNOUNCE)["items"]["1"]
    assert item["everyone"] is False and item["repeat"] == "weekly"


async def test_sticky_reposts_at_the_bottom(tmp_path):
    bot = make_bot(tmp_path)
    cog = notices.Notices(bot)
    channel = Channel(10)
    guild = Guild([channel])
    bot.storage.set_config(GID, notices.STICKY, {"10": {"text": "read the rules", "last": 555}})
    await cog._restick(guild, channel, delay=0)
    assert channel.partials[555].deleted
    first = channel.sent[-1]
    assert first.kwargs["embed"].footer.text == notices.STICKY_FOOTER
    assert bot.storage.get_config(GID, notices.STICKY)["10"]["last"] == first.id
    await cog._restick(guild, channel, delay=0)
    assert first.deleted and channel.sent[-1] is not first


# Role menus

def test_role_rules():
    guild = Guild()
    assert rolemenus.role_issue(Role(1, position=5), guild) is None
    assert "moderator" in rolemenus.role_issue(Role(1, perms=discord.Permissions(manage_messages=True)), guild)
    assert "above" in rolemenus.role_issue(Role(1, position=60), guild)
    assert "your own" in rolemenus.role_issue(Role(1, position=5), guild, Member(7, top=3))
    assert rolemenus.role_issue(Role(1, position=5), guild, Member(1, top=3)) is None  # the owner


def test_emoji_parsing():
    assert rolemenus.parse_emoji("🎮") == ("🎮", None)
    assert rolemenus.parse_emoji("<:pog:123>") == ("<:pog:123>", None)
    assert rolemenus.parse_emoji("gamers")[1]



def test_server_emojis_can_be_given_by_name():
    """In `rolemenu add` (and the dashboard) a server emoji can be written as :name: or just its name."""
    guild = NS(emojis=[NS(id=55, name="HeHim", animated=False), NS(id=56, name="wave", animated=True)])
    assert rolemenus.parse_emoji(":HeHim:", guild) == ("<:HeHim:55>", None)
    assert rolemenus.parse_emoji("hehim", guild) == ("<:HeHim:55>", None)          # any case
    assert rolemenus.parse_emoji("wave", guild) == ("<a:wave:56>", None)
    assert rolemenus.parse_emoji(":nope:", guild)[1]
    bot = NS(get_emoji=lambda i: NS(id=i) if i == 77 else None)
    assert rolemenus.emoji_reachable(bot, guild, "<:HeHim:55>") and rolemenus.emoji_reachable(bot, guild, "🎮")
    assert rolemenus.emoji_reachable(bot, guild, "<:other:77>")                     # a server SYKE is in
    assert not rolemenus.emoji_reachable(bot, guild, "<:stranger:88>")


def setup_menu(bot, exclusive=True, style="buttons"):
    red, blue = Role(101, "Red"), Role(102, "Blue")
    guild = Guild([Channel(10)], [red, blue])
    menu = {"channel": 10, "message": 900, "title": "Colours", "style": style, "exclusive": exclusive,
            "items": [{"role": 101, "emoji": "🔴", "label": None}, {"role": 102, "emoji": "🔵", "label": None}]}
    bot.storage.set_config(GID, rolemenus.CONFIG, {"next": 2, "menus": {"1": menu}})
    return guild, red, blue, menu


async def test_exclusive_menu_swaps_roles(tmp_path):
    bot = make_bot(tmp_path)
    cog = rolemenus.RoleMenus(bot)
    guild, red, blue, _ = setup_menu(bot)
    member = Member(5, roles=[red])
    text = await cog.toggle(guild, member, 1, 102)
    assert member.roles == [blue] and "swapped from Red" in text
    assert await cog.toggle(guild, member, 1, 102) == "Removed **Blue**."
    assert "no longer exists" in await cog.toggle(guild, member, 1, 999)


async def test_dropdown_sets_exactly_the_picked_roles(tmp_path):
    bot = make_bot(tmp_path)
    cog = rolemenus.RoleMenus(bot)
    guild, red, blue, _ = setup_menu(bot, exclusive=False, style="dropdown")
    member = Member(5, roles=[red])
    await cog.set_roles(guild, member, 1, {102})
    assert member.roles == [blue]
    await cog.set_roles(guild, member, 1, set())
    assert member.roles == []


async def test_menu_views_use_restart_proof_ids(tmp_path):
    bot = make_bot(tmp_path)
    guild, _, _, menu = setup_menu(bot)
    view = rolemenus.menu_view(1, menu, guild)
    ids = [item.custom_id for item in view.children]
    assert ids == ["syke:rm:1:101", "syke:rm:1:102"]
    menu["style"] = "dropdown"
    select = rolemenus.menu_view(1, menu, guild).children[0].item
    assert select.custom_id == "syke:rms:1" and select.max_values == 1 and select.min_values == 0
    assert rolemenus.RoleButton.__discord_ui_compiled_template__.fullmatch("syke:rm:3:44")
    menu["style"] = "reactions"
    assert rolemenus.menu_view(1, menu, guild) is None
    assert "one at a time" in rolemenus.menu_embed(menu).footer.text


# Command callbacks

class Ctx:
    def __init__(self, guild, author, channel, interaction=None):
        self.guild, self.author, self.channel = guild, author, channel
        self.interaction = interaction
        self.prefix, self.clean_prefix = "!", "!"
        self.message = NS(reference=None)
        self.replies = []

    async def reply(self, content=None, **kwargs):
        self.replies.append(kwargs.get("embed") or content)
        return Sent(1)

    async def defer(self, **kwargs):
        return None


async def test_announce_add_from_prefix_text(tmp_path):
    bot = make_bot(tmp_path)
    cog = notices.Notices(bot)
    news = Channel(10, "news")
    guild = Guild([news])
    ctx = Ctx(guild, Member(5, perms=discord.Permissions(manage_guild=True)), news)
    await cog.announce_add.callback(cog, ctx, news, when="tomorrow 18:00 weekly | Game night\\nBring snacks")
    item = bot.storage.get_config(GID, notices.ANNOUNCE)["items"]["1"]
    assert item["repeat"] == "weekly" and item["text"] == "Game night\nBring snacks"
    await cog.announce_add.callback(cog, ctx, news, when="someday | hi")
    assert "couldn't read" in ctx.replies[-1].description
    await cog.announce_add.callback(cog, ctx, news, when="18:00")
    assert "after a `|`" in ctx.replies[-1].description


async def test_sticky_and_rolemenu_commands(tmp_path):
    bot = make_bot(tmp_path)
    channel = Channel(10)
    red = Role(101, "Red")
    guild = Guild([channel], [red])
    admin = Member(1, perms=discord.Permissions.all(), top=40)
    ctx = Ctx(guild, admin, channel)
    sticky = notices.Notices(bot)
    await sticky.sticky_set.callback(sticky, ctx, None, text="Read #rules first")
    assert channel.sent[-1].kwargs["embed"].description == "Read #rules first"
    menus = rolemenus.RoleMenus(bot)
    await menus.rolemenu_create.callback(menus, ctx, "Games", "buttons", False, None, description="")
    assert "Menu #1 posted" in ctx.replies[-1].title
    await menus.rolemenu_add.callback(menus, ctx, 1, red, "Redstone")  # a word, not an emoji: it's the label
    item = menus.menu(GID, 1)["items"][0]
    assert item == {"role": 101, "emoji": None, "label": "Redstone"}
    edited = channel.partials[menus.menu(GID, 1)["message"]].edits[-1]
    assert edited["view"].children[0].item.label == "Redstone"


def test_ticket_types_rules_and_panel():
    cfg = {"channel": 10, "kinds": {"support": {"on": True}, "verify": {"on": True, "role": 5, "remove": 6},
                                    "nsfw": {"on": True, "role": 7, "block": [13]}}}
    assert tickets.kinds_on({}) == ["support"] and tickets.kinds_on(cfg) == ["support", "verify", "nsfw"]
    minor, adult, verified = Member(1, roles=[NS(id=13)]), Member(2, roles=[]), Member(3, roles=[NS(id=5)])
    assert "18+" in tickets.why_not(cfg, "nsfw", minor) and tickets.why_not(cfg, "nsfw", adult) is None
    assert "already verified" in tickets.why_not(cfg, "verify", verified)
    assert tickets.thread_name(3, NS(name="Ada"), "nsfw") == "nsfw-0003-ada"
    view = tickets.panel_view(NS(), cfg)
    ids = [getattr(getattr(i, "item", i), "custom_id", None) for i in view.children]
    assert ids == [tickets.OPEN_ID, "syke:ticket:open:verify", "syke:ticket:open:nsfw"]
    card = tickets.panel_embed(NS(icon=None), cfg)
    assert isinstance(card, discord.Embed) and card.title == "🎫 Talk to staff"
    assert [f.name for f in card.fields] == ["🎫 Support", "✅ Verification", "🔞 NSFW access"]
    old = tickets.panel_view(NS(), {"channel": 10})                          # servers from before types
    assert [getattr(getattr(i, "item", i), "custom_id", None) for i in old.children] == [tickets.OPEN_ID]
    styled = tickets.panel_embed(NS(icon=NS(url="https://cdn/icon.png")),
                                 {"title": "Help desk", "text": "Press it", "colour": 0x112233,
                                  "image": "https://x.test/banner.png"})
    assert styled.title == "🎫 Help desk" and styled.description == "Press it" and styled.colour.value == 0x112233
    assert styled.image.url == "https://x.test/banner.png" and styled.thumbnail.url == "https://cdn/icon.png"
    assert not styled.fields                                                  # one type: no list


async def test_verification_and_nsfw_tickets_approve_and_deny(tmp_path):
    bot = make_bot(tmp_path)
    cog = tickets.Tickets(bot)
    desk = Channel(10, "tickets")
    verified, unverified, nsfw, minor_role = Role(5, "Verified"), Role(6, "Unverified"), Role(7, "NSFW"), Role(13, "-18")
    newbie = Member(20, "newbie", roles=[unverified])
    kid = Member(21, "kid", roles=[minor_role])
    staff = Member(30, "mod", perms=discord.Permissions(manage_threads=True))
    guild = Guild([desk], [verified, unverified, nsfw, minor_role], [newbie, kid, staff])
    bot.storage.update_config(GID, tickets.CONFIG, channel=10, staff=None, log=None, mode="threads", keep=True,
                              kinds={"support": {"on": True}, "verify": {"on": True, "role": 5, "remove": 6},
                                     "nsfw": {"on": True, "role": 7, "block": [13]}})
    ok, _ = await cog.open_ticket(guild, newbie, "found you on disboard", "verify")
    thread = desk.threads[0]
    assert ok and thread.kwargs["name"].startswith("verify-0001")
    labels = [getattr(i, "label", None) for i in thread.sent[0].kwargs["view"].children]
    assert {"Approve", "Deny", "Close"} <= set(labels)
    assert "Only staff" in await cog.decide(thread, newbie, True)                  # can't approve yourself
    said = await cog.decide(thread, staff, True)
    assert "Approved" in said and verified in newbie.roles and unverified not in newbie.roles
    assert cog.config(GID)["open"] == {}                                          # closed after approval

    assert (await cog.open_ticket(guild, kid, "let me in", "nsfw"))[1] == "NSFW access is for adults (18+) only."
    ok, _ = await cog.open_ticket(guild, newbie, "18 now", "nsfw")
    nsfw_thread = desk.threads[-1]
    assert await cog.decide(nsfw_thread, staff, False) == "Denied and closed."
    assert nsfw not in newbie.roles


class TicketChannel(Channel):
    """A text channel made for a ticket: overwrites, renames, history and deletion."""

    def __init__(self, ident, name, guild, category=None, overwrites=None, topic=""):
        super().__init__(ident, name, guild)
        self.type, self.category, self.topic = discord.ChannelType.text, category, topic
        self.overwrites = dict(overwrites or {})
        self.history_messages, self.deleted, self.renames = [], False, []

    async def set_permissions(self, target, overwrite=None, reason=None):
        if overwrite is None:
            self.overwrites.pop(target, None)
        else:
            self.overwrites[target] = overwrite

    def overwrites_for(self, target):
        return self.overwrites.get(target, discord.PermissionOverwrite())

    async def edit(self, name=None, reason=None, **kwargs):
        if name:
            self.name = name
            self.renames.append(name)

    async def delete(self, reason=None):
        self.deleted = True

    async def history(self, limit=None, oldest_first=False):
        for m in self.history_messages:
            yield m


async def test_channel_tickets_like_ticketmaster(tmp_path):
    bot = make_bot(tmp_path)
    cog = tickets.Tickets(bot)
    panel_ch, logs = Channel(10, "support"), Channel(11, "ticket-logs")
    member, staff_role = Member(5, "lu"), Role(77, "Staff")
    mod = Member(30, "mod", roles=[staff_role])
    guild = Guild([panel_ch, logs], [staff_role], [member, mod])
    guild.default_role = Role(GID, "@everyone")
    guild.me = Member(999, "syke", perms=discord.Permissions.all(), top=50)
    made = []

    async def create_category(name, overwrites=None, reason=None):
        category = NS(id=600, name=name, overwrites=overwrites)
        guild.categories.append(category)
        return category

    async def create_text_channel(name, category=None, overwrites=None, topic="", reason=None):
        channel = TicketChannel(700 + len(made), name, guild, category, overwrites, topic)
        made.append(channel)
        guild.channels[channel.id] = channel
        return channel
    guild.categories = []
    guild.create_category, guild.create_text_channel = create_category, create_text_channel
    bot.storage.update_config(GID, tickets.CONFIG, channel=10, staff=77, log=11, keep=True)

    ok, text = await cog.open_ticket(guild, member, "my bet didn't pay")
    ticket = made[0]
    assert ok and ticket.name == "ticket-0001-lu" and ticket.category.name == tickets.CATEGORY_NAME
    assert ticket.overwrites[guild.default_role].view_channel is False              # hidden from everyone
    assert ticket.overwrites[member].send_messages and ticket.overwrites[staff_role].view_channel
    assert ticket.category.overwrites[guild.default_role].view_channel is False
    assert ticket.sent[0].kwargs["content"] == "<@5> <@&77>"
    assert "Ticket #0001 opened" in logs.sent[-1].kwargs["embed"].title
    second_ok, _ = await cog.open_ticket(guild, Member(6, "bo"), "hi")
    assert second_ok and made[1].category is ticket.category                         # one category, reused

    ticket.history_messages = [NS(author=member, content="hello", mentions=[], role_mentions=[],
                                  channel_mentions=[], attachments=[], embeds=[],
                                  created_at=datetime.now(timezone.utc))]
    assert await cog.close_ticket(ticket, mod, "sorted") == "Closed."
    assert member not in ticket.overwrites and ticket.name == "closed-0001-lu"       # the member is out
    assert str(ticket.id) in cog.config(GID)["closed"] and str(ticket.id) not in cog.config(GID)["open"]
    closed_view = ticket.sent[-1].kwargs["view"]
    ids = {getattr(i, "custom_id", None) for i in closed_view.walk_children()}
    assert {tickets.TRANSCRIPT_ID, tickets.REOPEN_ID, tickets.DELETE_ID} <= ids
    assert logs.sent[-1].kwargs["files"][0].filename == "transcript-0001.txt" and member.dms

    assert await cog.reopen(ticket, mod) == "Reopened."
    assert ticket.overwrites[member].view_channel and ticket.name == "ticket-0001-lu"
    await cog.close_ticket(ticket, mod, None)
    assert await cog.delete_ticket(ticket, mod) == "Deleted." and ticket.deleted
    assert str(ticket.id) not in (cog.config(GID).get("closed") or {})


async def test_deleting_a_ticket_channel_by_hand_cleans_up(tmp_path):
    bot = make_bot(tmp_path)
    cog = tickets.Tickets(bot)
    bot.storage.update_config(GID, tickets.CONFIG, open={"700": {"user": 5, "n": 1}}, closed={"701": {"user": 6}})
    await cog.on_guild_channel_delete(NS(id=700, guild=NS(id=GID)))
    await cog.on_guild_channel_delete(NS(id=701, guild=NS(id=GID)))
    assert cog.config(GID)["open"] == {} and cog.config(GID)["closed"] == {}


class Response:
    def __init__(self):
        self.sent, self.deferred, self.modal = [], False, None

    async def send_message(self, *args, **kwargs):
        self.sent.append((args, kwargs))

    async def defer(self, **kwargs):
        self.deferred = True

    async def send_modal(self, modal):
        self.modal = modal


async def test_panel_button_opens_a_ticket_without_questions(tmp_path):
    bot = make_bot(tmp_path)
    cog = tickets.Tickets(bot)
    panel_ch = Channel(10, "support")
    member = Member(5, "lu")
    guild = Guild([panel_ch], [], [member])
    bot.storage.update_config(GID, tickets.CONFIG, channel=10, mode="threads")
    followups = []
    interaction = NS(guild=guild, user=member, response=Response(),
                     followup=NS(send=lambda *a, **k: asyncio.sleep(0, followups.append(k))))
    await tickets.open_clicked(cog, interaction)
    assert interaction.response.modal is None and interaction.response.deferred      # no form to fill in
    thread = panel_ch.threads[0]
    assert "Ticket opened" in followups[0]["embed"].title
    assert followups[0]["view"].children[0].url.endswith(f"/{GID}/{thread.id}")    # a link straight to it
    words = thread.sent[0].kwargs["embed"].description
    assert "opened a ticket" in words and "Tell us what you need" in words and ">>>" not in words
    assert cog.config(GID)["open"][str(thread.id)]["topic"] == ""


async def test_panel_updates_in_place_and_old_panels_get_restyled(tmp_path):
    bot = make_bot(tmp_path)
    cog = tickets.Tickets(bot)
    panel_ch = Channel(10, "support")
    guild = Guild([panel_ch], [], [])
    old = await panel_ch.send(view="old card panel")                       # posted before the embed style
    bot.storage.update_config(GID, tickets.CONFIG, channel=10, panel=old.id)
    bot._connection._guilds = {GID: guild}
    await cog.restyle_panels()
    new = panel_ch.sent[-1]
    assert old.deleted and isinstance(new.kwargs["embed"], discord.Embed)
    assert cog.config(GID)["panel"] == new.id and cog.config(GID)["panel_style"] == tickets.PANEL_STYLE
    bot.storage.update_config(GID, tickets.CONFIG, title="Help desk")
    assert await cog.repost_panel(guild) is new and len(panel_ch.sent) == 2    # edited, not posted again
    assert new.edits[-1]["embed"].title == "🎫 Help desk"
    count = len(panel_ch.sent)
    await cog.restyle_panels()                                                # once only
    assert len(panel_ch.sent) == count


async def test_closed_tickets_are_deleted_after_the_transcript_is_saved(tmp_path):
    bot = make_bot(tmp_path)
    cog = tickets.Tickets(bot)
    cog.delete_after = 0
    panel_ch, logs = Channel(10, "support"), Channel(11, "ticket-logs")
    member, mod = Member(5, "lu"), Member(30, "mod", perms=discord.Permissions(manage_guild=True))
    guild = Guild([panel_ch, logs], [], [member, mod])
    guild.default_role = Role(GID, "@everyone")
    guild.me = Member(999, "syke", perms=discord.Permissions.all(), top=50)
    guild.categories = []

    async def create_category(name, overwrites=None, reason=None):
        category = NS(id=600, name=name, overwrites=overwrites, channels=[])
        guild.categories.append(category)
        return category

    async def create_text_channel(name, category=None, overwrites=None, topic="", reason=None):
        channel = TicketChannel(700 + len(guild.channels), name, guild, category, overwrites, topic)
        guild.channels[channel.id] = channel
        return channel
    guild.create_category, guild.create_text_channel = create_category, create_text_channel
    bot.storage.update_config(GID, tickets.CONFIG, channel=10, log=11)

    await cog.open_ticket(guild, member, "")
    ticket = [c for c in guild.channels.values() if isinstance(c, TicketChannel)][0]
    said = await cog.close_ticket(ticket, mod, "sorted")
    assert "deleted" in said and logs.sent[-1].kwargs["files"][0].filename == "transcript-0001.txt"
    card = ticket.sent[-1].kwargs["view"]
    labels = {getattr(i, "label", None) for i in card.walk_children()}
    assert "Reopen" in labels and "Delete" not in labels                          # a countdown, not a choice
    await asyncio.gather(*cog._tasks)
    assert ticket.deleted and cog.config(GID)["closed"] == {} and cog.config(GID)["open"] == {}

    cog.delete_after = 0.05                                                       # Reopen during the countdown
    await cog.open_ticket(guild, member, "")
    second = [c for c in guild.channels.values() if isinstance(c, TicketChannel) and not c.deleted][0]
    await cog.close_ticket(second, mod, None)
    assert await cog.reopen(second, mod) == "Reopened."
    await asyncio.gather(*cog._tasks)
    assert not second.deleted and str(second.id) in cog.config(GID)["open"]

    bot.storage.update_config(GID, tickets.CONFIG, log=None)                      # nowhere to keep the transcript
    async def closed_dms(*args, **kwargs):
        raise discord.Forbidden(NS(status=403, reason="Forbidden"), "Cannot send messages to this user")
    member.send = closed_dms                                                      # DMs closed
    cog.delete_after = 0
    await cog.close_ticket(second, mod, None)
    await asyncio.gather(*cog._tasks)
    assert not second.deleted and str(second.id) in cog.config(GID)["closed"]
    words = "".join(i.content for i in second.sent[-1].kwargs["view"].walk_children()
                    if isinstance(i, discord.ui.TextDisplay))
    assert "Not deleted" in words


async def test_closed_thread_tickets_are_deleted_too(tmp_path):
    bot = make_bot(tmp_path)
    cog = tickets.Tickets(bot)
    cog.delete_after = 0
    panel_ch, logs = Channel(10, "support"), Channel(11, "ticket-logs")
    member = Member(5, "lu")
    guild = Guild([panel_ch, logs], [], [member])
    bot.storage.update_config(GID, tickets.CONFIG, channel=10, log=11, mode="threads")
    await cog.open_ticket(guild, member, "")
    thread = panel_ch.threads[0]
    deleted = []

    async def delete(reason=None):
        deleted.append(reason)
    thread.delete = delete
    await cog.close_ticket(thread, member, None)
    await asyncio.gather(*cog._tasks)
    assert deleted and cog.config(GID)["open"] == {}


async def test_every_ticket_role_sees_and_is_pinged_and_the_opener_always_gets_in(tmp_path):
    bot = make_bot(tmp_path)
    cog = tickets.Tickets(bot)
    panel_ch = Channel(10, "support")
    member = Member(5, "lu")
    mods, support, gone = Role(77, "Mods", position=9), Role(78, "Support", position=4), 79
    guild = Guild([panel_ch], [mods, support], [member])
    guild.default_role = Role(GID, "@everyone")
    guild.me = Member(999, "syke", perms=discord.Permissions.all(), top=50)
    guild.categories, made = [], []

    async def create_category(name, overwrites=None, reason=None):
        category = NS(id=600, name=name, overwrites=overwrites, channels=[])
        guild.categories.append(category)
        return category

    async def create_text_channel(name, category=None, overwrites=None, topic="", reason=None):
        overwrites = {k: v for k, v in overwrites.items() if k is not member}     # another bot strips it
        channel = TicketChannel(700 + len(made), name, guild, category, overwrites, topic)
        made.append(channel)
        guild.channels[channel.id] = channel
        return channel
    guild.create_category, guild.create_text_channel = create_category, create_text_channel
    bot.storage.update_config(GID, tickets.CONFIG, channel=10, staff_roles=[78, gone], staff=77)

    assert [r.id for r in tickets.staff_roles(guild, cog.config(GID))] == [77, 78]   # highest first, gone skipped
    ok, _ = await cog.open_ticket(guild, member, "")
    ticket = made[0]
    assert ok and ticket.overwrites[member].view_channel and ticket.overwrites[member].send_messages  # put back
    assert ticket.overwrites[mods].view_channel and ticket.overwrites[support].view_channel
    assert ticket.category.overwrites[mods].view_channel and ticket.category.overwrites[support].view_channel
    assert ticket.sent[0].kwargs["content"] == "<@5> <@&77> <@&78>"
    assert tickets.is_staff(Member(8, roles=[support]), cog.config(GID))


def test_picking_ticket_roles_and_who_gets_pinged():
    mods, support, everyone = Role(111111111111111111, "Mods"), Role(222222222222222222, "Support Team"), Role(GID)
    everyone.is_default = lambda: True
    guild = Guild([], [mods, support, everyone], [])
    guild.roles = [mods, support, everyone]
    picked = tickets.pick_roles(guild, "<@&222222222222222222> 111111111111111111")
    assert picked == [support, mods]
    assert tickets.pick_roles(guild, "support team, @Mods") == [support, mods]
    assert tickets.pick_roles(guild, f"<@&{GID}>") == []                          # never @everyone
    mods.mentionable, support.mentionable = True, False
    guild.me = NS(guild_permissions=discord.Permissions(manage_roles=True))
    assert tickets.unpingable(guild, [mods, support]) == [support]
    guild.me = NS(guild_permissions=discord.Permissions(mention_everyone=True))
    assert tickets.unpingable(guild, [mods, support]) == []


async def test_closing_saves_a_readable_transcript_and_links_to_it(tmp_path):
    bot = make_bot(tmp_path)
    bot.settings = replace(bot.settings, dashboard_url="https://sykebot.vercel.app")
    cog = tickets.Tickets(bot)
    panel_ch, logs = Channel(10, "support"), Channel(11, "ticket-logs")
    member = Member(5, "lu")
    guild = Guild([panel_ch, logs], [], [member])
    bot.storage.update_config(GID, tickets.CONFIG, channel=10, log=11, mode="threads", keep=True)
    await cog.open_ticket(guild, member, "")
    thread = panel_ch.threads[0]
    thread.history_messages = [NS(author=member, content="hi <@5>, my **bet** broke", mentions=[member],
                                  role_mentions=[], channel_mentions=[], embeds=[],
                                  attachments=[NS(filename="proof.png", url="https://cdn.test/proof.png")],
                                  created_at=datetime(2026, 12, 22, 3, 10, tzinfo=timezone.utc))]
    await cog.close_ticket(thread, member, None)
    sent = logs.sent[-1].kwargs
    assert [f.filename for f in sent["files"]] == ["transcript-0001.txt"]            # the page lives on the site
    text = sent["files"][0].fp.getvalue().decode()
    assert "[22 Dec 03:10] Lu: hi @Lu, my **bet** broke" in text and "📎 proof.png https://cdn.test/proof.png" in text
    link = sent["view"].children[0].url
    assert link.startswith("https://sykebot.vercel.app/transcripts/")
    stored = bot.storage.transcript(link.rsplit("/", 1)[1])
    assert stored["opener_id"] == 5 and stored["number"] == 1 and "proof.png" in stored["html"]
    dm_args, dm = member.dms[-1]
    urls = [getattr(c, "url", None) for c in dm["view"].children]
    assert link in urls and dm["files"][0].filename == "transcript-0001.txt"
    stars = [c.custom_id for c in dm["view"].children if getattr(c, "custom_id", None)]
    assert stars == [f"syke:tkrate:{GID}:1:{n}" for n in range(1, 6)]                # rate 1-5 from the DM
