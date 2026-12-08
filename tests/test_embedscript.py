"""Embed scripts."""

import types
from datetime import datetime, timezone

from syke.embedscript import build_vars, fill, is_script, parse_colour, render


def _member(name="Ada"):
    return types.SimpleNamespace(
        id=7, name="ada", display_name=name, mention="<@7>", created_at=datetime(2020, 1, 1, tzinfo=timezone.utc),
        joined_at=datetime(2024, 1, 1, tzinfo=timezone.utc),
        display_avatar=types.SimpleNamespace(url="https://cdn.discordapp.com/a.png"),
        guild=types.SimpleNamespace(id=1, name="Test", member_count=1234, icon=None, premium_subscription_count=3,
                                    premium_tier=1))


def test_plain_text_and_variables():
    v = build_vars(_member())
    out = render("hi {user.mention} welcome to {guild.name} (#{guild.count}) {unknown}", v)
    assert out.content == "hi <@7> welcome to Test (#1,234) {unknown}" and out.embed is None
    assert fill("{mention} {name} {server} {count}", v) == "<@7> Ada Test 1,234"     # old SYKE placeholders


def test_colours():
    assert parse_colour("#8b5cf6") == 0x8B5CF6 and parse_colour("f0a") == 0xFF00AA
    assert parse_colour("purple") == 0x8B5CF6 and parse_colour("nope") is None


async def test_full_script():
    script = ("{embed}$v{title: Welcome {user.display_name}}$v{description: You're #{guild.count}}"
              "$v{color: #22c55e}$v{author: {guild.name} && https://cdn.discordapp.com/i.png}"
              "$v{footer: read the rules && https://cdn.discordapp.com/f.png}$v{thumbnail: {user.avatar}}"
              "$v{image: https://cdn.discordapp.com/big.gif}$v{field: Joined && {user.joined_at} && inline}"
              "$v{field: Second && two}$v{timestamp}$v{content: Hey {user.mention}}"
              "$v{button: Rules && https://discord.com/rules}$v{button: bad && javascript:alert(1)}")
    assert is_script(script)
    out = render(script, build_vars(_member()))
    e = out.embed
    assert e.title == "Welcome Ada" and e.description == "You're #1,234" and e.colour.value == 0x22C55E
    assert e.author.name == "Test" and e.footer.text == "read the rules" and e.thumbnail.url.endswith("a.png")
    assert e.image.url.endswith("big.gif") and e.fields[0].inline and not e.fields[1].inline
    assert e.timestamp is not None and out.content == "Hey <@7>"
    assert [b.url for b in out.view.children] == ["https://discord.com/rules"]     # non-http button dropped


def test_member_names_cannot_inject_sections():
    evil = _member(name="x}$v{image: https://evil.example/x.png}$v{title: OWNED && x")
    out = render("{embed}$v{title: Hi {user.display_name}}$v{description: ok}", build_vars(evil))
    assert out.embed.image.url is None and out.embed.title.startswith("Hi x}$v{image")


def test_limits_are_enforced():
    out = render("{embed}$v{title: " + "t" * 400 + "}$v{description: " + "d" * 5000 + "}", {})
    assert len(out.embed.title) == 256 and len(out.embed) <= 6000
    assert render("{embed}$v{color: #ffffff}", {}).embed is None          # nothing visible → no embed
