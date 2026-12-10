"""The cost estimate stored on each turn and the figures the usage dashboard shows (foreman/cost.py)."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from foreman import cost
from foreman.agent.llm import Usage

# Claude Opus 5.5 list prices in US dollars per million tokens, as quoted in docs/architecture.md.
OPUS = cost.Prices(
	currency="USD",
	input=Decimal("4"),
	cached_input=Decimal("0.20"),
	cache_write=Decimal("5"),
	output=Decimal("20"),
)
# The recorded purchase order turn in docs/architecture.md.
TURN = Usage(input_tokens=9_538, output_tokens=372, cache_read_tokens=4_033, cache_write_tokens=0)


def test_the_recorded_turn_costs_what_the_architecture_doc_says():
	# 9,538 x $4 + 4,033 x $0.20 + 372 x $20 per million: about $0.046.
	assert cost.estimate(TURN, OPUS, cost.MODEL) == Decimal("0.046399")


def test_each_kind_of_token_has_its_own_price():
	prices = cost.Prices(
		input=Decimal(1), cached_input=Decimal(10), cache_write=Decimal(100), output=Decimal(1000)
	)
	usage = Usage(input_tokens=1, cache_read_tokens=1, cache_write_tokens=1, output_tokens=1)
	assert cost.estimate(usage, prices, cost.MODEL) == Decimal("0.001111")


def test_zero_prices_cost_nothing():
	assert cost.estimate(TURN, cost.Prices(), cost.MODEL) == Decimal(0)


@pytest.mark.parametrize("kind", [cost.REPLAY, cost.SCRIPT])
def test_replayed_and_scripted_turns_cost_nothing_whatever_the_prices(kind):
	assert cost.estimate(TURN, OPUS, kind) == Decimal(0)


def test_missing_token_counts_count_as_zero_not_a_guess():
	assert cost.estimate(None, OPUS, cost.MODEL) == Decimal(0)
	assert cost.estimate(Usage(), OPUS, cost.MODEL) == Decimal(0)
	only_output = Usage(output_tokens=1_000)
	assert cost.estimate(only_output, OPUS, cost.MODEL) == Decimal("0.02")


def test_negative_counts_and_prices_are_never_credited():
	usage = Usage(input_tokens=-500, output_tokens=1_000)
	prices = cost.Prices(input=Decimal(-3), output=Decimal(1))
	assert cost.estimate(usage, prices, cost.MODEL) == Decimal("0.001")


def test_rounding_is_half_up_to_six_places():
	half = cost.Prices(input=Decimal("0.5"))
	# 1 token at $0.50 per million is $0.0000005: half a millionth rounds up.
	assert cost.estimate(Usage(input_tokens=1), half, cost.MODEL) == Decimal("0.000001")
	under = cost.Prices(input=Decimal("0.4"))
	assert cost.estimate(Usage(input_tokens=1), under, cost.MODEL) == Decimal("0")


def test_prices_given_as_floats_are_read_exactly():
	prices = cost.Prices(input=0.1, output=0.3)  # type: ignore[arg-type]
	usage = Usage(input_tokens=1_000_000, output_tokens=1_000_000)
	assert cost.estimate(usage, prices, cost.MODEL) == Decimal("0.4")


@pytest.mark.parametrize(
	("provider", "model", "expected"),
	[
		("gemini", "gemini-3.5-flash-lite", cost.MODEL),
		("anthropic", "claude-opus-5-5", cost.MODEL),
		("openai_compatible", "llama", cost.MODEL),
		("scripted", "replay", cost.REPLAY),
		("scripted", "scripted", cost.SCRIPT),
	],
)
def test_who_answered(provider, model, expected):
	assert cost.answered_by(provider, model) == expected


def test_duration_is_what_the_user_waited():
	start = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
	assert cost.duration_ms(start, start + timedelta(seconds=4, milliseconds=250)) == 4_250
	assert cost.duration_ms(start, start - timedelta(seconds=1)) == 0
	assert cost.duration_ms(None, start) is None
	assert cost.duration_ms(start, None) is None


def test_median_of_known_values_only():
	assert cost.median([]) is None
	assert cost.median([None, None]) is None
	assert cost.median([3, None, 1, 2]) == 2
	assert cost.median([4, 1, 3, 2]) == 2.5


def test_seconds_to_one_place():
	assert cost.seconds(4_249) == 4.2
	assert cost.seconds(4_250) == 4.3
	assert cost.seconds(None) is None
