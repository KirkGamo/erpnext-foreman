"""get_stock_levels: one item's stock in every warehouse, in a single call."""

from typing import Any

import frappe
from frappe import _

from foreman.agent.tooling import ToolContext, ToolResult, Trace
from foreman.tools import domain
from foreman.tools.base import (
	doc_ref,
	expected_failures,
	find_record,
	no_permission,
	readable_fields,
	require_read,
	resolve_doctype,
)
from foreman.tools.inputs import GetStockLevelsInput
from foreman.tools.shaping import list_route, render_condition

QUANTITIES = (
	"actual_qty",
	"reserved_qty",
	"reserved_qty_for_production",
	"ordered_qty",
	"indented_qty",
	"planned_qty",
	"projected_qty",
)
VALUATION = ("valuation_rate", "stock_value")
ALWAYS_SHOWN = ("actual_qty", "projected_qty")
ITEM_FIELDS = ["item_name", "stock_uom", "disabled"]


def get_stock_levels(tool_input: GetStockLevelsInput, ctx: ToolContext) -> ToolResult:
	resolve_doctype("Item")
	resolve_doctype("Bin")
	if tool_input.warehouse:
		resolve_doctype("Warehouse")
	with expected_failures(_("stock levels")):
		require_read("Item")
		if not frappe.has_permission("Bin", "read"):
			raise no_permission("Bin")
		item = find_record("Item", tool_input.item.strip(), ITEM_FIELDS)
		readable = readable_fields("Bin")
		fields = ["warehouse", *[name for name in (*QUANTITIES, *VALUATION) if name in readable]]
		filters: dict[str, Any] = {"item_code": item["name"]}
		conditions = [render_condition(_("Item"), "=", item["name"])]
		if tool_input.warehouse:
			require_read("Warehouse")
			warehouse = find_record("Warehouse", tool_input.warehouse.strip())["name"]
			filters["warehouse"] = warehouse
			conditions.append(render_condition(_("Warehouse"), "=", warehouse))
		bins = frappe.get_list("Bin", filters=filters, fields=fields, order_by="actual_qty desc", limit=50)
		reorder = _reorder_levels(item["name"])

	rows = []
	for row in bins:
		if (
			not any(row.get(name) for name in (*QUANTITIES, "stock_value"))
			and row["warehouse"] not in reorder
		):
			continue
		entry = {"warehouse": row["warehouse"]}
		# Zero quantities say nothing; on hand and projected are kept so every row reads the same.
		entry.update({name: row[name] for name in fields[1:] if row.get(name) or name in ALWAYS_SHOWN})
		if row["warehouse"] in reorder:
			entry["reorder_level"], entry["reorder_qty"] = reorder[row["warehouse"]]
		rows.append(entry)
	totals = {}
	for name in fields[1:]:
		total = sum(row.get(name) or 0 for row in bins)
		if name != "valuation_rate" and (total or name in ALWAYS_SHOWN):
			totals[name] = total
	content: dict[str, Any] = {
		"item_code": item["name"],
		"item_name": item["item_name"],
		# The short unit an answer writes after a number ("56.4 m"); empty for a count.
		"unit": domain.unit_word(item["stock_uom"]),
		"stock_uom": item["stock_uom"],
		"on_hand": domain.show_qty(totals.get("actual_qty", 0), item["stock_uom"]),
		"warehouses": rows,
		"totals": totals,
	}
	if rows:
		content["display"] = _display(rows, item["stock_uom"])
	if "stock_value" in fields:
		content["currency"] = ctx.user.currency
	if item.get("disabled"):
		content["note"] = "This item is disabled."
	if not rows:
		content["note"] = "No warehouse holds or expects any of this item."
	ref = doc_ref("Item", item)
	return ToolResult(
		content=content,
		summary=_("Checked stock for {0}: {1} on hand").format(
			item["name"], domain.show_qty(totals.get("actual_qty", 0), item["stock_uom"])
		),
		trace=Trace(
			doctype="Bin",
			report=None,
			filters=tuple(conditions),
			row_count=len(rows),
			total_count=len(bins),
			list_route=list_route("Bin", [(key, "=", value) for key, value in filters.items()]),
		),
		refs=(ref,),
	)


# The display table's columns: (heading, Bin field).
DISPLAY_COLUMNS = (("On hand", "actual_qty"), ("On order", "ordered_qty"), ("Projected", "projected_qty"))


def _display(rows: list[dict[str, Any]], unit: str) -> dict[str, Any]:
	"""The table to show, quantities with their short unit ("56.4 m"), so the answer never writes the
	unit's full name after a number."""
	columns = [(heading, name) for heading, name in DISPLAY_COLUMNS if any(name in row for row in rows)]
	return domain.display(
		["Warehouse", *[heading for heading, _name in columns]],
		[
			[row["warehouse"], *[domain.show_qty(row.get(name) or 0, unit) for _heading, name in columns]]
			for row in rows
		],
	)


def _reorder_levels(item_code: str) -> dict[str, tuple[float, float]]:
	"""Reorder level and quantity per warehouse, read through the item the user may already read."""
	item = frappe.get_doc("Item", item_code)
	if not frappe.has_permission("Item", "read", doc=item):
		return {}
	return {
		row.warehouse: (row.warehouse_reorder_level, row.warehouse_reorder_qty)
		for row in item.get("reorder_levels") or []
		if row.warehouse
	}
