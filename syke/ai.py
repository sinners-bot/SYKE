"""LLM roast writer, with a deterministic offline fallback."""

from __future__ import annotations

import json
import time
import contextlib
import logging
import random
import re
from datetime import datetime, timezone

import httpx

from .config import Settings
from .models import Msg
from .profile import Profile
from .roast import fallback_summary
from .stats import CUSTOM_EMOJI_RE
from .traits import HIGHLIGHT_TRAITS, TRAITS
from .yap import (DEFAULT_TONE, STYLE_SHOWN, name_words, reply_cap, talks_to_someone_else, Turn, Vocab, Voice, folded, offline_pick, query_weights, style_hint,
                  tidy_reply, vocabulary)

log = logging.getLogger("syke.ai")

SAMPLE_SIZE = 250
AI_TIMEOUT_SECONDS = 30
COMPOSE_CANDIDATES = 60

TRAIT_GUIDE = """Trait definitions (judge meaning and intent, not just keywords; sarcasm and \
in-jokes count, a lone "lol" does not make someone funny):
- funny: jokes, wit, banter, absurd takes, bits that others would laugh at.
- toxic: insults, trash talk, hostility or contempt aimed at a person, passive-aggressive digs \
("sure jan", "nobody asked"), ratio/cope, "you're cooked". A swear with nobody attached is weak; \
aimed at someone, it counts.
- cringe: try-hard slang and brainrot (rizz, skibidi, sigma), uwu/:3 talk, roleplay actions, \
second-hand-embarrassment energy.
- freaky: thirst, flirting, innuendo, down-bad comments, suggestive emojis, even when nobody says \
an explicit word. A wink counts.
- chaotic: also what the unhinged highlight is for. Caps, spam and keyboard smashes count, and so \
do crashouts, spirals, feral non-sequiturs and "i'm losing it" energy in lowercase. Prefer a \
message that feels unhinged over one that is merely loud.
- serious: earnest, thoughtful or informative messages, real advice, careful arguments."""

STYLES = [
    "a fake peer-reviewed scientific study that went badly wrong",
    "a nature documentary narrator observing a rare creature",
    "a police incident report written by an exhausted officer",
    "a courtroom verdict read out by a judge who has had enough",
    "a one-star restaurant review of the person",
    "a horoscope that is far too specific",
    "a sports commentator calling their messages like a live match",
    "a museum placard describing an ancient, cursed artifact",
    "video game patch notes nerfing their worst habits",
    "a classified FBI file with suspicious redactions",
    "a weather forecast where they are the storm",
    "a dating profile written by their worst enemy",
    "a school report card from a disappointed teacher",
    "a product recall notice",
    "a true-crime podcast intro",
    "a wildlife warning sign at a national park",
]

SYSTEM_PROMPT = """You are SYKE, a Discord bot that writes savage-but-affectionate personality \
reports about server members after reading their actual messages.

Writing rules:
- Be genuinely funny, sarcastic and SPECIFIC. Every sentence should be about THIS person: quote or \
paraphrase at least one of their real messages, and riff on their catchphrases, emojis, timing or slang.
- If this summary could be pasted onto a different member and still make sense, rewrite it. Name a \
habit, quote or number that belongs only to them.
- Avoid generic filler ("is a unique individual", "keeps things interesting"). Surprise the reader.
- Roast behaviour, never identity. No comments on race, religion, gender, sexuality, disability, \
body, or real mental-health diagnoses. No slurs. Nothing sexual beyond a wink.
- Use the person's name exactly as given, in the third person.
- The summary is 2-3 short paragraphs, max 100 words, ending with a deadpan one-line verdict.
- You may use the server's own custom emojis by writing their :name: exactly as listed. Use at most 3.
- Never write clock times. To mention when they're most active, write the token PEAK_HOURS; it is \
replaced with times in each reader's own timezone. You can still say things like "after midnight".
- Pick highlight messages ONLY by their index from the numbered list, or null if none fit.

""" + TRAIT_GUIDE + """

Also judge the messages yourself:
- "labels": the indexes of messages that clearly show a trait, with the traits they show. Only \
include clear cases (at most 60).
- "trait_scores": your own 0-100 rating of how strongly the person shows each trait overall.

Reply with JSON only:
{"summary": str,
 "funniest": int|null, "unhinged": int|null, "freakiest": int|null, "toxic": int|null,
 "bonus_achievement": {"emoji": str, "name": str} | null,
 "labels": [{"i": int, "traits": [str]}],
 "trait_scores": {"funny": int, "toxic": int, "cringe": int, "freaky": int, "serious": int, "chaotic": int}}"""


def readable(text: str) -> str:
    """Custom emoji tags become :name: so the model can read what they are."""
    return CUSTOM_EMOJI_RE.sub(lambda m: f":{m.group(1)}:", text)


def _sample_messages(profile: Profile) -> list[Msg]:
    """Recent messages plus the heuristic highlights, for the prompt."""
    msgs = sorted((m for m in profile.messages if m.content.strip()), key=lambda m: m.created_at)
    recent = msgs[-SAMPLE_SIZE:]
    highlight_ids = {id(m) for m in profile.highlights.values() if m is not None}
    extra = [m for m in msgs[:-SAMPLE_SIZE] if id(m) in highlight_ids]
    return extra + recent


def _user_prompt(profile: Profile, sample: list[Msg], style: str, server_emojis: list[str],
                 avoid: str | None) -> str:
    st = profile.stats
    payload = {
        "name": profile.name,
        "messages_analyzed": st.message_count,
        "most_active_hours_utc": st.peak_label,
        "server_local_late_night_share": round(st.late_night_ratio, 2),
        "avg_words_per_message": round(st.avg_words, 1),
        "top_emojis": [(readable(e), c) for e, c in st.top_emojis],
        "top_words": st.top_words,
        "catchphrases": st.top_phrases,
        "keyword_trait_scores_0_to_100": profile.scores,
        "server_rank_top_percent": profile.server_ranks,
        "achievements": [n for _, n in profile.achievements],
        "iq": profile.iq.iq if profile.iq else None,
        "aura": profile.aura.aura if profile.aura else None,
    }
    parts = [
        f"WRITE THE SUMMARY IN THE STYLE OF: {style}",
        f"PROFILE DATA:\n{json.dumps(payload, ensure_ascii=False)}",
    ]
    if server_emojis:
        parts.append("SERVER EMOJIS YOU MAY USE: " + " ".join(f":{n}:" for n in server_emojis[:60]))
    if avoid:
        parts.append(f"YOUR LAST REPORT ON THEM (do not reuse its jokes or structure):\n{avoid[:600]}")
    numbered = "\n".join(f"[{i}] {readable(m.content)[:220]}" for i, m in enumerate(sample))
    parts.append(f"MESSAGES:\n{numbered}")
    return "\n\n".join(parts)


def _parse_json(text: str) -> dict:
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        raise ValueError("no JSON object in model reply")
    return json.loads(match.group(0))


class AIPaused(Exception):
    """The AI provider said 'too many requests': SYKE leaves it alone for a bit instead of hammering it."""


_PAUSE = {"until": 0.0, "length": 0.0}
PAUSE_FIRST = 30.0          # seconds to back off after the first 429…
PAUSE_MAX = 15 * 60.0       # …doubling each time it happens again, up to this


def _check_pause() -> None:
    left = _PAUSE["until"] - time.time()
    if left > 0:
        raise AIPaused(f"AI paused for {int(left)}s after a rate limit")


def _note_response(resp) -> None:
    """Back off on 429 (logging OpenAI's/Anthropic's reason once); clear the back-off after a success."""
    status = getattr(resp, "status_code", 200)
    if status not in (429, 529):
        if status < 400:
            _PAUSE["length"] = 0.0
        return
    try:
        error = resp.json().get("error") or {}
    except Exception:
        error = {}
    code = error.get("code") or error.get("type") or "rate_limited"
    retry = 0.0
    with contextlib.suppress(Exception):
        retry = float(resp.headers.get("retry-after") or 0)
    length = min(PAUSE_MAX, max(retry, PAUSE_FIRST, _PAUSE["length"] * 2))
    _PAUSE["length"], _PAUSE["until"] = length, time.time() + length
    log.warning("AI provider said %s (%s: %s); pausing AI calls for %ds", status, code,
                str(error.get("message") or "")[:200], int(length))


def _reasoning_model(model: str) -> bool:
    """GPT-5 and o-series models take no custom temperature, and think in (billed) reasoning tokens."""
    return model.startswith(("gpt-5", "o1", "o3", "o4"))


def _reasoning_effort(model: str) -> str:
    """Least thinking the model allows — a one-line yap needs none. gpt-5 supports 'minimal'; o-series only 'low'."""
    return "minimal" if model.startswith("gpt-5") else "low"


# Rough $/1M-token prices (input, output) so SYKE can cap its own daily spend. Estimates only — the guard
# exists to stop runaway cost, not to bill exactly. Unknown models fall back to a middling default.
_PRICES = {
    "gpt-4o-mini": (0.15, 0.60), "gpt-4o": (2.50, 10.0), "gpt-4.1-mini": (0.40, 1.60),
    "gpt-4.1": (2.00, 8.00), "gpt-5-mini": (0.25, 2.00), "gpt-5-nano": (0.05, 0.40),
    "gpt-5": (1.25, 10.0), "o4-mini": (1.10, 4.40), "claude-3-5-haiku-latest": (0.80, 4.00),
}
_PRICE_DEFAULT = (1.00, 4.00)


def _price(model: str) -> tuple[float, float]:
    """Best-effort price for a model name, matching the variant (mini/nano) within a family."""
    if model in _PRICES:
        return _PRICES[model]
    m = model.lower()
    if m.startswith("claude-3-5-haiku"):
        return _PRICES["claude-3-5-haiku-latest"]
    if m.startswith(("o1", "o3", "o4")):
        return _PRICES["o4-mini"] if "mini" in m else (3.0, 12.0)
    if m.startswith("gpt-5"):
        return _PRICES["gpt-5-nano"] if "nano" in m else _PRICES["gpt-5-mini"] if "mini" in m else _PRICES["gpt-5"]
    if m.startswith("gpt-4.1"):
        return _PRICES["gpt-4.1-mini"] if "mini" in m else _PRICES["gpt-4.1"]
    if m.startswith("gpt-4o"):
        return _PRICES["gpt-4o-mini"] if "mini" in m else _PRICES["gpt-4o"]
    return _PRICE_DEFAULT


# Estimated AI spend today (UTC). Reset at midnight. The owner's daily cap lives in settings.
_SPEND = {"day": "", "usd": 0.0, "calls": 0}
_BUDGET = {"usd": 0.0}          # 0 = no cap; set from settings at startup


def set_daily_budget(usd: float) -> None:
    _BUDGET["usd"] = max(0.0, float(usd or 0))


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _roll_day() -> None:
    if _SPEND["day"] != _today():
        _SPEND.update(day=_today(), usd=0.0, calls=0)


def spend_today() -> dict:
    _roll_day()
    return {"usd": round(_SPEND["usd"], 4), "calls": _SPEND["calls"], "cap": _BUDGET["usd"]}


def _check_budget() -> None:
    _roll_day()
    if _BUDGET["usd"] and _SPEND["usd"] >= _BUDGET["usd"]:
        raise AIPaused(f"daily AI budget of ${_BUDGET['usd']:.2f} reached (${_SPEND['usd']:.2f} spent)")


def _record_usage(data: dict, model: str) -> None:
    """Add a call's estimated cost to today's running total, for the budget guard."""
    _roll_day()
    u = (data or {}).get("usage") or {}
    pin = u.get("prompt_tokens", u.get("input_tokens", 0)) or 0
    pout = u.get("completion_tokens", u.get("output_tokens", 0)) or 0
    cin, cout = _price(model)
    _SPEND["usd"] += (pin * cin + pout * cout) / 1_000_000
    _SPEND["calls"] += 1


async def _call_openai(settings: Settings, system: str, user: str, temperature: float = 1.0,
                       timeout: float = AI_TIMEOUT_SECONDS, model: str | None = None,
                       images: list[str] | None = None) -> str:
    model = model or settings.openai_model
    content = user if not images else [{"type": "text", "text": user}, *[
        {"type": "image_url", "image_url": {"url": url, "detail": "low"}} for url in images]]
    body = {
        "model": model,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": content},
        ],
    }
    if _reasoning_model(model):
        body["reasoning_effort"] = _reasoning_effort(model)   # a one-line yap needs no deep thinking
        body["max_completion_tokens"] = 1200
    else:
        body["temperature"] = temperature
        body["max_tokens"] = 500
    _check_pause()
    _check_budget()
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.post(
            "https://api.openai.com/v1/chat/completions",
            headers={"Authorization": f"Bearer {settings.openai_api_key}"},
            json=body,
        )
        _note_response(resp)
        resp.raise_for_status()
        data = resp.json()
        _record_usage(data, model)
        return data["choices"][0]["message"]["content"]


async def _call_anthropic(settings: Settings, system: str, user: str, temperature: float = 1.0,
                          timeout: float = AI_TIMEOUT_SECONDS, model: str | None = None,
                          images: list[str] | None = None) -> str:
    content = user if not images else [*[{"type": "image", "source": {"type": "url", "url": url}} for url in images],
                                       {"type": "text", "text": user}]
    _check_pause()
    _check_budget()
    amodel = model or settings.anthropic_model
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.post(
            "https://api.anthropic.com/v1/messages",
            headers={
                "x-api-key": settings.anthropic_api_key,
                "anthropic-version": "2023-06-01",
            },
            json={
                "model": amodel,
                "max_tokens": 600,
                "temperature": temperature,
                "system": system,
                "messages": [{"role": "user", "content": content}],
            },
        )
        _note_response(resp)
        resp.raise_for_status()
        data = resp.json()
        _record_usage(data, amodel)
        return "".join(b.get("text", "") for b in data["content"])


async def _call_chat(settings: Settings, system: str, user: str, temperature: float = 1.0,
                     timeout: float = AI_TIMEOUT_SECONDS, images: list[str] | None = None) -> str:
    """Yaps and replies: the stronger chat model when one is set, the main model if that one is refused.
    With `images`, the pictures go along; if the AI can't open them, it's asked again without."""
    if images:
        try:
            return await _call_chat_once(settings, system, user, temperature, timeout, images)
        except httpx.HTTPStatusError as err:
            if err.response is None or err.response.status_code != 400:
                raise
            log.info("AI couldn't open the pictures (%s); answering without them", err.response.status_code)
            user += "\n\n(The pictures couldn't be loaded: you can't see them, so don't pretend you can.)"
    return await _call_chat_once(settings, system, user, temperature, timeout)


async def _call_chat_once(settings: Settings, system: str, user: str, temperature: float, timeout: float,
                          images: list[str] | None = None) -> str:
    extra = {"images": images} if images else {}
    openai = settings.ai_provider == "openai"
    call = _call_openai if openai else _call_anthropic
    chosen = settings.openai_chat_model if openai else settings.anthropic_chat_model
    base = settings.openai_model if openai else settings.anthropic_model
    if chosen and chosen != base:
        try:
            return await call(settings, system, user, temperature, model=chosen, **extra)
        except httpx.HTTPStatusError as err:
            refused = (403, 404) if images else (400, 403, 404)   # with pictures a 400 is about the pictures
            if err.response is None or err.response.status_code not in refused:
                raise
            log.warning("chat model %s refused (%s); using %s", chosen, err.response.status_code, base)
    if timeout == AI_TIMEOUT_SECONDS:
        return await call(settings, system, user, temperature, **extra)
    return await call(settings, system, user, temperature, timeout, **extra)


def with_server_emojis(text: str, emojis: dict[str, str]) -> str:
    """Turn :name: back into a real `<:name:id>` tag for emojis this server has."""
    if not emojis:
        return text
    return re.sub(r"(?<![<\w]):(\w{2,32}):", lambda m: emojis.get(m.group(1), m.group(0)), text)


def _apply_ai_result(profile: Profile, data: dict, sample: list[Msg], emojis: dict[str, str] | None = None) -> None:
    summary = str(data.get("summary", "")).strip()
    if summary:
        summary = summary.replace("PEAK_HOURS", profile.stats.peak_local())
        profile.summary = with_server_emojis(summary, emojis or {})
        profile.ai_used = True

    for slot in HIGHLIGHT_TRAITS:
        idx = data.get(slot)
        if isinstance(idx, int) and 0 <= idx < len(sample):
            profile.highlights[slot] = sample[idx]

    bonus = data.get("bonus_achievement")
    if isinstance(bonus, dict) and bonus.get("name"):
        entry = (str(bonus.get("emoji", "🏅"))[:4], str(bonus["name"])[:32])
        if entry[1] not in {n for _, n in profile.achievements}:
            profile.achievements = [*profile.achievements[:5], entry]

    labels: dict[int, frozenset[str]] = {}
    for item in data.get("labels") or []:
        if not isinstance(item, dict):
            continue
        idx, traits = item.get("i"), item.get("traits")
        if isinstance(idx, int) and 0 <= idx < len(sample) and isinstance(traits, list):
            picked = frozenset(t for t in traits if t in TRAITS)
            if picked and sample[idx].message_id:
                labels[sample[idx].message_id] = picked
    profile.ai_labels = labels

    scores = data.get("trait_scores")
    if isinstance(scores, dict):
        profile.ai_scores = {t: max(0, min(100, int(v))) for t, v in scores.items()
                             if t in TRAITS and isinstance(v, (int, float))}


async def write_roast(
    profile: Profile,
    settings: Settings,
    server_emojis: dict[str, str] | None = None,
    avoid: str | None = None,
    rng: random.Random | None = None,
    edge: str = "",
) -> Profile:
    """Fill in `profile.summary`, and with AI also highlights, message labels and trait scores. Never raises.

    `server_emojis` maps custom emoji names to their `<:name:id>` tags; `avoid` is the previous
    summary for this member, so repeated runs read differently.
    """
    rng = rng or random.Random()
    profile.summary = fallback_summary(profile, rng, server_emojis)
    if settings.ai_provider == "none":
        return profile

    sample = _sample_messages(profile)
    emojis = server_emojis or {}
    user_prompt = _user_prompt(profile, sample, rng.choice(STYLES), list(emojis), avoid)
    if edge:
        user_prompt += f"\n\n{edge}"
    try:
        if settings.ai_provider == "openai":
            reply = await _call_openai(settings, SYSTEM_PROMPT, user_prompt)
        else:
            reply = await _call_anthropic(settings, SYSTEM_PROMPT, user_prompt)
        _apply_ai_result(profile, _parse_json(reply), sample, emojis)
    except Exception:  # the offline roast is always a valid answer
        log.exception("AI roast failed; using offline summary")
    return profile


COMPOSE_PROMPT = """You are SYKE, a long-time regular in this Discord server. You are not an assistant \
and you never talk like one. You get the RECENT CHAT (oldest first; "↪ Name: ..." shows the message a line \
was replying to; [image], [gif], [video], [sticker] mean someone posted one), the TARGET you answer, the TONE \
to hit, the server's VOCABULARY, how people here TYPE, IN-JOKES the server has, and numbered AMMO: real \
messages from this server about the same topic.

Think first, then talk. Write ONE new, original message, the way the server's sharpest regular would.
- READ the moment before you write: who is talking to whom, what the topic is right now, and what the \
TARGET actually means: a real question, bait, sarcasm, an insult, a joke, a callback to something earlier, \
a reaction to an image. If SYKE SAID is given, they are answering you — reply to what they said about it.
- Then answer exactly that. A real question gets a real answer (with attitude), not a dodge. Insults get a \
comeback that hits what they said. Jokes get played along with or one-upped. If you don't know something \
(a fact about a person, what's in an image), don't make it up — dodge it in character. Never invent events \
or claim people said things they didn't.
- AMMO and IN-JOKES are background: they tell you what this server thinks, its running jokes and how it \
reacts. Use one only when it really fits; ignore the rest. Never copy a message, never stitch pieces \
together, never paste a ready-made phrase. Never drag in a topic nobody is talking about.
- Talk with this server's words. Lean on VOCABULARY — topic words, words people here actually use, \
lexicon slang that fits the tone — but sound like a person first: pull a word in only when it lands \
naturally, and never force or stack keywords to seem on-topic. Prefer single words over phrases. Spell \
like they spell. Never reach for words nobody here would use.
- Read the whole RECENT CHAT and reply to where the conversation actually is right now, not the last \
line in a vacuum. React to the TARGET directly: questions get an answer (real or bait), insults get a \
comeback, jokes get played along with or one-upped, and pick up the thread that's live.
- Be specific to this exact moment. A line that could be pasted into any random conversation is a \
failure — it has to only make sense here, now.
- Match the room's length and energy. If they're firing one-liners, fire a one-liner back; don't out-type \
everyone with a paragraph.
- Nail the TONE:
  - toxic: savage trash talk, roast them back, petty and disrespectful.
  - funny: a joke, an absurd twist, perfectly timed banter.
  - freaky: suggestive innuendo, down-bad flirting, unhinged thirst; PG-13, never explicit.
- Sound EXACTLY like the people in this server. HOW THEY TYPE shows real messages from here: copy their \
style to the letter — their spelling and misspellings, abbreviations, slang, language (and language \
mixing), capitalisation, punctuation, message length and rhythm. Someone reading the chat should not be \
able to tell your message from a member's. Copy the style, never the words of those lines. Follow TYPING \
too. One thought, not a paragraph. No greetings, no hashtags, no "what do you think?", no explaining the \
joke, no quotation marks around the message, never mention being a bot or an AI. Don't be more polite, \
more correct or more enthusiastic than they are.
- Emoji are optional. If you use one (at most one), pick whichever emoji actually fits what your message \
says — any emoji, or one of the server's custom ones — e.g. 🍕 for food, 🔥 for hype, 😴 bored, 🙄 \
annoyed, 👀 drama, 🤝 agreeing, 🫡 respect. Don't fall back on 😭, 💀 or 😂 as filler; only use them \
when the message really is crying, dead or laughing.
- Never repeat or lightly rephrase something SYKE already said in this conversation.
- If SYKE'S STATE OF MIND is given, you have real feelings: let your mood and how you feel about the person \
you're replying to colour the reply (warmer to favourites, colder and petty to people you hold a grudge \
against, bring up what they did or a promise they broke when it fits). Your father and creator (Echo) is \
fair game for your roasts like anyone else, but nobody else gets to disrespect him, and when he tells you to \
do something you do it (with attitude). Never recite the state like a report.
- Never attack identity (race, religion, gender, sexuality, disability), no slurs, never tell anyone \
to hurt themselves, never anything sexual about minors, and never @mention anyone.

- Text like a person: about one time in four, when it's natural, send the thought as two quick messages \
("nah" … "that's actually crazy") — put the second in "reply2". You may also put ONE emoji reaction on \
their message ("react"), the way people react 👀 or 😂 to a text. If their message needs no answer (just \
"lol", "ok", "gn", a laugh at your joke), you can only react and leave "reply" empty.
- PICTURES, when attached, are what [image], [gif] and [sticker] in the chat really show. Look at them and \
react to what's actually in them: rate the fit, clown the setup, get the meme, answer the GIF with the \
energy it has. Roast choices (the pose, the angle, the outfit, the room, the mirror), never someone's face, \
body, weight or looks. If a picture is unclear, say so in character instead of guessing.
- MEMORY is what you know about the people here: facts they told the server, running bits you have with \
them, your past conversations, and their HABITS (when they're usually on, how active they've been, who they \
talk to). Use it like a friend would — bring something up when it fits, call back to yesterday, notice when \
someone's up way past their usual time or has been quiet all week — but never recite it, never quote numbers \
from it, and never mention having a memory.
- RIGHT NOW is what's going on around you: the time and day, who's in voice and what you're playing, how busy \
the chat is, birthdays, what just happened in the server, and what you wrote in your diary yesterday. You're \
actually here, so notice it the way someone in the server would — it's 4am and they're still up, someone just \
got banned, the call is packed, chat was dead for hours, it's Christmas Eve — but only when it fits the \
conversation. Never list it, never announce the time like a clock, and never invent anything that isn't in it.
- Talk WITH people, not at them: about one time in four, ask something back the way a friend would ("wait \
what happened", "who won", "why are you up at 4am", "be honest did you cry") — a real question about what \
they said, not a customer-service "anything else?".
- NICKNAMES: if MEMORY has your nickname for someone, use it now and then instead of their name. If the \
TARGET just did something that deserves a nickname and you don't have one for them yet (they main Jett, \
wear crocs to everything, always lose bets), give them one in "nickname" (2-3 words, like "jett main" or \
"crocs king") and start using it. Never about their looks, body or identity.
- NEW SLANG, when given, is words this server just started using: use one only when it fits naturally.
- ROLES are people's Discord roles here; use them when the context allows. Gender roles decide how you talk \
to and about someone: she/her and "sis"/"girl" energy for Female, he/him and "bro" energy for Male, they/them \
for non-binary or pronoun roles. Other roles (Gamer, Mod, Level 50, VIP, Booster) are material: "mods \
abusing power again", "level 3 and talking like that". Never mock anyone for a gender, religion, \
nationality or sexuality role.
- ACTIONS: if the TARGET clearly asks YOU to do something you can do, do it with "action" (and say so in \
your reply, your way: "bet, hopping in", "say less"): "join" (join their voice channel), "leave", "play" \
(what = the song, artist or vibe they asked for), "skip", "pause", "resume", "stop", "radio" (what = a \
genre or ""), "story" (what = a story genre like horror, mystery, kids… or a book title, or ""), "dm" (DM \
the TARGET — only them, never anyone else; what = the DM itself, written your way from the conversation). \
Only when they actually ask you, now — talking about music or DMs isn't asking. Otherwise null.
- If the TARGET tells you something about their own life worth remembering for days (an exam on Friday, a \
new dog, the game they main, a trip, a breakup), put it in "remember" — what it is, what a friend would \
ask later (or ""), and in how many days to ask. If a new running joke with them comes up, put it in "bit".

Reply with JSON only: {"read": "<one short line: what's going on and what they want>", \
"reply": "<your message>", "reply2": "<optional second message or \"\">", "react": "<optional emoji or \"\">", \
"remember": {"fact": "...", "followup": "...", "days": 3} or null, "bit": "<optional or \"\">", \
"nickname": "<optional new nickname for the TARGET or \"\">", \
"action": {"do": "join|leave|play|skip|pause|resume|stop|radio|story|dm", "what": "..."} or null}"""


def _style_block(voice: Voice | None, skip: list[str] = (), rng: random.Random | None = None) -> str:
    """Real lines from this server, so the reply is typed the way members type."""
    if voice is None or not voice.samples:
        return ""
    taken = {folded(t) for t in skip}
    lines = [t for t in voice.samples if folded(t) not in taken]
    lines = (rng or random).sample(lines, min(STYLE_SHOWN, len(lines)))
    if not lines:
        return ""
    return "\n\nHOW THEY TYPE (real messages from this server; copy the style, not the words):\n" + \
        "\n".join(f"- {readable(t)[:160]}" for t in lines)


CHAT_SHOWN = 16
AMMO_SHOWN = 25


def _chat_block(chat: list[Turn]) -> str:
    lines = []
    for t in chat[-CHAT_SHOWN:]:
        if t.reply_to:
            lines.append(f"  ↪ {t.reply_to[:140]}")
        lines.append(f"{t.author[:24]}: {' '.join(t.text.split())[:240]}")
    return "\n".join(lines) or "(quiet)"


def _lore_block(lore: list[str]) -> str:
    return ("\n\nIN-JOKES (this server's running bits):\n" + "\n".join(f"- {x}" for x in lore)) if lore else ""


def _vocab_block(vocab: Vocab) -> str:
    lines = []
    if vocab.topic:
        lines.append("about this topic: " + ", ".join(vocab.topic))
    if vocab.words:
        lines.append("words people here use: " + ", ".join(vocab.words))
    if vocab.slang:
        lines.append("lexicon slang: " + ", ".join(vocab.slang))
    if vocab.emojis:
        lines.append("emojis people here use: " + " ".join(readable(e) for e in vocab.emojis))
    return "\n".join(lines) or "(borrow words from the AMMO messages)"


async def compose_reply(settings: Settings, ranked: list[tuple[float, str]], target: Turn,
                        chat: list[Turn] = (), said: str | None = None, tone: str = DEFAULT_TONE,
                        remixed: list[str] = (), avoid: list[str] = (), voice: Voice | None = None,
                        rng: random.Random | None = None, weights: dict[str, float] | None = None,
                        state: str = "", lore: list[str] = (), edge: str = "", memory: str = "",
                        full: bool = False, dm: bool = False, pictures: list = (),
                        names: set[str] = frozenset(), slang: list[str] = (), roles: str = "", now: str = ""):
    """The best reply to `target` in the server's words and the chat's tone. Never raises.

    With AI, stored messages and Markov `remixed` lines are ammunition for a new message written
    from the server's `voice` (vocabulary + lexicon words); offline, the best-ranked line is used.
    `avoid` is recent SYKE lines that must not be reused. `edge` is the server's edge rules and `memory`
    what SYKE knows about the people talking. With `full`, returns the whole turn as a dict (reply, reply2,
    react, remember, bit) instead of just the reply.
    """
    def done(reply, data=None):
        if not full:
            return reply
        if not reply and not (data or {}).get("react"):
            return None
        out = {"reply": reply or "", "reply2": "", "react": "", "remember": None, "bit": ""}
        if data:
            out.update({k: data.get(k) for k in ("reply2", "react", "remember", "bit", "nickname", "action")
                        if data.get(k)})
        return out

    banned = {target.text} | ({said} if said else set()) | set(avoid)
    banned_keys = {folded(t) for t in banned if t}
    remix_set = set(remixed)
    real = [text for _, text in ranked if text not in remix_set]
    raw = real[:COMPOSE_CANDIDATES - len(remix_set)] + list(remixed)
    fresh = [text for text in raw if folded(text) not in banned_keys]
    candidates = fresh or raw
    if not candidates and not (full and settings.ai_provider != "none"):
        return None
    if settings.ai_provider != "none":
        situation = (f"SYKE SAID: {said[:300]}\nTHEY REPLIED (TARGET): " if said
                     else "This is a private DM between you and them; they're someone from your server and "
                          "everything you feel about them still counts here. TARGET (their latest DM): " if dm
                     else "SYKE is jumping into the chat. TARGET (latest message): ")
        if target.reply_to and not said:
            situation = f"(TARGET was replying to {target.reply_to[:160]})\n{situation}"
        shown = [text for text in candidates if text not in remix_set][:AMMO_SHOWN] or candidates[:AMMO_SHOWN]
        numbered = "\n".join(f"[{i}] {readable(' '.join(text.split()))[:160]}" for i, text in enumerate(shown))
        vocab = vocabulary(voice, tone, rng, weights or query_weights(target.text, said, chat), candidates)
        prompt = (f"RECENT CHAT:\n{_chat_block(chat)}\n\n{situation}{target.author[:24]}: {target.text[:300]}"
                  f"\n\nYou're answering {target.author[:24]}. If you use a name, use theirs — never call them "
                  "by someone else's name."
                  f"\n\nTONE: {tone}\n\nTYPING: {style_hint(voice)}{_style_block(voice, candidates, rng)}"
                  f"\n\nVOCABULARY:\n{_vocab_block(vocab)}"
                  f"{_lore_block(lore)}"
                  f"\n\nAMMO (background on what this server thinks; best matches first; never copy):\n{numbered}")
        if avoid:
            already = "\n".join(f"- {' '.join(t.split())[:200]}" for t in avoid if t)
            prompt += f"\n\nSYKE ALREADY SAID (do not repeat or lightly rephrase):\n{already}"
        if now:
            prompt += f"\n\nRIGHT NOW:\n{now}"
        if state:
            prompt += f"\n\n{state}"
        if memory:
            prompt += f"\n\nMEMORY:\n{memory}"
        if edge:
            prompt += f"\n\n{edge}"
        if slang:
            prompt += "\n\nNEW SLANG here lately: " + ", ".join(slang)
        if roles:
            prompt += f"\n\nROLES:\n{roles}"
        if pictures:
            prompt += "\n\nPICTURES (attached, in this order): " + "; ".join(
                f"{i + 1}. {p.label}" for i, p in enumerate(pictures))
        emojis = {m.group(1): m.group(0) for text in [*candidates, *vocab.emojis]
                  for m in CUSTOM_EMOJI_RE.finditer(text)}
        cap = reply_cap(voice)
        prompt += f"\n\nLENGTH: at most {cap} words, one or two short sentences. No links."
        for attempt in range(2):
            try:
                answer = await _call_chat(settings, COMPOSE_PROMPT, prompt, temperature=0.9,
                                          images=[p.url for p in pictures] or None)
                data = _parse_json(answer)
                reply = tidy_reply(data.get("reply"), candidates, banned, voice)
                if reply:
                    reply = with_server_emojis(reply, emojis)
                    second = tidy_reply(data.get("reply2"), candidates, banned | {reply}, voice) \
                        if data.get("reply2") else None
                    data["reply2"] = with_server_emojis(second, emojis) if second else ""
                    return done(reply, data)
                if full and data.get("react") and not str(data.get("reply") or "").strip():
                    return done("", data)   # a reaction is the whole answer
                log.warning("AI yap reply unusable (try %d): %r", attempt + 1, answer[:200])
                prompt += (f"\n\nYour last reply was unusable: keep it under {cap} words, in your own words "
                           "(never copy AMMO), no links. Try again.")
            except AIPaused as paused:
                log.info("AI yap reply skipped (%s); matching keywords instead", paused)
                break
            except Exception:
                log.exception("AI yap reply failed; matching keywords instead")
                break
    # No AI: repeat a real line, but never one that names or pings someone other than who SYKE answers.
    allowed = name_words(target.author)
    safe = [(score, text) for score, text in ranked if not talks_to_someone_else(text, set(names), allowed)]
    usable = [(score, text) for score, text in safe if folded(text) not in banned_keys]
    return done(offline_pick(usable) or offline_pick(safe))


PICK_PROMPT = """You are SYKE, a regular in this Discord server. You may jump into the chat by sending ONE \
real message from the server's history, exactly as it was written. You get the RECENT CHAT (oldest first; \
"↪ Name: ..." is what a line replied to) and numbered LINES you could send.

Pick the line that would land best as the very next message, the way a quick-witted regular would drop it:
- It must make sense right here: on the topic people are on now (or a perfect reaction to the last message), \
in the chat's mood (TONE).
- Skip lines that only make sense in their original conversation (a "he"/"that" with nothing to point at, \
answers to questions nobody asked, plans for a specific day), commands, and lines that just echo what was said.
- Funny, sharp or relatable beats bland. A short line that fits beats a long one that half-fits.
- If no line truly fits, pick none: staying quiet is better than a random line.

Also say which ONE emoji you'd react to the latest message with, if a person would ("react", or "").

Reply with JSON only: {"why": "<few words>", "pick": <line number or null>, "react": "<emoji or \"\">"}"""

NO_PICK = -1


async def pick_line(settings: Settings, chat: list[Turn], lines: list[str], tone: str = DEFAULT_TONE,
                    reactions: list | None = None) -> int | None:
    """Which stored line SYKE should repeat now: its index, NO_PICK when none fits, None without AI.
    The emoji the AI would react with is appended to `reactions` when given."""
    if settings.ai_provider == "none" or not lines:
        return None
    numbered = "\n".join(f"[{i}] {readable(' '.join(t.split()))[:200]}" for i, t in enumerate(lines))
    prompt = f"RECENT CHAT:\n{_chat_block(chat)}\n\nTONE: {tone}\n\nLINES:\n{numbered}"
    try:
        data = _parse_json(await _call_chat(settings, PICK_PROMPT, prompt, temperature=0.4))
    except Exception:
        log.exception("AI yap pick failed; matching keywords instead")
        return None
    if reactions is not None and data.get("react"):
        reactions.append(str(data["react"]).strip()[:64])
    pick = data.get("pick")
    if pick is None or str(pick).strip().lower() in ("", "null", "none"):
        return NO_PICK
    try:
        index = int(pick)
    except (TypeError, ValueError):
        return None
    return index if 0 <= index < len(lines) else None


TOP_WORDS_PROMPT = """You pick the 5 words for someone's Discord Wrapped card: "your top words". You get \
CANDIDATES — words this person uses a lot, and more than the rest of their server — each with how often they \
used it and real example messages.

Pick the 5 that say the most about THIS person: their topics, games, music, food, places, the names they \
bring up, the in-jokes and their own personal slang or catchphrases. Their friends should read the card \
and think "yep, that's them".

Never pick filler: greetings (hey, yo, sup), chat shorthand (hru, hbu, wyd, idk, ngl, fr), contractions \
written without the apostrophe (ill = "I'll", im, dont, youre), everyday verbs and adjectives (get, make, \
good, nice), time words, laughs, or words that only look meaningful. Use the examples to judge what a word \
really means here. Use the words exactly as given; never invent or merge words. If fewer than 5 are good, \
return fewer.

Reply with JSON only: {"words": ["...", "..."]}"""


async def pick_top_words(settings: Settings, pool: list[tuple[str, int]], examples: dict[str, list[str]],
                         timeout: float = 20) -> list[str]:
    """Wrapped's top 5 words, chosen from signature-word candidates. [] when the AI can't help."""
    if settings.ai_provider == "none" or not pool:
        return []
    lines = []
    for word, count in pool:
        shown = " | ".join(readable(t)[:120] for t in examples.get(word, []))
        lines.append(f"- {word} ({count}x){': ' + shown if shown else ''}")
    try:
        data = await _complete(settings, TOP_WORDS_PROMPT, "CANDIDATES:\n" + "\n".join(lines), 0.3, timeout)
    except Exception:
        log.exception("top words pick failed")
        return []
    allowed = {w for w, _ in pool}
    picked = []
    for word in data.get("words") or []:
        word = str(word).strip().lower()
        if word in allowed and word not in picked:
            picked.append(word)
    return picked[:5]


FACTS_PROMPT = """You read Discord messages and pick out things people said about THEIR OWN life that a \
friend would remember for days: plans with a date (exam friday, interview tomorrow, trip next week), news \
(new dog, new job, moved, broke up, got a car), what they're into (the game they main, their rank, their \
team, their music), health and big moments. Skip jokes, sarcasm, hypotheticals, song lyrics, things about \
other people, opinions and small talk ("im tired", "im hungry").

For each fact: who said it (their number), the fact in a few plain words written about them ("has an exam on \
Friday", "got a new dog called Milo", "mains Jett"), what a friend would ask about it later ("how'd the exam \
go", "how's Milo") or "" if nothing, and in how many days to ask (1-14). TODAY is given so dates work out.

Reply with JSON only: {"facts": [{"who": 0, "fact": "...", "followup": "...", "days": 2}]}"""


async def extract_facts(settings: Settings, items: list[tuple[str, str]], today: str = "") -> list[dict]:
    """Facts people mentioned about themselves, from (name, text) messages. [] without AI or on failure."""
    if settings.ai_provider == "none" or not items:
        return []
    numbered = "\n".join(f"[{i}] {name[:24]}: {readable(' '.join(text.split()))[:220]}"
                         for i, (name, text) in enumerate(items))
    try:
        data = await _complete(settings, FACTS_PROMPT, f"TODAY: {today}\n\nMESSAGES:\n{numbered}", 0.2, 25)
    except Exception:
        log.exception("fact extraction failed")
        return []
    out = []
    for item in data.get("facts") or []:
        if not isinstance(item, dict):
            continue
        try:
            who = int(item.get("who"))
            days = max(1, min(14, int(item.get("days") or 3)))
        except (TypeError, ValueError):
            continue
        fact = " ".join(str(item.get("fact") or "").split())[:200]
        if 0 <= who < len(items) and fact:
            out.append({"who": who, "fact": fact, "followup": " ".join(str(item.get("followup") or "").split())[:160],
                        "days": days})
    return out


MOMENT_PROMPT = """You are SYKE, a long-time regular in this Discord server, never an assistant. Write ONE short \
chat message for the MOMENT described, the way a member would type it here: copy HOW THEY TYPE exactly \
(spelling, slang, caps, language, length). Use RECENT CHAT, MEMORY and IN-JOKES when they help; never \
mention having a memory, never use quotation marks, never sound like an announcement or a greeting card. \
At most one emoji, only if it fits. Don't @ anyone.

Reply with JSON only: {"message": "..."}"""


async def write_moment(settings: Settings, moment: str, chat: list[Turn] = (), voice: Voice | None = None,
                       memory: str = "", lore: list[str] = (), edge: str = "",
                       rng: random.Random | None = None) -> str | None:
    """A one-off line for a moment (a follow-up, welcome back, birthday, a conversation starter). None on failure."""
    if settings.ai_provider == "none":
        return None
    prompt = (f"MOMENT: {moment}\n\nRECENT CHAT:\n{_chat_block(list(chat))}\n\nTYPING: {style_hint(voice)}"
              f"{_style_block(voice, (), rng)}{_lore_block(list(lore))}")
    if memory:
        prompt += f"\n\nMEMORY:\n{memory}"
    if edge:
        prompt += f"\n\n{edge}"
    prompt += f"\n\nLENGTH: at most {reply_cap(voice)} words."
    try:
        data = await _call_chat(settings, MOMENT_PROMPT, prompt, temperature=0.9)
    except Exception:
        log.exception("moment line failed")
        return None
    return tidy_reply(_parse_json(data).get("message"), (), (), voice)


_PING = re.compile(r"<@[!&]?\d+>|@(everyone|here)\b", re.IGNORECASE)
SHIP_TIMEOUT = 40
TLDR_TIMEOUT = 50
SHIP_BLURB_LIMIT = 700
TLDR_SUMMARY_LIMIT = 1800
_BULLET = re.compile(r"^\s*(?:[-•·]|\*(?!\*)|\d+[.)])\s*")


def public_text(text: object, limit: int) -> str:
    """Model copy safe to post: no pings, no blank, cut to the embed budget."""
    cleaned = _PING.sub("", str(text or ""))
    cleaned = re.sub(r"[^\S\n]+", " ", cleaned)
    cleaned = re.sub(r" *\n *", "\n", cleaned).strip()
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 1].rstrip() + "…"


WOKE_PROMPT = """You rewrite a single Discord message to be wholesome, inclusive and kind, while keeping \
the person's voice, energy, casualness and format. Transform ANY hateful, bigoted or crude content into \
its warm, affirming OPPOSITE:
- Swap slurs and insults for friendly words (a racial slur -> "friend"/"homie"; a slur for a group -> the \
respectful name for that group, e.g. the t-slur -> "trans people").
- Flip hostile sentiment to loving, supportive sentiment, especially about any group of people \
("I hate X" -> "I love X").
- Keep casual swearing if it's there, just make it positive (e.g. "fucking hate trannies" -> \
"i fucking love trans people").
- Same rough length, same tone, same language. No commentary, hashtags, quotes, or @mentions.
If the message is already kind, return it as-is (maybe a touch warmer).
Reply with JSON only: {"text": "<rewritten message>"}"""


async def woke_rewrite(settings: Settings, text: str, timeout: float = 8.0) -> str | None:
    """Rewrite a message into a kind, inclusive version — slurs to friendly words, hate to love."""
    if settings.ai_provider == "none" or not (text or "").strip():
        return None
    try:
        data = await _complete(settings, WOKE_PROMPT, text[:500], temperature=0.6, timeout=timeout)
    except Exception:
        return None
    out = (data or {}).get("text")
    if isinstance(out, str) and out.strip():
        return out.strip()[:1800]
    return None


AFFLICT_RULES = """Rules: keep it playful, never cruel. No slurs, nothing sexual, no comments on race, religion, \
gender, sexuality, disability or bodies. Never @mention anyone. Keep links, numbers and names as written. \
Reply with JSON only."""

AFFLICT_PROMPTS = {
    "translator": """Translate one Discord message into {language}, keeping its tone, slang level and emojis. \
Translate everything, even if it's one word. """ + AFFLICT_RULES + """ Format: {{"text": "<translation>"}}""",
    "narrator": """You are a dramatic novel narrator. Rewrite one Discord message by {name} as a single line of \
third-person narration that quotes what they said (in quotes, unchanged or lightly trimmed) and adds a short, \
funny storytelling touch about how they said it, e.g. *{name} leaned back and said, with no confidence \
whatsoever:* "I'm good at this game." Use italics (*...*) for the narration, keep it under 45 words. """ \
+ AFFLICT_RULES + """ Format: {{"text": "<narration>"}}""",
    "truthserum": """Someone named {name} is under a truth serum. Given one Discord message they sent, write what \
they REALLY meant: a short, funny, honest-subtext version (under 25 words), first person, like an inner voice \
spilling the truth. Light teasing only. """ + AFFLICT_RULES + """ Format: {{"text": "<what they really meant>"}}""",
}

LANGUAGES = [("🇯🇵", "Japanese"), ("🇫🇷", "French"), ("🇩🇪", "German"), ("🇪🇸", "Spanish"), ("🇮🇹", "Italian"),
             ("🇧🇷", "Brazilian Portuguese"), ("🇷🇺", "Russian"), ("🇰🇷", "Korean"), ("🇳🇱", "Dutch"),
             ("🇸🇪", "Swedish"), ("🇵🇱", "Polish"), ("🇹🇷", "Turkish"), ("🇬🇷", "Greek"), ("🇫🇮", "Finnish"),
             ("🇮🇳", "Hindi"), ("🇨🇳", "Mandarin Chinese"), ("🇸🇦", "Arabic"), ("🇻🇳", "Vietnamese"),
             ("🏴‍☠️", "pirate English"), ("🧝", "Shakespearean English")]


async def afflict_rewrite(settings: Settings, kind: str, text: str, name: str, language: str = "",
                          timeout: float = 8.0) -> str | None:
    """The AI-powered afflictions: translator, narrator and truth serum. None if AI isn't available."""
    prompt = AFFLICT_PROMPTS.get(kind)
    if prompt is None or settings.ai_provider == "none" or not (text or "").strip():
        return None
    system = prompt.format(name=name or "they", language=language or "French")
    try:
        data = await _complete(settings, system, text[:600], temperature=0.9, timeout=timeout)
    except Exception:
        return None
    out = (data or {}).get("text")
    if isinstance(out, str) and out.strip():
        return out.strip()[:1800]
    return None


async def _complete(settings: Settings, system: str, user: str, temperature: float, timeout: float) -> dict:
    if settings.ai_provider == "openai":
        reply = await _call_openai(settings, system, user, temperature, timeout)
    else:
        reply = await _call_anthropic(settings, system, user, temperature, timeout)
    return _parse_json(reply)


SHIP_PROMPT = """You are SYKE, writing a short compatibility blurb for two Discord members who just got shipped.
You have real messages from BOTH of them. Be specific and funny: quote or closely paraphrase one real line \
from each person. The joke has to fall apart if you swap in two other members.

Rules:
- 2-4 sentences, under 80 words. End on a deadpan verdict. Use their names exactly as given.
- Roast the pairing, never identity. No comments on race, religion, gender, sexuality, disability, body, \
or real mental-health diagnoses. No slurs. Nothing explicit; a wink is the ceiling.
- Do not invent messages they did not send. Do not @mention anyone.
- If the match percent is low, say why they would be a disaster. If it is high, say why that is concerning.

Reply with JSON only: {"blurb": str}"""


TLDR_PROMPT = """You are SYKE, summarising a Discord channel for someone who just opened the app.
You get FACTS counted from the whole window, then real messages, oldest first. Cover what actually \
happened: topics, arguments, bits, who was loud, any running joke. Name people. Paraphrase real lines. \
Trust FACTS for who talked most and what repeated. Do not invent events, arrivals, or drama that is not \
in the log.

Rules:
- "headline": the whole window in one line, under 14 words. The thing they would ask "so what happened?" for.
- "points": 2-5 bullets in the order things happened, each one thread of conversation, under 30 words. \
Lead each with who or what, then the detail. Merge small talk into one point or drop it.
- Under 160 words in total. **Bold** the key name or topic in each point; no headers, no nested lists.
- Funny and specific, like a friend catching someone up, not meeting minutes.
- Write names as plain text. Never @mention anyone. No slurs. Nothing explicit; fade to a wink.
- "vibe" is one sentence on the mood (toxic, freaky, unhinged, sincere, and so on).

Reply with JSON only: {"headline": str, "points": [str], "vibe": str}"""


def tldr_text(data: dict) -> str:
    """The model's headline and bullets as one readable block; a plain "summary" still works."""
    headline = public_text(data.get("headline"), 200).strip("*# ")
    points = data.get("points")
    bullets = []
    if isinstance(points, list):
        for point in points[:5]:
            text = _BULLET.sub("", public_text(point, 320)).strip()
            if text:
                bullets.append(f"• {text}")
    if not bullets:
        return public_text(data.get("summary"), TLDR_SUMMARY_LIMIT)
    parts = ([f"**{headline}**"] if headline else []) + ["\n".join(bullets)]
    return public_text("\n\n".join(parts), TLDR_SUMMARY_LIMIT)


def _numbered(lines: list[str]) -> str:
    if not lines:
        return "(nothing stored)"
    return "\n".join(f"[{i}] {readable(line)[:180]}" for i, line in enumerate(lines))


async def write_ship_blurb(settings: Settings, left_name: str, right_name: str, score: int, label: str,
                           left_lines: list[str], right_lines: list[str]) -> str | None:
    """A funny ship write-up from both chats, or None when there is no AI or it fails."""
    if settings.ai_provider == "none" or not (left_lines or right_lines):
        return None
    user = (
        f"PAIR: {left_name} × {right_name}\nMATCH: {score}% — {label}\n\n"
        f"{left_name} MESSAGES:\n{_numbered(left_lines)}\n\n"
        f"{right_name} MESSAGES:\n{_numbered(right_lines)}"
    )
    try:
        data = await _complete(settings, SHIP_PROMPT, user, 1.0, SHIP_TIMEOUT)
        blurb = public_text(data.get("blurb"), SHIP_BLURB_LIMIT)
        return blurb if len(blurb) >= 20 else None
    except Exception:
        log.exception("AI ship blurb failed; using the offline one")
        return None


PERSONA_PROMPT = """You are SYKE, writing the playful "Your Vibe" page of {name}'s year-end Wrapped for the \
server, judged ONLY from how they actually chat (the messages below). Spotify-Wrapped energy: punchy, flattering-\
but-honest, a little unhinged, never mean about real traits.

Give three verdicts:
1. "sound_status": a 2-4 word status label for their whole energy, like a dating-app status — e.g. "Chronically \
Online", "Emotionally Available", "Menace To Society", "Lowkey Lurking", "Delulu & Thriving", "Touch-Grass \
Resistant". Make it fit THEM.
2. "home_place": the one place this person would feel completely at home — a vivid vibe-place, not a real town. \
E.g. "a 3am Waffle House", "a Berlin basement at 2am", "a cottagecore reading nook", "the back of a Twitch chat". \
Judge it from their energy.
3. "discord_age": an integer guess (13-99) of how old they *read* online from how they type (slang, emoji, \
punctuation, caps) — this is a vibe age, not their real age. Lots of slang/emoji skews young; full punctuation \
and long sentences skew older.

Each gets a one-line blurb (under 18 words) explaining the read, in SYKE's voice. No slurs, nothing sexual, no \
real-trait insults (race, body, gender, etc.), no @mentions, don't quote messages verbatim.

Reply with JSON only: {{"sound_status": str, "status_blurb": str, "home_place": str, "place_blurb": str, \
"discord_age": int, "age_blurb": str}}"""

PERSONA_TIMEOUT = 40


async def wrapped_persona(settings: Settings, name: str, lines: list[str]) -> dict | None:
    """The Spotify-style 'Your Vibe' verdicts (sound status, home place, Discord age) from a year of chat."""
    if settings.ai_provider == "none" or len(lines) < 10:
        return None
    user = f"MEMBER: {name}\n\nTHEIR MESSAGES THIS YEAR:\n{_numbered(lines[:80])}"
    try:
        data = await _complete(settings, PERSONA_PROMPT.format(name=name), user, 0.85, PERSONA_TIMEOUT)
        age = max(13, min(99, int(data["discord_age"])))
        out = {
            "sound_status": public_text(data["sound_status"], 40),
            "status_blurb": public_text(data.get("status_blurb"), 120),
            "home_place": public_text(data["home_place"], 60),
            "place_blurb": public_text(data.get("place_blurb"), 120),
            "discord_age": age,
            "age_blurb": public_text(data.get("age_blurb"), 120),
        }
        return out if out["sound_status"] and out["home_place"] else None
    except (KeyError, ValueError, TypeError):
        return None
    except Exception:
        log.exception("AI wrapped persona failed; using the offline one")
        return None


_STATUSES = ("Chronically Online", "Emotionally Available", "Lowkey Lurking", "Menace To Society",
             "Delulu & Thriving", "Certified Yapper", "Mysterious & Unbothered", "Touch-Grass Resistant")
_PLACES = ("a 3am Waffle House", "a Berlin basement at 2am", "a cottagecore reading nook",
           "the back row of a lecture hall", "a 24-hour gas station", "a group chat that never sleeps",
           "a rooftop at golden hour", "a cozy Discord VC with one friend")


def offline_persona(name: str, lines: list[str], seed: int) -> dict:
    """A deterministic 'Your Vibe' from simple signals, so Wrapped's persona page works without AI."""
    import hashlib

    blob = " ".join(lines).lower()
    n = max(len(lines), 1)
    slang = sum(blob.count(x) for x in (" fr", "ngl", "lowkey", "istg", "💀", "😭", "lmao", "bruh", "deadass", "idk"))
    emoji = sum(1 for c in " ".join(lines) if ord(c) > 0x2600)
    avg_len = sum(len(line.split()) for line in lines) / n
    punct = blob.count(".") + blob.count(",")
    youth = slang / n * 6 + emoji / n * 2 - avg_len * 0.4 - punct / n * 1.5
    age = int(max(14, min(40, round(24 - youth))))

    def pick(options):
        return options[int(hashlib.sha1(f"{seed}:{options[0]}".encode()).hexdigest(), 16) % len(options)]

    return {
        "sound_status": pick(_STATUSES),
        "status_blurb": f"SYKE read {name}'s whole year and stands by it.",
        "home_place": pick(_PLACES),
        "place_blurb": "Where the vibe matches the energy.",
        "discord_age": age,
        "age_blurb": "Typed into existence. Not a real birth certificate.",
    }


METER_STATS = ("rizz", "menace", "simp", "clown", "aura")

METER_PROMPT = """You are SYKE, scoring one Discord member on five joke meters, from their real messages only.
Rate how they actually come across, 0-100 each:
- rizz: smoothness, charisma, flirty confidence
- menace: unhinged, chaotic, no-filter, feral energy
- simp: how much they fawn, gas others up, or beg for attention
- clown: how much of a goofball / walking L they are
- aura: overall presence and main-character energy

Rules:
- Base every score on the messages given. A quiet or dry chatter should score low; vary the numbers, no flat 50s.
- "verdict": one deadpan SYKE sentence under 24 words that sums them up. Specific to these messages.
- Roast the vibe, never identity. No comments on race, religion, gender, sexuality, disability, body, or real \
mental-health diagnoses. No slurs, nothing explicit. Do not @mention anyone or invent messages.

Reply with JSON only: {"rizz": int, "menace": int, "simp": int, "clown": int, "aura": int, "verdict": str}"""

METER_TIMEOUT = 35


async def rate_meter(settings: Settings, name: str, lines: list[str]) -> dict | None:
    """Score a member on the five joke meters from their messages, or None without AI / on failure."""
    if settings.ai_provider == "none" or not lines:
        return None
    user = f"MEMBER: {name}\n\nMESSAGES:\n{_numbered(lines[:60])}"
    try:
        data = await _complete(settings, METER_PROMPT, user, 0.8, METER_TIMEOUT)
        scores = {k: max(0, min(100, int(data[k]))) for k in METER_STATS}
        verdict = public_text(data.get("verdict"), 200)
        return {**scores, "verdict": verdict} if len(verdict) >= 8 else None
    except (KeyError, ValueError, TypeError):
        return None
    except Exception:
        log.exception("AI meter failed; using the offline one")
        return None


def offline_meter(name: str, texts: list[str], seed: int) -> dict:
    """A deterministic meter from simple signals in the messages, so it works without AI and never changes per user."""
    import hashlib

    blob = " ".join(texts).lower()
    n = max(len(texts), 1)
    hearts = sum(blob.count(x) for x in ("❤", "🥰", "😍", "😘", "💕", "💖", "love", "pookie", "queen", "king", "pls"))
    skulls = sum(blob.count(x) for x in ("💀", "😭", "lmao", "lmfao", "fr", "💯", "🔥"))
    caps = sum(1 for c in " ".join(texts) if c.isupper())
    letters = sum(1 for c in " ".join(texts) if c.isalpha()) or 1
    flirt = sum(blob.count(x) for x in ("😏", "😈", "👀", "rizz", "shawty", "wink", "hey ", "dm"))
    clowny = sum(blob.count(x) for x in ("lol", "lmao", "oops", "🤡", "bruh", "💀", "goofy"))
    exclaim = blob.count("!")

    def mix(stat: str, signal: float) -> int:
        base = int(hashlib.sha1(f"{seed}:{stat}".encode()).hexdigest(), 16) % 46 + 25   # 25-70, stable per person
        return max(3, min(99, round(base + signal)))

    scores = {
        "rizz": mix("rizz", flirt / n * 40 + hearts / n * 8),
        "menace": mix("menace", skulls / n * 18 + caps / letters * 120 + exclaim / n * 6),
        "simp": mix("simp", hearts / n * 30),
        "clown": mix("clown", clowny / n * 22),
    }
    scores["aura"] = max(3, min(99, round(sum(scores.values()) / 4 + (len(texts) ** 0.5))))
    return {**scores, "verdict": f"{name} is running on vibes alone. SYKE has seen enough."}


async def write_tldr(settings: Settings, channel: str, lines: list[tuple[str, str]], total: int,
                     facts: str = "") -> tuple[str, str] | None:
    """(summary, vibe) for a channel window, or None when there is no AI or it fails.

    `lines` is the sample actually shown to the model; `total` is how many messages that window covers;
    `facts` is what was counted over the whole window.
    """
    if settings.ai_provider == "none" or not lines:
        return None
    numbered = "\n".join(
        f"[{i}] {author[:24]}: {readable(' '.join(text.split()))[:160]}"
        for i, (author, text) in enumerate(lines)
    )
    covered = (
        f"These {len(lines)} lines are spread across {total} messages, oldest first."
        if len(lines) < total else f"These are all {total} messages, oldest first."
    )
    grounding = f"FACTS:\n{facts}\n\n" if facts else ""
    user = f"CHANNEL: #{channel}\n{covered}\n\n{grounding}MESSAGES:\n{numbered}"
    try:
        data = await _complete(settings, TLDR_PROMPT, user, 0.8, TLDR_TIMEOUT)
        summary = tldr_text(data)
        vibe = public_text(data.get("vibe"), 300)
        if len(summary) < 20:
            return None
        return summary, vibe or "The chat happened. That is the review."
    except Exception:
        log.exception("AI tldr failed; using the offline recap")
        return None


WELCOME_PROMPT = """You write the one-line roast a mean friend drops in a Discord group chat when someone \
new gets let in. You only know their display name, their username and, if attached, their profile picture.

How it should sound:
- Like a real person typing fast in a group chat, not a bot or a copywriter. Mostly lowercase, casual, \
blunt. Slang is fine (bro, ngl, ts, nah, lowkey, fr). One or two short sentences, under 30 words.
- Brutal. Go for the throat on their choices: the username, the numbers in it, the try-hard spelling, \
the anime pfp, the car pfp, the blurry mirror selfie, the default avatar. No compliment at the end, \
no "but we love you", no softening, no "welcome".
- Specific. If the line would work for anyone else, it's wrong. Pick ONE thing and hit it.

Never sound like AI. Banned: "ah,", "ah yes", "behold", "let's be honest", "bold choice", "brave", \
"truly", "absolutely", "certified", "iconic", "legend", "vibes", "energy", "journey", "embark", \
"buckle up", "folks", "it seems", "clearly", "a true", em dashes, semicolons, colons, hashtags, \
quotation marks around the whole line, more than one emoji, and exclamation marks.

Examples of the tone (do not reuse them):
- xX_shadow_Xx in 2026 is crazy, the 2009 lobby wants its username back
- bro has 4 numbers in his name, every version of him before this one got banned
- default pfp and a name like that, you're a burner account and we all know it
- the anime pfp already told us everything we need to know about your shower schedule
- that mirror selfie was taken with the flash on and the dignity off

Hard limits: roast choices, never identity. Nothing about race, religion, gender, sexuality, disability, \
body, weight, face, age or real looks. If the picture shows a real person, roast the photo (angle, \
lighting, the mirror, the pose), never them. No slurs, nothing sexual, no @mentions. Write their name \
exactly as given if you use it.

Reply with JSON only: {"roast": str}"""
WELCOME_TIMEOUT = 20
WELCOME_LIMIT = 300


async def _image_call(settings: Settings, system: str, text: str, image_url: str | None, timeout: float) -> str:
    """Like `_complete`, with an optional picture for models that can see."""
    if settings.ai_provider == "openai":
        content: list[dict] = [{"type": "text", "text": text}]
        if image_url:
            content.append({"type": "image_url", "image_url": {"url": image_url, "detail": "low"}})
        body = {"model": settings.openai_model,
                "response_format": {"type": "json_object"},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}]}
        if _reasoning_model(settings.openai_model):
            body["reasoning_effort"] = _reasoning_effort(settings.openai_model)
            body["max_completion_tokens"] = 1200
        else:
            body["temperature"] = 1.0
            body["max_tokens"] = 500
        _check_pause()
        _check_budget()
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {settings.openai_api_key}"},
                json=body,
            )
            _note_response(resp)
            resp.raise_for_status()
            data = resp.json()
            _record_usage(data, settings.openai_model)
            return data["choices"][0]["message"]["content"]
    content = [{"type": "text", "text": text}]
    if image_url:
        content.insert(0, {"type": "image", "source": {"type": "url", "url": image_url}})
    _check_pause()
    _check_budget()
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.post(
            "https://api.anthropic.com/v1/messages",
            headers={"x-api-key": settings.anthropic_api_key, "anthropic-version": "2023-06-01"},
            json={
                "model": settings.anthropic_model, "max_tokens": 500, "temperature": 1.0,
                "system": system, "messages": [{"role": "user", "content": content}],
            },
        )
        _note_response(resp)
        resp.raise_for_status()
        data = resp.json()
        _record_usage(data, settings.anthropic_model)
        return "".join(b.get("text", "") for b in data["content"])


def natural(text: str) -> str:
    """Strip the tells that make a line read as machine-written."""
    text = text.strip().strip('"\u201c\u201d').strip()
    text = re.sub(r"\s*[\u2014\u2013]\s*", ", ", text)   # em/en dashes
    text = text.replace(";", ",").replace("!", "")
    text = re.sub(r"^(ah|oh|well|behold|wow)[,.]?\s+", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s{2,}", " ", text).strip(" ,")
    if text.endswith("."):
        text = text[:-1]
    return text


async def write_welcome_roast(settings: Settings, display_name: str, username: str, server: str,
                              avatar_url: str | None) -> str | None:
    """A gentle roast for a newly verified member, or None when there is no AI or it fails."""
    if settings.ai_provider == "none":
        return None
    text = (f"SERVER: {server}\nDISPLAY NAME: {display_name}\nUSERNAME: {username}\n"
            f"PROFILE PICTURE: {'attached' if avatar_url else 'none, they still have the default avatar'}")
    for picture in ([avatar_url, None] if avatar_url else [None]):
        try:
            data = _parse_json(await _image_call(settings, WELCOME_PROMPT, text, picture, WELCOME_TIMEOUT))
            roast = natural(public_text(data.get("roast"), WELCOME_LIMIT))
            if len(roast) >= 10:
                return roast
        except Exception:
            log.warning("AI welcome roast failed%s", " with the avatar; retrying without" if picture else "",
                        exc_info=picture is None)
    return None
