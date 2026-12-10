"""Changing a draft Foreman prepared: a proposal for sign-off, and the change once signed off.

Foreman changes only a draft purchase order, quotation or material request that an executed Foreman
Action created (the same document: same name and creation time), and only its line quantities and
rates, lines added or removed (never the last one) and the dates the create tools set. It never
submits, cancels, amends or deletes, and never touches a document it did not prepare
(docs/adr/0012-changing-drafts-foreman-prepared.md).

Who may change one: any Foreman User whom ERPNext lets write that document. Foreman checks ERPNext's
own write permission on the document before preparing the change, and the save at sign-off runs as
the signing user, so ERPNext checks it again; `ignore_permissions` is never set.

Like a new draft, the change is proposed first: the draft is loaded, changed and saved inside a
savepoint that is always rolled back, so the docket's "after" figures are ERPNext's own. The pending
Foreman Action keeps the tool input, the resolved change, the draft's `modified` time when the change
was prepared, and a digest of the changed draft.

Signing off (`foreman.api.confirm_action`) checks the draft still exists, is still a draft and has
not been modified since the docket was prepared; then works the change out again as the signing user
and refuses if it would differ; then saves it in a savepoint and compares the result with the digest.
"""

import copy
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

import frappe
from frappe import _
from frappe.desk.form.linked_with import capture_pending_side_effects, discard_side_effects_since

from foreman.access import store_writes
from foreman.agent import actions
from foreman.agent.tooling import DocRef, ToolContext, ToolError, ToolResult
from foreman.codec import dumps, loads
from foreman.store import ACTION
from foreman.times import from_db, to_db
from foreman.tools import diff, domain, writes
from foreman.tools.base import (
	ALLOWLIST,
	PERMISSION,
	ItemHints,
	config,
	expected_failures,
	require,
	resolve_item,
	site_today,
)
from foreman.tools.inputs import ProposeDraftChangesInput
from foreman.tools.shaping import status_and_indicator

TOOL = "propose_draft_changes"
DRY_RUN_SAVEPOINT = "foreman_change_proposal"
WRITE_SAVEPOINT = "foreman_change"
# What signing off compares and hashes: the change as resolved, never the model's words.
SAVED_KEYS = ("doctype", "name", "modified", "lines", "header")
NOUNS = {
	"Purchase Order": "purchase order",
	"Quotation": "quotation",
	"Material Request": "material request",
}


@dataclass
class Change:
	"""A change to one draft, resolved and ready to dry-run or apply."""

	doctype: str
	name: str
	modified: str
	# Each op: {"op": "set", "row", "item_code", "qty"?, "rate"?}, {"op": "remove", "row", "item_code"}
	# or {"op": "add", "item_code", "values": the new row}.
	lines: list[dict[str, Any]]
	# Header dates to set: schedule_date (and every line's) or valid_till.
	header: dict[str, str]
	before: list[diff.Line]
	priced: bool
	assumptions: list[str] = field(default_factory=list)
	warnings: list[str] = field(default_factory=list)
	notes: list[str] = field(default_factory=list)
	# Per added line, in order: where its rate came from.
	rate_sources: list[writes.RateSource | None] = field(default_factory=list)
	# Rates the user gave, by item code, to check ERPNext kept them.
	given_rates: dict[str, float] = field(default_factory=dict)
	quantities: list[tuple[str, float]] = field(default_factory=list)

	@property
	def noun(self) -> str:
		return _(NOUNS[self.doctype])

	def saved(self) -> dict[str, Any]:
		"""Exactly what will be applied; its hash is what the user signs off."""
		return {
			"doctype": self.doctype,
			"name": self.name,
			"modified": self.modified,
			"lines": self.lines,
			"header": self.header,
		}


def docket_unit(uom: str | None) -> str:
	"""A count reads "2,000 ea" on a docket, as on the create docket."""
	return domain.unit_word(uom) or ("ea" if uom in ("Nos", "Unit") else uom or "")


def refuse_other(asked: str) -> ToolError:
	return ToolError(
		f"{diff.unsupported_message(asked)} Tell the user so in one or two sentences.",
		summary=_("Could not prepare that change"),
	)


def writable_types() -> list[str]:
	"""The record types whose drafts Foreman may change: on the hard list, and allowed both to be
	created and to be updated in Foreman Settings. Turning drafting off turns changing off too."""
	allowed = config().allowed_doctypes
	return sorted(
		doctype
		for doctype in actions.UPDATABLE
		if (row := allowed.get(doctype)) is not None and row.allow_create and row.allow_update
	)


def not_writable(what: str) -> ToolError:
	return ToolError(
		f"Foreman is not allowed to change {what} in its settings. Tell the user they can change the draft "
		"in ERPNext themselves, or ask an administrator to allow it in Foreman Settings.",
		summary=_("Could not prepare a change: not available to Foreman"),
		refusal=ALLOWLIST,
	)


def conversation_drafts(session: str) -> list[tuple[str, str]]:
	"""The drafts Foreman wrote in this conversation, created or changed, newest first. A draft that
	has since been discarded or deleted is skipped."""
	rows = frappe.get_all(
		ACTION,
		filters={
			"session": session,
			"status": actions.EXECUTED,
			"result_doctype": ["in", sorted(actions.UPDATABLE)],
		},
		fields=["result_doctype", "result_name", "result_creation"],
		order_by="decided_at desc, creation desc",
		limit=50,
	)
	found: list[tuple[str, str]] = []
	for row in rows:
		key = (row["result_doctype"], row["result_name"])
		if key in found:
			continue
		# The same document, not a later one that took a discarded draft's name.
		created = frappe.db.get_value(*key, "creation")
		if created and from_db(created) == from_db(row["result_creation"]):
			found.append(key)
	return found


def holds(doctype: str, name: str, items: list[str]) -> bool:
	"""Whether the draft has a line for each item named, as far as the user may read it."""
	if not items:
		return True
	if not frappe.has_permission(doctype, "read", doc=name):
		return False
	lines = lines_of(frappe.get_doc(doctype, name))
	try:
		return all(diff.match_lines(item, lines) for item in items)
	except ToolError:
		# Several lines fit: this draft has the item, and the change itself asks which line.
		return True


def locate(text: str | None, ctx: ToolContext, lines: list[Any], assumptions: list[str]) -> tuple[str, str]:
	"""The record type and name of the draft to change. With none named, the latest draft of this
	conversation that has every item the change names; never one that would need a line added."""
	if not text or not text.strip():
		drafts = conversation_drafts(ctx.session_id)
		if not drafts:
			raise ToolError(
				"There is no draft from this conversation to change: none was signed off, or it has since "
				"been discarded or deleted. Ask the user which draft to change, by its ID.",
				summary=_("No draft to change"),
			)
		named = [line.item for line in lines if not line.add]
		for doctype, name in drafts:
			if holds(doctype, name, named):
				assumptions.append(
					f"The draft signed off last in this conversation, {name}."
					if (doctype, name) == drafts[0]
					else f"The latest draft in this conversation with {', '.join(named)}, {name}."
				)
				return doctype, name
		raise ToolError(
			f"No draft from this conversation has {', '.join(named)}: "
			f"{', '.join(name for _doctype, name in drafts)}. Ask the user which draft they mean, or "
			"whether to add it to one.",
			summary=_("Which draft?"),
		)
	name = text.strip()
	# Existence is only looked at where the user may read, so a missing name and an unreadable one get
	# the same answer.
	for doctype in sorted(actions.UPDATABLE):
		if (
			frappe.has_permission(doctype, "read")
			and frappe.db.exists(doctype, name)
			and frappe.has_permission(doctype, "read", doc=name)
		):
			return doctype, name
	raise ToolError(
		f"There is no purchase order, quotation or material request called {name!r}. Foreman can change "
		"only those, and only drafts it prepared. If it is another kind of document, the user can edit it "
		"in ERPNext.",
		summary=_("Could not find a draft called {0}").format(name),
	)


def prepared_by_foreman(doctype: str, name: str, creation: Any) -> bool:
	"""Whether an executed Foreman Action created this very document (same name and creation time,
	so a later document that took a deleted draft's name does not count). Read from Foreman's own
	audit log, whoever signed the draft off."""
	rows = frappe.get_all(
		ACTION,
		filters={
			"kind": "Create",
			"status": actions.EXECUTED,
			"result_doctype": doctype,
			"result_name": name,
		},
		fields=["result_creation"],
	)
	created = from_db(creation)
	return any(from_db(row["result_creation"]) == created for row in rows)


def lines_of(doc: Any) -> list[diff.Line]:
	return [
		diff.Line(
			row=row.name,
			item_code=row.item_code,
			item_name=row.item_name or row.item_code,
			qty=float(row.qty or 0),
			unit=docket_unit(row.uom),
			rate=float(row.rate or 0) if doc.meta.has_field("grand_total") else None,
			amount=float(row.amount or 0) if doc.meta.has_field("grand_total") else None,
		)
		for row in doc.items
	]


def shared(values: list[Any]) -> Any:
	unique = list(dict.fromkeys(value for value in values if value))
	return unique[0] if len(unique) == 1 else None


def added_row(doc: Any, item: dict[str, Any], quantity: float, rate: float | None, change: Change) -> dict:
	"""A new line for the draft, set up as its create tool would: the item's name, description and
	unit, the draft's date, and the warehouse and project its other lines share."""
	row = writes.item_row(item, quantity)
	rows = list(doc.items)
	if change.doctype == "Quotation":
		row["rate"] = rate
		return row
	row["schedule_date"] = str(doc.schedule_date)
	warehouse, why = added_warehouse(item, rows)
	if item["is_stock_item"] and not warehouse:
		raise ToolError(
			f"{writes.item_label(item)} has no default warehouse and the draft's lines do not share one. "
			"Ask the user which warehouse it is for; they can add the line in ERPNext.",
			summary=_("Could not add {0}: which warehouse?").format(item["name"]),
		)
	if warehouse:
		row["warehouse"] = warehouse
		change.assumptions.append(f"{item['name']} goes to {warehouse}, {why}.")
	if change.doctype == "Purchase Order":
		row["rate"] = rate
	else:
		if project := shared([r.get("project") for r in rows]):
			row["project"] = project
		if source := doc.get("set_from_warehouse"):
			row["from_warehouse"] = source
	return row


def added_warehouse(item: dict[str, Any], rows: list[Any]) -> tuple[str | None, str]:
	"""Where a new line goes and why: the warehouse the draft's lines share, else the item's default,
	else the warehouse its reorder level is kept for."""
	if together := shared([r.get("warehouse") for r in rows]):
		return together, "as the draft's other lines do"
	if item.get("default_warehouse"):
		return item["default_warehouse"], "the item's default warehouse"
	if item.get("reorder_warehouse"):
		return item["reorder_warehouse"], "where its reorder level is kept"
	return None, ""


def quantity_checks(code: str, quantity: float, doc: Any, change: Change) -> None:
	"""The warnings `propose_purchase_order` gives for a quantity, for a changed purchase order line:
	far more than usual from this supplier, and still below the reorder level (or a note that it
	clears it)."""
	item = writes.item_details([code], doc.company).get(code)
	if not item:
		return
	unit = item["stock_uom"]
	history = writes.recent_orders(code, doc.supplier)
	if history and actions.quantity_unusual(quantity, [order.stock_qty for order in history]):
		largest = max(order.stock_qty for order in history)
		change.warnings.append(
			f"{domain.show_qty(quantity, unit)} of {code} is more than three times the largest of the last "
			f"{len(history)} orders ({domain.show_qty(largest, unit)})."
		)
	warning, note = writes.reorder_check(item, quantity, "This order")
	change.warnings += [warning] if warning else []
	change.notes += [note] if note else []


def purchase_rate(item: dict[str, Any], doc: Any, given: float | None, today: Any) -> writes.RateSource:
	"""A new purchase order line's rate, found as `propose_purchase_order` finds it."""
	code, unit, supplier = item["name"], item["stock_uom"], doc.supplier
	if given is not None:
		return writes.RateSource("given", given)
	price_list = doc.get("buying_price_list") or frappe.db.get_value(
		"Supplier", supplier, "default_price_list"
	)
	listed = writes.price_list_rate(code, unit, price_list, today, ("supplier", supplier))
	if listed and listed[1]:
		return writes.RateSource("party_price", listed[0], price_list, supplier)
	history = writes.recent_orders(code, supplier)
	if history:
		return writes.RateSource(
			"last_order", history[0].rate, party=supplier, order=history[0].order, order_date=history[0].date
		)
	if listed:
		return writes.RateSource("list_price", listed[0], price_list, supplier)
	raise ToolError(
		f"There is no price for {writes.item_label(item)} from {supplier}: no price list rate and no earlier "
		"order. Ask the user for the rate.",
		summary=_("Could not add {0}: no price").format(code),
	)


def selling_rate(item: dict[str, Any], doc: Any, given: float | None, today: Any) -> writes.RateSource:
	code, unit, customer = item["name"], item["stock_uom"], doc.party_name
	if given is not None:
		return writes.RateSource("given", given)
	price_list = doc.get("selling_price_list")
	listed = writes.price_list_rate(code, unit, price_list, today, ("customer", customer))
	if not listed:
		raise ToolError(
			f"{writes.item_label(item)} has no price in the {price_list} price list. Ask the user for the rate.",
			summary=_("Could not add {0}: no price").format(code),
		)
	return writes.RateSource("party_price" if listed[1] else "list_price", listed[0], price_list, customer)


def rate_warning(code: str, unit: str, rate: float, doc: Any, currency: str, today: Any) -> str | None:
	"""A rate the user gave that is far from the last order (buying) or the price list (selling)."""
	if doc.doctype == "Purchase Order":
		history = writes.recent_orders(code, doc.supplier)
		if not history:
			return None
		reference, against = history[0].rate, f"the last order from {doc.supplier}"
	else:
		listed = writes.price_list_rate(
			code, unit, doc.get("selling_price_list"), today, ("customer", doc.party_name)
		)
		if not listed:
			return None
		reference, against = listed[0], f"the {doc.get('selling_price_list')} price"
	difference = actions.rate_differs(rate, reference)
	if difference is None:
		return None
	return (
		f"The rate for {code}, {domain.show_rate(rate, unit, currency)}, is {abs(round(difference, 1))}% "
		f"{'above' if difference > 0 else 'below'} {against} at {domain.show_rate(reference, unit, currency)}."
	)


def build_change(tool_input: ProposeDraftChangesInput, ctx: ToolContext) -> Change:
	"""Work out the change, refusing anything Foreman will not do, before anything is saved."""
	if tool_input.other and tool_input.other.strip():
		raise refuse_other(tool_input.other)
	types = writable_types()
	if not types:
		raise not_writable("drafts")
	assumptions: list[str] = []
	doctype, name = locate(tool_input.document, ctx, tool_input.lines, assumptions)
	noun = NOUNS[doctype]
	if doctype not in types:
		raise not_writable(f"{noun}s")
	if not frappe.has_permission(doctype, "read", doc=name):
		raise writes.no_access(doctype, name, f"change to the {noun}")
	doc = frappe.get_doc(doctype, name)
	if not prepared_by_foreman(doctype, name, doc.creation):
		raise ToolError(
			f"Foreman did not prepare {name}, so it will not change it. Tell the user they can edit it in "
			"ERPNext themselves.",
			summary=_("Foreman did not prepare {0}").format(name),
		)
	if doc.docstatus == 1:
		raise ToolError(
			f"{name} has been submitted, so Foreman cannot change it. Tell the user that to change a submitted "
			f"{noun} they cancel and amend it in ERPNext.",
			summary=_("{0} is submitted").format(name),
		)
	if doc.docstatus == 2:
		raise ToolError(
			f"{name} has been cancelled, so Foreman cannot change it. Tell the user they can amend it in "
			"ERPNext, which makes a new draft.",
			summary=_("{0} is cancelled").format(name),
		)
	if not frappe.has_permission(doctype, "write", doc=doc):
		raise ToolError(
			f"The user does not have permission to change {name} in ERPNext. Tell them so, and that whoever "
			"may edit it can make the change, or an administrator can grant access.",
			summary=_("No permission to change {0}").format(name),
			refusal=PERMISSION,
		)
	priced = doctype != "Material Request"
	change = Change(
		doctype=doctype,
		name=name,
		modified=str(doc.modified),
		lines=[],
		header={},
		before=lines_of(doc),
		priced=priced,
		assumptions=assumptions,
	)
	today = site_today(ctx.now)
	currency = doc.get("currency") or ctx.user.currency
	with expected_failures(f"{noun}s"):
		resolve_lines(tool_input, doc, change, today, currency)
		resolve_dates(tool_input, doc, change, today)
	if not change.lines and not change.header:
		raise ToolError(
			"The request changes nothing on the draft: the quantities, rates and dates asked for are what it "
			"already has. Tell the user.",
			summary=_("Nothing to change on {0}").format(name),
		)
	return change


def resolve_lines(
	tool_input: ProposeDraftChangesInput, doc: Any, change: Change, today: Any, currency: str
) -> None:
	noun = NOUNS[change.doctype]
	seen: set[str] = set()
	removed: set[str] = set()
	added = 0
	for line in tool_input.lines:
		request = diff.Request(line.item, line.quantity, line.rate, line.remove, line.add)
		found = diff.match_lines(line.item, change.before)
		diff.check_request(request, found, priced=change.priced, noun=noun)
		if found:
			current = found[0]
			if current.item_code in seen:
				raise ToolError(
					f"{current.item_code} is named twice in the change. Call again with one change per line.",
					summary=_("{0} named twice").format(current.item_code),
				)
			seen.add(current.item_code)
			if request.remove:
				removed.add(current.row)
				change.lines.append({"op": "remove", "row": current.row, "item_code": current.item_code})
				continue
			op: dict[str, Any] = {"op": "set", "row": current.row, "item_code": current.item_code}
			if request.quantity is not None and not diff.same(request.quantity, current.qty):
				op["qty"] = request.quantity
				change.quantities.append((current.item_code, request.quantity))
				if change.doctype == "Purchase Order":
					quantity_checks(current.item_code, request.quantity, doc, change)
			if request.rate is not None and not diff.same(request.rate, current.rate):
				op["rate"] = request.rate
				change.given_rates[current.item_code] = request.rate
				unit = next(r.uom for r in doc.items if r.name == current.row)
				if warning := rate_warning(current.item_code, unit, request.rate, doc, currency, today):
					change.warnings.append(warning)
			if len(op) > 3:
				change.lines.append(op)
			continue
		require("Item")
		hints = ItemHints(supplier=doc.get("supplier"), buying=change.doctype != "Quotation")
		item_row, assumed = resolve_item(request.item.strip(), hints)
		if item_row["name"] in seen or any(item_row["name"] == old.item_code for old in change.before):
			raise ToolError(
				f"{item_row['name']} is already on the draft or named twice in the change. Call again with "
				"one change for that line.",
				summary=_("{0} named twice").format(item_row["name"]),
			)
		seen.add(item_row["name"])
		if assumed:
			change.assumptions.append(assumed)
		item = writes.item_details([item_row["name"]], doc.company)[item_row["name"]]
		add_line(item, request, doc, change, today)
		added += 1
	diff.check_remaining(change.before, removed, added, noun)


def add_line(item: dict[str, Any], request: diff.Request, doc: Any, change: Change, today: Any) -> None:
	quantity = float(request.quantity or 0)
	rate = None
	source = None
	if change.doctype == "Purchase Order":
		if not item["is_purchase_item"]:
			raise ToolError(
				f"{writes.item_label(item)} is not bought in, so it cannot go on a purchase order.",
				summary=_("Could not add {0}: not a purchase item").format(item["name"]),
			)
		source = purchase_rate(item, doc, request.rate, today)
	elif change.doctype == "Quotation":
		if not item["is_sales_item"]:
			raise ToolError(
				f"{writes.item_label(item)} is not a sales item, so it cannot be quoted.",
				summary=_("Could not add {0}: not sold").format(item["name"]),
			)
		source = selling_rate(item, doc, request.rate, today)
	elif not item["is_stock_item"]:
		raise ToolError(
			f"{writes.item_label(item)} is not a stock item, so it cannot go on a material request.",
			summary=_("Could not add {0}: not stocked").format(item["name"]),
		)
	if source is not None:
		rate = source.rate
		if source.kind == "given":
			change.given_rates[item["name"]] = source.rate
	change.rate_sources.append(source)
	change.quantities.append((writes.item_label(item), quantity))
	change.lines.append(
		{"op": "add", "item_code": item["name"], "values": added_row(doc, item, quantity, rate, change)}
	)


def resolve_dates(tool_input: ProposeDraftChangesInput, doc: Any, change: Change, today: Any) -> None:
	noun = NOUNS[change.doctype]
	if tool_input.required_by:
		if change.doctype == "Quotation":
			raise ToolError(
				"A quotation has no required-by date. To change how long it is valid, give valid_days.",
				summary=_("A quotation has no required-by date"),
			)
		when = writes.parse_date(tool_input.required_by, today, "the required-by date")
		if when is not None and str(when) != str(doc.schedule_date):
			change.header["schedule_date"] = when.isoformat()
	if tool_input.valid_days:
		if change.doctype != "Quotation":
			raise ToolError(
				f"A {noun} has no validity. To change when it is needed, give required_by.",
				summary=_("A {0} has no validity").format(noun),
			)
		when = today + timedelta(days=tool_input.valid_days)
		if str(when) != str(doc.get("valid_till")):
			change.header["valid_till"] = when.isoformat()
			change.assumptions.append(f"Valid for {domain.plural(tool_input.valid_days, 'day')} from today.")


def apply(change: Change, doc: Any) -> Any:
	"""Change the loaded draft and save it as the user; ERPNext validates and recalculates it."""
	rows = {row.name: row for row in doc.items}
	for op in change.lines:
		if op["op"] == "set":
			row = rows[op["row"]]
			if "qty" in op:
				row.qty = op["qty"]
			if "rate" in op:
				row.rate = op["rate"]
		elif op["op"] == "remove":
			doc.remove(rows[op["row"]])
		else:
			doc.append("items", copy.deepcopy(op["values"]))
	for index, row in enumerate(doc.items, start=1):
		row.idx = index
	for key, value in change.header.items():
		doc.set(key, value)
		if key == "schedule_date":
			for row in doc.items:
				row.schedule_date = value
	doc.save()
	return doc


def figures(doc: Any) -> list[tuple[str, float]]:
	if not doc.meta.has_field("grand_total"):
		return []
	rows = [(_("Subtotal"), float(doc.net_total or 0))]
	rows += [
		(tax.description or tax.account_head, float(tax.tax_amount or 0)) for tax in doc.get("taxes") or []
	]
	rows.append((_("Total"), float(doc.grand_total or 0)))
	return rows


@dataclass
class DryRun:
	before_header: dict[str, Any]
	before_totals: list[tuple[str, float]]
	after_header: dict[str, Any]
	after_totals: list[tuple[str, float]]
	after_lines: list[diff.Line]
	after_rows: list[Any]
	digest: dict[str, Any]
	status: tuple[str | None, str | None]
	party: tuple[str, str] | None
	currency: str


def dry_run(change: Change) -> DryRun:
	"""Apply and save the change inside a savepoint that is always rolled back, and read what ERPNext
	made of it. The document cache is cleared afterwards so nothing remembers the trial."""
	effects = capture_pending_side_effects()
	frappe.db.savepoint(DRY_RUN_SAVEPOINT)
	try:
		doc = frappe.get_doc(change.doctype, change.name)
		header = {key: doc.get(key) for key in ("schedule_date", "valid_till")}
		before_totals = figures(doc)
		status = status_and_indicator(doc.get("status"), doc.docstatus, True)
		party = (
			("Supplier", doc.supplier)
			if change.doctype == "Purchase Order"
			else ("Customer", doc.party_name)
			if change.doctype == "Quotation"
			else None
		)
		apply(change, doc)
		return DryRun(
			before_header=header,
			before_totals=before_totals,
			after_header={key: doc.get(key) for key in ("schedule_date", "valid_till")},
			after_totals=figures(doc),
			after_lines=lines_of(doc),
			after_rows=list(doc.items),
			digest=writes.digest(doc),
			status=status,
			party=party,
			currency=doc.get("currency") or "",
		)
	finally:
		frappe.db.rollback(save_point=DRY_RUN_SAVEPOINT)
		discard_side_effects_since(effects)
		frappe.clear_document_cache(change.doctype, change.name)


def date_field(label: str, after: Any, before: Any) -> dict[str, Any]:
	field_: dict[str, Any] = {"label": label, "value": str(after) if after else None, "type": "date"}
	if str(after or "") != str(before or ""):
		field_["previous"] = str(before) if before else None
	return field_


def preview(change: Change, run: DryRun, saved_hash: str, today: Any) -> dict[str, Any]:
	"""The docket for a change, in the shape of docs/contracts.md section 4.1 with kind `update`."""
	noun = change.noun
	removed = {op["row"] for op in change.lines if op["op"] == "remove"}
	rows, unchanged = diff.line_rows(change.before, run.after_lines, removed, priced=change.priced)
	fields: list[dict[str, Any]] = [writes.doc_field(_("Draft"), change.doctype, change.name, change.name)]
	if run.party:
		fields.append(writes.doc_field(_(run.party[0]), run.party[0], run.party[1]))
	if change.doctype == "Quotation":
		fields.append(
			date_field(_("Valid until"), run.after_header["valid_till"], run.before_header["valid_till"])
		)
	else:
		fields.append(
			date_field(
				_("Required by"), run.after_header["schedule_date"], run.before_header["schedule_date"]
			)
		)
	columns = [
		{"key": "item", "label": _("Item"), "type": "text", "sub_key": "code"},
		{"key": "qty", "label": _("Qty"), "type": "number", "unit_key": "unit"},
	]
	if change.priced:
		columns += [
			{"key": "rate", "label": _("Rate"), "type": "currency"},
			{"key": "amount", "label": _("Amount"), "type": "currency"},
		]
	assumptions = list(change.assumptions)
	warnings = list(change.warnings)
	known = {line.row for line in change.before}
	added_rows = [row for row in run.after_rows if row.name not in known]
	for source, row in zip(change.rate_sources, added_rows, strict=False):
		if source is not None:
			assumptions.append(writes.rate_assumption(source, row, run.currency, today))
	for row in run.after_rows:
		asked = change.given_rates.get(row.item_code)
		if asked is not None and not diff.same(asked, row.rate):
			warnings.append(
				f"ERPNext kept the rate for {row.item_code} at "
				f"{domain.show_rate(row.rate, row.uom, run.currency)}, not the "
				f"{domain.show_rate(asked, row.uom, run.currency)} asked for."
			)
	totals = diff.total_rows(run.before_totals, run.after_totals) if change.priced else []
	return {
		"kind": "update",
		"doctype": change.doctype,
		"title": _("Change to {0}").format(noun),
		"noun": noun,
		"target": {
			"doctype": change.doctype,
			"name": change.name,
			"title": run.party[1] if run.party else None,
			"status": run.status[0],
			"indicator": run.status[1],
		},
		"fields": fields,
		"items": {"columns": columns, "rows": rows, "unchanged": unchanged} if rows else None,
		"totals": totals,
		"currency": run.currency if change.priced else None,
		"notice": None,
		"notes": [_("The {0} stays a draft. Nothing is submitted.").format(noun), *change.notes],
		"primary_label": _("Update draft {0}").format(noun),
		"done_label": _("Draft {0} updated").format(noun),
		"warnings": list(dict.fromkeys(warnings)),
		"assumptions": list(dict.fromkeys(assumptions)),
		"payload_hash": saved_hash,
	}


def model_summary(change: Change, docket: dict[str, Any], run: DryRun) -> list[str]:
	parts = diff.describe((docket.get("items") or {}).get("rows") or [], run.currency)
	for field_ in docket["fields"]:
		if "previous" in field_:
			before = domain.show_date(field_["previous"]) if field_["previous"] else "none"
			after = domain.show_date(field_["value"]) if field_["value"] else "none"
			parts.append(f"{field_['label'].lower()} from {before} to {after}")
	text = f"Change to draft {change.noun} {change.name} ready for sign-off: " + "; ".join(parts)
	if run.after_totals:
		text += (
			f"; total from {domain.show_money(run.before_totals[-1][1], run.currency)} to "
			f"{domain.show_money(run.after_totals[-1][1], run.currency)} including tax"
		)
	return [text + f". The {change.noun} stays a draft."]


def propose_draft_changes(tool_input: ProposeDraftChangesInput, ctx: ToolContext) -> ToolResult:
	"""Work out, check and dry-run a change to a draft, then store the pending action."""
	change = build_change(tool_input, ctx)
	writes.check_limits(ctx)
	caps = config().caps
	over = _("Could not prepare the change: over Foreman's limits")
	if problem := actions.cap_problem(change.quantities, caps):
		raise ToolError(problem, summary=over)
	count = len(change.before) + sum({"add": 1, "remove": -1}.get(op["op"], 0) for op in change.lines)
	if count > caps.max_lines:
		raise ToolError(
			f"The draft would have {count} lines; a proposal can have at most {caps.max_lines}. Tell the user "
			"they can add the lines in ERPNext.",
			summary=over,
		)
	try:
		run = dry_run(change)
	except frappe.PermissionError as error:
		frappe.clear_messages()
		raise ToolError(
			f"The user does not have permission to change {change.name} in ERPNext. Tell them so.",
			summary=_("No permission to change {0}").format(change.name),
			refusal=PERMISSION,
		) from error
	except frappe.ValidationError as error:
		frappe.clear_messages()
		message = writes.sentence(frappe.utils.strip_html(str(error))) or "ERPNext rejected the change."
		raise ToolError(
			f"ERPNext rejected the change to {change.name}: {message} Tell the user, and ask how to change it.",
			summary=_("ERPNext rejected the change to {0}").format(change.name),
		) from error
	currency = run.currency or ctx.user.currency
	if run.after_totals:
		total = run.after_totals[-1][1]
		if problem := actions.value_problem(
			total, domain.show_money(total, currency), domain.show_money(caps.max_value, currency), caps
		):
			raise ToolError(problem, summary=_("Could not prepare the change: over Foreman's limits"))
	saved = change.saved()
	saved_hash = actions.payload_hash(saved)
	docket = preview(change, run, saved_hash, site_today(ctx.now))
	payload = {"tool": TOOL, "input": tool_input.model_dump(mode="json"), **saved, "check": run.digest}
	writes.supersede_pending(ctx.session_id)
	with store_writes():
		action = frappe.get_doc(
			{
				"doctype": ACTION,
				"session": ctx.session_id,
				"turn": ctx.turn_id,
				"call_id": ctx.call_id,
				"user": ctx.user.user,
				"tool_name": TOOL,
				"kind": "Update",
				"reference_doctype": change.doctype,
				"status": actions.PENDING,
				"expires_at": to_db(actions.expiry(ctx.now, config().action_expiry_minutes)),
				"payload": dumps(payload),
				"payload_hash": saved_hash,
				"preview": dumps(docket),
			}
		).insert(ignore_permissions=True)
	return ToolResult(
		content=actions.model_content(
			action_id=action.name,
			title=docket["title"],
			summary=model_summary(change, docket, run),
			assumptions=docket["assumptions"],
			warnings=docket["warnings"],
			note=actions.UPDATE_NOTE,
		),
		summary=_("Prepared a change to {0} for your sign-off").format(change.name),
		refs=(
			DocRef(
				doctype=change.doctype,
				name=change.name,
				title=run.party[1] if run.party else None,
				status=run.status[0],
				indicator=run.status[1],
			),
		),
		action_id=action.name,
	)


def stale(name: str) -> str:
	return _(
		"Someone changed {0} after this change was prepared, so nothing was changed. Ask Foreman to prepare "
		"the change again."
	).format(name)


def execute(row: Any, ctx: ToolContext, registry: Any) -> Any:
	"""Apply the change an action proposed, as the signing user, after checking the draft is still the
	one the docket was prepared from. Raises `writes.Changed`, `writes.Denied` or `writes.Rejected`;
	the caller holds the action's row lock and owns the transaction."""
	payload = loads(row.payload, {}) or {}
	saved = {key: payload.get(key) for key in SAVED_KEYS}
	if actions.payload_hash(saved) != row.payload_hash:
		raise writes.Changed(
			_("The stored change does not match what you were shown, so nothing was changed.")
		)
	doctype, name = saved["doctype"], saved["name"]
	current = frappe.db.get_value(doctype, name, ["docstatus", "modified"], as_dict=True)
	if not current:
		raise writes.Changed(_("{0} no longer exists, so nothing was changed.").format(name))
	if int(current.docstatus or 0) != 0:
		raise writes.Changed(
			_("{0} is no longer a draft, so nothing was changed. Foreman changes drafts only.").format(name)
		)
	if str(current.modified) != saved["modified"]:
		raise writes.Changed(stale(name))
	spec = registry.get(row.tool_name)
	try:
		tool_input = spec.input_model.model_validate({**(payload.get("input") or {}), "document": name})
		change = build_change(tool_input, ctx)
	except ToolError as error:
		frappe.clear_messages()
		if isinstance(error, writes.AccessError) or "permission" in error.message:
			raise writes.Denied(
				_("{0} Nothing was changed.").format(writes.sentence(error.summary or error.message))
			) from error
		raise writes.Rejected(error.message) from error
	if actions.payload_hash(change.saved()) != row.payload_hash:
		raise writes.Changed(
			_(
				"Prices or item details for this change have moved since it was prepared, so nothing was "
				"changed. Ask Foreman to prepare the change again."
			)
		)
	effects = capture_pending_side_effects()
	frappe.db.savepoint(WRITE_SAVEPOINT)
	try:
		doc = apply(change, frappe.get_doc(doctype, name))
		if not actions.same_figures(payload.get("check"), writes.digest(doc)):
			raise writes.Changed(
				_(
					"ERPNext now works this change out differently from the docket, so nothing was changed. "
					"Ask Foreman to prepare the change again."
				)
			)
	except writes.Changed:
		frappe.db.rollback(save_point=WRITE_SAVEPOINT)
		discard_side_effects_since(effects)
		frappe.clear_document_cache(doctype, name)
		raise
	except frappe.PermissionError as error:
		frappe.db.rollback(save_point=WRITE_SAVEPOINT)
		discard_side_effects_since(effects)
		frappe.clear_document_cache(doctype, name)
		frappe.clear_messages()
		raise writes.Denied(
			_("You don't have permission to change {0} in ERPNext, so nothing was changed.").format(name)
		) from error
	except frappe.ValidationError as error:
		frappe.db.rollback(save_point=WRITE_SAVEPOINT)
		discard_side_effects_since(effects)
		frappe.clear_document_cache(doctype, name)
		frappe.clear_messages()
		raise writes.Rejected(
			writes.sentence(frappe.utils.strip_html(str(error))) or _("ERPNext rejected the change.")
		) from error
	frappe.db.release_savepoint(WRITE_SAVEPOINT)
	return doc
