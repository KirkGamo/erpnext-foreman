"""Create-if-missing helpers the seed steps share. Everything goes through the Frappe ORM."""

from typing import Any

import frappe

from foreman.demo.runner import Tally


def ensure(
	tally: Tally,
	doctype: str,
	match: str | dict[str, Any],
	values: dict[str, Any],
	*,
	submit: bool = False,
) -> str:
	"""Return the record that `match` finds, creating it from `values` when there is none.

	An existing record is left as it is, which is what makes a second seed run a no-op.
	"""
	if name := frappe.db.exists(doctype, match):
		return name
	doc = frappe.get_doc({"doctype": doctype, **values})
	doc.insert()
	if submit:
		doc.submit()
	tally.create(doctype)
	return doc.name


def update_single(tally: Tally, doctype: str, values: dict[str, Any]) -> None:
	"""Set fields on a single doctype, saving (and counting) only when something differs."""
	doc = frappe.get_single(doctype)
	if _apply(doc, values):
		doc.save()
		tally.update(doctype)


def update_doc(tally: Tally, doctype: str, name: str, values: dict[str, Any]) -> None:
	doc = frappe.get_doc(doctype, name)
	if _apply(doc, values):
		doc.save()
		tally.update(doctype)


def _apply(doc, values: dict[str, Any]) -> bool:
	changed = False
	for field, value in values.items():
		# Setting an unknown field would pass silently and "change" on every run.
		if not doc.meta.has_field(field):
			raise KeyError(f"{doc.doctype} has no field {field!r}")
		if str(doc.get(field) if doc.get(field) is not None else "") != str(value):
			doc.set(field, value)
			changed = True
	return changed


def remove(tally: Tally, doctype: str, name: str) -> None:
	"""Delete a record if it exists. Only for records ERPNext created during setup that nothing uses."""
	if frappe.db.exists(doctype, name):
		frappe.delete_doc(doctype, name)
		tally.delete(doctype)


def require(doctype: str, match: str | dict[str, Any]) -> str:
	"""Return a record the seed depends on, or fail with a message that says which one is missing."""
	name = frappe.db.exists(doctype, match)
	if not name:
		raise LookupError(f"{doctype} {match!r} was not found; run the earlier seed steps first")
	return name
