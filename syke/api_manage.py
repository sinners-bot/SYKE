"""Dashboard pages that manage lists rather than single settings: the colour list, role menus, embeds and open
tickets. Admins only (Manage Server, checked through the bot); every change is posted to the server's log.

    GET  /servers/{id}/colours          POST /servers/{id}/colours (add)        DELETE /servers/{id}/colours/{role}
    POST /servers/{id}/colours/defaults POST /servers/{id}/colours/panel {channel}
    GET  /servers/{id}/rolemenus        POST /servers/{id}/rolemenus (create)   PATCH|DELETE /servers/{id}/rolemenus/{n}
    POST /servers/{id}/embeds/send      PUT  /servers/{id}/embeds/saved         (templates)
    GET  /servers/{id}/tickets          POST /servers/{id}/tickets/{ticket}/close|reopen|delete
"""

from __future__ import annotations

import contextlib
import re

import discord
from aiohttp import web

from . import colors
from .moderation import embed as card

HEX = re.compile(r"^#?([0-9a-fA-F]{6})$")
URL = re.compile(r"^https?://\S+$")
MAX_TEMPLATES = 25
LIMITS = {"title": 256, "description": 4096, "footer": 2048, "author": 256, "content": 2000}


class Problem(Exception):
    def __init__(self, message: str, field: str | None = None, status: int = 422) -> None:
        super().__init__(message)
        self.field, self.status = field, status


def _hex(value, field: str) -> int | None:
    if value in (None, ""):
        return None
    match = HEX.match(str(value).strip())
    if not match:
        raise Problem("Use a hex colour like #8b5cf6.", field)
    return int(match[1], 16)


def _url(value, field: str) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    if not URL.match(text) or len(text) > 1000:
        raise Problem("Use a full link starting with https://.", field)
    return text


def postable(guild, channel_id) -> discord.abc.GuildChannel:
    channel = guild.get_channel(int(channel_id)) if str(channel_id or "").isdigit() else None
    if channel is None or channel.type not in (discord.ChannelType.text, discord.ChannelType.news):
        raise Problem("Pick a text channel from this server.", "channel")
    perms = channel.permissions_for(guild.me)
    if not (perms.send_messages and perms.embed_links):
        raise Problem(f"SYKE can't post in #{channel.name}. Give it Send Messages and Embed Links there.", "channel")
    return channel


async def audit(api, guild, user_id: int, title: str, lines: list[str]) -> None:
    from .api_settings import Section, audit as post
    await post(api.bot.storage, guild, user_id, Section("x", "", title, ""), lines)


# --- embeds -----------------------------------------------------------------------------------------------------------

def build_embed(data: dict) -> tuple[str | None, discord.Embed | None, discord.ui.View | None]:
    """Content, embed and link buttons from the builder's JSON, with Discord's limits checked."""
    if not isinstance(data, dict):
        raise Problem("Bad request.", status=400)
    content = str(data.get("content") or "").strip()[:LIMITS["content"]] or None
    spec = data.get("embed") or {}
    title = str(spec.get("title") or "").strip()
    description = str(spec.get("description") or "").strip()
    for key in ("title", "description"):
        if len(str(spec.get(key) or "")) > LIMITS[key]:
            raise Problem(f"The {key} can be {LIMITS[key]} characters at most.", key)
    out = discord.Embed(title=title or None, description=description or None,
                        colour=discord.Colour(_hex(spec.get("colour"), "colour") or 0x8B5CF6),
                        url=_url(spec.get("url"), "url"))
    author = str(spec.get("author") or "").strip()
    if author:
        out.set_author(name=author[:LIMITS["author"]], icon_url=_url(spec.get("author_icon"), "author_icon"))
    footer = str(spec.get("footer") or "").strip()
    if footer:
        out.set_footer(text=footer[:LIMITS["footer"]], icon_url=_url(spec.get("footer_icon"), "footer_icon"))
    image, thumb = _url(spec.get("image"), "image"), _url(spec.get("thumbnail"), "thumbnail")
    if image:
        out.set_image(url=image)
    if thumb:
        out.set_thumbnail(url=thumb)
    fields = spec.get("fields") or []
    if not isinstance(fields, list) or len(fields) > 25:
        raise Problem("25 fields at most.", "fields")
    for f in fields:
        name, value = str(f.get("name") or "").strip(), str(f.get("value") or "").strip()
        if not name or not value:
            raise Problem("Every field needs a name and a value.", "fields")
        if len(name) > 256 or len(value) > 1024:
            raise Problem("Field names are 256 characters at most, values 1024.", "fields")
        out.add_field(name=name, value=value, inline=bool(f.get("inline")))
    if spec.get("timestamp"):
        out.timestamp = discord.utils.utcnow()
    has_embed = bool(title or description or image or fields or author)
    if has_embed and len(out) > 6000:
        raise Problem("All the embed's text together can be 6,000 characters at most.")
    buttons = data.get("buttons") or []
    if not isinstance(buttons, list) or len(buttons) > 5:
        raise Problem("5 buttons at most.", "buttons")
    view = None
    if buttons:
        view = discord.ui.View(timeout=None)
        for b in buttons:
            label, link = str(b.get("label") or "").strip()[:80], _url(b.get("url"), "buttons")
            if not label or not link:
                raise Problem("Every button needs a label and a link.", "buttons")
            view.add_item(discord.ui.Button(label=label, url=link))
    if not content and not has_embed:
        raise Problem("Write something first: a message, a title or a description.")
    return content, (out if has_embed else None), view


async def find_own_message(api, guild, link: str):
    """A message SYKE sent in this server, from its link."""
    match = re.search(r"channels/(\d+)/(\d+)/(\d+)", link or "")
    if not match or int(match[1]) != guild.id:
        raise Problem("Paste the link to a message in this server (right-click it → Copy Message Link).", "link")
    channel = guild.get_channel(int(match[2]))
    if channel is None:
        raise Problem("That message's channel is gone.", "link")
    try:
        message = await channel.fetch_message(int(match[3]))
    except discord.HTTPException:
        raise Problem("SYKE can't find that message.", "link") from None
    me = getattr(guild.me, "id", None)
    if getattr(message.author, "id", None) != me:
        raise Problem("SYKE can only edit its own messages.", "link")
    return message


# --- routes -----------------------------------------------------------------------------------------------------------

def add_routes(api, app: web.Application) -> None:
    prefix = "/api/v1/servers/{gid}"
    r = app.router

    def guarded(handler, changing: bool = False, raw: bool = False):
        """Admins only; Problems become JSON errors. raw handlers read the request body themselves (uploads)."""
        async def run(request: web.Request) -> web.Response:
            checked = await api.admin_guild(request, changing=changing)
            if isinstance(checked, web.Response):
                return checked
            guild, uid = checked
            try:
                body = await request.json() if changing and not raw and request.can_read_body else {}
            except ValueError:
                return api.json({"error": "Bad request."}, 400)
            try:
                return api.json(await handler(request, guild, uid, body if isinstance(body, dict) else {}))
            except Problem as problem:
                return api.json({"error": str(problem), "field": problem.field}, problem.status)
            except discord.Forbidden:
                return api.json({"error": "Discord says SYKE isn't allowed to do that. Check its role and "
                                          "permissions."}, 403)
            except discord.HTTPException as error:
                return api.json({"error": f"Discord refused: {getattr(error, 'text', '') or error.status}."}, 502)
        return run

    # colours

    async def colours_get(request, guild, uid, body):
        cfg = colors.config(api.bot.storage, guild.id)
        from .api_member import colour_json
        return {"palette": [colour_json(role) for role in colors.palette(api.bot.storage, guild)],
                "channel": str(cfg["channel"]) if cfg.get("channel") else None,
                "gradients": colors.gradients_allowed(guild), "max": colors.MAX_COLOURS}

    async def colours_add(request, guild, uid, body):
        first, second = _hex(body.get("colour"), "colour"), _hex(body.get("colour2"), "colour2")
        holo = bool(body.get("holographic"))
        if first is None and not holo:
            raise Problem("Pick a colour.", "colour")
        if (second is not None or holo) and not colors.gradients_allowed(guild):
            raise Problem("Gradients need Boost Level 2.", "colour2")
        from .boosts import HOLOGRAPHIC
        style = HOLOGRAPHIC if holo else (first, second, None)
        ids = [int(x) for x in colors.config(api.bot.storage, guild.id).get("roles") or []]
        if len(ids) >= colors.MAX_COLOURS:
            raise Problem(f"{colors.MAX_COLOURS} colours at most. Delete one first.")
        name = (str(body.get("name") or "").strip() or colors.describe(style))[:90]
        if "@" in name:
            raise Problem("No @ in colour names.", "name")
        extra = {k: discord.Colour(v) for k, v in (("secondary_colour", style[1]), ("tertiary_colour", style[2]))
                 if v is not None}
        role = await guild.create_role(name=name, colour=discord.Colour(style[0] or 1),
                                       permissions=discord.Permissions.none(), reason="Colour added on the dashboard",
                                       **extra)
        ids.append(role.id)
        api.bot.storage.update_config(guild.id, colors.CONFIG, roles=ids)
        from .rolemenus import live_positions
        await colors.lift(guild, [role], await live_positions(guild))
        await colors.refresh_panel(api.bot, guild, api.bot.prefix_for(guild.id))
        await audit(api, guild, uid, "Colours", [f"Added **{name}** ({colors.describe(style)})"])
        return await colours_get(request, guild, uid, body)

    async def colours_delete(request, guild, uid, body):
        role_id = int(request.match_info.get("role", "0") or 0)
        ids = [int(x) for x in colors.config(api.bot.storage, guild.id).get("roles") or []]
        if role_id not in ids:
            raise Problem("That colour isn't in the list.", status=404)
        api.bot.storage.update_config(guild.id, colors.CONFIG, roles=[x for x in ids if x != role_id])
        role = guild.get_role(role_id)
        name = getattr(role, "name", "a colour")
        if role is not None:
            with contextlib.suppress(discord.HTTPException):
                await role.delete(reason="Colour deleted on the dashboard")
        await colors.refresh_panel(api.bot, guild, api.bot.prefix_for(guild.id))
        await audit(api, guild, uid, "Colours", [f"Deleted **{name}**"])
        return await colours_get(request, guild, uid, body)

    async def colours_defaults(request, guild, uid, body):
        roles, made = await colors.make_defaults(api.bot, guild)
        await colors.refresh_panel(api.bot, guild, api.bot.prefix_for(guild.id))
        await audit(api, guild, uid, "Colours", [f"Added the default colours ({made} new roles)"])
        return await colours_get(request, guild, uid, body)

    async def colours_panel(request, guild, uid, body):
        channel = postable(guild, body.get("channel"))
        if not colors.palette(api.bot.storage, guild):
            raise Problem("Add some colours first.")
        await colors.post_panel(api.bot, guild, channel, api.bot.prefix_for(guild.id))
        await audit(api, guild, uid, "Colours", [f"Posted the colour menu in <#{channel.id}>"])
        return await colours_get(request, guild, uid, body)

    r.add_get(f"{prefix}/colours", guarded(colours_get))
    r.add_post(f"{prefix}/colours", guarded(colours_add, True))
    r.add_delete(f"{prefix}/colours/{{role}}", guarded(colours_delete, True))
    r.add_post(f"{prefix}/colours/defaults", guarded(colours_defaults, True))
    r.add_post(f"{prefix}/colours/panel", guarded(colours_panel, True))

    # role menus

    def menus_cog():
        cog = api.bot.get_cog("RoleMenus") if hasattr(api.bot, "get_cog") else None
        if cog is None:
            raise Problem("Role menus are offline right now.", status=503)
        return cog

    def menu_json(guild, number, menu):
        look = dict(menu.get("look") or {})
        from .api_studio import corner_of, hex_of
        return {"number": int(number), "channel": str(menu.get("channel")), "title": menu.get("title") or "",
                "look": {"title": "", "text": "", "colour": hex_of(look.get("colour") or menu.get("colour")),
                         "image": look.get("image") or "", "thumbnail": corner_of(look.get("thumbnail")),
                         "footer": look.get("footer") or "", "nofooter": bool(look.get("nofooter"))},
                "text": menu.get("text") or "", "style": menu.get("style") or "buttons",
                "exclusive": bool(menu.get("exclusive")),
                "items": [{"role": str(i["role"]), "emoji": i.get("emoji") or "", "label": i.get("label") or ""}
                          for i in menu.get("items") or []],
                "posted": bool(menu.get("message"))}

    async def menus_get(request, guild, uid, body):
        data = menus_cog().data(guild.id)
        from .rolemenus import MAX_ITEMS, MAX_MENUS
        return {"menus": [menu_json(guild, n, m) for n, m in sorted(data["menus"].items(), key=lambda x: int(x[0]))],
                "maxMenus": MAX_MENUS, "maxItems": MAX_ITEMS}

    async def clean_menu(guild, uid, body, old: dict | None) -> dict:
        from .rolemenus import MAX_ITEMS, emoji_reachable, parse_emoji, role_issue
        title = str(body.get("title") if "title" in body else (old or {}).get("title", "")).strip()
        if not title or len(title) > 200:
            raise Problem("Give it a title (200 characters at most).", "title")
        text = str(body.get("text") if "text" in body else (old or {}).get("text", ""))[:1500]
        style = body.get("style", (old or {}).get("style", "buttons"))
        if style not in ("buttons", "dropdown", "reactions"):
            raise Problem("Pick buttons, a dropdown or reactions.", "style")
        items = body.get("items") if "items" in body else (old or {}).get("items", [])
        if not isinstance(items, list) or len(items) > MAX_ITEMS:
            raise Problem(f"{MAX_ITEMS} roles at most.", "items")
        member = await api.member(guild, uid)
        cleaned, seen = [], set()
        for item in items:
            role = guild.get_role(int(item.get("role"))) if str(item.get("role") or "").isdigit() else None
            if role is None:
                raise Problem("Pick a role for every row.", "items")
            if role.id in seen:
                raise Problem(f"{role.name} is in the menu twice.", "items")
            issue = role_issue(role, guild, author=member)
            if issue:
                raise Problem(issue.replace("**", ""), "items")
            emoji, error = parse_emoji(item.get("emoji"), guild)
            if error:
                raise Problem(error.replace("**", ""), "items")
            if not emoji_reachable(api.bot, guild, emoji):
                raise Problem(f"The emoji for {role.name} is from a server SYKE isn't in. Pick one from this server.",
                              "items")
            if style == "reactions" and not emoji:
                raise Problem("Reaction menus need an emoji on every role.", "items")
            seen.add(role.id)
            cleaned.append({"role": role.id, "emoji": emoji, "label": str(item.get("label") or role.name)[:80]})
        out = {"title": title, "text": text, "style": style,
               "exclusive": bool(body.get("exclusive", (old or {}).get("exclusive", False))), "items": cleaned}
        if isinstance(body.get("look"), dict):
            from .api_studio import menu_look
            out["look"] = menu_look(body["look"])
        return out

    async def menus_create(request, guild, uid, body):
        from .rolemenus import MAX_MENUS, menu_embed, menu_view
        cog = menus_cog()
        data = cog.data(guild.id)
        if len(data["menus"]) >= MAX_MENUS:
            raise Problem(f"{MAX_MENUS} menus at most. Delete one first.")
        channel = postable(guild, body.get("channel"))
        menu = await clean_menu(guild, uid, body, None)
        number = int(data.get("next") or 1)
        menu["channel"] = channel.id
        sent = await channel.send(embed=menu_embed(menu, guild), view=menu_view(number, menu, guild))
        if menu["style"] == "reactions":
            for item in menu["items"]:
                with contextlib.suppress(discord.HTTPException):
                    await sent.add_reaction(item["emoji"])
        menu["message"] = sent.id
        data["menus"][str(number)] = menu
        data["next"] = number + 1
        cog.save(guild.id, data)
        await audit(api, guild, uid, "Role menus", [f"Posted menu #{number} **{menu['title']}** in <#{channel.id}>"])
        return await menus_get(request, guild, uid, body)

    async def menus_update(request, guild, uid, body):
        cog = menus_cog()
        data = cog.data(guild.id)
        number = request.match_info.get("n", "")
        old = data["menus"].get(number)
        if old is None:
            raise Problem("That menu doesn't exist.", status=404)
        menu = {**old, **await clean_menu(guild, uid, body, old)}
        data["menus"][number] = menu
        cog.save(guild.id, data)
        problem = await cog.refresh(guild, int(number), menu)
        await audit(api, guild, uid, "Role menus", [f"Edited menu #{number} **{menu['title']}**"])
        out = await menus_get(request, guild, uid, body)
        if problem:
            out["warning"] = problem
        return out

    async def menus_delete(request, guild, uid, body):
        cog = menus_cog()
        data = cog.data(guild.id)
        number = request.match_info.get("n", "")
        menu = data["menus"].pop(number, None)
        if menu is None:
            raise Problem("That menu doesn't exist.", status=404)
        cog.save(guild.id, data)
        channel = guild.get_channel(menu.get("channel") or 0)
        if channel is not None and menu.get("message"):
            with contextlib.suppress(discord.HTTPException):
                await channel.get_partial_message(menu["message"]).delete()
        await audit(api, guild, uid, "Role menus", [f"Deleted menu #{number} **{menu.get('title', '')}**"])
        return await menus_get(request, guild, uid, body)

    r.add_get(f"{prefix}/rolemenus", guarded(menus_get))
    r.add_post(f"{prefix}/rolemenus", guarded(menus_create, True))
    r.add_patch(f"{prefix}/rolemenus/{{n}}", guarded(menus_update, True))
    r.add_delete(f"{prefix}/rolemenus/{{n}}", guarded(menus_delete, True))

    # embeds

    async def embeds_saved(request, guild, uid, body):
        return {"saved": api.bot.storage.get_config(guild.id, "dashembeds").get("saved") or []}

    async def embeds_save(request, guild, uid, body):
        saved = body.get("saved")
        if not isinstance(saved, list) or len(saved) > MAX_TEMPLATES:
            raise Problem(f"{MAX_TEMPLATES} saved embeds at most.")
        clean = []
        for item in saved:
            name = str(item.get("name") or "").strip()[:60]
            if not name:
                raise Problem("Every saved embed needs a name.", "name")
            build_embed(item.get("data") or {})                    # only keep embeds that would post
            clean.append({"name": name, "data": item.get("data")})
        api.bot.storage.update_config(guild.id, "dashembeds", saved=clean)
        return {"saved": clean}

    async def embeds_send(request, guild, uid, body):
        content, built, view = build_embed(body)
        kwargs = {"content": content, "embed": built, "allowed_mentions": discord.AllowedMentions.none()}
        if view is not None:
            kwargs["view"] = view
        if body.get("link"):
            message = await find_own_message(api, guild, body["link"])
            await message.edit(**kwargs)
            await audit(api, guild, uid, "Embeds", [f"Edited [a message]({message.jump_url})"])
            return {"ok": True, "url": message.jump_url, "edited": True}
        channel = postable(guild, body.get("channel"))
        sent = await channel.send(**kwargs)
        await audit(api, guild, uid, "Embeds", [f"Posted [an embed]({sent.jump_url}) in <#{channel.id}>"])
        return {"ok": True, "url": sent.jump_url, "edited": False}

    async def embeds_load(request, guild, uid, body):
        """Read one of SYKE's messages back into the builder, to edit it."""
        message = await find_own_message(api, guild, request.query.get("link", ""))
        e = message.embeds[0] if message.embeds else None
        spec = {}
        if e is not None:
            spec = {"title": e.title or "", "description": e.description or "",
                    "colour": f"#{e.colour.value:06x}" if e.colour else "#8b5cf6", "url": e.url or "",
                    "author": e.author.name or "" if e.author else "", "footer": e.footer.text or "" if e.footer else "",
                    "image": e.image.url or "" if e.image else "", "thumbnail": e.thumbnail.url or "" if e.thumbnail
                    else "", "fields": [{"name": f.name, "value": f.value, "inline": f.inline} for f in e.fields],
                    "timestamp": bool(e.timestamp)}
        buttons = [{"label": c.label, "url": c.url} for row in message.components
                   for c in getattr(row, "children", []) if getattr(c, "url", None)]
        return {"content": message.content or "", "embed": spec, "buttons": buttons}

    r.add_get(f"{prefix}/embeds/saved", guarded(embeds_saved))
    r.add_put(f"{prefix}/embeds/saved", guarded(embeds_save, True))
    r.add_post(f"{prefix}/embeds/send", guarded(embeds_send, True))
    r.add_get(f"{prefix}/embeds/message", guarded(embeds_load))

    # tickets

    def tickets_cog():
        cog = api.bot.get_cog("Tickets") if hasattr(api.bot, "get_cog") else None
        if cog is None:
            raise Problem("Tickets are offline right now.", status=503)
        return cog

    def ticket_row(guild, channel_id, t: dict) -> dict:
        opener = guild.get_member(int(t.get("user") or 0))
        claimed = guild.get_member(int(t.get("claimed") or 0)) if t.get("claimed") else None
        closer = guild.get_member(int(t.get("closed_by") or 0)) if t.get("closed_by") else None
        return {"thread": str(channel_id), "number": int(t.get("n") or 0), "kind": t.get("kind") or "support",
                "topic": t.get("topic") or "", "at": int(t.get("at") or 0),
                "member": getattr(opener, "display_name", None) or "Someone who left",
                "claimed": getattr(claimed, "display_name", None),
                "closed_at": int(t.get("closed_at") or 0) or None,
                "closed_by": getattr(closer, "display_name", None), "reason": t.get("reason") or None,
                "url": f"https://discord.com/channels/{guild.id}/{channel_id}"}

    async def tickets_get(request, guild, uid, body):
        config = tickets_cog().config(guild.id)
        newest = sorted((config.get("open") or {}).items(), key=lambda kv: -float(kv[1].get("at") or 0))
        closed = sorted((config.get("closed") or {}).items(), key=lambda kv: -float(kv[1].get("closed_at") or 0))
        past = []
        for t in api.bot.storage.transcripts(guild.id, 30):
            opener = guild.get_member(int(t.get("opener_id") or 0))
            past.append({"id": t["id"], "number": int(t.get("number") or 0), "name": t.get("name") or "",
                         "member": getattr(opener, "display_name", None) or "Someone who left",
                         "messages": int(t.get("messages") or 0), "at": int(t.get("created_at") or 0),
                         "url": f"/transcripts/{t['id']}"})
        return {"open": [ticket_row(guild, cid, t) for cid, t in newest],
                "closed": [ticket_row(guild, cid, t) for cid, t in closed], "transcripts": past,
                "channel": str(config["channel"]) if config.get("channel") else None,
                "mode": "threads" if config.get("mode") == "threads" else "channels",
                "counter": int(config.get("counter") or 0)}

    async def ticket_channel(guild, ticket_id: int):
        channel = guild.get_channel(ticket_id) or (guild.get_thread(ticket_id) if hasattr(guild, "get_thread") else None)
        if channel is None:
            try:
                channel = await api.bot.fetch_channel(ticket_id)
            except discord.NotFound:
                raise Problem("That ticket's channel is gone.", status=404) from None
        return channel

    def ticket_id(request) -> int:
        raw = request.match_info.get("thread", "0") or "0"
        if not raw.isdigit():
            raise Problem("That isn't a ticket.", status=404)
        return int(raw)

    async def tickets_close(request, guild, uid, body):
        cog = tickets_cog()
        tid = ticket_id(request)
        if str(tid) not in (cog.config(guild.id).get("open") or {}):
            raise Problem("That ticket isn't open.", status=404)
        thread = await ticket_channel(guild, tid)
        closer = await api.member(guild, uid)
        reason = (str(body.get("reason") or "").strip()[:300] or "Closed on the dashboard")
        said = await cog.close_ticket(thread, closer, reason)
        await audit(api, guild, uid, "Tickets", [f"Closed ticket <#{tid}>: {reason}"])
        out = await tickets_get(request, guild, uid, body)
        out["said"] = said
        return out

    async def tickets_reopen(request, guild, uid, body):
        cog = tickets_cog()
        tid = ticket_id(request)
        if str(tid) not in (cog.config(guild.id).get("closed") or {}):
            raise Problem("That ticket isn't closed.", status=404)
        said = await cog.reopen(await ticket_channel(guild, tid), await api.member(guild, uid))
        await audit(api, guild, uid, "Tickets", [f"Reopened ticket <#{tid}>"])
        out = await tickets_get(request, guild, uid, body)
        out["said"] = said
        return out

    async def tickets_delete(request, guild, uid, body):
        cog = tickets_cog()
        tid = ticket_id(request)
        record = (cog.config(guild.id).get("closed") or {}).get(str(tid))
        if record is None:
            raise Problem("Only closed tickets can be deleted. Close it first.", status=404)
        said = await cog.delete_ticket(await ticket_channel(guild, tid), await api.member(guild, uid))
        await audit(api, guild, uid, "Tickets", [f"Deleted ticket #{int(record.get('n') or 0):04d}"])
        out = await tickets_get(request, guild, uid, body)
        out["said"] = said
        return out

    r.add_get(f"{prefix}/tickets", guarded(tickets_get))
    r.add_post(f"{prefix}/tickets/{{thread}}/close", guarded(tickets_close, True))
    r.add_post(f"{prefix}/tickets/{{thread}}/reopen", guarded(tickets_reopen, True))
    r.add_post(f"{prefix}/tickets/{{thread}}/delete", guarded(tickets_delete, True))

    from .api_extra import add_routes as extra_routes
    extra_routes(api, app, guarded)
    from .api_studio import add_routes as studio_routes
    studio_routes(api, app, guarded)
    from .api_company import add_routes as company_routes
    company_routes(api, app, guarded)
