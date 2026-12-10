"""What the usage dashboard shows, worked out from rows already read. No Frappe imports.

The cards are worked out from grouped counts and sums (one row per combination of the grouped
fields, with `n` for the count), the charts from the few columns they need of each row in the
period. `foreman/usage.py` reads them and checks who is asking.
"""

import json
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from datetime import date, datetime, timedelta
from decimal import Decimal

from foreman.cost import MODEL, REPLAY, SCRIPT, UNKNOWN

Row = Mapping[str, object]

# Foreman Action statuses, grouped as the dashboard counts them. A proposal is signed off once the
# user accepted it, whether or not the write then succeeded: Failed is set only after a sign-off.
SIGNED_OFF = ("Executed", "Draft discarded", "Failed")
DISCARDED = ("Discarded",)
# A pending proposal past its expiry has expired, even before anything marks it so.
EXPIRED = ("Pending", "Expired")
# Foreman Tool Log `refusal` options.
PERMISSION = "Permission"
ALLOWLIST = "Allowlist"
# The tools chart lists this many, most used first.
TOP_TOOLS = 10
# The cached card figures, one key per user: what a user may read decides the figures.
SUMMARY_PREFIX = "foreman:usage:summary:"


def summary_key(user: str) -> str:
	return f"{SUMMARY_PREFIX}{user}"


def answerer(row: Row) -> str:
	"""Model, Replay, Scripted, or Unknown for a turn from before `answered_by` was recorded whose
	conversation said nothing either (patches/set_turn_answered_by.py)."""
	value = row.get("answered_by")
	return str(value) if value in (MODEL, REPLAY, SCRIPT) else UNKNOWN


def _n(row: Row) -> int:
	return int(row.get("n") or 0)


def questions(turns: Iterable[Row]) -> int:
	return sum(_n(row) for row in turns)


def people(*groups: Iterable[Row]) -> int:
	"""Everyone who asked in the panel or called a tool over MCP."""
	return len({row.get("user") for rows in groups for row in rows if row.get("user")})


def tool_calls(calls: Iterable[Row], source: str) -> int:
	return sum(_n(row) for row in calls if row.get("source") == source)


def refusals(calls: Iterable[Row], kind: str) -> int:
	return sum(_n(row) for row in calls if row.get("refusal") == kind)


def proposals(actions: Iterable[Row], statuses: tuple[str, ...] | None = None) -> int:
	"""Proposals of every kind, or those in `statuses`."""
	return sum(_n(row) for row in actions if statuses is None or row.get("status") in statuses)


def tokens(turns: Iterable[Row], field: str) -> int:
	"""Tokens of one kind the model's turns used, as the provider reported them."""
	return sum(int(row.get(field) or 0) for row in turns if answerer(row) == MODEL)


def estimated_cost(turns: Iterable[Row], currency: str) -> Decimal:
	"""The estimated cost of the model's turns priced in `currency`. A turn priced in another
	currency, before the setting changed, is left out rather than converted."""
	return sum(
		(
			Decimal(str(row.get("cost") or 0))
			for row in turns
			if answerer(row) == MODEL and row.get("cost_currency") == currency
		),
		Decimal(0),
	)


def days(today: date, count: int) -> list[date]:
	"""The last `count` days, oldest first, ending today."""
	return [today - timedelta(days=offset) for offset in range(count - 1, -1, -1)]


def _day(row: Row) -> date | None:
	moment = row.get("creation")
	if isinstance(moment, datetime):
		return moment.date()
	return moment if isinstance(moment, date) else None


def per_day(
	rows: Iterable[Row], period: list[date], value: Callable[[Row], float] = lambda row: 1
) -> list[float]:
	"""Each day's total of `value` over the rows made that day."""
	totals = dict.fromkeys(period, 0)
	for row in rows:
		day = _day(row)
		if day in totals:
			totals[day] += value(row)
	return [totals[day] for day in period]


def questions_per_day(turns: Iterable[Row], period: list[date]) -> dict[str, list[float]]:
	"""Questions per day by who answered: the model, a script (replayed or scripted), or unknown."""
	rows = list(turns)

	def kind(row: Row) -> str:
		found = answerer(row)
		return SCRIPT if found in (REPLAY, SCRIPT) else found

	return {
		name: per_day((row for row in rows if kind(row) == name), period) for name in (MODEL, SCRIPT, UNKNOWN)
	}


def tool_calls_per_day(
	calls: Iterable[Row], period: list[date], sources: tuple[str, ...]
) -> list[list[float]]:
	rows = list(calls)
	return [per_day((row for row in rows if row.get("source") == source), period) for source in sources]


def tokens_per_day(turns: Iterable[Row], period: list[date], fields: tuple[str, ...]) -> list[list[float]]:
	rows = [row for row in turns if answerer(row) == MODEL]
	return [per_day(rows, period, lambda row, field=field: int(row.get(field) or 0)) for field in fields]


def most_used_tools(calls: Iterable[Row], top: int = TOP_TOOLS) -> list[tuple[str, int]]:
	"""The tools called most, from rows grouped by tool name; ties in name order so the chart does
	not reshuffle."""
	counts: Counter[str] = Counter()
	for row in calls:
		if row.get("tool_name"):
			counts[str(row["tool_name"])] += _n(row)
	return sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:top]


def relabel_content(content: str | None, old: str, new: str) -> str | None:
	"""A workspace's content with the number card block that names the row `old` naming `new`: a
	block finds its row by the row's label."""
	if not content or old == new:
		return content
	try:
		blocks = json.loads(content)
	except ValueError:
		# Content Foreman cannot read is left as it is, rather than stop the settings saving.
		return content
	if not isinstance(blocks, list):
		return content
	for block in blocks:
		if not isinstance(block, dict):
			continue
		data = block.get("data") or {}
		if block.get("type") == "number_card" and data.get("number_card_name") == old:
			data["number_card_name"] = new
	return json.dumps(blocks)
