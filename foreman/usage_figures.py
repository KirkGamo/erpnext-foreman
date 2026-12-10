"""What the usage dashboard shows, worked out from log rows already read. No Frappe imports.

Each function takes the rows of one log doctype for the period, as mappings, so the arithmetic is
tested without a site. `foreman/usage.py` reads the rows and checks who is asking.
"""

from collections import Counter
from collections.abc import Iterable, Mapping
from datetime import date, datetime, timedelta
from decimal import Decimal

from foreman.cost import MODEL, REPLAY, SCRIPT, median

Row = Mapping[str, object]

# Foreman Action statuses, grouped as the dashboard counts them. A proposal is signed off once the
# user accepted it, whatever happened to the record after.
SIGNED_OFF = ("Executed", "Draft discarded")
DISCARDED = ("Discarded",)
EXPIRED = "Expired"
PENDING = "Pending"
# Foreman Tool Log `refusal` options.
PERMISSION = "Permission"
ALLOWLIST = "Allowlist"
NOT_MODEL = (REPLAY, SCRIPT)
# The tools chart lists this many, most used first.
TOP_TOOLS = 10


def is_model_turn(turn: Row) -> bool:
	"""A turn counts as model usage unless it was replayed or scripted. A turn from before
	`answered_by` was recorded carries the tokens its provider reported, so it counts."""
	return (turn.get("answered_by") or MODEL) not in NOT_MODEL


def questions(turns: Iterable[Row]) -> int:
	return sum(1 for _ in turns)


def people(turns: Iterable[Row]) -> int:
	return len({turn.get("user") for turn in turns if turn.get("user")})


def tool_calls(calls: Iterable[Row], source: str) -> int:
	return sum(1 for call in calls if call.get("source") == source)


def refusals(calls: Iterable[Row], kind: str) -> int:
	return sum(1 for call in calls if call.get("refusal") == kind)


def proposals(actions: Iterable[Row], kind: str, now: datetime) -> int:
	"""Proposals made in the period: all of them (`prepared`), or those `signed_off`, `discarded` or
	`expired`. A pending proposal past its expiry has expired even before anything marks it so."""
	rows = list(actions)
	if kind == "prepared":
		return len(rows)
	if kind == "signed_off":
		return sum(1 for row in rows if row.get("status") in SIGNED_OFF)
	if kind == "discarded":
		return sum(1 for row in rows if row.get("status") in DISCARDED)
	if kind == "expired":
		return sum(
			1
			for row in rows
			if row.get("status") == EXPIRED
			or (row.get("status") == PENDING and row.get("expires_at") and row["expires_at"] < now)
		)
	raise ValueError(kind)


def tokens(turns: Iterable[Row], field: str) -> int:
	"""Tokens of one kind the model's turns used, as the provider reported them."""
	return sum(int(turn.get(field) or 0) for turn in turns if is_model_turn(turn))


def estimated_cost(turns: Iterable[Row], currency: str) -> Decimal:
	"""The estimated cost of the model's turns priced in `currency`. A turn priced in another
	currency, before the setting changed, is left out rather than converted."""
	return sum(
		(
			Decimal(str(turn.get("estimated_cost") or 0))
			for turn in turns
			if is_model_turn(turn) and turn.get("cost_currency") == currency
		),
		Decimal(0),
	)


def _durations(turns: Iterable[Row]) -> list[int]:
	return [int(turn["duration_ms"]) for turn in turns if turn.get("duration_ms") is not None]


def median_ms(turns: Iterable[Row]) -> float | None:
	return median(_durations(turns))


def slowest_ms(turns: Iterable[Row]) -> int | None:
	return max(_durations(turns), default=None)


def days(today: date, count: int) -> list[date]:
	"""The last `count` days, oldest first, ending today."""
	return [today - timedelta(days=offset) for offset in range(count - 1, -1, -1)]


def _day(row: Row) -> date | None:
	moment = row.get("creation")
	if isinstance(moment, datetime):
		return moment.date()
	return moment if isinstance(moment, date) else None


def per_day(rows: Iterable[Row], period: list[date], value=lambda row: 1) -> list[float]:
	"""Each day's total of `value` over the rows made that day."""
	totals = dict.fromkeys(period, 0)
	for row in rows:
		day = _day(row)
		if day in totals:
			totals[day] += value(row)
	return [totals[day] for day in period]


def questions_per_day(turns: Iterable[Row], period: list[date]) -> tuple[list[float], list[float]]:
	"""Questions the model answered, and questions replayed or scripted, per day."""
	rows = list(turns)
	model = per_day((turn for turn in rows if is_model_turn(turn)), period)
	scripted = per_day((turn for turn in rows if not is_model_turn(turn)), period)
	return model, scripted


def tool_calls_per_day(
	calls: Iterable[Row], period: list[date], sources: tuple[str, ...]
) -> list[list[float]]:
	rows = list(calls)
	return [per_day((call for call in rows if call.get("source") == source), period) for source in sources]


def tokens_per_day(turns: Iterable[Row], period: list[date], fields: tuple[str, ...]) -> list[list[float]]:
	rows = [turn for turn in turns if is_model_turn(turn)]
	return [per_day(rows, period, lambda turn, field=field: int(turn.get(field) or 0)) for field in fields]


def most_used_tools(calls: Iterable[Row], top: int = TOP_TOOLS) -> list[tuple[str, int]]:
	"""The tools called most, most first; ties in name order so the chart does not reshuffle."""
	counts = Counter(str(call.get("tool_name")) for call in calls if call.get("tool_name"))
	return sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:top]
