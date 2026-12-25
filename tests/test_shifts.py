"""The shift mini-games: sorting conveyor, barista memory, trading floor, quick questions and overtime."""

import random

import discord

from syke import shifts
from syke.shifts import (Barista, Conveyor, Quiz, Score, Trading, best_trade, combo_bonus, grade_barista,
                         grade_conveyor, grade_trade, market_prices, parcel_seconds, sparkline)


class Message:
    def __init__(self):
        self.edits = []

    async def edit(self, **kwargs):
        self.edits.append(kwargs)


def recorder():
    scores = []

    async def done(score):
        scores.append(score)
        return discord.Embed(title="done"), None
    return scores, done


# the rules

def test_conveyor_rules():
    assert shifts.conveyor_count(0) == 4 and shifts.conveyor_count(7) == 7 and shifts.conveyor_count(5, True) == 3
    assert parcel_seconds(0, 5) == 5.0 and parcel_seconds(4, 5) == 3.0 and parcel_seconds(2, 3, True) == 2.0
    assert combo_bonus(1) == 0 and combo_bonus(3) == .1 and combo_bonus(20) == .25
    perfect = grade_conveyor([True] * 4)
    assert perfect.perfect and perfect.won and perfect.xp == 3 and perfect.factor == 1.4
    mixed = grade_conveyor([True, True, False, True])
    assert not mixed.won and mixed.xp == 2 and mixed.factor < perfect.factor and "combo **×2**" in mixed.lines[0]
    assert grade_conveyor([False] * 4).factor == 0 and grade_conveyor([False] * 4).xp == 0
    parcels = shifts.conveyor_parcels(random.Random(3), 5)
    assert all(options[right] == tag and len(set(options)) == 4 for tag, options, right in parcels)


def test_barista_rules():
    assert shifts.barista_length(0) == 3 and shifts.barista_length(7) == 5 and shifts.barista_length(0, True) == 4
    order = ["espresso", "oat milk", "caramel"]
    assert grade_barista(order, order).won and grade_barista(order, order).factor == 1.35
    half = grade_barista(order, ["espresso", "oat milk", "ice"])
    assert not half.won and half.xp == 1 and 0 < half.factor < 1
    assert grade_barista(order, ["ice"]).factor == 0 and "didn't make" in grade_barista(order, []).lines[1]
    who, drink, made = shifts.barista_order(random.Random(1), 4)
    assert len(set(made)) == 4 and drink in shifts.DRINKS


def test_trading_rules():
    rng = random.Random(9)
    for _ in range(30):
        prices = market_prices(rng)
        assert len(prices) == shifts.TICKS + 1 and best_trade(prices)[2] >= .04
    prices = [100, 90, 95, 120, 110]
    assert best_trade(prices) == (1, 3, 30 / 90)
    best = grade_trade(prices, 1, 3)
    assert best.perfect and best.won and best.xp == 3 and best.factor == 1.4
    ok = grade_trade(prices, 0, 3)
    assert ok.won and 0.5 < ok.factor < 1.4
    assert grade_trade(prices, 3, 4).factor == 0 and not grade_trade(prices, 3, 4).won
    assert grade_trade(prices, None, None).factor == 0 and "never bought" in grade_trade(prices, None, None).lines[0]
    assert grade_trade(prices, 1, None).lines[0].startswith("Bought at **90**, sold at **110**")   # sold at the close
    assert sparkline([1, 2, 3]) == "▁▅█" and sparkline([5, 5]) == "▄▄"
    assert shifts.overtime_change(300, True) == 300 and shifts.overtime_change(301, False) == -150


# the games, played

async def test_conveyor_plays_and_times_out():
    scores, done = recorder()
    parcels = shifts.conveyor_parcels(random.Random(5), 4)
    game = Conveyor(1, done, parcels)
    await game.start(Message())
    assert "Parcel **1/4**" in game.card().description
    await game.pick(parcels[0][2])
    await game.pick(parcels[1][2])
    assert "Combo ×2" in game.card().description and "Right shelf" in game.card().description
    async with game.lock:
        await game.advance(2, None, None)               # the third parcel's timer runs out
    assert "Too slow" in game.card().description
    await game.pick((parcels[3][2] + 1) % 4)
    assert game.over and scores[0].lines[0].startswith("Sorted **2/4**")
    assert game.message.edits[-1]["embed"].title == "done"


async def test_barista_hides_the_order_then_builds():
    scores, done = recorder()
    order = ["espresso", "vanilla", "ice"]
    game = Barista(1, done, "Dana", "Golden Parachute", order, random.Random(2))
    await game.start(Message())
    assert "espresso → vanilla → ice" in game.card().description
    assert all(button.disabled for button in game.children)        # no tapping while you memorise
    async with game.lock:
        await game.hide()
    assert "espresso" not in game.card().description and not any(b.disabled for b in game.children)
    for name in order:
        await game.pick(name)
    assert game.over and scores[0].perfect


async def test_barista_ends_on_the_first_wrong_ingredient():
    scores, done = recorder()
    game = Barista(1, done, "Leo", "Boardroom Brew", ["espresso", "vanilla", "ice"], random.Random(2))
    await game.start(Message())
    await game.pick("espresso")
    await game.pick("chocolate")
    assert game.over and not scores[0].won and scores[0].xp == 0


async def test_trading_buy_then_sell():
    scores, done = recorder()
    game = Trading(1, done, [100, 90, 95, 120, 110])
    await game.start(Message())
    await game.sell()                                    # can't sell before buying
    assert not game.over
    async with game.lock:
        await game.tick()
    await game.buy()
    assert game.buy_button.disabled and not game.sell_button.disabled and "Bought at **90**" in game.card().description
    async with game.lock:
        await game.tick()
        await game.tick()
    await game.sell()
    assert game.over and scores[0].perfect


async def test_trading_sells_at_the_close():
    scores, done = recorder()
    game = Trading(1, done, [100, 101, 105])
    await game.start(Message())
    await game.buy()
    async with game.lock:
        await game.tick()
        await game.tick()                                # the last price: the market closes
    assert game.over and scores[0].lines[0].startswith("Bought at **100**, sold at **105**")


async def test_quiz_and_its_timeout():
    scores, done = recorder()

    def grade(picked, right, took):
        return (1.25, 3, "fast") if picked == right else (0.0, 0, "froze")
    game = Quiz(1, done, "HR shift", "Which one?", ["a", "b", "c", "d"], 1, 20, grade)
    await game.start(Message())
    await game.on_timeout()
    assert game.over and not scores[0].won and "The answer was **b**" in scores[0].lines[1]


async def test_only_the_worker_can_press():
    scores, done = recorder()
    game = Conveyor(1, done, shifts.conveyor_parcels(random.Random(5), 4))
    sent = []

    class Response:
        async def send_message(self, text, ephemeral=False):
            sent.append(text)
    stranger = type("I", (), {"user": type("U", (), {"id": 2})(), "response": Response()})()
    assert await game.interaction_check(stranger) is False and "isn't your shift" in sent[0]
    game.cancel()
    assert isinstance(Score(1, 1, "x"), Score)
