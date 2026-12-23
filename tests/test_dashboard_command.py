import types

import discord

from syke.api import BACK_TO
from syke.dashboard import Dashboard, DashboardCog, runs_server, site_card
from test_commands import run

BASE = "https://syke.example"
GID = 123456789012


def _guild():
    return types.SimpleNamespace(id=GID, name="Lab", get_role=lambda i: None, get_channel=lambda i: None)


def _urls(buttons):
    return [b.url for b in buttons if getattr(b, "url", None)]


def test_admins_get_the_server_page_and_the_app():
    card, buttons = site_card(BASE, _guild(), admin=True, leaderboard=False)
    assert "Run **Lab**" in card.description
    assert _urls(buttons) == [f"{BASE}/servers/{GID}", f"{BASE}/install"]


def test_members_get_their_page_and_public_leaderboards_only():
    card, buttons = site_card(BASE, _guild(), admin=False, leaderboard=False)
    assert _urls(buttons) == [f"{BASE}/servers/{GID}/me", f"{BASE}/install"]
    _, buttons = site_card(BASE, _guild(), admin=False, leaderboard=True)
    assert f"{BASE}/leaderboards/{GID}" in _urls(buttons)


def test_in_dms_it_links_the_server_list():
    _, buttons = site_card(BASE, None, admin=False, leaderboard=False)
    assert _urls(buttons)[0] == f"{BASE}/servers"


def test_who_runs_the_server():
    bot = types.SimpleNamespace(settings=types.SimpleNamespace(owner_ids={7}))
    member = lambda uid, **p: types.SimpleNamespace(id=uid, guild_permissions=discord.Permissions(**p))
    assert runs_server(bot, member(1, manage_guild=True))
    assert runs_server(bot, member(1, administrator=True))
    assert runs_server(bot, member(7))
    assert not runs_server(bot, member(1, manage_messages=True))


class _Ctx:
    def __init__(self, bot, guild, author):
        self.bot, self.guild, self.author = bot, guild, author
        self.replies = []

    async def reply(self, content=None, **kwargs):
        self.replies.append(kwargs)


def _bot(url):
    storage = types.SimpleNamespace(get_config=lambda gid, key: {})
    return types.SimpleNamespace(settings=types.SimpleNamespace(dashboard_url=url, owner_ids=set()), storage=storage)


def test_dashboard_command_sends_link_buttons_and_settings_here_for_admins():
    bot = _bot(BASE + "/")
    cog = DashboardCog(bot)
    admin = types.SimpleNamespace(id=2, guild_permissions=discord.Permissions(manage_guild=True))
    ctx = _Ctx(bot, _guild(), admin)
    run(cog.dashboard.callback(cog, ctx))
    view = ctx.replies[-1]["view"]
    items = list(view.walk_children())
    urls = [i.url for i in items if isinstance(i, discord.ui.Button) and i.url]
    assert urls == [f"{BASE}/servers/{GID}", f"{BASE}/install"]
    assert any(isinstance(i, discord.ui.Button) and i.label == "Settings here" for i in items)
    member = types.SimpleNamespace(id=3, guild_permissions=discord.Permissions(send_messages=True))
    ctx = _Ctx(bot, _guild(), member)
    run(cog.dashboard.callback(cog, ctx))
    items = list(ctx.replies[-1]["view"].walk_children())
    assert not any(isinstance(i, discord.ui.Button) and i.label == "Settings here" for i in items)


def test_without_a_website_admins_get_the_panel():
    bot = _bot("")
    cog = DashboardCog(bot)
    opened = []
    cog.open_panel = lambda guild, uid: opened.append(uid) or types.SimpleNamespace(message=None)
    admin = types.SimpleNamespace(id=2, guild_permissions=discord.Permissions(administrator=True))
    run(cog.dashboard.callback(cog, _Ctx(bot, _guild(), admin)))
    assert opened == [2]


def test_login_can_return_to_any_server_page():
    assert BACK_TO.fullmatch(f"/servers/{GID}/me")
    assert BACK_TO.fullmatch(f"/servers/{GID}/settings/tickets")
    assert not BACK_TO.fullmatch("//evil.example")
    assert not BACK_TO.fullmatch(f"/servers/{GID}/a/b/c")
