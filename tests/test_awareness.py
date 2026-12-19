"""SYKE notices the moment (time, voice, music, what just happened) and people's habits."""

import asyncio
import tempfile
import time
import types
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import discord
import pytest

from syke import ai, awareness as aw
from syke.storage import Storage
from syke.yap import Turn

NS = types.SimpleNamespace
UTC = ZoneInfo("UTC")


@pytest.fixture(autouse=True)
def _clean():
    aw._MOMENTS.clear()
    aw._HABITS.clear()
    yield
    aw._MOMENTS.clear()
    aw._HABITS.clear()


def member(uid, name, **voice):
    return NS(id=uid, display_name=name, name=name.lower(), bot=False, voice=NS(**voice) if voice else None)


def world(now):
    st = Storage(tempfile.mktemp(suffix=".db"))
    ada, bo, cy = member(1, "Ada", self_stream=True), member(2, "Bo", self_mute=True), member(3, "Cy")
    people = {m.id: m for m in (ada, bo, cy)}
    guild = NS(id=42, name="Chill Guys", member_count=812, get_member=people.get,
               me=NS(joined_at=datetime.fromtimestamp(now - 30 * 86400, timezone.utc)),
               voice_channels=[NS(name="Gaming", members=[ada, bo]), NS(name="Empty", members=[])])
    track = NS(label="The Weeknd - Blinding Lights", requester=3)
    music = NS(players={42: NS(current=track, queue=[1, 2])})
    bot = NS(storage=st, tz_for=lambda gid: UTC, get_cog=lambda name: music if name == "Music" else None,
             get_guild=lambda gid: guild if gid == 42 else None)
    return bot, guild, st


def test_calendar_knows_the_time_the_day_and_whats_coming():
    line = aw.calendar_line(datetime(2026, 12, 19, 2, 17, tzinfo=UTC))
    assert line.startswith("Saturday 19 Dec, 02:17 — the middle of the night") and "weekend" in line
    assert "Christmas in 6 days" in line
    assert "today is Christmas Eve" in aw.calendar_line(datetime(2026, 12, 24, 20, 0, tzinfo=UTC))
    assert "Monday morning" in aw.calendar_line(datetime(2026, 3, 2, 9, 0, tzinfo=UTC))


def test_right_now_sees_voice_music_moments_birthdays_and_yesterday():
    now = datetime(2026, 12, 19, 2, 17, tzinfo=UTC).timestamp()
    bot, guild, st = world(now)
    st.update_config(42, "birthdays", people={"2": [12, 19]})
    st._write("INSERT INTO persona_diary (guild_id, day, text, written) VALUES (?, ?, ?, ?)",
              (42, "2026-12-18", "Bo lost 40k at roulette and blamed me.", now - 9 * 3600))
    aw._MOMENTS[42].append((now - 30, "Dee just joined the server"))
    aw._MOMENTS[42].appendleft((now - 6 * 3600, "something old"))                  # too old to matter
    block = aw.right_now(bot, guild, None, [now - 4 * 3600, now], now=now)
    assert "Saturday 19 Dec, 02:17" in block and "Chill Guys, 812 members, you've been here 30 days" in block
    assert "🔊 Gaming: Ada (streaming), Bo (muted)" in block
    assert 'You\'re playing "The Weeknd - Blinding Lights" in voice, picked by Cy (2 more queued)' in block
    assert "🎂 Birthday today: Bo" in block and "Dee just joined the server (just now)" in block
    assert "something old" not in block and "chat was dead for 4 hours before this" in block
    assert "Yesterday, from your diary: Bo lost 40k at roulette" in block
    assert aw.right_now(bot, None) == ""


def test_habits_from_stored_messages():
    now = datetime(2026, 12, 19, 14, 0, tzinfo=UTC).timestamp()
    bot, guild, st = world(now)
    rows, mid = [], 0
    for day in range(8, 28):                                  # weeks of 2am messages, mostly answering Bo
        for k in range(6):
            mid += 1
            at = datetime.fromtimestamp(now - day * 86400, UTC).replace(hour=2, minute=k).timestamp()
            rows.append((mid, 5, 1, f"msg {mid}", at, "Ada", 0, 0, 2 if k < 4 else 3))
    st.add_corpus(42, rows)
    line = aw.habits(bot, 42, 1, now)
    assert "night owl" in line and "it's an unusual time for them to be on" in line
    assert "much quieter than usual this week" in line and line.endswith("talks with Bo, Cy the most")
    assert aw.habits(bot, 42, 99, now) == ""                  # nobody we know


def test_the_cog_notices_joins_bans_boosts_and_timeouts():
    bot = NS()
    cog = aw.Awareness(bot)
    guild = NS(id=42)
    asyncio.run(cog.on_member_join(NS(guild=guild, bot=False, display_name="Dee")))
    asyncio.run(cog.on_member_ban(guild, NS(display_name="Spammer")))
    before = NS(guild=guild, premium_since=None, timed_out_until=None, display_name="Ada")
    after = NS(guild=guild, premium_since=discord.utils.utcnow(),
               timed_out_until=discord.utils.utcnow() + __import__("datetime").timedelta(minutes=10),
               display_name="Ada")
    asyncio.run(cog.on_member_update(before, after))
    said = [t for _, t in aw.recent(42)]
    assert said[:3] == ["Dee just joined the server", "Spammer got banned", "Ada boosted the server"]
    assert said[3].startswith("Ada got timed out (")


def test_the_reply_prompt_carries_right_now(monkeypatch):
    seen = {}

    async def fake_chat(settings, system, prompt, temperature=0.9, images=None):
        seen["system"], seen["prompt"] = system, prompt
        return '{"reply": "4am and you\'re still here? go to bed"}'
    monkeypatch.setattr(ai, "_call_chat", fake_chat)
    settings = NS(ai_provider="openai")
    out = asyncio.run(ai.compose_reply(settings, [(1.0, "lol same")], Turn("Ada", "who's still up"),
                                       full=True, now="- Saturday 19 Dec, 04:02 — the middle of the night"))
    assert "RIGHT NOW:\n- Saturday 19 Dec, 04:02" in seen["prompt"]
    assert "RIGHT NOW is what's going on around you" in seen["system"]
    assert out["reply"].startswith("4am")


def test_memory_has_habits_and_the_last_talk_with_others(tmp_path, monkeypatch):
    from dataclasses import replace
    from syke.bot import Syke
    from syke.config import load_settings
    bot = Syke(replace(load_settings(), db_path=str(tmp_path / "m.db"), ai_provider="none", web_enabled=False))
    now = time.time()
    bot.storage.add_memory(42, 2, "talk", "Bo: who's up → you: not you apparently", now=now - 7200)
    monkeypatch.setattr(aw, "habits", lambda b, gid, uid, n=None: "a night owl" if uid == 1 else "")
    text = bot.memory_text(42, NS(id=1, display_name="Ada", name="ada"),
                           [Turn("Bo", "lol", "", 2), Turn("Ada", "who's up", "", 1)])
    assert "Ada's habits: a night owl" in text
    assert "Last time you talked with Bo (2h ago): Bo: who's up → you: not you apparently" in text

