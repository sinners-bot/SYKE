"""Working out bumps from server-listing bots, and voting sites.

SYKE watches every server-listing bot, not just DISBOARD: any bot that answers someone's `/bump` (or a `!d bump`
style command) counts. It learns each bot the first time it's used. The wait before the next bump comes from the
bot's own words when it says ("bump again in 3 hours", or a Discord timestamp), otherwise from what SYKE knows of
that bot, otherwise two hours until an admin sets it (`bumpreminder cooldown @Bot 3h`).

A bot saying "please wait another 1h 12m" is a failed bump: it isn't counted, but its wait still fixes the timer.
"""

from __future__ import annotations

import re

DISBOARD_ID = 302050872383242240
DEFAULT_COOLDOWN = 2 * 3600

# What SYKE knows of listing bots, by a word in the bot's name: how long until the next bump.
KNOWN = {"disboard": 2 * 3600, "discadia": 24 * 3600, "discordhome": 2 * 3600, "disboost": 2 * 3600,
         "bumper": 2 * 3600, "dsc": 6 * 3600, "discodus": 2 * 3600, "onebump": 2 * 3600, "servers": 2 * 3600}
# Voting sites: how often one person can vote, and the vote page when SYKE can work it out from the server id.
VOTE_SITES = {"topgg": ("Top.gg", 12 * 3600, "https://top.gg/servers/{gid}/vote"),
              "discadia": ("Discadia", 24 * 3600, None),
              "discordservers": ("DiscordServers", 12 * 3600, None),
              "disforge": ("Disforge", 12 * 3600, None)}
SITE_ALIASES = {"top.gg": "topgg", "top": "topgg", "tgg": "topgg", "discordservers.com": "discordservers",
                "discadia.com": "discadia", "disforge.com": "disforge"}

SUCCESS = ("bump done", "bumped", "bump successful", "successfully bumped", "thanks for bumping", "has been bumped",
           "bump success", "you bumped", "server bumped")
FAILURE = ("please wait", "on cooldown", "cooldown", "too early", "already been bumped", "already bumped",
           "can't bump", "cannot bump", "not ready", "wait another", "you need to wait", "try again in")
_STAMP = re.compile(r"<t:(\d{9,11})(?::[a-zA-Z])?>")
_PART = re.compile(r"(\d+)\s*(d|days?|h|hrs?|hours?|m|mins?|minutes?|s|secs?|seconds?)\b", re.I)


def text_of(message) -> str:
    bits = [message.content or ""]
    for e in getattr(message, "embeds", None) or []:
        bits += [getattr(e, "title", None) or "", getattr(e, "description", None) or ""]
        bits += [f"{getattr(f, 'name', '')} {getattr(f, 'value', '')}" for f in getattr(e, "fields", None) or []]
        footer = getattr(e, "footer", None)
        bits.append(getattr(footer, "text", None) or "")
    return " ".join(b for b in bits if b)


def command_name(message) -> str:
    """The slash command a bot's message answers ('' when it doesn't answer one, or Discord didn't say)."""
    inter = getattr(message, "interaction", None)
    return (getattr(inter, "name", None) or "").lower()


def answers_bump(message) -> bool:
    """A bot's message answers someone's bump command: /bump, or `!d bump` style replies."""
    if "bump" in command_name(message):
        return True
    ref = getattr(message, "reference", None)
    asked = getattr(ref, "resolved", None) or getattr(ref, "cached_message", None)
    content = (getattr(asked, "content", None) or "").lower()
    return bool(re.search(r"(?<![a-z])bump(?![a-z])", content))


def wait_in(text: str, now: float) -> float | None:
    """Seconds until the next bump if the text says: a Discord timestamp, or '2 hours', '1h 30m'."""
    stamp = _STAMP.search(text)
    if stamp:
        left = int(stamp.group(1)) - now
        return left if 0 < left < 7 * 86400 else None
    total = 0
    for n, unit in _PART.findall(text):
        u = unit.lower()[0]
        total += int(n) * {"d": 86400, "h": 3600, "m": 60, "s": 1}[u]
    return float(total) if 60 <= total <= 7 * 86400 else None


def outcome(message) -> str | None:
    """'done', 'failed' or None (not about a bump)."""
    text = text_of(message).lower()
    if any(w in text for w in FAILURE) and not ("bump done" in text):
        return "failed"
    if any(w in text for w in SUCCESS):
        return "done"
    return None


def known_cooldown(name: str) -> int | None:
    low = (name or "").lower().replace(" ", "")
    return next((secs for word, secs in KNOWN.items() if word in low), None)


def bumper(message):
    meta = getattr(message, "interaction_metadata", None) or getattr(message, "interaction", None)
    who = getattr(meta, "user", None)
    if who is None:
        ref = getattr(message, "reference", None)
        asked = getattr(ref, "resolved", None) or getattr(ref, "cached_message", None)
        who = getattr(asked, "author", None)
    return who


def site_key(name: str) -> str:
    low = (name or "").strip().lower()
    return SITE_ALIASES.get(low, re.sub(r"[^a-z0-9]", "", low))[:24]


def duration(text: str) -> int | None:
    """'3h', '90m', '1h30m', '12 hours' → seconds (1 minute to 7 days)."""
    total = sum(int(n) * {"d": 86400, "h": 3600, "m": 60, "s": 1}[u.lower()[0]] for n, u in _PART.findall(text or ""))
    return total if 60 <= total <= 7 * 86400 else None


def nice(secs: float) -> str:
    secs = int(secs)
    h, m = divmod(secs // 60, 60)
    if h and m:
        return f"{h}h {m}m"
    return f"{h} hour{'s' if h != 1 else ''}" if h else f"{m} minute{'s' if m != 1 else ''}"
