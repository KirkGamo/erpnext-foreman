"""Figures for the home workspace's number cards that a document count cannot give.

The records counted are read through `frappe.get_list`, so a user's permissions limit what they count.
"""

import frappe
from frappe.utils import flt, getdate


@frappe.whitelist()
def items_below_reorder(filters: str | dict | None = None) -> dict:
	"""How many item and warehouse pairs hold less than their reorder level."""
	levels = {
		(rule.parent, rule.warehouse): flt(rule.warehouse_reorder_level)
		for rule in frappe.get_all(
			"Item Reorder",
			fields=["parent", "warehouse", "warehouse_reorder_level"],
			filters={"parenttype": "Item"},
		)
	}
	bins = frappe.get_list(
		"Bin",
		fields=["item_code", "warehouse", "actual_qty"],
		filters={"item_code": ("in", sorted({item for item, _ in levels}) or [""])},
	)
	count = sum(
		1
		for row in bins
		if (row.item_code, row.warehouse) in levels
		and flt(row.actual_qty) < levels[(row.item_code, row.warehouse)]
	)
	return {"value": count, "fieldtype": "Int"}


OPEN_PO_STATUSES = ("To Receive and Bill", "To Receive")
OPEN_TASK_STATUSES = ("Open", "Working", "Pending Review", "Overdue")


@frappe.whitelist()
def overdue_purchase_orders(filters: str | dict | None = None) -> dict:
	"""Submitted purchase orders still waiting for goods after their required-by date."""
	count = frappe.get_list(
		"Purchase Order",
		filters=[
			["docstatus", "=", 1],
			["status", "in", OPEN_PO_STATUSES],
			["schedule_date", "<", getdate()],
		],
		fields=[{"COUNT": "*", "as": "count"}],
	)
	return {"value": int(count[0]["count"]) if count else 0, "fieldtype": "Int"}


@frappe.whitelist()
def overdue_tasks(filters: str | dict | None = None) -> dict:
	"""Tasks not yet done whose expected end is before today."""
	count = frappe.get_list(
		"Task",
		filters=[["status", "in", OPEN_TASK_STATUSES], ["exp_end_date", "<", getdate()]],
		fields=[{"COUNT": "*", "as": "count"}],
	)
	return {"value": int(count[0]["count"]) if count else 0, "fieldtype": "Int"}


@frappe.whitelist()
def projects_at_risk(filters: str | dict | None = None) -> dict:
	"""Open projects that are over their estimate, or past their expected end date."""
	today = getdate()
	count = 0
	for project in frappe.get_list(
		"Project",
		filters={"status": "Open"},
		fields=[
			"estimated_costing",
			"expected_end_date",
			"total_costing_amount",
			"total_purchase_cost",
			"total_consumed_material_cost",
		],
	):
		cost = (
			flt(project.total_costing_amount)
			+ flt(project.total_purchase_cost)
			+ flt(project.total_consumed_material_cost)
		)
		over = flt(project.estimated_costing) and cost > flt(project.estimated_costing)
		late = project.expected_end_date and getdate(project.expected_end_date) < today
		if over or late:
			count += 1
	return {"value": count, "fieldtype": "Int"}
