"""The embed studio: restyling panels, uploads, and serving them."""

import io
import json

import discord
from aiohttp import streams
from aiohttp.test_utils import make_mocked_request
from PIL import Image

from syke import api, looks
from syke.api_studio import clean, resolve_page, sniff, _verify, _welcome
from tests.test_api import session
from tests.test_api_manage import call, setup
from tests.test_serverbuild import GID


def _png(size=(40, 20)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, (139, 92, 246)).save(out, "PNG")
    return out.getvalue()


def _gif() -> bytes:
    out = io.BytesIO()
    frames = [Image.new("P", (10, 10), i) for i in range(3)]
    frames[0].save(out, "GIF", save_all=True, append_images=frames[1:])
    return out.getvalue()


async def upload(a, routes, data: bytes):
    canonical = "/api/v1/servers/{gid}/media"
    handler = routes[("POST", canonical)]
    headers = {"Cookie": f"{api.SESSION_COOKIE}=" + session(a)[api.SESSION_COOKIE], "X-Syke-Request": "1",
               "Origin": "https://syke-dash.vercel.app", "Content-Type": "image/png", "X-File-Name": "banner.png"}

    class Proto:
        _reading_paused = False

        def pause_reading(self):
            pass

        def resume_reading(self):
            pass
    reader = streams.StreamReader(Proto(), 2 ** 16, loop=__import__("asyncio").get_running_loop())
    reader.feed_data(data)
    reader.feed_eof()
    req = make_mocked_request("POST", canonical.replace("{gid}", str(GID)), headers=headers,
                              match_info={"gid": str(GID)}, payload=reader)
    response = await handler(req)
    return response.status, json.loads(response.body)


async def upload_in_pieces(a, routes, data: bytes, piece: int = 8000):
    """Like a real upload through the website's proxy: the body arrives a few KB at a time."""
    import asyncio
    canonical = "/api/v1/servers/{gid}/media"
    handler = routes[("POST", canonical)]
    headers = {"Cookie": f"{api.SESSION_COOKIE}=" + session(a)[api.SESSION_COOKIE], "X-Syke-Request": "1",
               "Origin": "https://syke-dash.vercel.app", "Content-Type": "image/gif", "X-File-Name": "big.gif",
               "Content-Length": str(len(data))}

    class Proto:
        _reading_paused = False
        connected = True

        def pause_reading(self):
            pass

        def resume_reading(self):
            pass
    reader = streams.StreamReader(Proto(), 2 ** 16, loop=asyncio.get_running_loop())
    reader.feed_data(data[:piece])

    async def trickle():
        for start in range(piece, len(data), piece):
            await asyncio.sleep(0)
            reader.feed_data(data[start:start + piece])
        reader.feed_eof()
    feeder = asyncio.create_task(trickle())
    req = make_mocked_request("POST", canonical.replace("{gid}", str(GID)), headers=headers,
                              match_info={"gid": str(GID)}, payload=reader)
    response = await handler(req)
    await feeder
    return response.status, json.loads(response.body)


async def test_a_big_gif_is_stored_whole():
    """Bodies arrive in pieces; the whole GIF has to be kept, not just its first piece."""
    a, bot, guild, general, logs, routes = setup()
    out = io.BytesIO()
    frames = [Image.effect_noise((200, 120), 60 + i * 10).convert("P") for i in range(8)]
    frames[0].save(out, "GIF", save_all=True, append_images=frames[1:], duration=80, loop=0)
    big = out.getvalue()
    assert len(big) > 50_000
    status, data = await upload_in_pieces(a, routes, big)
    assert status == 200, data
    item = data["item"]
    assert item["size"] == len(big)
    stored = bot.storage.media_file(item["id"])[1]
    assert stored == big and Image.open(io.BytesIO(stored)).n_frames == 8


def test_sniff_reads_the_bytes_not_the_name():
    assert sniff(_png()) == "png" and sniff(_gif()) == "gif"
    assert sniff(b"<svg onload=alert(1)>") is None
    assert sniff(b"RIFF\x00\x00\x00\x00WEBPVP8 ") == "webp"


async def test_upload_list_serve_and_delete():
    a, bot, guild, general, logs, routes = setup()
    status, data = await upload(a, routes, _png())
    assert status == 200, data
    item = data["item"]
    assert item["kind"] == "png" and (item["width"], item["height"]) == (40, 20)
    assert item["url"] == f"https://syke-dash.vercel.app/api/media/{item['id']}.png"
    assert data["count"] == 1
    serve = next(h for (m, c), h in routes.items() if c.startswith("/api/v1/media/"))
    req = make_mocked_request("GET", f"/api/v1/media/{item['id']}.png", match_info={"mid": item["id"], "ext": "png"})
    response = await serve(req)
    assert response.status == 200 and response.content_type == "image/png" and response.body == _png()
    assert "immutable" in response.headers["Cache-Control"] and response.headers["X-Content-Type-Options"] == "nosniff"
    wrong = make_mocked_request("GET", "/x", match_info={"mid": item["id"], "ext": "gif"})
    try:
        await serve(wrong)
        raise AssertionError("served a png as a gif")
    except Exception as error:
        assert getattr(error, "status", None) == 404
    status, data = await upload(a, routes, b"<html>not a picture</html>")
    assert status == 422 and "PNG, JPG, GIF or WebP" in data["error"]
    status, data = await upload(a, routes, b"\x89PNG\r\n\x1a\n" + b"broken")
    assert status == 422 and "won't open" in data["error"]
    status, data = await call(a, routes, "DELETE", "/media/{mid}", {}, {"mid": item["id"]})
    assert status == 200 and data["media"] == []


async def test_uploads_are_capped():
    a, bot, guild, general, logs, routes = setup()
    from syke import api_studio
    api_studio.MAX_BYTES, old = 100, api_studio.MAX_BYTES
    try:
        status, data = await upload(a, routes, _png((300, 300)))
        assert status == 413 and "MB at most" in data["error"]
    finally:
        api_studio.MAX_BYTES = old


async def test_restyle_welcome_and_verify():
    a, bot, guild, general, logs, routes = setup()
    status, data = await call(a, routes, "GET", "/studio")
    assert [b["key"] for b in data["banners"]] == ["pronouns", "age", "location", "pings", "games"]
    assert data["banners"][0]["url"] == "https://syke-dash.vercel.app/banners/pronouns.gif"
    keys = [p["key"] for p in data["panels"]]
    assert status == 200 and keys[:5] == ["welcome", "verify", "tickets", "confessions", "colours"]
    welcome = data["panels"][0]
    assert welcome["defaults"]["thumbnail"] == "avatar" and "roast" in welcome["tokens"]
    look = {"title": "Hey {name}", "text": "Glad you're here", "colour": "#22c55e",
            "image": "https://media.giphy.com/media/abc/giphy.gif", "thumbnail": "icon", "footer": "Member {count}"}
    status, data = await call(a, routes, "PUT", "/studio/{panel}", look, {"panel": "welcome"})
    assert status == 200, data
    cfg = bot.storage.get_config(GID, "welcome")
    assert cfg["colour"] == 0x22C55E and cfg["thumbnail"] == "icon" and cfg["image"].endswith("giphy.gif")
    assert "Restyled the **Welcome card**" in logs.sent[-1]["embed"].description
    from syke.welcome import render
    member = type("M", (), {"mention": "<@9>", "display_name": "Ada", "name": "ada", "display_avatar": None})()
    guild.icon = type("I", (), {"url": "https://cdn/icon.png"})()
    _, card = render(cfg, member, guild, "hi")
    assert card.thumbnail.url == "https://cdn/icon.png" and card.image.url.endswith("giphy.gif")
    assert card.title == "Hey Ada" and card.colour.value == 0x22C55E
    status, data = await call(a, routes, "PUT", "/studio/{panel}", {"title": "x", "image": "javascript:alert(1)"},
                              {"panel": "welcome"})
    assert status == 422 and data["field"] == "image"
    status, data = await call(a, routes, "PUT", "/studio/{panel}", {"title": "hi @everyone"}, {"panel": "welcome"})
    assert status == 422 and data["field"] == "title"
    status, data = await call(a, routes, "PUT", "/studio/{panel}", {"thumbnail": "avatar"}, {"panel": "verify"})
    assert status == 422 and data["field"] == "thumbnail"          # verify panels have no member
    status, data = await call(a, routes, "PUT", "/studio/{panel}", {
        "title": "🔐 Get in", "text": "Press it", "colour": "#ff0000", "image": "https://x.y/banner.gif",
        "nofooter": True}, {"panel": "verify"})
    assert status == 200 and "Post the Verify panel" in data["said"]
    from syke import verify
    settings = verify.VerifySettings.load(bot, GID)
    layout = verify.panel_layout("!", settings, guild)
    container = layout.children[0]
    kinds = [type(c).__name__ for c in container.children]
    assert kinds[:2] == ["TextDisplay", "MediaGallery"] and "Get in" in container.children[0].content
    assert container.accent_colour.value == 0xFF0000
    assert not any("Takes a second" in getattr(c, "content", "") for c in container.children)


async def test_restyle_a_role_menu_redraws_it():
    a, bot, guild, general, logs, routes = setup()
    from syke.rolemenus import RoleMenus
    bot.cogs["RoleMenus"] = RoleMenus(bot)
    gamer = await guild.create_role("Gamer")
    status, data = await call(a, routes, "POST", "/rolemenus", {"channel": "201", "title": "Hobbies",
                                                                 "items": [{"role": str(gamer.id), "emoji": "🎮"}]})
    number = data["menus"][0]["number"]
    status, data = await call(a, routes, "GET", "/studio")
    menu = next(p for p in data["panels"] if p["key"] == f"menu-{number}")
    assert menu["lines"][0]["role"] == "Gamer" and menu["controls"][0]["label"] == "Gamer"
    edits = []

    async def refresh(g, n, m):
        edits.append(m)
    bot.cogs["RoleMenus"].refresh = refresh
    status, data = await call(a, routes, "PUT", "/studio/{panel}", {
        "title": "Pick a hobby", "text": "", "image": "https://x.y/a.gif", "thumbnail": "icon", "footer": "Have fun"},
        {"panel": f"menu-{number}"})
    assert status == 200 and edits and edits[0]["look"]["image"] == "https://x.y/a.gif"
    from syke.rolemenus import menu_embed
    guild.icon = type("I", (), {"url": "https://cdn/icon.png"})()
    card = menu_embed(edits[0], guild)
    assert card.title == "Pick a hobby" and card.footer.text == "Have fun" and card.thumbnail.url.endswith("icon.png")
    status, data = await call(a, routes, "PUT", "/studio/{panel}", {"title": ""}, {"panel": f"menu-{number}"})
    assert status == 422 and data["field"] == "title"


def test_clean_keeps_panels_inside_their_fields():
    from syke.api_studio import _colours
    out = clean(_colours(), {"title": "Colours", "image": "https://x.y/a.png", "nofooter": True}, "")
    assert out["image"] == "" and out["nofooter"] is True
    out = clean(_welcome(), {"colour": "", "thumbnail": ""}, "")
    assert out["colour"] is None and out["thumbnail"] == ""


def test_looks_helpers():
    assert looks.colour_of("#ff8800", 1) == 0xFF8800 and looks.colour_of("nope", 1) == 1 and looks.colour_of(0x10, 1) == 16
    assert looks.titled("Support", "🎫") == "🎫 Support" and looks.titled("💬 Help", "🎫") == "💬 Help"
    assert looks.corner(True, member=type("M", (), {"display_avatar": type("A", (), {"url": "u"})()})()) == "u"
    assert looks.corner("none", default="icon") is None and looks.corner("", default="none") is None
    assert looks.footer_of({"nofooter": True}, "x") is None and looks.footer_of({}, "x") == "x"


async def test_giphy_pages_become_their_gif_without_fetching():
    url = await resolve_page(None, "https://giphy.com/gifs/cat-dance-3o7TKSjRrfIPjeiVyM")
    assert url == "https://media.giphy.com/media/3o7TKSjRrfIPjeiVyM/giphy.gif"
    assert await resolve_page(None, "https://evil.example/page") is None


async def test_role_menus_page_saves_a_look_with_the_menu():
    a, bot, guild, general, logs, routes = setup()
    from syke.rolemenus import RoleMenus
    bot.cogs["RoleMenus"] = RoleMenus(bot)
    gamer = await guild.create_role("Gamer")
    status, data = await call(a, routes, "POST", "/rolemenus", {
        "channel": "201", "title": "Hobbies", "items": [{"role": str(gamer.id), "emoji": "🎮"}],
        "look": {"colour": "#ff0000", "image": "https://x.y/a.gif", "thumbnail": "icon", "footer": "Pick one"}})
    assert status == 200, data
    menu = data["menus"][0]
    assert menu["look"]["image"] == "https://x.y/a.gif" and menu["look"]["colour"] == "#ff0000"
    sent = general.sent[-1]["embed"]
    assert sent.image.url == "https://x.y/a.gif" and sent.colour.value == 0xFF0000 and sent.footer.text == "Pick one"
    status, data = await call(a, routes, "PATCH", "/rolemenus/{n}", {"look": {"image": "javascript:x"}},
                              {"n": str(menu["number"])})
    assert status == 422 and data["field"] == "image"
    status, data = await call(a, routes, "PATCH", "/rolemenus/{n}", {"text": "new words"}, {"n": str(menu["number"])})
    assert status == 200 and data["menus"][0]["look"]["image"] == "https://x.y/a.gif"     # untouched look stays


def test_the_role_menu_banners_are_built():
    """The four GIFs the dashboard serves: animated, banner-shaped and small enough to load quickly in Discord."""
    from syke import menu_banners
    for key in menu_banners.NAMES:
        path = menu_banners.OUT / f"{key}.gif"
        assert path.is_file(), f"run python -m syke.menu_banners ({key}.gif is missing)"
        im = Image.open(path)
        assert im.format == "GIF" and im.size == (800, 260) and getattr(im, "n_frames", 1) == menu_banners.FRAMES
        assert path.stat().st_size < 1024 * 1024
    assert set(menu_banners.NAMES) == set(menu_banners.BANNERS)
    assert menu_banners.banner_url("", "age") == "" and menu_banners.banners("") == []


async def test_a_page_is_read_to_the_end_to_find_its_gif():
    """The picture's tag can sit past the first piece of the page that arrives."""
    class Content:
        async def iter_chunked(self, n):
            yield b"<html><head>" + b"<meta name='x' content='y'>" * 400
            yield b"<meta property='og:image' content='https://media.tenor.com/abc/cat.gif'></head>"

    class Response:
        status, headers, content_type, content = 200, {}, "text/html", Content()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    class Session:
        def get(self, url, **kw):
            return Response()
    assert await resolve_page(Session(), "https://tenor.com/view/cat-123") == "https://media.tenor.com/abc/cat.gif"
