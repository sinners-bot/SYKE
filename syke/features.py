"""Feature switches: what a server has SYKE do, set by its admins (dashboard or `!feature`).

Each switch covers member-facing commands (by help category or by name) and, where it has one, a behaviour SYKE
runs on its own (yap jumping into chat, chat levels, SYKE's moods). Admin and moderation tools are never switched
off here: they're how a server runs, and they do nothing unless someone uses them.
"""

from __future__ import annotations

from dataclasses import dataclass

from discord.ext import commands

CONFIG = "features"


@dataclass(frozen=True)
class Feature:
    key: str
    name: str
    icon: str                     # an icon name the dashboard draws (no emoji as art)
    about: str
    default: bool = True
    categories: tuple[str, ...] = ()   # help categories whose commands it covers
    commands: tuple[str, ...] = ()     # more command names it covers
    group: str = "fun"            # chat, fun, community, economy


FEATURES: tuple[Feature, ...] = (
    Feature("yap", "Yap", "message-circle",
            "SYKE jumps into chat on its own in yap channels, and starts conversations when it's quiet.",
            group="chat"),
    Feature("chat", "Answers", "at-sign",
            "SYKE answers when someone pings it or replies to it, plus ask, tldr and mimic.",
            commands=("ask", "tldr", "mimic"), group="chat"),
    Feature("persona", "SYKE's life", "heart-pulse",
            "Moods, favourites, grudges, promises and the nightly diary.", categories=("syke",), group="chat"),
    Feature("profile", "Profiles and vibes", "scan-face",
            "Profile reads, IQ, aura, ships and server rankings.", categories=("profile",), group="fun"),
    Feature("games", "Fun and games", "dice",
            "Guessing games and text toys.", categories=("games",), group="fun"),
    Feature("social", "Social", "users",
            "AFK, voicemail, wrapped, memories and catch-up.", categories=("social",), commands=("birthday",),
            group="fun"),
    Feature("love", "Love", "heart",
            "Marriages, divorces and gifts.", categories=("love",), group="fun"),
    Feature("learn", "Learn", "book-open",
            "Facts, trivia, definitions and Wikipedia.", categories=("learn",), group="fun"),
    Feature("music", "Music", "music",
            "Playing songs in voice.", categories=("music",), group="fun"),
    Feature("economy", "SYKE Inc.", "briefcase",
            "The economy: payday, departments and promotions, memos, the company store, office crime and "
            "subsidiaries.", categories=("economy",), group="economy"),
    Feature("casino", "Mandatory Fun", "spade",
            "The company casino: blackjack, the performance wheel, the vending machine and more.",
            categories=("casino",), group="economy"),
    Feature("levels", "Chat levels", "trending-up",
            "XP for chatting, level-up messages and roles at set levels.", default=False,
            commands=("rank", "levels"), group="community"),
    Feature("giveaways", "Giveaways", "gift",
            "Giveaways with a join button, a timer and random winners.", commands=("giveaway",),
            group="community"),
)
BY_KEY = {f.key: f for f in FEATURES}
GROUPS = (("chat", "SYKE's voice"), ("community", "Community"), ("fun", "Fun"), ("economy", "Economy"))
# Commands that always work, even inside a switched-off category: they're how admins set things up.
ALWAYS = frozenset({"help", "feature", "yap", "talkative", "freaky", "persona", "dashboard", "panel", "setupwizard"})


class FeatureOff(commands.CheckFailure):
    def __init__(self, feature: Feature) -> None:
        self.feature = feature
        super().__init__(f"{feature.name} is switched off in this server.")


def stored(storage, guild_id: int) -> dict:
    return storage.get_config(guild_id, CONFIG) if guild_id else {}


def enabled(storage, guild_id: int | None, key: str) -> bool:
    """Is this feature on in the server? Outside servers everything is on."""
    feature = BY_KEY.get(key)
    if feature is None or not guild_id:
        return True
    value = stored(storage, guild_id).get(key)
    return feature.default if value is None else bool(value)


def states(storage, guild_id: int) -> dict[str, bool]:
    saved = stored(storage, guild_id)
    return {f.key: (f.default if saved.get(f.key) is None else bool(saved[f.key])) for f in FEATURES}


def set_enabled(storage, guild_id: int, key: str, on: bool) -> None:
    if key not in BY_KEY:
        raise KeyError(key)
    storage.update_config(guild_id, CONFIG, **{key: bool(on)})


def command_map(category_commands: dict[str, list[str]]) -> dict[str, str]:
    """Root command name -> feature key, from the help categories plus each feature's own names."""
    out: dict[str, str] = {}
    for feature in FEATURES:
        for category in feature.categories:
            for name in category_commands.get(category, ()):
                if name not in ALWAYS:
                    out.setdefault(name, feature.key)
        for name in feature.commands:
            out[name] = feature.key
    return out


def find(name: str) -> Feature | None:
    """A feature by key or by a loose name: 'levels', 'Chat levels', 'strip'."""
    text = (name or "").lower().strip()
    if text in BY_KEY:
        return BY_KEY[text]
    aliases = {"level": "levels", "xp": "levels", "giveaway": "giveaways", "gw": "giveaways", "strip": "economy",
               "money": "economy", "answers": "chat", "ai": "chat", "mood": "persona", "life": "persona",
               "profiles": "profile", "game": "games", "marriage": "love", "trivia": "learn"}
    if text in aliases:
        return BY_KEY[aliases[text]]
    return next((f for f in FEATURES if f.name.lower() == text), None)
