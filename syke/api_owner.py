"""The dashboard's owner panel: everything the old owner site does, as JSON for the dashboard's /owner pages.

Owners only (settings.owner_ids), checked on every request from the signed dashboard session; changes also need
the dashboard's own header and origin. It reuses the old site's helpers (`bot.web`, the WebDashboard) so both
show the same things: servers and their activity, channels with live chat (polled: the website's proxy doesn't
carry WebSockets), search, media, reactions, member profiles, the alt and raid scan, SYKE's memory, SYKE Inc.,
announcements, the live feed and DMs.

    GET  /owner                                          every server, with totals
    GET  /owner/servers/{gid}                            overview, channels, settings
    GET  /owner/servers/{gid}/layout                     the channel sidebar (with voice) and the member list
    POST /owner/servers/{gid}/settings                   {prefix, timezone} | {track} | {untrack}
    POST /owner/servers/{gid}/moderate                   {user, action, duration, reason, kinds}
    POST /owner/servers/{gid}/{rescan|clear|leave}
    GET  /owner/servers/{gid}/emojis
    GET  /owner/servers/{gid}/members/{uid}
    GET  /owner/servers/{gid}/alts
    GET  /owner/servers/{gid}/memory                     POST .../memory/remove {kind, value} · POST .../memory/export
    GET  /owner/servers/{gid}/memory/exports/{name}      the export file itself
    GET  /owner/servers/{gid}/economy
    GET  /owner/servers/{gid}/announce                   POST it: {channel, title, body}
    GET  /owner/servers/{gid}/channels/{cid}/messages    ?before= | ?after= | ?around=
    GET  /owner/servers/{gid}/channels/{cid}/events      ?since=<seq>: new, edited, deleted, reactions
    GET  /owner/servers/{gid}/channels/{cid}/media       ?before=
    GET  /owner/servers/{gid}/channels/{cid}/messages/{mid}/reactions
    POST /owner/servers/{gid}/channels/{cid}/say         {content, reply_to, ping}
    GET  /owner/servers/{gid}/search                     ?q=&channel=&here=&sort=&skip=
    GET  /owner/servers/{gid}/suggest                    ?f=from|mentions|in&q=
    GET  /owner/live                                     ?guild=&since=
    GET  /owner/dms                                      GET /owner/dms/{uid} ?before= | ?after=
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time
from collections import defaultdict
from datetime import datetime, timezone

import discord
from aiohttp import web

from . import blacklist

log = logging.getLogger("syke.owner")

PREFIX = "/api/v1/owner"
REF_BUDGET = 15


class Refused(Exception):
    def __init__(self, text: str, status: int = 422) -> None:
        super().__init__(text)
        self.status = status


# ── JSON for Discord things ────────────────────────────────────────────────

def _avatar(user) -> str | None:
    return getattr(getattr(user, "display_avatar", None), "url", None)


def _colour(member) -> str | None:
    value = getattr(getattr(member, "colour", None), "value", 0) or 0
    return f"#{value:06x}" if value else None


def person(user, uid: int | None = None) -> dict:
    if user is None:
        return {"id": str(uid or 0), "name": f"User {uid}" if uid else "Someone", "avatar": None, "colour": None,
                "bot": False}
    return {"id": str(user.id), "name": getattr(user, "display_name", None) or getattr(user, "name", "Someone"),
            "avatar": _avatar(user), "colour": _colour(user), "bot": bool(getattr(user, "bot", False))}


def _media_kind(content_type: str, url: str) -> str:
    ct = (content_type or "").lower()
    if ct.startswith("image") or re.search(r"\.(png|jpe?g|gif|webp)(\?|$)", url or "", re.I):
        return "image"
    if ct.startswith("video"):
        return "video"
    if ct.startswith("audio"):
        return "audio"
    return "file"


def attachment_json(a) -> dict:
    return {"url": a.url, "name": getattr(a, "filename", "file"), "type": _media_kind(a.content_type or "", a.url),
            "size": getattr(a, "size", 0) or 0, "width": getattr(a, "width", None), "height": getattr(a, "height", None),
            "spoiler": bool(getattr(a, "is_spoiler", lambda: False)())}


def embed_json(e) -> dict:
    def url_of(obj):
        return getattr(obj, "url", None) or getattr(obj, "proxy_url", None)

    author = getattr(e, "author", None)
    footer = getattr(e, "footer", None)
    colour = getattr(e, "colour", None)
    return {
        "type": getattr(e, "type", "rich"),
        "title": getattr(e, "title", None), "url": getattr(e, "url", None),
        "description": getattr(e, "description", None),
        "colour": f"#{colour.value:06x}" if colour is not None and getattr(colour, "value", None) is not None else None,
        "author": {"name": author.name, "url": getattr(author, "url", None), "icon": getattr(author, "icon_url", None)}
        if author is not None and getattr(author, "name", None) else None,
        "fields": [{"name": f.name, "value": f.value, "inline": bool(f.inline)} for f in getattr(e, "fields", []) or []],
        "image": url_of(getattr(e, "image", None)), "thumbnail": url_of(getattr(e, "thumbnail", None)),
        "video": url_of(getattr(e, "video", None)),
        "footer": {"text": footer.text, "icon": getattr(footer, "icon_url", None)}
        if footer is not None and getattr(footer, "text", None) else None,
        "timestamp": e.timestamp.timestamp() if getattr(e, "timestamp", None) else None,
        "provider": getattr(getattr(e, "provider", None), "name", None),
    }


def components_json(components) -> list[dict]:
    """Buttons, menus, text and pictures of a message's components (classic rows and Components V2), flattened."""
    from .web import _ctype, walk_components
    out = []
    for c in walk_components(components or []):
        kind = _ctype(c)
        if kind == "button":
            emoji = getattr(c, "emoji", None)
            out.append({"kind": "button", "label": getattr(c, "label", None) or "", "url": getattr(c, "url", None),
                        "style": getattr(getattr(c, "style", None), "name", "secondary"),
                        "emoji": str(emoji) if emoji else None, "disabled": bool(getattr(c, "disabled", False))})
        elif kind in ("select", "string_select", "user_select", "role_select", "channel_select",
                      "mentionable_select"):
            out.append({"kind": "select", "label": getattr(c, "placeholder", None) or "Make a selection"})
        elif kind == "text_display":
            out.append({"kind": "text", "text": getattr(c, "content", "") or ""})
        elif kind in ("thumbnail",):
            media = getattr(c, "media", None)
            out.append({"kind": "image", "url": getattr(media, "url", None)})
        elif kind in ("media_gallery",):
            for item in getattr(c, "items", []) or []:
                out.append({"kind": "image", "url": getattr(getattr(item, "media", None), "url", None)})
        elif kind == "separator":
            out.append({"kind": "separator"})
    return [c for c in out if c.get("kind") != "image" or c.get("url")]


def mentions_json(m) -> dict:
    users = {str(u.id): getattr(u, "display_name", None) or getattr(u, "name", "") for u in getattr(m, "mentions", [])
             or []}
    roles = {str(r.id): {"name": r.name, "colour": _colour(r)} for r in getattr(m, "role_mentions", []) or []}
    guild = getattr(m, "guild", None)
    channels = {}
    for cid in re.findall(r"<#(\d+)>", getattr(m, "content", "") or ""):
        ch = guild.get_channel(int(cid)) if guild is not None else None
        if ch is not None:
            channels[cid] = ch.name
    return {"users": users, "roles": roles, "channels": channels}


def _is_message(x) -> bool:
    return hasattr(x, "author") and hasattr(x, "id") and hasattr(x, "content")


def message_json(m, refs: dict | None = None, deleted: set | None = None) -> dict:
    reply = None
    ref = getattr(m, "reference", None)
    if ref is not None and getattr(getattr(ref, "type", None), "name", "default") != "forward":
        target = getattr(ref, "resolved", None)
        mid = getattr(ref, "message_id", None)
        if not _is_message(target) and refs:
            target = refs.get(mid) or target
        if _is_message(target):
            text = " ".join((target.content or "").split())[:160]
            reply = {"id": str(target.id), "author": person(target.author), "text": text,
                     "attachment": bool(getattr(target, "attachments", None)),
                     "embed": bool(getattr(target, "embeds", None) or getattr(target, "stickers", None))}
        elif mid:
            reply = {"id": str(mid), "author": None, "text": "", "deleted": bool(deleted and mid in deleted)}
    forwards = []
    for s in getattr(m, "message_snapshots", None) or []:
        forwards.append({"content": getattr(s, "content", "") or "",
                         "attachments": [attachment_json(a) for a in getattr(s, "attachments", []) or []],
                         "embeds": [embed_json(e) for e in getattr(s, "embeds", []) or []],
                         "stickers": [{"name": st.name, "url": getattr(st, "url", None)}
                                      for st in getattr(s, "stickers", []) or []]})
    reactions = []
    for r in getattr(m, "reactions", []) or []:
        e = r.emoji
        reactions.append({"emoji": getattr(e, "name", None) or str(e),
                          "url": getattr(e, "url", None) if getattr(e, "id", None) else None,
                          "count": r.count, "me": bool(getattr(r, "me", False))})
    kind = getattr(getattr(m, "type", None), "name", "default")
    system = None
    if kind not in ("default", "reply", "chat_input_command", "context_menu_command"):
        system = getattr(m, "system_content", None) or kind.replace("_", " ")
    return {
        "id": str(m.id), "channel": str(getattr(getattr(m, "channel", None), "id", 0)),
        "author": person(m.author), "at": m.created_at.timestamp(),
        "edited": m.edited_at.timestamp() if getattr(m, "edited_at", None) else None,
        "content": m.content or "", "mentions": mentions_json(m), "reply": reply,
        "attachments": [attachment_json(a) for a in getattr(m, "attachments", []) or []],
        "embeds": [embed_json(e) for e in getattr(m, "embeds", []) or []],
        "stickers": [{"name": s.name, "url": getattr(s, "url", None)} for s in getattr(m, "stickers", []) or []],
        "components": components_json(getattr(m, "components", []) or []),
        "forwards": forwards, "reactions": reactions, "system": system, "pinned": bool(getattr(m, "pinned", False)),
    }


def seen_json(seen) -> dict | None:
    if seen is None:
        return None
    return {"author": seen.author, "avatar": seen.avatar or None, "content": seen.content,
            "attachments": seen.attachments, "authorId": str(seen.author_id)}


# ── routes ─────────────────────────────────────────────────────────────────

def add_routes(api, app: web.Application) -> None:
    bot = api.bot
    storage = bot.storage
    r = app.router

    def dash():
        board = getattr(bot, "web", None)
        if board is None:
            raise Refused("The owner tools aren't running right now.", 503)
        return board

    def guarded(handler, changing: bool = False):
        async def run(request: web.Request) -> web.StreamResponse:
            user = api.user(request)
            if user is None:
                return api.json({"error": "Log in first."}, 401)
            if user["u"] not in api.settings.owner_ids:
                return api.json({"error": "This is SYKE's owner panel. Only SYKE's owners can open it."}, 403)
            if changing and not api.same_site(request):
                return api.json({"error": "Bad request."}, 400)
            try:
                body = await request.json() if changing and request.can_read_body else {}
            except ValueError:
                return api.json({"error": "Bad request."}, 400)
            try:
                result = await handler(request, user["u"], body if isinstance(body, dict) else {})
            except Refused as problem:
                return api.json({"error": str(problem)}, problem.status)
            except discord.Forbidden:
                return api.json({"error": "Discord says SYKE isn't allowed to do that."}, 403)
            except discord.HTTPException as error:
                return api.json({"error": f"Discord refused: {getattr(error, 'text', '') or error.status}."}, 502)
            return result if isinstance(result, web.StreamResponse) else api.json(result)
        return run

    def guild_of(request) -> discord.Guild:
        try:
            guild = bot.get_guild(int(request.match_info["gid"]))
        except (KeyError, ValueError):
            guild = None
        if guild is None:
            raise Refused("SYKE isn't in that server.", 404)
        return guild

    def channel_of(request, guild):
        try:
            cid = int(request.match_info["cid"])
        except (KeyError, ValueError):
            raise Refused("No such channel.", 404)
        getter = getattr(guild, "get_channel_or_thread", None) or guild.get_channel
        channel = getter(cid)
        if channel is None or not hasattr(channel, "history") or not hasattr(channel, "send"):
            raise Refused("No such channel.", 404)
        return channel

    def number(request, key: str) -> int | None:
        raw = request.query.get(key) or ""
        return int(raw) if raw.isdigit() else None

    def readable(guild, channel) -> bool:
        return bool(channel.permissions_for(guild.me).read_message_history)

    def guild_card(g) -> dict:
        tracked, stored = dash()._counts(g.id)
        act = dash().live.activity_summary(g.id)
        voice = sum(len(getattr(v, "members", []) or []) for v in getattr(g, "voice_channels", []) or [])
        return {"id": str(g.id), "name": g.name, "icon": g.icon.url if g.icon else None, "members": g.member_count or 0,
                "hour": act["hour"], "voice": voice, "watched": tracked, "stored": stored,
                "prefix": bot.display_prefix(g.id)}

    # -- servers --

    async def servers(request, uid, body):
        guilds = sorted(bot.guilds, key=lambda g: g.member_count or 0, reverse=True)
        count, members = bot.reach()
        cards = [guild_card(g) for g in guilds]
        return {"servers": cards, "count": count, "members": members, "hour": sum(c["hour"] for c in cards),
                "dms": len(storage.dm_contacts())}

    async def server(request, uid, body):
        guild = guild_of(request)
        board = dash()
        act = board.live.activity_summary(guild.id)
        tracked = set(storage.tracked(guild.id))
        per_channel = dict(act["channels"])
        voice = []
        for v in getattr(guild, "voice_channels", []) or []:
            if getattr(v, "members", None):
                voice.append({"id": str(v.id), "name": v.name, "members": [
                    {**person(m), "muted": bool(getattr(getattr(m, "voice", None), "self_mute", False)),
                     "streaming": bool(getattr(getattr(m, "voice", None), "self_stream", False))} for m in v.members[:25]]})
        raw = getattr(guild, "members", [])
        members = [m for m in (raw.values() if isinstance(raw, dict) else raw)
                   if getattr(m, "joined_at", None) and not getattr(m, "bot", False)]
        newest = sorted(members, key=lambda m: m.joined_at, reverse=True)[:8]
        owner = getattr(guild, "owner", None)
        return {
            **guild_card(guild),
            "owner": getattr(owner, "display_name", None) or str(guild.owner_id),
            "emojis": len(getattr(guild, "emojis", ()) or ()),
            "activity": {"hour": act["hour"], "day": act["day"], "peopleHour": act["people_hour"],
                         "peopleDay": act["people_day"], "buckets": act["buckets"], "since": act["since"]},
            "busiest": [{"id": str(cid), "name": getattr(guild.get_channel(cid), "name", str(cid)), "count": n}
                        for cid, n in act["channels"][:8]],
            "voiceNow": voice,
            "newest": [{**person(m), "joined": m.joined_at.timestamp()} for m in newest],
            "channels": [{"id": str(ch.id), "name": ch.name, "readable": readable(guild, ch), "tracked": ch.id in tracked,
                          "today": per_channel.get(ch.id, 0),
                          "category": getattr(getattr(ch, "category", None), "name", None)}
                         for ch in guild.text_channels],
            "timezone": storage.timezone(guild.id) or getattr(api.settings, "default_timezone", "UTC"),
            "restrictKinds": [{"key": k, "label": v[0]} for k, v in _kinds().items()],
        }

    async def layout(request, uid, body):
        guild = guild_of(request)
        groups = []
        try:
            grouped = guild.by_category()
        except Exception:
            grouped = [(None, list(guild.channels))]
        for category, channels in grouped:
            items = []
            for ch in channels:
                if isinstance(ch, discord.CategoryChannel):
                    continue
                if isinstance(ch, (discord.VoiceChannel, discord.StageChannel)):
                    people = []
                    for m in getattr(ch, "members", []) or []:
                        vs = getattr(m, "voice", None)
                        people.append({**person(m),
                                       "deaf": bool(vs and (vs.deaf or vs.self_deaf)),
                                       "mute": bool(vs and (vs.mute or vs.self_mute)),
                                       "live": bool(vs and vs.self_stream), "video": bool(vs and vs.self_video)})
                    items.append({"id": str(ch.id), "name": ch.name, "kind": "voice", "members": people})
                    continue
                items.append({"id": str(ch.id), "name": ch.name, "readable": readable(guild, ch),
                              "kind": "thread" if isinstance(ch, discord.Thread) else "text"})
            if items:
                groups.append({"name": getattr(category, "name", None), "channels": items})
        raw = getattr(guild, "members", [])
        everyone = [m for m in (raw.values() if isinstance(raw, dict) else raw) if m is not None]

        def role_pos(m):
            return getattr(getattr(m, "top_role", None), "position", 0)
        everyone.sort(key=lambda m: (-role_pos(m), (getattr(m, "display_name", "") or "").lower()))
        member_groups: dict[str, list] = {}
        order: list[str] = []
        for m in everyone[:200]:
            role = getattr(m, "top_role", None)
            label = role.name if role is not None and not role.is_default() else "Members"
            if label not in member_groups:
                member_groups[label] = []
                order.append(label)
            member_groups[label].append(person(m))
        return {"id": str(guild.id), "name": guild.name, "icon": guild.icon.url if guild.icon else None,
                "groups": groups, "members": [{"name": k, "people": member_groups[k]} for k in order]}

    async def settings(request, uid, body):
        guild = guild_of(request)
        if "track" in body or "untrack" in body:
            key = "track" if "track" in body else "untrack"
            try:
                cid = int(body[key])
            except (TypeError, ValueError):
                raise Refused("Pick a channel.")
            if guild.get_channel(cid) is None:
                raise Refused("That channel isn't in the server.")
            (storage.track if key == "track" else storage.untrack)(guild.id, cid)
            bot.scanner.invalidate(guild.id)
            return {"ok": True, "message": "Channel tracked." if key == "track" else "Channel untracked."}
        notes = []
        prefix = str(body.get("prefix") or "").strip()
        if prefix:
            if len(prefix) > 5 or any(c.isspace() for c in prefix):
                raise Refused("A prefix is up to 5 characters, no spaces.")
            bot.set_prefix(guild.id, None if prefix == api.settings.default_prefix else prefix)
            notes.append("prefix")
        tz = str(body.get("timezone") or "").strip()
        if tz:
            from zoneinfo import available_timezones
            if tz not in available_timezones():
                raise Refused("That isn't a timezone name (like Europe/Vienna).")
            storage.set_timezone(guild.id, tz)
            notes.append("timezone")
        return {"ok": True, "message": "Saved." if notes else "Nothing changed."}

    async def moderate(request, uid, body):
        guild = guild_of(request)
        from .moderation import parse_duration
        try:
            target = int(str(body.get("user") or "").strip())
        except ValueError:
            raise Refused("That member ID isn't a number.")
        action = str(body.get("action") or "").strip()
        reason = str(body.get("reason") or "").strip()[:400] or "via the owner panel"
        duration = str(body.get("duration") or "").strip()
        seconds = parse_duration(duration) if duration else None
        if duration and not seconds:
            raise Refused("Durations look like 10m, 2h or 3d.")
        if action == "warn":
            member = guild.get_member(target)
            if member is None:
                raise Refused("That member isn't in the server.")
            storage.add_case(guild.id, target, uid, "warn", reason)      # warnings are "warn" cases, like !warn
            return {"ok": True, "message": f"Warned {member.display_name}."}
        kinds = [k for k in body.get("kinds") or [] if k in _kinds()]
        try:
            text = await dash()._do_moderation(guild, target, action, reason, seconds, kinds, (uid, "owner"))
        except ValueError as error:
            raise Refused(str(error))
        return {"ok": True, "message": text}

    async def rescan(request, uid, body):
        guild = guild_of(request)
        bot.scanner.invalidate(guild.id)
        bot.spawn(bot.analyze(guild))
        return {"ok": True, "message": "Rescanning."}

    async def clear(request, uid, body):
        guild = guild_of(request)
        removed = storage.forget(guild.id)
        bot.bump_history(guild.id)
        return {"ok": True, "message": f"Deleted {removed:,} stored messages."}

    async def leave(request, uid, body):
        guild = guild_of(request)
        name = guild.name
        await guild.leave()
        log.info("Owner made SYKE leave %s (%s) from the dashboard", name, guild.id)
        return {"ok": True, "message": f"Left {name}."}

    async def emojis(request, uid, body):
        guild = guild_of(request)
        items = sorted(getattr(guild, "emojis", ()) or (), key=lambda e: (e.animated, e.name.lower()))
        return {"name": guild.name,
                "emojis": [{"id": str(e.id), "name": e.name, "url": str(e.url), "animated": e.animated} for e in items],
                "stickers": [{"id": str(s.id), "name": s.name, "url": getattr(s, "url", None)}
                             for s in getattr(guild, "stickers", ()) or ()]}

    async def member(request, uid, body):
        guild = guild_of(request)
        from .web import BADGE_LABELS, KEY_PERMS, hour_histogram, peak_window, rough_age
        try:
            target = int(request.match_info["uid"])
        except ValueError:
            raise Refused("No such member.", 404)
        m = guild.get_member(target)
        if m is None:
            with contextlib.suppress(discord.HTTPException):
                m = await guild.fetch_member(target)
        count, first, last, stored_name = storage.member_stats(guild.id, target)
        now = time.time()
        now_dt = datetime.now(timezone.utc)
        created = getattr(m, "created_at", None)
        joined = getattr(m, "joined_at", None)
        flags = []
        with contextlib.suppress(Exception):
            flags = [BADGE_LABELS.get(f.name, f.name.replace("_", " ").title()) for f in m.public_flags.all()]
        if getattr(m, "bot", False):
            flags.insert(0, "Bot")
        perms = getattr(m, "guild_permissions", None)
        join = storage.join_of(guild.id, target)
        invited = None
        if join:
            inviter_id, inviter_name, code, kind, _ = join
            invited = {"kind": kind, "code": code, "id": str(inviter_id) if inviter_id else None,
                       "name": inviter_name}
        tz = bot.tz_for(guild.id)
        hours = hour_histogram(storage.member_post_times(guild.id, target), tz)
        peak = peak_window(hours) if any(hours) else None
        mutual = [{"id": str(g.id), "name": g.name} for g in bot.guilds if g.id != guild.id and g.get_member(target)]
        restrictions = [{"kind": kind, "ends": ends} for _, kind, ends, *_ in storage.restrictions(guild.id, target)
                        if ends is None or ends > now]
        def mod_name(mod_id):
            mod = guild.get_member(int(mod_id)) if mod_id else None
            return getattr(mod, "display_name", None) or f"user {mod_id}"
        cases = [{"number": n, "moderator": mod_name(mod), "action": action, "reason": reason, "duration": duration,
                  "at": at} for n, mod, action, reason, duration, at in storage.cases(guild.id, target)[:50]]
        return {
            "id": str(target), "inServer": m is not None,
            "name": getattr(m, "display_name", None) or stored_name or f"User {target}",
            "username": getattr(m, "name", None), "avatar": _avatar(m),
            "roles": [{"name": rl.name, "colour": f"#{(rl.colour.value or 0x99AAB5):06x}"}
                      for rl in sorted([x for x in getattr(m, "roles", []) or [] if not x.is_default()],
                                       key=lambda x: x.position, reverse=True)],
            "stats": {"stored": count, "accountAge": rough_age(created, now_dt), "inServerFor": rough_age(joined, now_dt),
                      "created": created.timestamp() if created else None, "joined": joined.timestamp() if joined else None,
                      "firstSeen": first or None, "lastSeen": last or None, "cases": len(cases)},
            "young": bool(created and (now_dt - created).days < 14),
            "badges": flags,
            "permissions": [label for attr, label in KEY_PERMS if perms is not None and getattr(perms, attr, False)],
            "boosting": m.premium_since.timestamp() if getattr(m, "premium_since", None) else None,
            "invited": invited, "mutual": mutual,
            "hours": hours, "peak": list(peak) if peak else None, "timezone": getattr(tz, "key", str(tz)),
            "topChannels": [{"id": str(cid), "name": getattr(guild.get_channel(cid), "name", None), "count": n}
                            for cid, n in storage.member_top_channels(guild.id, target)],
            "restrictions": restrictions, "history": cases,
        }

    async def alts(request, uid, body):
        guild = guild_of(request)
        from .web import join_clusters, rough_age
        now = datetime.now(timezone.utc)
        members = [m for m in getattr(guild, "members", []) or [] if not getattr(m, "bot", False)]
        aged = sorted((m for m in members if getattr(m, "created_at", None)), key=lambda m: m.created_at,
                      reverse=True)[:20]
        young = [{**person(m), "age": rough_age(m.created_at, now), "noAvatar": getattr(m, "avatar", True) is None}
                 for m in aged if (now - m.created_at).days < 30]
        joins = storage.joins_all(guild.id)

        def who(uid_):
            return person(guild.get_member(uid_), uid_)
        bursts = [[who(u) for u in cl] for cl in join_clusters(joins, window=60, min_size=3)[:10]]
        by_inviter: dict[int, list[int]] = defaultdict(list)
        names: dict[int, str] = {}
        for joined_id, inviter_id, inviter_name, code, kind, _ in joins:
            if inviter_id:
                by_inviter[inviter_id].append(joined_id)
                names[inviter_id] = inviter_name or f"user {inviter_id}"
        inviters = [{"id": str(i), "name": names[i], "count": len(u)}
                    for i, u in sorted(by_inviter.items(), key=lambda kv: len(kv[1]), reverse=True)[:12]]
        return {"name": guild.name, "young": young, "bursts": bursts, "inviters": inviters}

    async def memory(request, uid, body):
        guild = guild_of(request)
        from . import memory_archive as arc
        from .web import gif_image_url, gif_label
        voice = await bot.server_voice(guild.id)
        info = arc.stats(storage, guild.id)
        blocked = bot.blocked_stickers(guild.id)
        return {
            "name": guild.name,
            "archive": {"messages": info["messages"], "authors": info["authors"], "channels": info["channels"],
                        "first": info["first"], "last": info["last"],
                        "exports": [{"name": name, "size": arc.human_size(size), "at": modified}
                                    for name, size, modified in arc.list_exports(api.settings.db_path, guild.id)[:20]]},
            "gifs": [{"url": g, "image": gif_image_url(g), "label": gif_label(g)}
                     for g in bot.remembered_gifs(guild.id, voice)[:60]],
            "stickers": [{"id": str(s.id), "name": s.name, "url": getattr(s, "url", None)}
                         for s in getattr(guild, "stickers", []) or [] if s.id not in blocked],
        }

    async def memory_remove(request, uid, body):
        guild = guild_of(request)
        kind, value = str(body.get("kind") or ""), str(body.get("value") or "").strip()
        if kind == "gif" and value:
            bot.block_memory(guild.id, gif=value)
        elif kind == "sticker" and value.isdigit():
            bot.block_memory(guild.id, sticker=int(value))
        else:
            raise Refused("Nothing to remove.")
        return await memory(request, uid, body)

    async def memory_export(request, uid, body):
        guild = guild_of(request)
        from . import memory_archive as arc
        _, count, size = await asyncio.to_thread(arc.export_guild, storage, api.settings.db_path, guild.id, guild.name)
        data = await memory(request, uid, body)
        data["message"] = f"Exported {count:,} messages ({arc.human_size(size)})."
        return data

    async def memory_download(request, uid, body):
        guild = guild_of(request)
        from . import memory_archive as arc
        path = arc.safe_path(api.settings.db_path, request.match_info.get("name", ""))
        if path is None or not path.name.startswith(f"syke-memory-{guild.id}-"):
            raise Refused("No such export.", 404)
        return web.FileResponse(path, headers={"Content-Disposition": f'attachment; filename="{path.name}"',
                                               "Content-Type": "application/gzip", "Cache-Control": "no-store"})

    async def economy(request, uid, body):
        guild = guild_of(request)
        from .casino_art import tier_for
        from .company import title_for
        from .economy import CONFIG_KEY
        circ = storage.econ_circulation(guild.id)
        top = []
        for row in storage.econ_top(guild.id, 25):
            w = storage.econ_wallet(guild.id, row["user_id"])
            top.append({**person(guild.get_member(row["user_id"]), row["user_id"]), "cash": row["cash"],
                        "chips": row["chips"], "bank": row["bank"], "net": row["net"],
                        "clearance": tier_for(row["net"])[0].title(), "title": title_for(w.get("career_xp") or 0).name})
        return {"name": guild.name, "open": bool(storage.get_config(guild.id, CONFIG_KEY).get("open", True)),
                "totals": circ, "forbes": top}

    async def announce_get(request, uid, body):
        guild = guild_of(request)
        from .web import ANNOUNCE_BODY, ANNOUNCE_TITLE
        return {"name": guild.name, "title": ANNOUNCE_TITLE, "body": ANNOUNCE_BODY,
                "channels": [{"id": str(ch.id), "name": ch.name} for ch in guild.text_channels
                             if ch.permissions_for(guild.me).send_messages]}

    async def announce_post(request, uid, body):
        guild = guild_of(request)
        from .web import ANNOUNCE_TITLE, BRAND
        try:
            channel = guild.get_channel(int(body.get("channel")))
        except (TypeError, ValueError):
            channel = None
        title = str(body.get("title") or "").strip()[:256] or ANNOUNCE_TITLE
        text = str(body.get("body") or "").strip()[:4000]
        if channel is None or not hasattr(channel, "send"):
            raise Refused("Pick a channel SYKE can post in.")
        if not text:
            raise Refused("Write the announcement first.")
        em = discord.Embed(title=title, description=text, colour=discord.Colour.from_str(BRAND),
                           timestamp=datetime.now(timezone.utc))
        em.set_footer(text="SYKE • !help")
        await channel.send(embed=em, allowed_mentions=discord.AllowedMentions(everyone=False, roles=False))
        log.info("Owner posted an announcement in %s/#%s from the dashboard", guild.id, channel.name)
        return {"ok": True, "message": f"Posted in #{channel.name}."}

    # -- channels --

    async def page_of(channel, *, before=None, after=None, around=None, limit=60) -> list:
        board = dash()
        if before is None and after is None and around is None:
            cached = board._from_cache(channel.id)
            if cached is not None:
                return cached
        kwargs: dict = {"limit": limit}
        if around is not None:
            kwargs["around"] = discord.Object(id=around)
        elif before is not None:
            kwargs["before"] = discord.Object(id=before)
        elif after is not None:
            kwargs["after"] = discord.Object(id=after)
        found = [m async for m in channel.history(**kwargs)]
        found.sort(key=lambda m: m.id)
        return found

    async def messages(request, uid, body):
        guild = guild_of(request)
        channel = channel_of(request, guild)
        board = dash()
        info = {"id": str(channel.id), "name": channel.name, "topic": getattr(channel, "topic", None),
                "canSend": bool(channel.permissions_for(guild.me).send_messages),
                "readable": readable(guild, channel)}
        seq = board.live.seq
        if not info["readable"]:
            stored = storage.corpus(guild.id)[:40]
            return {"channel": info, "seq": seq, "messages": [], "stored": [
                {"author": str(a), "content": c} for a, c in stored]}
        try:
            found = await page_of(channel, before=number(request, "before"), after=number(request, "after"),
                                  around=number(request, "around"))
        except discord.HTTPException:
            raise Refused("Couldn't read this channel's history just now.", 502)
        refs, deleted = await board._resolve_refs(channel, found)
        return {"channel": info, "seq": seq, "messages": [message_json(m, refs, deleted) for m in found]}

    async def events(request, uid, body):
        guild = guild_of(request)
        channel = channel_of(request, guild)
        board = dash()
        since = number(request, "since") or 0
        out = []
        fetched: dict[int, object] = {}
        budget = 5
        for e in board.live.since(since, guild_id=guild.id, channel_id=channel.id):
            if e.kind in ("msg", "edit") and e.message is not None:
                out.append({"seq": e.seq, "t": "new" if e.kind == "msg" else "edit", "id": str(e.message_id),
                            "message": message_json(e.message),
                            **({"before": (e.data or {}).get("before")} if e.kind == "edit" else {})})
            elif e.kind == "del":
                out.append({"seq": e.seq, "t": "del", "id": str(e.message_id)})
            elif e.kind in ("rx", "rxclear"):
                m = fetched.get(e.message_id) or board.live.cached(e.message_id)
                if m is None and budget > 0:
                    budget -= 1
                    with contextlib.suppress(discord.HTTPException):
                        m = await channel.fetch_message(e.message_id)
                if m is not None:
                    fetched[e.message_id] = m
                    out.append({"seq": e.seq, "t": "rx", "id": str(e.message_id),
                                "reactions": message_json(m)["reactions"]})
        return {"seq": board.live.seq, "events": out}

    async def media(request, uid, body):
        guild = guild_of(request)
        channel = channel_of(request, guild)
        if not readable(guild, channel):
            return {"items": [], "oldest": None, "done": True}
        kwargs: dict = {"limit": 200}
        before = number(request, "before")
        if before:
            kwargs["before"] = discord.Object(id=before)
        items, oldest, count = [], None, 0
        try:
            async for m in channel.history(**kwargs):
                count += 1
                oldest = m.id
                who = {"name": m.author.display_name, "avatar": _avatar(m.author), "at": m.created_at.timestamp(),
                       "message": str(m.id)}
                for a in m.attachments:
                    kind = _media_kind(a.content_type or "", a.url)
                    items.append({**who, "url": a.url, "type": kind, "name": a.filename,
                                  "gif": kind == "image" and (a.content_type == "image/gif" or
                                                              a.url.split("?")[0].lower().endswith(".gif"))})
                for e in m.embeds:
                    url = getattr(getattr(e, "thumbnail", None), "url", None) or \
                        getattr(getattr(e, "image", None), "url", None)
                    if url:
                        items.append({**who, "url": url, "type": "image", "name": e.title or "",
                                      "open": getattr(e, "url", None) or url,
                                      "gif": getattr(e, "type", "") == "gifv" or url.split("?")[0].lower().endswith(".gif")})
        except discord.HTTPException:
            return {"items": [], "oldest": None, "done": True}
        return {"items": items, "oldest": str(oldest) if oldest else None, "done": count < 200}

    async def reactions(request, uid, body):
        guild = guild_of(request)
        channel = channel_of(request, guild)
        try:
            message = await channel.fetch_message(int(request.match_info["mid"]))
        except (ValueError, discord.HTTPException):
            raise Refused("Message not found.", 404)
        groups = []
        for reaction in getattr(message, "reactions", []) or []:
            e = reaction.emoji
            users = []
            with contextlib.suppress(discord.HTTPException):
                async for u in reaction.users(limit=60):
                    users.append(person(u))
            groups.append({"emoji": getattr(e, "name", None) or str(e),
                           "url": getattr(e, "url", None) if getattr(e, "id", None) else None,
                           "count": reaction.count, "users": users})
        return {"groups": groups}

    async def say(request, uid, body):
        guild = guild_of(request)
        channel = channel_of(request, guild)
        content = str(body.get("content") or "").strip()
        if not content:
            raise Refused("Write something first.")
        reply_to = str(body.get("reply_to") or "")
        reference = (discord.MessageReference(message_id=int(reply_to), channel_id=channel.id, guild_id=guild.id,
                                              fail_if_not_exists=False) if reply_to.isdigit() else None)
        allowed = discord.AllowedMentions(everyone=False, roles=False, replied_user=bool(body.get("ping")))
        sent = await channel.send(content[:2000], reference=reference, allowed_mentions=allowed)
        log.info("Owner sent a message as SYKE in %s/#%s from the dashboard", guild.id, channel.name)
        return {"ok": True, "message": message_json(sent) if _is_message(sent) else None}

    async def search(request, uid, body):
        guild = guild_of(request)
        from .web import SEARCH_CAP, SEARCH_PAGE, parse_search
        board = dash()
        query = (request.query.get("q") or "").strip()
        f = parse_search(query)
        if f.empty:
            return {"results": [], "total": 0, "empty": True}
        cid = number(request, "channel")
        getter = getattr(guild, "get_channel_or_thread", None) or guild.get_channel
        channel = getter(cid) if cid else None
        if channel is None:
            channel = next((c for c in guild.text_channels if readable(guild, c)), None)
        if channel is None:
            raise Refused("SYKE can't read any channel here.")
        here = request.query.get("here") == "1"
        newest = request.query.get("sort") != "old"
        skip = number(request, "skip") or 0
        rows, scanned = await board._run_search(guild, channel, f, here, newest)
        page = rows[skip:skip + SEARCH_PAGE]
        return {"total": len(rows), "capped": len(rows) >= SEARCH_CAP, "scanned": scanned,
                "terms": [t for t in (f.terms if isinstance(f.terms, list) else [f.terms]) if t],
                "results": [{"id": str(mid), "author": name, "content": content, "at": created,
                             "channel": {"id": str(ch.id), "name": ch.name}} for mid, name, content, created, ch in page],
                "more": skip + SEARCH_PAGE < len(rows)}

    async def suggest(request, uid, body):
        guild = guild_of(request)
        from .web import _filter_value
        kind = (request.query.get("f") or "").lower()
        q = (request.query.get("q") or "").strip()
        items = []
        if kind in ("from", "mentions"):
            for aid, name, n in await asyncio.to_thread(storage.authors_matching, guild.id, q, 8):
                items.append({"value": _filter_value(kind, aid), "label": name or f"user {aid}",
                              "sub": f"{n} message{'s' if n != 1 else ''}", "icon": _avatar(guild.get_member(aid))})
        elif kind == "in":
            ql = q.lstrip("#").lower()
            for c in [c for c in guild.text_channels if (not ql or ql in c.name.lower()) and readable(guild, c)][:8]:
                items.append({"value": f"in:<#{c.id}>", "label": f"#{c.name}", "sub": "", "icon": None})
        return {"items": items}

    # -- the live feed --

    async def live(request, uid, body):
        board = dash()
        hub = board.live
        gid = number(request, "guild")
        since = number(request, "since") or 0
        events = hub.since(since, guild_id=gid, limit=80 if since == 0 else 300)
        out = []
        for e in events:
            guild = bot.get_guild(e.guild_id)
            if guild is None:
                continue
            item = {"seq": e.seq, "kind": e.kind, "at": e.at, "guild": {"id": str(guild.id), "name": guild.name},
                    "channel": None, "user": None}
            if e.channel_id:
                ch = guild.get_channel(e.channel_id)
                item["channel"] = {"id": str(e.channel_id), "name": getattr(ch, "name", str(e.channel_id))}
            data = e.data or {}
            if e.kind in ("msg", "edit") and e.message is not None:
                item["user"] = person(e.message.author)
                item["message"] = {"id": str(e.message_id), "content": e.message.content or "",
                                   "attachments": len(e.message.attachments),
                                   "embeds": len(e.message.embeds)}
                if e.kind == "edit":
                    item["before"] = data.get("before")
            elif e.kind == "del":
                seen = data.get("seen") or hub.recall(guild.id, e.message_id)
                item["quote"] = seen_json(seen)
                item["purge"] = data.get("purge")
            elif e.kind == "rx":
                m = guild.get_member(e.user_id) if e.user_id else None
                item["user"] = person(m, e.user_id)
                item["emoji"] = data.get("emoji")
                item["verb"] = data.get("verb")
                item["quote"] = seen_json(hub.recent.get(e.message_id))
                item["messageId"] = str(e.message_id)
            elif e.kind in ("join", "leave", "voice"):
                item["user"] = {"id": str(e.user_id), "name": data.get("name") or f"User {e.user_id}",
                                "avatar": data.get("avatar"), "colour": None, "bot": False}
                item.update({k: data.get(k) for k in ("age", "what", "place", "moved_from") if k in data})
            else:
                continue
            out.append(item)
        if since == 0 and len(out) < 20:          # just restarted: show the latest messages SYKE remembers
            backfill = []
            for mid in reversed(hub.recent):
                seen = hub.recent[mid]
                if gid and seen.guild_id != gid:
                    continue
                guild = bot.get_guild(seen.guild_id)
                if guild is None:
                    continue
                ch = guild.get_channel(seen.channel_id)
                backfill.append({"seq": 0, "kind": "msg", "at": seen.created,
                                 "guild": {"id": str(guild.id), "name": guild.name},
                                 "channel": {"id": str(seen.channel_id), "name": getattr(ch, "name", "?")},
                                 "user": {"id": str(seen.author_id), "name": seen.author, "avatar": seen.avatar or None,
                                          "colour": None, "bot": False},
                                 "message": {"id": str(mid), "content": seen.content, "attachments": seen.attachments,
                                             "embeds": 0}})
                if len(backfill) >= 60:
                    break
            seen_ids = {i.get("message", {}).get("id") for i in out}
            out = [b for b in reversed(backfill) if b["message"]["id"] not in seen_ids] + out
        guilds = [{"id": str(g.id), "name": g.name} for g in sorted(bot.guilds, key=lambda g: g.name.lower())]
        scope = bot.get_guild(gid) if gid else None
        return {"seq": hub.seq, "events": out, "guilds": guilds,
                "channels": [{"id": str(c.id), "name": c.name} for c in scope.text_channels] if scope else []}

    # -- DMs --

    async def dms(request, uid, body):
        board = dash()
        rows = {u: (name, last, count) for u, name, _, last, count in storage.dm_contacts()}
        for ch in board._dm_channels():
            rows.setdefault(ch.recipient.id, (getattr(ch.recipient, "global_name", None) or ch.recipient.name, 0, 0))
        people = []
        for u, (stored, last, count) in sorted(rows.items(), key=lambda kv: -kv[1][1]):
            user = bot.get_user(u)
            people.append({"id": str(u), "name": (getattr(user, "global_name", None) or getattr(user, "name", None)
                                                  if user else None) or stored or f"User {u}",
                           "username": getattr(user, "name", None), "avatar": _avatar(user), "last": last or None,
                           "count": count, "blacklisted": blacklist.is_blocked(u)})
        return {"people": people}

    async def dm(request, uid, body):
        board = dash()
        try:
            target = int(request.match_info["uid"])
        except ValueError:
            raise Refused("No such person.", 404)
        channel = next((c for c in board._dm_channels() if c.recipient.id == target), None)
        if channel is None:
            with contextlib.suppress(discord.HTTPException):
                user = bot.get_user(target) or await bot.fetch_user(target)
                channel = user.dm_channel or await user.create_dm()
        if channel is None:
            raise Refused("No DM with that person.", 404)
        kwargs: dict = {"limit": 60}
        before, after = number(request, "before"), number(request, "after")
        if before:
            kwargs["before"] = discord.Object(id=before)
        elif after:
            kwargs["after"] = discord.Object(id=after)
        try:
            found = [m async for m in channel.history(**kwargs)]
        except discord.HTTPException:
            raise Refused("Couldn't load this conversation.", 502)
        found.sort(key=lambda m: m.id)
        refs, deleted = await board._resolve_refs(channel, found)
        u = channel.recipient
        return {"person": {"id": str(u.id), "name": getattr(u, "global_name", None) or u.name, "username": u.name,
                           "avatar": _avatar(u)},
                "messages": [message_json(m, refs, deleted) for m in found]}

    g, p = r.add_get, r.add_post
    s = PREFIX + "/servers/{gid}"
    g(PREFIX, guarded(servers))
    g(s, guarded(server))
    g(s + "/layout", guarded(layout))
    p(s + "/settings", guarded(settings, True))
    p(s + "/moderate", guarded(moderate, True))
    p(s + "/rescan", guarded(rescan, True))
    p(s + "/clear", guarded(clear, True))
    p(s + "/leave", guarded(leave, True))
    g(s + "/emojis", guarded(emojis))
    g(s + "/members/{uid}", guarded(member))
    g(s + "/alts", guarded(alts))
    g(s + "/memory", guarded(memory))
    p(s + "/memory/remove", guarded(memory_remove, True))
    p(s + "/memory/export", guarded(memory_export, True))
    g(s + "/memory/exports/{name}", guarded(memory_download))
    g(s + "/economy", guarded(economy))
    g(s + "/announce", guarded(announce_get))
    p(s + "/announce", guarded(announce_post, True))
    g(s + "/channels/{cid}/messages", guarded(messages))
    g(s + "/channels/{cid}/events", guarded(events))
    g(s + "/channels/{cid}/media", guarded(media))
    g(s + "/channels/{cid}/messages/{mid}/reactions", guarded(reactions))
    p(s + "/channels/{cid}/say", guarded(say, True))
    g(s + "/search", guarded(search))
    g(s + "/suggest", guarded(suggest))
    g(PREFIX + "/live", guarded(live))
    g(PREFIX + "/dms", guarded(dms))
    g(PREFIX + "/dms/{uid}", guarded(dm))


def _kinds() -> dict:
    from .moderation import KINDS
    return KINDS
