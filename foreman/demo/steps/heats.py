"""Steel tracked by heat number: ERPNext batches for the universal beams, with the mill certificate.

ERPNext v16 records batches on a stock movement through a Serial and Batch Bundle. With Stock
Settings' "use serial / batch fields" on (the default), a document row only names its batch
(`batch_no`) and ERPNext builds the bundle when the document is submitted, so the seed sets the batch
on each row and lets ERPNext do the rest. A row that draws on two heats is split into one row per
heat. Which heat each movement takes comes from `foreman.demo.heats`.

Batch tracking cannot be turned on for an item that already has stock, so the items are created
batch-tracked and a site seeded before this cannot be converted: it needs a fresh site.
"""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.permissions import add_permission, update_permission_property

from foreman.demo import plan as P
from foreman.demo.context import SeedContext
from foreman.demo.data import heats as data
from foreman.demo.heats import Heat, HeatPlan, plan_heats
from foreman.demo.records import update_doc, update_single
from foreman.demo.runner import Tally
from foreman.settings import SETTINGS

TOLERANCE = 1e-3
# The record types trace_heat reads besides those Foreman already had.
TRACE_DOCTYPES = ("Batch", "Serial and Batch Bundle")


def heat_plan(ctx: SeedContext) -> HeatPlan:
	return plan_heats(P.build_plan(ctx.today))


def turn_on_heat_tracking(ctx: SeedContext, tally: Tally) -> None:
	"""Let items be batch-tracked, and give Batch the mill certificate fields."""
	untracked = frappe.get_all(
		"Item", filters={"name": ["in", list(data.TRACKED)], "has_batch_no": 0}, pluck="name"
	)
	if untracked and frappe.db.exists("Stock Ledger Entry", {"item_code": ["in", untracked]}):
		raise RuntimeError(
			f"{', '.join(sorted(untracked))} already have stock without heats. ERPNext cannot turn on batch "
			"tracking for them, so this site was seeded before heat tracking and needs a fresh site "
			"(see docker/README.md, full reset)"
		)
	# Saved through the document so ERPNext also sets the user default Desk reads to show batch fields.
	update_single(tally, "Stock Settings", {"enable_serial_and_batch_no_for_item": 1})
	# Items created by a seed that stopped before any stock was posted can still be switched over.
	for name in untracked:
		update_doc(tally, "Item", name, {"has_batch_no": 1, "create_new_batch": 0})
	meta = frappe.get_meta("Batch")
	missing = [field for field in data.BATCH_FIELDS if not meta.has_field(field["fieldname"])]
	if missing:
		create_custom_fields({"Batch": list(data.BATCH_FIELDS)}, update=True)
		tally.create("Custom Field", len(missing))


def ensure_heat(tally: Tally, heat: Heat) -> str:
	"""The Batch for a heat, created if it is missing. Its source document is set once it exists."""
	if frappe.db.exists("Batch", heat.heat):
		return heat.heat
	doc = frappe.get_doc(
		{
			"doctype": "Batch",
			"batch_id": heat.heat,
			"item": heat.item,
			"supplier": heat.supplier,
			"manufacturing_date": heat.cast_on,
			"mill": heat.mill,
			"mill_certificate": heat.certificate,
			"steel_grade": heat.grade,
		}
	)
	doc.insert()
	tally.create("Batch")
	return doc.name


def create_opening_heats(ctx: SeedContext, tally: Tally) -> None:
	heats = heat_plan(ctx)
	for heat in heats.heats.values():
		if heat.receipt is None:
			ensure_heat(tally, heat)


def opening_heat(heats: HeatPlan, item: str, warehouse: str) -> dict[str, object]:
	"""The batch fields for an opening stock row of a tracked item; empty for any other item."""
	if item not in data.TRACKED:
		return {}
	return {"use_serial_batch_fields": 1, "batch_no": heats.opening(item, warehouse).heat}


def mark_received(heats: list[str], receipt: str) -> None:
	"""Name the purchase receipt a heat arrived on, as ERPNext does for a batch it creates itself."""
	for heat in heats:
		frappe.db.set_value(
			"Batch", heat, {"reference_doctype": "Purchase Receipt", "reference_name": receipt}
		)


def set_receipt_heats(tally: Tally, heats: HeatPlan, doc, key: str) -> list[str]:
	"""Give each tracked line of a purchase receipt its heat, creating the Batch first."""
	given = []
	for row in doc.items:
		picks = heats.picks.get((key, row.item_code))
		if row.item_code not in data.TRACKED:
			continue
		if not picks or len(picks) != 1:
			raise ValueError(f"{key} has no single heat for {row.item_code}")
		heat, qty = picks[0]
		if abs(float(row.qty) * float(row.conversion_factor or 1) - qty) > TOLERANCE:
			raise ValueError(f"{key} receives {row.qty} of {row.item_code}, but heat {heat} is {qty}")
		ensure_heat(tally, heats.heats[heat])
		row.use_serial_batch_fields = 1
		row.batch_no = heat
		given.append(heat)
	return given


def split_by_heat(heats: HeatPlan, doc, key: str) -> None:
	"""Split each tracked row of a stock entry into one row per heat it takes, in the same place."""
	if not any(row.item_code in data.TRACKED for row in doc.items):
		return
	rows = []
	for row in doc.items:
		picks = heats.picks.get((key, row.item_code)) if row.item_code in data.TRACKED else None
		if row.item_code in data.TRACKED and not picks:
			raise ValueError(f"{key} moves {row.item_code} without a heat")
		if not picks:
			rows.append(row.as_dict(no_default_fields=True, no_child_table_fields=True))
			continue
		if abs(sum(qty for _heat, qty in picks) - float(row.qty)) > TOLERANCE:
			raise ValueError(f"{key} moves {row.qty} of {row.item_code}, but its heats hold {picks}")
		fields = row.as_dict(no_default_fields=True, no_child_table_fields=True)
		factor = float(row.conversion_factor or 1)
		for heat, qty in picks:
			rows.append(
				{
					**fields,
					"qty": qty,
					"transfer_qty": qty * factor,
					"use_serial_batch_fields": 1,
					"batch_no": heat,
					"serial_and_batch_bundle": None,
				}
			)
	doc.set("items", [])
	for row in rows:
		doc.append("items", row)


def let_stock_users_trace_heats(ctx: SeedContext, tally: Tally) -> None:
	"""Let the people who move steel read its heats, and let Foreman read them too.

	As ERPNext ships, only Item Manager may read a Batch; Stock User, which the shop floor supervisor
	and the purchasing officer hold, may only pick one in a link field. Read on Batch shows the heat,
	mill and certificate, and nothing about money. The rule grants read only: a new Custom DocPerm
	carries export by default, which is turned off, and a row from an earlier seed is put right.
	Foreman's allowlists are seeded once at install, so a site installed before heat tracing gets the
	two record types here.
	"""
	for role in data.HEAT_READERS:
		rule = {"parent": "Batch", "role": role, "permlevel": 0, "if_owner": 0}
		row = frappe.db.get_value("Custom DocPerm", rule, ["read", "export"], as_dict=True)
		if row and row.read and not row.export:
			continue
		if not row:
			add_permission("Batch", role, 0, "read")
			tally.create("Custom DocPerm")
		else:
			tally.update("Custom DocPerm")
		if row and not row.read:
			update_permission_property("Batch", role, 0, "read", 1)
		update_permission_property("Batch", role, 0, "export", 0)
	doc = frappe.get_single(SETTINGS)
	present = {row.document_type for row in doc.allowed_doctypes}
	missing = [doctype for doctype in TRACE_DOCTYPES if doctype not in present]
	for doctype in missing:
		doc.append("allowed_doctypes", {"document_type": doctype})
	if missing:
		doc.flags.ignore_permissions = True
		doc.save()
		tally.update(SETTINGS, len(missing))
