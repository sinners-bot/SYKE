"""SYKE Inc.: departments and their shifts, the title ladder, reviews, memos and Employee of the Month."""

import random
import re
import time
import types
from dataclasses import replace

import discord
import pytest

from syke import company as co, economy as econ, shifts, strip_extras as sx
from syke.bot import Syke
from syke.config import load_settings
from test_economy import FakeCtx

NS = types.SimpleNamespace
GID = 42


@pytest.fixture()
def bot(tmp_path):
    settings = replace(load_settings(), db_path=str(tmp_path / "c.db"), ai_provider="none", web_enabled=False)
    b = Syke(settings)
    b._connection.user = NS(id=999, mention="<@999>", name="SYKE")
    return b


@pytest.fixture()
def inc(bot):
    eco = econ.Economy(bot)
    extras = sx.StripExtras(bot)
    company = co.Company(bot)
    cogs = {"Economy": eco, "StripExtras": extras, "Company": company}
    bot.get_cog = lambda name: cogs.get(name)
    bot.storage.update_config(GID, econ.CONFIG_KEY, open=True)
    return eco, company


# The ladder

def test_titles_climb_and_pay_more():
    assert co.title_for(0).name == "Intern" and co.title_for(14).name == "Intern"
    assert co.title_for(15).name == "Associate" and co.title_for(10_000).name == "SYKE's Favourite"
    assert [t.pay for t in co.TITLES] == sorted(t.pay for t in co.TITLES)
    assert co.next_title(750) is None and co.next_title(0).name == "Associate"
    assert co.progress_bar(0, 10) == "░" * 10 and co.progress_bar(800, 10) == "█" * 10


def test_months():
    assert co.previous_month(202601) == 202512 and co.previous_month(202612) == 202611
    assert co.month_name(202611) == "November 2026"


# Shifts

@pytest.mark.parametrize("dept", list(co.DEPARTMENTS))
def test_every_shift_has_exactly_one_right_answer(dept):
    rng = random.Random(7)
    for _ in range(60):
        question, options, right = co.make_task(dept, rng)
        assert len(options) == 4 and len(set(options)) == 4 and 0 <= right < 4 and question
        if dept == "mailroom":
            assert options[right] == question.split("**`")[1].split("`**")[0]
        if dept == "finance":
            nums = [int(x.replace(",", "")) for x in re.findall(r"\*\*([\d,]+)\*\*", question)]
            assert options[right] == f"{nums[0] - nums[1] - nums[2]:,}"
        if dept == "hr":
            assert options[right] in co.FAKE_EXPENSES and sum(o in co.FAKE_EXPENSES for o in options) == 1
        if dept == "marketing":
            meaning = question.split("**")[1]
            assert co.BUZZWORDS[options[right]] == meaning
        if dept == "breakroom":
            drink = question.split("**")[1]
            assert options[right] in co.COFFEES[drink]
            assert sum(o in co.COFFEES[drink] for o in options) == 1


def test_shift_results_reward_right_and_fast():
    fast, slow, wrong, froze = (co.shift_result(1, 1, 3), co.shift_result(1, 1, 15), co.shift_result(0, 1, 3),
                                co.shift_result(None, 1, 20))
    assert fast[0] > slow[0] > wrong[0] > froze[0] and fast[1] == 3 and wrong[1] == 0 and froze[1] == 0


def test_department_names_and_old_jobs():
    assert co.department_key("Break Room") == "breakroom" and co.department_key("dj") == "marketing"
    assert co.department_key("valet") == "mailroom" and co.department_key("nope") is None


async def test_shift_pays_earns_points_and_promotes(inc):
    eco, company = inc
    ctx = FakeCtx()
    eco.bot.storage.econ_touch(GID, 1, econ.STARTING_CASH)
    eco.bot.storage.econ_career(GID, 1, 14, co.month_tag())
    await company.career.callback(company, ctx, department="finance")
    assert "Not yet" in ctx.replies[-1].title
    await company.job.callback(company, ctx)
    game = ctx.sent[-1].kwargs["view"]
    assert isinstance(game, shifts.Conveyor) and len(game.parcels) == 4          # an Intern sorts four
    before = eco.bot.storage.econ_wallet(GID, 1)["cash"]
    for _, _, right in list(game.parcels):
        await game.pick(right)
    after = eco.bot.storage.econ_wallet(GID, 1)
    assert after["job_shifts"] == 1 and after["cash"] > before and after["career_xp"] == 17
    result = ctx.sent[-1].edits[-1]
    card, certificate = result["embeds"]                     # the shift, then the framed certificate
    assert "Sorted **4/4**" in card.description and isinstance(result["view"], shifts.Overtime)
    assert any("Associate" in f.value for f in card.fields if "Promoted" in f.name)
    assert card.image.url == "attachment://shift.png" and certificate.image.url == "attachment://promotion.png"
    assert "Associate" in certificate.title
    assert [f.filename for f in result["attachments"]] == ["shift.png", "promotion.png"]
    await company.job.callback(company, ctx)
    assert "Off the clock" in ctx.replies[-1].title


async def test_quiz_departments_and_promotion(inc, monkeypatch):
    eco, company = inc
    ctx = FakeCtx()
    eco.bot.storage.econ_touch(GID, 1, econ.STARTING_CASH)
    eco.bot.storage.econ_career(GID, 1, 13, co.month_tag())
    eco.bot.storage.update_config(GID, "jobs", **{"1": "hr"})
    monkeypatch.setattr(co, "make_task", lambda dept, rng: ("Q?", ["a", "b", "c", "d"], 2))
    await company.job.callback(company, ctx)
    game = ctx.sent[-1].kwargs["view"]
    assert isinstance(game, shifts.Quiz)
    await game.pick(2, took=1.0)
    w = eco.bot.storage.econ_wallet(GID, 1)
    assert w["career_xp"] == 16 and w["month_xp"] == 16
    card = ctx.sent[-1].edits[-1]["embeds"][0]
    promo = next(f for f in card.fields if "Promoted" in f.name)
    assert "Associate" in promo.value and "Finance" in promo.value
    await company.career.callback(company, ctx, department="finance")
    assert company.department_of(GID, 1) == "finance"


async def test_overtime_doubles_or_halves(inc):
    eco, company = inc
    eco.bot.storage.econ_touch(GID, 1, 0)

    async def shift_then_overtime(clean: bool):
        ctx = FakeCtx()
        eco.bot.storage.econ_adjust(GID, 1, job_at=0)
        await company.job.callback(company, ctx)
        game = ctx.sent[-1].kwargs["view"]
        for _, _, right in list(game.parcels):
            await game.pick(right)
        cash_after_shift = eco.bot.storage.econ_wallet(GID, 1)["cash"]
        offer = ctx.sent[-1].edits[-1]["view"]
        await offer.go(None)
        ot = ctx.sent[-1].edits[-1]["view"]
        assert isinstance(ot, shifts.Conveyor) and ot.overtime and len(ot.parcels) == 3
        for _, _, right in list(ot.parcels):
            await ot.pick(right if clean else (right + 1) % 4)
        return cash_after_shift, eco.bot.storage.econ_wallet(GID, 1)["cash"], ctx.sent[-1].edits[-1]["embed"]

    start = eco.bot.storage.econ_wallet(GID, 1)["cash"]
    after_shift, after_ot, card = await shift_then_overtime(True)
    pay = after_shift - start
    assert after_ot - after_shift == pay and "paid double" in card.description
    after_shift, after_ot, card = await shift_then_overtime(False)
    assert after_shift - after_ot > 0 and "half" in card.description


async def test_title_raises_payday(inc):
    eco, company = inc
    ctx = FakeCtx()
    eco.bot.storage.econ_touch(GID, 1, econ.STARTING_CASH)
    eco.bot.storage.econ_career(GID, 1, 750, co.month_tag())
    before = eco.bot.storage.econ_wallet(GID, 1)["cash"]
    await eco.daily.callback(eco, ctx)
    paid = eco.bot.storage.econ_wallet(GID, 1)["cash"] - before
    assert paid == int(econ.daily_reward(1) * 3.0) and "SYKE's Favourite" in ctx.replies[-1].description


async def test_work_earns_a_point(inc):
    eco, company = inc
    ctx = FakeCtx()
    await eco.work.callback(eco, ctx)
    assert eco.bot.storage.econ_wallet(GID, 1)["career_xp"] == co.WORK_XP


async def test_review_needs_shifts_then_rates(inc):
    eco, company = inc
    ctx = FakeCtx()
    eco.bot.storage.econ_touch(GID, 1, econ.STARTING_CASH)
    await company.review.callback(company, ctx)
    assert "Not enough" in ctx.replies[-1].title
    eco.bot.storage.econ_career(GID, 1, 12, co.month_tag(), job_shifts=4)       # 3 points a shift
    before = eco.bot.storage.econ_wallet(GID, 1)["cash"]
    await company.review.callback(company, ctx)
    w = eco.bot.storage.econ_wallet(GID, 1)
    assert "Exceeds expectations" in ctx.replies[-1].description and w["cash"] > before
    assert w["career_xp"] == 22 and w["review_xp"] == 22 and w["review_shifts"] == 4
    await company.review.callback(company, ctx)
    assert "isn't due" in ctx.replies[-1].title


def test_rating_bands():
    assert co.rating_for(9, 3)[0] == "Exceeds expectations"
    assert co.rating_for(6, 3)[0] == "Meets expectations"
    assert co.rating_for(0, 5)[0] == "On a performance plan"


# Memos

class FakeChannel:
    def __init__(self):
        self.id = 77
        self.sent = []
        self.mention = "<#77>"

    async def send(self, **kwargs):
        self.sent.append(kwargs)
        return NS(id=len(self.sent), edit=lambda **k: None)


def fake_guild(channel):
    return NS(id=GID, me=None, get_channel=lambda cid: channel if cid == channel.id else None,
              get_role=lambda rid: None, get_member=lambda uid: None)


@pytest.mark.parametrize("kind", list(co.MEMO_KINDS))
async def test_every_memo_posts_with_art_and_does_its_thing(inc, kind):
    eco, company = inc
    channel = FakeChannel()
    eco.bot.storage.update_config(GID, co.CONFIG, memos=True, channel=channel.id)
    eco.bot.tz_for = lambda gid: None
    sent = await company.send_memo(fake_guild(channel), kind)
    assert sent == kind and channel.sent
    msg = channel.sent[-1]
    assert msg["embed"].title.startswith(("💸", "🍕", "🎉", "🔍", "🏗️", "📈", "📉", "❓"))
    assert msg["file"].filename == "memo.png"
    history = eco.bot.storage.get_config(GID, co.CONFIG)["history"]
    assert history[0]["kind"] == kind
    status = company.status(GID)
    if kind == "bonus":
        assert eco.happy(GID) > 1 and status["bonus"]
    if kind == "audit":
        assert eco.audited(GID) and status["audit"]
        ctx = FakeCtx()
        eco.bot.storage.econ_touch(GID, 1, 500)
        await eco.deposit.callback(eco, ctx, "100")
        assert "frozen" in ctx.replies[-1].title
    if kind == "restructure":
        r = eco.bot.storage.get_config(GID, co.CONFIG)["restructure"]
        assert company.department_mult(GID, r["boost"]) == 2.0 and company.department_mult(GID, r["cut"]) == 0.5
    if kind in ("pizza", "fun", "quiz"):
        assert msg["view"] is not None


async def test_pizza_slices_run_out(inc):
    eco, company = inc
    gid = GID
    view = co.ClaimView(label="x", emoji="🍕", limit=2, minutes=1, gone="gone",
                        reward=lambda m: _amount(eco, gid, m))
    replies = []

    class Resp:
        async def send_message(self, text, ephemeral=False):
            replies.append(text)

    class Msg:
        async def edit(self, **k):
            pass

    for uid in (1, 1, 2, 3):
        await view.claim(NS(user=NS(id=uid), response=Resp(), message=Msg()))
    assert "already" in replies[1] and replies[3] == "gone"
    assert eco.bot.storage.econ_wallet(gid, 1)["cash"] == 100 and eco.bot.storage.econ_wallet(gid, 3)["cash"] == 0


async def _amount(eco, gid, member):
    eco.bot.storage.econ_adjust(gid, member.id, cash=100)
    return "ok"


async def test_memo_schedule(inc):
    eco, company = inc
    channel = FakeChannel()
    guild = fake_guild(channel)
    eco.bot.tz_for = lambda gid: None
    await company.check_guild(guild, time.time())
    assert not channel.sent                                        # memos are off until an admin turns them on
    eco.bot.storage.update_config(GID, co.CONFIG, memos=True, channel=channel.id, every=2)
    await company.check_guild(guild, time.time())
    nxt = eco.bot.storage.get_config(GID, co.CONFIG)["next_at"]
    assert time.time() < nxt <= time.time() + 2 * 3600 and not channel.sent
    await company.check_guild(guild, nxt + 1)
    assert len(channel.sent) == 1 and eco.bot.storage.get_config(GID, co.CONFIG)["next_at"] > nxt


async def test_employee_of_the_month(inc):
    eco, company = inc
    channel = FakeChannel()
    guild = fake_guild(channel)
    eco.bot.tz_for = lambda gid: None
    eco.bot.storage.update_config(GID, co.CONFIG, channel=channel.id)
    last = co.previous_month(co.month_tag())
    eco.bot.storage.econ_career(GID, 1, 30, last)
    eco.bot.storage.econ_career(GID, 2, 50, last)
    await company.check_guild(guild, time.time())                  # the first check only remembers where we are
    assert int(eco.bot.storage.get_config(GID, co.CONFIG)["eotm_month"]) == last and not channel.sent
    eco.bot.storage.update_config(GID, co.CONFIG, eotm_month=co.previous_month(last))
    await company.check_guild(guild, time.time())
    cfg = eco.bot.storage.get_config(GID, co.CONFIG)
    assert cfg["eotm_holder"] == 2 and cfg["eotm_wins"] == {"2": 1}
    assert eco.bot.storage.econ_wallet(GID, 2)["cash"] == co.EOTM_BONUS
    assert "Employee of the Month" in channel.sent[-1]["embed"].title
    await company.check_guild(guild, time.time())
    assert len(channel.sent) == 1                                  # crowned once


async def test_shock_moves_the_market(inc):
    eco, company = inc
    extras = eco.bot.get_cog("StripExtras")
    before = dict(extras.market(GID)["prices"])
    extras.shock(GID, 0.5)
    after = extras.market(GID)["prices"]
    assert all(after[t] == round(before[t] * 0.5, 2) for t in before)


# Pictures

class Member:
    def __init__(self, uid, name):
        self.id, self.display_name, self.bot, self.mention = uid, name, False, f"<@{uid}>"
        self.display_avatar = NS(with_size=lambda size: NS(read=self._read))

    async def _read(self):
        from syke.company_art import MARK
        return MARK.read_bytes()


def picture_ctx(members):
    from test_economy import FakeCtx as Ctx
    ctx = Ctx()
    ctx.guild = NS(id=GID, me=None, name="The Office", get_member=lambda uid: members.get(uid),
                   get_role=lambda rid: None)
    return ctx


async def test_review_comes_as_a_report_card(inc):
    eco, company = inc
    ctx = FakeCtx()
    eco.bot.storage.econ_touch(GID, 1, econ.STARTING_CASH)
    eco.bot.storage.econ_career(GID, 1, 12, co.month_tag(), job_shifts=4)
    await company.review.callback(company, ctx)
    sent = ctx.sent[-1].kwargs
    review, certificate = sent["embeds"]                          # 22 points: promoted to Associate too
    assert review.image.url == "attachment://review.png" and "Associate" in certificate.title
    assert [f.filename for f in sent["files"]] == ["review.png", "promotion.png"]


async def test_org_chart_puts_everyone_under_their_title(inc):
    eco, company = inc
    members = {1: Member(1, "Ada"), 2: Member(2, "Bo"), 3: Member(3, "Cy")}
    for uid, xp in ((1, 0), (2, 20), (3, 800)):
        eco.bot.storage.econ_career(GID, uid, xp, co.month_tag(), job_shifts=1)
    eco.bot.storage.econ_touch(GID, 4, 500)                       # never worked a shift: not on the chart
    ctx = picture_ctx(members)
    await company.orgchart.callback(company, ctx)
    sent = ctx.sent[-1].kwargs
    assert "**3** people" in sent["embed"].description and "SYKE's Favourite" in sent["embed"].description
    assert sent["file"].filename == "orgchart.png" and sent["embed"].image.url == "attachment://orgchart.png"
    assert [r["user_id"] for r in eco.bot.storage.econ_roster(GID)] == [3, 2, 1]


async def test_employee_of_the_month_gets_a_poster(inc):
    eco, company = inc
    channel = FakeChannel()
    winner = Member(2, "Bo")
    guild = NS(id=GID, me=None, get_channel=lambda cid: channel if cid == channel.id else None,
               get_role=lambda rid: None, get_member=lambda uid: winner if uid == 2 else None)
    eco.bot.storage.update_config(GID, co.CONFIG, channel=channel.id)
    last = co.previous_month(co.month_tag())
    eco.bot.storage.econ_career(GID, 2, 50, last)
    await company.crown(guild, last)
    msg = channel.sent[-1]
    assert msg["file"].filename == "eotm.png" and msg["embed"].image.url == "attachment://eotm.png"
    assert eco.bot.storage.get_config(GID, co.CONFIG)["eotm_points"] == 50
    ctx = picture_ctx({2: winner})
    await company.eotm.callback(company, ctx)
    assert ctx.sent[-1].kwargs["file"].filename == "eotm.png"


async def test_the_syke_500_and_sykex_come_as_pictures(inc):
    eco, company = inc
    members = {1: Member(1, "Ada"), 2: Member(2, "Bo")}
    eco.bot.storage.econ_touch(GID, 1, 900)
    eco.bot.storage.econ_touch(GID, 2, 500)
    ctx = picture_ctx(members)
    await eco.rich.callback(eco, ctx)
    assert ctx.sent[-1].kwargs["file"].filename == "syke-500.png"
    assert "SYKE 500" in ctx.replies[-1].title
    extras = eco.bot.get_cog("StripExtras")
    await extras.stocks.callback(extras, ctx)
    sent = ctx.sent[-1].kwargs
    assert sent["file"].filename == "sykex.png" and sent["embed"].image.url == "attachment://sykex.png"


async def test_december_decorations_follow_the_switch(inc, monkeypatch):
    eco, company = inc

    class December(econ.datetime):
        @classmethod
        def now(cls, tz=None):
            return econ.datetime(2026, 12, 25, tzinfo=tz)

    monkeypatch.setattr(econ, "datetime", December)
    assert eco.festive(GID) is True and company.look(GID) == {"compact": True, "festive": True}
    eco.bot.storage.update_config(GID, econ.CONFIG_KEY, seasonal=False)
    assert eco.festive(GID) is False

    class June(econ.datetime):
        @classmethod
        def now(cls, tz=None):
            return econ.datetime(2026, 6, 1, tzinfo=tz)

    eco.bot.storage.update_config(GID, econ.CONFIG_KEY, seasonal=True)
    monkeypatch.setattr(econ, "datetime", June)
    assert eco.festive(GID) is False


def test_departments_use_syke_s_own_icons_once_uploaded(inc):
    eco, company = inc
    finance = co.DEPARTMENTS["finance"]
    assert company.icon(finance) == "📊"
    eco.icons["dept_finance"] = "<:strip_dept_finance:9>"
    assert company.icon(finance) == "<:strip_dept_finance:9>"
    game = company.make_game("finance", 1, 1, None)
    assert game.icon == "<:strip_dept_finance:9>" and game.card().title.startswith("<:strip_dept_finance:9>")
