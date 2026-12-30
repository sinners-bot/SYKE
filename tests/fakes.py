"""Small stand-ins for Discord objects that several test files share."""

import types


class FakeAuthor:
    def __init__(self, uid, name="Tester"):
        self.id = uid
        self.bot = False
        self.display_name = name
        self.mention = f"<@{uid}>"


class FakeMessage:
    def __init__(self, kwargs):
        self.kwargs = kwargs
        self.edits = []

    async def edit(self, **kwargs):
        self.edits.append(kwargs)


class FakeCtx:
    def __init__(self, uid=1, gid=42):
        self.guild = types.SimpleNamespace(id=gid, me=None)
        self.author = FakeAuthor(uid)
        self.replies = []
        self.sent = []          # full kwargs of every reply (files, views…)

    async def reply(self, content=None, **kwargs):
        card = getattr(kwargs.get("view"), "card", None)          # result cards keep the embed they're built from
        first = kwargs.get("embed") if kwargs.get("embed") is not None else (kwargs.get("embeds") or [None])[0]
        self.replies.append(first if first is not None else (card or content))
        msg = FakeMessage(kwargs)
        self.sent.append(msg)
        return msg

    send = reply
