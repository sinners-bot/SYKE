"""Server settings the dashboard can change: one declared list of sections and fields, so reading, checking,
saving and the audit post all follow the same rules.

Each field reads and writes the same storage the Discord commands use, so the bot and the website always agree.
Every value is checked here before it's saved: channels must be text channels SYKE can post in, roles must be ones
SYKE can hand out and that sit below the admin's own top role, numbers stay in range. Each save is posted to the
server's log channel with who changed what.
"""

from __future__ import annotations

import contextlib
import re
from dataclasses import dataclass, field
from typing import Any, Callable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

import discord

TEXT_KINDS = (discord.ChannelType.text, discord.ChannelType.news)
MAX_WORDS = 200


class Invalid(ValueError):
    """A value the dashboard sent that can't be saved; the message is shown next to the field."""

    def __init__(self, field_key: str, message: str) -> None:
        super().__init__(message)
        self.field = field_key


@dataclass
class Field:
    key: str
    type: str      # channel, channels, voice, category, role, roles, bool, text, longtext, number, words,
                   # timezone, colour, select, url
    label: str
    get: Callable[[Any, Any], Any]
    set: Callable[[Any, Any, Any], None]
    help: str = ""
    max: int = 0                  # text length, or number maximum
    min: int = 0
    placeholder: str = ""
    options: tuple[tuple[str, str], ...] = ()     # (value, label) for select
    any_role: bool = False        # roles SYKE only points at (never hands out): any role, mod powers or not


@dataclass
class Section:
    key: str
    icon: str
    name: str
    blurb: str
    fields: list[Field] = field(default_factory=list)
    systems: tuple[str, ...] = ()  # switchboard rows that open this section
    action: str = ""               # an optional "post the panel again" button
    after: Callable[[Any, Any], None] | None = None   # tidy-up once every change in a save is written
    studio: str = ""               # the embed studio panel that designs this section's message
    studio_fields: tuple[str, ...] = ()   # fields the studio edits instead (the form leaves them out)


def cfg_get(key: str, name: str, default=None):
    return lambda st, g: st.get_config(g.id, key).get(name, default)


def cfg_set(key: str, name: str):
    return lambda st, g, v: st.update_config(g.id, key, **{name: v})


def _kind(name: str):
    def get(st, g):
        return bool(((st.get_config(g.id, "tickets").get("kinds") or {"support": {"on": True}}).get(name) or {})
                    .get("on")) if name == "support" else \
            (((st.get_config(g.id, "tickets").get("kinds") or {}).get(name) or {}).get("role"))

    def put(st, g, v):
        kinds = {k: dict(x) for k, x in (st.get_config(g.id, "tickets").get("kinds") or
                                         {"support": {"on": True}}).items()}
        entry = kinds.setdefault(name, {})
        if name == "support":
            entry["on"] = bool(v)
        else:
            entry.update(on=bool(v), role=v) if v else entry.update(on=False, role=None)
        st.update_config(g.id, "tickets", kinds=kinds)
    return get, put


def _ticket_roles_get(st, g) -> list[int]:
    from .tickets import staff_ids
    return sorted(staff_ids(st.get_config(g.id, "tickets")))


def _ticket_roles_set(st, g, value) -> None:
    st.update_config(g.id, "tickets", staff=None, staff_roles=list(value or [])[:10])


def _one_ticket_kind(st, g) -> None:
    """A panel with no buttons is useless: if every ticket type ended up off, support comes back on."""
    kinds = st.get_config(g.id, "tickets").get("kinds") or {}
    if kinds and not any((x or {}).get("on") for x in kinds.values()):
        st.update_config(g.id, "tickets", kinds={**kinds, "support": {"on": True}})


def _kind_extra(name: str, slot: str, many: bool = False):
    def get(st, g):
        value = (((st.get_config(g.id, "tickets").get("kinds") or {}).get(name) or {}).get(slot))
        return (value or [None])[0] if many else value

    def put(st, g, v):
        kinds = {k: dict(x) for k, x in (st.get_config(g.id, "tickets").get("kinds") or
                                         {"support": {"on": True}}).items()}
        kinds.setdefault(name, {})[slot] = ([v] if v else []) if many else v
        st.update_config(g.id, "tickets", kinds=kinds)
    return get, put


def _channel_map(key: str, default: dict):
    """A config of {channel id: settings} (media-only, auto-thread) shown as a list of channels."""
    def get(st, g):
        return [int(c) for c in (st.get_config(g.id, key).get("channels") or {})]

    def put(st, g, value):
        old = st.get_config(g.id, key).get("channels") or {}
        st.update_config(g.id, key, channels={str(c): old.get(str(c)) or dict(default) for c in value or []})
    return get, put


def _hex_get(key: str, name: str):
    def get(st, g):
        value = st.get_config(g.id, key).get(name)
        return f"#{value:06x}" if isinstance(value, int) else None
    return get


def _verify(slot: str):
    index = {"role_id": 0, "remove_role_id": 1, "channel_id": 2, "text": 3}[slot]
    return (lambda st, g: st.verification(g.id)[index],
            lambda st, g, v: st.update_verification(g.id, **{slot: v}))


SECTIONS: list[Section] = [
    Section("general", "⚙️", "General", "How SYKE answers in this server.", [
        Field("prefix", "text", "Command prefix", lambda st, g: st.prefix(g.id) or "",
              lambda st, g, v: st.set_prefix(g.id, v or None), "What goes before commands, like ! in !help.", max=5,
              placeholder="!"),
        Field("timezone", "timezone", "Timezone", lambda st, g: st.timezone(g.id) or "",
              lambda st, g, v: st.set_timezone(g.id, v or "UTC"), "Used for birthdays, awards and reminders.",
              placeholder="Europe/Vienna"),
        Field("leaderboards", "bool", "Public leaderboards", cfg_get("dashboard", "public", False),
              cfg_set("dashboard", "public"), "A page anyone with the link can open: top counters, word chainers "
              "and badge collectors. Members who opted out of SYKE are left off."),
    ]),
    Section("welcome", "👋", "Welcome cards", "The card SYKE posts when someone is verified.", [
        Field("channel", "channel", "Channel", cfg_get("welcome", "channel"), cfg_set("welcome", "channel"),
              "Leave empty to switch welcome cards off."),
        Field("title", "text", "Title", cfg_get("welcome", "title", ""), cfg_set("welcome", "title"),
              "{name} and {server} are filled in.", max=200, placeholder="Welcome to {server}, {name} 👋"),
        Field("text", "longtext", "Message", cfg_get("welcome", "text", ""), cfg_set("welcome", "text"),
              "{mention}, {name}, {server}, {count} and {roast} are filled in.", max=2000),
        Field("ping", "bool", "Ping the new member", cfg_get("welcome", "ping", True), cfg_set("welcome", "ping")),
        Field("thumbnail", "bool", "Show their avatar", cfg_get("welcome", "thumbnail", True),
              cfg_set("welcome", "thumbnail")),
        Field("colour", "colour", "Card colour", _hex_get("welcome", "colour"), cfg_set("welcome", "colour")),
        Field("image", "url", "Big picture", cfg_get("welcome", "image", ""), cfg_set("welcome", "image"),
              "A link to an image or GIF shown under the card.", max=500, placeholder="https://"),
        Field("footer", "text", "Footer", cfg_get("welcome", "footer", ""), cfg_set("welcome", "footer"),
              max=200),
        Field("roles_channel", "channel", "Roles channel", cfg_get("welcome", "roles_channel"),
              cfg_set("welcome", "roles_channel"), "Mentioned in the card so new people find their roles."),
        Field("colors_channel", "channel", "Colours channel", cfg_get("welcome", "colors_channel"),
              cfg_set("welcome", "colors_channel")),
    ], systems=("welcome",), studio="welcome",
       studio_fields=("title", "text", "thumbnail", "colour", "image", "footer")),
    Section("verify", "✅", "Verification", "The Verify button: which role it gives and where it lives.", [
        Field("role_id", "role", "Verified role", *_verify("role_id"), help="Leave empty to switch the button off."),
        Field("remove_role_id", "role", "Role to take away", *_verify("remove_role_id"),
              help="Optional, like an Unverified role."),
        Field("channel_id", "channel", "Verify channel", *_verify("channel_id"),
              help="Where the button is. Empty means any channel."),
        Field("text", "longtext", "Panel text", *_verify("text"), help="What the Verify panel says.", max=1500),
        Field("verifiers", "roles", "Who can use !verify", cfg_get("verify_roles", "roles", []),
              cfg_set("verify_roles", "roles"),
              "Besides people with Manage Server, these roles can verify members with !verify @member.",
              any_role=True),
        Field("allow_self", "bool", "Members can verify themselves with !verify",
              cfg_get("verify_roles", "allow_self", False), cfg_set("verify_roles", "allow_self"), "Off: members use the Verify button, and !verify is staff-only."),
    ], systems=("verify",), action="verify_panel", studio="verify", studio_fields=("text",)),
    Section("joinleave", "🚪", "Joins and leaves", "Announcements when people join or leave.", [
        Field("join_channel", "channel", "Joins", cfg_get("memberlog", "join_channel"),
              cfg_set("memberlog", "join_channel")),
        Field("leave_channel", "channel", "Leaves", cfg_get("memberlog", "leave_channel"),
              cfg_set("memberlog", "leave_channel")),
        Field("join_text", "longtext", "Join message", cfg_get("memberlog", "join_text", ""),
              cfg_set("memberlog", "join_text"), "Empty uses SYKE's card. {mention}, {name}, {server}, {count} work.",
              max=1500),
        Field("leave_text", "longtext", "Leave message", cfg_get("memberlog", "leave_text", ""),
              cfg_set("memberlog", "leave_text"), max=1500),
    ]),
    Section("birthdays", "🎂", "Birthdays", "SYKE wishes members a happy birthday on the day.", [
        Field("channel", "channel", "Birthday channel", cfg_get("birthdays", "channel"),
              cfg_set("birthdays", "channel"), "Empty switches the wishes off."),
        Field("role", "role", "Birthday role", cfg_get("birthdays", "role"), cfg_set("birthdays", "role"),
              "Worn for 24 hours on their birthday."),
    ]),
    Section("boosts", "💎", "Boosts", "Thank people who boost the server.", [
        Field("channel", "channel", "Thank-you channel", cfg_get("boosts", "channel"), cfg_set("boosts", "channel")),
        Field("message", "longtext", "Message", cfg_get("boosts", "message", ""), cfg_set("boosts", "message"),
              "Empty uses SYKE's card. {mention}, {name}, {server} work.", max=1500),
    ]),
    Section("starboard", "⭐", "Starboard", "Messages with enough stars get reposted in a hall of fame.", [
        Field("channel", "channel", "Starboard channel", cfg_get("starboard", "channel"),
              cfg_set("starboard", "channel"), "Empty switches the starboard off."),
        Field("threshold", "number", "Stars needed", cfg_get("starboard", "threshold", 3),
              cfg_set("starboard", "threshold"), min=1, max=100),
        Field("emoji", "emoji", "Emoji", cfg_get("starboard", "emoji", "⭐"), cfg_set("starboard", "emoji"),
              "The reaction that counts: an emoji, or a custom one like <:star:123>.", max=60, placeholder="⭐"),
        Field("self", "bool", "Count people starring their own message", cfg_get("starboard", "self", False),
              cfg_set("starboard", "self")),
        Field("bots", "bool", "Allow bots' messages", cfg_get("starboard", "bots", False),
              cfg_set("starboard", "bots")),
    ]),
    Section("channels", "📸", "Media and threads", "Picture-only channels, and channels where every post gets a "
            "thread.", [
        Field("mediaonly", "channels", "Media-only channels", *_channel_map("mediaonly", {"links": False, "warn": True}),
              help="Text gets removed; pictures, videos and files stay."),
        Field("autothread", "channels", "Auto-thread channels", *_channel_map("autothread", {"archive": 1440}),
              help="Every post gets its own thread for comments."),
    ], systems=("mediaonly",)),
    Section("voicemaster", "🔊", "VoiceMaster", "Join to Create: everyone who joins the hub gets their own voice "
            "channel.", [
        Field("hub", "voice", "Join to Create channel", cfg_get("voicemaster", "hub"), cfg_set("voicemaster", "hub"),
              "Empty switches VoiceMaster off."),
        Field("category", "category", "Category for new channels", cfg_get("voicemaster", "category"),
              cfg_set("voicemaster", "category")),
    ], systems=("voicemaster",), action="voicemaster_setup"),
    Section("votes", "🗳️", "Votes", "Votes from Top.gg and other listing sites: where they're posted and "
            "what voters get. Connect a site with the vote setup command; SYKE DMs you its webhook details.", [
        Field("channel", "channel", "Post votes in", cfg_get("votes", "channel"), cfg_set("votes", "channel")),
        Field("role", "role", "Role after voting", cfg_get("votes", "role"), cfg_set("votes", "role"),
              "Given for a while after each vote, then taken off."),
        Field("role_hours", "number", "Keep the role for (hours)", cfg_get("votes", "role_hours", 12),
              cfg_set("votes", "role_hours"), min=1, max=168),
        Field("money", "number", "Server money per vote", cfg_get("votes", "money", 0), cfg_set("votes", "money"),
              "Needs the economy on. 0 pays nothing.", min=0, max=1000000),
    ]),
    Section("bump", "📣", "Bump reminder", "Reminds people to bump on DISBOARD and any other listing bot, and to vote again when they can.", [
        Field("enabled", "bool", "Bump reminders", cfg_get("bump", "enabled", False), cfg_set("bump", "enabled")),
        Field("remind_channel", "channel", "Remind in", cfg_get("bump", "remind_channel"),
              cfg_set("bump", "remind_channel"), "Where SYKE pings when it's time to bump."),
        Field("role", "role", "Ping role", cfg_get("bump", "role"), cfg_set("bump", "role")),
    ]),
    Section("autorole", "🎭", "Auto-role", "Roles every new member gets.", [
        Field("humans", "roles", "Roles for new members", cfg_get("autorole", "humans", []),
              cfg_set("autorole", "humans"), "Plain member roles only, nothing with mod powers. For an Unverified "
              "role, also pick it under Verification → Role to take away, so verifying removes it."),
    ], systems=("autorole",)),
    Section("tickets", "🎫", "Tickets", "Private ticket channels with staff, and the panel members open them from.", [
        Field("channel", "channel", "Panel channel", cfg_get("tickets", "channel"), cfg_set("tickets", "channel"),
              "The ticket panel is posted here. Members press a button and the ticket opens straight away."),
        Field("title", "text", "Panel title", cfg_get("tickets", "title"), cfg_set("tickets", "title"),
              "Empty: Need help? (or Talk to staff when there's more than one ticket type).", max=200),
        Field("text", "longtext", "Panel text", cfg_get("tickets", "text"), cfg_set("tickets", "text"),
              "Empty uses SYKE's text. Each ticket type gets its own line under it.", max=2000),
        Field("colour", "colour", "Panel colour", _hex_get("tickets", "colour"), cfg_set("tickets", "colour")),
        Field("image", "url", "Panel banner", cfg_get("tickets", "image"), cfg_set("tickets", "image"),
              "A picture link shown big at the bottom of the panel."),
        Field("mode", "select", "Tickets open as", cfg_get("tickets", "mode", "channels"), cfg_set("tickets", "mode"),
              "Channels work like Ticket Tool: one private channel per ticket, with Reopen and Delete after closing.",
              options=(("channels", "Private channels"), ("threads", "Private threads in the panel channel"))),
        Field("keep", "bool", "Keep closed tickets", cfg_get("tickets", "keep", False), cfg_set("tickets", "keep"),
              "Off: a closed ticket is deleted 10 seconds after closing, once the transcript is saved. On: it "
              "stays for staff to Reopen or Delete."),
        Field("category", "category", "Ticket category", cfg_get("tickets", "category"), cfg_set("tickets", "category"),
              "Where ticket channels go. Empty: SYKE makes 🎫 Tickets with the first ticket."),
        Field("staff_roles", "roles", "Ticket roles", _ticket_roles_get, _ticket_roles_set,
              "Every role here sees all tickets, is pinged when one opens, and can claim, approve and close.",
              any_role=True),
        Field("log", "channel", "Transcripts", cfg_get("tickets", "log"), cfg_set("tickets", "log"),
              "Where closed tickets are saved."),
        Field("autoclose", "select", "Close quiet tickets", lambda st, g: str(st.get_config(g.id, "tickets")
                                                                                .get("autoclose") or 0),
              lambda st, g, v: st.update_config(g.id, "tickets", autoclose=int(v or 0)),
              "A ticket nobody writes in gets a warning, then closes an hour later. Any reply keeps it open.",
              options=(("0", "Never"), ("12", "After 12 hours"), ("24", "After a day"), ("48", "After 2 days"),
                       ("72", "After 3 days"), ("168", "After a week"))),
        Field("ratings", "bool", "Ask for a rating", cfg_get("tickets", "ratings", True),
              cfg_set("tickets", "ratings"), "Members rate their ticket 1-5 stars from the closing DM."),
        Field("support", "bool", "Support tickets", *_kind("support")),
        Field("verify_role", "role", "Verification tickets give", *_kind("verify"),
              help="Empty switches verification tickets off."),
        Field("verify_remove", "role", "…and take away", *_kind_extra("verify", "remove")),
        Field("nsfw_role", "role", "NSFW tickets give", *_kind("nsfw"), help="Empty switches NSFW tickets off."),
        Field("nsfw_block", "role", "Can't ask for NSFW", *_kind_extra("nsfw", "block", many=True),
              help="Your -18 role."),
    ], systems=("tickets",), action="tickets_panel", after=_one_ticket_kind, studio="tickets",
       studio_fields=("title", "text", "colour", "image")),
    Section("levels", "📈", "Chat levels", "XP for chatting, level-up messages and who earns nothing.", [
        Field("announce", "select", "Level-ups go", cfg_get("levels", "announce", "here"),
              cfg_set("levels", "announce"), options=(("here", "Where they leveled up"), ("channel", "One channel"),
                                                      ("dm", "Their DMs"), ("off", "Off: no level-up messages"))),
        Field("announce_channel", "channel", "Level-up channel", cfg_get("levels", "announce_channel"),
              cfg_set("levels", "announce_channel"), "Used when level-ups go to one channel."),
        Field("message", "longtext", "Level-up message", cfg_get("levels", "message", ""),
              cfg_set("levels", "message"), "Empty uses SYKE's. {mention}, {name}, {level} and {server} work.",
              max=1500),
        Field("rate", "select", "XP rate", lambda st, g: f"{float(st.get_config(g.id, 'levels').get('rate') or 1):g}",
              lambda st, g, v: st.update_config(g.id, "levels", rate=float(v or 1)),
              options=(("0.5", "Slow (×0.5)"), ("1", "Normal"), ("1.5", "×1.5"), ("2", "Fast (×2)"),
                       ("3", "Very fast (×3)"))),
        Field("noxp_channels", "channels", "No XP in", cfg_get("levels", "noxp_channels", []),
              cfg_set("levels", "noxp_channels"), "Like bot or spam channels."),
        Field("noxp_roles", "roles", "No XP for", cfg_get("levels", "noxp_roles", []), cfg_set("levels", "noxp_roles"),
              any_role=True),
    ], systems=("levels",)),
    Section("economy", "🪙", "Economy", "The money's name and look, how people earn it, seasons and where SYKE "
            "posts.", [
        Field("singular", "text", "Currency name", cfg_get("money", "singular", "Coin"), cfg_set("money", "singular"),
              "One of it: Petal, Bean, Credit.", max=24, placeholder="Coin"),
        Field("plural", "text", "Plural", cfg_get("money", "plural", "Coins"), cfg_set("money", "plural"),
              max=24, placeholder="Coins"),
        Field("icon", "emoji", "Icon", cfg_get("money", "icon", "🪙"), cfg_set("money", "icon"),
              "One of this server's own emojis looks best.", max=60, placeholder="🪙"),
        Field("shop", "text", "Shop name", cfg_get("money", "shop", "The Shop"), cfg_set("money", "shop"), max=40,
              placeholder="The Shop"),
        Field("shop_tagline", "text", "Shop tagline", cfg_get("money", "shop_tagline", ""),
              cfg_set("money", "shop_tagline"), "A line under the shop's name.", max=80,
              placeholder="Fresh drops every Friday"),
        Field("style", "select", "Picture style", cfg_get("money", "style", "auto"), cfg_set("money", "style"),
              options=(("auto", "Match the server icon"), ("neon", "Neon"), ("pastel", "Pastel"), ("gothic", "Gothic"),
                       ("luxury", "Luxury"), ("minimal", "Minimal"), ("y2k", "Y2K"), ("cozy", "Cozy"))),
        Field("accent", "colour", "Accent colour", _hex_get("money", "accent"), cfg_set("money", "accent"),
              "Leave it empty to take the colour from the server icon."),
        Field("rate", "select", "Earning rate", lambda st, g: f"{float(st.get_config(g.id, 'money').get('rate') or 1):g}",
              lambda st, g, v: st.update_config(g.id, "money", rate=float(v or 1)),
              options=(("0.5", "Slow (×0.5)"), ("1", "Normal"), ("1.5", "×1.5"), ("2", "Fast (×2)"),
                       ("3", "Very fast (×3)"))),
        Field("start", "number", "Starting money", cfg_get("money", "start", 100), cfg_set("money", "start"),
              "What a new wallet opens with.", max=100_000),
        Field("season", "select", "Seasons", cfg_get("money", "season", "month"), cfg_set("money", "season"),
              options=(("month", "Every month"), ("quarter", "Every three months"), ("off", "No seasons"))),
        Field("reset", "bool", "Reset money when a season ends", cfg_get("money", "reset", True),
              cfg_set("money", "reset"), "The top three earners keep a badge either way."),
        Field("announce_channel", "channel", "Economy channel", cfg_get("money", "announce_channel"),
              cfg_set("money", "announce_channel"), "Season podiums, funded goals and bounty wins go here."),
        Field("review_channel", "channel", "Staff review channel", cfg_get("money", "review_channel"),
              cfg_set("money", "review_channel"), "Personal emoji requests (they need this) and items staff hand "
                                                  "over go here."),
        Field("voice_channel", "voice", "Voice channel for rent",
              lambda st, g: (st.get_config(g.id, "money").get("voice_channels") or [None])[0],
              lambda st, g, v: st.update_config(g.id, "money", voice_channels=[v] if v else []),
              "Members can rename it for a day."),
        Field("sticky_channel", "channel", "Channel for bought stickies", cfg_get("money", "sticky_channel"),
              cfg_set("money", "sticky_channel"), "Where a bought sticky message goes."),
        Field("noearn_channels", "channels", "No earning in", cfg_get("money", "noearn_channels", []),
              cfg_set("money", "noearn_channels"), "Like bot or spam channels."),
        Field("noearn_roles", "roles", "No earning for", cfg_get("money", "noearn_roles", []),
              cfg_set("money", "noearn_roles"), any_role=True),
    ], systems=("money",)),
    Section("earning", "💸", "Ways to earn", "Streaks, one-time rewards, drops, salaries, members' designs, invites "
            "and the bank.", [
        Field("streaks", "bool", "Streaks", cfg_get("money", "streaks", True), cfg_set("money", "streaks"),
              "Chatting on days in a row raises pay: ×1.2 at 3 days, ×1.5 at 7, ×1.75 at 14, ×2 at 30."),
        Field("levelup_reward", "number", "Level-up reward (per level)", cfg_get("money", "levelup_reward", 25),
              cfg_set("money", "levelup_reward"), "Reaching level 10 pays ten times this. 0 turns it off.",
              max=10_000),
        Field("badge_reward", "number", "Badge reward", cfg_get("money", "badge_reward", 250),
              cfg_set("money", "badge_reward"), "Paid once for each achievement badge. 0 turns it off.", max=100_000),
        Field("set_reward", "number", "Card set reward", cfg_get("money", "set_reward", 1000),
              cfg_set("money", "set_reward"), "Paid once for finishing a whole card set. 0 turns it off.",
              max=1_000_000),
        Field("drops", "bool", "Money drops", cfg_get("money", "drops", True), cfg_set("money", "drops"),
              "SYKE drops a bag of money in busy chats; the first to grab it gets it."),
        Field("drop_rate", "select", "How often", cfg_get("money", "drop_rate", "normal"), cfg_set("money", "drop_rate"),
              options=(("rare", "Rarely (at most every 2 hours)"), ("normal", "Sometimes (at most hourly)"),
                       ("often", "Often (at most every 25 minutes)"))),
        Field("drop_channels", "channels", "Only drop in", cfg_get("money", "drop_channels", []),
              cfg_set("money", "drop_channels"), "Empty means any busy channel."),
        Field("salary_active", "bool", "Salaries only for active people", cfg_get("money", "salary_active", True),
              cfg_set("money", "salary_active"), "Pay only people who were around that day or week."),
        Field("submissions", "bool", "Members can submit designs", cfg_get("money", "submissions", True),
              cfg_set("money", "submissions"), "Backgrounds and frames members make go to the review channel."),
        Field("royalty", "number", "Creator's cut (%)", cfg_get("money", "royalty", 30), cfg_set("money", "royalty"),
              "What the maker gets from each sale of their design.", max=90),
        Field("invite_reward", "number", "Invite reward", cfg_get("money", "invite_reward", 500),
              cfg_set("money", "invite_reward"), "For each person someone invites who stays a week and chats. 0 turns "
                                                 "it off.", max=1_000_000),
        Field("invite_min_age", "number", "Invited accounts must be at least (days old)",
              cfg_get("money", "invite_min_age", 14), cfg_set("money", "invite_min_age"), "Keeps alt accounts out.",
              max=365),
        Field("invite_messages", "number", "…and send at least (messages)", cfg_get("money", "invite_messages", 5),
              cfg_set("money", "invite_messages"), "Counted messages in their first two weeks.", max=1000),
        Field("interest", "select", "Bank interest", lambda st, g: f"{float(st.get_config(g.id, 'money').get('interest', 2) or 0):g}",
              lambda st, g, v: st.update_config(g.id, "money", interest=float(v or 0)),
              options=(("0", "None"), ("1", "1% a week"), ("2", "2% a week"), ("3", "3% a week"), ("5", "5% a week"))),
        Field("interest_cap", "number", "Most interest a week", cfg_get("money", "interest_cap", 500),
              cfg_set("money", "interest_cap"), "Per person.", max=1_000_000),
    ], systems=("money",)),
    Section("confessions", "💭", "Confessions", "Anonymous posts. Staff can always see who wrote what.", [
        Field("channel", "channel", "Confessions channel", cfg_get("confessions", "channel"),
              cfg_set("confessions", "channel"), "Leave empty to switch confessions off."),
        Field("log", "channel", "Staff log", cfg_get("confessions", "log"), cfg_set("confessions", "log"),
              "Who wrote each confession goes here. Empty uses the message log."),
        Field("images", "bool", "Allow a picture", cfg_get("confessions", "images", False),
              cfg_set("confessions", "images")),
        Field("cooldown", "number", "Seconds between posts", cfg_get("confessions", "cooldown", 60),
              cfg_set("confessions", "cooldown"), "Per member.", max=86400),
    ], systems=("confessions",), action="confess_panel", studio="confessions"),
    Section("games", "🔢", "Counting and word chain", "The two chat games.", [
        Field("counting", "channel", "Counting channel", cfg_get("counting", "channel"),
              cfg_set("counting", "channel"), "Empty switches counting off."),
        Field("wordchain", "channel", "Word-chain channel", cfg_get("wordchain", "channel"),
              cfg_set("wordchain", "channel"), "Empty switches the word chain off."),
        Field("dictionary", "bool", "Only real words in the word chain", cfg_get("wordchain", "dictionary", True),
              cfg_set("wordchain", "dictionary")),
    ], systems=("counting", "wordchain")),
    Section("logs", "📜", "Logs", "Where SYKE reports what happens.", [
        Field("messages", "channel", "Deleted and edited messages", cfg_get("logs", "messages"),
              cfg_set("logs", "messages")),
        Field("members", "channel", "Member changes", cfg_get("logs", "members"), cfg_set("logs", "members"),
              "Nicknames, roles, avatars."),
        Field("modlog", "channel", "Moderation log", lambda st, g: st.modlog_channel(g.id),
              lambda st, g, v: st.set_modlog_channel(g.id, v), "Warns, timeouts, bans."),
        Field("bots", "bool", "Log bots' messages too", cfg_get("logs", "bots", False), cfg_set("logs", "bots")),
        Field("ignore", "channels", "Don't log these channels", cfg_get("logs", "ignore", []),
              cfg_set("logs", "ignore")),
    ], systems=("logs",)),
    Section("automod", "🧹", "Automod", "What SYKE deletes on sight.", [
        Field("filter_on", "bool", "Blocked words", cfg_get("automod", "filter_on", False),
              cfg_set("automod", "filter_on")),
        Field("words", "words", "Words to block", cfg_get("automod", "words", []), cfg_set("automod", "words"),
              "One per line. Catches spaced-out and look-alike spellings too."),
        Field("antispam", "bool", "Anti-spam", cfg_get("automod", "antispam", False), cfg_set("automod", "antispam"),
              "Floods, repeats and mass mentions."),
        Field("filter_action", "select", "When someone uses a blocked word", cfg_get("automod", "filter_action",
              "delete"), cfg_set("automod", "filter_action"),
              options=(("delete", "Delete it"), ("warn", "Delete and warn"), ("timeout", "Delete and time out"))),
        Field("antiinvite", "bool", "Block invite links", cfg_get("automod", "antiinvite", False),
              cfg_set("automod", "antiinvite")),
        Field("antilink", "bool", "Block other links", cfg_get("automod", "antilink", False),
              cfg_set("automod", "antilink")),
        Field("allow_domains", "words", "Links that are fine", cfg_get("automod", "allow_domains", []),
              cfg_set("automod", "allow_domains"), "One site per line, like youtube.com."),
        Field("mention_limit", "number", "Most mentions in one message", cfg_get("automod", "mention_limit", 6),
              cfg_set("automod", "mention_limit"), "Anti-spam deletes messages with more.", min=2, max=50),
    ], systems=("automod",)),
    Section("protection", "🛡️", "Protection", "Stops nukes and raids.", [
        Field("antinuke", "bool", "Anti-nuke", cfg_get("security", "antinuke", False), cfg_set("security", "antinuke"),
              "Stops anyone mass-deleting channels or roles, or mass-banning."),
        Field("antiraid", "bool", "Anti-raid", cfg_get("security", "antiraid", False), cfg_set("security", "antiraid"),
              "Kicks waves of accounts that join at once."),
        Field("backups", "bool", "Daily backups", cfg_get("serverbackup", "auto", False),
              cfg_set("serverbackup", "auto"), "A snapshot of roles and channels every day."),
    ], systems=("security", "backups")),
]
BY_KEY = {s.key: s for s in SECTIONS}
SYSTEM_SECTION = {system: s.key for s in SECTIONS for system in s.systems}
ZONES = sorted(available_timezones())


# --- reading ---------------------------------------------------------------------------------------------------------

def _id(value) -> str | None:
    return str(value) if value else None


def section_json(storage, guild, section: Section) -> dict:
    fields = []
    for f in section.fields:
        value = f.get(storage, guild)
        if f.type in ("channel", "role"):
            value = _id(value)
        elif f.type in ("voice", "category"):
            value = _id(value)
        elif f.type in ("roles", "channels"):
            value = [str(v) for v in value or []]
        fields.append({"key": f.key, "type": f.type, "label": f.label, "help": f.help, "value": value,
                       "max": f.max or None, "min": f.min, "placeholder": f.placeholder,
                       "options": [{"value": v, "label": label} for v, label in f.options] or None,
                       **({"anyRole": True} if f.any_role else {}),
                       **({"studio": True} if f.key in section.studio_fields else {})})
    return {"key": section.key, "icon": section.icon, "name": section.name, "blurb": section.blurb,
            "fields": fields, "action": section.action or None, "studio": section.studio or None}


def server_emojis(guild) -> list[dict]:
    """The server's own emojis for the dashboard's emoji picker: name, the tag to store, a picture and animation."""
    out = []
    for e in getattr(guild, "emojis", ()) or ():
        if not getattr(e, "available", True):       # lost with a boost level
            continue
        animated = bool(getattr(e, "animated", False))
        out.append({"id": str(e.id), "name": e.name, "tag": f"<{'a' if animated else ''}:{e.name}:{e.id}>",
                    "url": f"https://cdn.discordapp.com/emojis/{e.id}.{'gif' if animated else 'png'}?size=64",
                    "animated": animated})
    return out


def choices(guild) -> dict:
    """The channels and roles the pickers offer."""
    from .verify import outranks
    me = guild.me
    top_role = getattr(me, "top_role", None)
    top, top_id = getattr(top_role, "position", 0), getattr(top_role, "id", None)
    channels = []
    for channel in sorted(getattr(guild, "text_channels", []) or [c for c in guild.channels
                                                                    if c.type in TEXT_KINDS],
                          key=lambda c: (getattr(getattr(c, "category", None), "position", -1), c.position)):
        perms = channel.permissions_for(me)
        channels.append({"id": str(channel.id), "name": channel.name,
                         "category": getattr(getattr(channel, "category", None), "name", None),
                         "postable": bool(perms.send_messages and perms.embed_links)})
    roles = []
    for role in sorted(guild.roles, key=lambda r: -r.position):
        if role.is_default() or role.managed:
            continue
        value = getattr(getattr(role, "colour", None), "value", 0) or 0
        roles.append({"id": str(role.id), "name": role.name, "colour": f"#{value:06x}" if value else None,
                      "assignable": not outranks(role.position, role.id, top, top_id)})
    voices = [{"id": str(c.id), "name": c.name, "category": getattr(getattr(c, "category", None), "name", None)}
              for c in getattr(guild, "voice_channels", []) or []]
    categories = [{"id": str(c.id), "name": c.name} for c in getattr(guild, "categories", []) or []]
    return {"channels": channels, "roles": roles, "voices": voices, "categories": categories,
            "emojis": server_emojis(guild)}


# --- checking and saving -----------------------------------------------------------------------------------------------

def clean(guild, member, f: Field, raw):
    """The value to store, or Invalid with what's wrong."""
    from .autorole import dangerous_perms
    from .rolemenus import role_issue
    if f.type == "bool":
        if not isinstance(raw, bool):
            raise Invalid(f.key, "Pick on or off.")
        return raw
    if f.type in ("text", "longtext"):
        text = ("" if raw is None else str(raw)).strip()
        if f.max and len(text) > f.max:
            raise Invalid(f.key, f"Keep it under {f.max} characters.")
        if "@everyone" in text or "@here" in text:
            raise Invalid(f.key, "@everyone and @here aren't allowed here.")
        return text or None
    if f.type == "number":
        try:
            number = int(raw)
        except (TypeError, ValueError):
            raise Invalid(f.key, "That has to be a whole number.") from None
        if number < f.min or (f.max and number > f.max):
            raise Invalid(f.key, f"Pick a number from {f.min} to {f.max}.")
        return number
    if f.type == "words":
        items = raw if isinstance(raw, list) else str(raw or "").splitlines()
        words = []
        for word in items:
            word = str(word).strip().lower()
            if word and word not in words:
                if len(word) > 50:
                    raise Invalid(f.key, "Each word or phrase can be 50 characters at most.")
                words.append(word)
        if len(words) > MAX_WORDS:
            raise Invalid(f.key, f"{MAX_WORDS} words at most.")
        return words
    if f.type == "timezone":
        name = str(raw or "").strip()
        if not name:
            return None
        try:
            ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError):
            raise Invalid(f.key, "That isn't a timezone SYKE knows, like Europe/Vienna or America/New_York.") from None
        return name
    if f.type == "emoji":
        from .rolemenus import parse_emoji
        value, error = parse_emoji(str(raw or ""), guild)
        if error or value is None:
            raise Invalid(f.key, "Use one emoji.")
        return value
    if f.type == "select":
        if raw not in {v for v, _ in f.options}:
            raise Invalid(f.key, "Pick one of the options.")
        return raw
    if f.type == "colour":
        text = str(raw or "").strip().lstrip("#")
        if not text:
            return None
        if not re.fullmatch(r"[0-9a-fA-F]{6}", text):
            raise Invalid(f.key, "Use a hex colour like #ffc738.")
        return int(text, 16)
    if f.type == "url":
        text = str(raw or "").strip()
        if not text:
            return None
        if not re.fullmatch(r"https?://\S+", text) or len(text) > (f.max or 500):
            raise Invalid(f.key, "Use a full link starting with https://.")
        return text
    if f.type in ("voice", "category"):
        if not raw:
            return None
        channel = guild.get_channel(int(raw)) if str(raw).isdigit() else None
        want = discord.ChannelType.voice if f.type == "voice" else discord.ChannelType.category
        if channel is None or channel.type != want:
            raise Invalid(f.key, "Pick a voice channel from this server." if f.type == "voice"
                          else "Pick a category from this server.")
        return channel.id
    if f.type == "channels":
        if not isinstance(raw, list):
            raise Invalid(f.key, "Pick some channels.")
        out = []
        for value in raw[:25]:
            channel = guild.get_channel(int(value)) if str(value).isdigit() else None
            if channel is None or channel.type not in TEXT_KINDS:
                raise Invalid(f.key, "Pick text channels from this server.")
            if channel.id not in out:
                out.append(channel.id)
        return out
    if f.type == "channel":
        if not raw:
            return None
        channel = guild.get_channel(int(raw)) if str(raw).isdigit() else None
        if channel is None or channel.type not in TEXT_KINDS:
            raise Invalid(f.key, "Pick a text channel from this server.")
        perms = channel.permissions_for(guild.me)
        if not (perms.send_messages and perms.embed_links):
            raise Invalid(f.key, f"SYKE can't post in #{channel.name}. Give it Send Messages and Embed Links there.")
        return channel.id
    if f.type in ("role", "roles"):
        values = raw if f.type == "roles" else [raw]
        if f.type == "roles" and not isinstance(values, list):
            raise Invalid(f.key, "Pick some roles.")
        out = []
        for value in values:
            if not value:
                continue
            role = guild.get_role(int(value)) if str(value).isdigit() else None
            if role is None:
                raise Invalid(f.key, "Pick a role from this server.")
            if role.is_default():
                raise Invalid(f.key, "Pick a role, not @everyone.")
            if f.any_role:
                out.append(role.id)
                continue
            issue = role_issue(role, guild, author=member)
            if issue:
                raise Invalid(f.key, issue.replace("**", ""))
            if f.type == "roles" and dangerous_perms(role):
                raise Invalid(f.key, f"{role.name} has moderator powers, so new members can't get it.")
            out.append(role.id)
        if f.type == "roles":
            return out[:10]
        return out[0] if out else None
    raise Invalid(f.key, "SYKE doesn't know that kind of setting.")


def shown(guild, f: Field, value) -> str:
    """A value as words for the audit post."""
    if value in (None, "", []):
        return "nothing"
    if f.type == "bool":
        return "on" if value else "off"
    if f.type == "channel":
        return f"<#{value}>"
    if f.type == "role":
        return f"<@&{value}>"
    if f.type == "roles":
        return ", ".join(f"<@&{v}>" for v in value)
    if f.type in ("channels", "voice", "category"):
        return ", ".join(f"<#{v}>" for v in (value if isinstance(value, list) else [value]))
    if f.type == "colour" and isinstance(value, int):
        return f"#{value:06x}"
    if f.type == "words":
        return f"{len(value)} word(s)"
    text = str(value)
    return text if len(text) <= 80 else text[:79] + "…"


def save(storage, guild, member, section: Section, changes: dict) -> list[str]:
    """Check every change first, then save them all. Returns one line per change for the audit post."""
    fields = {f.key: f for f in section.fields}
    unknown = [k for k in changes if k not in fields]
    if unknown:
        raise Invalid(unknown[0], "That setting doesn't exist.")
    cleaned = {k: clean(guild, member, fields[k], v) for k, v in changes.items()}
    lines = []
    for key, value in cleaned.items():
        f = fields[key]
        before = f.get(storage, guild)
        if f.type in ("channel", "role", "voice", "category") and before:
            before = int(before)
        if f.type == "colour" and isinstance(before, str):
            before = int(before.lstrip("#"), 16)
        if before == value or (before in (None, "", []) and value in (None, "", [])):
            continue
        f.set(storage, guild, value)
        lines.append(f"**{f.label}**: {shown(guild, f, before)} → {shown(guild, f, value)}")
    if lines and section.after is not None:
        section.after(storage, guild)
    return lines


async def audit(storage, guild, user_id: int, section: Section, lines: list[str]) -> None:
    """Tell the server's staff what changed and who did it."""
    if not lines:
        return
    channel_id = storage.get_config(guild.id, "logs").get("messages") or storage.modlog_channel(guild.id)
    channel = guild.get_channel(channel_id) if channel_id else None
    if channel is None:
        return
    from .moderation import embed
    card = embed(f"⚙️ {section.name} changed on the dashboard", f"By <@{user_id}>\n" + "\n".join(lines)[:3800])
    with contextlib.suppress(discord.HTTPException):
        await channel.send(embed=card, allowed_mentions=discord.AllowedMentions.none())
