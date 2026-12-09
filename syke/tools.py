"""Everyday tools: unit converter, weather and translation. No AI calls.

    convert 5 km to miles · convert 100 F to C · convert 2.5 kg in lb · convert 1 GB to MB
    weather Vienna            now + the next 3 days (Open-Meteo — free, no key)
    translate es hello there  · translate de>en Guten Morgen · reply to a message with `translate en`

Translation uses MyMemory's free API (about 5,000 characters a day per server IP; set SYKE_TRANSLATE_EMAIL to
raise it to ~50,000). Texts are capped at 500 characters.
"""

from __future__ import annotations

import contextlib
import logging
import os
import re

import discord
import httpx
from discord.ext import commands

from .moderation import WARN, embed

log = logging.getLogger("syke.tools")

TOOL_COLOUR = discord.Colour.from_str("#14B8A6")
UA = {"User-Agent": "SYKE-discord-bot/1.0"}


# --- unit conversion ---

CANON: dict[str, str] = {}          # any spelling → the short name shown in results


def _units(base: dict[str, float], aliases: dict[str, str]) -> dict[str, float]:
    out = dict(base)
    for unit in base:
        CANON[unit] = unit
    for alias, unit in aliases.items():
        out[alias] = base[unit]
        CANON[alias] = unit
    return out


LENGTH = _units({"mm": 0.001, "cm": 0.01, "m": 1.0, "km": 1000.0, "in": 0.0254, "ft": 0.3048, "yd": 0.9144,
                 "mi": 1609.344, "nmi": 1852.0},
                {"millimetre": "mm", "millimeter": "mm", "millimetres": "mm", "millimeters": "mm",
                 "centimetre": "cm", "centimeter": "cm", "centimetres": "cm", "centimeters": "cm",
                 "metre": "m", "meter": "m", "metres": "m", "meters": "m",
                 "kilometre": "km", "kilometer": "km", "kilometres": "km", "kilometers": "km", "kms": "km",
                 "inch": "in", "inches": "in", '"': "in", "foot": "ft", "feet": "ft", "'": "ft",
                 "yard": "yd", "yards": "yd", "mile": "mi", "miles": "mi", "nauticalmile": "nmi",
                 "nauticalmiles": "nmi"})
MASS = _units({"mg": 1e-6, "g": 0.001, "kg": 1.0, "t": 1000.0, "oz": 0.028349523125, "lb": 0.45359237,
               "st": 6.35029318},
              {"milligram": "mg", "milligrams": "mg", "gram": "g", "grams": "g", "kilogram": "kg", "kilograms": "kg",
               "kilo": "kg", "kilos": "kg", "kgs": "kg", "tonne": "t", "tonnes": "t", "ton": "t", "tons": "t",
               "ounce": "oz", "ounces": "oz", "pound": "lb", "pounds": "lb", "lbs": "lb", "stone": "st",
               "stones": "st"})
VOLUME = _units({"ml": 0.001, "cl": 0.01, "dl": 0.1, "l": 1.0, "m3": 1000.0, "tsp": 0.00492892159375,
                 "tbsp": 0.01478676478125, "floz": 0.0295735295625, "cup": 0.2365882365, "pt": 0.473176473,
                 "qt": 0.946352946, "gal": 3.785411784, "ukgal": 4.54609},
                {"millilitre": "ml", "milliliter": "ml", "millilitres": "ml", "milliliters": "ml",
                 "litre": "l", "liter": "l", "litres": "l", "liters": "l", "teaspoon": "tsp", "teaspoons": "tsp",
                 "tablespoon": "tbsp", "tablespoons": "tbsp", "fluidounce": "floz", "fluidounces": "floz",
                 "cups": "cup", "pint": "pt", "pints": "pt", "quart": "qt", "quarts": "qt", "gallon": "gal",
                 "gallons": "gal", "imperialgallon": "ukgal", "cubicmetre": "m3", "cubicmeter": "m3"})
SPEED = _units({"m/s": 1.0, "km/h": 1 / 3.6, "mph": 0.44704, "kn": 1852 / 3600, "ft/s": 0.3048},
               {"kmh": "km/h", "kph": "km/h", "kmph": "km/h", "knot": "kn", "knots": "kn", "mps": "m/s",
                "fps": "ft/s"})
AREA = _units({"cm2": 1e-4, "m2": 1.0, "km2": 1e6, "ha": 1e4, "acre": 4046.8564224, "ft2": 0.09290304,
               "mi2": 2589988.110336},
              {"sqm": "m2", "sqft": "ft2", "sqkm": "km2", "sqmi": "mi2", "hectare": "ha", "hectares": "ha",
               "acres": "acre", "squaremetre": "m2", "squaremeter": "m2", "squarefeet": "ft2", "squarefoot": "ft2"})
DATA = _units({"bit": 0.125, "byte": 1.0, "kb": 1e3, "mb": 1e6, "gb": 1e9, "tb": 1e12, "kib": 1024.0,
               "mib": 1024.0 ** 2, "gib": 1024.0 ** 3, "tib": 1024.0 ** 4},
              {"bits": "bit", "bytes": "byte", "kilobyte": "kb", "kilobytes": "kb", "megabyte": "mb",
               "megabytes": "mb", "gigabyte": "gb", "gigabytes": "gb", "terabyte": "tb", "terabytes": "tb"})
TIME = _units({"ms": 0.001, "s": 1.0, "min": 60.0, "h": 3600.0, "day": 86400.0, "week": 604800.0,
               "month": 2629800.0, "year": 31557600.0},
              {"millisecond": "ms", "milliseconds": "ms", "sec": "s", "secs": "s", "second": "s", "seconds": "s",
               "mins": "min", "minute": "min", "minutes": "min", "hr": "h", "hrs": "h", "hour": "h", "hours": "h",
               "d": "day", "days": "day", "wk": "week", "weeks": "week", "months": "month", "yr": "year",
               "years": "year"})
GROUPS = {"length": LENGTH, "mass": MASS, "volume": VOLUME, "speed": SPEED, "area": AREA, "data": DATA,
          "time": TIME}
TEMPS = {"c": "c", "celsius": "c", "centigrade": "c", "f": "f", "fahrenheit": "f", "k": "k", "kelvin": "k"}
TEMP_LABEL = {"c": "°C", "f": "°F", "k": "K"}
_CONVERT = re.compile(r"^\s*(-?[\d.,]*\d(?:e-?\d+)?)\s*(.+?)\s+(?:to|in|into|as|->|=)\s+(.+?)\s*$", re.I)


class ConvertError(ValueError):
    pass


def norm_unit(text: str) -> str:
    t = text.strip().lower().replace("°", "").replace("²", "2").replace("³", "3").replace("^2", "2")
    t = re.sub(r"^(square|sq)\s+", "sq", t)
    t = re.sub(r"\s+", "", t)
    return {"fl.oz": "floz", "fl": "floz", "flozs": "floz", "km/hr": "km/h", "mi/h": "mph", "b": "byte"}.get(t, t)


def _temp(value: float, a: str, b: str) -> float:
    c = value if a == "c" else (value - 32) * 5 / 9 if a == "f" else value - 273.15
    if c < -273.15 - 1e-9:
        raise ConvertError("That's below absolute zero.")
    return c if b == "c" else c * 9 / 5 + 32 if b == "f" else c + 273.15


def convert(text: str) -> tuple[float, str, float, str]:
    """'5 km to miles' → (5.0, 'km', 3.106…, 'mi'). Raises ConvertError."""
    m = _CONVERT.match(text or "")
    if not m:
        raise ConvertError("Write it like `convert 5 km to miles`.")
    try:
        value = float(m.group(1).replace(",", ""))
    except ValueError:
        raise ConvertError("That number doesn't look right.") from None
    src, dst = norm_unit(m.group(2)), norm_unit(m.group(3))
    if src in TEMPS and dst in TEMPS:
        a, b = TEMPS[src], TEMPS[dst]
        return value, TEMP_LABEL[a], _temp(value, a, b), TEMP_LABEL[b]
    for table in GROUPS.values():
        if src in table and dst in table:
            return value, _show(CANON[src]), value * table[src] / table[dst], _show(CANON[dst])
    known = set(TEMPS) | set(CANON)
    if src not in known:
        raise ConvertError(f"SYKE doesn't know `{m.group(2)}` as a unit.")
    if dst not in known:
        raise ConvertError(f"SYKE doesn't know `{m.group(3)}` as a unit.")
    raise ConvertError("Those units measure different things.")


SHOW = {"kb": "KB", "mb": "MB", "gb": "GB", "tb": "TB", "kib": "KiB", "mib": "MiB", "gib": "GiB", "tib": "TiB",
        "byte": "bytes", "bit": "bits", "m2": "m²", "cm2": "cm²", "km2": "km²", "ft2": "ft²", "mi2": "mi²",
        "m3": "m³", "floz": "fl oz", "ukgal": "UK gal", "cup": "cups"}


def _show(unit: str) -> str:
    return SHOW.get(unit, unit)


def nice(value: float) -> str:
    if value == 0:
        return "0"
    if abs(value) >= 1e12 or abs(value) < 1e-4:
        return f"{value:.4e}"
    text = f"{value:,.6f}".rstrip("0").rstrip(".")
    return text if text not in ("-0", "") else "0"


# --- weather ---

GEOCODE = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST = "https://api.open-meteo.com/v1/forecast"
WMO = {0: ("Clear", "☀️"), 1: ("Mainly clear", "🌤️"), 2: ("Partly cloudy", "⛅"), 3: ("Overcast", "☁️"),
       45: ("Fog", "🌫️"), 48: ("Icy fog", "🌫️"), 51: ("Light drizzle", "🌦️"), 53: ("Drizzle", "🌦️"),
       55: ("Heavy drizzle", "🌧️"), 56: ("Freezing drizzle", "🌧️"), 57: ("Freezing drizzle", "🌧️"),
       61: ("Light rain", "🌦️"), 63: ("Rain", "🌧️"), 65: ("Heavy rain", "🌧️"), 66: ("Freezing rain", "🌧️"),
       67: ("Freezing rain", "🌧️"), 71: ("Light snow", "🌨️"), 73: ("Snow", "🌨️"), 75: ("Heavy snow", "❄️"),
       77: ("Snow grains", "🌨️"), 80: ("Rain showers", "🌦️"), 81: ("Rain showers", "🌧️"),
       82: ("Violent showers", "⛈️"), 85: ("Snow showers", "🌨️"), 86: ("Heavy snow showers", "❄️"),
       95: ("Thunderstorm", "⛈️"), 96: ("Thunderstorm with hail", "⛈️"), 99: ("Thunderstorm with hail", "⛈️")}


def describe(code) -> tuple[str, str]:
    return WMO.get(int(code or 0), ("Unknown", "🌡️"))


def c_and_f(c: float) -> str:
    return f"{round(c)}°C / {round(c * 9 / 5 + 32)}°F"


# --- translation ---

TRANSLATE_API = "https://api.mymemory.translated.net/get"
LANGS = {"english": "en", "spanish": "es", "french": "fr", "german": "de", "italian": "it", "portuguese": "pt",
         "dutch": "nl", "russian": "ru", "ukrainian": "uk", "polish": "pl", "czech": "cs", "slovak": "sk",
         "hungarian": "hu", "romanian": "ro", "bulgarian": "bg", "serbian": "sr", "croatian": "hr",
         "slovenian": "sl", "bosnian": "bs", "greek": "el", "turkish": "tr", "arabic": "ar", "hebrew": "he",
         "persian": "fa", "farsi": "fa", "hindi": "hi", "bengali": "bn", "urdu": "ur", "punjabi": "pa",
         "tamil": "ta", "chinese": "zh-CN", "mandarin": "zh-CN", "cantonese": "zh-TW", "japanese": "ja",
         "korean": "ko", "vietnamese": "vi", "thai": "th", "indonesian": "id", "malay": "ms", "filipino": "tl",
         "tagalog": "tl", "swedish": "sv", "norwegian": "no", "danish": "da", "finnish": "fi", "icelandic": "is",
         "estonian": "et", "latvian": "lv", "lithuanian": "lt", "irish": "ga", "welsh": "cy", "albanian": "sq",
         "swahili": "sw", "afrikaans": "af", "latin": "la", "catalan": "ca", "basque": "eu", "georgian": "ka",
         "armenian": "hy", "kazakh": "kk", "somali": "so", "amharic": "am", "zulu": "zu"}
CODES = set(LANGS.values()) | {"zh", "pt-br", "en-gb", "en-us"}
CODE_NAMES = {v: k.capitalize() for k, v in reversed(list(LANGS.items()))}
MAX_TRANSLATE = 500


def lang_code(word: str) -> str | None:
    w = (word or "").strip().lower()
    if w in LANGS:
        return LANGS[w]
    if w in CODES:
        return "zh-CN" if w == "zh" else w
    return None


def parse_langs(first: str) -> tuple[str | None, str | None]:
    """'es' → (None, 'es'); 'de>en' / 'de:en' / 'de-en' → ('de', 'en'). (None, None) if it isn't a language."""
    for sep in (">", ":", "->", "→"):
        if sep in first:
            a, _, b = first.partition(sep)
            return lang_code(a), lang_code(b)
    return None, lang_code(first)


class Tools(commands.Cog, name="Tools"):
    def __init__(self, bot) -> None:
        self.bot = bot
        self._http: httpx.AsyncClient | None = None

    async def cog_unload(self) -> None:
        if self._http is not None:
            await self._http.aclose()

    def _client(self) -> httpx.AsyncClient:
        if self._http is None:
            self._http = httpx.AsyncClient(timeout=10, headers=UA)
        return self._http

    @commands.command(name="convert", aliases=["conversion", "units", "unit"],
                      help="Convert units: convert 5 km to miles · 100 F to C · 2 kg in lb")
    async def convert_cmd(self, ctx: commands.Context, *, text: str) -> None:
        try:
            value, a, result, b = convert(text)
        except ConvertError as err:
            await ctx.reply(embed=embed("Can't convert that", f"{err}\nExamples: `5 km to miles`, `100 F to C`, "
                                        "`2.5 kg in lb`, `3 cups to ml`, `1 GB to MB`, `90 km/h to mph`.", WARN))
            return
        await ctx.reply(embed=embed("📐 Convert", f"**{nice(value)} {a}** = **{nice(result)} {b}**", TOOL_COLOUR))

    @commands.command(name="weather", aliases=["forecast", "wttr"], help="Weather now and for 3 days: weather Vienna")
    @commands.cooldown(1, 4, commands.BucketType.user)
    async def weather(self, ctx: commands.Context, *, place: str) -> None:
        try:
            geo = await self._client().get(GEOCODE, params={"name": place[:100], "count": 1, "language": "en",
                                                            "format": "json"})
            hits = geo.json().get("results") or []
            if not hits:
                await ctx.reply(embed=embed("Place not found", "Try a city name, like `weather Vienna`.", WARN))
                return
            spot = hits[0]
            fc = await self._client().get(FORECAST, params={
                "latitude": spot["latitude"], "longitude": spot["longitude"], "timezone": "auto", "forecast_days": 3,
                "current": "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m,"
                           "precipitation",
                "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max"})
            data = fc.json()
        except (httpx.HTTPError, ValueError, KeyError):
            await ctx.reply(embed=embed("Weather is unavailable", "Couldn't reach the weather service — try again "
                                        "soon.", WARN))
            return
        now = data.get("current") or {}
        text, icon = describe(now.get("weather_code"))
        where = ", ".join(x for x in (spot.get("name"), spot.get("admin1"), spot.get("country")) if x)
        wind = now.get("wind_speed_10m", 0) or 0
        card = discord.Embed(title=f"{icon} {where}", colour=TOOL_COLOUR,
                             description=f"**{c_and_f(now.get('temperature_2m', 0))}** · {text}\n"
                                         f"Feels like {c_and_f(now.get('apparent_temperature', 0))} · "
                                         f"Humidity {now.get('relative_humidity_2m', '?')}% · "
                                         f"Wind {round(wind)} km/h ({round(wind * 0.621371)} mph)")
        daily = data.get("daily") or {}
        for i, day in enumerate((daily.get("time") or [])[:3]):
            dtext, dicon = describe(daily["weather_code"][i])
            label = "Today" if i == 0 else "Tomorrow" if i == 1 else day
            rain = (daily.get("precipitation_probability_max") or [None] * 3)[i]
            card.add_field(name=f"{dicon} {label}", value=f"{round(daily['temperature_2m_max'][i])}° / "
                           f"{round(daily['temperature_2m_min'][i])}°C\n{dtext}"
                           + (f"\n💧 {rain}%" if rain is not None else ""), inline=True)
        card.set_footer(text="Open-Meteo")
        await ctx.reply(embed=card)

    @commands.command(name="translate", aliases=["tr", "tl", "translation"],
                      help="Translate: translate es hello · translate de>en Guten Morgen · reply with translate en")
    @commands.cooldown(1, 4, commands.BucketType.user)
    async def translate(self, ctx: commands.Context, langs: str, *, text: str = "") -> None:
        source, target = parse_langs(langs)
        if target is None:
            await ctx.reply(embed=embed("Which language?", "Start with the language to translate into: `translate es "
                                        "hello`, `translate japanese good morning`, or `translate de>en Hallo`.", WARN))
            return
        if not text:
            ref = getattr(getattr(ctx.message, "reference", None), "resolved", None)
            text = getattr(ref, "content", "") or ""
        text = text.strip()
        if not text:
            await ctx.reply(embed=embed("Translate what?", "Add the text, or reply to a message with "
                                        f"`translate {langs}`.", WARN))
            return
        text = text[:MAX_TRANSLATE]
        params = {"q": text, "langpair": f"{source or 'autodetect'}|{target}"}
        email = os.getenv("SYKE_TRANSLATE_EMAIL", "").strip()
        if email:
            params["de"] = email
        result = None
        with contextlib.suppress(httpx.HTTPError, ValueError, KeyError):
            data = (await self._client().get(TRANSLATE_API, params=params)).json()
            if int(data.get("responseStatus", 0)) == 200:
                result = data["responseData"]["translatedText"]
            elif "USED ALL AVAILABLE FREE TRANSLATIONS" in str(data.get("responseDetails", "")).upper():
                await ctx.reply(embed=embed("Translation limit reached", "The free translation service's daily "
                                            "limit is used up — it resets tomorrow.", WARN))
                return
        if not result or result.upper().startswith("MYMEMORY WARNING"):
            await ctx.reply(embed=embed("Couldn't translate", "The translation service didn't answer — try again "
                                        "soon, or name the source language: `translate de>en …`.", WARN))
            return
        card = discord.Embed(colour=TOOL_COLOUR, description=discord.utils.escape_mentions(result)[:4000])
        card.set_author(name=f"{CODE_NAMES.get(source, source or 'Auto').capitalize() if source else 'Auto-detected'}"
                             f" → {CODE_NAMES.get(target, target)}")
        card.set_footer(text="MyMemory translation")
        await ctx.reply(embed=card, allowed_mentions=discord.AllowedMentions.none())
