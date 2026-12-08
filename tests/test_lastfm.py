"""Last.fm commands against a mocked API."""

import tempfile
import types

import httpx

from syke.lastfm import LastFM, image_url, parse_period, render_chart
from syke.storage import Storage

ART = [{"size": "extralarge", "#text": "https://lastfm.freetls.fastly.net/i/u/300x300/abc.png"}]


def handler(request: httpx.Request) -> httpx.Response:
    q = dict(request.url.params)
    m, user = q.get("method"), q.get("user") or q.get("username")
    if request.url.host != "ws.audioscrobbler.com":
        return httpx.Response(404)
    if user == "ghost":
        return httpx.Response(200, json={"error": 6, "message": "User not found"})
    if m == "user.getInfo":
        return httpx.Response(200, json={"user": {"name": user.capitalize(), "playcount": "12345"}})
    if m == "user.getRecentTracks":
        return httpx.Response(200, json={"recenttracks": {"track": [{
            "name": "Nights", "artist": {"#text": "Frank Ocean"}, "album": {"#text": "Blonde"},
            "url": "https://www.last.fm/music/x", "image": ART, "@attr": {"nowplaying": "true"}}]}})
    if m == "track.getInfo":
        return httpx.Response(200, json={"track": {"userplaycount": "42"}})
    if m == "user.getTopArtists":
        return httpx.Response(200, json={"topartists": {"artist": [{"name": "Frank Ocean", "playcount": "900"},
                                                                   {"name": "SZA", "playcount": "500"}]}})
    if m == "artist.getInfo":
        plays = {"Ada": "300", "Bo": "1200", "Cy": "0"}[user]
        return httpx.Response(200, json={"artist": {"name": "Frank Ocean", "stats": {"userplaycount": plays}}})
    return httpx.Response(200, json={"error": 3, "message": "Invalid method"})


class Member:
    def __init__(self, uid, name):
        self.id, self.display_name = uid, name
        self.display_avatar = types.SimpleNamespace(url="https://cdn/a.png")


def _setup(key="k"):
    st = Storage(tempfile.mktemp(suffix=".db"))
    bot = types.SimpleNamespace(storage=st, prefix_for=lambda gid: "!", settings=types.SimpleNamespace(lastfm_api_key=key))
    cog = LastFM(bot)
    cog._http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    members = {7: Member(7, "Ada"), 8: Member(8, "Bo"), 9: Member(9, "Cy")}
    guild = types.SimpleNamespace(id=1, get_member=members.get)
    replies = []

    async def reply(*a, **kw):
        replies.append(kw.get("embed"))

    class Typing:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False
    ctx = types.SimpleNamespace(guild=guild, author=members[7], reply=reply, typing=lambda: Typing())
    return cog, st, ctx, replies, members


def test_helpers():
    assert parse_period("7d") == "7day" and parse_period("year") == "12month" and parse_period("x") is None
    assert image_url(ART).endswith("abc.png")
    assert image_url([{"size": "extralarge", "#text": "https://x/2a96cbd8b46e442fc41c2b86b821562f.png"}]) is None
    png = render_chart([{"name": "Blonde", "artist": {"name": "Frank Ocean"}}] * 9, [None] * 9)
    assert png.startswith(b"\x89PNG")


async def test_needs_a_key_and_a_link():
    cog, st, ctx, replies, _ = _setup(key="")
    await cog.fm.callback(cog, ctx)
    assert "isn't set up" in replies[-1].title
    cog, st, ctx, replies, _ = _setup()
    await cog.fm.callback(cog, ctx)
    assert "Link your Last.fm" in replies[-1].title


async def test_link_and_now_playing():
    cog, st, ctx, replies, _ = _setup()
    await cog.fm_set.callback(cog, ctx, "ada")
    assert st.lastfm_user(7) == "Ada"
    await cog.fm.callback(cog, ctx)
    card = replies[-1]
    assert card.title == "Nights" and "Frank Ocean" in card.description and "Blonde" in card.description
    assert card.author.name.startswith("Now playing") and "42 plays" in card.footer.text
    assert "12,345 scrobbles" in card.footer.text


async def test_unknown_user_is_explained():
    cog, st, ctx, replies, _ = _setup()
    await cog.fm_set.callback(cog, ctx, "ghost")
    assert "doesn't know that user" in replies[-1].description and st.lastfm_user(7) is None


async def test_top_artists():
    cog, st, ctx, replies, _ = _setup()
    st.set_lastfm(7, "Ada")
    await cog.fm_topartists.callback(cog, ctx, "7d")
    card = replies[-1]
    assert card.title == "Top artists — last 7 days" and "**Frank Ocean** · 900 plays" in card.description


async def test_whoknows_ranks_the_server():
    cog, st, ctx, replies, _ = _setup()
    for uid, name in ((7, "Ada"), (8, "Bo"), (9, "Cy")):
        st.set_lastfm(uid, name)
        st.note_lastfm_member(1, uid)
    st.set_lastfm(10, "Stranger")                  # linked, but never used fm in this server
    await cog.whoknows.callback(cog, ctx, artist="frank ocean")
    card = replies[-1]
    assert card.title == "Who knows Frank Ocean?"
    assert card.description.splitlines() == ["👑 **Bo** — 1,200 plays", "`2.` **Ada** — 300 plays"]
    assert card.footer.text.startswith("2 listeners")
