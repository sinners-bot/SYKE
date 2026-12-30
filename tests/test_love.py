"""!marry / !divorce / !partner / !gift: SYKE keeps the marriages; rings and gifts are free."""

import types
from dataclasses import replace

from syke import love
from syke.bot import Syke
from syke.config import load_settings
from fakes import FakeAuthor, FakeCtx

GID = 42


class Member(FakeAuthor):
    bot = False


async def setup(tmp_path):
    settings = replace(load_settings(), db_path=str(tmp_path / "l.db"), ai_provider="none", web_enabled=False)
    bot = Syke(settings)
    bot._connection.user = types.SimpleNamespace(id=999, mention="<@999>", name="SYKE")
    cog = love.Love(bot)
    await bot.add_cog(cog)
    return cog, cog.game, bot.storage


def married(db, uid):
    found = db.spouse(GID, uid)
    return found and found["partner"]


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


async def test_any_ring_is_free_and_only_they_can_accept(tmp_path):
    cog, game, db = await setup(tmp_path)
    ctx, bo = FakeCtx(uid=1, gid=GID), Member(2, "Bo")
    await cog.marry.callback(cog, ctx, bo, ring="diamond")
    assert "Diamond solitaire" in ctx.replies[-1].description
    other = Press(3)
    await view_of(ctx).yes.callback(other)            # a stranger can't accept
    assert other.private and not married(db, 1)
    await view_of(ctx).yes.callback(Press(2))
    assert married(db, 1) == 2 and db.spouse(GID, 1)["ring"] == "diamond"


async def test_the_wedding_is_off_when_they_married_someone_else_meanwhile(tmp_path):
    cog, game, db = await setup(tmp_path)
    ctx = FakeCtx(uid=1, gid=GID)
    await cog.marry.callback(cog, ctx, Member(2, "Bo"), ring="gold")
    assert db.marry(GID, 2, 7, "paper")              # Bo married someone else before answering
    press = Press(2)
    await view_of(ctx).yes.callback(press)
    assert "off" in press.edited[-1]["view"].card.title.lower() and married(db, 1) is None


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


async def test_gifts_are_free_and_each_one_once_a_day(tmp_path):
    cog, game, db = await setup(tmp_path)
    ctx = FakeCtx(uid=1, gid=GID)
    await cog.gift.callback(cog, ctx, Member(2, "Bo"), gift="watch")
    assert "Gift sent" in ctx.replies[-1].title and "Gold watch" in ctx.replies[-1].description
    await cog.gift.callback(cog, ctx, Member(2, "Bo"), gift="flower")
    assert "Gift sent" in ctx.replies[-1].title
    await cog.gift.callback(cog, ctx, Member(3, "Cy"), gift="watch")         # the same gift again today
    assert "already given a gold watch today" in ctx.replies[-1].description
    assert db.gifts_between(GID, 1, 2) == 2
    await cog.gift.callback(cog, ctx, None, gift=None)            # no args: the chapel's shelf
    assert "chapel" in ctx.replies[-1].title.lower()
