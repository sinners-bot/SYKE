"""A clean, categorised, interactive help menu for SYKE.

`help()` builds everything from the bot's *live* commands, so signatures,
aliases and descriptions never drift from the real thing. Commands are sorted
into categories by the CATALOG below; a test asserts every registered command
appears in exactly one category, so nothing can silently go undocumented.

The menu is one card (Discord's layout components): a grouped home page, a page per
category (split when long), and a page per command or group (usage, aliases,
sub-commands, who can use it). A category picker plus Home / ◀ / ▶ / Search drive it.
"""

from __future__ import annotations

import contextlib
import difflib
from dataclasses import dataclass, field

import discord
from discord.ext import commands

from .moderation import embed
from .style import BRAND, DOT, header, line, panel, subtext, text

# Access levels, shown on each category and command so people know what they
# can actually run.
EVERYONE = "Everyone"
EMOJIS = "Manage Emojis & Stickers"
MODERATOR = "Moderators"
ADMIN = "Admins (Manage Server)"
OWNER = "SYKE owners"


@dataclass
class Category:
    key: str
    emoji: str
    title: str
    access: str
    blurb: str
    commands: list[str] = field(default_factory=list)
    # Optional richer text / examples for a command, keyed by its name.
    details: dict[str, str] = field(default_factory=dict)
    # Optional grouping for the category page: [(heading, [command, ...]), ...].
    sections: list[tuple[str, list[str]]] = field(default_factory=list)
    # Commands whose access differs from the category's (e.g. an admin command among everyone's).
    access_of: dict[str, str] = field(default_factory=dict)


# Every top-level command/group name belongs to exactly one category.
CATALOG: list[Category] = [
    Category(
        "profile", "🧠", "Profile & Vibes", EVERYONE,
        "SYKE's (gloriously unscientific) read on people, built from what they post.",
        ["profile", "iq", "aura", "meter", "ship", "top", "tldr", "mimic", "dexify"],
        {
            "profile": "The full personality report for someone — traits, a verdict, the works. "
                       "Defaults to you if you don't @mention anyone.",
            "meter": "Rates someone's rizz, menace, simp, clown and aura from how they actually post. "
                     "Defaults to you; `menace` and `simp` are shortcuts to the same card.",
            "ship": "Rates how well two people match from how they chat. "
                    "`ship` alone picks two random members; give one or two @mentions to aim it.",
            "top": "Server leaderboard for a trait. Try: funny, toxic, cringe, freaky, "
                   "serious, chaotic, active, iq, aura.",
            "tldr": "Summarises the recent conversation in this channel so you can catch up fast.",
            "mimic": "SYKE talks like someone, using a Markov chain of their messages. Needs some history — "
                     "run `collect` or `scanme` if it's thin.",
            "dexify": "Reply to a message and SYKE reposts it with dramatic… pedro… pauses.",
        },
    ),
    Category(
        "ai", "🤖", "AI & Chat", EVERYONE,
        "Talk to SYKE. @mention it anywhere and it yaps back in the server's own voice.",
        ["ask", "yap", "talkative"],
        {
            "ask": "Ask SYKE anything, like ChatGPT — works in DMs too. You can also just @mention it.",
            "yap": "Admin toggle: let SYKE chime into conversations on its own, in the server's voice. "
                   "@mention it or reply to it and it always answers.",
            "talkative": "How often SYKE yaps here: `talkative` shows the levels, managers set `talkative 0-7` "
                         "(0 silent … 4 normal … 7 nonstop) or a name like `talkative chill`. Also on `/yap talk:`.",
        },
    ),
    Category(
        "games", "🎮", "Fun & Games", EVERYONE,
        "Little games and text toys to mess around with. Reply to a message or pass your own text.",
        ["guess", "counting", "wordchain", "drunk", "high", "scramble", "zalgo", "uwu", "mock", "keysmash",
         "leet", "stutter", "clap", "reverse", "woke", "afflict", "puppet", "cure", "afflicted"],
        {
            "guess": "\"Who said this?\" — SYKE quotes a real message and you guess the author. "
                     "`guess top` shows the best guessers.",
            "counting": "A counting channel: count up one number each, never twice in a row; a wrong number starts "
                        "it again from 1. Sums count too (`4*5` is 20). SYKE reacts ✅, 💯 every hundred and 🏆 "
                        "past the server's best, and calls out deleted or edited numbers. `counting` shows the next "
                        "number, `counting top` the leaderboard. Admins: `counting #channel`, `counting reset`, "
                        "`counting off`.",
            "wordchain": "A word-chain channel: each word starts with the last letter of the one before "
                         "(`apple` → `egg` → `goat`), real English words only, no repeats, never twice in a row. "
                         "`wordchain top` for the leaderboard. Admins: `wordchain #channel`, `wordchain allow "
                         "<word>`, `wordchain dictionary off` (any word), `wordchain off`.",
            "drunk": "Slurs the text like they've had a few — doubled letters, dropped letters, the odd *hic*.",
            "scramble": "Shuffles the middle of each word but keeps the first and last letter — still readable, barely.",
            "zalgo": "Corrupts the text into c̸u̷r̶s̵e̴d̷ glitch text.",
            "uwu": "Twanslates the text into uwu-speak, wiw faces and aww.",
            "mock": "aLtErNaTiNg mOcKiNg CaPs, SpongeBob style.",
            "keysmash": "Letters collapse into keyboard mash the further along they go.",
            "high": "Spaced-out stoner talk — stretched vowels, filler words, trailing off mid-thought.",
            "leet": "h4ck3r l33tsp34k — swaps letters for lookalike numbers.",
            "stutter": "n-nervous repeated first letters.",
            "clap": "Puts 👏 a 👏 clap 👏 between 👏 every 👏 word.",
            "reverse": "Reverses the whole message, sdrawkcab.",
            "woke": "AI-rewrites the message to be kind and inclusive — slurs become friendly words, hate flips "
                    "to love (e.g. \"I hate X\" → \"I love X\"). Falls back to an affirming slogan without AI.",
            "afflict": "Stick an effect on someone (Manage Messages): every message they send is rewritten in that "
                       "effect, reposted as them via webhook. Their original vanishes instantly, in a way snipe "
                       "bots don't log, and they're locked to plain text — no files, links, embeds, apps, "
                       "reactions, stickers or polls. Effects: drunk, high, scramble, zalgo, uwu, mock, "
                       "keysmash, leet, stutter, clap, reverse, woke, plus:\n"
                       "**censor** (words ████'d or ||spoilered||), **translator** (a random language each time), "
                       "**narrator** (narrated like a novel), **truthserum** (what they *really* meant, underneath), "
                       "**delay** (everything lands 30-60s late), **puppet** (they say lines you queue with "
                       "`puppet`), **hex** (a cursed colour and a 💀 on every message; they can still talk).\n"
                       "Add a duration to make it wear off: `afflict @user narrator 30m`. Puppet lasts 5m by default.",
            "puppet": "Queue lines for a puppeted member: `puppet @user <line>`. Their next message comes out as "
                      "that line. With an empty script they blurt out random embarrassing ones. `puppet @user` "
                      "shows the script.",
            "cure": "Remove a user's affliction: they type normally again and get files, links and apps back.",
            "afflicted": "List everyone who currently has a chat effect stuck on them.",
        },
    ),
    Category(
        "emoji", "😀", "Emojis & Stickers", EMOJIS,
        "Grow your server's emoji and sticker collection in seconds.",
        ["emoji", "sticker", "steal"],
        {
            "emoji": "Add a custom emoji from an attached image, a pasted link, or a replied-to message. "
                     "Sub-commands: `list`, `remove`, `rename`.",
            "sticker": "Same as emoji, but for stickers. Sub-commands: `list`, `remove`, `rename`.",
            "steal": "Reply to any message and SYKE adds all the custom emojis and stickers it used to this server.",
        },
    ),
    Category(
        "mod", "🛡️", "Moderation", MODERATOR,
        "Hands-on moderation tools. Every action is logged as a numbered case.",
        ["timeout", "untimeout", "warn", "warnings", "history", "delwarn", "clearwarns",
         "purge", "slowmode", "lock", "unlock", "kick", "ban", "unban", "tempban", "softban",
         "restrict", "unrestrict", "restrictions", "contaminate", "decontaminate", "contaminated", "modlog", "temprole", "role", "logs"],
        {
            "logs": "Message & member logs — `logs channel #staff-logs` sends deleted, edited and purged messages "
                    "plus nickname and role changes there (`logs messages` / `logs members` to split them). "
                    "`logs ignore #ch` skips a channel, `logs bots on` includes bot messages, `logs off` stops.",
            "role": "Manage roles from chat — `role @member @role` gives it (or takes it off), `role create Gamers #ff0055 hoist`, `role delete @role` (asks first), "
                    "`role rename`, `role colour @role hot pink`, `role icon @role 🎮` (boost level 2), "
                    "`role hoist`, `role pingable`, `role move @role above @other`, `role clone`, "
                    "`role give @member @role`, `role take @member @role`. Anyone can use `role info`, "
                    "`role members` and `role list`. Changing roles needs Manage Roles.",
            "temprole": "Give a role for a while — `temprole @user @role 7d [reason]`; SYKE takes it off when "
                        "the time is up, even after a restart. `temprole list`, `remove @user @role`, `keep @user "
                        "@role` (stop the timer).",
            "contaminate": "Hide every channel and every member from someone: `contaminate @member [2h] [reason]`. "
                           "Their roles are saved and taken off, they get the `SYKE · contaminated` role, and they "
                           "can only see #contamination with the mods. Giving that role by hand works too.",
            "decontaminate": "End a contamination and give their roles back.",
            "contaminated": "Who's contaminated and until when. `contaminated sync` re-hides every channel from "
                            "the role.",
            "timeout": "Temporarily mute a member for a duration like `10m`, `2h`, `1d` (Discord's max is 28 days).",
            "tempban": "Ban a member now and automatically unban them after the given duration.",
            "softban": "Ban then immediately unban — a quick way to kick someone *and* wipe their recent messages.",
            "restrict": "Strip a member of a capability server-wide — images, embeds/links, reactions, "
                        "external emojis, voice, nicknames — without a full mute. `restrict @member images embeds`.",
            "purge": "Bulk-delete recent messages in this channel; add an @member to only delete theirs.",
            "lock": "Stop @everyone from talking in a channel. `unlock` reverses it.",
            "history": "A member's full moderation record — warnings, timeouts, bans and automod cases.",
            "modlog": "Choose the channel every moderation and automod action gets logged to. `modlog off` to stop.",
        },
        access_of={"logs": ADMIN},
    ),
    Category(
        "automod", "🚦", "Automod", ADMIN,
        "Automatic rule-enforcement that runs on every message. Mods are never caught.",
        ["automod", "filter", "links", "antispam"],
        {
            "automod": "Overview of all automod rules, plus `automod ignore @role` to exempt a role and "
                       "`automod toxic #channel` to flag toxic messages for review instead of deleting.",
            "filter": "A word/slur blacklist that can't be dodged: stretched letters (`LUCCIAAA`), leetspeak "
                      "(`1ucia`), look-alike or accented letters, invisible characters and split-up words "
                      "(`l.u.c.i.a`) are caught instantly, and close misspellings (`lucai`) are judged by the AI. "
                      "`filter on`, `filter add <word>`, `filter action delete|warn|timeout`, `filter smart on|off` "
                      "(the AI check), `filter test <text>` to try a message.",
            "links": "Control invites and links. `links invites` blocks Discord invites, `links urls` blocks "
                     "non-allowlisted links, `links allow <domain>` permits one.",
            "antispam": "Catches flooding, repeated messages, mass-mentions and all-caps walls, then times the "
                        "spammer out. Tune with `antispam rate`, `antispam mentions`, `antispam duration`.",
        },
    ),
    Category(
        "security", "🚨", "Server Security", ADMIN,
        "Heavy-duty protection against nukes and raids. Off by default — turn on what you need.",
        ["antinuke", "antiraid", "raidmode", "serverbackup", "permcheck"],
        {
            "permcheck": "A read-only report card of risky permissions and settings — @everyone powers, bots "
                         "with Administrator, crowded admin roles, risky channel overrides, 2FA, verification "
                         "level, and what SYKE itself is missing. Graded A–F; changes nothing.",
            "serverbackup": "Snapshots of roles, channels and permissions — `serverbackup create`, or `auto on` "
                            "for a daily one (last 7 kept). If the server is nuked, the **server owner** runs "
                            "`serverbackup restore <id>`: after a preview it recreates missing roles, categories "
                            "and channels with their permissions and gives roles back to members. It never deletes "
                            "or changes anything that still exists.",
            "antinuke": "Stops a rogue admin or compromised account from nuking the server. If one person mass-deletes "
                        "channels or roles, or mass-bans/kicks members in seconds, SYKE instantly neutralises them "
                        "(strips their roles or bans them). Whitelist people you trust with "
                        "`antinuke whitelist @user`.",
            "antiraid": "Watches for join floods — lots of accounts (often brand-new) joining at once. When it trips, "
                        "SYKE flips on raid mode and kicks or bans the wave. Tune with `antiraid rate` and "
                        "`antiraid age`.",
            "raidmode": "Manually flip raid mode on or off right now — locks the gate on new joiners until you call "
                        "the all-clear, for when you can see a raid coming.",
        },
    ),
    Category(
        "setup", "⚙️", "Setup & Settings", ADMIN,
        "Configure SYKE for your server: verification, welcomes, awards and what it reads.",
        ["verify", "welcome", "awards", "track", "trackall", "untrack", "channels", "prefix", "timezone",
         "rescan", "collect", "panel", "demo", "sample", "autorole", "boosts", "vanityrole", "setupwizard", "bumpreminder", "counter",
         "feature"],
        {
            "feature": "Switch whole features on or off for this server: yap, answers, SYKE's moods, profiles, games, "
                       "social, love, learn, music, SYKE Inc. (the economy), the casino, chat levels and giveaways. "
                       "`feature` lists them; `feature levels on`, `feature casino off`. The dashboard has the same "
                       "switches. Chat levels start off.",
            "setupwizard": "Set up a community server with buttons. Each step can **make it for you**, **use one "
                           "you already have**, or be skipped: staff role, private logs, a welcome channel with a "
                           "pinned Start here guide, verification (button, or a ticket staff approve; optionally hide "
                           "the server until verified), a roles channel (pronouns, age range, pings), a colours "
                           "channel, media-only channels with comment threads (selfies, memes, pets…), VoiceMaster, "
                           "18+ channels with **⚡ Flash n Dash** (posts vanish after 30s, 1m, 5m or 1h; access by an "
                           "NSFW ticket, -18 can't ask), tickets, protection and a member counter. Nothing changes "
                           "until you press Apply, and running it again reuses what's there.",
            "bumpreminder": "DISBOARD bump reminders — `bumpreminder on @Bumpers #bump`. SYKE thanks whoever bumps "
                            "and pings the role two hours later. `bumpreminder top`, `bumpreminder off`.",
            "counter": "Channel names with a live count — `counter add members`, `counter add boosts 💎 {count} "
                       "boosts`. Also humans, bots, channels, roles. Updates every 10 minutes. `counter remove #ch`.",
            "vanityrole": "A role for members with the server's link in their custom status — `vanityrole set "
                          "/yourserver @Supporter`, optional thank-you with `vanityrole channel #ch`. Needs Presence "
                          "Intent on in the Developer Portal plus `SYKE_PRESENCES=1`.",
            "autorole": "Roles everyone gets on join — `autorole @role`, and `autorole bots @role` for bots. "
                        "`autorole unverified` gives every new member an **Unverified** role (SYKE makes it, or "
                        "pass your own) and verifying takes it away again, with the Verify button or an approved "
                        "verification ticket. Waits for Discord's rules screening if the server uses it. Roles "
                        "with dangerous permissions are refused. `autorole remove @role`, `autorole off`.",
            "boosts": "Booster perks — `boosts channel #ch` thanks new boosters there (`boosts message` to customise, "
                      "`boosts test` to preview). `boosts roles on` lets boosters make their own custom role with "
                      "`boostrole`; those roles have no permissions and disappear when the boost ends.",
            "verify": "A one-click verification gate. `verify setup` walks through the role, channel, button and "
                      "wording; members tap the **Verify** button to get in. `verify @member` is for staff: people "
                      "with Manage Server and the roles picked with `verify staff @role`. `verify self on` lets "
                      "members run `verify` on themselves too.",
            "welcome": "Custom welcome messages for new members — title, text, image, colour, pings and links to your "
                       "rules/roles channels. `welcome channel #c` turns it on; `welcome test` previews it.",
            "awards": "Weekly server awards (funniest, most toxic, etc.), posted automatically. "
                      "`awards channel #c` turns them on; `awards now` posts immediately.",
            "channels": "Shows SYKE's current settings and every channel it's reading.",
            "prefix": "Set a custom command prefix, switch to @mention-only, or reset to the default.",
            "panel": "Every setting in one message, changed with menus and buttons, right in Discord. Admins only "
                     "(aliases `admin`, `setup`). `dashboard` has the website, which has much more.",
            "collect": "Reads channel history into SYKE's memory (for mimic, yap, wrapped, timemachine, quotebook, "
                       "racist…). `collect` reads the newest 5,000 messages per watched channel, `collect 20000` "
                       "up to 20,000. `collect since 1y` (or `since 6m`, `since 21.11.2025`) keeps reading back to "
                       "that date, and `collect all` reads everything, with a live progress message. "
                       "`collect #channel since 1y` for one channel.",
        },
        access_of={"autorole": MODERATOR, "counter": MODERATOR},
    ),
    Category(
        "economy", "🏢", "SYKE Inc.", EVERYONE,
        "The server is a company and SYKE is the CEO. Work shifts, get promoted, scheme, and own a subsidiary.",
        ["daily", "weekly", "work", "career", "job", "review", "eotm", "orgchart", "memo", "hustle", "stocks", "pay",
         "balance",
         "deposit", "withdraw", "rich", "shop", "buy", "use", "inventory", "pawn", "rob", "crime", "heist", "jail",
         "bail", "property", "cashup", "economy", "house"],
        {
            "balance": "Your employee badge — title, department, SykeBucks, Credits, offshore money, net worth and "
                       "clearance level (Visitor up to Board Only), hanging in front of your workspace: a cubicle for "
                       "an Intern up to the penthouse for SYKE's Favourite. @mention someone to see theirs. Aliases: "
                       "`badge`, `bal`, `wallet`.",
            "daily": "Payday (`payday`, `salary`): your daily pay, with a payslip. It grows with your title (up to ×3 "
                     "for SYKE's Favourite) and with a streak of consecutive days. Miss two days and the streak is gone.",
            "weekly": "The weekly bonus. Claim every week and it grows by 500 a week (up to 8 weeks); skip a week and "
                      "you're back to week 1.",
            "career": "Your title, points and the promotion ladder: Intern → Associate → Senior Associate → Team Lead "
                      "→ Middle Manager → Director → VP of Vibes → SYKE's Favourite. Each title pays more. Departments: "
                      "Mailroom and Break Room to start, Finance from Associate, HR from Senior Associate, Marketing "
                      "from Team Lead. `career finance` moves you. Aliases: `jobs`, `ladder`.",
            "job": "Work a shift in your department (`clockin`). Mailroom: sort parcels to the right shelf before the "
                   "next one arrives, with combos for a streak. Break Room: the order shows for 3 seconds, then build "
                   "the drink in order. Finance: buy and sell SYKEX as the price ticks. HR and Marketing: one quick "
                   "question. Good shifts earn up to 3 performance points and offer overtime: one more round that "
                   "doubles the shift's pay, or costs half. The result comes with a picture (the conveyor, the drink "
                   "you made, your trade on the chart), and a promotion with a framed certificate. Every 45 minutes.",
            "review": "Your weekly performance review, as a report card: rated on your shifts since the last one (at "
                      "least 3). Exceeds expectations pays a bonus and points; a performance plan costs points and can "
                      "demote you.",
            "eotm": "Employee of the Month: who's leading this month on performance points, and last month's winner's "
                    "portrait. The winner is crowned when the month ends: 5,000 SykeBucks, a gold-framed poster, a "
                    "badge on their employee card and (if an admin set one) a role.",
            "orgchart": "SYKE Inc. here as an org chart (`org`): SYKE at the top and everyone who has worked a shift "
                        "under their title, from Intern to SYKE's Favourite.",
            "memo": "SYKE's company memos: surprise bonuses, pizza parties, mandatory fun, audits, restructurings, an "
                    "IPO or a crash, and all-hands quizzes. `memo` lists the latest. Admins: `memo send [kind]`, "
                    "`memo channel #channel`, `memo every <hours>`, `memo off`, or set it all up in the dashboard.",
            "stocks": "SYKEX (`sykex`), the company stock exchange: SYKE, LOL, VOX, CHIP, NITE and DRMA move every 15 "
                      "minutes with what happens in the server (chat, laughs, voice, casino, late nights, deleted "
                      "messages), all on one board of 24-hour charts. `stocks buy LOL 10`, `stocks sell LOL all`, "
                      "`stocks portfolio`.",
            "work": "A quick office shift (`shift`) for SykeBucks and a performance point. Hourly. Pays more as you get "
                    "promoted; lunch and a spa day boost it too.",
            "hustle": "Moonlight on a side gig (`moonlight`): usually pays, sometimes flops, occasionally HR finds out.",
            "pay": "Wire SykeBucks to a coworker (`wire`). A small processing fee comes off the top.",
            "deposit": "Move SykeBucks to your offshore account (`offshore`). Offshore money can't be taken by expense "
                       "fraud. An audit memo freezes offshore accounts for an hour.",
            "rich": "The SYKE 500 (`syke500`): the richest employees here by net worth, as a magazine cover.",
            "shop": "The company store (`store`): every subsidiary sells something. Scratch cards and desk locks in the "
                    "Company Store, lunch at Syke Catering, a Lucky Tie from Syke Consulting, Lawyer on Retainer and "
                    "a Signed NDA from Syke Legal, a custom nameplate from Syke Design. `store <subsidiary>`.",
            "buy": "Buy an item with SykeBucks: `buy padlock`, `buy scratch 5`. The subsidiary's owner gets 10%.",
            "use": "Use an item: `use scratch`, `use crate`, `use lomein`. A custom nameplate takes a colour: "
                   "`use paintjob #ff3ea5`.",
            "pawn": "Sell items to the Liquidation Dept. (`liquidate`) for 40% (records for 80% of their value).",
            "rob": "Expense fraud (`fraud`): file fake expenses in a coworker's name and pocket 10–30% of their cash on "
                   "hand. A desk lock stops you cold. Get caught and you pay them and spend 30 minutes with HR.",
            "crime": "Corporate espionage (`espionage`): 400–1,200 SykeBucks if it works, a fine and 20–45 minutes "
                     "with HR if it doesn't.",
            "heist": "A hostile takeover (`takeover`): seize half of an owned subsidiary's uncollected profit. Get "
                     "blocked and you pay the owner's legal fees and spend 45 minutes with HR.",
            "jail": "Who's in a meeting with HR (`hr`). While you're there you can't earn or gamble.",
            "bail": "Pay a settlement (`settle`) to Syke Legal to get out of HR early — for you or a coworker. It costs "
                    "more the longer the meeting has left.",
            "property": "The subsidiaries (`subsidiaries`): 11 per server, one owner each. Each earns profit every hour "
                        "(holding a day's worth) plus 10% of every sale. `subsidiaries buy/upgrade/sell`.",
            "cashup": "Collect your dividends (`dividends`): the profit of every subsidiary you own, before someone "
                      "takes it over.",
            "economy": "SYKE's owners only: `economy on`/`off` opens or closes SYKE Inc. here, plus `give`/`take`/"
                       "`reset` wallets. Admins can do the same from the dashboard.",
            "house": "SYKE owners (the Board): run the company in any server — `give`/`take`/`set`/`peek`/`reset` "
                     "wallets, `open`/`close`/`wipe` servers, `terminate` (ban) employees, `hr`/`free`, "
                     "`happyhour <x> [hours]` for a surprise bonus and `maintenance on/off` for the casino.",
        },
        sections=[("Get paid", ["daily", "weekly", "work", "hustle", "pay"]),
                  ("Career", ["career", "job", "review", "eotm", "orgchart", "memo"]),
                  ("Invest", ["stocks"]),
                  ("Badge", ["balance", "deposit", "withdraw", "rich"]),
                  ("Company store", ["shop", "buy", "use", "inventory", "pawn"]),
                  ("Office crime", ["rob", "crime", "heist", "jail", "bail"]),
                  ("Subsidiaries", ["property", "cashup"]),
                  ("The Board", ["economy", "house"])],
        access_of={"economy": OWNER, "house": OWNER},
    ),
    Category(
        "love", "💞", "Love", EVERYONE,
        "Marry, divorce and send gifts. SYKE keeps the marriages, one per person in each server.",
        ["marry", "divorce", "partner", "gift"],
        {
            "marry": "Propose: `marry @someone [ring]`. Nothing happens until they press Yes. Rings: `paper` (free "
                     "bottle-cap), `promise`, `gold`, `diamond`, paid from your cash only if they say yes.",
            "divorce": "End your marriage. One-sided: only you decide. Asks you to confirm.",
            "partner": "Who you (or @someone) are married to: since when, the ring, and how many gifts you've swapped.",
            "gift": "`gift @someone roses`: chocolates, roses, a teddy, perfume or a gold watch, paid from your cash, "
                    "and a free wildflower once a day. `shop chapel` lists them.",
        },
    ),
    Category(
        "community", "🏘️", "Community", EVERYONE,
        "Tickets, quote cards, polls, question boxes, a starboard, sticky messages, scheduled announcements and "
        "self-roles.",
        ["ticket", "quote", "color", "confess", "poll", "starboard", "sticky", "announce", "rolemenu", "voicemaster", "voice", "serverprofile", "joinleave", "autothread", "autodelete", "mediaonly", "boostrole", "embed", "autoresponder", "reactiontrigger", "autoreact",
         "rank", "levels", "giveaway"],
        {
            "rank": "Your chat level, XP, place and progress bar — `rank`, or `rank @member`. Chat levels are off until "
                    "an admin runs `feature levels on`.",
            "levels": "The level leaderboard (`levels 2` for page two). Admins: `levels reward 10 @Regular`, "
                      "`levels channel here|dm|off|#channel`, `levels message 🎉 {mention} hit level {level}`, "
                      "`levels noxp #channel` or `@role`, `levels rate 2`, `levels stack off` (keep only the highest "
                      "reward), `levels set @member 5`, `levels reset @member|everyone`, `levels settings`. A message "
                      "earns 15-25 XP, once a minute.",
            "giveaway": "`giveaway start 1d Nitro` posts a giveaway here with an Enter button; `giveaway start 2h 3w "
                        "Steam keys` picks three winners. `giveaway list`, `giveaway end <id>`, `giveaway reroll <id>`, "
                        "`giveaway cancel <id>`. Needs Manage Server or Manage Events. The dashboard can run them "
                        "too, with a role requirement.",
            "embed": "Embed scripts — `{embed}$v{title: Hi}$v{description: …}$v{color: #8b5cf6}$v{button: Rules && "
                     "https://…}`. `embed preview <script>`, `embed send #ch <script>`, `embed variables`. Works in "
                     "welcome, joinleave, boosts and autoresponder messages too.",
            "autoresponder": "Replies to triggers — `autoresponder add \"ip\" play.server.net` or `autoresponder add "
                             "hello, Hi {user.mention}!`. Flags: `--exact` `--contains` `--start` `--reply` "
                             "`--delete`. Replies can be embed scripts. `list`, `remove <trigger>`, `test <text>`.",
            "reactiontrigger": "React when a word comes up — `reactiontrigger add dead 💀` (up to 3 emojis). "
                               "`list`, `remove <trigger>`.",
            "autoreact": "React to every message in a channel, bots included — `autoreact #suggestions 👍 👎`. "
                         "`autoreact off #ch`.",
            "boostrole": "Boosters: your own role (also `br` / `boosterrole`) — `br create <name> #hex`, then "
                         "`br name`, `br color` (hex with or without #, names like `hot pink`, `random`; two for a gradient, or `holographic`), `br icon <emoji>` (any "
                         "emoji, even from other servers, or an attached image), `br delete`. Admins: `br setup [@role]` turns it on, "
                         "`br baserole @role` picks which role counts as booster (default: Server Booster), "
                         "`br position @role` places every booster role just above that role, "
                         "`br list`, `br revoke @member`, `br off`.",
            "ticket": "Private support tickets. Admins: `ticket setup #channel @staff #logs` posts the ticket panel, "
                      "an embed with a button for each ticket type. Pressing one opens the ticket straight away, no "
                      "questions. Each ticket gets its own private channel in **🎫 Tickets**, seen only "
                      "by the member and the ticket roles, who all get pinged; **Claim** and **Close** buttons "
                      "inside. `ticket staff @Mods @Support` picks the ticket roles (any number). Closing asks first, "
                      "then sends the transcript to the log channel and the member: a **View transcript** button "
                      "(the conversation on the dashboard, for the member and staff only) and a .txt copy. The "
                      "ticket is deleted 10 seconds later "
                      "(**Reopen** stops it). `ticket autodelete off` keeps closed tickets instead, with **Reopen** "
                      "and **Delete** buttons for staff. "
                      "In a ticket: `ticket close [reason]`, `ticket add @member`, `ticket remove @member`. "
                      "Staff: `ticket claim` / `unclaim`, `ticket rename <name>`, `ticket reopen`, `ticket delete`, "
                      "`ticket closerequest` (the member confirms it's sorted), `ticket stats` (first reply times, "
                      "tickets handled and star ratings per staff member). Admins: `ticket autoclose 24` closes "
                      "quiet tickets (warning an hour before), `ticket ratings on|off` asks members for 1-5 stars. "
                      "`ticket mode threads` switches to private threads instead. "
                      "**Ticket types:** `ticket type verify @Verified [@Unverified]` adds a **Verify me** button "
                      "(staff press **Approve** to give the role), `ticket type nsfw @NSFW [@-18]` adds **NSFW "
                      "access** (staff check age, then Approve; the -18 role can't ask and loses NSFW if they pick "
                      "it), `ticket type support off`. Restyle the panel with "
                      "`ticket panel title|text|colour|image <value>` or on the dashboard.",
            "quote": "Reply to any message with `quote` (or right-click it → **Apps** → **Make a quote**) and SYKE turns "
                     "it into a black-and-white quote card with the member's avatar. Buttons switch colour on, flip "
                     "it, or delete it. Admins: `quote channel #quotes` also posts every card there.",
            "poll": "Mods: `poll` (or `/poll create`) opens a form. **Polls**: the question, options one per line, "
                    "how long, and extras (anonymous, pick more than one, hide results until "
                    "the end, vote from a list instead of buttons) and who to ping: @everyone, @here or a role. Votes update live and SYKE predicts the winner, "
                    "then comments on the result when it closes. **Questions** (`/poll question`): people press "
                    "**Answer** and type privately (\"Who would most likely adopt a dog?\"); only admins and mods "
                    "can read the answers, and for name questions SYKE counts who was named most. `poll list`, "
                    "`poll end 12` (or `Q4` for a question).",
            "starboard": "`starboard channel #hall-of-fame` turns it on. Messages with enough ⭐ get reposted there, "
                         "and the count updates live. `starboard threshold 5`, `starboard emoji 🔥`, "
                         "`starboard selfstar on`, `starboard ignore #channel`, `starboard off`.",
            "sticky": "`sticky set #channel <text>` keeps a message at the bottom of a channel: SYKE reposts it a few "
                      "seconds after people stop talking. `sticky remove #channel`, `sticky` lists them.",
            "announce": "`announce add #channel <when> | <message>`. When: `in 2h`, `18:00`, `tomorrow 6pm`, "
                        "`fri 20:00`, `24.12 18:00`; add `daily`, `weekly`, `monthly` or `hourly` to repeat. "
                        "The slash version opens a form for the message. `announce` lists them, "
                        "`announce cancel 3`, `announce test 3`. Times use the server's timezone.",
            "autothread": "Mods: every new message in a channel gets its own thread — `autothread #channel`. "
                          "Optional: a name template (`autothread #ch {name}: {content}`), `archive #ch 1h|1d|3d|1w`, "
                          "`bots #ch on` to thread bot posts too, `off #ch` to stop.",
            "mediaonly": "Mods: a channel for images, videos and GIFs only — `mediaonly #channel`. Text-only posts "
                         "are removed with a short note (captions with media are fine); bots, mods and threads "
                         "are exempt. `links #ch on` allows any link, `warn #ch off` hides the note, `off #ch` "
                         "stops it. Pairs well with `autothread` for comment threads.",
            "autodelete": "Mods: delete messages a set time after they're sent — `autodelete #channel 10m`. "
                          "Add a mode: `all` (default), `humans`, `bots`, or `text` (keeps images/videos/files). Only "
                          "messages sent after it's turned on are touched; pinned messages are never deleted. "
                          "`autodelete off #ch` stops it.",
            "joinleave": "Admins: announce every join and leave in a channel. `joinleave channel #ch` (or `join` / "
                         "`leave` separately), custom lines with `joinmessage` / `leavemessage`, preview with "
                         "`joinleave test`. Join cards show account age, member count and inviter; leave cards "
                         "show how long they stayed and whether they were kicked or banned.",
            "serverprofile": "Admins: change how SYKE looks in this server only. `serverprofile name <name>` sets his "
                             "nickname, `serverprofile bio <text>` his About Me, and `serverprofile avatar` / "
                             "`serverprofile banner` (attach an image, reply to one, or give a link) his picture and "
                             "banner. `serverprofile reset` puts everything back. Other servers are unaffected.",
            "voicemaster": "Join-to-Create voice channels. Admins: `voicemaster setup` makes a hub; joining it "
                           "gives you your own channel with a control panel. `voicemaster hide @role` makes a role "
                           "(e.g. unverified) completely unable to see or join the created channels.",
            "voice": "Control your own Join-to-Create channel: `voice lock`, `unlock`, `hide`, `reveal`, "
                     "`limit <n>`, `name <text>`, `permit/reject @user`, `kick @user`, `claim`, `transfer @user`.",
            "confess": "Anonymous confessions. Press **📝 Confess** in the confessions channel and type into a "
                       "private form; SYKE posts it as a numbered confession with a thread for replies. **💬 Reply "
                       "anonymously** answers without a name, **🚩 Report** tells staff. Members can't see who "
                       "posted; staff can (every post goes to the staff log). Admins: `confess setup #channel "
                       "[#staff-log]`, `confess images on`, `confess cooldown <seconds>`, `confess off`. Staff: "
                       "`confess who <number>`, `confess delete <number>`, `confess ban @member`.",
            "color": "Name colours, like Color-Chan. The colour channel shows the list as a picture (numbered, "
                     "with names and hex codes) and a dropdown with a swatch beside every colour, plus 🎲 Random and "
                     "✖️ Remove. Or type `color red`, `color 7`, `color random`, `color remove`, and `color` alone "
                     "to see the list. Servers with Boost Level 2 also get 10 gradients and Holographic. Admins: "
                     "`color setup [#channel]` makes the colours and posts the menu, `color add #ff8800 Tangerine` "
                     "(two hex codes for a gradient, or `holographic`), `color delete <name|number>`, `color refresh` after editing "
                     "the roles in server settings.",
            "rolemenu": "Self-roles. `rolemenu create <title> [buttons|dropdown|reactions] [exclusive]`, then "
                        "`rolemenu add <number> @role 🎮 [label]`. Exclusive menus allow one role at a time. "
                        "`rolemenu colors` sets up the colour list (same as `color setup`). "
                        "Also `rolemenu remove`, `edit`, `delete`.",
        },
        sections=[("Everyone", ["ticket", "quote", "color", "confess", "boostrole", "rank", "levels"]),
                  ("Events", ["giveaway"]),
                  ("Admins", ["poll", "starboard", "sticky", "announce", "rolemenu", "voicemaster", "serverprofile", "joinleave", "autothread", "autodelete", "mediaonly", "embed", "autoresponder", "reactiontrigger", "autoreact"]),
                  ("Voice", ["voice"])],
        access_of={"poll": MODERATOR, "starboard": ADMIN, "sticky": MODERATOR, "announce": ADMIN,
                   "rolemenu": MODERATOR, "voicemaster": MODERATOR, "serverprofile": ADMIN, "joinleave": ADMIN, "autothread": MODERATOR, "autodelete": MODERATOR, "mediaonly": MODERATOR, "embed": MODERATOR, "autoresponder": ADMIN, "reactiontrigger": MODERATOR, "autoreact": MODERATOR,
                   "giveaway": MODERATOR},
    ),
    Category(
        "music", "🎵", "Music", EVERYONE,
        "Play songs in voice from YouTube, Spotify, SoundCloud, Apple Music, Deezer and more.",
        ["play", "playnext", "skip", "queue", "nowplaying", "pause", "resume", "stop", "leave", "join", "volume",
         "loop", "shuffle", "remove", "move", "seek", "clearqueue", "autoplay", "247", "fx", "search", "music",
         "radio", "story", "songquiz", "topsongs", "like", "liked", "blend", "party", "fm", "whoknows"],
        {
            "fm": "Last.fm — `fm set <username>` once, then `fm` (or `fm @user`) for what's playing. "
                  "`fm topartists` / `toptracks` / `topalbums [7d|1m|3m|6m|12m|all]` and `fm chart [period]` "
                  "for a 3×3 album grid.",
            "whoknows": "Who in the server listens to an artist most — `whoknows Frank Ocean`, or just "
                        "`whoknows` for what you're playing. Counts people who linked Last.fm and used `fm` here.",
            "play": "`play <song name or link>`: YouTube, YouTube Music, Spotify (songs, albums, playlists), "
                    "SoundCloud, Apple Music, Deezer, Bandcamp, Twitch, Vimeo, TikTok, Mixcloud, radio streams and "
                    "direct audio links. Playlists queue up to 200 songs. A now-playing card with buttons follows "
                    "each song.",
            "loop": "`loop track` repeats the song, `loop queue` repeats the whole queue, `loop off` stops. "
                    "`loop` alone switches to the next mode.",
            "fx": "Sound effects: `bassboost`, `nightcore`, `vaporwave`, `8d`, `slowed`, `speed`, `karaoke`, `treble`, "
                  "`loud`, `off`.",
            "247": "Stay in the voice channel even when nothing's playing (Manage Channels). Otherwise SYKE leaves "
                   "after 3 idle minutes, or 2 minutes after everyone leaves.",
            "music": "The music commands as slash commands (`/music pause`, `/music loop`…), plus "
                     "`music dj @role` to let only a DJ role control playback.",
            "autoplay": "When the queue runs out, keep playing songs like the last one.",
            "story": "SYKE reads you a story in voice: `story` lists the genres (horror, mystery, sci-fi, fantasy, kids, "
                     "fairy tales…), `story horror` picks one, `story the raven` finds a title. Public-domain "
                     "audiobooks from LibriVox; skip, pause and leave work like music. You can also just ask him: "
                     "\"syke tell us a scary story\".",
            "radio": "Endless music from 75 stations, picked to fit each one (the right upload of the right song, "
                     "never covers, sped-up edits or hour-long mixes): rap (`drill`, `uk`, `deutschrap`, `phonk`), pop (`latin`, `afro`, `anime`), `french`, `italian`, `brazilian`, `persian`, `rock`, `metal`, `indie`, `country`, `reggae`, dance (`house`, "
                     "`techno`, `dnb`, `amapiano`, `jerseyclub`, `disco`), `balkan`, `turkish`, `arabic`, "
                     "`bollywood`, `jazz`, `classical` and moods (`chill`, `lofi`, `sad`, `gym`, `party`, `gaming`, "
                     "`sleep`, `christmas`). `radio` alone lists them all; `radio off` stops it.",
            "like": "Save the song that's playing to your Liked songs (or tap ❤️ Like on the now-playing card; "
                    "anyone can, no DJ rights needed).",
            "liked": "Your own music library, in every server: `liked` (or `liked @user`) shows it with buttons to "
                     "play, shuffle, add songs, edit (remove or move to the top) and clear. Also `liked play`, "
                     "`liked shuffle`, `liked add <song or link>`, `liked remove 3`, `liked move 5 1`, `liked clear`. "
                     "Up to 500 songs. Slash: `/music like`, `/music liked`.",
            "blend": "`blend @friend`: a shared playlist from both of your Liked songs (songs you share first, then "
                     "turns between your picks and theirs) and your taste match score, with buttons to play or "
                     "shuffle it.",
            "party": "`party` starts a listening party in your voice channel: SYKE takes turns playing a song from "
                     "each member's Liked songs. Tap ❤️ Like on songs you love; skips are counted. `party join`, "
                     "`party leave`, and `party end` for the recap (most-liked song, best picks, who skipped most).",
            "songquiz": "SYKE plays 15 seconds of a song in voice; first to type the title wins the round (and "
                        "SykeBucks when SYKE Inc. is open). `songquiz drill 10` for 10 drill songs.",
            "topsongs": "The server's most played songs and biggest DJs: `topsongs`, `topsongs djs month`. "
                        "Also `top songs` and `top djs`.",
        },
        sections=[("Play", ["play", "playnext", "search", "queue", "nowplaying", "radio", "story"]),
                  ("Your library", ["like", "liked", "blend", "party"]),
                  ("Fun", ["songquiz", "topsongs"]),
                  ("Control", ["skip", "pause", "resume", "stop", "seek", "volume", "loop", "shuffle", "fx"]),
                  ("Queue", ["remove", "move", "clearqueue", "autoplay"]),
                  ("Voice", ["join", "leave", "247", "music"]),
                  ("Last.fm", ["fm", "whoknows"])],
    ),
    Category(
        "learn", "📚", "Learn", EVERYONE,
        "Facts, trivia, definitions, Wikipedia, history, word of the day, a calculator, and channels that post them.",
        ["fact", "trivia", "define", "wiki", "todayinhistory", "wotd", "calc", "learn", "convert", "weather", "translate"],
        {
            "fact": "A random fact — `fact`. Learning channels never repeat one in the same server for a long while.",
            "trivia": "Multiple choice with buttons — `trivia`, or pick a topic and difficulty: `trivia science hard`. "
                      "One guess each; hard questions are worth more and the fastest correct answer gets +1. "
                      "`trivia top` (leaderboard), `trivia score`, `trivia categories`.",
            "define": "Dictionary definition with pronunciation, examples and similar words — `define serendipity`.",
            "wiki": "A Wikipedia summary — `wiki black hole`.",
            "todayinhistory": "Events from today's date in history, from Wikipedia — `todayinhistory`.",
            "wotd": "Today's word of the day, with its meaning — `wotd`.",
            "calc": "A safe calculator — `calc 2^10`, `calc 15% of 80`, `calc sqrt(2) * pi`, `calc sin(pi/2)`.",
            "convert": "Unit converter — `convert 5 km to miles`, `convert 100 F to C`, `convert 3 cups to ml`, "
                       "`convert 1 GB to MB`, `convert 90 km/h to mph`. Length, mass, volume, speed, area, data, "
                       "time and temperature.",
            "weather": "Weather now and for 3 days — `weather Vienna`. °C and °F, from Open-Meteo.",
            "translate": "Translate — `translate es hello`, `translate japanese good morning`, `translate de>en "
                         "Guten Morgen`, or reply to a message with `translate en`. Free service with a daily limit.",
            "learn": "Mods: channels that post on a schedule — `learn facts #ch 6h`, `learn trivia #ch 12h`, "
                     "`learn word #ch`, `learn history #ch`. `learn test <kind>` posts one now, `learn off <kind>` "
                     "stops it, `learn` shows the settings.",
        },
        sections=[("Ask SYKE", ["fact", "define", "wiki", "todayinhistory", "wotd", "calc"]),
                  ("Play", ["trivia"]),
                  ("Tools", ["convert", "weather", "translate"]),
                  ("Learning channels", ["learn"])],
        access_of={"learn": MODERATOR},
    ),
    Category(
        "social", "💬", "Social", EVERYONE,
        "AFK, birthdays, your year in review, memories, the channel's vibe and what you missed.",
        ["afk", "voicemail", "birthday", "wrapped", "vibe", "catchup", "timemachine", "quotebook", "lore", "beef", "racist", "remind", "reminders", "snipe", "editsnipe", "reactionsnipe"],
        {
            "remind": "Get pinged later — `remind 2h feed the cat`, `remind in 3 days call mum`, `remind tomorrow "
                      "dentist`. Survives restarts; DMs you if the channel is gone. `remind list`, `remind cancel <id>`.",
            "reminders": "Your reminders, soonest first. Cancel one with `remind cancel <id>`.",
            "editsnipe": "What a message said before someone edited it — `editsnipe` or `editsnipe 2`. Same rules "
                         "as `snipe`: 15 minutes, never people who opted out.",
            "reactionsnipe": "The last reaction someone took back here — `reactionsnipe`.",
            "snipe": "The last deleted message in this channel, with a remark from SYKE — `snipe`, or `snipe 2` "
                     "for older ones (15 minutes back, up to 5). Never people who used `optout`, never things "
                     "automod or moderators removed. Admins: `snipe off`.",
            "afk": "`afk [reason]`: anyone who pings you is told you're away (and your name gets [AFK] if SYKE can "
                   "change it), and can leave you a voicemail with 📞 Leave a message. Send any message to come "
                   "back: SYKE shows your missed calls (pings, with links) and new messages, which only you can play.",
            "voicemail": "Voicemail for AFK — `voicemail @user <message>` leaves someone who's AFK a message (your "
                         "command is deleted so it stays between you), `voicemail` opens your inbox. Up to 3 "
                         "messages per caller each time someone's away.",
            "birthday": "`birthday set 24.12` saves yours. On the day SYKE wishes you in the birthday channel, gives "
                        "you the birthday role for 24 hours and a SykeBucks gift if SYKE Inc. is open. "
                        "`birthday list`, `birthday @user`, `birthday remove`. Admins: `birthday channel #ch`, "
                        "`birthday role @role`, `birthday off`.",
            "wrapped": "Your year on the server as a Wrapped card: messages, words, busiest hour, favourite day, top "
                       "words, favourite emoji, who you talk to most, your rank and your funniest message. "
                       "`wrapped @user` for someone else. Also `/recap wrapped`.",
            "vibe": "Reads the last 100 messages here and scores the mood: hype, chaos, wholesome, toxic, drama, "
                    "brainrot. Also `/recap vibe`.",
            "timemachine": "What the server was talking about a year ago today: a recap of that day, the loudest "
                           "people and the biggest moments, with links. `timemachine 6m`, `timemachine 2w` or "
                           "`timemachine 21.11.2025` for another day. Also `/recap timemachine`.",
            "beef": "Rivalries SYKE has noticed: two people who keep going at each other. `beef` is the scoreboard "
                    "(rounds, who's winning, how heated), `beef @user` their rivalries, `beef @a @b` the history. "
                    "From round 2 SYKE comments on it in yap channels (`beefcomments off` to stop that).",
            "lore": "The server's inside jokes and catchphrases: phrases several people keep using, over weeks, that "
                    "get more reactions than usual. SYKE explains each one, and says who started it and when. "
                    "`lore <phrase>` tells one phrase's story: first use, biggest users, peak month.",
            "quotebook": "The server's best quotes, picked by reactions, as a book you page through (◀ ▶, 🎲 for a "
                         "random page, and a button to turn one into a quote card). `quotebook year`, "
                         "`quotebook @user`. Also `/recap quotebook`.",
            "racist": "How many racist slurs someone has used in the messages SYKE stores (common spellings "
                      "included, words shown censored), with a breakdown and their rank. `racist @user`, and "
                      "`racist top` for the server ranking.",
            "catchup": "What happened in this channel since you last talked, plus everyone who mentioned you (here "
                       "and in other watched channels) with links. Also `/recap catchup`.",
        },
        sections=[("Away", ["afk", "voicemail", "catchup"]), ("Celebrate", ["birthday", "wrapped"]),
                  ("Memories", ["timemachine", "quotebook", "lore"]),
                  ("Read the room", ["vibe", "beef", "racist", "snipe", "editsnipe", "reactionsnipe"]),
                  ("Handy", ["remind", "reminders"])],
    ),
    Category(
        "syke", "🫀", "SYKE himself", EVERYONE,
        "SYKE has a life of its own: moods, favourites, grudges, a memory for promises, a nightly diary, and a "
        "father, Echo (whom only SYKE is allowed to roast). Be nice to him.",
        ["mood", "bond", "favourites", "diary", "dream", "promises", "kept", "forgive", "persona", "edge", "freaky", "achievements"],
        {
            "mood": "How SYKE feels right now and why. His mood moves with how people treat him and how busy the "
                    "chat is, fades back to calm over a few hours, and colours every reply he writes.",
            "bond": "How SYKE feels about you (or `bond @user`): from nemesis to bestie, what you did to earn it, "
                    "and your promises. Insults lower it, kindness raises it, saying sorry wins him back, and "
                    "feelings fade with time. Favourites get warmer replies; grudges get petty ones.",
            "favourites": "SYKE's favourite people here, the ones he holds grudges against, and his father.",
            "dream": "A surreal dream he had",
            "diary": "SYKE writes a diary entry about the server's day every night around 23:30: who was nice, who "
                     "was rude, broken promises, the music, how he feels. `diary`, `diary yesterday`, "
                     "`diary 2026-11-20`, `diary list`. Managers: `diary channel #ch` posts it every night.",
            "promises": "Promises SYKE heard you make with a deadline (\"i'll play tonight\", \"hopping on in 10\"). "
                        "Miss the deadline and keep chatting, and he calls you out. Joining voice keeps a "
                        "play/hop-on promise. `promises @user` for someone else.",
            "achievements": "Badges that unlock on their own: Chatterbox, Night Owl, Early Bird, Lore Starter, Radio "
                            "DJ, Tastemaker, Party Starter, Musical Soulmate, Name That Tune, Kept 10 Promises, "
                            "Survived SYKE's Grudge, SYKE's Favourite, Beef Champion, High Roller and more. "
                            "They unlock quietly and show up in your `wrapped`; `achievements [@user]` shows "
                            "what's unlocked and progress bars for the rest.",
            "kept": "Tell SYKE you kept your latest promise (`kept 2` for another one).",
            "forgive": "`forgive @user`: SYKE drops his grudge. Only his father or a server manager can ask.",
            "persona": "Managers: `persona callouts on|off` (broken-promise callouts) and `persona reactions on|off` "
                       "(the emoji SYKE adds when someone's rude 😒 or nice 🥹 to him).",
            "freaky": "How freaky SYKE gets here: `freaky` shows the level, managers set `freaky 0-2` (0 off, "
                      "1 more innuendo and flirting back, 2 full freaky in age-restricted channels only; never in DMs). Never "
                      "explicit, and never with anyone who said they're under 18.",
            "edge": "How dark SYKE's humour runs here: `edge` shows the level, managers set `edge 0-3` "
                    "(0 normal, 1 spicy, 2 dark, 3 unhinged). No slurs at any level, and he drops the jokes "
                    "when someone is genuinely hurting.",
        },
        sections=[("How he feels", ["mood", "bond", "favourites"]), ("His life", ["diary", "dream"]),
                  ("Badges", ["achievements"]),
                  ("Promises", ["promises", "kept"]), ("Managers", ["forgive", "persona", "edge", "freaky"])],
    ),
    Category(
        "casino", "🎰", "Mandatory Fun", EVERYONE,
        "The company casino. You play with Credits; a bet tops itself up from your SykeBucks automatically.",
        ["blackjack", "roulette", "slots", "hilo", "flip", "chips", "cashout"],
        {
            "blackjack": "Blackjack against the Board: 6-deck shoe, blackjack pays 3:2, dealer stands on all 17s. "
                         "Hit, stand, double down, split any pair (10s included, up to 4 hands), insurance / "
                         "even money and late surrender — all with buttons.",
            "roulette": "The performance wheel (`wheel`): bet a number (0-36) or red/black/even/odd/low/high on a "
                        "single-zero wheel.",
            "slots": "The vending machine (`vending`): three-of-a-kind pays big; two cherries pays small.",
            "hilo": "Stock tip: higher or lower than the current card? Every right call grows your multiplier — cash "
                    "out before you miss. Aces high, ties lose.",
            "flip": "Coin toss for the corner office — call `heads` or `tails`. Pays 1.95×.",
            "chips": "The Credit desk (`credits`) — `credits 500` swaps SykeBucks for Credits, free and 1:1. You rarely "
                     "need it: any bet tops itself up automatically.",
            "cashout": "Swap Credits back into SykeBucks. Free, 1:1. Defaults to all your Credits.",
        },
        sections=[("Games", ["blackjack", "roulette", "slots", "hilo", "flip"]),
                  ("Credit desk", ["chips", "cashout"])],
    ),
    Category(
        "meta", "ℹ️", "About & Account", EVERYONE,
        "Info about SYKE, adding it elsewhere, and controlling your own data.",
        ["help", "about", "invite", "dashboard", "inviter", "showcase", "diagnose", "scanme", "optout", "optin", "servers", "memory", "blacklist", "aicost", "changelog", "updates", "botupdate"],
        {
            "help": "This menu. `help <command>` explains any single command in detail.",
            "changelog": "What's new in SYKE — `changelog`, or `changelog 3` for the last three updates.",
            "updates": "Admins: how this server hears about SYKE updates — `updates channel #ch`, `updates dm` "
                       "(DM the owner, the default) or `updates off`.",
            "botupdate": "SYKE owners only — `botupdate send <title> | <what changed>` previews it, shows who'll "
                         "get it, and sends on confirm. Owners of several servers get one DM.",
            "showcase": "A guided tour of every feature, with examples.",
            "dashboard": "Buttons straight to SYKE's dashboard website. Admins get this server's control panel: "
                         "insights, feature switches, yap controls, tickets, levels, giveaways and more, plus "
                         "**Settings here** for quick settings in Discord. Members get their own page and the "
                         "leaderboards. On a phone, **Get the app** shows how to add it to the Home Screen.",
            "scanme": "Digs up your older messages so they count toward your profile.",
            "optout": "Stops SYKE reading or judging your messages here and deletes what it has. `optin` re-enables it.",
            "diagnose": "Checks why SYKE's prefix commands might not be working in this channel.",
            "servers": "SYKE owners only — every server SYKE is in, biggest first, with each one's ID. Search by "
                       "name or ID (`servers chill`), open a server for its owner and dates, **Copy ID**, or "
                       "**Blacklist** it (asks first).",
            "blacklist": "SYKE owners only — people SYKE ignores completely, in every server and in DMs: no "
                         "commands, buttons or forms, no replies, reactions or yaps, and they're left out of what "
                         "he reads. Moderation still works on them. `blacklist add <user or ID>`, "
                         "`blacklist remove <user or ID>`, `blacklist` lists them. Servers too: "
                         "`blacklist server <ID or here> [reason]` makes SYKE leave and refuse to stay if it's added "
                         "again (it tells the server why), `blacklist server remove <ID>`, `blacklist servers`.",
            "aicost": "SYKE owners only — today's estimated AI spend and the daily cap. `aicost` shows it; "
                      "`aicost 3` caps spend at $3/day, after which SYKE pauses AI until midnight UTC.",
            "memory": "SYKE owners only — archive what SYKE remembers here. `memory` shows the numbers; "
                      "`memory export` saves every stored message to a compressed file (download it from the "
                      "dashboard, or from your DMs when it's small); `memory exports` lists saved files; "
                      "`memory import` (attach a file, or give a saved file's name) loads one back without "
                      "duplicates, even into another server; `memory delete <file>` removes a saved file.",
        },
    ),
]

# Compact titles, one-line blurbs and sections for the menu (detailed text above stays for `help <cmd>`).
LAYOUT: dict[str, tuple[str, str, list[tuple[str, list[str]]]]] = {
    "profile": ("Profile", "SYKE's read on people, from what they post.", []),
    "ai": ("AI", "Talk to SYKE — or let it join the chat.", []),
    "games": ("Fun", "Games and text toys. Reply to a message or pass text.", [
        ("Games", ["guess", "counting", "wordchain"]),
        ("Text effects", ["drunk", "high", "scramble", "zalgo", "uwu", "mock", "keysmash", "leet", "stutter",
                          "clap", "reverse", "woke"]),
        ("Afflictions", ["afflict", "puppet", "cure", "afflicted"])]),
    "emoji": ("Emojis", "Grow your emoji and sticker collection.", []),
    "mod": ("Moderation", "Every action is logged as a numbered case.", [
        ("Warnings", ["warn", "warnings", "history", "delwarn", "clearwarns"]),
        ("Timeouts & bans", ["timeout", "untimeout", "kick", "ban", "unban", "tempban", "softban"]),
        ("Channels", ["purge", "slowmode", "lock", "unlock"]),
        ("Restrictions", ["restrict", "unrestrict", "restrictions", "modlog"]),
        ("Contamination", ["contaminate", "decontaminate", "contaminated"]),
        ("Roles", ["role", "temprole"]),
        ("Logs", ["logs"])]),
    "automod": ("Automod", "Rules enforced on every message. Mods are never caught.", []),
    "security": ("Security", "Anti-nuke and anti-raid. Off until you turn it on.", []),
    "setup": ("Setup", "Verification, welcomes and what SYKE reads.", [
        ("Quick start", ["setupwizard", "feature"]),
        ("Members", ["verify", "welcome", "awards", "autorole", "boosts", "vanityrole"]),
        ("Reading", ["track", "trackall", "untrack", "channels", "rescan", "collect"]),
        ("Server", ["prefix", "timezone", "panel", "demo", "sample", "bumpreminder", "counter"])]),
    "meta": ("About", "SYKE itself, and your data.", [
        ("SYKE", ["help", "about", "dashboard", "invite", "showcase", "diagnose", "inviter", "changelog", "updates"]),
        ("Your data", ["scanme", "optout", "optin"]),
        ("Owners", ["servers", "memory", "blacklist", "aicost", "botupdate"])]),
}
# Sections rendered as a single line of command names (they all work the same way).
INLINE_SECTIONS = {"Text effects"}
ACCESS_OF = {"afflict": MODERATOR, "puppet": MODERATOR, "cure": MODERATOR, "afflicted": MODERATOR, "yap": ADMIN, "servers": OWNER, "memory": OWNER, "blacklist": OWNER, "aicost": OWNER, "botupdate": OWNER, "updates": ADMIN,
             "verify": MODERATOR}

BRIEF = {
    "profile": "Full personality report", "iq": "IQ estimate", "aura": "Aura reading", "meter": "Rizz/menace/simp meter",
    "ship": "How well two people match", "top": "Trait leaderboard", "tldr": "Catch up on the chat",
    "mimic": "Talk like someone", "dexify": "Dramatic… pedro… pauses",
    "ask": "Ask SYKE anything", "yap": "Let SYKE chime into chats", "talkative": "How often SYKE yaps",
    "guess": "Who said it?", "afflict": "Stick an effect on someone", "puppet": "Script a puppet", "cure": "Remove an effect",
    "afflicted": "Who's afflicted",
    "emoji": "Add, steal or manage emojis", "sticker": "Add, steal or manage stickers",
    "steal": "Steal from a replied message",
    "warn": "Warn a member", "warnings": "Someone's warnings", "history": "Full mod record",
    "delwarn": "Delete a warning", "clearwarns": "Clear all warnings",
    "timeout": "Time someone out", "untimeout": "End a timeout", "kick": "Kick a member",
    "ban": "Ban, even if they left", "unban": "Unban by ID", "tempban": "Ban for a set time",
    "softban": "Ban + unban to wipe messages",
    "purge": "Bulk-delete messages", "slowmode": "Set slowmode", "lock": "Lock a channel",
    "unlock": "Unlock a channel",
    "restrict": "Block images, links, reactions…", "contaminate": "Hide all channels and members",
    "decontaminate": "End a contamination", "contaminated": "Who's contaminated", "unrestrict": "Lift restrictions",
    "restrictions": "Who's restricted", "modlog": "Set the mod-log channel",
    "automod": "Overview and settings", "filter": "Word and slur blacklist", "links": "Invite and link control",
    "antispam": "Floods, mentions and caps",
    "antinuke": "Stop rogue admins", "antiraid": "Stop join raids", "raidmode": "Lock the gate now",
    "verify": "Verify members", "welcome": "Welcome message", "awards": "Weekly chat awards",
    "track": "Let SYKE read a channel", "trackall": "Watch every readable channel", "untrack": "Stop reading a channel",
    "channels": "Settings and watched channels", "rescan": "Re-read watched channels",
    "collect": "Read older history", "prefix": "Change the prefix", "timezone": "Server timezone",
    "dashboard": "The SYKE website", "panel": "Every setting, with buttons", "demo": "Add fake test members", "sample": "A demo member's report",
    "daily": "Payday, with a payslip", "weekly": "Weekly bonus and streak", "career": "Title, ladder, departments",
    "job": "A department shift (mini-game)", "review": "Weekly performance review", "eotm": "Employee of the Month", "orgchart": "Everyone's titles, as a chart",
    "memo": "Company memos", "stocks": "SYKEX stock exchange", "radio": "Endless music by genre", "story": "Audiobook stories by genre",
    "songquiz": "Name that song", "topsongs": "Most played and top DJs", "like": "Like the current song", "liked": "Your Liked songs", "blend": "Blend with a friend", "party": "Listening party", "beef": "Rivalry scoreboard", "afk": "Go away politely", "voicemail": "Leave or play messages",
    "birthday": "Birthdays", "wrapped": "Your year in review", "vibe": "Channel mood check",
    "catchup": "What you missed", "timemachine": "A year ago today", "quotebook": "Best quotes book", "lore": "Inside jokes", "mood": "How SYKE feels", "bond": "How SYKE feels about you", "favourites": "SYKE's favourites and grudges", "diary": "SYKE's nightly diary", "promises": "Promises SYKE remembers", "kept": "Keep a promise", "forgive": "Make SYKE drop a grudge", "achievements": "Your badges", "persona": "Persona settings", "edge": "How dark SYKE gets", "freaky": "How freaky SYKE gets", "racist": "Slur counter", "work": "A quick office shift", "hustle": "Moonlight on a side gig", "pay": "Wire SykeBucks",
    "balance": "Your employee badge", "deposit": "Move money offshore", "withdraw": "Bring it back onshore",
    "rich": "The SYKE 500",
    "shop": "The company store", "buy": "Buy an item", "use": "Use an item", "inventory": "Items and buffs",
    "pawn": "Liquidation sale",
    "rob": "Expense fraud", "crime": "Corporate espionage", "heist": "Hostile takeover",
    "jail": "Who's with HR", "bail": "Pay a settlement",
    "property": "Own a subsidiary", "cashup": "Collect dividends",
    "economy": "Open, close, manage wallets", "house": "Run the economy anywhere",
    "marry": "Propose", "divorce": "End it, one-sided", "partner": "Who someone is with",
    "gift": "Send a gift",
    "blackjack": "Against the Board, pays 3:2", "roulette": "The performance wheel", "slots": "The vending machine",
    "hilo": "Stock tip: higher or lower", "flip": "Coin toss, pays 1.95×", "chips": "SykeBucks → Credits, free",
    "cashout": "Credits → SykeBucks, free",
    "ticket": "Private support tickets", "quote": "Turn a message into a card", "starboard": "Hall of fame by stars",
    "voicemaster": "Join-to-Create voice channels", "serverprofile": "SYKE's name, pic, banner & bio here", "joinleave": "Announce joins & leaves", "autothread": "Auto-thread every message", "autodelete": "Auto-delete messages after a time", "mediaonly": "Media-only channels", "boostrole": "Your booster role", "temprole": "Roles that expire", "role": "Create, edit and give roles", "serverbackup": "Back up & restore the server", "autorole": "Roles on join", "boosts": "Booster perks", "convert": "Unit converter", "weather": "Weather", "translate": "Translate", "permcheck": "Permission report card", "setupwizard": "Set up a community server", "bumpreminder": "DISBOARD bump reminder", "counter": "Live count channels", "feature": "Switch features on or off", "rank": "Your chat level",
    "levels": "Level leaderboard & settings", "giveaway": "Run giveaways", "changelog": "What's new", "updates": "Update notices", "botupdate": "Send an update", "fact": "A random fact", "trivia": "Trivia with buttons", "define": "Dictionary", "wiki": "Wikipedia summary", "todayinhistory": "Today in history", "wotd": "Word of the day", "calc": "Calculator", "learn": "Learning channels", "remind": "Reminders", "reminders": "Your reminders", "snipe": "Last deleted message", "editsnipe": "Last edited message", "reactionsnipe": "Last removed reaction", "fm": "Last.fm now playing", "whoknows": "Who listens to an artist", "logs": "Message & member logs", "vanityrole": "Role for repping the server", "embed": "Embed scripts", "autoresponder": "Auto-replies to triggers", "reactiontrigger": "Auto-react to words", "autoreact": "Auto-react in a channel", "voice": "Control your voice channel",
    "sticky": "Keep a message at the bottom", "announce": "Schedule announcements", "poll": "Polls and question boxes", "rolemenu": "Self-roles", "color": "Pick a name colour", "confess": "Anonymous confessions", "counting": "Counting channel",
    "wordchain": "Word-chain channel",
    "play": "Play a song or playlist", "playnext": "Play right after this one", "skip": "Skip the song",
    "queue": "What's next", "nowplaying": "The song playing now", "pause": "Pause", "resume": "Resume",
    "stop": "Stop and clear", "leave": "Leave voice", "join": "Join your voice channel", "volume": "Volume 0-200",
    "loop": "Loop song or queue", "shuffle": "Shuffle the queue", "remove": "Remove a queued song",
    "move": "Reorder the queue", "seek": "Jump to a time", "clearqueue": "Empty the queue",
    "autoplay": "Keep similar songs coming", "247": "Stay in voice 24/7", "fx": "Bass boost, nightcore…",
    "search": "Search and pick", "music": "Slash controls and DJ role",
    "help": "This menu", "about": "Bot stats", "invite": "Add SYKE to a server", "showcase": "Feature tour",
    "diagnose": "Fix prefix problems", "inviter": "Who invited someone", "scanme": "Count your older messages",
    "optout": "Stop SYKE reading you", "optin": "Opt back in", "servers": "Every server, with IDs", "blacklist": "People & servers SYKE ignores", "memory": "Export SYKE's memory", "aicost": "AI spend & daily cap",
}

for _cat in CATALOG:
    if _cat.key in LAYOUT:
        _cat.title, _cat.blurb, _sections = LAYOUT[_cat.key]
        if _sections and not _cat.sections:
            _cat.sections = _sections
    for _name, _level in ACCESS_OF.items():
        if _name in _cat.commands and _level != _cat.access:
            _cat.access_of.setdefault(_name, _level)

CATEGORY_BY_KEY = {c.key: c for c in CATALOG}
# command name -> category, for quick lookup and the coverage test.
CATEGORY_OF: dict[str, Category] = {name: c for c in CATALOG for name in c.commands}


# How the home page groups the categories (and the order ◀ ▶ walks through them).
GROUPS: list[tuple[str, list[str]]] = [
    ("✨ Fun & social", ["profile", "ai", "games", "social", "love", "syke", "music", "learn"]),
    ("💸 Money", ["economy", "casino"]),
    ("🛠️ Server tools", ["setup", "community", "emoji"]),
    ("🛡️ Safety", ["mod", "automod", "security"]),
    ("📎 Everything else", ["meta"]),
]
ORDER = [key for _, keys in GROUPS for key in keys]
# One short line per category for the home page.
TAGLINE = {
    "profile": "SYKE's read on people", "ai": "Talk to SYKE, or let it join in", "games": "Games, text toys, curses",
    "social": "AFK, birthdays, Wrapped, memories", "love": "Marry, divorce, send gifts",
    "syke": "His moods, grudges and diary", "music": "Play anything in voice", "learn": "Facts, trivia, tools",
    "economy": "Work, get promoted, scheme", "casino": "Mandatory Fun: the company casino",
    "setup": "Welcomes, verification, quick setup", "community": "Tickets, polls, roles, embeds",
    "emoji": "Grow your emoji collection", "mod": "Warn, timeout, ban — all logged",
    "automod": "Rules on every message", "security": "Anti-nuke, anti-raid, backups",
    "meta": "About SYKE and your data",
}
WHO_ICON = {EVERYONE: "👥", EMOJIS: "😀", MODERATOR: "🛡️", ADMIN: "⚙️", OWNER: "👑"}
TEXT_BUDGET = 3300          # Discord allows 4000 characters of text per menu; leave room for the frame


def _sig(cmd: commands.Command) -> str:
    """A compact usage signature, preferring the command's declared `usage`."""
    usage = getattr(cmd, "usage", None)
    if usage:
        return usage
    return cmd.signature or ""


def _short(cmd: commands.Command, cat: Category) -> str:
    """A few words for the compact menu."""
    if cmd.name in BRIEF:
        return BRIEF[cmd.name]
    text = (cmd.description or cmd.short_doc or "").strip() or "—"
    return text.split(" — ")[0].split(". ")[0][:44]


def _line(cmd: commands.Command, cat: Category, prefix: str) -> str:
    lock = " 🔒" if cmd.name in cat.access_of else ""
    return f"`{cmd.qualified_name}` {DOT} {_short(cmd, cat)}{lock}"


def _live(bot, names: list[str]) -> list[commands.Command]:
    out = []
    for name in names:
        cmd = bot.get_command(name)
        if cmd is not None and not getattr(cmd, "hidden", False):
            out.append(cmd)
    return out


def _who(level: str) -> str:
    return f"{WHO_ICON.get(level, '👥')} {level}"


def _avatar(bot) -> str | None:
    avatar = getattr(getattr(bot, "user", None), "display_avatar", None)
    return str(avatar.url) if avatar is not None else None


def total_commands(bot) -> int:
    return sum(len(_live(bot, c.commands)) for c in CATALOG)


# --- page text --------------------------------------------------------------------------------------------------

def home_text(bot, prefix: str, version: str) -> tuple[str, str, str]:
    """(header, body, footer) of the home page."""
    head = ("Your server's all-seeing, slightly unhinged friend — profiles, music, games, an economy, "
            "and the tools to run the place.\n"
            + subtext(f"Prefix `{prefix}`  {DOT}  slash commands work too  {DOT}  {total_commands(bot)} commands"))
    blocks = []
    for heading, keys in GROUPS:
        rows = []
        for key in keys:
            cat = CATEGORY_BY_KEY[key]
            rows.append(f"{cat.emoji} **{cat.title}** {DOT} {TAGLINE.get(key, cat.blurb)}")
        blocks.append(f"### {heading}\n" + "\n".join(rows))
    foot = subtext(f"Pick a category below, or `{prefix}help <command>` for any command  {DOT}  SYKE {version}")
    return head, "\n".join(blocks), foot


def category_pages(bot, cat: Category) -> list[list[tuple[str, list[commands.Command]]]]:
    """The category's sections, split over pages when they don't fit one menu."""
    sections = [(h, _live(bot, names)) for h, names in (cat.sections or [("", cat.commands)])]
    sections = [(h, cmds) for h, cmds in sections if cmds]
    pages, page, size = [], [], 0
    for heading, cmds in sections:
        cost = len(heading) + 8 + sum(len(c.qualified_name) + len(_short(c, cat)) + 10 for c in cmds)
        if page and size + cost > TEXT_BUDGET - 600:
            pages.append(page)
            page, size = [], 0
        page.append((heading, cmds))
        size += cost
    if page:
        pages.append(page)
    return pages or [[]]


def category_text(bot, cat: Category, prefix: str, part: int = 0) -> tuple[str, str, str]:
    pages = category_pages(bot, cat)
    part = max(0, min(part, len(pages) - 1))
    count = len(_live(bot, cat.commands))
    head = f"{cat.blurb}\n" + subtext(f"{_who(cat.access)}  {DOT}  {count} commands"
                                       + (f"  {DOT}  part {part + 1} of {len(pages)}" if len(pages) > 1 else ""))
    blocks = []
    for heading, cmds in pages[part]:
        if heading in INLINE_SECTIONS:
            value = " ".join(f"`{c.name}`" for c in cmds)
        else:
            value = "\n".join(_line(c, cat, prefix) for c in cmds)
        blocks.append((f"### {heading}\n" if heading else "") + value)
    note = ("🔒 " + " / ".join(sorted(set(cat.access_of.values()))) + f"  {DOT}  ") if cat.access_of else ""
    foot = subtext(f"{note}`{prefix}help <command>` for usage and examples")
    return head, "\n".join(blocks), foot


def command_text(bot, cmd: commands.Command, prefix: str) -> tuple[str, str, str]:
    cat = CATEGORY_OF.get(cmd.qualified_name.split()[0])
    detail = (cat.details.get(cmd.name) if cat else None) or cmd.description or cmd.short_doc or "No description yet."
    sig = _sig(cmd) or ("<sub-command>" if isinstance(cmd, commands.Group) else "")
    parts = [f"**Usage**\n```\n{prefix}{cmd.qualified_name}{(' ' + sig) if sig else ''}\n```"]
    if getattr(cmd, "aliases", None):
        parts[0] += "**Also works as** " + " ".join(f"`{a}`" for a in cmd.aliases)
    if isinstance(cmd, commands.Group):
        subs = sorted((c for c in cmd.commands if not getattr(c, "hidden", False)), key=lambda c: c.name)
        if subs:
            short = min([cmd.name, *cmd.aliases], key=len)
            lines, used = [], 0
            for sub in subs:
                desc = (sub.description or sub.short_doc or "").strip()
                row = f"`{short} {sub.name}`" + (f" {DOT} {desc[:90]}" if desc else "")
                if used + len(row) > TEXT_BUDGET - 900 - len(detail):
                    lines.append(subtext(f"…and {len(subs) - len(lines)} more"))
                    break
                lines.append(row)
                used += len(row)
            parts.append("**Sub-commands**\n" + "\n".join(lines))
    who = cat.access_of.get(cmd.qualified_name.split()[0], cat.access) if cat else EVERYONE
    where = f"  {DOT}  {cat.emoji} {cat.title}" if cat else ""
    foot = subtext(f"{_who(who)}{where}  {DOT}  `<required>`  `[optional]`")
    return detail[:1500], "\n\n".join(parts), foot


# --- the menu ---------------------------------------------------------------------------------------------------

class SearchForm(discord.ui.Modal):
    def __init__(self, menu: "HelpMenu") -> None:
        super().__init__(title="Find a command", timeout=300)
        self.menu = menu
        self.query = discord.ui.TextInput(label="Command", placeholder="e.g. play, ban, br color", max_length=60)
        self.add_item(self.query)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.menu.search(interaction, self.query.value)


class HelpMenu(discord.ui.LayoutView):
    """The help menu: one card with the page, a category picker and Home / ◀ / ▶ / Search."""

    def __init__(self, bot, prefix: str, version: str, author_id: int, *, page: str = "home",
                 timeout: float = 300) -> None:
        super().__init__(timeout=timeout)
        self.bot, self.prefix, self.version, self.author_id = bot, prefix, version, author_id
        self.page, self.part, self.note = page, 0, ""
        self.message: discord.Message | None = None
        self.render()

    # pages
    def _cat_key(self) -> str | None:
        if self.page in CATEGORY_BY_KEY:
            return self.page
        if self.page.startswith("cmd:"):
            cat = CATEGORY_OF.get(self.page[4:].split()[0])
            return cat.key if cat else None
        return None

    def render(self, *, live: bool = True) -> None:
        self.clear_items()
        thumb = _avatar(self.bot)
        if self.page == "home":
            head, body, foot = home_text(self.bot, self.prefix, self.version)
            title, colour = "SYKE · Help", BRAND
        elif self.page.startswith("cmd:"):
            cmd = self.bot.get_command(self.page[4:])
            head, body, foot = command_text(self.bot, cmd, self.prefix)
            title, colour, thumb = f"`{self.prefix}{cmd.qualified_name}`", BRAND, None
        else:
            cat = CATEGORY_BY_KEY[self.page]
            head, body, foot = category_text(self.bot, cat, self.prefix, self.part)
            title, colour, thumb = f"{cat.emoji} {cat.title}", BRAND, None
        if self.note:
            head = f"{head}\n> {self.note}"
        items = [header(title, head, thumb), line(), text(body), line(), text(foot)]
        if live:
            items += [self._picker(), self._buttons()]
        self.add_item(panel(*items, colour=colour))

    def _picker(self) -> discord.ui.ActionRow:
        current = self._cat_key()
        options = [discord.SelectOption(label="Home", value="__home__", emoji="🏠",
                                        description="Every category at a glance", default=self.page == "home")]
        for key in ORDER:
            cat = CATEGORY_BY_KEY[key]
            options.append(discord.SelectOption(label=cat.title, value=key, emoji=cat.emoji,
                                                description=cat.blurb[:100], default=key == current
                                                and not self.page.startswith("cmd:")))
        select = discord.ui.Select(placeholder="📂 Jump to a category…", options=options)

        async def chosen(interaction: discord.Interaction) -> None:
            value = select.values[0]
            await self.go(interaction, "home" if value == "__home__" else value)
        select.callback = chosen
        return discord.ui.ActionRow(select)

    def _buttons(self) -> discord.ui.ActionRow:
        home = discord.ui.Button(emoji="🏠", style=discord.ButtonStyle.secondary, disabled=self.page == "home")
        prev = discord.ui.Button(emoji="◀️", style=discord.ButtonStyle.secondary)
        nxt = discord.ui.Button(emoji="▶️", style=discord.ButtonStyle.secondary)
        find = discord.ui.Button(label="Search", emoji="🔎", style=discord.ButtonStyle.primary)
        if self.page.startswith("cmd:") and self._cat_key():
            back = CATEGORY_BY_KEY[self._cat_key()]
            prev = discord.ui.Button(label=f"Back to {back.title}", emoji="↩️", style=discord.ButtonStyle.secondary)

            async def go_back(interaction: discord.Interaction) -> None:
                await self.go(interaction, back.key)
            prev.callback = go_back
            row = [home, prev, find]
        else:
            async def go_prev(interaction: discord.Interaction) -> None:
                await self.step(interaction, -1)

            async def go_next(interaction: discord.Interaction) -> None:
                await self.step(interaction, 1)
            prev.callback, nxt.callback = go_prev, go_next
            row = [home, prev, nxt, find]

        async def go_home(interaction: discord.Interaction) -> None:
            await self.go(interaction, "home")

        async def open_search(interaction: discord.Interaction) -> None:
            await interaction.response.send_modal(SearchForm(self))
        home.callback = go_home
        find.callback = open_search
        return discord.ui.ActionRow(*row)

    # navigation
    def _sequence(self) -> list[tuple[str, int]]:
        seq = [("home", 0)]
        for key in ORDER:
            seq += [(key, n) for n in range(len(category_pages(self.bot, CATEGORY_BY_KEY[key])))]
        return seq

    async def _show(self, interaction: discord.Interaction) -> None:
        self.render()
        await interaction.response.edit_message(view=self)

    async def go(self, interaction: discord.Interaction, page: str, part: int = 0) -> None:
        self.page, self.part, self.note = page, part, ""
        await self._show(interaction)

    async def step(self, interaction: discord.Interaction, delta: int) -> None:
        seq = self._sequence()
        here = (self.page, self.part) if self.page in CATEGORY_BY_KEY or self.page == "home" else ("home", 0)
        index = seq.index(here) if here in seq else 0
        self.page, self.part = seq[(index + delta) % len(seq)]
        self.note = ""
        await self._show(interaction)

    async def search(self, interaction: discord.Interaction, query: str) -> None:
        cmd = resolve_command(self.bot, query)
        if cmd is not None:
            self.page, self.note = f"cmd:{cmd.qualified_name}", ""
        else:
            close = suggestions(self.bot, query)
            self.note = (f"No command called `{query.strip()[:40]}`"
                         + (" — did you mean " + ", ".join(f"`{c}`" for c in close) + "?" if close else "."))
        await self._show(interaction)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                f"This menu isn't yours — run `{self.prefix}help` to get your own.", ephemeral=True)
            return False
        return True

    async def on_timeout(self) -> None:
        self.render(live=False)
        if self.message is not None:
            with contextlib.suppress(discord.HTTPException):
                await self.message.edit(view=self)


def suggestions(bot, query: str, limit: int = 3) -> list[str]:
    names = {n for c in bot.walk_commands() for n in (c.qualified_name, *getattr(c, "aliases", ()))}
    return difflib.get_close_matches(query.strip().lower(), sorted(names), n=limit, cutoff=0.6)


def resolve_command(bot, query: str) -> commands.Command | None:
    """Find a command by name, qualified name, or alias (groups included)."""
    query = query.strip().lstrip("/").lower()
    cmd = bot.get_command(query)
    if cmd is not None:
        return cmd
    # Try matching a bare sub-command name across groups.
    for c in bot.walk_commands():
        if c.name == query or query in getattr(c, "aliases", ()):
            return c
    return None
