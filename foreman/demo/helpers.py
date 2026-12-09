"""Pure helpers for the demo seeder: dates, codes and deterministic choices.

Nothing here imports Frappe, so the rules the data relies on can be unit tested on their own.
"""

import hashlib
import random
from collections.abc import Sequence
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

# One seed for the whole demo. Change it and every "random" choice in the data changes with it.
SEED = 20261209

# New Zealand's tax year runs from 1 April to 31 March.
FISCAL_YEAR_START_MONTH = 4

# How far back the demo history reaches; opening stock is dated just before it.
HISTORY_DAYS = 183

# Named here rather than read from the locale, which may not be English.
DAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def days_ago(today: date, days: int) -> date:
	return today - timedelta(days=days)


def fiscal_year_bounds(day: date, start_month: int = FISCAL_YEAR_START_MONTH) -> tuple[date, date]:
	"""Return the first and last day of the fiscal year that contains `day`."""
	start_year = day.year if day.month >= start_month else day.year - 1
	start = date(start_year, start_month, 1)
	end = date(start_year + 1, start_month, 1) - timedelta(days=1)
	return start, end


def fiscal_year_name(start: date, end: date) -> str:
	"""Name a fiscal year the way ERPNext's setup wizard does: "2026" or "2026-2027"."""
	if start.year == end.year:
		return str(start.year)
	return f"{start.year}-{start.year + 1}"


def fiscal_years_for_history(today: date, history_days: int = HISTORY_DAYS) -> list[tuple[date, date]]:
	"""Every fiscal year from the start of the history to today, oldest first.

	The previous year is always included, so the seeded history and the year before it are both open.
	"""
	current = fiscal_year_bounds(today)
	previous = fiscal_year_bounds(current[0] - timedelta(days=1))
	years = [previous, current]
	earliest = fiscal_year_bounds(days_ago(today, history_days))
	while earliest[0] < years[0][0]:
		years.insert(0, fiscal_year_bounds(years[0][0] - timedelta(days=1)))
	return years


def weekdays_between(start: date, end: date, day_names: Sequence[str]) -> list[date]:
	"""Every date from `start` to `end` inclusive that falls on one of `day_names` ("Saturday", ...)."""
	wanted = {DAY_NAMES.index(day) for day in day_names}
	days = (start + timedelta(days=offset) for offset in range((end - start).days + 1))
	return [day for day in days if day.weekday() in wanted]


def money(value: float | Decimal) -> float:
	"""Round to cents, half up, as an invoice would."""
	return float(Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def price_per_metre(kg_per_metre: float, rate_per_kg: float) -> float:
	return money(Decimal(str(kg_per_metre)) * Decimal(str(rate_per_kg)))


def with_abbr(name: str, abbr: str) -> str:
	"""ERPNext names company-owned records (warehouses, cost centres) "<name> - <abbr>"."""
	return f"{name} - {abbr}"


def email_for(first_name: str, last_name: str, domain: str) -> str:
	local = f"{first_name}.{last_name}".lower().replace(" ", "").replace("'", "")
	return f"{local}@{domain}"


def stable_hash(*parts: object) -> int:
	"""A hash that does not change between runs (Python's own `hash` is salted per process)."""
	digest = hashlib.sha256("|".join(str(part) for part in parts).encode()).digest()
	return int.from_bytes(digest[:8], "big")


def rng(namespace: str, seed: int = SEED) -> random.Random:
	"""A random generator of its own for each part of the data, so adding one part never shifts another."""
	return random.Random(stable_hash(seed, namespace))


def pick[T](options: Sequence[T], *key: object, seed: int = SEED) -> T:
	"""Choose one option for `key`, the same one every run."""
	if not options:
		raise ValueError("pick() needs at least one option")
	return options[stable_hash(seed, *key) % len(options)]
