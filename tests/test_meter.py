"""The rizz/menace/simp meter: scores a member from their messages."""

import types

from syke import ai
from syke.bot import SykeCommands


def test_offline_meter_is_stable_and_reacts_to_signals():
    flirty = ["HEY 👀 rizz check", "love you queen 🥰❤️", "so pookie 😏", "dm me 😈", "lmao 💀 bruh"]
    dry = ["ok", "sure", "maybe", "fine", "no"]
    a = ai.offline_meter("Ada", flirty, seed=42)
    b = ai.offline_meter("Bo", dry, seed=42)
    assert all(0 <= a[k] <= 100 for k in ai.METER_STATS) and "verdict" in a
    assert a == ai.offline_meter("Ada", flirty, seed=42)        # deterministic
    assert a["rizz"] > b["rizz"] and a["simp"] > b["simp"]      # signals move the needle


async def test_rate_meter_returns_none_without_ai():
    settings = types.SimpleNamespace(ai_provider="none")
    assert await ai.rate_meter(settings, "Ada", ["hi", "there"]) is None


def test_meter_card_shows_every_stat_and_verdict():
    bot = types.SimpleNamespace()
    cog = SykeCommands.__new__(SykeCommands)
    cog.bot = bot
    target = types.SimpleNamespace(display_name="Ada",
                                   display_avatar=types.SimpleNamespace(url="https://cdn/a.png"))
    scored = {"rizz": 80, "menace": 20, "simp": 70, "clown": 55, "aura": 60, "verdict": "chronically online, affectionately"}
    card = cog._meter_card(target, scored)
    body = card.description
    for label in ("Rizz", "Menace", "Simp", "Clown", "Aura"):
        assert label in body
    assert "80" in body and "chronically online" in body
    assert "Ada" in card.title
