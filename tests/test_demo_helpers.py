from datetime import date
from itertools import pairwise

import pytest

from foreman.demo.context import SeedContext
from foreman.demo.helpers import (
	HISTORY_DAYS,
	days_ago,
	email_for,
	fiscal_year_bounds,
	fiscal_year_name,
	fiscal_years_for_history,
	money,
	pick,
	price_per_metre,
	rng,
	stable_hash,
	weekdays_between,
	with_abbr,
)


def test_weekends_between_two_dates() -> None:
	weekend = weekdays_between(date(2026, 12, 7), date(2026, 12, 20), ("Saturday", "Sunday"))
	assert weekend == [date(2026, 12, 12), date(2026, 12, 13), date(2026, 12, 19), date(2026, 12, 20)]
	assert len(weekdays_between(date(2025, 4, 1), date(2027, 3, 31), ("Saturday", "Sunday"))) == 208


@pytest.mark.parametrize(
	("day", "expected"),
	[
		(date(2026, 12, 10), (date(2026, 4, 1), date(2027, 3, 31))),
		(date(2026, 4, 1), (date(2026, 4, 1), date(2027, 3, 31))),
		(date(2026, 3, 31), (date(2025, 4, 1), date(2026, 3, 31))),
		(date(2027, 1, 15), (date(2026, 4, 1), date(2027, 3, 31))),
	],
)
def test_fiscal_year_runs_april_to_march(day: date, expected: tuple[date, date]) -> None:
	assert fiscal_year_bounds(day) == expected


def test_fiscal_year_is_named_like_the_setup_wizard() -> None:
	assert fiscal_year_name(date(2026, 4, 1), date(2027, 3, 31)) == "2026-2027"
	assert fiscal_year_name(date(2026, 1, 1), date(2026, 12, 31)) == "2026"


def test_history_is_covered_by_the_current_and_previous_fiscal_years() -> None:
	years = fiscal_years_for_history(date(2026, 12, 10))
	assert years == [(date(2025, 4, 1), date(2026, 3, 31)), (date(2026, 4, 1), date(2027, 3, 31))]


@pytest.mark.parametrize(
	"today", [date(2026, 12, 10), date(2026, 4, 2), date(2027, 3, 31), date(2028, 2, 29)]
)
def test_history_start_always_falls_in_an_open_fiscal_year(today: date) -> None:
	years = fiscal_years_for_history(today)
	start = days_ago(today, HISTORY_DAYS + 1)
	assert years[0][0] <= start
	assert years[-1][0] <= today <= years[-1][1]
	# Consecutive, no gaps.
	for (_, end), (next_start, _) in pairwise(years):
		assert (next_start - end).days == 1


def test_opening_stock_is_dated_just_before_the_history() -> None:
	ctx = SeedContext(today=date(2026, 12, 10))
	assert ctx.opening_date == date(2026, 6, 9)
	assert ctx.named("Raw Steel Yard") == "Raw Steel Yard - TRS"


def test_money_rounds_half_up_to_cents() -> None:
	assert money(0.125) == 0.13
	assert money(2.675) == 2.68
	assert price_per_metre(40.4, 3.65) == 147.46


def test_names_and_emails() -> None:
	assert with_abbr("Fabrication", "TRS") == "Fabrication - TRS"
	assert email_for("Sione", "Tupou", "tasmanridge.example.com") == "sione.tupou@tasmanridge.example.com"


def test_choices_are_deterministic() -> None:
	options = ("a", "b", "c", "d", "e")
	assert pick(options, "invoice", 7) == pick(options, "invoice", 7)
	assert {pick(options, "invoice", n) for n in range(50)} == set(options)
	assert stable_hash("x", 1) == stable_hash("x", 1) != stable_hash("x", 2)
	assert rng("orders").random() == rng("orders").random()
	assert rng("orders").random() != rng("payments").random()
	with pytest.raises(ValueError):
		pick((), "anything")
