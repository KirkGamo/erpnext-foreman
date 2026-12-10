"""Purchasing tools: orders due, reorder status and purchase price history.

- get_purchase_orders_due is built from Purchase Order. One row per order line still to be received,
  so each row has one item and one quantity; the expected date is the line's expected delivery date,
  else its required-by date. Quantities are outstanding in the line's own unit.
- get_reorder_status is built from Item and Bin and follows ERPNext's automatic reorder
  (`erpnext.stock.reorder_item`): a rule is due when projected quantity in its warehouse, or summed over
  its warehouse group, is at or below the level. Each reason is written from the Bin's own fields.
  Expected dates of open orders (Purchase Order) and warehouse groups (Warehouse) are supplementary.
- get_purchase_price_history is built from Purchase Order and Item. One price per order: the
  quantity-weighted rate per stock unit in the company currency, so an item on two lines of one order
  and orders in other units still compare. Current price list rates are supplementary (Item Price).

Supplementary parts that cannot be read are left out and named in `left_out` with the reason; a
missing core record type refuses the whole call.
"""

from datetime import date, timedelta
from typing import Any

import frappe
from frappe import _

from foreman.agent.tooling import ToolContext, ToolError, ToolResult, Trace
from foreman.tools import domain
from foreman.tools.base import (
	CANDIDATES,
	ItemHints,
	LeftOut,
	doc_ref,
	expected_failures,
	find_record,
	match_items,
	one_item,
	require,
	site_today,
)
from foreman.tools.inputs import PurchaseOrdersDueInput, PurchasePriceHistoryInput, ReorderStatusInput
from foreman.tools.manufacturing import OPEN_PO_STATUSES, open_order_lines
from foreman.tools.shaping import list_route, render_condition

LINE_LIMIT = 500
RULE_LIMIT = 500
MAX_FACTS = 8
LINE_FIELDS = [
	"name",
	"supplier",
	"status",
	"items.item_code as item_code",
	"items.item_name as item_name",
	"items.qty as qty",
	"items.received_qty as received_qty",
	"items.uom as uom",
	"items.schedule_date as schedule_date",
	"items.expected_delivery_date as expected_delivery_date",
]


def find_supplier(text: str | None) -> str | None:
	if not text:
		return None
	require("Supplier")
	return find_record("Supplier", text.strip())["name"]


def get_purchase_orders_due(tool_input: PurchaseOrdersDueInput, ctx: ToolContext) -> ToolResult:
	today = site_today(ctx.now)
	until = (
		today - timedelta(days=1)
		if tool_input.only_overdue
		else today + timedelta(days=tool_input.days_ahead)
	)
	filters: list[list[Any]] = [["docstatus", "=", 1], ["status", "in", list(OPEN_PO_STATUSES)]]
	conditions = [render_condition(_("Status"), "in", list(OPEN_PO_STATUSES))]
	route: list[tuple[str, str, Any]] = [("docstatus", "=", 1), ("status", "in", list(OPEN_PO_STATUSES))]
	item = None
	with expected_failures(_("purchase orders")):
		require("Purchase Order")
		supplier = find_supplier(tool_input.supplier)
		if supplier:
			filters.append(["supplier", "=", supplier])
			conditions.append(render_condition(_("Supplier"), "=", supplier))
			route.append(("supplier", "=", supplier))
		if tool_input.item:
			require("Item")
			item = one_item(tool_input.item.strip(), ItemHints(page=ctx.page))["name"]
			filters.append(["Purchase Order Item", "item_code", "=", item])
			conditions.append(render_condition(_("Item"), "=", item))
		rows = frappe.get_list(
			"Purchase Order", filters=filters, fields=LINE_FIELDS, order_by="name asc", limit=LINE_LIMIT
		)
	conditions.append(render_condition(_("Expected by"), "<=", until.isoformat()))

	lines = []
	for row in rows:
		if item and row["item_code"] != item:
			continue
		outstanding = domain.outstanding_qty(row["qty"], row["received_qty"])
		expected = domain.as_date(row["expected_delivery_date"] or row["schedule_date"])
		if not outstanding or expected is None or expected > until:
			continue
		late = expected < today
		if late and not tool_input.include_overdue and not tool_input.only_overdue:
			continue
		lines.append({**row, "outstanding": outstanding, "expected": expected, "late": late})
	lines.sort(key=lambda line: (line["expected"], line["name"], line["item_code"]))
	orders: dict[str, dict[str, Any]] = {}
	for line in lines:
		entry = orders.setdefault(
			line["name"],
			{
				"order": line["name"],
				"supplier": line["supplier"],
				"lines": 0,
				"expected": line["expected"],
				"late": False,
			},
		)
		entry["lines"] += 1
		entry["late"] = entry["late"] or line["late"]
	late_orders = [entry for entry in orders.values() if entry["late"]]

	window = "already late" if tool_input.only_overdue else f"due by {domain.show_date(until, today)}"
	if not orders:
		facts = [f"No open purchase order line is {window}."]
	else:
		facts = [
			f"{domain.plural(len(orders), 'purchase order')} with {domain.plural(len(lines), 'line')} still to "
			f"receive {window}"
			+ ("" if tool_input.only_overdue else f", {len(late_orders)} of them late")
			+ "."
		]
	for entry in (late_orders if late_orders else list(orders.values()))[:4]:
		facts.append(
			f"{entry['order']} from {entry['supplier']}: {domain.plural(entry['lines'], 'line')}, expected "
			f"{domain.show_timing(entry['expected'], today)}."
		)
	if len(rows) == LINE_LIMIT:
		facts.append(f"Only the first {LINE_LIMIT} open order lines were read; there may be more.")
	content: dict[str, Any] = {"key_facts": facts}
	if lines:
		content["display"] = domain.display(
			["Supplier", "Item", "Qty", "Expected"],
			[
				[
					f"{line['supplier']} ({line['name']})",
					line["item_name"] or line["item_code"],
					domain.show_qty(line["outstanding"], line["uom"]),
					domain.show_timing(line["expected"], today),
				]
				for line in lines
			],
		)
	content["orders"] = [
		{"order": entry["order"], "supplier": entry["supplier"]}
		for entry in list(orders.values())[: domain.DISPLAY_ROWS]
	]
	status = {row["name"]: row["status"] for row in rows}
	# Late orders first, then the soonest due.
	about = late_orders + [entry for entry in orders.values() if not entry["late"]]
	return ToolResult(
		content=content,
		summary=(
			_("Found {0} already late").format(domain.plural(len(orders), "purchase order"))
			if tool_input.only_overdue
			else _("Found {0} {1}, {2} late").format(
				domain.plural(len(orders), "purchase order"), window, len(late_orders)
			)
		),
		trace=Trace(
			doctype="Purchase Order",
			report=None,
			filters=tuple(conditions),
			row_count=len(lines),
			total_count=len(lines),
			list_route=list_route("Purchase Order", route),
		),
		refs=tuple(
			doc_ref("Purchase Order", {"name": entry["order"], "status": status.get(entry["order"])})
			for entry in about[: domain.MAX_REFS]
		),
	)


def item_codes(text: str | None) -> list[str] | None:
	if not text:
		return None
	rows = match_items(text.strip())
	if not rows:
		raise ToolError(
			f"No item has a code or name containing {text!r}. Leave item empty to check every item.",
			summary=_("Could not find item {0}").format(text),
		)
	return [row["name"] for row in rows]


def default_suppliers(codes: list[str], company: str) -> dict[str, str]:
	rows = frappe.get_list(
		"Item",
		filters={"name": ["in", codes]},
		fields=["name", "item_defaults.company as company", "item_defaults.default_supplier as supplier"],
		limit=len(codes) * 4,
	)
	return {
		row["name"]: row["supplier"] for row in rows if row.get("company") == company and row.get("supplier")
	}


def group_members(groups: list[str]) -> dict[str, set[str]]:
	"""The warehouses inside each warehouse group, the group itself included, by its nested set."""
	members: dict[str, set[str]] = {}
	for group in frappe.get_list(
		"Warehouse", filters={"name": ["in", groups]}, fields=["name", "lft", "rgt"], limit=len(groups)
	):
		inside = frappe.get_list(
			"Warehouse",
			filters=[["lft", ">=", group["lft"]], ["rgt", "<=", group["rgt"]]],
			pluck="name",
			limit=500,
		)
		members[group["name"]] = {group["name"], *inside}
	return members


def get_reorder_status(tool_input: ReorderStatusInput, ctx: ToolContext) -> ToolResult:
	today = site_today(ctx.now)
	conditions = []
	left_out = LeftOut()
	with expected_failures(_("reorder levels")):
		require("Item", "Bin")
		filters: list[list[Any]] = [
			["disabled", "=", 0],
			["is_stock_item", "=", 1],
			["Item Reorder", "warehouse", "is", "set"],
		]
		codes = item_codes(tool_input.item)
		if codes:
			filters.append(["name", "in", codes])
			conditions.append(render_condition(_("Item"), "in", codes))
		if tool_input.item_group:
			group = tool_input.item_group.strip()
			filters.append(["item_group", "like", f"%{group.removesuffix('s')}%"])
			conditions.append(render_condition(_("Item Group"), "like", group))
		rules = frappe.get_list(
			"Item",
			filters=filters,
			fields=[
				"name",
				"item_name",
				"stock_uom",
				"reorder_levels.warehouse as warehouse",
				"reorder_levels.warehouse_group as warehouse_group",
				"reorder_levels.warehouse_reorder_level as level",
				"reorder_levels.warehouse_reorder_qty as reorder_qty",
			],
			order_by="name asc",
			limit=RULE_LIMIT,
		)
		rules = [rule for rule in rules if rule.get("warehouse")]
		items = list(dict.fromkeys(rule["name"] for rule in rules))
		bins = (
			frappe.get_list(
				"Bin",
				filters={"item_code": ["in", items]},
				fields=[
					"item_code",
					"warehouse",
					*domain.PROJECTED_ADDITIONS,
					*domain.PROJECTED_DEDUCTIONS,
					"projected_qty",
				],
				limit=len(items) * 50,
			)
			if items
			else []
		)
		groups = sorted({rule["warehouse_group"] for rule in rules if rule.get("warehouse_group")})
		members: dict[str, set[str]] = {}
		if groups and left_out.readable(
			"Warehouse", "warehouse groups, so those rules use their own warehouse"
		):
			members = group_members(groups)
		on_order: dict[str, dict[str, Any]] = {}
		if items and left_out.readable("Purchase Order", "when open purchase orders are expected"):
			on_order = domain.on_order_by_item(open_order_lines(items))
		suppliers = default_suppliers(items, ctx.user.company) if items else {}

	due = []
	for rule in rules:
		where = members.get(rule.get("warehouse_group") or "", {rule["warehouse"]})
		quantities = domain.sum_bins(
			row for row in bins if row["item_code"] == rule["name"] and row["warehouse"] in where
		)
		level = float(rule["level"] or 0)
		state = domain.reorder_state(
			level, float(rule["reorder_qty"] or 0), quantities["actual_qty"], quantities["projected_qty"]
		)
		if not (state["reorder_now"] or state["on_hand_at_or_below_level"]):
			continue
		label = f"{rule['item_name']} ({rule['name']})"
		fact = domain.reorder_fact(
			label=label,
			unit=rule["stock_uom"],
			quantities=quantities,
			level=level,
			state=state,
			supplier=suppliers.get(rule["name"]),
		)
		coming = on_order.get(rule["name"], {})
		if quantities["ordered_qty"] > domain.TOLERANCE and coming.get("next_due"):
			fact += f" The next order is due {domain.show_timing(coming['next_due'], today)}."
		if len([r for r in rules if r["name"] == rule["name"]]) > 1:
			fact = fact.replace(
				f"{label}:", f"{label} in {rule.get('warehouse_group') or rule['warehouse']}:", 1
			)
		due.append({"rule": rule, "state": state, "quantities": quantities, "fact": fact, "label": label})
	# Items already at or below their level on the shelf come first; then those only projected below it.
	due.sort(
		key=lambda entry: (
			not entry["state"]["on_hand_at_or_below_level"],
			not entry["state"]["reorder_now"],
			entry["rule"]["name"],
		)
	)

	def suggestion(entry: dict[str, Any]) -> str:
		if not entry["state"]["reorder_now"]:
			return "None: enough on order"
		text = domain.show_qty(entry["state"]["suggested_order_qty"], entry["rule"]["stock_uom"])
		supplier = suppliers.get(entry["rule"]["name"])
		return f"{text} from {supplier}" if supplier else text

	facts = [
		f"{domain.plural(len(due), 'item')} of {domain.plural(len(rules), 'reorder level')} checked "
		+ ("need ordering." if len(due) != 1 else "needs ordering.")
	]
	facts += [entry["fact"] for entry in due[: MAX_FACTS - 1]]
	if len(due) > MAX_FACTS - 1:
		facts[-1:] = [facts[-1], f"{len(due) - (MAX_FACTS - 1)} more are in the table."]
	content: dict[str, Any] = {"key_facts": facts[:MAX_FACTS]}
	if due:
		content["display"] = domain.display(
			["Item", "On hand", "Why", "Suggested order"],
			[
				[
					entry["label"],
					domain.show_qty(entry["quantities"]["actual_qty"], entry["rule"]["stock_uom"]),
					domain.reorder_why(
						unit=entry["rule"]["stock_uom"],
						quantities=entry["quantities"],
						level=float(entry["rule"]["level"] or 0),
						state=entry["state"],
					),
					suggestion(entry),
				]
				for entry in due
			],
		)
	content["items"] = [
		{
			"item": entry["rule"]["name"],
			"name": entry["rule"]["item_name"],
			"suggested_qty": entry["state"]["suggested_order_qty"],
			"supplier": suppliers.get(entry["rule"]["name"]),
		}
		for entry in due[: domain.DISPLAY_ROWS]
	]
	if len(rules) == RULE_LIMIT:
		content["not_checked"] = (
			f"Only the first {RULE_LIMIT} reorder levels were checked; name an item or group."
		)
	if note := left_out.note():
		content["left_out"] = note
	shown = list(dict.fromkeys(entry["rule"]["name"] for entry in due))
	return ToolResult(
		content=content,
		summary=_("Checked {0}: {1} due").format(domain.plural(len(rules), "reorder level"), len(due)),
		trace=Trace(
			doctype="Bin",
			report=None,
			filters=tuple(conditions),
			row_count=len(due),
			total_count=len(rules),
			list_route=list_route("Bin", [("item_code", "in", shown)])
			if shown
			else list_route("Item", [("item_code", "in", items)] if items else []),
		),
		refs=tuple(
			doc_ref("Item", {"name": entry["rule"]["name"], "item_name": entry["rule"]["item_name"]})
			for entry in {entry["rule"]["name"]: entry for entry in due}.values()
		)[: domain.MAX_REFS],
	)


def order_lines(code: str, supplier: str | None, orders: int) -> list[dict[str, Any]]:
	"""Lines of submitted purchase orders for one item, newest orders first, enough for `orders`
	orders even when the item appears on several lines of one."""
	filters: list[list[Any]] = [["docstatus", "=", 1], ["Purchase Order Item", "item_code", "=", code]]
	if supplier:
		filters.append(["supplier", "=", supplier])
	rows = frappe.get_list(
		"Purchase Order",
		filters=filters,
		fields=[
			"name",
			"supplier",
			"transaction_date",
			"status",
			"items.item_code as item_code",
			"items.qty as qty",
			"items.stock_qty as stock_qty",
			"items.conversion_factor as conversion_factor",
			"items.rate as rate",
			"items.base_amount as amount",
		],
		order_by="transaction_date desc, name desc",
		limit=orders * 10,
	)
	return [row for row in rows if row["item_code"] == code]


def current_prices(codes: list[str], today: date) -> dict[str, list[dict[str, Any]]]:
	rows = frappe.get_list(
		"Item Price",
		filters={"item_code": ["in", codes], "buying": 1},
		fields=["item_code", "price_list", "supplier", "price_list_rate", "valid_from", "valid_upto"],
		order_by="valid_from desc",
		limit=len(codes) * 20,
	)
	prices: dict[str, list[dict[str, Any]]] = {}
	for row in rows:
		start, end = domain.as_date(row["valid_from"]), domain.as_date(row["valid_upto"])
		if (start and start > today) or (end and end < today):
			continue
		prices.setdefault(row["item_code"], []).append(row)
	return prices


def get_purchase_price_history(tool_input: PurchasePriceHistoryInput, ctx: ToolContext) -> ToolResult:
	today = site_today(ctx.now)
	currency = ctx.user.currency
	conditions = []
	left_out = LeftOut()
	with expected_failures(_("purchase prices")):
		require("Purchase Order", "Item")
		items = match_items(tool_input.item.strip(), ItemHints(page=ctx.page))
		if not items:
			raise ToolError(
				f"No item has a code or name containing {tool_input.item!r}. Check it with the user.",
				summary=_("Could not find item {0}").format(tool_input.item),
			)
		if len(items) > CANDIDATES:
			raise ToolError(
				f"More than {CANDIDATES} items match {tool_input.item!r}. Ask the user which item, or use a "
				"more specific word.",
				summary=_("Found too many items matching {0}").format(tool_input.item),
			)
		supplier = find_supplier(tool_input.supplier)
		conditions.append(render_condition(_("Item"), "in", [row["name"] for row in items]))
		if supplier:
			conditions.append(render_condition(_("Supplier"), "=", supplier))
		# Several items share the row budget; each still gets its latest two orders to compare.
		per_item = tool_input.orders if len(items) == 1 else min(tool_input.orders, 3)
		lines = {row["name"]: order_lines(row["name"], supplier, per_item) for row in items}
		prices: dict[str, list[dict[str, Any]]] = {}
		see_prices = left_out.readable("Item Price", "current price list rates")
		if see_prices:
			prices = current_prices([row["name"] for row in items], today)

	results = []
	for item in items:
		history = domain.order_prices(lines[item["name"]], per_item)
		change = domain.price_change(history[1].rate, history[0].rate) if len(history) >= 2 else None
		results.append({"item": item, "history": history, "change": change})
	unit_of = {entry["item"]["name"]: entry["item"]["stock_uom"] for entry in results}

	def price(code: str, order: domain.OrderPrice) -> str:
		return (
			f"{domain.show_rate(order.rate, unit_of[code], currency)} ({domain.show_date(order.date, today)})"
		)

	facts = []
	for entry in sorted(
		results, key=lambda entry: (entry["change"] or {}).get("direction") not in ("up", "down")
	):
		code, history, change = entry["item"]["name"], entry["history"], entry["change"]
		label = f"{entry['item']['item_name']} ({code})"
		if change:
			facts.append(
				f"{label}: {domain.show_change(change, currency)} on the previous order, from "
				f"{price(code, history[1])} to {price(code, history[0])}."
			)
		elif history:
			facts.append(f"{label}: only one order, at {price(code, history[0])}; nothing to compare with.")
		else:
			facts.append(
				f"{label}: no submitted purchase order" + (f" from {supplier}." if supplier else ".")
			)
		# Price list rates matter for one item, or for an item whose price moved; for the rest they
		# would only crowd out other items' facts.
		if see_prices and (len(results) == 1 or (change and change["direction"] != "unchanged")):
			rows = prices.get(code, [])
			wanted = supplier or (history[0].supplier if history else None)
			listed = next((row for row in rows if wanted and row["supplier"] == wanted), None)
			standard = next((row for row in rows if not row["supplier"]), None)
			parts = []
			if listed:
				parts.append(
					f"{domain.show_rate(listed['price_list_rate'], unit_of[code], currency)} from {wanted}"
				)
			if standard:
				parts.append(
					f"{domain.show_rate(standard['price_list_rate'], unit_of[code], currency)} standard"
				)
			if parts:
				facts.append(f"{label} price list now: " + "; ".join(parts) + ".")
	content: dict[str, Any] = {"key_facts": facts[:MAX_FACTS]}
	if len(results) == 1:
		code = results[0]["item"]["name"]
		content["display"] = domain.display(
			["Date", "Supplier", "Qty", "Price"],
			[
				[
					domain.show_date(order.date, today),
					order.supplier,
					domain.show_qty(order.stock_qty, unit_of[code]),
					domain.show_rate(order.rate, unit_of[code], currency),
				]
				for order in results[0]["history"]
			],
		)
	else:
		rows = []
		for entry in sorted(
			results, key=lambda entry: (entry["change"] or {}).get("direction") in (None, "unchanged")
		):
			code, history, change = entry["item"]["name"], entry["history"], entry["change"]
			rows.append(
				[
					f"{entry['item']['item_name']} ({code})",
					price(code, history[1]) if len(history) > 1 else "",
					price(code, history[0]) if history else "",
					domain.show_change(change, currency)
					if change
					else ("Only one order" if history else "No orders"),
				]
			)
		content["display"] = domain.display(["Item", "Previous order", "Latest order", "Change"], rows)
	content["items"] = [
		{"item": entry["item"]["name"], "orders": [order.order for order in entry["history"]]}
		for entry in results
	]
	if supplier:
		content["supplier"] = supplier
	if note := left_out.note():
		content["left_out"] = note

	# The orders behind a price change first: the latest two of each item that moved.
	moved = sorted(results, key=lambda entry: (entry["change"] or {}).get("direction") not in ("up", "down"))
	order_names = list(dict.fromkeys(order.order for entry in moved for order in entry["history"][:2]))
	status = {row["name"]: row["status"] for rows in lines.values() for row in rows}
	first = results[0]
	if len(results) == 1 and first["change"]:
		summary = _("{0}: {1} on the previous order").format(
			first["item"]["name"], domain.show_change(first["change"], currency)
		)
	else:
		summary = _("Checked purchase prices for {0}").format(domain.plural(len(results), "item"))
	return ToolResult(
		content=content,
		summary=summary,
		trace=Trace(
			doctype="Purchase Order",
			report=None,
			filters=tuple(conditions),
			row_count=sum(len(entry["history"]) for entry in results),
			total_count=None,
			list_route=list_route(
				"Purchase Order",
				[("docstatus", "=", 1), *([("supplier", "=", supplier)] if supplier else [])],
			),
		),
		refs=tuple(
			doc_ref("Purchase Order", {"name": name, "status": status[name]})
			for name in order_names[: domain.MAX_REFS]
		),
	)
