"""check_bom_shortage: can stock build a quantity of a made item, and what is short.

Where stock counts. As ERPNext's `WorkOrder.set_required_items` chooses: the BOM line's source
warehouse, else the BOM's default source warehouse, else the item's default warehouse for the company.
An item with none of these is counted in every warehouse. Stock in other warehouses (site stores, say)
is not counted; for short components the result says how much is there.

What is available. On hand less every reservation in that warehouse (sales orders, work orders,
subcontracting, production plans) except what this item's own open work orders hold, since the build
being asked about may be one of them. The result names the item's own open work orders and the other
work orders that hold the stock.

Multi-level. A component with its own BOM is taken from stock first and only the shortfall is built,
its components exploding in turn; phantom items always explode and `do_not_explode` lines never do.

Built from BOM, Item and Bin, which the user must be able to read. Open purchase orders, work orders
and warehouse names are supplementary: left out, and named in `left_out` with the reason, when they
cannot be read.
"""

from typing import Any

import frappe
from frappe import _

from foreman.agent.tooling import DocRef, ToolContext, ToolError, ToolResult, Trace
from foreman.tools import domain
from foreman.tools.base import (
	NO_PERMISSION,
	LeftOut,
	doc_ref,
	expected_failures,
	one_item,
	require,
	site_today,
)
from foreman.tools.inputs import CheckBomShortageInput
from foreman.tools.shaping import display_value, list_route, render_condition

OPEN_PO_STATUSES = ("To Receive and Bill", "To Receive")
CLOSED_WORK_ORDERS = ("Completed", "Stopped", "Closed", "Cancelled")
BIN_FIELDS = ["item_code", "warehouse", "actual_qty", *domain.PROJECTED_DEDUCTIONS]
MAX_FACTS = 8


def find_bom(text: str) -> tuple[dict[str, Any], str]:
	"""The BOM to build from and the item it makes: a submitted, active BOM by ID, or the item's
	default one."""
	fields = ["name", "item", "is_active", "is_default", "docstatus"]
	exact = frappe.get_list("BOM", filters={"name": text}, fields=fields, limit=1)
	if exact:
		if exact[0]["docstatus"] != 1 or not exact[0]["is_active"]:
			raise ToolError(
				f"The BOM {text} is not submitted and active, so nothing can be built from it. Call again "
				"with the item code to use its default BOM.",
				summary=_("Could not check {0}: the BOM is not active").format(text),
			)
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


def explodes(row: Any) -> bool:
	"""Whether a BOM line is built from its own BOM: phantoms always, `do_not_explode` lines never."""
	if not row.get("bom_no"):
		return False
	return bool(row.get("is_phantom_item")) or not row.get("do_not_explode")


def load_boms(top: str) -> tuple[dict[str, domain.Bom], dict[str, str]]:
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
			sub = row.bom_no if explodes(row) else None
			lines.append(domain.BomLine(row.item_code, float(row.stock_qty or 0), sub))
			source = row.source_warehouse or doc.get("default_source_warehouse")
			if source:
				sources.setdefault(row.item_code, source)
			if sub:
				pending.append((sub, depth + 1))
		boms[name] = domain.Bom(name, float(doc.quantity or 1), tuple(lines))
	return boms, sources


def item_details(codes: list[str], company: str) -> dict[str, dict[str, Any]]:
	"""Name, stock unit and default warehouse for the company, by item code."""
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


def open_order_lines(codes: list[str]) -> list[dict[str, Any]]:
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
		],
		order_by="name asc",
		limit=len(codes) * 50,
	)


def open_work_order_lines(codes: list[str]) -> list[dict[str, Any]]:
	"""Required items of open work orders that use any of these items."""
	return frappe.get_list(
		"Work Order",
		filters=[
			["docstatus", "=", 1],
			["status", "not in", list(CLOSED_WORK_ORDERS)],
			["Work Order Item", "item_code", "in", codes],
		],
		fields=[
			"name",
			"production_item",
			"qty",
			"status",
			"project",
			"skip_transfer",
			"required_items.item_code as item_code",
			"required_items.source_warehouse as source_warehouse",
			"required_items.required_qty as required_qty",
			"required_items.transferred_qty as transferred_qty",
			"required_items.consumed_qty as consumed_qty",
			"required_items.subcontracted_qty as subcontracted_qty",
		],
		order_by="planned_start_date asc",
		limit=len(codes) * 50,
	)


def held(line: dict[str, Any]) -> float:
	return domain.work_order_reserved(
		required=float(line["required_qty"] or 0),
		transferred=float(line["transferred_qty"] or 0),
		consumed=float(line["consumed_qty"] or 0),
		subcontracted=float(line.get("subcontracted_qty") or 0),
		skip_transfer=bool(line["skip_transfer"]),
	)


def check_bom_shortage(tool_input: CheckBomShortageInput, ctx: ToolContext) -> ToolResult:
	today = site_today(ctx.now)
	left_out = LeftOut()
	with expected_failures(_("bills of materials")):
		require("BOM", "Item", "Bin")
		bom_row, product = find_bom(tool_input.item.strip())
		boms, sources = load_boms(bom_row["name"])
		components = list(dict.fromkeys(line.item for bom in boms.values() for line in bom.lines))
		codes = [product, *[code for code in components if code != product]]
		items = item_details(codes, ctx.user.company)
		unit = items.get(product, {}).get("stock_uom")
		# A unit's whole-number rule is a unit definition, not business data.
		if unit and frappe.get_cached_value("UOM", unit, "must_be_whole_number"):
			if not float(tool_input.quantity).is_integer():
				raise ToolError(
					f"{product} is counted in whole units ({unit}). Call again with a whole quantity.",
					summary=_("Could not check {0}: the quantity must be whole").format(product),
				)
		warehouses = {
			code: sources.get(code) or (items.get(code) or {}).get("default_warehouse") for code in components
		}
		counted = sorted({warehouse for warehouse in warehouses.values() if warehouse})
		hidden: set[str] = set()
		see_warehouses = left_out.readable("Warehouse", "the warehouses stock was counted in")
		if see_warehouses and counted:
			visible = set(
				frappe.get_list(
					"Warehouse", filters={"name": ["in", counted]}, pluck="name", limit=len(counted)
				)
			)
			hidden = set(counted) - visible
			for warehouse in sorted(hidden):
				left_out.add(f"stock in {warehouse}", "Warehouse", NO_PERMISSION)
		bins = [
			row
			for row in frappe.get_list(
				"Bin",
				filters={"item_code": ["in", components]},
				fields=BIN_FIELDS,
				limit=len(components) * 50,
			)
			if row["warehouse"] not in hidden
		]
		orders: dict[str, dict[str, Any]] = {}
		order_status: dict[str, str] = {}
		see_orders = left_out.readable("Purchase Order", "open purchase orders")
		if see_orders:
			lines = open_order_lines(components)
			orders = domain.on_order_by_item(lines)
			order_status = {line["name"]: line["status"] for line in lines}
		work_lines: list[dict[str, Any]] = []
		see_work = left_out.readable("Work Order", "which reservations belong to open work orders")
		if see_work:
			work_lines = open_work_order_lines(components)

	own_reserved: dict[tuple[str, str], float] = {}
	others: dict[str, dict[str, Any]] = {}
	own: dict[str, dict[str, Any]] = {}
	for line in work_lines:
		amount = held(line)
		target = own if line["production_item"] == product else others
		entry = target.setdefault(line["name"], {**line, "holds": {}})
		if amount > domain.TOLERANCE:
			entry["holds"][line["item_code"]] = entry["holds"].get(line["item_code"], 0.0) + amount
			if line["production_item"] == product:
				key = (line["item_code"], line["source_warehouse"])
				own_reserved[key] = own_reserved.get(key, 0.0) + amount
	free, held_by_others, elsewhere = domain.available_stock(bins, warehouses, own_reserved)

	units = tool_input.quantity
	try:
		needs = domain.explode(bom_row["name"], units, boms, free)
		buildable = domain.max_buildable(bom_row["name"], boms, free)
		limiting = domain.limiting_items(bom_row["name"], buildable, boms, free)
	except domain.BomCycleError as error:
		raise ToolError(
			f"The BOM {bom_row['name']} cannot be exploded: {error}. Tell the user to check it in ERPNext.",
			summary=_("Could not check {0}: its BOM nests too deep").format(product),
		) from error

	def label(code: str) -> str:
		return f"{items.get(code, {}).get('item_name') or code} ({code})"

	def amount(code: str, value: float) -> str:
		return domain.show_qty(value, items.get(code, {}).get("stock_uom"))

	short = {code: needs.short(code, free) for code in needs.order}
	short_items = [code for code in needs.order if short[code]]
	quantity = domain.qty(units)
	verdict = domain.verdict(len(short_items), len(needs.order))
	content: dict[str, Any] = {"verdict": verdict, "can_build": not short_items, "buildable_now": buildable}
	if short_items:
		content["display"] = domain.display(
			["Component", "Need", "Available", "Short"],
			[
				[
					label(code),
					amount(code, needs.need[code]),
					amount(code, free.get(code, 0)),
					amount(code, short[code]),
				]
				for code in short_items
			],
		)

	facts = [f"{display_value(quantity)} {product}: {verdict}."]
	if limiting:
		facts.append(
			f"{buildable} could be built from available stock now; {label(limiting[0])} runs out first."
		)
	if short_items and see_orders:
		coming = [
			f"{label(code)}: {amount(code, orders[code]['qty'])} on order"
			+ (
				f", due {domain.show_date(orders[code]['next_due'], today)}"
				if orders[code]["next_due"]
				else ""
			)
			+ "."
			for code in short_items
			if code in orders
		]
		facts += coming or ["Nothing is on order for the short components."]
	for work in own.values():
		facts.append(
			f"Work order {work['name']} for {domain.show_qty(work['qty'], unit)} {product} is already open "
			f"({work['status']}" + (f", project {work['project']}" if work.get("project") else "") + "). "
			"Its reservations are counted as available, since this build may be that order; a build on top "
			"of it would be short of more."
		)
	for work in others.values():
		holds = [code for code in components if work["holds"].get(code)]
		if holds:
			listed = ", ".join(f"{amount(code, work['holds'][code])} of {code}" for code in holds[:3])
			more = f" and {len(holds) - 3} more" if len(holds) > 3 else ""
			facts.append(
				f"Work order {work['name']} ({domain.show_qty(work['qty'], None)} {work['production_item']}, "
				f"{work['status']}) holds {listed}{more}; that stock is not available."
			)
	if not see_work and any(held_by_others.get(code, 0) > domain.TOLERANCE for code in short_items):
		facts.append(
			"Available stock is on hand less every reservation, including any for this item's own work orders."
		)
	for code in short_items:
		if elsewhere.get(code, 0) > domain.TOLERANCE:
			facts.append(
				f"{amount(code, elsewhere[code])} more {label(code)} is in other warehouses and not counted."
			)
	content["key_facts"] = facts[:MAX_FACTS]
	content.update(
		{
			"item": product,
			"quantity": quantity,
			"bom": bom_row["name"],
			"short": [
				{
					"item": code,
					"short": domain.qty(short[code]),
					"unit": domain.unit_word(items.get(code, {}).get("stock_uom")),
				}
				for code in short_items
			],
		}
	)
	if see_warehouses:
		content["stock_counted_in"] = [warehouse for warehouse in counted if warehouse not in hidden] + (
			["every warehouse, for items with no default warehouse"]
			if any(not warehouse for warehouse in warehouses.values())
			else []
		)
	if note := left_out.note():
		content["left_out"] = note

	# What the answer is about, most useful first: orders covering a shortage, then work orders.
	covering = sorted({name for code in short_items for name in orders.get(code, {}).get("orders", [])})
	refs: list[DocRef] = [
		doc_ref("Purchase Order", {"name": name, "status": order_status.get(name)}) for name in covering
	]
	refs += [doc_ref("Work Order", work) for work in own.values()]
	refs += [doc_ref("Work Order", work) for work in others.values() if work["holds"]]
	refs.append(doc_ref("BOM", bom_row))
	summary = _("{0} {1}: can build").format(display_value(quantity), product)
	if short_items:
		summary = _("{0} {1}: short of {2} of {3} components").format(
			display_value(quantity), product, len(short_items), len(needs.order)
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
			row_count=len(short_items),
			total_count=len(needs.order),
			list_route=list_route("Bin", [("item_code", "in", short_items or components)]),
		),
		refs=tuple(refs[: domain.MAX_REFS]),
	)
