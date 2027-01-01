"""The API behind SYKE's public dashboard website, for any Discord user, scoped to their own servers.

The website (dashboard/ in this repo, hosted on Vercel) proxies `/api/*` to `/api/v1/*` here, so the browser only
ever talks to the website's own address and the login cookie is first-party. Nothing here shows chats or DMs; that
stays in the owner dashboard (web.py), which has its own login and cookie.

Login is "Log in with Discord" (scopes identify + guilds). The callback keeps a snapshot of the person's server list
(ids, names, icons, their permission bits) so the site can show mutual servers and servers they could add SYKE to;
no Discord token is stored. Anything an admin can change is re-checked against Discord through the bot itself.

    GET  /api/v1/auth/login      → Discord          GET /api/v1/auth/callback → sets the session, back to /servers
    POST /api/v1/auth/logout                        GET /api/v1/me
    GET  /api/v1/servers                            GET /api/v1/servers/{id}
    GET  /api/v1/servers/{id}/settings              PATCH /api/v1/servers/{id}/settings/{section}   (admins)
    POST /api/v1/servers/{id}/actions/{name}        post a panel again (admins)
    GET  /api/v1/servers/{id}/me                    your own page: colour, badges, birthday, voicemail
    POST /api/v1/servers/{id}/me/colour             PUT /api/v1/servers/{id}/me/birthday
    GET  /api/v1/public/{id}                        a server's leaderboards, when its admins made them public
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import html
import logging
import re
import secrets
import time
from collections import defaultdict, deque
from urllib.parse import urlencode

import discord
import httpx
from aiohttp import web

from . import api_member as member_api
from . import api_settings as settings_api
from . import web_auth as auth

log = logging.getLogger("syke.api")

PREFIX = "/api/v1"
SESSION_COOKIE = "syke_member"
STATE_COOKIE = "syke_oauth"
SESSION_TTL = 14 * 24 * 3600
SCOPE = "identify guilds"
OAUTH_GUILDS = "https://discord.com/api/users/@me/guilds"
ADMIN_BITS = 0x8 | 0x20                         # Administrator, Manage Server
BACK_TO = re.compile(r"/(?:transcripts/[A-Za-z0-9_-]{8,40}|servers(?:/\d{5,25}(?:/[a-z0-9-]{1,30}){0,2})?)")   # where login may return
# A stored transcript is SYKE's own escaped HTML, but it's still shown with scripts and frames shut off.
TRANSCRIPT_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; img-src https: data:; style-src 'unsafe-inline'; "
                               "media-src https:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
    "Cache-Control": "private, no-store", "X-Robots-Tag": "noindex, nofollow", "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}
RATE = (120, 60)                                # requests per window, seconds
CDN = "https://cdn.discordapp.com"


def avatar_url(user_id: int, avatar: str | None) -> str:
    if avatar:
        return f"{CDN}/avatars/{user_id}/{avatar}.{'gif' if avatar.startswith('a_') else 'png'}?size=128"
    return f"{CDN}/embed/avatars/{(int(user_id) >> 22) % 6}.png"


def icon_url(guild_id: int, icon: str | None) -> str | None:
    return f"{CDN}/icons/{guild_id}/{icon}.png?size=128" if icon else None


def is_admin_bits(entry: dict) -> bool:
    try:
        bits = int(entry.get("permissions") or 0)
    except (TypeError, ValueError):
        bits = 0
    return bool(entry.get("owner")) or bool(bits & ADMIN_BITS)


# --- what's switched on in a server --------------------------------------------------------------------------------

def _name(guild, channel_id) -> str | None:
    channel = guild.get_channel(int(channel_id)) if channel_id else None
    return f"#{channel.name}" if channel is not None else None


def systems(storage, guild) -> list[dict]:
    """Every SYKE system and whether it's on here, with a one-line detail. Read-only, no member data."""
    gid = guild.id
    cfg = lambda key: storage.get_config(gid, key)          # noqa: E731
    out = []

    def add(key, icon, name, on, detail="", group="Community"):
        out.append({"key": key, "icon": icon, "name": name, "on": bool(on), "detail": detail if on else "",
                    "group": group})

    welcome = cfg("welcome")
    add("welcome", "👋", "Welcome cards", welcome.get("channel"), _name(guild, welcome.get("channel")) or "",
        "Members")
    role_id, _, verify_channel, *_ = storage.verification(gid)
    add("verify", "✅", "Verification", role_id, _name(guild, verify_channel) or "", "Members")
    autorole = cfg("autorole")
    add("autorole", "🎭", "Auto-role", autorole.get("humans"), f"{len(autorole.get('humans') or [])} role(s)",
        "Members")
    tickets = cfg("tickets")
    kinds = tickets.get("kinds") or {"support": {"on": True}}
    on_kinds = [k for k, v in kinds.items() if (v or {}).get("on")]
    add("tickets", "🎫", "Tickets", tickets.get("channel"),
        " · ".join(filter(None, [_name(guild, tickets.get("channel")), ", ".join(on_kinds)])))
    menus = (cfg("rolemenus").get("menus") or {})
    add("rolemenus", "🏷️", "Role menus", menus, f"{len(menus)} menu(s)")
    colors = cfg("colors")
    add("colors", "🎨", "Colours", colors.get("roles"),
        " · ".join(filter(None, [f"{len(colors.get('roles') or [])} colours", _name(guild, colors.get("channel"))])))
    confess = cfg("confessions")
    add("confessions", "💭", "Confessions", confess.get("channel"), _name(guild, confess.get("channel")) or "", "Fun")
    counting = cfg("counting")
    add("counting", "🔢", "Counting", counting.get("channel"),
        " · ".join(filter(None, [_name(guild, counting.get("channel")), f"best {int(counting.get('best') or 0)}"])),
        "Fun")
    chain = cfg("wordchain")
    add("wordchain", "🔤", "Word chain", chain.get("channel"),
        " · ".join(filter(None, [_name(guild, chain.get("channel")), f"best {int(chain.get('best') or 0)}"])), "Fun")
    media = cfg("mediaonly").get("channels") or {}
    add("mediaonly", "📸", "Media-only channels", media, f"{len(media)} channel(s)")
    vm = cfg("voicemaster")
    add("voicemaster", "🔊", "VoiceMaster", vm.get("hub"), _name(guild, vm.get("hub")) or "")
    logs = cfg("logs")
    add("logs", "📜", "Logs", logs.get("messages"), _name(guild, logs.get("messages")) or "", "Safety")
    automod = cfg("automod")
    parts = [n for n, k in (("word filter", "filter_on"), ("anti-spam", "antispam"), ("invite block", "antiinvite"))
             if automod.get(k)]
    add("automod", "🧹", "Automod", parts, ", ".join(parts), "Safety")
    security = cfg("security")
    parts = [n for n, k in (("anti-nuke", "antinuke"), ("anti-raid", "antiraid")) if security.get(k)]
    add("security", "🛡️", "Protection", parts, ", ".join(parts), "Safety")
    add("backups", "💾", "Daily backups", cfg("serverbackup").get("auto"), "", "Safety")
    from .features import enabled
    yapping = storage.yap_channels(gid)
    add("yap", "🗣️", "Yap", enabled(storage, gid, "yap") and yapping, f"{len(yapping)} channel(s)", "SYKE")
    rewards = cfg("levels").get("rewards") or {}
    add("levels", "📈", "Chat levels", enabled(storage, gid, "levels"),
        f"{len(rewards)} reward role(s)" if rewards else "no reward roles yet")
    running = [g for g in storage.giveaways(gid, 20) if g["ended"] == 0]
    add("giveaways", "🎉", "Giveaways", running, f"{len(running)} running")
    return out


# --- the API -------------------------------------------------------------------------------------------------------

class PublicAPI:
    def __init__(self, bot) -> None:
        self.bot = bot
        self.settings = bot.settings
        base = self.settings.web_secret or ""
        # A separate key from the owner dashboard's, so the two kinds of session can never be swapped.
        self.secret = hmac.new(base.encode(), b"syke-public-dashboard", hashlib.sha256).hexdigest() if base else ""
        self.hits: dict[str, deque] = defaultdict(deque)
        self.perms: dict[tuple[int, int], tuple[float, bool]] = {}
        self.boards: dict[int, tuple[float, dict]] = {}
        self.names: dict[tuple[int, int], tuple[float, str, str]] = {}

    def add_routes(self, app: web.Application) -> None:
        g, p = app.router.add_get, app.router.add_post
        g(f"{PREFIX}/auth/login", self.login)
        g(f"{PREFIX}/auth/callback", self.callback)
        p(f"{PREFIX}/auth/logout", self.logout)
        g(f"{PREFIX}/me", self.me)
        g(f"{PREFIX}/servers", self.servers)
        g(f"{PREFIX}/servers/{{gid}}", self.server)
        g(f"{PREFIX}/servers/{{gid}}/settings", self.settings_get)
        app.router.add_patch(f"{PREFIX}/servers/{{gid}}/settings/{{section}}", self.settings_save)
        p(f"{PREFIX}/servers/{{gid}}/actions/{{name}}", self.action)
        g(f"{PREFIX}/servers/{{gid}}/me", self.my_page)
        p(f"{PREFIX}/servers/{{gid}}/me/colour", self.my_colour)
        app.router.add_put(f"{PREFIX}/servers/{{gid}}/me/birthday", self.my_birthday)
        app.router.add_get(f"{PREFIX}/servers/{{gid}}/me/look", self.my_look)
        app.router.add_put(f"{PREFIX}/servers/{{gid}}/me/look", self.my_wear)
        g(f"{PREFIX}/public/{{gid}}", self.public_boards)
        p(f"{PREFIX}/votes/{{gid}}/{{site}}", self.vote_hook)
        g(f"{PREFIX}/transcripts/{{tid}}", self.transcript_page)
        from .api_manage import add_routes as manage_routes
        manage_routes(self, app)
        from .api_owner import add_routes as owner_routes
        owner_routes(self, app)
        g(f"{PREFIX}/health", self.health)

    async def vote_hook(self, request: web.Request) -> web.Response:
        """A voting site telling SYKE someone voted (checked with the site's own password in votes.py)."""
        cog = self.bot.get_cog("Votes") if hasattr(self.bot, "get_cog") else None
        gid, site = request.match_info.get("gid", ""), request.match_info.get("site", "")
        if cog is None or not gid.isdigit():
            return self.json({"error": "Not found."}, 404)
        raw = await request.content.read(32_768)
        status, text = await cog.receive(int(gid), site[:24], request.headers, raw)
        return self.json({"ok": status < 300, "message": text}, status)

    # helpers

    @property
    def ready(self) -> bool:
        return bool(self.secret and self.settings.dashboard_url and self.settings.web_client_id)

    def redirect_uri(self) -> str:
        return f"{self.settings.dashboard_url}/api/auth/callback"

    @staticmethod
    def json(data, status: int = 200) -> web.Response:
        return web.json_response(data, status=status, headers={"Cache-Control": "no-store"})

    def limited(self, request: web.Request) -> bool:
        key = (request.headers.get("X-Forwarded-For", "").split(",")[0].strip() or request.remote or "?")
        now, window = time.monotonic(), self.hits[key]
        while window and now - window[0] > RATE[1]:
            window.popleft()
        window.append(now)
        return len(window) > RATE[0]

    def user(self, request: web.Request) -> dict | None:
        data = auth.unsign(self.secret, request.cookies.get(SESSION_COOKIE, ""), max_age=SESSION_TTL)
        if not data or not isinstance(data.get("u"), int):
            return None
        return data

    def snapshot(self, user_id: int) -> list[dict]:
        return list(self.bot.storage.get_config(0, f"dashuser:{user_id}").get("guilds") or [])

    async def member(self, guild, user_id: int):
        member = guild.get_member(user_id)
        if member is None:
            try:
                member = await guild.fetch_member(user_id)
            except discord.HTTPException:
                member = None
        return member

    async def is_admin(self, guild, user_id: int) -> bool:
        """Checked against Discord through the bot (cached a minute), never trusted from the browser."""
        if user_id in self.settings.owner_ids or guild.owner_id == user_id:
            return True
        key, now = (guild.id, user_id), time.monotonic()
        cached = self.perms.get(key)
        if cached and now - cached[0] < 60:
            return cached[1]
        member = await self.member(guild, user_id)
        perms = getattr(member, "guild_permissions", None)
        ok = bool(perms and (perms.administrator or perms.manage_guild))
        self.perms[key] = (now, ok)
        return ok

    def invite(self, guild_id: int | None = None) -> str:
        url = self.bot.invite_url() if hasattr(self.bot, "invite_url") else ""
        return f"{url}&guild_id={guild_id}&disable_guild_select=true" if guild_id and url else url

    # auth

    async def login(self, request: web.Request) -> web.Response:
        if not self.ready:
            return self.json({"error": "The dashboard isn't set up yet."}, 503)
        nonce = secrets.token_urlsafe(16)
        back = request.query.get("next", "")
        state = auth.sign(self.secret, {"n": nonce, "t": int(time.time()),
                                        **({"r": back} if BACK_TO.fullmatch(back) else {})})
        url = auth.OAUTH_AUTHORIZE + "?" + urlencode({
            "client_id": self.settings.web_client_id, "redirect_uri": self.redirect_uri(), "response_type": "code",
            "scope": SCOPE, "state": state, "prompt": "none"})
        response = web.HTTPFound(url)
        response.set_cookie(STATE_COOKIE, nonce, max_age=auth.STATE_TTL, httponly=True, secure=True,
                            samesite="Lax", path="/")
        raise response

    async def callback(self, request: web.Request) -> web.Response:
        if not self.ready:
            return self.json({"error": "The dashboard isn't set up yet."}, 503)
        state = auth.unsign(self.secret, request.query.get("state", ""), max_age=auth.STATE_TTL)
        nonce = request.cookies.get(STATE_COOKIE, "")
        if not state or not nonce or not hmac.compare_digest(str(state.get("n", "")), nonce):
            raise web.HTTPFound("/?login=expired")
        code = request.query.get("code", "")
        if not code:
            raise web.HTTPFound("/?login=cancelled")
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                token = await client.post(auth.OAUTH_TOKEN, data=auth.token_request(
                    self.settings.web_client_id, self.settings.web_client_secret, code, self.redirect_uri()),
                    headers={"Content-Type": "application/x-www-form-urlencoded"})
                token.raise_for_status()
                headers = {"Authorization": f"Bearer {token.json().get('access_token', '')}"}
                who = (await client.get(auth.OAUTH_USER, headers=headers)).raise_for_status().json()
                guilds = (await client.get(OAUTH_GUILDS, headers=headers)).raise_for_status().json()
        except (httpx.HTTPError, ValueError):
            log.warning("Dashboard login failed", exc_info=True)
            raise web.HTTPFound("/?login=failed")
        uid = int(who.get("id", 0))
        keep = [{"id": str(g.get("id")), "name": str(g.get("name", ""))[:100], "icon": g.get("icon"),
                 "owner": bool(g.get("owner")), "permissions": str(g.get("permissions") or "0")}
                for g in guilds if isinstance(g, dict)][:200]
        self.bot.storage.set_config(0, f"dashuser:{uid}", {"guilds": keep, "at": int(time.time())})
        session = auth.sign(self.secret, {"u": uid, "n": (who.get("global_name") or who.get("username") or "")[:80],
                                          "a": who.get("avatar"), "t": int(time.time())})
        back = str(state.get("r") or "")
        response = web.HTTPFound(back if BACK_TO.fullmatch(back) else "/servers")
        response.set_cookie(SESSION_COOKIE, session, max_age=SESSION_TTL, httponly=True, secure=True,
                            samesite="Lax", path="/")
        response.del_cookie(STATE_COOKIE, path="/")
        raise response

    def same_site(self, request: web.Request) -> bool:
        """Changes need our header (cross-site forms can't send it) and, when the browser says, our own origin."""
        origin = request.headers.get("Origin")
        return request.headers.get("X-Syke-Request") == "1" and (origin is None or origin == self.settings.dashboard_url)

    async def logout(self, request: web.Request) -> web.Response:
        if not self.same_site(request):
            return self.json({"error": "Bad request."}, 400)
        response = self.json({"ok": True})
        response.del_cookie(SESSION_COOKIE, path="/")
        return response

    # data

    async def health(self, request: web.Request) -> web.Response:
        return self.json({"ok": True, "ready": self.ready})

    async def me(self, request: web.Request) -> web.Response:
        if self.limited(request):
            return self.json({"error": "Slow down."}, 429)
        user = self.user(request)
        if user is None:
            return self.json({"user": None, "invite": self.invite()})
        return self.json({"user": {"id": str(user["u"]), "name": user.get("n") or "you",
                                   "avatar": avatar_url(user["u"], user.get("a")),
                                   "owner": user["u"] in self.settings.owner_ids}, "invite": self.invite()})

    async def servers(self, request: web.Request) -> web.Response:
        if self.limited(request):
            return self.json({"error": "Slow down."}, 429)
        user = self.user(request)
        if user is None:
            return self.json({"error": "Log in first."}, 401)
        mutual, addable = [], []
        for entry in self.snapshot(user["u"]):
            try:
                gid = int(entry["id"])
            except (KeyError, ValueError):
                continue
            guild = self.bot.get_guild(gid)
            card = {"id": str(gid), "name": entry.get("name"), "icon": icon_url(gid, entry.get("icon")),
                    "admin": is_admin_bits(entry)}
            if guild is not None:
                card.update(name=guild.name, icon=icon_url(gid, getattr(guild.icon, "key", None)) or card["icon"],
                            members=guild.member_count)
                mutual.append(card)
            elif card["admin"]:
                addable.append({**card, "invite": self.invite(gid)})
        mutual.sort(key=lambda c: (not c["admin"], (c["name"] or "").lower()))
        addable.sort(key=lambda c: (c["name"] or "").lower())
        return self.json({"servers": mutual, "addable": addable})

    async def server(self, request: web.Request) -> web.Response:
        if self.limited(request):
            return self.json({"error": "Slow down."}, 429)
        user = self.user(request)
        if user is None:
            return self.json({"error": "Log in first."}, 401)
        try:
            gid = int(request.match_info["gid"])
        except (KeyError, ValueError):
            return self.json({"error": "Not found."}, 404)
        guild = self.bot.get_guild(gid)
        if guild is None or not any(str(gid) == e.get("id") for e in self.snapshot(user["u"])):
            return self.json({"error": "SYKE isn't in that server, or you aren't."}, 404)
        admin = await self.is_admin(guild, user["u"])
        found = systems(self.bot.storage, guild)
        for system in found:
            if admin and system["key"] in settings_api.SYSTEM_SECTION:
                system["section"] = settings_api.SYSTEM_SECTION[system["key"]]
        if not admin:                                      # members see what the server offers, not the setup
            found = [{k: s[k] for k in ("key", "icon", "name", "on", "group")} for s in found if s["on"]]
        prefix = self.bot.prefix_for(gid) if hasattr(self.bot, "prefix_for") else "!"
        public = bool(self.bot.storage.get_config(gid, "dashboard").get("public"))
        return self.json({"server": {"id": str(gid), "name": guild.name, "members": guild.member_count,
                                     "icon": icon_url(gid, getattr(guild.icon, "key", None)), "prefix": prefix,
                                     "public": public},
                          "admin": admin, "systems": found})

    # admin settings

    async def admin_guild(self, request: web.Request, *, changing: bool = False):
        """(guild, user id) for an admin of the server in the URL, or a JSON error response to return."""
        if self.limited(request):
            return self.json({"error": "Slow down."}, 429)
        user = self.user(request)
        if user is None:
            return self.json({"error": "Log in first."}, 401)
        if changing and not self.same_site(request):
            return self.json({"error": "Bad request."}, 400)
        try:
            gid = int(request.match_info["gid"])
        except (KeyError, ValueError):
            return self.json({"error": "Not found."}, 404)
        guild = self.bot.get_guild(gid)
        if guild is None:
            return self.json({"error": "SYKE isn't in that server."}, 404)
        if not await self.is_admin(guild, user["u"]):
            return self.json({"error": "Only people with Manage Server can change SYKE's settings."}, 403)
        return guild, user["u"]

    async def settings_get(self, request: web.Request) -> web.Response:
        checked = await self.admin_guild(request)
        if isinstance(checked, web.Response):
            return checked
        guild, _ = checked
        storage = self.bot.storage
        return self.json({"sections": [settings_api.section_json(storage, guild, s) for s in settings_api.SECTIONS],
                          **settings_api.choices(guild)})

    async def settings_save(self, request: web.Request) -> web.Response:
        checked = await self.admin_guild(request, changing=True)
        if isinstance(checked, web.Response):
            return checked
        guild, uid = checked
        section = settings_api.BY_KEY.get(request.match_info.get("section", ""))
        if section is None:
            return self.json({"error": "Not found."}, 404)
        try:
            changes = await request.json()
        except ValueError:
            return self.json({"error": "Bad request."}, 400)
        if not isinstance(changes, dict) or len(changes) > 20:
            return self.json({"error": "Bad request."}, 400)
        member = await self.member(guild, uid)
        try:
            lines = settings_api.save(self.bot.storage, guild, member, section, changes)
        except settings_api.Invalid as problem:
            return self.json({"error": str(problem), "field": problem.field}, 422)
        if section.key == "general":
            getattr(self.bot, "_prefixes", {}).pop(guild.id, None)    # the bot caches prefixes
        if section.key == "tickets" and lines:                       # the panel shows the new look and types
            cog = getattr(self.bot, "get_cog", lambda _: None)("Tickets")
            if cog is not None:
                with contextlib.suppress(discord.HTTPException):
                    await cog.repost_panel(guild)
        await settings_api.audit(self.bot.storage, guild, uid, section, lines)
        return self.json({"section": settings_api.section_json(self.bot.storage, guild, section),
                          "changed": len(lines)})

    async def action(self, request: web.Request) -> web.Response:
        checked = await self.admin_guild(request, changing=True)
        if isinstance(checked, web.Response):
            return checked
        guild, _ = checked
        name = request.match_info.get("name", "")
        get_cog = getattr(self.bot, "get_cog", lambda _: None)
        prefix = self.bot.prefix_for(guild.id) if hasattr(self.bot, "prefix_for") else "!"
        try:
            if name == "tickets_panel":
                cog = get_cog("Tickets")
                done = cog is not None and await cog.repost_panel(guild) is not None
                missing = "Pick a ticket channel first."
            elif name == "confess_panel":
                cog = get_cog("Confessions")
                done = cog is not None and await cog.post_panel(guild) is not None
                missing = "Pick a confessions channel first."
            elif name == "voicemaster_setup":
                config = self.bot.storage.get_config(guild.id, "voicemaster")
                done = guild.get_channel(config.get("hub") or 0) is not None
                if not done:
                    category = await guild.create_category("🔊 Voice Channels", reason="VoiceMaster from the dashboard")
                    hub = await category.create_voice_channel("➕ Join to Create", reason="VoiceMaster from the dashboard")
                    self.bot.storage.update_config(guild.id, "voicemaster", hub=hub.id, category=category.id)
                    done = True
                missing = ""
            elif name == "verify_panel":
                from .verify import VerifySettings, post_panel
                current = VerifySettings.load(self.bot, guild.id)
                where = guild.get_channel(current.channel_id or current.panel_channel_id or 0)
                done = bool(current.role_id and where is not None)
                if done:
                    await post_panel(self.bot, guild, where, prefix)
                missing = "Pick a verified role and a verify channel first."
            else:
                return self.json({"error": "Not found."}, 404)
        except discord.HTTPException:
            return self.json({"error": "Discord refused. Check SYKE can post in that channel."}, 502)
        if not done:
            return self.json({"error": missing}, 409)
        return self.json({"ok": True})

    # ticket transcripts

    @staticmethod
    def note_page(title: str, text: str, status: int, link: tuple[str, str] | None = None) -> web.Response:
        button = (f'<a href="{html.escape(link[0])}">{html.escape(link[1])}</a>' if link else "")
        page = ("<!DOCTYPE html><html><head><meta charset='utf-8'><meta name='viewport' "
                "content='width=device-width,initial-scale=1'><title>SYKE</title><style>"
                "body{margin:0;min-height:100vh;display:grid;place-items:center;background:#150c24;color:#efe9fb;"
                "font:16px/1.5 system-ui,sans-serif}main{max-width:26rem;padding:2rem}h1{font-size:1.4rem;margin:0 0 .5rem}"
                "p{color:#bfb3d6;margin:0 0 1.25rem}a{display:inline-block;background:#5ef0c8;color:#150c24;"
                "font-weight:700;padding:.6rem 1.1rem;border-radius:999px;text-decoration:none}</style></head><body>"
                f"<main><h1>{html.escape(title)}</h1><p>{html.escape(text)}</p>{button}</main></body></html>")
        return web.Response(text=page, status=status, content_type="text/html", headers=TRANSCRIPT_HEADERS)

    async def transcript_page(self, request: web.Request) -> web.Response:
        """A closed ticket's conversation, for the member who opened it, the server's ticket roles and admins."""
        if self.limited(request):
            return self.note_page("Slow down", "Too many requests. Try again in a minute.", 429)
        tid = request.match_info.get("tid", "")
        record = self.bot.storage.transcript(tid) if re.fullmatch(r"[A-Za-z0-9_-]{8,40}", tid) else None
        if record is None:
            return self.note_page("Transcript not found", "This link is wrong, or the transcript was removed.", 404)
        user = self.user(request)
        if user is None:
            if not self.ready:
                return self.note_page("Not available", "The dashboard isn't set up yet.", 503)
            return self.note_page("Log in to read this transcript",
                                  "Only the person who opened the ticket and the server's staff can read it.", 401,
                                  (f"/api/auth/login?next=/transcripts/{tid}", "Log in with Discord"))
        if not await self.may_read_transcript(record, user["u"]):
            return self.note_page("This transcript isn't yours",
                                  "Only the person who opened the ticket and the server's staff can read it.", 403,
                                  ("/servers", "Back to your servers"))
        return web.Response(text=record["html"], content_type="text/html", headers=TRANSCRIPT_HEADERS)

    async def may_read_transcript(self, record: dict, user_id: int) -> bool:
        if user_id == int(record.get("opener_id") or 0) or user_id in self.settings.owner_ids:
            return True
        guild = self.bot.get_guild(int(record["guild_id"]))
        if guild is None:
            return False
        if await self.is_admin(guild, user_id):
            return True
        from .tickets import CONFIG, is_staff
        member = await self.member(guild, user_id)
        return member is not None and is_staff(member, self.bot.storage.get_config(guild.id, CONFIG))

    # member pages

    async def member_guild(self, request: web.Request, *, changing: bool = False):
        """(guild, member, user id) for someone in the server in the URL, or a JSON error response."""
        if self.limited(request):
            return self.json({"error": "Slow down."}, 429)
        user = self.user(request)
        if user is None:
            return self.json({"error": "Log in first."}, 401)
        if changing and not self.same_site(request):
            return self.json({"error": "Bad request."}, 400)
        try:
            gid = int(request.match_info["gid"])
        except (KeyError, ValueError):
            return self.json({"error": "Not found."}, 404)
        guild = self.bot.get_guild(gid)
        member = await self.member(guild, user["u"]) if guild is not None else None
        if member is None:
            return self.json({"error": "SYKE isn't in that server, or you aren't."}, 404)
        return guild, member, user["u"]

    async def my_page(self, request: web.Request) -> web.Response:
        checked = await self.member_guild(request)
        if isinstance(checked, web.Response):
            return checked
        guild, member, uid = checked
        return self.json(member_api.profile(self.bot, guild, member, uid))

    async def my_colour(self, request: web.Request) -> web.Response:
        checked = await self.member_guild(request, changing=True)
        if isinstance(checked, web.Response):
            return checked
        guild, member, uid = checked
        try:
            data = await request.json()
        except ValueError:
            return self.json({"error": "Bad request."}, 400)
        how = "random" if data.get("random") else "remove" if not data.get("role") else "pick"
        role_id = int(data["role"]) if how == "pick" and str(data.get("role")).isdigit() else None
        from . import colors
        said, _ = await colors.apply(self.bot.storage, guild, member, role_id, how)
        try:                                   # the cached member only catches up when Discord's update arrives
            fresh = await guild.fetch_member(uid)
        except (discord.HTTPException, AttributeError):
            fresh = member
        return self.json({"said": said.replace("**", ""), **member_api.profile(self.bot, guild, fresh, uid)})

    async def my_birthday(self, request: web.Request) -> web.Response:
        checked = await self.member_guild(request, changing=True)
        if isinstance(checked, web.Response):
            return checked
        guild, member, uid = checked
        try:
            data = await request.json()
        except ValueError:
            return self.json({"error": "Bad request."}, 400)
        if data.get("clear"):
            value = None
        else:
            value = member_api.valid_birthday(data.get("month"), data.get("day"))
            if value is None:
                return self.json({"error": "That date doesn't exist."}, 422)
        member_api.set_birthday(self.bot.storage, guild.id, uid, value)
        return self.json(member_api.profile(self.bot, guild, member, uid))

    async def my_look(self, request: web.Request) -> web.Response:
        checked = await self.member_guild(request)
        if isinstance(checked, web.Response):
            return checked
        guild, member, uid = checked
        return self.json(await member_api.look(self.bot, guild, member))

    async def my_wear(self, request: web.Request) -> web.Response:
        checked = await self.member_guild(request, changing=True)
        if isinstance(checked, web.Response):
            return checked
        guild, member, uid = checked
        try:
            data = await request.json()
        except ValueError:
            return self.json({"error": "Bad request."}, 400)
        wardrobe = self.bot.get_cog("MoneyWardrobe")
        if wardrobe is None:
            return self.json({"error": "Cosmetics aren't running right now."}, 503)
        if data.get("item"):
            if wardrobe.equip(guild, uid, str(data["item"])) is None:
                return self.json({"error": "You don't own that."}, 422)
        elif data.get("slot") in ("background", "frame", "title", "accent"):
            wardrobe.closet.wear(guild.id, uid, data["slot"], None)
        else:
            return self.json({"error": "Bad request."}, 400)
        return self.json(await member_api.look(self.bot, guild, member))

    # public leaderboards

    async def who(self, guild, user_id: int) -> tuple[str, str] | None:
        """(display name, avatar) for a member, cached ten minutes; None if they've left."""
        key, now = (guild.id, user_id), time.monotonic()
        cached = self.names.get(key)
        if cached and now - cached[0] < 600:
            return (cached[1], cached[2]) if cached[1] else None
        member = await self.member(guild, user_id)
        name = getattr(member, "display_name", "") if member is not None else ""
        avatar = getattr(getattr(member, "display_avatar", None), "url", "") if member is not None else ""
        self.names[key] = (now, name, avatar or avatar_url(user_id, None))
        return (name, avatar or avatar_url(user_id, None)) if name else None

    async def board(self, guild, title: str, unit: str, pairs) -> dict:
        hidden = self.bot.storage.optouts(guild.id)
        rows = []
        for user_id, value in pairs:
            if int(user_id) in hidden or not value:
                continue
            found = await self.who(guild, int(user_id))
            if found is None:
                continue
            rows.append({"rank": len(rows) + 1, "name": found[0], "avatar": found[1], "value": int(value)})
            if len(rows) == 10:
                break
        return {"title": title, "unit": unit, "rows": rows}

    async def public_boards(self, request: web.Request) -> web.Response:
        if self.limited(request):
            return self.json({"error": "Slow down."}, 429)
        try:
            gid = int(request.match_info["gid"])
        except (KeyError, ValueError):
            return self.json({"error": "Not found."}, 404)
        guild = self.bot.get_guild(gid)
        if guild is None or not self.bot.storage.get_config(gid, "dashboard").get("public"):
            return self.json({"error": "This server's leaderboards aren't public."}, 404)
        cached = self.boards.get(gid)
        if cached and time.monotonic() - cached[0] < 60:
            return self.json(cached[1])
        storage = self.bot.storage

        def top(key):
            scores = storage.get_config(gid, key).get("scores") or {}
            return sorted(scores.items(), key=lambda kv: -int(kv[1]))[:30]
        badges = storage._read("SELECT user_id, COUNT(*) FROM achievements WHERE guild_id = ? GROUP BY user_id "
                               "ORDER BY COUNT(*) DESC LIMIT 30", (gid,))
        data = {"server": {"id": str(gid), "name": guild.name, "members": guild.member_count,
                           "icon": icon_url(gid, getattr(guild.icon, "key", None))},
                "boards": [await self.board(guild, "Top counters", "numbers", top("counting")),
                           await self.board(guild, "Word chain", "words", top("wordchain")),
                           await self.board(guild, "Badge collectors", "badges", badges)]}
        self.boards[gid] = (time.monotonic(), data)
        return self.json(data)
