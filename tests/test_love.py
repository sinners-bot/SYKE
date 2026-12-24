"""!marry / !divorce / !partner / !gift: SYKE keeps the marriages; money is taken only on a yes."""

import types
from dataclasses import replace

from syke import economy as econ
from syke import love
from syke.bot import Syke
from syke.config import load_settings
from test_economy import FakeAuthor, FakeCtx

GID = 42


class Member(FakeAuthor):
    bot = False


async def setup(tmp_path):
    settings = replace(load_settings(), db_path=str(tmp_path / "l.db"), ai_provider="none", web_enabled=False)
    bot = Syke(settings)
    bot._connection.user = types.SimpleNamespace(id=999, mention="<@999>", name="SYKE")
    eco = econ.Economy(bot)
    await bot.add_cog(eco)
    cog = love.Love(bot)
    await bot.add_cog(cog)
    return cog, cog.game, bot.storage


def married(db, uid):
    found = db.spouse(GID, uid)
    return found and found["partner"]


def cash(db, uid):
    return db.econ_wallet(GID, uid)["cash"]


class Press:
    """Just enough of an interaction for the proposal buttons."""

    def __init__(self, uid):
        self.user = types.SimpleNamespace(id=uid)
        self.edited, self.private = [], []
        self.response = types.SimpleNamespace(defer=self._defer, send_message=self._send, edit_message=self._edit)

    async def _defer(self):
        pass

    async def _send(self, text, **kw):
        self.private.append(text)

    async def _edit(self, **kw):
        self.edited.append(kw)

    async def edit_original_response(self, **kw):
        self.edited.append(kw)


def view_of(ctx):
    return ctx.sent[-1].kwargs["view"]


def test_lookups():
    assert love.find_ring(None) == "paper" and love.find_ring("") == "paper"
    assert love.find_ring("gold") == "gold" and love.find_ring("Gold band") == "gold"
    assert love.find_ring("silver") == "promise" and love.find_ring("diamond ring") == "diamond"
    assert love.find_ring("bottle cap") == "paper" and love.find_ring("yacht") is None
    assert love.find_gift("roses") == "roses" and love.find_gift("rose") == "roses"
    assert love.find_gift("chocolate") == "candy" and love.find_gift("bear") == "teddy"
    assert love.find_gift("") is None and love.find_gift("car") is None


async def test_free_ring_proposal_and_yes(tmp_path):
    cog, game, db = await setup(tmp_path)
    ctx, bo = FakeCtx(uid=1, gid=GID), Member(2, "Bo")
    await cog.marry.callback(cog, ctx, bo)
    assert "proposal" in ctx.replies[-1].title.lower()
    texts = [i.content for i in view_of(ctx).walk_children() if hasattr(i, "content")]
    assert texts[0].startswith(f"-# {bo.mention}")                    # the one being asked is pinged from the card
    press = Press(2)
    await view_of(ctx).yes.callback(press)
    assert "married" in press.edited[-1]["view"].card.title.lower()
    assert married(db, 1) == 2 and married(db, 2) == 1
    assert db.spouse(GID + 1, 1) is None                              # marriages belong to one server


async def test_paid_ring_charged_only_on_yes(tmp_path):
    cog, game, db = await setup(tmp_path)
    db.econ_touch(GID, 1, 500)
    db.econ_adjust(GID, 1, cash=3000)
    before = cash(db, 1)
    ctx, bo = FakeCtx(uid=1, gid=GID), Member(2, "Bo")
    await cog.marry.callback(cog, ctx, bo, ring="gold")
    assert cash(db, 1) == before                      # asking is free
    other = Press(3)
    await view_of(ctx).yes.callback(other)            # a stranger can't accept
    assert other.private and not married(db, 1)
    await view_of(ctx).yes.callback(Press(2))
    assert cash(db, 1) == before - 2500 and married(db, 1) == 2
    assert db.spouse(GID, 1)["ring"] == "gold"


async def test_nobody_pays_when_they_married_someone_else_meanwhile(tmp_path):
    cog, game, db = await setup(tmp_path)
    db.econ_touch(GID, 1, 500)
    db.econ_adjust(GID, 1, cash=3000)
    before = cash(db, 1)
    ctx = FakeCtx(uid=1, gid=GID)
    await cog.marry.callback(cog, ctx, Member(2, "Bo"), ring="gold")
    assert db.marry(GID, 2, 7, "paper")              # Bo married someone else before answering
    press = Press(2)
    await view_of(ctx).yes.callback(press)
    assert cash(db, 1) == before and "off" in press.edited[-1]["view"].card.title.lower()
    assert married(db, 1) is None


async def test_cant_afford_ring_never_posts_a_proposal(tmp_path):
    cog, game, db = await setup(tmp_path)
    ctx = FakeCtx(uid=1, gid=GID)
    await cog.marry.callback(cog, ctx, Member(2, "Bo"), ring="diamond")
    assert "not enough" in ctx.replies[-1].title.lower() and "view" not in ctx.sent[-1].kwargs


async def test_no_button_and_already_taken(tmp_path):
    cog, game, db = await setup(tmp_path)
    ctx = FakeCtx(uid=1, gid=GID)
    await cog.marry.callback(cog, ctx, Member(2, "Bo"))
    press = Press(2)
    await view_of(ctx).no.callback(press)
    assert not married(db, 1) and "not this time" in press.edited[-1]["view"].card.title.lower()
    db.marry(GID, 1, 5, "paper")
    ctx = FakeCtx(uid=1, gid=GID)
    await cog.marry.callback(cog, ctx, Member(2, "Bo"))
    assert "can't" in ctx.replies[-1].title.lower() and "<@5>" in ctx.replies[-1].description


async def test_divorce_is_one_sided_and_confirmed(tmp_path):
    cog, game, db = await setup(tmp_path)
    db.marry(GID, 1, 2, "paper")
    ctx = FakeCtx(uid=1, gid=GID)
    await cog.divorce.callback(cog, ctx)
    view = view_of(ctx)
    await view.confirm.callback(Press(1))
    assert married(db, 1) is None and married(db, 2) is None
    ctx = FakeCtx(uid=1, gid=GID)
    await cog.divorce.callback(cog, ctx)
    assert "nothing to end" in ctx.replies[-1].title.lower()


async def test_partner_card(tmp_path):
    cog, game, db = await setup(tmp_path)
    db.marry(GID, 1, 2, "gold")
    db.add_gift(GID, 2, 1, "roses")
    ctx = FakeCtx(uid=1, gid=GID)
    await cog.partner.callback(cog, ctx)
    said = ctx.replies[-1].description
    assert "<@2>" in said and "Married" in said and "Gold band" in said and "1 gift" in said
    ctx = FakeCtx(uid=3, gid=GID)
    await cog.partner.callback(cog, ctx)
    assert "Single" in ctx.replies[-1].description


async def test_gifts_charge_and_one_free_flower_a_day(tmp_path):
    cog, game, db = await setup(tmp_path)
    db.econ_touch(GID, 1, 500)
    before = cash(db, 1)
    ctx = FakeCtx(uid=1, gid=GID)
    await cog.gift.callback(cog, ctx, Member(2, "Bo"), gift="roses")
    assert cash(db, 1) == before - 60 and "Gift sent" in ctx.replies[-1].title
    await cog.gift.callback(cog, ctx, Member(2, "Bo"), gift="flower")
    assert cash(db, 1) == before - 60 and "Gift sent" in ctx.replies[-1].title
    await cog.gift.callback(cog, ctx, Member(3, "Cy"), gift="flower")
    assert "wildflower a day" in ctx.replies[-1].description
    assert db.gifts_between(GID, 1, 2) == 2
    await cog.gift.callback(cog, ctx, None, gift=None)            # no args: the chapel's shelf
    assert "chapel" in ctx.replies[-1].title.lower()
