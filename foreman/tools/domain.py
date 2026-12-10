"""The arithmetic behind the domain tools, kept apart from Frappe so every figure is unit-tested.

The model behind Foreman is small and weak at sums, so each domain tool hands it conclusions ready to
phrase: shortages, days late, flags, totals and changes are all worked out here.

Rounding, applied only to figures returned to the model (sums are taken first, then rounded):
quantities to 3 decimal places, money to 2, unit prices to 4, percentages to 1, all half up. A
figure that comes out whole is returned as an integer, so "306" rather than "306.0".
"""

import math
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
	word = unit_word(unit)
	number = f"{value:,}" if isinstance(value, int) else f"{value:,.3f}".rstrip("0").rstrip(".")
	return f"{number} {word}".strip()


def show_days(days: int) -> str:
	return plural(days, "day")


def plural(count: int, word: str, words: str | None = None) -> str:
	""" "1 invoice", "3 invoices"."""
	return f"{count:,} {word if count == 1 else (words or word + 's')}"


def unit_word(unit: str | None) -> str:
	"""The short word an answer uses for a unit: "m", "kg", or nothing for a count."""
	return UNIT_WORDS.get(unit or "", unit or "")


def show_rate(amount: float | int | None, unit: str | None, currency: str = "NZD") -> str:
	"""A price per stock unit: "$3.12", "$147.46 per m"."""
	word = unit_word(unit)
	return show_money(amount, currency) + (f" per {word}" if word else "")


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
	over_budget_by: float | int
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
		over_budget_by=money(cost - estimate) if estimate and cost - estimate > TOLERANCE else 0,
		late=days_late > 0,
		at_risk=bool(is_open and cost_percent is not None and cost_percent - complete > margin),
	)


def project_fact(
	*,
	label: str,
	status: str,
	figures: ProjectFigures,
	expected_end: date | datetime | str | None,
	overdue_tasks: int | None,
	oldest_task: tuple[str, date | datetime | str] | None,
	billed: float | None,
	today: date,
	currency: str = "NZD",
) -> str:
	"""One sentence that says how a project stands, with every figure already written out."""
	cost = f"cost {show_money(figures.cost, currency)} of {show_money(figures.estimate, currency)}"
	if figures.cost_percent is not None:
		cost += f" ({rounded(figures.cost_percent, 0)}%)"
	parts = [f"{label} is {status.lower()}"]
	if figures.over_budget:
		parts.append(f"over budget by {show_money(figures.over_budget_by, currency)}, {cost}")
	elif figures.over_budget is False:
		parts.append(f"within budget, {cost}")
	else:
		parts.append(f"no estimate, cost {show_money(figures.cost, currency)}")
	due = show_date(expected_end, today)
	if figures.late:
		parts.append(f"{show_days(figures.days_late)} late (due {due})")
	elif due and status == "Open":
		parts.append(f"on time (due {due})")
	parts.append(f"{figures.percent_complete}% complete")
	if overdue_tasks:
		task = f"{plural(overdue_tasks, 'overdue task')}"
		if oldest_task:
			task += f", oldest {oldest_task[0]} due {show_date(oldest_task[1], today)}"
		parts.append(task)
	if billed:
		parts.append(f"billed {show_money(billed, currency)}")
	return "; ".join(parts) + "."


# Receivables


@dataclass(frozen=True)
class Invoice:
	name: str
	customer: str
	customer_name: str
	due_date: date
	outstanding: float
	currency: str


def overdue_by_customer(invoices: Iterable[Invoice], today: date, more_than: int) -> dict[str, Any]:
	"""Invoices more than `more_than` days past due, grouped by customer ID, largest debt first.

	Each customer keeps their oldest invoices first.
	"""
	groups: dict[str, list[tuple[Invoice, int]]] = {}
	for invoice in invoices:
		late = days_after(today, invoice.due_date) or 0
		if late > more_than and invoice.outstanding > TOLERANCE:
			groups.setdefault(invoice.customer, []).append((invoice, late))
	customers = []
	for customer, rows in groups.items():
		rows.sort(key=lambda pair: (-pair[1], pair[0].name))
		customers.append(
			{
				"customer": customer,
				"name": rows[0][0].customer_name or customer,
				"total": sum(invoice.outstanding for invoice, _ in rows),
				"oldest_days_overdue": rows[0][1],
				"invoices": rows,
			}
		)
	customers.sort(key=lambda group: (-group["total"], group["customer"]))
	every = [pair for group in customers for pair in group["invoices"]]
	oldest = max(every, key=lambda pair: (pair[1], pair[0].name), default=None)
	return {
		"customers": customers,
		"invoice_count": len(every),
		"total": sum(invoice.outstanding for invoice, _ in every),
		"oldest": oldest,
		"currencies": sorted({invoice.currency for invoice, _ in every}),
	}


def owed_sentence(rows: list[tuple[Invoice, int]], today: date, shown: int = 3) -> str:
	"""What one customer owes, written out for a reminder: each invoice's number, amount, due date and
	days overdue, oldest first, and the total when there is more than one.

	The model drafts one reminder per customer from this sentence, so it must not have to add up or
	pick figures itself; `rows` are a customer's `(invoice, days overdue)` pairs from
	`overdue_by_customer`. Each amount is in its invoice's own currency. The total is in the
	customer's currency, and is left out when their invoices are in more than one: a sum across
	currencies means nothing, and the letter quotes this sentence word for word.
	"""
	if len(rows) == 1:
		invoice, days = rows[0]
		return (
			f"Invoice {invoice.name} for {show_money(invoice.outstanding, invoice.currency)} was due on "
			f"{show_date(invoice.due_date, today)} and is {show_days(days)} overdue."
		)
	parts = [
		f"{invoice.name} ({show_money(invoice.outstanding, invoice.currency)}, due "
		f"{show_date(invoice.due_date, today)}, {show_days(days)} overdue)"
		for invoice, days in rows[:shown]
	]
	if len(rows) > shown:
		parts.append(f"{len(rows) - shown} more")
	listed = ", ".join(parts[:-1]) + " and " + parts[-1]
	currencies = {invoice.currency for invoice, _days in rows}
	if len(currencies) > 1:
		return f"Invoices {listed} are overdue."
	total = sum(invoice.outstanding for invoice, _days in rows)
	return f"Invoices {listed} are overdue, {show_money(total, currencies.pop())} in total."


# Purchasing


def outstanding_qty(ordered: float | None, received: float | None) -> float:
	gap = float(ordered or 0) - float(received or 0)
	return gap if gap > TOLERANCE else 0.0


def on_order_by_item(lines: Iterable[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
	"""Per item: the stock quantity still to come on open order lines, the earliest date it is
	expected, and the orders. A line's outstanding quantity is in its own unit, so it is converted
	to the stock unit with the line's conversion factor."""
	result: dict[str, dict[str, Any]] = {}
	for line in lines:
		outstanding = outstanding_qty(line["qty"], line["received_qty"])
		if not outstanding:
			continue
		entry = result.setdefault(line["item_code"], {"qty": 0.0, "next_due": None, "orders": []})
		entry["qty"] += outstanding * float(line.get("conversion_factor") or 1)
		expected = as_date(line.get("expected_delivery_date") or line.get("schedule_date"))
		if expected and (entry["next_due"] is None or expected < entry["next_due"]):
			entry["next_due"] = expected
		if line["name"] not in entry["orders"]:
			entry["orders"].append(line["name"])
	return result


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


def show_timing(expected: date | None, today: date) -> str:
	""" "11 Dec (in 1 day)", "1 Dec (9 days late)"."""
	when = timing(expected, today)
	day = show_date(expected, today)
	match when["timing"]:
		case "overdue":
			return f"{day} ({show_days(when['days_overdue'])} late)"
		case "due":
			return f"{day} (in {show_days(when['days_until'])})"
		case "due today":
			return f"{day} (today)"
	return "no date"


@dataclass(frozen=True)
class OrderPrice:
	order: str
	date: date
	supplier: str
	stock_qty: float
	rate: float


def order_prices(lines: Iterable[Mapping[str, Any]], count: int) -> list[OrderPrice]:
	"""One price per order, newest first: an item on several lines of one order is priced at the
	quantity-weighted rate per stock unit (the lines' amount over their stock quantity)."""
	orders: dict[str, dict[str, Any]] = {}
	for line in lines:
		entry = orders.setdefault(
			line["name"],
			{
				"date": as_date(line["transaction_date"]),
				"supplier": line["supplier"],
				"qty": 0.0,
				"amount": 0.0,
			},
		)
		stock_qty = float(line.get("stock_qty") or 0) or float(line["qty"] or 0) * float(
			line.get("conversion_factor") or 1
		)
		entry["qty"] += stock_qty
		entry["amount"] += float(
			line["amount"] if line.get("amount") is not None else line["rate"] * line["qty"]
		)
	result = [
		OrderPrice(name, entry["date"], entry["supplier"], entry["qty"], entry["amount"] / entry["qty"])
		for name, entry in orders.items()
		if entry["qty"] > TOLERANCE
	]
	result.sort(key=lambda price: (price.date, price.order), reverse=True)
	return result[:count]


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


def show_change(change: Mapping[str, Any], currency: str = "NZD") -> str:
	""" "Up $0.27 (+9.5%)", "Down $0.10 (-3.2%)", "Unchanged"."""
	if change["direction"] == "unchanged":
		return "Unchanged"
	sign = "+" if change["amount"] > 0 else "-"
	return (
		f"{change['direction'].capitalize()} {show_money(abs(change['amount']), currency)} "
		f"({sign}{abs(change['percent'])}%)"
	)


# Bin quantities, in ERPNext's projected quantity formula (`erpnext.stock.doctype.bin.bin`).
PROJECTED_ADDITIONS = ("actual_qty", "ordered_qty", "indented_qty", "planned_qty")
PROJECTED_DEDUCTIONS = (
	"reserved_qty",
	"reserved_qty_for_production",
	"reserved_qty_for_sub_contract",
	"reserved_qty_for_production_plan",
)
BIN_WORDS = {
	"actual_qty": "on hand",
	"ordered_qty": "on order",
	"indented_qty": "requested",
	"planned_qty": "planned to be made",
	"reserved_qty": "reserved for sales orders",
	"reserved_qty_for_production": "reserved for work orders",
	"reserved_qty_for_sub_contract": "reserved for subcontracting",
	"reserved_qty_for_production_plan": "reserved for production plans",
}


def sum_bins(bins: Iterable[Mapping[str, Any]]) -> dict[str, float]:
	"""The Bin quantities of several warehouses added together, as a warehouse group holds them."""
	totals = dict.fromkeys((*PROJECTED_ADDITIONS, *PROJECTED_DEDUCTIONS, "projected_qty"), 0.0)
	for row in bins:
		for key in totals:
			totals[key] += float(row.get(key) or 0)
	return totals


def reorder_state(level: float, reorder_qty: float, on_hand: float, projected: float) -> dict[str, Any]:
	"""Whether an item is due for reordering, as ERPNext's automatic reorder (`reorder_item.py`) decides.

	ERPNext reorders when the projected quantity is at or below the level, and orders the reorder
	quantity, raised to bring projected stock back up to the level when that alone would not. On hand
	at or below the level is reported as well.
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


def reorder_fact(
	*,
	label: str,
	unit: str | None,
	quantities: Mapping[str, float],
	level: float,
	state: Mapping[str, Any],
	supplier: str | None,
) -> str:
	"""One self-contained sentence on why an item is due, built from its Bin's own fields."""
	parts = [f"{show_qty(quantities.get('actual_qty'), unit)} on hand"]
	for key in (*PROJECTED_DEDUCTIONS, "ordered_qty", "indented_qty", "planned_qty"):
		if key == "ordered_qty" or abs(float(quantities.get(key) or 0)) > TOLERANCE:
			parts.append(f"{show_qty(quantities.get(key), unit)} {BIN_WORDS[key]}")
	projected = show_qty(quantities.get("projected_qty"), unit)
	threshold = show_qty(level, unit)
	if state["reorder_now"]:
		relation = (
			"at the reorder level of"
			if abs(quantities["projected_qty"] - level) <= TOLERANCE
			else "below the reorder level of"
		)
	else:
		relation = "above the reorder level of"
	sentence = f"{label}: {', '.join(parts)}, so projected stock is {projected}, {relation} {threshold}."
	if state["on_hand_at_or_below_level"]:
		sentence += " On hand alone is at or below the level."
	if state["reorder_now"]:
		order = show_qty(state["suggested_order_qty"], unit)
		sentence += f" Suggested order {order}" + (f" from {supplier}." if supplier else ".")
	else:
		sentence += " No order is needed yet."
	return sentence


def reorder_why(
	*, unit: str | None, quantities: Mapping[str, float], level: float, state: Mapping[str, Any]
) -> str:
	"""The reason an item is on the reorder list, short enough for a table cell, so a copied table
	still says why an item with plenty on hand needs ordering."""
	threshold = show_qty(level, unit)
	if state["on_hand_at_or_below_level"]:
		return f"On hand at or below the level of {threshold}"
	held = [
		f"{show_qty(quantities.get(key), unit)} {BIN_WORDS[key]}"
		for key in PROJECTED_DEDUCTIONS
		if abs(float(quantities.get(key) or 0)) > TOLERANCE
	]
	projected = show_qty(quantities.get("projected_qty"), unit)
	if not held:
		return f"Projected {projected}, at or below the level of {threshold}"
	return f"Projected {projected} after {', '.join(held)}; level {threshold}"


def work_order_reserved(
	*,
	required: float,
	transferred: float,
	consumed: float,
	subcontracted: float,
	skip_transfer: bool,
) -> float:
	"""What an open work order still holds of one item, as ERPNext's
	`get_reserved_qty_for_production` counts it: required less transferred (or consumed, when the
	order skips the transfer), never below zero, and less what subcontracting took over."""
	if not skip_transfer:
		held = 0.0 if transferred > required else required - transferred
	else:
		held = 0.0 if consumed > required else required - consumed
	not_subcontracted = required - subcontracted
	if not_subcontracted <= 0:
		return 0.0
	return min(held, not_subcontracted)


def available_stock(
	bins: Iterable[Mapping[str, Any]],
	sources: Mapping[str, str | None],
	own_reserved: Mapping[tuple[str, str], float],
) -> tuple[dict[str, float], dict[str, float], dict[str, float]]:
	"""Per item: stock free to use where it is drawn from, what others have reserved there, and stock
	held in other warehouses.

	Free stock is on hand less every reservation (sales, work orders, subcontracting, production
	plans) except what this item's own open work orders hold, since the build being checked may be
	one of them. An item with no source warehouse is counted in every warehouse.
	"""
	free: dict[str, float] = {}
	held_by_others: dict[str, float] = {}
	elsewhere: dict[str, float] = {}
	for row in bins:
		item, warehouse = row["item_code"], row["warehouse"]
		source = sources.get(item)
		if source is not None and warehouse != source:
			elsewhere[item] = elsewhere.get(item, 0.0) + float(row.get("actual_qty") or 0)
			continue
		reserved = sum(float(row.get(key) or 0) for key in PROJECTED_DEDUCTIONS)
		others = max(reserved - own_reserved.get((item, warehouse), 0.0), 0.0)
		free[item] = free.get(item, 0.0) + float(row.get("actual_qty") or 0) - others
		held_by_others[item] = held_by_others.get(item, 0.0) + others
	return (
		{item: max(amount, 0.0) for item, amount in free.items()},
		held_by_others,
		elsewhere,
	)


def round_up_to_pack(quantity: float, pack: float | None, minimum: float | None = None) -> float | int:
	"""The quantity to ask for when an item is bought in packs or stock lengths, or has a minimum
	order: at least the minimum, then up to a whole number of packs. Unchanged without either."""
	# Rounded to the quantity places first, so float error never adds a pack.
	value = float(qty(max(float(quantity), float(minimum or 0))))
	if pack and pack > 0:
		value = math.ceil(value / pack - 1e-9) * pack
	return qty(value)


def pack_assumption(
	code: str, before: float, after: float, unit: str | None, pack: float | None, pack_unit: str | None
) -> str:
	"""Why a quantity went up: "410UB54 rounded up from 71.6 m to 72 m: 6 lengths of 12 m." """
	text = f"{code} rounded up from {show_qty(before, unit)} to {show_qty(after, unit)}"
	if pack and pack_unit and pack != 1:
		text += f": {plural(round(after / pack), pack_unit.casefold())} of {show_qty(pack, unit)}"
	else:
		text += ", the minimum order quantity"
	return text + "."


@dataclass(frozen=True)
class Place:
	"""Where a material request line goes, and why, as a phrase that follows the warehouse."""

	warehouse: str
	reason: str | None


def choose_place(
	*,
	target: str | None,
	work_order: tuple[str, str | None] | None,
	bom_source: str | None,
	site_store: tuple[str, str] | None,
	default: str | None,
	in_bom: bool = False,
) -> Place | None:
	"""Where a requested item should go. A warehouse the user named wins (and needs no reason).
	Materials an open work order or a bill of materials uses go where that order or bill takes them
	from, the yard rather than the job site, so a project's site store is only for what the project
	uses on site. `work_order` is (order, its source warehouse for the item); `site_store` is
	(warehouse, project title). `in_bom` says a bill of materials uses the item even when it names no
	source warehouse for it; such an item goes to its default warehouse, not the site store."""
	if target:
		return Place(target, None)
	if work_order and work_order[1]:
		return Place(work_order[1], f"the source warehouse of work order {work_order[0]}")
	if bom_source:
		return Place(bom_source, "the source warehouse in its bill of materials")
	if in_bom and default:
		return Place(
			default, "the item's default warehouse, as its bill of materials names no source warehouse"
		)
	if site_store:
		return Place(site_store[0], f"the site store of {site_store[1]}, where its stock transfers go")
	if default:
		return Place(default, "the item's default warehouse")
	return None


def place_assumptions(lines: Iterable[tuple[str, Place]]) -> list[str]:
	"""The "Assumed" lines for where the lines go: one per place and reason, naming the items when
	the lines do not all go to one place. A warehouse the user named needs no line."""
	lines = list(lines)
	groups: dict[Place, list[str]] = {}
	for code, place in lines:
		if place.reason:
			groups.setdefault(place, []).append(code)
	if len({place for _code, place in lines}) == 1 and groups:
		place = next(iter(groups))
		return [f"For {place.warehouse}, {place.reason}."]
	return [
		f"For {place.warehouse}, {place.reason}: {', '.join(dict.fromkeys(codes))}."
		for place, codes in groups.items()
	]
