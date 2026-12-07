"""SYKE caps its own estimated AI spend per day."""

import pytest

from syke import ai


@pytest.fixture(autouse=True)
def _reset():
    ai._SPEND.update(day="", usd=0.0, calls=0)
    ai.set_daily_budget(0.0)
    yield
    ai._SPEND.update(day="", usd=0.0, calls=0)
    ai.set_daily_budget(0.0)


def test_price_known_and_family_and_default():
    assert ai._price("gpt-4o-mini") == (0.15, 0.60)
    assert ai._price("gpt-5.4-mini") == ai._PRICES["gpt-5-mini"]   # the user's model, matched by family
    assert ai._price("some-unknown-model") == ai._PRICE_DEFAULT


def test_record_usage_accumulates_estimated_cost():
    ai._record_usage({"usage": {"prompt_tokens": 1_000_000, "completion_tokens": 1_000_000}}, "gpt-4o-mini")
    s = ai.spend_today()
    assert round(s["usd"], 2) == 0.75 and s["calls"] == 1       # 0.15 in + 0.60 out
    ai._record_usage({"usage": {"input_tokens": 0, "output_tokens": 0}}, "gpt-4o-mini")
    assert ai.spend_today()["calls"] == 2


def test_budget_guard_pauses_when_over_cap():
    ai.set_daily_budget(1.0)
    ai._check_budget()                                           # under cap: fine
    ai._record_usage({"usage": {"prompt_tokens": 10_000_000, "completion_tokens": 0}}, "gpt-4o-mini")  # $1.50
    with pytest.raises(ai.AIPaused):
        ai._check_budget()


def test_no_cap_never_pauses():
    ai.set_daily_budget(0.0)
    ai._record_usage({"usage": {"prompt_tokens": 99_000_000, "completion_tokens": 99_000_000}}, "gpt-4o")
    ai._check_budget()        # no cap → no raise


def test_spend_rolls_over_at_a_new_day():
    ai._record_usage({"usage": {"prompt_tokens": 1_000_000, "completion_tokens": 0}}, "gpt-4o-mini")
    ai._SPEND["day"] = "2000-01-01"        # pretend the stored total is from an old day
    assert ai.spend_today()["usd"] == 0.0  # reading rolls the day over and resets
