"""Purchasing tools: orders due, reorder status and purchase price history.

- get_purchase_orders_due is built from Purchase Order. One row per order line still to be received,
  so each row has one item and one quantity; the expected date is the line's expected delivery date,
  else its required-by date. Quantities are outstanding in the line's own unit.
- get_reorder_status is built from Item and Bin and follows ERPNext's automatic reorder: a rule is due
  when projected quantity in its warehouse is at or below the level. Expected dates of open orders
  are supplementary (Purchase Order).
- get_purchase_price_history is built from Purchase Order and Item. Current price list rates are
  supplementary (Item Price).

Supplementary parts the user cannot read are left out and named in `left_out`; a missing core record
type refuses the whole call.
"""

from datetime import timedelta
from typing import Any

import frappe
from frappe import _

from foreman.agent.tooling import MAX_ROWS, ToolContext, ToolError, ToolResult, Trace
from foreman.tools import domain
from foreman.tools.base import (
	CANDIDATES,
	doc_ref,
	expected_failures,
	find_record,
	left_out_note,
	match_items,
	may_read,
	one_item,
	readable_fields,
	require,
	site_today,
)
from foreman.tools.inputs import PurchaseOrdersDueInput, PurchasePriceHistoryInput, ReorderStatusInput
from foreman.tools.manufacturing import OPEN_PO_STATUSES, on_order, open_order_lines
from foreman.tools.shaping import list_route, render_condition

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


def _supplier(text: str | None) -> str | None:
	if not text:
		return None
	require("Supplier")
	return find_record("Supplier", text.strip())["name"]


def get_purchase_orders_due(tool_input: PurchaseOrdersDueInput, ctx: ToolContext) -> ToolResult:
	today = site_today(ctx.now)
	until = today + timedelta(days=tool_input.days_ahead)
	filters: list[list[Any]] = [["docstatus", "=", 1], ["status", "in", list(OPEN_PO_STATUSES)]]
	conditions = [render_condition(_("Status"), "in", list(OPEN_PO_STATUSES))]
	route: list[tuple[str, str, Any]] = [("docstatus", "=", 1), ("status", "in", list(OPEN_PO_STATUSES))]
	item = None
	with expected_failures(_("purchase orders")):
		require("Purchase Order")
		supplier = _supplier(tool_input.supplier)
		if supplier:
			filters.append(["supplier", "=", supplier])
			conditions.append(render_condition(_("Supplier"), "=", supplier))
			route.append(("supplier", "=", supplier))
		if tool_input.item:
			require("Item")
			item = one_item(tool_input.item.strip())["name"]
			filters.append(["Purchase Order Item", "item_code", "=", item])
			conditions.append(render_condition(_("Item"), "=", item))
		rows = frappe.get_list(
			"Purchase Order", filters=filters, fields=LINE_FIELDS, order_by="name asc", limit=2000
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
		when = domain.timing(expected, today)
		if when["timing"] == "overdue" and not tool_input.include_overdue:
			continue
		lines.append(
			{
				"supplier": row["supplier"],
				"order": row["name"],
				"name": row["item_name"],
				"item": row["item_code"],
				"qty_outstanding": domain.qty(outstanding),
				"unit": row["uom"],
				"expected": expected.isoformat(),
				**when,
			}
		)
	lines.sort(key=lambda line: (line["expected"], line["order"], line["item"]))
	shown = lines[:MAX_ROWS]
	overdue = [line for line in lines if line["timing"] == "overdue"]
	orders = list(dict.fromkeys(line["order"] for line in lines))
	overdue_orders = list(dict.fromkeys(line["order"] for line in overdue))
	content: dict[str, Any] = {
		"today": today.isoformat(),
		"due_by": until.isoformat(),
		"includes_overdue": tool_input.include_overdue,
		"order_count": len(orders),
		"line_count": len(lines),
		"overdue_order_count": len(overdue_orders),
		"overdue_line_count": len(overdue),
		"lines": shown,
	}
	if lines:
		content["display"] = domain.display(
			["Supplier", "Item", "Qty", "Expected"],
			[
				[
					f"{line['supplier']} ({line['order']})",
					line["name"],
					domain.show_qty(line["qty_outstanding"], line["unit"]),
					_when(line, today),
				]
				for line in lines
			],
		)
	if len(lines) > len(shown):
		content["note"] = f"Only the first {len(shown)} of {len(lines)} lines are shown."
	if not lines:
		content["note"] = "No purchase order line is due in this window."
	status = {row["name"]: row["status"] for row in rows}
	return ToolResult(
		content=content,
		summary=_("Found {0} purchase orders due by {1}, {2} overdue").format(
			len(orders), until.isoformat(), len(overdue_orders)
		),
		trace=Trace(
			doctype="Purchase Order",
			report=None,
			filters=tuple(conditions),
			row_count=len(shown),
			total_count=len(lines),
			list_route=list_route("Purchase Order", route),
		),
		# Late orders first, then the soonest due.
		refs=tuple(
			doc_ref("Purchase Order", {"name": name, "status": status.get(name)})
			for name in orders[: domain.MAX_REFS]
		),
	)


def _when(line: dict[str, Any], today: Any) -> str:
	day = domain.show_date(line["expected"], today)
	if line["timing"] == "overdue":
		return f"{day} ({domain.show_days(line['days_overdue'])} late)"
	if line["timing"] == "due":
		return f"{day} (in {domain.show_days(line['days_until'])})"
	return f"{day} (today)" if line["timing"] == "due today" else day


def _item_codes(text: str | None) -> list[str] | None:
	if not text:
		return None
	rows = match_items(text.strip())
	if not rows:
		raise ToolError(
			f"No item has a code or name containing {text!r}. Leave item empty to check every item.",
			summary=_("Could not find item {0}").format(text),
		)
	return [row["name"] for row in rows]


def _defaults(codes: list[str], company: str) -> dict[str, str]:
	rows = frappe.get_list(
		"Item",
		filters={"name": ["in", codes]},
		fields=["name", "item_defaults.company as company", "item_defaults.default_supplier as supplier"],
		limit=len(codes) * 4,
	)
	return {
		row["name"]: row["supplier"] for row in rows if row.get("company") == company and row.get("supplier")
	}


def get_reorder_status(tool_input: ReorderStatusInput, ctx: ToolContext) -> ToolResult:
	conditions = []
	with expected_failures(_("reorder levels")):
		require("Item", "Bin")
		filters: list[list[Any]] = [["disabled", "=", 0], ["Item Reorder", "warehouse", "is", "set"]]
		codes = _item_codes(tool_input.item)
		if codes:
			filters.append(["name", "in", codes])
			conditions.append(render_condition(_("Item"), "in", codes))
		if tool_input.item_group:
			group = tool_input.item_group.strip()
			filters.append(["item_group", "like", f"%{group.removesuffix('s')}%"])
			conditions.append(render_condition(_("Item Group"), "like", group))
		rate_readable = "last_purchase_rate" in readable_fields("Item")
		rules = frappe.get_list(
			"Item",
			filters=filters,
			fields=[
				"name",
				"item_name",
				"stock_uom",
				*(["last_purchase_rate"] if rate_readable else []),
				"reorder_levels.warehouse as warehouse",
				"reorder_levels.warehouse_reorder_level as level",
				"reorder_levels.warehouse_reorder_qty as reorder_qty",
			],
			order_by="name asc",
			limit=2000,
		)
		items = list(dict.fromkeys(rule["name"] for rule in rules))
		bins = (
			frappe.get_list(
				"Bin",
				filters={"item_code": ["in", items]},
				fields=["item_code", "warehouse", "actual_qty", "projected_qty", "ordered_qty"],
				limit=len(items) * 50,
			)
			if items
			else []
		)
		left_out = []
		expected: dict[str, dict[str, Any]] = {}
		if items and may_read("Purchase Order"):
			expected = on_order(open_order_lines(items))
		elif items:
			left_out.append("expected dates of open purchase orders (Purchase Order)")
		suppliers = _defaults(items, ctx.user.company) if items else {}

	stock: dict[tuple[str, str], dict[str, Any]] = {(row["item_code"], row["warehouse"]): row for row in bins}
	totals: dict[str, float] = {}
	for row in bins:
		totals[row["item_code"]] = totals.get(row["item_code"], 0.0) + float(row["actual_qty"] or 0)
	due = []
	for rule in rules:
		if not rule.get("warehouse"):
			continue
		where = stock.get((rule["name"], rule["warehouse"]), {})
		on_hand = float(where.get("actual_qty") or 0)
		projected = float(where.get("projected_qty") or 0)
		level = float(rule["level"] or 0)
		state = domain.reorder_state(level, float(rule["reorder_qty"] or 0), on_hand, projected)
		if not (state["reorder_now"] or state["on_hand_at_or_below_level"]):
			continue
		entry: dict[str, Any] = {
			"name": rule["item_name"],
			"item": rule["name"],
			"unit": rule["stock_uom"],
			"warehouse": rule["warehouse"],
			"on_hand": domain.qty(on_hand),
			"reorder_level": domain.qty(level),
			"reorder_qty": domain.qty(rule["reorder_qty"]),
			"projected": domain.qty(projected),
			**state,
			"on_order": domain.qty(where.get("ordered_qty")),
		}
		elsewhere = totals.get(rule["name"], 0.0) - on_hand
		if elsewhere > domain.TOLERANCE:
			entry["on_hand_elsewhere"] = domain.qty(elsewhere)
		if expected.get(rule["name"], {}).get("next_due"):
			entry["next_due"] = expected[rule["name"]]["next_due"].isoformat()
		if suppliers.get(rule["name"]):
			entry["preferred_supplier"] = suppliers[rule["name"]]
		if rate_readable and rule.get("last_purchase_rate"):
			entry["last_purchase_rate"] = domain.rate(rule["last_purchase_rate"])
		due.append(entry)
	# Items already below their level on the shelf come first; then those only reserved below it.
	due.sort(
		key=lambda entry: (not entry["on_hand_at_or_below_level"], not entry["reorder_now"], entry["item"])
	)
	shown = due[:MAX_ROWS]
	rule_count = sum(1 for rule in rules if rule.get("warehouse"))
	content: dict[str, Any] = {
		"rules_checked": rule_count,
		"items_due": len(due),
		"key_facts": [
			f"{entry['name']} ({entry['item']}): {_why(entry)}" for entry in due[: domain.DISPLAY_ROWS]
		],
		"currency": ctx.user.currency,
		"items": shown,
	}
	if due:
		content["display"] = domain.display(
			["Item", "On hand", "Reorder level", "Suggested order"],
			[
				[
					f"{entry['name']} ({entry['item']})",
					domain.show_qty(entry["on_hand"], entry["unit"]),
					domain.show_qty(entry["reorder_level"], entry["unit"]),
					_suggestion(entry),
				]
				for entry in due
			],
		)
	if len(due) > len(shown):
		content["note"] = f"Only the first {len(shown)} of {len(due)} are shown."
	if not due:
		content["note"] = f"All {rule_count} reorder levels checked are above their level."
	if left_out:
		content["left_out"] = left_out_note(left_out)
	return ToolResult(
		content=content,
		summary=_("Checked {0} reorder levels: {1} at or below").format(rule_count, len(due)),
		trace=Trace(
			doctype="Bin",
			report=None,
			filters=tuple(conditions),
			row_count=len(shown),
			total_count=len(due),
			list_route=list_route("Bin", [("item_code", "in", [entry["item"] for entry in shown])])
			if shown
			else list_route("Item", [("item_code", "in", items)] if items else []),
		),
		refs=tuple(
			doc_ref("Item", {"name": code, "item_name": name})
			for code, name in list(dict.fromkeys((entry["item"], entry["name"]) for entry in shown))[
				: domain.MAX_REFS
			]
		),
	)


def _why(entry: dict[str, Any]) -> str:
	unit = entry["unit"]
	on_hand = domain.show_qty(entry["on_hand"], unit)
	level = domain.show_qty(entry["reorder_level"], unit)
	if entry["on_hand_at_or_below_level"]:
		return f"{on_hand} on hand is at or below the reorder level of {level}."
	projected = domain.show_qty(entry["projected"], unit)
	return (
		f"{on_hand} on hand is above the reorder level of {level}, but after what is reserved for work "
		f"orders and sales, and what is on order, {projected} is projected, so ERPNext would reorder."
	)


def _suggestion(entry: dict[str, Any]) -> str:
	if not entry["reorder_now"]:
		return "None: enough on order"
	text = domain.show_qty(entry["suggested_order_qty"], entry["unit"])
	return f"{text} from {entry['preferred_supplier']}" if entry.get("preferred_supplier") else text


def _history(code: str, supplier: str | None, count: int) -> list[dict[str, Any]]:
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
			"currency",
			"status",
			"items.item_code as item_code",
			"items.qty as qty",
			"items.uom as uom",
			"items.rate as rate",
			"items.conversion_factor as conversion_factor",
		],
		order_by="transaction_date desc, name desc",
		limit=count * 4,
	)
	return [row for row in rows if row["item_code"] == code][:count]


def _prices(codes: list[str], today: Any) -> dict[str, list[dict[str, Any]]]:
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
	conditions = []
	with expected_failures(_("purchase prices")):
		require("Purchase Order", "Item")
		items = match_items(tool_input.item.strip())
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
		supplier = _supplier(tool_input.supplier)
		conditions.append(render_condition(_("Item"), "in", [row["name"] for row in items]))
		if supplier:
			conditions.append(render_condition(_("Supplier"), "=", supplier))
		# Several items share the row budget; each still gets its latest two orders to compare.
		per_item = tool_input.orders if len(items) == 1 else min(tool_input.orders, 3)
		histories = {row["name"]: _history(row["name"], supplier, per_item) for row in items}
		left_out = []
		prices: dict[str, list[dict[str, Any]]] = {}
		if may_read("Item Price"):
			prices = _prices([row["name"] for row in items], today)
		else:
			left_out.append("current price list rates (Item Price)")

	results = []
	for item in items:
		history = histories[item["name"]]
		orders = [
			{
				"order": row["name"],
				"date": domain.as_date(row["transaction_date"]).isoformat(),
				"supplier": row["supplier"],
				"qty": domain.qty(row["qty"]),
				"unit": row["uom"],
				"rate": domain.rate(row["rate"]),
				**({"currency": row["currency"]} if row["currency"] != ctx.user.currency else {}),
			}
			for row in history
		]
		entry: dict[str, Any] = {"name": item["item_name"], "item": item["name"], "orders": orders}
		if len(history) >= 2:
			# Compared per stock unit, so orders in different units still compare.
			latest, previous = (
				float(row["rate"] or 0) / float(row["conversion_factor"] or 1) for row in history[:2]
			)
			entry["change_since_previous_order"] = domain.price_change(previous, latest)
		elif not history:
			entry["note"] = "No submitted purchase order for this item" + (
				f" from {supplier}." if supplier else "."
			)
		if not left_out:
			price_rows = prices.get(item["name"], [])
			wanted = supplier or (history[0]["supplier"] if history else None)
			supplier_rate = next((row for row in price_rows if wanted and row["supplier"] == wanted), None)
			standard = next((row for row in price_rows if not row["supplier"]), None)
			if supplier_rate:
				entry["supplier_price"] = {
					"supplier": wanted,
					"rate": domain.rate(supplier_rate["price_list_rate"]),
					"price_list": supplier_rate["price_list"],
				}
			if standard:
				entry["standard_buying_rate"] = {
					"rate": domain.rate(standard["price_list_rate"]),
					"price_list": standard["price_list"],
				}
		results.append(entry)

	changes = [entry.get("change_since_previous_order") for entry in results]
	up = sum(1 for change in changes if change and change["direction"] == "up")
	down = sum(1 for change in changes if change and change["direction"] == "down")
	content: dict[str, Any] = {"currency": ctx.user.currency, "items": results}
	if supplier:
		content["supplier"] = supplier
	if len(results) > 1:
		content["summary"] = f"{len(results)} items: {up} up, {down} down since their previous order"
	if left_out:
		content["left_out"] = left_out_note(left_out)
	content["display"] = _price_display(results, ctx.user.currency, today)
	# The orders behind a price change first: the latest two of each item that moved.
	moved = sorted(
		results,
		key=lambda entry: (
			(entry.get("change_since_previous_order") or {}).get("direction") not in ("up", "down")
		),
	)
	order_names = list(dict.fromkeys(order["order"] for entry in moved for order in entry["orders"][:2]))[
		: domain.MAX_REFS
	]
	status = {row["name"]: row["status"] for history in histories.values() for row in history}
	first = results[0]
	change = first.get("change_since_previous_order")
	if len(results) == 1 and change:
		summary = _("{0}: latest price {1}, {2} {3}% on the previous order").format(
			first["item"], first["orders"][0]["rate"], _(change["direction"]), change["percent"]
		)
	else:
		summary = _("Checked purchase prices for {0} items: {1} up, {2} down").format(len(results), up, down)
	return ToolResult(
		content=content,
		summary=summary,
		trace=Trace(
			doctype="Purchase Order",
			report=None,
			filters=tuple(conditions),
			row_count=sum(len(entry["orders"]) for entry in results),
			total_count=None,
			list_route=list_route(
				"Purchase Order",
				[("docstatus", "=", 1), *([("supplier", "=", supplier)] if supplier else [])],
			),
		),
		refs=tuple(doc_ref("Purchase Order", {"name": name, "status": status[name]}) for name in order_names),
	)


def _price_display(results: list[dict[str, Any]], currency: str, today: Any) -> dict[str, Any]:
	def price(order: dict[str, Any]) -> str:
		return f"{domain.show_money(order['rate'], currency)} ({domain.show_date(order['date'], today)})"

	if len(results) == 1:
		return domain.display(
			["Date", "Supplier", "Qty", "Rate"],
			[
				[
					domain.show_date(order["date"], today),
					order["supplier"],
					domain.show_qty(order["qty"], order["unit"]),
					domain.show_money(order["rate"], currency),
				]
				for order in results[0]["orders"]
			],
		)
	rows = []
	# Items whose price moved first.
	for entry in sorted(
		results,
		key=lambda entry: (
			(entry.get("change_since_previous_order") or {}).get("direction") in (None, "unchanged")
		),
	):
		orders = entry["orders"]
		change = entry.get("change_since_previous_order")
		if change:
			sign = "+" if change["amount"] > 0 else ""
			moved = (
				f"{sign}{domain.show_money(change['amount'], currency)} ({sign}{change['percent']}%)"
				if change["direction"] != "unchanged"
				else "No change"
			)
		else:
			moved = "Only one order" if orders else "No orders"
		rows.append(
			[
				f"{entry['name']} ({entry['item']})",
				price(orders[1]) if len(orders) > 1 else "",
				price(orders[0]) if orders else "",
				moved,
			]
		)
	return domain.display(["Item", "Previous order", "Latest order", "Change"], rows)
