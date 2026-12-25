"""Per-server settings in SQLite, plus the stored message corpus.

The corpus holds messages from watched channels (and anything `collect`/`scanme` read). It feeds
mimic and yap, and, for rows with timestamps, profiles too. Opted-out members' rows are deleted.
"""

from __future__ import annotations

import json
import re
import secrets
import sqlite3
import threading
import time
from pathlib import Path

CARD_TTL_SECONDS = 30 * 24 * 3600
CORPUS_CHUNK = 500
CORPUS_EXTRA_COLUMNS = (
    ("created_at", "REAL"),
    ("author_name", "TEXT NOT NULL DEFAULT ''"),
    ("laugh_reactions", "INTEGER NOT NULL DEFAULT 0"),
    ("total_reactions", "INTEGER NOT NULL DEFAULT 0"),
    ("reply_to", "INTEGER NOT NULL DEFAULT 0"),     # author the message replied to (0 = not a reply / unknown)
    ("search_text", "TEXT"),                         # content + embed text + filenames, for dashboard search only
)
# Timers added to econ_wallets after it first shipped (migrated in on startup).
WALLET_EXTRA_COLUMNS = (
    ("rob_at", "REAL NOT NULL DEFAULT 0"),
    ("crime_at", "REAL NOT NULL DEFAULT 0"),
    ("heist_at", "REAL NOT NULL DEFAULT 0"),
    ("jail_until", "REAL NOT NULL DEFAULT 0"),
    ("week_at", "REAL NOT NULL DEFAULT 0"),
    ("week_streak", "INTEGER NOT NULL DEFAULT 0"),
    ("job_at", "REAL NOT NULL DEFAULT 0"),
    ("job_shifts", "INTEGER NOT NULL DEFAULT 0"),
    ("career_xp", "INTEGER NOT NULL DEFAULT 0"),      # SYKE Inc. performance points: your title on the ladder
    ("review_at", "REAL NOT NULL DEFAULT 0"),
    ("review_xp", "INTEGER NOT NULL DEFAULT 0"),      # career_xp and job_shifts at the last performance review
    ("review_shifts", "INTEGER NOT NULL DEFAULT 0"),
    ("month_xp", "INTEGER NOT NULL DEFAULT 0"),       # points this month (Employee of the Month)
    ("month_tag", "INTEGER NOT NULL DEFAULT 0"),      # which month month_xp is for, e.g. 202612
)
# (message_id, channel_id, author_id, content[, created_at, author_name, laugh_reactions, total_reactions])
CorpusRow = tuple

SCHEMA = """
CREATE TABLE IF NOT EXISTS tracked_channels (
    guild_id   INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    PRIMARY KEY (guild_id, channel_id)
);
CREATE TABLE IF NOT EXISTS optouts (
    guild_id INTEGER NOT NULL,
    user_id  INTEGER NOT NULL,
    PRIMARY KEY (guild_id, user_id)
);
CREATE TABLE IF NOT EXISTS guild_settings (
    guild_id INTEGER PRIMARY KEY,
    timezone TEXT
);
-- Messages from blacklisted users. Kept out of `corpus` (which feeds SYKE's yaps, Wrapped and profiles) so he
-- never reads them, but searchable from the owner dashboard. Only the search view reads this table.
CREATE TABLE IF NOT EXISTS blacklisted_messages (
    guild_id    INTEGER NOT NULL,
    message_id  INTEGER NOT NULL,
    channel_id  INTEGER NOT NULL,
    author_id   INTEGER NOT NULL,
    author_name TEXT NOT NULL DEFAULT '',
    content     TEXT NOT NULL,
    created_at  REAL,
    PRIMARY KEY (guild_id, message_id)
);
CREATE INDEX IF NOT EXISTS blacklisted_messages_guild ON blacklisted_messages (guild_id);
-- Messages that never enter `corpus` (bot logs/embeds, caption-less media) but should still be searchable from
-- the dashboard. SYKE never reads this table; only the search view does.
CREATE TABLE IF NOT EXISTS searchable_extra (
    guild_id    INTEGER NOT NULL,
    message_id  INTEGER NOT NULL,
    channel_id  INTEGER NOT NULL,
    author_id   INTEGER NOT NULL,
    author_name TEXT NOT NULL DEFAULT '',
    content     TEXT NOT NULL DEFAULT '',
    search_text TEXT NOT NULL,
    created_at  REAL,
    PRIMARY KEY (guild_id, message_id)
);
CREATE INDEX IF NOT EXISTS searchable_extra_guild ON searchable_extra (guild_id);
CREATE TABLE IF NOT EXISTS corpus (
    guild_id   INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    author_id  INTEGER NOT NULL,
    content    TEXT NOT NULL,
    PRIMARY KEY (guild_id, message_id)
);
CREATE INDEX IF NOT EXISTS corpus_author ON corpus (guild_id, author_id);
CREATE TABLE IF NOT EXISTS message_labels (
    guild_id   INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    traits     TEXT NOT NULL,
    PRIMARY KEY (guild_id, message_id)
);
CREATE TABLE IF NOT EXISTS profile_cards (
    message_id INTEGER PRIMARY KEY,
    owner_id   INTEGER NOT NULL,
    pages      TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS yap_channels (
    guild_id   INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    PRIMARY KEY (guild_id, channel_id)
);
CREATE TABLE IF NOT EXISTS expressions (
    guild_id      INTEGER NOT NULL,
    kind          TEXT NOT NULL,
    expression_id INTEGER NOT NULL,
    name          TEXT NOT NULL,
    added_by      INTEGER NOT NULL,
    created_at    REAL NOT NULL,
    PRIMARY KEY (guild_id, kind, expression_id)
);
CREATE TABLE IF NOT EXISTS joins (
    guild_id     INTEGER NOT NULL,
    user_id      INTEGER NOT NULL,
    inviter_id   INTEGER,
    inviter_name TEXT NOT NULL DEFAULT '',
    code         TEXT NOT NULL DEFAULT '',
    kind         TEXT NOT NULL,
    joined_at    REAL NOT NULL,
    PRIMARY KEY (guild_id, user_id)
);
CREATE TABLE IF NOT EXISTS verification (
    guild_id         INTEGER PRIMARY KEY,
    role_id          INTEGER,
    remove_role_id   INTEGER,
    channel_id       INTEGER,
    text             TEXT,
    panel_channel_id INTEGER,
    panel_message_id INTEGER
);
CREATE TABLE IF NOT EXISTS restrictions (
    guild_id     INTEGER NOT NULL,
    user_id      INTEGER NOT NULL,
    kind         TEXT NOT NULL,
    expires_at   REAL,
    reason       TEXT NOT NULL DEFAULT '',
    moderator_id INTEGER NOT NULL,
    created_at   REAL NOT NULL,
    PRIMARY KEY (guild_id, user_id, kind)
);
CREATE TABLE IF NOT EXISTS restrict_roles (
    guild_id INTEGER NOT NULL,
    kind     TEXT NOT NULL,
    role_id  INTEGER NOT NULL,
    PRIMARY KEY (guild_id, kind)
);
CREATE TABLE IF NOT EXISTS mod_cases (
    guild_id     INTEGER NOT NULL,
    number       INTEGER NOT NULL,
    user_id      INTEGER NOT NULL,
    moderator_id INTEGER NOT NULL,
    action       TEXT NOT NULL,
    reason       TEXT NOT NULL DEFAULT '',
    duration     REAL,
    created_at   REAL NOT NULL,
    PRIMARY KEY (guild_id, number)
);
CREATE INDEX IF NOT EXISTS mod_cases_user ON mod_cases (guild_id, user_id);
CREATE TABLE IF NOT EXISTS guild_kv (
    guild_id INTEGER NOT NULL,
    key      TEXT NOT NULL,
    value    TEXT NOT NULL,
    PRIMARY KEY (guild_id, key)
);
CREATE TABLE IF NOT EXISTS guess_scores (
    guild_id INTEGER NOT NULL,
    user_id  INTEGER NOT NULL,
    points   INTEGER NOT NULL DEFAULT 0,
    played   INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (guild_id, user_id)
);
CREATE TABLE IF NOT EXISTS locked_channels (
    guild_id   INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    previous   TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (guild_id, channel_id)
);
CREATE TABLE IF NOT EXISTS temp_bans (
    guild_id     INTEGER NOT NULL,
    user_id      INTEGER NOT NULL,
    unban_at     REAL NOT NULL,
    reason       TEXT NOT NULL DEFAULT '',
    moderator_id INTEGER NOT NULL,
    PRIMARY KEY (guild_id, user_id)
);
CREATE TABLE IF NOT EXISTS effects (
    guild_id     INTEGER NOT NULL,
    user_id      INTEGER NOT NULL,
    effect       TEXT NOT NULL,
    moderator_id INTEGER NOT NULL DEFAULT 0,
    created_at   REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (guild_id, user_id)
);
CREATE TABLE IF NOT EXISTS music_plays (
    guild_id   INTEGER NOT NULL,
    played_at  REAL NOT NULL,
    title      TEXT NOT NULL,
    url        TEXT NOT NULL DEFAULT '',
    requester  INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS music_plays_time ON music_plays (guild_id, played_at);
CREATE TABLE IF NOT EXISTS econ_wallets (
    guild_id  INTEGER NOT NULL,
    user_id   INTEGER NOT NULL,
    cash      INTEGER NOT NULL DEFAULT 0,
    chips     INTEGER NOT NULL DEFAULT 0,
    bank      INTEGER NOT NULL DEFAULT 0,
    streak    INTEGER NOT NULL DEFAULT 0,
    daily_at  REAL NOT NULL DEFAULT 0,
    work_at   REAL NOT NULL DEFAULT 0,
    hustle_at REAL NOT NULL DEFAULT 0,
    seen      INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (guild_id, user_id)
);
CREATE TABLE IF NOT EXISTS econ_items (
    guild_id INTEGER NOT NULL,
    user_id  INTEGER NOT NULL,
    item     TEXT NOT NULL,
    qty      INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (guild_id, user_id, item)
);
CREATE TABLE IF NOT EXISTS econ_buffs (
    guild_id INTEGER NOT NULL,
    user_id  INTEGER NOT NULL,
    buff     TEXT NOT NULL,
    until    REAL NOT NULL,
    PRIMARY KEY (guild_id, user_id, buff)
);
CREATE TABLE IF NOT EXISTS econ_shops (
    guild_id     INTEGER NOT NULL,
    shop         TEXT NOT NULL,
    owner_id     INTEGER NOT NULL,
    level        INTEGER NOT NULL DEFAULT 1,
    invested     INTEGER NOT NULL DEFAULT 0,
    register     INTEGER NOT NULL DEFAULT 0,
    collected_at REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (guild_id, shop)
);
CREATE TABLE IF NOT EXISTS persona_bonds (
    guild_id   INTEGER NOT NULL,
    user_id    INTEGER NOT NULL,
    score      REAL NOT NULL DEFAULT 0,
    updated    REAL NOT NULL DEFAULT 0,
    insults    INTEGER NOT NULL DEFAULT 0,
    kindness   INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (guild_id, user_id)
);
CREATE TABLE IF NOT EXISTS persona_events (
    guild_id   INTEGER NOT NULL,
    user_id    INTEGER NOT NULL,
    kind       TEXT NOT NULL,
    weight     REAL NOT NULL DEFAULT 1,
    note       TEXT NOT NULL DEFAULT '',
    at         REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS persona_events_user ON persona_events (guild_id, user_id, at);
CREATE INDEX IF NOT EXISTS persona_events_time ON persona_events (guild_id, at);
CREATE TABLE IF NOT EXISTS persona_mood (
    guild_id   INTEGER PRIMARY KEY,
    mood       REAL NOT NULL DEFAULT 0,
    updated    REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS persona_promises (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id   INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    user_id    INTEGER NOT NULL,
    message_id INTEGER NOT NULL DEFAULT 0,
    text       TEXT NOT NULL,
    made_at    REAL NOT NULL,
    due        REAL NOT NULL,
    status     TEXT NOT NULL DEFAULT 'open'
);
CREATE INDEX IF NOT EXISTS persona_promises_user ON persona_promises (guild_id, user_id, status);
CREATE TABLE IF NOT EXISTS polls (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id   INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL DEFAULT 0,
    author_id  INTEGER NOT NULL,
    question   TEXT NOT NULL,
    options    TEXT NOT NULL,
    anonymous  INTEGER NOT NULL DEFAULT 0,
    multi      INTEGER NOT NULL DEFAULT 0,
    blind      INTEGER NOT NULL DEFAULT 0,
    style      TEXT NOT NULL DEFAULT 'buttons',
    created    REAL NOT NULL,
    ends_at    REAL,
    closed     INTEGER NOT NULL DEFAULT 0,
    prediction TEXT NOT NULL DEFAULT '',
    predicted  INTEGER NOT NULL DEFAULT -1
);
CREATE INDEX IF NOT EXISTS polls_open ON polls (closed, ends_at);
CREATE TABLE IF NOT EXISTS poll_votes (
    poll_id    INTEGER NOT NULL,
    user_id    INTEGER NOT NULL,
    option     INTEGER NOT NULL,
    at         REAL NOT NULL,
    PRIMARY KEY (poll_id, user_id, option)
);
CREATE TABLE IF NOT EXISTS questions (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id   INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL DEFAULT 0,
    author_id  INTEGER NOT NULL,
    question   TEXT NOT NULL,
    kind       TEXT NOT NULL DEFAULT 'names',
    created    REAL NOT NULL,
    ends_at    REAL,
    closed     INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS questions_open ON questions (closed, ends_at);
CREATE TABLE IF NOT EXISTS question_answers (
    question_id INTEGER NOT NULL,
    user_id     INTEGER NOT NULL,
    answer      TEXT NOT NULL,
    at          REAL NOT NULL,
    PRIMARY KEY (question_id, user_id)
);
CREATE TABLE IF NOT EXISTS liked_songs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL,
    song_key   TEXT NOT NULL,
    title      TEXT NOT NULL,
    url        TEXT NOT NULL DEFAULT '',
    query      TEXT NOT NULL DEFAULT '',
    uploader   TEXT NOT NULL DEFAULT '',
    duration   REAL,
    thumbnail  TEXT NOT NULL DEFAULT '',
    source     TEXT NOT NULL DEFAULT '',
    origin     TEXT NOT NULL DEFAULT '',
    position   REAL NOT NULL,
    added_at   REAL NOT NULL,
    UNIQUE (user_id, song_key)
);
CREATE INDEX IF NOT EXISTS liked_songs_user ON liked_songs (user_id, position);
CREATE TABLE IF NOT EXISTS rivalries (
    guild_id   INTEGER NOT NULL,
    a_id       INTEGER NOT NULL,
    b_id       INTEGER NOT NULL,
    rounds     INTEGER NOT NULL DEFAULT 0,
    a_wins     INTEGER NOT NULL DEFAULT 0,
    b_wins     INTEGER NOT NULL DEFAULT 0,
    heat       REAL NOT NULL DEFAULT 0,
    topic      TEXT NOT NULL DEFAULT '',
    channel_id INTEGER NOT NULL DEFAULT 0,
    started    REAL NOT NULL,
    last_at    REAL NOT NULL,
    round_winner INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (guild_id, a_id, b_id)
);
CREATE TABLE IF NOT EXISTS rivalry_rounds (
    guild_id   INTEGER NOT NULL,
    a_id       INTEGER NOT NULL,
    b_id       INTEGER NOT NULL,
    at         REAL NOT NULL,
    winner     INTEGER NOT NULL DEFAULT 0,
    topic      TEXT NOT NULL DEFAULT '',
    heat       INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS rivalry_rounds_pair ON rivalry_rounds (guild_id, a_id, b_id, at);
CREATE TABLE IF NOT EXISTS achievements (
    guild_id    INTEGER NOT NULL,
    user_id     INTEGER NOT NULL,
    badge       TEXT NOT NULL,
    unlocked_at REAL NOT NULL,
    PRIMARY KEY (guild_id, user_id, badge)
);
CREATE TABLE IF NOT EXISTS achievement_counts (
    guild_id INTEGER NOT NULL,
    user_id  INTEGER NOT NULL,
    counter  TEXT NOT NULL,
    value    REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (guild_id, user_id, counter)
);
CREATE TABLE IF NOT EXISTS dm_contacts (
    user_id   INTEGER PRIMARY KEY,
    name      TEXT NOT NULL DEFAULT '',
    first_at  REAL NOT NULL,
    last_at   REAL NOT NULL,
    messages  INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS isolations (
    guild_id     INTEGER NOT NULL,
    user_id      INTEGER NOT NULL,
    roles        TEXT NOT NULL DEFAULT '[]',   -- role ids taken away, given back on release
    expires_at   REAL,
    reason       TEXT NOT NULL DEFAULT '',
    moderator_id INTEGER NOT NULL DEFAULT 0,
    created_at   REAL NOT NULL,
    PRIMARY KEY (guild_id, user_id)
);
CREATE TABLE IF NOT EXISTS levels (
    guild_id  INTEGER NOT NULL,
    user_id   INTEGER NOT NULL,
    xp        INTEGER NOT NULL DEFAULT 0,
    messages  INTEGER NOT NULL DEFAULT 0,
    last_at   REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (guild_id, user_id)
);
CREATE INDEX IF NOT EXISTS levels_rank ON levels (guild_id, xp DESC);
CREATE TABLE IF NOT EXISTS giveaways (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id      INTEGER NOT NULL,
    channel_id    INTEGER NOT NULL,
    message_id    INTEGER NOT NULL DEFAULT 0,
    host_id       INTEGER NOT NULL DEFAULT 0,
    prize         TEXT NOT NULL,
    details       TEXT NOT NULL DEFAULT '',
    winners       INTEGER NOT NULL DEFAULT 1,
    required_role INTEGER,
    ends_at       REAL NOT NULL,
    ended         INTEGER NOT NULL DEFAULT 0,        -- 0 running, 1 ended, 2 cancelled
    winner_ids    TEXT NOT NULL DEFAULT '',
    created_at    REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS giveaways_due ON giveaways (ended, ends_at);
CREATE TABLE IF NOT EXISTS giveaway_entries (
    giveaway_id INTEGER NOT NULL,
    user_id     INTEGER NOT NULL,
    PRIMARY KEY (giveaway_id, user_id)
);
CREATE TABLE IF NOT EXISTS ticket_history (
    guild_id         INTEGER NOT NULL,
    number           INTEGER NOT NULL,
    kind             TEXT NOT NULL DEFAULT 'support',
    opener_id        INTEGER NOT NULL DEFAULT 0,
    opened_at        REAL NOT NULL DEFAULT 0,
    closed_at        REAL NOT NULL DEFAULT 0,
    first_response   REAL,                          -- seconds until staff first answered
    responder_id     INTEGER,
    claimed_by       INTEGER,
    closed_by        INTEGER,
    messages         INTEGER NOT NULL DEFAULT 0,
    rating           INTEGER,
    comment          TEXT NOT NULL DEFAULT '',
    transcript_id    TEXT,
    PRIMARY KEY (guild_id, number)
);
CREATE INDEX IF NOT EXISTS ticket_history_closed ON ticket_history (guild_id, closed_at);
CREATE TABLE IF NOT EXISTS daily_stats (
    guild_id INTEGER NOT NULL,
    day      TEXT NOT NULL,                         -- YYYY-MM-DD, UTC
    metric   TEXT NOT NULL,                         -- msg (key channel), hour (key 0-23), user, join, leave, ...
    key      TEXT NOT NULL DEFAULT '',
    value    INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (guild_id, day, metric, key)
);
CREATE TABLE IF NOT EXISTS marriages (               -- !marry: one marriage per person in each server
    guild_id INTEGER NOT NULL,
    a        INTEGER NOT NULL,                      -- the smaller user id
    b        INTEGER NOT NULL,
    ring     TEXT NOT NULL DEFAULT 'paper',
    since    REAL NOT NULL,
    PRIMARY KEY (guild_id, a)
);
CREATE UNIQUE INDEX IF NOT EXISTS marriages_b ON marriages (guild_id, b);
CREATE TABLE IF NOT EXISTS love_gifts (
    guild_id INTEGER NOT NULL,
    giver    INTEGER NOT NULL,
    receiver INTEGER NOT NULL,
    gift     TEXT NOT NULL,
    at       REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS love_gifts_receiver ON love_gifts (guild_id, receiver);
CREATE TABLE IF NOT EXISTS media (                  -- pictures uploaded in the dashboard's embed studio
    id       TEXT PRIMARY KEY,
    guild_id INTEGER NOT NULL,
    kind     TEXT NOT NULL,                         -- png, jpg, gif or webp
    size     INTEGER NOT NULL,
    width    INTEGER NOT NULL DEFAULT 0,
    height   INTEGER NOT NULL DEFAULT 0,
    name     TEXT NOT NULL DEFAULT '',
    uploader INTEGER NOT NULL DEFAULT 0,
    created  REAL NOT NULL,
    data     BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS media_guild ON media (guild_id, created);
CREATE TABLE IF NOT EXISTS ticket_transcripts (
    id         TEXT PRIMARY KEY,               -- random: the link is /transcripts/<id>, behind a Discord login
    guild_id   INTEGER NOT NULL,
    channel_id INTEGER NOT NULL DEFAULT 0,
    number     INTEGER NOT NULL DEFAULT 0,
    opener_id  INTEGER NOT NULL DEFAULT 0,
    name       TEXT NOT NULL DEFAULT '',
    messages   INTEGER NOT NULL DEFAULT 0,
    html       TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ticket_transcripts_guild ON ticket_transcripts (guild_id, created_at);
CREATE TABLE IF NOT EXISTS syke_memory (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id   INTEGER NOT NULL,
    user_id    INTEGER NOT NULL,
    kind       TEXT NOT NULL,              -- fact | bit | talk
    text       TEXT NOT NULL,
    followup   TEXT NOT NULL DEFAULT '',   -- for facts: what to ask later ("how'd the exam go")
    due        REAL NOT NULL DEFAULT 0,    -- when to ask it (0 = never)
    asked      INTEGER NOT NULL DEFAULT 0,
    created    REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS syke_memory_user ON syke_memory (guild_id, user_id, kind, created);
DELETE FROM syke_memory WHERE kind = 'adult';   -- no longer kept (DMs are never freaky)
CREATE TABLE IF NOT EXISTS persona_diary (
    guild_id   INTEGER NOT NULL,
    day        TEXT NOT NULL,
    text       TEXT NOT NULL,
    written    REAL NOT NULL,
    PRIMARY KEY (guild_id, day)
);
CREATE TABLE IF NOT EXISTS temp_roles (
    guild_id     INTEGER NOT NULL,
    user_id      INTEGER NOT NULL,
    role_id      INTEGER NOT NULL,
    until        REAL NOT NULL,
    moderator_id INTEGER NOT NULL DEFAULT 0,
    reason       TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (guild_id, user_id, role_id)
);
CREATE INDEX IF NOT EXISTS temp_roles_due ON temp_roles (until);
CREATE TABLE IF NOT EXISTS reminders (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL,
    guild_id   INTEGER NOT NULL DEFAULT 0,     -- 0 = set in DMs
    channel_id INTEGER NOT NULL DEFAULT 0,
    due        REAL NOT NULL,
    text       TEXT NOT NULL,
    jump       TEXT NOT NULL DEFAULT '',       -- link back to the message that set it
    created    REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS reminders_due ON reminders (due);
CREATE INDEX IF NOT EXISTS reminders_user ON reminders (user_id, due);
CREATE TABLE IF NOT EXISTS server_backups (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id   INTEGER NOT NULL,
    created    REAL NOT NULL,
    kind       TEXT NOT NULL DEFAULT 'manual',  -- manual | auto
    author_id  INTEGER NOT NULL DEFAULT 0,
    summary    TEXT NOT NULL DEFAULT '',
    data       TEXT NOT NULL                    -- JSON snapshot
);
CREATE INDEX IF NOT EXISTS server_backups_guild ON server_backups (guild_id, created);
CREATE TABLE IF NOT EXISTS lastfm_users (
    user_id    INTEGER PRIMARY KEY,
    username   TEXT NOT NULL,
    linked     REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS lastfm_guild_members (
    guild_id   INTEGER NOT NULL,
    user_id    INTEGER NOT NULL,
    PRIMARY KEY (guild_id, user_id)
);CREATE TABLE IF NOT EXISTS bot_updates (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    created    REAL NOT NULL,
    title      TEXT NOT NULL,
    body       TEXT NOT NULL,
    author_id  INTEGER NOT NULL DEFAULT 0,
    sent_to    INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS trivia_scores (
    guild_id   INTEGER NOT NULL,
    user_id    INTEGER NOT NULL,
    points     INTEGER NOT NULL DEFAULT 0,
    correct    INTEGER NOT NULL DEFAULT 0,
    answered   INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (guild_id, user_id)
);
"""


class Storage:
    def __init__(self, path: str) -> None:
        Path(path).expanduser().parent.mkdir(parents=True, exist_ok=True)
        self._path = path
        self._local = threading.local()
        # Writes take this lock; reads don't. Each thread has its own connection, and WAL mode lets
        # them read while another thread writes, so the bot's event loop never waits on a long
        # background write (a big scan) just to look up a prefix or a watched channel.
        self._lock = threading.Lock()
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.executescript(SCHEMA)
            columns = {row[1] for row in self._conn.execute("PRAGMA table_info(guild_settings)")}
            if "demo_mode" not in columns:
                self._conn.execute("ALTER TABLE guild_settings ADD COLUMN demo_mode INTEGER NOT NULL DEFAULT 0")
            if "prefix" not in columns:
                self._conn.execute("ALTER TABLE guild_settings ADD COLUMN prefix TEXT")
            if "modlog_channel" not in columns:
                self._conn.execute("ALTER TABLE guild_settings ADD COLUMN modlog_channel INTEGER")
            wallet_columns = {row[1] for row in self._conn.execute("PRAGMA table_info(econ_wallets)")}
            for column, kind in WALLET_EXTRA_COLUMNS:
                if column not in wallet_columns:
                    self._conn.execute(f"ALTER TABLE econ_wallets ADD COLUMN {column} {kind}")
            shop_columns = {row[1] for row in self._conn.execute("PRAGMA table_info(econ_shops)")}
            if "markup" not in shop_columns:   # THE STRIP 3.21: owners set their prices (-25%..+50%)
                self._conn.execute("ALTER TABLE econ_shops ADD COLUMN markup REAL NOT NULL DEFAULT 0")
            corpus_columns = {row[1] for row in self._conn.execute("PRAGMA table_info(corpus)")}
            for column, kind in CORPUS_EXTRA_COLUMNS:
                if column not in corpus_columns:
                    self._conn.execute(f"ALTER TABLE corpus ADD COLUMN {column} {kind}")
            # What the dashboard search reads: every stored message plus blacklisted users'. SYKE's own corpus
            # reads stay on `corpus` alone, so blacklisted users never reach his yaps, Wrapped or profiles.
            self._conn.execute("DROP VIEW IF EXISTS searchable_corpus")   # rebuilt to add search_text
            self._conn.execute(
                "CREATE VIEW searchable_corpus AS "
                "SELECT guild_id, message_id, channel_id, author_id, author_name, content, created_at, "
                "COALESCE(NULLIF(search_text, ''), content) AS search_text FROM corpus "
                "UNION ALL "
                "SELECT guild_id, message_id, channel_id, author_id, author_name, content, created_at, "
                "content AS search_text FROM blacklisted_messages "
                "UNION ALL "
                "SELECT guild_id, message_id, channel_id, author_id, author_name, content, created_at, "
                "COALESCE(NULLIF(search_text, ''), content) AS search_text FROM searchable_extra")
            self._conn.commit()

    @property
    def _conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self._path, check_same_thread=False, timeout=30)
            conn.execute("PRAGMA busy_timeout=30000")
            conn.execute("PRAGMA synchronous=NORMAL")
            self._local.conn = conn
        return conn

    def _write(self, sql: str, params: tuple) -> int:
        with self._lock:
            cur = self._conn.execute(sql, params)
            self._conn.commit()
            return cur.rowcount

    def _insert(self, sql: str, params: tuple) -> int:
        """Run an INSERT and return the new row's id."""
        with self._lock:
            cur = self._conn.execute(sql, params)
            self._conn.commit()
            return int(cur.lastrowid or 0)

    def _read(self, sql: str, params: tuple) -> list[tuple]:
        return self._conn.execute(sql, params).fetchall()

    def track(self, guild_id: int, channel_id: int) -> bool:
        return self._write(
            "INSERT OR IGNORE INTO tracked_channels VALUES (?, ?)", (guild_id, channel_id)
        ) > 0

    def untrack(self, guild_id: int, channel_id: int) -> bool:
        return self._write(
            "DELETE FROM tracked_channels WHERE guild_id = ? AND channel_id = ?",
            (guild_id, channel_id),
        ) > 0

    def tracked(self, guild_id: int) -> list[int]:
        rows = self._read("SELECT channel_id FROM tracked_channels WHERE guild_id = ?", (guild_id,))
        return [r[0] for r in rows]

    def tracked_counts(self) -> dict[int, int]:
        """Watched channels per guild."""
        return dict(self._read("SELECT guild_id, COUNT(*) FROM tracked_channels GROUP BY guild_id", ()))

    def tracked_total(self) -> int:
        return self._read("SELECT COUNT(*) FROM tracked_channels", ())[0][0]

    def corpus_total(self) -> int:
        return self._read("SELECT COUNT(*) FROM corpus", ())[0][0]

    def set_optout(self, guild_id: int, user_id: int, opted_out: bool) -> bool:
        if opted_out:
            self.forget(guild_id, user_id)
            self.forget_person(guild_id, user_id)
            return self._write("INSERT OR IGNORE INTO optouts VALUES (?, ?)", (guild_id, user_id)) > 0
        return self._write(
            "DELETE FROM optouts WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)
        ) > 0

    # Temp roles

    def add_temp_role(self, guild_id: int, user_id: int, role_id: int, until: float,
                      moderator_id: int = 0, reason: str = "") -> None:
        self._write("INSERT OR REPLACE INTO temp_roles VALUES (?, ?, ?, ?, ?, ?)",
                    (guild_id, user_id, role_id, until, moderator_id, reason))

    def remove_temp_role(self, guild_id: int, user_id: int, role_id: int) -> bool:
        return self._write("DELETE FROM temp_roles WHERE guild_id = ? AND user_id = ? AND role_id = ?",
                           (guild_id, user_id, role_id)) > 0

    def temp_roles(self, guild_id: int, user_id: int | None = None) -> list[tuple]:
        """`(user_id, role_id, until, moderator_id, reason)` soonest first."""
        if user_id is None:
            return self._read("SELECT user_id, role_id, until, moderator_id, reason FROM temp_roles "
                              "WHERE guild_id = ? ORDER BY until", (guild_id,))
        return self._read("SELECT user_id, role_id, until, moderator_id, reason FROM temp_roles "
                          "WHERE guild_id = ? AND user_id = ? ORDER BY until", (guild_id, user_id))

    def due_temp_roles(self, now: float) -> list[tuple]:
        """`(guild_id, user_id, role_id)` whose time is up."""
        return self._read("SELECT guild_id, user_id, role_id FROM temp_roles WHERE until <= ?", (now,))

    # Reminders

    def add_reminder(self, user_id: int, guild_id: int, channel_id: int, due: float, text: str,
                     jump: str = "", created: float = 0.0) -> int:
        return self._insert("INSERT INTO reminders (user_id, guild_id, channel_id, due, text, jump, created) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?)", (user_id, guild_id, channel_id, due, text, jump, created))

    def reminders_of(self, user_id: int) -> list[tuple]:
        """`(id, guild_id, channel_id, due, text, jump)` soonest first."""
        return self._read("SELECT id, guild_id, channel_id, due, text, jump FROM reminders WHERE user_id = ? "
                          "ORDER BY due", (user_id,))

    def cancel_reminder(self, user_id: int, reminder_id: int) -> bool:
        return self._write("DELETE FROM reminders WHERE id = ? AND user_id = ?", (reminder_id, user_id)) > 0

    def due_reminders(self, now: float) -> list[tuple]:
        """`(id, user_id, guild_id, channel_id, due, text, jump, created)` whose time is up."""
        return self._read("SELECT id, user_id, guild_id, channel_id, due, text, jump, created FROM reminders "
                          "WHERE due <= ? ORDER BY due LIMIT 50", (now,))

    def delete_reminder(self, reminder_id: int) -> None:
        self._write("DELETE FROM reminders WHERE id = ?", (reminder_id,))

    # Server backups

    def add_backup(self, guild_id: int, created: float, kind: str, author_id: int, summary: str, data: str) -> int:
        return self._insert("INSERT INTO server_backups (guild_id, created, kind, author_id, summary, data) "
                            "VALUES (?, ?, ?, ?, ?, ?)", (guild_id, created, kind, author_id, summary, data))

    def backups(self, guild_id: int) -> list[tuple]:
        """`(id, created, kind, author_id, summary)` newest first."""
        return self._read("SELECT id, created, kind, author_id, summary FROM server_backups WHERE guild_id = ? "
                          "ORDER BY created DESC", (guild_id,))

    def backup_data(self, guild_id: int, backup_id: int) -> str | None:
        rows = self._read("SELECT data FROM server_backups WHERE guild_id = ? AND id = ?", (guild_id, backup_id))
        return rows[0][0] if rows else None

    def delete_backup(self, guild_id: int, backup_id: int) -> bool:
        return self._write("DELETE FROM server_backups WHERE guild_id = ? AND id = ?", (guild_id, backup_id)) > 0

    def prune_backups(self, guild_id: int, kind: str, keep: int) -> None:
        self._write("DELETE FROM server_backups WHERE guild_id = ? AND kind = ? AND id NOT IN ("
                    "SELECT id FROM server_backups WHERE guild_id = ? AND kind = ? ORDER BY created DESC LIMIT ?)",
                    (guild_id, kind, guild_id, kind, keep))

    # Bot update announcements

    def add_bot_update(self, created: float, title: str, body: str, author_id: int) -> int:
        return self._insert("INSERT INTO bot_updates (created, title, body, author_id) VALUES (?, ?, ?, ?)",
                            (created, title, body, author_id))

    def mark_bot_update_sent(self, update_id: int, count: int) -> None:
        self._write("UPDATE bot_updates SET sent_to = ? WHERE id = ?", (count, update_id))

    def bot_updates(self, limit: int = 10) -> list[tuple]:
        """`(id, created, title, body, sent_to)` newest first."""
        return self._read("SELECT id, created, title, body, sent_to FROM bot_updates ORDER BY created DESC, id DESC "
                          "LIMIT ?", (limit,))

    # Trivia

    def add_trivia_result(self, guild_id: int, user_id: int, points: int, correct: bool) -> None:
        self._write("INSERT INTO trivia_scores (guild_id, user_id, points, correct, answered) VALUES (?, ?, ?, ?, 1) "
                    "ON CONFLICT(guild_id, user_id) DO UPDATE SET points = points + excluded.points, "
                    "correct = correct + excluded.correct, answered = answered + 1",
                    (guild_id, user_id, points, int(correct)))

    def trivia_top(self, guild_id: int, limit: int = 10) -> list[tuple]:
        """`(user_id, points, correct, answered)` best first."""
        return self._read("SELECT user_id, points, correct, answered FROM trivia_scores WHERE guild_id = ? "
                          "ORDER BY points DESC, correct DESC LIMIT ?", (guild_id, limit))

    def trivia_score(self, guild_id: int, user_id: int) -> tuple | None:
        rows = self._read("SELECT points, correct, answered FROM trivia_scores WHERE guild_id = ? AND user_id = ?",
                          (guild_id, user_id))
        return rows[0] if rows else None

    # Last.fm

    def set_lastfm(self, user_id: int, username: str | None, now: float = 0.0) -> None:
        if username is None:
            self._write("DELETE FROM lastfm_users WHERE user_id = ?", (user_id,))
            self._write("DELETE FROM lastfm_guild_members WHERE user_id = ?", (user_id,))
        else:
            self._write("INSERT OR REPLACE INTO lastfm_users VALUES (?, ?, ?)", (user_id, username, now))

    def lastfm_user(self, user_id: int) -> str | None:
        rows = self._read("SELECT username FROM lastfm_users WHERE user_id = ?", (user_id,))
        return rows[0][0] if rows else None

    def note_lastfm_member(self, guild_id: int, user_id: int) -> None:
        self._write("INSERT OR IGNORE INTO lastfm_guild_members VALUES (?, ?)", (guild_id, user_id))

    def lastfm_members(self, guild_id: int) -> list[tuple[int, str]]:
        """`(user_id, lastfm username)` for linked people who've used fm in this server."""
        return self._read("SELECT g.user_id, u.username FROM lastfm_guild_members g JOIN lastfm_users u "
                          "ON u.user_id = g.user_id WHERE g.guild_id = ?", (guild_id,))

    def optouts(self, guild_id: int) -> set[int]:
        rows = self._read("SELECT user_id FROM optouts WHERE guild_id = ?", (guild_id,))
        from .blacklist import blocked_ids      # the blacklisted are never read, judged or repeated either
        return {r[0] for r in rows} | blocked_ids()

    def timezone(self, guild_id: int) -> str | None:
        rows = self._read("SELECT timezone FROM guild_settings WHERE guild_id = ?", (guild_id,))
        return rows[0][0] if rows else None

    def set_timezone(self, guild_id: int, tz_name: str) -> None:
        self._write(
            "INSERT INTO guild_settings (guild_id, timezone) VALUES (?, ?) "
            "ON CONFLICT(guild_id) DO UPDATE SET timezone = excluded.timezone",
            (guild_id, tz_name),
        )

    def prefix(self, guild_id: int) -> str | None:
        rows = self._read("SELECT prefix FROM guild_settings WHERE guild_id = ?", (guild_id,))
        return rows[0][0] if rows else None

    def remember_expression(self, guild_id: int, kind: str, expression_id: int, name: str, added_by: int) -> None:
        """Remember who added an emoji or sticker through SYKE. Renames keep the original adder."""
        self._write(
            "INSERT INTO expressions (guild_id, kind, expression_id, name, added_by, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(guild_id, kind, expression_id) DO UPDATE SET name = excluded.name",
            (guild_id, kind, expression_id, name, added_by, time.time()),
        )

    def expression_added_by(self, guild_id: int, kind: str, expression_id: int) -> int | None:
        rows = self._read(
            "SELECT added_by FROM expressions WHERE guild_id = ? AND kind = ? AND expression_id = ?",
            (guild_id, kind, expression_id),
        )
        return rows[0][0] if rows else None

    def rename_expression(self, guild_id: int, kind: str, expression_id: int, name: str) -> None:
        self._write(
            "UPDATE expressions SET name = ? WHERE guild_id = ? AND kind = ? AND expression_id = ?",
            (name, guild_id, kind, expression_id),
        )

    def forget_expression(self, guild_id: int, kind: str, expression_id: int) -> None:
        self._write(
            "DELETE FROM expressions WHERE guild_id = ? AND kind = ? AND expression_id = ?",
            (guild_id, kind, expression_id),
        )

    def set_prefix(self, guild_id: int, prefix: str | None) -> None:
        self._write(
            "INSERT INTO guild_settings (guild_id, prefix) VALUES (?, ?) "
            "ON CONFLICT(guild_id) DO UPDATE SET prefix = excluded.prefix",
            (guild_id, prefix),
        )

    def add_blacklisted_message(self, guild_id: int, message_id: int, channel_id: int, author_id: int,
                                author_name: str, content: str, created_at: float | None) -> None:
        """Record one blacklisted user's message so the owner dashboard can still search it. SYKE never reads these."""
        with self._lock:
            self._conn.execute(
                "INSERT INTO blacklisted_messages "
                "(guild_id, message_id, channel_id, author_id, author_name, content, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(guild_id, message_id) DO NOTHING",
                (guild_id, message_id, channel_id, author_id, author_name, content, created_at))
            self._conn.commit()

    def add_searchable(self, guild_id: int, message_id: int, channel_id: int, author_id: int,
                       author_name: str, content: str, search_text: str, created_at: float | None) -> None:
        """Record a message that's not in the main corpus (a bot log/embed, or caption-less media) so the dashboard
        can still find it by keyword. SYKE never reads this table."""
        with self._lock:
            self._conn.execute(
                "INSERT INTO searchable_extra "
                "(guild_id, message_id, channel_id, author_id, author_name, content, search_text, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(guild_id, message_id) DO UPDATE SET search_text = excluded.search_text, "
                "content = excluded.content, author_name = excluded.author_name",
                (guild_id, message_id, channel_id, author_id, author_name, content, search_text, created_at))
            self._conn.commit()

    def add_corpus(self, guild_id: int, rows: list[CorpusRow]) -> int:
        """Store messages; returns how many were new. Known rows gain any timestamp/reactions they lacked.

        Big batches go in chunks, so the write lock is never held for long.
        """
        if not rows:
            return 0
        forgotten = set(self.get_config(guild_id, "yap_memory").get("lines") or ())
        full = []
        for row in rows:
            if forgotten and row[0] in forgotten:          # an admin removed this line: never collect it again
                continue
            content = row[3]
            full.append((
                guild_id, row[0], row[1], row[2], content,
                row[4] if len(row) > 4 else None,          # created_at
                row[5] if len(row) > 5 else "",            # author_name
                row[6] if len(row) > 6 else 0,             # laughs
                row[7] if len(row) > 7 else 0,             # reactions
                row[8] if len(row) > 8 else 0,             # reply_to
                row[9] if len(row) > 9 else (content or ""),   # search_text
            ))
        added = 0
        for start in range(0, len(full), CORPUS_CHUNK):
            chunk = full[start:start + CORPUS_CHUNK]
            with self._lock:
                before = self._conn.total_changes
                self._conn.executemany(
                    "INSERT INTO corpus (guild_id, message_id, channel_id, author_id, content, created_at, "
                    "author_name, laugh_reactions, total_reactions, reply_to, search_text) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(guild_id, message_id) DO NOTHING",
                    chunk,
                )
                added += self._conn.total_changes - before
                self._conn.executemany(
                    "UPDATE corpus SET "
                    "created_at = COALESCE(created_at, ?), "
                    "author_name = CASE WHEN ? != '' THEN ? ELSE author_name END, "
                    "laugh_reactions = MAX(laugh_reactions, ?), "
                    "total_reactions = MAX(total_reactions, ?), "
                    "reply_to = CASE WHEN reply_to = 0 THEN ? ELSE reply_to END, "
                    "search_text = CASE WHEN ? != '' THEN ? ELSE search_text END "
                    "WHERE guild_id = ? AND message_id = ?",
                    [(r[5], r[6], r[6], r[7], r[8], r[9] or 0, r[10] or "", r[10] or "", r[0], r[1]) for r in chunk],
                )
                self._conn.commit()
        return added

    def history(self, guild_id: int, channel_ids: list[int]) -> list[tuple]:
        """Timestamped stored messages from these channels:
        (message_id, channel_id, author_id, author_name, content, created_at, laugh_reactions, total_reactions)."""
        if not channel_ids:
            return []
        marks = ", ".join("?" for _ in channel_ids)
        return self._read(
            "SELECT message_id, channel_id, author_id, author_name, content, created_at, laugh_reactions, "
            f"total_reactions FROM corpus WHERE guild_id = ? AND created_at IS NOT NULL AND channel_id IN ({marks})",
            (guild_id, *channel_ids),
        )

    def save_labels(self, guild_id: int, labels: dict[int, frozenset[str]]) -> None:
        if not labels:
            return
        with self._lock:
            self._conn.executemany(
                "INSERT OR REPLACE INTO message_labels VALUES (?, ?, ?)",
                [(guild_id, mid, ",".join(sorted(traits))) for mid, traits in labels.items()],
            )
            self._conn.commit()

    def labels(self, guild_id: int) -> dict[int, frozenset[str]]:
        rows = self._read("SELECT message_id, traits FROM message_labels WHERE guild_id = ?", (guild_id,))
        return {mid: frozenset(t for t in traits.split(",") if t) for mid, traits in rows}

    def corpus(self, guild_id: int, author_id: int | None = None) -> list[tuple[int, str]]:
        """(author_id, content) pairs, for one member or the whole server."""
        if author_id is None:
            return self._read("SELECT author_id, content FROM corpus WHERE guild_id = ?", (guild_id,))
        return self._read(
            "SELECT author_id, content FROM corpus WHERE guild_id = ? AND author_id = ?", (guild_id, author_id)
        )

    def author_rows(self, guild_id: int, author_id: int, since: float) -> list[tuple]:
        """(message_id, channel_id, content, created_at, laugh_reactions, total_reactions) for one member."""
        return self._read(
            "SELECT message_id, channel_id, content, created_at, laugh_reactions, total_reactions FROM corpus "
            "WHERE guild_id = ? AND author_id = ? AND created_at IS NOT NULL AND created_at >= ?",
            (guild_id, author_id, since),
        )

    def channel_activity(self, guild_id: int, channel_ids: list[int], since: float, limit: int = 250_000) -> list[tuple]:
        """(channel_id, author_id, author_name, created_at) in these channels, oldest first."""
        if not channel_ids:
            return []
        marks = ", ".join("?" for _ in channel_ids)
        return self._read(
            "SELECT channel_id, author_id, author_name, created_at FROM corpus WHERE guild_id = ? "
            f"AND created_at IS NOT NULL AND created_at >= ? AND channel_id IN ({marks}) "
            "ORDER BY created_at LIMIT ?",
            (guild_id, since, *channel_ids, limit),
        )

    def reply_counts(self, guild_id: int, author_id: int, since: float) -> list[tuple[int, int]]:
        """(user replied to, how often) for someone's messages since a time."""
        return self._read("SELECT reply_to, COUNT(*) AS n FROM corpus WHERE guild_id = ? AND author_id = ? "
                          "AND created_at >= ? AND reply_to != 0 AND reply_to != author_id GROUP BY reply_to "
                          "ORDER BY n DESC", (guild_id, author_id, since))

    def word_sample(self, guild_id: int, since: float, limit: int = 30000) -> list[str]:
        """The newest stored messages' text (for a server-wide word baseline)."""
        return [r[0] for r in self._read("SELECT content FROM corpus WHERE guild_id = ? AND created_at >= ? "
                                         "ORDER BY created_at DESC LIMIT ?", (guild_id, since, limit))]

    def author_counts(self, guild_id: int, since: float) -> list[tuple[int, int]]:
        """(author_id, messages) since a time, busiest first."""
        return self._read(
            "SELECT author_id, COUNT(*) AS n FROM corpus WHERE guild_id = ? AND created_at >= ? "
            "GROUP BY author_id ORDER BY n DESC", (guild_id, since),
        )

    def mentions_since(self, guild_id: int, user_id: int, since: float, limit: int = 20) -> list[tuple]:
        """(message_id, channel_id, author_id, author_name, content, created_at) mentioning someone."""
        return self._read(
            "SELECT message_id, channel_id, author_id, author_name, content, created_at FROM corpus "
            "WHERE guild_id = ? AND created_at >= ? AND author_id != ? AND (content LIKE ? OR content LIKE ?) "
            "ORDER BY created_at DESC LIMIT ?",
            (guild_id, since, user_id, f"%<@{user_id}>%", f"%<@!{user_id}>%", limit),
        )

    def record_play(self, guild_id: int, title: str, url: str, requester: int) -> None:
        self._write("INSERT INTO music_plays VALUES (?, ?, ?, ?, ?)", (guild_id, time.time(), title[:200], url or "",
                                                                        requester or 0))

    def top_songs(self, guild_id: int, since: float, limit: int = 10) -> list[tuple[str, str, int]]:
        """(title, url, plays) since a time, most played first."""
        return self._read(
            "SELECT title, MAX(url), COUNT(*) AS n FROM music_plays WHERE guild_id = ? AND played_at >= ? "
            "GROUP BY lower(title) ORDER BY n DESC, MAX(played_at) DESC LIMIT ?", (guild_id, since, limit))

    def top_djs(self, guild_id: int, since: float, limit: int = 10) -> list[tuple[int, int]]:
        """(requester, songs queued that played) since a time."""
        return self._read(
            "SELECT requester, COUNT(*) AS n FROM music_plays WHERE guild_id = ? AND played_at >= ? AND requester != 0 "
            "GROUP BY requester ORDER BY n DESC LIMIT ?", (guild_id, since, limit))

    def recent_plays(self, guild_id: int, limit: int = 30) -> list[tuple[str, str]]:
        return self._read("SELECT title, url FROM music_plays WHERE guild_id = ? ORDER BY played_at DESC LIMIT ?",
                          (guild_id, limit))

    def corpus_between(self, guild_id: int, start: float, end: float, limit: int = 3000) -> list[tuple]:
        """(message_id, channel_id, author_id, author_name, content, created_at, laugh_reactions, total_reactions)
        stored between two times, oldest first."""
        return self._read(
            "SELECT message_id, channel_id, author_id, author_name, content, created_at, laugh_reactions, "
            "total_reactions FROM corpus WHERE guild_id = ? AND created_at >= ? AND created_at < ? "
            "ORDER BY created_at LIMIT ?", (guild_id, start, end, limit))

    def top_reacted(self, guild_id: int, since: float, minimum: int = 3, limit: int = 60) -> list[tuple]:
        """The most-reacted stored messages: same columns as corpus_between, best first."""
        return self._read(
            "SELECT message_id, channel_id, author_id, author_name, content, created_at, laugh_reactions, "
            "total_reactions FROM corpus WHERE guild_id = ? AND COALESCE(created_at, 0) >= ? "
            "AND total_reactions >= ? AND length(content) BETWEEN 6 AND 400 "
            "ORDER BY total_reactions DESC, laugh_reactions DESC, created_at DESC LIMIT ?",
            (guild_id, since, minimum, limit))

    def bump_reactions(self, guild_id: int, message_id: int, total: int, laugh: int) -> None:
        """Keep a stored message's reaction counts current as people react."""
        self._write(
            "UPDATE corpus SET total_reactions = MAX(0, total_reactions + ?), "
            "laugh_reactions = MAX(0, laugh_reactions + ?) WHERE guild_id = ? AND message_id = ?",
            (total, laugh, guild_id, message_id))

    def corpus_lines(self, guild_id: int, query: str = "", limit: int = 50, offset: int = 0) -> list[tuple]:
        """(message_id, author_id, author_name, content, created_at) of stored lines SYKE can repeat, newest first;
        `query` filters by words in them."""
        where, params = "guild_id = ? AND length(content) BETWEEN 3 AND 400", [guild_id]
        for word in (query or "").lower().split()[:5]:
            where += " AND lower(content) LIKE ?"
            params.append(f"%{word.replace('%', '').replace('_', '')}%")
        return self._read(f"SELECT message_id, author_id, author_name, content, created_at FROM corpus WHERE {where} "
                          "ORDER BY message_id DESC LIMIT ? OFFSET ?", (*params, limit, offset))

    def forget_line(self, guild_id: int, message_id: int) -> bool:
        """Drop one stored line so SYKE never repeats it (it isn't collected again: the id stays known)."""
        gone = self._write("DELETE FROM corpus WHERE guild_id = ? AND message_id = ?", (guild_id, message_id)) > 0
        if gone:
            cfg = self.get_config(guild_id, "yap_memory")
            ids = list(cfg.get("lines") or [])[-2000:]
            if message_id not in ids:
                ids.append(message_id)
            self.update_config(guild_id, "yap_memory", lines=ids)
        return gone

    def corpus_contents(self, guild_id: int, limit: int) -> list[str]:
        """Newest stored messages, for building the server's vocabulary and Markov voice."""
        rows = self._read(
            "SELECT content FROM corpus WHERE guild_id = ? AND length(content) BETWEEN 3 AND 300 "
            "ORDER BY rowid DESC LIMIT ?",
            (guild_id, limit),
        )
        return [r[0] for r in rows]

    def random_messages(self, guild_id: int, count: int, exclude_id: int = 0) -> list[str]:
        rows = self._read(
            "SELECT content FROM corpus WHERE guild_id = ? AND message_id != ? "
            "AND length(content) BETWEEN 8 AND 300 ORDER BY RANDOM() LIMIT ?",
            (guild_id, exclude_id, count),
        )
        return [r[0] for r in rows]

    def labelled_messages(self, guild_id: int, trait: str, limit: int) -> list[str]:
        """Random stored messages the AI tagged with `trait` while roasting someone."""
        rows = self._read(
            "SELECT c.content FROM corpus c JOIN message_labels l "
            "ON l.guild_id = c.guild_id AND l.message_id = c.message_id "
            "WHERE c.guild_id = ? AND (',' || l.traits || ',') LIKE ? "
            "AND length(c.content) BETWEEN 3 AND 300 ORDER BY RANDOM() LIMIT ?",
            (guild_id, f"%,{trait},%", limit),
        )
        return [r[0] for r in rows]

    def search_messages(self, guild_id: int, words: list[str], limit: int) -> list[str]:
        """Random stored messages containing any of `words`."""
        if not words:
            return []
        likes = " OR ".join("content LIKE ? ESCAPE '\\'" for _ in words)
        escaped = ["%" + w.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%" for w in words]
        rows = self._read(
            f"SELECT content FROM corpus WHERE guild_id = ? AND length(content) BETWEEN 3 AND 300 "
            f"AND ({likes}) ORDER BY RANDOM() LIMIT ?",
            (guild_id, *escaped, limit),
        )
        return [r[0] for r in rows]

    def set_yap(self, guild_id: int, channel_id: int, enabled: bool) -> bool:
        if enabled:
            return self._write("INSERT OR IGNORE INTO yap_channels VALUES (?, ?)", (guild_id, channel_id)) > 0
        return self._write(
            "DELETE FROM yap_channels WHERE guild_id = ? AND channel_id = ?", (guild_id, channel_id)
        ) > 0

    def yap_channels(self, guild_id: int) -> set[int]:
        rows = self._read("SELECT channel_id FROM yap_channels WHERE guild_id = ?", (guild_id,))
        return {r[0] for r in rows}

    def corpus_size(self, guild_id: int) -> tuple[int, int]:
        """(messages, distinct authors) collected for a server."""
        rows = self._read("SELECT COUNT(*), COUNT(DISTINCT author_id) FROM corpus WHERE guild_id = ?", (guild_id,))
        return rows[0][0], rows[0][1]

    def forget(self, guild_id: int, author_id: int | None = None) -> int:
        if author_id is None:
            return self._write("DELETE FROM corpus WHERE guild_id = ?", (guild_id,))
        return self._write("DELETE FROM corpus WHERE guild_id = ? AND author_id = ?", (guild_id, author_id))

    def save_card(self, message_id: int, owner_id: int, pages: dict[str, dict]) -> None:
        now = time.time()
        with self._lock:
            self._conn.execute("DELETE FROM profile_cards WHERE created_at < ?", (now - CARD_TTL_SECONDS,))
            self._conn.execute(
                "INSERT OR REPLACE INTO profile_cards VALUES (?, ?, ?, ?)",
                (message_id, owner_id, json.dumps(pages), now),
            )
            self._conn.commit()

    def card(self, message_id: int) -> tuple[int, dict[str, dict]] | None:
        rows = self._read(
            "SELECT owner_id, pages FROM profile_cards WHERE message_id = ? AND created_at >= ?",
            (message_id, time.time() - CARD_TTL_SECONDS),
        )
        return (rows[0][0], json.loads(rows[0][1])) if rows else None

    def remember_join(
        self,
        guild_id: int,
        user_id: int,
        *,
        inviter_id: int | None,
        inviter_name: str,
        code: str,
        kind: str,
        joined_at: float,
    ) -> None:
        """Remember who brought `user_id` in. A later rejoin replaces the previous row."""
        self._write(
            "INSERT INTO joins (guild_id, user_id, inviter_id, inviter_name, code, kind, joined_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(guild_id, user_id) DO UPDATE SET "
            "inviter_id = excluded.inviter_id, inviter_name = excluded.inviter_name, "
            "code = excluded.code, kind = excluded.kind, joined_at = excluded.joined_at",
            (guild_id, user_id, inviter_id, inviter_name, code, kind, joined_at),
        )

    def join_of(self, guild_id: int, user_id: int) -> tuple[int | None, str, str, str, float] | None:
        """`(inviter_id, inviter_name, code, kind, joined_at)` or None if this join wasn't seen."""
        rows = self._read(
            "SELECT inviter_id, inviter_name, code, kind, joined_at FROM joins "
            "WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        )
        return rows[0] if rows else None

    def verification(self, guild_id: int) -> tuple:
        """`(role_id, remove_role_id, channel_id, text, panel_channel_id, panel_message_id)`."""
        rows = self._read(
            "SELECT role_id, remove_role_id, channel_id, text, panel_channel_id, panel_message_id "
            "FROM verification WHERE guild_id = ?",
            (guild_id,),
        )
        return rows[0] if rows else (None, None, None, None, None, None)

    def update_verification(self, guild_id: int, **changes) -> None:
        """Change some verification fields. Pass None to clear a field."""
        columns = ("role_id", "remove_role_id", "channel_id", "text", "panel_channel_id", "panel_message_id")
        unknown = set(changes) - set(columns)
        if unknown:
            raise KeyError(", ".join(sorted(unknown)))
        with self._lock:
            row = self._conn.execute(
                "SELECT role_id, remove_role_id, channel_id, text, panel_channel_id, panel_message_id "
                "FROM verification WHERE guild_id = ?",
                (guild_id,),
            ).fetchone()
            data = dict(zip(columns, row if row else (None,) * len(columns)))
            data.update(changes)
            self._conn.execute(
                "INSERT INTO verification (guild_id, role_id, remove_role_id, channel_id, text, "
                "panel_channel_id, panel_message_id) VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(guild_id) DO UPDATE SET "
                "role_id = excluded.role_id, remove_role_id = excluded.remove_role_id, "
                "channel_id = excluded.channel_id, text = excluded.text, "
                "panel_channel_id = excluded.panel_channel_id, panel_message_id = excluded.panel_message_id",
                (guild_id, *(data[name] for name in columns)),
            )
            self._conn.commit()

    def clear_verification(self, guild_id: int) -> bool:
        return self._write("DELETE FROM verification WHERE guild_id = ?", (guild_id,)) > 0

    # Moderation

    def restrict(self, guild_id: int, user_id: int, kind: str, *, expires_at: float | None,
                 reason: str, moderator_id: int) -> None:
        """Add or replace one restriction. A new duration replaces the old one."""
        self._write(
            "INSERT INTO restrictions (guild_id, user_id, kind, expires_at, reason, moderator_id, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(guild_id, user_id, kind) DO UPDATE SET expires_at = excluded.expires_at, "
            "reason = excluded.reason, moderator_id = excluded.moderator_id, created_at = excluded.created_at",
            (guild_id, user_id, kind, expires_at, reason, moderator_id, time.time()),
        )

    def unrestrict(self, guild_id: int, user_id: int, kinds: list[str] | None = None) -> list[str]:
        """Lift restrictions (all of them when `kinds` is None). Returns the kinds that were active."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT kind FROM restrictions WHERE guild_id = ? AND user_id = ?", (guild_id, user_id),
            ).fetchall()
            active = [r[0] for r in rows if kinds is None or r[0] in kinds]
            self._conn.executemany(
                "DELETE FROM restrictions WHERE guild_id = ? AND user_id = ? AND kind = ?",
                [(guild_id, user_id, kind) for kind in active],
            )
            self._conn.commit()
        return active

    def set_effect(self, guild_id: int, user_id: int, effect: str, moderator_id: int) -> None:
        """Afflict a user with a persistent chat effect (replacing any current one)."""
        self._write(
            "INSERT INTO effects (guild_id, user_id, effect, moderator_id, created_at) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(guild_id, user_id) DO UPDATE SET effect = excluded.effect, "
            "moderator_id = excluded.moderator_id, created_at = excluded.created_at",
            (guild_id, user_id, effect, moderator_id, time.time()),
        )

    def clear_effect(self, guild_id: int, user_id: int) -> str | None:
        """Lift a user's effect; returns the effect that was active, or None."""
        with self._lock:
            row = self._conn.execute(
                "SELECT effect FROM effects WHERE guild_id = ? AND user_id = ?", (guild_id, user_id),
            ).fetchone()
            if row is None:
                return None
            self._conn.execute("DELETE FROM effects WHERE guild_id = ? AND user_id = ?", (guild_id, user_id))
            self._conn.commit()
            return row[0]

    def get_effect(self, guild_id: int, user_id: int) -> str | None:
        rows = self._read("SELECT effect FROM effects WHERE guild_id = ? AND user_id = ?", (guild_id, user_id))
        return rows[0][0] if rows else None

    def list_effects(self, guild_id: int) -> list[tuple[int, str]]:
        return [(r[0], r[1]) for r in
                self._read("SELECT user_id, effect FROM effects WHERE guild_id = ?", (guild_id,))]

    def restrictions(self, guild_id: int, user_id: int | None = None) -> list[tuple]:
        """`(user_id, kind, expires_at, reason, moderator_id, created_at)` rows, soonest expiry first."""
        sql = ("SELECT user_id, kind, expires_at, reason, moderator_id, created_at FROM restrictions "
               "WHERE guild_id = ?")
        params: tuple = (guild_id,)
        if user_id is not None:
            sql += " AND user_id = ?"
            params += (user_id,)
        return self._read(sql + " ORDER BY expires_at IS NULL, expires_at, user_id", params)

    def expired_restrictions(self, now: float) -> list[tuple[int, int, str]]:
        """`(guild_id, user_id, kind)` for every restriction whose time is up."""
        return self._read(
            "SELECT guild_id, user_id, kind FROM restrictions WHERE expires_at IS NOT NULL AND expires_at <= ?",
            (now,),
        )

    def restrict_role(self, guild_id: int, kind: str) -> int | None:
        rows = self._read("SELECT role_id FROM restrict_roles WHERE guild_id = ? AND kind = ?", (guild_id, kind))
        return rows[0][0] if rows else None

    def restrict_roles(self, guild_id: int) -> dict[str, int]:
        return dict(self._read("SELECT kind, role_id FROM restrict_roles WHERE guild_id = ?", (guild_id,)))

    def set_restrict_role(self, guild_id: int, kind: str, role_id: int) -> None:
        self._write(
            "INSERT INTO restrict_roles VALUES (?, ?, ?) "
            "ON CONFLICT(guild_id, kind) DO UPDATE SET role_id = excluded.role_id",
            (guild_id, kind, role_id),
        )

    def add_case(self, guild_id: int, user_id: int, moderator_id: int, action: str,
                 reason: str = "", duration: float | None = None) -> int:
        """Record a moderation action. Returns its case number, counted per server."""
        with self._lock:
            number = self._conn.execute(
                "SELECT COALESCE(MAX(number), 0) + 1 FROM mod_cases WHERE guild_id = ?", (guild_id,),
            ).fetchone()[0]
            self._conn.execute(
                "INSERT INTO mod_cases (guild_id, number, user_id, moderator_id, action, reason, duration, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (guild_id, number, user_id, moderator_id, action, reason, duration, time.time()),
            )
            self._conn.commit()
        return number

    def cases(self, guild_id: int, user_id: int, action: str | None = None) -> list[tuple]:
        """`(number, moderator_id, action, reason, duration, created_at)`, newest first."""
        sql = ("SELECT number, moderator_id, action, reason, duration, created_at FROM mod_cases "
               "WHERE guild_id = ? AND user_id = ?")
        params: tuple = (guild_id, user_id)
        if action is not None:
            sql += " AND action = ?"
            params += (action,)
        return self._read(sql + " ORDER BY number DESC", params)

    def case(self, guild_id: int, number: int) -> tuple | None:
        """`(user_id, moderator_id, action, reason, duration, created_at)` or None."""
        rows = self._read(
            "SELECT user_id, moderator_id, action, reason, duration, created_at FROM mod_cases "
            "WHERE guild_id = ? AND number = ?",
            (guild_id, number),
        )
        return rows[0] if rows else None

    def delete_case(self, guild_id: int, number: int) -> bool:
        return self._write("DELETE FROM mod_cases WHERE guild_id = ? AND number = ?", (guild_id, number)) > 0

    def clear_cases(self, guild_id: int, user_id: int, action: str) -> int:
        return self._write(
            "DELETE FROM mod_cases WHERE guild_id = ? AND user_id = ? AND action = ?", (guild_id, user_id, action),
        )

    def lock_channel(self, guild_id: int, channel_id: int, previous: dict[str, bool | None]) -> bool:
        """Remember a channel's @everyone overwrites before locking. False if it was already locked."""
        return self._write(
            "INSERT OR IGNORE INTO locked_channels VALUES (?, ?, ?)", (guild_id, channel_id, json.dumps(previous)),
        ) > 0

    def is_locked(self, guild_id: int, channel_id: int) -> bool:
        return bool(self._read(
            "SELECT 1 FROM locked_channels WHERE guild_id = ? AND channel_id = ?", (guild_id, channel_id),
        ))

    def unlock_channel(self, guild_id: int, channel_id: int) -> dict[str, bool | None] | None:
        """The overwrites saved when the channel was locked (None if it wasn't), and forget the lock."""
        with self._lock:
            row = self._conn.execute(
                "SELECT previous FROM locked_channels WHERE guild_id = ? AND channel_id = ?", (guild_id, channel_id),
            ).fetchone()
            self._conn.execute(
                "DELETE FROM locked_channels WHERE guild_id = ? AND channel_id = ?", (guild_id, channel_id),
            )
            self._conn.commit()
        if row is None:
            return None
        try:
            saved = json.loads(row[0] or "{}")
        except ValueError:
            saved = {}
        return saved if isinstance(saved, dict) else {}

    def add_temp_ban(self, guild_id: int, user_id: int, unban_at: float, reason: str,
                     moderator_id: int) -> None:
        self._write(
            "INSERT INTO temp_bans (guild_id, user_id, unban_at, reason, moderator_id) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(guild_id, user_id) DO UPDATE SET unban_at = excluded.unban_at, reason = excluded.reason, "
            "moderator_id = excluded.moderator_id",
            (guild_id, user_id, unban_at, reason, moderator_id),
        )

    def remove_temp_ban(self, guild_id: int, user_id: int) -> bool:
        return self._write("DELETE FROM temp_bans WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)) > 0

    def due_temp_bans(self, now: float) -> list[tuple[int, int]]:
        """`(guild_id, user_id)` for temp bans whose time is up."""
        return self._read("SELECT guild_id, user_id FROM temp_bans WHERE unban_at <= ?", (now,))

    def temp_bans(self, guild_id: int) -> list[tuple[int, float, str]]:
        """`(user_id, unban_at, reason)` still pending, soonest first."""
        return self._read(
            "SELECT user_id, unban_at, reason FROM temp_bans WHERE guild_id = ? ORDER BY unban_at", (guild_id,),
        )

    def modlog_channel(self, guild_id: int) -> int | None:
        rows = self._read("SELECT modlog_channel FROM guild_settings WHERE guild_id = ?", (guild_id,))
        return rows[0][0] if rows else None

    def set_modlog_channel(self, guild_id: int, channel_id: int | None) -> None:
        self._write(
            "INSERT INTO guild_settings (guild_id, modlog_channel) VALUES (?, ?) "
            "ON CONFLICT(guild_id) DO UPDATE SET modlog_channel = excluded.modlog_channel",
            (guild_id, channel_id),
        )

    # Feature settings (welcome, awards) as small JSON blobs per server

    def get_config(self, guild_id: int, key: str) -> dict:
        rows = self._read("SELECT value FROM guild_kv WHERE guild_id = ? AND key = ?", (guild_id, key))
        if not rows:
            return {}
        try:
            data = json.loads(rows[0][0])
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    def update_config(self, guild_id: int, key: str, **changes) -> dict:
        """Merge `changes` into a server's config blob. A None value removes that field."""
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM guild_kv WHERE guild_id = ? AND key = ?", (guild_id, key),
            ).fetchone()
            try:
                data = json.loads(row[0]) if row else {}
            except ValueError:
                data = {}
            if not isinstance(data, dict):
                data = {}
            for name, value in changes.items():
                if value is None:
                    data.pop(name, None)
                else:
                    data[name] = value
            self._conn.execute(
                "INSERT INTO guild_kv VALUES (?, ?, ?) ON CONFLICT(guild_id, key) DO UPDATE SET value = excluded.value",
                (guild_id, key, json.dumps(data)),
            )
            self._conn.commit()
        return data

    def set_config(self, guild_id: int, key: str, data: dict) -> None:
        """Replace a server's whole config blob for `key`."""
        self._write("INSERT INTO guild_kv VALUES (?, ?, ?) ON CONFLICT(guild_id, key) DO UPDATE SET value = excluded.value",
                    (guild_id, key, json.dumps(data)))

    def clear_config(self, guild_id: int, key: str) -> bool:
        return self._write("DELETE FROM guild_kv WHERE guild_id = ? AND key = ?", (guild_id, key)) > 0

    def configs(self, key: str) -> dict[int, dict]:
        """Every server's blob for `key`."""
        found = {}
        for guild_id, value in self._read("SELECT guild_id, value FROM guild_kv WHERE key = ?", (key,)):
            try:
                data = json.loads(value)
            except ValueError:
                continue
            if isinstance(data, dict):
                found[guild_id] = data
        return found

    # Economy — SYKE Inc.

    _CAREER_COLS = ("career_xp", "review_at", "review_xp", "review_shifts", "month_xp", "month_tag")
    _WALLET_COLS = ("cash", "chips", "bank", "streak", "daily_at", "work_at", "hustle_at", "seen",
                    "rob_at", "crime_at", "heist_at", "jail_until", "week_at", "week_streak", "job_at", "job_shifts",
                    *_CAREER_COLS)
    _WALLET_TIMES = {"streak", "daily_at", "work_at", "hustle_at", "rob_at", "crime_at", "heist_at", "jail_until",
                     "week_at", "week_streak", "job_at", "job_shifts", *_CAREER_COLS}

    def _wallet_row(self, conn, guild_id: int, user_id: int) -> dict:
        row = conn.execute(
            f"SELECT {', '.join(self._WALLET_COLS)} FROM econ_wallets WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        ).fetchone()
        if row is None:
            blank = {c: 0.0 for c in self._WALLET_COLS}
            blank.update(cash=0, chips=0, bank=0, streak=0, seen=0, week_streak=0, job_shifts=0, career_xp=0,
                         review_xp=0, review_shifts=0, month_xp=0, month_tag=0)
            return blank
        return dict(zip(self._WALLET_COLS, row))

    def econ_wallet(self, guild_id: int, user_id: int) -> dict:
        """A user's wallet (all zeros if they've never been touched). Read-only."""
        return self._wallet_row(self._conn, guild_id, user_id)

    def econ_touch(self, guild_id: int, user_id: int, starting_cash: int = 0) -> dict:
        """Ensure a wallet exists; on first ever touch, grant the starting cash. Returns the wallet."""
        with self._lock:
            conn = self._conn
            w = self._wallet_row(conn, guild_id, user_id)
            if not w["seen"]:
                w["cash"] += max(0, int(starting_cash))
                w["seen"] = 1
                conn.execute(
                    "INSERT INTO econ_wallets (guild_id, user_id, cash, seen) VALUES (?, ?, ?, 1) "
                    "ON CONFLICT(guild_id, user_id) DO UPDATE SET cash = excluded.cash, seen = 1",
                    (guild_id, user_id, w["cash"]),
                )
                conn.commit()
            return w

    def econ_adjust(self, guild_id: int, user_id: int, *, cash: int = 0, chips: int = 0,
                    bank: int = 0, **times) -> dict:
        """Atomically add to balances (clamped at zero) and/or set cooldown/streak fields.

        `times` may contain any of streak/daily_at/work_at/hustle_at to overwrite outright.
        Returns the updated wallet.
        """
        bad = set(times) - self._WALLET_TIMES
        if bad:
            raise ValueError(f"unknown wallet fields: {sorted(bad)}")
        with self._lock:
            conn = self._conn
            w = self._wallet_row(conn, guild_id, user_id)
            w["seen"] = 1
            w["cash"] = max(0, w["cash"] + int(cash))
            w["chips"] = max(0, w["chips"] + int(chips))
            w["bank"] = max(0, w["bank"] + int(bank))
            for key, value in times.items():
                w[key] = value
            self._write_wallet(conn, guild_id, user_id, w)
            conn.commit()
            return w

    def econ_career(self, guild_id: int, user_id: int, xp: int, month: int, **fields) -> dict:
        """Add performance points (never below zero) to a wallet: to the career total and to this month's
        count, which starts again when `month` (e.g. 202612) changes. `fields` set other wallet fields too."""
        bad = set(fields) - self._WALLET_TIMES
        if bad:
            raise ValueError(f"unknown wallet fields: {sorted(bad)}")
        with self._lock:
            conn = self._conn
            w = self._wallet_row(conn, guild_id, user_id)
            w["seen"] = 1
            w["career_xp"] = max(0, int(w["career_xp"]) + int(xp))
            month_xp = int(w["month_xp"]) if int(w["month_tag"]) == int(month) else 0
            w["month_xp"], w["month_tag"] = max(0, month_xp + int(xp)), int(month)
            w.update(fields)
            self._write_wallet(conn, guild_id, user_id, w)
            conn.commit()
            return w

    def econ_roster(self, guild_id: int, limit: int = 2000) -> list[dict]:
        """Everyone who has worked at SYKE Inc. here (a shift or a performance point), most points first."""
        rows = self._read(
            "SELECT user_id, career_xp FROM econ_wallets WHERE guild_id = ? AND (career_xp > 0 OR job_shifts > 0) "
            "ORDER BY career_xp DESC, user_id ASC LIMIT ?", (guild_id, limit))
        return [{"user_id": r[0], "career_xp": r[1]} for r in rows]

    def econ_month_top(self, guild_id: int, month: int, limit: int = 10) -> list[dict]:
        """Who earned the most performance points in a month, most first."""
        rows = self._read(
            "SELECT user_id, month_xp, career_xp FROM econ_wallets WHERE guild_id = ? AND month_tag = ? "
            "AND month_xp > 0 ORDER BY month_xp DESC, career_xp DESC, user_id ASC LIMIT ?", (guild_id, month, limit))
        return [{"user_id": r[0], "month_xp": r[1], "career_xp": r[2]} for r in rows]

    def econ_title_counts(self, guild_id: int, thresholds: list[int]) -> list[int]:
        """How many employees hold each title, given each title's minimum points (lowest first)."""
        rows = self._read("SELECT career_xp FROM econ_wallets WHERE guild_id = ? AND seen = 1", (guild_id,))
        counts = [0] * len(thresholds)
        for (xp,) in rows:
            rank = max(i for i, need in enumerate(thresholds) if int(xp or 0) >= need)
            counts[rank] += 1
        return counts

    def _write_wallet(self, conn, guild_id: int, user_id: int, w: dict) -> None:
        cols = [c for c in self._WALLET_COLS if c != "seen"]
        conn.execute(
            f"INSERT INTO econ_wallets (guild_id, user_id, {', '.join(cols)}, seen) "
            f"VALUES (?, ?, {', '.join('?' for _ in cols)}, 1) ON CONFLICT(guild_id, user_id) DO UPDATE SET "
            + ", ".join(f"{c}=excluded.{c}" for c in cols) + ", seen=1",
            (guild_id, user_id, *[w[c] for c in cols]),
        )

    def econ_transfer(self, guild_id: int, sender: int, recipient: int, amount: int,
                      tax: int = 0) -> bool:
        """Move `amount` cash from sender to recipient (recipient receives amount - tax).

        Returns False without changing anything if the sender can't cover `amount`.
        """
        amount = int(amount)
        tax = max(0, int(tax))
        if amount <= 0 or tax >= amount:
            return False
        with self._lock:
            conn = self._conn
            s = self._wallet_row(conn, guild_id, sender)
            if s["cash"] < amount:
                return False
            r = self._wallet_row(conn, guild_id, recipient)
            conn.execute(
                "INSERT INTO econ_wallets (guild_id, user_id, cash, seen) VALUES (?, ?, ?, 1) "
                "ON CONFLICT(guild_id, user_id) DO UPDATE SET cash = excluded.cash, seen = 1",
                (guild_id, sender, s["cash"] - amount),
            )
            conn.execute(
                "INSERT INTO econ_wallets (guild_id, user_id, cash, seen) VALUES (?, ?, ?, 1) "
                "ON CONFLICT(guild_id, user_id) DO UPDATE SET cash = excluded.cash, seen = 1",
                (guild_id, recipient, r["cash"] + (amount - tax)),
            )
            conn.commit()
            return True

    def econ_stake(self, guild_id: int, user_id: int, amount: int) -> tuple[int, int] | None:
        """Atomically take a bet: chips first, then cash for any shortfall (the cage swaps it
        1:1). Returns (from_chips, from_cash), or None — changing nothing — if they can't cover it."""
        amount = int(amount)
        if amount <= 0:
            return None
        with self._lock:
            conn = self._conn
            w = self._wallet_row(conn, guild_id, user_id)
            if w["chips"] + w["cash"] < amount:
                return None
            from_chips = min(w["chips"], amount)
            from_cash = amount - from_chips
            conn.execute(
                "INSERT INTO econ_wallets (guild_id, user_id, cash, chips, seen) VALUES (?, ?, ?, ?, 1) "
                "ON CONFLICT(guild_id, user_id) DO UPDATE SET cash = excluded.cash, chips = excluded.chips, seen = 1",
                (guild_id, user_id, w["cash"] - from_cash, w["chips"] - from_chips),
            )
            conn.commit()
            return from_chips, from_cash

    def econ_rank(self, guild_id: int, user_id: int) -> int | None:
        """A player's position in the SYKE 500 (1 = richest), or None if they're broke."""
        w = self.econ_wallet(guild_id, user_id)
        net = w["cash"] + w["chips"] + w["bank"]
        if not w["seen"] or net <= 0:
            return None
        ahead = self._read(
            "SELECT COUNT(*) FROM econ_wallets WHERE guild_id = ? AND seen = 1 AND (cash + bank + chips) > ?",
            (guild_id, net),
        )[0][0]
        return ahead + 1

    def econ_move(self, guild_id: int, payer: int, payee: int | None, amount: int, *,
                  min_left: int = 0, cash_only: bool = True) -> int:
        """Move up to `amount` cash from payer to payee (None = out of the economy), never taking the
        payer below `min_left`. Atomic. Returns how much actually moved."""
        with self._lock:
            conn = self._conn
            a = self._wallet_row(conn, guild_id, payer)
            moved = max(0, min(int(amount), a["cash"] - min_left))
            if moved <= 0:
                return 0
            a["cash"] -= moved
            self._write_wallet(conn, guild_id, payer, a)
            if payee is not None:
                b = self._wallet_row(conn, guild_id, payee)
                b["cash"] += moved
                self._write_wallet(conn, guild_id, payee, b)
            conn.commit()
            return moved

    def econ_spend(self, guild_id: int, user_id: int, amount: int) -> bool:
        """Take exactly `amount` cash, all or nothing. False (no change) if they can't cover it."""
        amount = int(amount)
        with self._lock:
            conn = self._conn
            w = self._wallet_row(conn, guild_id, user_id)
            if amount < 0 or w["cash"] < amount:
                return False
            w["cash"] -= amount
            self._write_wallet(conn, guild_id, user_id, w)
            conn.commit()
            return True

    def econ_set(self, guild_id: int, user_id: int, **balances: int) -> dict:
        """Set balances outright (owner tools). Only cash/chips/bank."""
        bad = set(balances) - {"cash", "chips", "bank"}
        if bad:
            raise ValueError(f"unknown balances: {sorted(bad)}")
        with self._lock:
            conn = self._conn
            w = self._wallet_row(conn, guild_id, user_id)
            for key, value in balances.items():
                w[key] = max(0, int(value))
            self._write_wallet(conn, guild_id, user_id, w)
            conn.commit()
            return w

    def econ_global(self) -> dict:
        """Totals across every server: servers, players, and money in circulation."""
        row = self._read(
            "SELECT COUNT(DISTINCT guild_id), COUNT(*), COALESCE(SUM(cash),0), COALESCE(SUM(chips),0), "
            "COALESCE(SUM(bank),0) FROM econ_wallets WHERE seen = 1", (),
        )[0]
        return {"servers": row[0], "players": row[1], "cash": row[2], "chips": row[3], "bank": row[4]}

    # inventory
    def econ_items(self, guild_id: int, user_id: int) -> dict[str, int]:
        rows = self._read("SELECT item, qty FROM econ_items WHERE guild_id = ? AND user_id = ? AND qty > 0 "
                          "ORDER BY item", (guild_id, user_id))
        return {item: qty for item, qty in rows}

    def econ_item_add(self, guild_id: int, user_id: int, item: str, qty: int = 1) -> int:
        """Add (or, with a negative qty, remove) items. Never goes below zero; returns the new count.
        Raises ValueError without changing anything if removing more than they hold."""
        with self._lock:
            conn = self._conn
            row = conn.execute("SELECT qty FROM econ_items WHERE guild_id = ? AND user_id = ? AND item = ?",
                               (guild_id, user_id, item)).fetchone()
            have = row[0] if row else 0
            new = have + int(qty)
            if new < 0:
                raise ValueError(f"only {have} {item}")
            conn.execute("INSERT INTO econ_items VALUES (?, ?, ?, ?) ON CONFLICT(guild_id, user_id, item) "
                         "DO UPDATE SET qty = excluded.qty", (guild_id, user_id, item, new))
            conn.commit()
            return new

    # buffs
    def econ_buffs(self, guild_id: int, user_id: int, now: float) -> dict[str, float]:
        """Active buffs → when they wear off."""
        rows = self._read("SELECT buff, until FROM econ_buffs WHERE guild_id = ? AND user_id = ? AND until > ?",
                          (guild_id, user_id, now))
        return dict(rows)

    def econ_buff(self, guild_id: int, user_id: int, buff: str, until: float) -> None:
        """Grant a buff (extending it if it's already active)."""
        self._write("INSERT INTO econ_buffs VALUES (?, ?, ?, ?) ON CONFLICT(guild_id, user_id, buff) "
                    "DO UPDATE SET until = MAX(until, excluded.until)", (guild_id, user_id, buff, until))

    def econ_unbuff(self, guild_id: int, user_id: int, buff: str) -> bool:
        return self._write("DELETE FROM econ_buffs WHERE guild_id = ? AND user_id = ? AND buff = ?",
                           (guild_id, user_id, buff)) > 0

    # storefronts
    _SHOP_COLS = ("shop", "owner_id", "level", "invested", "register", "collected_at", "markup")

    def econ_shops(self, guild_id: int) -> dict[str, dict]:
        rows = self._read(f"SELECT {', '.join(self._SHOP_COLS)} FROM econ_shops WHERE guild_id = ?", (guild_id,))
        return {r[0]: dict(zip(self._SHOP_COLS, r)) for r in rows}

    def econ_shop(self, guild_id: int, shop: str) -> dict | None:
        return self.econ_shops(guild_id).get(shop)

    def econ_shop_buy(self, guild_id: int, shop: str, owner_id: int, price: int, now: float) -> bool:
        """Buy an unowned storefront with cash. False (no change) if it's taken or they can't afford it."""
        with self._lock:
            conn = self._conn
            if conn.execute("SELECT 1 FROM econ_shops WHERE guild_id = ? AND shop = ?", (guild_id, shop)).fetchone():
                return False
            w = self._wallet_row(conn, guild_id, owner_id)
            if w["cash"] < price:
                return False
            w["cash"] -= price
            self._write_wallet(conn, guild_id, owner_id, w)
            conn.execute("INSERT INTO econ_shops (guild_id, shop, owner_id, level, invested, register, collected_at) VALUES (?, ?, ?, 1, ?, 0, ?)",
                         (guild_id, shop, owner_id, price, now))
            conn.commit()
            return True

    def econ_shop_update(self, guild_id: int, shop: str, **fields) -> None:
        bad = set(fields) - {"owner_id", "level", "invested", "register", "collected_at", "markup"}
        if bad:
            raise ValueError(f"unknown shop fields: {sorted(bad)}")
        if fields:
            sets = ", ".join(f"{k} = ?" for k in fields)
            self._write(f"UPDATE econ_shops SET {sets} WHERE guild_id = ? AND shop = ?",
                        (*fields.values(), guild_id, shop))

    def econ_shop_tip(self, guild_id: int, shop: str, amount: int) -> None:
        """Drop money into a storefront's register (no-op if nobody owns it)."""
        if amount > 0:
            self._write("UPDATE econ_shops SET register = register + ? WHERE guild_id = ? AND shop = ?",
                        (int(amount), guild_id, shop))

    def econ_shop_release(self, guild_id: int, shop: str) -> bool:
        return self._write("DELETE FROM econ_shops WHERE guild_id = ? AND shop = ?", (guild_id, shop)) > 0

    def econ_reset_shops(self, guild_id: int) -> int:
        n = self._write("DELETE FROM econ_shops WHERE guild_id = ?", (guild_id,))
        self._write("DELETE FROM econ_items WHERE guild_id = ?", (guild_id,))
        self._write("DELETE FROM econ_buffs WHERE guild_id = ?", (guild_id,))
        return n

    def econ_top(self, guild_id: int, limit: int = 15) -> list[dict]:
        """Richest wallets by net worth (cash + bank + chips), descending."""
        rows = self._read(
            "SELECT user_id, cash, chips, bank, (cash + bank + chips) AS net FROM econ_wallets "
            "WHERE guild_id = ? AND seen = 1 AND (cash + bank + chips) > 0 "
            "ORDER BY net DESC, user_id ASC LIMIT ?", (guild_id, limit),
        )
        return [{"user_id": r[0], "cash": r[1], "chips": r[2], "bank": r[3], "net": r[4]} for r in rows]

    def econ_circulation(self, guild_id: int) -> dict:
        """Totals across the server: players, and cash/chips/bank in circulation."""
        row = self._read(
            "SELECT COUNT(*), COALESCE(SUM(cash),0), COALESCE(SUM(chips),0), COALESCE(SUM(bank),0) "
            "FROM econ_wallets WHERE guild_id = ? AND seen = 1", (guild_id,),
        )[0]
        return {"players": row[0], "cash": row[1], "chips": row[2], "bank": row[3]}

    def econ_reset(self, guild_id: int, user_id: int) -> bool:
        return self._write(
            "DELETE FROM econ_wallets WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)) > 0

    def econ_reset_guild(self, guild_id: int) -> int:
        return self._write("DELETE FROM econ_wallets WHERE guild_id = ?", (guild_id,))

    ECON_PLAYER_KEYS = ("stock_holdings", "jobs", "strip_feed")

    def econ_fresh_start(self) -> dict[str, int]:
        """Start every server's economy again: money, bank, chips, items, buffs, storefronts, stock holdings and
        jobs are wiped everywhere. Server settings (open, happy hour, the House) stay. The tables THE STRIP game
        used are dropped. Returns how many rows went from each place."""
        gone: dict[str, int] = {}
        with self._lock:
            for table in ("econ_wallets", "econ_items", "econ_shops", "guild_kv"):   # a copy, in case it's wanted back
                self._conn.execute(f'DROP TABLE IF EXISTS "{table}_before_fresh_start"')
                where = (" WHERE key IN (" + ", ".join(repr(k) for k in self.ECON_PLAYER_KEYS) + ")"
                         if table == "guild_kv" else "")
                self._conn.execute(f'CREATE TABLE "{table}_before_fresh_start" AS SELECT * FROM {table}{where}')
            for table in ("econ_wallets", "econ_items", "econ_buffs", "econ_shops"):
                gone[table] = self._conn.execute(f"DELETE FROM {table}").rowcount
            marks = ", ".join("?" for _ in self.ECON_PLAYER_KEYS)
            gone["guild_kv"] = self._conn.execute(f"DELETE FROM guild_kv WHERE key IN ({marks})",
                                                  self.ECON_PLAYER_KEYS).rowcount
            old = [name for (name,) in self._conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name LIKE 'strip\\_%' ESCAPE '\\'")]
            for name in old:
                self._conn.execute(f'DROP TABLE IF EXISTS "{name}"')
            gone["game_tables"] = len(old)
            self._conn.commit()
        return gone

    def run_once(self, name: str) -> bool:
        """True the first time it's asked about `name` (then never again): for one-off changes at startup."""
        with self._lock:
            row = self._conn.execute("SELECT value FROM guild_kv WHERE guild_id = 0 AND key = 'migrations'").fetchone()
            try:
                done = json.loads(row[0]) if row else {}
            except ValueError:
                done = {}
            if done.get(name):
                return False
            done[name] = time.time()
            self._conn.execute("INSERT INTO guild_kv VALUES (0, 'migrations', ?) ON CONFLICT(guild_id, key) "
                               "DO UPDATE SET value = excluded.value", (json.dumps(done),))
            self._conn.commit()
        return True

    # !guess

    def guess_candidates(self, guild_id: int, limit: int = 40) -> list[tuple]:
        """Random stored messages worth guessing: `(message_id, channel_id, author_id, author_name, content)`."""
        return self._read(
            "SELECT message_id, channel_id, author_id, author_name, content FROM corpus "
            "WHERE guild_id = ? AND author_name != '' AND length(content) BETWEEN 15 AND 280 "
            "AND content NOT LIKE '%<@%' AND content NOT LIKE '%http%' ORDER BY RANDOM() LIMIT ?",
            (guild_id, limit),
        )

    def search_channel(self, guild_id: int, channel_id: int, query: str,
                        limit: int = 80) -> list[tuple]:
        """Stored messages in a channel whose text contains `query` (newest first).

        Returns `(message_id, author_id, author_name, content, created_at)`.
        """
        if not query.strip():
            return []
        escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        like = f"%{escaped}%"
        return self._read(
            "SELECT message_id, author_id, author_name, "
            "COALESCE(NULLIF(content, ''), search_text) AS content, created_at FROM searchable_corpus "
            "WHERE guild_id = ? AND channel_id = ? AND search_text != '' AND search_text LIKE ? ESCAPE '\\' "
            "ORDER BY created_at IS NULL, created_at DESC LIMIT ?",
            (guild_id, channel_id, like, limit),
        )

    @staticmethod
    def _like(term: str) -> str:
        escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        return f"%{escaped}%"

    def authors_matching(self, guild_id: int, prefix: str, limit: int = 8) -> list[tuple[int, str, int]]:
        """`(author_id, latest author_name, message count)` for people whose stored name contains `prefix`,
        busiest first — the roster for from:/mentions: autocomplete. Draws on every searchable message (human,
        bot and blacklisted) so the dashboard can suggest anyone who has ever posted, not just the cached members."""
        like = self._like(prefix) if prefix.strip() else "%"
        return self._read(
            "SELECT author_id, "
            "(SELECT author_name FROM searchable_corpus s2 WHERE s2.guild_id = s.guild_id "
            " AND s2.author_id = s.author_id AND s2.author_name != '' ORDER BY s2.created_at IS NULL, "
            " s2.created_at DESC LIMIT 1) AS name, COUNT(*) AS n "
            "FROM searchable_corpus s WHERE guild_id = ? AND author_name LIKE ? ESCAPE '\\' AND author_id != 0 "
            "GROUP BY author_id ORDER BY n DESC LIMIT ?",
            (guild_id, like, limit),
        )

    def search_guild(self, guild_id: int, terms: list[str], *, author_ids: list[int] | None = None,
                     channel_ids: list[int] | None = None, mention_ids: list[int] | None = None,
                     before: float | None = None, after: float | None = None, newest: bool = True,
                     limit: int = 500) -> list[tuple]:
        """Stored messages across a server (or a subset of channels) matching every term (AND) and, if given, one
        of `author_ids`, a date range, and/or a mention of one of `mention_ids`.
        Returns `(message_id, channel_id, author_id, author_name, content, created_at)`.

        This is the fast path for text/author/date/mention searches: one indexed query instead of scanning
        Discord live. Mentions are matched against the raw `<@id>`/`<@!id>` text stored in each message.
        """
        clauses = ["guild_id = ?", "search_text != ''"]
        params: list = [guild_id]
        for term in terms:
            if term.strip():
                clauses.append("search_text LIKE ? ESCAPE '\\'")      # matches message text, embeds and filenames
                params.append(self._like(term))
        if author_ids:
            clauses.append(f"author_id IN ({','.join('?' * len(author_ids))})")
            params.extend(author_ids)
        if channel_ids:
            clauses.append(f"channel_id IN ({','.join('?' * len(channel_ids))})")
            params.extend(channel_ids)
        if mention_ids:
            ors = []
            for uid in mention_ids:                                   # the message pings at least one of them
                ors.append("search_text LIKE ?")
                params.append(f"%<@{int(uid)}>%")
                ors.append("search_text LIKE ?")
                params.append(f"%<@!{int(uid)}>%")
            clauses.append("(" + " OR ".join(ors) + ")")
        if before is not None:
            clauses.append("created_at IS NOT NULL AND created_at < ?")
            params.append(before)
        if after is not None:
            clauses.append("created_at IS NOT NULL AND created_at >= ?")
            params.append(after)
        order = "DESC" if newest else "ASC"
        params.append(limit)
        return self._read(
            "SELECT message_id, channel_id, author_id, author_name, "
            "COALESCE(NULLIF(content, ''), search_text) AS content, created_at FROM searchable_corpus "
            f"WHERE {' AND '.join(clauses)} ORDER BY created_at IS NULL, created_at {order} LIMIT ?",
            tuple(params),
        )

    def member_stats(self, guild_id: int, user_id: int) -> tuple[int, float | None, float | None, str]:
        """`(stored message count, first seen, last seen, latest name)` for one member."""
        rows = self._read(
            "SELECT COUNT(*), MIN(created_at), MAX(created_at), "
            "(SELECT author_name FROM corpus WHERE guild_id = ? AND author_id = ? AND author_name != '' "
            " ORDER BY created_at DESC LIMIT 1) "
            "FROM corpus WHERE guild_id = ? AND author_id = ?",
            (guild_id, user_id, guild_id, user_id),
        )
        count, first, last, name = rows[0]
        return int(count or 0), first, last, name or ""

    def member_top_channels(self, guild_id: int, user_id: int, limit: int = 5) -> list[tuple[int, int]]:
        """`(channel_id, message count)` where this member talks most."""
        return self._read(
            "SELECT channel_id, COUNT(*) FROM corpus WHERE guild_id = ? AND author_id = ? "
            "GROUP BY channel_id ORDER BY COUNT(*) DESC LIMIT ?",
            (guild_id, user_id, limit),
        )

    def member_post_times(self, guild_id: int, user_id: int, limit: int = 5000) -> list[float]:
        """Created-at timestamps of a member's stored messages, newest first — for activity patterns."""
        rows = self._read(
            "SELECT created_at FROM corpus WHERE guild_id = ? AND author_id = ? AND created_at IS NOT NULL "
            "ORDER BY created_at DESC LIMIT ?",
            (guild_id, user_id, limit),
        )
        return [r[0] for r in rows]

    def joins_all(self, guild_id: int) -> list[tuple]:
        """Every recorded join: `(user_id, inviter_id, inviter_name, code, kind, joined_at)`."""
        return self._read(
            "SELECT user_id, inviter_id, inviter_name, code, kind, joined_at FROM joins WHERE guild_id = ?",
            (guild_id,),
        )

    def top_authors(self, guild_id: int, limit: int = 40) -> list[tuple[int, str, int]]:
        """`(author_id, latest name, stored messages)` for the most active members."""
        return self._read(
            "SELECT author_id, MAX(author_name), COUNT(*) FROM corpus WHERE guild_id = ? AND author_name != '' "
            "GROUP BY author_id ORDER BY COUNT(*) DESC LIMIT ?",
            (guild_id, limit),
        )

    def add_guess_score(self, guild_id: int, user_id: int, points: int) -> int:
        """Add points (0 just counts a game played). Returns the new total."""
        with self._lock:
            self._conn.execute(
                "INSERT INTO guess_scores (guild_id, user_id, points, played) VALUES (?, ?, ?, 1) "
                "ON CONFLICT(guild_id, user_id) DO UPDATE SET points = points + excluded.points, played = played + 1",
                (guild_id, user_id, points),
            )
            self._conn.commit()
            return self._conn.execute(
                "SELECT points FROM guess_scores WHERE guild_id = ? AND user_id = ?", (guild_id, user_id),
            ).fetchone()[0]

    def guess_leaders(self, guild_id: int, limit: int = 10) -> list[tuple[int, int, int]]:
        """`(user_id, points, played)`, best first."""
        return self._read(
            "SELECT user_id, points, played FROM guess_scores WHERE guild_id = ? AND points > 0 "
            "ORDER BY points DESC, played ASC LIMIT ?",
            (guild_id, limit),
        )

    def demo_mode(self, guild_id: int) -> bool:
        rows = self._read("SELECT demo_mode FROM guild_settings WHERE guild_id = ?", (guild_id,))
        return bool(rows and rows[0][0])

    def set_demo_mode(self, guild_id: int, enabled: bool) -> None:
        self._write(
            "INSERT INTO guild_settings (guild_id, demo_mode) VALUES (?, ?) "
            "ON CONFLICT(guild_id) DO UPDATE SET demo_mode = excluded.demo_mode",
            (guild_id, int(enabled)),
        )

    # SYKE's memory of people: facts they mentioned, running bits, past conversations

    MEMORY_KEEP = {"fact": 40, "bit": 8, "talk": 12, "nick": 2, "minor": 1}

    def add_memory(self, guild_id: int, user_id: int, kind: str, text: str, followup: str = "",
                   due: float = 0, now: float | None = None) -> int:
        """Remember something about a person; near-duplicates of a recent memory are skipped."""
        now = time.time() if now is None else now
        text = " ".join(text.split())[:300]
        if not text:
            return 0
        key = re.sub(r"\W+", " ", text.casefold()).strip()
        for (old,) in self._read("SELECT text FROM syke_memory WHERE guild_id = ? AND user_id = ? AND kind = ? "
                                 "ORDER BY created DESC LIMIT 30", (guild_id, user_id, kind)):
            if re.sub(r"\W+", " ", old.casefold()).strip() == key:
                return 0
        new_id = self._insert("INSERT INTO syke_memory (guild_id, user_id, kind, text, followup, due, created) "
                              "VALUES (?, ?, ?, ?, ?, ?, ?)",
                              (guild_id, user_id, kind, text, followup[:200], due, now))
        keep = self.MEMORY_KEEP.get(kind, 20)
        self._write("DELETE FROM syke_memory WHERE guild_id = ? AND user_id = ? AND kind = ? AND id NOT IN "
                    "(SELECT id FROM syke_memory WHERE guild_id = ? AND user_id = ? AND kind = ? "
                    "ORDER BY created DESC LIMIT ?)", (guild_id, user_id, kind, guild_id, user_id, kind, keep))
        return new_id

    def memories(self, guild_id: int, user_id: int, kind: str, limit: int = 8) -> list[tuple[str, float]]:
        """(text, created) newest first."""
        return [(t, c) for t, c in self._read(
            "SELECT text, created FROM syke_memory WHERE guild_id = ? AND user_id = ? AND kind = ? "
            "ORDER BY created DESC LIMIT ?", (guild_id, user_id, kind, limit))]

    def due_followup(self, guild_id: int, user_id: int, now: float | None = None,
                     max_age: float = 21 * 86400) -> tuple[int, str, str] | None:
        """(id, fact, followup) of the oldest follow-up that's due and still fresh enough to ask."""
        now = time.time() if now is None else now
        rows = self._read("SELECT id, text, followup FROM syke_memory WHERE guild_id = ? AND user_id = ? "
                          "AND kind = 'fact' AND followup != '' AND asked = 0 AND due > 0 AND due <= ? "
                          "AND due >= ? ORDER BY due LIMIT 1", (guild_id, user_id, now, now - max_age))
        return tuple(rows[0]) if rows else None

    def mark_asked(self, memory_id: int) -> None:
        self._write("UPDATE syke_memory SET asked = 1 WHERE id = ?", (memory_id,))

    def forget_person(self, guild_id: int, user_id: int) -> int:
        return self._write("DELETE FROM syke_memory WHERE guild_id = ? AND user_id = ?", (guild_id, user_id))

    def last_seen(self, guild_id: int, user_id: int, before_id: int = 0) -> float | None:
        """When this person last said something SYKE stored (excluding message `before_id`)."""
        rows = self._read("SELECT MAX(created_at) FROM corpus WHERE guild_id = ? AND author_id = ? "
                          "AND message_id != ?", (guild_id, user_id, before_id))
        return rows[0][0] if rows and rows[0][0] else None

    # Isolation: members who see no channels and no members, with the roles SYKE took off them

    def isolate(self, guild_id: int, user_id: int, roles: list[int], expires_at: float | None,
                reason: str = "", moderator_id: int = 0) -> None:
        """Record an isolation. Re-isolating keeps the roles saved the first time."""
        old = self.isolation(guild_id, user_id)
        keep = old["roles"] if old else roles
        self._write("INSERT OR REPLACE INTO isolations (guild_id, user_id, roles, expires_at, reason, moderator_id, "
                    "created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (guild_id, user_id, json.dumps(keep), expires_at, reason, moderator_id,
                     old["created_at"] if old else time.time()))

    def isolation(self, guild_id: int, user_id: int) -> dict | None:
        rows = self._read("SELECT roles, expires_at, reason, moderator_id, created_at FROM isolations "
                          "WHERE guild_id = ? AND user_id = ?", (guild_id, user_id))
        if not rows:
            return None
        roles, expires_at, reason, moderator_id, created_at = rows[0]
        return {"roles": json.loads(roles or "[]"), "expires_at": expires_at, "reason": reason,
                "moderator_id": moderator_id, "created_at": created_at}

    def isolations(self, guild_id: int | None = None) -> list[tuple[int, int, float | None]]:
        """(guild_id, user_id, expires_at), soonest expiry first."""
        sql = "SELECT guild_id, user_id, expires_at FROM isolations"
        args: tuple = ()
        if guild_id is not None:
            sql += " WHERE guild_id = ?"
            args = (guild_id,)
        return [tuple(r) for r in self._read(sql + " ORDER BY expires_at IS NULL, expires_at", args)]

    def release(self, guild_id: int, user_id: int) -> bool:
        return bool(self._write("DELETE FROM isolations WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)))

    # Chat levels

    def level_row(self, guild_id: int, user_id: int) -> tuple[int, int, float]:
        rows = self._read("SELECT xp, messages, last_at FROM levels WHERE guild_id = ? AND user_id = ?",
                          (guild_id, user_id))
        return (int(rows[0][0]), int(rows[0][1]), float(rows[0][2])) if rows else (0, 0, 0.0)

    def add_xp(self, guild_id: int, user_id: int, xp: int, now: float) -> int:
        """Add XP for one counted message; returns the new total."""
        with self._lock:
            self._conn.execute(
                "INSERT INTO levels (guild_id, user_id, xp, messages, last_at) VALUES (?, ?, ?, 1, ?) "
                "ON CONFLICT (guild_id, user_id) DO UPDATE SET xp = xp + excluded.xp, messages = messages + 1, "
                "last_at = excluded.last_at", (guild_id, user_id, max(0, xp), now))
            self._conn.commit()
            row = self._conn.execute("SELECT xp FROM levels WHERE guild_id = ? AND user_id = ?",
                                     (guild_id, user_id)).fetchone()
        return int(row[0]) if row else 0

    def set_xp(self, guild_id: int, user_id: int, xp: int) -> None:
        self._write("INSERT INTO levels (guild_id, user_id, xp) VALUES (?, ?, ?) "
                    "ON CONFLICT (guild_id, user_id) DO UPDATE SET xp = excluded.xp", (guild_id, user_id, max(0, xp)))

    def level_board(self, guild_id: int, limit: int = 10, offset: int = 0) -> list[tuple[int, int, int]]:
        """(user, xp, messages), most XP first."""
        return [(int(u), int(x), int(m)) for u, x, m in self._read(
            "SELECT user_id, xp, messages FROM levels WHERE guild_id = ? AND xp > 0 ORDER BY xp DESC, user_id "
            "LIMIT ? OFFSET ?", (guild_id, limit, offset))]

    def level_place(self, guild_id: int, user_id: int) -> tuple[int, int]:
        """(place, out of how many) on the server's level board."""
        xp = self.level_row(guild_id, user_id)[0]
        above = self._read("SELECT COUNT(*) FROM levels WHERE guild_id = ? AND xp > ?", (guild_id, xp))[0][0]
        total = self._read("SELECT COUNT(*) FROM levels WHERE guild_id = ? AND xp > 0", (guild_id,))[0][0]
        return int(above) + 1, int(total)

    def reset_levels(self, guild_id: int, user_id: int | None = None) -> int:
        if user_id is None:
            return self._write("DELETE FROM levels WHERE guild_id = ?", (guild_id,))
        return self._write("DELETE FROM levels WHERE guild_id = ? AND user_id = ?", (guild_id, user_id))

    # Giveaways

    GIVEAWAY_COLUMNS = ("id", "guild_id", "channel_id", "message_id", "host_id", "prize", "details", "winners",
                        "required_role", "ends_at", "ended", "winner_ids", "created_at")

    def _giveaway(self, row) -> dict:
        out = dict(zip(self.GIVEAWAY_COLUMNS, row))
        out["winner_ids"] = [int(x) for x in str(out["winner_ids"] or "").split(",") if x.strip().isdigit()]
        return out

    def add_giveaway(self, guild_id: int, channel_id: int, host_id: int, prize: str, winners: int, ends_at: float,
                     details: str = "", required_role: int | None = None) -> int:
        return self._insert("INSERT INTO giveaways (guild_id, channel_id, host_id, prize, details, winners, "
                            "required_role, ends_at, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (guild_id, channel_id, host_id, prize[:200], details[:1000], max(1, min(winners, 20)),
                             required_role, ends_at, time.time()))

    def giveaway(self, giveaway_id: int) -> dict | None:
        rows = self._read(f"SELECT {', '.join(self.GIVEAWAY_COLUMNS)} FROM giveaways WHERE id = ?", (giveaway_id,))
        return self._giveaway(rows[0]) if rows else None

    def giveaway_by_message(self, message_id: int) -> dict | None:
        rows = self._read(f"SELECT {', '.join(self.GIVEAWAY_COLUMNS)} FROM giveaways WHERE message_id = ?",
                          (message_id,))
        return self._giveaway(rows[0]) if rows else None

    def giveaways(self, guild_id: int, limit: int = 50) -> list[dict]:
        """Running ones first (soonest ending), then the newest finished."""
        rows = self._read(f"SELECT {', '.join(self.GIVEAWAY_COLUMNS)} FROM giveaways WHERE guild_id = ? "
                          "ORDER BY ended = 0 DESC, CASE WHEN ended = 0 THEN ends_at ELSE -created_at END LIMIT ?",
                          (guild_id, limit))
        return [self._giveaway(r) for r in rows]

    def due_giveaways(self, now: float) -> list[dict]:
        rows = self._read(f"SELECT {', '.join(self.GIVEAWAY_COLUMNS)} FROM giveaways WHERE ended = 0 AND ends_at <= ?",
                          (now,))
        return [self._giveaway(r) for r in rows]

    def update_giveaway(self, giveaway_id: int, **changes) -> None:
        allowed = {"message_id", "ended", "winner_ids", "ends_at", "prize", "details", "winners"}
        changes = {k: v for k, v in changes.items() if k in allowed}
        if "winner_ids" in changes and not isinstance(changes["winner_ids"], str):
            changes["winner_ids"] = ",".join(str(int(x)) for x in changes["winner_ids"])
        if not changes:
            return
        sets = ", ".join(f"{k} = ?" for k in changes)
        self._write(f"UPDATE giveaways SET {sets} WHERE id = ?", (*changes.values(), giveaway_id))

    def toggle_entry(self, giveaway_id: int, user_id: int) -> bool:
        """Enter, or leave if already in. True: entered now."""
        with self._lock:
            gone = self._conn.execute("DELETE FROM giveaway_entries WHERE giveaway_id = ? AND user_id = ?",
                                      (giveaway_id, user_id)).rowcount
            if not gone:
                self._conn.execute("INSERT INTO giveaway_entries VALUES (?, ?)", (giveaway_id, user_id))
            self._conn.commit()
        return not gone

    def entries(self, giveaway_id: int) -> list[int]:
        return [int(r[0]) for r in self._read("SELECT user_id FROM giveaway_entries WHERE giveaway_id = ?",
                                              (giveaway_id,))]

    def entry_count(self, giveaway_id: int) -> int:
        return int(self._read("SELECT COUNT(*) FROM giveaway_entries WHERE giveaway_id = ?", (giveaway_id,))[0][0])

    # Ticket history: one row per closed ticket, for staff stats

    def record_ticket(self, guild_id: int, number: int, **fields) -> None:
        cols = ("kind", "opener_id", "opened_at", "closed_at", "first_response", "responder_id", "claimed_by",
                "closed_by", "messages", "transcript_id")
        values = {k: fields.get(k) for k in cols if k in fields}
        names = ", ".join(("guild_id", "number", *values))
        marks = ", ".join("?" for _ in range(len(values) + 2))
        updates = ", ".join(f"{k} = excluded.{k}" for k in values) or "number = number"
        self._write(f"INSERT INTO ticket_history ({names}) VALUES ({marks}) "
                    f"ON CONFLICT (guild_id, number) DO UPDATE SET {updates}", (guild_id, number, *values.values()))

    def rate_ticket(self, guild_id: int, number: int, stars: int, comment: str | None = None) -> bool:
        if comment is None:
            return self._write("UPDATE ticket_history SET rating = ? WHERE guild_id = ? AND number = ?",
                               (max(1, min(5, stars)), guild_id, number)) > 0
        return self._write("UPDATE ticket_history SET rating = ?, comment = ? WHERE guild_id = ? AND number = ?",
                           (max(1, min(5, stars)), comment[:500], guild_id, number)) > 0

    def ticket_rows(self, guild_id: int, since: float = 0) -> list[dict]:
        cols = ("number", "kind", "opener_id", "opened_at", "closed_at", "first_response", "responder_id",
                "claimed_by", "closed_by", "messages", "rating", "comment", "transcript_id")
        rows = self._read(f"SELECT {', '.join(cols)} FROM ticket_history WHERE guild_id = ? AND closed_at >= ? "
                          "ORDER BY closed_at DESC", (guild_id, since))
        return [dict(zip(cols, r)) for r in rows]

    # Marriages and gifts (!marry, !gift)

    def spouse(self, guild_id: int, user_id: int) -> dict | None:
        """{"partner", "ring", "since"} for someone married in this server, else None."""
        rows = self._read("SELECT a, b, ring, since FROM marriages WHERE guild_id = ? AND (a = ? OR b = ?)",
                          (guild_id, user_id, user_id))
        if not rows:
            return None
        a, b, ring, since = rows[0]
        return {"partner": b if a == user_id else a, "ring": ring, "since": since}

    def marry(self, guild_id: int, one: int, two: int, ring: str, now: float = 0.0) -> bool:
        """Marry two people. False if either is already married (nothing changes then)."""
        a, b = sorted((int(one), int(two)))
        with self._lock:
            taken = self._conn.execute("SELECT 1 FROM marriages WHERE guild_id = ? AND (a IN (?, ?) OR b IN (?, ?))",
                                       (guild_id, a, b, a, b)).fetchone()
            if taken:
                return False
            self._conn.execute("INSERT INTO marriages (guild_id, a, b, ring, since) VALUES (?, ?, ?, ?, ?)",
                               (guild_id, a, b, ring, now or time.time()))
            self._conn.commit()
        return True

    def divorce(self, guild_id: int, user_id: int) -> int | None:
        """End someone's marriage. Returns the ex's id, or None if they weren't married."""
        found = self.spouse(guild_id, user_id)
        if found is None:
            return None
        self._write("DELETE FROM marriages WHERE guild_id = ? AND (a = ? OR b = ?)", (guild_id, user_id, user_id))
        return found["partner"]

    def add_gift(self, guild_id: int, giver: int, receiver: int, gift: str, now: float = 0.0) -> None:
        self._write("INSERT INTO love_gifts (guild_id, giver, receiver, gift, at) VALUES (?, ?, ?, ?, ?)",
                    (guild_id, giver, receiver, gift, now or time.time()))

    def gifts_given(self, guild_id: int, giver: int, gift: str, since: float) -> int:
        rows = self._read("SELECT COUNT(*) FROM love_gifts WHERE guild_id = ? AND giver = ? AND gift = ? AND at >= ?",
                          (guild_id, giver, gift, since))
        return int(rows[0][0])

    def gifts_between(self, guild_id: int, one: int, two: int) -> int:
        rows = self._read("SELECT COUNT(*) FROM love_gifts WHERE guild_id = ? AND ((giver = ? AND receiver = ?) OR "
                          "(giver = ? AND receiver = ?))", (guild_id, one, two, two, one))
        return int(rows[0][0])

    # Pictures uploaded in the embed studio

    MEDIA_COLUMNS = ("id", "guild_id", "kind", "size", "width", "height", "name", "uploader", "created")

    def add_media(self, media_id: str, guild_id: int, kind: str, data: bytes, *, width: int = 0, height: int = 0,
                  name: str = "", uploader: int = 0, now: float = 0.0) -> None:
        self._write("INSERT INTO media (id, guild_id, kind, size, width, height, name, uploader, created, data) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (media_id, guild_id, kind, len(data), width, height, name[:80], uploader, now or time.time(),
                     data))

    def media_file(self, media_id: str) -> tuple[str, bytes] | None:
        """(kind, bytes) for one upload, for serving it."""
        rows = self._read("SELECT kind, data FROM media WHERE id = ?", (media_id,))
        return (rows[0][0], bytes(rows[0][1])) if rows else None

    def media_list(self, guild_id: int) -> list[dict]:
        rows = self._read(f"SELECT {', '.join(self.MEDIA_COLUMNS)} FROM media WHERE guild_id = ? "
                          "ORDER BY created DESC", (guild_id,))
        return [dict(zip(self.MEDIA_COLUMNS, row)) for row in rows]

    def media_used(self, guild_id: int) -> tuple[int, int]:
        """(how many uploads, total bytes) for a server."""
        rows = self._read("SELECT COUNT(*), COALESCE(SUM(size), 0) FROM media WHERE guild_id = ?", (guild_id,))
        return int(rows[0][0]), int(rows[0][1])

    def delete_media(self, guild_id: int, media_id: str) -> bool:
        return self._write("DELETE FROM media WHERE guild_id = ? AND id = ?", (guild_id, media_id)) > 0

    # Daily counters for the dashboard's insights

    def bump_stats(self, rows: list[tuple[int, str, str, str, int]]) -> None:
        """Add (guild, day, metric, key, amount) counts in one go."""
        if not rows:
            return
        with self._lock:
            self._conn.executemany(
                "INSERT INTO daily_stats (guild_id, day, metric, key, value) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT (guild_id, day, metric, key) DO UPDATE SET value = value + excluded.value", rows)
            self._conn.commit()

    def stats(self, guild_id: int, since_day: str, metrics: tuple[str, ...] | None = None) -> list[tuple]:
        """(day, metric, key, value) rows from `since_day` on."""
        if metrics:
            marks = ", ".join("?" for _ in metrics)
            return self._read(f"SELECT day, metric, key, value FROM daily_stats WHERE guild_id = ? AND day >= ? "
                              f"AND metric IN ({marks})", (guild_id, since_day, *metrics))
        return self._read("SELECT day, metric, key, value FROM daily_stats WHERE guild_id = ? AND day >= ?",
                          (guild_id, since_day))

    def first_stats_day(self, guild_id: int) -> str | None:
        rows = self._read("SELECT MIN(day) FROM daily_stats WHERE guild_id = ?", (guild_id,))
        return rows[0][0] if rows and rows[0][0] else None

    def prune_stats(self, before_day: str) -> int:
        return self._write("DELETE FROM daily_stats WHERE day < ?", (before_day,))

    def mod_case_rows(self, guild_id: int, since: float) -> list[tuple[str, float, int]]:
        return [(a, float(t), int(u)) for a, t, u in self._read(
            "SELECT action, created_at, user_id FROM mod_cases WHERE guild_id = ? AND created_at >= ?",
            (guild_id, since))]

    def join_rows(self, guild_id: int, since: float) -> list[tuple[int, str, str, float]]:
        return [(int(i or 0), n or "", k or "", float(t)) for i, n, k, t in self._read(
            "SELECT inviter_id, inviter_name, kind, joined_at FROM joins WHERE guild_id = ? AND joined_at >= ?",
            (guild_id, since))]

    # Ticket transcripts: the readable page behind a closed ticket's "View transcript" link.

    def save_transcript(self, guild_id: int, channel_id: int, number: int, opener_id: int, name: str,
                        messages: int, page: str) -> str:
        ident = secrets.token_urlsafe(12)
        self._write("INSERT INTO ticket_transcripts (id, guild_id, channel_id, number, opener_id, name, messages, html, "
                    "created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (ident, guild_id, channel_id, number, opener_id, name[:100], messages, page, time.time()))
        return ident

    def transcript(self, ident: str) -> dict | None:
        rows = self._read("SELECT id, guild_id, channel_id, number, opener_id, name, messages, html, created_at "
                          "FROM ticket_transcripts WHERE id = ?", (ident,))
        if not rows:
            return None
        keys = ("id", "guild_id", "channel_id", "number", "opener_id", "name", "messages", "html", "created_at")
        return dict(zip(keys, rows[0]))

    def transcripts(self, guild_id: int, limit: int = 30) -> list[dict]:
        """The newest transcripts of a server, without their pages."""
        keys = ("id", "number", "opener_id", "name", "messages", "created_at")
        rows = self._read("SELECT id, number, opener_id, name, messages, created_at FROM ticket_transcripts "
                          "WHERE guild_id = ? ORDER BY created_at DESC LIMIT ?", (guild_id, limit))
        return [dict(zip(keys, row)) for row in rows]

    def home_guilds(self, user_id: int) -> list[int]:
        """Servers where SYKE knows this person, best first: most recent bond, then most messages."""
        order: list[int] = []
        for (guild_id,) in self._read("SELECT guild_id FROM persona_bonds WHERE user_id = ? "
                                      "ORDER BY updated DESC", (user_id,)):
            if guild_id not in order:
                order.append(guild_id)
        for (guild_id,) in self._read("SELECT guild_id FROM corpus WHERE author_id = ? GROUP BY guild_id "
                                      "ORDER BY COUNT(*) DESC", (user_id,)):
            if guild_id not in order:
                order.append(guild_id)
        return order

    def latest_name(self, guild_id: int, user_id: int) -> str:
        """The name this person had in their latest stored message here ('' if none)."""
        rows = self._read("SELECT author_name FROM corpus WHERE guild_id = ? AND author_id = ? AND author_name != '' "
                          "ORDER BY created_at DESC LIMIT 1", (guild_id, user_id))
        return rows[0][0] if rows else ""

    # Everyone SYKE has a DM conversation with (Discord can't list a bot's DMs, so SYKE keeps its own list)

    def note_dm(self, user_id: int, name: str, at: float, count: int = 1) -> None:
        self._write("INSERT INTO dm_contacts (user_id, name, first_at, last_at, messages) VALUES (?, ?, ?, ?, ?) "
                    "ON CONFLICT(user_id) DO UPDATE SET name = CASE WHEN excluded.name != '' THEN excluded.name "
                    "ELSE name END, first_at = MIN(first_at, excluded.first_at), "
                    "last_at = MAX(last_at, excluded.last_at), messages = messages + excluded.messages",
                    (user_id, name or "", at, at, count))

    def dm_contacts(self) -> list[tuple[int, str, float, float, int]]:
        """(user_id, name, first_at, last_at, messages), most recent first."""
        return [tuple(r) for r in self._read(
            "SELECT user_id, name, first_at, last_at, messages FROM dm_contacts ORDER BY last_at DESC", ())]

    def author_names(self, guild_id: int, limit: int = 2000) -> list[str]:
        """Names people here have had (most recent per person), for spotting names in messages."""
        return [r[0] for r in self._read(
            "SELECT author_name FROM corpus WHERE guild_id = ? AND author_name != '' GROUP BY author_id "
            "ORDER BY MAX(created_at) DESC LIMIT ?", (guild_id, limit))]

    def corpus_count(self, guild_id: int) -> int:
        rows = self._read("SELECT COUNT(*) FROM corpus WHERE guild_id = ?", (guild_id,))
        return rows[0][0] if rows else 0

    # People who said they're under 18 (everywhere, not per server): nothing freaky with them, ever

    def mark_minor(self, user_id: int, why: str) -> None:
        self.add_memory(0, user_id, "minor", why[:200])

    def is_minor(self, user_id: int) -> bool:
        return bool(self._read("SELECT 1 FROM syke_memory WHERE guild_id = 0 AND user_id = ? AND kind = 'minor' "
                               "LIMIT 1", (user_id,)))

    def recent_texts(self, guild_id: int, since: float, limit: int = 60000) -> list[tuple[str, int, float]]:
        """(content, author_id, created_at) of messages here since `since`, newest first."""
        return [tuple(r) for r in self._read(
            "SELECT content, author_id, created_at FROM corpus WHERE guild_id = ? AND created_at >= ? "
            "ORDER BY created_at DESC LIMIT ?", (guild_id, since, limit))]

