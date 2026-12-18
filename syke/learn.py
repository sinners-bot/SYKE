"""Learn: facts, trivia, definitions, Wikipedia, today in history, word of the day, a calculator — and channels
that post them on a schedule. No AI calls: everything comes from free public sources, with fallbacks.

On demand (everyone):
    fact                        a random fact
    trivia [category] [easy|medium|hard]     multiple choice with buttons; `trivia top`, `trivia categories`
    define <word>               dictionary definition, pronunciation, example
    wiki <topic>                Wikipedia summary
    todayinhistory              events from today's date in history
    wotd                        word of the day
    calc <expression>           a safe calculator — 2^10, sqrt(2), 15% of 80, sin(pi/2)

Learning channels (Manage Channels):
    learn facts #ch [every 12h]     learn trivia #ch [every 6h]     learn word #ch     learn history #ch
    learn off <facts|trivia|word|history>     learn           (settings)

Sources: uselessfacts.jsph.pl, Open Trivia DB, dictionaryapi.dev, Wikipedia — all free, no keys.
"""

from __future__ import annotations

import ast
import asyncio
import contextlib
import hashlib
import html
import logging
import math
import operator
import random
import re
import time
from datetime import datetime, timezone
from urllib.parse import quote, unquote

import discord
import httpx
from discord.ext import commands, tasks

from .style import DOT, SKY as LEARN_COLOUR, line, panel, subtext, text
from .moderation import BRAND, DANGER, OK, WARN, embed, moderator, parse_duration

log = logging.getLogger("syke.learn")

KEY = "learn"
UA = {"User-Agent": "SYKE-discord-bot/1.0 (Discord bot; educational commands)"}
FACTS_API = "https://uselessfacts.jsph.pl/api/v2/facts/random"
TRIVIA_API = "https://opentdb.com/api.php"
DICT_API = "https://api.dictionaryapi.dev/api/v2/entries/en/"
WIKI_SUMMARY = "https://en.wikipedia.org/api/rest_v1/page/summary/"
WIKI_SEARCH = "https://en.wikipedia.org/w/api.php"
WIKI_ONTHISDAY = "https://en.wikipedia.org/api/rest_v1/feed/onthisday/events/"
REMEMBER_FACTS = 300

CATEGORIES = {
    "general": 9, "books": 10, "film": 11, "movies": 11, "music": 12, "tv": 14, "games": 15, "videogames": 15,
    "boardgames": 16, "science": 17, "nature": 17, "computers": 18, "tech": 18, "math": 19, "maths": 19,
    "mythology": 20, "sports": 21, "geography": 22, "history": 23, "politics": 24, "art": 25, "celebrities": 26,
    "animals": 27, "vehicles": 28, "cars": 28, "comics": 29, "gadgets": 30, "anime": 31, "cartoons": 32,
}
CATEGORY_NAMES = {9: "General Knowledge", 10: "Books", 11: "Film", 12: "Music", 14: "Television", 15: "Video Games",
                  16: "Board Games", 17: "Science & Nature", 18: "Computers", 19: "Mathematics", 20: "Mythology",
                  21: "Sports", 22: "Geography", 23: "History", 24: "Politics", 25: "Art", 26: "Celebrities",
                  27: "Animals", 28: "Vehicles", 29: "Comics", 30: "Gadgets", 31: "Anime & Manga", 32: "Cartoons"}
DIFFICULTIES = ("easy", "medium", "hard")
POINTS = {"easy": 1, "medium": 2, "hard": 3}

# Fallback facts for when the facts API is down. Kept to well-established ones.
FACTS = (
    "Octopuses have three hearts and blue blood.",
    "A day on Venus (243 Earth days) is longer than its year (225 Earth days).",
    "Botanically, bananas are berries — and strawberries aren't.",
    "The Eiffel Tower can grow about 15 cm taller in summer as its iron expands in the heat.",
    "Sharks have existed for over 400 million years — longer than trees have.",
    "Wombats produce cube-shaped poop.",
    "A group of flamingos is called a flamboyance.",
    "Teaching at Oxford University began around 1096 — before the Aztec capital Tenochtitlan was founded in 1325.",
    "Cleopatra lived closer in time to the Moon landing than to the building of the Great Pyramid of Giza.",
    "There are more possible games of chess than atoms in the observable universe.",
    "At its triple point, water can boil and freeze at the same time.",
    "A blue whale's heart can weigh around 180 kg (about 400 lb).",
    "Sunlight takes about 8 minutes and 20 seconds to reach Earth.",
    "Butterflies taste with their feet.",
    "Venus is the hottest planet in the solar system, even though Mercury is closer to the Sun.",
    "The Anglo-Zanzibar War of 1896 lasted under an hour — the shortest war on record.",
    "A lightning bolt can be about five times hotter than the surface of the Sun.",
    "Koala fingerprints are so similar to human ones that they could confuse a crime-scene investigator.",
    "Fredric Baur, who designed the Pringles can, had some of his ashes buried in one.",
    "Scotland's national animal is the unicorn.",
    "Antarctica is the largest desert on Earth — deserts are defined by low precipitation, not heat.",
    "The dot over a lowercase i or j is called a tittle.",
    "Saturn is less dense than water.",
    "Earth has roughly 3 trillion trees — more than the estimated 100–400 billion stars in the Milky Way.",
    "The Great Wall of China isn't visible to the naked eye from the Moon.",
    "An ostrich's eye is bigger than its brain.",
    "Old church windows are thicker at the bottom because of how glass was made then — not because glass flows.",
    "Tardigrades have survived exposure to the vacuum of space.",
    "In 1947, engineers taped a moth found in the Harvard Mark II computer into the logbook as the first 'bug'.",
    "A googol is 1 followed by 100 zeros — Google's name comes from a misspelling of it.",
    "Neptune completed its first full orbit since its discovery (in 1846) only in 2011.",
    "The Moon drifts about 3.8 cm farther from Earth every year.",
    "Crows can recognise individual human faces and remember them for years.",
    "Earth's days are slowly getting longer — by roughly 1.7 milliseconds per century.",
    "The Sahara was green, with lakes and grasslands, roughly 11,000 to 5,000 years ago.",
    "The Atlantic Ocean widens by about 2.5 cm a year as the plates beneath it spread.",
    "Russia spans 11 time zones.",
    "Counting its overseas territories, France has 12 time zones — more than any other country.",
    "Polar bears have black skin under fur that is actually transparent.",
    "Hummingbirds can fly backwards.",
    "Light travels at about 299,792 km per second.",
    "Diamonds and the graphite in pencils are both made of pure carbon.",
    "Earth's inner core is roughly as hot as the surface of the Sun.",
    "Venus spins in the opposite direction to most planets, so the Sun rises in the west there.",
    "Jupiter's Great Red Spot is a storm wider than Earth.",
    "The human brain uses about 20% of the body's energy while making up about 2% of its weight.",
    "Adults have 206 bones, but babies are born with around 270 — many fuse as they grow.",
    "The smallest bone in the human body is the stapes, in the middle ear.",
    "Mosquitoes cause more human deaths than any other animal, through the diseases they spread.",
    "The QWERTY keyboard layout was designed for typewriters in the 1870s.",
    "Ray Tomlinson sent the first networked email in 1971 and chose the @ sign for addresses.",
    "A teaspoon of neutron star material would weigh billions of tonnes on Earth.",
    "Honey can keep for thousands of years — its low moisture and acidity stop bacteria growing.",
    "Sodium and potassium react violently with water.",
    "Mount Everest still rises by a few millimetres each year.",
    "Pluto hasn't finished a single orbit of the Sun since it was discovered in 1930 — one takes 248 years.",
    "Sound travels about four times faster in water than in air.",
    "The Pacific Ocean covers more of Earth's surface than all the land combined.",
    "An adult human body contains about 5 litres of blood.",
    "The International Space Station orbits Earth about every 90 minutes.",
    "Lightning strikes Earth around 40 to 50 times every second.",
)

WORDS = (
    "serendipity", "ephemeral", "petrichor", "mellifluous", "ineffable", "luminous", "quixotic", "halcyon",
    "sonorous", "ebullient", "lucid", "eloquent", "nefarious", "ubiquitous", "effervescent", "resilience",
    "solitude", "epiphany", "labyrinth", "nostalgia", "paradox", "quintessential", "sanguine", "tenacious",
    "vicarious", "whimsical", "zenith", "cacophony", "euphoria", "felicity", "gregarious", "hiatus", "idyllic",
    "juxtapose", "kaleidoscope", "lethargic", "magnanimous", "nonchalant", "obfuscate", "pernicious", "quandary",
    "recalcitrant", "surreptitious", "tranquil", "unfathomable", "verbose", "wanderlust", "yearn", "zealous",
    "alacrity", "benevolent", "candor", "diligent", "enigma", "fortuitous", "garrulous", "hubris", "impetuous",
    "jubilant", "kinetic", "laconic", "meticulous", "nuance", "opulent", "pragmatic", "reverie", "scintillating",
    "taciturn", "umbrage", "venerable", "wistful", "ambivalent", "cognizant", "dichotomy", "esoteric",
    "facetious", "gratuitous", "hyperbole", "incongruous", "loquacious", "myriad", "nascent", "ostentatious",
    "perfunctory", "redolent", "sycophant", "tenuous", "aplomb", "bucolic", "cogent", "demure", "ennui",
    "fastidious", "gossamer", "harbinger", "insouciant", "languid", "mercurial", "nebulous", "panacea",
    "penchant", "plethora", "quagmire", "rapport", "sagacious", "serene", "stoic", "sublime", "verdant",
)


# --- calculator ---

_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow,
        ast.USub: operator.neg, ast.UAdd: operator.pos}
_FUNCS = {"sqrt": math.sqrt, "sin": math.sin, "cos": math.cos, "tan": math.tan, "asin": math.asin,
          "acos": math.acos, "atan": math.atan, "log": math.log10, "ln": math.log, "log2": math.log2,
          "abs": abs, "round": round, "floor": math.floor, "ceil": math.ceil, "exp": math.exp,
          "factorial": math.factorial, "deg": math.degrees, "rad": math.radians}
_CONSTS = {"pi": math.pi, "e": math.e, "tau": math.tau}


class CalcError(ValueError):
    pass


def _tidy(expr: str) -> str:
    e = expr.strip().lower().replace("×", "*").replace("÷", "/").replace("^", "**").replace("π", "pi")
    e = re.sub(r"(\d)\s*x\s*(\d)", r"\1*\2", e)                      # 3 x 4
    e = re.sub(r"([\d.]+)\s*%\s*of\s*", r"(\1/100)*", e)             # 15% of 80
    e = re.sub(r"([\d.]+)\s*%", r"(\1/100)", e)                      # 15%
    e = re.sub(r"(\d)\s*(pi|e\b|tau|\()", r"\1*\2", e)               # 2pi, 3(4)
    return e


def _eval(node):
    if isinstance(node, ast.Expression):
        return _eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.Name) and node.id in _CONSTS:
        return _CONSTS[node.id]
    if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_eval(node.operand))
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        left, right = _eval(node.left), _eval(node.right)
        if isinstance(node.op, ast.Pow):
            if abs(right) > 1000 or (abs(left) > 1e6 and abs(right) > 10):
                raise CalcError("That power is too big.")
        if isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)) and right == 0:
            raise CalcError("Can't divide by zero.")
        return _OPS[type(node.op)](left, right)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCS and not node.keywords:
        args = [_eval(a) for a in node.args]
        if node.func.id == "factorial" and (len(args) != 1 or args[0] != int(args[0]) or not 0 <= args[0] <= 170):
            raise CalcError("Factorials go from 0 to 170.")
        if node.func.id == "factorial":
            args = [int(args[0])]
        return _FUNCS[node.func.id](*args)
    raise CalcError("Only numbers, + - * / ^ %, brackets, and functions like sqrt, sin, log.")


def calculate(expr: str) -> float | int:
    if not expr or len(expr) > 200:
        raise CalcError("Give SYKE an expression up to 200 characters.")
    try:
        tree = ast.parse(_tidy(expr), mode="eval")
    except SyntaxError:
        raise CalcError("SYKE couldn't read that expression.") from None
    try:
        result = _eval(tree)
    except CalcError:
        raise
    except ZeroDivisionError:
        raise CalcError("Can't divide by zero.") from None
    except (OverflowError, ValueError, TypeError):
        raise CalcError("That's out of range, or a function got the wrong number of values.") from None
    if isinstance(result, float) and (math.isnan(result) or math.isinf(result)):
        raise CalcError("That's out of range.")
    return result


def format_number(value) -> str:
    if isinstance(value, int):
        text = f"{value:,}"
        return text if len(text) <= 60 else f"{value:.6e}"
    if value == int(value) and abs(value) < 1e15:
        return f"{int(value):,}"
    return f"{value:,.10g}"


# --- helpers ---

def fact_key(text: str) -> str:
    return hashlib.sha1(text.strip().lower().encode()).hexdigest()[:10]


def word_of_day(day: datetime | None = None) -> str:
    day = day or datetime.now(timezone.utc)
    return WORDS[(day.toordinal() * 7919) % len(WORDS)]


def parse_trivia(item: dict) -> dict:
    """Open Trivia DB result (url3986-encoded) → question, choices, answer index."""
    question = unquote(item["question"])
    correct = unquote(item["correct_answer"])
    choices = [unquote(x) for x in item["incorrect_answers"]] + [correct]
    random.shuffle(choices)
    return {"question": html.unescape(question), "choices": [html.unescape(c) for c in choices],
            "answer": choices.index(correct), "category": unquote(item.get("category", "")),
            "difficulty": item.get("difficulty", "medium")}


class Learn(commands.Cog, name="Learn"):
    def __init__(self, bot) -> None:
        self.bot = bot
        self.storage = bot.storage
        self._http: httpx.AsyncClient | None = None
        self._trivia: dict[tuple, list[dict]] = {}
        self._trivia_lock = asyncio.Lock()
        self._last_trivia_fetch = 0.0
        self._active: set[int] = set()

    async def cog_load(self) -> None:
        self._channels.start()

    async def cog_unload(self) -> None:
        self._channels.cancel()
        if self._http is not None:
            await self._http.aclose()

    def _client(self) -> httpx.AsyncClient:
        if self._http is None:
            self._http = httpx.AsyncClient(timeout=10, headers=UA, follow_redirects=True)
        return self._http

    def _p(self, ctx) -> str:
        return self.bot.prefix_for(ctx.guild.id) if ctx.guild and hasattr(self.bot, "prefix_for") else "!"

    def _cfg(self, gid: int) -> dict:
        return self.storage.get_config(gid, KEY) or {}

    # --- sources ---

    async def get_fact(self, guild_id: int | None = None) -> str:
        seen = list(self._cfg(guild_id).get("seen") or []) if guild_id else []
        text = None
        for _ in range(3):
            with contextlib.suppress(httpx.HTTPError, ValueError, KeyError):
                resp = await self._client().get(FACTS_API, params={"language": "en"})
                if resp.status_code == 200:
                    candidate = resp.json()["text"].strip().replace("`", "'")
                    if 10 < len(candidate) < 600 and fact_key(candidate) not in seen:
                        text = candidate
                        break
        if text is None:
            pool = [f for f in FACTS if fact_key(f) not in seen] or list(FACTS)
            text = random.choice(pool)
        if guild_id:
            seen.append(fact_key(text))
            self.storage.update_config(guild_id, KEY, seen=seen[-REMEMBER_FACTS:])
        return text

    async def get_question(self, category: int | None, difficulty: str | None) -> dict | None:
        key = (category, difficulty)
        async with self._trivia_lock:
            if not self._trivia.get(key):
                wait = 5.2 - (time.monotonic() - self._last_trivia_fetch)    # Open Trivia DB: 1 call per 5s
                if wait > 0:
                    await asyncio.sleep(wait)
                params = {"amount": 10, "type": "multiple", "encode": "url3986"}
                if category:
                    params["category"] = category
                if difficulty:
                    params["difficulty"] = difficulty
                with contextlib.suppress(httpx.HTTPError, ValueError, KeyError):
                    resp = await self._client().get(TRIVIA_API, params=params)
                    self._last_trivia_fetch = time.monotonic()
                    data = resp.json()
                    if data.get("response_code") == 0:
                        self._trivia[key] = [parse_trivia(i) for i in data["results"]]
            batch = self._trivia.get(key) or []
            return batch.pop() if batch else None

    async def get_definition(self, word: str) -> dict | None:
        try:
            resp = await self._client().get(DICT_API + quote(word.strip().lower()))
        except httpx.HTTPError:
            return None
        if resp.status_code != 200:
            return None
        with contextlib.suppress(ValueError, IndexError, KeyError, TypeError):
            entry = resp.json()[0]
            phonetic = entry.get("phonetic") or next((p.get("text") for p in entry.get("phonetics", [])
                                                      if p.get("text")), "")
            meanings = []
            for m in entry.get("meanings", [])[:3]:
                d = (m.get("definitions") or [{}])[0]
                meanings.append({"pos": m.get("partOfSpeech", ""), "definition": d.get("definition", ""),
                                 "example": d.get("example", ""),
                                 "synonyms": (d.get("synonyms") or m.get("synonyms") or [])[:5]})
            if meanings:
                return {"word": entry.get("word", word), "phonetic": phonetic, "meanings": meanings}
        return None

    async def get_wiki(self, topic: str) -> dict | None:
        async def summary(title):
            resp = await self._client().get(WIKI_SUMMARY + quote(title.replace(" ", "_"), safe=""))
            if resp.status_code != 200:
                return None
            data = resp.json()
            return data if data.get("extract") and data.get("type") != "disambiguation" else None
        with contextlib.suppress(httpx.HTTPError, ValueError):
            hit = await summary(topic)
            if hit:
                return hit
            resp = await self._client().get(WIKI_SEARCH, params={"action": "opensearch", "search": topic,
                                                                  "limit": 1, "namespace": 0, "format": "json"})
            titles = resp.json()[1] if resp.status_code == 200 else []
            if titles:
                return await summary(titles[0])
        return None

    async def get_history(self, day: datetime | None = None, count: int = 4) -> list[dict]:
        day = day or datetime.now(timezone.utc)
        with contextlib.suppress(httpx.HTTPError, ValueError, KeyError):
            resp = await self._client().get(f"{WIKI_ONTHISDAY}{day.month:02d}/{day.day:02d}")
            if resp.status_code == 200:
                events = [e for e in resp.json().get("events", []) if e.get("text") and e.get("year")]
                picked = random.sample(events, min(count, len(events)))
                return sorted(picked, key=lambda e: e["year"])
        return []

    # --- cards ---

    def fact_card(self, text: str) -> discord.Embed:
        card = discord.Embed(title="💡 Did you know?", description=text, colour=LEARN_COLOUR)
        card.set_footer(text="Random fact")
        return card

    def definition_card(self, d: dict, title_prefix: str = "") -> discord.Embed:
        card = discord.Embed(title=f"{title_prefix}{d['word']}" + (f"  {d['phonetic']}" if d.get("phonetic") else ""),
                             colour=LEARN_COLOUR,
                             url=f"https://en.wiktionary.org/wiki/{quote(d['word'])}")
        for m in d["meanings"]:
            value = m["definition"][:900]
            if m["example"]:
                value += f"\n> *{m['example'][:200]}*"
            if m["synonyms"]:
                value += f"\n**Similar:** {', '.join(m['synonyms'])}"
            card.add_field(name=m["pos"] or "meaning", value=value[:1024], inline=False)
        card.set_footer(text="Free Dictionary · dictionaryapi.dev")
        return card

    def history_card(self, events: list[dict], day: datetime | None = None) -> discord.Embed:
        day = day or datetime.now(timezone.utc)
        lines = []
        for e in events:
            page = (e.get("pages") or [{}])[0]
            link = page.get("content_urls", {}).get("desktop", {}).get("page")
            text = e["text"][:300]
            lines.append(f"**{e['year']}** — {text}" + (f" [→]({link})" if link else ""))
        card = discord.Embed(title=f"📜 Today in history — {day:%B} {day.day}", colour=LEARN_COLOUR,
                             description="\n\n".join(lines) or "Wikipedia didn't answer — try again later.")
        card.set_footer(text="Wikipedia · On this day")
        return card

    # --- on-demand commands ---

    @commands.command(name="fact", aliases=["facts", "funfact", "didyouknow", "dyk"], help="A random fact")
    @commands.cooldown(1, 4, commands.BucketType.user)
    async def fact(self, ctx: commands.Context) -> None:
        text = await self.get_fact(ctx.guild.id if ctx.guild else None)
        await ctx.reply(embed=self.fact_card(text))

    @commands.command(name="define", aliases=["dictionary", "dict", "meaning"], help="Define a word: define <word>")
    @commands.cooldown(1, 3, commands.BucketType.user)
    async def define(self, ctx: commands.Context, *, word: str) -> None:
        d = await self.get_definition(word[:60])
        if d is None:
            await ctx.reply(embed=embed("No definition", f"The dictionary doesn't have **{discord.utils.escape_markdown(word[:60])}**. "
                                        "Check the spelling, or try `wiki`.", WARN))
            return
        await ctx.reply(embed=self.definition_card(d))

    @commands.command(name="wiki", aliases=["wikipedia", "whatis", "lookup"], help="Wikipedia summary: wiki <topic>")
    @commands.cooldown(1, 3, commands.BucketType.user)
    async def wiki(self, ctx: commands.Context, *, topic: str) -> None:
        data = await self.get_wiki(topic[:200])
        if data is None:
            await ctx.reply(embed=embed("Nothing found", "Wikipedia has no article for that — try other words.", WARN))
            return
        nsfw_ok = getattr(ctx.channel, "is_nsfw", lambda: False)()
        url = data.get("content_urls", {}).get("desktop", {}).get("page")
        card = discord.Embed(title=data.get("title", topic)[:256], url=url, colour=LEARN_COLOUR,
                             description=data["extract"][:1800] + ("…" if len(data["extract"]) > 1800 else ""))
        if data.get("description"):
            card.set_author(name=data["description"][:200])
        thumb = (data.get("thumbnail") or {}).get("source")
        if thumb and (nsfw_ok or not data.get("nsfw")):
            card.set_thumbnail(url=thumb)
        card.set_footer(text="Wikipedia")
        await ctx.reply(embed=card)

    @commands.command(name="todayinhistory", aliases=["historytoday", "tih", "thisday"],
                      help="What happened on today's date in history")
    @commands.cooldown(1, 5, commands.BucketType.user)
    async def todayinhistory(self, ctx: commands.Context) -> None:
        async with ctx.typing():
            events = await self.get_history()
        await ctx.reply(embed=self.history_card(events))

    @commands.command(name="wotd", aliases=["wordoftheday", "dailyword"], help="Today's word of the day")
    @commands.cooldown(1, 5, commands.BucketType.user)
    async def wotd(self, ctx: commands.Context) -> None:
        word = word_of_day()
        d = await self.get_definition(word)
        if d is None:
            await ctx.reply(embed=embed(f"📖 Word of the day: {word}", "The dictionary is down — look it up later!",
                                        LEARN_COLOUR))
            return
        await ctx.reply(embed=self.definition_card(d, "📖 Word of the day: "))

    @commands.command(name="calc", aliases=["calculate", "math", "calculator"], help="Calculator: calc 2^10 / 4")
    async def calc(self, ctx: commands.Context, *, expression: str) -> None:
        try:
            result = await asyncio.wait_for(asyncio.to_thread(calculate, expression), timeout=2)
        except CalcError as err:
            await ctx.reply(embed=embed("Can't calculate that", str(err), WARN))
            return
        except asyncio.TimeoutError:
            await ctx.reply(embed=embed("Too heavy", "That took too long to work out.", WARN))
            return
        await ctx.reply(embed=embed("🧮 " + discord.utils.escape_markdown(expression[:200]),
                                    f"**= {format_number(result)}**", LEARN_COLOUR))

    # --- trivia ---

    def _trivia_args(self, args: tuple[str, ...]) -> tuple[int | None, str | None]:
        category, difficulty = None, None
        for a in args:
            low = a.lower()
            if low in DIFFICULTIES:
                difficulty = low
            elif low in CATEGORIES:
                category = CATEGORIES[low]
        return category, difficulty

    async def start_trivia(self, channel, category: int | None, difficulty: str | None, seconds: int,
                           reply_to=None) -> bool:
        if channel.id in self._active:
            return False
        q = await self.get_question(category, difficulty)
        if q is None:
            return False
        self._active.add(channel.id)
        view = TriviaView(self, q, channel.guild.id if channel.guild else 0, seconds)
        try:
            if reply_to is not None:
                view.message = await reply_to.reply(view=view)
            else:
                view.message = await channel.send(view=view)
        except discord.HTTPException:
            self._active.discard(channel.id)
            return False
        view.channel_id = channel.id
        return True

    @commands.group(name="trivia", aliases=["triv"], invoke_without_command=True, case_insensitive=True,
                    help="Trivia with buttons: trivia [category] [easy|medium|hard]")
    @commands.guild_only()
    @commands.cooldown(1, 8, commands.BucketType.channel)
    async def trivia(self, ctx: commands.Context, *args: str) -> None:
        category, difficulty = self._trivia_args(args)
        if ctx.channel.id in self._active:
            await ctx.reply(embed=embed("One at a time", "There's already a trivia question running here.", WARN))
            return
        async with ctx.typing():
            ok = await self.start_trivia(ctx.channel, category, difficulty, 20, reply_to=ctx.message)
        if not ok and ctx.channel.id not in self._active:
            await ctx.reply(embed=embed("No question right now", "The trivia service didn't answer — try again "
                                        "in a few seconds.", WARN))

    @trivia.command(name="categories", aliases=["cats", "topics"], help="Trivia categories")
    async def trivia_categories(self, ctx: commands.Context) -> None:
        names = sorted({k for k in CATEGORIES if k not in ("movies", "videogames", "nature", "tech", "maths", "cars")})
        await ctx.reply(embed=embed("🧠 Trivia categories", " · ".join(f"`{n}`" for n in names) +
                                    f"\n\nExample: `{self._p(ctx)}trivia science hard`", LEARN_COLOUR))

    @trivia.command(name="top", aliases=["leaderboard", "lb"], help="Trivia leaderboard")
    async def trivia_top(self, ctx: commands.Context) -> None:
        rows = self.storage.trivia_top(ctx.guild.id, 10)
        medals = ["🥇", "🥈", "🥉"]
        lines = [f"{medals[i] if i < 3 else f'`{i + 1}.`'} <@{uid}> — **{pts}** pts · {cor}/{ans} right"
                 for i, (uid, pts, cor, ans) in enumerate(rows)]
        await ctx.reply(embed=embed("🧠 Trivia leaderboard", "\n".join(lines) or "Nobody has played yet.",
                                    LEARN_COLOUR), allowed_mentions=discord.AllowedMentions.none())

    @trivia.command(name="score", aliases=["stats", "me"], help="Your trivia score")
    async def trivia_score(self, ctx: commands.Context, member: discord.Member | None = None) -> None:
        who = member or ctx.author
        row = self.storage.trivia_score(ctx.guild.id, who.id)
        if row is None:
            await ctx.reply(embed=embed("🧠 Trivia", f"{who.display_name} hasn't answered any questions yet.",
                                        LEARN_COLOUR))
            return
        pts, cor, ans = row
        rate = round(100 * cor / ans) if ans else 0
        await ctx.reply(embed=embed(f"🧠 {who.display_name}", f"**{pts}** points · {cor}/{ans} right ({rate}%)",
                                    LEARN_COLOUR))

    # --- learning channels ---

    KINDS = {"facts": "💡 random facts", "trivia": "🧠 trivia questions", "word": "📖 word of the day",
             "history": "📜 today in history"}
    DEFAULT_EVERY = {"facts": 86400, "trivia": 86400, "word": 86400, "history": 86400}
    FIXED_DAILY = ("word", "history")

    async def post(self, kind: str, channel) -> bool:
        """Post one learning item in a channel. True if something was posted."""
        try:
            if kind == "facts":
                await channel.send(embed=self.fact_card(await self.get_fact(channel.guild.id)))
                return True
            if kind == "trivia":
                return await self.start_trivia(channel, None, None, 600)
            if kind == "word":
                d = await self.get_definition(word_of_day())
                if d is None:
                    return False
                await channel.send(embed=self.definition_card(d, "📖 Word of the day: "))
                return True
            if kind == "history":
                events = await self.get_history()
                if not events:
                    return False
                await channel.send(embed=self.history_card(events))
                return True
        except discord.HTTPException:
            log.warning("Learning post %s failed in %s", kind, getattr(channel.guild, "id", "?"))
        return False

    async def run_due(self, now: float | None = None) -> int:
        now = time.time() if now is None else now
        posted = 0
        for guild in list(getattr(self.bot, "guilds", [])):
            cfg = self._cfg(guild.id)
            changed = {}
            for kind in self.KINDS:
                slot = cfg.get(kind)
                if not slot or now < float(slot.get("next", 0)):
                    continue
                channel = guild.get_channel(slot.get("channel") or 0)
                if channel is None:
                    continue
                ok = await self.post(kind, channel)
                posted += ok
                retry = 900 if not ok else int(slot.get("every") or self.DEFAULT_EVERY[kind])
                changed[kind] = {**slot, "next": now + retry}
            if changed:
                self.storage.update_config(guild.id, KEY, **changed)
        return posted

    @tasks.loop(seconds=60)
    async def _channels(self) -> None:
        await self.run_due()

    @_channels.before_loop
    async def _ready(self) -> None:
        await self.bot.wait_until_ready()

    @commands.group(name="learn", aliases=["learning", "edu", "education"], invoke_without_command=True,
                    case_insensitive=True, help="Channels that post facts, trivia, words and history")
    @commands.guild_only()
    @moderator("manage_channels")
    async def learn(self, ctx: commands.Context) -> None:
        cfg, p = self._cfg(ctx.guild.id), self._p(ctx)
        lines = []
        for kind, label in self.KINDS.items():
            slot = cfg.get(kind)
            ch = ctx.guild.get_channel((slot or {}).get("channel") or 0)
            if ch:
                every = int(slot.get("every") or self.DEFAULT_EVERY[kind])
                lines.append(f"{label}: {ch.mention} every **{_span(every)}** · next <t:{int(slot.get('next', 0))}:R>")
            else:
                lines.append(f"{label}: off")
        await ctx.reply(embed=embed(
            "📚 Learning channels", "\n".join(lines) + "\n\n"
            f"`{p}learn facts #ch [6h]` · `{p}learn trivia #ch [12h]` · `{p}learn word #ch` · `{p}learn history #ch`\n"
            f"`{p}learn off facts` · `{p}learn test trivia`\n\nOn demand: `fact` `trivia` `define` `wiki` "
            "`todayinhistory` `wotd` `calc`", LEARN_COLOUR))

    async def _enable(self, ctx, kind: str, channel, every: str | None) -> None:
        perms = channel.permissions_for(ctx.guild.me)
        if not (perms.view_channel and perms.send_messages and perms.embed_links):
            await ctx.reply(embed=embed("SYKE can't post there", f"Give SYKE **Send Messages** and **Embed Links** in "
                                        f"{channel.mention}.", DANGER))
            return
        seconds = self.DEFAULT_EVERY[kind]
        if every and kind not in self.FIXED_DAILY:
            parsed = parse_duration(every.lower().replace("every", "").strip())
            if parsed is None or not 3600 <= parsed <= 7 * 86400:
                await ctx.reply(embed=embed("Pick another interval", "Anything from `1h` to `7d`, e.g. `6h` or `1d`.",
                                            WARN))
                return
            seconds = parsed
        self.storage.update_config(ctx.guild.id, KEY, **{kind: {"channel": channel.id, "every": seconds,
                                                                "next": time.time()}})
        await ctx.reply(embed=embed("✅ Learning channel on", f"{self.KINDS[kind].capitalize()} go to {channel.mention} "
                                    f"every **{_span(seconds)}** — the first one is coming within a minute.", OK))

    @learn.command(name="facts", aliases=["fact"], help="learn facts #channel [every 6h]")
    async def learn_facts(self, ctx: commands.Context, channel: discord.TextChannel, *, every: str | None = None) -> None:
        await self._enable(ctx, "facts", channel, every)

    @learn.command(name="trivia", help="learn trivia #channel [every 12h]")
    async def learn_trivia(self, ctx: commands.Context, channel: discord.TextChannel, *, every: str | None = None) -> None:
        await self._enable(ctx, "trivia", channel, every)

    @learn.command(name="word", aliases=["wotd", "words"], help="learn word #channel — word of the day")
    async def learn_word(self, ctx: commands.Context, channel: discord.TextChannel) -> None:
        await self._enable(ctx, "word", channel, None)

    @learn.command(name="history", aliases=["onthisday", "today"], help="learn history #channel — daily history")
    async def learn_history(self, ctx: commands.Context, channel: discord.TextChannel) -> None:
        await self._enable(ctx, "history", channel, None)

    @learn.command(name="off", aliases=["stop", "disable"], help="learn off <facts|trivia|word|history|all>")
    async def learn_off(self, ctx: commands.Context, kind: str) -> None:
        kind = kind.lower()
        kinds = list(self.KINDS) if kind == "all" else [kind] if kind in self.KINDS else []
        if not kinds:
            await ctx.reply(embed=embed("Which one?", "`facts`, `trivia`, `word`, `history` or `all`.", WARN))
            return
        self.storage.update_config(ctx.guild.id, KEY, **{k: None for k in kinds})
        await ctx.reply(embed=embed("Learning channel off", f"Stopped {', '.join(kinds)}.", WARN))

    @learn.command(name="test", aliases=["preview", "now"], help="Post one here now: learn test <kind>")
    async def learn_test(self, ctx: commands.Context, kind: str) -> None:
        kind = kind.lower()
        if kind not in self.KINDS:
            await ctx.reply(embed=embed("Which one?", "`facts`, `trivia`, `word` or `history`.", WARN))
            return
        if not await self.post(kind, ctx.channel):
            await ctx.reply(embed=embed("Couldn't post", "The source didn't answer (or a trivia game is already "
                                        "running here) — try again shortly.", WARN))


def _span(seconds: int) -> str:
    if seconds % 86400 == 0:
        d = seconds // 86400
        return f"{d} day{'s' if d != 1 else ''}"
    h = seconds // 3600
    return f"{h} hour{'s' if h != 1 else ''}"


class TriviaView(discord.ui.LayoutView):
    """The question as a card: each answer with its letter button beside it. One guess per person; when time's up
    the right answer lights up and points are saved."""

    LETTERS = "🇦🇧🇨🇩"

    def __init__(self, cog: Learn, q: dict, guild_id: int, seconds: int) -> None:
        super().__init__(timeout=seconds)
        self.cog, self.q, self.guild_id = cog, q, guild_id
        self.guesses: dict[int, int] = {}
        self.order: list[int] = []
        self.message = None
        self.channel_id: int | None = None
        self.done = False
        self.ends = int(time.time() + seconds)
        self.outcome = ""
        self.buttons = []
        for i, label in enumerate("ABCD"[: len(q["choices"])]):
            button = discord.ui.Button(label=label, style=discord.ButtonStyle.secondary, custom_id=f"trivia:{i}")
            button.callback = self._make(i)
            self.buttons.append(button)
        self.render()

    def render(self) -> None:
        self.clear_items()
        q = self.q
        pts = POINTS.get(q["difficulty"], 1)
        head = (f"-# 🧠 Trivia {DOT} {q['category']} {DOT} {q['difficulty']} {DOT} {pts} pt{'s' if pts != 1 else ''}"
                f"\n## {discord.utils.escape_markdown(q['question'])[:240]}")
        items: list = [text(head), line()]
        for i, choice in enumerate(q["choices"]):
            label = f"{self.LETTERS[i]} {discord.utils.escape_markdown(choice)[:200]}"
            if self.done:
                label = f"✅ **{discord.utils.escape_markdown(choice)[:200]}**" if i == q["answer"] else f"~~{label}~~"
            items.append(discord.ui.Section(text(label), accessory=self.buttons[i]))
        items.append(line())
        if self.done:
            items.append(text(self.outcome))
            items.append(text(subtext(f"{len(self.order)} answered {DOT} `trivia top` for the leaderboard")))
        else:
            items.append(text(subtext(f"⏳ ends <t:{self.ends}:R> {DOT} one guess each {DOT} "
                                      "+1 for the fastest right answer")))
        self.add_item(panel(*items, colour=OK if self.done else LEARN_COLOUR))

    def _make(self, index: int):
        async def pick(interaction: discord.Interaction) -> None:
            await self.guess(interaction, index)
        return pick

    async def guess(self, interaction, index: int) -> None:
        uid = interaction.user.id
        if self.done:
            await interaction.response.send_message("That question is over.", ephemeral=True)
            return
        if uid in self.guesses:
            await interaction.response.send_message(f"You already locked in **{'ABCD'[self.guesses[uid]]}**.",
                                                    ephemeral=True)
            return
        self.guesses[uid] = index
        self.order.append(uid)
        await interaction.response.send_message(f"Locked in **{'ABCD'[index]}** — answer at the end.", ephemeral=True)

    def results(self) -> tuple[list[int], dict[int, int]]:
        """(people who got it right in order, points per person)."""
        right = [u for u in self.order if self.guesses[u] == self.q["answer"]]
        base = POINTS.get(self.q["difficulty"], 1)
        points = {}
        for u in self.order:
            points[u] = (base + (1 if u == right[0] else 0)) if u in right else 0   # +1 for the fastest
        return right, points

    async def finish(self) -> None:
        if self.done:
            return
        self.done = True
        self.stop()
        if self.channel_id is not None:
            self.cog._active.discard(self.channel_id)
        right, points = self.results()
        for uid, pts in points.items():
            self.cog.storage.add_trivia_result(self.guild_id, uid, pts, uid in right)
        for i, button in enumerate(self.buttons):
            button.disabled = True
            if i == self.q["answer"]:
                button.style = discord.ButtonStyle.success
        if right:
            first = f"🏆 <@{right[0]}> got it first (+{points[right[0]]})"
            others = f" {DOT} also right: {', '.join(f'<@{u}>' for u in right[1:6])}" if len(right) > 1 else ""
            self.outcome = first + others
        else:
            self.outcome = "😶 Nobody got it." if self.order else "😶 Nobody answered."
        self.render()
        if self.message is not None:
            with contextlib.suppress(discord.HTTPException):
                await self.message.edit(view=self, allowed_mentions=discord.AllowedMentions.none())

    async def on_timeout(self) -> None:
        await self.finish()
