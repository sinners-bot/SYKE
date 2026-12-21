"""Colour roles like Color-Chan: palette picture, dropdown with swatches, pick / random / remove."""

import io
import types

import discord
from PIL import Image

from syke import colors
from syke.serverbuild import Build
from tests.test_serverbuild import GID, Guild, make_bot

NS = types.SimpleNamespace


class Member:
    def __init__(self, roles=()):
        self.id, self.roles = 5, list(roles)

    async def add_roles(self, *roles, reason=None):
        self.roles += [r for r in roles if r not in self.roles]

    async def remove_roles(self, *roles, reason=None):
        self.roles = [r for r in self.roles if r not in roles]


async def palette_guild():
    bot, guild = make_bot(), Guild()
    roles, made = await colors.make_defaults(bot, guild)
    return bot, guild, roles, made


def test_find_and_hex():
    roles = [NS(id=i, name=n) for i, n in enumerate(["Red", "Rose", "Blue"], 1)]
    assert colors.find(roles, "2").name == "Rose" and colors.find(roles, "BLUE").name == "Blue"
    assert colors.find(roles, "ro").name == "Rose" and colors.find(roles, "9") is None
    assert colors.find(roles, "") is None
    assert colors.parse_hex("#ff8800") == 0xFF8800 and colors.parse_hex("ff8800") == 0xFF8800
    assert colors.parse_hex("orange") is None and colors.nearest_circle(0xF04747) == "🔴"


def test_pictures_are_pngs():
    image = Image.open(io.BytesIO(colors.render((("Red", (0xF04747, None, None)),
                                                 ("Black", (0x111214, None, None))))))
    assert image.format == "PNG" and image.width > 500
    tall = Image.open(io.BytesIO(colors.render(tuple((f"C{n}", (n * 9000, None, None)) for n in range(24)))))
    assert tall.height > tall.width                                    # two columns: readable on a phone
    swatch = Image.open(io.BytesIO(colors.swatch(0x4A7DFF)))
    assert swatch.size == (128, 128) and swatch.mode == "RGBA"


async def test_make_defaults_once_and_in_order():
    bot, guild, roles, made = await palette_guild()
    assert made == 24 and [r.name for r in roles][:3] == ["Red", "Coral", "Orange"]
    assert roles[0].colour.value == 0xF04747
    again, made_again = await colors.make_defaults(bot, guild)
    assert made_again == 0 and [r.id for r in again] == [r.id for r in roles]


async def test_pick_swaps_random_and_remove():
    bot, guild, roles, _ = await palette_guild()
    red, blue = roles[0], roles[12]
    other = NS(id=1, name="Member", colour=discord.Colour(0), position=1)
    member = Member([other])
    said, value = await colors.apply(bot.storage, guild, member, red.id, "pick")
    assert "**Red**" in said and value == 0xF04747 and red in member.roles
    said, _ = await colors.apply(bot.storage, guild, member, blue.id, "pick")
    assert blue in member.roles and red not in member.roles and other in member.roles   # one colour at a time
    assert "already" in (await colors.apply(bot.storage, guild, member, blue.id, "pick"))[0]
    said, value = await colors.apply(bot.storage, guild, member, None, "random")
    worn = [r for r in member.roles if r in roles]
    assert len(worn) == 1 and worn[0] is not blue and "random" in said
    said, value = await colors.apply(bot.storage, guild, member, None, "remove")
    assert value is None and not [r for r in member.roles if r in roles] and other in member.roles
    assert "don't have" in (await colors.apply(bot.storage, guild, member, None, "remove"))[0]


async def test_a_higher_coloured_role_gets_a_hint():
    bot, guild, roles, _ = await palette_guild()
    vip = NS(id=2, name="VIP", colour=discord.Colour(0xFFD700), position=40)
    member = Member([vip])
    said, _ = await colors.apply(bot.storage, guild, member, roles[0].id, "pick")
    assert "**VIP** role is higher" in said


def test_dropdowns_split_at_25_with_swatches():
    roles = [NS(id=100 + n, name=f"C{n}", colour=discord.Colour(n * 1000 + 1)) for n in range(30)]
    view = colors.panel_view(roles, {(1, None, None): "<:sw_000001:1234567890123456>"}, "!")
    selects = [getattr(i, "item", i) for i in view.walk_children()]
    selects = [s for s in selects if isinstance(s, discord.ui.Select)]
    assert [len(s.options) for s in selects] == [25, 5] and selects[1].placeholder == "🎨 Colours 26–30…"
    assert selects[0].options[0].emoji.id == 1234567890123456 and selects[0].options[0].label == "1. C0"
    assert selects[0].options[1].description.startswith("#")
    ids = [getattr(getattr(i, "item", i), "custom_id", None) for i in view.walk_children()]
    assert {"syke:color:pick:0", "syke:color:pick:1", "syke:color:random", "syke:color:remove"} <= set(ids)
    assert sum(1 for _ in view.walk_children()) <= 40


async def test_swatch_emojis_are_made_once():
    made = []

    async def fetch():
        return [NS(name="sw_f04747", __str__=None)]

    class Emoji:
        def __init__(self, name):
            self.name = name

        def __str__(self):
            return f"<:{self.name}:9>"

    async def create(name, image):
        made.append(name)
        return Emoji(name)
    bot = NS(fetch_application_emojis=lambda: _as([Emoji("sw_f04747")]), create_application_emoji=create)
    swatches = colors.Swatches()
    first = await swatches.get(bot, [0xF04747, 0x4A7DFF])
    again = await swatches.get(bot, [0x4A7DFF])
    red, blue = (0xF04747, None, None), (0x4A7DFF, None, None)
    assert made == ["sw_4a7dff"] and first[red] == "<:sw_f04747:9>" and again[blue] == "<:sw_4a7dff:9>"


async def _as(value):
    return value


async def test_swatch_failure_falls_back_to_circles():
    async def broken():
        raise discord.HTTPException(NS(status=500, reason="x"), "down")
    bot = NS(fetch_application_emojis=broken)
    assert (await colors.Swatches().get(bot, [0xF04747])) == {(0xF04747, None, None): "🔴"}


async def test_panel_posts_and_redraws_in_place():
    bot, guild, roles, _ = await palette_guild()
    channel = await guild.create_text_channel("colors")
    sent = await colors.post_panel(bot, guild, channel)
    assert sent.kwargs["file"].filename == colors.FILE and colors.config(bot.storage, GID)["message"] == sent.id
    assert await colors.refresh_panel(bot, guild)
    assert sent.kwargs["attachments"][0].filename == colors.FILE and len(channel.sent) == 1


async def test_wizard_replaces_the_old_plain_colour_menu():
    bot, guild = make_bot(), Guild()
    channel = await guild.create_text_channel("🎨・colors")
    old = await channel.send(embed=None)
    bot.storage.set_config(GID, "rolemenus", {"menus": {"3": {"channel": channel.id, "message": old.id,
                                                             "items": []}}, "next": 4})
    bot.storage.update_config(GID, "wizard", menus={"colors": 3})
    from syke.serverbuild import step_colors
    b = Build(bot, guild, NS(id=7), {"colors": {"how": "pick", "id": channel.id}})
    await step_colors(b)
    assert old.deleted and bot.storage.get_config(GID, "rolemenus")["menus"] == {}
    assert "colors" not in bot.storage.get_config(GID, "wizard")["menus"]
    assert colors.config(bot.storage, GID)["channel"] == channel.id
    assert any("Colour menu in" in x for x in b.report.lines)


async def test_commands_pick_by_name_and_number():
    bot, guild, roles, _ = await palette_guild()
    cog = colors.Colours(bot)
    replies = []
    member = Member()

    async def reply(*a, **k):
        replies.append(k)
    ctx = NS(guild=guild, author=member, reply=reply)
    await cog.color.callback(cog, ctx, choice="7")
    assert roles[6] in member.roles
    await cog.color.callback(cog, ctx, choice="sky")
    assert roles[11] in member.roles and roles[6] not in member.roles
    await cog.color.callback(cog, ctx, choice="")
    assert replies[-1]["file"].filename == colors.FILE                      # no choice: show the list
    await cog.color.callback(cog, ctx, choice="nope")
    assert replies[-1]["embed"].title.endswith("No such colour")


async def test_gradients_on_boosted_servers():
    bot, guild = make_bot(), Guild()
    plain, _ = await colors.make_defaults(bot, guild)
    assert len(plain) == 24 and not any(colors.is_gradient(r) for r in plain)       # not boosted: solids only
    guild.features = ["ENHANCED_ROLE_COLORS"]
    roles, made = await colors.make_defaults(bot, guild)
    assert made == len(colors.GRADIENTS) + 1 and len(roles) == 24 + len(colors.GRADIENTS) + 1
    holo = next(r for r in roles if r.name == "Holographic")
    assert colors.describe(colors.style_of(holo)) == "Holographic"
    sunset = next(r for r in roles if r.name == "Sunset")
    assert colors.describe(colors.style_of(sunset)) == "#FF5F6D → #FFC371"
    view = colors.panel_view(roles, {}, "!")
    selects = [s for s in (getattr(i, "item", i) for i in view.walk_children()) if isinstance(s, discord.ui.Select)]
    assert [s.placeholder for s in selects] == ["🎨 Pick a colour…", "✨ Gradients…"]
    assert selects[1].options[0].label == "25. Sunset" and selects[1].options[0].emoji.name == "🌈"
    image = Image.open(io.BytesIO(colors.render(tuple((r.name, colors.style_of(r)) for r in roles))))
    assert image.height > image.width
    assert Image.open(io.BytesIO(colors.swatch(colors.style_of(holo)))).size == (128, 128)
    assert colors.Swatches.name(colors.style_of(sunset)) == "sw_ff5f6d_ffc371"


async def test_color_add_gradient_needs_boosts():
    bot, guild, roles, _ = await palette_guild()
    cog = colors.Colours(bot)
    replies = []

    async def reply(*a, **k):
        replies.append(k)
    ctx = NS(guild=guild, author=NS(id=7), reply=reply, me=None)
    await cog.color_add.callback(cog, ctx, details="#ff5f6d #ffc371 Sunset")
    assert replies[-1]["embed"].title.endswith("Gradients need Boost Level 2")
    guild.features = ["ENHANCED_ROLE_COLORS"]
    await cog.color_add.callback(cog, ctx, details="#ff5f6d #ffc371 Sunset Drive")
    role = colors.palette(bot.storage, guild)[-1]
    assert role.name == "Sunset Drive" and colors.style_of(role) == (0xFF5F6D, 0xFFC371, None)
    await cog.color_add.callback(cog, ctx, details="#ff8800 Tangerine")
    assert colors.palette(bot.storage, guild)[-1].name == "Tangerine"
