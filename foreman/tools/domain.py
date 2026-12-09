"""The arithmetic behind the domain tools, kept apart from Frappe so every figure is unit-tested.

The model behind Foreman is small and weak at sums, so each domain tool hands it conclusions ready to
phrase: shortages, days late, flags, totals and changes are all worked out here.

Rounding, applied only to figures returned to the model (sums are taken first, then rounded):
quantities to 3 decimal places, money to 2, unit prices to 4, percentages to 1, all half up. A
figure that comes out whole is returned as an integer, so "306" rather than "306.0".
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

QTY_PLACES = 3
MONEY_PLACES = 2
RATE_PLACES = 4
PERCENT_PLACES = 1
# Differences smaller than this are float noise (12.4 * 20 is 248.00000000000003), not a shortage.
TOLERANCE = 1e-6
# Project cost may run this many percentage points ahead of percent complete before it is at risk.
AT_RISK_MARGIN = 15
MAX_BOM_DEPTH = 6
MAX_BUILDABLE = 1_000_000


def rounded(value: float | int | None, places: int) -> float | int:
	"""`value` rounded half up to `places` decimals, as an int when it is whole."""
	number = Decimal(str(value or 0)).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
	result = float(number)
	if result == 0:
		return 0
	return int(result) if result.is_integer() else result


def qty(value: float | int | None) -> float | int:
	return rounded(value, QTY_PLACES)


def money(value: float | int | None) -> float | int:
	return rounded(value, MONEY_PLACES)


def rate(value: float | int | None) -> float | int:
	return rounded(value, RATE_PLACES)


def percent(part: float, whole: float) -> float | int | None:
	"""`part` as a percentage of `whole`, or None when there is no whole to compare with."""
	if not whole:
		return None
	return rounded(part / whole * 100, PERCENT_PLACES)


def as_date(value: date | datetime | str | None) -> date | None:
	if value is None or value == "":
		return None
	if isinstance(value, datetime):
		return value.date()
	if isinstance(value, date):
		return value
	return date.fromisoformat(str(value)[:10])


def days_after(later: date | datetime | str | None, earlier: date | datetime | str | None) -> int | None:
	"""Whole days from `earlier` to `later`: positive when `later` is after it."""
	first, second = as_date(earlier), as_date(later)
	if first is None or second is None:
		return None
	return (second - first).days


# Display hints. The panel is narrow (380 px), so each tool suggests a table of at most four short
# columns with values already written the way an answer should show them; the raw numbers stay in
# the result beside them.

MAX_COLUMNS = 4
MAX_REFS = 4
DISPLAY_ROWS = 8
CURRENCY_SYMBOLS = {"NZD": "$", "AUD": "$", "USD": "$", "CAD": "$"}
UNIT_WORDS = {"Metre": "m", "Kg": "kg", "Litre": "L", "Nos": "", "Unit": "", "Hour": "h"}
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def show_money(amount: float | int | None, currency: str = "NZD") -> str:
	"""Money as an answer writes it: "$244,737" from $1,000 up, "$3.12" below."""
	value = float(amount or 0)
	symbol = CURRENCY_SYMBOLS.get(currency, f"{currency} ")
	sign = "-" if value < 0 else ""
	text = f"{abs(rounded(value, 0)):,.0f}" if abs(value) >= 1000 else f"{abs(value):,.2f}"
	return f"{sign}{symbol}{text}"


def show_date(value: date | datetime | str | None, today: date | None = None) -> str:
	"""A date as "26 Nov", with the year only when it is not this year's."""
	day = as_date(value)
	if day is None:
		return ""
	text = f"{day.day} {MONTHS[day.month - 1]}"
	return text if today is None or day.year == today.year else f"{text} {day.year}"


def show_qty(amount: float | int | None, unit: str | None) -> str:
	"""A quantity with a short unit: "71.6 m", "174"."""
	value = qty(amount)
	word = UNIT_WORDS.get(unit or "", unit or "")
	number = f"{value:,}" if isinstance(value, int) else f"{value:,.3f}".rstrip("0").rstrip(".")
	return f"{number} {word}".strip()


def show_days(days: int) -> str:
	return f"{days} day" if days == 1 else f"{days} days"


def display(columns: list[str], rows: list[list[str]]) -> dict[str, Any]:
	"""The table an answer should show: at most four columns and eight rows, values ready to copy."""
	if len(columns) > MAX_COLUMNS or any(len(row) != len(columns) for row in rows):
		raise ValueError("a display table has at most four columns and one value per column")
	hint: dict[str, Any] = {"columns": columns, "rows": rows[:DISPLAY_ROWS]}
	if len(rows) > DISPLAY_ROWS:
		hint["more_rows_not_shown"] = len(rows) - DISPLAY_ROWS
	return hint


# Bills of materials


@dataclass(frozen=True)
class BomLine:
	item: str
	# Stock quantity per `Bom.quantity` units of the finished item.
	qty: float
	# The line's own BOM, when the component is itself made and may be exploded.
	sub_bom: str | None = None


@dataclass(frozen=True)
class Bom:
	name: str
	quantity: float
	lines: tuple[BomLine, ...]


@dataclass
class Requirement:
	"""What building some units needs: per item, the total needed and how much of it must be made."""

	need: dict[str, float] = field(default_factory=dict)
	make: dict[str, float] = field(default_factory=dict)
	order: list[str] = field(default_factory=list)

	def add_need(self, item: str, amount: float) -> None:
		if item not in self.need:
			self.order.append(item)
			self.need[item] = 0.0
		self.need[item] += amount

	def short(self, item: str, on_hand: Mapping[str, float]) -> float:
		gap = self.need[item] - on_hand.get(item, 0.0) - self.make.get(item, 0.0)
		return gap if gap > TOLERANCE else 0.0


class BomCycleError(ValueError):
	pass


def explode(bom: str, units: float, boms: Mapping[str, Bom], on_hand: Mapping[str, float]) -> Requirement:
	"""What `units` of `bom`'s item need, item by item.

	A component with its own BOM is taken from stock first; only the part stock does not cover is
	made, and its components are added in turn. Stock is shared across the whole explosion, so an item
	used in two places is not counted twice.
	"""
	result = Requirement()
	left = dict(on_hand)

	def walk(name: str, amount: float, depth: int) -> None:
		if depth > MAX_BOM_DEPTH:
			raise BomCycleError(f"{name} nests more than {MAX_BOM_DEPTH} levels deep")
		spec = boms[name]
		per = amount / (spec.quantity or 1)
		for line in spec.lines:
			wanted = line.qty * per
			result.add_need(line.item, wanted)
			if line.sub_bom and line.sub_bom in boms:
				taken = min(max(left.get(line.item, 0.0), 0.0), wanted)
				left[line.item] = left.get(line.item, 0.0) - taken
				missing = wanted - taken
				if missing > TOLERANCE:
					result.make[line.item] = result.make.get(line.item, 0.0) + missing
					walk(line.sub_bom, missing, depth + 1)

	walk(bom, units, 1)
	return result


def can_build(bom: str, units: int, boms: Mapping[str, Bom], on_hand: Mapping[str, float]) -> bool:
	needs = explode(bom, units, boms, on_hand)
	return not any(needs.short(item, on_hand) for item in needs.order)


def max_buildable(bom: str, boms: Mapping[str, Bom], on_hand: Mapping[str, float]) -> int:
	"""The most whole units stock on hand covers. Needs only grow with units, so a search finds it."""
	if not can_build(bom, 1, boms, on_hand):
		return 0
	low, high = 1, 2
	while high < MAX_BUILDABLE and can_build(bom, high, boms, on_hand):
		low, high = high, high * 2
	if high >= MAX_BUILDABLE and can_build(bom, MAX_BUILDABLE, boms, on_hand):
		return MAX_BUILDABLE
	while high - low > 1:
		middle = (low + high) // 2
		if can_build(bom, middle, boms, on_hand):
			low = middle
		else:
			high = middle
	return low


def limiting_items(
	bom: str, buildable: int, boms: Mapping[str, Bom], on_hand: Mapping[str, float]
) -> list[str]:
	"""The items that stop one more unit being built, most short first."""
	if buildable >= MAX_BUILDABLE:
		return []
	needs = explode(bom, buildable + 1, boms, on_hand)
	short = {item: needs.short(item, on_hand) for item in needs.order}
	return sorted((item for item, gap in short.items() if gap), key=lambda item: -short[item])


def verdict(short_count: int, component_count: int) -> str:
	if not short_count:
		return "can build"
	return f"short of {short_count} of {component_count} components"


# Projects


@dataclass(frozen=True)
class ProjectFigures:
	estimate: float
	cost: float
	cost_percent: float | int | None
	percent_complete: float | int
	days_late: int
	over_budget: bool | None
	late: bool
	at_risk: bool


def project_figures(
	*,
	estimate: float | None,
	labour: float | None,
	purchases: float | None,
	materials: float | None,
	percent_complete: float | None,
	expected_end: date | datetime | str | None,
	today: date,
	is_open: bool,
	margin: float = AT_RISK_MARGIN,
) -> ProjectFigures:
	"""Budget and schedule figures for one project.

	Cost to date is labour (timesheets) plus non-stock purchases plus materials consumed. A project is
	over budget when that cost exceeds the estimate, late when it is still open after its expected end
	date, and at risk when its cost, as a share of the estimate, runs more than `margin` points ahead of
	its percent complete.
	"""
	cost = float(labour or 0) + float(purchases or 0) + float(materials or 0)
	estimate = float(estimate or 0)
	complete = float(percent_complete or 0)
	cost_percent = percent(cost, estimate)
	overdue_by = days_after(today, expected_end)
	days_late = overdue_by if is_open and complete < 100 and overdue_by and overdue_by > 0 else 0
	return ProjectFigures(
		estimate=money(estimate),
		cost=money(cost),
		cost_percent=cost_percent,
		percent_complete=rounded(complete, PERCENT_PLACES),
		days_late=days_late,
		over_budget=(cost - estimate > TOLERANCE) if estimate else None,
		late=days_late > 0,
		at_risk=bool(is_open and cost_percent is not None and cost_percent - complete > margin),
	)


# Receivables


@dataclass(frozen=True)
class Invoice:
	name: str
	customer: str
	due_date: date
	outstanding: float
	currency: str


def overdue_by_customer(
	invoices: Iterable[Invoice], today: date, min_days: int, max_rows: int
) -> dict[str, Any]:
	"""Invoices at least `min_days` past due, grouped by customer, largest debt first.

	Each customer keeps their oldest invoices first. At most `max_rows` invoices are listed in all;
	the totals always cover every invoice.
	"""
	groups: dict[str, list[tuple[Invoice, int]]] = {}
	for invoice in invoices:
		late = days_after(today, invoice.due_date) or 0
		if late >= min_days and invoice.outstanding > TOLERANCE:
			groups.setdefault(invoice.customer, []).append((invoice, late))
	currencies = sorted({invoice.currency for rows in groups.values() for invoice, _ in rows})
	customers = []
	for customer, rows in groups.items():
		rows.sort(key=lambda pair: (-pair[1], pair[0].name))
		customers.append(
			{
				"customer": customer,
				"total": sum(invoice.outstanding for invoice, _ in rows),
				"oldest_days_overdue": rows[0][1],
				"rows": rows,
			}
		)
	customers.sort(key=lambda group: (-group["total"], group["customer"]))
	listed = 0
	shaped = []
	for group in customers:
		room = max(max_rows - listed, 0)
		shown = group["rows"][:room]
		listed += len(shown)
		entry = {
			"customer": group["customer"],
			"total_overdue": money(group["total"]),
			"oldest_days_overdue": group["oldest_days_overdue"],
			"invoice_count": len(group["rows"]),
			"invoices": [
				{
					"invoice": invoice.name,
					"due": invoice.due_date.isoformat(),
					"days_overdue": late,
					"outstanding": money(invoice.outstanding),
					**({"currency": invoice.currency} if len(currencies) > 1 else {}),
				}
				for invoice, late in shown
			],
		}
		shaped.append(entry)
	all_rows = [pair for group in customers for pair in group["rows"]]
	return {
		"customers": shaped,
		"customer_count": len(customers),
		"invoice_count": len(all_rows),
		"invoices_listed": listed,
		"total_overdue": money(sum(invoice.outstanding for invoice, _ in all_rows)),
		"oldest_days_overdue": max((late for _, late in all_rows), default=0),
		"currencies": currencies,
	}


# Purchasing


def outstanding_qty(ordered: float | None, received: float | None) -> float:
	gap = float(ordered or 0) - float(received or 0)
	return gap if gap > TOLERANCE else 0.0


def timing(expected: date | None, today: date) -> dict[str, Any]:
	"""When an order line is due, as the words and numbers an answer needs."""
	until = days_after(expected, today)
	if until is None:
		return {"timing": "no date"}
	if until < 0:
		return {"timing": "overdue", "days_overdue": -until}
	if until == 0:
		return {"timing": "due today"}
	return {"timing": "due", "days_until": until}


def price_change(previous: float | None, latest: float | None) -> dict[str, Any] | None:
	"""How the latest unit price compares with the one before it."""
	if previous is None or latest is None:
		return None
	amount = float(latest) - float(previous)
	if abs(amount) <= TOLERANCE:
		direction = "unchanged"
	else:
		direction = "up" if amount > 0 else "down"
	return {
		"direction": direction,
		"amount": rate(amount),
		"percent": percent(amount, float(previous)),
	}


def reorder_state(level: float, reorder_qty: float, on_hand: float, projected: float) -> dict[str, Any]:
	"""Whether an item is due for reordering, as ERPNext's automatic reorder (`reorder_item.py`) decides.

	ERPNext reorders when the projected quantity (on hand plus on order, less reserved) is at or below
	the level, and orders the reorder quantity, raised to bring projected stock back up to the level
	when that alone would not. On hand at or below the level is reported as well.
	"""
	due = projected <= level + TOLERANCE
	suggested = float(reorder_qty or 0)
	if due and projected + suggested <= level:
		suggested += level - projected
	return {
		"on_hand_at_or_below_level": on_hand <= level + TOLERANCE,
		"reorder_now": due,
		"suggested_order_qty": qty(suggested) if due else 0,
	}
