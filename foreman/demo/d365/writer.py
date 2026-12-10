"""Check D365 records against the site, then write them when asked. Frappe ORM only.

A run is a dry run unless `commit` is set: every check runs, nothing is written. A committed run
writes one file in one transaction; if ERPNext refuses any row, the whole file is rolled back.

Records are matched on the D365 account or item number, kept in a custom field this app ships
(fixtures/custom_field.json), so a second run updates what the first created. The loader never
deletes, and never changes a record that does not carry a key from the file. An empty value in the
file leaves the ERPNext value as it is.
"""

from pathlib import Path
from typing import Any

import frappe
from frappe.utils import cstr, flt, strip_html_tags

from foreman.demo.d365.entities import Address, Batch, Contact, Entity, ItemRecord, PartyRecord, read_entity
from foreman.demo.d365.mapping import Mapping
from foreman.demo.d365.report import CREATE, REJECT, UNCHANGED, UPDATE, Outcome, Report

KEY_FIELDS = {
	"Customer": "d365_customer_account",
	"Supplier": "d365_vendor_account",
	"Item": "d365_item_number",
}
NAME_FIELDS = {"Customer": "customer_name", "Supplier": "supplier_name", "Item": "item_code"}
PRIMARY_ADDRESS = {"Customer": "customer_primary_address", "Supplier": "supplier_primary_address"}
PRIMARY_CONTACT = {"Customer": "customer_primary_contact", "Supplier": "supplier_primary_contact"}
ADDRESS_FIELDS = {
	"address_line1": "line1",
	"address_line2": "line2",
	"city": "city",
	"state": "state",
	"pincode": "postcode",
	"country": "country",
}


class LoadError(Exception):
	"""The site is not ready for a load (for example, the custom fields are missing)."""


class _Site:
	"""Existence checks against the site, cached for the length of one file."""

	def __init__(self) -> None:
		self._cache: dict[tuple[str, str], Any] = {}

	def value(self, doctype: str, name: str, fieldname: str = "name") -> Any:
		key = (doctype, f"{name}\x00{fieldname}")
		if key not in self._cache:
			self._cache[key] = frappe.db.get_value(doctype, name, fieldname) if name else None
		return self._cache[key]

	def missing(self, problems: list[str], doctype: str, name: str, what: str, section: str) -> None:
		if name and not self.value(doctype, name):
			problems.append(
				f"{what} '{name}' does not exist in ERPNext; create it, or change [{section}] in the mapping file"
			)


def _party_problems(site: _Site, entity: Entity, record: PartyRecord, mapping: Mapping) -> list[str]:
	problems: list[str] = []
	if record.currency:
		if not site.value("Currency", record.currency):
			problems.append(f"currency '{record.currency}' does not exist in ERPNext")
		elif not site.value("Currency", record.currency, "enabled"):
			problems.append(f"currency '{record.currency}' is not enabled in ERPNext")
	if entity.doctype == "Customer":
		site.missing(problems, "Customer Group", record.group, "customer group", "customer_groups")
		site.missing(problems, "Territory", record.territory, "territory", "sales_districts")
		if record.credit_limit is not None:
			site.missing(problems, "Company", mapping.default("company"), "company", "defaults")
	else:
		site.missing(problems, "Supplier Group", record.group, "supplier group", "vendor_groups")
	site.missing(problems, "Payment Terms Template", record.payment_terms, "payment terms", "payment_terms")
	site.missing(problems, "Tax Category", record.tax_category, "tax category", "sales_tax_groups")
	if record.address:
		site.missing(problems, "Country", record.address.country, "country", "countries")
	return problems


def _item_problems(site: _Site, record: ItemRecord) -> list[str]:
	problems: list[str] = []
	site.missing(problems, "Item Group", record.group, "item group", "item_groups")
	for uom in dict.fromkeys(
		filter(None, (record.stock_uom, record.purchase_uom, record.sales_uom, record.weight_uom))
	):
		if not site.value("UOM", uom):
			problems.append(
				f"unit '{uom}' does not exist in ERPNext; create it, or change [units] in the mapping file"
			)
		elif not site.value("UOM", uom, "enabled"):
			problems.append(f"unit '{uom}' is disabled in ERPNext")
	for template in record.tax_templates:
		site.missing(problems, "Item Tax Template", template, "item tax template", "item_tax_groups")
	return problems


def _party_values(doctype: str, record: PartyRecord) -> dict[str, Any]:
	prefix = "customer" if doctype == "Customer" else "supplier"
	values: dict[str, Any] = {
		f"{prefix}_name": record.name,
		f"{prefix}_type": record.party_type,
		f"{prefix}_group": record.group,
		"default_currency": record.currency,
		"payment_terms": record.payment_terms,
		"tax_category": record.tax_category,
		"tax_id": record.tax_id,
		"on_hold": int(record.on_hold),
	}
	if doctype == "Customer":
		values["territory"] = record.territory
	else:
		values["hold_type"] = record.hold_type
		values["country"] = record.address.country if record.address else ""
	# An empty value in the file leaves ERPNext's value alone; flags always carry a value.
	return {field: value for field, value in values.items() if value != ""}


def _item_values(record: ItemRecord) -> dict[str, Any]:
	values: dict[str, Any] = {
		"item_name": record.name,
		"description": record.description,
		"item_group": record.group,
		"stock_uom": record.stock_uom,
		"purchase_uom": record.purchase_uom,
		"sales_uom": record.sales_uom,
		"is_stock_item": int(record.is_stock_item),
		"include_item_in_manufacturing": int(record.is_stock_item),
		"valuation_method": record.valuation_method,
		"has_batch_no": int(record.has_batch_no),
		"has_serial_no": int(record.has_serial_no),
		"weight_per_unit": record.weight_per_unit,
		"weight_uom": record.weight_uom,
		"valuation_rate": record.valuation_rate,
		"disabled": int(record.disabled),
	}
	return {field: value for field, value in values.items() if value not in ("", None)}


def _shown(value: Any) -> str:
	return cstr(value) if cstr(value) != "" else "(empty)"


def _same(current: Any, wanted: Any) -> bool:
	if isinstance(wanted, int | float) and not isinstance(wanted, bool):
		return flt(current) == flt(wanted)
	return cstr(current) == cstr(wanted)


def _field_changes(doc, values: dict[str, Any]) -> list[str]:
	changes = []
	for field, wanted in values.items():
		if not _same(doc.get(field), wanted):
			changes.append(f"{doc.meta.get_label(field)}: {_shown(doc.get(field))} to {_shown(wanted)}")
	return changes


def _address_changes(name: str | None, address: Address | None) -> list[str]:
	if not address:
		return []
	if not name:
		return [f"address: added ({address.line1}, {address.city})"]
	doc = frappe.get_doc("Address", name)
	return [
		f"address {doc.meta.get_label(field).lower()}: {_shown(doc.get(field))} to {_shown(getattr(address, attr))}"
		for field, attr in ADDRESS_FIELDS.items()
		if getattr(address, attr) and cstr(doc.get(field)) != getattr(address, attr)
	]


def _contact_changes(name: str | None, contact: Contact | None) -> list[str]:
	if not contact:
		return []
	if not name:
		return ["contact: added"]
	doc = frappe.get_doc("Contact", name)
	changes = []
	if contact.email and contact.email not in {row.email_id for row in doc.email_ids}:
		changes.append(f"contact email: {_shown(doc.email_id)} to {contact.email}")
	if contact.phone and contact.phone not in {row.phone for row in doc.phone_nos}:
		changes.append(f"contact phone: {_shown(doc.phone)} to {contact.phone}")
	return changes


def _credit_limit_change(doc, company: str, limit: float | None) -> list[str]:
	if limit is None:
		return []
	rows = [row for row in doc.credit_limits if row.company == company]
	current = rows[0].credit_limit if rows else None
	if rows and flt(current) == flt(limit):
		return []
	return [f"credit limit for {company}: {_shown(current)} to {limit:g}"]


def _plan_changes(entity: Entity, name: str, record: PartyRecord | ItemRecord, mapping: Mapping) -> list[str]:
	doc = frappe.get_doc(entity.doctype, name)
	if isinstance(record, ItemRecord):
		changes = _field_changes(doc, _item_values(record))
		current = {row.item_tax_template for row in doc.taxes}
		changes += [
			f"item tax template: added {template}"
			for template in record.tax_templates
			if template not in current
		]
		return changes
	changes = _field_changes(doc, _party_values(entity.doctype, record))
	if entity.doctype == "Customer":
		changes += _credit_limit_change(doc, mapping.default("company"), record.credit_limit)
	changes += _address_changes(doc.get(PRIMARY_ADDRESS[entity.doctype]), record.address)
	changes += _contact_changes(doc.get(PRIMARY_CONTACT[entity.doctype]), record.contact)
	return changes


def plan(batch: Batch, mapping: Mapping) -> list[Outcome]:
	"""Decide, row by row, what a committed run would do. Reads the site; writes nothing."""
	entity = batch.entity
	key_field = KEY_FIELDS[entity.doctype]
	name_field = NAME_FIELDS[entity.doctype]
	site = _Site()
	creating: dict[str, int] = {}
	outcomes = []
	for result in batch.results:
		record = result.record
		if record is None:
			outcomes.append(
				Outcome(result.number, result.key, REJECT, problems=result.problems, notes=result.notes)
			)
			continue
		problems = (
			_item_problems(site, record)
			if isinstance(record, ItemRecord)
			else _party_problems(site, entity, record, mapping)
		)
		existing = frappe.db.get_value(entity.doctype, {key_field: record.key}, "name")
		label = entity.doctype.lower()
		if not existing:
			wanted = record.key if isinstance(record, ItemRecord) else record.name
			clash = frappe.db.get_value(entity.doctype, {name_field: wanted}, key_field, as_dict=True)
			if clash and clash.get(key_field):
				problems.append(
					f"{label} '{wanted}' already exists in ERPNext for D365 {entity.key_label} "
					f"{clash[key_field]}; two accounts cannot share a name"
				)
			elif clash:
				problems.append(
					f"{label} '{wanted}' already exists in ERPNext and was not loaded from D365; set its "
					f"D365 {entity.key_label} to {record.key} so this file updates it, or rename one of them"
				)
			elif wanted.casefold() in creating:
				problems.append(
					f"row {creating[wanted.casefold()]} creates a {label} with the same name, '{wanted}'"
				)
			else:
				creating[wanted.casefold()] = result.number
		if problems:
			outcomes.append(
				Outcome(result.number, record.key, REJECT, problems=tuple(problems), notes=result.notes)
			)
		elif not existing:
			outcomes.append(Outcome(result.number, record.key, CREATE, name=record.name, notes=result.notes))
		else:
			changes = _plan_changes(entity, existing, record, mapping)
			action = UPDATE if changes else UNCHANGED
			outcomes.append(
				Outcome(
					result.number,
					record.key,
					action,
					name=existing,
					changes=tuple(changes),
					notes=result.notes,
				)
			)
	return outcomes


def _links(doctype: str, name: str) -> list[dict[str, str]]:
	return [{"link_doctype": doctype, "link_name": name}]


def _write_address(
	doctype: str, party: str, title: str, current: str | None, address: Address | None
) -> str | None:
	if not address:
		return current
	values = {
		field: getattr(address, attr) for field, attr in ADDRESS_FIELDS.items() if getattr(address, attr)
	}
	if current:
		doc = frappe.get_doc("Address", current)
		doc.update(values)
		doc.save()
		return doc.name
	doc = frappe.get_doc(
		{
			"doctype": "Address",
			"address_title": title,
			"address_type": "Billing",
			"is_primary_address": 1,
			"links": _links(doctype, party),
			**values,
		}
	)
	doc.insert()
	return doc.name


def _write_contact(
	doctype: str, party: str, record: PartyRecord, current: str | None, contact: Contact | None
) -> str | None:
	if not contact:
		return current
	if current:
		doc = frappe.get_doc("Contact", current)
	else:
		doc = frappe.get_doc({"doctype": "Contact", "is_primary_contact": 1, "links": _links(doctype, party)})
		# As ERPNext's own quick entry does: a person's contact carries their name, a company's its name.
		if record.party_type == "Individual":
			doc.first_name = record.first_name or record.name
			doc.last_name = record.last_name
		else:
			doc.company_name = record.name
	if contact.email and contact.email not in {row.email_id for row in doc.email_ids}:
		for row in doc.email_ids:
			row.is_primary = 0
		doc.add_email(contact.email, is_primary=1)
	if contact.phone and contact.phone not in {row.phone for row in doc.phone_nos}:
		for row in doc.phone_nos:
			row.is_primary_phone = 0
		doc.add_phone(contact.phone, is_primary_phone=1)
	doc.save() if current else doc.insert()
	return doc.name


def _write_party(entity: Entity, outcome: Outcome, record: PartyRecord, mapping: Mapping) -> str:
	doctype = entity.doctype
	values = _party_values(doctype, record)
	if outcome.action == CREATE:
		doc = frappe.get_doc({"doctype": doctype, KEY_FIELDS[doctype]: record.key, **values})
		doc.insert()
	else:
		doc = frappe.get_doc(doctype, outcome.name)
		doc.update(values)
	if doctype == "Customer" and record.credit_limit is not None:
		company = mapping.default("company")
		rows = [row for row in doc.credit_limits if row.company == company]
		if rows:
			rows[0].credit_limit = record.credit_limit
		else:
			doc.append("credit_limits", {"company": company, "credit_limit": record.credit_limit})
	address = _write_address(
		doctype, doc.name, record.name, doc.get(PRIMARY_ADDRESS[doctype]), record.address
	)
	contact = _write_contact(doctype, doc.name, record, doc.get(PRIMARY_CONTACT[doctype]), record.contact)
	doc.set(PRIMARY_ADDRESS[doctype], address)
	doc.set(PRIMARY_CONTACT[doctype], contact)
	doc.save()
	return doc.name


def _write_item(outcome: Outcome, record: ItemRecord) -> str:
	values = _item_values(record)
	if outcome.action == CREATE:
		doc = frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": record.key,
				KEY_FIELDS["Item"]: record.key,
				**values,
				"taxes": [{"item_tax_template": template} for template in record.tax_templates],
			}
		)
		doc.insert()
		return doc.name
	doc = frappe.get_doc("Item", outcome.name)
	doc.update(values)
	current = {row.item_tax_template for row in doc.taxes}
	for template in record.tax_templates:
		if template not in current:
			doc.append("taxes", {"item_tax_template": template})
	doc.save()
	return doc.name


def _error_text(error: Exception) -> str:
	return strip_html_tags(cstr(error)).strip() or type(error).__name__


def write(batch: Batch, outcomes: list[Outcome], mapping: Mapping) -> tuple[list[Outcome], str]:
	"""Write every create and update. Returns the outcomes with record names, and a failure message
	(empty on success). The caller commits or rolls back."""
	records = {result.number: result.record for result in batch.results}
	written = []
	for outcome in outcomes:
		if outcome.action not in (CREATE, UPDATE):
			written.append(outcome)
			continue
		record = records[outcome.number]
		try:
			if isinstance(record, ItemRecord):
				name = _write_item(outcome, record)
			else:
				name = _write_party(batch.entity, outcome, record, mapping)
		except Exception as error:
			return outcomes, f"{outcome.label} failed in ERPNext: {_error_text(error)}"
		written.append(
			Outcome(
				outcome.number,
				outcome.key,
				outcome.action,
				name,
				outcome.changes,
				outcome.problems,
				outcome.notes,
			)
		)
	return written, ""


def ensure_key_fields(doctype: str) -> None:
	field = KEY_FIELDS[doctype]
	if not frappe.get_meta(doctype).has_field(field):
		raise LoadError(
			f"{doctype} has no {field} field. Run `bench --site {frappe.local.site} migrate` so Foreman's "
			"custom fields are installed, then try again."
		)


def run(
	entity: Entity,
	path: Path,
	mapping: Mapping,
	*,
	commit: bool,
) -> Report:
	"""Load one export file. Commits only when `commit` is set and every write succeeds."""
	ensure_key_fields(entity.doctype)
	batch = read_entity(entity, path.read_bytes(), mapping)
	outcomes = plan(batch, mapping)
	failure = ""
	if commit and any(outcome.action in (CREATE, UPDATE) for outcome in outcomes):
		outcomes, failure = write(batch, outcomes, mapping)
		if failure:
			frappe.db.rollback()
		else:
			frappe.db.commit()
	else:
		frappe.db.rollback()
	return Report(
		entity_label=entity.label,
		aot_name=entity.aot_name,
		doctype=entity.doctype,
		file_name=path.name,
		mapping_name=mapping.source,
		committed=commit,
		outcomes=tuple(outcomes),
		ignored_columns=batch.ignored_columns,
		file_notes=batch.notes,
		failure=failure,
	)
