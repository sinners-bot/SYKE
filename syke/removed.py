"""Messages SYKE removed on purpose (automod, restrictions, media-only, autodelete, afflictions, purge commands).

Snipe checks this so it never resurfaces something SYKE deliberately took down. Ids are kept for an hour.
"""

from __future__ import annotations

import time

KEEP = 3600
_removed: dict[int, float] = {}


def mark(message_id: int | None) -> None:
    if not message_id:
        return
    now = time.monotonic()
    _removed[message_id] = now
    if len(_removed) > 5000:
        for mid in [m for m, t in _removed.items() if now - t > KEEP]:
            _removed.pop(mid, None)


def was_removed(message_id: int) -> bool:
    t = _removed.get(message_id)
    return t is not None and time.monotonic() - t <= KEEP
