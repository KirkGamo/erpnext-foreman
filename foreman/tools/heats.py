"""trace_heat: steel traced by heat number, forward from a heat and back from what it went into.

A heat is an ERPNext Batch; its movements are the entries of Serial and Batch Bundles, and the stock
entries they belong to say which work order consumed it. The figures are worked out in
`foreman.tools.tracing`.

- Forward, from a heat: what it is (item, mill, certificate, grade), where it came from, where it is
  now by warehouse, and which work orders used it, for which projects, and where their output went.
- Backward, from a work order, a project or a made item: the heats its manufacture entries used,
  with their certificates. From a batch-tracked item (a steel section): its heats in stock.

Built from Batch, Serial and Batch Bundle and Stock Entry, which the user must be able to read; a
work order, project or item named as the input must be readable too. What each work order made, the
project names and the delivery notes are supplementary: left out, and named in `left_out` with the
reason, when they cannot be read. Finished frames are not tracked by heat, so the deliveries listed
are those of the work order's sales order for the item it made, on or after it was finished.
"""

from datetime import date
from typing import Any

import frappe
from frappe import _

from foreman.agent.tooling import DocRef, ToolContext, ToolError, ToolResult, Trace
from foreman.tools import domain, tracing
from foreman.tools.base import (
	CANDIDATES,
	LeftOut,
	doc_ref,
	expected_failures,
	find_record,
	one_item,
	require,
	site_today,
)
from foreman.tools.inputs import TraceHeatInput
from foreman.tools.shaping import list_route, render_condition

CORE = ("Batch", "Serial and Batch Bundle", "Stock Entry")
BATCH_FIELDS = ["name", "item", "item_name", "stock_uom", "supplier", "manufacturing_date", "batch_qty"]
# Custom fields the demo adds to Batch (foreman.demo.data.heats); read when the site has them.
CERTIFICATE_FIELDS = ("mill", "mill_certificate", "steel_grade")
BUNDLE_FIELDS = [
	"name",
	"voucher_type",
	"voucher_no",
	"type_of_transaction",
	"posting_datetime",
	"warehouse",
	"item_code",
	"entries.name as entry",
	"entries.batch_no as batch_no",
	"entries.qty as qty",
	"entries.warehouse as entry_warehouse",
]
ENTRY_FIELDS = ["name", "purpose", "work_order", "project", "posting_date"]
WORK_ORDER_FIELDS = ["name", "production_item", "qty", "project", "sales_order", "status", "docstatus"]
# Bundle rows read for one answer, and manufacture entries for one work order, project or item.
# Both are read oldest first, so a capped read misses the latest movements, never the receipts.
MOVEMENT_LIMIT = 500
ENTRY_LIMIT = 200
MAX_FACTS = 8
MAX_DELIVERIES = 2
DELIVERIES_NOTE = (
	"Finished items are not tracked by heat, so the deliveries are those of the work order's sales "
	"order for the item it made, on or after the work order finished."
)


def trace_heat(tool_input: TraceHeatInput, ctx: ToolContext) -> ToolResult:
	given = {key: value.strip() for key, value in tool_input.model_dump().items() if value and value.strip()}
	if len(given) != 1:
		raise ToolError(
			"Give exactly one of heat, work_order, project or item.",
			summary=_("Could not trace: give one heat, work order, project or item"),
		)
	key, text = next(iter(given.items()))
	today = site_today(ctx.now)
	left_out = LeftOut()
	with expected_failures(_("heats")):
		require(*CORE)
		match key:
			case "heat":
				result = _forward(text, today, left_out)
			case "work_order":
				require("Work Order")
				order = find_record("Work Order", text)
				result = _backward(
					_manufacture_entries([["work_order", "=", order["name"]]]),
					f"work order {order['name']}",
					(_("Work order"), order["name"]),
					today,
					left_out,
					one_order=True,
				)
			case "project":
				require("Project")
				project = find_record("Project", text, ["project_name"])
				label = f"{project.get('project_name') or project['name']} ({project['name']})"
				result = _backward(
					_manufacture_entries([["project", "=", project["name"]]]),
					f"project {label}",
					(_("Project"), project["name"]),
					today,
					left_out,
				)
			case _:
				require("Item")
				result = _from_item(text, today, left_out)
	if note := left_out.note():
		result.content["left_out"] = note
	return result


# Reading


def _batch_columns() -> list[str]:
	meta = frappe.get_meta("Batch")
	return [*BATCH_FIELDS, *[name for name in CERTIFICATE_FIELDS if meta.has_field(name)]]


def _heat_info(row: dict[str, Any]) -> tracing.HeatInfo:
	return tracing.HeatInfo(
		heat=str(row["name"]),
		item=str(row.get("item") or ""),
		item_name=row.get("item_name"),
		unit=row.get("stock_uom"),
		supplier=row.get("supplier"),
		cast_on=domain.as_date(row.get("manufacturing_date")),
		mill=row.get("mill"),
		certificate=row.get("mill_certificate"),
		grade=row.get("steel_grade"),
	)


def find_heat(text: str) -> dict[str, Any]:
	"""The heat the user meant: the exact batch ID, then the ID with spaces and dashes dropped, then
	the one batch whose ID contains it."""
	columns = _batch_columns()
	key = tracing.normalise_heat(text)
	for name in dict.fromkeys([text, key]):
		if name and (rows := frappe.get_list("Batch", filters={"name": name}, fields=columns, limit=1)):
			return rows[0]
	rows = (
		frappe.get_list("Batch", filters=[["name", "like", f"%{key}%"]], fields=columns, limit=CANDIDATES)
		if key
		else []
	)
	if len(rows) == 1:
		return rows[0]
	if not rows:
		raise ToolError(
			f"No heat has a number containing {text!r}. Heats are ERPNext batches; check the number on "
			"the mill certificate with the user.",
			summary=_("Could not find heat {0}").format(text),
		)
	options = "; ".join(f"{row['name']} ({row.get('item')})" for row in rows)
	raise ToolError(
		f"Several heats match {text!r}: {options}. Ask the user which one they mean.",
		summary=_("Found several heats matching {0}").format(text),
	)


def _heats(names: list[str]) -> dict[str, dict[str, Any]]:
	if not names:
		return {}
	rows = frappe.get_list(
		"Batch", filters=[["name", "in", names]], fields=_batch_columns(), limit=len(names)
	)
	return {row["name"]: row for row in rows}


def _movements(filters: list[list[Any]]) -> tuple[list[tracing.Movement], bool]:
	"""Submitted heat movements matching `filters`, and whether every one was read."""
	rows = frappe.get_list(
		"Serial and Batch Bundle",
		filters=[["docstatus", "=", 1], ["is_cancelled", "=", 0], *filters],
		fields=BUNDLE_FIELDS,
		order_by="posting_datetime asc",
		limit=MOVEMENT_LIMIT,
	)
	seen = set()
	moves = []
	for row in rows:
		key = (row["name"], row.get("entry"))
		if not row.get("batch_no") or key in seen:
			continue
		seen.add(key)
		moves.append(tracing.movement(row))
	return moves, len(rows) < MOVEMENT_LIMIT


def _entries(names: list[str]) -> dict[str, tracing.EntryInfo]:
	if not names:
		return {}
	rows = frappe.get_list(
		"Stock Entry", filters=[["name", "in", names]], fields=ENTRY_FIELDS, limit=len(names)
	)
	return {row["name"]: entry_info(row) for row in rows}


def entry_info(row: dict[str, Any]) -> tracing.EntryInfo:
	return tracing.EntryInfo(
		purpose=row.get("purpose") or "",
		work_order=row.get("work_order"),
		project=row.get("project"),
		posted=domain.as_date(row.get("posting_date")),
	)


def _manufacture_entries(filters: list[list[Any]]) -> list[dict[str, Any]]:
	return frappe.get_list(
		"Stock Entry",
		filters=[["docstatus", "=", 1], ["purpose", "=", tracing.MANUFACTURE], *filters],
		fields=ENTRY_FIELDS,
		order_by="posting_date asc",
		limit=ENTRY_LIMIT,
	)


def _project_labels(names: set[str], left_out: LeftOut) -> dict[str, str]:
	names = {name for name in names if name}
	if not names or not left_out.readable("Project", "project names"):
		return {}
	rows = frappe.get_list(
		"Project", filters=[["name", "in", sorted(names)]], fields=["name", "project_name"], limit=len(names)
	)
	return {row["name"]: f"{row['project_name'] or row['name']} ({row['name']})" for row in rows}


def _deliveries(order: dict[str, Any], finished: date | None) -> tuple[tuple[str, str, date | None], ...]:
	if not order.get("sales_order") or not order.get("production_item"):
		return ()
	filters: list[list[Any]] = [
		["docstatus", "=", 1],
		["Delivery Note Item", "against_sales_order", "=", order["sales_order"]],
		["Delivery Note Item", "item_code", "=", order["production_item"]],
	]
	if finished:
		filters.append(["posting_date", ">=", finished.isoformat()])
	rows = frappe.get_list(
		"Delivery Note",
		filters=filters,
		fields=["name", "customer_name", "posting_date"],
		order_by="posting_date asc",
		limit=MAX_DELIVERIES * 4,
	)
	notes = {row["name"]: row for row in rows}
	return tuple(
		(name, str(row.get("customer_name") or ""), domain.as_date(row.get("posting_date")))
		for name, row in list(notes.items())[:MAX_DELIVERIES]
	)


def _work_orders(
	finished: dict[str, date | None], left_out: LeftOut
) -> tuple[dict[str, tracing.WorkOrderInfo], list[dict[str, Any]]]:
	"""What each work order made, for which project, and where it went, when the user may read them."""
	names = sorted(name for name in finished if name)
	if not names or not left_out.readable("Work Order", "what each work order made"):
		return {}, []
	rows = frappe.get_list(
		"Work Order", filters=[["name", "in", names]], fields=WORK_ORDER_FIELDS, limit=len(names)
	)
	labels = _project_labels({row.get("project") for row in rows}, left_out)
	# Asked once, so a user without Delivery Note read gets one note however many work orders there are.
	shipped = any(row.get("sales_order") and row.get("production_item") for row in rows)
	deliverable = shipped and left_out.readable("Delivery Note", "where the finished items went")
	infos = {}
	for row in rows:
		deliveries = _deliveries(row, finished.get(row["name"])) if deliverable else ()
		infos[row["name"]] = tracing.WorkOrderInfo(
			item=row.get("production_item"),
			qty=row.get("qty"),
			project_label=labels.get(row.get("project")) or row.get("project"),
			deliveries=deliveries,
		)
	return infos, rows


# Answers


def _forward(text: str, today: date, left_out: LeftOut) -> ToolResult:
	row = find_heat(text)
	info = _heat_info(row)
	moves, complete = _movements([["Serial and Batch Entry", "batch_no", "=", info.heat]])
	moves = [move for move in moves if move.heat == info.heat]
	entries = _entries(sorted({move.voucher_no for move in moves if move.voucher_type == "Stock Entry"}))
	result = tracing.trace(moves, entries)
	if not complete:
		# The later movements were not read, so the batch's own balance stands in for the stock.
		total = float(row.get("batch_qty") or 0)
		result.on_hand = {tracing.ALL_WAREHOUSES: total} if total > domain.TOLERANCE else {}
	works, orders = _work_orders({use.work_order: use.finished for use in result.used}, left_out)

	fixed = [tracing.describe_heat(info, today)]
	fixed += [tracing.arrival_fact(arrival, info, today) for arrival in result.received[:2]]
	fixed.append(tracing.stock_fact(result, info.unit))
	closing = [fact for fact in (tracing.other_fact(result, info.unit, today),) if fact]
	if complete:
		closing.append(tracing.balance_fact(result, info.unit))
	room = MAX_FACTS - len(fixed) - len(closing)
	uses = [tracing.use_fact(use, info, works.get(use.work_order), today) for use in result.used]
	if len(uses) > room:
		rest = result.used[room - 1 :]
		more = (
			f"{domain.plural(len(rest), 'more work order')} used "
			f"{domain.show_qty(sum(use.qty for use in rest), info.unit)}; they are in the table."
		)
		uses = [*uses[: room - 1], more]
	headline = (
		f"Heat {info.heat} ({info.item}): {domain.show_qty(result.received_qty, info.unit)} received, "
		f"{domain.show_qty(result.used_qty, info.unit)} used in "
		f"{domain.plural(len(result.used), 'work order')}, "
		f"{domain.show_qty(result.on_hand_qty, info.unit)} in stock."
	)
	content: dict[str, Any] = {
		"summary": headline,
		"key_facts": [*fixed, *uses, *closing],
		"display": tracing.forward_display(result, info, works, today),
		"heat": info.heat,
		"item_code": info.item,
		"mill_certificate": info.certificate,
		"work_orders": [
			{"work_order": use.work_order, "project": use.project}
			for use in result.used[: domain.DISPLAY_ROWS]
		],
	}
	if any(work.deliveries for work in works.values()):
		content["deliveries_note"] = DELIVERIES_NOTE
	if not complete:
		content["not_counted"] = (
			f"This heat has more than {MOVEMENT_LIMIT} movements and only the oldest {MOVEMENT_LIMIT} were "
			"read, so the trace may be incomplete: later receipts and uses are not counted, and received, "
			"used and in stock do not add up. The stock figure is the batch's own balance across all "
			"warehouses. The heat's stock ledger in ERPNext has every movement."
		)
	refs: list[DocRef] = [doc_ref("Batch", row)]
	by_name = {order["name"]: order for order in orders}
	refs += [
		doc_ref("Work Order", by_name[use.work_order]) for use in result.used if use.work_order in by_name
	]
	return ToolResult(
		content=content,
		summary=_("Traced heat {0}: {1} in stock, used in {2}").format(
			info.heat,
			domain.show_qty(result.on_hand_qty, info.unit),
			domain.plural(len(result.used), "work order"),
		),
		trace=Trace(
			doctype="Batch",
			report=None,
			filters=(render_condition(_("ID"), "=", info.heat),),
			row_count=len(moves),
			total_count=None,
			list_route=list_route("Batch", [("name", "=", info.heat)]),
		),
		refs=tuple(refs[: domain.MAX_REFS]),
	)


def _backward(
	rows: list[dict[str, Any]],
	scope: str,
	condition: tuple[str, str],
	today: date,
	left_out: LeftOut,
	*,
	one_order: bool = False,
	refuse_if_none: str | None = None,
) -> ToolResult:
	entries = {row["name"]: entry_info(row) for row in rows}
	moves: list[tracing.Movement] = []
	complete = len(rows) < ENTRY_LIMIT
	if entries:
		moves, read_all = _movements(
			[["voucher_type", "=", "Stock Entry"], ["voucher_no", "in", sorted(entries)]]
		)
		complete = complete and read_all
	used = tracing.heats_used(moves, entries)
	if not used and refuse_if_none:
		raise ToolError(refuse_if_none, summary=_("Could not trace {0}: not tracked by heat").format(scope))
	infos = {
		name: _heat_info(row)
		for name, row in _heats(sorted({h for heats in used.values() for h in heats})).items()
	}
	finished: dict[str, date | None] = {}
	for info in entries.values():
		if info.work_order in used:
			finished[info.work_order] = max(
				filter(None, (finished.get(info.work_order), info.posted)), default=None
			)
	works, _orders = _work_orders(finished, left_out) if used else ({}, [])
	projects = {info.work_order: info.project for info in entries.values()}
	heat_count = len(infos) or len({h for heats in used.values() for h in heats})
	totals: dict[str, float] = {}
	for heats in used.values():
		for heat, qty in heats.items():
			item = infos[heat].item if heat in infos else heat
			totals[item] = totals.get(item, 0.0) + qty
	units = {info.item: info.unit for info in infos.values()}
	if used:
		orders = "" if one_order else f", in {domain.plural(len(used), 'work order')}"
		headline = (
			f"{domain.plural(heat_count, 'heat')} went into {scope}{orders}: "
			+ ", ".join(
				f"{item} {domain.show_qty(qty, units.get(item))}" for item, qty in sorted(totals.items())
			)
			+ "."
		)
	else:
		headline = f"No steel tracked by heat was used in {scope}."
	facts = [headline]
	for work_order, heats in list(used.items())[: MAX_FACTS - 1]:
		facts.append(
			tracing.used_heats_fact(work_order, heats, infos, works.get(work_order), projects.get(work_order))
		)
	if len(used) > MAX_FACTS - 1:
		facts[-1] = f"{domain.plural(len(used) - (MAX_FACTS - 2), 'more work order')} are in the table."
	content: dict[str, Any] = {"summary": headline, "key_facts": facts}
	if used:
		content["display"] = tracing.backward_display(used, infos)
		content["heats"] = [
			{"heat": name, "item": info.item, "mill_certificate": info.certificate}
			for name, info in list(infos.items())[: domain.DISPLAY_ROWS]
		]
	if not complete:
		content["not_counted"] = (
			f"Only the oldest {ENTRY_LIMIT} manufacture entries and {MOVEMENT_LIMIT} movements were read, so "
			"the answer may be incomplete: heats used by later manufacture entries are not counted."
		)
	batch_rows = _heats(list(infos)[: domain.MAX_REFS]) if infos else {}
	return ToolResult(
		content=content,
		summary=_("Traced {0}: {1}").format(scope, domain.plural(heat_count, "heat")),
		trace=Trace(
			doctype="Stock Entry",
			report=None,
			filters=(
				render_condition(condition[0], "=", condition[1]),
				render_condition(_("Purpose"), "=", tracing.MANUFACTURE),
			),
			row_count=len(rows),
			total_count=None,
			list_route=list_route(
				"Stock Entry",
				[("purpose", "=", tracing.MANUFACTURE), ("docstatus", "=", 1)],
			),
		),
		refs=tuple(doc_ref("Batch", row) for row in batch_rows.values())[: domain.MAX_REFS],
	)


def _from_item(text: str, today: date, left_out: LeftOut) -> ToolResult:
	code = one_item(text)["name"]
	item = frappe.get_list(
		"Item", filters={"name": code}, fields=["name", "item_name", "stock_uom", "has_batch_no"], limit=1
	)[0]
	if item.get("has_batch_no"):
		return _item_stock(item)
	return _backward(
		_manufacture_entries(
			[
				["Stock Entry Detail", "item_code", "=", code],
				["Stock Entry Detail", "is_finished_item", "=", 1],
			]
		),
		f"item {code}",
		(_("Item made"), code),
		today,
		left_out,
		refuse_if_none=(
			f"{code} is not tracked by heat: batch tracking is off for it in ERPNext, and nothing it was "
			"made from carries a heat. Tell the user so."
		),
	)


def _item_stock(item: dict[str, Any]) -> ToolResult:
	"""The heats of a batch-tracked section that are in stock, with their certificates."""
	code, unit = item["name"], item.get("stock_uom")
	moves, complete = _movements([["item_code", "=", code]])
	stock = tracing.on_hand_by_heat(moves) if complete else _batch_balances(code)
	infos = {name: _heat_info(row) for name, row in _heats(sorted(stock)).items()}
	total = sum(sum(places.values()) for places in stock.values())
	headline = (
		f"{domain.plural(len(stock), 'heat')} of {code} in stock, {domain.show_qty(total, unit)} in all."
		if stock
		else f"No heat of {code} is in stock."
	)
	facts = [headline]
	for heat, places in list(stock.items())[: MAX_FACTS - 1]:
		info = infos.get(heat)
		where = ", ".join(f"{domain.show_qty(qty, unit)} in {warehouse}" for warehouse, qty in places.items())
		source = f" from {info.mill}" if info and info.mill else ""
		facts.append(f"Heat {heat}: {where}; certificate {tracing.certificate_label(info)}{source}.")
	content: dict[str, Any] = {"summary": headline, "key_facts": facts, "item_code": code}
	if stock:
		content["display"] = tracing.stock_display(stock, infos)
	if not complete:
		content["not_counted"] = (
			f"{code} has more than {MOVEMENT_LIMIT} movements, so each heat's quantity is its batch balance "
			"across all warehouses, not split by warehouse."
		)
	batch_rows = _heats(list(stock)[: domain.MAX_REFS])
	return ToolResult(
		content=content,
		summary=_("Traced {0}: {1} in stock").format(code, domain.plural(len(stock), "heat")),
		trace=Trace(
			doctype="Batch",
			report=None,
			filters=(render_condition(_("Item"), "=", code),),
			row_count=len(moves),
			total_count=None,
			list_route=list_route("Batch", [("item", "=", code)]),
		),
		refs=tuple(doc_ref("Batch", row) for row in batch_rows.values())[: domain.MAX_REFS],
	)


def _batch_balances(code: str) -> dict[str, dict[str, float]]:
	"""Each heat of `code` with stock, from its batch balance, when its movements are too many to read."""
	rows = frappe.get_list(
		"Batch",
		filters=[["item", "=", code], ["batch_qty", ">", 0]],
		fields=["name", "batch_qty"],
		order_by="name asc",
		limit=MOVEMENT_LIMIT,
	)
	return {row["name"]: {tracing.ALL_WAREHOUSES: float(row["batch_qty"])} for row in rows}
