"""The economy: one plain engine that each server dresses in its own look.

* **The server names its money.** Admins pick the currency's name (singular and plural), an icon (one of their own
  emojis works best) and the shop's name. `economy suggest` has SYKE read the server's name, channels, roles and
  emojis and propose a theme ("Petals" at "the Konbini" for an anime server).
* **Pictures in the server's colours.** Every wallet, leaderboard, shop, receipt, card, pot and season picture takes
  its accent from the server icon (or a colour admins pick) and one of seven styles (`money_art`).
* **Earning comes from what people already do:** chatting (spam and repeats earn nothing), time in voice with
  someone else, helping newcomers, getting reactions, keeping the promises SYKE tracks, winning the song quiz and
  birthdays. Every source has a daily cap. There are no grind commands.
* **Seasons:** money can reset every month (or three) and the top three earners keep a badge.

The shop, trading cards, the shared pot and bounties live in their own modules and use the `Book` here.

    bal [@member]          the wallet picture            give @member <amount>   send money
    richest [season]       the leaderboard               season                  this season and the last podium
    economy …              admins: theme, suggest, add/remove money, reset
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import logging
import random
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta

import discord
from discord.ext import commands, tasks

from . import ai
from .moderation import OK, WARN, moderator
from .money_style import embed, problem
from .style import HERE, CardView, button, result_card

log = logging.getLogger("syke.money")

CONFIG = "money"
FEATURE = "money"
SEASON_KEY = "money_season"
SEASON_GRACE = 7 * 86400     # seasons SYKE tracked for less than this roll over without a podium

STYLES = ("neon", "pastel", "gothic", "luxury", "minimal", "y2k", "cozy")
STYLE_NAMES = {"auto": "Match the server icon", "neon": "Neon", "pastel": "Pastel", "gothic": "Gothic",
               "luxury": "Luxury", "minimal": "Minimal", "y2k": "Y2K", "cozy": "Cozy"}
SEASONS = {"month": "Every month", "quarter": "Every three months", "off": "No seasons"}

DEFAULTS: dict = {
    "singular": "Coin", "plural": "Coins", "icon": "🪙", "shop": "The Shop", "style": "auto", "accent": None,
    "rate": 1.0, "start": 100, "season": "month", "reset": True, "announce_channel": None,
    "noearn_channels": [], "noearn_roles": [],
    "streaks": True, "levelup_reward": 25, "badge_reward": 250, "set_reward": 1000,
    "drops": True, "drop_rate": "normal", "drop_channels": [],
    "salaries": [], "salary_active": True,
    "submissions": True, "royalty": 30,
    "invite_reward": 500, "invite_min_age": 14, "invite_messages": 5,
    "interest": 2, "interest_cap": 500,
}
# Chatting on days in a row raises what these sources pay (and their caps).
STREAK_TIERS = ((30, 2.0), (14, 1.75), (7, 1.5), (3, 1.2))
STREAK_SOURCES = ("chat", "voice", "reaction", "welcome", "promise", "quiz")


def streak_multiplier(days: int) -> float:
    for need, mult in STREAK_TIERS:
        if days >= need:
            return mult
    return 1.0

# What each source pays (before the server's rate) and the most it pays a person in a day.
EARN = {
    "chat": ((2, 5), 300), "voice": ((2, 2), 240), "welcome": ((15, 15), 75), "reaction": ((1, 1), 50),
    "promise": ((25, 25), 75), "quiz": ((20, 20), 100), "birthday": ((250, 250), 250), "bounty": ((0, 0), 0),
    "drop": ((0, 0), 0),
}
UNCAPPED = ("bounty", "drop")
CHAT_COOLDOWN = 60.0
NEWCOMER_DAYS = 7
MAX_AMOUNT = 1_000_000_000
NAME_MAX = 24

# SYKE's offline theme ideas: words found in the server's names → a theme. The first match wins.
THEMES: list[tuple[tuple[str, ...], dict]] = [
    (("anime", "manga", "otaku", "kawaii", "sakura", "weeb", "waifu", "uwu", "neko"),
     {"singular": "Petal", "plural": "Petals", "icon": "🌸", "shop": "The Konbini", "style": "pastel"}),
    (("kpop", "k-pop", "idol", "stan", "bias", "fandom"),
     {"singular": "Heart", "plural": "Hearts", "icon": "💖", "shop": "The Fan Shop", "style": "pastel"}),
    (("goth", "vampire", "horror", "witch", "occult", "emo", "darkness", "crypt", "coven", "haunted"),
     {"singular": "Soul", "plural": "Souls", "icon": "🕯️", "shop": "The Crypt", "style": "gothic"}),
    (("rust", "survival", "dayz", "fallout", "apocalypse", "scrap", "tarkov", "raid"),
     {"singular": "Scrap", "plural": "Scrap", "icon": "⚙️", "shop": "The Trader", "style": "minimal"}),
    (("minecraft", "mc", "craft", "smp", "terraria", "stardew"),
     {"singular": "Emerald", "plural": "Emeralds", "icon": "💎", "shop": "The Villager", "style": "cozy"}),
    (("music", "beats", "producer", "hiphop", "hip-hop", "rap", "drill", "lofi", "studio", "dj", "vinyl"),
     {"singular": "Play", "plural": "Plays", "icon": "🎧", "shop": "The Record Store", "style": "neon"}),
    (("valorant", "fps", "cod", "warzone", "apex", "fortnite", "csgo", "cs2", "overwatch", "esports", "clan"),
     {"singular": "Credit", "plural": "Credits", "icon": "💠", "shop": "The Armory", "style": "neon"}),
    (("space", "astro", "galaxy", "cosmic", "nebula", "star", "orbit", "moon"),
     {"singular": "Stardust", "plural": "Stardust", "icon": "✨", "shop": "The Observatory", "style": "neon"}),
    (("y2k", "vapor", "retro", "2000s", "aesthetic", "glitter", "bratz"),
     {"singular": "Star", "plural": "Stars", "icon": "⭐", "shop": "The Mall", "style": "y2k"}),
    (("cafe", "coffee", "cozy", "comfy", "books", "study", "cottage", "plant", "garden", "tea"),
     {"singular": "Bean", "plural": "Beans", "icon": "☕", "shop": "The Café", "style": "cozy"}),
    (("dnd", "rpg", "fantasy", "dragon", "tavern", "quest", "guild"),
     {"singular": "Gold", "plural": "Gold", "icon": "🪙", "shop": "The Tavern", "style": "luxury"}),
    (("crypto", "stocks", "finance", "trading", "business", "hustle", "rich", "money", "luxury", "wealth"),
     {"singular": "Bag", "plural": "Bags", "icon": "💰", "shop": "The Boutique", "style": "luxury"}),
    (("football", "soccer", "basketball", "nba", "nfl", "sports", "gym", "fitness", "f1", "racing"),
     {"singular": "Point", "plural": "Points", "icon": "🏆", "shop": "The Locker Room", "style": "minimal"}),
]
FALLBACK_THEME = {"singular": "Coin", "plural": "Coins", "icon": "🪙", "shop": "The Shop", "style": "auto"}
ICON_WORDS = ("coin", "money", "cash", "gem", "gold", "petal", "star", "heart", "soul", "token", "bean", "credit")


# ── settings ─────────────────────────────────────────────────────────────────

def cfg(storage, guild_id: int) -> dict:
    out = dict(DEFAULTS)
    out.update({k: v for k, v in (storage.get_config(guild_id, CONFIG) or {}).items() if v is not None})
    return out


@dataclass(frozen=True)
class Theme:
    singular: str
    plural: str
    icon: str
    shop: str
    style: str
    accent: tuple[int, int, int] | None

    @classmethod
    def of(cls, conf: dict) -> "Theme":
        accent = conf.get("accent")
        rgb = ((accent >> 16) & 255, (accent >> 8) & 255, accent & 255) if isinstance(accent, int) else None
        style = conf.get("style") if conf.get("style") in STYLES or conf.get("style") == "auto" else "auto"
        return cls(str(conf.get("singular") or "Coin")[:NAME_MAX], str(conf.get("plural") or "Coins")[:NAME_MAX],
                   str(conf.get("icon") or "🪙"), str(conf.get("shop") or "The Shop")[:40], style, rgb)

    def amount(self, n: int) -> str:
        """'1,250 Petals', '1 Petal'."""
        return f"{n:,} {self.singular if abs(n) == 1 else self.plural}"

    def short(self, n: int) -> str:
        """The icon and the number, for tight spots: '🌸 1,250'."""
        return f"{self.icon} {n:,}"


def plural_of(word: str) -> str:
    word = word.strip()
    if not word:
        return "Coins"
    lower = word.lower()
    if lower.endswith(("s", "dust", "gold", "scrap", "cash", "money", "xp")):
        return word
    if lower.endswith("y") and lower[-2:-1] not in "aeiou":
        return word[:-1] + "ies"
    if lower.endswith(("ch", "sh", "x", "z")):
        return word + "es"
    return word + "s"


def clean_name(text: str, limit: int = NAME_MAX) -> str:
    text = re.sub(r"<[@#&!:a-zA-Z0-9_]+>|https?://\S+|discord\.gg/\S+", "", text or "")
    text = re.sub(r"[`*_~|>\n\r]", "", text)
    return " ".join(text.split())[:limit]


def parse_amount(text: str | None, have: int | None = None) -> int | None:
    """'500', '1.5k', '2m', '1,000', 'all' (needs `have`), 'half'."""
    raw = (text or "").strip().lower().replace(",", "").replace("_", "")
    if have is not None and raw in ("all", "max", "everything"):
        return have
    if have is not None and raw == "half":
        return have // 2
    m = re.fullmatch(r"(\d+(?:\.\d+)?)([km]?)", raw)
    if not m:
        return None
    value = float(m.group(1)) * {"": 1, "k": 1_000, "m": 1_000_000}[m.group(2)]
    value = int(value)
    return value if 0 < value <= MAX_AMOUNT else None


# ── seasons ─────────────────────────────────────────────────────────────────

def season_id(when: datetime, length: str) -> str:
    if length == "off":
        return "all"
    if length == "quarter":
        return f"{when.year}-Q{(when.month - 1) // 3 + 1}"
    return f"{when.year}-{when.month:02d}"


def season_label(sid: str) -> str:
    if sid == "all":
        return "All time"
    m = re.fullmatch(r"(\d{4})-Q(\d)", sid)
    if m:
        return f"Q{m.group(2)} {m.group(1)}"
    m = re.fullmatch(r"(\d{4})-(\d{2})", sid)
    if m:
        return datetime(int(m.group(1)), int(m.group(2)), 1).strftime("%B %Y")
    return sid


def season_end(when: datetime, length: str) -> datetime | None:
    """When the season `when` falls in ends (local time), or None without seasons."""
    if length == "off":
        return None
    month = when.month
    if length == "quarter":
        month = ((month - 1) // 3) * 3 + 3
    year, month = (when.year + 1, 1) if month == 12 else (when.year, month + 1)
    return when.replace(year=year, month=month, day=1, hour=0, minute=0, second=0, microsecond=0)


PLACES = {1: "1st", 2: "2nd", 3: "3rd"}


# ── the book ────────────────────────────────────────────────────────────────

class Book:
    """Wallets, the ledger and daily caps. Money only moves through here, so every change lands in the ledger."""

    def __init__(self, storage) -> None:
        self.storage = storage

    def _lock(self):
        return self.storage._lock

    def wallet(self, guild_id: int, user_id: int) -> dict:
        rows = self.storage._read("SELECT balance, earned, season, season_earned, bank FROM money_wallets "
                                  "WHERE guild_id = ? AND user_id = ?", (guild_id, user_id))
        if not rows:
            return {"balance": 0, "earned": 0, "season": "", "season_earned": 0, "bank": 0, "new": True}
        b, e, s, se, bank = rows[0]
        return {"balance": b, "earned": e, "season": s, "season_earned": se, "bank": bank, "new": False}

    def balance(self, guild_id: int, user_id: int) -> int:
        return self.wallet(guild_id, user_id)["balance"]

    def _ensure(self, conn, guild_id: int, user_id: int, start: int) -> None:
        conn.execute("INSERT OR IGNORE INTO money_wallets (guild_id, user_id, balance) VALUES (?, ?, ?)",
                     (guild_id, user_id, max(0, int(start))))

    def credit(self, guild_id: int, user_id: int, amount: int, kind: str, note: str = "", *, earned: bool = True,
               season: str = "", start: int = 0) -> int:
        """Add money. `earned` counts it toward the season and all-time totals (gifts and refunds don't)."""
        amount = int(amount)
        with self.storage._lock:
            conn = self.storage._conn
            self._ensure(conn, guild_id, user_id, start)
            if earned and amount > 0:
                conn.execute("UPDATE money_wallets SET season_earned = CASE WHEN season = ? THEN season_earned + ? "
                             "ELSE ? END, season = ?, earned = earned + ? WHERE guild_id = ? AND user_id = ?",
                             (season, amount, amount, season, amount, guild_id, user_id))
            conn.execute("UPDATE money_wallets SET balance = MIN(?, balance + ?) WHERE guild_id = ? AND user_id = ?",
                         (MAX_AMOUNT, amount, guild_id, user_id))
            conn.execute("INSERT INTO money_ledger (guild_id, user_id, amount, kind, note, at) VALUES (?, ?, ?, ?, ?, ?)",
                         (guild_id, user_id, amount, kind, note[:200], time.time()))
            conn.commit()
            return conn.execute("SELECT balance FROM money_wallets WHERE guild_id = ? AND user_id = ?",
                                (guild_id, user_id)).fetchone()[0]

    def debit(self, guild_id: int, user_id: int, amount: int, kind: str, note: str = "", *, start: int = 0) -> int | None:
        """Take money if they have it: the new balance, or None (nothing changes) when they're short."""
        amount = int(amount)
        if amount <= 0:
            return None
        with self.storage._lock:
            conn = self.storage._conn
            self._ensure(conn, guild_id, user_id, start)
            cur = conn.execute("UPDATE money_wallets SET balance = balance - ? WHERE guild_id = ? AND user_id = ? "
                               "AND balance >= ?", (amount, guild_id, user_id, amount))
            if cur.rowcount == 0:
                conn.commit()
                return None
            conn.execute("INSERT INTO money_ledger (guild_id, user_id, amount, kind, note, at) VALUES (?, ?, ?, ?, ?, ?)",
                         (guild_id, user_id, -amount, kind, note[:200], time.time()))
            conn.commit()
            return conn.execute("SELECT balance FROM money_wallets WHERE guild_id = ? AND user_id = ?",
                                (guild_id, user_id)).fetchone()[0]

    def transfer(self, guild_id: int, sender: int, receiver: int, amount: int, kind: str = "give", note: str = "",
                 start: int = 0) -> int | None:
        """Sender's new balance, or None when they can't cover it. Both sides land in the ledger together."""
        amount = int(amount)
        if amount <= 0 or sender == receiver:
            return None
        with self.storage._lock:
            conn = self.storage._conn
            self._ensure(conn, guild_id, sender, start)
            self._ensure(conn, guild_id, receiver, start)
            cur = conn.execute("UPDATE money_wallets SET balance = balance - ? WHERE guild_id = ? AND user_id = ? "
                               "AND balance >= ?", (amount, guild_id, sender, amount))
            if cur.rowcount == 0:
                conn.commit()
                return None
            conn.execute("UPDATE money_wallets SET balance = MIN(?, balance + ?) WHERE guild_id = ? AND user_id = ?",
                         (MAX_AMOUNT, amount, guild_id, receiver))
            now = time.time()
            conn.executemany("INSERT INTO money_ledger (guild_id, user_id, amount, kind, note, at) VALUES (?, ?, ?, ?, ?, ?)",
                             [(guild_id, sender, -amount, kind, f"to {receiver} {note}".strip()[:200], now),
                              (guild_id, receiver, amount, kind, f"from {sender} {note}".strip()[:200], now)])
            conn.commit()
            return conn.execute("SELECT balance FROM money_wallets WHERE guild_id = ? AND user_id = ?",
                                (guild_id, sender)).fetchone()[0]

    def daily(self, guild_id: int, user_id: int, day: str, source: str, want: int, cap: int) -> int:
        """Grant up to `want` from `source` today without passing `cap`. Returns what was granted."""
        if want <= 0 or cap <= 0:
            return 0
        with self.storage._lock:
            conn = self.storage._conn
            row = conn.execute("SELECT amount FROM money_daily WHERE guild_id = ? AND user_id = ? AND day = ? AND "
                               "source = ?", (guild_id, user_id, day, source)).fetchone()
            have = row[0] if row else 0
            grant = max(0, min(want, cap - have))
            if grant:
                conn.execute("INSERT INTO money_daily (guild_id, user_id, day, source, amount) VALUES (?, ?, ?, ?, ?) "
                             "ON CONFLICT(guild_id, user_id, day, source) DO UPDATE SET amount = amount + ?",
                             (guild_id, user_id, day, source, grant, grant))
                conn.commit()
            return grant

    def today(self, guild_id: int, user_id: int, day: str) -> int:
        rows = self.storage._read("SELECT COALESCE(SUM(amount), 0) FROM money_daily WHERE guild_id = ? AND user_id = ? "
                                  "AND day = ?", (guild_id, user_id, day))
        return int(rows[0][0])

    def prune_daily(self, before_day: str) -> None:
        self.storage._write("DELETE FROM money_daily WHERE day < ?", (before_day,))

    def top(self, guild_id: int, limit: int = 10, *, season: str | None = None) -> list[tuple[int, int]]:
        if season:
            return [(u, v) for u, v in self.storage._read(
                "SELECT user_id, season_earned FROM money_wallets WHERE guild_id = ? AND season = ? AND "
                "season_earned > 0 ORDER BY season_earned DESC, user_id LIMIT ?", (guild_id, season, limit))]
        return [(u, v) for u, v in self.storage._read(
            "SELECT user_id, balance + bank FROM money_wallets WHERE guild_id = ? AND balance + bank > 0 "
            "ORDER BY balance + bank DESC, user_id LIMIT ?", (guild_id, limit))]

    def rank(self, guild_id: int, user_id: int) -> tuple[int, int]:
        """(their place by money, wallet and bank together; how many people have money)."""
        w = self.wallet(guild_id, user_id)
        mine = w["balance"] + w["bank"]
        above, total = self.storage._read(
            "SELECT SUM(CASE WHEN balance + bank > ? THEN 1 ELSE 0 END), COUNT(*) FROM money_wallets WHERE "
            "guild_id = ? AND balance + bank > 0", (mine, guild_id))[0]
        return int(above or 0) + 1, int(total or 0)

    def totals(self, guild_id: int) -> dict:
        wallets, money, earned = self.storage._read(
            "SELECT COUNT(*), COALESCE(SUM(balance + bank), 0), COALESCE(SUM(earned), 0) FROM money_wallets "
            "WHERE guild_id = ?", (guild_id,))[0]
        return {"wallets": wallets, "money": money, "earned": earned}

    def ledger(self, guild_id: int, user_id: int, limit: int = 10) -> list[dict]:
        rows = self.storage._read("SELECT amount, kind, note, at FROM money_ledger WHERE guild_id = ? AND user_id = ? "
                                  "ORDER BY id DESC LIMIT ?", (guild_id, user_id, limit))
        return [{"amount": a, "kind": k, "note": n, "at": t} for a, k, n, t in rows]

    def badges(self, guild_id: int, user_id: int) -> list[dict]:
        rows = self.storage._read("SELECT season, place, earned FROM money_badges WHERE guild_id = ? AND user_id = ? "
                                  "ORDER BY season DESC", (guild_id, user_id))
        return [{"season": s, "label": season_label(s), "place": p, "earned": e} for s, p, e in rows]

    def close_season(self, guild_id: int, sid: str, *, reset: bool, start: int) -> list[tuple[int, int]]:
        """Badges for the season's top three; then, if the server resets, everyone goes back to the start."""
        podium = self.top(guild_id, 3, season=sid)
        with self.storage._lock:
            conn = self.storage._conn
            conn.executemany("INSERT OR REPLACE INTO money_badges (guild_id, user_id, season, place, earned) "
                             "VALUES (?, ?, ?, ?, ?)",
                             [(guild_id, uid, sid, place, earned) for place, (uid, earned) in enumerate(podium, 1)])
            if reset:
                conn.execute("UPDATE money_wallets SET balance = ?, bank = 0 WHERE guild_id = ?",
                             (max(0, int(start)), guild_id))
                conn.execute("INSERT INTO money_ledger (guild_id, user_id, amount, kind, note, at) VALUES "
                             "(?, 0, 0, 'season', ?, ?)", (guild_id, f"{sid} closed, money reset", time.time()))
            conn.commit()
        return podium

    # streaks, one-time rewards, the bank

    def streak(self, guild_id: int, user_id: int, today: str, yesterday: str) -> int:
        """Their current run of days (0 if it's broken)."""
        rows = self.storage._read("SELECT last_day, count FROM money_streaks WHERE guild_id = ? AND user_id = ?",
                                  (guild_id, user_id))
        if not rows or rows[0][0] not in (today, yesterday):
            return 0
        return int(rows[0][1])

    def touch_streak(self, guild_id: int, user_id: int, today: str, yesterday: str) -> tuple[int, bool]:
        """Count today. Returns (the run, whether today extended it)."""
        with self.storage._lock:
            conn = self.storage._conn
            row = conn.execute("SELECT last_day, count, best FROM money_streaks WHERE guild_id = ? AND user_id = ?",
                               (guild_id, user_id)).fetchone()
            if row and row[0] == today:
                return int(row[1]), False
            count = int(row[1]) + 1 if row and row[0] == yesterday else 1
            best = max(count, int(row[2]) if row else 0)
            conn.execute("INSERT OR REPLACE INTO money_streaks (guild_id, user_id, last_day, count, best) VALUES "
                         "(?, ?, ?, ?, ?)", (guild_id, user_id, today, count, best))
            conn.commit()
            return count, True

    def once(self, guild_id: int, user_id: int, key: str) -> bool:
        """True the first time this key is seen for them (and records it), False ever after."""
        with self.storage._lock:
            conn = self.storage._conn
            cur = conn.execute("INSERT OR IGNORE INTO money_once (guild_id, user_id, key, at) VALUES (?, ?, ?, ?)",
                               (guild_id, user_id, key, time.time()))
            conn.commit()
            return cur.rowcount > 0

    def deposit(self, guild_id: int, user_id: int, amount: int, start: int = 0) -> tuple[int, int] | None:
        """Wallet into the bank. (wallet, bank) after, or None if the wallet is short."""
        with self.storage._lock:
            conn = self.storage._conn
            self._ensure(conn, guild_id, user_id, start)
            cur = conn.execute("UPDATE money_wallets SET balance = balance - ?, bank = bank + ? WHERE guild_id = ? AND "
                               "user_id = ? AND balance >= ?", (amount, amount, guild_id, user_id, amount))
            conn.commit()
            if cur.rowcount == 0:
                return None
            conn.execute("INSERT INTO money_ledger (guild_id, user_id, amount, kind, note, at) VALUES (?, ?, 0, "
                         "'deposit', ?, ?)", (guild_id, user_id, f"{amount} into the bank", time.time()))
            conn.commit()
            return tuple(conn.execute("SELECT balance, bank FROM money_wallets WHERE guild_id = ? AND user_id = ?",
                                      (guild_id, user_id)).fetchone())

    def withdraw(self, guild_id: int, user_id: int, amount: int) -> tuple[int, int] | None:
        with self.storage._lock:
            conn = self.storage._conn
            cur = conn.execute("UPDATE money_wallets SET balance = MIN(?, balance + ?), bank = bank - ? WHERE "
                               "guild_id = ? AND user_id = ? AND bank >= ?",
                               (MAX_AMOUNT, amount, amount, guild_id, user_id, amount))
            conn.commit()
            if cur.rowcount == 0:
                return None
            conn.execute("INSERT INTO money_ledger (guild_id, user_id, amount, kind, note, at) VALUES (?, ?, 0, "
                         "'withdraw', ?, ?)", (guild_id, user_id, f"{amount} out of the bank", time.time()))
            conn.commit()
            return tuple(conn.execute("SELECT balance, bank FROM money_wallets WHERE guild_id = ? AND user_id = ?",
                                      (guild_id, user_id)).fetchone())

    def pay_interest(self, guild_id: int, percent: float, cap: int) -> tuple[int, int]:
        """A week's interest on every bank balance. (people paid, total paid)."""
        if percent <= 0 or cap <= 0:
            return 0, 0
        with self.storage._lock:
            conn = self.storage._conn
            rows = conn.execute("SELECT user_id, bank FROM money_wallets WHERE guild_id = ? AND bank > 0",
                                (guild_id,)).fetchall()
            now, paid, total = time.time(), 0, 0
            for uid, bank in rows:
                add = min(int(cap), int(bank * percent / 100))
                if add <= 0:
                    continue
                conn.execute("UPDATE money_wallets SET bank = MIN(?, bank + ?) WHERE guild_id = ? AND user_id = ?",
                             (MAX_AMOUNT, add, guild_id, uid))
                conn.execute("INSERT INTO money_ledger (guild_id, user_id, amount, kind, note, at) VALUES "
                             "(?, ?, ?, 'interest', 'weekly interest', ?)", (guild_id, uid, add, now))
                paid += 1
                total += add
            conn.commit()
        return paid, total

    def active_since(self, guild_id: int, user_id: int, day: str) -> bool:
        return bool(self.storage._read("SELECT 1 FROM money_daily WHERE guild_id = ? AND user_id = ? AND day >= ? "
                                       "LIMIT 1", (guild_id, user_id, day)))

    def wipe(self, guild_id: int) -> int:
        """Admins starting over: every wallet in the server goes."""
        with self.storage._lock:
            conn = self.storage._conn
            n = conn.execute("DELETE FROM money_wallets WHERE guild_id = ?", (guild_id,)).rowcount
            conn.execute("DELETE FROM money_daily WHERE guild_id = ?", (guild_id,))
            conn.execute("INSERT INTO money_ledger (guild_id, user_id, amount, kind, note, at) VALUES "
                         "(?, 0, 0, 'reset', 'wallets reset by an admin', ?)", (guild_id, time.time()))
            conn.commit()
        return n


# ── theme suggestions ───────────────────────────────────────────────────────

def server_words(guild) -> str:
    parts = [getattr(guild, "name", "")]
    parts += [c.name for c in getattr(guild, "channels", [])][:120]
    parts += [r.name for r in getattr(guild, "roles", [])][:60]
    parts += [e.name for e in getattr(guild, "emojis", [])][:80]
    if getattr(guild, "description", None):
        parts.append(guild.description)
    return " ".join(p for p in parts if p).lower()


def offline_themes(guild) -> list[dict]:
    """Every keyword theme that fits the server, best first, then the plain one."""
    words = server_words(guild)
    tokens = set(re.findall(r"[a-z0-9\-]+", words))
    found = []
    for keys, theme in THEMES:
        hits = sum(1 for k in keys if k in tokens or (len(k) > 4 and k in words))
        if hits:
            found.append((hits, theme))
    found.sort(key=lambda x: -x[0])
    out = [dict(t) for _, t in found] + [dict(FALLBACK_THEME)]
    icon = server_icon_emoji(guild)
    if icon:
        for theme in out:
            theme["icon"] = icon
    return out


def server_icon_emoji(guild) -> str | None:
    """One of the server's own emojis that looks like money, if it has one."""
    for e in getattr(guild, "emojis", []) or []:
        if any(w in e.name.lower() for w in ICON_WORDS) and getattr(e, "available", True):
            return str(e)
    return None


THEME_PROMPT = """You name a Discord server's economy so it feels made for that server.
You get the server's name, some channel, role and custom emoji names. Pick:
- "singular" and "plural": the currency (1-2 words each, Title Case, no emoji). Fit the server's world: an anime \
server might use Petals, a Rust server Scrap, a music server Plays, a cozy study server Beans.
- "shop": the shop's name, 1-4 words ("The Konbini", "The Record Store").
- "style": one of neon, pastel, gothic, luxury, minimal, y2k, cozy.
- "icon": one of the custom emoji tags from the list if one fits money or the theme, else one plain emoji.
- "why": under 15 words on why it fits.
Nothing mean, sexual, about drugs or real-world brands. Reply with JSON only: \
{"singular": str, "plural": str, "shop": str, "style": str, "icon": str, "why": str}"""


async def ai_theme(settings, guild) -> dict | None:
    if getattr(settings, "ai_provider", "none") == "none":
        return None
    emojis = {e.name: str(e) for e in (getattr(guild, "emojis", []) or [])[:60]}
    user = (f"SERVER: {guild.name}\nCHANNELS: {', '.join(c.name for c in guild.channels[:60])}\n"
            f"ROLES: {', '.join(r.name for r in guild.roles[:40] if not r.is_default())}\n"
            f"CUSTOM EMOJIS: {', '.join(f'{k} = {v}' for k, v in emojis.items())}")
    try:
        data = await ai._complete(settings, THEME_PROMPT, user, 0.9, 12.0)
    except Exception:
        log.info("AI theme failed; using the offline ideas", exc_info=True)
        return None
    singular = clean_name(str(data.get("singular", "")))
    if not singular:
        return None
    icon = str(data.get("icon") or "").strip()
    if icon.startswith("<") and icon not in emojis.values():
        icon = ""
    if not icon or len(icon) > 60:
        icon = server_icon_emoji(guild) or "🪙"
    style = str(data.get("style", "")).lower()
    return {"singular": singular, "plural": clean_name(str(data.get("plural") or plural_of(singular))),
            "shop": clean_name(str(data.get("shop") or "The Shop"), 40), "icon": icon,
            "style": style if style in STYLES else "auto", "why": ai.public_text(data.get("why"), 120)}


# ── the cog ─────────────────────────────────────────────────────────────────

class Money(commands.Cog, name="Money"):
    """Wallets, earning, the leaderboard, seasons and the economy's settings."""

    def __init__(self, bot) -> None:
        self.bot = bot
        self.book = Book(bot.storage)
        from . import money_style
        money_style.BOT = bot
        self._last_chat: dict[tuple[int, int], tuple[float, int]] = {}
        self._last_count: dict[tuple[int, int], float] = {}
        self._helped: set[tuple[int, int, int, str]] = set()
        self._looks: dict[int, tuple[str, object]] = {}
        self._icons: dict[str, object] = {}
        self._http = None

    async def cog_load(self) -> None:
        self.voice_loop.start()
        self.season_loop.start()

    async def cog_unload(self) -> None:
        self.voice_loop.cancel()
        self.season_loop.cancel()
        if self._http is not None:
            await self._http.close()

    # helpers

    def on(self, guild_id: int | None) -> bool:
        feature_on = getattr(self.bot, "feature_on", None)
        return bool(guild_id) and (feature_on(guild_id, FEATURE) if feature_on else True)

    def conf(self, guild_id: int) -> dict:
        return cfg(self.bot.storage, guild_id)

    def theme(self, guild_id: int) -> Theme:
        return Theme.of(self.conf(guild_id))

    def p(self, ctx) -> str:
        shown = getattr(self.bot, "display_prefix", None)
        return shown(ctx.guild.id) if shown and ctx.guild else "!"

    def local_now(self, guild_id: int) -> datetime:
        tz_for = getattr(self.bot, "tz_for", None)
        return datetime.now(tz_for(guild_id)) if tz_for else datetime.now().astimezone()

    def day(self, guild_id: int) -> str:
        return self.local_now(guild_id).date().isoformat()

    def season(self, guild_id: int) -> str:
        return season_id(self.local_now(guild_id), self.conf(guild_id).get("season") or "month")

    def earn(self, guild_id: int, user_id: int, source: str, amount: int | None = None, note: str = "") -> int:
        """Pay someone from one of the earning sources, inside its daily cap. Returns what they got."""
        if not self.on(guild_id):
            return 0
        conf = self.conf(guild_id)
        (low, high), cap = EARN[source]
        rate = max(0.0, min(5.0, float(conf.get("rate") or 1.0)))
        if source in STREAK_SOURCES and conf.get("streaks", True):
            rate *= streak_multiplier(self.streak_of(guild_id, user_id))
        want = amount if amount is not None else random.randint(low, high)
        want = max(0, round(want * rate))
        if source not in UNCAPPED:
            want = self.book.daily(guild_id, user_id, self.day(guild_id), source, want, max(1, round(cap * rate)))
        if want <= 0:
            return 0
        self.book.credit(guild_id, user_id, want, source, note, season=self.season(guild_id),
                         start=int(conf.get("start") or 0))
        return want

    def yesterday(self, guild_id: int) -> str:
        return (self.local_now(guild_id).date() - timedelta(days=1)).isoformat()

    def streak_of(self, guild_id: int, user_id: int) -> int:
        return self.book.streak(guild_id, user_id, self.day(guild_id), self.yesterday(guild_id))

    def reward_once(self, guild_id: int, user_id: int, key: str, amount: int, kind: str, note: str = "") -> int:
        """A one-time payout (a level, a badge, a finished card set). Returns what was paid, 0 if already paid."""
        if amount <= 0 or not self.on(guild_id) or not self.book.once(guild_id, user_id, key):
            return 0
        self.pay(guild_id, user_id, amount, kind, note or key, earned=True)
        return amount

    def level_reward(self, guild_id: int, user_id: int, level: int) -> int:
        """Reaching a chat level pays (more for higher levels), once per level."""
        base = int(self.conf(guild_id).get("levelup_reward") or 0)
        return self.reward_once(guild_id, user_id, f"level:{level}", min(base * level, 50_000), "level",
                                f"reached level {level}")

    def spend(self, guild_id: int, user_id: int, amount: int, kind: str, note: str = "") -> int | None:
        return self.book.debit(guild_id, user_id, amount, kind, note, start=int(self.conf(guild_id).get("start") or 0))

    def refund(self, guild_id: int, user_id: int, amount: int, note: str = "") -> int:
        return self.pay(guild_id, user_id, amount, "refund", note, earned=False)

    def pay(self, guild_id: int, user_id: int, amount: int, kind: str, note: str = "", *, earned: bool = False) -> int:
        """Money from the server (rewards, refunds, sales). New wallets still open with the starting amount."""
        return self.book.credit(guild_id, user_id, amount, kind, note, earned=earned, season=self.season(guild_id),
                                start=int(self.conf(guild_id).get("start") or 0))

    def wallet_of(self, guild_id: int, user_id: int) -> dict:
        w = self.book.wallet(guild_id, user_id)
        if w["new"]:
            w["balance"] = int(self.conf(guild_id).get("start") or 0)
        if w["season"] != self.season(guild_id):
            w["season_earned"] = 0
        return w

    async def fetch(self, url: str) -> bytes | None:
        import aiohttp
        if self._http is None or self._http.closed:
            self._http = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8))
        try:
            async with self._http.get(url) as resp:
                return await resp.read() if resp.status == 200 else None
        except Exception:
            return None

    async def image(self, url: str | None):
        """A small picture (avatar, emoji) as a PIL image, cached."""
        if not url:
            return None
        if url in self._icons:
            return self._icons[url]
        data = await self.fetch(url)
        img = None
        if data:
            from PIL import Image
            with contextlib.suppress(OSError):
                img = Image.open(io.BytesIO(data)).convert("RGBA")
        if len(self._icons) > 300:
            self._icons.clear()
        self._icons[url] = img
        return img

    async def avatar(self, member):
        if member is None:
            return None
        av = getattr(member, "display_avatar", None)
        if av is None:
            return None
        with contextlib.suppress(Exception):
            return await self.image(av.replace(size=128, static_format="png").url)
        return None

    async def emoji_image(self, value: str | None):
        if not value:
            return None
        m = re.fullmatch(r"<(a?):\w+:(\d+)>", value.strip())
        if m:
            return await self.image(f"https://cdn.discordapp.com/emojis/{m.group(2)}.png?size=96")
        points = [f"{ord(c):x}" for c in value.strip()]
        if "200d" not in points:
            points = [p for p in points if p != "fe0f"]
        return await self.image(f"https://cdn.jsdelivr.net/gh/jdecked/twemoji@latest/assets/72x72/{'-'.join(points)}.png")

    async def look(self, guild):
        """The server's drawing look: its style and accent (from the icon unless admins picked a colour)."""
        from . import money_art as art
        theme = self.theme(guild.id)
        icon_key = str(getattr(getattr(guild, "icon", None), "key", "") or "")
        key = f"{icon_key}|{theme.style}|{theme.accent}"
        hit = self._looks.get(guild.id)
        if hit and hit[0] == key:
            return hit[1]
        accent = theme.accent
        icon = None
        if accent is None and getattr(guild, "icon", None) is not None:
            icon = await self.image(guild.icon.replace(size=128, static_format="png").url)
        look = await asyncio.to_thread(art.make_look, theme.style, accent, icon)
        self._looks[guild.id] = (key, look)
        return look

    async def kit(self, guild):
        """Everything a picture needs: the look, the theme and the currency icon."""
        theme = self.theme(guild.id)
        return await self.look(guild), theme, await self.emoji_image(theme.icon)

    async def picture(self, ctx_or_channel, png: bytes, name: str, card: discord.Embed, *buttons,
                      ping: str = "", reply: bool = True):
        card.set_image(url=f"attachment://{name}")
        view = CardView(timeout=180).show(card, *buttons, image_first=True, ping=ping) if buttons else \
            result_card(card, image_first=True)
        send = ctx_or_channel.reply if reply and hasattr(ctx_or_channel, "reply") else ctx_or_channel.send
        msg = await send(view=view, file=discord.File(io.BytesIO(png), filename=name),
                         allowed_mentions=discord.AllowedMentions.none())
        return msg

    def announce_channel(self, guild):
        cid = self.conf(guild.id).get("announce_channel")
        channel = guild.get_channel(int(cid)) if cid else None
        if channel is None:
            return None
        perms = channel.permissions_for(guild.me) if getattr(guild, "me", None) else None
        return channel if perms is None or (perms.send_messages and perms.attach_files) else None

    async def guard(self, ctx) -> bool:
        if ctx.guild is None:
            await ctx.reply(embed=problem("Servers only", "The economy lives inside a server."))
            return False
        if not self.on(ctx.guild.id):
            await ctx.reply(embed=problem("The economy is off", "An admin can turn it on with "
                                          f"`{self.p(ctx)}feature economy on` or on the dashboard."))
            return False
        return True

    def bounties(self):
        return self.bot.get_cog("MoneyGoals")

    # earning: chat, newcomers, reactions, voice, events

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        guild = message.guild
        if guild is None or message.author.bot or getattr(message, "webhook_id", None) \
                or not hasattr(message.author, "roles"):
            return
        if not self.on(guild.id):
            return
        conf = self.conf(guild.id)
        if not self.earns_here(message, conf):
            return
        key, now = (guild.id, message.author.id), time.time()
        text = " ".join((message.content or "").lower().split())
        words = len(text.split())
        if words < 3 and not message.attachments:
            return
        last_at, last_hash = self._last_chat.get(key, (0.0, 0))
        same = hash(text) == last_hash and text
        goals = self.bounties()
        if not same and goals is not None and now - self._last_count.get(key, 0) >= 5:
            self._last_count[key] = now
            await goals.progress(guild, message.author, "messages", 1, channel_id=message.channel.id,
                                 parent_id=getattr(message.channel, "parent_id", None))
        if same or now - last_at < CHAT_COOLDOWN:
            if not same:
                self._last_chat[key] = (last_at, hash(text))
            return
        self._last_chat[key] = (now, hash(text))
        if len(self._last_chat) > 20_000:
            self._last_chat.clear()
            self._last_count.clear()
        if conf.get("streaks", True):
            days, grew = self.book.touch_streak(guild.id, message.author.id, self.day(guild.id), self.yesterday(guild.id))
            if grew and days in {need for need, _ in STREAK_TIERS}:
                with contextlib.suppress(discord.HTTPException, AttributeError):
                    await message.add_reaction("🔥")
        self.earn(guild.id, message.author.id, "chat")
        await self.helped_newcomer(message)

    def earns_here(self, message: discord.Message, conf: dict) -> bool:
        blocked = set(conf.get("noearn_channels") or [])
        if message.channel.id in blocked or getattr(message.channel, "parent_id", None) in blocked:
            return False
        roles = set(conf.get("noearn_roles") or [])
        if roles and any(r.id in roles for r in getattr(message.author, "roles", [])):
            return False
        is_command = getattr(self.bot, "is_command_text", None)
        return not (is_command and message.content and is_command(message.guild.id, message.content))

    async def helped_newcomer(self, message: discord.Message) -> None:
        """Replying to or pinging someone who joined in the last week pays a little, once per newcomer a day."""
        guild, helper = message.guild, message.author
        targets = list(message.mentions)
        ref = getattr(message, "reference", None)
        resolved = getattr(ref, "resolved", None) if ref else None
        if isinstance(resolved, discord.Message):
            targets.append(resolved.author)
        now = discord.utils.utcnow()
        day = self.day(guild.id)
        for who in targets:
            member = guild.get_member(who.id) if not isinstance(who, discord.Member) else who
            if member is None or member.bot or member.id == helper.id or member.joined_at is None:
                continue
            if now - member.joined_at > timedelta(days=NEWCOMER_DAYS):
                continue
            key = (guild.id, helper.id, member.id, day)
            if key in self._helped:
                continue
            if len(self._helped) > 50_000:
                self._helped.clear()
            self._helped.add(key)
            self.earn(guild.id, helper.id, "welcome", note=f"helped {member.id}")
            goals = self.bounties()
            if goals is not None:
                await goals.progress(guild, helper, "welcome", 1)

    @commands.Cog.listener()
    async def on_raw_reaction_add(self, payload: discord.RawReactionActionEvent) -> None:
        if not payload.guild_id or not self.on(payload.guild_id):
            return
        author_id = getattr(payload, "message_author_id", None)
        reactor = payload.member
        if not author_id or author_id == payload.user_id or reactor is None or reactor.bot:
            return
        guild = self.bot.get_guild(payload.guild_id)
        author = guild.get_member(author_id) if guild else None
        if author is None or author.bot:
            return
        self.earn(guild.id, author.id, "reaction")
        goals = self.bounties()
        if goals is not None:
            await goals.progress(guild, author, "reactions", 1)

    @commands.Cog.listener()
    async def on_syke_earn(self, guild_id: int, member, kind: str) -> None:
        """Other features tell the economy something happened: a promise kept, a quiz won, a birthday."""
        if member is None or getattr(member, "bot", False) or kind not in EARN:
            return
        self.earn(guild_id, member.id, kind)

    @tasks.loop(minutes=1)
    async def voice_loop(self) -> None:
        for guild in list(getattr(self.bot, "guilds", [])):
            if not self.on(guild.id):
                continue
            HERE.set(guild)
            try:
                await self.voice_minute(guild)
            except Exception:
                log.exception("Voice earning failed in %s", guild.id)

    @voice_loop.before_loop
    async def _before_voice(self) -> None:
        await self.bot.wait_until_ready()

    async def voice_minute(self, guild) -> int:
        """Everyone in voice with another person (not deafened, not in the AFK channel) earns a minute's pay."""
        paid = 0
        afk = getattr(guild, "afk_channel", None)
        goals = self.bounties()
        for vc in getattr(guild, "voice_channels", []):
            if afk is not None and vc.id == afk.id:
                continue
            humans = [m for m in vc.members if not m.bot]
            if len(humans) < 2:
                continue
            for m in humans:
                state = m.voice
                if state is not None and (state.self_deaf or state.deaf):
                    continue
                if self.earn(guild.id, m.id, "voice"):
                    paid += 1
                if goals is not None:
                    await goals.progress(guild, m, "voice", 1)
        return paid

    # seasons

    @tasks.loop(minutes=10)
    async def season_loop(self) -> None:
        for guild in list(getattr(self.bot, "guilds", [])):
            if not self.on(guild.id):
                continue
            HERE.set(guild)
            try:
                await self.roll_season(guild)
            except Exception:
                log.exception("Season roll failed in %s", guild.id)
        with contextlib.suppress(Exception):
            self.book.prune_daily((datetime.now().date() - timedelta(days=3)).isoformat())

    @season_loop.before_loop
    async def _before_season(self) -> None:
        await self.bot.wait_until_ready()

    async def roll_season(self, guild) -> list[tuple[int, int]] | None:
        """When a new season starts: badges for last season's top three, the money reset, and a recap post."""
        conf = self.conf(guild.id)
        if conf.get("season") == "off":
            return None
        now_sid = self.season(guild.id)
        state = self.bot.storage.get_config(guild.id, SEASON_KEY)
        last = state.get("current")
        if last == now_sid:
            return None
        tracked = time.time() - float(state.get("since") or 0)
        self.bot.storage.update_config(guild.id, SEASON_KEY, current=now_sid, since=time.time())
        if not last or tracked < SEASON_GRACE:
            return None        # a season SYKE only saw the last few days of (like the first one) just carries on
        podium = self.book.close_season(guild.id, last, reset=bool(conf.get("reset", True)),
                                        start=int(conf.get("start") or 0))
        channel = self.announce_channel(guild)
        if channel is not None and podium:
            with contextlib.suppress(discord.HTTPException):
                png, card = await self.season_recap(guild, last, podium)
                await self.picture(channel, png, "season.png", card, reply=False)
        return podium

    async def season_recap(self, guild, sid: str, podium: list[tuple[int, int]]):
        from . import money_art as art
        look, theme, icon = await self.kit(guild)
        rows = []
        wardrobe = self.bot.get_cog("MoneyWardrobe")
        for uid, earned in podium:
            member = guild.get_member(uid)
            rows.append((getattr(member, "display_name", None) or "Someone who left", earned, await self.avatar(member),
                         wardrobe.frame_of(guild, uid) if wardrobe is not None else None))
        conf = self.conf(guild.id)
        note = f"Money went back to {theme.amount(int(conf.get('start') or 0))} for everyone." if conf.get("reset", True) \
            else "Balances carry over."
        png = await asyncio.to_thread(art.season_card, look, theme, icon, guild.name, season_label(sid), rows, note)
        card = discord.Embed(title=f"🏁 {season_label(sid)} is over", colour=discord.Colour.from_rgb(*look.accent))
        card.description = "\n".join(f"**{PLACES[i]}** <@{uid}> · {theme.amount(e)} earned"
                                     for i, (uid, e) in enumerate(podium, 1)) + f"\n\n-# {note}"
        return png, card

    # commands

    @commands.hybrid_command(name="bal", with_app_command=False, aliases=["balance", "wallet", "money"],
                             description="Your wallet, or someone else's")
    async def bal(self, ctx: commands.Context, member: discord.Member | None = None) -> None:
        if not await self.guard(ctx):
            return
        from . import money_art as art
        who = member or ctx.author
        if who.bot:
            await ctx.reply(embed=problem("Bots don't get paid", "Only people have wallets."))
            return
        wardrobe = self.bot.get_cog("MoneyWardrobe")
        async with ctx.typing():
            w = self.wallet_of(ctx.guild.id, who.id)
            place, total = self.book.rank(ctx.guild.id, who.id)
            look, theme, icon = await self.kit(ctx.guild)
            wear = await wardrobe.wear_of(ctx.guild, who.id) if wardrobe is not None else {}
            if wear.get("accent"):
                look = await wardrobe.look_for(ctx.guild, wear)
            cards = self.bot.get_cog("MoneyCards")
            collected = await cards.progress(ctx.guild, who.id) if cards is not None else None
            png = await asyncio.to_thread(
                art.wallet_card, look, theme, icon, ctx.guild.name, who.display_name, await self.avatar(who),
                w["balance"], place if w["balance"] > 0 else None, total, w["season_earned"],
                season_label(self.season(ctx.guild.id)), w["earned"],
                self.book.badges(ctx.guild.id, who.id)[:4], collected, wear, w.get("bank", 0),
                self.streak_of(ctx.guild.id, who.id),
                streak_multiplier(self.streak_of(ctx.guild.id, who.id)) if self.conf(ctx.guild.id).get("streaks", True)
                else 1.0)
        card = discord.Embed(colour=discord.Colour.from_rgb(*look.accent))
        card.set_author(name=f"{who.display_name}'s wallet")
        today = self.book.today(ctx.guild.id, who.id, self.day(ctx.guild.id))
        p = self.p(ctx)
        card.set_footer(text=f"{theme.amount(today)} earned today  ·  {p}shop  ·  {p}richest")
        await self.picture(ctx, png, "wallet.png", card)

    @commands.hybrid_command(name="give", with_app_command=False, aliases=["pay", "send"],
                             description="Send someone money")
    async def give(self, ctx: commands.Context, member: discord.Member, amount: str) -> None:
        if not await self.guard(ctx):
            return
        theme = self.theme(ctx.guild.id)
        if member.bot or member.id == ctx.author.id:
            await ctx.reply(embed=problem("Pick someone else", "You can send money to other people, not bots or "
                                                               "yourself."))
            return
        have = self.wallet_of(ctx.guild.id, ctx.author.id)["balance"]
        value = parse_amount(amount, have)
        if value is None or value <= 0:
            await ctx.reply(embed=problem("How much?", f"`{self.p(ctx)}give @someone 250` (or `all`, `half`, `1.5k`)."))
            return
        left = self.book.transfer(ctx.guild.id, ctx.author.id, member.id, value,
                                  start=int(self.conf(ctx.guild.id).get("start") or 0))
        if left is None:
            await ctx.reply(embed=problem("Not enough", f"You have {theme.amount(have)}."))
            return
        await ctx.reply(embed=embed(f"{theme.icon} Sent", f"{ctx.author.mention} sent {member.mention} "
                                    f"**{theme.amount(value)}**.\n-# You have {theme.amount(left)} left.", OK),
                        allowed_mentions=discord.AllowedMentions(users=[member]))

    @commands.hybrid_command(name="richest", with_app_command=False, aliases=["rich", "baltop"],
                             description="Who has the most money, or earned the most this season")
    async def richest(self, ctx: commands.Context, which: str = "") -> None:
        if not await self.guard(ctx):
            return
        from . import money_art as art
        sid = self.season(ctx.guild.id)
        by_season = which.lower() in ("season", "s", "month", "earned")
        rows = self.book.top(ctx.guild.id, 10, season=sid if by_season else None)
        theme = self.theme(ctx.guild.id)
        if not rows:
            await ctx.reply(embed=embed(f"{theme.icon} Nobody's earned anything yet",
                                        "People earn by chatting, hanging out in voice, helping newcomers and more."))
            return
        async with ctx.typing():
            look, theme, icon = await self.kit(ctx.guild)
            shown = []
            wardrobe = self.bot.get_cog("MoneyWardrobe")
            for i, (uid, value) in enumerate(rows):
                member = ctx.guild.get_member(uid)
                name = getattr(member, "display_name", None) or "Someone who left"
                frame = wardrobe.frame_of(ctx.guild, uid) if wardrobe is not None and i < 3 else None
                shown.append((name, value, await self.avatar(member) if i < 3 else None, frame))
            title = f"Top earners · {season_label(sid)}" if by_season else "Richest"
            png = await asyncio.to_thread(art.leaderboard, look, theme, icon, ctx.guild.name, title, shown)
        card = discord.Embed(colour=discord.Colour.from_rgb(*look.accent))
        card.set_author(name=title)
        card.description = "\n".join(f"`{i:>2}.` <@{uid}> · {theme.amount(v)}" for i, (uid, v) in enumerate(rows, 1))
        card.set_footer(text=f"{self.p(ctx)}richest {'' if by_season else 'season'}".strip()
                        + ("  ·  the richest right now" if by_season else "  ·  this season's top earners"))
        await self.picture(ctx, png, "richest.png", card)

    @commands.hybrid_command(name="season", with_app_command=False, aliases=["seasons"],
                             description="This season's top earners, when it ends and last season's podium")
    async def season_cmd(self, ctx: commands.Context) -> None:
        if not await self.guard(ctx):
            return
        conf, theme = self.conf(ctx.guild.id), self.theme(ctx.guild.id)
        if conf.get("season") == "off":
            await ctx.reply(embed=embed("No seasons here", "This server's money never resets. Admins can turn "
                                        "seasons on on the dashboard."))
            return
        now = self.local_now(ctx.guild.id)
        sid = self.season(ctx.guild.id)
        end = season_end(now, conf.get("season") or "month")
        lines = [f"**{season_label(sid)}** ends <t:{int(end.timestamp())}:R>."]
        top = self.book.top(ctx.guild.id, 5, season=sid)
        if top:
            lines.append("\n".join(f"`{i}.` <@{uid}> · {theme.amount(v)}" for i, (uid, v) in enumerate(top, 1)))
        else:
            lines.append("Nobody's earned anything this season yet.")
        past = self.bot.storage._read(
            "SELECT season, user_id, place FROM money_badges WHERE guild_id = ? ORDER BY season DESC, place LIMIT 3",
            (ctx.guild.id,))
        if past:
            lines.append(f"\n**Last season ({season_label(past[0][0])})**\n"
                         + " · ".join(f"{PLACES[pl]} <@{u}>" for s, u, pl in past if s == past[0][0]))
        lines.append("\n-# The top three earners keep a badge. "
                     + ("Money resets when a season ends." if conf.get("reset", True) else "Balances carry over."))
        await ctx.reply(embed=embed("🏁 Season", "\n".join(lines)), allowed_mentions=discord.AllowedMentions.none())

    # admin

    @commands.group(name="economy", aliases=["eco"], invoke_without_command=True, case_insensitive=True,
                    help="Admins: the economy's name, look and money")
    @commands.guild_only()
    @moderator("manage_guild")
    async def economy(self, ctx: commands.Context) -> None:
        conf, theme, p = self.conf(ctx.guild.id), self.theme(ctx.guild.id), self.p(ctx)
        totals = self.book.totals(ctx.guild.id)
        lines = [f"**Money:** {theme.icon} {theme.singular} / {theme.plural}",
                 f"**Shop:** {theme.shop}",
                 f"**Look:** {STYLE_NAMES.get(theme.style, theme.style)}"
                 + (f", #{conf['accent']:06x}" if isinstance(conf.get("accent"), int) else ", colours from the icon"),
                 f"**Seasons:** {SEASONS.get(conf.get('season'), 'Every month')}"
                 + (", money resets" if conf.get("reset", True) and conf.get("season") != "off" else ""),
                 f"**In wallets:** {theme.amount(totals['money'])} across {totals['wallets']:,} people",
                 "", f"`{p}economy suggest` SYKE picks a theme for this server",
                 f"`{p}economy name <singular> [| plural]` · `{p}economy icon <emoji>` · `{p}economy shop <name>`",
                 f"`{p}economy style <{'|'.join(STYLES)}|auto>` · `{p}economy colour <#hex|auto>`",
                 f"`{p}economy add @member <amount>` · `{p}economy remove @member <amount>` · `{p}economy reset`",
                 "-# Earning, seasons, perks and items are on the dashboard too."]
        await ctx.reply(embed=embed(f"{theme.icon} Economy", "\n".join(lines)))

    def save(self, guild_id: int, **changes) -> None:
        self.bot.storage.update_config(guild_id, CONFIG, **changes)
        self._looks.pop(guild_id, None)

    @economy.command(name="suggest", aliases=["theme", "idea"], help="SYKE suggests a theme for this server")
    @moderator("manage_guild")
    async def eco_suggest(self, ctx: commands.Context) -> None:
        async with ctx.typing():
            ideas = offline_themes(ctx.guild)
            first = await ai_theme(self.bot.settings, ctx.guild)
            if first:
                ideas.insert(0, first)
        view = SuggestView(self, ctx, ideas)
        await view.send()

    @economy.command(name="name", help="The currency's name: <singular> [| plural]")
    @moderator("manage_guild")
    async def eco_name(self, ctx: commands.Context, *, names: str) -> None:
        one, _, many = names.partition("|")
        one, many = clean_name(one), clean_name(many) or plural_of(clean_name(one))
        if not one:
            await ctx.reply(embed=problem("Pick a name", f"`{self.p(ctx)}economy name Petal | Petals`"))
            return
        self.save(ctx.guild.id, singular=one, plural=many)
        await ctx.reply(embed=embed("Named", f"Money here is now **{one}** (plural **{many}**).", OK))

    @economy.command(name="icon", help="The currency's icon: an emoji, ideally one of this server's")
    @moderator("manage_guild")
    async def eco_icon(self, ctx: commands.Context, emoji: str) -> None:
        from .rolemenus import parse_emoji
        value, error = parse_emoji(emoji, ctx.guild)
        if error or not value:
            await ctx.reply(embed=problem("That's not an emoji I can use", error or "Try one of this server's emojis."))
            return
        self.save(ctx.guild.id, icon=str(value))
        await ctx.reply(embed=embed("Icon set", f"{value} is the money's icon now.", OK))

    @economy.command(name="shop", aliases=["shopname"], help="The shop's name")
    @moderator("manage_guild")
    async def eco_shop(self, ctx: commands.Context, *, name: str) -> None:
        name = clean_name(name, 40)
        if not name:
            await ctx.reply(embed=problem("Pick a name", f"`{self.p(ctx)}economy shop The Konbini`"))
            return
        self.save(ctx.guild.id, shop=name)
        await ctx.reply(embed=embed("Shop renamed", f"The shop is **{name}** now.", OK))

    @economy.command(name="style", aliases=["look"], help="How the pictures look")
    @moderator("manage_guild")
    async def eco_style(self, ctx: commands.Context, style: str) -> None:
        style = style.lower().strip()
        if style not in STYLES and style != "auto":
            await ctx.reply(embed=problem("Which style?", ", ".join(f"`{s}`" for s in (*STYLES, "auto"))))
            return
        self.save(ctx.guild.id, style=style)
        await ctx.reply(embed=embed("Style set", f"The pictures are **{STYLE_NAMES[style]}** now. "
                                    f"See it with `{self.p(ctx)}bal`.", OK))

    @economy.command(name="colour", aliases=["color", "accent"], help="The pictures' accent colour, or auto")
    @moderator("manage_guild")
    async def eco_colour(self, ctx: commands.Context, value: str) -> None:
        value = value.strip().lower()
        if value in ("auto", "icon", "reset"):
            self.save(ctx.guild.id, accent=None)
            await ctx.reply(embed=embed("Colours from the icon", "The pictures take their colour from the server icon.",
                                        OK))
            return
        m = re.fullmatch(r"#?([0-9a-f]{6})", value)
        if not m:
            await ctx.reply(embed=problem("Which colour?", f"`{self.p(ctx)}economy colour #ff7ab6` or `auto`."))
            return
        self.save(ctx.guild.id, accent=int(m.group(1), 16))
        await ctx.reply(embed=embed("Colour set", f"The pictures use #{m.group(1)} now.",
                                    discord.Colour(int(m.group(1), 16))))

    @economy.command(name="add", aliases=["give"], help="Give someone money from the server")
    @moderator("manage_guild")
    async def eco_add(self, ctx: commands.Context, member: discord.Member, amount: str) -> None:
        value = parse_amount(amount)
        if value is None:
            await ctx.reply(embed=problem("How much?", f"`{self.p(ctx)}economy add @someone 500`"))
            return
        theme = self.theme(ctx.guild.id)
        bal = self.book.credit(ctx.guild.id, member.id, value, "admin", f"added by {ctx.author.id}", earned=False,
                               start=int(self.conf(ctx.guild.id).get("start") or 0))
        await ctx.reply(embed=embed("Added", f"{member.mention} got **{theme.amount(value)}**. "
                                    f"They have {theme.amount(bal)}.", OK), allowed_mentions=discord.AllowedMentions.none())

    @economy.command(name="remove", aliases=["take"], help="Take money from someone")
    @moderator("manage_guild")
    async def eco_remove(self, ctx: commands.Context, member: discord.Member, amount: str) -> None:
        have = self.wallet_of(ctx.guild.id, member.id)["balance"]
        value = parse_amount(amount, have)
        theme = self.theme(ctx.guild.id)
        if value is None:
            await ctx.reply(embed=problem("How much?", f"`{self.p(ctx)}economy remove @someone 500` (or `all`)"))
            return
        value = min(value, have)
        left = self.spend(ctx.guild.id, member.id, value, "admin", f"removed by {ctx.author.id}") if value else have
        await ctx.reply(embed=embed("Removed", f"Took **{theme.amount(value)}** from {member.mention}. They have "
                                    f"{theme.amount(left if left is not None else have)}.", WARN),
                        allowed_mentions=discord.AllowedMentions.none())

    @economy.command(name="reset", aliases=["wipe"], help="Delete every wallet in this server")
    @moderator("manage_guild")
    async def eco_reset(self, ctx: commands.Context) -> None:
        theme = self.theme(ctx.guild.id)
        totals = self.book.totals(ctx.guild.id)

        async def go(interaction: discord.Interaction) -> None:
            if interaction.user.id != ctx.author.id:
                await interaction.response.send_message("Only the admin who asked can confirm.", ephemeral=True)
                return
            n = self.book.wipe(ctx.guild.id)
            await interaction.response.edit_message(view=result_card(embed(
                "Wallets reset", f"{n:,} wallets are gone. Everyone starts again with "
                f"{theme.amount(int(self.conf(ctx.guild.id).get('start') or 0))}.", WARN)))

        async def keep(interaction: discord.Interaction) -> None:
            if interaction.user.id != ctx.author.id:
                await interaction.response.send_message("Only the admin who asked can answer.", ephemeral=True)
                return
            await interaction.response.edit_message(view=result_card(embed("Nothing changed", "Every wallet is still "
                                                                           "there.")))

        card = embed("Reset every wallet?", f"{totals['wallets']:,} people hold {theme.amount(totals['money'])}. "
                     "Their wallets go for good; cards, badges and perks stay.", WARN)
        await ctx.reply(view=CardView(timeout=60).show(card, button("Reset wallets", discord.ButtonStyle.danger, go),
                                                       button("Keep them", discord.ButtonStyle.secondary, keep)))


class SuggestView(CardView):
    """SYKE's theme ideas, one at a time with a preview picture: Use this, Another idea, Cancel."""

    def __init__(self, cog: Money, ctx, ideas: list[dict]) -> None:
        super().__init__(timeout=300)
        self.cog, self.ctx, self.ideas, self.i = cog, ctx, ideas, 0
        self.message: discord.Message | None = None

    def idea(self) -> dict:
        return self.ideas[self.i % len(self.ideas)]

    async def render(self) -> tuple[discord.Embed, discord.File]:
        from . import money_art as art
        idea = self.idea()
        conf = {**self.cog.conf(self.ctx.guild.id), **{k: idea[k] for k in ("singular", "plural", "icon", "shop",
                                                                             "style")}}
        theme = Theme.of(conf)
        icon_img = None
        if theme.accent is None and getattr(self.ctx.guild, "icon", None) is not None:
            icon_img = await self.cog.image(self.ctx.guild.icon.replace(size=128, static_format="png").url)
        look = await asyncio.to_thread(art.make_look, theme.style, theme.accent, icon_img)
        png = await asyncio.to_thread(art.wallet_card, look, theme, await self.cog.emoji_image(theme.icon),
                                      self.ctx.guild.name, self.ctx.author.display_name,
                                      await self.cog.avatar(self.ctx.author), 1250, 1, 1, 340, "This season", 4200,
                                      [], None)
        card = embed(f"{theme.icon} {theme.plural} at {theme.shop}",
                     (idea.get("why") or "") + f"\n\nStyle: **{STYLE_NAMES.get(theme.style)}**. Idea {self.i % len(self.ideas) + 1} "
                     f"of {len(self.ideas)}.", discord.Colour.from_rgb(*look.accent))
        card.set_image(url="attachment://idea.png")
        return card, discord.File(io.BytesIO(png), filename="idea.png")

    def buttons(self):
        return (button("Use this", discord.ButtonStyle.success, self.use),
                button("Another idea", discord.ButtonStyle.secondary, self.another),
                button("Cancel", discord.ButtonStyle.secondary, self.cancel))

    async def send(self) -> None:
        card, file = await self.render()
        self.show(card, *self.buttons(), image_first=True)
        self.message = await self.ctx.reply(view=self, file=file)

    async def mine(self, interaction) -> bool:
        if interaction.user.id != self.ctx.author.id:
            await interaction.response.send_message("Only the admin who asked can pick.", ephemeral=True)
            return False
        return True

    async def use(self, interaction: discord.Interaction) -> None:
        if not await self.mine(interaction):
            return
        idea = self.idea()
        self.cog.save(self.ctx.guild.id, **{k: idea[k] for k in ("singular", "plural", "icon", "shop", "style")})
        theme = self.cog.theme(self.ctx.guild.id)
        self.stop()
        await interaction.response.edit_message(view=result_card(embed(
            f"{theme.icon} Done", f"Money here is **{theme.plural}** and the shop is **{theme.shop}**. "
            f"Change any part with `{self.cog.p(self.ctx)}economy` or on the dashboard.", OK)), attachments=[])

    async def another(self, interaction: discord.Interaction) -> None:
        if not await self.mine(interaction):
            return
        await interaction.response.defer()
        self.i += 1
        card, file = await self.render()
        self.show(card, *self.buttons(), image_first=True)
        with contextlib.suppress(discord.HTTPException):
            await interaction.edit_original_response(view=self, attachments=[file])

    async def cancel(self, interaction: discord.Interaction) -> None:
        if not await self.mine(interaction):
            return
        self.stop()
        await interaction.response.edit_message(view=result_card(embed("Kept as it was", "Nothing changed.")),
                                                attachments=[])
