"""Trading cards of the server itself: its members, its emojis and its lore.

Packs (four cards, bought from the shop) draw from the server's own pool:

* **Members** who chat, rarer the more they talk (the top few are Legendary). Anyone can take their card out of
  future packs with `cards optout`; people who opted out of SYKE reading them are never on cards.
* **Emojis** the server uploaded (animated ones are Rare).
* **Lore:** the inside jokes `lore` finds, credited to whoever said it first.
* **SYKE** himself, Mythic and very rare.

Every pack has at least one Uncommon or better. Cards are numbered as they're pulled (#001 is the first copy in the
server). People trade and gift them, and scrap duplicates for a little money.

    cards [@member]                 the collection picture       cards list [@member]   every card, with counts
    cards view <name>               one card                     pack                   open a pack (or `buy pack`)
    cards trade @member <mine> for <theirs>                      cards gift @member <card>
    cards scrap <card|dupes>        sell copies back             cards optout / optin   your own card in packs
"""

from __future__ import annotations

import asyncio
import logging
import random
import time

import discord
from discord.ext import commands

from .money import CONFIG
from .moderation import OK, WARN
from .money_style import embed, problem
from .style import CardView, button, result_card

log = logging.getLogger("syke.money.cards")

PACK_SIZE = 4
MIN_POOL = 5
POOL_SECONDS = 600
WEIGHTS = {"common": 52, "uncommon": 27, "rare": 14, "epic": 5.4, "legendary": 1.4, "mythic": 0.2}
ORDER = ("common", "uncommon", "rare", "epic", "legendary", "mythic")
SCRAP = {"common": 3, "uncommon": 8, "rare": 20, "epic": 50, "legendary": 150, "mythic": 500}
SETS = (("member", "Members"), ("emoji", "Emojis"), ("lore", "Lore"), ("syke", "SYKE"))
MIN_MESSAGES = 5


def member_rarities(n: int) -> list[str]:
    """Rarity by activity rank for n members, most active first."""
    out = []
    legendary = min(3, max(1, round(n * 0.03))) if n >= 10 else (1 if n >= 5 else 0)
    epic = max(1, round(n * 0.10)) if n >= 5 else 0
    rare = round(n * 0.20)
    uncommon = round(n * 0.30)
    for i in range(n):
        if i < legendary:
            out.append("legendary")
        elif i < legendary + epic:
            out.append("epic")
        elif i < legendary + epic + rare:
            out.append("rare")
        elif i < legendary + epic + rare + uncommon:
            out.append("uncommon")
        else:
            out.append("common")
    return out


def roll(pool: dict[str, dict], rng: random.Random, n: int = PACK_SIZE) -> list[dict]:
    """Pull n cards: a rarity by weight, then a card of that rarity (stepping down when the server has none)."""
    by = {r: [c for c in pool.values() if c["rarity"] == r] for r in ORDER}
    picks = []
    for i in range(n):
        rarity = rng.choices(ORDER, weights=[WEIGHTS[r] for r in ORDER])[0]
        if i == n - 1 and all(p["rarity"] == "common" for p in picks):
            rarity = rng.choices(ORDER[1:], weights=[WEIGHTS[r] for r in ORDER[1:]])[0]
        idx = ORDER.index(rarity)
        while idx > 0 and not by[ORDER[idx]]:
            idx -= 1
        choices = by[ORDER[idx]] or list(pool.values())
        picks.append(dict(rng.choice(choices)))
    return picks


def best_first(cards: list[dict]) -> list[dict]:
    return sorted(cards, key=lambda c: (-ORDER.index(c["rarity"]) if c["rarity"] in ORDER else 0, c["name"].lower()))


class MoneyCards(commands.Cog, name="MoneyCards"):
    def __init__(self, bot) -> None:
        self.bot = bot
        self._pools: dict[int, tuple[float, dict]] = {}
        self._rng = random.Random()

    @property
    def money(self):
        return self.bot.get_cog("Money")

    def optouts(self, guild_id: int) -> set[int]:
        return {int(u) for u in (self.bot.storage.get_config(guild_id, CONFIG).get("card_optouts") or [])}

    async def pool(self, guild, fresh: bool = False) -> dict[str, dict]:
        hit = self._pools.get(guild.id)
        if hit and not fresh and time.time() - hit[0] < POOL_SECONDS:
            return hit[1]
        pool: dict[str, dict] = {}
        skip = self.optouts(guild.id) | set(self.bot.storage.optouts(guild.id))
        rows = await asyncio.to_thread(self.bot.storage.top_authors, guild.id, 400)
        people = []
        for uid, _name, count in rows:
            member = guild.get_member(uid)
            if member is None or member.bot or uid in skip or count < MIN_MESSAGES:
                continue
            people.append((member, count))
        for (member, count), rarity in zip(people, member_rarities(len(people))):
            pool[f"m:{member.id}"] = {"key": f"m:{member.id}", "kind": "member", "name": member.display_name,
                                      "rarity": rarity, "sub": f"{count:,} messages"}
        for e in getattr(guild, "emojis", []) or []:
            if not getattr(e, "available", True):
                continue
            rarity = "rare" if e.animated else ("uncommon" if e.id % 3 == 0 else "common")
            pool[f"e:{e.id}"] = {"key": f"e:{e.id}", "kind": "emoji", "name": f":{e.name}:", "rarity": rarity,
                                 "sub": "Animated emoji" if e.animated else "Server emoji",
                                 "url": f"https://cdn.discordapp.com/emojis/{e.id}.png?size=128"}
        lore = self.bot.get_cog("Lore")
        if lore is not None:
            try:
                found = await lore.candidates(guild.id)
            except Exception:
                log.info("No lore for cards in %s", guild.id, exc_info=True)
                found = []
            for i, s in enumerate(found[:24]):
                phrase = s.get("phrase", "")
                first = s.get("first") or ()
                who = (s.get("names") or {}).get(first[2] if len(first) > 2 else None) or "someone"
                rarity = "epic" if i < 3 else ("rare" if i < 10 else "uncommon")
                pool[f"l:{phrase}"] = {"key": f"l:{phrase}", "kind": "lore", "name": phrase.title()[:40],
                                       "rarity": rarity, "text": phrase, "sub": f"first said by {who}"}
        pool["syke"] = {"key": "syke", "kind": "syke", "name": "SYKE", "rarity": "mythic", "sub": "The one and only"}
        self._pools[guild.id] = (time.time(), pool)
        return pool

    async def finished_sets(self, guild, user_id: int) -> list[tuple[str, int]]:
        """Pay for every set they've just completed (once per set). Returns [(set name, paid)]."""
        money = self.money
        pool = await self.pool(guild)
        have = {c["key"] for c in self.owned(guild.id, user_id)}
        reward = int(money.conf(guild.id).get("set_reward") or 0)
        out = []
        for kind, label in SETS:
            keys = {k for k, c in pool.items() if c["kind"] == kind}
            if len(keys) >= 3 and keys <= have:
                paid = money.reward_once(guild.id, user_id, f"set:{kind}", reward, "set", f"finished the {label} set")
                if paid:
                    out.append((label, paid))
        return out

    def owned(self, guild_id: int, user_id: int) -> list[dict]:
        rows = self.bot.storage._read("SELECT id, card, rarity, name, serial, at FROM money_cards WHERE guild_id = ? AND "
                                      "user_id = ? ORDER BY id", (guild_id, user_id))
        return [{"id": i, "key": k, "rarity": r, "name": n, "serial": s, "at": a} for i, k, r, n, s, a in rows]

    async def progress(self, guild, user_id: int) -> tuple[int, int] | None:
        pool = await self.pool(guild)
        if len(pool) < MIN_POOL:
            return None
        have = {c["key"] for c in self.owned(guild.id, user_id)} & set(pool)
        return len(have), len(pool)

    def give(self, guild_id: int, user_id: int, card: dict) -> dict:
        with self.bot.storage._lock:
            conn = self.bot.storage._conn
            serial = conn.execute("SELECT COUNT(*) FROM money_cards WHERE guild_id = ? AND card = ?",
                                  (guild_id, card["key"])).fetchone()[0] + 1
            cur = conn.execute("INSERT INTO money_cards (guild_id, user_id, card, rarity, name, serial, at) VALUES "
                               "(?, ?, ?, ?, ?, ?, ?)", (guild_id, user_id, card["key"], card["rarity"],
                                                         card["name"][:60], serial, time.time()))
            conn.commit()
        return {**card, "id": cur.lastrowid, "serial": serial}

    async def art(self, guild, card: dict) -> dict:
        """A card ready to draw: its picture fetched."""
        money = self.money
        out = dict(card)
        key = card.get("key", "")
        if key.startswith("m:"):
            member = guild.get_member(int(key[2:]))
            out["image"] = await money.avatar(member) if member else None
            if member is not None:
                out["name"] = member.display_name
        elif key.startswith("e:"):
            out["image"] = await money.image(card.get("url") or f"https://cdn.discordapp.com/emojis/{key[2:]}.png?size=128")
        elif key == "syke":
            out["image"] = await money.avatar(getattr(guild, "me", None))
        elif key.startswith("l:"):
            out["text"] = card.get("text") or key[2:]
        out.setdefault("kind", {"m": "member", "e": "emoji", "l": "lore"}.get(key[:1], "syke"))
        if "sub" not in out:
            pool = self._pools.get(guild.id, (0, {}))[1]
            out["sub"] = pool.get(key, {}).get("sub", "")
        return out

    def find_owned(self, guild_id: int, user_id: int, text: str) -> dict | None:
        want = (text or "").lower().strip().strip(":")
        if not want:
            return None
        mine = self.owned(guild_id, user_id)
        for c in best_first(mine):
            if c["name"].lower().strip(":") == want:
                return c
        for c in best_first(mine):
            if want in c["name"].lower():
                return c
        return None

    # commands

    async def open_pack(self, ctx) -> None:
        money = self.money
        from .money_shop import perk_conf
        from . import money_art as art
        pool = await self.pool(ctx.guild)
        if len(pool) < MIN_POOL:
            await ctx.reply(embed=problem("Not enough cards yet", "The server needs a few more chatty members, "
                                          "emojis or inside jokes before packs make sense."))
            return
        pc = perk_conf(money.conf(ctx.guild.id), "pack")
        if not pc["on"]:
            await ctx.reply(embed=problem("Packs are off", "The admins switched card packs off."))
            return
        price = pc["price"]
        theme = money.theme(ctx.guild.id)
        balance = money.spend(ctx.guild.id, ctx.author.id, price, "pack", "card pack")
        if balance is None:
            have = money.wallet_of(ctx.guild.id, ctx.author.id)["balance"]
            await ctx.reply(embed=problem("Not enough", f"A pack costs {theme.amount(price)} and you have "
                                                       f"{theme.amount(have)}."))
            return
        async with ctx.typing():
            had = {c["key"] for c in self.owned(ctx.guild.id, ctx.author.id)}
            pulled = []
            for card in roll(pool, self._rng):
                got = self.give(ctx.guild.id, ctx.author.id, card)
                got["new"] = card["key"] not in had
                had.add(card["key"])
                pulled.append(got)
            look = await money.look(ctx.guild)
            drawn = [await self.art(ctx.guild, c) for c in pulled]
            png = await asyncio.to_thread(art.pack_card, look, theme, ctx.guild.name, drawn)
        lines = [f"**{c['name']}** · {art.RARITY_NAMES[c['rarity']]} #{c['serial']:03d}" + (" · new" if c["new"] else "")
                 for c in pulled]
        for label, paid in await self.finished_sets(ctx.guild, ctx.author.id):
            lines.append(f"🎉 **{label} set complete!** +{theme.amount(paid)}")
        card = discord.Embed(title="📦 Pack opened", description="\n".join(lines),
                             colour=discord.Colour.from_rgb(*look.accent))
        card.set_footer(text=f"{theme.amount(price)} · {theme.amount(balance)} left  ·  {money.p(ctx)}cards")
        await money.picture(ctx, png, "pack.png", card)

    @commands.hybrid_command(name="pack", with_app_command=False, aliases=["openpack"],
                             description="Open a pack of this server's trading cards")
    async def pack(self, ctx: commands.Context) -> None:
        if self.money is None or not await self.money.guard(ctx):
            return
        await self.open_pack(ctx)

    @commands.group(name="cards", aliases=["collection", "album"], invoke_without_command=True, case_insensitive=True,
                    help="Trading cards of this server's members, emojis and lore")
    @commands.guild_only()
    async def cards(self, ctx: commands.Context, member: discord.Member | None = None) -> None:
        money = self.money
        if money is None or not await money.guard(ctx):
            return
        from . import money_art as art
        who = member or ctx.author
        async with ctx.typing():
            pool = await self.pool(ctx.guild)
            mine = self.owned(ctx.guild.id, who.id)
            keys = {c["key"] for c in mine}
            sets = []
            for kind, label in SETS:
                total = [k for k, c in pool.items() if c["kind"] == kind]
                if total:
                    sets.append((label, len(keys & set(total)), len(total)))
            counts: dict[str, int] = {}
            for c in mine:
                counts[c["rarity"]] = counts.get(c["rarity"], 0) + 1
            seen, showcase = set(), []
            for c in best_first(mine):
                if c["key"] not in seen:
                    seen.add(c["key"])
                    showcase.append(await self.art(ctx.guild, c))
                if len(showcase) == 5:
                    break
            look, theme, _ = await money.kit(ctx.guild)
            png = await asyncio.to_thread(art.collection_card, look, theme, ctx.guild.name, who.display_name,
                                          await money.avatar(who), sets, counts, showcase)
        p = money.p(ctx)
        card = discord.Embed(colour=discord.Colour.from_rgb(*look.accent))
        card.set_author(name=f"{who.display_name}'s cards")
        card.set_footer(text=f"{len(mine)} cards  ·  {p}pack  ·  {p}cards list  ·  {p}cards trade")
        await money.picture(ctx, png, "cards.png", card)

    @cards.command(name="list", aliases=["all"], help="Every card someone has, with counts")
    async def cards_list(self, ctx: commands.Context, member: discord.Member | None = None) -> None:
        money = self.money
        if money is None or not await money.guard(ctx):
            return
        from .money_art import RARITY_NAMES
        who = member or ctx.author
        mine = self.owned(ctx.guild.id, who.id)
        if not mine:
            await ctx.reply(embed=embed("No cards yet", f"Open a pack with `{money.p(ctx)}pack`."))
            return
        grouped: dict[str, list[dict]] = {}
        for c in mine:
            grouped.setdefault(c["key"], []).append(c)
        rows = best_first([g[0] for g in grouped.values()])
        lines = [f"**{c['name']}** · {RARITY_NAMES.get(c['rarity'], c['rarity'])}"
                 + (f" ×{len(grouped[c['key']])}" if len(grouped[c["key"]]) > 1 else "") for c in rows[:40]]
        if len(rows) > 40:
            lines.append(f"…and {len(rows) - 40} more")
        await ctx.reply(embed=embed(f"🃏 {who.display_name}'s cards ({len(mine)})", "\n".join(lines)))

    @cards.command(name="view", aliases=["show", "see"], help="Look at one of your cards")
    async def cards_view(self, ctx: commands.Context, *, name: str) -> None:
        money = self.money
        if money is None or not await money.guard(ctx):
            return
        from . import money_art as art
        card = self.find_owned(ctx.guild.id, ctx.author.id, name)
        if card is None:
            await ctx.reply(embed=problem("You don't have that one", f"See yours with `{money.p(ctx)}cards list`."))
            return
        async with ctx.typing():
            await self.pool(ctx.guild)
            look, theme, _ = await money.kit(ctx.guild)
            png = await asyncio.to_thread(art.trading_card, look, theme, ctx.guild.name, await self.art(ctx.guild, card))
        shown = discord.Embed(colour=discord.Colour.from_rgb(*look.accent))
        shown.set_author(name=f"{card['name']} · {art.RARITY_NAMES.get(card['rarity'])} #{card['serial']:03d}")
        await money.picture(ctx, png, "card.png", shown)

    @cards.command(name="gift", aliases=["give"], help="Give someone one of your cards")
    async def cards_gift(self, ctx: commands.Context, member: discord.Member, *, name: str) -> None:
        money = self.money
        if money is None or not await money.guard(ctx):
            return
        if member.bot or member.id == ctx.author.id:
            await ctx.reply(embed=problem("Pick someone else", "Cards go to other people."))
            return
        card = self.find_owned(ctx.guild.id, ctx.author.id, name)
        if card is None:
            await ctx.reply(embed=problem("You don't have that one", f"See yours with `{money.p(ctx)}cards list`."))
            return
        self.bot.storage._write("UPDATE money_cards SET user_id = ? WHERE id = ? AND user_id = ?",
                                (member.id, card["id"], ctx.author.id))
        extra = "".join(f"\n🎉 They finished the **{label}** set: +{money.theme(ctx.guild.id).amount(paid)}"
                        for label, paid in await self.finished_sets(ctx.guild, member.id))
        await ctx.reply(embed=embed("🎁 Card sent", f"{member.mention} got **{card['name']}** #{card['serial']:03d}."
                                    + extra, OK), allowed_mentions=discord.AllowedMentions(users=[member]))

    @cards.command(name="trade", aliases=["swap"], help="Trade: cards trade @member <your card> for <their card>")
    async def cards_trade(self, ctx: commands.Context, member: discord.Member, *, deal: str) -> None:
        money = self.money
        if money is None or not await money.guard(ctx):
            return
        mine_name, sep, theirs_name = deal.partition(" for ")
        if not sep or member.bot or member.id == ctx.author.id:
            await ctx.reply(embed=problem("How to trade", f"`{money.p(ctx)}cards trade @someone <your card> for "
                                                         "<their card>`"))
            return
        mine = self.find_owned(ctx.guild.id, ctx.author.id, mine_name)
        theirs = self.find_owned(ctx.guild.id, member.id, theirs_name)
        if mine is None:
            await ctx.reply(embed=problem("You don't have that one", mine_name.strip()))
            return
        if theirs is None:
            await ctx.reply(embed=problem(f"{member.display_name} doesn't have that one", theirs_name.strip()))
            return

        async def accept(interaction: discord.Interaction) -> None:
            if interaction.user.id != member.id:
                await interaction.response.send_message("Only the person being asked can answer.", ephemeral=True)
                return
            with self.bot.storage._lock:
                conn = self.bot.storage._conn
                a = conn.execute("SELECT user_id FROM money_cards WHERE id = ?", (mine["id"],)).fetchone()
                b = conn.execute("SELECT user_id FROM money_cards WHERE id = ?", (theirs["id"],)).fetchone()
                ok = a and b and a[0] == ctx.author.id and b[0] == member.id
                if ok:
                    conn.execute("UPDATE money_cards SET user_id = ? WHERE id = ?", (member.id, mine["id"]))
                    conn.execute("UPDATE money_cards SET user_id = ? WHERE id = ?", (ctx.author.id, theirs["id"]))
                    conn.commit()
            view.stop()
            if not ok:
                await interaction.response.edit_message(view=result_card(embed("Trade's off", "One of the cards moved "
                                                                               "since.", WARN)))
                return
            done = []
            theme = money.theme(ctx.guild.id)
            for who in (ctx.author, member):
                for label, paid in await self.finished_sets(ctx.guild, who.id):
                    done.append(f"\n🎉 {who.mention} finished the **{label}** set: +{theme.amount(paid)}")
            await interaction.response.edit_message(view=result_card(embed(
                "🤝 Traded", f"{ctx.author.mention} got **{theirs['name']}** and {member.mention} got "
                f"**{mine['name']}**." + "".join(done), OK)))

        async def decline(interaction: discord.Interaction) -> None:
            if interaction.user.id not in (member.id, ctx.author.id):
                await interaction.response.send_message("Not your trade.", ephemeral=True)
                return
            view.stop()
            await interaction.response.edit_message(view=result_card(embed("No deal", "The trade was called off.",
                                                                           WARN)))

        card = embed("🤝 Trade offer", f"{ctx.author.mention} offers **{mine['name']}** "
                     f"({mine['rarity']}) for {member.mention}'s **{theirs['name']}** ({theirs['rarity']}).")
        card.set_footer(text=f"{member.display_name} has 2 minutes to answer")
        view = CardView(timeout=120).show(card, button("Accept", discord.ButtonStyle.success, accept),
                                          button("Decline", discord.ButtonStyle.secondary, decline),
                                          ping=member.mention)
        await ctx.reply(view=view, allowed_mentions=discord.AllowedMentions(users=[member]))

    @cards.command(name="scrap", aliases=["sell"], help="Sell a card back, or all your duplicates: scrap dupes")
    async def cards_scrap(self, ctx: commands.Context, *, name: str) -> None:
        money = self.money
        if money is None or not await money.guard(ctx):
            return
        theme = money.theme(ctx.guild.id)
        if name.lower().strip() in ("dupes", "duplicates", "doubles", "extras"):
            seen, extra = set(), []
            for c in sorted(self.owned(ctx.guild.id, ctx.author.id), key=lambda c: c["serial"]):
                if c["key"] in seen:
                    extra.append(c)
                seen.add(c["key"])
        else:
            card = self.find_owned(ctx.guild.id, ctx.author.id, name)
            extra = [card] if card else []
        if not extra:
            await ctx.reply(embed=problem("Nothing to scrap", "No duplicates (or no card by that name)."))
            return
        value = sum(SCRAP.get(c["rarity"], 1) for c in extra)
        marks = ", ".join("?" for _ in extra)
        self.bot.storage._write(f"DELETE FROM money_cards WHERE user_id = ? AND id IN ({marks})",
                                (ctx.author.id, *[c["id"] for c in extra]))
        bal = money.pay(ctx.guild.id, ctx.author.id, value, "scrap", f"{len(extra)} cards")
        await ctx.reply(embed=embed("♻️ Scrapped", f"{len(extra)} card{'s' if len(extra) != 1 else ''} for "
                                    f"**{theme.amount(value)}**. You have {theme.amount(bal)}.", OK))

    @cards.command(name="optout", help="Keep your own card out of future packs")
    async def cards_optout(self, ctx: commands.Context) -> None:
        ids = self.optouts(ctx.guild.id) | {ctx.author.id}
        self.bot.storage.update_config(ctx.guild.id, CONFIG, card_optouts=sorted(ids))
        self._pools.pop(ctx.guild.id, None)
        await ctx.reply(embed=embed("You're out", "Your card won't come in new packs. Copies people already have "
                                    f"stay. `{self.money.p(ctx)}cards optin` puts you back."), ephemeral=True)

    @cards.command(name="optin", help="Put your own card back in packs")
    async def cards_optin(self, ctx: commands.Context) -> None:
        ids = self.optouts(ctx.guild.id) - {ctx.author.id}
        self.bot.storage.update_config(ctx.guild.id, CONFIG, card_optouts=sorted(ids))
        self._pools.pop(ctx.guild.id, None)
        await ctx.reply(embed=embed("You're back", "Your card can come in packs again."), ephemeral=True)

