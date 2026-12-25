"""The dashboard's SYKE Inc. page: the server's company settings, what's happening, and who's winning.

    GET  /servers/{id}/company            settings, live effects, the ladder, the SYKE 500 and the memo history
    PUT  /servers/{id}/company            {open, startCash, memos: {...}, eotm: {...}} (any of them)
    POST /servers/{id}/company/memo       {kind}: SYKE posts a memo now (in the memo channel)
    POST /servers/{id}/company/end        {effect: bonus | audit | restructure}: end a memo's effect early
"""

from __future__ import annotations

from . import company as co
from .api_manage import Problem, audit
from .economy import CONFIG_KEY, STARTING_CASH

RICH_LIST = 25
MAX_START = 1_000_000


def _who(guild, uid: int) -> dict:
    member = guild.get_member(int(uid))
    avatar = getattr(getattr(member, "display_avatar", None), "url", None) if member is not None else None
    name = getattr(member, "display_name", None) or getattr(member, "name", None)
    return {"id": str(uid), "name": name or f"Former employee {str(uid)[-4:]}", "avatar": avatar}


def _id(value, field: str, valid) -> int | None:
    if value in (None, "", 0, "0"):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise Problem("That isn't a valid choice.", field)
    if not valid(number):
        raise Problem("That channel or role isn't in this server.", field)
    return number


def add_routes(api, app, guarded) -> None:
    prefix = "/api/v1/servers/{gid}"
    r = app.router
    storage = api.bot.storage

    def cog():
        company = api.bot.get_cog("Company")
        if company is None:
            raise Problem("SYKE Inc. isn't running right now. Try again in a minute.", status=503)
        return company

    def page(guild) -> dict:
        from .api_settings import choices
        company = cog()
        cfg = company.cfg(guild.id)
        eco_cfg = storage.get_config(guild.id, CONFIG_KEY)
        start = eco_cfg.get("start_cash")
        tag = co.month_tag()
        rich = storage.econ_top(guild.id, RICH_LIST)
        richest = []
        for row in rich:
            w = storage.econ_wallet(guild.id, row["user_id"])
            richest.append({**_who(guild, row["user_id"]), "cash": row["cash"], "chips": row["chips"],
                           "bank": row["bank"], "net": row["net"], "title": co.title_for(w.get("career_xp") or 0).name})
        counts = storage.econ_title_counts(guild.id, [t.need for t in co.TITLES])
        wins = cfg.get("eotm_wins") or {}
        holder = cfg.get("eotm_holder")
        return {
            "open": bool(eco_cfg.get("open", True)),
            "compact": bool(eco_cfg.get("compact", True)),
            "seasonal": bool(eco_cfg.get("seasonal", True)),
            "startCash": int(STARTING_CASH if start is None else start),
            "defaultStartCash": STARTING_CASH,
            "memos": {"enabled": bool(cfg.get("memos")), "channel": str(cfg["channel"]) if cfg.get("channel") else None,
                      "every": co.memo_every(cfg), "kinds": co.memo_kinds(cfg),
                      "ping": str(cfg["ping"]) if cfg.get("ping") else None,
                      "next": cfg.get("next_at") if cfg.get("memos") else None},
            "eotm": {"enabled": bool(cfg.get("eotm", True)),
                     "role": str(cfg["eotm_role"]) if cfg.get("eotm_role") else None,
                     "holder": _who(guild, holder) if holder else None,
                     "month": co.month_name(int(cfg.get("eotm_month") or co.previous_month(tag))),
                     "thisMonth": co.month_name(tag), "bonus": co.EOTM_BONUS,
                     "standings": [{**_who(guild, row["user_id"]), "points": row["month_xp"]}
                                   for row in storage.econ_month_top(guild.id, tag, 10)],
                     "winners": [{**_who(guild, uid), "wins": n}
                                 for uid, n in sorted(wins.items(), key=lambda kv: -int(kv[1]))[:10]]},
            "status": company.status(guild.id),
            "kinds": [{"key": key, "name": name, "description": what} for key, (name, _, what) in co.MEMO_KINDS.items()],
            "everyChoices": list(co.MEMO_EVERY),
            "titles": [{"name": t.name, "need": t.need, "pay": t.pay, "count": counts[i]}
                       for i, t in enumerate(co.TITLES)],
            "departments": [{"key": d.key, "name": d.name, "task": d.task, "unlock": co.TITLES[d.rank].name,
                             "pay": [d.low, d.high]} for d in co.DEPARTMENTS.values()],
            "rich": richest,
            "totals": storage.econ_circulation(guild.id),
            "history": [{"kind": m.get("kind"), "title": m.get("title"), "text": m.get("text"), "at": m.get("at")}
                        for m in cfg.get("history") or []],
            **{k: v for k, v in choices(guild).items() if k in ("channels", "roles")},
        }

    async def company_get(request, guild, uid, body):
        return page(guild)

    async def company_put(request, guild, uid, body):
        company = cog()
        lines: list[str] = []
        if "open" in body:
            storage.update_config(guild.id, CONFIG_KEY, open=bool(body["open"]))
            lines.append(f"SYKE Inc. is **{'open' if body['open'] else 'closed'}**")
        if "compact" in body:
            storage.update_config(guild.id, CONFIG_KEY, compact=bool(body["compact"]))
            lines.append("Pictures are **compact** (low banners)" if body["compact"] else "Pictures are **full size**")
        if "seasonal" in body:
            storage.update_config(guild.id, CONFIG_KEY, seasonal=bool(body["seasonal"]))
            lines.append("December decorations are **on**" if body["seasonal"] else "December decorations are **off**")
        if "startCash" in body:
            try:
                start = int(body["startCash"])
            except (TypeError, ValueError):
                raise Problem("Starting money has to be a whole number.", "startCash")
            if not 0 <= start <= MAX_START:
                raise Problem(f"Starting money is between 0 and {MAX_START:,}.", "startCash")
            storage.update_config(guild.id, CONFIG_KEY, start_cash=start)
            lines.append(f"New employees start with **{start:,}** SykeBucks")
        memos = body.get("memos")
        if isinstance(memos, dict):
            changes: dict = {}
            if "channel" in memos:
                channel = _id(memos["channel"], "memos.channel", lambda n: guild.get_channel(n) is not None)
                changes["channel"] = channel
                if channel is not None:
                    me = guild.me
                    perms = guild.get_channel(channel).permissions_for(me) if me is not None else None
                    if perms is not None and not (perms.send_messages and perms.embed_links and perms.attach_files):
                        raise Problem("SYKE can't post pictures in that channel. Give it Send Messages, Embed Links "
                                      "and Attach Files there.", "memos.channel")
            if "ping" in memos:
                changes["ping"] = _id(memos["ping"], "memos.ping", lambda n: guild.get_role(n) is not None)
            if "every" in memos:
                try:
                    every = int(memos["every"])
                except (TypeError, ValueError):
                    raise Problem("Pick how often memos come.", "memos.every")
                if every not in co.MEMO_EVERY:
                    raise Problem("Pick one of the schedule choices.", "memos.every")
                changes["every"] = every
                changes["next_at"] = None
            if "kinds" in memos:
                kinds = [k for k in memos.get("kinds") or [] if k in co.MEMO_KINDS]
                if not kinds:
                    raise Problem("Leave at least one kind of memo on.", "memos.kinds")
                changes["kinds"] = kinds
            if "enabled" in memos:
                changes["memos"] = bool(memos["enabled"])
                changes["next_at"] = None
            target = {**company.cfg(guild.id), **changes}
            if target.get("memos") and not target.get("channel"):
                raise Problem("Pick a channel for the memos first.", "memos.channel")
            storage.update_config(guild.id, co.CONFIG, **changes)
            if "memos" in changes:
                lines.append(f"Company memos **{'on' if changes['memos'] else 'off'}**")
            if changes.get("channel"):
                lines.append(f"Memos go to <#{changes['channel']}>")
            if "every" in changes:
                lines.append(f"About one memo every **{changes['every']}** hours")
            if "kinds" in changes:
                lines.append("Memo kinds: " + ", ".join(co.MEMO_KINDS[k][0] for k in changes["kinds"]))
            if "ping" in changes:
                lines.append(f"Memos ping <@&{changes['ping']}>" if changes["ping"] else "Memos ping nobody")
        eotm = body.get("eotm")
        if isinstance(eotm, dict):
            changes = {}
            if "enabled" in eotm:
                changes["eotm"] = bool(eotm["enabled"])
                lines.append(f"Employee of the Month **{'on' if eotm['enabled'] else 'off'}**")
            if "role" in eotm:
                role_id = _id(eotm["role"], "eotm.role", lambda n: guild.get_role(n) is not None)
                if role_id is not None:
                    from .verify import outranks
                    role = guild.get_role(role_id)
                    top = getattr(guild.me, "top_role", None)
                    if role.managed or outranks(role.position, role.id, getattr(top, "position", 0),
                                                getattr(top, "id", None)):
                        raise Problem("SYKE can't give that role: move SYKE's role above it.", "eotm.role")
                changes["eotm_role"] = role_id
                lines.append(f"Employee of the Month gets <@&{role_id}>" if role_id else "No Employee of the Month role")
            storage.update_config(guild.id, co.CONFIG, **changes)
        if lines:
            await audit(api, guild, uid, "SYKE Inc.", lines)
        return page(guild)

    async def company_memo(request, guild, uid, body):
        company = cog()
        if not company.open(guild.id):
            raise Problem("SYKE Inc. is closed here. Open it first.")
        kind = str(body.get("kind") or "").strip() or None
        if kind is not None and kind not in co.MEMO_KINDS:
            raise Problem("Pick a kind of memo.", "kind")
        if company.memo_channel(guild) is None:
            raise Problem("Pick a memo channel SYKE can post in first.", "memos.channel")
        sent = await company.send_memo(guild, kind)
        await audit(api, guild, uid, "SYKE Inc.", [f"Sent a memo: **{co.MEMO_KINDS[sent][0]}**"])
        return page(guild)

    async def company_end(request, guild, uid, body):
        effect = body.get("effect")
        if effect == "bonus":
            storage.update_config(guild.id, CONFIG_KEY, happy_until=None, happy_mult=None)
        elif effect == "audit":
            storage.update_config(guild.id, CONFIG_KEY, audit_until=None)
        elif effect == "restructure":
            storage.update_config(guild.id, co.CONFIG, restructure=None)
        else:
            raise Problem("Pick what to end.", "effect")
        await audit(api, guild, uid, "SYKE Inc.", [f"Ended the {effect} early"])
        return page(guild)

    r.add_get(f"{prefix}/company", guarded(company_get))
    r.add_put(f"{prefix}/company", guarded(company_put, True))
    r.add_post(f"{prefix}/company/memo", guarded(company_memo, True))
    r.add_post(f"{prefix}/company/end", guarded(company_end, True))

