"""The arithmetic behind trace_heat, kept apart from Frappe so every figure is unit-tested.

A heat of steel is an ERPNext Batch. Every stock movement of it is an entry in a Serial and Batch
Bundle: a quantity in or out of one warehouse on one document. From those entries alone this module
works out where a heat came from, where it is and what used it:

- Received: what came in on a purchase receipt, an opening stock count or another document that
  adds stock without taking it from elsewhere. A stock count is opening stock only when it is the
  heat's first movement; a later one that adds stock is a count adjustment.
- Used: what a manufacture entry consumed for its work order.
- In stock: what is left, by warehouse. A transfer to the workshop moves stock between warehouses,
  so it nets to nothing and only changes where the heat is.
- Out other ways: anything else that took stock away (delivered as it is, issued, counted out).

The four always reconcile, received = used + in stock + out other ways, because they are sums of
the same entries; the result says so in one sentence the model can repeat.
"""

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from foreman.tools import domain

MANUFACTURE = "Manufacture"
# How an answer names the document a heat arrived on.
ARRIVAL_WORDS = {
	"Purchase Receipt": "purchase receipt",
	"Purchase Invoice": "purchase invoice",
	"Stock Reconciliation": "stock count adjustment",
	"Stock Entry": "stock entry",
}
COUNT = "Stock Reconciliation"
ALL_WAREHOUSES = "all warehouses"


def normalise_heat(text: str) -> str:
	"""A heat number as ERPNext stores the demo's: letters and digits only, in upper case, so
	"hr-24117" and "HR 24117" both find HR24117."""
	return "".join(char for char in text.upper() if char.isalnum())


@dataclass(frozen=True)
class Movement:
	"""One Serial and Batch Entry: a heat moving in (positive) or out (negative) of a warehouse."""

	heat: str
	item: str
	voucher_type: str
	voucher_no: str
	warehouse: str
	qty: float
	posted: date | None


@dataclass(frozen=True)
class EntryInfo:
	"""What a stock entry was for: its purpose, work order and project."""

	purpose: str
	work_order: str | None
	project: str | None
	posted: date | None


def movement(row: Mapping[str, Any]) -> Movement:
	"""A bundle row read with its entry fields; the sign comes from the bundle's direction, so it does
	not depend on how a given ERPNext version signs the entry's quantity."""
	amount = abs(float(row.get("qty") or 0))
	return Movement(
		heat=str(row["batch_no"]),
		item=str(row.get("item_code") or ""),
		voucher_type=str(row["voucher_type"]),
		voucher_no=str(row["voucher_no"]),
		warehouse=str(row.get("entry_warehouse") or row.get("warehouse") or ""),
		qty=-amount if row.get("type_of_transaction") == "Outward" else amount,
		posted=domain.as_date(row.get("posting_datetime")),
	)


@dataclass(frozen=True)
class Arrival:
	voucher_type: str
	voucher_no: str
	qty: float
	posted: date | None
	# A stock count that brought the heat into the books: its first movement.
	opening: bool = False


@dataclass(frozen=True)
class Use:
	work_order: str
	project: str | None
	qty: float
	# The day the last manufacture entry for the work order used the heat.
	finished: date | None


@dataclass
class HeatTrace:
	received: list[Arrival] = field(default_factory=list)
	on_hand: dict[str, float] = field(default_factory=dict)
	used: list[Use] = field(default_factory=list)
	other: list[Arrival] = field(default_factory=list)

	@property
	def received_qty(self) -> float:
		return sum(arrival.qty for arrival in self.received)

	@property
	def used_qty(self) -> float:
		return sum(use.qty for use in self.used)

	@property
	def on_hand_qty(self) -> float:
		return sum(self.on_hand.values())

	@property
	def other_qty(self) -> float:
		return sum(out.qty for out in self.other)


def _by_voucher(movements: Iterable[Movement]) -> dict[tuple[str, str], list[Movement]]:
	groups: dict[tuple[str, str], list[Movement]] = defaultdict(list)
	for move in movements:
		groups[(move.voucher_type, move.voucher_no)].append(move)
	return groups


def trace(movements: Iterable[Movement], entries: Mapping[str, EntryInfo]) -> HeatTrace:
	"""Where one heat came from, where it is and what used it. `entries` describes the stock entries
	among the movements; one missing from it is counted as out other ways, never as used."""
	movements = list(movements)
	result = HeatTrace()
	on_hand: dict[str, float] = defaultdict(float)
	used: dict[str, dict[str, Any]] = {}
	for move in movements:
		on_hand[move.warehouse] += move.qty
	first = min(movements, key=lambda move: move.posted or date.min, default=None)
	for (voucher_type, voucher_no), moves in _by_voucher(movements).items():
		net = sum(move.qty for move in moves)
		posted = max((move.posted for move in moves if move.posted), default=None)
		if abs(net) <= domain.TOLERANCE:
			continue
		if net > 0:
			opening = (
				voucher_type == COUNT
				and first is not None
				and (first.voucher_type, first.voucher_no) == (voucher_type, voucher_no)
			)
			result.received.append(Arrival(voucher_type, voucher_no, net, posted, opening))
			continue
		info = entries.get(voucher_no) if voucher_type == "Stock Entry" else None
		if info and info.purpose == MANUFACTURE and info.work_order:
			entry = used.setdefault(info.work_order, {"qty": 0.0, "project": info.project, "finished": None})
			entry["qty"] -= net
			day = posted or info.posted
			if day and (entry["finished"] is None or day > entry["finished"]):
				entry["finished"] = day
		else:
			result.other.append(Arrival(voucher_type, voucher_no, -net, posted))
	result.received.sort(key=lambda arrival: (arrival.posted or date.min, arrival.voucher_no))
	result.other.sort(key=lambda out: (out.posted or date.min, out.voucher_no))
	result.used = sorted(
		(Use(name, entry["project"], entry["qty"], entry["finished"]) for name, entry in used.items()),
		key=lambda use: (-use.qty, use.work_order),
	)
	result.on_hand = {warehouse: qty for warehouse, qty in sorted(on_hand.items()) if qty > domain.TOLERANCE}
	return result


def heats_used(
	movements: Iterable[Movement], entries: Mapping[str, EntryInfo]
) -> dict[str, dict[str, float]]:
	"""Per work order, the heats its manufacture entries consumed, largest first."""
	used: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
	for move in movements:
		info = entries.get(move.voucher_no) if move.voucher_type == "Stock Entry" else None
		if info and info.purpose == MANUFACTURE and info.work_order:
			used[info.work_order][move.heat] -= move.qty
	return {
		work_order: dict(
			sorted(((h, q) for h, q in heats.items() if q > domain.TOLERANCE), key=lambda p: -p[1])
		)
		for work_order, heats in sorted(used.items())
		if any(q > domain.TOLERANCE for q in heats.values())
	}


def on_hand_by_heat(movements: Iterable[Movement]) -> dict[str, dict[str, float]]:
	"""Per heat, what is left in each warehouse; heats with nothing left are dropped."""
	stock: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
	for move in movements:
		stock[move.heat][move.warehouse] += move.qty
	return {
		heat: {warehouse: qty for warehouse, qty in sorted(places.items()) if qty > domain.TOLERANCE}
		for heat, places in sorted(stock.items())
		if any(qty > domain.TOLERANCE for qty in places.values())
	}


# Sentences and tables


@dataclass(frozen=True)
class HeatInfo:
	"""What the Batch says about a heat."""

	heat: str
	item: str
	item_name: str | None
	unit: str | None
	supplier: str | None
	cast_on: date | None
	mill: str | None
	certificate: str | None
	grade: str | None


@dataclass(frozen=True)
class WorkOrderInfo:
	"""What the Work Order says, when the user may read it, and where its output went."""

	item: str | None
	qty: float | None
	project_label: str | None
	# (delivery note, customer, date) for the made item, on or after the work order finished.
	deliveries: tuple[tuple[str, str, date | None], ...] = ()


def describe_heat(info: HeatInfo, today: date | None = None) -> str:
	"""One sentence on what a heat is and where its certificate is from."""
	what = f"Heat {info.heat} is {info.item}" + (
		f" ({info.item_name})" if info.item_name and info.item_name != info.item else ""
	)
	parts = [what]
	if info.mill:
		parts.append(
			f"cast by {info.mill}" + (f" on {domain.show_date(info.cast_on, today)}" if info.cast_on else "")
		)
	if info.certificate:
		parts.append(f"mill certificate {info.certificate}")
	else:
		parts.append("no mill certificate number is recorded")
	if info.grade:
		parts.append(info.grade)
	return ", ".join(parts) + "."


def arrival_fact(arrival: Arrival, info: HeatInfo, today: date | None = None) -> str:
	qty = domain.show_qty(arrival.qty, info.unit)
	word = ARRIVAL_WORDS.get(arrival.voucher_type, arrival.voucher_type.lower())
	when = f" on {domain.show_date(arrival.posted, today)}" if arrival.posted else ""
	if arrival.opening:
		return f"{qty} came in as opening stock ({arrival.voucher_no}){when}."
	if arrival.voucher_type == COUNT:
		return f"{qty} added by {word} {arrival.voucher_no}{when}."
	source = f" from {info.supplier}" if info.supplier and arrival.voucher_type.startswith("Purchase") else ""
	return f"{qty} received{source} on {word} {arrival.voucher_no}{when}."


def stock_fact(result: HeatTrace, unit: str | None) -> str:
	if not result.on_hand:
		return "None of it is in stock now."
	places = [f"{domain.show_qty(qty, unit)} in {warehouse}" for warehouse, qty in result.on_hand.items()]
	return "Still in stock: " + ", ".join(places) + "."


def made_phrase(work: WorkOrderInfo | None) -> str:
	if not work or not work.item:
		return ""
	count = domain.qty(work.qty) if work.qty is not None else None
	return f" to make {count} {work.item}" if count is not None else f" to make {work.item}"


def use_fact(use: Use, info: HeatInfo, work: WorkOrderInfo | None, today: date | None = None) -> str:
	sentence = f"{domain.show_qty(use.qty, info.unit)} used in work order {use.work_order}{made_phrase(work)}"
	project = (work.project_label if work else None) or use.project
	if project:
		sentence += f" for project {project}"
	if use.finished:
		sentence += f", finished {domain.show_date(use.finished, today)}"
	if work and work.deliveries:
		sentence += "; delivered to " + ", ".join(
			f"{customer} on {note}" + (f" ({domain.show_date(day, today)})" if day else "")
			for note, customer, day in work.deliveries
		)
	return sentence + "."


def balance_fact(result: HeatTrace, unit: str | None) -> str:
	"""Received = used + in stock (+ out other ways), with the figures written out."""
	parts = [
		f"{domain.show_qty(result.used_qty, unit)} used in {domain.plural(len(result.used), 'work order')}"
	]
	parts.append(f"{domain.show_qty(result.on_hand_qty, unit)} in stock")
	if result.other:
		parts.append(f"{domain.show_qty(result.other_qty, unit)} out other ways")
	return f"{domain.show_qty(result.received_qty, unit)} received = " + " + ".join(parts) + "."


def other_fact(result: HeatTrace, unit: str | None, today: date | None = None) -> str | None:
	if not result.other:
		return None
	return (
		"Out other ways: "
		+ ", ".join(
			f"{domain.show_qty(out.qty, unit)} on {out.voucher_type} {out.voucher_no}"
			+ (f" ({domain.show_date(out.posted, today)})" if out.posted else "")
			for out in result.other
		)
		+ "."
	)


def forward_display(
	result: HeatTrace, info: HeatInfo, works: Mapping[str, WorkOrderInfo], today: date | None = None
) -> dict[str, Any]:
	rows = []
	for arrival in result.received:
		if arrival.opening:
			where = "Opening stock"
		elif arrival.voucher_type == COUNT:
			where = "Stock count adjustment"
		else:
			where = "Received" + (f" from {info.supplier}" if info.supplier else "")
		rows.append(
			[
				where,
				domain.show_qty(arrival.qty, info.unit),
				arrival.voucher_no,
				domain.show_date(arrival.posted, today),
			]
		)
	for warehouse, qty in result.on_hand.items():
		rows.append([f"In stock, {warehouse}", domain.show_qty(qty, info.unit), "", ""])
	for use in result.used:
		work = works.get(use.work_order)
		project = (work.project_label if work else None) or use.project
		made = made_phrase(work).removeprefix(" to make ").strip()
		where = "Used" + (f" for {made}" if made else "") + (f", {project}" if project else "")
		rows.append(
			[
				where,
				domain.show_qty(use.qty, info.unit),
				use.work_order,
				domain.show_date(use.finished, today),
			]
		)
	for out in result.other:
		rows.append(
			[
				f"Out on {out.voucher_type}",
				domain.show_qty(out.qty, info.unit),
				out.voucher_no,
				domain.show_date(out.posted, today),
			]
		)
	return domain.display(["Where", "Quantity", "Record", "Date"], rows)


def certificate_label(info: HeatInfo | None) -> str:
	if not info:
		return ""
	return info.certificate or "not recorded"


def used_heats_fact(
	work_order: str,
	heats: Mapping[str, float],
	infos: Mapping[str, HeatInfo],
	work: WorkOrderInfo | None,
	project: str | None,
) -> str:
	"""One work order and the heats it used: "MFG-WO-2026-00013 (6 PF-18, Harbour Warehouse) used
	heat HR24117 of 360UB45, 112.8 m, certificate HR-MTC-58202; ..." """
	label = work_order
	about = []
	if work and work.item:
		about.append(f"{domain.qty(work.qty)} {work.item}" if work.qty is not None else work.item)
	if (work and work.project_label) or project:
		about.append((work.project_label if work and work.project_label else None) or str(project))
	if about:
		label += f" ({', '.join(about)})"
	parts = []
	for heat, qty in heats.items():
		info = infos.get(heat)
		unit = info.unit if info else None
		part = f"heat {heat}" + (f" of {info.item}" if info else "") + f", {domain.show_qty(qty, unit)}"
		part += f", certificate {certificate_label(info)}" if info else ""
		parts.append(part)
	return f"Work order {label} used " + "; ".join(parts) + "."


def backward_display(
	used: Mapping[str, Mapping[str, float]], infos: Mapping[str, HeatInfo]
) -> dict[str, Any]:
	"""One row per heat, added up across the work orders."""
	totals: dict[str, float] = defaultdict(float)
	for heats in used.values():
		for heat, qty in heats.items():
			totals[heat] += qty
	rows = []
	for heat, qty in sorted(totals.items(), key=lambda pair: (-pair[1], pair[0])):
		info = infos.get(heat)
		rows.append(
			[
				heat,
				info.item if info else "",
				domain.show_qty(qty, info.unit if info else None),
				certificate_label(info),
			]
		)
	return domain.display(["Heat", "Section", "Used", "Mill certificate"], rows)


def stock_display(stock: Mapping[str, Mapping[str, float]], infos: Mapping[str, HeatInfo]) -> dict[str, Any]:
	rows = []
	for heat, places in stock.items():
		info = infos.get(heat)
		for warehouse, qty in places.items():
			rows.append(
				[heat, warehouse, domain.show_qty(qty, info.unit if info else None), certificate_label(info)]
			)
	return domain.display(["Heat", "Where", "Quantity", "Mill certificate"], rows)
