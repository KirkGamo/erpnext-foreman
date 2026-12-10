"""Figures for the home workspace's number cards that a document count cannot give.

Each method first checks the user may read the record type it counts, and refuses otherwise:
`frappe.get_list` also lets through a user with only select permission, who may pick a record in a
link field but not read it, so a count must not rest on it alone. The records counted are then read
through `frappe.get_list`, so the user's record-level permissions limit what they count, and only the
user's default company is counted.
"""

import frappe
from frappe import _
from frappe.utils import flt, getdate

OPEN_PO_STATUSES = ("To Receive and Bill", "To Receive")
OPEN_TASK_STATUSES = ("Open", "Working", "Pending Review", "Overdue")
# The methods the seeded number cards call, for the security check.
CARD_METHODS = ("items_below_reorder", "overdue_purchase_orders", "overdue_tasks", "projects_at_risk")
# The record type each method counts.
COUNTS = {
	"items_below_reorder": "Bin",
	"overdue_purchase_orders": "Purchase Order",
	"overdue_tasks": "Task",
	"projects_at_risk": "Project",
}


def require_read(doctype: str) -> None:
	if not frappe.has_permission(doctype, "read"):
		raise frappe.PermissionError(_("You do not have permission to read {0}.").format(_(doctype)))


def company() -> str | None:
	return frappe.defaults.get_user_default("Company") or frappe.defaults.get_global_default("company")


def _count(doctype: str, filters: list) -> int:
	rows = frappe.get_list(doctype, filters=filters, fields=[{"COUNT": "*", "as": "count"}])
	return int(rows[0]["count"]) if rows else 0


@frappe.whitelist()
def items_below_reorder(filters: str | dict | None = None) -> dict:
	"""How many item and warehouse pairs in the company's warehouses hold less than their reorder
	level."""
	require_read("Bin")
	warehouses = frappe.get_all("Warehouse", filters={"company": company()}, pluck="name")
	levels = {
		(rule.parent, rule.warehouse): flt(rule.warehouse_reorder_level)
		for rule in frappe.get_all(
			"Item Reorder",
			fields=["parent", "warehouse", "warehouse_reorder_level"],
			filters={"parenttype": "Item", "warehouse": ("in", warehouses or [""])},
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


@frappe.whitelist()
def overdue_purchase_orders(filters: str | dict | None = None) -> dict:
	"""Submitted purchase orders still waiting for goods after their required-by date."""
	require_read("Purchase Order")
	value = _count(
		"Purchase Order",
		[
			["docstatus", "=", 1],
			["company", "=", company()],
			["status", "in", OPEN_PO_STATUSES],
			["schedule_date", "<", getdate()],
		],
	)
	return {"value": value, "fieldtype": "Int"}


@frappe.whitelist()
def overdue_tasks(filters: str | dict | None = None) -> dict:
	"""Tasks not yet done whose expected end is before today."""
	require_read("Task")
	value = _count(
		"Task",
		[
			["company", "=", company()],
			["status", "in", OPEN_TASK_STATUSES],
			["exp_end_date", "<", getdate()],
		],
	)
	return {"value": value, "fieldtype": "Int"}


@frappe.whitelist()
def projects_at_risk(filters: str | dict | None = None) -> dict:
	"""Open projects that are over their estimate, or past their expected end date."""
	require_read("Project")
	today = getdate()
	count = 0
	for project in frappe.get_list(
		"Project",
		filters={"status": "Open", "company": company()},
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
