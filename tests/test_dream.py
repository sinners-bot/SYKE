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
