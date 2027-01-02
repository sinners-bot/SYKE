"""SYKE Discord bot. Every command works both as a slash command and with the server prefix."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import random
import re

import emoji as emoji_lib
import sys
import time
from dataclasses import replace
from datetime import datetime, timezone
from typing import Callable, Optional, TypeVar
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

import discord
from discord import app_commands
from discord.ext import commands

from .style import BRAND, HERE, WARN, card
from . import vision
from .human import Human
from .regular import Regular
from .stories import Stories
from .voicemaster import ControlPanel, VoiceMaster
from .botprofile import BotProfile
from .memberlog import MemberLog
from .autochannel import AutoChannels
from .temproles import TempRoles
from .roletools import RoleTools
from .reminders import Reminders
from .autorole import AutoRole
from .snipe import Snipe
from .serverbackup import ServerBackup
from .boosts import Boosts
from .embedscript import EmbedTools
from .autoresponse import AutoResponse
from .messagelogs import MessageLogs
from . import lastfm
from .lastfm import LastFM
from .vanityrole import VanityRole
from .learn import Learn
from .tools import Tools
from .permcheck import PermCheck
from .servertools import ServerTools
from .votes import Votes
from .setupwizard import SetupWizardCog
from .botupdates import BotUpdates
from .intro import Intro
from .awareness import Awareness
from .colors import Colours
from .confessions import Confessions
from .chaingames import ChainGames
from .lexicon import CHAT_FILLER, STOPWORDS
from .lexicon import CHAT_SLANG as CHAT_SLANG_WORDS
from .isolation import Isolation
from . import awareness
from . import blacklist
from .owners import bypass_checks, is_owner, set_owners
from .edge import EDGE_KEY, edge_rules
from .freaky import FREAKY_KEY, freaky_rules, says_under_18
from .freaky import clamp as freaky_clamp
from .persona_core import ago
from .edge import clamp as edge_clamp
from . import ai
from .ai import NO_PICK, compose_reply, pick_line, write_roast, write_ship_blurb, write_tldr
from .render import bar as score_bar
from .ask import AskUnavailable, ask
from .cards import MESSAGE_VIEW_TIMEOUT, ProfileView, aura_page, build_pages, iq_page, leaderboard_page
from .config import Settings, load_settings
from .dexify import dexify_text
from . import expressions
from . import features, insights
from .giveaways import Giveaways
from .levels import Levels
from . import help as help_menu
from .demo import PERSONAS, build_demo_server
from .invites import (
    INVITE_GONE_SECONDS,
    INVITE_SETTLE_SECONDS,
    InviteUse,
    invite_from_discord,
    join_lines,
    remember_invite,
    settle_invites,
)
from .markov import build_chain
from .models import Msg
from .automod import AutoMod, help_lines as automod_help
from .community import Community, help_lines as community_help
from .dashboard import DashboardCog
from .love import Love
from .money import Money
from .money_cards import MoneyCards
from .money_cosmetics import MoneyWardrobe
from .money_income import MoneyIncome
from .money_goals import MoneyGoals
from .money_shop import ItemAdmin, MoneyShop
from .tickets import Tickets
from .quotes import Quotes
from .starboard import Starboard
from .notices import Notices
from .rolemenus import RoleMenus
from .music import Music
from .social import Social
from .slurs import SlurCount
from .memory_archive import MemoryArchive
from .persona import Persona
from .polls import Polls
from .music_liked import LikedSongs
from .music_social import MusicSocial
from .rivalry import Rivalry
from .achievements import Achievements
from .lore import Lore
from .moderation import Moderation, help_lines as moderation_help, pretty as pretty_permission
from .profile import Profile, ServerAnalysis, analyze_server, build_profile, refine_scores
from .scanner import Scanner, searchable_text as to_searchable_text, to_msg
from .security import Security
from .textfun import TextFun
from .ship import read_ship, ship_embed, voice_sample
from .showcase import ShowcaseView, tour_page
from .storage import Storage
from .tldr import (
    TLDR_CAP,
    TLDR_FETCH,
    span_label,
    TLDR_TARGET,
    Line,
    assemble,
    digest,
    from_discord_message,
    offline_summary,
    prompt_facts,
    prompt_sample,
    tldr_embed,
)
from .traits import TRAIT_META, TRAITS
from .verify import (
    VerifyView,
    bots_stay_out,
    clear_channel,
    explain_current,
    grant,
    post_panel,
    refresh_panel,
    set_channel,
    set_cross_role,
    set_grant_role,
    set_remove_role,
    set_text,
    staff_only,
    turn_off,
    verify_locked,
)
from .yap import (
    CUSTOM_EMOJI_TAG,
    Turn,
    Voice,
    build_voice,
    strip_links,
    detect_tone,
    emoji_id,
    pick_gif,
    TALK_KEY,
    YAP_CUSTOM_KEY,
    YAP_HABITS_KEY,
    YAP_ROOMS_KEY,
    TALK_LEVELS,
    folded,
    gif_name,
    make_typo,
    name_words,
    talks_to_someone_else,
    trending_words,
    talk_level,
    offline_pick,
    query_weights,
    rank,
    remixes,
    search_terms,
)

log = logging.getLogger("syke")
# Blacklisted the first time this runs (the owner can lift it with `blacklist remove`).
BLACKLIST_SEED = (1413573321798455386,)
URL_GIF = re.compile(r"tenor\.com/|giphy\.com/|klipy\.com/|\.gif\b", re.IGNORECASE)

ALL_TIMEZONES = sorted(available_timezones())
DEMO_MESSAGES = build_demo_server(headline_volume=400)
MAX_PREFIX_LENGTH = 5
MENTION_ONLY = "<mention>"
MENTION_WORDS = {"mention", "@", "ping", "@mention"}
VERSION = (os.getenv("RAILWAY_GIT_COMMIT_SHA") or "dev")[:7]
NEEDED_PERMISSIONS = ("view_channel", "send_messages", "embed_links", "read_message_history")
# Every permission SYKE's features use, with the feature. The invite asks for Administrator (which covers
# all of these); this list is what the hello card checks when an owner unticks Administrator on the invite.
# Discord only lets a bot allow or deny permissions it has itself, so the member permissions !restrict and
# !afflict take away are here too.
PERMISSION_REASONS = {
    "view_channel": "see channels", "send_messages": "talk", "send_messages_in_threads": "talk in tickets",
    "embed_links": "send cards", "attach_files": "send pictures", "read_message_history": "read replies",
    "add_reactions": "react", "use_external_emojis": "its own emojis", "use_external_stickers": "!restrict",
    "manage_messages": "delete spam and pin", "manage_threads": "tickets and threads",
    "create_public_threads": "auto-threads", "create_private_threads": "tickets",
    "manage_channels": "VoiceMaster, slowmode, the setup wizard", "manage_roles": "roles, verification, locks",
    "manage_guild": "invite tracking", "manage_webhooks": "!afflict", "manage_emojis": "!steal",
    "create_expressions": "!steal", "view_audit_log": "anti-nuke and logs", "moderate_members": "timeouts",
    "kick_members": "kicks", "ban_members": "bans", "manage_nicknames": "AFK names",
    "change_nickname": "its nickname", "connect": "music and VoiceMaster", "speak": "music",
    "stream": "VoiceMaster", "use_voice_activation": "VoiceMaster", "move_members": "VoiceMaster",
    "use_application_commands": "!afflict", "send_voice_messages": "!afflict", "send_polls": "!afflict",
    "use_external_apps": "!afflict", "use_embedded_activities": "!afflict",
}
INVITE_PERMISSIONS = tuple(p for p in PERMISSION_REASONS if p in discord.Permissions.VALID_FLAGS)
INSTALL_SCOPES = ["bot", "applications.commands"]
MIN_MIMIC_MESSAGES = 10
SERVER_LIST_LIMIT = 20
COLLECT_DEFAULT = 5000
COLLECT_MAX = 20000
COLLECT_SINCE_CAP = 500_000      # per channel, for `collect since …` / `collect all`
COLLECT_BATCH = 1000
COLLECT_PROGRESS_SECONDS = 8
YAP_REPLY_COOLDOWN = 4
YAP_SEARCH = 60       # candidate lines sent to the AI per yap — trimmed from 150 to cut input tokens ~2/3
YAP_RANDOM = 15
YAP_CONTEXT = 14
PICK_SHOWN = 30
COMMON_WORDS = STOPWORDS | CHAT_FILLER   # never treated as someone's name
DIVIDER_ROLE = re.compile(r"^[\W_]{3,}|[\W_]{3,}$")   # '──── Games ────', '=== Pings ==='
ACTION_HINTS = {   # an action only runs when what they said actually asks for it
    "join": re.compile(r"\b(?:vc|voice|call|join|hop|come|pull up|get in)\b", re.I),
    "leave": re.compile(r"\b(?:leave|dc|disconnect|get out|bounce|go away|kick yourself|stop)\b", re.I),
    "play": re.compile(r"\b(?:play|put on|queue|bump|spin|throw on)\b", re.I),
    "radio": re.compile(r"\b(?:radio|station|play|put on)\b", re.I),
    "story": re.compile(r"\b(?:story|stories|audiobook|audio book|read (?:me|us)|tell (?:me|us) a|bedtime)\b", re.I),
    "skip": re.compile(r"\b(?:skip|next|change (?:the )?song)\b", re.I),
    "pause": re.compile(r"\b(?:pause|hold up|wait)\b", re.I),
    "resume": re.compile(r"\b(?:resume|unpause|continue|keep going|play again)\b", re.I),
    "stop": re.compile(r"\b(?:stop|shut (?:it|up)|turn (?:it )?off|enough)\b", re.I),
    "dm": re.compile(r"\b(?:dm|dms|pm|message|text|inbox|slide)\b", re.I),
}
DM_REQUEST_GAP = 300        # seconds between DMs SYKE sends someone because they asked
DM_COOLDOWN = 2.0           # seconds between DM replies to one person
TYPO_CHANCE = 0.04          # a reply goes out with a typo, fixed with "*word" a second later
EDIT_INSTEAD = 0.15         # of two-part replies: edit the first message instead of sending a second
NVM_CHANCE = 0.006
WRONG_REPLY = 0.005         # once in a long while: reply to the wrong message, then "mb wrong reply"          # very rarely: delete the reply and send "nvm"
REACT_WITH_REPLY = 0.35     # when the AI suggests a reaction and also replies, react too this often
YAP_REACT_ONLY = 0.3        # jumping in: just react to the message instead of saying something
YAP_REACT_LATER = 0.3       # ...and sometimes still say something a bit later           # best-matching real lines the AI chooses a random yap from
YAP_TONED = 20
YAP_CHAIN_SIZE = 15000
YAP_CHAIN_TTL = 600
YAP_RECENT = 16
# How often a yap carries a server emoji / sticker / gif the chat actually uses.
YAP_EMOJI_CHANCE = 0.4
YAP_STICKER_CHANCE = 0.05     # only when SYKE jumps in on his own; replies to people are always words
YAP_GIF_CHANCE = 0.08
YAP_STICKER_SCAN = 60
ASK_TAG = "SYKE AI"
ASK_COOLDOWN = 3
ASK_MEMORY = 500
ANSWER_LIMIT = 4000
TRAIT_ALIASES: dict[str, str] = {
    **{t: t for t in TRAITS},
    "funniest": "funny", "freak": "freaky", "chaos": "chaotic", "smart": "serious",
    "active": "active", "messages": "active", "yap": "active", "yapper": "active",
    "iq": "iq", "smartest": "iq", "brain": "iq", "brains": "iq",
    "aura": "aura", "auras": "aura", "rizz": "aura", "presence": "aura",
}
TRAIT_TITLES: dict[str, str] = {
    **{t: f"{TRAIT_META[t][0]} {TRAIT_META[t][1]}" for t in TRAITS},
    "active": "💬 Most active",
    "iq": "🧠 Highest IQ",
    "aura": "✨ Highest aura",
}
PERSONA_BY_NAME: dict[str, int] = {name.lower(): uid for uid, (name, _, _) in PERSONAS.items()}

F = TypeVar("F", bound=Callable)


def _same_attachment(existing, image) -> bool:
    if existing is image:
        return True
    existing_id = getattr(existing, "id", None)
    image_id = getattr(image, "id", None)
    return existing_id is not None and existing_id == image_id


def author_name(user) -> str:
    return getattr(user, "display_name", None) or getattr(user, "name", None) or "someone"


def readable(message: discord.Message, text: str) -> str:
    """`text` with user mentions turned into @names, so the AI knows who's meant."""
    for user in getattr(message, "mentions", ()):
        name = f"@{author_name(user)}"
        text = text.replace(f"<@{user.id}>", name).replace(f"<@!{user.id}>", name)
    return text


def where(channel) -> str:
    guild = getattr(channel, "guild", None)
    if guild is None:
        return "a private DM"
    return f"#{getattr(channel, 'name', 'chat')} in the Discord server {guild.name!r}"


def answer_embed(question: str, answer: str, author) -> discord.Embed:
    if len(answer) > ANSWER_LIMIT:
        answer = answer[:ANSWER_LIMIT - 1].rstrip() + "…"
    embed = discord.Embed(description=answer, colour=BRAND)
    avatar = getattr(getattr(author, "display_avatar", None), "url", None)
    embed.set_author(name=f"❓ {' '.join(question.split())}"[:250], icon_url=avatar)
    embed.set_footer(text=f"Asked by {author_name(author)} • reply to follow up • {ASK_TAG}")
    return embed


def install_permissions() -> discord.Permissions:
    # SYKE is invited with Administrator: it covers everything in INVITE_PERMISSIONS and the anti-nuke and
    # anti-raid tooling, so nothing is missing on a fresh add.
    return discord.Permissions(administrator=True)


def missing_permissions(guild) -> list[str]:
    """Invite permissions SYKE doesn't have in this server (an owner can untick them when adding it)."""
    perms = getattr(getattr(guild, "me", None), "guild_permissions", None)
    if perms is None or getattr(perms, "administrator", False):
        return []
    return [p for p in INVITE_PERMISSIONS if not getattr(perms, p, False)]


def invite_view(url: str) -> discord.ui.View:
    view = discord.ui.View()
    view.add_item(discord.ui.Button(label="Add SYKE to your server", emoji="➕", url=url))
    return view


def notice(title: str, body: str, colour: discord.Colour = WARN) -> discord.Embed:
    return card(title, body, colour)


def corpus_row(message: discord.Message) -> tuple:
    return msg_row(to_msg(message))


def msg_row(m: Msg) -> tuple:
    return (m.message_id, m.channel_id, m.author_id, m.content, m.created_at.timestamp(),
            m.author_name, m.laugh_reactions, m.total_reactions, m.reply_to,
            m.search_text or m.content or "")


def server_emojis(guild: discord.Guild) -> dict[str, str]:
    """Custom emojis SYKE can post here, by name."""
    return {e.name: str(e) for e in getattr(guild, "emojis", ()) if getattr(e, "available", True)}


def public() -> Callable[[F], F]:
    def decorator(func: F) -> F:
        func = app_commands.guild_only()(func)
        return commands.guild_only()(func)
    return decorator


def feature_off_card(bot, guild_id: int, feature) -> discord.Embed:
    p = bot.display_prefix(guild_id) if guild_id else bot.settings.default_prefix
    return notice(f"{feature.name} is off here",
                  f"An admin switched **{feature.name}** off in this server. Admins can switch it back on in the "
                  f"dashboard's Features page, or with `{p}feature {feature.key} on`.")


def is_admin(bot: Syke, member: discord.abc.User) -> bool:
    if member.id in bot.settings.owner_ids:
        return True
    perms = getattr(member, "guild_permissions", None)
    return bool(perms and perms.manage_guild)


async def _admin_predicate(ctx: commands.Context) -> bool:
    if is_admin(ctx.bot, ctx.author):
        return True
    raise commands.MissingPermissions(["manage_guild"])


def admin() -> Callable[[F], F]:
    """Manage Server or a SYKE owner (SYKE_OWNER_IDS).

    The slash versions stay hidden from members without Manage Server; Discord enforces that
    itself, so owners without the permission use the prefix or @mention form instead.
    """
    def decorator(func: F) -> F:
        func = app_commands.default_permissions(manage_guild=True)(func)
        func = commands.check(_admin_predicate)(func)
        return public()(func)
    return decorator


def dollar_tldr(text: str) -> bool:
    """`$tldr` is its own command, whatever prefix this server uses."""
    head = (text or "").lstrip()
    if len(head) < 5 or not head.casefold().startswith("$tldr"):
        return False
    return len(head) == 5 or head[5].isspace()


async def resolve_prefix(bot: Syke, message: discord.Message) -> list[str]:
    try:
        prefix = bot.prefix_for(message.guild.id) if message.guild else bot.settings.default_prefix
    except Exception:
        log.exception("Couldn't read the prefix")
        prefix = bot.settings.default_prefix
    if not isinstance(prefix, str) or not prefix:
        prefix = bot.settings.default_prefix
    if prefix == MENTION_ONLY:
        return commands.when_mentioned(bot, message)
    found = commands.when_mentioned_or(prefix)(bot, message)
    # "Syke inviter" should hit a prefix stored as "syke". The mention forms stay first.
    text = message.content or ""
    folded = text[:len(prefix)].casefold()
    if folded == prefix.casefold() and not text.startswith(prefix):
        found.append(text[:len(prefix)])
    if dollar_tldr(text) and "$" not in found:
        found.append("$")
    return [item for item in found if isinstance(item, str) and item]


class MissingChannelPermissions(commands.CheckFailure):
    def __init__(self, missing: list[str]) -> None:
        super().__init__(f"missing {', '.join(missing)}")
        self.missing = missing


class SykeContext(commands.Context):
    async def reply(self, content=None, **kwargs):
        """Fall back to a plain message when Discord refuses a reply (e.g. no Read Message History)."""
        try:
            return await super().reply(content, **kwargs)
        except discord.HTTPException:
            if self.interaction is not None:
                raise
            log.warning("Reply failed in #%s; retrying without a message reference", getattr(self.channel, "name", "?"))
            kwargs.pop("mention_author", None)
            return await self.send(content, **kwargs)


class Syke(commands.Bot):
    def __init__(self, settings: Settings, *, track_members: bool = True,
                 track_presences: bool | None = None) -> None:
        intents = discord.Intents.default()
        intents.message_content = True
        # Join events, so !inviter can see who used an invite. Chunking every member
        # isn't needed for that and would delay startup on large servers.
        # Discord closes the whole connection if this is requested but not enabled
        # in the Developer Portal, so startup can turn it off and keep commands working.
        intents.members = track_members
        # Presence (custom statuses) is only for vanity roles and is opt-in: SYKE_PRESENCES=1 after turning on
        # Presence Intent in the Developer Portal. launch() falls back without it if Discord refuses.
        intents.presences = settings.track_presences if track_presences is None else track_presences
        super().__init__(
            command_prefix=resolve_prefix,
            intents=intents,
            help_command=None,
            case_insensitive=True,
            # "syke inviter" and "sykeinviter" are the same command when the prefix is syke.
            strip_after_prefix=True,
            chunk_guilds_at_startup=False,
            allowed_mentions=discord.AllowedMentions.none(),
        )
        self.settings = settings
        self._feature_commands: dict[str, str] | None = None
        set_owners(settings.owner_ids)
        self.storage = Storage(settings.db_path)
        blacklist.load(self.storage, seed=BLACKLIST_SEED)
        blacklist.guard_interactions(self)
        self.scanner = Scanner(settings.scan_limit, settings.cache_minutes)
        self._prefixes: dict[int, str] = {}
        self._analyses: dict[int, tuple[tuple, ServerAnalysis]] = {}
        self._ingested: dict[int, float] = {}
        self._background: set[asyncio.Task] = set()
        self._warmed = False
        self._last_yap: dict[int, float] = {}
        self._last_comeback: dict[tuple[int, int], float] = {}
        self.human_pace = 1.0   # scales the gaps between split messages (tests set 0)
        self._homes: dict[int, tuple[float, int | None]] = {}   # user -> (checked at, home server for DMs)
        self._last_dm: dict[int, float] = {}
        self._name_words: dict[int, tuple[float, set[str]]] = {}
        self._slang: dict[int, tuple[float, list[str]]] = {}
        self._fetched_members: dict[tuple[int, int], tuple[float, object]] = {}
        self._dm_requests: dict[int, float] = {}
        self._recent_yaps: dict[int, list[str]] = {}
        self._chat_times: dict[int, list[float]] = {}         # channel -> when the last messages SYKE read were sent
        self._last_ask: dict[int, float] = {}
        self._asks: dict[int, list[dict]] = {}
        self._voices: dict[int, tuple[float, Voice]] = {}
        self._history_version: dict[int, int] = {}
        self._last_summary: dict[tuple[int, int], str] = {}
        self._deep_scans: set[tuple[int, int]] = set()
        self._invite_cache: dict[int, dict[str, InviteUse]] = {}
        self._invite_gone: dict[int, dict[str, tuple[InviteUse, float]]] = {}
        self._invite_locks: dict[int, asyncio.Lock] = {}
        self._invite_blind: set[int] = set()
        self._invite_settle = INVITE_SETTLE_SECONDS
        self._started = time.time()
        self.app_public: bool | None = None
        self.web = None
        self.add_check(self.channel_check)

    def dispatch(self, event_name: str, /, *args, **kwargs) -> None:
        """Blacklisted users never reach SYKE's listeners or commands; only moderation still sees them."""
        if blacklist.is_blocked(blacklist.event_user(event_name, args)):
            if event_name == "message":
                if getattr(args[0], "guild", 1) is None:
                    self.note_dm(args[0])      # SYKE won't answer, but the owner's DM list still shows them
                else:
                    self._store_blacklisted(args[0])   # searchable in the dashboard, never read by SYKE
            method = "on_" + event_name
            for listener in self.extra_events.get(method, []):
                if blacklist.moderation_only(listener):
                    self._schedule_event(listener, method, *args, **kwargs)
            return
        super().dispatch(event_name, *args, **kwargs)

    async def _remove_economy_emojis(self) -> None:
        """Delete the emojis the old economy uploaded to SYKE's application (SykeBucks, Credits, the casino, the
        departments). Runs once, after the economy was removed."""
        try:
            await self.wait_until_ready()
            gone = 0
            for emoji in await self.fetch_application_emojis():
                if emoji.name.startswith("strip_"):
                    with contextlib.suppress(discord.HTTPException):
                        await emoji.delete()
                        gone += 1
            log.info("Deleted %d economy emojis", gone)
        except Exception:
            log.exception("Couldn't delete the economy emojis")

    async def _mark_guild(self, ctx: commands.Context) -> None:
        """Before each command: which server its replies are for (economy cards take on that server's look)."""
        HERE.set(ctx.guild)

    async def setup_hook(self) -> None:
        self.before_invoke(self._mark_guild)
        ai.set_daily_budget(self.settings.ai_daily_usd)     # hard cap on estimated AI spend per day
        if self.storage.run_once("economy_removed_2026_12"):
            log.info("The old economy is deleted for good: %s", self.storage.remove_economy())
            asyncio.get_running_loop().create_task(self._remove_economy_emojis())
        self.add_check(self.feature_gate)
        self.tree.interaction_check = self.slash_feature_gate
        await self.add_cog(blacklist.Blacklist(self))
        await self.add_cog(SykeCommands(self))
        await self.add_cog(Moderation(self))
        await self.add_cog(Isolation(self))
        await self.add_cog(AutoMod(self))
        await self.add_cog(Security(self))
        await self.add_cog(TextFun(self))
        await self.add_cog(Community(self))
        await self.add_cog(Love(self))
        await self.add_cog(Money(self))
        await self.add_cog(MoneyShop(self))
        await self.add_cog(ItemAdmin(self))
        await self.add_cog(MoneyCards(self))
        await self.add_cog(MoneyGoals(self))
        await self.add_cog(MoneyWardrobe(self))
        await self.add_cog(MoneyIncome(self))
        await self.add_cog(DashboardCog(self))
        await self.add_cog(Tickets(self))
        await self.add_cog(Quotes(self))
        await self.add_cog(Starboard(self))
        await self.add_cog(Notices(self))
        await self.add_cog(RoleMenus(self))
        await self.add_cog(Music(self))
        await self.add_cog(Social(self))
        await self.add_cog(SlurCount(self))
        await self.add_cog(MemoryArchive(self))
        await self.add_cog(Persona(self))
        await self.add_cog(Polls(self))
        await self.add_cog(LikedSongs(self))
        await self.add_cog(MusicSocial(self))
        await self.add_cog(Rivalry(self))
        await self.add_cog(Achievements(self))
        await self.add_cog(Lore(self))
        await self.add_cog(Human(self))
        await self.add_cog(Regular(self))
        await self.add_cog(Stories(self))
        vm = VoiceMaster(self)
        await self.add_cog(vm)
        self.add_view(ControlPanel(vm))
        await self.add_cog(BotProfile(self))
        await self.add_cog(MemberLog(self))
        await self.add_cog(AutoChannels(self))
        for cog in (TempRoles, RoleTools, Reminders, AutoRole, Snipe, ServerBackup, Boosts, EmbedTools, AutoResponse,
                    MessageLogs, *((LastFM,) if lastfm.ENABLED else ()), VanityRole, Learn, Tools, PermCheck, ServerTools, Votes, SetupWizardCog,
                    BotUpdates, Intro, Awareness, Colours, Confessions, ChainGames, insights.Insights, Levels,
                    Giveaways):
            await self.add_cog(cog(self))        # persistent voice-control buttons survive restarts
        log.info("Owners pass the permission checks of %d commands", bypass_checks(self))
        if self.settings.web_enabled:
            try:
                from .web import WebDashboard
                self.web = WebDashboard(self)
                self._attach_public_api(self.web.app)
                await self.web.start()
            except Exception:
                log.exception("Owner web dashboard failed to start; the bot keeps running")
        self.add_view(ProfileView(self.load_card))
        self.add_view(ShowcaseView(self.tour_prefix, self.invite_url()))
        self.add_view(VerifyView())
        self.spawn(self._configure_install())
        log.info("SYKE %s starting: %d prefix commands, default prefix %r",
                 VERSION, len(self.commands), self.settings.default_prefix)
        try:
            if self.settings.dev_guild_id:
                guild = discord.Object(id=self.settings.dev_guild_id)
                self.tree.copy_global_to(guild=guild)
                synced = await self.tree.sync(guild=guild)
                log.info("Synced %d slash commands to dev guild %s", len(synced), guild.id)
            else:
                synced = await self.tree.sync()
                log.info("Synced %d global slash commands (may take a while to appear)", len(synced))
        except discord.HTTPException:
            log.exception("Slash command sync failed; prefix commands still work")

    def _attach_public_api(self, app) -> None:
        """The API behind the public dashboard website (any Discord user, scoped to their own servers)."""
        try:
            from .api import PublicAPI
            PublicAPI(self).add_routes(app)
            log.info("Dashboard API at /api/v1 for %s", self.settings.dashboard_url or "(SYKE_DASHBOARD_URL not set)")
        except Exception:
            log.exception("Dashboard API failed to load; the owner dashboard keeps running")

    async def get_context(self, origin, *, cls=None):
        return await super().get_context(origin, cls=cls or SykeContext)

    async def close(self) -> None:
        if self.web is not None:
            with contextlib.suppress(Exception):
                await self.web.close()
        await super().close()

    async def on_guild_join(self, guild: discord.Guild) -> None:
        log.info("Joined %r (%s)", guild.name, guild.id)
        self.spawn(self._load_invites(guild))

    async def on_guild_remove(self, guild: discord.Guild) -> None:
        log.info("Removed from %r (%s)", guild.name, guild.id)
        self._invite_cache.pop(guild.id, None)
        self._invite_gone.pop(guild.id, None)
        self._invite_locks.pop(guild.id, None)
        self._invite_blind.discard(guild.id)

    def _invite_lock(self, guild_id: int) -> asyncio.Lock:
        lock = self._invite_locks.get(guild_id)
        if lock is None:
            lock = asyncio.Lock()
            self._invite_locks[guild_id] = lock
        return lock

    async def _fetch_invite_uses(self, guild: discord.Guild) -> list[InviteUse] | None:
        """Current invites, or None when SYKE isn't allowed to read them."""
        me = getattr(guild, "me", None)
        perms = getattr(me, "guild_permissions", None)
        if perms is not None and not (perms.manage_guild or perms.administrator):
            return None
        try:
            invites = await guild.invites()
        except discord.Forbidden:
            return None
        except discord.HTTPException:
            log.warning("Couldn't list invites in %s", getattr(guild, "id", "?"), exc_info=True)
            return None
        found = [invite_from_discord(invite) for invite in invites]
        vanity = await self._vanity_use(guild)
        if vanity is not None:
            found = [inv for inv in found if inv.code != vanity.code]
            found.append(vanity)
        return found

    async def _vanity_use(self, guild: discord.Guild) -> InviteUse | None:
        if "VANITY_URL" not in (getattr(guild, "features", None) or ()):
            return None
        try:
            invite = await guild.vanity_invite()
        except discord.HTTPException:
            return None
        if invite is None:
            return None
        return invite_from_discord(invite, vanity=True)

    async def _load_invites(self, guild: discord.Guild) -> None:
        async with self._invite_lock(guild.id):
            found = await self._fetch_invite_uses(guild)
            if found is None:
                if guild.id not in self._invite_blind:
                    self._invite_blind.add(guild.id)
                    log.warning(
                        "Can't read invites in %s (%s). Give SYKE Manage Server so !inviter works.",
                        getattr(guild, "name", "?"), guild.id,
                    )
                return
            self._invite_blind.discard(guild.id)
            self._invite_cache[guild.id] = {inv.code: inv for inv in found}
            log.info("Watching %d invite(s) in %s", len(found), guild.id)

    def _store_join(self, guild_id: int, user_id: int, joined_at: float, chosen: InviteUse | None) -> None:
        if chosen is None:
            self.storage.remember_join(
                guild_id, user_id, inviter_id=None, inviter_name="", code="", kind="unknown", joined_at=joined_at,
            )
            return
        self.storage.remember_join(
            guild_id, user_id,
            inviter_id=None if chosen.vanity else chosen.inviter_id,
            inviter_name="" if chosen.vanity else chosen.inviter_name,
            code=chosen.code,
            kind="vanity" if chosen.vanity else "user",
            joined_at=joined_at,
        )

    async def _record_join(self, member: discord.Member) -> None:
        guild = member.guild
        if guild is None:
            return
        async with self._invite_lock(guild.id):
            had_cache = guild.id in self._invite_cache
            before = dict(self._invite_cache.get(guild.id, {}))
            if had_cache:
                now = time.monotonic()
                pending: dict[str, InviteUse] = {}
                for code, (inv, seen) in self._invite_gone.get(guild.id, {}).items():
                    if now - seen <= INVITE_GONE_SECONDS:
                        pending[code] = inv
                        before.setdefault(code, inv)
                if pending:
                    self._invite_gone[guild.id] = {
                        code: self._invite_gone[guild.id][code] for code in pending
                    }
                else:
                    self._invite_gone.pop(guild.id, None)
            await asyncio.sleep(self._invite_settle)
            found = await self._fetch_invite_uses(guild)
            if found is None:
                return
            if not had_cache:
                self._invite_cache[guild.id] = {inv.code: inv for inv in found}
                log.info("Started watching %d invite(s) in %s after a join", len(found), guild.id)
                return
            chosen, cache = settle_invites(before, found)
            self._invite_cache[guild.id] = cache
            self._invite_gone.pop(guild.id, None)
            joined = getattr(member, "joined_at", None)
            joined_at = joined.timestamp() if joined is not None and hasattr(joined, "timestamp") else time.time()
            self._store_join(guild.id, member.id, joined_at, chosen)
            log.info("Recorded join of %s in %s via %s", member.id, guild.id, chosen.code if chosen else "unknown")

    async def on_invite_create(self, invite: discord.Invite) -> None:
        guild_id = getattr(getattr(invite, "guild", None), "id", None)
        if guild_id is None or guild_id not in self._invite_cache:
            return
        async with self._invite_lock(guild_id):
            cache = self._invite_cache.get(guild_id)
            if cache is None:
                return
            remember_invite(cache, invite_from_discord(invite))
            self._invite_gone.get(guild_id, {}).pop(getattr(invite, "code", ""), None)

    async def on_invite_delete(self, invite: discord.Invite) -> None:
        guild_id = getattr(getattr(invite, "guild", None), "id", None)
        code = getattr(invite, "code", None)
        if guild_id is None or not code or guild_id not in self._invite_cache:
            return
        async with self._invite_lock(guild_id):
            cache = self._invite_cache.get(guild_id)
            if not cache:
                return
            removed = cache.pop(code, None)
            if removed is not None:
                self._invite_gone.setdefault(guild_id, {})[code] = (removed, time.monotonic())

    async def on_member_join(self, member: discord.Member) -> None:
        if not self.intents.members:
            return
        await self._record_join(member)

    def invite_url(self) -> str:
        return discord.utils.oauth_url(
            self.application_id or (self.user.id if self.user else 0),
            permissions=install_permissions(),
            scopes=INSTALL_SCOPES,
        )

    def tour_prefix(self, guild_id: int | None) -> str:
        return self.display_prefix(guild_id) if guild_id else self.settings.default_prefix

    async def _configure_install(self) -> None:
        """Make Discord's "Add App" button on SYKE's profile add it to a server with the right permissions."""
        try:
            app = await self.application_info()
        except discord.HTTPException:
            log.exception("Couldn't read application info")
            return
        self.app_public = app.bot_public
        if not app.bot_public:
            log.warning("'Public Bot' is off in the Developer Portal (Bot tab): only you can add SYKE to servers")
        if app.custom_install_url:
            log.info("Using the custom install link from the Developer Portal: %s", app.custom_install_url)
            return
        if not self.settings.manage_install:
            return
        config = app.guild_integration_config
        current = config.oauth2_install_params if config else None
        if current and set(current.scopes) == set(INSTALL_SCOPES) and current.permissions == install_permissions():
            log.info("Add App button already installs SYKE to servers")
            return
        try:
            await app.edit(
                guild_install_scopes=INSTALL_SCOPES,
                guild_install_permissions=install_permissions(),
                reason="Let the Add App button add SYKE to servers",
            )
            log.info("Add App button now installs SYKE to servers with scopes %s", ", ".join(INSTALL_SCOPES))
        except discord.HTTPException as exc:
            log.warning("Couldn't set install settings (%s); set Installation > Install Link to "
                        "'Discord Provided Link' in the Developer Portal instead", exc)

    def reach(self) -> tuple[int, int]:
        """Servers SYKE is in, and the members across them."""
        return len(self.guilds), sum(g.member_count or 0 for g in self.guilds)

    async def on_command(self, ctx: commands.Context) -> None:
        where = f"{ctx.guild.id}/#{getattr(ctx.channel, 'name', ctx.channel.id)}" if ctx.guild else "DM"
        style = "slash" if ctx.interaction else f"prefix {ctx.prefix!r}"
        override = ""
        perms = getattr(ctx.author, "guild_permissions", None)
        if ctx.author.id in self.settings.owner_ids and not (perms and perms.manage_guild):
            override = " [owner override]"
        log.info("%s ran %s (%s) in %s%s", ctx.author, ctx.command.qualified_name, style, where, override)

    async def on_ready(self) -> None:
        log.info("SYKE %s online as %s in %d servers (AI: %s)", VERSION, self.user, len(self.guilds), self.settings.ai_provider)
        if not self.intents.message_content:
            log.warning("Message Content intent is off: prefix commands will not work")
        if not self.intents.members:
            log.warning("Server Members intent is off, so !inviter cannot record new joins")
        else:
            for guild in self.guilds:
                self.spawn(self._load_invites(guild))
        for guild in self.guilds:
            log.info("  member of %r (%s), prefix %r", guild.name, guild.id, self.display_prefix(guild.id))
        if self.settings.owner_ids:
            log.info("Owners with admin access everywhere: %s", ", ".join(map(str, sorted(self.settings.owner_ids))))
        activity = discord.Activity(type=discord.ActivityType.watching, name=f"you 👁️ | {self.settings.default_prefix}help")
        await self.change_presence(activity=activity)
        if not self._warmed:
            self._warmed = True
            for guild in self.guilds:
                if self.storage.tracked(guild.id):
                    self.spawn(self._warm(guild))
            self.spawn(self._refresh_verify_panels())

    async def _refresh_verify_panels(self) -> None:
        """Verify panels with SYKE's own text once told members to run !verify, which is staff-only now:
        bring them up to date once."""
        for guild in list(self.guilds):
            if self.storage.get_config(guild.id, "verify_roles").get("panel_text_v") == 2:
                continue
            settings = self.storage.verification(guild.id)
            if settings[5] and not settings[3]:                        # a panel, with the default text
                with contextlib.suppress(Exception):
                    await refresh_panel(self, guild, self.prefix_for(guild.id))
                await asyncio.sleep(2)
            self.storage.update_config(guild.id, "verify_roles", panel_text_v=2)

    def spawn(self, coro) -> asyncio.Task:
        task = asyncio.create_task(coro)
        self._background.add(task)
        task.add_done_callback(self._background.discard)
        return task

    async def _warm(self, guild: discord.Guild) -> None:
        """Read watched channels after startup so the first !profile doesn't wait on a full scan."""
        started = time.monotonic()
        try:
            await self.analyze(guild)
            log.info("Pre-scanned %r in %.1fs", guild.name, time.monotonic() - started)
        except Exception:
            log.exception("Pre-scan of %r failed", guild.name)

    def note_dm(self, message) -> None:
        """Keep SYKE's own list of DM conversations, for the dashboard (both directions)."""
        mine = self.user is not None and getattr(message.author, "id", None) == self.user.id
        person = getattr(message.channel, "recipient", None) if mine else message.author
        if person is None or getattr(person, "id", None) is None or (not mine and getattr(person, "bot", False)):
            return
        created = getattr(message, "created_at", None)
        at = created.timestamp() if created else time.time()
        with contextlib.suppress(Exception):
            self.storage.note_dm(person.id, getattr(person, "global_name", None) or getattr(person, "name", "") or "",
                                 at)

    def _store_searchable(self, message) -> None:
        """Index messages the main corpus never stores — bot logs/embeds and caption-less media — so the dashboard
        can search them. The main corpus already covers human text (with its embeds), so skip those. SYKE never
        reads this table, so bot logs don't leak into his yaps or Wrapped."""
        guild = getattr(message, "guild", None)
        channel = getattr(message, "channel", None)
        author = getattr(message, "author", None)
        if guild is None or channel is None or author is None:
            return
        if not author.bot and (message.content or "").strip():
            return                                  # a human text message already goes to the corpus
        text = to_searchable_text(message)
        if not text.strip():
            return
        with contextlib.suppress(Exception):
            if channel.id not in self.storage.tracked(guild.id):
                return
            created = getattr(message, "created_at", None)
            self.storage.add_searchable(
                guild.id, message.id, channel.id, author.id,
                getattr(author, "display_name", None) or getattr(author, "name", "") or "",
                message.content or "", text, created.timestamp() if created else None)

    def _store_blacklisted(self, message) -> None:
        """Keep a blacklisted user's guild messages for dashboard search, only on channels SYKE collects, so the
        owner can still find them. These go to a separate table SYKE never reads for yaps, Wrapped or profiles."""
        guild = getattr(message, "guild", None)
        channel = getattr(message, "channel", None)
        author = getattr(message, "author", None)
        if guild is None or channel is None or author is None or not (message.content or "").strip():
            return
        with contextlib.suppress(Exception):
            if channel.id not in self.storage.tracked(guild.id):
                return
            created = getattr(message, "created_at", None)
            self.storage.add_blacklisted_message(
                guild.id, message.id, channel.id, author.id,
                getattr(author, "display_name", None) or getattr(author, "name", "") or "",
                message.content, created.timestamp() if created else None)

    async def on_message(self, message: discord.Message) -> None:
        if message.guild is None:
            self.note_dm(message)
        # A prefix bug must not swallow every command. Slash commands don't come through here.
        if message.content is not None:
            try:
                await self.process_commands(message)
            except Exception:
                log.exception("Failed to handle a message as a command")
        self._store_searchable(message)
        if message.author.bot:
            return
        with contextlib.suppress(Exception):
            self.note_age(message)
        if not message.content:
            # A picture with no words still gets an answer when it's a DM or a reply to SYKE's yap.
            if getattr(message, "attachments", None) or getattr(message, "stickers", None):
                if message.guild is None:
                    await self.dm_chat(message)
                else:
                    said = await self.replied_yap(message)
                    if said is not None:
                        await self.answer_yap_reply(message, said)
            return
        persona = self.get_cog("Persona")
        if persona is not None and message.guild is not None and self.feature_on(message.guild.id, "persona"):
            try:
                await persona.observe(message)   # feelings, mood and promises, before SYKE replies
            except Exception:
                log.exception("persona observe failed")
        if message.guild is None:
            await self.dm_chat(message)   # DMs: SYKE talks like he does in the server, never as Q&A
            return
        if not self.feature_on(message.guild.id, "chat"):
            if message.channel.id in self.storage.tracked(message.guild.id) \
                    and message.author.id not in self.storage.optouts(message.guild.id) \
                    and not self.is_command_text(message.guild.id, message.content):
                self.storage.add_corpus(message.guild.id, [corpus_row(message)])
            await self.maybe_yap(message)
            return
        if await self.maybe_answer(message):
            return
        prompt = self.mention_yap_prompt(message)
        if prompt is None and self.is_command_text(message.guild.id, message.content):
            return
        if prompt is None and message.channel.id in self.storage.tracked(message.guild.id) \
                and message.author.id not in self.storage.optouts(message.guild.id):
            self.storage.add_corpus(message.guild.id, [corpus_row(message)])
        if prompt is not None:
            await self.answer_mention_yap(message, prompt)
            return
        said = await self.replied_yap(message)
        if said is not None:
            await self.answer_yap_reply(message, said)
        else:
            await self.maybe_yap(message)

    # DMs: SYKE talks to you like he does in your server, with the same bond, memory and mood

    def home_guild(self, user):
        """The server a person's DMs belong to: where SYKE's bond with them is freshest, else where they talk
        most, else a server SYKE can see them in, else SYKE's main server (so DMs always sound like him).
        SYKE's own records count even when the person isn't in his member cache."""
        hit = self._homes.get(user.id)
        if hit and time.monotonic() - hit[0] < 600:
            guild = self.get_guild(hit[1]) if hit[1] else None
            if guild is not None:
                return guild
        guild = next((g for g in map(self.get_guild, self.storage.home_guilds(user.id)) if g is not None), None)
        if guild is None:
            guild = next((g for g in self.guilds if g.get_member(user.id) is not None), None)
        if guild is None:
            guild = self.main_guild()
        self._homes[user.id] = (time.monotonic(), guild.id if guild else None)
        return guild

    async def is_dm_command(self, message) -> bool:
        """A DM that starts with one of SYKE's prefixes followed by a real command name."""
        text = (message.content or "").strip()
        try:
            prefixes = await self.get_prefix(message)
        except Exception:
            prefixes = [self.settings.default_prefix]
        for prefix in [prefixes] if isinstance(prefixes, str) else prefixes:
            if prefix and text.startswith(prefix):
                rest = text[len(prefix):].split()
                if rest and self.get_command(rest[0].lower()) is not None:
                    return True
        return False

    def main_guild(self):
        """The server SYKE knows best (most stored messages): his voice for DMs from strangers."""
        ranked = sorted(self.guilds, key=lambda g: -self.storage.corpus_count(g.id)) if self.guilds else []
        return ranked[0] if ranked else None

    async def dm_chat(self, message: discord.Message) -> bool:
        """Chat in a DM as SYKE, carrying the bond from the person's home server. False: not handled here."""
        has_picture = bool(getattr(message, "attachments", None) or getattr(message, "stickers", None))
        if self.user is None or message.author.bot or not (message.content or has_picture):
            return False
        if await self.is_dm_command(message):
            return False                                        # a command
        home = self.home_guild(message.author)
        if home is None:
            return False
        now = time.monotonic()
        if now - self._last_dm.get(message.author.id, -1e9) < DM_COOLDOWN:
            return True
        self._last_dm[message.author.id] = now
        chat = await self.recent_chat(message, YAP_CONTEXT, home.id)
        persona = self.get_cog("Persona")
        if persona is not None:
            context = [f"{t.author}: {t.text}" for t in chat[-8:]]
            try:
                await persona.observe_dm(message, home, context)
            except Exception:
                log.exception("persona DM observe failed")
        async with message.channel.typing():
            turn = await self.dm_turn(message, home, chat)
            if not turn:   # still SYKE, never a Q&A card: a real line from his server
                line = self.pick_yap(home.id, exclude={message.content},
                                     answering=self.speaker_name(message.author))
                turn = {"reply": line} if line else None
        if not turn:
            return True
        await self.deliver_turn(message, turn, home)
        self.remember_turn(home.id, message.author, message.content, turn)
        await self.run_action(message, turn.get("action"), message.content or "")
        return True

    async def pictures_for(self, message) -> list:
        """What SYKE looks at when answering `message` (needs an AI that can see)."""
        if self.settings.ai_provider == "none":
            return []
        try:
            found = await vision.gather(self, message)
        except Exception:
            log.exception("couldn't collect pictures")
            return []
        if found:
            log.info("Looking at %d picture(s) for %s", len(found), message.id)
        return found

    async def dm_turn(self, message: discord.Message, home, chat: list[Turn]) -> dict | None:
        text = message.content
        tone = detect_tone(text, chat)
        weights = query_weights(text, None, chat)
        used = {text} | {t.text for t in chat} | set(self.recent_yaps(message.channel.id))
        ranked, remixed = await self.rank_yap(home.id, weights, tone, text, used)
        log.info("DM from %s (home %s): tone %s, %d candidates", message.author.id, home.id, tone, len(ranked))
        upset = " ".join([text] + [t.text for t in chat[-4:] if t.author_id == message.author.id])
        turn = await compose_reply(self.settings, ranked, Turn(self.speaker_name(message.author), self.turn_text(message),
                                                               "", message.author.id),
                                   chat, None, tone, remixed, avoid=list(used),
                                   voice=await self.server_voice(home.id), weights=weights,
                                   state=self.persona_state(home, message.author, chat),
                                   lore=self.lore_notes(home.id),
                                   edge=self.reply_rules(home.id, upset, None, message.author.id),
                                   memory=self.memory_text(home.id, message.author, chat), full=True, dm=True,
                                   pictures=await self.pictures_for(message), names=self.member_words(home.id),
                                   slang=await self.new_slang(home.id),
                                   roles=await self.roles_text(home, message.author, chat),
                                   now=self.awareness_text(home))
        return {"reply": turn} if isinstance(turn, str) else turn

    async def replied_yap(self, message: discord.Message) -> str | None:
        """The text of SYKE's yap that `message` replies to, if it is one.

        Yaps are the only plain-text messages SYKE sends (everything else is an embed), so this
        also recognises yaps sent before a restart.
        """
        if message.channel.id not in self.storage.yap_channels(message.guild.id):
            return None
        target = await self.replied_to_me(message)
        if target is None or target.embeds or not target.content:
            return None
        return target.content

    async def replied_to_me(self, message: discord.Message) -> discord.Message | None:
        """The SYKE message that `message` replies to, if any."""
        ref = message.reference
        if ref is None or ref.message_id is None or self.user is None:
            return None
        target = ref.resolved if isinstance(ref.resolved, discord.Message) else ref.cached_message
        if target is None:
            try:
                target = await message.channel.fetch_message(ref.message_id)
            except discord.HTTPException:
                return None
        return target if target.author.id == self.user.id else None

    # Ask

    def mentioned_me(self, message: discord.Message) -> bool:
        if self.user is None:
            return False
        if any(getattr(user, "id", None) == self.user.id for user in getattr(message, "mentions", ())):
            return True
        text = message.content or ""
        return f"<@{self.user.id}>" in text or f"<@!{self.user.id}>" in text

    def strip_my_mention(self, text: str) -> str:
        if self.user is None:
            return text
        for form in (f"<@{self.user.id}>", f"<@!{self.user.id}>"):
            text = text.replace(form, " ")
        return " ".join(text.split())

    def mention_yap_prompt(self, message: discord.Message) -> str | None:
        """What to yap at when someone pings SYKE without running a command. None otherwise."""
        if self.user is None or message.guild is None or not self.mentioned_me(message):
            return None
        text = message.content.strip()
        for form in (f"<@{self.user.id}>", f"<@!{self.user.id}>"):
            if text.startswith(form):
                rest = text[len(form):].strip()
                if not rest or self.get_command(rest.split()[0]):
                    return None
                return rest
        if self.is_command_text(message.guild.id, message.content):
            return None
        return self.strip_my_mention(text) or text

    def mention_question(self, message: discord.Message) -> str | None:
        """The question in a non-command DM. Guild mentions yap instead of asking."""
        if self.user is None or message.guild is not None:
            return None
        text = message.content.strip()
        if text.startswith(self.settings.default_prefix):
            return None
        return text

    async def ask_thread(self, message: discord.Message) -> list[dict] | None:
        """The conversation so far, if `message` replies to one of SYKE's answers."""
        target = await self.replied_to_me(message)
        if target is None or not target.embeds:
            return None
        embed = target.embeds[0]
        if not (embed.footer and embed.footer.text and embed.footer.text.endswith(ASK_TAG)):
            return None
        if target.id in self._asks:
            return list(self._asks[target.id])
        question = (embed.author.name or "").removeprefix("❓ ").strip() if embed.author else ""
        history = [{"role": "user", "content": question}] if question else []
        return history + [{"role": "assistant", "content": embed.description or ""}] if history else []

    def remember_ask(self, message_id: int, history: list[dict]) -> None:
        self._asks[message_id] = history
        while len(self._asks) > ASK_MEMORY:
            self._asks.pop(next(iter(self._asks)))

    async def maybe_answer(self, message: discord.Message) -> bool:
        """Answer DMs and replies to SYKE's AI answers. Guild mentions yap instead. True if it was one."""
        question = self.mention_question(message)
        history: list[dict] = []
        if question is None:
            thread = await self.ask_thread(message)
            if thread is None:
                return False
            history, question = thread, message.content
        now = time.monotonic()
        if now - self._last_ask.get(message.author.id, -1e9) < ASK_COOLDOWN:
            return True
        self._last_ask[message.author.id] = now

        async def send(embed: discord.Embed) -> discord.Message | None:
            with contextlib.suppress(discord.HTTPException):
                return await message.reply(embed=embed, mention_author=False)
            return None

        async with message.channel.typing():
            await self.answer_question(send, message.author, readable(message, question), history, where(message.channel))
        return True

    def member_name(self, guild, user_id: int, fallback: str = "someone") -> str:
        """A person's name even when they aren't in SYKE's member cache: the server's member list, then
        Discord's user cache, then the name on their latest stored message."""
        member = guild.get_member(user_id) if guild is not None else None
        if member is not None:
            return member.display_name
        user = self.get_user(user_id)
        if user is not None:
            return getattr(user, "global_name", None) or user.name
        if guild is not None:
            stored = self.storage.latest_name(guild.id, user_id)
            if stored:
                return stored
        return fallback

    def speaker_name(self, user) -> str:
        """How SYKE names someone to the AI: his creator is always Echo (SYKE_FATHER_NAME)."""
        if getattr(user, "id", None) in self.settings.owner_ids:
            from .persona import FATHER_NAME
            return FATHER_NAME
        return author_name(user)

    def persona_state(self, guild, user, chat=()) -> str:
        """SYKE's mood and feelings about `user`, for the AI. Empty if the persona isn't loaded."""
        persona = self.get_cog("Persona")
        if persona is None:
            return ""
        try:
            return persona.prompt_state(guild, user, {t.author for t in chat})
        except Exception:
            log.exception("persona state failed")
            return ""

    async def answer_question(self, send, author, question: str, history: list[dict], place: str) -> None:
        question = question.strip()
        try:
            answer = await ask(self.settings, question, history, self.speaker_name(author), place,
                               state=self.persona_state(getattr(author, "guild", None), author))
        except AskUnavailable:
            await send(notice("No brain installed 🧠", "SYKE's AI isn't set up: the bot owner needs to add "
                              "`OPENAI_API_KEY` or `ANTHROPIC_API_KEY`."))
            return
        except Exception:
            log.exception("ask failed")
            await send(notice("Brain lag 🧠", "Couldn't reach the AI just now. Try again in a moment."))
            return
        sent = await send(answer_embed(question, answer, author))
        if sent is not None:
            self.remember_ask(sent.id, [*history, {"role": "user", "content": question},
                                        {"role": "assistant", "content": answer}])

    def yap_pool(self, guild_id: int, weights: dict[str, float], tone: str,
                 exclude: set[str]) -> tuple[list[str], list[str]]:
        """Stored messages that might fit: keyword matches, ones the AI tagged with the tone, random ones.

        Returns (candidates, the tone-tagged subset).
        """
        labelled = self.storage.labelled_messages(guild_id, tone, YAP_TONED)
        custom = list(self.yap_custom(guild_id).get("lines") or [])
        pool = (self.storage.search_messages(guild_id, search_terms(weights), YAP_SEARCH)
                + labelled + random.sample(custom, min(len(custom), 12))
                + self.storage.random_messages(guild_id, YAP_RANDOM))
        return self.usable_lines(guild_id, pool, exclude), labelled

    def usable_lines(self, guild_id: int, lines: list[str], exclude: set[str]) -> list[str]:
        """Stored or remixed lines SYKE may build a text reply from: links stripped (a GIF link would turn
        the reply into a GIF), commands and one-word lines dropped."""
        seen = {folded(e) for e in exclude}
        out = []
        for raw in lines:
            if self.is_command_text(guild_id, raw):
                continue
            text = strip_links(raw)
            key = folded(text)
            if key in seen or len(text.split()) < 2 or self.is_command_text(guild_id, text):
                continue
            seen.add(key)
            out.append(text)
        return out

    def remember_yap(self, channel_id: int, text: str) -> None:
        """Keep the last few lines SYKE said in this channel so the next one can be different."""
        if not text or not text.strip():
            return
        recent = self._recent_yaps.setdefault(channel_id, [])
        key = folded(text)
        recent[:] = [t for t in recent if folded(t) != key]
        recent.append(text)
        del recent[:-YAP_RECENT]

    def recent_yaps(self, channel_id: int) -> list[str]:
        return list(self._recent_yaps.get(channel_id, ()))

    async def server_voice(self, guild_id: int) -> Voice:
        """How the whole server talks (Markov chain, vocabulary, typing style), rebuilt every few minutes."""
        cached = self._voices.get(guild_id)
        if cached and time.monotonic() - cached[0] < YAP_CHAIN_TTL:
            return cached[1]
        texts = [t for t in self.storage.corpus_contents(guild_id, YAP_CHAIN_SIZE)
                 if not self.is_command_text(guild_id, t)]
        voice = await asyncio.to_thread(build_voice, texts) if texts else Voice(None)
        self._voices[guild_id] = (time.monotonic(), voice)
        return voice

    async def build_yap(self, message: discord.Message, said: str | None = None,
                        target: str | None = None) -> str | None:
        """A line in the server's own words that fits the chat's topic and tone (toxic, funny or freaky)."""
        text = message.content if target is None else target
        guild_id = message.guild.id
        chat = await self.recent_chat(message, YAP_CONTEXT if said else YAP_CONTEXT // 2)
        tone = detect_tone(text, chat)
        weights = query_weights(text, said, chat)
        hard = {text, message.content} | ({said} if said else set())
        used = hard | {t.text for t in chat} | set(self.recent_yaps(message.channel.id))
        ranked, remixed = await self.rank_yap(guild_id, weights, tone, text, used)
        if not ranked:
            ranked, remixed = await self.rank_yap(guild_id, weights, tone, text, hard)
        if not ranked:
            return None
        log.info("Yap in %s: tone %s, %d candidates (%d remixes)", guild_id, tone, len(ranked), len(remixed))
        target_turn = Turn(self.speaker_name(message.author), self.turn_text(message) if target is None else text,
                           "" if said else self.replied_to(message))
        upset = " ".join([text] + [t.text for t in chat[-4:] if t.author_id == message.author.id])
        return await compose_reply(self.settings, ranked, target_turn,
                                   chat, said, tone, remixed, avoid=list(used),
                                   voice=await self.server_voice(guild_id), weights=weights,
                                   state=self.persona_state(message.guild, message.author, chat),
                                   lore=self.lore_notes(guild_id),
                                   edge=self.reply_rules(guild_id, upset, message.channel, message.author.id),
                                   memory=self.memory_text(guild_id, message.author, chat), full=True,
                                   pictures=await self.pictures_for(message), names=self.member_words(guild_id),
                                   slang=await self.new_slang(guild_id),
                                   roles=await self.roles_text(message.guild, message.author, chat),
                                   now=self.awareness_text(message.guild, message.channel))

    # Feature switches (the dashboard's Features page, or !feature)

    def feature_on(self, guild_id: int | None, key: str) -> bool:
        return features.enabled(self.storage, guild_id, key)

    def command_feature(self, name: str) -> features.Feature | None:
        if self._feature_commands is None:
            self._feature_commands = features.command_map(
                {c.key: list(c.commands) for c in help_menu.CATALOG})
        key = self._feature_commands.get(name)
        return features.BY_KEY.get(key) if key else None

    async def feature_gate(self, ctx: commands.Context) -> bool:
        """Commands of a switched-off feature don't run in that server."""
        if ctx.guild is None or ctx.command is None:
            return True
        root = ctx.command.root_parent or ctx.command
        feature = self.command_feature(root.name)
        if feature is not None and not self.feature_on(ctx.guild.id, feature.key):
            raise features.FeatureOff(feature)
        return True

    async def slash_feature_gate(self, interaction: discord.Interaction) -> bool:
        """The same for slash-only commands (hybrid ones go through feature_gate)."""
        command = getattr(interaction, "command", None)
        if interaction.guild is None or command is None or isinstance(command, commands.hybrid.HybridAppCommand):
            return True
        root = getattr(command, "root_parent", None) or command
        feature = self.command_feature(getattr(root, "name", ""))
        if feature is None or self.feature_on(interaction.guild.id, feature.key):
            return True
        with contextlib.suppress(discord.HTTPException):
            await interaction.response.send_message(embed=feature_off_card(self, interaction.guild.id, feature),
                                                    ephemeral=True)
        return False

    def talk_level_of(self, guild_id: int) -> int | None:
        """The server's talkativeness level, or None when it's never been set (the Railway defaults apply)."""
        level = self.storage.get_config(guild_id, TALK_KEY).get("level")
        return level if isinstance(level, int) and level in TALK_LEVELS else None

    # Per-channel yap levels, habits and the server's own lines (the dashboard's Yap page)

    def yap_room(self, guild_id: int, channel_id: int | None) -> dict:
        """A channel's own talk / freaky / edge levels, if an admin set any."""
        if not channel_id:
            return {}
        return (self.storage.get_config(guild_id, YAP_ROOMS_KEY).get(str(channel_id)) or {})

    def habit(self, guild_id: int | None, name: str) -> bool:
        """One of SYKE's habits (gifs, stickers, emojis, typos, reactions, starters, mistakes); all on by default."""
        if not guild_id:
            return True
        value = self.storage.get_config(guild_id, YAP_HABITS_KEY).get(name)
        return True if value is None else bool(value)

    def yap_custom(self, guild_id: int) -> dict:
        return self.storage.get_config(guild_id, YAP_CUSTOM_KEY)

    def yap_pace(self, guild_id: int, channel_id: int | None = None) -> tuple[float, float, int]:
        """(chance per message, seconds between yaps, conversation starters a day) for this server (or channel)."""
        room = self.yap_room(guild_id, channel_id).get("talk")
        if isinstance(room, int) and room in TALK_LEVELS:
            _, chance, cooldown, openers = TALK_LEVELS[room]
            return chance, cooldown, openers
        level = self.talk_level_of(guild_id)
        if level is None:
            return self.settings.yap_chance, self.settings.yap_cooldown, TALK_LEVELS[4][3]
        _, chance, cooldown, openers = TALK_LEVELS[level]
        return chance, cooldown, openers

    # How dark SYKE is here, and what he remembers about people

    def edge_level(self, guild_id: int, channel_id: int | None = None) -> int:
        room = self.yap_room(guild_id, channel_id).get("edge")
        if isinstance(room, int):
            return edge_clamp(room)
        return edge_clamp(self.storage.get_config(guild_id, EDGE_KEY).get("level", 0))

    def edge_text(self, guild_id: int, upset_text: str = "", channel_id: int | None = None) -> str:
        return edge_rules(self.edge_level(guild_id, channel_id), upset_text)

    def freaky_level(self, guild_id: int, channel_id: int | None = None) -> int:
        room = self.yap_room(guild_id, channel_id).get("freaky")
        if isinstance(room, int):
            return freaky_clamp(room)
        return freaky_clamp(self.storage.get_config(guild_id, FREAKY_KEY).get("level", 0))

    def freaky_text(self, guild_id: int, channel, user_id: int) -> str:
        """The freaky rules for this server, this channel (18+ or not) and this person (minor or not).
        `channel` None means a DM: never freaky there."""
        adult = bool(getattr(channel, "is_nsfw", lambda: False)()) if channel is not None else False
        level = self.freaky_level(guild_id, getattr(channel, "id", None))
        return freaky_rules(level, adult, self.storage.is_minor(user_id), dm=channel is None)

    def reply_rules(self, guild_id: int, upset_text: str, channel, user_id: int) -> str:
        return "\n\n".join(r for r in (self.edge_text(guild_id, upset_text, getattr(channel, "id", None)),
                                        self.freaky_text(guild_id, channel, user_id)) if r)

    def note_age(self, message) -> None:
        """Someone saying they're under 18 is remembered everywhere: nothing freaky with them, ever."""
        text = message.content or ""
        if text and says_under_18(text) and not self.storage.is_minor(message.author.id):
            self.storage.mark_minor(message.author.id, text[:200])
            log.info("Marked %s as under 18", message.author.id)

    def memory_text(self, guild_id: int, author, chat: list[Turn] = ()) -> str:
        """What SYKE knows about the person he's answering and the others in the chat, for the prompt."""
        now = time.time()
        optouts = self.storage.optouts(guild_id)
        people = [(getattr(author, "id", 0), self.speaker_name(author))]
        for t in reversed(list(chat)):
            if t.author_id and t.author_id not in {p for p, _ in people} and t.author != "SYKE":
                people.append((t.author_id, t.author))
        lines = []
        for i, (uid, name) in enumerate(people[:4]):
            if not uid or uid in optouts:
                continue
            main = i == 0
            facts = self.storage.memories(guild_id, uid, "fact", 6 if main else 3)
            bits = self.storage.memories(guild_id, uid, "bit", 4 if main else 2)
            nick = self.storage.memories(guild_id, uid, "nick", 1)
            if nick:
                lines.append(f"Your nickname for {name}: {nick[0][0]} (use it now and then instead of their name)")
            if facts:
                lines.append(f"About {name}: " + "; ".join(f"{t} ({ago(now - c)})" for t, c in facts))
            if bits:
                lines.append(f"Running bits with {name}: " + "; ".join(t for t, _ in bits))
            if main:
                talks = [(t, c) for t, c in self.storage.memories(guild_id, uid, "talk", 8) if now - c > 1800][:4]
                if talks:
                    lines.append(f"Your earlier talks with {name}: " +
                                 " | ".join(f"({ago(now - c)}) {t}" for t, c in reversed(talks)))
            else:
                talks = [(t, c) for t, c in self.storage.memories(guild_id, uid, "talk", 3) if now - c > 1800][:1]
                if talks:
                    lines.append(f"Last time you talked with {name} ({ago(now - talks[0][1])}): {talks[0][0]}")
            habit = awareness.habits(self, guild_id, uid, now) if i < 2 else ""
            if habit:
                lines.append(f"{name}'s habits: {habit}")
        return "\n".join(lines)

    @staticmethod
    def role_names(member, limit: int = 10) -> list[str]:
        """The roles that say something about a person: highest first, no @everyone, bot roles, SYKE's own
        roles or divider roles like '──── Games ────'."""
        names = []
        for role in sorted(getattr(member, "roles", None) or [], key=lambda r: -getattr(r, "position", 0)):
            if role.is_default() or (getattr(role, "managed", False) and not role.is_premium_subscriber()):
                continue
            name = " ".join(role.name.split())
            if not any(ch.isalnum() for ch in name) or "syke" in name.casefold() or DIVIDER_ROLE.search(name):
                continue
            names.append(name[:40])
        return names[:limit]

    async def roles_text(self, guild, author, chat: list[Turn] = ()) -> str:
        """Roles of the person SYKE answers and up to three others in the chat, for the reply prompt.
        Never fails a reply: no roles found means no ROLES section."""
        if guild is None or not hasattr(guild, "get_member"):
            return ""
        try:
            return await self._roles_text(guild, author, chat)
        except Exception:
            log.debug("couldn't read roles", exc_info=True)
            return ""

    async def _roles_text(self, guild, author, chat) -> str:
        member = author if getattr(author, "roles", None) is not None and getattr(author, "guild", None) == guild \
            else guild.get_member(author.id)
        if member is None:   # a DM from someone missing from the member cache: ask Discord once, then cache
            member = await self.fetch_member_cached(guild, author.id)
        lines = []
        mine = self.role_names(member) if member is not None else []
        if mine:
            lines.append(f"{self.speaker_name(author)}: {', '.join(mine)}")
        seen = {getattr(author, "id", 0)}
        for t in reversed(list(chat)):
            if len(lines) >= 4 or not t.author_id or t.author_id in seen or t.author == "SYKE":
                continue
            seen.add(t.author_id)
            other = guild.get_member(t.author_id)
            theirs = self.role_names(other) if other is not None else []
            if theirs:
                lines.append(f"{t.author}: {', '.join(theirs)}")
        return "\n".join(lines)

    async def fetch_member_cached(self, guild, user_id: int):
        hit = self._fetched_members.get((guild.id, user_id))
        if hit and time.monotonic() - hit[0] < 3600:
            return hit[1]
        member = None
        with contextlib.suppress(discord.HTTPException, AttributeError):
            member = await guild.fetch_member(user_id)
        self._fetched_members[(guild.id, user_id)] = (time.monotonic(), member)
        return member

    def remember_turn(self, guild_id: int, author, their_text: str, turn: dict) -> None:
        """Keep what was said, plus any fact or running bit the AI noticed about them."""
        uid = getattr(author, "id", 0)
        if not uid or uid in self.storage.optouts(guild_id):
            return
        mine = turn.get("reply") or turn.get("react") or ""
        if turn.get("reply2"):
            mine += f" / {turn['reply2']}"
        self.storage.add_memory(guild_id, uid, "talk",
                                f"{self.speaker_name(author)}: {' '.join(their_text.split())[:140]} → you: {mine[:140]}")
        fact = turn.get("remember")
        if isinstance(fact, dict) and str(fact.get("fact") or "").strip():
            try:
                days = max(1, min(14, int(fact.get("days") or 3)))
            except (TypeError, ValueError):
                days = 3
            follow = str(fact.get("followup") or "").strip()
            self.storage.add_memory(guild_id, uid, "fact", str(fact["fact"]), follow,
                                    time.time() + days * 86400 if follow else 0)
        if str(turn.get("bit") or "").strip():
            self.storage.add_memory(guild_id, uid, "bit", str(turn["bit"]))
        nickname = " ".join(str(turn.get("nickname") or "").split())[:40]
        if nickname and not self.storage.memories(guild_id, uid, "nick", 1):   # a nickname sticks once given
            self.storage.add_memory(guild_id, uid, "nick", nickname)

    def lore_notes(self, guild_id: int) -> list[str]:
        """The server's in-jokes SYKE already worked out (from `lore`), so replies can get the references."""
        cog = self.get_cog("Lore")
        hit = getattr(cog, "_cache", {}).get(guild_id) if cog else None
        stories = hit[3] if hit and len(hit) > 3 else {}
        return [f'"{phrase}": {str(item.get("story", ""))[:200]}' for phrase, item in list(stories.items())[:8]
                if item.get("story")]

    async def rank_yap(self, guild_id: int, weights: dict[str, float], tone: str, target: str,
                       exclude: set[str]) -> tuple[list[tuple[float, str]], list[str]]:
        pool, labelled = self.yap_pool(guild_id, weights, tone, exclude)
        voice = await self.server_voice(guild_id)
        remixed = self.usable_lines(guild_id, remixes(voice.chain, weights, tone),
                                    exclude | set(pool))
        ranked = rank(pool + remixed, weights, target, tone=tone,
                      labelled=set(labelled), remixed=set(remixed))
        return ranked, remixed

    async def recent_chat(self, message: discord.Message, limit: int = YAP_CONTEXT,
                          guild_id: int | None = None) -> list[Turn]:
        """The last few messages before `message`, oldest first, for context (`guild_id` for DMs)."""
        guild_id = guild_id or message.guild.id
        history = getattr(message.channel, "history", None)
        if history is None:
            return []
        turns: list[Turn] = []
        stamps: list[float] = []
        try:
            async for m in history(limit=limit, before=message):
                created = getattr(m, "created_at", None)
                if created is not None:
                    stamps.append(created.timestamp())
                text = self.turn_text(m)
                if not text or (m.content and self.is_command_text(guild_id, m.content)):
                    continue
                turns.append(Turn(self.turn_name(m.author), text, self.replied_to(m),
                                  getattr(m.author, "id", 0) or 0))
        except discord.HTTPException:
            return []
        now = getattr(message, "created_at", None)
        self._chat_times[message.channel.id] = sorted(stamps) + ([now.timestamp()] if now is not None else [])
        return turns[::-1]

    def awareness_text(self, guild, channel=None) -> str:
        """RIGHT NOW for the prompt: time, voice, music, what just happened, yesterday's diary."""
        times = self._chat_times.get(getattr(channel, "id", 0), []) if channel is not None else []
        return awareness.right_now(self, guild, channel, times)

    def turn_name(self, author) -> str:
        return "SYKE" if self.user and getattr(author, "id", None) == self.user.id else self.speaker_name(author)

    @staticmethod
    def turn_text(m) -> str:
        """What a message says, with what it carries ([image], [gif], [sticker: wave]) so the AI can follow."""
        if blacklist.is_blocked(getattr(m, "author", None)):
            return ""                          # blacklisted: left out of every chat SYKE reads
        parts = [m.content or ""]
        for a in getattr(m, "attachments", None) or []:
            kind = (getattr(a, "content_type", "") or "").split("/")[0]
            parts.append("[video]" if kind == "video" else "[voice message]" if kind == "audio" else "[image]")
        for st in getattr(m, "stickers", None) or []:
            parts.append(f"[sticker: {getattr(st, 'name', '')}]")
        if m.content and URL_GIF.search(m.content):
            name = next((gif_name(u) for u in re.findall(r"https?://\S+", m.content) if URL_GIF.search(u)), "")
            parts.append(f"[gif: {name}]" if name else "[gif]")
        return " ".join(p for p in parts if p).strip()

    def replied_to(self, m) -> str:
        """'Name: text' of the message `m` answers, if Discord already resolved it."""
        ref = getattr(m, "reference", None)
        target = getattr(ref, "resolved", None) if ref else None
        if target is None or not hasattr(target, "author"):
            return ""
        return f"{self.turn_name(target.author)}: {' '.join((self.turn_text(target) or '').split())[:120]}"

    async def answer_yap_reply(self, message: discord.Message, said: str) -> None:
        """Someone answered a yap: reply in the server's voice, written from stored messages."""
        await self.send_yap(message, said=said)

    async def answer_mention_yap(self, message: discord.Message, prompt: str) -> None:
        """Someone pinged SYKE: yap back in the server's voice, even if yap isn't on here."""
        await self.send_yap(message, target=prompt)

    async def send_yap(self, message: discord.Message, said: str | None = None,
                       target: str | None = None) -> None:
        key = (message.channel.id, message.author.id)
        now = time.monotonic()
        if now - self._last_comeback.get(key, -1e9) < YAP_REPLY_COOLDOWN:
            return
        self._last_comeback[key] = now
        self._last_yap[message.channel.id] = now
        prompt = target if target is not None else message.content
        async with message.channel.typing():
            used = set(self.recent_yaps(message.channel.id)) | {prompt, message.content}
            turn = await self.build_yap(message, said, target)
            if isinstance(turn, str):
                turn = {"reply": turn}
            if not turn:
                fallback = self.pick_yap(message.guild.id, exclude_id=message.id, exclude=used,
                                         answering=self.speaker_name(message.author))
                turn = {"reply": fallback} if fallback else None
        if turn:
            await self.deliver_turn(message, turn)
            self.remember_turn(message.guild.id, message.author, prompt, turn)
            await self.run_action(message, turn.get("action"), prompt)

    async def deliver_turn(self, message: discord.Message, turn: dict, guild=None) -> None:
        """Answer like a person texting: maybe a reaction, the reply (now and then with a typo and a *fix),
        maybe a second quick message; very rarely an edit or a 'nvm'. `guild`: a DM's home server."""
        guild = guild or message.guild
        react = self.usable_reaction(guild, turn.get("react"))
        reply, second = (turn.get("reply") or "").strip(), (turn.get("reply2") or "").strip()
        if react and (not reply or random.random() < REACT_WITH_REPLY):
            with contextlib.suppress(discord.HTTPException):
                await message.add_reaction(react)
        if not reply:
            return
        voice = await self.server_voice(guild.id)
        text = self._text_with_emoji(guild, voice, reply)
        gid = getattr(guild, "id", None)
        typo = make_typo(text) if self.habit(gid, "typos") and random.random() < TYPO_CHANCE else None
        am = discord.AllowedMentions.none()
        wrong = await self.wrong_message(message) if (message.guild is not None and not typo
                                                      and self.habit(gid, "mistakes")
                                                      and random.random() < WRONG_REPLY) else None
        try:
            sent = await (wrong or message).reply(typo[0] if typo else text, mention_author=False, allowed_mentions=am)
        except discord.HTTPException:
            return
        self.remember_yap(message.channel.id, reply)
        send = getattr(message.channel, "send", None)
        if wrong is not None:   # replied to the wrong message: own it
            await self.pause(1.5, 3.5)
            with contextlib.suppress(discord.HTTPException):
                await message.reply(random.choice(("mb wrong reply ⬆️", "wrong reply mb", "^ that was for you mb")),
                                    mention_author=False, allowed_mentions=am)
        regular = self.get_cog("Regular")
        if regular is not None:
            regular.asked(message.channel, message.author, second or reply)
        if typo and send is not None:
            await self.pause(1.0, 2.5)
            with contextlib.suppress(discord.HTTPException):
                await send(f"*{typo[1]}", allowed_mentions=am)
        if second and send is not None:
            await self.pause(1.5, 4.0, message.channel)
            with contextlib.suppress(discord.HTTPException):
                if random.random() < EDIT_INSTEAD and not typo:
                    await sent.edit(content=f"{text}\n{second}", allowed_mentions=am)   # "(edited)": added a thought
                else:
                    await send(second, allowed_mentions=am)
                self.remember_yap(message.channel.id, second)
        elif not typo and send is not None and random.random() < NVM_CHANCE:
            await self.pause(4.0, 9.0)
            with contextlib.suppress(discord.HTTPException):
                await sent.delete()
                await send("nvm", allowed_mentions=am)

    # Doing things people ask for in conversation ("hop in vc", "play some drake", "dm me that")

    async def run_action(self, message, action, said: str) -> str | None:
        """Carry out what the person talking to SYKE asked for. Returns what was done (or None).

        Two guards keep the AI from doing things nobody asked for: the action must match words in what they
        actually said, and it only ever acts for the person who asked — a DM goes to them and nobody else."""
        if not isinstance(action, dict):
            return None
        do = str(action.get("do") or "").strip().lower()
        what = " ".join(str(action.get("what") or "").split())[:300]
        hint = ACTION_HINTS.get(do)
        if hint is None or not hint.search(said or ""):
            if do:
                log.info("Ignored action %r: %r doesn't ask for it", do, (said or "")[:80])
            return None
        if do == "dm":
            return await self.dm_on_request(message, what)
        if message.guild is None:
            return None   # voice needs a server
        try:
            ctx = await self.get_context(message)
        except Exception:
            log.exception("couldn't build a context for an action")
            return None
        music, stories = self.get_cog("Music"), self.get_cog("Stories")
        try:
            if do == "story" and stories is not None:
                await stories.play_story(ctx, what or None)
            elif music is None:
                return None
            elif do == "join":
                await music.do_join(ctx)
            elif do == "leave":
                await music.do_leave(ctx)
            elif do == "play" and what:
                await music.play_query(ctx, what)
            elif do == "radio":
                await music.do_radio(ctx, what or None)
            elif do in ("skip", "pause", "resume", "stop"):
                await getattr(music, f"do_{do}")(ctx)
            else:
                return None
        except Exception:
            log.exception("action %s failed", do)
            return None
        log.info("Did %s%s for %s in %s", do, f" ({what[:60]})" if what else "", message.author.id,
                 getattr(message.guild, "id", "DM"))
        return do

    async def dm_on_request(self, message, text: str) -> str | None:
        """DM the person who asked for it (only them), at most once every few minutes."""
        if not text:
            return None
        now = time.monotonic()
        if now - self._dm_requests.get(message.author.id, -1e9) < DM_REQUEST_GAP:
            return None
        self._dm_requests[message.author.id] = now
        try:
            await message.author.send(text[:1900], allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            if message.guild is not None:
                with contextlib.suppress(discord.HTTPException):
                    await message.reply("your dms are closed 💀", mention_author=False,
                                        allowed_mentions=discord.AllowedMentions.none())
            return None
        return "dm"

    async def wrong_message(self, message):
        """A recent message from someone else in the channel, to reply to by mistake."""
        with contextlib.suppress(discord.HTTPException, AttributeError, TypeError):
            async for m in message.channel.history(limit=4, before=message):
                if m.author.id not in (message.author.id, getattr(self.user, "id", None)) and not m.author.bot \
                        and not blacklist.is_blocked(m.author):
                    return m
        return None

    async def pause(self, low: float, high: float, channel=None) -> None:
        """A human-sized gap between messages, typing if `channel` is given."""
        wait = random.uniform(low, high) * self.human_pace
        if channel is not None and hasattr(channel, "typing"):
            with contextlib.suppress(discord.HTTPException):
                async with channel.typing():
                    await asyncio.sleep(wait)
                return
        await asyncio.sleep(wait)

    def usable_reaction(self, guild, value) -> str | None:
        """A reaction SYKE can actually add: one unicode emoji, or a custom emoji of this server."""
        value = str(value or "").strip()
        if not value:
            return None
        custom = re.fullmatch(r"<a?:\w+:(\d+)>", value)
        if custom:
            ids = {e.id for e in getattr(guild, "emojis", ()) or ()}
            return value if int(custom.group(1)) in ids else None
        found = emoji_lib.emoji_list(value)
        return found[0]["emoji"] if len(found) == 1 and found[0]["emoji"] == value.replace(" ", "") else None

    async def recent_stickers(self, message: discord.Message, limit: int = YAP_STICKER_SCAN) -> list:
        """Guild stickers members have posted in this channel lately (so SYKE can send them back)."""
        guild = message.guild
        blocked = self.blocked_stickers(guild.id)
        by_id = {s.id: s for s in getattr(guild, "stickers", ()) or () if s.id not in blocked}
        if not by_id:
            return []
        added = {int(x) for x in (self.yap_custom(guild.id).get("stickers") or []) if str(x).isdigit()}
        picked = [by_id[i] for i in added if i in by_id]
        history = getattr(message.channel, "history", None)
        if history is None:
            return []
        seen: dict[int, object] = {}
        try:
            async for m in history(limit=limit, before=message):
                for st in getattr(m, "stickers", ()) or ():
                    if st.id in by_id:
                        seen[st.id] = by_id[st.id]
        except discord.HTTPException:
            return picked
        return list({s.id: s for s in picked + list(seen.values())}.values())

    def blocked_gifs(self, guild_id: int) -> set[str]:
        """GIF links an admin removed from this server's memory."""
        return set(self.storage.get_config(guild_id, "yap_memory").get("gifs") or ())

    def blocked_stickers(self, guild_id: int) -> set[int]:
        """Sticker ids an admin removed from this server's memory."""
        raw = self.storage.get_config(guild_id, "yap_memory").get("stickers") or ()
        out = set()
        for s in raw:
            try:
                out.add(int(s))
            except (TypeError, ValueError):
                continue
        return out

    def remembered_gifs(self, guild_id: int, voice: Voice) -> list[str]:
        """The server's GIFs with the removed ones filtered out, plus the ones admins added."""
        blocked = self.blocked_gifs(guild_id)
        added = [g for g in (self.yap_custom(guild_id).get("gifs") or []) if g not in blocked]
        return added + [g for g in (voice.gifs or []) if g not in blocked and g not in added]

    def block_memory(self, guild_id: int, *, gif: str | None = None, sticker: int | None = None) -> None:
        """Drop a GIF or sticker from a server's yap memory for good."""
        cfg = self.storage.get_config(guild_id, "yap_memory")
        if gif is not None:
            gifs = list(cfg.get("gifs") or [])
            if gif not in gifs:
                gifs.append(gif)
            self.storage.update_config(guild_id, "yap_memory", gifs=gifs)
        if sticker is not None:
            ids = list(cfg.get("stickers") or [])
            if sticker not in ids:
                ids.append(sticker)
            self.storage.update_config(guild_id, "yap_memory", stickers=ids)

    async def yap_gif(self, message: discord.Message, text: str, voice: Voice) -> str | None:
        """A GIF the server uses that fits what SYKE would have said and what's being talked about."""
        pool = self.remembered_gifs(message.guild.id, voice)
        if not pool:
            return None
        return pick_gif(pool[:60], f"{text} {message.content or ''}", minimum=2)

    def _text_with_emoji(self, guild, voice: Voice, text: str) -> str:
        """Maybe append a server emoji members use (stays part of the text form)."""
        if not self.habit(getattr(guild, "id", None), "emojis"):
            return text
        available = {e.id for e in getattr(guild, "emojis", ()) or ()}
        pool = [e for e in (voice.emojis or []) if emoji_id(e) in available][:12]
        if pool and not CUSTOM_EMOJI_TAG.search(text) and random.random() < YAP_EMOJI_CHANCE:
            return f"{text} {random.choice(pool)}"
        return text

    async def _send_yap(self, message: discord.Message, text: str, *, reply_to: bool) -> None:
        """Send a yap as exactly ONE of: a sticker, a GIF, or text — never combined."""
        guild = message.guild
        voice = await self.server_voice(guild.id)
        sticker = gif = None
        # Someone talking to SYKE gets an answer in words. Stickers and GIFs are only for SYKE jumping into
        # the chat on his own, now and then, and a GIF only when it matches what he'd have said.
        if not reply_to:
            roll = random.random()
            if roll < YAP_STICKER_CHANCE:
                found = await self.recent_stickers(message) if self.habit(guild.id, "stickers") else []
                if found:
                    sticker = random.choice(found)
            elif roll < YAP_STICKER_CHANCE + YAP_GIF_CHANCE and self.habit(guild.id, "gifs"):
                gif = await self.yap_gif(message, text, voice)
        am = discord.AllowedMentions.none()

        async def deliver(**kwargs):
            if reply_to:
                await message.reply(mention_author=False, allowed_mentions=am, **kwargs)
            else:
                await message.channel.send(allowed_mentions=am, **kwargs)

        if not reply_to:
            insights.count(self, guild.id, "yap", "sticker" if sticker is not None else "gif" if gif else "line")
        with contextlib.suppress(discord.HTTPException):
            if sticker is not None:
                await deliver(stickers=[sticker])
            elif gif is not None:
                await deliver(content=gif)
            else:   # a repeated line goes out exactly as it was said; replies may carry a server emoji
                await deliver(content=self._text_with_emoji(guild, voice, text) if reply_to else text)
            self.remember_yap(message.channel.id, text)

    def is_command_text(self, guild_id: int, text: str) -> bool:
        if dollar_tldr(text):
            return True
        text = text.lstrip()
        folded = text.casefold()
        starts = {self.settings.default_prefix}
        if self.prefix_for(guild_id) != MENTION_ONLY:
            starts.add(self.prefix_for(guild_id))
        if any(folded.startswith(start.casefold()) for start in starts if start):
            return True
        if self.user is None:
            return False
        mentions = (f"<@{self.user.id}>", f"<@!{self.user.id}>")
        return any(text.startswith(mention) for mention in mentions)

    def member_words(self, guild_id: int) -> set[str]:
        """Every name-word of people in this server (cached for an hour), e.g. {'ren', 'ging', 'zara'}."""
        hit = self._name_words.get(guild_id)
        if hit and time.monotonic() - hit[0] < 3600:
            return hit[1]
        words: set[str] = set()
        for name in self.storage.author_names(guild_id):
            words |= name_words(name)
        guild = self.get_guild(guild_id)
        for m in getattr(guild, "members", None) or ():
            words |= name_words(getattr(m, "display_name", "")) | name_words(getattr(m, "name", ""))
        words -= COMMON_WORDS   # names that are also everyday words ("will", "may") don't count
        self._name_words[guild_id] = (time.monotonic(), words)
        return words

    async def new_slang(self, guild_id: int) -> list[str]:
        """Words the server just started using (checked every 6 hours), so SYKE picks them up."""
        hit = self._slang.get(guild_id)
        if hit and time.monotonic() - hit[0] < 6 * 3600:
            return hit[1]
        now = time.time()
        skip = COMMON_WORDS | CHAT_SLANG_WORDS | self.member_words(guild_id)
        rows = await asyncio.to_thread(self.storage.recent_texts, guild_id, now - 33 * 86400)
        words = await asyncio.to_thread(trending_words, rows, now, skip)
        self._slang[guild_id] = (time.monotonic(), words)
        if words:
            log.info("New slang in %s: %s", guild_id, ", ".join(words))
        return words

    def pick_yap(self, guild_id: int, exclude_id: int = 0, exclude: set[str] = frozenset(),
                 answering: str | None = None) -> str | None:
        """A random real line. When `answering` someone, never one that names or pings somebody else."""
        seen = {folded(e) for e in exclude}
        fallback = None
        known = self.member_words(guild_id) if answering is not None else set()
        allowed = name_words(answering or "")
        custom = list(self.yap_custom(guild_id).get("lines") or [])
        extra = random.sample(custom, min(len(custom), 4)) if custom and random.random() < 0.25 else []
        for raw in extra + self.storage.random_messages(guild_id, 40, exclude_id):
            if self.is_command_text(guild_id, raw):
                continue
            text = strip_links(raw)
            if len(text.split()) < 3:
                continue
            if answering is not None and talks_to_someone_else(text, known, allowed):
                continue
            if folded(text) in seen:
                fallback = fallback or text
                continue
            return text
        return fallback

    async def contextual_yap(self, message: discord.Message, reactions: list | None = None) -> str | None:
        """Something a member really said, word for word, picked to fit what's being talked about
        (random if nothing fits). Jumping in unprompted, SYKE only ever repeats the server."""
        guild_id = message.guild.id
        chat = await self.recent_chat(message, YAP_CONTEXT // 2)
        tone = detect_tone(message.content, chat)
        weights = query_weights(message.content, None, chat)
        used = {message.content} | {t.text for t in chat} | set(self.recent_yaps(message.channel.id))
        pool, labelled = self.yap_pool(guild_id, weights, tone, used)
        ranked = rank(pool, weights, message.content, tone=tone, labelled=set(labelled))
        lines = [text for _, text in ranked[:PICK_SHOWN]]
        choice = await pick_line(self.settings, chat + [Turn(self.turn_name(message.author),
                                                             self.turn_text(message), self.replied_to(message))],
                                 lines, tone, reactions)
        if choice == NO_PICK:
            log.info("Yap in %s: nothing fits, staying quiet", guild_id)
            return None
        if choice is not None:
            return lines[choice]
        return offline_pick(ranked) or self.pick_yap(guild_id, exclude_id=message.id, exclude=used)

    async def maybe_yap(self, message: discord.Message) -> None:
        """In yap channels, now and then answer chat with something a member said in the past."""
        if message.channel.id not in self.storage.yap_channels(message.guild.id):
            return
        if not self.feature_on(message.guild.id, "yap"):
            return
        now = time.monotonic()
        chance, cooldown, _ = self.yap_pace(message.guild.id, message.channel.id)
        if now - self._last_yap.get(message.channel.id, -1e9) < cooldown:
            return
        if random.random() >= chance:
            return
        self._last_yap[message.channel.id] = now
        reactions: list = []
        line = await self.contextual_yap(message, reactions)
        react = self.usable_reaction(message.guild, reactions[0]) if reactions else None
        if react and self.habit(message.guild.id, "reactions") and random.random() < YAP_REACT_ONLY:
            insights.count(self, message.guild.id, "yap", "reaction")
            with contextlib.suppress(discord.HTTPException):
                await message.add_reaction(react)   # sometimes a reaction says it all
            if line is None or random.random() >= YAP_REACT_LATER:
                return
            await self.pause(15.0, 45.0)            # ...and a bit later, something to say after all
        if line is None:
            return
        await self._send_yap(message, line, reply_to=False)

    def prefix_for(self, guild_id: int) -> str:
        if guild_id not in self._prefixes:
            self._prefixes[guild_id] = self.storage.prefix(guild_id) or self.settings.default_prefix
        return self._prefixes[guild_id]

    def set_prefix(self, guild_id: int, prefix: str | None) -> str:
        self.storage.set_prefix(guild_id, prefix)
        self._prefixes.pop(guild_id, None)
        return self.prefix_for(guild_id)

    def display_prefix(self, guild_id: int) -> str:
        """What users should type before a command, e.g. '!' or '@SYKE '."""
        prefix = self.prefix_for(guild_id)
        if prefix == MENTION_ONLY:
            return f"@{self.user.name if self.user else 'SYKE'} "
        return prefix

    def tz_for(self, guild_id: int) -> ZoneInfo:
        name = self.storage.timezone(guild_id) or self.settings.default_timezone
        try:
            return ZoneInfo(name)
        except ZoneInfoNotFoundError:
            return ZoneInfo("UTC")

    def _warm_analysis(self, guild_id: int) -> ServerAnalysis | None:
        """In-memory analysis from a scan that is still inside the cache window."""
        cached = self._analyses.get(guild_id)
        scanned_at = self.scanner.cached_at(guild_id)
        if cached and scanned_at and time.time() - scanned_at < self.scanner.ttl:
            return cached[1]
        return None

    async def analyze(self, guild: discord.Guild, live: bool = True) -> tuple[ServerAnalysis, list[int]] | None:
        """Score the server. `live=False` skips Discord and uses stored messages (fast path for !aura)."""
        tracked = self.storage.tracked(guild.id)
        demo = self.storage.demo_mode(guild.id)
        if not tracked and not demo:
            return None
        warm = self._warm_analysis(guild.id)
        if warm is not None and not live:
            return warm, []
        if not live:
            stored = await self._analyze_stored(guild, tracked, demo)
            if stored is not None:
                return stored, []
        messages: list[Msg] = []
        skipped: list[int] = []
        scanned_at = None
        optouts = self.storage.optouts(guild.id)
        if tracked:
            scan = await self.scanner.scan(guild, tracked)
            messages = [m for m in scan.messages if m.author_id not in optouts]
            skipped = scan.skipped_channels
            scanned_at = scan.finished_at
            if self._ingested.get(guild.id) != scanned_at:
                self._ingested[guild.id] = scanned_at
                rows = [msg_row(m) for m in messages
                        if m.message_id and not self.is_command_text(guild.id, m.content)]
                await asyncio.to_thread(self.storage.add_corpus, guild.id, rows)
        tz = self.tz_for(guild.id)
        key = (scanned_at, demo, str(tz), frozenset(optouts), self.settings.min_messages,
               self._history_version.get(guild.id, 0))
        cached = self._analyses.get(guild.id)
        if cached and cached[0] == key:
            return cached[1], skipped
        if tracked:
            messages = messages + await asyncio.to_thread(self.older_messages, guild.id, tracked, messages, optouts)
        if demo:
            messages = messages + DEMO_MESSAGES
        labels = await asyncio.to_thread(self.storage.labels, guild.id)
        server = await asyncio.to_thread(analyze_server, messages, tz, self.settings.min_messages, labels)
        self._analyses[guild.id] = (key, server)
        return server, skipped

    async def _analyze_stored(self, guild: discord.Guild, tracked: list[int], demo: bool) -> ServerAnalysis | None:
        """Score from SQLite + demo members, no Discord history read."""
        optouts = self.storage.optouts(guild.id)
        tz = self.tz_for(guild.id)
        key = ("stored", demo, str(tz), frozenset(optouts), self.settings.min_messages,
               self._history_version.get(guild.id, 0), tuple(tracked))
        cached = self._analyses.get(guild.id)
        if cached and cached[0] == key:
            return cached[1]
        messages: list[Msg] = []
        if tracked:
            messages = await asyncio.to_thread(self.older_messages, guild.id, tracked, [], optouts)
        if demo:
            messages = messages + DEMO_MESSAGES
        if not messages:
            return None
        labels = await asyncio.to_thread(self.storage.labels, guild.id)
        server = await asyncio.to_thread(analyze_server, messages, tz, self.settings.min_messages, labels)
        self._analyses[guild.id] = (key, server)
        return server

    def older_messages(self, guild_id: int, tracked: list[int], scanned: list[Msg], optouts: set[int]) -> list[Msg]:
        """Stored messages the live scan didn't reach (e.g. from `scanme` or `collect`)."""
        seen = {m.message_id for m in scanned}
        extra = []
        for mid, cid, author, name, content, created, laughs, total in self.storage.history(guild_id, tracked):
            if mid in seen or author in optouts or self.is_command_text(guild_id, content):
                continue
            extra.append(Msg(author, name, content, datetime.fromtimestamp(created, timezone.utc),
                             cid, laughs, total, mid))
        return extra

    def bump_history(self, guild_id: int) -> None:
        self._history_version[guild_id] = self._history_version.get(guild_id, 0) + 1

    async def send_report(
        self, ctx: commands.Context, profile: Profile, avatar_url: str | None, name_suffix: str = "",
        server: ServerAnalysis | None = None,
    ) -> None:
        key = (ctx.guild.id, profile.user_id)
        darker = {"edge": self.edge_text(ctx.guild.id)} if self.edge_level(ctx.guild.id) else {}
        await write_roast(profile, self.settings, server_emojis(ctx.guild), avoid=self._last_summary.get(key),
                          **darker)
        if profile.ai_used:
            self._last_summary[key] = profile.summary
        if profile.ai_labels:
            await asyncio.to_thread(self.storage.save_labels, ctx.guild.id, profile.ai_labels)
            self.bump_history(ctx.guild.id)
        if server is not None and (profile.ai_labels or profile.ai_scores):
            labels = await asyncio.to_thread(self.storage.labels, ctx.guild.id)
            refine_scores(profile, server, self.tz_for(ctx.guild.id), labels)
        profile.name += name_suffix
        pages = build_pages(profile, avatar_url, demo=self.storage.demo_mode(ctx.guild.id))
        view = ProfileView(self.load_card, timeout=MESSAGE_VIEW_TIMEOUT)
        from .money_cosmetics import add_banner
        get_member = getattr(ctx.guild, "get_member", None)
        member = get_member(profile.user_id) if get_member else None
        banner = await add_banner(self, ctx.guild, member, list(pages.values()), "Personality report")
        extra = {"file": banner} if banner is not None else {}
        message = await ctx.reply(embed=pages["overview"], view=view, **extra)
        if message is not None:
            self.storage.save_card(message.id, ctx.author.id, {k: e.to_dict() for k, e in pages.items()})

    def load_card(self, message_id: int) -> tuple[int, dict[str, discord.Embed]] | None:
        card = self.storage.card(message_id)
        if card is None:
            return None
        owner_id, pages = card
        return owner_id, {k: discord.Embed.from_dict(v) for k, v in pages.items()}

    def no_channels(self, guild_id: int) -> discord.Embed:
        p = self.display_prefix(guild_id)
        return notice(
            "No channels are being watched",
            f"An admin needs to pick which channels SYKE can read:\n`{p}track #general`",
        )

    async def channel_check(self, ctx: commands.Context) -> bool:
        if ctx.interaction is not None or ctx.guild is None:
            return True
        me = ctx.me
        if me is None:
            return True
        try:
            perms = ctx.channel.permissions_for(me)
        except (AttributeError, discord.ClientException):
            return True
        missing = [p for p in NEEDED_PERMISSIONS if not getattr(perms, p)]
        if missing:
            raise MissingChannelPermissions(missing)
        return True

    async def on_command_error(self, ctx: commands.Context, error: commands.CommandError) -> None:
        if isinstance(error, commands.CommandNotFound):
            return
        if isinstance(error, MissingChannelPermissions):
            pretty = ", ".join(p.replace("_", " ").title() for p in error.missing)
            channel = getattr(ctx.channel, "mention", "this channel")
            log.warning("Can't respond in #%s (guild %s): missing %s",
                        getattr(ctx.channel, "name", "?"), ctx.guild.id, pretty)
            with contextlib.suppress(discord.HTTPException):
                await ctx.author.send(embed=notice(
                    "I can't reply there 🙊",
                    f"You ran `{ctx.message.content[:50]}` in {channel}, but SYKE is missing **{pretty}** there. "
                    "Ask an admin to allow those for SYKE's role in that channel, or use the slash command instead.",
                ))
            return
        err: BaseException = error
        while isinstance(err, (commands.HybridCommandError, commands.CommandInvokeError,
                               app_commands.CommandInvokeError)) and getattr(err, "original", None):
            err = err.original

        p = self.display_prefix(ctx.guild.id) if ctx.guild else self.settings.default_prefix
        usage = ""
        if ctx.command:
            signature = f" {ctx.command.signature}" if ctx.command.signature else ""
            usage = f"`{p}{ctx.command.qualified_name}{signature}`"
        if isinstance(err, features.FeatureOff):
            embed = feature_off_card(self.bot, ctx.guild.id if ctx.guild else 0, err.feature)
        elif isinstance(err, (commands.CommandOnCooldown, app_commands.CommandOnCooldown)):
            embed = notice("Easy there 🧪", f"The lab is still recovering. Try again in {err.retry_after:.0f}s.")
        elif isinstance(err, (commands.MissingPermissions, app_commands.MissingPermissions)):
            needed = getattr(err, "missing_permissions", None) or ["manage_guild"]
            listed = " or ".join(f"**{pretty_permission(p)}**" for p in needed)
            embed = notice("Not so fast", f"You need {listed} to do that.")
        elif isinstance(err, (commands.NoPrivateMessage, app_commands.NoPrivateMessage)):
            embed = notice("Servers only", "SYKE judges people in servers, not in DMs.")
        elif isinstance(err, commands.MemberNotFound):
            embed = notice("Who?", f"I couldn't find a member called `{err.argument}`. Try mentioning them.")
        elif isinstance(err, commands.RoleNotFound):
            embed = notice("Which role?", f"I couldn't find a role called `{err.argument}`. Mention it, or use its "
                                          "exact name.")
        elif isinstance(err, commands.ChannelNotFound):
            embed = notice("Which channel?", f"I couldn't find `{err.argument}`. Mention it like `#general`.")
        elif isinstance(err, (commands.MissingRequiredArgument, commands.BadArgument)):
            embed = notice("Not quite", f"Usage: {usage}")
        elif isinstance(err, (commands.CheckFailure, app_commands.CheckFailure)):
            embed = notice("Not so fast", str(err) or "You can't use that here.")
        else:
            log.error("Command %s failed", ctx.command, exc_info=err)
            embed = notice("Experiment failed 💥", "Something went wrong while judging. Try again in a moment.")
        try:
            await ctx.send(embed=embed, ephemeral=True)
        except discord.HTTPException:
            log.warning("Could not report an error for %s", ctx.command, exc_info=True)


class SykeCommands(commands.Cog, name="SYKE"):
    def __init__(self, bot: Syke) -> None:
        self.bot = bot
        self.steal_menu = app_commands.ContextMenu(name="Steal emoji/sticker", callback=self.steal_from_message)
        self.steal_menu.guild_only = True

    async def cog_load(self) -> None:
        self.bot.tree.add_command(self.steal_menu)

    async def cog_unload(self) -> None:
        self.bot.tree.remove_command(self.steal_menu.name, type=self.steal_menu.type)

    async def _expressions(self, ctx: commands.Context, kind: str, action: str, text: str = "",
                           image: discord.Attachment | None = None) -> None:
        message = getattr(ctx, "message", None)
        attachments = list(getattr(message, "attachments", None) or []) if message is not None else []
        if image is not None and not any(_same_attachment(existing, image) for existing in attachments):
            attachments.append(image)
        reply = await expressions.referenced_message(ctx) if action == "add" else None
        async with ctx.typing():
            embed = await expressions.handle(
                self.bot, ctx.guild, ctx.author,
                kind=kind, action=action, text=text, attachments=attachments,
                command_stickers=expressions.stickers_of(message) if message is not None else [],
                reply=reply, prefix=self.p(ctx) if ctx.guild else self.bot.settings.default_prefix,
            )
        await ctx.reply(embed=embed)

    @app_commands.guild_only()
    async def steal_from_message(self, interaction: discord.Interaction, message: discord.Message) -> None:
        if interaction.guild is None:
            await interaction.response.send_message(
                embed=expressions.notice("Servers only", "Emojis and stickers live on a server, not in DMs."),
                ephemeral=True,
            )
            return
        await interaction.response.defer()
        prefix = self.bot.display_prefix(interaction.guild.id)
        embed = await expressions.handle(
            self.bot, interaction.guild, interaction.user,
            kind="both", action="add", reply=message, prefix=prefix,
        )
        await interaction.followup.send(embed=embed)

    def p(self, ctx: commands.Context) -> str:
        return self.bot.display_prefix(ctx.guild.id)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or not message.guild or not self.bot.user:
            return
        if message.content.strip() in {f"<@{self.bot.user.id}>", f"<@!{self.bot.user.id}>"}:
            p = self.bot.display_prefix(message.guild.id)
            if self.bot.prefix_for(message.guild.id) == MENTION_ONLY:
                how = f"This server uses mentions as the prefix. Try `{p}profile` or `{p}help`."
            else:
                how = f"My prefix here is `{p}`. Try `{p}profile` or `{p}help`."
            await message.reply(embed=notice("👁️ SYKE is watching", f"{how} Slash commands work too.", BRAND),
                                mention_author=False)

    # Everyone

    @commands.hybrid_command(name="profile", aliases=["judge", "p", "me"], description="Get a personality report for someone, or yourself")
    @app_commands.describe(member="Who to judge. Leave empty to judge yourself.")
    @commands.cooldown(1, 20, commands.BucketType.member)
    @public()
    async def profile(self, ctx: commands.Context, member: discord.Member | None = None) -> None:
        target = member or ctx.author
        assert ctx.guild is not None
        if target.bot:
            await ctx.reply(embed=notice("Nice try", "Bots have no personality. We checked."), ephemeral=True)
            return
        if target.id in self.bot.storage.optouts(ctx.guild.id):
            await ctx.reply(embed=notice("Off limits", f"{target.display_name} has opted out of being judged."), ephemeral=True)
            return

        async with ctx.typing():
            result = await self.bot.analyze(ctx.guild)
            if result is None:
                await ctx.reply(embed=self.bot.no_channels(ctx.guild.id))
                return
            server, _ = result
            if target.id not in server.users:
                await ctx.reply(embed=self.not_enough(ctx, target, server))
                return
            profile = build_profile(server, target.id)
            profile.name = target.display_name
            await self.bot.send_report(ctx, profile, target.display_avatar.url, server=server)

    @commands.hybrid_command(name="iq", aliases=["brain", "smarts", "iqtest"], description="SYKE's (very unscientific) IQ estimate for someone")
    @app_commands.describe(member="Whose IQ to measure. Leave empty for your own.")
    @commands.cooldown(1, 10, commands.BucketType.member)
    @public()
    async def iq(self, ctx: commands.Context, member: discord.Member | None = None) -> None:
        target = member or ctx.author
        if target.bot:
            await ctx.reply(embed=notice("Nice try", "Bots are artificially intelligent. It's in the name."), ephemeral=True)
            return
        if target.id in self.bot.storage.optouts(ctx.guild.id):
            await ctx.reply(embed=notice("Off limits", f"{target.display_name} has opted out of being judged."), ephemeral=True)
            return
        async with ctx.typing():
            result = await self.bot.analyze(ctx.guild)
        if result is None:
            await ctx.reply(embed=self.bot.no_channels(ctx.guild.id))
            return
        server, _ = result
        user = server.users.get(target.id)
        if user is None or user.iq is None:
            await ctx.reply(embed=self.not_enough(ctx, target, server))
            return
        others = [u.iq.iq for uid, u in server.users.items() if uid != target.id and u.iq]
        smarter_than = round(sum(v < user.iq.iq for v in others) / len(others) * 100) if len(others) >= 2 else None
        await ctx.reply(embed=iq_page(target.display_name, user.iq, smarter_than, target.display_avatar.url,
                                      demo=self.bot.storage.demo_mode(ctx.guild.id)))

    @commands.hybrid_command(name="aura", aliases=["auracheck", "rizz"], description="SYKE's (very unscientific) aura reading for someone")
    @app_commands.describe(member="Whose aura to measure. Leave empty for your own.")
    @commands.cooldown(1, 5, commands.BucketType.member)
    @public()
    async def aura(self, ctx: commands.Context, member: discord.Member | None = None) -> None:
        target = member or ctx.author
        if target.bot:
            await ctx.reply(embed=notice("Nice try", "Bots have no aura. Only a status indicator."), ephemeral=True)
            return
        if target.id in self.bot.storage.optouts(ctx.guild.id):
            await ctx.reply(embed=notice("Off limits", f"{target.display_name} has opted out of being judged."), ephemeral=True)
            return
        async with ctx.typing():
            result = await self.bot.analyze(ctx.guild, live=False)
            if result is not None and target.id not in result[0].users and self.bot.storage.tracked(ctx.guild.id):
                result = await self.bot.analyze(ctx.guild, live=True)
        if result is None:
            await ctx.reply(embed=self.bot.no_channels(ctx.guild.id))
            return
        server, _ = result
        user = server.users.get(target.id)
        if user is None or user.aura is None:
            await ctx.reply(embed=self.not_enough(ctx, target, server))
            return
        others = [u.aura.aura for uid, u in server.users.items() if uid != target.id and u.aura]
        more_than = round(sum(v < user.aura.aura for v in others) / len(others) * 100) if len(others) >= 2 else None
        await ctx.reply(embed=aura_page(target.display_name, user.aura, more_than, target.display_avatar.url,
                                        demo=self.bot.storage.demo_mode(ctx.guild.id)))

    @commands.command(name="meter", aliases=["menace", "simp", "scorecard", "rizzmeter"],
                      help="Rate someone's rizz, menace, simp, clown and aura from how they post")
    @commands.guild_only()
    @commands.cooldown(1, 8, commands.BucketType.member)
    @public()
    async def meter(self, ctx: commands.Context, member: discord.Member | None = None) -> None:
        assert ctx.guild is not None
        target = member or ctx.author
        if target.bot:
            await ctx.reply(embed=notice("Nice try", "Bots have no rizz. Only uptime."), ephemeral=True)
            return
        if target.id in self.bot.storage.optouts(ctx.guild.id):
            await ctx.reply(embed=notice("Off limits", f"{target.display_name} has opted out of being judged."),
                            ephemeral=True)
            return
        async with ctx.typing():
            texts = await self.corpus(ctx.guild, target.id)
            if texts is None:
                await ctx.reply(embed=self.bot.no_channels(ctx.guild.id))
                return
            if len(texts) < MIN_MIMIC_MESSAGES:
                await ctx.reply(embed=notice(
                    "Insufficient evidence 🔬",
                    f"{target.display_name} has only **{len(texts)}** stored message"
                    f"{'s' if len(texts) != 1 else ''} in the watched channels. SYKE needs a few more to rate them."
                    + (f" Run `{self.p(ctx)}scanme` to dig up older ones." if target.id == ctx.author.id else "")),
                    ephemeral=True)
                return
            scored = await ai.rate_meter(self.bot.settings, target.display_name, texts)
        scored = scored or ai.offline_meter(target.display_name, texts, target.id)
        await ctx.reply(embed=self._meter_card(target, scored))

    _METER_ROWS = (("💬", "Rizz", "rizz"), ("😈", "Menace", "menace"), ("🥺", "Simp", "simp"),
                   ("🤡", "Clown", "clown"), ("✨", "Aura", "aura"))

    def _meter_card(self, target, scored: dict) -> discord.Embed:
        headline = max(("rizz", "menace", "simp", "clown"), key=lambda k: scored.get(k, 0))
        colour = {"rizz": 0xE91E63, "menace": 0x9B59B6, "simp": 0x3498DB, "clown": 0xF1C40F}[headline]
        rows = "\n".join(f"{emoji} **{label}** `{score_bar(scored.get(key, 0))}` **{scored.get(key, 0)}**"
                         for emoji, label, key in self._METER_ROWS)
        card = discord.Embed(colour=discord.Colour(colour),
                             description=f"{rows}\n\n*{discord.utils.escape_markdown(scored.get('verdict', ''))}*")
        card.set_author(name="SYKE METER · 📊 Results")
        card.title = f"{discord.utils.escape_markdown(target.display_name)}'s meter"
        card.set_thumbnail(url=target.display_avatar.url)
        card.set_footer(text="Scored from their messages • for the bit, not science")
        return card

    def _off_limits(self, ctx: commands.Context, member) -> discord.Embed | None:
        if getattr(member, "bot", False):
            return notice("Nice try", "Bots don't ship. They deploy.")
        if member.id in self.bot.storage.optouts(ctx.guild.id):
            return notice("Off limits", f"{member.display_name} has opted out of SYKE.")
        return None

    @commands.hybrid_command(name="ship", aliases=["compatibility"],
                             description="See how well two people match, from how they actually talk")
    @app_commands.describe(first="Who to ship with you, or the first of two people",
                           second="Ship these two instead of including yourself")
    @commands.cooldown(1, 10, commands.BucketType.member)
    @public()
    async def ship(self, ctx: commands.Context, first: discord.Member | None = None,
                   second: discord.Member | None = None) -> None:
        assert ctx.guild is not None
        if first is None and second is None:
            await ctx.reply(embed=notice(
                "Ship who? 💘",
                f"`{self.p(ctx)}ship @someone` ships you with them. `{self.p(ctx)}ship @a @b` ships those two.",
            ), ephemeral=True)
            return
        if first is None:
            first = second
            second = None
        assert first is not None
        left_member, right_member = (ctx.author, first) if second is None else (first, second)
        if left_member.id == right_member.id:
            await ctx.reply(embed=notice(
                "That's just a mirror",
                "Pick someone else. Shipping yourself with yourself is a cry for help.",
            ), ephemeral=True)
            return
        for member in (left_member, right_member):
            blocked = self._off_limits(ctx, member)
            if blocked is not None:
                await ctx.reply(embed=blocked, ephemeral=True)
                return

        async with ctx.typing():
            result = await self.bot.analyze(ctx.guild)
            if result is None:
                await ctx.reply(embed=self.bot.no_channels(ctx.guild.id))
                return
            server, _ = result
            pair = []
            for member in (left_member, right_member):
                if member.id not in server.users:
                    await ctx.reply(embed=self.not_enough(ctx, member, server))
                    return
                pair.append(replace(server.users[member.id], name=member.display_name))
            left, right = pair
            reading = read_ship(left, right)
            blurb = await write_ship_blurb(
                self.bot.settings, left.name, right.name, reading.score, reading.label,
                voice_sample(left), voice_sample(right),
            )
            if blurb:
                reading.blurb = blurb
                reading.ai_used = True
            avatar = getattr(getattr(left_member, "display_avatar", None), "url", None)
            embed = ship_embed(
                reading, left.name, right.name,
                left.stats.message_count, right.stats.message_count, avatar,
            )
        await ctx.reply(embed=embed)

    async def _tldr_lines(self, ctx: commands.Context) -> list:
        """Recent channel lines, newest discord history first, then older stored ones if under 300."""
        guild, channel = ctx.guild, ctx.channel
        optouts = self.bot.storage.optouts(guild.id)
        live = []
        history = getattr(channel, "history", None)
        if history is not None:
            kwargs = {"limit": TLDR_FETCH}
            origin = getattr(ctx, "message", None)
            if origin is not None and getattr(origin, "id", None):
                kwargs["before"] = origin
            try:
                async for message in history(**kwargs):
                    line = from_discord_message(message)
                    if line is None or message.author.id in optouts or self.bot.is_command_text(guild.id, line.text):
                        continue
                    live.append(line)
                    if len(live) >= TLDR_CAP:
                        break
            except (discord.HTTPException, TypeError, AttributeError):
                log.warning("Couldn't read history in #%s for $tldr", getattr(channel, "name", "?"))
        older: list[Line] = []
        channel_id = getattr(channel, "id", None)
        if len(live) < TLDR_TARGET and channel_id is not None:
            rows = await asyncio.to_thread(self.bot.storage.history, guild.id, [channel_id])
            oldest = min((line.created for line in live), default=None)
            for _mid, _cid, author, name, content, created, _laughs, _total in rows:
                text = (content or "").strip()
                if not text or author in optouts or self.bot.is_command_text(guild.id, text):
                    continue
                if oldest is not None and created >= oldest - 1:
                    continue
                older.append(Line(name or "someone", text, float(created)))
            older.sort(key=lambda line: line.created, reverse=True)
        return assemble(live, older)

    @commands.hybrid_command(name="tldr", aliases=["recap", "summary"],
                             description="Summarise the last 300 or more messages in this channel")
    @commands.cooldown(1, 30, commands.BucketType.channel)
    @public()
    async def tldr(self, ctx: commands.Context) -> None:
        assert ctx.guild is not None and ctx.channel is not None
        channel_name = getattr(ctx.channel, "name", None) or "channel"
        async with ctx.typing():
            lines = await self._tldr_lines(ctx)
            if not lines:
                await ctx.reply(embed=notice(
                    "Nothing to summarise",
                    f"SYKE reads the last {TLDR_TARGET} messages or more when this channel has them. "
                    "It doesn't have any it can use yet.",
                ))
                return
            facts = await asyncio.to_thread(digest, lines)
            sample = prompt_sample(lines)
            written = await write_tldr(
                self.bot.settings, channel_name,
                [(line.author, line.text) for line in sample], len(lines), prompt_facts(facts),
            )
            if written:
                summary, vibe = written
                ai_used = True
            else:
                summary, vibe = offline_summary(lines, channel_name, facts)
                ai_used = False
        await ctx.reply(embed=tldr_embed(summary, vibe, facts, channel_name, ai_used))

    def not_enough(self, ctx: commands.Context, target: discord.abc.User, server: ServerAnalysis) -> discord.Embed:
        have = server.below_threshold.get(target.id, 0)
        need = self.bot.settings.min_messages
        return notice(
            "Insufficient evidence 🔬",
            f"{target.display_name} has only **{have}** message{'s' if have != 1 else ''} in the watched "
            f"channels. SYKE needs at least **{need}** before it can pass judgement."
            + (f" Run `{self.p(ctx)}scanme` to dig up older ones." if target.id == ctx.author.id else ""),
        )

    @commands.hybrid_command(name="top", aliases=["leaderboard", "lb"], description="Server leaderboard for a trait")
    @app_commands.describe(trait="funny, toxic, cringe, freaky, serious, chaotic, active, iq, aura, songs or djs",
                           period="For songs and djs: day, week, month or all")
    @commands.cooldown(1, 15, commands.BucketType.member)
    @public()
    async def top(self, ctx: commands.Context, trait: str = "funny", period: str = "week") -> None:
        assert ctx.guild is not None
        if trait.lower().strip() in ("songs", "song", "music", "tracks", "djs", "dj"):  # $top songs / $top djs
            music = self.bot.get_cog("Music")
            if music is not None:
                await music.do_top(ctx, "djs" if trait.lower().startswith("dj") else "songs", period)
                return
        key = TRAIT_ALIASES.get(trait.lower().strip())
        if key is None:
            options = ", ".join(f"`{t}`" for t in [*TRAITS, "active", "iq", "aura"])
            await ctx.reply(embed=notice("Unknown trait", f"Pick one of: {options}"), ephemeral=True)
            return
        async with ctx.typing():
            result = await self.bot.analyze(ctx.guild)
        if result is None:
            await ctx.reply(embed=self.bot.no_channels(ctx.guild.id))
            return
        server, _ = result
        if not server.users:
            await ctx.reply(embed=notice(
                "Nobody qualifies yet",
                f"Members need {self.bot.settings.min_messages}+ messages in watched channels to be ranked.",
            ))
            return
        await ctx.reply(embed=leaderboard_page(
            server, key, demo=self.bot.storage.demo_mode(ctx.guild.id),
        ))

    @top.autocomplete("trait")
    async def top_autocomplete(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        return [
            app_commands.Choice(name=title, value=key)
            for key, title in TRAIT_TITLES.items()
            if current.lower() in key
        ]

    @commands.hybrid_command(name="optout", description="Stop SYKE from reading or judging your messages here")
    @public()
    async def optout(self, ctx: commands.Context) -> None:
        self.bot.storage.set_optout(ctx.guild.id, ctx.author.id, True)
        await ctx.reply(embed=notice(
            "You're off the record 🫥",
            f"SYKE will ignore your messages and refuse to judge you here. Use `{self.p(ctx)}optin` to come back.",
            BRAND,
        ), ephemeral=True)

    @commands.hybrid_command(name="optin", description="Let SYKE judge you again")
    @public()
    async def optin(self, ctx: commands.Context) -> None:
        self.bot.storage.set_optout(ctx.guild.id, ctx.author.id, False)
        await ctx.reply(embed=notice("Welcome back to the lab 🧪", "Your messages count again. Brace yourself.", BRAND), ephemeral=True)

    async def _deep_read(self, guild_id: int, channel, author_id: int, limit: int) -> list[tuple]:
        rows = []
        async for message in channel.history(limit=limit):
            if message.author.id == author_id and message.content \
                    and not self.bot.is_command_text(guild_id, message.content):
                rows.append(corpus_row(message))
        return rows

    @commands.hybrid_command(name="scanme", aliases=["scan", "addme", "deepscan"],
                             description="Dig through older history so all your messages count towards your profile")
    @commands.cooldown(1, 600, commands.BucketType.member)
    @public()
    async def scanme(self, ctx: commands.Context) -> None:
        guild, author = ctx.guild, ctx.author
        if author.id in self.bot.storage.optouts(guild.id):
            await ctx.reply(embed=notice("You're opted out", f"Run `{self.p(ctx)}optin` first."), ephemeral=True)
            return
        channels = [ch for cid in self.bot.storage.tracked(guild.id) if (ch := guild.get_channel(cid))
                    and ch.permissions_for(guild.me).read_message_history]
        if not channels:
            await ctx.reply(embed=self.bot.no_channels(guild.id), ephemeral=True)
            return
        key = (guild.id, author.id)
        if key in self.bot._deep_scans:
            await ctx.reply(embed=notice("Already digging ⛏️", "Your scan is still running. Hang tight."), ephemeral=True)
            return
        self.bot._deep_scans.add(key)
        limit = self.bot.settings.deep_scan_limit
        started = time.monotonic()
        try:
            async with ctx.typing():
                results = await asyncio.gather(
                    *(self._deep_read(guild.id, ch, author.id, limit) for ch in channels), return_exceptions=True
                )
                rows = [row for r in results if not isinstance(r, BaseException) for row in r]
                for ch, r in zip(channels, results):
                    if isinstance(r, BaseException):
                        log.warning("Deep scan failed in #%s: %s", ch.name, r)
                added = await asyncio.to_thread(self.bot.storage.add_corpus, guild.id, rows)
                self.bot.bump_history(guild.id)
                result = await self.bot.analyze(guild)
        finally:
            self.bot._deep_scans.discard(key)
        log.info("Deep scan for %s in %s: %d messages (%d new) in %.1fs",
                 author, guild.id, len(rows), added, time.monotonic() - started)

        server = result[0] if result else None
        need = self.bot.settings.min_messages
        if server and author.id in server.users:
            total = server.users[author.id].stats.message_count
            status = f"Your profile now draws on **{total:,}** messages. Run `{self.p(ctx)}profile` to see it."
        else:
            total = server.below_threshold.get(author.id, 0) if server else 0
            status = f"That's **{total}** in total; SYKE needs **{need}** before it can judge you."
        body = (f"Read back up to **{limit:,}** messages in {len(channels)} watched channel"
                f"{'s' if len(channels) != 1 else ''} and found **{len(rows):,}** of yours "
                f"(**{added:,}** SYKE hadn't seen).\n{status}")
        await ctx.reply(embed=notice("Scan complete ⛏️", body, BRAND))

    async def corpus(self, guild: discord.Guild, author_id: int) -> list[str] | None:
        """Texts to learn from; a scan of watched channels tops up a thin corpus. None if nothing is set up."""
        rows = self.bot.storage.corpus(guild.id, author_id)
        if len(rows) < MIN_MIMIC_MESSAGES and self.bot.storage.tracked(guild.id):
            await self.bot.analyze(guild)
            rows = self.bot.storage.corpus(guild.id, author_id)
        if not rows and not self.bot.storage.tracked(guild.id):
            return None
        optouts = self.bot.storage.optouts(guild.id)
        return [text for uid, text in rows if uid not in optouts]

    async def babble(self, ctx: commands.Context, author_id: int) -> tuple[str | None, int] | None:
        async with ctx.typing():
            texts = await self.corpus(ctx.guild, author_id)
            if texts is None:
                return None
            if len(texts) < MIN_MIMIC_MESSAGES:
                return None, len(texts)
            chain = await asyncio.to_thread(build_chain, texts)
            return chain.generate(random.Random()), len(texts)

    @commands.hybrid_command(name="mimic", aliases=["impersonate", "copy"], description="Make SYKE talk like someone, using a Markov chain of their messages")
    @app_commands.describe(member="Who to imitate. Leave empty to imitate yourself.")
    @commands.cooldown(1, 5, commands.BucketType.member)
    @public()
    async def mimic(self, ctx: commands.Context, member: discord.Member | None = None) -> None:
        target = member or ctx.author
        if target.bot:
            await ctx.reply(embed=notice("Nice try", "Bots already talk like bots."), ephemeral=True)
            return
        if target.id in self.bot.storage.optouts(ctx.guild.id):
            await ctx.reply(embed=notice("Off limits", f"{target.display_name} has opted out of SYKE."), ephemeral=True)
            return
        result = await self.babble(ctx, target.id)
        if result is None:
            await ctx.reply(embed=self.bot.no_channels(ctx.guild.id))
            return
        line, count = result
        if line is None:
            await ctx.reply(embed=notice(
                "Not enough to go on 🔬",
                f"SYKE has only **{count}** message{'s' if count != 1 else ''} from {target.display_name} and needs "
                f"at least **{MIN_MIMIC_MESSAGES}**. An admin can run `{self.p(ctx)}collect` to read more history.",
            ))
            return
        embed = discord.Embed(description=line, colour=BRAND)
        embed.set_author(name=f"{target.display_name} (probably)", icon_url=target.display_avatar.url)
        embed.set_footer(text=f"Markov chain of {count} messages • not a real quote")
        await ctx.reply(embed=embed)

    async def _replied_message(self, ctx: commands.Context) -> discord.Message | None:
        """The message this command is a reply to, if any."""
        message = getattr(ctx, "message", None)
        ref = getattr(message, "reference", None) if message is not None else None
        if ref is None or getattr(ref, "message_id", None) is None:
            return None
        target = getattr(ref, "resolved", None) or getattr(ref, "cached_message", None)
        if target is not None and getattr(target, "content", None):
            return target
        channel = getattr(ctx, "channel", None) or getattr(message, "channel", None)
        if channel is None:
            return None
        try:
            return await channel.fetch_message(ref.message_id)
        except discord.HTTPException:
            return None

    async def _pick_quote(self, ctx: commands.Context, author_id: int) -> tuple[str | None, int] | None:
        """A stored message from `author_id`, preferring ones long enough to dexify."""
        texts = await self.corpus(ctx.guild, author_id)
        if texts is None:
            return None
        usable = [t for t in texts if t.strip() and not t.lower().startswith("http")]
        if not usable:
            return None, len(texts)
        meaty = [t for t in usable if len(t.split()) >= 3]
        return random.choice(meaty or usable), len(texts)

    def _dexify_line(self, original: str) -> str:
        text = dexify_text(original)
        return text if len(text) <= 2000 else text[:1999].rstrip() + "…"

    @commands.hybrid_command(name="dexify", aliases=["dex", "dots"],
                             description="Rewrite the message you reply to with ...... pauses, like Dex")
    @app_commands.describe(
        member="If you are not replying to a message, whose stored line to dexify.",
        text="Optional text to rewrite. A reply is used first.",
    )
    @commands.cooldown(1, 5, commands.BucketType.member)
    @public()
    async def dexify(self, ctx: commands.Context, member: discord.Member | None = None,
                     *, text: str | None = None) -> None:
        replied = await self._replied_message(ctx)
        if replied is not None and replied.content:
            await ctx.reply(self._dexify_line(replied.content), mention_author=False)
            return

        supplied = (text or "").strip()
        if supplied:
            await ctx.reply(self._dexify_line(supplied), mention_author=False)
            return

        speaker = member or ctx.author
        if speaker.bot:
            await ctx.reply(embed=notice("Nice try", "Bots already pause. It's called latency."), ephemeral=True)
            return
        if speaker.id in self.bot.storage.optouts(ctx.guild.id):
            await ctx.reply(embed=notice("Off limits", f"{speaker.display_name} has opted out of SYKE."), ephemeral=True)
            return
        result = await self._pick_quote(ctx, speaker.id)
        if result is None:
            await ctx.reply(embed=self.bot.no_channels(ctx.guild.id))
            return
        original, count = result
        if original is None:
            await ctx.reply(embed=notice(
                "Reply to a message",
                f"Reply to the message you want dexified, or pass some text. SYKE has only "
                f"**{count}** stored line{'s' if count != 1 else ''} from {speaker.display_name}.",
            ))
            return
        await ctx.reply(self._dexify_line(original), mention_author=False)

    @commands.hybrid_command(name="diagnose", aliases=["check"], description="Check why SYKE's prefix commands might not work here")
    @app_commands.guild_only()
    async def diagnose(self, ctx: commands.Context) -> None:
        guild_id = ctx.interaction.guild_id if ctx.interaction else (ctx.guild.id if ctx.guild else None)
        if guild_id is None:
            await ctx.reply(embed=notice("Servers only", "Run this inside a server."), ephemeral=True)
            return

        guild = self.bot.get_guild(guild_id)
        if guild is None:
            await ctx.reply(embed=notice(
                "❌ SYKE isn't in this server",
                "Only SYKE's slash commands were added here, not the bot itself, so it can't read "
                "messages, use a prefix or scan channels.\n\n"
                f"**Fix:** [invite SYKE as a bot]({self.bot.invite_url()}) and pick this server. "
                "Your settings stay as they are.",
            ), ephemeral=True)
            return

        channel_id = ctx.interaction.channel_id if ctx.interaction else ctx.channel.id
        channel = guild.get_channel_or_thread(channel_id)
        rows = ["✅ SYKE is a member of this server",
                f"{'✅' if self.bot.intents.message_content else '❌'} Message Content intent",
                f"{'✅' if self.bot.intents.members else '❌'} Server Members intent"]
        missing: list[str] = []
        if channel is None:
            rows.append("❌ SYKE can't see this channel at all")
            missing = list(NEEDED_PERMISSIONS)
        else:
            perms = channel.permissions_for(guild.me)
            for perm in NEEDED_PERMISSIONS:
                ok = getattr(perms, perm)
                rows.append(f"{'✅' if ok else '❌'} {perm.replace('_', ' ').title()} in this channel")
                if not ok:
                    missing.append(perm)

        expr_perms = getattr(getattr(guild, "me", None), "guild_permissions", None)
        can_expr = True
        can_track_invites: bool | None = None
        can_roles = True
        if expr_perms is not None:
            can_expr = bool(expr_perms.administrator or expr_perms.manage_emojis or expr_perms.manage_expressions)
            rows.append(f"{'✅' if can_expr else '⚠️'} Manage Expressions for emojis and stickers")
            can_track_invites = bool(expr_perms.administrator or expr_perms.manage_guild)
            rows.append(f"{'✅' if can_track_invites else '⚠️'} Manage Server, so SYKE can see who used an invite")
            can_roles = bool(expr_perms.administrator or expr_perms.manage_roles)
            rows.append(f"{'✅' if can_roles else '⚠️'} Manage Roles for verification")

        p = self.bot.display_prefix(guild.id)
        tracked = self.bot.storage.tracked(guild.id)
        unreadable = [
            cid for cid in tracked
            if (ch := guild.get_channel_or_thread(cid)) is None
            or not (ch.permissions_for(guild.me).view_channel and ch.permissions_for(guild.me).read_message_history)
        ]
        rows.append(f"ℹ️ Prefix here: `{p}` (mentioning SYKE always works)")
        rows.append(f"{'✅' if tracked and not unreadable else '⚠️'} Watched channels: {len(tracked)}"
                    + (f", {len(unreadable)} unreadable" if unreadable else ""))

        if missing:
            verdict = ("Prefix commands won't work in this channel. In the channel settings → **Permissions**, "
                       "allow the ❌ items for SYKE's role.")
        elif not tracked:
            verdict = f"All good. Add a channel to analyse with `{p}track #channel`."
        else:
            verdict = f"All good here. Try `{p}help`."
        if not can_expr:
            verdict += " Emoji and sticker commands need **Manage Expressions** on SYKE's role."
        if can_track_invites is False:
            verdict += f" `{p}inviter` needs **Manage Server** on SYKE's role to record new joins."
        if not can_roles:
            verdict += f" `{p}verify` needs **Manage Roles** on SYKE's role, above the verified role."
        embed = notice("🩺 SYKE diagnostics", "\n".join(rows) + f"\n\n{verdict}", WARN if missing else BRAND)
        embed.set_footer(text=f"SYKE version {VERSION}")
        await ctx.reply(embed=embed, ephemeral=True)

    @commands.hybrid_command(name="ask", aliases=["ai", "gpt", "chat", "question", "q"],
                             description="Ask SYKE anything, like ChatGPT")
    @app_commands.describe(question="What do you want to know?")
    async def ask_command(self, ctx: commands.Context, *, question: str = "") -> None:
        if not question.strip():
            p = self.bot.tour_prefix(ctx.guild.id if ctx.guild else None)
            await ctx.reply(embed=notice("Ask me something", f"`{p}ask <question>`, e.g. `{p}ask why is the sky blue`. "
                                         "Reply to my answer to keep the conversation going."), ephemeral=True)
            return
        now = time.monotonic()
        if now - self.bot._last_ask.get(ctx.author.id, -1e9) < ASK_COOLDOWN:
            await ctx.reply(embed=notice("Slow down", "One question every few seconds."), ephemeral=True)
            return
        self.bot._last_ask[ctx.author.id] = now

        async def send(embed: discord.Embed) -> discord.Message | None:
            return await ctx.reply(embed=embed)

        async with ctx.typing():
            await self.bot.answer_question(send, ctx.author, readable(ctx.message, question) if ctx.message else question,
                                           [], where(ctx.channel))

    @commands.hybrid_command(name="showcase", aliases=["features", "tour", "showoff"],
                             description="A tour of everything SYKE can do, with examples")
    async def showcase(self, ctx: commands.Context) -> None:
        embeds = tour_page("home", self.bot.tour_prefix(ctx.guild.id if ctx.guild else None))
        await ctx.reply(embeds=embeds, view=ShowcaseView(self.bot.tour_prefix, self.bot.invite_url()))

    @commands.hybrid_command(name="about", aliases=["stats", "info", "botinfo", "servercount"],
                             description="How many servers use SYKE, and other bot stats")
    async def about(self, ctx: commands.Context) -> None:
        servers, members = self.bot.reach()
        storage = self.bot.storage
        embed = discord.Embed(
            title="👁️ SYKE",
            colour=BRAND,
            description="Personality judgement, scientifically questionable. "
                        f"See everything it does with `{self.bot.tour_prefix(ctx.guild.id if ctx.guild else None)}showcase`.",
        )
        embed.add_field(name="Servers", value=f"**{servers:,}**")
        embed.add_field(name="Members watched", value=f"**{members:,}**")
        embed.add_field(name="Messages remembered", value=f"**{storage.corpus_total():,}**")
        embed.add_field(name="Watched channels", value=f"**{storage.tracked_total():,}**")
        embed.add_field(name="Online since", value=f"<t:{int(self.bot._started)}:R>")
        embed.add_field(name="Ping", value=f"{round(self.bot.latency * 1000)} ms" if self.bot.latency == self.bot.latency else "—")
        embed.set_footer(text=f"Version {VERSION} • AI: {self.bot.settings.ai_provider}")
        await ctx.reply(embed=embed, view=invite_view(self.bot.invite_url()))

    @commands.hybrid_command(name="invite", aliases=["add", "addapp", "install"],
                             description="Add SYKE to your own server")
    async def invite(self, ctx: commands.Context) -> None:
        p = self.bot.settings.default_prefix
        embed = discord.Embed(
            title="➕ Add SYKE to your server",
            colour=BRAND,
            description=(
                "Press the button below, pick a server you manage and authorise.\n\n"
                "You can also click SYKE's name or avatar anywhere in Discord and press **Add App**.\n\n"
                f"Once it's in, run `{p}track #channel` so SYKE knows where to read, then `{p}profile`."
            ),
        )
        await ctx.reply(embed=embed, view=invite_view(self.bot.invite_url()), ephemeral=True)

    @commands.hybrid_command(name="inviter", aliases=["invitedby"], description="See who invited a member")
    @app_commands.describe(member="Whose inviter to look up. Leave empty for yourself.")
    @commands.cooldown(1, 3, commands.BucketType.member)
    @public()
    async def inviter(self, ctx: commands.Context, member: discord.Member | None = None) -> None:
        target = member or ctx.author
        assert ctx.guild is not None
        row = self.bot.storage.join_of(ctx.guild.id, target.id)
        title, description, found = join_lines(
            author_name(target),
            self_lookup=target.id == ctx.author.id,
            owner=getattr(ctx.guild, "owner_id", None) == target.id,
            row=row,
        )
        embed = discord.Embed(title=title, description=description, colour=BRAND if found else WARN)
        avatar = getattr(getattr(target, "display_avatar", None), "url", None)
        if avatar:
            embed.set_author(name=author_name(target), icon_url=avatar)
        await ctx.reply(embed=embed)

    @commands.hybrid_command(name="servers", aliases=["guilds"], description="SYKE owners only: every server using SYKE",
                             usage="[name or ID]")
    @app_commands.describe(search="Part of a server's name, or its ID")
    @app_commands.default_permissions(administrator=True)
    async def servers(self, ctx: commands.Context, *, search: str = "") -> None:
        if ctx.author.id not in self.bot.settings.owner_ids:
            await ctx.reply(embed=notice("Owners only", "Only SYKE's owners can list its servers. "
                                         "Try `about` for the server count."), ephemeral=True)
            return
        from .serverlist import ServersMenu
        menu = ServersMenu(self.bot, ctx.author.id, search)
        msg = await ctx.reply(view=menu, ephemeral=True)
        menu.message = msg if isinstance(msg, discord.Message) else None

    @commands.hybrid_command(name="steal", aliases=["yoink", "grab"],
                             description="Steal custom emojis and stickers from a message you reply to",
                             usage="[name or message link]")
    @app_commands.describe(text="New name when there is exactly one, or a link to the message")
    @commands.cooldown(1, 5, commands.BucketType.member)
    @public()
    async def steal(self, ctx: commands.Context, *, text: str = "") -> None:
        """Add every custom emoji and sticker from the message you reply to."""
        await self._expressions(ctx, "both", "add", text)

    @commands.hybrid_group(name="emoji", aliases=["emote", "addemoji"], fallback="add", case_insensitive=True,
                           description="Add, steal or manage custom emojis", usage="[name or link]")
    @app_commands.describe(image="A PNG, JPG or GIF file",
                           text="Name, image link, or message link. Leave empty when replying.")
    @commands.cooldown(1, 5, commands.BucketType.member)
    @public()
    async def emoji(self, ctx: commands.Context, image: Optional[discord.Attachment] = None, *, text: str = "") -> None:
        """Add an emoji from a file, a link, or custom emojis on a message you reply to."""
        await self._expressions(ctx, "emoji", "add", text, image)

    @emoji.command(name="list", description="List this server's custom emojis")
    @commands.cooldown(1, 3, commands.BucketType.member)
    @public()
    async def emoji_list(self, ctx: commands.Context) -> None:
        await self._expressions(ctx, "emoji", "list")

    @emoji.command(name="remove", aliases=["delete", "del"], description="Remove a custom emoji")
    @app_commands.describe(name="The emoji name, or the emoji itself")
    @commands.cooldown(1, 3, commands.BucketType.member)
    @public()
    async def emoji_remove(self, ctx: commands.Context, *, name: str) -> None:
        await self._expressions(ctx, "emoji", "remove", name)

    @emoji.command(name="rename", description="Rename a custom emoji")
    @app_commands.describe(old="Current name", new="New name")
    @commands.cooldown(1, 3, commands.BucketType.member)
    @public()
    async def emoji_rename(self, ctx: commands.Context, old: str, new: str) -> None:
        await self._expressions(ctx, "emoji", "rename", f"{old} {new}")

    @commands.hybrid_group(name="sticker", aliases=["stickers", "addsticker"], fallback="add", case_insensitive=True,
                           description="Add, steal or manage custom stickers", usage="[name or link]")
    @app_commands.describe(image="A PNG, JPG or GIF file",
                           text="Name, image link, or message link. Leave empty when replying.")
    @commands.cooldown(1, 5, commands.BucketType.member)
    @public()
    async def sticker(self, ctx: commands.Context, image: Optional[discord.Attachment] = None, *, text: str = "") -> None:
        """Add a sticker from a file, a link, or stickers on a message you reply to."""
        await self._expressions(ctx, "sticker", "add", text, image)

    @sticker.command(name="list", description="List this server's custom stickers")
    @commands.cooldown(1, 3, commands.BucketType.member)
    @public()
    async def sticker_list(self, ctx: commands.Context) -> None:
        await self._expressions(ctx, "sticker", "list")

    @sticker.command(name="remove", aliases=["delete", "del"], description="Remove a custom sticker")
    @app_commands.describe(name="The sticker name")
    @commands.cooldown(1, 3, commands.BucketType.member)
    @public()
    async def sticker_remove(self, ctx: commands.Context, *, name: str) -> None:
        await self._expressions(ctx, "sticker", "remove", name)

    @sticker.command(name="rename", description="Rename a custom sticker")
    @app_commands.describe(old="Current name", new="New name")
    @commands.cooldown(1, 3, commands.BucketType.member)
    @public()
    async def sticker_rename(self, ctx: commands.Context, old: str, new: str) -> None:
        await self._expressions(ctx, "sticker", "rename", f"{old} {new}")

    @commands.hybrid_group(
        name="verify", fallback="me", case_insensitive=True, usage="[@member] [@role]",
        description="Verify a member (staff), or yourself if the server allows it",
    )
    @app_commands.describe(
        member="Member to verify. Leave empty to verify yourself.",
        role="Verified role to give. Leave empty to use the saved one.",
    )
    @commands.cooldown(1, 5, commands.BucketType.member)
    @public()
    async def verify(
        self,
        ctx: commands.Context,
        member: discord.Member | None = None,
        role: discord.Role | None = None,
    ) -> None:
        """Get the verified role, or verify someone else."""
        assert ctx.guild is not None
        target = member or ctx.author
        admin = is_admin(self.bot, ctx.author)
        verifier = admin or self._is_verifier(ctx.guild.id, ctx.author)
        other = target.id != ctx.author.id
        if not verifier and (other or role is not None or not self._self_verify(ctx.guild.id)):
            # The command is for staff: admins and the roles they pick. Members get in through the panel.
            await ctx.reply(embed=verify_locked(self.bot, ctx.guild, self.p(ctx)), ephemeral=True)
            return
        # Choosing a custom role stays admin-only (no privilege escalation); verifying
        # someone else is allowed for admins and anyone with a configured verifier role.
        if role is not None and not admin:
            await ctx.reply(embed=staff_only(self.p(ctx), other=other), ephemeral=True)
            return
        if other and not verifier:
            await ctx.reply(embed=staff_only(self.p(ctx), other=True), ephemeral=True)
            return
        admin = verifier  # verifiers act as staff for the rest of this flow
        if getattr(target, "bot", False):
            await ctx.reply(embed=bots_stay_out(), ephemeral=True)
            return
        embed = await grant(
            self.bot, ctx.guild, target, getattr(ctx.channel, "id", None),
            prefix=self.p(ctx), admin=admin, chosen_role=role,
            ignore_channel=other, for_self=not other,
        )
        await ctx.reply(embed=embed, ephemeral=True)

    @verify.command(name="setup", description="Show how verification is set up")
    @admin()
    async def verify_setup(self, ctx: commands.Context) -> None:
        assert ctx.guild is not None
        await ctx.reply(embed=explain_current(self.bot, ctx.guild, self.p(ctx)), ephemeral=True)

    @verify.command(name="role", description="Role members get when they verify")
    @app_commands.describe(role="The role to give")
    @admin()
    async def verify_role(self, ctx: commands.Context, role: discord.Role) -> None:
        assert ctx.guild is not None
        await ctx.reply(embed=set_grant_role(self.bot, ctx.guild, role, prefix=self.p(ctx)), ephemeral=True)

    @verify.command(name="take", aliases=["remove"], description="Role to remove when someone verifies")
    @app_commands.describe(role="The role to remove. Leave empty to stop removing one.")
    @admin()
    async def verify_take(self, ctx: commands.Context, role: discord.Role | None = None) -> None:
        assert ctx.guild is not None
        await ctx.reply(embed=set_remove_role(self.bot, ctx.guild, role, prefix=self.p(ctx)), ephemeral=True)

    @verify.command(name="self", aliases=["selfverify"],
                    description="Let members verify themselves with the command (off by default)")
    @app_commands.describe(setting="on or off")
    @admin()
    async def verify_self(self, ctx: commands.Context, setting: str = "") -> None:
        assert ctx.guild is not None
        setting, p = setting.lower().strip(), self.p(ctx)
        if setting not in ("on", "off", "yes", "no", "true", "false"):
            now = "can" if self._self_verify(ctx.guild.id) else "can't"
            await ctx.reply(embed=discord.Embed(
                title="Self-verify", colour=BRAND,
                description=f"Members **{now}** run `{p}verify` on themselves. Staff can always verify others, and "
                            f"the Verify button works either way.\n`{p}verify self on` or `{p}verify self off`"),
                ephemeral=True)
            return
        on = setting in ("on", "yes", "true")
        self.bot.storage.update_config(ctx.guild.id, "verify_roles", allow_self=on)
        body = (f"Anyone can run `{p}verify` to verify themselves (in the verify channel, if one is set)." if on else
                f"Only admins and verifier roles can use `{p}verify`. Members use the Verify button.")
        await ctx.reply(embed=discord.Embed(title="Saved ✅", description=body, colour=BRAND), ephemeral=True)

    @commands.group(name="crossverify", aliases=["cverify", "xverify", "crossv"], invoke_without_command=True,
                    case_insensitive=True, usage="@member", help="Cross-verify a member: like verify, but gives the "
                                                                  "cross-verified role")
    @commands.guild_only()
    @commands.cooldown(1, 5, commands.BucketType.member)
    async def crossverify(self, ctx: commands.Context, member: discord.Member | None = None) -> None:
        """Staff give someone the cross-verified role (set with crossverify role). Same rules as verify."""
        assert ctx.guild is not None
        admin = is_admin(self.bot, ctx.author)
        if not (admin or self._is_verifier(ctx.guild.id, ctx.author)):
            await ctx.reply(embed=staff_only(self.p(ctx), other=True))
            return
        if member is None:
            from .verify import cross_role_id
            rid = cross_role_id(self.bot, ctx.guild.id)
            role = ctx.guild.get_role(rid) if rid else None
            body = (f"`{self.p(ctx)}crossverify @member` gives {role.mention} and takes away the same role verifying "
                    "does." if role else f"Pick the role first: `{self.p(ctx)}crossverify role @Cross-verified`.")
            await ctx.reply(embed=discord.Embed(title="Cross-verify", description=body, colour=BRAND),
                            allowed_mentions=discord.AllowedMentions.none())
            return
        if getattr(member, "bot", False):
            await ctx.reply(embed=bots_stay_out())
            return
        embed = await grant(self.bot, ctx.guild, member, getattr(ctx.channel, "id", None), prefix=self.p(ctx),
                            admin=True, ignore_channel=True, for_self=member.id == ctx.author.id, cross=True)
        await ctx.reply(embed=embed, allowed_mentions=discord.AllowedMentions.none())

    @crossverify.command(name="role", help="crossverify role @role: the role cross-verified members get")
    @admin()
    async def crossverify_role(self, ctx: commands.Context, role: discord.Role) -> None:
        assert ctx.guild is not None
        await ctx.reply(embed=set_cross_role(self.bot, ctx.guild, role, prefix=self.p(ctx)),
                        allowed_mentions=discord.AllowedMentions.none())

    def _self_verify(self, guild_id: int) -> bool:
        return bool(self.bot.storage.get_config(guild_id, "verify_roles").get("allow_self"))

    @verify.command(name="staff", aliases=["verifiers"],
                    description="Let a role use !verify without Manage Server (toggle)")
    @app_commands.describe(role="Role to allow/disallow as a verifier. Leave empty to list them.")
    @admin()
    async def verify_staff(self, ctx: commands.Context, role: discord.Role | None = None) -> None:
        assert ctx.guild is not None
        gid = ctx.guild.id
        roles = list(self.bot.storage.get_config(gid, "verify_roles").get("roles", []))
        if role is None:
            if not roles:
                body = (f"No verifier roles set: only people with **Manage Server** can use `{self.p(ctx)}verify`. "
                        f"`{self.p(ctx)}verify staff @Role` lets that role run `{self.p(ctx)}verify @member` too.")
            else:
                body = "Roles that can verify others: " + ", ".join(f"<@&{r}>" for r in roles)
            await ctx.reply(embed=discord.Embed(title="Verifier roles", description=body, colour=BRAND),
                            ephemeral=True)
            return
        if role.id in roles:
            roles.remove(role.id)
            msg = f"{role.mention} can no longer verify others."
        else:
            roles.append(role.id)
            msg = (f"{role.mention} can now run `{self.p(ctx)}verify @member` without Manage Server "
                   f"(they still can't pick a custom role).")
        self.bot.storage.update_config(gid, "verify_roles", roles=roles)
        await ctx.reply(embed=discord.Embed(title="Saved ✅", description=msg, colour=BRAND), ephemeral=True)

    def _is_verifier(self, guild_id: int, member) -> bool:
        roles = self.bot.storage.get_config(guild_id, "verify_roles").get("roles", [])
        if not roles:
            return False
        have = {getattr(r, "id", None) for r in getattr(member, "roles", [])}
        return any(rid in have for rid in roles)

    @verify.command(name="channel", description="Only allow verification in one channel")
    @app_commands.describe(channel="The channel members must verify in")
    @admin()
    async def verify_channel(self, ctx: commands.Context, channel: discord.TextChannel) -> None:
        assert ctx.guild is not None
        await ctx.reply(embed=set_channel(self.bot, ctx.guild, channel, prefix=self.p(ctx)), ephemeral=True)

    @verify.command(name="anywhere", description="Allow verification in any channel")
    @admin()
    async def verify_anywhere(self, ctx: commands.Context) -> None:
        assert ctx.guild is not None
        await ctx.reply(embed=clear_channel(self.bot, ctx.guild), ephemeral=True)

    @verify.command(name="message", aliases=["text"], description="Change the text on the verification panel")
    @app_commands.describe(text="What the panel should say. 'reset' restores the default.")
    @admin()
    async def verify_message(self, ctx: commands.Context, *, text: str = "") -> None:
        assert ctx.guild is not None
        embed = set_text(self.bot, ctx.guild, text, prefix=self.p(ctx))
        if embed.colour != WARN and await refresh_panel(self.bot, ctx.guild, self.p(ctx)):
            embed.description = (
                "The posted panel is back to the default."
                if embed.title.startswith("Default")
                else "The posted panel is updated."
            )
        await ctx.reply(embed=embed, ephemeral=True)

    @verify.command(name="panel", description="Post the verification button")
    @admin()
    async def verify_panel(self, ctx: commands.Context) -> None:
        assert ctx.guild is not None
        embed = await post_panel(self.bot, ctx.guild, ctx.channel, self.p(ctx))
        await ctx.reply(embed=embed, ephemeral=True)

    @verify.command(name="off", description="Turn verification off")
    @admin()
    async def verify_off(self, ctx: commands.Context) -> None:
        assert ctx.guild is not None
        await ctx.reply(embed=turn_off(self.bot, ctx.guild), ephemeral=True)

    @commands.hybrid_command(name="help", aliases=["commands", "cmds"], usage="[command]",
                             description="Browse SYKE's commands, or get details on one")
    @app_commands.describe(query="A command name to explain in detail (optional)")
    @public()
    async def help(self, ctx: commands.Context, *, query: str = "") -> None:
        p = self.p(ctx)
        page, note = "home", ""
        if query.strip():
            cmd = help_menu.resolve_command(self.bot, query)
            if cmd is not None:
                page = f"cmd:{cmd.qualified_name}"
            else:
                close = help_menu.suggestions(self.bot, query)
                note = (f"No command called `{query.strip()[:40]}`"
                        + (" — did you mean " + ", ".join(f"`{c}`" for c in close) + "?" if close else "."))
        view = help_menu.HelpMenu(self.bot, p, VERSION, ctx.author.id, page=page)
        if note:
            view.note = note
            view.render()
        msg = await ctx.reply(view=view, ephemeral=True)
        view.message = msg if isinstance(msg, discord.Message) else None

    # Admins

    @commands.hybrid_command(name="track", description="Let SYKE read a channel")
    @admin()
    async def track(self, ctx: commands.Context, channel: discord.TextChannel) -> None:
        perms = channel.permissions_for(ctx.guild.me)
        if not (perms.view_channel and perms.read_message_history):
            await ctx.reply(embed=notice(
                "I can't see in there 👀",
                f"Give SYKE **View Channel** and **Read Message History** in {channel.mention}, then try again.",
            ), ephemeral=True)
            return
        added = self.bot.storage.track(ctx.guild.id, channel.id)
        self.bot.scanner.invalidate(ctx.guild.id)
        body = f"Now watching {channel.mention}." if added else f"{channel.mention} was already being watched."
        await ctx.reply(embed=notice("Channel tracked ✅", body, BRAND), ephemeral=True)

    @commands.hybrid_command(name="untrack", description="Stop SYKE from reading a channel")
    @admin()
    async def untrack(self, ctx: commands.Context, channel: discord.TextChannel) -> None:
        removed = self.bot.storage.untrack(ctx.guild.id, channel.id)
        self.bot.scanner.invalidate(ctx.guild.id)
        body = f"Stopped watching {channel.mention}." if removed else f"{channel.mention} wasn't being watched."
        await ctx.reply(embed=notice("Channel untracked", body, BRAND), ephemeral=True)

    @commands.command(name="trackall", aliases=["watchall", "trackeverything"],
                      help="Track every channel SYKE can read, so stats and Wrapped are complete")
    @commands.guild_only()
    @admin()
    async def trackall(self, ctx: commands.Context) -> None:
        me = ctx.guild.me
        added = already = skipped = 0
        for channel in ctx.guild.text_channels:
            perms = channel.permissions_for(me)
            if perms.view_channel and perms.read_message_history:
                if self.bot.storage.track(ctx.guild.id, channel.id):
                    added += 1
                else:
                    already += 1
            else:
                skipped += 1
        self.bot.scanner.invalidate(ctx.guild.id)
        lines = [f"✅ Now watching **{added}** new channel{'s' if added != 1 else ''}."]
        if already:
            lines.append(f"Already had **{already}**.")
        if skipped:
            lines.append(f"⚠️ Skipped **{skipped}** I can't read — give SYKE **View Channel** + "
                         "**Read Message History** there, then run this again.")
        lines.append(f"Now run `{self.p(ctx)}collect all` to backfill history, so Wrapped and stats "
                     "cover the whole year, not just from now on.")
        await ctx.reply(embed=notice("Tracking everything 📡", "\n".join(lines), BRAND), ephemeral=True)

    @commands.hybrid_command(name="channels", aliases=["settings", "config"], description="Show SYKE's settings and watched channels")
    @admin()
    async def channels(self, ctx: commands.Context) -> None:
        tracked = self.bot.storage.tracked(ctx.guild.id)
        lines = []
        for cid in tracked:
            ch = ctx.guild.get_channel(cid)
            lines.append(f"• {ch.mention}" if ch else f"• ~~deleted channel~~ `{cid}`")
        tz = self.bot.storage.timezone(ctx.guild.id) or self.bot.settings.default_timezone
        demo = "on" if self.bot.storage.demo_mode(ctx.guild.id) else "off"
        body = "\n".join(lines) or f"None yet. Add one with `{self.p(ctx)}track #general`."
        embed = notice("SYKE settings ⚙️", f"**Watched channels**\n{body}", BRAND)
        embed.add_field(name="Prefix", value=f"`{self.p(ctx)}`")
        embed.add_field(name="Timezone", value=tz)
        embed.add_field(name="Demo mode", value=demo)
        role_id = self.bot.storage.verification(ctx.guild.id)[0]
        get_role = getattr(ctx.guild, "get_role", None)
        verified = get_role(role_id) if get_role and role_id else None
        if not role_id:
            gate = "off"
        elif verified is None:
            gate = "role missing"
        else:
            gate = verified.mention
        embed.add_field(name="Verification", value=gate)
        await ctx.reply(embed=embed, ephemeral=True)

    @commands.hybrid_command(name="prefix", description="Choose SYKE's prefix: a custom one, mentions only, or reset")
    @app_commands.describe(new="A prefix of up to 5 characters, 'mention' to use @SYKE only, or 'reset'")
    @admin()
    async def prefix(self, ctx: commands.Context, new: str | None = None) -> None:
        default = self.bot.settings.default_prefix
        mention = self.bot.user.mention if self.bot.user else "@SYKE"
        if new is None:
            p = self.p(ctx)
            mode = "mentions only" if self.bot.prefix_for(ctx.guild.id) == MENTION_ONLY else f"`{p}`"
            embed = notice("Prefix settings ⚙️", f"Current prefix: **{mode}**", BRAND)
            embed.add_field(name="Use a custom prefix", value=f"`{p}prefix ?` (1-{MAX_PREFIX_LENGTH} characters)", inline=False)
            embed.add_field(name="Use mentions only", value=f"`{p}prefix mention` → commands become `{mention} profile`", inline=False)
            embed.add_field(name="Back to default", value=f"`{p}prefix reset` → `{default}`", inline=False)
            embed.set_footer(text="Mentioning SYKE always works, whatever the prefix.")
            await ctx.reply(embed=embed, ephemeral=True)
            return

        new = new.strip()
        bot_mentions = {f"<@{self.bot.user.id}>", f"<@!{self.bot.user.id}>"} if self.bot.user else set()
        if new.lower() in MENTION_WORDS or new in bot_mentions:
            self.bot.set_prefix(ctx.guild.id, MENTION_ONLY)
            await ctx.reply(embed=notice(
                "Prefix updated ✅",
                f"SYKE now only answers when mentioned, e.g. {mention} `profile` or {mention} `help`.\n"
                f"Switch back any time with {mention} `prefix {default}`.",
                BRAND,
            ))
            return

        if new.lower() == "reset":
            new = default
        if not new or len(new) > MAX_PREFIX_LENGTH or any(c.isspace() for c in new) or "`" in new or new.startswith("<"):
            await ctx.reply(embed=notice(
                "Invalid prefix",
                f"Use 1-{MAX_PREFIX_LENGTH} characters with no spaces or backticks, or `mention` for mentions only.",
            ), ephemeral=True)
            return
        applied = self.bot.set_prefix(ctx.guild.id, None if new == default else new)
        await ctx.reply(embed=notice(
            "Prefix updated ✅",
            f"Commands now start with `{applied}`, for example `{applied}profile`. "
            f"Mentioning {mention} always works if you forget it.",
            BRAND,
        ))

    @commands.hybrid_command(name="timezone", aliases=["tz"], description="Set the timezone SYKE uses to spot late-night posting")
    @app_commands.describe(zone="An IANA timezone, e.g. Europe/London or America/New_York")
    @admin()
    async def timezone(self, ctx: commands.Context, zone: str) -> None:
        match = next((tz for tz in ALL_TIMEZONES if tz.lower() == zone.strip().lower()), None)
        if match is None:
            await ctx.reply(embed=notice(
                "Unknown timezone", f"`{zone}` isn't a timezone I know. Try something like `Europe/Berlin`."
            ), ephemeral=True)
            return
        self.bot.storage.set_timezone(ctx.guild.id, match)
        await ctx.reply(embed=notice(
            "Timezone set 🕐",
            f"Late-night posting is now judged in **{match}**. Peak hours on cards always show in each "
            "reader's own timezone.", BRAND), ephemeral=True)

    @timezone.autocomplete("zone")
    async def timezone_autocomplete(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        needle = current.lower()
        return [app_commands.Choice(name=tz, value=tz) for tz in ALL_TIMEZONES if needle in tz.lower()][:25]

    @commands.hybrid_command(name="rescan", description="Re-read the watched channels now")
    @admin()
    async def rescan(self, ctx: commands.Context) -> None:
        self.bot.scanner.invalidate(ctx.guild.id)
        async with ctx.typing(ephemeral=True):
            result = await self.bot.analyze(ctx.guild)
        if result is None:
            await ctx.reply(embed=self.bot.no_channels(ctx.guild.id), ephemeral=True)
            return
        server, skipped = result
        body = f"Judged **{len(server.users)}** members; **{len(server.below_threshold)}** need more messages."
        if skipped:
            body += f"\n⚠️ Couldn't read {len(skipped)} channel(s). Check SYKE's permissions."
        await ctx.reply(embed=notice("Rescan complete 🔬", body, BRAND), ephemeral=True)

    async def _collect_since(self, ctx: commands.Context, channels: list, unreadable: list, after) -> None:
        """Read history back to a date (or everything), storing as it goes and editing a progress message."""
        guild = ctx.guild
        optouts = self.bot.storage.optouts(guild.id)
        started = time.monotonic()
        target = f"back to **{after.strftime('%d %B %Y')}**" if after else "**all the way back**"
        read = kept = added = 0
        capped: list = []
        oldest: dict[int, datetime] = {}
        current = channels[0]

        def progress_text(done: bool = False) -> str:
            lines = [f"{'Read' if done else 'Reading'} {', '.join(ch.mention for ch in channels)} {target}.",
                     f"**{read:,}** messages read · **{added:,}** new stored · "
                     f"{span_label(time.monotonic() - started)}"]
            if not done:
                reached = oldest.get(current.id)
                lines.append(f"Now in {current.mention}" + (f", at {reached.strftime('%d %b %Y')}" if reached else ""))
            return "\n".join(lines)

        message = await ctx.reply(embed=notice("Collecting history ⏳", progress_text(), BRAND))
        last_edit = time.monotonic()
        for current in channels:
            batch: list[tuple] = []
            count = 0
            try:
                async for msg in current.history(limit=None, after=after, oldest_first=False):
                    read += 1
                    count += 1
                    oldest[current.id] = msg.created_at
                    if not msg.author.bot and msg.content and msg.author.id not in optouts \
                            and not self.bot.is_command_text(guild.id, msg.content):
                        batch.append(corpus_row(msg))
                        kept += 1
                    if len(batch) >= COLLECT_BATCH:
                        added += await asyncio.to_thread(self.bot.storage.add_corpus, guild.id, batch)
                        batch = []
                    if count >= COLLECT_SINCE_CAP:
                        capped.append(current)
                        break
                    if time.monotonic() - last_edit >= COLLECT_PROGRESS_SECONDS:
                        last_edit = time.monotonic()
                        with contextlib.suppress(discord.HTTPException):
                            await message.edit(embed=notice("Collecting history ⏳", progress_text(), BRAND))
            except discord.HTTPException as error:
                log.warning("Collect since failed in #%s: %s", current.name, error)
                unreadable.append(current)
            if batch:
                added += await asyncio.to_thread(self.bot.storage.add_corpus, guild.id, batch)
        self.bot.bump_history(guild.id)
        total, authors = self.bot.storage.corpus_size(guild.id)
        log.info("Collected since %s: %d read, %d new in %s in %.0fs", after, read, added, guild.id,
                 time.monotonic() - started)
        body = progress_text(done=True) + f"\nSYKE now knows **{total:,}** messages from **{authors:,}** members."
        if capped:
            body += (f"\n⚠️ Stopped at {COLLECT_SINCE_CAP:,} messages in {', '.join(ch.mention for ch in capped)}.")
        if unreadable:
            body += f"\n⚠️ Couldn't read {', '.join(ch.mention for ch in unreadable)}."
        done = notice("Collection complete 🧫", body, BRAND)
        try:
            await message.edit(embed=done)
        except discord.HTTPException:
            await ctx.channel.send(embed=done)

    async def _collect_channel(self, guild_id: int, channel, limit: int, optouts: set[int]) -> list[tuple[int, int, int, str]]:
        rows = []
        async for message in channel.history(limit=limit):
            if not message.author.bot and message.content and message.author.id not in optouts \
                    and not self.bot.is_command_text(guild_id, message.content):
                rows.append(corpus_row(message))
        return rows

    @commands.hybrid_command(name="collect", description="Read channel history so mimic and yap have more to work with")
    @app_commands.describe(channel="Channel to read. Leave empty for all watched channels.",
                           amount=f"Messages per channel (up to {COLLECT_MAX}), or 'since 1y', 'since 6m', "
                                  f"'since 21.11.2025' or 'all'")
    @commands.cooldown(1, 30, commands.BucketType.guild)
    @admin()
    async def collect(self, ctx: commands.Context, channel: discord.TextChannel | None = None, *,
                      amount: str = "") -> None:
        text = amount.strip().lower()
        since_mode = text in ("all", "everything", "full") or text.startswith("since") or \
            bool(text) and not text.isdigit()
        after = None
        if since_mode and text not in ("all", "everything", "full"):
            from .social import parse_back
            when = text.removeprefix("since").strip()
            now = datetime.now(self.bot.tz_for(ctx.guild.id))
            after = parse_back(when, now) if when else None
            if after is None or after >= now:
                await ctx.reply(embed=notice("How far back?", f"Try `{self.p(ctx)}collect 20000`, "
                                                              f"`{self.p(ctx)}collect since 1y`, `since 6m`, "
                                                              f"`since 21.11.2025` or `{self.p(ctx)}collect all`."),
                                ephemeral=True)
                return
        limit = max(1, min(int(text), COLLECT_MAX)) if text.isdigit() else COLLECT_DEFAULT
        if channel is not None:
            channels = [channel]
        else:
            channels = [ch for cid in self.bot.storage.tracked(ctx.guild.id) if (ch := ctx.guild.get_channel(cid))]
            if not channels:
                await ctx.reply(embed=self.bot.no_channels(ctx.guild.id), ephemeral=True)
                return
        readable = [ch for ch in channels
                    if ch.permissions_for(ctx.guild.me).view_channel
                    and ch.permissions_for(ctx.guild.me).read_message_history]
        unreadable = [ch for ch in channels if ch not in readable]
        if not readable:
            await ctx.reply(embed=notice(
                "I can't see in there 👀",
                f"Give SYKE **View Channel** and **Read Message History** in {', '.join(ch.mention for ch in unreadable)}.",
            ), ephemeral=True)
            return
        if since_mode:
            collecting = getattr(self, "_collecting", set())
            self._collecting = collecting
            if ctx.guild.id in collecting:
                await ctx.reply(embed=notice("Already collecting", "A long collection is running here. SYKE edits "
                                                                   "its progress message until it's done."),
                                ephemeral=True)
                return
            collecting.add(ctx.guild.id)
            try:
                await self._collect_since(ctx, readable, unreadable, after)
            finally:
                collecting.discard(ctx.guild.id)
            return

        optouts = self.bot.storage.optouts(ctx.guild.id)
        started = time.monotonic()
        async with ctx.typing():
            results = await asyncio.gather(
                *(self._collect_channel(ctx.guild.id, ch, limit, optouts) for ch in readable), return_exceptions=True
            )
            rows: list[tuple[int, int, int, str]] = []
            for ch, result in zip(readable, results):
                if isinstance(result, BaseException):
                    log.warning("Collect failed in #%s: %s", ch.name, result)
                    unreadable.append(ch)
                else:
                    rows.extend(result)
            added = await asyncio.to_thread(self.bot.storage.add_corpus, ctx.guild.id, rows)
            self.bot.bump_history(ctx.guild.id)
        total, authors = self.bot.storage.corpus_size(ctx.guild.id)
        log.info("Collected %d messages (%d new) in %s in %.1fs", len(rows), added, ctx.guild.id, time.monotonic() - started)
        body = (f"Read **{len(rows)}** messages from {', '.join(ch.mention for ch in readable if ch not in unreadable)} "
                f"(**{added}** new).\nSYKE now knows **{total}** messages from **{authors}** members. "
                f"Try `{self.p(ctx)}mimic @someone` or `{self.p(ctx)}yap on`.")
        if unreadable:
            body += f"\n⚠️ Couldn't read {', '.join(ch.mention for ch in unreadable)}."
        await ctx.reply(embed=notice("Collection complete 🧫", body, BRAND))

    def talk_summary(self, guild_id: int) -> str:
        level = self.bot.talk_level_of(guild_id)
        chance, cooldown, _ = self.bot.yap_pace(guild_id)
        if level is None:
            return f"Normal (default: {chance:.0%} of messages, at most every {int(cooldown)}s)"
        name = TALK_LEVELS[level][0]
        if level == 0:
            return "0 · Silent (only answers when pinged or replied to)"
        return f"{level} · {name} ({chance:.0%} of messages, at most every {int(cooldown)}s)"

    async def set_talk(self, ctx: commands.Context, value: str | None) -> None:
        p = self.p(ctx)
        if value is None:
            lines = []
            current = self.bot.talk_level_of(ctx.guild.id)
            current = 4 if current is None else current
            for n, (name, chance, cooldown, openers) in TALK_LEVELS.items():
                how = ("never jumps in on his own" if n == 0 else
                       f"{chance:.0%} of messages, at most every {cooldown}s, {openers} chat starter{'s' * (openers != 1)}/day")
                lines.append(f"{'➜' if n == current else '•'} **{n} · {name}**: {how}")
            await ctx.reply(embed=notice(f"🗣️ How talkative SYKE is: {self.talk_summary(ctx.guild.id)}",
                                         "\n".join(lines) + "\n\nHe always answers when someone pings him or "
                                         f"replies to him. Managers: `{p}talkative 0-7` (or a name, like "
                                         f"`{p}talkative chill`).", BRAND), ephemeral=True)
            return
        if not is_admin(self.bot, ctx.author):
            await ctx.reply(embed=notice("Managers only", "Only server managers can change how talkative SYKE is."),
                            ephemeral=True)
            return
        level = talk_level(value)
        if level is None:
            await ctx.reply(embed=notice("Pick a level", f"Use 0-7 or a name: "
                                         f"{', '.join(name.lower() for name, *_ in TALK_LEVELS.values())}."),
                            ephemeral=True)
            return
        self.bot.storage.update_config(ctx.guild.id, TALK_KEY, level=level)
        tip = "" if self.bot.storage.yap_channels(ctx.guild.id) or level == 0 else \
            f"\nYap isn't on in any channel yet: use `{p}yap on` in one."
        await ctx.reply(embed=notice("🗣️ Talkativeness set", f"SYKE is now **{self.talk_summary(ctx.guild.id)}**.{tip}",
                                     BRAND))

    @commands.command(name="feature", aliases=["modules", "module", "toggle"],
                      help="Switch SYKE's features on or off here: feature, feature levels on")
    @commands.guild_only()
    async def feature(self, ctx: commands.Context, name: str = "", setting: str = "") -> None:
        p = self.p(ctx)
        state = features.states(self.bot.storage, ctx.guild.id)
        if not name:
            lines = []
            for group, title in features.GROUPS:
                items = [f for f in features.FEATURES if f.group == group]
                lines.append(f"**{title}**")
                lines += [f"{'🟢' if state[f.key] else '⚫'} `{f.key}` {f.name}: {f.about}" for f in items]
            await ctx.reply(embed=notice("🔌 Features", "\n".join(lines) + f"\n\nAdmins: `{p}feature levels on`, "
                                         f"`{p}feature levels off`, or the dashboard's Features page."), ephemeral=True)
            return
        feature = features.find(name)
        if feature is None:
            await ctx.reply(embed=notice("Which feature?", f"Pick one from `{p}feature`."), ephemeral=True)
            return
        setting = setting.lower().strip()
        if setting not in ("on", "off", "enable", "disable", "yes", "no"):
            now = "on" if state[feature.key] else "off"
            await ctx.reply(embed=notice(feature.name, f"{feature.about}\nIt's **{now}** here. "
                                         f"`{p}feature {feature.key} on` or `off`."), ephemeral=True)
            return
        if not is_admin(self.bot, ctx.author):
            await ctx.reply(embed=notice("Admins only", "You need **Manage Server** to switch features."),
                            ephemeral=True)
            return
        on = setting in ("on", "enable", "yes")
        features.set_enabled(self.bot.storage, ctx.guild.id, feature.key, on)
        await ctx.reply(embed=notice(f"{feature.name} {'on 🟢' if on else 'off'}",
                                     f"{feature.about}" if on else f"Its commands and what it does on its own are "
                                     f"off here until an admin switches it back on.", BRAND))

    @commands.command(name="talkative", aliases=["chatty", "yaplevel", "talkativeness"],
                      help="How often SYKE yaps here: talkative 0-7 (managers change it)")
    @commands.guild_only()
    async def talkative(self, ctx: commands.Context, level: str | None = None) -> None:
        await self.set_talk(ctx, level)

    @commands.command(name="aicost", aliases=["aibudget", "aispend"],
                      help="Today's estimated AI spend and the daily cap (owner only)")
    async def aicost(self, ctx: commands.Context, cap: float | None = None) -> None:
        if not is_owner(ctx.author):
            return
        if cap is not None:
            ai.set_daily_budget(max(0.0, cap))
        s = ai.spend_today()
        capline = (f"${s['cap']:.2f}/day" if s["cap"] else "no cap set")
        body = (f"**Today (UTC):** ~${s['usd']:.2f} over {s['calls']} AI call{'s' if s['calls'] != 1 else ''}\n"
                f"**Daily cap:** {capline}\n"
                f"When the cap is hit, SYKE pauses AI until midnight UTC. Set it with `{self.p(ctx)}aicost 3` "
                f"(dollars), or make it permanent with the `SYKE_AI_DAILY_USD` variable.\n"
                f"*Estimate from token counts — treat it as a guardrail, not your bill.*")
        await ctx.reply(embed=notice("AI spend 💸", body, BRAND), ephemeral=True)

    @commands.hybrid_command(name="yap", description="Let SYKE chime in in the server's own words")
    @app_commands.describe(enabled="On: SYKE yaps in this channel now and then. Off: it stops.",
                           channel="Channel to change. Leave empty for this one.",
                           talk="How talkative SYKE is in this server, from Silent to Nonstop")
    @app_commands.choices(talk=[app_commands.Choice(name=f"{n} · {name}", value=n)
                                for n, (name, *_r) in TALK_LEVELS.items()])
    @admin()
    async def yap(self, ctx: commands.Context, enabled: bool | None = None,
                  channel: discord.TextChannel | None = None, talk: int | None = None) -> None:
        channel = channel or ctx.channel
        p = self.p(ctx)
        if talk is not None:
            await self.set_talk(ctx, str(talk))
            if enabled is None:
                return
        if enabled is None:
            active = [ch.mention for cid in self.bot.storage.yap_channels(ctx.guild.id)
                      if (ch := ctx.guild.get_channel(cid))]
            body = (f"SYKE is yapping in {', '.join(active)}." if active else "SYKE isn't yapping anywhere.")
            body += f"\nUse `{p}yap on` or `{p}yap off` in a channel to change it."
            body += f"\nHow talkative: **{self.talk_summary(ctx.guild.id)}** (`{p}talkative` to change it)."
            await ctx.reply(embed=notice("Yap settings 🗣️", body, BRAND), ephemeral=True)
            return

        self.bot.storage.set_yap(ctx.guild.id, channel.id, enabled)
        if not enabled:
            await ctx.reply(embed=notice("Yap off 🤐", f"SYKE will keep quiet in {channel.mention}.", BRAND))
            return
        body = (f"Every so often, when people chat in {channel.mention}, SYKE will chime in using this "
                f"server's slang and running jokes. **@mention SYKE** (anywhere) or reply to a yap and it "
                f"answers back in the same voice. Turn it off with `{p}yap off`.")
        perms = channel.permissions_for(ctx.guild.me)
        if not perms.send_messages:
            body += f"\n⚠️ SYKE can't send messages in {channel.mention} yet."
        if self.bot.pick_yap(ctx.guild.id) is None:
            body += (f"\n⚠️ SYKE hasn't stored any messages yet. Watch a channel with `{p}track #channel` "
                     f"or read history with `{p}collect`.")
        await ctx.reply(embed=notice("Yap on 🗣️", body, BRAND))

    @commands.hybrid_command(name="demo", description="Add fake members so you can test SYKE on your own")
    @app_commands.describe(enabled="On: fake members join rankings. Off: real members only.")
    @admin()
    async def demo(self, ctx: commands.Context, enabled: bool | None = None) -> None:
        if enabled is None:
            enabled = not self.bot.storage.demo_mode(ctx.guild.id)
        self.bot.storage.set_demo_mode(ctx.guild.id, enabled)
        p = self.p(ctx)
        if enabled:
            names = ", ".join(name for name, _, _ in PERSONAS.values())
            body = (
                f"Fake members **{names}** now count towards server comparisons and leaderboards.\n\n"
                f"Send at least **{self.bot.settings.min_messages}** messages in a watched channel, then run "
                f"`{p}profile`. Try `{p}sample zyro` to see a fake member's report.\n\n"
                f"Turn this off with `{p}demo off` before real members start using SYKE."
            )
            await ctx.reply(embed=notice("Demo mode on 🧪", body, BRAND), ephemeral=True)
        else:
            await ctx.reply(embed=notice("Demo mode off", "Fake members removed. Rankings use real members only.", BRAND), ephemeral=True)

    @commands.hybrid_command(name="sample", description="Show the report for one of SYKE's fake demo members")
    @app_commands.describe(name="Zyro, Mira, bubbles, Dex or Vex")
    @commands.cooldown(1, 10, commands.BucketType.member)
    @admin()
    async def sample(self, ctx: commands.Context, name: str = "Zyro") -> None:
        persona_id = PERSONA_BY_NAME.get(name.lower().strip())
        if persona_id is None:
            names = ", ".join(f"`{n}`" for n, _, _ in PERSONAS.values())
            await ctx.reply(embed=notice("Unknown demo member", f"Pick one of: {names}"), ephemeral=True)
            return
        async with ctx.typing():
            result = await self.bot.analyze(ctx.guild)
            server = result[0] if result else None
            if server is None or persona_id not in server.users:
                server = await asyncio.to_thread(
                    analyze_server, DEMO_MESSAGES, self.bot.tz_for(ctx.guild.id), self.bot.settings.min_messages
                )
            profile = build_profile(server, persona_id)
            await self.bot.send_report(ctx, profile, None, name_suffix=" (fake demo member)", server=server)

    @sample.autocomplete("name")
    async def sample_autocomplete(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        return [
            app_commands.Choice(name=n, value=n)
            for n, _, _ in PERSONAS.values()
            if current.lower() in n.lower()
        ]


def launch(settings: Settings) -> None:
    """Connect to Discord. If Server Members intent is rejected, reconnect without it.

    Discord closes the gateway (close code 4014) when a privileged intent is requested
    but not enabled. That takes every command down with it. Message Content stays on,
    because prefix commands can't be read without it.
    """
    attempts: list[tuple[dict, str]] = [({}, "")]
    if settings.track_presences:
        attempts.append(({"track_presences": False},
                         "Discord rejected the Presence intent. Starting without it so everything else works. "
                         "Enable Presence Intent in the Developer Portal (Bot tab) for vanity roles, or unset "
                         "SYKE_PRESENCES."))
    attempts.append(({"track_presences": False, "track_members": False},
                     "Discord rejected the Server Members intent. Starting without it so commands still work. "
                     "Enable Server Members Intent in the Developer Portal for !inviter to record new joins."))
    for i, (kwargs, _) in enumerate(attempts):
        try:
            Syke(settings, **kwargs).run(settings.discord_token, log_handler=None)
            return
        except discord.PrivilegedIntentsRequired:
            if i + 1 >= len(attempts):
                raise
            log.error(attempts[i + 1][1])


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = load_settings()
    if not settings.discord_token:
        sys.exit("DISCORD_TOKEN is missing. Copy .env.example to .env and paste your bot token.")
    launch(settings)


if __name__ == "__main__":
    main()
