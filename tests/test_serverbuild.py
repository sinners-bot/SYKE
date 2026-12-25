"""Server builder + setup wizard v2: makes channels/roles once, wires each system's own settings."""

import tempfile
import types

import discord

from syke import serverbuild as sb
from syke import setupwizard as sw
from syke import tickets
from syke.storage import Storage

NS = types.SimpleNamespace
GID = 1


class Msg:
    def __init__(self, ident, channel, kwargs):
        self.id, self.channel, self.kwargs = ident, channel, kwargs
        self.reactions, self.pinned, self.deleted = [], False, False

    async def add_reaction(self, emoji):
        self.reactions.append(emoji)

    async def pin(self, reason=None):
        self.pinned = True

    async def delete(self):
        self.deleted = True

    async def edit(self, **kwargs):
        self.kwargs.update(kwargs)


class Role:
    def __init__(self, guild, ident, name, position=1, colour=None, hoist=False):
        self.guild, self.id, self.name, self.position = guild, ident, name, position
        self.permissions, self.managed, self.colour, self.hoist = discord.Permissions.none(), False, colour, hoist
        self.mention = f"<@&{ident}>"

    def is_default(self):
        return self.id == GID

    async def delete(self, reason=None):
        self.guild.roles = [r for r in self.guild.roles if r is not self]

    async def edit(self, permissions=None, name=None, reason=None):
        self.permissions = permissions if permissions is not None else self.permissions
        self.name = name or self.name


class Channel:
    def __init__(self, guild, ident, name, kind, category=None, overwrites=None, topic="", nsfw=False):
        self.guild, self.id, self.name, self.type = guild, ident, name, kind
        self.category = category
        self.category_id = category.id if category else None
        self.overwrites = dict(overwrites or {})
        self.topic, self.nsfw = topic, nsfw
        self.sent, self.mention = [], f"<#{ident}>"

    def permissions_for(self, who):
        return discord.Permissions.all()

    def overwrites_for(self, target):
        return self.overwrites.get(target) or discord.PermissionOverwrite()

    async def set_permissions(self, target, reason=None, **perms):
        self.overwrites[target] = discord.PermissionOverwrite(**perms)

    async def send(self, **kwargs):
        msg = Msg(self.guild.next(), self, kwargs)
        self.sent.append(msg)
        return msg

    def get_partial_message(self, ident):
        return next((m for m in self.sent if m.id == ident), Msg(ident, self, {}))

    async def fetch_message(self, ident):
        return self.get_partial_message(ident)

    async def create_voice_channel(self, name, reason=None, **kw):
        return await self.guild.create_voice_channel(name, category=self, **kw)


class Me:
    def __init__(self, top_role):
        self.id, self.top_role, self.mention = 999, top_role, "<@999>"
        self.guild_permissions = discord.Permissions.all()


class Guild:
    def __init__(self):
        self.id, self.name, self.owner_id, self.member_count = GID, "Cafe", 7, 120
        self.features = []
        self._next = 100
        self.default_role = Role(self, GID, "@everyone", 0)
        self.roles = [self.default_role]
        self.channels = []
        bot_role = Role(self, 99, "SYKE", 50)
        self.roles.append(bot_role)
        self.me = Me(bot_role)
        self.members = []

    def next(self):
        self._next += 1
        return self._next

    def get_channel(self, ident):
        return next((c for c in self.channels if c.id == ident), None)

    get_channel_or_thread = get_channel

    def get_role(self, ident):
        return next((r for r in self.roles if r.id == ident), None)

    def get_member(self, ident):
        return None

    async def create_role(self, name, colour=None, hoist=False, permissions=None, reason=None,
                          secondary_colour=None, tertiary_colour=None):
        # Like Discord: the new role goes to the bottom and everything above moves up, but no update events
        # arrive, so the cached positions of the other roles go stale.
        role = Role(self, self.next(), name, 1, colour, hoist)
        role.secondary_colour, role.tertiary_colour = secondary_colour, tertiary_colour
        self.roles.append(role)
        self.live = [role.id] + [r for r in getattr(self, "live", [x.id for x in self.roles[1:-1]])]
        return role

    async def fetch_roles(self):
        live = getattr(self, "live", [r.id for r in self.roles[1:]])
        return [NS(id=GID, position=0)] + [NS(id=rid, position=n) for n, rid in enumerate(live, 1)]

    async def edit_role_positions(self, positions, reason=None):
        for role, pos in positions.items():
            role.position = pos

    async def _make(self, name, kind, category=None, overwrites=None, topic="", nsfw=False):
        channel = Channel(self, self.next(), name, kind, category, overwrites, topic, nsfw)
        self.channels.append(channel)
        return channel

    async def create_category(self, name, overwrites=None, reason=None):
        return await self._make(name, discord.ChannelType.category, overwrites=overwrites)

    async def create_text_channel(self, name, category=None, overwrites=None, topic="", nsfw=False, reason=None):
        return await self._make(name, discord.ChannelType.text, category, overwrites, topic, nsfw)

    async def create_voice_channel(self, name, category=None, overwrites=None, position=None, reason=None):
        return await self._make(name, discord.ChannelType.voice, category, overwrites)


def make_bot():
    storage = Storage(tempfile.mktemp(suffix=".db"))
    bot = NS(storage=storage, prefix_for=lambda gid: "!", settings=NS(owner_ids=frozenset()), cogs={})
    bot.get_cog = lambda name: bot.cogs.get(name)
    bot.cogs["Tickets"] = tickets.Tickets(bot)
    from syke.confessions import Confessions
    bot.cogs["Confessions"] = Confessions(bot)
    return bot


def full_plan(guild):
    plan = sw.default_plan(guild)
    plan["verify"].update(how="ticket", lock=True)
    plan["nsfw"].update(how="create", flash=300)
    plan["media"]["create"] = ["selfies", "memes"]
    return plan


def names(guild, kind=None):
    return [c.name for c in guild.channels if kind is None or c.type == kind]


async def test_builds_a_whole_community_server():
    bot, guild = make_bot(), Guild()
    lines, made = await sw.build_server(bot, guild, NS(id=7, top_role=guild.me.top_role), full_plan(guild))
    st = bot.storage
    text = names(guild, discord.ChannelType.text)
    for name in ("📜・logs", "👋・welcome", "🎭・roles", "🎨・colors", "🎫・tickets", "📸・selfies", "😂・memes",
                 "🔞・nsfw-chat", "🔞・nsfw-media", "⚡・flash-n-dash"):
        assert name in text, name
    assert "✅・verify" not in text                                       # ticket verification needs no button
    assert {sb.START, sb.MEDIA, sb.NSFW, sb.STAFF} <= set(names(guild, discord.ChannelType.category))
    assert made["channels"] >= 14 and made["roles"] >= 15

    def ch(name):
        return next(c for c in guild.channels if c.name == name)
    nsfw_role = sb.find_role(guild, "🔞 NSFW")
    flash = ch("⚡・flash-n-dash")
    assert flash.nsfw and flash.overwrites[guild.default_role].view_channel is False
    assert flash.overwrites[nsfw_role].view_channel is True
    assert st.get_config(GID, "autodelete")["channels"][str(flash.id)]["after"] == 300
    media = st.get_config(GID, "mediaonly")["channels"]
    assert {str(ch(n).id) for n in ("📸・selfies", "😂・memes", "🔞・nsfw-media", "⚡・flash-n-dash")} <= set(media)
    threads = st.get_config(GID, "autothread")["channels"]
    assert str(ch("📸・selfies").id) in threads and str(ch("😂・memes").id) not in threads
    assert ch("📜・logs").overwrites[guild.default_role].view_channel is False

    menus = st.get_config(GID, "rolemenus")["menus"]
    titles = sorted(m["title"] for m in menus.values())
    assert titles == ["🎂 Age", "🏷️ Pronouns", "🔔 Pings"]
    age = next(m for m in menus.values() if m["title"] == "🎂 Age")
    assert age["exclusive"] and age["channel"] == ch("🎭・roles").id and len(age["items"]) == 3
    assert "look" not in age                                  # no dashboard here, so no banner link to give
    palette = st.get_config(GID, "colors")
    assert palette["channel"] == ch("🎨・colors").id and len(palette["roles"]) == 24
    assert ch("🎨・colors").sent[-1].id == palette["message"]                       # the Color-Chan style panel

    config = st.get_config(GID, tickets.CONFIG)
    minor = sb.find_role(guild, "-18")
    assert config["channel"] == ch("🎫・tickets").id and config["log"] == ch("📜・logs").id
    assert config["kinds"]["nsfw"] == {"on": True, "role": nsfw_role.id, "block": [minor.id]}
    unverified, verified = sb.find_role(guild, "Unverified"), sb.find_role(guild, "✅ Verified")
    assert config["kinds"]["verify"] == {"on": True, "role": verified.id, "remove": unverified.id}
    panel = ch("🎫・tickets").sent[-1].kwargs["view"]
    ids = [getattr(getattr(i, "item", i), "custom_id", None) for i in panel.walk_children()]
    assert {"syke:ticket:open:verify", "syke:ticket:open:nsfw", tickets.OPEN_ID} <= set(ids)

    assert st.get_config(GID, "confessions")["channel"] == ch("💭・confessions").id
    assert st.get_config(GID, "confessions")["log"] == ch("📜・logs").id
    assert st.get_config(GID, "confessions")["panel"] == ch("💭・confessions").sent[-1].id
    assert st.get_config(GID, "counting")["channel"] == ch("🔢・counting").id
    assert st.get_config(GID, "wordchain")["channel"] == ch("🔤・word-chain").id
    assert "Counting" in ch("🔢・counting").sent[-1].kwargs["embed"].title
    assert st.get_config(GID, "voicemaster")["hub"] == sb.find_channel(guild, "➕ Join to Create").id
    assert st.get_config(GID, "counters")["items"][0]["kind"] == "members"
    assert unverified.id in st.get_config(GID, "autorole")["humans"]            # lock: new people get Unverified
    assert ch("🎭・roles").overwrites_for(unverified).view_channel is None    # START HERE stays visible
    assert ch("📸・selfies").overwrites_for(unverified).view_channel is False
    assert st.get_config(GID, "logs")["messages"] == ch("📜・logs").id
    assert st.get_config(GID, "memberlog")["join_channel"] == ch("📜・logs").id  # verifying: joins go to staff
    assert st.get_config(GID, "welcome")["channel"] == ch("👋・welcome").id     # and the welcome card greets
    guide = ch("👋・welcome").sent[-1]
    assert guide.pinned and "Start here" in "".join(
        i.content for i in guide.kwargs["view"].walk_children() if isinstance(i, discord.ui.TextDisplay))
    assert not [x for x in lines if x.startswith("⚠️ Skipped")], lines


async def test_running_it_twice_reuses_everything():
    bot, guild = make_bot(), Guild()
    plan = full_plan(guild)
    await sw.build_server(bot, guild, NS(id=7), plan)
    channels, roles = len(guild.channels), len(guild.roles)
    menus = dict(bot.storage.get_config(GID, "rolemenus")["menus"])
    _, made = await sw.build_server(bot, guild, NS(id=7), plan)
    assert len(guild.channels) == channels and len(guild.roles) == roles and made == {"roles": 0, "channels": 0}
    assert bot.storage.get_config(GID, "rolemenus")["menus"].keys() == menus.keys()   # menus not posted again


async def test_picked_channels_and_skips():
    bot, guild = make_bot(), Guild()
    general = await guild.create_text_channel("general")
    pics = await guild.create_text_channel("pics")
    plan = sw.default_plan(guild)
    plan["welcome"] = {"how": "pick", "id": general.id}
    plan["verify"]["how"] = "skip"
    plan["autorole"] = None
    for step in ("logs", "roles", "colors", "voice"):
        plan[step]["how"] = "skip"
    plan["tickets"]["support"] = False
    plan["media"] = {"create": [], "pick": [pics.id]}
    plan["counter"] = False
    plan["fun"]["on"] = []
    await sw.build_server(bot, guild, NS(id=7), plan)
    assert names(guild, discord.ChannelType.text) == ["general", "pics"]            # nothing new was made
    assert bot.storage.get_config(GID, "memberlog")["join_channel"] == general.id    # no verification: greet there
    assert str(pics.id) in bot.storage.get_config(GID, "mediaonly")["channels"]
    assert not bot.storage.get_config(GID, tickets.CONFIG)


async def test_a_failed_step_does_not_stop_the_rest():
    bot, guild = make_bot(), Guild()

    async def refuse(*a, **k):
        raise discord.Forbidden(NS(status=403, reason="no"), "Missing Permissions")
    guild.create_voice_channel = refuse
    plan = sw.default_plan(guild)
    plan["counter"] = False
    lines, _ = await sw.build_server(bot, guild, NS(id=7), plan)
    assert any(x.startswith("⚠️ Skipped VoiceMaster") for x in lines)
    assert any("Tickets in" in x for x in lines) and "🎫・tickets" in names(guild)


async def test_wizard_steps_and_choices():
    bot, guild = make_bot(), Guild()
    staff = await guild.create_role("Moderators")
    cog = sw.SetupWizardCog(bot)
    ctx = NS(guild=guild, author=NS(id=7))
    view = sw.SetupWizard(cog, ctx)
    assert view.plan["staff"] == {"how": "pick", "id": staff.id}                      # finds the mod role
    edits = []

    def interaction(values=None):
        async def edit_message(view=None):
            edits.append(view)
        return NS(user=NS(id=7), response=NS(edit_message=edit_message))

    def buttons(v):
        return {b.label: b for b in v.walk_children() if isinstance(b, discord.ui.Button)}

    def words(v):
        return "\n".join(i.content for i in v.walk_children() if isinstance(i, discord.ui.TextDisplay))
    assert "Use the defaults" in buttons(view)
    view.step = view.STEPS.index("verify")
    view.render()
    await buttons(view)["Ticket"].callback(interaction())
    assert view.plan["verify"]["how"] == "ticket" and "verification ticket" in words(view)
    view.step = view.STEPS.index("nsfw")
    view.render()
    await buttons(view)["Off"].callback(interaction())
    assert view.plan["nsfw"]["how"] == "create" and "flash-n-dash (1 minute)" in words(view)
    timer = next(i for i in view.walk_children() if isinstance(i, discord.ui.Select) and "Flash" in i.placeholder)
    timer._values = ["3600"]
    await timer.callback(interaction())
    assert view.plan["nsfw"]["flash"] == 3600 and "(1 hour)" in words(view)
    view.step = view.STEPS.index("tickets")
    view.render()
    assert "✅ Verification" in words(view) and "🔞 NSFW access" in words(view)
    view.step = view.STEPS.index("roles")
    view.render()
    await buttons(view)["Age range"].callback(interaction())
    assert "age" not in view.plan["roles"]["menus"]
    for step in view.STEPS:
        view.step = view.STEPS.index(step)
        view.render()
        assert sum(1 for _ in view.walk_children()) <= 40, step                       # Discord's component limit
        assert sum(len(i.content) for i in view.walk_children() if isinstance(i, discord.ui.TextDisplay)) < 4000
    assert "📋 Review" in words(view) and "Apply" in buttons(view)


async def test_nsfw_role_is_taken_away_when_someone_picks_13_17():
    bot = make_bot()
    cog = bot.cogs["Tickets"]
    nsfw, minor, other = NS(id=7), NS(id=13), NS(id=5)
    removed = []

    async def remove_roles(*roles, reason=None):
        removed.extend(roles)
    guild = NS(id=GID, get_role=lambda i: {7: nsfw}.get(i))
    bot.storage.update_config(GID, tickets.CONFIG, kinds={"nsfw": {"on": True, "role": 7, "block": [13]}})
    before = NS(roles=[nsfw, other], guild=guild)
    await cog.on_member_update(before, NS(roles=[nsfw, other, minor], guild=guild, remove_roles=remove_roles))
    assert removed == [nsfw]


async def test_button_verification_with_lock():
    bot, guild = make_bot(), Guild()
    plan = sw.default_plan(guild)
    plan["verify"].update(how="button", lock=True)
    lines, _ = await sw.build_server(bot, guild, NS(id=7), plan)
    verify = sb.find_channel(guild, "✅・verify")
    role_id, remove_id, channel_id, *_ , panel_message = bot.storage.verification(GID)
    assert channel_id == verify.id and role_id == sb.find_role(guild, "✅ Verified").id
    assert remove_id == sb.find_role(guild, "Unverified").id and panel_message == verify.sent[-1].id
    assert verify.overwrites[guild.default_role].view_channel is True                 # visible while locked
    config = bot.storage.get_config(GID, tickets.CONFIG)
    assert list(tickets.kinds_on(config)) == ["support"]                               # no verify ticket type
    assert any("Verify button in" in x for x in lines)


def test_overwrites_only_grant_what_syke_has():
    guild = Guild()
    guild.me.guild_permissions = discord.Permissions(view_channel=True, send_messages=True, manage_channels=True,
                                                     manage_roles=True)
    mine = sb._me(guild)[guild.me]
    assert mine.manage_channels and mine.view_channel and mine.manage_threads is None
    assert sb.read_only(guild, None)[guild.default_role].send_messages is False      # denies are always fine


async def test_age_role_is_called_minus_18_and_never_matches_18_plus():
    bot, guild = make_bot(), Guild()
    adults = await guild.create_role("18+")
    old = await guild.create_role("13-17")                                           # from the first version
    await sw.build_server(bot, guild, NS(id=7), full_plan(guild))
    assert old.name == "-18" and sb.find_role(guild, "-18") is old                    # renamed, not duplicated
    assert sb.find_role(guild, "18+") is adults and sb._norm("-18") != sb._norm("18+")
    assert bot.storage.get_config(GID, tickets.CONFIG)["kinds"]["nsfw"]["block"] == [old.id]


async def test_a_freshly_invited_syke_at_the_bottom_still_fills_the_menus():
    bot, guild = make_bot(), Guild()
    guild.me.top_role.position = 1                     # just invited: SYKE's role sits right above @everyone
    guild.live = [guild.me.top_role.id]
    await sw.build_server(bot, guild, NS(id=7), full_plan(guild))
    menus = bot.storage.get_config(GID, "rolemenus")["menus"]
    counts = {m["title"]: len(m["items"]) for m in menus.values()}
    assert counts == {"🏷️ Pronouns": 4, "🎂 Age": 3, "🔔 Pings": 4}
    assert len(bot.storage.get_config(GID, "colors")["roles"]) == 24


async def test_a_rerun_fills_a_menu_that_came_out_empty():
    bot, guild = make_bot(), Guild()
    plan = full_plan(guild)
    await sw.build_server(bot, guild, NS(id=7), plan)
    data = bot.storage.get_config(GID, "rolemenus")
    number, menu = next((n, m) for n, m in data["menus"].items() if m["title"] == "🔔 Pings")
    menu["items"] = []                                  # what the first version left behind
    bot.storage.set_config(GID, "rolemenus", data)
    await sw.build_server(bot, guild, NS(id=7), plan)
    after = bot.storage.get_config(GID, "rolemenus")["menus"]
    assert len(after[number]["items"]) == 4 and len(after) == len(data["menus"])   # filled in place, no new menu


async def test_roles_sharing_syke_s_position_count_as_below_it():
    from syke.verify import outranks
    assert outranks(3, 50, 2, 99) and not outranks(1, 50, 2, 99)
    assert not outranks(2, 150, 2, 99) and outranks(2, 50, 2, 99) and outranks(2, 150, 2, None)
    bot, guild = make_bot(), Guild()
    guild.me.top_role.position = 1

    async def tied():                                      # Discord kept both at position 1: older ID ranks higher
        return [NS(id=r.id, position=r.position) for r in guild.roles]
    guild.fetch_roles = tied
    await sw.build_server(bot, guild, NS(id=7), full_plan(guild))
    menus = bot.storage.get_config(GID, "rolemenus")["menus"]
    assert sorted(len(m["items"]) for m in menus.values()) == [3, 4, 4]
    assert len(bot.storage.get_config(GID, "colors")["roles"]) == 24


async def test_menus_come_with_their_banners_when_there_is_a_dashboard():
    bot, guild = make_bot(), Guild()
    bot.settings.dashboard_url = "https://dash.example"
    await sw.build_server(bot, guild, NS(id=7, top_role=guild.me.top_role), full_plan(guild))
    menus = {m["title"]: m for m in bot.storage.get_config(GID, "rolemenus")["menus"].values()}
    assert menus["🏷️ Pronouns"]["look"]["image"] == "https://dash.example/banners/pronouns.gif"
    assert menus["🎂 Age"]["look"]["image"] == "https://dash.example/banners/age.gif"
    assert menus["🔔 Pings"]["look"]["image"] == "https://dash.example/banners/pings.gif"
