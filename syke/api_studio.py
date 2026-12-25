"""The dashboard's embed studio: restyle every panel SYKE posts, and the pictures uploaded for them.

    GET    /servers/{id}/studio                 every panel's look, SYKE's defaults, and the uploads
    PUT    /servers/{id}/studio/{panel}         {title, text, colour, image, thumbnail, footer, nofooter}
    POST   /servers/{id}/media                  the picture itself as the body (png, jpg, gif or webp)
    DELETE /servers/{id}/media/{mid}
    POST   /servers/{id}/media/link             {url}: a Tenor, Giphy or Imgur page -> the picture's own link
    GET    /media/{mid}.{ext}                   public: uploads are shown in Discord from here

Saving a look redraws the posted panel straight away. Panels are welcome, verify, tickets, confessions, colours
and menu-<n> for each role menu.
"""

from __future__ import annotations

import asyncio
import contextlib
import html
import io
import re
import secrets
import time
from dataclasses import dataclass, field
from typing import Any, Callable
from urllib.parse import urljoin, urlsplit

import aiohttp
import discord
from aiohttp import web

from . import looks
from .api_manage import Problem, audit

MAX_BYTES = 4 * 1024 * 1024          # what fits through the website's proxy; bigger pictures can be linked
MAX_FILES, MAX_TOTAL = 30, 60 * 1024 * 1024
KINDS = {"png": "image/png", "jpg": "image/jpeg", "gif": "image/gif", "webp": "image/webp"}
MEDIA_ID = re.compile(r"[A-Za-z0-9_-]{16}")
PAGE_HOSTS = ("tenor.com", "giphy.com", "imgur.com")
META = re.compile(r"""<meta[^>]+(?:property|name)=["'](?:og:image|og:video|twitter:image)["'][^>]*>""", re.I)
CONTENT = re.compile(r"""content=["']([^"']+)["']""", re.I)
GIPHY = re.compile(r"https?://(?:www\.)?giphy\.com/(?:gifs|stickers)/(?:[\w-]*-)?([A-Za-z0-9]{6,40})/?$", re.I)
TOKENS = ("mention", "name", "username", "server", "count", "roast", "roles", "colors", "next_steps")
CORNERS = {"none", "icon", "avatar"}


def sniff(data: bytes) -> str | None:
    """What kind of picture the bytes are, from their first bytes (never from the name)."""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def measure(data: bytes) -> tuple[int, int]:
    """Width and height, checking the picture opens. Raises ValueError if it doesn't."""
    from PIL import Image
    try:
        with Image.open(io.BytesIO(data)) as picture:
            width, height = picture.size
            picture.verify()
    except Exception as error:
        raise ValueError("broken picture") from error
    if not (0 < width <= 8000 and 0 < height <= 8000):
        raise ValueError("too big")
    return width, height


def media_url(base: str, media_id: str, kind: str) -> str:
    return f"{base.rstrip('/')}/api/media/{media_id}.{kind}"


def media_json(base: str, row: dict) -> dict:
    return {"id": row["id"], "url": media_url(base, row["id"], row["kind"]), "kind": row["kind"], "size": row["size"],
            "width": row["width"], "height": row["height"], "name": row["name"], "created": row["created"]}


def hex_of(value) -> str | None:
    number = looks.colour_of(value, -1)
    return f"#{number:06x}" if number >= 0 else None


def corner_of(value) -> str:
    """A stored corner setting as the studio shows it."""
    if value is True:
        return "avatar"
    if value is False:
        return "none"
    return str(value or "")


@dataclass
class Panel:
    key: str
    name: str
    icon: str
    about: str
    kind: str                                   # embed or card: how Discord shows it
    read: Callable[[Any, Any], dict]            # (bot, guild) -> look
    write: Callable[[Any, Any, dict], None]
    defaults: Callable[[Any, Any], dict]
    controls: Callable[[Any, Any], list] = lambda bot, guild: []
    refresh: Callable[[Any, Any], Any] | None = None   # async (bot, guild) -> what happened, for the toast
    where: Callable[[Any, Any], int | None] = lambda bot, guild: None
    fields: tuple[str, ...] = ("title", "text", "colour", "image", "thumbnail", "footer")
    corners: tuple[str, ...] = ("none", "icon")
    limits: dict = field(default_factory=lambda: {"title": 256, "text": 2000, "footer": 300})
    emoji: str = ""                             # put in front of titles that start with a letter
    tokens: tuple[str, ...] = ()
    extra: Callable[[Any, Any], dict] = lambda bot, guild: {}


def _cfg(bot, guild, key: str) -> dict:
    return dict(bot.storage.get_config(guild.id, key) or {})


def _prefix(bot, guild) -> str:
    return bot.prefix_for(guild.id) if hasattr(bot, "prefix_for") else "!"


def _button(label: str, emoji: str, style: str) -> dict:
    return {"type": "button", "label": label, "emoji": emoji, "style": style}


def _style(style) -> str:
    return {discord.ButtonStyle.primary: "primary", discord.ButtonStyle.success: "success",
            discord.ButtonStyle.danger: "danger"}.get(style, "secondary")


# --- each panel -------------------------------------------------------------------------------------------------

def _welcome() -> Panel:
    from .welcome import DEFAULT_TEXT, DEFAULT_TITLE

    def read(bot, guild):
        cfg = _cfg(bot, guild, "welcome")
        return {"title": cfg.get("title") or "", "text": cfg.get("text") or "", "colour": hex_of(cfg.get("colour")),
                "image": cfg.get("image") or "", "thumbnail": corner_of(cfg.get("thumbnail", True)),
                "footer": cfg.get("footer") or ""}

    def write(bot, guild, look):
        colour = looks.colour_of(look.get("colour"), -1)
        bot.storage.update_config(guild.id, "welcome", title=look["title"], text=look["text"],
                                  colour=colour if colour >= 0 else None, image=look["image"],
                                  thumbnail=look["thumbnail"] or "avatar", footer=look["footer"])

    async def refresh(bot, guild):
        channel = _cfg(bot, guild, "welcome").get("channel")
        return (f"The next person who's verified gets this card in <#{channel}>." if channel else
                "Saved. Pick a welcome channel in Welcome cards to switch the cards on.")

    return Panel("welcome", "Welcome card", "👋", "Posted when someone is verified. {name}, {mention}, {server}, "
                 "{count} and {roast} are filled in.", "embed", read, write,
                 lambda bot, guild: {"title": DEFAULT_TITLE, "text": DEFAULT_TEXT, "footer": "", "colour": "#8b5cf6",
                                     "thumbnail": "avatar"},
                 refresh=refresh, where=lambda bot, guild: _cfg(bot, guild, "welcome").get("channel"),
                 corners=("avatar", "icon", "none"), tokens=TOKENS,
                 limits={"title": 200, "text": 2000, "footer": 200})


def _verify() -> Panel:
    from . import verify

    def read(bot, guild):
        look = _cfg(bot, guild, verify.LOOK_CONFIG)
        return {"title": look.get("title") or "", "text": bot.storage.verification(guild.id)[3] or "",
                "colour": hex_of(look.get("colour")), "image": look.get("image") or "",
                "thumbnail": corner_of(look.get("thumbnail")), "footer": look.get("footer") or "",
                "nofooter": bool(look.get("nofooter"))}

    def write(bot, guild, look):
        bot.storage.update_verification(guild.id, text=look["text"] or None)
        rest = {k: v for k, v in look.items() if k != "text"}
        bot.storage.update_config(guild.id, verify.LOOK_CONFIG, **rest)

    async def refresh(bot, guild):
        if await verify.refresh_panel(bot, guild, _prefix(bot, guild)):
            return "Saved and updated the Verify panel."
        return "Saved. Post the Verify panel from Verification to use it."

    return Panel("verify", "Verify panel", "✅", "The message with the Verify button.", "card", read, write,
                 lambda bot, guild: {"title": verify.PANEL_TITLE, "text": verify.PANEL_TEXT,
                                     "footer": verify.PANEL_FOOTER, "colour": f"#{verify.OK.value:06x}",
                                     "thumbnail": "none"},
                 controls=lambda bot, guild: [_button("Verify", "✅", "success")], refresh=refresh,
                 where=lambda bot, guild: bot.storage.verification(guild.id)[4],
                 limits={"title": 200, "text": verify.MAX_VERIFY_TEXT, "footer": 300})


def _tickets() -> Panel:
    from . import tickets

    def read(bot, guild):
        cfg = _cfg(bot, guild, "tickets")
        return {"title": cfg.get("title") or "", "text": cfg.get("text") or "",
                "colour": hex_of(cfg.get("colour") or None), "image": cfg.get("image") or "",
                "thumbnail": corner_of(cfg.get("thumbnail")), "footer": cfg.get("footer") or "",
                "nofooter": bool(cfg.get("nofooter"))}

    def write(bot, guild, look):
        colour = looks.colour_of(look.get("colour"), -1)
        bot.storage.update_config(guild.id, "tickets", **{**look, "colour": colour if colour >= 0 else None})

    def defaults(bot, guild):
        kinds = tickets.kinds_on(_cfg(bot, guild, "tickets")) or ["support"]
        return {"title": tickets.DEFAULT_TITLE if kinds == ["support"] else "Talk to staff",
                "text": tickets.DEFAULT_TEXT, "footer": tickets.PANEL_FOOTER, "colour": "#8b5cf6",
                "thumbnail": "icon"}

    def controls(bot, guild):
        kinds = tickets.kinds_on(_cfg(bot, guild, "tickets")) or ["support"]
        return [_button(tickets.KINDS[k][0], tickets.KINDS[k][1], _style(tickets.KINDS[k][2])) for k in kinds]

    def extra(bot, guild):
        kinds = tickets.kinds_on(_cfg(bot, guild, "tickets")) or ["support"]
        if len(kinds) < 2:
            return {}
        return {"embedFields": [{"name": f"{tickets.KINDS[k][1]} {tickets.KINDS[k][3]}",
                                 "value": tickets.KINDS[k][4]} for k in kinds]}

    async def refresh(bot, guild):
        cfg = _cfg(bot, guild, "tickets")
        cog = bot.get_cog("Tickets") if hasattr(bot, "get_cog") else None
        if cog is None or not cfg.get("channel") or not cfg.get("panel"):
            return "Saved. Post the ticket panel from Tickets to use it."
        await cog.repost_panel(guild)
        return "Saved and updated the ticket panel."

    return Panel("tickets", "Ticket panel", "🎫", "The message members open tickets from.", "embed", read, write,
                 defaults, controls=controls, refresh=refresh, extra=extra, emoji="🎫",
                 where=lambda bot, guild: _cfg(bot, guild, "tickets").get("channel"),
                 limits={"title": 200, "text": 2000, "footer": 300})


def _confessions() -> Panel:
    from . import confessions

    def read(bot, guild):
        look = dict(_cfg(bot, guild, confessions.CONFIG).get("look") or {})
        return {"title": look.get("title") or "", "text": look.get("text") or "", "colour": hex_of(look.get("colour")),
                "image": look.get("image") or "", "thumbnail": corner_of(look.get("thumbnail")),
                "footer": look.get("footer") or "", "nofooter": bool(look.get("nofooter"))}

    def write(bot, guild, look):
        bot.storage.update_config(guild.id, confessions.CONFIG, look=look)

    async def refresh(bot, guild):
        cog = bot.get_cog("Confessions") if hasattr(bot, "get_cog") else None
        if cog is not None and await cog.refresh_panel(guild):
            return "Saved and updated the confessions panel."
        return "Saved. Switch confessions on in Confessions to post the panel."

    return Panel("confessions", "Confessions panel", "💭", "The message with the Confess button.", "card", read,
                 write, lambda bot, guild: {"title": confessions.PANEL_TITLE,
                                            "text": confessions.panel_text(_cfg(bot, guild, confessions.CONFIG)),
                                            "footer": confessions.PANEL_FOOTER, "colour": "#8b5cf6",
                                            "thumbnail": "none"},
                 controls=lambda bot, guild: [_button("Confess", "📝", "primary")], refresh=refresh,
                 where=lambda bot, guild: _cfg(bot, guild, confessions.CONFIG).get("channel"),
                 limits={"title": 200, "text": 1500, "footer": 300})


def _colours() -> Panel:
    from . import colors

    def read(bot, guild):
        look = dict(colors.config(bot.storage, guild.id).get("look") or {})
        return {"title": look.get("title") or "", "text": look.get("text") or "", "colour": hex_of(look.get("colour")),
                "image": "", "thumbnail": corner_of(look.get("thumbnail")), "footer": look.get("footer") or "",
                "nofooter": bool(look.get("nofooter"))}

    def write(bot, guild, look):
        bot.storage.update_config(guild.id, colors.CONFIG, look={k: v for k, v in look.items() if k != "image"})

    def extra(bot, guild):
        palette = colors.palette(bot.storage, guild)
        return {"swatches": [f"#{r.colour.value:06x}" for r in palette[:40]]}

    async def refresh(bot, guild):
        if await colors.refresh_panel(bot, guild, _prefix(bot, guild)):
            return "Saved and updated the colour menu."
        return "Saved. Post the colour menu from Colours to use it."

    return Panel("colours", "Colour menu", "🎨", "The colour picker. The colour chart is always its big picture.",
                 "card", read, write,
                 lambda bot, guild: {"title": colors.PANEL_TITLE, "text": colors.PANEL_TEXT,
                                     "footer": colors.panel_footer(_prefix(bot, guild)), "colour": "#8b5cf6",
                                     "thumbnail": "none"},
                 controls=lambda bot, guild: [{"type": "select", "label": "🎨 Pick a colour…"},
                                              _button("Random", "🎲", "secondary"),
                                              _button("Remove my colour", "✖️", "secondary")],
                 refresh=refresh, extra=extra,
                 where=lambda bot, guild: colors.config(bot.storage, guild.id).get("channel"),
                 fields=("title", "text", "colour", "thumbnail", "footer"),
                 limits={"title": 200, "text": 600, "footer": 300})


def _menu(number: str, menu: dict) -> Panel:
    def cog_of(bot):
        cog = bot.get_cog("RoleMenus") if hasattr(bot, "get_cog") else None
        if cog is None:
            raise Problem("Role menus are offline right now.", status=503)
        return cog

    def current(bot, guild) -> dict:
        found = cog_of(bot).data(guild.id)["menus"].get(number)
        if found is None:
            raise Problem("That menu doesn't exist any more.", status=404)
        return found

    def read(bot, guild):
        m = current(bot, guild)
        look = dict(m.get("look") or {})
        return {"title": m.get("title") or "", "text": m.get("text") or "",
                "colour": hex_of(look.get("colour") or m.get("colour")), "image": look.get("image") or "",
                "thumbnail": corner_of(look.get("thumbnail")), "footer": look.get("footer") or "",
                "nofooter": bool(look.get("nofooter"))}

    def write(bot, guild, look):
        if not look["title"]:
            raise Problem("Role menus need a title.", "title")
        cog = cog_of(bot)
        data = cog.data(guild.id)
        m = data["menus"].get(number)
        if m is None:
            raise Problem("That menu doesn't exist any more.", status=404)
        m["title"], m["text"] = look["title"], look["text"]
        m["look"] = {k: v for k, v in look.items() if k not in ("title", "text")}
        cog.save(guild.id, data)

    def hint(m: dict) -> str:
        from .rolemenus import menu_embed
        return menu_embed({**m, "look": {}}).footer.text or ""

    def controls(bot, guild):
        m = current(bot, guild)
        style = m.get("style", "buttons")
        if style == "dropdown":
            return [{"type": "select", "label": "Pick your roles…"}]
        if style == "reactions":
            return [{"type": "reaction", "label": "", "emoji": i.get("emoji") or ""} for i in m.get("items", [])]
        return [_button(i.get("label") or _role_name(guild, i["role"]), i.get("emoji") or "", "secondary")
                for i in m.get("items", [])]

    def extra(bot, guild):
        m = current(bot, guild)
        return {"lines": [{"id": str(i["role"]), "emoji": i.get("emoji") or "", "role": _role_name(guild, i["role"]),
                           "colour": _role_colour(guild, i["role"]), "label": i.get("label") or ""}
                          for i in m.get("items", [])]}

    async def refresh(bot, guild):
        problem = await cog_of(bot).refresh(guild, int(number), current(bot, guild))
        return problem or "Saved and updated the menu."

    return Panel(f"menu-{number}", menu.get("title") or f"Role menu #{number}", "🎭",
                 f"Role menu #{number}. The roles are listed under the text.", "embed", read, write,
                 lambda bot, guild: {"title": "Pick your roles", "text": "", "footer": hint(current(bot, guild)),
                                     "colour": "#8b5cf6", "thumbnail": "none"},
                 controls=controls, refresh=refresh, extra=extra,
                 where=lambda bot, guild: menu.get("channel"), limits={"title": 200, "text": 1500, "footer": 300})


def _role_name(guild, role_id) -> str:
    role = guild.get_role(int(role_id)) if guild else None
    return role.name if role else "deleted role"


def _role_colour(guild, role_id) -> str | None:
    role = guild.get_role(int(role_id)) if guild else None
    value = getattr(getattr(role, "colour", None), "value", 0)
    return f"#{value:06x}" if value else None


def panels(bot, guild) -> list[Panel]:
    out = [_welcome(), _verify(), _tickets(), _confessions(), _colours()]
    cog = bot.get_cog("RoleMenus") if hasattr(bot, "get_cog") else None
    if cog is not None:
        menus = cog.data(guild.id)["menus"]
        out += [_menu(n, m) for n, m in sorted(menus.items(), key=lambda x: int(x[0]))]
    return out


def clean(panel: Panel, body: dict, base: str) -> dict:
    """The look to save, checked: every value fits Discord's limits and every picture is a link Discord can show."""
    out: dict = {}
    for key in ("title", "text", "footer"):
        if key not in panel.fields:
            out[key] = ""
            continue
        value = str(body.get(key) or "").strip()
        limit = panel.limits.get(key, 2000)
        if len(value) > limit:
            raise Problem(f"{limit} characters at most.", key)
        if "@everyone" in value or "@here" in value:
            raise Problem("@everyone and @here aren't allowed here.", key)
        out[key] = value
    colour = body.get("colour")
    if colour in (None, ""):
        out["colour"] = None
    elif looks.colour_of(colour, -1) < 0:
        raise Problem("Pick a colour like #8b5cf6.", "colour")
    else:
        out["colour"] = hex_of(colour)
    image = str(body.get("image") or "").strip() if "image" in panel.fields else ""
    if image and not looks.picture(image):
        raise Problem("That isn't a link to a picture. Upload it, or paste a link that starts with https://.",
                      "image")
    out["image"] = image
    corner = str(body.get("thumbnail") or "").strip()
    if corner in CORNERS:
        if corner not in panel.corners:
            raise Problem("That corner picture doesn't work on this panel.", "thumbnail")
    elif corner and not looks.picture(corner):
        raise Problem("That isn't a link to a picture.", "thumbnail")
    out["thumbnail"] = corner
    out["nofooter"] = bool(body.get("nofooter")) and "footer" in panel.fields
    return out


MENU_SHAPE = Panel("menu", "Role menu", "🎭", "", "embed", lambda b, g: {}, lambda b, g, l: None,
                   lambda b, g: {}, limits={"title": 200, "text": 1500, "footer": 300})


def menu_look(body: dict) -> dict:
    """A role menu's look from the Role menus page (its title and text are saved with the menu itself)."""
    look = clean(MENU_SHAPE, {**body, "title": "", "text": ""}, "")
    return {k: v for k, v in look.items() if k not in ("title", "text")}


def panel_json(bot, guild, panel: Panel) -> dict:
    where = panel.where(bot, guild)
    channel = guild.get_channel(int(where)) if where else None
    return {"key": panel.key, "name": panel.name, "icon": panel.icon, "about": panel.about, "kind": panel.kind,
            "look": panel.read(bot, guild), "defaults": panel.defaults(bot, guild),
            "controls": panel.controls(bot, guild), "fields": list(panel.fields), "corners": list(panel.corners),
            "limits": panel.limits, "emoji": panel.emoji, "tokens": list(panel.tokens),
            "channel": {"id": str(channel.id), "name": channel.name} if channel is not None else None,
            **panel.extra(bot, guild)}


async def resolve_page(session: aiohttp.ClientSession, url: str) -> str | None:
    """The picture behind a Tenor, Giphy or Imgur page. Only those sites are fetched, redirects included."""
    match = GIPHY.match(url)
    if match:
        return f"https://media.giphy.com/media/{match.group(1)}/giphy.gif"
    for _ in range(3):
        host = (urlsplit(url).hostname or "").lower()
        if urlsplit(url).scheme != "https" or not any(host == h or host.endswith("." + h) for h in PAGE_HOSTS):
            return None
        async with session.get(url, allow_redirects=False, timeout=aiohttp.ClientTimeout(total=6),
                               headers={"User-Agent": "SYKE (Discord bot) link preview"}) as response:
            if response.status in (301, 302, 303, 307, 308) and response.headers.get("Location"):
                url = urljoin(url, response.headers["Location"])
                continue
            if response.status != 200:
                return None
            if (response.content_type or "").startswith("image/"):
                return url
            raw = b""
            async for chunk in response.content.iter_chunked(64 * 1024):     # all of it, up to 600 KB
                raw += chunk
                if len(raw) >= 600_000:
                    break
            page = raw[:600_000].decode("utf-8", "ignore")
        found = []
        for tag in META.findall(page):
            content = CONTENT.search(tag)
            if content:
                found.append(html.unescape(content.group(1)))
        gifs = [f for f in found if re.search(r"\.(gif|png|jpe?g|webp)(\?|$)", f, re.I)]
        best = (gifs or found or [None])[0]
        return best if best and looks.picture(best) else None
    return None


def add_routes(api, app: web.Application, guarded) -> None:
    prefix = "/api/v1/servers/{gid}"
    r = app.router

    def base() -> str:
        return (getattr(api.bot.settings, "dashboard_url", "") or "").rstrip("/")

    def find(guild, key: str) -> Panel:
        for panel in panels(api.bot, guild):
            if panel.key == key:
                return panel
        raise Problem("That panel doesn't exist.", status=404)

    def library(guild) -> dict:
        count, used = api.bot.storage.media_used(guild.id)
        from .menu_banners import banners
        return {"media": [media_json(base(), row) for row in api.bot.storage.media_list(guild.id)],
                "banners": banners(base()),
                "uploads": bool(base()), "maxBytes": MAX_BYTES, "maxFiles": MAX_FILES, "used": used,
                "count": count}

    async def studio_get(request, guild, uid, body):
        return {"panels": [panel_json(api.bot, guild, p) for p in panels(api.bot, guild)], **library(guild)}

    async def studio_put(request, guild, uid, body):
        panel = find(guild, request.match_info.get("panel", ""))
        look = clean(panel, body, base())
        panel.write(api.bot, guild, look)
        said = None
        if panel.refresh is not None:
            try:
                said = await panel.refresh(api.bot, guild)
            except discord.HTTPException as error:
                said = (f"Saved, but Discord wouldn't update the message: {getattr(error, 'text', '') or error}. "
                        "Check the pictures are links Discord can open.")
        await audit(api, guild, uid, "Embed studio", [f"Restyled the **{panel.name}**"])
        return {"panel": panel_json(api.bot, guild, panel), "said": said or "Saved."}

    async def media_upload(request, guild, uid, body):
        if not base():
            raise Problem("Uploads need the dashboard's address set. Paste a link to the picture instead.")
        count, used = api.bot.storage.media_used(guild.id)
        if count >= MAX_FILES:
            raise Problem(f"{MAX_FILES} pictures at most. Delete one you don't use first.")
        if (request.content_length or 0) > MAX_BYTES:
            raise Problem(f"Pictures can be {MAX_BYTES // 1048576} MB at most. Paste a link for bigger ones.",
                          status=413)
        # read the whole body: a single read() only returns what has arrived so far, which for anything bigger
        # than a few KB is just its first piece (that stored the top of a GIF's first frame and nothing else)
        chunks, size = [], 0
        async for chunk in request.content.iter_chunked(64 * 1024):
            size += len(chunk)
            if size > MAX_BYTES:
                raise Problem(f"Pictures can be {MAX_BYTES // 1048576} MB at most. Paste a link for bigger ones.",
                              status=413)
            chunks.append(chunk)
        data = b"".join(chunks)
        if request.content_length is not None and len(data) != request.content_length:
            raise Problem("The picture didn't arrive in one piece. Try uploading it again.")
        if used + len(data) > MAX_TOTAL:
            raise Problem("This server's uploads are full. Delete a picture you don't use first.")
        kind = sniff(data)
        if kind is None:
            raise Problem("That isn't a PNG, JPG, GIF or WebP picture.")
        try:
            width, height = await asyncio.to_thread(measure, data)
        except ValueError:
            raise Problem("That picture won't open. Try saving it again, or another one.") from None
        media_id = secrets.token_urlsafe(12)
        name = re.sub(r"[^\w .-]", "", request.headers.get("X-File-Name", ""))[:80]
        api.bot.storage.add_media(media_id, guild.id, kind, data, width=width, height=height, name=name,
                                  uploader=uid, now=time.time())
        row = next(m for m in api.bot.storage.media_list(guild.id) if m["id"] == media_id)
        return {"item": media_json(base(), row), **library(guild)}

    async def media_delete(request, guild, uid, body):
        if not api.bot.storage.delete_media(guild.id, request.match_info.get("mid", "")):
            raise Problem("That picture is already gone.", status=404)
        return library(guild)

    async def media_link(request, guild, uid, body):
        url = str(body.get("url") or "").strip()
        if not looks.picture(url):
            raise Problem("Paste a link that starts with https://.", "url")
        host = (urlsplit(url).hostname or "").lower()
        if not any(host == h or host.endswith("." + h) for h in PAGE_HOSTS):
            return {"url": url}
        if re.search(r"\.(gif|png|jpe?g|webp)(\?|$)", urlsplit(url).path, re.I):
            return {"url": url}
        session = getattr(api, "http_session", None)
        try:
            if session is None:
                async with aiohttp.ClientSession() as own:
                    found = await resolve_page(own, url)
            else:
                found = await resolve_page(session, url)
        except (aiohttp.ClientError, asyncio.TimeoutError):
            found = None
        if not found:
            raise Problem("Couldn't find the picture on that page. Open it, right-click the GIF and copy its "
                          "address instead.", "url")
        return {"url": found}

    async def media_serve(request: web.Request) -> web.Response:
        media_id, kind = request.match_info.get("mid", ""), request.match_info.get("ext", "")
        if not MEDIA_ID.fullmatch(media_id) or kind not in KINDS:
            raise web.HTTPNotFound()
        found = api.bot.storage.media_file(media_id)
        if found is None or found[0] != kind:
            raise web.HTTPNotFound()
        return web.Response(body=found[1], content_type=KINDS[kind], headers={
            "Cache-Control": "public, max-age=31536000, immutable", "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox", "Access-Control-Allow-Origin": "*",
            "Cross-Origin-Resource-Policy": "cross-origin"})

    r.add_get(f"{prefix}/studio", guarded(studio_get))
    r.add_put(f"{prefix}/studio/{{panel}}", guarded(studio_put, True))
    r.add_post(f"{prefix}/media", guarded(media_upload, True, raw=True))
    r.add_delete(f"{prefix}/media/{{mid}}", guarded(media_delete, True))
    r.add_post(f"{prefix}/media/link", guarded(media_link, True))
    r.add_get("/api/v1/media/{mid:[A-Za-z0-9_-]+}.{ext:[a-z]+}", media_serve)
