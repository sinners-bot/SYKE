"""SYKE Inc.: careers, company memos and Employee of the Month.

* **Careers.** Five departments, each with its own shift mini-game (`job` / `clockin`, see `shifts.py`: the
  Mailroom's sorting conveyor, the Break Room's barista memory game, the Finance trading floor, and quick questions
  in HR and Marketing), with overtime after a good shift. Good, fast shifts earn
  performance points; points move you up the ladder from Intern to SYKE's Favourite, and every title pays more
  (shifts, `work` and payday). Better departments open as you climb. `career` shows the ladder and switches
  department; `review` is a weekly performance review that can pay a bonus.
* **Memos.** SYKE posts company memos on the schedule an admin sets in the dashboard: surprise bonuses, pizza
  parties, mandatory fun, audits that freeze offshore accounts, restructurings, an IPO or a crash on SYKEX, and
  all-hands quizzes. Memos replace the old happy hour (which still works for the Board).
* **Employee of the Month.** Whoever earns the most performance points in a month is crowned when the month
  ends: a bonus, a badge on their employee card, and (if set) a role.

Everything here needs the company to be open in the server (`economy on`) and pays in SykeBucks.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import logging
import random
import time
from dataclasses import dataclass
from datetime import datetime, timezone

import discord
from discord.ext import commands, tasks

from . import shifts
from .moderation import BRAND, OK, WARN, embed

log = logging.getLogger("syke.company")

CONFIG = "company"              # per-server settings and state, in guild kv
ECONOMY = "economy"             # the Economy cog's config key (happy hour, audits)


# ── the ladder ─────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Title:
    key: str
    name: str
    emoji: str
    need: int          # performance points to reach it
    pay: float         # multiplier on shifts, work and payday


TITLES = [
    Title("intern", "Intern", "🪪", 0, 1.00),
    Title("associate", "Associate", "💼", 15, 1.15),
    Title("senior", "Senior Associate", "📎", 45, 1.30),
    Title("lead", "Team Lead", "📋", 100, 1.50),
    Title("manager", "Middle Manager", "👔", 180, 1.75),
    Title("director", "Director", "🗂️", 300, 2.00),
    Title("vp", "VP of Vibes", "✨", 480, 2.40),
    Title("favourite", "SYKE's Favourite", "👑", 750, 3.00),
]


def title_index(xp: int) -> int:
    return max(i for i, t in enumerate(TITLES) if int(xp or 0) >= t.need)


def title_for(xp: int) -> Title:
    return TITLES[title_index(xp)]


def next_title(xp: int) -> Title | None:
    i = title_index(xp)
    return TITLES[i + 1] if i + 1 < len(TITLES) else None


def progress_bar(xp: int, width: int = 12) -> str:
    now, nxt = title_for(xp), next_title(xp)
    if nxt is None:
        return "█" * width
    filled = int((xp - now.need) / (nxt.need - now.need) * width)
    return "█" * filled + "░" * (width - filled)


def month_tag(when: float | None = None) -> int:
    d = datetime.fromtimestamp(when or time.time(), timezone.utc)
    return d.year * 100 + d.month


def previous_month(tag: int) -> int:
    year, month = divmod(tag, 100)
    return (year - 1) * 100 + 12 if month == 1 else year * 100 + month - 1


def month_name(tag: int) -> str:
    year, month = divmod(tag, 100)
    return datetime(year, month, 1).strftime("%B %Y")


# ── departments and their shifts ───────────────────────────────────────────

JOB_COOLDOWN = 45 * 60
JOB_SECONDS = 20
OVERTIME_SECONDS = 12           # a quiz department's overtime question
OVERTIME_MIN = 0.8              # overtime is offered after a shift that paid at least this share
WORK_XP = 1                     # a plain `work` shift
DEFAULT_DEPARTMENT = "mailroom"


@dataclass(frozen=True)
class Department:
    key: str
    name: str
    emoji: str
    rank: int          # the title (index in TITLES) that opens it
    low: int
    high: int
    task: str


DEPARTMENTS = {
    "mailroom": Department("mailroom", "Mailroom", "📦", 0, 140, 320, "Sort parcels against the clock"),
    "breakroom": Department("breakroom", "Break Room", "☕", 0, 150, 340, "Remember the order, build the drink"),
    "finance": Department("finance", "Finance", "📊", 1, 220, 460, "Buy low, sell high on SYKEX"),
    "hr": Department("hr", "HR", "🗂️", 2, 260, 540, "Spot the fake expense report"),
    "marketing": Department("marketing", "Marketing", "📣", 3, 320, 650, "Pick the buzzword"),
}
DEPARTMENT_ALIASES = {
    "mail": "mailroom", "post": "mailroom", "valet": "mailroom", "break": "breakroom", "coffee": "breakroom",
    "kitchen": "breakroom", "bartender": "breakroom", "accounting": "finance", "books": "finance",
    "dealer": "finance", "humanresources": "hr", "bouncer": "hr", "people": "hr", "dj": "marketing",
    "ads": "marketing", "brand": "marketing",
}


def department_key(text: str) -> str | None:
    key = (text or "").strip().lower().replace(" ", "").replace("-", "").replace("'", "")
    key = DEPARTMENT_ALIASES.get(key, key)
    return key if key in DEPARTMENTS else None


COFFEES = {
    "Flat white": ["espresso", "steamed milk"],
    "Americano": ["espresso", "hot water"],
    "Mocha": ["espresso", "chocolate sauce", "steamed milk"],
    "Chai latte": ["chai spice", "steamed milk", "cinnamon"],
    "Matcha latte": ["matcha", "oat milk"],
    "Caramel macchiato": ["espresso", "caramel drizzle", "vanilla syrup", "steamed milk"],
    "Affogato": ["espresso", "vanilla ice cream"],
    "Pumpkin spice latte": ["espresso", "pumpkin spice", "steamed milk"],
    "Cold brew": ["coffee grounds", "cold water", "ice"],
}
COWORKERS = ["Dana", "Marco", "Tia", "Dre", "Nina", "Leo", "Kai", "Rosa", "Vince", "Lou", "Mia", "Zeke"]
COSTS = ["payroll", "pizza", "rent", "lawyers", "printer ink", "the CEO's jet fuel", "consultants", "snacks"]
REAL_EXPENSES = [
    "Team lunch · 84", "Taxi to the client · 31", "Printer toner · 46", "Conference ticket · 299",
    "Train to head office · 58", "Client coffee · 12", "Office plants · 40", "Laptop charger · 35",
    "Hotel, one night · 140", "Whiteboard markers · 9",
]
FAKE_EXPENSES = [
    "Jet ski rental, \"client meeting\" · 2,400", "Emotional support llama · 600", "Gold-plated stapler · 950",
    "My own birthday party · 380", "Yacht fuel · 1,200", "\"Research\" at the casino · 5,000",
    "Designer work socks · 450", "Private chef for one meeting · 800", "Company logo tattoo · 300",
    "A nicer office chair, for my house · 700",
]
BUZZWORDS = {
    "circle back": "talk about it later",
    "deep dive": "look at it properly",
    "low-hanging fruit": "the easy wins",
    "move the needle": "make a real difference",
    "synergy": "working better together",
    "bandwidth": "time to take it on",
    "pivot": "change direction",
    "boil the ocean": "try to do everything at once",
    "take it offline": "talk about it in private",
    "blue-sky thinking": "ideas with no limits",
}
LETTERS = "ABCDEFGHJKLMNPRSTVWXYZ"


def _one_off(rng: random.Random, code: str, start: int) -> str:
    chars = list(code)
    spots = [i for i, ch in enumerate(chars) if ch.isalnum() and i >= start]
    i = rng.choice(spots)
    chars[i] = rng.choice(LETTERS) if chars[i].isalpha() else str(rng.randint(0, 9))
    return "".join(chars)


def make_task(dept: str, rng: random.Random) -> tuple[str, list[str], int]:
    """(question, four answers, index of the right one) for a department's shift."""
    if dept == "mailroom":
        tag = f"SYK-{rng.randint(1, 9)}{rng.choice(LETTERS)}-{rng.randint(10, 99)}{rng.choice(LETTERS)}"
        fakes: set[str] = set()
        while len(fakes) < 3:
            fake = _one_off(rng, tag, 4)
            if fake != tag:
                fakes.add(fake)
        options = list(fakes) + [tag]
        rng.shuffle(options)
        return f"A parcel arrives for desk **`{tag}`**. Which shelf tag matches?", options, options.index(tag)
    if dept == "breakroom":
        drink, parts = rng.choice(list(COFFEES.items()))
        right = rng.choice(parts)
        wrong_pool = sorted({p for d, ps in COFFEES.items() if d != drink for p in ps} - set(parts))
        options = rng.sample(wrong_pool, 3) + [right]
        rng.shuffle(options)
        who = rng.choice(COWORKERS)
        return f"{who} wants a **{drink}**. Which of these goes in it?", options, options.index(right)
    if dept == "finance":
        revenue = rng.randint(30, 95) * 100
        a = rng.randint(5, 25) * 10
        b = rng.randint(5, 25) * 10
        first, second = rng.sample(COSTS, 2)
        profit = revenue - a - b
        wrong: set[int] = set()
        while len(wrong) < 3:
            guess = profit + rng.choice([-100, -20, -10, 10, 20, 100])
            if guess != profit and guess > 0:
                wrong.add(guess)
        options = [f"{x:,}" for x in list(wrong) + [profit]]
        rng.shuffle(options)
        return (f"Revenue this quarter: **{revenue:,}**. Costs: **{a:,}** on {first} and **{b:,}** on {second}.\n"
                f"What's the profit?", options, options.index(f"{profit:,}"))
    if dept == "hr":
        fake = rng.choice(FAKE_EXPENSES)
        options = rng.sample(REAL_EXPENSES, 3) + [fake]
        rng.shuffle(options)
        return f"{rng.choice(COWORKERS)} filed four expense reports. Which one is **fake**?", options, options.index(fake)
    word, meaning = rng.choice(list(BUZZWORDS.items()))
    options = rng.sample([w for w in BUZZWORDS if w != word], 3) + [word]
    rng.shuffle(options)
    return f"The Board wants a buzzword that means **{meaning}**. Which one?", options, options.index(word)


def shift_result(picked: int | None, right: int, seconds: float) -> tuple[float, int, str]:
    """(pay factor, performance points, verdict) for a shift."""
    if picked is None:
        return 0.0, 0, "You froze. No pay this shift."
    if picked != right:
        return 0.25, 0, "Wrong call. Your manager docks most of your pay."
    if seconds <= 6:
        return 1.25, 3, "Fast and flawless. The Board noticed."
    if seconds <= 12:
        return 1.0, 2, "Solid shift."
    return 0.8, 1, "Right, but slow. Your manager sighed audibly."


# ── performance reviews ────────────────────────────────────────────────────

REVIEW_COOLDOWN = 7 * 86400
REVIEW_MIN_SHIFTS = 3
REVIEW_BASE = 1_500
RATINGS = [  # (lowest average points per shift, rating, stars, bonus share, points)
    (2.5, "Exceeds expectations", 5, 1.0, 10),
    (2.0, "Meets expectations", 4, 0.6, 5),
    (1.2, "Needs improvement", 2, 0.25, 0),
    (0.0, "On a performance plan", 1, 0.0, -5),
]
REVIEW_NOTES = {
    "Exceeds expectations": ["SYKE said your name in a meeting. Positively.", "Your manager is now slightly afraid of you.",
                             "HR has asked you to stop making everyone else look bad."],
    "Meets expectations": ["You did your job. The Board finds this acceptable.", "Solid. Unremarkable. Employed.",
                           "Your manager wrote \"fine\" and underlined it twice."],
    "Needs improvement": ["Your manager used the word \"journey\".", "There were concerns. Many concerns.",
                          "HR has scheduled a coffee chat. Bring a lawyer."],
    "On a performance plan": ["You have been placed on a 30-day plan. It's a PowerPoint.",
                              "Your stapler has been reassigned.", "The Board would like to see more effort. Any effort."],
}


def rating_for(points: int, shifts: int) -> tuple[str, int, float, int]:
    avg = points / shifts if shifts else 0.0
    for low, name, stars, share, xp in RATINGS:
        if avg >= low:
            return name, stars, share, xp
    return RATINGS[-1][1:]


# ── memos ──────────────────────────────────────────────────────────────────

MEMO_KINDS = {  # key: (name, emoji, what it does)
    "bonus": ("Surprise bonus", "💸", "Pay ×1.5 or ×2 for an hour"),
    "pizza": ("Pizza party", "🍕", "The first 12 to grab a slice get SykeBucks"),
    "fun": ("Mandatory fun", "🎉", "Everyone who RSVPs gets free casino Credits"),
    "audit": ("Audit", "🔍", "Offshore accounts are frozen for an hour"),
    "restructure": ("Restructuring", "🏗️", "One department pays double for 3 hours, another half"),
    "market": ("IPO or crash", "📈", "SYKEX jumps or tumbles"),
    "quiz": ("All-hands quiz", "❓", "First right answer wins SykeBucks"),
}
MEMO_EVERY = (1, 2, 3, 4, 6, 8, 12, 24, 48)     # the schedule choices, in hours
DEFAULT_EVERY = 6
HISTORY = 25
PIZZA_SLICES = 12
PIZZA_MINUTES = 20
FUN_SEATS = 25
FUN_CREDITS = 250
FUN_MINUTES = 15
QUIZ_MINUTES = 5
AUDIT_HOURS = 1
RESTRUCTURE_HOURS = 3
EOTM_BONUS = 5_000

QUIZ = [  # (question, right answer, three wrong ones)
    ("Which department spots fake expense reports?", "HR", ["Finance", "Marketing", "The Mailroom"]),
    ("What's the highest title at SYKE Inc.?", "SYKE's Favourite", ["VP of Vibes", "Director", "The CEO's nephew"]),
    ("What does \"circle back\" mean?", "Talk about it later", ["Walk in a circle", "Quit", "Do it again"]),
    ("Where does SYKE keep the company's money?", "An offshore account", ["A sock drawer", "The vending machine",
                                                                         "Under the break room sink"]),
    ("What happens when you get caught doing espionage?", "A meeting with HR", ["A promotion", "A pizza party",
                                                                                "Nothing, ever"]),
    ("Who is SYKE Inc.'s biggest rival?", "MegaCorp LLC", ["LOL Corp", "Syke Bank", "Night Shift Co."]),
    ("What's the company casino called?", "Mandatory Fun", ["The Break Room", "Syke Spa", "The Board"]),
    ("Which of these is NOT a SYKE subsidiary?", "Syke Aerospace", ["Syke Legal", "Syke Catering", "SykeTube"]),
    ("What's the company stock exchange called?", "SYKEX", ["NASDYKE", "Syke Street", "The Ticker"]),
    ("What do you sign to leave a meeting with HR early?", "An NDA", ["A birthday card", "A timesheet", "A lease"]),
    ("What does a Desk Lock stop?", "Expense fraud", ["Pizza parties", "Payday", "Audits"]),
    ("What's the casino currency called?", "Credits", ["SykeBucks", "Tokens", "Vibes"]),
    ("Who signs your paycheck?", "SYKE", ["The intern", "HR", "A very tired printer"]),
    ("What does the Liquidation Dept. do?", "Buys your stuff for almost nothing", ["Sells juice",
                                                                                  "Fires people", "Waters the plants"]),
]

MEMO_TEXT = {
    "bonus": ["Q4 numbers are in and they're {adjective}. Effective immediately, all pay is **×{mult:g}** until "
              "{until}. Do not get used to this.",
              "The Board is in a generous mood (it won't last). Every shift, payday and side gig pays **×{mult:g}** "
              "until {until}."],
    "pizza": ["There is pizza in the break room. There are **{slices} slices**. There are more of you than that. "
              "Good luck.", "To celebrate {reason}, SYKE has ordered pizza. **{slices} slices**, first come first served."],
    "fun": ["Attendance at this afternoon's fun is **mandatory**. RSVP below and SYKE will load **{credits} Credits** "
            "onto your card for the casino. Fun is not optional.",
            "HR says morale is low. The cure is mandatory fun. RSVP and get **{credits} Credits** for Mandatory Fun. "
            "Smiling is encouraged."],
    "audit": ["The auditors are here. All offshore accounts are **frozen** until {until}. Act natural. Do not "
              "make eye contact.", "Routine audit (nothing to worry about, probably). Offshore accounts are "
              "**frozen** until {until}. Shred nothing."],
    "restructure": ["After a long meeting, the Board has decided **{boost}** is the future: shifts there pay "
                    "**double** until {until}. **{cut}** has been \"right-sized\" and pays **half**.",
                    "Restructuring! **{boost}** is now strategically vital (double pay until {until}). **{cut}** "
                    "is now \"a learning opportunity\" (half pay)."],
    "ipo": ["SYKE Inc. has gone public (again). **$SYKE is up {pct}%** and the rest of SYKEX is riding along. "
            "Buy high, apparently."],
    "crash": ["Someone in Finance pressed the wrong button. **SYKEX is down {pct}%** across the board. "
              "SYKE has asked everyone to stay calm and buy the dip."],
    "quiz": ["All-hands quiz! First correct answer wins **{prize}**. One guess each.\n\n**{question}**"],
}
ADJECTIVES = ["fine", "suspicious", "unbelievable (legally)", "up, somehow", "better than MegaCorp's"]
REASONS = ["not getting sued this week", "a record quarter", "the printer working", "SYKE's birthday",
           "nobody reading the terms and conditions"]


def memo_kinds(cfg: dict) -> list[str]:
    kinds = [k for k in cfg.get("kinds") or list(MEMO_KINDS) if k in MEMO_KINDS]
    return kinds or list(MEMO_KINDS)


def memo_every(cfg: dict) -> int:
    try:
        hours = int(cfg.get("every") or DEFAULT_EVERY)
    except (TypeError, ValueError):
        hours = DEFAULT_EVERY
    return max(1, min(72, hours))


class ClaimView(discord.ui.View):
    """One button, claimed once per person, up to `limit` people. `reward(member)` returns the reply text."""

    def __init__(self, *, label: str, emoji: str, limit: int, minutes: int, reward, gone: str) -> None:
        super().__init__(timeout=minutes * 60)
        self.limit = limit
        self.reward = reward
        self.gone = gone
        self.claimed: set[int] = set()
        self.message: discord.Message | None = None
        button = discord.ui.Button(label=label, emoji=emoji, style=discord.ButtonStyle.success)
        button.callback = self.claim
        self.button = button
        self.add_item(button)

    async def claim(self, interaction: discord.Interaction) -> None:
        uid = interaction.user.id
        if uid in self.claimed:
            await interaction.response.send_message("You already got yours. Don't be greedy.", ephemeral=True)
            return
        if len(self.claimed) >= self.limit:
            await interaction.response.send_message(self.gone, ephemeral=True)
            return
        text = await self.reward(interaction.user)
        if text is None:
            await interaction.response.send_message("SYKE Inc. isn't open here right now.", ephemeral=True)
            return
        self.claimed.add(uid)
        if len(self.claimed) >= self.limit:
            self.button.disabled = True
            self.button.label = "All gone"
            self.stop()
            with contextlib.suppress(discord.HTTPException):
                await interaction.message.edit(view=self)
        await interaction.response.send_message(text, ephemeral=True)

    async def on_timeout(self) -> None:
        self.button.disabled = True
        self.button.label = "Over"
        if self.message is not None:
            with contextlib.suppress(discord.HTTPException):
                await self.message.edit(view=self)


class QuizView(discord.ui.View):
    """An all-hands quiz: one guess each; the first right answer wins."""

    def __init__(self, options: list[str], right: int, award) -> None:
        super().__init__(timeout=QUIZ_MINUTES * 60)
        self.right = right
        self.award = award
        self.guessed: set[int] = set()
        self.winner: int | None = None
        self.message: discord.Message | None = None
        for i, label in enumerate(options):
            button = discord.ui.Button(label=label[:80], style=discord.ButtonStyle.secondary)
            button.callback = self._guess(i)
            self.add_item(button)

    def _reveal(self) -> None:
        for i, child in enumerate(self.children):
            child.disabled = True
            if i == self.right:
                child.style = discord.ButtonStyle.success

    def _guess(self, index: int):
        async def callback(interaction: discord.Interaction) -> None:
            uid = interaction.user.id
            if self.winner is not None:
                await interaction.response.send_message("Someone already won this one.", ephemeral=True)
                return
            if uid in self.guessed:
                await interaction.response.send_message("One guess each. That was yours.", ephemeral=True)
                return
            self.guessed.add(uid)
            if index != self.right:
                await interaction.response.send_message("Wrong. HR has been notified.", ephemeral=True)
                return
            text = await self.award(interaction.user)
            if text is None:
                await interaction.response.send_message("SYKE Inc. isn't open here right now.", ephemeral=True)
                return
            self.winner = uid
            self._reveal()
            self.stop()
            await interaction.response.edit_message(view=self)
            with contextlib.suppress(discord.HTTPException):
                await interaction.followup.send(text)
        return callback

    async def on_timeout(self) -> None:
        self._reveal()
        if self.message is not None:
            with contextlib.suppress(discord.HTTPException):
                await self.message.edit(view=self)


def can_manage(ctx) -> bool:
    perms = getattr(ctx.author, "guild_permissions", None)
    return bool(perms and (perms.manage_guild or perms.administrator))


# ── the cog ────────────────────────────────────────────────────────────────

class Company(commands.Cog, name="Company"):
    """SYKE Inc.: departments, promotions, reviews, memos and Employee of the Month."""

    def __init__(self, bot) -> None:
        self.bot = bot
        self.rng = random.Random()

    async def cog_load(self) -> None:
        self.memo_loop.start()

    async def cog_unload(self) -> None:
        self.memo_loop.cancel()

    @property
    def eco(self):
        return self.bot.get_cog("Economy")

    def p(self, ctx) -> str:
        return ctx.clean_prefix if getattr(ctx, "prefix", None) and ctx.prefix != "/" else "/"

    def cfg(self, guild_id: int) -> dict:
        return self.bot.storage.get_config(guild_id, CONFIG)

    def money(self, amount: int) -> str:
        eco = self.eco
        return eco.money(amount) if eco else f"**{int(amount):,}** SykeBucks"

    # -- pictures --

    def icon(self, d: "Department") -> str:
        """A department's icon: SYKE's own drawn emoji once it's uploaded, the standard one until then."""
        eco = self.eco
        return (eco.e(f"dept_{d.key}") if eco else "") or d.emoji

    def look(self, guild_id: int) -> dict:
        """How this server's pictures are drawn: compact banners or full size, and December's decorations."""
        eco = self.eco
        return {"compact": eco.compact(guild_id) if eco else True, "festive": eco.festive(guild_id) if eco else False}

    def now(self, guild_id: int) -> datetime:
        tz_for = getattr(self.bot, "tz_for", None)
        return datetime.now(tz_for(guild_id) if tz_for else None)

    async def picture(self, fn, filename: str, **kwargs) -> discord.File | None:
        """Draw a picture off the event loop; None (the text card alone) if drawing fails."""
        try:
            data = await asyncio.to_thread(fn, **kwargs)
        except Exception:
            log.exception("SYKE Inc. picture failed (%s)", getattr(fn, "__name__", fn))
            return None
        return discord.File(io.BytesIO(data), filename=filename)

    async def certificate(self, guild_id: int, name: str, title: "Title") -> tuple[discord.Embed, discord.File] | None:
        """The framed certificate that comes with a promotion, as a card of its own."""
        from . import company_pictures
        file = await self.picture(company_pictures.certificate, "promotion.png", name=name, title=title.name,
                                  pay=title.pay, when=self.now(guild_id), **self.look(guild_id))
        if file is None:
            return None
        card = embed(f"🎉 {name} is now a {title.name}", "", OK)
        card.set_image(url="attachment://promotion.png")
        return card, file

    async def shift_pictures(self, guild_id: int, key: str, score: shifts.Score, pay: int, card: discord.Embed,
                             promoted: "Title | None", name: str,
                             overtime: bool = False) -> tuple[list[discord.Embed], list[discord.File]]:
        """A finished shift's cards and files: the result picture on the card, then the certificate if promoted."""
        from . import company_pictures
        cards, files = [card], []
        if key in ("mailroom", "breakroom", "finance") and score.detail:
            pic = await self.picture(company_pictures.shift_result, "shift.png", department=key, detail=score.detail,
                                     pay=max(0, pay), xp=score.xp, verdict=score.verdict, overtime=overtime,
                                     **self.look(guild_id))
            if pic is not None:
                card.set_image(url="attachment://shift.png")
                files.append(pic)
        if promoted is not None:
            cert = await self.certificate(guild_id, name, promoted)
            if cert is not None:
                cards.append(cert[0])
                files.append(cert[1])
        return cards, files

    async def avatars(self, members, size: int = 64) -> list[bytes | None]:
        """Members' pictures, fetched a few at a time; None for any that don't arrive in time."""
        gate = asyncio.Semaphore(8)

        async def one(member) -> bytes | None:
            async with gate:
                with contextlib.suppress(Exception):
                    return await asyncio.wait_for(member.display_avatar.with_size(size).read(), timeout=4)
            return None
        return list(await asyncio.gather(*(one(m) for m in members)))

    # -- careers --

    def department_of(self, guild_id: int, user_id: int) -> str:
        key = self.bot.storage.get_config(guild_id, "jobs").get(str(user_id)) or DEFAULT_DEPARTMENT
        return department_key(key) or DEFAULT_DEPARTMENT

    def pay_mult(self, wallet: dict) -> float:
        return title_for(int(wallet.get("career_xp") or 0)).pay

    def department_mult(self, guild_id: int, dept: str) -> float:
        r = self.cfg(guild_id).get("restructure") or {}
        if float(r.get("until") or 0) <= time.time():
            return 1.0
        return 2.0 if r.get("boost") == dept else 0.5 if r.get("cut") == dept else 1.0

    def gain(self, guild_id: int, user_id: int, xp: int, **fields) -> tuple[dict, Title | None]:
        """Add performance points; returns the wallet and the new title if that was a promotion."""
        before = title_index(int(self.bot.storage.econ_wallet(guild_id, user_id).get("career_xp") or 0))
        w = self.bot.storage.econ_career(guild_id, user_id, xp, month_tag(), **fields)
        after = title_index(int(w["career_xp"]))
        return w, (TITLES[after] if after > before else None)

    def promotion_note(self, title: Title, p: str) -> str:
        opened = [d for d in DEPARTMENTS.values() if d.rank == TITLES.index(title)]
        note = f"You're now a **{title.name}** {title.emoji} — pay ×{title.pay:g}."
        if opened:
            note += (f" New department open: {', '.join(f'{self.icon(d)} {d.name}' for d in opened)} "
                     f"(`{p}career {opened[0].name.lower()}`).")
        return note

    @commands.hybrid_command(name="career", aliases=["careers", "jobs", "ladder", "departments", "dept"],
                             with_app_command=False,
                             description="Your title, the promotion ladder, and switching department")
    async def career(self, ctx: commands.Context, *, department: str = "") -> None:
        eco = self.eco
        w = await eco._guard(ctx) if eco else None
        if w is None:
            return
        xp = int(w.get("career_xp") or 0)
        rank = title_index(xp)
        current = self.department_of(ctx.guild.id, ctx.author.id)
        p = self.p(ctx)
        if department:
            key = department_key(department)
            if key is None:
                await ctx.reply(embed=embed("No such department", "Pick one of: " + ", ".join(
                    d.name for d in DEPARTMENTS.values()) + ".", WARN), ephemeral=True)
                return
            d = DEPARTMENTS[key]
            if rank < d.rank:
                need = TITLES[d.rank]
                await ctx.reply(embed=embed("Not yet", f"{self.icon(d)} **{d.name}** is for **{need.name}** and up. "
                                                       f"You're {xp}/{need.need} points there.", WARN), ephemeral=True)
                return
            self.bot.storage.update_config(ctx.guild.id, "jobs", **{str(ctx.author.id): key})
            await ctx.reply(embed=embed("Transferred 🪪", f"Welcome to **{d.name}** {self.icon(d)}. Clock in with `{p}job`.",
                                        OK))
            return
        now, nxt = TITLES[rank], next_title(xp)
        top = (f"{now.emoji} **{now.name}** · pay ×{now.pay:g}\n`{progress_bar(xp)}` {xp:,} points"
               + (f" · **{nxt.need - xp:,}** to {nxt.name}" if nxt else " · the top of the ladder"))
        depts = []
        for d in DEPARTMENTS.values():
            state = " ← you" if d.key == current else ("" if rank >= d.rank else f" · 🔒 {TITLES[d.rank].name}")
            depts.append(f"{self.icon(d)} **{d.name}** · {d.low:,}–{d.high:,} · *{d.task}*{state}")
        ladder = []
        for i, t in enumerate(TITLES):
            mark = "▶" if i == rank else ("✓" if i < rank else "·")
            ladder.append(f"`{mark}` {t.emoji} {t.name} · {t.need:,} pts · ×{t.pay:g}")
        card = embed(f"🏢 {ctx.author.display_name}'s career at SYKE Inc.", top, BRAND)
        card.add_field(name="Departments", value="\n".join(depts), inline=False)
        card.add_field(name="The ladder", value="\n".join(ladder), inline=False)
        card.set_footer(text=f"Points come from shifts ({p}job): right and fast earns most · {p}review once a week · "
                             f"{p}orgchart for everyone's titles")
        await ctx.reply(embed=card)

    @commands.hybrid_command(name="job", aliases=["clockin", "jobshift", "clock"], with_app_command=False,
                             description="Work a shift in your department: a quick mini-game for SykeBucks and points")
    async def job(self, ctx: commands.Context) -> None:
        eco = self.eco
        w = await eco._guard(ctx) if eco else None
        if w is None or not await eco._free(ctx, w):
            return
        now = time.time()
        if w.get("job_at") and now - w["job_at"] < JOB_COOLDOWN:
            await ctx.reply(embed=embed("Off the clock", f"Your next shift starts <t:{int(w['job_at'] + JOB_COOLDOWN)}:R>.",
                                        WARN), ephemeral=True)
            return
        key = self.department_of(ctx.guild.id, ctx.author.id)
        rank = title_index(int(w.get("career_xp") or 0))
        self.bot.storage.econ_adjust(ctx.guild.id, ctx.author.id, job_at=now)    # the shift starts now
        shifts_before = int(w.get("job_shifts") or 0)
        guild_id, user_id, p = ctx.guild.id, ctx.author.id, self.p(ctx)
        name = ctx.author.display_name

        async def done(score: shifts.Score):
            card, pay, promoted = self.settle_shift(guild_id, user_id, key, score, shifts_before, p)
            cards, files = await self.shift_pictures(guild_id, key, score, pay, card, promoted, name)
            if pay <= 0 or score.factor < OVERTIME_MIN:
                return cards, None, files
            offer = shifts.Overtime(user_id, None, cards)
            offer.begin = lambda interaction: self.overtime(offer, guild_id, user_id, key, rank, pay, card,
                                                            interaction, name=name)
            card.add_field(name="⏱️ Overtime?", value="One more quick round. Clean it and this shift pays double; "
                                                     "slip up and you lose half of it.", inline=False)
            return cards, offer, files

        game = self.make_game(key, rank, user_id, done)
        game.message = await ctx.reply(embed=game.card(), view=game)
        await game.start(game.message)

    def make_game(self, key: str, rank: int, user_id: int, done, overtime: bool = False) -> shifts.Game:
        """The mini-game for a department's shift (shorter and faster for overtime)."""
        d = DEPARTMENTS[key]
        if key == "mailroom":
            parcels = shifts.conveyor_parcels(self.rng, shifts.conveyor_count(rank, overtime))
            game = shifts.Conveyor(user_id, done, parcels, overtime=overtime)
        elif key == "breakroom":
            who, drink, order = shifts.barista_order(self.rng, shifts.barista_length(rank, overtime))
            game = shifts.Barista(user_id, done, who, drink, order, self.rng, overtime=overtime)
        elif key == "finance":
            moves = shifts.OVERTIME_TICKS if overtime else shifts.TICKS
            game = shifts.Trading(user_id, done, shifts.market_prices(self.rng, moves), overtime=overtime)
        else:
            question, options, right = make_task(key, self.rng)
            game = shifts.Quiz(user_id, done, f"{self.icon(d)} {d.name} shift", question, options, right,
                               OVERTIME_SECONDS if overtime else JOB_SECONDS, shift_result, overtime=overtime)
        game.icon = self.icon(d)
        return game

    async def overtime(self, offer, guild_id: int, user_id: int, key: str, rank: int, pay: int,
                       shift_card: discord.Embed, interaction, name: str = "You") -> None:
        d = DEPARTMENTS[key]

        async def done(score: shifts.Score):
            change = shifts.overtime_change(pay, score.won)
            if change < 0:
                change = -min(-change, int(self.bot.storage.econ_wallet(guild_id, user_id).get("cash") or 0))
            self.bot.storage.econ_adjust(guild_id, user_id, cash=change)
            promoted = None
            if score.won:
                _, promoted = self.gain(guild_id, user_id, 1)
            eco = self.eco
            if score.won:
                head, colour = f"Clean overtime: this shift paid double, {eco.money(change)} more.", OK
            else:
                head, colour = (f"Overtime went wrong: you gave back half the shift's pay ({eco.money(-change)})."
                                if change else "Overtime went wrong, but there was nothing left to take."), WARN
            card = embed(f"{self.icon(d)} Overtime done", "\n".join(score.lines + [score.verdict, "", head]), colour)
            if promoted is not None:
                card.add_field(name="🎉 Promoted", value=self.promotion_note(promoted, "!"), inline=False)
            cards, files = await self.shift_pictures(guild_id, key, score, change, card, promoted, name,
                                                     overtime=True)
            return cards, None, files

        game = self.make_game(key, rank, user_id, done, overtime=True)
        game.message = offer.message
        if interaction is not None:
            await interaction.response.edit_message(embed=game.card(), view=game, attachments=[])
        elif offer.message is not None:
            await offer.message.edit(embed=game.card(), view=game, attachments=[])
        await game.start(game.message)

    def settle_shift(self, guild_id: int, user_id: int, key: str, score: shifts.Score, shifts_before: int,
                     p: str) -> tuple[discord.Embed, int, Title | None]:
        """Pay and points for a finished shift, the same sum for every department's game."""
        eco = self.eco
        d = DEPARTMENTS[key]
        wallet = self.bot.storage.econ_wallet(guild_id, user_id)
        title = title_for(int(wallet.get("career_xp") or 0))
        pay = int(self.rng.randint(d.low, d.high) * score.factor * title.pay * eco.happy(guild_id)
                  * self.department_mult(guild_id, key) * eco.work_boost(guild_id, user_id))
        shifts_done = shifts_before + 1
        self.bot.storage.econ_adjust(guild_id, user_id, cash=pay)
        _, promoted = self.gain(guild_id, user_id, score.xp, job_shifts=shifts_done)
        good = score.factor >= 1.0
        result = embed(f"{self.icon(d)} Shift done", "\n".join(score.lines + [
            f"{score.verdict} You earned {eco.money(pay)}" + (f" and **+{score.xp}** points." if score.xp else ".")]),
            OK if good else WARN)
        if promoted is not None:
            result.add_field(name="🎉 Promoted", value=self.promotion_note(promoted, p), inline=False)
        result.set_footer(text=f"{shifts_done} shifts worked · {title.name} pay ×{title.pay:g} · next shift in "
                               f"{JOB_COOLDOWN // 60} min")
        return result, pay, promoted

    @commands.hybrid_command(name="review", aliases=["perf", "appraisal", "performance"], with_app_command=False,
                             description="Your weekly performance review: a rating and maybe a bonus")
    async def review(self, ctx: commands.Context) -> None:
        eco = self.eco
        w = await eco._guard(ctx) if eco else None
        if w is None or not await eco._free(ctx, w):
            return
        now = time.time()
        p = self.p(ctx)
        if w.get("review_at") and now - w["review_at"] < REVIEW_COOLDOWN:
            await ctx.reply(embed=embed("Your review isn't due", f"Next review <t:{int(w['review_at'] + REVIEW_COOLDOWN)}:R>. "
                                        f"Keep working shifts (`{p}job`).", WARN), ephemeral=True)
            return
        xp, total_shifts = int(w.get("career_xp") or 0), int(w.get("job_shifts") or 0)
        points, worked = xp - int(w.get("review_xp") or 0), total_shifts - int(w.get("review_shifts") or 0)
        if worked < REVIEW_MIN_SHIFTS:
            await ctx.reply(embed=embed("Not enough to review", f"Work at least **{REVIEW_MIN_SHIFTS}** shifts since your "
                                        f"last review (you've done {worked}). `{p}job` to clock in.", WARN),
                            ephemeral=True)
            return
        name, stars, share, bonus_xp = rating_for(max(0, points), worked)
        title = title_for(xp)
        bonus = int(REVIEW_BASE * title.pay * share)
        if bonus:
            self.bot.storage.econ_adjust(ctx.guild.id, ctx.author.id, cash=bonus)
        w2, promoted = self.gain(ctx.guild.id, ctx.author.id, bonus_xp, review_at=now)
        self.bot.storage.econ_adjust(ctx.guild.id, ctx.author.id, review_xp=int(w2["career_xp"]),
                                     review_shifts=total_shifts)
        demoted = title_index(int(w2["career_xp"])) < title_index(xp)
        note = self.rng.choice(REVIEW_NOTES[name])
        body = (f"**{name}** {'★' * stars}{'☆' * (5 - stars)}\n*{note}*\n\n"
                f"{worked} shifts reviewed · {points / worked:.1f} points a shift")
        if bonus:
            body += f"\nPerformance bonus: {eco.money(bonus)}"
        if bonus_xp:
            body += f"\n{'+' if bonus_xp > 0 else ''}{bonus_xp} points"
        card = embed(f"📋 Performance review: {ctx.author.display_name}", body, OK if share >= 0.6 else WARN)
        if promoted is not None:
            card.add_field(name="🎉 Promoted", value=self.promotion_note(promoted, p), inline=False)
        if demoted:
            card.add_field(name="📉 Demoted", value=f"You're a **{title_for(int(w2['career_xp'])).name}** again.",
                           inline=False)
        card.set_footer(text="Next review in 7 days · reviewed by SYKE, CEO")
        from . import company_pictures
        gid = ctx.guild.id
        now_title = title_for(int(w2["career_xp"]))
        cards, files = [card], []
        pic = await self.picture(company_pictures.review_card, "review.png", name=ctx.author.display_name,
                                 title=now_title.name, rating=name, stars=stars, note=note, shifts=worked,
                                 per_shift=points / worked, bonus=bonus, points=bonus_xp, when=self.now(gid),
                                 promoted=promoted.name if promoted else None,
                                 demoted=now_title.name if demoted else None, **self.look(gid))
        if pic is not None:
            card.set_image(url="attachment://review.png")
            files.append(pic)
        if promoted is not None:
            cert = await self.certificate(gid, ctx.author.display_name, promoted)
            if cert is not None:
                cards.append(cert[0])
                files.append(cert[1])
        await ctx.reply(**shifts.message_parts(cards), **({"files": files} if files else {}))

    # -- Employee of the Month --

    @commands.hybrid_command(name="eotm", aliases=["employeeofthemonth", "employee"], with_app_command=False,
                             description="Employee of the Month, and who's in the running this month")
    async def eotm(self, ctx: commands.Context) -> None:
        eco = self.eco
        if eco is None or await eco._guard(ctx) is None:
            return
        cfg = self.cfg(ctx.guild.id)
        tag = month_tag()
        lines = []
        for i, row in enumerate(self.bot.storage.econ_month_top(ctx.guild.id, tag, 10), 1):
            lines.append(f"`{i:>2}` <@{row['user_id']}> · **{row['month_xp']:,}** points")
        holder = cfg.get("eotm_holder")
        crowned = month_name(int(cfg.get('eotm_month') or previous_month(tag)))
        head = f"👑 **{crowned}:** <@{holder}>\n\n" if holder else "Nobody has been crowned yet.\n\n"
        body = head + f"**In the running for {month_name(tag)}**\n" + ("\n".join(lines) or "Nobody's worked a shift yet.")
        card = embed("🏆 Employee of the Month", body, BRAND)
        card.set_footer(text=f"Most performance points this month wins {EOTM_BONUS:,} SykeBucks and a badge")
        file = None
        member = ctx.guild.get_member(int(holder)) if holder else None
        if member is not None:
            file = await self.poster(ctx.guild.id, member, crowned, cfg.get("eotm_points"))
            if file is not None:
                card.set_image(url=f"attachment://{file.filename}")
        await ctx.reply(embed=card, allowed_mentions=discord.AllowedMentions.none(),
                        **({"file": file} if file else {}))

    @commands.command(name="orgchart", aliases=["org", "organisation", "organization", "hierarchy"],
                      description="SYKE Inc. here as an org chart: everyone who's worked a shift, under their title")
    async def orgchart(self, ctx: commands.Context) -> None:
        eco = self.eco
        if eco is None or await eco._guard(ctx) is None:
            return
        from . import company_pictures
        look = self.look(ctx.guild.id)
        room = 12 if look["compact"] else 10
        tiers = [{"title": t.name, "need": t.need, "count": 0, "people": []} for t in TITLES]
        for row in self.bot.storage.econ_roster(ctx.guild.id):
            member = ctx.guild.get_member(int(row["user_id"]))
            if member is None or member.bot:
                continue
            tier = tiers[title_index(int(row["career_xp"]))]
            tier["count"] += 1
            if len(tier["people"]) < room:
                tier["people"].append(member)
        everyone = [m for t in tiers for m in t["people"]]
        pictures = dict(zip((m.id for m in everyone), await self.avatars(everyone, 64)))
        for t in tiers:
            t["members"] = [(m.display_name, pictures.get(m.id)) for m in t.pop("people")]
        staff = sum(t["count"] for t in tiers)
        top = next((t for t in reversed(tiers) if t["count"]), None)
        body = (f"**{staff}** {'person has' if staff == 1 else 'people have'} worked a shift here."
                + (f" The highest title held: **{top['title']}**." if top else "")
                + f"\n`{self.p(ctx)}career` for your own place on the ladder.")
        card = embed("🏢 SYKE Inc. org chart", body, BRAND)
        file = await self.picture(company_pictures.org_chart, "orgchart.png", tiers=tiers, server=ctx.guild.name,
                                  **look)
        if file is not None:
            card.set_image(url="attachment://orgchart.png")
        await ctx.reply(embed=card, **({"file": file} if file else {}))

    async def poster(self, guild_id: int, member, month: str, points) -> discord.File | None:
        """The Employee of the Month poster: their portrait in a gold frame with a brass plaque."""
        from . import company_pictures
        wins = int((self.cfg(guild_id).get("eotm_wins") or {}).get(str(member.id), 1))
        look = self.look(guild_id)
        avatar = (await self.avatars([member], 256 if look["compact"] else 512))[0]
        return await self.picture(company_pictures.eotm_poster, "eotm.png", name=member.display_name, month=month,
                                  points=int(points) if points is not None else None, wins=max(1, wins),
                                  avatar=avatar, **look)

    async def crown(self, guild: discord.Guild, month: int) -> int | None:
        """Crown the Employee of the Month for `month` (once). Returns the winner's id."""
        cfg = self.cfg(guild.id)
        if int(cfg.get("eotm_month") or 0) >= month:
            return None
        top = self.bot.storage.econ_month_top(guild.id, month, 1)
        winner = top[0]["user_id"] if top else None
        wins = dict(cfg.get("eotm_wins") or {})
        old = cfg.get("eotm_holder")
        if winner is not None:
            wins[str(winner)] = int(wins.get(str(winner), 0)) + 1
            self.bot.storage.econ_adjust(guild.id, winner, cash=EOTM_BONUS)
        points = top[0]["month_xp"] if top else None
        self.bot.storage.update_config(guild.id, CONFIG, eotm_month=month, eotm_holder=winner, eotm_wins=wins,
                                       eotm_points=points)
        if winner is None:
            return None
        role = guild.get_role(int(cfg.get("eotm_role") or 0)) if cfg.get("eotm_role") else None
        if role is not None:
            with contextlib.suppress(discord.HTTPException):
                if old and old != winner:
                    member = guild.get_member(int(old))
                    if member is not None and role in member.roles:
                        await member.remove_roles(role, reason="SYKE Inc.: Employee of the Month passed on")
                member = guild.get_member(winner)
                if member is not None:
                    await member.add_roles(role, reason="SYKE Inc.: Employee of the Month")
        member = guild.get_member(winner)
        who = member.display_name if member is not None else "our top performer"
        text = (f"Congratulations to <@{winner}>, **Employee of the Month for {month_name(month)}** with "
                f"**{points:,}** performance points. They get a {EOTM_BONUS:,} SykeBucks bonus, a badge on their "
                f"employee card{', and ' + role.mention if role else ''}. Everyone else: try harder.")
        art_text = text.replace(f"<@{winner}>", who)
        if role is not None:
            art_text = art_text.replace(role.mention, f"the {role.name} role")
        picture = None
        if member is not None:
            with contextlib.suppress(Exception):
                picture = await self.poster(guild.id, member, month_name(month), points)
        await self.post_memo(guild, "eotm", "Employee of the Month", "🏆", text, record=True, art_text=art_text,
                             picture=picture)
        return winner

    # -- memos --

    def record(self, guild_id: int, kind: str, title: str, text: str) -> None:
        history = list(self.cfg(guild_id).get("history") or [])
        history.insert(0, {"kind": kind, "title": title, "text": text[:500], "at": time.time()})
        self.bot.storage.update_config(guild_id, CONFIG, history=history[:HISTORY])

    def memo_channel(self, guild: discord.Guild):
        cid = self.cfg(guild.id).get("channel")
        channel = guild.get_channel(int(cid)) if cid else None
        if channel is None or not hasattr(channel, "send"):
            return None
        me = guild.me
        if me is not None and hasattr(channel, "permissions_for"):
            perms = channel.permissions_for(me)
            if not (perms.send_messages and perms.view_channel):
                return None
        return channel

    async def post_memo(self, guild: discord.Guild, kind: str, title: str, emoji: str, text: str, *,
                        view: discord.ui.View | None = None, record: bool = True, channel=None,
                        art_kind: str | None = None, art_text: str | None = None,
                        picture: discord.File | None = None):
        channel = channel or self.memo_channel(guild)
        if record:
            self.record(guild.id, kind, title, text)
        if channel is None:
            return None
        card = embed(f"{emoji} Memo: {title}", text, BRAND)
        card.set_footer(text="SYKE Inc. internal memo · from SYKE, CEO · do not forward")
        kwargs: dict = {"embed": card}
        file = picture
        if file is None:
            from . import company_art
            file = await self.picture(company_art.memo_card, "memo.png", title=title, kind=art_kind or kind,
                                      text=art_text or text, when=self.now(guild.id), **self.look(guild.id))
        if file is not None:
            card.set_image(url=f"attachment://{file.filename}")
        if file is not None:
            kwargs["file"] = file
        if view is not None:
            kwargs["view"] = view
        ping = self.cfg(guild.id).get("ping")
        role = guild.get_role(int(ping)) if ping else None
        if role is not None:
            kwargs["content"] = role.mention
            kwargs["allowed_mentions"] = discord.AllowedMentions(roles=[role], users=False, everyone=False)
        else:
            kwargs["allowed_mentions"] = discord.AllowedMentions.none()
        try:
            message = await channel.send(**kwargs)
        except discord.HTTPException:
            log.warning("Couldn't post a memo in %s", guild.id, exc_info=True)
            return None
        if view is not None and hasattr(view, "message"):
            view.message = message
        return message

    def until(self, seconds: float) -> tuple[float, str]:
        at = time.time() + seconds
        return at, f"<t:{int(at)}:t>"

    async def send_memo(self, guild: discord.Guild, kind: str | None = None, channel=None) -> str | None:
        """Post one memo (a random enabled kind unless given) and apply its effect. Returns the kind posted."""
        cfg = self.cfg(guild.id)
        kinds = memo_kinds(cfg)
        if self.bot.get_cog("StripExtras") is None:
            kinds = [k for k in kinds if k != "market"] or ["bonus"]
        kind = kind if kind in MEMO_KINDS else self.rng.choice(kinds)
        name, emoji, _ = MEMO_KINDS[kind]
        storage, rng, gid = self.bot.storage, self.rng, guild.id
        view = None
        art_kind = None
        if kind == "bonus":
            mult = rng.choice([1.5, 2.0])
            at, when = self.until(3600)
            storage.update_config(gid, ECONOMY, happy_until=at, happy_mult=mult)
            text = rng.choice(MEMO_TEXT["bonus"]).format(adjective=rng.choice(ADJECTIVES), mult=mult, until=when)
        elif kind == "pizza":
            text = rng.choice(MEMO_TEXT["pizza"]).format(slices=PIZZA_SLICES, reason=rng.choice(REASONS))

            async def slice_(member) -> str | None:
                if not self.open(gid):
                    return None
                amount = rng.randint(150, 350)
                storage.econ_touch(gid, member.id, self.eco.starting_cash(gid) if self.eco else 0)
                storage.econ_adjust(gid, member.id, cash=amount)
                return f"🍕 You got a slice — and {self.money(amount)} stuck to the box."

            view = ClaimView(label="Grab a slice", emoji="🍕", limit=PIZZA_SLICES, minutes=PIZZA_MINUTES,
                             reward=slice_, gone="The pizza's gone. Someone took three slices.")
        elif kind == "fun":
            text = rng.choice(MEMO_TEXT["fun"]).format(credits=FUN_CREDITS)

            async def rsvp(member) -> str | None:
                if not self.open(gid):
                    return None
                storage.econ_touch(gid, member.id, self.eco.starting_cash(gid) if self.eco else 0)
                storage.econ_adjust(gid, member.id, chips=FUN_CREDITS)
                return f"🎉 You're on the list. **{FUN_CREDITS} Credits** are on your card. Have mandatory fun."

            view = ClaimView(label="RSVP", emoji="🎉", limit=FUN_SEATS, minutes=FUN_MINUTES, reward=rsvp,
                             gone="Fun is at capacity. You'll have to have fun at your desk.")
        elif kind == "audit":
            at, when = self.until(AUDIT_HOURS * 3600)
            storage.update_config(gid, ECONOMY, audit_until=at)
            text = rng.choice(MEMO_TEXT["audit"]).format(until=when)
        elif kind == "restructure":
            boost, cut = rng.sample(list(DEPARTMENTS), 2)
            at, when = self.until(RESTRUCTURE_HOURS * 3600)
            storage.update_config(gid, CONFIG, restructure={"boost": boost, "cut": cut, "until": at})
            text = rng.choice(MEMO_TEXT["restructure"]).format(boost=DEPARTMENTS[boost].name,
                                                                cut=DEPARTMENTS[cut].name, until=when)
        elif kind == "market":
            market = self.bot.get_cog("StripExtras")
            if rng.random() < 0.5:
                pct = rng.randint(15, 35)
                market.shock(gid, 1 + pct / 100, ["SYKE"])
                others = [t for t in market.market(gid)["prices"] if t != "SYKE"]
                market.shock(gid, 1 + rng.randint(5, 12) / 100, others)
                name, emoji, art_kind = "IPO", "📈", "ipo"
                text = rng.choice(MEMO_TEXT["ipo"]).format(pct=pct)
            else:
                pct = rng.randint(10, 25)
                market.shock(gid, 1 - pct / 100)
                name, emoji, art_kind = "Market crash", "📉", "crash"
                text = rng.choice(MEMO_TEXT["crash"]).format(pct=pct)
        else:  # quiz
            question, right, wrong = rng.choice(QUIZ)
            options = wrong[:] + [right]
            rng.shuffle(options)
            prize = rng.randint(5, 12) * 100
            text = MEMO_TEXT["quiz"][0].format(prize=f"{prize:,} SykeBucks", question=question)

            async def award(member) -> str | None:
                if not self.open(gid):
                    return None
                storage.econ_touch(gid, member.id, self.eco.starting_cash(gid) if self.eco else 0)
                storage.econ_adjust(gid, member.id, cash=prize)
                return f"🏆 {member.mention} got it: **{right}**. {self.money(prize)} is on its way."

            view = QuizView(options, options.index(right), award)
        await self.post_memo(guild, kind, name, emoji, text, view=view, channel=channel, art_kind=art_kind)
        return kind

    def open(self, guild_id: int) -> bool:
        eco = self.eco
        return bool(eco and eco._open(guild_id))

    @tasks.loop(minutes=2)
    async def memo_loop(self) -> None:
        now = time.time()
        for guild in list(self.bot.guilds):
            try:
                await self.check_guild(guild, now)
            except Exception:
                log.exception("Company memo check failed in %s", getattr(guild, "id", "?"))

    async def check_guild(self, guild: discord.Guild, now: float) -> None:
        if not self.open(guild.id):
            return
        cfg = self.cfg(guild.id)
        if cfg.get("eotm", True):
            this = month_tag(now)
            if not cfg.get("eotm_month"):
                self.bot.storage.update_config(guild.id, CONFIG, eotm_month=previous_month(this))
            elif int(cfg["eotm_month"]) < previous_month(this):
                await self.crown(guild, previous_month(this))
        if not cfg.get("memos") or not cfg.get("channel"):
            return
        every = memo_every(cfg) * 3600
        next_at = float(cfg.get("next_at") or 0)
        if not next_at:
            self.bot.storage.update_config(guild.id, CONFIG, next_at=now + every * self.rng.uniform(0.3, 1.0))
            return
        if now < next_at:
            return
        self.bot.storage.update_config(guild.id, CONFIG, next_at=now + every * self.rng.uniform(0.75, 1.25))
        if self.memo_channel(guild) is not None:
            await self.send_memo(guild)

    @memo_loop.before_loop
    async def _before_memos(self) -> None:
        await self.bot.wait_until_ready()

    @commands.group(name="memo", aliases=["memos"], invoke_without_command=True, case_insensitive=True,
                    description="SYKE's company memos: the latest ones, or (admins) send one now")
    async def memo(self, ctx: commands.Context) -> None:
        if ctx.guild is None:
            return
        cfg = self.cfg(ctx.guild.id)
        lines = []
        for m in (cfg.get("history") or [])[:8]:
            emoji = MEMO_KINDS.get(m.get("kind"), ("", "🏆" if m.get("kind") == "eotm" else "📌"))[1]
            lines.append(f"{emoji} **{m.get('title')}** · <t:{int(m.get('at') or 0)}:R>")
        channel = cfg.get("channel")
        state = (f"Memos go to <#{channel}> about every {memo_every(cfg)} hours." if cfg.get("memos") and channel
                 else "Memos are off. An admin can turn them on in the dashboard (SYKE Inc. page) or with "
                      f"`{self.p(ctx)}memo channel #channel`.")
        card = embed("📌 Company memos", state + "\n\n" + ("\n".join(lines) or "No memos yet."), BRAND)
        card.set_footer(text=f"{self.p(ctx)}memo send [kind] · kinds: {', '.join(MEMO_KINDS)}")
        await ctx.reply(embed=card)

    @memo.command(name="send", aliases=["post", "now"])
    async def memo_send(self, ctx: commands.Context, kind: str = "") -> None:
        if ctx.guild is None or not can_manage(ctx):
            await ctx.reply(embed=embed("Board members only", "You need Manage Server to send a memo.", WARN))
            return
        if not self.open(ctx.guild.id):
            await ctx.reply(embed=embed("SYKE Inc. is closed here", f"Open it with `{self.p(ctx)}economy on` first.", WARN))
            return
        kind = kind.lower().strip()
        if kind in ("ipo", "crash"):
            kind = "market"
        if kind and kind not in MEMO_KINDS:
            await ctx.reply(embed=embed("No such memo", f"Kinds: {', '.join(MEMO_KINDS)}.", WARN))
            return
        channel = self.memo_channel(ctx.guild) or ctx.channel
        sent = await self.send_memo(ctx.guild, kind or None, channel=channel)
        await ctx.reply(embed=embed("📌 Memo sent", f"**{MEMO_KINDS[sent][0]}** went to {channel.mention}.", OK))

    @memo.command(name="channel")
    async def memo_channel_cmd(self, ctx: commands.Context, channel: discord.TextChannel) -> None:
        if ctx.guild is None or not can_manage(ctx):
            await ctx.reply(embed=embed("Board members only", "You need Manage Server for that.", WARN))
            return
        self.bot.storage.update_config(ctx.guild.id, CONFIG, channel=channel.id, memos=True, next_at=None)
        await ctx.reply(embed=embed("📌 Memos on", f"SYKE will post memos in {channel.mention} about every "
                                                  f"{memo_every(self.cfg(ctx.guild.id))} hours.", OK))

    @memo.command(name="off")
    async def memo_off(self, ctx: commands.Context) -> None:
        if ctx.guild is None or not can_manage(ctx):
            await ctx.reply(embed=embed("Board members only", "You need Manage Server for that.", WARN))
            return
        self.bot.storage.update_config(ctx.guild.id, CONFIG, memos=False)
        await ctx.reply(embed=embed("📌 Memos off", "SYKE will stop posting memos here.", OK))

    @memo.command(name="every")
    async def memo_every_cmd(self, ctx: commands.Context, hours: int) -> None:
        if ctx.guild is None or not can_manage(ctx):
            await ctx.reply(embed=embed("Board members only", "You need Manage Server for that.", WARN))
            return
        hours = max(1, min(72, hours))
        self.bot.storage.update_config(ctx.guild.id, CONFIG, every=hours, next_at=None)
        await ctx.reply(embed=embed("📌 Memo schedule", f"About one memo every **{hours}** hours.", OK))

    # -- for the dashboard --

    def status(self, guild_id: int) -> dict:
        cfg = self.cfg(guild_id)
        eco_cfg = self.bot.storage.get_config(guild_id, ECONOMY)
        now = time.time()
        r = cfg.get("restructure") or {}
        return {
            "bonus": {"until": eco_cfg.get("happy_until"), "mult": eco_cfg.get("happy_mult")}
            if float(eco_cfg.get("happy_until") or 0) > now else None,
            "audit": eco_cfg.get("audit_until") if float(eco_cfg.get("audit_until") or 0) > now else None,
            "restructure": {"boost": DEPARTMENTS[r["boost"]].name, "cut": DEPARTMENTS[r["cut"]].name,
                            "until": r.get("until")} if float(r.get("until") or 0) > now else None,
            "nextMemo": cfg.get("next_at") if cfg.get("memos") else None,
        }
