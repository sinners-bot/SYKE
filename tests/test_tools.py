"""convert, weather, translate (APIs mocked)."""

import types

import httpx
import pytest

from syke.tools import ConvertError, Tools, convert, lang_code, nice, parse_langs


@pytest.mark.parametrize("text,result,unit", [
    ("5 km to miles", 3.106856, "mi"), ("100 F to C", 37.777778, "°C"), ("-40 c to f", -40, "°F"),
    ("0 K to C", -273.15, "°C"), ("2.5 kg in lb", 5.511557, "lb"), ("3 cups to ml", 709.764709, "ml"),
    ("1 GB to MB", 1000, "MB"), ("1 GiB to MiB", 1024, "MiB"), ("90 km/h to mph", 55.923407, "mph"),
    ("10 sq ft to m2", 0.92903, "m²"), ("1 day in hours", 24, "h"), ("1,000 m to km", 1, "km"),
    ("12 inches to cm", 30.48, "cm"), ("1 stone to kg", 6.350293, "kg"),
])
def test_convert(text, result, unit):
    _, _, value, shown = convert(text)
    assert value == pytest.approx(result, rel=1e-5) and shown == unit


@pytest.mark.parametrize("text,msg", [("5 kg to km", "different things"), ("5 zorbs to m", "zorbs"),
                                      ("five km to m", "Write it like"), ("-500 C to K", "absolute zero")])
def test_convert_errors(text, msg):
    with pytest.raises(ConvertError, match=msg):
        convert(text)


def test_nice_numbers():
    assert nice(1000) == "1,000" and nice(0.5) == "0.5" and nice(1e-7) == "1.0000e-07" and nice(0) == "0"


def test_language_parsing():
    assert parse_langs("es") == (None, "es") and parse_langs("japanese") == (None, "ja")
    assert parse_langs("de>en") == ("de", "en") and parse_langs("chinese") == (None, "zh-CN")
    assert parse_langs("hello") == (None, None) and lang_code("PT") == "pt"


def handler(request: httpx.Request) -> httpx.Response:
    host, q = request.url.host, dict(request.url.params)
    if host == "geocoding-api.open-meteo.com":
        if q["name"] == "Nowhere":
            return httpx.Response(200, json={"generationtime_ms": 0.1})
        return httpx.Response(200, json={"results": [{"name": "Vienna", "admin1": "Vienna", "country": "Austria",
                                                      "latitude": 48.2, "longitude": 16.37}]})
    if host == "api.open-meteo.com":
        return httpx.Response(200, json={
            "current": {"temperature_2m": 3.4, "apparent_temperature": -0.6, "relative_humidity_2m": 81,
                        "weather_code": 3, "wind_speed_10m": 14.0},
            "daily": {"time": ["2026-12-09", "2026-12-10", "2026-12-11"], "weather_code": [3, 71, 0],
                      "temperature_2m_max": [4.1, 1.0, 2.2], "temperature_2m_min": [-1.0, -3.2, -4.0],
                      "precipitation_probability_max": [10, 80, 0]}})
    if host == "api.mymemory.translated.net":
        if q["q"] == "limit":
            return httpx.Response(200, json={"responseStatus": 429, "responseDetails":
                                             "MYMEMORY WARNING: YOU USED ALL AVAILABLE FREE TRANSLATIONS FOR TODAY"})
        assert q["langpair"] in ("autodetect|es", "de|en")
        out = {"hello": "hola", "Guten Morgen": "Good morning"}[q["q"]]
        return httpx.Response(200, json={"responseStatus": 200, "responseData": {"translatedText": out}})
    return httpx.Response(404)


def _setup():
    cog = Tools(types.SimpleNamespace())
    cog._http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    replies = []

    async def reply(*a, **kw):
        replies.append(kw.get("embed"))
    ctx = types.SimpleNamespace(reply=reply, message=types.SimpleNamespace(reference=None))
    return cog, ctx, replies


async def test_weather():
    cog, ctx, replies = _setup()
    await cog.weather.callback(cog, ctx, place="Vienna")
    card = replies[-1]
    assert card.title == "☁️ Vienna, Vienna, Austria" and card.description.startswith("**3°C / 38°F** · Overcast")
    assert [f.name for f in card.fields] == ["☁️ Today", "🌨️ Tomorrow", "☀️ 2026-12-11"]
    assert "💧 80%" in card.fields[1].value
    await cog.weather.callback(cog, ctx, place="Nowhere")
    assert "not found" in replies[-1].title


async def test_translate():
    cog, ctx, replies = _setup()
    await cog.translate.callback(cog, ctx, "es", text="hello")
    assert replies[-1].description == "hola" and replies[-1].author.name == "Auto-detected → Spanish"
    await cog.translate.callback(cog, ctx, "de>en", text="Guten Morgen")
    assert replies[-1].description == "Good morning" and replies[-1].author.name == "German → English"
    await cog.translate.callback(cog, ctx, "es", text="limit")
    assert "limit reached" in replies[-1].title
    await cog.translate.callback(cog, ctx, "klingonish", text="x")
    assert "Which language" in replies[-1].title


async def test_translate_a_replied_message():
    cog, ctx, replies = _setup()
    ctx.message = types.SimpleNamespace(reference=types.SimpleNamespace(resolved=types.SimpleNamespace(content="hello")))
    await cog.translate.callback(cog, ctx, "spanish")
    assert replies[-1].description == "hola"
