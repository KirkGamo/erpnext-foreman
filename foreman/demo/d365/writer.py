"""Check D365 records against the site, then write them. Frappe ORM only.

Every run writes each row inside its own savepoint, so ERPNext's own validation decides what is
accepted. A row ERPNext refuses is rolled back to its savepoint and reported as rejected. A dry run
then rolls the whole transaction back, so it predicts a committed run exactly. A committed run commits
only when ERPNext accepted every row it wrote; otherwise the whole file is rolled back.

Records are matched on the D365 account or item number, kept in a custom field this app ships
(fixtures/custom_field.json), so a second run updates what the first created. The loader never
deletes, and never changes a record that does not carry a key from the file. An empty value in the
file leaves the ERPNext value as it is.
"""

import html
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import frappe
from frappe.utils import cstr, strip_html_tags, validate_email_address, validate_phone_number
from frappe.utils.global_search import update_global_search

from foreman.demo.d365.entities import (
	KEY_FIELDS,
	Address,
	Batch,
	Contact,
	Entity,
	ItemRecord,
	PartyRecord,
	read_entity,
)
from foreman.demo.d365.mapping import Mapping
from foreman.demo.d365.report import CREATE, REJECT, UNCHANGED, UPDATE, Outcome, Report, differences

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
PARTY_FIELDS = {
	"Customer": (
		"customer_name",
		"customer_type",
		"customer_group",
		"default_currency",
		"payment_terms",
		"tax_category",
		"tax_id",
		"on_hold",
		"territory",
	),
	"Supplier": (
		"supplier_name",
		"supplier_type",
		"supplier_group",
		"default_currency",
		"payment_terms",
		"tax_category",
		"tax_id",
		"on_hold",
		"hold_type",
		"country",
	),
}
ITEM_FIELDS = (
	"item_name",
	"description",
	"item_group",
	"stock_uom",
	"purchase_uom",
	"sales_uom",
	"is_stock_item",
	"include_item_in_manufacturing",
	"valuation_method",
	"has_batch_no",
	"has_serial_no",
	"weight_per_unit",
	"weight_uom",
	"valuation_rate",
	"disabled",
)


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


def _item_problems(site: _Site, record: ItemRecord, existing: str | None) -> list[str]:
	problems: list[str] = []
	site.missing(problems, "Item Group", record.group, "item group", "item_groups")
	# ERPNext refuses to turn batch or serial tracking on while Stock Settings has it off. Its own
	# message would reject the row anyway; this one says what to do about it.
	if not frappe.db.get_single_value("Stock Settings", "enable_serial_and_batch_no_for_item"):
		for field, wanted, what in (
			("has_batch_no", record.has_batch_no, "batches"),
			("has_serial_no", record.has_serial_no, "serial numbers"),
		):
			if wanted and not (existing and site.value("Item", existing, field)):
				problems.append(
					f"tracks {what}, but Activate Serial / Batch No for Item is off in Stock Settings; "
					"turn it on, or map its tracking dimension group to none"
				)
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
	}
	if doctype == "Customer":
		values["territory"] = record.territory
	else:
		values["country"] = record.address.country if record.address else ""
	# An empty value in the file leaves ERPNext's value alone.
	values = {field: value for field, value in values.items() if value != ""}
	values["on_hold"] = int(record.on_hold)
	if doctype == "Supplier":
		# A released hold must not leave its old type behind.
		values["hold_type"] = record.hold_type if record.on_hold else ""
	return values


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


def _snapshot(doctype: str, name: str, company: str) -> dict[str, str]:
	"""What a person sees on the record, field by field, as stored. Comparing two snapshots taken
	around a write shows exactly what ERPNext kept, after its own cleaning of the values. Entities such
	as &amp; are shown as the character a person sees; both sides go through the same step."""
	doc = frappe.get_doc(doctype, name)
	fields = ITEM_FIELDS if doctype == "Item" else PARTY_FIELDS[doctype]
	shown = {doc.meta.get_label(field): html.unescape(cstr(doc.get(field))) for field in fields}
	if doctype == "Item":
		shown["item tax templates"] = ", ".join(sorted(row.item_tax_template for row in doc.taxes))
		return shown
	if doctype == "Customer":
		limits = [cstr(row.credit_limit) for row in doc.credit_limits if row.company == company]
		shown[f"credit limit for {company}"] = ", ".join(limits)
	address = doc.get(PRIMARY_ADDRESS[doctype])
	if address:
		stored = frappe.get_doc("Address", address)
		shown["address"] = ", ".join(filter(None, (cstr(stored.get(field)) for field in ADDRESS_FIELDS)))
	else:
		shown["address"] = ""
	contact = doc.get(PRIMARY_CONTACT[doctype])
	stored = frappe.get_doc("Contact", contact) if contact else None
	shown["contact emails"] = ", ".join(row.email_id for row in stored.email_ids) if stored else ""
	shown["contact phones"] = ", ".join(row.phone for row in stored.phone_nos) if stored else ""
	return shown


def plan(batch: Batch, mapping: Mapping) -> list[Outcome]:
	"""Decide, row by row, whether a row creates, updates or is rejected before anything is written.
	Reads the site; writes nothing. Whether an update changes anything is settled by `write`."""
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
		existing = frappe.db.get_value(entity.doctype, {key_field: record.key}, "name")
		problems = (
			_item_problems(site, record, existing)
			if isinstance(record, ItemRecord)
			else _party_problems(site, entity, record, mapping)
		)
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
			outcomes.append(Outcome(result.number, record.key, UPDATE, name=existing, notes=result.notes))
	return outcomes


def _links(doctype: str, name: str) -> list[dict[str, str]]:
	return [{"link_doctype": doctype, "link_name": name}]


def _write_address(
	doctype: str, party: str, title: str, current: str | None, address: Address | None, notes: list[str]
) -> str | None:
	if not address:
		return current
	values = {
		field: getattr(address, attr) for field, attr in ADDRESS_FIELDS.items() if getattr(address, attr)
	}
	if current:
		doc = frappe.get_doc("Address", current)
		if all(cstr(doc.get(field)) == value for field, value in values.items()):
			return current
		others = [link for link in doc.links if (link.link_doctype, link.link_name) != (doctype, party)]
		if others:
			notes.append(
				f"its address {current} is shared with {len(others)} other record(s), so it was left as it is"
			)
			return current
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
	doctype: str,
	party: str,
	record: PartyRecord,
	current: str | None,
	contact: Contact | None,
	notes: list[str],
) -> str | None:
	if not contact:
		return current
	email = contact.email
	if email and not validate_email_address(email):
		notes.append(f"ERPNext does not accept the email '{email}'; contact loaded without it")
		email = ""
	phone = contact.phone
	if phone and not validate_phone_number(phone):
		notes.append(f"ERPNext does not accept the phone number '{phone}'; contact loaded without it")
		phone = ""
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
	changed = False
	# A new email or phone is added and made primary; the ones already there are kept.
	if email and email not in {row.email_id for row in doc.email_ids}:
		for row in doc.email_ids:
			row.is_primary = 0
		doc.add_email(email, is_primary=1)
		changed = True
	if phone and phone not in {row.phone for row in doc.phone_nos}:
		for row in doc.phone_nos:
			row.is_primary_phone = 0
		doc.add_phone(phone, is_primary_phone=1)
		changed = True
	if not current:
		if not (doc.email_ids or doc.phone_nos):
			return None
		doc.insert()
	elif changed:
		doc.save()
	return doc.name


def _write_party(
	entity: Entity, outcome: Outcome, record: PartyRecord, mapping: Mapping, notes: list[str]
) -> str:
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
		doctype, doc.name, record.name, doc.get(PRIMARY_ADDRESS[doctype]), record.address, notes
	)
	contact = _write_contact(
		doctype, doc.name, record, doc.get(PRIMARY_CONTACT[doctype]), record.contact, notes
	)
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


def error_text(error: Exception) -> str:
	"""ERPNext's message without its markup, as one line."""
	text = html.unescape(strip_html_tags(cstr(error)))
	return " ".join(text.split()) or type(error).__name__


def write(batch: Batch, outcomes: list[Outcome], mapping: Mapping) -> list[Outcome]:
	"""Write every create and update, each in its own savepoint. A row ERPNext refuses is undone and
	becomes a rejection; an update that changes nothing is undone and becomes unchanged. The caller
	commits or rolls back the transaction."""
	records = {result.number: result.record for result in batch.results}
	company = mapping.default("company")
	doctype = batch.entity.doctype
	written = []
	for outcome in outcomes:
		if outcome.action not in (CREATE, UPDATE):
			written.append(outcome)
			continue
		record = records[outcome.number]
		savepoint = f"d365_row_{outcome.number}"
		before = _snapshot(doctype, outcome.name, company) if outcome.action == UPDATE else {}
		notes: list[str] = []
		frappe.db.savepoint(savepoint)
		try:
			if isinstance(record, ItemRecord):
				stored = _write_item(outcome, record)
				# The item code is already in the row label; the report shows the item name beside it.
				name = record.name
			else:
				stored = name = _write_party(batch.entity, outcome, record, mapping, notes)
		except Exception as error:
			frappe.db.rollback(save_point=savepoint)
			frappe.db.release_savepoint(savepoint)
			# The refusal is in the report; ERPNext's copy would otherwise be printed again on exit.
			frappe.local.message_log = []
			written.append(
				Outcome(
					outcome.number,
					outcome.key,
					REJECT,
					problems=(f"ERPNext refused it: {error_text(error)}",),
					notes=outcome.notes,
				)
			)
			continue
		action, changes = outcome.action, ()
		if action == UPDATE:
			changes = differences(before, _snapshot(doctype, stored, company))
			if not changes:
				# Nothing ERPNext keeps would differ, so do not touch the record's modified time.
				frappe.db.rollback(save_point=savepoint)
				action = UNCHANGED
		frappe.db.release_savepoint(savepoint)
		written.append(
			Outcome(
				outcome.number,
				outcome.key,
				action,
				name,
				changes,
				outcome.problems,
				(*outcome.notes, *notes),
				record=stored,
			)
		)
	return written


@contextmanager
def _global_search_held():
	"""Keep this process's saves out of Desk's search queue.

	Every save pushes the record's text onto a Redis list at once, outside the transaction
	(`frappe.utils.global_search.update_global_search`), and a scheduled job later writes it to
	`__global_search`. Text from a dry run or a rolled-back row would then be searchable. The site
	config key that function checks is set for this process only; `_index_committed` queues what
	was committed instead."""
	conf = frappe.local.conf
	had, previous = "disable_global_search" in conf, conf.get("disable_global_search")
	conf["disable_global_search"] = 1
	try:
		yield
	finally:
		if had:
			conf["disable_global_search"] = previous
		else:
			conf.pop("disable_global_search", None)


def _index_committed(doctype: str, outcomes: list[Outcome]) -> None:
	"""Queue each created or updated record, and a party's address and contact, for Desk's search."""
	for outcome in outcomes:
		if outcome.action not in (CREATE, UPDATE) or not outcome.record:
			continue
		doc = frappe.get_doc(doctype, outcome.record)
		related = [doc]
		if doctype in PRIMARY_ADDRESS:
			for linked, field in (
				("Address", PRIMARY_ADDRESS[doctype]),
				("Contact", PRIMARY_CONTACT[doctype]),
			):
				if doc.get(field):
					related.append(frappe.get_doc(linked, doc.get(field)))
		for each in related:
			update_global_search(each)


def _repair_item_index(item_codes: list[str]) -> None:
	"""Put ERPNext's item search index back to what the database holds.

	Every Item save re-indexes the item at once (`reindex_item`, an ERPNext on_update hook with no
	switch to hold it), outside the transaction. After a rollback the index can hold a created item
	that no longer exists, or an updated item's text that was undone. Only runs when the index is on.
	"""
	from erpnext.stock.doctype.item.item_search import ItemSearch, queue_item

	search = ItemSearch()
	if not (search.is_search_enabled() and search.index_exists()):
		return
	for code in item_codes:
		if frappe.db.exists("Item", code):
			# ERPNext's own path: it reads the stored item, and drops the index if writing fails.
			queue_item(code)
			continue
		# `index_doc` would raise on a missing item and its handler would drop the whole index.
		try:
			search.remove_doc("Item", code)
		except Exception:
			frappe.log_error("Item search index update failed after a D365 load, dropping the index")
			# The load's own transaction is already over; this keeps only the error log.
			frappe.db.commit()
			search.drop_index()
			return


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
	"""Load one export file. Commits only when `commit` is set and ERPNext accepted every row."""
	ensure_key_fields(entity.doctype)
	batch = read_entity(entity, path.read_bytes(), mapping)
	planned = plan(batch, mapping)
	# Every item a write touches, so the item search index can be put right after a rollback.
	touched = [
		outcome.key if outcome.action == CREATE else outcome.name
		for outcome in planned
		if entity.doctype == "Item" and outcome.action in (CREATE, UPDATE)
	]
	try:
		with _global_search_held():
			outcomes = write(batch, planned, mapping)
	except BaseException:
		frappe.db.rollback()
		_repair_item_index(touched)
		raise
	refused = [
		outcome.label
		for outcome, before in zip(outcomes, planned, strict=True)
		if outcome.action == REJECT and before.action != REJECT
	]
	failure = ""
	if refused and commit:
		failure = f"ERPNext refused {', '.join(refused)}; see Rejected below."
	elif refused:
		# Rows the loader rejects are skipped by a commit; a row ERPNext refuses stops the whole file.
		failure = (
			f"ERPNext refused {', '.join(refused)}. A committed run would roll back the whole file until "
			"that is fixed or the row is removed."
		)
	if commit and not refused:
		frappe.db.commit()
		_index_committed(entity.doctype, outcomes)
	else:
		frappe.db.rollback()
		_repair_item_index(touched)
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
