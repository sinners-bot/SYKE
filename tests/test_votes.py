"""Votes from listing sites: webhooks, rewards, the vote log and reminders."""

import hashlib
import hmac
import json
import tempfile
import time
import types

import discord

from syke.storage import Storage
from syke.votes import Votes, is_test, signed_by_topgg, voter_of

UID = 123456789012345678


class Chan:
    def __init__(self, cid=10):
        self.id, self.mention, self.sent = cid, f"<#{cid}>", []

    async def send(self, content=None, view=None, allowed_mentions=None, embed=None):
        self.sent.append((content, getattr(view, "card", embed)))


class Member:
    def __init__(self, uid=UID):
        self.id, self.mention, self.roles, self.dms = uid, f"<@{uid}>", [], []

    async def add_roles(self, role, reason=None):
        self.roles.append(role)

    async def send(self, view=None, **kw):
        self.dms.append(view)


class Guild:
    def __init__(self):
        self.id, self.name = 1, "Test Server"
        self.chan, self.member = Chan(), Member()
        self.role = types.SimpleNamespace(id=77, mention="<@&77>")
        self.big = types.SimpleNamespace(id=88, mention="<@&88>")

    def get_channel(self, cid):
        return self.chan if cid == 10 else None

    def get_member(self, uid):
        return self.member if uid == UID else None

    def get_role(self, rid):
        return {77: self.role, 88: self.big}.get(rid)


def _cog():
    st = Storage(tempfile.mktemp(suffix=".db"))
    g = Guild()
    money = types.SimpleNamespace(on=lambda gid: True, paid=[],
                                  theme=lambda gid: types.SimpleNamespace(amount=lambda n: f"{n} Petals"))
    money.pay = lambda gid, uid, amount, kind, note="", earned=False: money.paid.append(amount) or amount
    bot = types.SimpleNamespace(storage=st, guilds=[g], get_guild=lambda gid: g if gid == 1 else None,
                                prefix_for=lambda gid: "!", user=types.SimpleNamespace(id=5),
                                settings=types.SimpleNamespace(dashboard_url="https://sykebot.vercel.app",
                                                               owner_ids=()),
                                get_cog=lambda name: money if name == "Money" else None)
    return Votes(bot), st, g, money


def test_payload_shapes():
    assert voter_of({"user": str(UID), "type": "upvote"}) == UID                          # Top.gg (older)
    assert voter_of({"type": "vote.create", "data": {"user": {"platform_id": str(UID)}}}) == UID   # Top.gg (newer)
    assert voter_of({"userId": UID}) == UID and voter_of({"user": {"id": str(UID)}}) == UID
    assert voter_of({"user": "nope"}) is None
    assert is_test({"type": "test"}) and is_test({"type": "webhook.test"}) and is_test({"test": True})
    assert not is_test({"type": "upvote"})
    body, secret, now = b'{"a":1}', "whs_abc", time.time()
    sig = hmac.new(secret.encode(), f"{int(now)}.".encode() + body, hashlib.sha256).hexdigest()
    assert signed_by_topgg(body, f"t={int(now)},v1={sig}", secret, now)
    assert not signed_by_topgg(body, f"t={int(now)},v1={sig}", "whs_other", now)
    assert not signed_by_topgg(body, f"t={int(now) - 1000},v1={sig}", secret, now)        # too old


async def test_votes_arrive_get_rewarded_and_reminded():
    cog, st, g, money = _cog()
    site, _ = cog.add_site(g, "topgg")
    assert cog.hook_url(1, "topgg") == "https://sykebot.vercel.app/api/votes/1/topgg"
    st.update_config(1, "votes", channel=10, role=77, role_hours=12, money=50, rewards=[{"votes": 2, "role": 88}])
    body = json.dumps({"guild": "1", "user": str(UID), "type": "upvote"}).encode()
    assert (await cog.receive(1, "topgg", {"Authorization": "wrong"}, body))[0] == 401
    assert (await cog.receive(1, "nope", {"Authorization": site["secret"]}, body))[0] == 404
    other = json.dumps({"guild": "2", "user": str(UID)}).encode()
    assert (await cog.receive(1, "topgg", {"Authorization": site["secret"]}, other))[0] == 400
    status, _ = await cog.receive(1, "topgg", {"Authorization": site["secret"]}, json.dumps({"type": "test"}).encode())
    assert status == 200 and "connected" in g.chan.sent[-1][1].title.lower()
    status, _ = await cog.receive(1, "topgg", {"Authorization": site["secret"]}, body)
    assert status == 200 and cog.total(1, UID) == 1 and g.role in g.member.roles and money.paid == [50]
    assert "voted on **Top.gg**" in g.chan.sent[-1][1].description
    assert st.get_config(1, "votes")["sites"][0]["live"] is True                          # no I voted button now
    assert (await cog.receive(1, "topgg", {"Authorization": site["secret"]}, body))[1] == "Already counted."
    cog._recent.clear()
    await cog.receive(1, "topgg", {"Authorization": site["secret"]}, body)
    assert g.big in g.member.roles                                                          # 2 votes milestone
    assert st._read("SELECT COUNT(*) FROM temp_roles", ())[0][0] == 1                     # the role comes off later
    assert await cog.remind_due(time.time()) == 0
    assert await cog.remind_due(time.time() + 12 * 3600 + 5) == 1 and g.member.dms
    # Top.gg's newer signed webhooks
    st.update_config(1, "votes", sites=[dict(st.get_config(1, "votes")["sites"][0], signing="whs_abc")])
    cog._recent.clear()
    now = int(time.time())
    sig = hmac.new(b"whs_abc", f"{now}.".encode() + body, hashlib.sha256).hexdigest()
    assert (await cog.receive(1, "topgg", {"x-topgg-signature": f"t={now},v1={sig}"}, body))[0] == 200
    assert (await cog.receive(1, "topgg", {"x-topgg-signature": f"t={now},v1=bad"}, body))[0] == 401


def test_sites_need_a_link_unless_known_and_i_voted_still_works():
    cog, st, g, _ = _cog()
    site, problem = cog.add_site(g, "Discadia")
    assert site is None and "vote link" in problem
    site, _ = cog.add_site(g, "Discadia", "https://discadia.com/vote/test", "24h")
    assert site["cooldown"] == 86400 and site["name"] == "Discadia"
    rows = cog.rows(g)
    assert any(isinstance(c, discord.ui.DynamicItem) for c in rows[0].children)
    said = cog.voted(g, g.member, "discadia", 10)
    assert "DM you" in said and "already" in cog.voted(g, g.member, "discadia", 10)


def test_a_link_on_its_own_is_enough():
    cog, st, g, _ = _cog()
    site, problem = cog.add_site(g, "https://guilds.me/servers/1587530011299160199")
    assert not problem and site["key"] == "guildsme" and site["name"] == "Guilds.me"
    assert site["url"] == "https://guilds.me/servers/1587530011299160199"
    site, _ = cog.add_site(g, "https://discadia.com/vote/test", "24h")
    assert site["key"] == "discadia" and site["cooldown"] == 86400
    site, _ = cog.add_site(g, "https://www.somelist.net/server/1")
    assert site["name"] == "somelist.net"
    fresh, _, g2, _ = _cog()
    assert fresh.add_site(g2, "guilds")[0]["url"] == "https://guilds.me/servers/1"


async def test_a_key_the_site_made_itself_works():
    cog, st, g, _ = _cog()
    cog.add_site(g, "guilds")
    st.update_config(1, "votes", channel=10,
                     sites=[dict(st.get_config(1, "votes")["sites"][0], signing="7e54772f-site-made")])
    body = json.dumps({"user": str(UID)}).encode()
    assert (await cog.receive(1, "guildsme", {"Authorization": "7e54772f-site-made"}, body))[0] == 200
    cog._recent.clear()
    assert (await cog.receive(1, "guildsme", {"Authorization": "Bearer 7e54772f-site-made"}, body))[0] == 200
    assert (await cog.receive(1, "guildsme", {"Authorization": "nope"}, body))[0] == 401


def test_known_sites_follow_their_real_wait_unless_set():
    cog, st, g, _ = _cog()
    cog.add_site(g, "guilds")
    st.update_config(1, "votes", sites=[dict(st.get_config(1, "votes")["sites"][0], cooldown=43200)])  # saved earlier
    assert cog.site(g, "guildsme")["cooldown"] == 6 * 3600
    cog.add_site(g, "guilds", "8h")
    assert cog.site(g, "guildsme")["cooldown"] == 8 * 3600
