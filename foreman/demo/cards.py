"""Figures for the home workspace's number cards that a document count cannot give."""

import frappe
from frappe.utils import flt


def _company() -> str:
	return frappe.defaults.get_user_default("Company") or frappe.db.get_single_value(
		"Global Defaults", "default_company"
	)


@frappe.whitelist()
def items_below_reorder(filters: str | dict | None = None) -> dict:
	"""How many item and warehouse pairs hold less than their reorder level."""
	frappe.has_permission("Bin", "read", throw=True)
	count = 0
	for rule in frappe.get_all(
		"Item Reorder",
		fields=["parent", "warehouse", "warehouse_reorder_level"],
		filters={"parenttype": "Item"},
	):
		actual = frappe.db.get_value(
			"Bin", {"item_code": rule.parent, "warehouse": rule.warehouse}, "actual_qty"
		)
		if flt(actual) < flt(rule.warehouse_reorder_level):
			count += 1
	return {"value": count, "fieldtype": "Int"}


@frappe.whitelist()
def projects_at_risk(filters: str | dict | None = None) -> dict:
	"""Open projects that are over their estimate, or past their expected end date."""
	frappe.has_permission("Project", "read", throw=True)
	today = frappe.utils.getdate()
	count = 0
	for project in frappe.get_all(
		"Project",
		filters={"status": "Open", "company": _company()},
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
		late = project.expected_end_date and frappe.utils.getdate(project.expected_end_date) < today
		if over or late:
			count += 1
	return {"value": count, "fieldtype": "Int"}
