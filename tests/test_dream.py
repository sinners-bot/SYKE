"""SYKE's dreams: surreal entries stitched from recent server life."""

import asyncio
import types

from syke import persona


def test_dream_cast_and_offline_dream_use_real_members():
    notes = {"top_talkers": "Ada, Bo", "sample": [("Ging", "yo"), ("Ada", "lol")],
             "songs": "Headphones On, Other", "events": []}
    cast = persona.dream_cast(notes)
    assert cast[:3] == ["Ada", "Bo", "Ging"] and "someone" not in cast
    text = persona.offline_dream(notes)
    assert "Ada" in text and "Headphones On" in text and "woke up" in text.lower()
    assert persona.dream_cast({"top_talkers": "", "sample": []}) == []


def test_maybe_dream_rolls_once_a_day():
    cfg = {}
    calls = []

    class Store:
        def get_config(self, gid, name):
            return dict(cfg)

        def update_config(self, gid, name, **fields):
            cfg.update(fields)

    import datetime
    cog = persona.Persona.__new__(persona.Persona)
    cog.bot = types.SimpleNamespace(storage=Store())

    async def fake_write(guild, day, announce=False):
        calls.append(announce)
    cog.write_dream = fake_write
    now = types.SimpleNamespace(date=lambda: datetime.date(2026, 12, 1))

    persona.DREAM_CHANCE = 1.0                       # force it to fire
    asyncio.run(cog.maybe_dream(guild=types.SimpleNamespace(id=1), now=now))
    assert calls == [True] and cfg["last_dream"] == "2026-12-01"
    asyncio.run(cog.maybe_dream(guild=types.SimpleNamespace(id=1), now=now))   # same day: no second dream
    assert calls == [True]


def test_day_recap_lists_what_happened():
    notes = {"top_talkers": "Ging, Ren", "newcomers": "NewGuy", "best": [("Ren", "bro what", 12)],
             "kind": "Ada", "rude": "", "broken": 'Bo ("mow the lawn")', "songs": "Headphones On", "messages": 247}
    recap = persona.day_recap(notes)
    assert "Most active: Ging, Ren" in recap and "First seen: NewGuy" in recap
    assert "Top moment: Ren" in recap and "12 reactions" in recap
    assert "Broken promises" in recap and "247 messages" in recap
    assert persona.day_recap({"messages": 0}) == ""


def test_diary_card_shows_the_on_the_record_log():
    import types
    cog = persona.Persona.__new__(persona.Persona)
    cog.mood_now = lambda gid: ("chaotic", 0, 0)
    notes = {"top_talkers": "Ging", "newcomers": "", "best": [("Ren", "lol", 5)], "kind": "", "rude": "",
             "broken": "", "songs": "", "messages": 10}
    card = cog.diary_card(types.SimpleNamespace(id=1), "2026-12-01", "Dear diary, today was a lot.", notes=notes)
    fields = {f.name: f.value for f in card.fields}
    assert "📜 On the record" in fields and "Top moment: Ren" in fields["📜 On the record"]
