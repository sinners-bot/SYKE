"""Learn: facts, dictionary, Wikipedia, history, calculator, trivia, learning channels (all APIs mocked)."""

import tempfile
import time
import types

import discord
from datetime import datetime, timezone
from urllib.parse import quote

import httpx
import pytest

from syke import learn
from syke.learn import FACTS, CalcError, Learn, TriviaView, calculate, fact_key, format_number, parse_trivia, word_of_day
from syke.storage import Storage

Q = {"category": quote("Science & Nature"), "type": "multiple", "difficulty": "medium",
     "question": quote("What is the chemical symbol for gold?"), "correct_answer": "Au",
     "incorrect_answers": ["Ag", "Gd", "Go"]}


def handler(request: httpx.Request) -> httpx.Response:
    host, path = request.url.host, request.url.path
    if host == "uselessfacts.jsph.pl":
        return httpx.Response(200, json={"text": "A shrimp's heart is in its head."})
    if host == "api.dictionaryapi.dev":
        if path.endswith("/ephemeral") or path.endswith(f"/{word_of_day()}"):
            return httpx.Response(200, json=[{"word": "ephemeral", "phonetic": "/ɪˈfɛm(ə)rəl/", "meanings": [
                {"partOfSpeech": "adjective", "definitions": [{"definition": "Lasting a very short time.",
                                                               "example": "fashions are ephemeral",
                                                               "synonyms": ["fleeting"]}]}]}])
        return httpx.Response(404, json={"title": "No Definitions Found"})
    if host == "en.wikipedia.org":
        if "/page/summary/" in path:
            title = path.rsplit("/", 1)[1]
            if title == "Black_hole":
                return httpx.Response(200, json={"type": "standard", "title": "Black hole", "description": "Region of spacetime",
                                                 "extract": "A black hole is a region of spacetime where gravity is so strong nothing escapes.",
                                                 "content_urls": {"desktop": {"page": "https://en.wikipedia.org/wiki/Black_hole"}}})
            return httpx.Response(404, json={})
        if path == "/w/api.php":
            return httpx.Response(200, json=["blackhole", ["Black hole"], [""], [""]])
        if "/onthisday/events/" in path:
            return httpx.Response(200, json={"events": [
                {"year": 1969, "text": "Apollo 11 lands on the Moon.", "pages": [{"content_urls": {"desktop": {"page": "https://en.wikipedia.org/wiki/Apollo_11"}}}]},
                {"year": 1492, "text": "Columbus reaches the Americas.", "pages": []}]})
    if host == "opentdb.com":
        return httpx.Response(200, json={"response_code": 0, "results": [Q] * 10})
    return httpx.Response(404)


def _cog(down=False):
    st = Storage(tempfile.mktemp(suffix=".db"))
    cog = Learn(types.SimpleNamespace(storage=st, prefix_for=lambda gid: "!", guilds=[]))
    transport = httpx.MockTransport(lambda r: httpx.Response(503) if down else handler(r))
    cog._http = httpx.AsyncClient(transport=transport)
    cog._last_trivia_fetch = 0.0
    return cog, st


# --- calculator ---

@pytest.mark.parametrize("expr,expected", [
    ("2^10", 1024), ("15% of 80", 12), ("3 x 4", 12), ("(1+2)*3", 9), ("10/4", 2.5), ("2pi", 2 * 3.141592653589793),
    ("sqrt(16)", 4), ("factorial(5)", 120), ("log(1000)", 3), ("7 // 2", 3), ("-3 + 1", -2), ("2e3", 2000),
])
def test_calculator(expr, expected):
    assert calculate(expr) == pytest.approx(expected)


@pytest.mark.parametrize("expr", ["1/0", "9**9**9", "__import__('os')", "open('x')", "factorial(500)",
                                  "sqrt()", "2 +", "a" * 201, "[1,2]", "(lambda: 1)()", "0^-1"])
def test_calculator_refuses_bad_input(expr):
    with pytest.raises(CalcError):
        calculate(expr)


def test_number_format():
    assert format_number(1234567) == "1,234,567" and format_number(2.5) == "2.5" and format_number(4.0) == "4"


# --- sources ---

def test_word_of_day_is_stable_per_day():
    d = datetime(2026, 12, 8, tzinfo=timezone.utc)
    assert word_of_day(d) == word_of_day(d) and word_of_day(d) in learn.WORDS


def test_parse_trivia_decodes_and_shuffles():
    q = parse_trivia(Q)
    assert q["question"] == "What is the chemical symbol for gold?" and q["category"] == "Science & Nature"
    assert q["choices"][q["answer"]] == "Au" and sorted(q["choices"]) == ["Ag", "Au", "Gd", "Go"]


async def test_facts_from_api_without_repeats_then_fallback():
    cog, st = _cog()
    first = await cog.get_fact(1)
    assert first == "A shrimp's heart is in its head."
    second = await cog.get_fact(1)                              # API repeats itself → use the built-in list
    assert second in FACTS and fact_key(first) in st.get_config(1, "learn")["seen"]
    down, _ = _cog(down=True)
    assert await down.get_fact() in FACTS


async def test_definition_wiki_history():
    cog, st = _cog()
    d = await cog.get_definition("ephemeral")
    assert d["phonetic"].startswith("/") and d["meanings"][0]["pos"] == "adjective"
    assert "fleeting" in cog.definition_card(d).fields[0].value
    assert await cog.get_definition("qwxz") is None
    w = await cog.get_wiki("blackhole")                          # no exact page → search fallback
    assert w["title"] == "Black hole"
    events = await cog.get_history(datetime(2026, 7, 20, tzinfo=timezone.utc))
    assert [e["year"] for e in events] == [1492, 1969]
    card = cog.history_card(events, datetime(2026, 7, 20, tzinfo=timezone.utc))
    assert card.title == "📜 Today in history — July 20" and "**1969** — Apollo 11" in card.description


# --- trivia ---

def _interaction(uid, sink):
    async def send_message(text, ephemeral=False):
        sink.append(text)
    return types.SimpleNamespace(user=types.SimpleNamespace(id=uid),
                                 response=types.SimpleNamespace(send_message=send_message))


async def test_trivia_scoring():
    cog, st = _cog()
    q = {"question": "2+2?", "choices": ["3", "4", "5", "22"], "answer": 1, "category": "Math", "difficulty": "hard"}
    view = TriviaView(cog, q, 1, 20)
    sections = [i for i in view.walk_children() if isinstance(i, discord.ui.Section)]
    assert [s.accessory.label for s in sections] == ["A", "B", "C", "D"]            # each answer has its button
    start = "\n".join(i.content for i in view.walk_children() if isinstance(i, discord.ui.TextDisplay))
    assert "## 2+2?" in start and f"<t:{view.ends}:R>" in start and "Math" in start
    said = []
    await view.guess(_interaction(8, said), 0)                   # wrong
    await view.guess(_interaction(7, said), 1)                   # right, first
    await view.guess(_interaction(9, said), 1)                   # right
    await view.guess(_interaction(7, said), 2)                   # second guess refused
    assert "already locked in" in said[-1]
    edits = []

    async def edit(**kw):
        edits.append(kw)
    view.message = types.SimpleNamespace(embeds=[], edit=edit)
    await view.finish()
    assert st.trivia_top(1) == [(7, 4, 1, 1), (9, 3, 1, 1), (8, 0, 0, 1)]   # hard = 3, +1 for first
    card = edits[-1]["view"]
    words = "\n".join(i.content for i in card.walk_children() if isinstance(i, discord.ui.TextDisplay))
    assert "✅ **4**" in words and "🏆 <@7> got it first (+4)" in words and "also right: <@9>" in words
    buttons = [i for i in card.walk_children() if isinstance(i, discord.ui.Button)]
    assert all(b.disabled for b in buttons) and buttons[1].style == discord.ButtonStyle.success
    await view.finish()                                          # finishing twice changes nothing
    assert st.trivia_top(1)[0] == (7, 4, 1, 1)


async def test_question_batches_are_reused():
    cog, st = _cog()
    calls = []
    inner = cog._http
    cog._http = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: calls.append(1) or handler(r)))
    for _ in range(3):
        assert (await cog.get_question(17, "medium"))["choices"]
    assert len(calls) == 1                                        # one API call serves ten questions
    await inner.aclose()


# --- learning channels ---

class Chan:
    def __init__(self):
        self.id, self.mention, self.sent = 50, "<#50>", []
        self.guild = None

    def permissions_for(self, who):
        return types.SimpleNamespace(view_channel=True, send_messages=True, embed_links=True)

    async def send(self, embed=None, view=None, **kw):
        self.sent.append(embed)
        return types.SimpleNamespace(embeds=[embed])


async def test_learning_channels_post_on_schedule():
    cog, st = _cog()
    ch = Chan()
    g = types.SimpleNamespace(id=1, me=object(), get_channel=lambda cid: ch if cid == 50 else None)
    ch.guild = g
    cog.bot.guilds = [g]
    now = time.time()
    st.update_config(1, "learn", facts={"channel": 50, "every": 3600, "next": now - 1},
                     word={"channel": 50, "every": 86400, "next": now + 999})
    assert await cog.run_due(now) == 1
    assert ch.sent[-1].title == "💡 Did you know?"
    assert st.get_config(1, "learn")["facts"]["next"] == pytest.approx(now + 3600)
    assert await cog.run_due(now + 10) == 0                       # not due again yet
    assert await cog.run_due(now + 100_000) == 2                  # facts + word of the day
    assert ch.sent[-1].title.startswith("📖 Word of the day")


async def test_enable_validates_interval():
    cog, st = _cog()
    ch = Chan()
    g = types.SimpleNamespace(id=1, me=object())
    replies = []

    async def reply(*a, **kw):
        replies.append(kw.get("embed"))
    ctx = types.SimpleNamespace(guild=g, reply=reply)
    await cog._enable(ctx, "facts", ch, "every 10m")
    assert "another interval" in replies[-1].title and not st.get_config(1, "learn")
    await cog._enable(ctx, "facts", ch, "every 6h")
    assert st.get_config(1, "learn")["facts"]["every"] == 21600
