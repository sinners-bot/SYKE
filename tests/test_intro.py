"""The hello card SYKE posts once when it's added to a server."""

import asyncio
import tempfile
import types

import discord

from syke import intro
from syke.storage import Storage


def run(coro):
    return asyncio.run(coro)


class Chan:
    def __init__(self, cid, name, ok=True):
        self.id, self.name, self.ok, self.sent = cid, name, ok, []

    def permissions_for(self, me):
        return types.SimpleNamespace(view_channel=self.ok, send_messages=self.ok)

    async def send(self, **kw):
        self.sent.append(kw)


class Owner:
    def __init__(self):
        self.dms = []

    async def send(self, **kw):
        self.dms.append(kw)


def _setup(system=None, channels=()):
    st = Storage(tempfile.mktemp(suffix=".db"))
    bot = types.SimpleNamespace(storage=st, display_prefix=lambda gid: "$", user=None)
    guild = types.SimpleNamespace(id=1, name="Chill Guys", me=object(), system_channel=system,
                                  text_channels=list(channels), owner=Owner())
    return intro.Intro(bot), guild


def words(view):
    return "\n".join(i.content for i in view.walk_children() if isinstance(i, discord.ui.TextDisplay))


def test_hello_goes_to_the_system_channel_once():
    system = Chan(5, "welcome")
    cog, guild = _setup(system, [Chan(6, "general")])
    assert run(cog.greet(guild)) == "channel"
    card = system.sent[0]["view"]
    assert "Hey, I'm SYKE" in words(card) and "`$setupwizard`" in words(card) and "**Chill Guys**" in words(card)
    ids = [getattr(getattr(i, "item", i), "custom_id", None) for i in card.walk_children()]
    assert "syke:intro:setup" in ids and card.is_persistent()               # the button survives restarts
    assert run(cog.greet(guild)) is None and len(system.sent) == 1          # re-added: no second hello


def test_falls_back_to_a_general_channel_then_the_owner():
    general, random = Chan(6, "💬・general-chat"), Chan(7, "memes")
    cog, guild = _setup(Chan(5, "announcements", ok=False), [random, general])
    run(cog.greet(guild))
    assert general.sent and not random.sent                               # a general-sounding channel wins
    cog, guild = _setup(None, [Chan(8, "locked", ok=False)])
    assert run(cog.greet(guild)) == "dm" and guild.owner.dms


def test_setup_button_is_for_server_managers():
    said = []

    async def send_message(content=None, **kw):
        said.append((content, kw))
    user = types.SimpleNamespace(id=3, guild_permissions=types.SimpleNamespace(manage_guild=False, administrator=False))
    press = types.SimpleNamespace(guild=object(), user=user, response=types.SimpleNamespace(send_message=send_message))
    run(intro.SetupButton().callback(press))
    assert "Manage Server" in said[-1][0] and said[-1][1]["ephemeral"]


def test_setup_button_opens_the_wizard_privately():
    from syke.setupwizard import SetupWizard, SetupWizardCog
    said = []

    async def send_message(content=None, **kw):
        said.append(kw)
    wizards = SetupWizardCog(types.SimpleNamespace(prefix_for=lambda gid: "$"))
    admin = types.SimpleNamespace(id=3, guild_permissions=types.SimpleNamespace(manage_guild=True, administrator=False))
    press = types.SimpleNamespace(guild=types.SimpleNamespace(id=1, name="Chill Guys"), user=admin,
                                  client=types.SimpleNamespace(get_cog=lambda name: wizards),
                                  response=types.SimpleNamespace(send_message=send_message))
    run(intro.SetupButton().callback(press))
    assert isinstance(said[-1]["view"], SetupWizard) and said[-1]["ephemeral"]
    assert "SYKE setup" in words(said[-1]["view"])
