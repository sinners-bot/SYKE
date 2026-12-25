"""The dashboard's SYKE Inc. page."""

import discord

from syke import company as co, economy as econ
from tests.test_api import Chan
from tests.test_api_manage import call, setup
from tests.test_serverbuild import GID


class PictureChan(Chan):
    def permissions_for(self, who):
        return discord.Permissions(send_messages=True, embed_links=True, attach_files=True, view_channel=True)


def company_setup():
    a, bot, guild, general, logs, routes = setup()
    memos = PictureChan(203, "memos")
    guild.channels.append(memos)
    bot.tz_for = lambda gid: None
    bot.cogs["Economy"] = econ.Economy(bot)
    bot.cogs["Company"] = co.Company(bot)
    return a, bot, guild, general, logs, memos, routes


async def test_page_shows_settings_ladder_and_the_syke_500():
    a, bot, guild, general, logs, memos, routes = company_setup()
    bot.storage.econ_touch(GID, 5, 500)
    bot.storage.econ_career(GID, 5, 120, co.month_tag())
    status, data = await call(a, routes, "GET", "/company")
    assert status == 200, data
    assert data["open"] is True and data["compact"] is True and data["startCash"] == econ.STARTING_CASH
    assert data["memos"]["enabled"] is False and set(data["memos"]["kinds"]) == set(co.MEMO_KINDS)
    assert [t["name"] for t in data["titles"]][0] == "Intern" and data["titles"][3]["count"] == 1
    assert data["rich"][0]["id"] == "5" and data["rich"][0]["title"] == "Team Lead"
    assert data["eotm"]["standings"][0]["points"] == 120 and data["totals"]["players"] == 1


async def test_settings_save_and_are_checked():
    a, bot, guild, general, logs, memos, routes = company_setup()
    status, data = await call(a, routes, "PUT", "/company", {"memos": {"enabled": True}})
    assert status == 422 and data["field"] == "memos.channel"
    status, data = await call(a, routes, "PUT", "/company", {"memos": {"channel": "201", "enabled": True}})
    assert status == 422 and "Attach Files" in data["error"]
    status, data = await call(a, routes, "PUT", "/company", {"memos": {"channel": "203", "enabled": True, "every": 4,
                                                                         "kinds": ["pizza", "quiz", "nope"]}})
    assert status == 200, data
    assert data["memos"] == {**data["memos"], "enabled": True, "channel": "203", "every": 4, "kinds": ["pizza", "quiz"]}
    status, data = await call(a, routes, "PUT", "/company", {"memos": {"every": 5}})
    assert status == 422
    status, data = await call(a, routes, "PUT", "/company", {"memos": {"kinds": []}})
    assert status == 422 and data["field"] == "memos.kinds"
    status, data = await call(a, routes, "PUT", "/company", {"startCash": 2500, "open": False})
    assert status == 200 and data["startCash"] == 2500 and data["open"] is False
    assert bot.cogs["Economy"].starting_cash(GID) == 2500
    assert econ.compact_pictures(bot.storage, GID) is True
    status, data = await call(a, routes, "PUT", "/company", {"compact": False})
    assert status == 200 and data["compact"] is False
    assert econ.compact_pictures(bot.storage, GID) is False and bot.cogs["Economy"].compact(GID) is False
    assert econ.seasonal_pictures(bot.storage, GID) is True
    status, data = await call(a, routes, "PUT", "/company", {"seasonal": False})
    assert status == 200 and data["seasonal"] is False and bot.cogs["Economy"].festive(GID) is False
    status, data = await call(a, routes, "PUT", "/company", {"startCash": -1})
    assert status == 422 and data["field"] == "startCash"
    assert "Company memos **on**" in logs.sent[0]["embed"].description


async def test_send_a_memo_and_end_its_effect():
    a, bot, guild, general, logs, memos, routes = company_setup()
    status, data = await call(a, routes, "POST", "/company/memo", {"kind": "audit"})
    assert status == 422 and data["field"] == "memos.channel"
    await call(a, routes, "PUT", "/company", {"memos": {"channel": "203"}})
    status, data = await call(a, routes, "POST", "/company/memo", {"kind": "audit"})
    assert status == 200 and data["status"]["audit"] and memos.sent
    assert data["history"][0]["kind"] == "audit"
    status, data = await call(a, routes, "POST", "/company/end", {"effect": "audit"})
    assert status == 200 and data["status"]["audit"] is None
    status, data = await call(a, routes, "POST", "/company/memo", {"kind": "lottery"})
    assert status == 422
