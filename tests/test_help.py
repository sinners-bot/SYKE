"""The help menu must document every real command, and only real commands."""

import types
from dataclasses import replace

import pytest

from syke.automod import AutoMod
from syke.bot import Syke, SykeCommands
from syke.community import Community
from syke.config import load_settings
from syke.dashboard import DashboardCog
from syke.love import Love
from syke.money import Money
from syke.money_cards import MoneyCards
from syke.money_cosmetics import MoneyWardrobe
from syke.money_income import MoneyIncome
from syke.money_goals import MoneyGoals
from syke.money_shop import ItemAdmin, MoneyShop
from syke.help import (
    CATALOG,
    CATEGORY_BY_KEY,
    CATEGORY_OF,
    ORDER,
    TAGLINE,
    HelpMenu,
    category_pages,
    category_text,
    command_text,
    home_text,
    resolve_command,
    suggestions,
)
from syke.moderation import Moderation
from syke.security import Security
from syke.textfun import TextFun
from syke.tickets import Tickets
from syke.quotes import Quotes
from syke.starboard import Starboard
from syke.notices import Notices
from syke.rolemenus import RoleMenus
from syke.music import Music
from syke.social import Social
from syke.slurs import SlurCount
from syke.memory_archive import MemoryArchive
from syke.blacklist import Blacklist
from syke.lore import Lore
from syke.persona import Persona
from syke.polls import Polls
from syke.music_liked import LikedSongs
from syke.music_social import MusicSocial
from syke.rivalry import Rivalry
from syke.achievements import Achievements
from syke.human import Human
from syke.isolation import Isolation
from syke.stories import Stories
from syke.voicemaster import VoiceMaster
from syke.botprofile import BotProfile
from syke.memberlog import MemberLog
from syke.autochannel import AutoChannels
from syke.temproles import TempRoles
from syke.reminders import Reminders
from syke.autorole import AutoRole
from syke.snipe import Snipe
from syke.serverbackup import ServerBackup
from syke.boosts import Boosts
from syke.embedscript import EmbedTools
from syke.autoresponse import AutoResponse
from syke.messagelogs import MessageLogs
from syke.lastfm import LastFM
from syke.vanityrole import VanityRole
from syke.learn import Learn
from syke.tools import Tools
from syke.permcheck import PermCheck
from syke.servertools import ServerTools
from syke.votes import Votes
from syke.setupwizard import SetupWizardCog
from syke.botupdates import BotUpdates
from syke.colors import Colours
from syke.confessions import Confessions
from syke.chaingames import ChainGames
from syke.levels import Levels
from syke.roletools import RoleTools
from syke.giveaways import Giveaways
from test_commands import run


@pytest.fixture()
def bot(tmp_path):
    settings = replace(load_settings(), db_path=str(tmp_path / "h.db"), ai_provider="none", web_enabled=False)
    b = Syke(settings)
    b._connection.user = types.SimpleNamespace(id=999, mention="<@999>", name="SYKE")
    names = []
    for cog in (SykeCommands(b), Moderation(b), AutoMod(b), Security(b), TextFun(b), Community(b),
                Love(b), Money(b), MoneyShop(b), ItemAdmin(b), MoneyCards(b), MoneyGoals(b), MoneyWardrobe(b), MoneyIncome(b), DashboardCog(b),
                Tickets(b), Quotes(b), Starboard(b), Notices(b), RoleMenus(b), Music(b),
                Social(b), SlurCount(b), MemoryArchive(b), Lore(b), Persona(b), Polls(b), LikedSongs(b), MusicSocial(b), Rivalry(b), Achievements(b), Human(b), Isolation(b), Stories(b), Blacklist(b), VoiceMaster(b), BotProfile(b), MemberLog(b), AutoChannels(b), TempRoles(b), RoleTools(b), Reminders(b), AutoRole(b), Snipe(b), ServerBackup(b), Boosts(b), EmbedTools(b), AutoResponse(b), MessageLogs(b), LastFM(b), VanityRole(b), Learn(b), Tools(b), PermCheck(b), ServerTools(b), Votes(b), SetupWizardCog(b), BotUpdates(b), Colours(b), Confessions(b), ChainGames(b), Levels(b), Giveaways(b)):
        run(b.add_cog(cog))
        names.append(cog.qualified_name)
    yield b
    for name in names:  # unloads cogs -> cancels their background loops, no leaked tasks
        run(b.remove_cog(name))


def _top_level_names(bot):
    return {c.qualified_name for c in bot.commands if not c.hidden}


def test_every_command_is_in_a_category(bot):
    documented = set(CATEGORY_OF)
    live = _top_level_names(bot)
    missing = live - documented
    assert not missing, f"commands not in any help category: {sorted(missing)}"


def test_catalog_has_no_stale_entries(bot):
    live = _top_level_names(bot)
    stale = set(CATEGORY_OF) - live
    assert not stale, f"help lists commands that don't exist: {sorted(stale)}"


def test_each_command_lives_in_exactly_one_category():
    seen = {}
    for cat in CATALOG:
        for name in cat.commands:
            assert name not in seen, f"{name} is in both {seen[name]} and {cat.key}"
            seen[name] = cat.key


def _menu_text(view) -> str:
    """Every bit of text in a layout menu."""
    import discord
    out = []

    def walk(item):
        if isinstance(item, discord.ui.TextDisplay):
            out.append(item.content)
        for child in getattr(item, "children", []) or []:
            walk(child)
    for item in view.children:
        walk(item)
    return "\n".join(out)


def test_pages_build_for_every_category(bot):
    head, body, foot = home_text(bot, "!", "v1")
    assert all(CATEGORY_BY_KEY[k].title in body for k in ORDER)           # the home page lists every category
    assert sorted(ORDER) == sorted(c.key for c in CATALOG) and set(TAGLINE) == set(ORDER)
    assert len(head + body + foot) < 2000                                  # …and stays compact
    for cat in CATALOG:
        text = ""
        for part in range(len(category_pages(bot, cat))):
            head, body, foot = category_text(bot, cat, "!", part)
            assert len(head + body + foot) < 3800                          # fits one menu (4000 max)
            text += body
        for name in cat.commands:                                          # every command is on a page
            assert f"`{name}`" in text, (cat.key, name)


def test_menu_navigation(bot):
    import asyncio

    class Response:
        def __init__(self):
            self.edited = None

        async def edit_message(self, **kw):
            self.edited = kw

    async def run():
        menu = HelpMenu(bot, "!", "v1", author_id=5)
        assert "SYKE · Help" in _menu_text(menu)
        inter = types.SimpleNamespace(response=Response(), user=types.SimpleNamespace(id=5))
        await menu.step(inter, 1)                                          # ▶ from home → first category
        assert menu.page == ORDER[0] and inter.response.edited["view"] is menu
        await menu.step(inter, -1)
        assert menu.page == "home"
        await menu.go(inter, "mod")
        assert "Moderation" in _menu_text(menu) and "`warn`" in _menu_text(menu)
        await menu.search(inter, "br")                                     # an alias finds the command page
        assert menu.page == "cmd:boostrole" and "Back to Community" in str(
            [getattr(c, "label", "") for row in menu.children[0].children for c in getattr(row, "children", [])])
        await menu.search(inter, "plya")
        assert "did you mean `play`" in _menu_text(menu)
        assert len(_menu_text(menu)) < 4000
    asyncio.run(run())
    assert "play" in suggestions(bot, "plya")


def test_sections_cover_exactly_the_categorys_commands():
    for cat in CATALOG:
        if cat.sections:
            flat = [n for _, names in cat.sections for n in names]
            assert sorted(flat) == sorted(cat.commands), cat.key
            assert len(flat) == len(set(flat))


def test_restricted_commands_show_their_own_access(bot):
    servers = resolve_command(bot, "servers")
    assert "SYKE owners" in command_text(bot, servers, "!")[2]
    meta = next(c for c in CATALOG if c.key == "meta")
    assert "🔒" in "".join(category_text(bot, meta, "!", n)[1] for n in range(len(category_pages(bot, meta))))


def test_command_detail_includes_subcommands(bot):
    automod = resolve_command(bot, "automod")
    detail, body, foot = command_text(bot, automod, "!")
    assert "ignore" in body and "toxic" in body   # sub-commands are listed
    assert "**Usage**" in body


def test_resolve_by_alias_and_subcommand(bot):
    assert resolve_command(bot, "commands").name == "help"      # alias of help
    assert resolve_command(bot, "/profile").name == "profile"   # slash slash stripped
    assert resolve_command(bot, "antinuke").name == "antinuke"
    assert resolve_command(bot, "nonsense-xyz") is None
