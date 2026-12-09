"""check_bom_shortage: can stock build a quantity of a made item, and what is short.

Stock is counted where a work order would take it from, as ERPNext's `WorkOrder.set_required_items`
chooses: the BOM line's source warehouse, else the BOM's default source warehouse, else the item's
default warehouse for the company. An item with none of these is counted across every warehouse.
Stock held elsewhere (site stores, say) is reported for short components but not counted as
available. Stock on hand is not reduced by what open work orders have reserved; the result names
any open work order for the item so the answer can say so.

A component with its own BOM is taken from stock first and only the shortfall is built, its
components exploding in turn (multi-level); phantom items always explode.

Built from BOM, Item and Bin, which the user must be able to read. Open purchase orders and work
orders are supplementary: left out, and named in `left_out`, when the user cannot read them.
"""

from typing import Any

import frappe
from frappe import _

from foreman.agent.tooling import MAX_ROWS, DocRef, ToolContext, ToolError, ToolResult, Trace
from foreman.tools import domain
from foreman.tools.base import (
	doc_ref,
	expected_failures,
	left_out_note,
	may_read,
	one_item,
	require,
	site_today,
)
from foreman.tools.inputs import CheckBomShortageInput
from foreman.tools.shaping import display_value, list_route, render_condition

OPEN_PO_STATUSES = ("To Receive and Bill", "To Receive")
CLOSED_WORK_ORDERS = ("Completed", "Stopped", "Closed", "Cancelled")


def _find_bom(text: str) -> tuple[dict[str, Any], str]:
	"""The BOM to build from and the item it makes: a BOM ID, or the item's default active BOM."""
	fields = ["name", "item", "is_active", "is_default", "docstatus"]
	exact = frappe.get_list("BOM", filters={"name": text}, fields=fields, limit=1)
	if exact:
		return exact[0], exact[0]["item"]
	item = one_item(text)["name"]
	boms = frappe.get_list(
		"BOM",
		filters={"item": item, "is_active": 1, "docstatus": 1},
		fields=fields,
		order_by="is_default desc, modified desc",
		limit=1,
	)
	if not boms:
		raise ToolError(
			f"{item} has no active bill of materials, so it is bought rather than made. Use "
			"get_stock_levels for its stock.",
			summary=_("Could not check {0}: it has no BOM").format(item),
		)
	return boms[0], item


def _load_boms(top: str) -> tuple[dict[str, domain.Bom], dict[str, str]]:
	"""Every BOM the explosion may need, and each item's source warehouse from the BOM lines."""
	boms: dict[str, domain.Bom] = {}
	sources: dict[str, str] = {}
	pending = [(top, 1)]
	while pending:
		name, depth = pending.pop()
		if name in boms or depth > domain.MAX_BOM_DEPTH:
			continue
		doc = frappe.get_doc("BOM", name)
		if not frappe.has_permission("BOM", "read", doc=doc):
			raise frappe.PermissionError
		lines = []
		for row in doc.items:
			explodes = row.bom_no and (row.get("is_phantom_item") or not row.get("do_not_explode"))
			lines.append(
				domain.BomLine(row.item_code, float(row.stock_qty or 0), row.bom_no if explodes else None)
			)
			source = row.source_warehouse or doc.get("default_source_warehouse")
			if source:
				sources.setdefault(row.item_code, source)
			if explodes:
				pending.append((row.bom_no, depth + 1))
		boms[name] = domain.Bom(name, float(doc.quantity or 1), tuple(lines))
	return boms, sources


def _items(codes: list[str], company: str) -> dict[str, dict[str, Any]]:
	rows = frappe.get_list(
		"Item",
		filters={"name": ["in", codes]},
		fields=[
			"name",
			"item_name",
			"stock_uom",
			"item_defaults.company as default_company",
			"item_defaults.default_warehouse as default_warehouse",
		],
		limit=len(codes) * 4,
	)
	items: dict[str, dict[str, Any]] = {}
	for row in rows:
		entry = items.setdefault(row["name"], {**row, "default_warehouse": None})
		if row.get("default_company") == company and row.get("default_warehouse"):
			entry["default_warehouse"] = row["default_warehouse"]
	return items


def _stock(codes: list[str], warehouses: dict[str, str | None]) -> tuple[dict[str, float], dict[str, float]]:
	"""On hand where each item is drawn from, and on hand everywhere else."""
	bins = frappe.get_list(
		"Bin",
		filters={"item_code": ["in", codes]},
		fields=["item_code", "warehouse", "actual_qty"],
		limit=len(codes) * 50,
	)
	counted = dict.fromkeys(codes, 0.0)
	elsewhere = dict.fromkeys(codes, 0.0)
	for row in bins:
		source = warehouses.get(row["item_code"])
		if source is None or row["warehouse"] == source:
			counted[row["item_code"]] += float(row["actual_qty"] or 0)
		else:
			elsewhere[row["item_code"]] += float(row["actual_qty"] or 0)
	return counted, elsewhere


def open_order_lines(codes: list[str], fields: list[str] | None = None) -> list[dict[str, Any]]:
	"""Lines of submitted purchase orders still to be received, for these items."""
	return frappe.get_list(
		"Purchase Order",
		filters=[
			["docstatus", "=", 1],
			["status", "in", list(OPEN_PO_STATUSES)],
			["Purchase Order Item", "item_code", "in", codes],
		],
		fields=[
			"name",
			"supplier",
			"status",
			"items.item_code as item_code",
			"items.qty as qty",
			"items.received_qty as received_qty",
			"items.conversion_factor as conversion_factor",
			"items.schedule_date as schedule_date",
			"items.expected_delivery_date as expected_delivery_date",
			*(fields or []),
		],
		order_by="name asc",
		limit=500,
	)


def on_order(lines: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
	"""Per item: stock quantity still to come, the earliest date it is expected, and the orders."""
	result: dict[str, dict[str, Any]] = {}
	for line in lines:
		outstanding = domain.outstanding_qty(line["qty"], line["received_qty"])
		if not outstanding:
			continue
		entry = result.setdefault(line["item_code"], {"qty": 0.0, "next_due": None, "orders": []})
		entry["qty"] += outstanding * float(line.get("conversion_factor") or 1)
		expected = domain.as_date(line.get("expected_delivery_date") or line.get("schedule_date"))
		if expected and (entry["next_due"] is None or expected < entry["next_due"]):
			entry["next_due"] = expected
		if line["name"] not in entry["orders"]:
			entry["orders"].append(line["name"])
	return result


def check_bom_shortage(tool_input: CheckBomShortageInput, ctx: ToolContext) -> ToolResult:
	with expected_failures(_("bills of materials")):
		require("BOM", "Item", "Bin")
		bom_row, product = _find_bom(tool_input.item.strip())
		boms, sources = _load_boms(bom_row["name"])
		codes = list(dict.fromkeys([product, *(line.item for bom in boms.values() for line in bom.lines)]))
		items = _items(codes, ctx.user.company)
		warehouses = {
			code: sources.get(code) or (items.get(code) or {}).get("default_warehouse") for code in codes
		}
		counted, elsewhere = _stock(codes, warehouses)
		left_out = []
		orders: dict[str, dict[str, Any]] = {}
		order_status: dict[str, str] = {}
		if may_read("Purchase Order"):
			lines = open_order_lines(codes)
			orders = on_order(lines)
			order_status = {line["name"]: line["status"] for line in lines}
		else:
			left_out.append("open purchase orders (Purchase Order)")
		work_orders = []
		if may_read("Work Order"):
			work_orders = frappe.get_list(
				"Work Order",
				filters=[
					["production_item", "=", product],
					["docstatus", "=", 1],
					["status", "not in", list(CLOSED_WORK_ORDERS)],
				],
				fields=["name", "qty", "produced_qty", "status", "project"],
				order_by="planned_start_date asc",
				limit=10,
			)
		else:
			left_out.append("open work orders (Work Order)")

	units = tool_input.quantity
	try:
		needs = domain.explode(bom_row["name"], units, boms, counted)
		buildable = domain.max_buildable(bom_row["name"], boms, counted)
		limiting = domain.limiting_items(bom_row["name"], buildable, boms, counted)
	except domain.BomCycleError as error:
		raise ToolError(
			f"The BOM {bom_row['name']} cannot be exploded: {error}. Tell the user to check it in ERPNext.",
			summary=_("Could not check {0}: its BOM nests too deep").format(product),
		) from error

	components = []
	short_items = []
	for code in needs.order:
		short = needs.short(code, counted)
		item = items.get(code, {})
		row: dict[str, Any] = {
			"name": item.get("item_name") or code,
			"item": code,
			"unit": item.get("stock_uom"),
			"need": domain.qty(needs.need[code]),
			"on_hand": domain.qty(counted.get(code)),
			"short": domain.qty(short),
		}
		if needs.make.get(code):
			row["to_make"] = domain.qty(needs.make[code])
		if short:
			short_items.append(code)
			if elsewhere.get(code, 0) > domain.TOLERANCE:
				row["on_hand_elsewhere"] = domain.qty(elsewhere[code])
		if code in orders:
			row["on_order"] = domain.qty(orders[code]["qty"])
			if orders[code]["next_due"]:
				row["next_due"] = orders[code]["next_due"].isoformat()
		components.append(row)

	product_item = items.get(product, {})
	quantity = domain.qty(units)
	names = {row["item"]: f"{row['name']} ({row['item']})" for row in components}
	content: dict[str, Any] = {
		"verdict": domain.verdict(len(short_items), len(components)),
		"can_build": not short_items,
		"buildable_now": buildable,
	}
	if short_items:
		content["display"] = domain.display(
			["Component", "Need", "On hand", "Short"],
			[
				[
					names[row["item"]],
					domain.show_qty(row["need"], row["unit"]),
					domain.show_qty(row["on_hand"], row["unit"]),
					domain.show_qty(row["short"], row["unit"]),
				]
				for row in components
				if row["short"]
			],
		)
	facts = []
	if limiting:
		facts.append(
			f"{buildable} could be built from stock now; {names.get(limiting[0], limiting[0])} runs out first."
		)
	if short_items and "open purchase orders (Purchase Order)" not in left_out:
		coming = [
			f"{names[code]}: {domain.show_qty(orders[code]['qty'], items.get(code, {}).get('stock_uom'))} on order"
			+ (
				f", due {domain.show_date(orders[code]['next_due'], site_today(ctx.now))}"
				if orders[code]["next_due"]
				else ""
			)
			for code in short_items
			if code in orders
		]
		facts += coming or ["Nothing is on order for the short components."]
	for row in work_orders:
		facts.append(
			f"Work order {row['name']} for {domain.show_qty(row['qty'], product_item.get('stock_uom'))} {product} is "
			f"already open ({row['status']}"
			+ (f", project {row['project']}" if row.get("project") else "")
			+ "). On hand is not reduced by what it reserves, so a build on top of it would be short of more."
		)
	if facts:
		content["key_facts"] = facts
	content.update(
		{
			"item": product,
			"name": product_item.get("item_name") or product,
			"quantity": quantity,
			"bom": bom_row["name"],
			"components": components[:MAX_ROWS],
		}
	)
	if len(components) > MAX_ROWS:
		content["note"] = f"Only the first {MAX_ROWS} of {len(components)} components are shown."
	counted_in = sorted({warehouses[code] for code in needs.order if warehouses.get(code)})
	if any(not warehouses.get(code) for code in needs.order):
		counted_in.append("every warehouse, for items with no default warehouse")
	content["stock_counted_in"] = counted_in
	if left_out:
		content["left_out"] = left_out_note(left_out)

	# What the answer is about, most useful first: orders that cover a shortage, then open work orders.
	refs: list[DocRef] = []
	covering = sorted({name for code in short_items for name in orders.get(code, {}).get("orders", [])})
	refs += [doc_ref("Purchase Order", {"name": name, "status": order_status.get(name)}) for name in covering]
	refs += [doc_ref("Work Order", row) for row in work_orders]
	refs.append(doc_ref("BOM", bom_row))
	summary = _("{0} {1}: can build").format(display_value(quantity), product)
	if short_items:
		summary = _("{0} {1}: short of {2} of {3} components").format(
			display_value(quantity), product, len(short_items), len(components)
		)
	return ToolResult(
		content=content,
		summary=summary,
		trace=Trace(
			doctype="Bin",
			report=None,
			filters=(
				render_condition(_("BOM"), "=", bom_row["name"]),
				render_condition(_("Quantity"), "=", quantity),
			),
			row_count=min(len(components), MAX_ROWS),
			total_count=len(components),
			list_route=list_route("Bin", [("item_code", "in", short_items or codes[1:])]),
		),
		refs=tuple(refs[: domain.MAX_REFS]),
	)
