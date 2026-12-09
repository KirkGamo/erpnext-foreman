"""get_stock_levels: one item's stock in every warehouse, in a single call."""

from typing import Any

import frappe
from frappe import _

from foreman.agent.tooling import ToolContext, ToolError, ToolResult, Trace
from foreman.tools.base import (
	doc_ref,
	expected_failures,
	no_permission,
	readable_fields,
	require_read,
	resolve_doctype,
)
from foreman.tools.inputs import GetStockLevelsInput
from foreman.tools.shaping import display_value, like_pattern, list_route, render_condition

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
CANDIDATES = 8


def _find_item(text: str) -> dict[str, Any]:
	"""The item the model meant: its code, or the one item whose code or name contains the text."""
	fields = ["name", "item_name", "stock_uom", "disabled"]
	exact = frappe.get_list("Item", filters={"name": text}, fields=fields, limit=1)
	if exact:
		return exact[0]
	pattern = like_pattern(text)
	matches = frappe.get_list(
		"Item",
		fields=fields,
		or_filters=[["name", "like", pattern], ["item_name", "like", pattern]],
		limit=CANDIDATES,
	)
	if len(matches) == 1:
		return matches[0]
	if not matches:
		raise ToolError(
			f"No item code or item name contains {text!r}. Check the code with the user, or use "
			"search_records on Item.",
			summary=_("Could not find an item matching {0}").format(text),
		)
	options = "; ".join(f"{row['name']} ({row['item_name']})" for row in matches)
	raise ToolError(
		f"Several items match {text!r}: {options}. Ask the user which one, or call again with one code.",
		summary=_("Found several items matching {0}").format(text),
	)


def get_stock_levels(tool_input: GetStockLevelsInput, ctx: ToolContext) -> ToolResult:
	resolve_doctype("Item")
	resolve_doctype("Bin")
	with expected_failures(_("stock levels")):
		require_read("Item")
		if not frappe.has_permission("Bin", "read"):
			raise no_permission("Bin")
		item = _find_item(tool_input.item.strip())
		readable = readable_fields("Bin")
		fields = ["warehouse", *[name for name in (*QUANTITIES, *VALUATION) if name in readable]]
		filters: dict[str, Any] = {"item_code": item["name"]}
		conditions = [render_condition(_("Item"), "=", item["name"])]
		if tool_input.warehouse:
			warehouse = frappe.get_list(
				"Warehouse",
				or_filters=[
					["name", "=", tool_input.warehouse],
					["warehouse_name", "like", like_pattern(tool_input.warehouse)],
				],
				pluck="name",
				limit=2,
			)
			if len(warehouse) != 1:
				raise ToolError(
					f"No single warehouse matches {tool_input.warehouse!r}. Call again without a warehouse "
					"to see every warehouse that holds the item.",
					summary=_("Could not find warehouse {0}").format(tool_input.warehouse),
				)
			filters["warehouse"] = warehouse[0]
			conditions.append(render_condition(_("Warehouse"), "=", warehouse[0]))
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
		"unit": item["stock_uom"],
		"warehouses": rows,
		"totals": totals,
	}
	if "stock_value" in fields:
		content["currency"] = ctx.user.currency
	if item.get("disabled"):
		content["note"] = "This item is disabled."
	if not rows:
		content["note"] = "No warehouse holds or expects any of this item."
	ref = doc_ref("Item", item)
	return ToolResult(
		content=content,
		summary=_("Checked stock for {0}: {1} {2} on hand").format(
			item["name"], display_value(totals.get("actual_qty", 0)), item["stock_uom"]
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
