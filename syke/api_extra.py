"""More dashboard routes: features, insights, yap, levels, giveaways, ticket stats and auto-replies. Admins only,
like the rest of /servers/{id}/...; every change is posted to the server's log.

    GET   /servers/{id}/features         PATCH /servers/{id}/features {key: bool}
    GET   /servers/{id}/insights?days=30
    GET   /servers/{id}/yap              PATCH /servers/{id}/yap {talk, freaky, edge, habits}
    PUT   /servers/{id}/yap/channels/{cid} {on, talk, freaky, edge}
    POST  /servers/{id}/yap/block {gif|sticker, unblock}     POST|DELETE /servers/{id}/yap/custom {kind, value}
    GET   /servers/{id}/yap/lines?q=&offset=                 DELETE /servers/{id}/yap/lines/{mid}
    GET   /servers/{id}/levels           PUT /servers/{id}/levels/rewards        POST /servers/{id}/levels/reset
    GET   /servers/{id}/giveaways        POST /servers/{id}/giveaways            POST /servers/{id}/giveaways/{gw}/<act>
    GET   /servers/{id}/tickets/stats?days=30
    GET   /servers/{id}/autoreplies      PUT /servers/{id}/autoreplies/{responders|triggers|channels}
"""

from __future__ import annotations

import re
import time

import discord

from . import features, insights
from .api_manage import Problem, audit, postable
from .api_settings import server_emojis

GIF = re.compile(r"^https?://(?:media\d*\.giphy\.com|giphy\.com|tenor\.com|media\.tenor\.com|c\.tenor\.com|"
                 r"i\.imgur\.com|cdn\.discordapp\.com|media\.discordapp\.net)/\S+$", re.I)
MAX_LINES, MAX_GIFS, MAX_STICKERS = 200, 100, 50


def _int(value, field: str, low: int, high: int, allow_none: bool = False):
    if value is None or value == "":
        if allow_none:
            return None
        raise Problem("Pick a value.", field)
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise Problem("Pick a value.", field) from None
    if not low <= number <= high:
        raise Problem(f"Pick {low} to {high}.", field)
    return number


def _member(guild, uid) -> dict:
    member = guild.get_member(int(uid)) if str(uid or "").isdigit() else None
    return {"id": str(uid), "name": getattr(member, "display_name", None) or "Someone who left",
            "avatar": getattr(getattr(member, "display_avatar", None), "url", None)}


def add_routes(api, app, guarded) -> None:
    prefix = "/api/v1/servers/{gid}"
    r = app.router
    bot = api.bot

    # --- features ------------------------------------------------------------------------------------------------

    async def features_get(request, guild, uid, body):
        state = features.states(bot.storage, guild.id)
        return {"groups": [{"key": k, "title": t} for k, t in features.GROUPS],
                "features": [{"key": f.key, "name": f.name, "icon": f.icon, "about": f.about, "group": f.group,
                              "default": f.default, "on": state[f.key]} for f in features.FEATURES]}

    async def features_patch(request, guild, uid, body):
        changed = []
        for key, value in body.items():
            feature = features.BY_KEY.get(key)
            if feature is None or not isinstance(value, bool):
                raise Problem("Unknown feature.", key)
            if features.enabled(bot.storage, guild.id, key) != value:
                features.set_enabled(bot.storage, guild.id, key, value)
                changed.append(f"{feature.name}: **{'on' if value else 'off'}**")
        if changed:
            await audit(api, guild, uid, "Features", changed)
        return await features_get(request, guild, uid, body)

    r.add_get(f"{prefix}/features", guarded(features_get))
    r.add_patch(f"{prefix}/features", guarded(features_patch, True))

    # --- insights ------------------------------------------------------------------------------------------------

    async def insights_get(request, guild, uid, body):
        try:
            days = int(request.query.get("days", "30"))
        except ValueError:
            days = 30
        return insights.build(bot, guild, days)

    r.add_get(f"{prefix}/insights", guarded(insights_get))

    # --- yap -----------------------------------------------------------------------------------------------------

    from .edge import EDGE_KEY, EDGE_LEVELS
    from .freaky import FREAKY_KEY, FREAKY_LEVELS
    from .yap import HABITS, TALK_KEY, TALK_LEVELS, YAP_CUSTOM_KEY, YAP_HABITS_KEY, YAP_ROOMS_KEY

    def talk_levels():
        out = []
        for n, (name, chance, cooldown, openers) in TALK_LEVELS.items():
            about = ("Only answers when pinged or replied to." if n == 0 else
                     f"Joins in on about {chance:.0%} of messages, at most every {cooldown}s, "
                     f"{openers} chat starter{'s' * (openers != 1)} a day.")
            out.append({"n": n, "name": name, "about": about})
        return out

    async def yap_get(request, guild, uid, body):
        rooms = bot.storage.get_config(guild.id, YAP_ROOMS_KEY)
        on = bot.storage.yap_channels(guild.id)
        channels = []
        for ch in sorted(getattr(guild, "text_channels", []) or [], key=lambda c: (c.category_id or 0, c.position)):
            room = rooms.get(str(ch.id)) or {}
            perms = ch.permissions_for(guild.me) if guild.me else None
            channels.append({"id": str(ch.id), "name": ch.name, "on": ch.id in on, "nsfw": ch.is_nsfw(),
                             "category": getattr(ch.category, "name", None),
                             "can_talk": bool(perms and perms.send_messages),
                             "talk": room.get("talk"), "freaky": room.get("freaky"), "edge": room.get("edge")})
        voice = await bot.server_voice(guild.id)
        memory = bot.storage.get_config(guild.id, "yap_memory")
        blocked_gifs = set(memory.get("gifs") or [])
        blocked_stickers = {int(x) for x in memory.get("stickers") or [] if str(x).isdigit()}
        custom = bot.storage.get_config(guild.id, YAP_CUSTOM_KEY)
        added_stickers = {int(x) for x in custom.get("stickers") or [] if str(x).isdigit()}
        habits = bot.storage.get_config(guild.id, YAP_HABITS_KEY)
        messages, members = bot.storage.corpus_size(guild.id)
        level = bot.talk_level_of(guild.id)
        return {
            "on": features.enabled(bot.storage, guild.id, "yap"),
            "answers": features.enabled(bot.storage, guild.id, "chat"),
            "talk": 4 if level is None else level, "talk_levels": talk_levels(),
            "freaky": bot.freaky_level(guild.id),
            "freaky_levels": [{"n": n, "name": a, "about": b} for n, (a, b) in FREAKY_LEVELS.items()],
            "edge": bot.edge_level(guild.id),
            "edge_levels": [{"n": n, "name": a, "about": b} for n, (a, b) in EDGE_LEVELS.items()],
            "channels": channels,
            "habits": [{"key": k, "name": n, "about": a, "on": habits.get(k) is None or bool(habits.get(k))}
                       for k, n, a in HABITS],
            "custom": {"lines": list(custom.get("lines") or []), "gifs": list(custom.get("gifs") or [])},
            "gifs": [{"url": g, "blocked": g in blocked_gifs, "added": g in (custom.get("gifs") or [])}
                     for g in list(dict.fromkeys(list(custom.get("gifs") or []) + list(voice.gifs or [])))[:120]],
            "blocked_gifs": [g for g in blocked_gifs if g not in (voice.gifs or [])][:50],
            "stickers": [{"id": str(s.id), "name": s.name, "url": str(s.url), "blocked": s.id in blocked_stickers,
                          "added": s.id in added_stickers} for s in getattr(guild, "stickers", []) or []],
            "corpus": {"messages": messages, "members": members,
                       "tracked": len(bot.storage.tracked(guild.id))},
        }

    async def yap_patch(request, guild, uid, body):
        lines = []
        if "talk" in body:
            level = _int(body["talk"], "talk", 0, max(TALK_LEVELS))
            bot.storage.update_config(guild.id, TALK_KEY, level=level)
            lines.append(f"Talkative: **{TALK_LEVELS[level][0]}**")
        if "freaky" in body:
            level = _int(body["freaky"], "freaky", 0, max(FREAKY_LEVELS))
            bot.storage.update_config(guild.id, FREAKY_KEY, level=level)
            lines.append(f"Freaky: **{FREAKY_LEVELS[level][0]}**")
        if "edge" in body:
            level = _int(body["edge"], "edge", 0, max(EDGE_LEVELS))
            bot.storage.update_config(guild.id, EDGE_KEY, level=level)
            lines.append(f"Edge: **{EDGE_LEVELS[level][0]}**")
        habits = body.get("habits")
        if isinstance(habits, dict):
            known = {k for k, _, _ in HABITS}
            clean = {}
            for key, value in habits.items():
                if key not in known or not isinstance(value, bool):
                    raise Problem("Unknown habit.", key)
                clean[key] = value
            if clean:
                bot.storage.update_config(guild.id, YAP_HABITS_KEY, **clean)
                lines.append("Habits: " + ", ".join(f"{k} {'on' if v else 'off'}" for k, v in clean.items()))
        if lines:
            await audit(api, guild, uid, "Yap", lines)
        return await yap_get(request, guild, uid, body)

    async def yap_channel(request, guild, uid, body):
        cid = request.match_info.get("cid", "")
        channel = guild.get_channel(int(cid)) if cid.isdigit() else None
        if channel is None or not isinstance(channel, discord.TextChannel):
            raise Problem("Pick a text channel from this server.", status=404)
        lines = []
        if "on" in body:
            on = bool(body["on"])
            if on:
                perms = channel.permissions_for(guild.me)
                if not perms.send_messages:
                    raise Problem(f"SYKE can't send messages in #{channel.name}.", "on")
            bot.storage.set_yap(guild.id, channel.id, on)
            lines.append(f"Yap in <#{channel.id}>: **{'on' if on else 'off'}**")
        rooms = dict(bot.storage.get_config(guild.id, YAP_ROOMS_KEY))
        room = dict(rooms.get(str(channel.id)) or {})
        for key, top in (("talk", max(TALK_LEVELS)), ("freaky", max(FREAKY_LEVELS)), ("edge", max(EDGE_LEVELS))):
            if key in body:
                value = _int(body[key], key, 0, top, allow_none=True)
                if value is None:
                    room.pop(key, None)
                else:
                    room[key] = value
                lines.append(f"<#{channel.id}> {key}: **{'server default' if value is None else value}**")
        rooms[str(channel.id)] = room or None
        bot.storage.update_config(guild.id, YAP_ROOMS_KEY, **{str(channel.id): room or None})
        if lines:
            await audit(api, guild, uid, "Yap", lines)
        return await yap_get(request, guild, uid, body)

    async def yap_block(request, guild, uid, body):
        memory = bot.storage.get_config(guild.id, "yap_memory")
        undo = bool(body.get("unblock"))
        if body.get("gif"):
            gif = str(body["gif"])
            gifs = [g for g in memory.get("gifs") or [] if g != gif]
            if not undo:
                gifs.append(gif)
            bot.storage.update_config(guild.id, "yap_memory", gifs=gifs[-500:])
            what = "a GIF"
        elif str(body.get("sticker") or "").isdigit():
            sid = int(body["sticker"])
            ids = [int(x) for x in memory.get("stickers") or [] if str(x).isdigit() and int(x) != sid]
            if not undo:
                ids.append(sid)
            bot.storage.update_config(guild.id, "yap_memory", stickers=ids)
            what = "a sticker"
        else:
            raise Problem("Pick a GIF or a sticker.")
        await audit(api, guild, uid, "Yap", [f"{'Allowed' if undo else 'Banned'} {what} again" if undo else
                                             f"Banned {what} from SYKE's yaps"])
        return await yap_get(request, guild, uid, body)

    async def yap_custom(request, guild, uid, body):
        kind, value = str(body.get("kind") or ""), body.get("value")
        custom = bot.storage.get_config(guild.id, YAP_CUSTOM_KEY)
        removing = request.method == "DELETE"
        if kind == "lines":
            text = " ".join(str(value or "").split())[:300]
            if not text:
                raise Problem("Write a line.", "value")
            items = [x for x in custom.get("lines") or [] if x != text]
            if not removing:
                if len(items) >= MAX_LINES:
                    raise Problem(f"{MAX_LINES} lines at most.", "value")
                items.append(text)
        elif kind == "gifs":
            url = str(value or "").strip()
            if not removing and not GIF.match(url):
                raise Problem("Paste a GIF link from Tenor, Giphy, Imgur or Discord.", "value")
            items = [x for x in custom.get("gifs") or [] if x != url]
            if not removing:
                if len(items) >= MAX_GIFS:
                    raise Problem(f"{MAX_GIFS} GIFs at most.", "value")
                items.append(url)
        elif kind == "stickers":
            sid = int(value) if str(value or "").isdigit() else 0
            if not removing and sid not in {s.id for s in getattr(guild, "stickers", []) or []}:
                raise Problem("Pick one of this server's stickers.", "value")
            items = [x for x in custom.get("stickers") or [] if int(x) != sid]
            if not removing:
                if len(items) >= MAX_STICKERS:
                    raise Problem(f"{MAX_STICKERS} stickers at most.", "value")
                items.append(sid)
        else:
            raise Problem("Unknown kind.", "kind")
        bot.storage.update_config(guild.id, YAP_CUSTOM_KEY, **{kind: items})
        await audit(api, guild, uid, "Yap", [f"{'Removed' if removing else 'Added'} one of SYKE's own {kind}"])
        return await yap_get(request, guild, uid, body)

    async def yap_lines(request, guild, uid, body):
        try:
            offset = max(0, int(request.query.get("offset", "0")))
        except ValueError:
            offset = 0
        query = str(request.query.get("q", ""))[:60]
        rows = bot.storage.corpus_lines(guild.id, query, 41, offset)
        return {"lines": [{"id": str(mid), "text": text, "at": at, **{"author": _member(guild, aid)["name"]}}
                          for mid, aid, _name, text, at in rows[:40]],
                "more": len(rows) > 40, "offset": offset, "q": query}

    async def yap_forget(request, guild, uid, body):
        mid = request.match_info.get("mid", "")
        if not mid.isdigit() or not bot.storage.forget_line(guild.id, int(mid)):
            raise Problem("That line isn't stored.", status=404)
        bot._voices.pop(guild.id, None)
        await audit(api, guild, uid, "Yap", ["Removed a line SYKE had learned"])
        return {"ok": True}

    r.add_get(f"{prefix}/yap", guarded(yap_get))
    r.add_patch(f"{prefix}/yap", guarded(yap_patch, True))
    r.add_put(f"{prefix}/yap/channels/{{cid}}", guarded(yap_channel, True))
    r.add_post(f"{prefix}/yap/block", guarded(yap_block, True))
    r.add_post(f"{prefix}/yap/custom", guarded(yap_custom, True))
    r.add_delete(f"{prefix}/yap/custom", guarded(yap_custom, True))
    r.add_get(f"{prefix}/yap/lines", guarded(yap_lines))
    r.add_delete(f"{prefix}/yap/lines/{{mid}}", guarded(yap_forget, True))

    # --- levels --------------------------------------------------------------------------------------------------

    from .levels import CONFIG as LEVELS, Levels, level_of, rewards_of

    async def levels_get(request, guild, uid, body):
        config = bot.storage.get_config(guild.id, LEVELS)
        board = []
        for n, (user, xp, messages) in enumerate(bot.storage.level_board(guild.id, 50), start=1):
            level, into, need = level_of(xp)
            board.append({**_member(guild, user), "place": n, "xp": xp, "level": level, "messages": messages,
                          "progress": round(into / need, 3) if need else 0})
        rewards = []
        for level, role_id in rewards_of(config).items():
            role = guild.get_role(role_id)
            rewards.append({"level": level, "role": str(role_id), "name": getattr(role, "name", "deleted role"),
                            "colour": f"#{role.colour.value:06x}" if getattr(getattr(role, "colour", None), "value",
                                                                             0) else None})
        return {"on": features.enabled(bot.storage, guild.id, "levels"), "rewards": rewards, "board": board,
                "stack": bool(config.get("stack", True)),
                "ranked": bot.storage.level_place(guild.id, 0)[1]}

    async def levels_rewards(request, guild, uid, body):
        items = body.get("rewards")
        if not isinstance(items, list) or len(items) > 50:
            raise Problem("50 rewards at most.", "rewards")
        clean, seen = {}, set()
        for item in items:
            level = _int(item.get("level"), "rewards", 1, 500)
            role = guild.get_role(int(item["role"])) if str(item.get("role") or "").isdigit() else None
            if role is None:
                raise Problem("Pick a role for every reward.", "rewards")
            if not Levels.can_give(guild, role):
                raise Problem(f"SYKE can't give @{role.name}: drag SYKE's role above it.", "rewards")
            if level in seen:
                raise Problem(f"Level {level} has two rewards.", "rewards")
            seen.add(level)
            clean[str(level)] = role.id
        bot.storage.update_config(guild.id, LEVELS, rewards=clean,
                                  **({"stack": bool(body["stack"])} if "stack" in body else {}))
        await audit(api, guild, uid, "Chat levels",
                    [", ".join(f"level {k} → <@&{v}>" for k, v in clean.items()) or "No level rewards"])
        return await levels_get(request, guild, uid, body)

    async def levels_reset(request, guild, uid, body):
        who = str(body.get("user") or "")
        if who == "everyone":
            gone = bot.storage.reset_levels(guild.id)
            await audit(api, guild, uid, "Chat levels", [f"Reset everyone's XP ({gone} members)"])
        elif who.isdigit():
            bot.storage.reset_levels(guild.id, int(who))
            await audit(api, guild, uid, "Chat levels", [f"Reset <@{who}>'s XP"])
        else:
            raise Problem("Pick who to reset.", "user")
        return await levels_get(request, guild, uid, body)

    r.add_get(f"{prefix}/levels", guarded(levels_get))
    r.add_put(f"{prefix}/levels/rewards", guarded(levels_rewards, True))
    r.add_post(f"{prefix}/levels/reset", guarded(levels_reset, True))

    # --- giveaways -----------------------------------------------------------------------------------------------

    def giveaway_json(guild, row: dict) -> dict:
        channel = guild.get_channel(row["channel_id"])
        state = {0: "running", 1: "ended", 2: "cancelled"}[row["ended"]]
        return {"id": row["id"], "prize": row["prize"], "details": row["details"], "winners": row["winners"],
                "state": state, "ends_at": int(row["ends_at"]), "created_at": int(row["created_at"]),
                "channel": f"#{channel.name}" if channel else "deleted channel",
                "entries": bot.storage.entry_count(row["id"]),
                "required_role": str(row["required_role"]) if row.get("required_role") else None,
                "host": _member(guild, row["host_id"])["name"] if row.get("host_id") else None,
                "winner_names": [_member(guild, w)["name"] for w in row.get("winner_ids") or []],
                "url": f"https://discord.com/channels/{guild.id}/{row['channel_id']}/{row['message_id']}"
                       if row.get("message_id") else None}

    def giveaways_cog():
        cog = bot.get_cog("Giveaways")
        if cog is None:
            raise Problem("Giveaways aren't running right now.", status=503)
        return cog

    async def giveaways_get(request, guild, uid, body):
        rows = bot.storage.giveaways(guild.id, 60)
        return {"on": features.enabled(bot.storage, guild.id, "giveaways"),
                "giveaways": [giveaway_json(guild, row) for row in rows]}

    async def giveaways_create(request, guild, uid, body):
        if not features.enabled(bot.storage, guild.id, "giveaways"):
            raise Problem("Giveaways are switched off. Turn them on in Features first.")
        channel = postable(guild, body.get("channel"))
        seconds = _int(body.get("seconds"), "seconds", 30, 60 * 86400)
        winners = _int(body.get("winners") or 1, "winners", 1, 20)
        role = None
        if body.get("role"):
            role_obj = guild.get_role(int(body["role"])) if str(body["role"]).isdigit() else None
            if role_obj is None:
                raise Problem("Pick a role from this server.", "role")
            role = role_obj.id
        host = await api.member(guild, uid)
        try:
            row = await giveaways_cog().create(guild, channel, host, str(body.get("prize") or "")[:200], seconds,
                                                winners, str(body.get("details") or "")[:1000], role)
        except ValueError as error:
            raise Problem(str(error), "prize") from None
        await audit(api, guild, uid, "Giveaways", [f"Started **{row['prize']}** in <#{channel.id}>"])
        return await giveaways_get(request, guild, uid, body)

    async def giveaways_act(request, guild, uid, body):
        gw = request.match_info.get("gw", "")
        row = bot.storage.giveaway(int(gw)) if gw.isdigit() else None
        if row is None or row["guild_id"] != guild.id:
            raise Problem("That giveaway isn't in this server.", status=404)
        act, cog = request.match_info.get("act"), giveaways_cog()
        if act == "end":
            if row["ended"] != 0:
                raise Problem("That giveaway isn't running.")
            await cog.finish(row)
        elif act == "reroll":
            if row["ended"] != 1:
                raise Problem("Only finished giveaways can be rerolled.")
            await cog.finish(row, reroll=_int(body.get("count") or 1, "count", 1, 20))
        elif act == "cancel":
            if row["ended"] != 0:
                raise Problem("That giveaway isn't running.")
            await cog.cancel(row)
        else:
            raise Problem("Unknown action.", status=404)
        await audit(api, guild, uid, "Giveaways", [f"{act.title()} **{row['prize']}**"])
        return await giveaways_get(request, guild, uid, body)

    r.add_get(f"{prefix}/giveaways", guarded(giveaways_get))
    r.add_post(f"{prefix}/giveaways", guarded(giveaways_create, True))
    r.add_post(f"{prefix}/giveaways/{{gw}}/{{act}}", guarded(giveaways_act, True))

    # --- ticket stats --------------------------------------------------------------------------------------------

    from .tickets import staff_report

    async def ticket_stats(request, guild, uid, body):
        try:
            days = max(1, min(int(request.query.get("days", "30")), 365))
        except ValueError:
            days = 30
        now = time.time()
        rows = bot.storage.ticket_rows(guild.id, now - days * 86400)
        report = staff_report(rows)
        report["staff"] = [{**row, **_member(guild, row["id"])} for row in report["staff"]]
        span = insights.day_list(days, now)
        per_day = {d: 0 for d in span}
        for row in rows:
            day = insights.today(row["closed_at"])
            if day in per_day:
                per_day[day] += 1
        report["days"], report["per_day"] = span, [per_day[d] for d in span]
        report["feedback"] = [{"number": row["number"], "rating": row["rating"], "comment": row["comment"],
                               "member": _member(guild, row["opener_id"])["name"], "at": int(row["closed_at"])}
                              for row in rows if row.get("rating")][:20]
        config = bot.storage.get_config(guild.id, "tickets")
        report["autoclose"] = int(config.get("autoclose") or 0)
        report["ratings_on"] = bool(config.get("ratings", True))
        return report

    r.add_get(f"{prefix}/tickets/stats", guarded(ticket_stats))

    # --- auto-replies and reaction triggers ----------------------------------------------------------------------

    from .autoresponse import (AR_KEY, MAX_EMOJIS, MAX_REACT_CHANNELS, MAX_RESPONDERS, MAX_RESPONSE, MAX_RULE_CHANNELS,
                               MAX_RULE_EMOJIS, MAX_TRIGGER, MAX_TRIGGERS, MODES, RT_KEY, react_rules)

    def emojis_of(guild, values, field: str, limit: int = MAX_EMOJIS) -> list[str]:
        if not isinstance(values, list) or not 1 <= len(values) <= limit:
            raise Problem(f"Pick 1 to {limit} emojis.", field)
        out = []
        for value in values:
            usable = bot.usable_reaction(guild, value)
            if usable is None:
                raise Problem(f"{str(value)[:20]} isn't an emoji SYKE can use here.", field)
            out.append(usable)
        return out

    def channel_ids(guild, values, field: str, need: bool) -> list[str]:
        """Channel ids from the dashboard, checked against the server (empty = everywhere, when allowed)."""
        if not isinstance(values, list):
            values = []
        out = []
        for value in values[:MAX_RULE_CHANNELS]:
            channel = guild.get_channel(int(value)) if str(value).isdigit() else None
            if channel is None:
                raise Problem("Pick channels from this server.", field)
            if need:
                perms = channel.permissions_for(guild.me)
                if not (perms.add_reactions and perms.read_message_history):
                    raise Problem(f"SYKE needs Add Reactions in #{channel.name}.", field)
            out.append(str(channel.id))
        if need and not out:
            raise Problem("Pick at least one channel for every auto-react.", field)
        return list(dict.fromkeys(out))

    def with_channels(items):
        return [{**i, "channels": [str(c) for c in (i.get("channels") or [])]} for i in items]

    async def replies_get(request, guild, uid, body):
        rt = bot.storage.get_config(guild.id, RT_KEY)
        rules = [{"emojis": r["emojis"], "channels": [str(c) for c in r["channels"]], "only": r.get("only", "all")}
                 for r in react_rules(rt)]
        return {"responders": with_channels(bot.storage.get_config(guild.id, AR_KEY).get("items") or []),
                "triggers": with_channels(rt.get("items") or []), "rules": rules, "modes": list(MODES),
                "emojis": server_emojis(guild)}

    async def replies_put(request, guild, uid, body):
        kind = request.match_info.get("kind")
        items = body.get("items")
        if not isinstance(items, list):
            raise Problem("Bad request.", status=400)
        if kind == "responders":
            if len(items) > MAX_RESPONDERS:
                raise Problem(f"{MAX_RESPONDERS} auto-replies at most.")
            clean, seen = [], set()
            for item in items:
                trigger = str(item.get("trigger") or "").strip()[:MAX_TRIGGER]
                response = str(item.get("response") or "").strip()[:MAX_RESPONSE]
                if not trigger or not response:
                    raise Problem("Every auto-reply needs a trigger and a reply.", "responders")
                if trigger.lower() in seen:
                    raise Problem(f"“{trigger}” is in the list twice.", "responders")
                seen.add(trigger.lower())
                mode = item.get("match") if item.get("match") in MODES else "word"
                clean.append({"trigger": trigger, "response": response, "match": mode,
                              "reply": bool(item.get("reply")), "delete": bool(item.get("delete")),
                              "channels": channel_ids(guild, item.get("channels"), "responders", False)})
            bot.storage.update_config(guild.id, AR_KEY, items=clean)
            line = f"{len(clean)} auto-replies"
        elif kind == "triggers":
            if len(items) > MAX_TRIGGERS:
                raise Problem(f"{MAX_TRIGGERS} reaction triggers at most.")
            clean, seen = [], set()
            for item in items:
                trigger = str(item.get("trigger") or "").strip()[:MAX_TRIGGER]
                if not trigger:
                    raise Problem("Every reaction trigger needs a word.", "triggers")
                if trigger.lower() in seen:
                    raise Problem(f"“{trigger}” is in the list twice.", "triggers")
                seen.add(trigger.lower())
                mode = item.get("match") if item.get("match") in MODES else "word"
                clean.append({"trigger": trigger, "emojis": emojis_of(guild, item.get("emojis"), "triggers"),
                              "match": mode, "channels": channel_ids(guild, item.get("channels"), "triggers", False)})
            bot.storage.update_config(guild.id, RT_KEY, items=clean)
            line = f"{len(clean)} reaction triggers"
        elif kind == "rules":
            if len(items) > MAX_REACT_CHANNELS:
                raise Problem(f"{MAX_REACT_CHANNELS} auto-reacts at most.")
            clean = []
            for item in items:
                clean.append({"emojis": emojis_of(guild, item.get("emojis"), "rules", MAX_RULE_EMOJIS),
                              "channels": channel_ids(guild, item.get("channels"), "rules", True),
                              "only": "media" if item.get("only") == "media" else "all"})
            bot.storage.update_config(guild.id, RT_KEY, rules=clean, channels=None)
            line = f"{len(clean)} auto-react rule(s)"
        else:
            raise Problem("Unknown list.", status=404)
        await audit(api, guild, uid, "Auto-replies", [f"Saved {line}"])
        return await replies_get(request, guild, uid, body)

    r.add_get(f"{prefix}/autoreplies", guarded(replies_get))
    r.add_put(f"{prefix}/autoreplies/{{kind}}", guarded(replies_put, True))
