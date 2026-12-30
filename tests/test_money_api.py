"""The dashboard's economy page routes."""

from syke.money import Money
from syke.money_goals import MoneyGoals
from syke.money_shop import MoneyShop
from tests.test_api_manage import call, setup
from tests.test_serverbuild import GID


def with_economy():
    a, bot, guild, general, logs, routes = setup()
    cogs = {}
    bot.get_cog = lambda name: cogs.get(name)
    money = Money(bot)

    async def no_image(url):
        return None
    money.image = no_image
    cogs.update(Money=money, MoneyShop=MoneyShop(bot), MoneyGoals=MoneyGoals(bot))
    return a, bot, guild, logs, routes, cogs


async def test_economy_page_and_changes():
    a, bot, guild, logs, routes, cogs = with_economy()
    status, data = await call(a, routes, "GET", "/economy")
    assert status == 200 and data["on"] and data["preview"].startswith("data:image/png;base64,")
    assert data["theme"]["plural"] == "Coins" and {p["key"] for p in data["perks"]} >= {"colour", "pack", "emoji"}
    status, data = await call(a, routes, "PUT", "/economy/perks", {"colour": {"on": False, "price": 50, "days": 3}})
    colour = next(p for p in data["perks"] if p["key"] == "colour")
    assert status == 200 and (colour["on"], colour["price"], colour["days"]) == (False, 50, 3)
    assert "Name colour" in logs.sent[-1]["embed"].description
    status, data = await call(a, routes, "PUT", "/economy/perks", {"colour": {"on": True, "price": 50, "days": 0}})
    assert status == 422
    status, data = await call(a, routes, "PUT", "/economy/items", {"items": [{"name": "Shoutout", "price": 300,
                                                                             "stock": 2, "once": True}]})
    assert status == 200 and data["items"][0]["name"] == "Shoutout" and data["items"][0]["stock"] == 2
    status, data = await call(a, routes, "PUT", "/economy/items", {"items": [{"name": "", "price": 3}]})
    assert status == 422
    status, data = await call(a, routes, "POST", "/economy/theme", {"singular": "Bean", "shop": "The Café",
                                                                   "style": "cozy", "icon": "☕"})
    assert data["theme"]["plural"] == "Beans" and data["theme"]["style"] == "cozy"
    status, data = await call(a, routes, "POST", "/economy/goal", {"name": "Movie night", "target": 5000})
    assert data["goal"]["name"] == "Movie night"
    status, data = await call(a, routes, "POST", "/economy/goal", {"name": "Another", "target": 5})
    assert status == 422
    status, data = await call(a, routes, "DELETE", "/economy/goal", {})
    assert data["goal"] is None
    status, data = await call(a, routes, "POST", "/economy/bounties", {"kind": "voice", "goal": 60, "reward": 200,
                                                                      "task": "", "channel": ""})
    assert data["bounties"][0]["task"].startswith("Spend 60 minutes") and data["bounties"][0]["paidBy"] == "server"
    bid = data["bounties"][0]["id"]
    status, data = await call(a, routes, "DELETE", "/economy/bounties/{bid}", {}, {"bid": str(bid)})
    assert data["bounties"] == []
    cogs["Money"].pay(GID, 7, 500, "admin")
    status, data = await call(a, routes, "POST", "/economy/reset", {})
    assert data["totals"]["wallets"] == 0


async def test_theme_ideas_come_with_previews():
    a, bot, guild, logs, routes, cogs = with_economy()
    status, data = await call(a, routes, "POST", "/economy/suggest", {})
    assert status == 200 and data["ideas"] and all(i["preview"].startswith("data:image/png") for i in data["ideas"])
