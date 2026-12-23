"""Last.fm: what people are listening to, their top artists, charts, and who in the server knows an artist.

    fm set <username>           link your Last.fm account   ·   fm unset
    fm [@user]                  now playing (or last played)
    fm topartists [period]      also toptracks, topalbums — period: 7d, 1m, 3m, 6m, 12m, all (default all)
    fm chart [period]           a 3×3 grid of your top albums
    whoknows [artist]           who here listens to an artist most (defaults to what you're playing)

Needs a free API key from https://www.last.fm/api/account/create, set as LASTFM_API_KEY. Whoknows ranks linked
people who've used an fm command in this server.
"""

from __future__ import annotations

import asyncio
import io
import logging
import time
from pathlib import Path

import discord
import httpx
from discord.ext import commands

from .moderation import BRAND, DANGER, WARN, embed

log = logging.getLogger("syke.lastfm")

API = "https://ws.audioscrobbler.com/2.0/"
LASTFM_RED = discord.Colour.from_str("#D51007")
PERIODS = {"7d": "7day", "week": "7day", "w": "7day", "7day": "7day",
           "1m": "1month", "month": "1month", "m": "1month", "30d": "1month",
           "3m": "3month", "quarter": "3month", "6m": "6month", "half": "6month",
           "12m": "12month", "1y": "12month", "year": "12month", "y": "12month",
           "all": "overall", "overall": "overall", "alltime": "overall", "lifetime": "overall"}
PERIOD_NAMES = {"7day": "last 7 days", "1month": "last month", "3month": "last 3 months", "6month": "last 6 months",
                "12month": "last year", "overall": "all time"}
PLACEHOLDER = "2a96cbd8b46e442fc41c2b86b821562f"       # Last.fm's grey star "no image"
WHOKNOWS_MAX = 50
CACHE_SECONDS = 30
FONTS = Path(__file__).parent / "assets" / "fonts"
TILE = 300


# Last.fm is switched off for now: the bot doesn't load this cog, so `fm` and `whoknows` don't exist and help
# leaves them out. Linked usernames stay saved. Set True to bring them back.
ENABLED = False


class LastFMError(Exception):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code


def image_url(images) -> str | None:
    for size in ("extralarge", "large", "medium"):
        for img in images or []:
            url = img.get("#text") or ""
            if img.get("size") == size and url and PLACEHOLDER not in url:
                return url
    return None


def parse_period(word: str | None) -> str | None:
    return PERIODS.get((word or "").lower().strip())


class LastFM(commands.Cog, name="Last.fm"):
    def __init__(self, bot) -> None:
        self.bot = bot
        self.storage = bot.storage
        self._http: httpx.AsyncClient | None = None
        self._cache: dict[tuple, tuple[float, dict]] = {}
        self._sem = asyncio.Semaphore(4)

    async def cog_unload(self) -> None:
        if self._http is not None:
            await self._http.aclose()

    @property
    def key(self) -> str:
        return getattr(getattr(self.bot, "settings", None), "lastfm_api_key", "") or ""

    def _client(self) -> httpx.AsyncClient:
        if self._http is None:
            self._http = httpx.AsyncClient(timeout=10, headers={"User-Agent": "SYKE-discord-bot"})
        return self._http

    async def call(self, method: str, **params) -> dict:
        cache_key = (method, tuple(sorted(params.items())))
        hit = self._cache.get(cache_key)
        if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
            return hit[1]
        async with self._sem:
            resp = await self._client().get(API, params={**params, "method": method, "api_key": self.key,
                                                          "format": "json"})
        try:
            data = resp.json()
        except ValueError:
            raise LastFMError(0, f"Last.fm sent something unreadable (HTTP {resp.status_code}).") from None
        if "error" in data:
            raise LastFMError(int(data["error"]), data.get("message", "Last.fm error"))
        self._cache[cache_key] = (time.monotonic(), data)
        if len(self._cache) > 500:
            self._cache.clear()
        return data

    # --- helpers ---

    async def _ready(self, ctx) -> bool:
        if not self.key:
            await ctx.reply(embed=embed("Last.fm isn't set up", "The bot owner needs to add a free Last.fm API key "
                                        "(LASTFM_API_KEY).", WARN))
            return False
        return True

    def _p(self, ctx) -> str:
        return self.bot.prefix_for(ctx.guild.id) if ctx.guild and hasattr(self.bot, "prefix_for") else "!"

    async def _user_for(self, ctx, member) -> str | None:
        target = member or ctx.author
        name = self.storage.lastfm_user(target.id)
        if name is None:
            if member is None:
                await ctx.reply(embed=embed("Link your Last.fm first", f"`{self._p(ctx)}fm set <your username>`",
                                            WARN))
            else:
                await ctx.reply(embed=embed("Not linked", f"{member.display_name} hasn't linked Last.fm.", WARN))
            return None
        if ctx.guild:
            self.storage.note_lastfm_member(ctx.guild.id, ctx.author.id)
        return name

    async def _fail(self, ctx, err: Exception) -> None:
        if isinstance(err, LastFMError) and err.code == 6:
            msg = "Last.fm doesn't know that user."
        elif isinstance(err, LastFMError) and err.code == 17:
            msg = "That profile's listening history is private on Last.fm."
        elif isinstance(err, LastFMError) and err.code == 29:
            msg = "Last.fm is rate-limiting SYKE — try again in a minute."
        elif isinstance(err, LastFMError):
            msg = str(err)
        else:
            msg = "Couldn't reach Last.fm right now."
        await ctx.reply(embed=embed("Last.fm", msg, DANGER))

    @staticmethod
    def _split(args: tuple[str, ...], ctx) -> tuple[str | None, object | None]:
        period, member = None, None
        for a in args:
            p = parse_period(a)
            if p:
                period = p
                continue
            if ctx.guild and a.startswith("<@"):
                uid = int("".join(ch for ch in a if ch.isdigit()) or 0)
                member = ctx.guild.get_member(uid)
        return period, member

    # --- commands ---

    @commands.group(name="fm", aliases=["lastfm", "lf"], invoke_without_command=True, case_insensitive=True,
                    help="Last.fm: what you're playing — fm set <username> first")
    async def fm(self, ctx: commands.Context, member: discord.Member | None = None) -> None:
        if not await self._ready(ctx):
            return
        username = await self._user_for(ctx, member)
        if username is None:
            return
        try:
            data = await self.call("user.getRecentTracks", user=username, limit=1, extended=0)
            tracks = data.get("recenttracks", {}).get("track") or []
            if isinstance(tracks, dict):
                tracks = [tracks]
            if not tracks:
                await ctx.reply(embed=embed("Nothing yet", f"**{username}** hasn't scrobbled anything.", WARN))
                return
            t = tracks[0]
            artist = t.get("artist", {}).get("#text", "")
            track, album = t.get("name", ""), t.get("album", {}).get("#text", "")
            playing = t.get("@attr", {}).get("nowplaying") == "true"
            plays = ""
            try:
                info = await self.call("track.getInfo", artist=artist, track=track, username=username)
                count = info.get("track", {}).get("userplaycount")
                if count is not None:
                    plays = f"{int(count):,} play{'s' if int(count) != 1 else ''}"
            except (LastFMError, httpx.HTTPError):
                pass
            total = await self.call("user.getInfo", user=username)
            scrobbles = int(total.get("user", {}).get("playcount", 0) or 0)
        except (LastFMError, httpx.HTTPError) as err:
            await self._fail(ctx, err)
            return
        who = (member or ctx.author)
        card = discord.Embed(colour=LASTFM_RED, title=track[:256], url=t.get("url") or None,
                             description=f"by **{discord.utils.escape_markdown(artist)}**"
                             + (f"\non *{discord.utils.escape_markdown(album)}*" if album else ""))
        card.set_author(name=f"{'Now playing' if playing else 'Last played'} — {who.display_name}",
                        icon_url=who.display_avatar.url, url=f"https://www.last.fm/user/{username}")
        art = image_url(t.get("image"))
        if art:
            card.set_thumbnail(url=art)
        if not playing and t.get("date", {}).get("uts"):
            card.add_field(name="​", value=f"<t:{int(t['date']['uts'])}:R>", inline=True)
        card.set_footer(text=" · ".join(x for x in (plays, f"{scrobbles:,} scrobbles total", "Last.fm") if x))
        await ctx.reply(embed=card, allowed_mentions=discord.AllowedMentions.none())

    @fm.command(name="set", aliases=["login", "link", "connect"], help="Link your Last.fm username")
    async def fm_set(self, ctx: commands.Context, username: str) -> None:
        if not await self._ready(ctx):
            return
        try:
            data = await self.call("user.getInfo", user=username)
        except (LastFMError, httpx.HTTPError) as err:
            await self._fail(ctx, err)
            return
        real = data.get("user", {}).get("name") or username
        self.storage.set_lastfm(ctx.author.id, real, time.time())
        if ctx.guild:
            self.storage.note_lastfm_member(ctx.guild.id, ctx.author.id)
        await ctx.reply(embed=embed("🎧 Linked", f"You're **{discord.utils.escape_markdown(real)}** on Last.fm. Try "
                                    f"`{self._p(ctx)}fm`.", BRAND))

    @fm.command(name="unset", aliases=["logout", "unlink", "disconnect"], help="Unlink your Last.fm")
    async def fm_unset(self, ctx: commands.Context) -> None:
        self.storage.set_lastfm(ctx.author.id, None)
        await ctx.reply(embed=embed("Unlinked", "SYKE forgot your Last.fm username.", BRAND))

    async def _top(self, ctx, kind: str, args: tuple[str, ...]) -> None:
        if not await self._ready(ctx):
            return
        period, member = self._split(args, ctx)
        period = period or "overall"
        username = await self._user_for(ctx, member)
        if username is None:
            return
        method, root, item = {"artists": ("user.getTopArtists", "topartists", "artist"),
                              "tracks": ("user.getTopTracks", "toptracks", "track"),
                              "albums": ("user.getTopAlbums", "topalbums", "album")}[kind]
        try:
            data = await self.call(method, user=username, period=period, limit=10)
        except (LastFMError, httpx.HTTPError) as err:
            await self._fail(ctx, err)
            return
        rows = data.get(root, {}).get(item) or []
        lines = []
        for i, r in enumerate(rows[:10], 1):
            name = discord.utils.escape_markdown(r.get("name", ""))
            by = r.get("artist", {}).get("name") if isinstance(r.get("artist"), dict) else None
            label = f"**{name}**" + (f" — {discord.utils.escape_markdown(by)}" if by else "")
            lines.append(f"`{i}.` {label} · {int(r.get('playcount', 0)):,} plays")
        who = member or ctx.author
        card = discord.Embed(colour=LASTFM_RED, title=f"Top {kind} — {PERIOD_NAMES[period]}",
                             description="\n".join(lines) or "Nothing scrobbled in that period.")
        card.set_author(name=who.display_name, icon_url=who.display_avatar.url,
                        url=f"https://www.last.fm/user/{username}")
        card.set_footer(text="Last.fm")
        await ctx.reply(embed=card, allowed_mentions=discord.AllowedMentions.none())

    @fm.command(name="topartists", aliases=["ta", "artists"], help="Your top artists: fm topartists [7d|1m|…|all]")
    async def fm_topartists(self, ctx: commands.Context, *args: str) -> None:
        await self._top(ctx, "artists", args)

    @fm.command(name="toptracks", aliases=["tt", "tracks"], help="Your top tracks")
    async def fm_toptracks(self, ctx: commands.Context, *args: str) -> None:
        await self._top(ctx, "tracks", args)

    @fm.command(name="topalbums", aliases=["tal", "albums"], help="Your top albums")
    async def fm_topalbums(self, ctx: commands.Context, *args: str) -> None:
        await self._top(ctx, "albums", args)

    @fm.command(name="chart", aliases=["collage", "c"], help="A 3×3 grid of your top albums")
    async def fm_chart(self, ctx: commands.Context, *args: str) -> None:
        if not await self._ready(ctx):
            return
        period, member = self._split(args, ctx)
        period = period or "7day"
        username = await self._user_for(ctx, member)
        if username is None:
            return
        try:
            data = await self.call("user.getTopAlbums", user=username, period=period, limit=9)
        except (LastFMError, httpx.HTTPError) as err:
            await self._fail(ctx, err)
            return
        albums = (data.get("topalbums", {}).get("album") or [])[:9]
        if not albums:
            await ctx.reply(embed=embed("Nothing to chart", "No albums scrobbled in that period.", WARN))
            return
        async with ctx.typing():
            covers = await asyncio.gather(*(self._fetch_cover(image_url(a.get("image"))) for a in albums))
            png = await asyncio.to_thread(render_chart, albums, covers)
        who = member or ctx.author
        card = discord.Embed(colour=LASTFM_RED, title=f"{who.display_name}'s top albums — {PERIOD_NAMES[period]}")
        card.set_image(url="attachment://chart.png")
        card.set_footer(text="Last.fm")
        await ctx.reply(embed=card, file=discord.File(io.BytesIO(png), filename="chart.png"),
                        allowed_mentions=discord.AllowedMentions.none())

    async def _fetch_cover(self, url: str | None) -> bytes | None:
        if not url:
            return None
        try:
            resp = await self._client().get(url)
            return resp.content if resp.status_code == 200 and len(resp.content) < 3_000_000 else None
        except httpx.HTTPError:
            return None

    @commands.command(name="whoknows", aliases=["wk"], help="Who here listens to an artist most")
    @commands.guild_only()
    @commands.cooldown(1, 10, commands.BucketType.user)
    async def whoknows(self, ctx: commands.Context, *, artist: str | None = None) -> None:
        if not await self._ready(ctx):
            return
        if artist is None:
            username = await self._user_for(ctx, None)
            if username is None:
                return
            try:
                data = await self.call("user.getRecentTracks", user=username, limit=1)
            except (LastFMError, httpx.HTTPError) as err:
                await self._fail(ctx, err)
                return
            tracks = data.get("recenttracks", {}).get("track") or []
            tracks = [tracks] if isinstance(tracks, dict) else tracks
            if not tracks:
                await ctx.reply(embed=embed("Which artist?", f"`{self._p(ctx)}whoknows <artist>`", WARN))
                return
            artist = tracks[0].get("artist", {}).get("#text", "")
        else:
            self.storage.note_lastfm_member(ctx.guild.id, ctx.author.id)
        members = [(uid, name) for uid, name in self.storage.lastfm_members(ctx.guild.id)
                   if ctx.guild.get_member(uid) is not None or uid == ctx.author.id][:WHOKNOWS_MAX]
        if not members:
            await ctx.reply(embed=embed("Nobody yet", f"Nobody here has linked Last.fm. `{self._p(ctx)}fm set "
                                        "<username>`", WARN))
            return

        async def plays(uid, name):
            try:
                data = await self.call("artist.getInfo", artist=artist, username=name, autocorrect=1)
            except (LastFMError, httpx.HTTPError):
                return uid, name, 0, None
            info = data.get("artist", {})
            return uid, name, int(info.get("stats", {}).get("userplaycount", 0) or 0), info.get("name")

        async with ctx.typing():
            results = await asyncio.gather(*(plays(uid, name) for uid, name in members))
        proper = next((r[3] for r in results if r[3]), artist)
        ranked = sorted((r for r in results if r[2] > 0), key=lambda r: r[2], reverse=True)
        lines = []
        for i, (uid, name, count, _) in enumerate(ranked[:10], 1):
            m = ctx.guild.get_member(uid)
            label = discord.utils.escape_markdown(m.display_name if m else name)
            lines.append(f"{'👑' if i == 1 else f'`{i}.`'} **{label}** — {count:,} plays")
        card = discord.Embed(colour=LASTFM_RED, title=f"Who knows {proper}?",
                             description="\n".join(lines) or "Nobody here has listened to them.")
        if ranked:
            card.set_footer(text=f"{len(ranked)} listener{'s' if len(ranked) != 1 else ''} · "
                                 f"{sum(r[2] for r in ranked):,} plays · Last.fm")
        await ctx.reply(embed=card, allowed_mentions=discord.AllowedMentions.none())


def render_chart(albums: list[dict], covers: list[bytes | None]) -> bytes:
    """A 3×3 (or smaller) grid of album covers with captions."""
    from PIL import Image, ImageDraw, ImageFont

    n = len(albums)
    cols = 3 if n > 4 else (2 if n > 1 else 1)
    rows = (n + cols - 1) // cols
    canvas = Image.new("RGB", (cols * TILE, rows * TILE), (24, 24, 28))
    try:
        font = ImageFont.truetype(str(FONTS / "Poppins-Bold.ttf"), 18)
        small = ImageFont.truetype(str(FONTS / "Poppins-Medium.ttf"), 15)
    except OSError:
        font = small = ImageFont.load_default()
    for i, (album, cover) in enumerate(zip(albums, covers)):
        x, y = (i % cols) * TILE, (i // cols) * TILE
        tile = None
        if cover:
            try:
                tile = Image.open(io.BytesIO(cover)).convert("RGB").resize((TILE, TILE))
            except Exception:
                tile = None
        if tile is None:
            tile = Image.new("RGB", (TILE, TILE), (40 + i * 9, 30, 60))
        draw = ImageDraw.Draw(tile, "RGBA")
        draw.rectangle((0, TILE - 62, TILE, TILE), fill=(0, 0, 0, 170))
        name = (album.get("name") or "")[:28]
        artist = (album.get("artist", {}).get("name") if isinstance(album.get("artist"), dict) else "") or ""
        draw.text((10, TILE - 58), name, font=font, fill=(255, 255, 255))
        draw.text((10, TILE - 32), artist[:32], font=small, fill=(210, 210, 210))
        canvas.paste(tile, (x, y))
    out = io.BytesIO()
    canvas.save(out, "PNG", optimize=True)
    return out.getvalue()
