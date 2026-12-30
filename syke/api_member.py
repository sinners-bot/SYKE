"""Member pages for the dashboard: each person sees and changes only their own things in a server.

What's shown: their name colour (and the palette to pick from), badges, birthday, voicemail
inbox and their counting / word-chain scores. What they can change: their colour (same rules as the colour menu) and
their birthday. Nothing here reveals another member's data, except the names on voicemails left for them.
"""

from __future__ import annotations

from . import colors


def colour_json(role) -> dict:
    primary, second, third = colors.style_of(role)
    return {"id": str(role.id), "name": role.name, "colours": [f"#{v:06x}" for v in (primary, second, third)
                                                              if v is not None],
            "gradient": second is not None, "label": colors.describe((primary, second, third))}


def profile(bot, guild, member, user_id: int) -> dict:
    storage = bot.storage
    palette = colors.palette(storage, guild)
    held = {r.id for r in getattr(member, "roles", []) or []}
    wearing = next((r for r in palette if r.id in held), None)
    badges = []
    achievements = bot.get_cog("Achievements") if hasattr(bot, "get_cog") else None
    if achievements is not None:
        from .achievements import BADGES
        got = achievements.unlocked(guild.id, user_id)
        badges = [{"key": b.key, "emoji": b.emoji, "name": b.name, "how": b.how, "at": int(got[b.key])}
                  for b in BADGES if b.key in got]
        total_badges = len(BADGES)
    else:
        total_badges = 0
    money = bot.get_cog("Money") if hasattr(bot, "get_cog") else None
    wallet = None
    if money is not None and money.on(guild.id):
        theme = money.theme(guild.id)
        w = money.wallet_of(guild.id, user_id)
        place, of = money.book.rank(guild.id, user_id)
        wallet = {"balance": w["balance"], "season": w["season_earned"], "earned": w["earned"],
                  "singular": theme.singular, "plural": theme.plural, "shop": theme.shop,
                  "rank": place if w["balance"] > 0 else None, "of": of}
        medals = {1: "🥇", 2: "🥈", 3: "🥉"}
        for b in money.book.badges(guild.id, user_id):
            badges.append({"key": f"season-{b['season']}", "emoji": medals.get(b["place"], "🏅"),
                           "name": f"{['', '1st', '2nd', '3rd'][b['place']]} in {b['label']}",
                           "how": f"Earned {b['earned']:,} {theme.plural} that season", "at": 0})
    stored = (storage.get_config(guild.id, "birthdays").get("people") or {}).get(str(user_id))
    inbox = sorted((storage.get_config(guild.id, "voicemail") or {}).get(str(user_id)) or [],
                   key=lambda m: -float(m.get("at") or 0))
    counting = storage.get_config(guild.id, "counting").get("scores") or {}
    chain = storage.get_config(guild.id, "wordchain").get("scores") or {}
    return {
        "colour": {"current": colour_json(wearing) if wearing else None,
                   "palette": [colour_json(r) for r in palette],
                   "gradients": colors.gradients_allowed(guild)},
        "badges": {"unlocked": badges, "total": total_badges},
        "birthday": {"month": stored[0], "day": stored[1]} if stored else None,
        "voicemail": [{"name": m.get("name") or "someone", "text": m.get("text") or "", "at": int(m.get("at") or 0),
                       "heard": bool(m.get("heard"))} for m in inbox[:30]],
        "games": {"counting": int(counting.get(str(user_id), 0)), "wordchain": int(chain.get(str(user_id), 0))},
        "wallet": wallet,
    }


def valid_birthday(month, day) -> tuple[int, int] | None:
    try:
        month, day = int(month), int(day)
    except (TypeError, ValueError):
        return None
    days = [31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    return (month, day) if 1 <= month <= 12 and 1 <= day <= days[month - 1] else None


def set_birthday(storage, guild_id: int, user_id: int, value: tuple[int, int] | None) -> None:
    data = dict(storage.get_config(guild_id, "birthdays"))
    people = dict(data.get("people") or {})
    if value is None:
        people.pop(str(user_id), None)
    else:
        people[str(user_id)] = list(value)
    data["people"] = people
    storage.set_config(guild_id, "birthdays", data)


async def look(bot, guild, member) -> dict:
    """The member's cosmetics for their page: a picture of their wallet as they look now, and what they own."""
    import base64
    wardrobe = bot.get_cog("MoneyWardrobe") if hasattr(bot, "get_cog") else None
    money = bot.get_cog("Money") if hasattr(bot, "get_cog") else None
    if wardrobe is None or money is None or not money.on(guild.id):
        return {"on": False, "preview": None, "owned": []}
    from .money_cosmetics import KIND_NAMES
    wear = await wardrobe.wear_of(guild, member.id)
    png = await wardrobe.wallet_png(guild, member, wear)
    worn = set(wardrobe.closet.wearing(guild.id, member.id).values())
    owned = []
    for o in wardrobe.closet.owned(guild.id, member.id):
        info = wardrobe.describe(guild, o["item"])
        if info is None:
            continue
        owned.append({"item": o["item"], "kind": info["kind"], "kindName": KIND_NAMES[info["kind"]],
                      "name": info["name"], "wearing": o["item"] in worn})
    return {"on": True, "preview": "data:image/png;base64," + base64.b64encode(png).decode(), "owned": owned,
            "shop": money.theme(guild.id).shop}
