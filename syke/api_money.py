"""Dashboard routes for the economy. Admins only, like the rest of /servers/{id}/...; changes go to the server's log.

    GET    /servers/{id}/economy                 everything the page shows, with a preview picture
    POST   /servers/{id}/economy/suggest         SYKE's theme ideas, each with a preview
    POST   /servers/{id}/economy/theme           use one {singular, plural, icon, shop, style}
    PUT    /servers/{id}/economy/perks           {key: {on, price, days}}
    PUT    /servers/{id}/economy/salaries        [{role, amount, period: daily|weekly}]
    PUT    /servers/{id}/economy/items           [{id?, name, type, price, about, category, role, channel, asset,
                                                    title, days, stock, once}]
    POST   /servers/{id}/economy/assets?kind=    the picture as the body (background or frame) → {asset, thumb}
    POST   /servers/{id}/economy/goal            {name, target}        DELETE /servers/{id}/economy/goal
    POST   /servers/{id}/economy/bounties        {task, reward, kind, goal, channel}
    DELETE /servers/{id}/economy/bounties/{bid}
    POST   /servers/{id}/economy/reset           every wallet goes
"""

from __future__ import annotations

import asyncio
import base64
import time

from . import features
from .api_manage import Problem, audit
from .money import CONFIG, STYLE_NAMES, STYLES, clean_name, offline_themes, ai_theme, season_end, season_label, \
    plural_of
from .money_shop import PERKS, duration, item_type, items_of, perk_conf

MAX_ITEMS = 60
TYPES = ("role", "channel", "background", "frame", "title", "other")
MAX_PRICE = 1_000_000_000


def _int(value, field: str, low: int, high: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise Problem("That has to be a whole number.", field) from None
    if not low <= number <= high:
        raise Problem(f"Pick {low:,} to {high:,}.", field)
    return number


def _data_url(png: bytes) -> str:
    return "data:image/png;base64," + base64.b64encode(png).decode()


def add_routes(api, app, guarded) -> None:
    prefix = "/api/v1/servers/{gid}/economy"
    r = app.router
    bot = api.bot

    def cogs():
        money = bot.get_cog("Money")
        if money is None:
            raise Problem("The economy isn't running right now.", status=503)
        return money, bot.get_cog("MoneyShop"), bot.get_cog("MoneyGoals")

    async def preview(guild, uid, theme_conf: dict | None = None) -> str:
        from . import money_art as art
        from .money import Theme
        money, _, _ = cogs()
        member = guild.get_member(uid)
        if theme_conf is None:
            look, theme, icon = await money.kit(guild)
        else:
            theme = Theme.of({**money.conf(guild.id), **theme_conf})
            icon_img = None
            if theme.accent is None and getattr(guild, "icon", None) is not None:
                icon_img = await money.image(guild.icon.replace(size=128, static_format="png").url)
            look = await asyncio.to_thread(art.make_look, theme.style, theme.accent, icon_img)
            icon = await money.emoji_image(theme.icon)
        png = await asyncio.to_thread(art.wallet_card, look, theme, icon, guild.name,
                                      getattr(member, "display_name", None) or "You", await money.avatar(member), 12_500,
                                      2, 48, 1_240, season_label(money.season(guild.id)), 9_800,
                                      [{"place": 1, "label": "Last season"}], (12, 40))
        return _data_url(png)

    def member_json(guild, uid: int) -> dict:
        m = guild.get_member(uid)
        return {"id": str(uid), "name": getattr(m, "display_name", None) or "Someone who left",
                "avatar": getattr(getattr(m, "display_avatar", None), "url", None)}

    async def state(request, guild, uid, body):
        money, shop, goals = cogs()
        conf = money.conf(guild.id)
        theme = money.theme(guild.id)
        now = money.local_now(guild.id)
        end = season_end(now, conf.get("season") or "month")
        perks = []
        for key, perk in PERKS.items():
            pc = perk_conf(conf, key)
            ok, why = shop.available(guild, key) if shop else (False, "")
            perks.append({"key": key, "name": perk.name, "about": perk.about, "on": pc["on"], "price": pc["price"],
                          "days": pc["days"], "timed": perk.days > 0, "available": ok, "why": why,
                          "usage": perk.usage})
        wardrobe = bot.get_cog("MoneyWardrobe")
        items = []
        for i in items_of(conf):
            thumb = wardrobe.closet.thumb(int(i["asset"])) if wardrobe is not None and str(i.get("asset") or "").isdigit() \
                else None
            kind = item_type(i)
            maker = guild.get_member(int(i["creator"])) if str(i.get("creator") or "").isdigit() else None
            items.append({"id": str(i.get("id")), "name": i["name"], "type": kind, "price": int(i.get("price") or 0),
                          "creator": getattr(maker, "display_name", None) if i.get("creator") else None,
                          "about": i.get("about") or "", "category": i.get("category") or "",
                          "role": str(i["role"]) if i.get("role") else None,
                          "channel": str(i["channel"]) if i.get("channel") else None,
                          "asset": i.get("asset"), "title": i.get("title") or "",
                          "thumb": ("data:image/" + ("png" if kind == "frame" else "jpeg") + ";base64,"
                                    + base64.b64encode(thumb).decode()) if thumb else None,
                          "days": float(i.get("days") or 0), "stock": i.get("stock"), "once": bool(i.get("once"))})
        goal = goals.goal(guild.id) if goals else None
        if goal is not None:
            goal = {**goal, "givers": [{**member_json(guild, u), "amount": a} for u, a in goals.givers(goal["id"], 5)]}
        bounties = []
        for b in (goals.open_bounties(guild.id) if goals else []):
            bounties.append({"id": b["id"], "task": b["task"], "reward": b["reward"], "kind": b["kind"],
                             "goal": b["goal"], "paidBy": b["paid_by"], "until": b["until"],
                             "poster": member_json(guild, b["poster"])})
        top = [{**member_json(guild, u), "amount": v} for u, v in money.book.top(guild.id, 5)]
        return {
            "on": features.enabled(bot.storage, guild.id, "money"),
            "theme": {"singular": theme.singular, "plural": theme.plural, "icon": theme.icon, "shop": theme.shop,
                      "style": theme.style, "styleName": STYLE_NAMES.get(theme.style, theme.style),
                      "accent": f"#{conf['accent']:06x}" if isinstance(conf.get("accent"), int) else None},
            "preview": await preview(guild, uid),
            "totals": money.book.totals(guild.id), "top": top,
            "season": {"id": money.season(guild.id), "label": season_label(money.season(guild.id)),
                       "ends": int(end.timestamp()) if end else None, "length": conf.get("season") or "month",
                       "reset": bool(conf.get("reset", True))},
            "perks": perks, "items": items, "goal": goal, "bounties": bounties,
            "tagline": conf.get("shop_tagline") or "",
            "salaries": [{"role": str(x["role"]), "amount": x["amount"], "period": x["period"]}
                         for x in (bot.get_cog("MoneyIncome").salaries(guild.id) if bot.get_cog("MoneyIncome") else [])],
        }

    async def suggest(request, guild, uid, body):
        ideas = offline_themes(guild)
        first = await ai_theme(bot.settings, guild)
        if first:
            ideas.insert(0, first)
        out = []
        for idea in ideas[:4]:
            conf = {k: idea[k] for k in ("singular", "plural", "icon", "shop", "style")}
            out.append({**conf, "why": idea.get("why", ""), "styleName": STYLE_NAMES.get(idea["style"], idea["style"]),
                        "preview": await preview(guild, uid, conf)})
        return {"ideas": out}

    async def use_theme(request, guild, uid, body):
        money, _, _ = cogs()
        singular = clean_name(str(body.get("singular") or ""))
        if not singular:
            raise Problem("Pick a name for the money.", "singular")
        plural = clean_name(str(body.get("plural") or "")) or plural_of(singular)
        shop = clean_name(str(body.get("shop") or ""), 40) or "The Shop"
        style = str(body.get("style") or "auto")
        if style not in STYLES and style != "auto":
            raise Problem("Pick one of the styles.", "style")
        icon = str(body.get("icon") or "🪙").strip()[:60]
        if icon.startswith("<"):
            from .rolemenus import parse_emoji
            value, error = parse_emoji(icon, guild)
            if error or not value:
                icon = "🪙"
        money.save(guild.id, singular=singular, plural=plural, shop=shop, style=style, icon=icon)
        await audit(api, guild, uid, "Economy", [f"Theme: **{plural}** at **{shop}** ({STYLE_NAMES.get(style)})"])
        return await state(request, guild, uid, body)

    async def perks_put(request, guild, uid, body):
        money, _, _ = cogs()
        current = dict(money.conf(guild.id).get("perks") or {})
        lines = []
        for key, value in body.items():
            if key not in PERKS or not isinstance(value, dict):
                raise Problem("Unknown perk.", key)
            entry = {"on": bool(value.get("on", True)), "price": _int(value.get("price"), key, 0, MAX_PRICE),
                     "days": float(_int(value.get("days", PERKS[key].days), key, 0, 365)) if PERKS[key].days else 0}
            if PERKS[key].days and entry["days"] <= 0:
                raise Problem("Pick at least a day.", key)
            if current.get(key) != entry:
                current[key] = entry
                lines.append(f"{PERKS[key].name}: **{'on' if entry['on'] else 'off'}**, {entry['price']:,}"
                             + (f", {duration(entry['days'])}" if entry["days"] else ""))
        bot.storage.update_config(guild.id, CONFIG, perks=current)
        if lines:
            await audit(api, guild, uid, "Economy perks", lines)
        return await state(request, guild, uid, body)

    async def items_put(request, guild, uid, body):
        from .api_settings import Field, Invalid, clean
        money, _, _ = cogs()
        raw = body.get("items")
        if not isinstance(raw, list) or len(raw) > MAX_ITEMS:
            raise Problem(f"Up to {MAX_ITEMS} items.", "items")
        admin = guild.get_member(uid)
        wardrobe = bot.get_cog("MoneyWardrobe")
        old = {str(i.get("id")): i for i in items_of(money.conf(guild.id))}
        items = []
        for n, item in enumerate(raw):
            if not isinstance(item, dict):
                raise Problem("Bad item.", f"items.{n}")
            name = clean_name(str(item.get("name") or ""), 40)
            if not name:
                raise Problem("Every item needs a name.", f"items.{n}.name")
            kind = str(item.get("type") or ("role" if item.get("role") else "other"))
            if kind not in TYPES:
                raise Problem("Pick what kind of item it is.", f"items.{n}.type")
            role = channel = asset = None
            title = ""
            if kind == "role":
                if not item.get("role"):
                    raise Problem("Pick the role it gives.", f"items.{n}.role")
                try:
                    role = clean(guild, admin, Field("role", "role", "Role", None, None), item["role"])
                except Invalid as error:
                    raise Problem(str(error), f"items.{n}.role") from None
            elif kind == "channel":
                cid = int(item["channel"]) if str(item.get("channel") or "").isdigit() else 0
                if guild.get_channel(cid) is None:
                    raise Problem("Pick the channel it opens.", f"items.{n}.channel")
                channel = cid
            elif kind in ("background", "frame"):
                aid = int(item["asset"]) if str(item.get("asset") or "").isdigit() else 0
                found = wardrobe.closet.asset(aid) if wardrobe is not None and aid else None
                if found is None or found[0] != guild.id or found[1] != kind:
                    raise Problem("Upload the picture.", f"items.{n}.asset")
                asset = aid
            elif kind == "title":
                from .money_cosmetics import clean_title
                title = clean_title(str(item.get("title") or name)) or ""
                if not title:
                    raise Problem("Up to 24 characters, without links, pings or slurs.", f"items.{n}.title")
            stock = item.get("stock")
            iid = str(item.get("id") or f"{int(time.time() * 1000) + n:x}")
            creator = old.get(iid, {}).get("creator")          # who made it can't be changed from here
            items.append({"id": iid, "name": name, "type": kind, "creator": creator,
                          "price": _int(item.get("price"), f"items.{n}.price", 0, MAX_PRICE),
                          "about": clean_name(str(item.get("about") or ""), 80),
                          "category": clean_name(str(item.get("category") or ""), 30), "role": role,
                          "channel": channel, "asset": asset, "title": title,
                          "days": _int(item.get("days") or 0, f"items.{n}.days", 0, 365)
                          if kind in ("role", "channel") else 0,
                          "stock": None if stock in (None, "") else _int(stock, f"items.{n}.stock", 0, 100_000),
                          "once": bool(item.get("once"))})
        bot.storage.update_config(guild.id, CONFIG, items=items)
        added = [i["name"] for i in items if i["id"] not in old]
        gone = [i["name"] for k, i in old.items() if k not in {x["id"] for x in items}]
        lines = [f"Added **{n}**" for n in added] + [f"Removed **{n}**" for n in gone] or ["Items updated"]
        await audit(api, guild, uid, "Economy items", lines)
        return await state(request, guild, uid, body)

    async def asset_post(request, guild, uid, body):
        """The picture itself is the request body (like the embed studio's uploads); ?kind=background|frame."""
        from .money_cosmetics import MAX_UPLOAD, BadImage, process_image
        wardrobe = bot.get_cog("MoneyWardrobe")
        if wardrobe is None:
            raise Problem("Cosmetics aren't running right now.", status=503)
        kind = request.query.get("kind", "")
        if kind not in ("background", "frame"):
            raise Problem("Backgrounds and frames only.", "kind")
        if (request.content_length or 0) > MAX_UPLOAD:
            raise Problem("Pictures can be 8 MB at most.", status=413)
        chunks, size = [], 0
        async for chunk in request.content.iter_chunked(64 * 1024):
            size += len(chunk)
            if size > MAX_UPLOAD:
                raise Problem("Pictures can be 8 MB at most.", status=413)
            chunks.append(chunk)
        data = b"".join(chunks)
        if request.content_length is not None and len(data) != request.content_length:
            raise Problem("The picture didn't arrive in one piece. Try uploading it again.")
        try:
            picture, thumb = await asyncio.to_thread(process_image, kind, data)
        except BadImage as error:
            raise Problem(str(error), "data") from None
        aid = wardrobe.closet.save_asset(guild.id, kind, picture, thumb)
        return {"asset": aid, "thumb": ("data:image/" + ("png" if kind == "frame" else "jpeg") + ";base64,"
                                        + base64.b64encode(thumb).decode())}

    async def salaries_put(request, guild, uid, body):
        raw = body.get("salaries")
        if not isinstance(raw, list) or len(raw) > 15:
            raise Problem("Up to 15 roles can have a salary.", "salaries")
        out, seen = [], set()
        for n, row in enumerate(raw):
            rid = int(row["role"]) if isinstance(row, dict) and str(row.get("role") or "").isdigit() else 0
            if guild.get_role(rid) is None:
                raise Problem("Pick a role from this server.", f"salaries.{n}.role")
            if rid in seen:
                raise Problem("That role is in the list twice.", f"salaries.{n}.role")
            seen.add(rid)
            period = "weekly" if row.get("period") == "weekly" else "daily"
            out.append({"role": rid, "amount": _int(row.get("amount"), f"salaries.{n}.amount", 1, 1_000_000),
                        "period": period})
        bot.storage.update_config(guild.id, CONFIG, salaries=out)
        await audit(api, guild, uid, "Economy salaries",
                    [f"<@&{x['role']}>: {x['amount']:,} {x['period']}" for x in out] or ["No salaries"])
        return await state(request, guild, uid, body)

    async def goal_post(request, guild, uid, body):
        _, _, goals = cogs()
        name = clean_name(str(body.get("name") or ""), 60)
        if not name:
            raise Problem("Name the goal.", "name")
        target = _int(body.get("target"), "target", 1, MAX_PRICE)
        if goals.goal(guild.id) is not None:
            raise Problem("End the current goal first.", "name")
        goals.start_goal(guild.id, name, target, uid)
        await audit(api, guild, uid, "Economy", [f"New pot goal: **{name}** ({target:,})"])
        return await state(request, guild, uid, body)

    async def goal_delete(request, guild, uid, body):
        _, _, goals = cogs()
        goal = goals.goal(guild.id)
        if goal is None:
            raise Problem("No goal is running.", status=404)
        back = goals.end_goal(guild.id, goal)
        await audit(api, guild, uid, "Economy", [f"Ended the pot goal **{goal['name']}**, {back:,} refunded"])
        return await state(request, guild, uid, body)

    async def bounty_post(request, guild, uid, body):
        from .money_goals import AUTO, MAX_OPEN, auto_task
        _, _, goals = cogs()
        if len(goals.open_bounties(guild.id)) >= MAX_OPEN:
            raise Problem(f"{MAX_OPEN} open bounties is the limit.", "task")
        reward = _int(body.get("reward"), "reward", 1, MAX_PRICE)
        kind = str(body.get("kind") or "manual")
        channel_id = int(body["channel"]) if str(body.get("channel") or "").isdigit() else 0
        if channel_id and guild.get_channel(channel_id) is None:
            raise Problem("Pick a channel from this server.", "channel")
        if kind in AUTO:
            target = _int(body.get("goal"), "goal", 1, 100_000)
            task = auto_task(kind, target, channel_id)
        elif kind == "manual":
            target = 0
            task = clean_name(str(body.get("task") or ""), 200)
            if not task:
                raise Problem("What's the task?", "task")
        else:
            raise Problem("Pick a kind.", "kind")
        bid = goals.post(guild.id, uid, reward, task, kind=kind, goal=target, channel_id=channel_id, paid_by="server")
        await audit(api, guild, uid, "Economy", [f"Bounty #{bid}: **{task}** for {reward:,}"])
        return await state(request, guild, uid, body)

    async def bounty_delete(request, guild, uid, body):
        _, _, goals = cogs()
        bid = request.match_info.get("bid", "")
        b = goals.bounty(int(bid)) if bid.isdigit() else None
        if b is None or b["guild_id"] != guild.id or b["status"] != "open":
            raise Problem("No open bounty with that number.", status=404)
        goals.close(b, "cancelled")
        await audit(api, guild, uid, "Economy", [f"Took down bounty #{b['id']}"])
        return await state(request, guild, uid, body)

    async def reset(request, guild, uid, body):
        money, _, _ = cogs()
        n = money.book.wipe(guild.id)
        await audit(api, guild, uid, "Economy", [f"Reset every wallet ({n:,})"])
        return await state(request, guild, uid, body)

    r.add_get(prefix, guarded(state))
    r.add_post(f"{prefix}/suggest", guarded(suggest, True))
    r.add_post(f"{prefix}/theme", guarded(use_theme, True))
    r.add_put(f"{prefix}/perks", guarded(perks_put, True))
    r.add_put(f"{prefix}/items", guarded(items_put, True))
    r.add_post(f"{prefix}/assets", guarded(asset_post, True, raw=True))
    r.add_put(f"{prefix}/salaries", guarded(salaries_put, True))
    r.add_post(f"{prefix}/goal", guarded(goal_post, True))
    r.add_delete(f"{prefix}/goal", guarded(goal_delete, True))
    r.add_post(f"{prefix}/bounties", guarded(bounty_post, True))
    r.add_delete(f"{prefix}/bounties/{{bid}}", guarded(bounty_delete, True))
    r.add_post(f"{prefix}/reset", guarded(reset, True))
