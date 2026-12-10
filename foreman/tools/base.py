"""What every read tool shares on the Frappe side: allowlists, permissions, fields and references.

Handlers run as the user of the turn (docs/contracts.md section 1.2). Reads go through
`frappe.get_list` and permission-checked documents; nothing here sets `ignore_permissions`.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import frappe
from frappe import _
from frappe.model import default_fields, display_fieldtypes, no_value_fields, table_fields

from foreman.agent.tooling import DocRef, PageContext, ToolError
from foreman.defaults import WRITE_ONLY
from foreman.settings import Config, load_config
from foreman.tools.matching import Choice, TieBreaker, choose
from foreman.tools.shaping import choices_text, like_pattern, match_choice, status_and_indicator

# What a refusal is counted as (ToolResult.refusal): the user's ERPNext permission, or Foreman's
# settings.
PERMISSION = "permission"
ALLOWLIST = "allowlist"
# Standard columns a tool may return or filter on besides the doctype's own fields.
STANDARD_FIELDS = ("name", "creation", "modified", "docstatus")
CANDIDATES = 8
_SKIPPED_TYPES = (
	frozenset(no_value_fields)
	| frozenset(display_fieldtypes)
	| frozenset(table_fields)
	| {
		"Password",
		"Attach Image",
		"Signature",
		"Geolocation",
	}
)


def config() -> Config:
	# One read of the settings per request or job.
	if getattr(frappe.local, "foreman_config", None) is None:
		frappe.local.foreman_config = load_config()
	return frappe.local.foreman_config


def readable_doctypes() -> set[str]:
	"""The record types the read tools may use. A row that only lets Foreman add something (a
	comment) does not make that record type readable."""
	return {name for name in config().allowed_doctypes if name not in WRITE_ONLY}


def resolve_doctype(name: str) -> str:
	"""The allowlisted doctype the model meant, or an error listing the ones it can use."""
	allowed = sorted(readable_doctypes())
	choice = match_choice(name, allowed)
	if choice is None:
		raise ToolError(
			f"{name!r} is not a record type Foreman can read. Use one of: {choices_text(allowed)}.",
			summary=_("Could not read {0}: not available to Foreman").format(name),
			refusal=ALLOWLIST,
		)
	return choice


def resolve_report(name: str) -> str:
	allowed = sorted(config().allowed_reports)
	choice = match_choice(name, allowed)
	if choice is None:
		raise ToolError(
			f"{name!r} is not a report Foreman can run. Use one of: {choices_text(allowed)}.",
			summary=_("Could not run {0}: not available to Foreman").format(name),
			refusal=ALLOWLIST,
		)
	return choice


def no_permission(label: str, *, report: bool = False) -> ToolError:
	what = f"run the {label} report" if report else f"read {label}"
	return ToolError(
		f"The user does not have permission to {what} in ERPNext. Tell them so, and that an "
		"administrator can grant access if they need it. Do not try to get the same data another way.",
		summary=(
			_("Could not run {0}: no permission") if report else _("Could not read {0}: no permission")
		).format(_(label)),
		refusal=PERMISSION,
	)


def require_read(doctype: str) -> None:
	if not frappe.has_permission(doctype, "read"):
		raise no_permission(doctype)


@contextmanager
def expected_failures(label: str, *, report: bool = False) -> Iterator[None]:
	"""Turn Frappe's expected errors into results the model can act on (section 1.2, rule 4)."""
	try:
		yield
	except frappe.PermissionError as error:
		frappe.clear_messages()
		raise no_permission(label, report=report) from error
	except frappe.DoesNotExistError as error:
		frappe.clear_messages()
		raise ToolError(
			f"No {label} was found with that ID. Use search_records to find the right one.",
			summary=_("Could not find {0}").format(_(label)),
		) from error
	except frappe.ValidationError as error:
		frappe.clear_messages()
		message = frappe.utils.strip_html(str(error)) or "ERPNext rejected the request."
		raise ToolError(
			f"ERPNext rejected the request: {message}",
			summary=_("Could not read {0}").format(_(label)),
		) from error


def readable_fields(doctype: str) -> dict[str, Any]:
	"""Fields of `doctype` that hold data and that the user may read, by fieldname.

	A field at a permission level the user lacks is left out, so it is never returned or filtered on.
	"""
	meta = frappe.get_meta(doctype)
	levels = set(meta.get_permlevel_access("read"))
	fields = {}
	for df in meta.fields:
		if df.fieldtype in _SKIPPED_TYPES or df.fieldname in default_fields:
			continue
		if df.permlevel and df.permlevel not in levels and frappe.session.user != "Administrator":
			continue
		fields[df.fieldname] = df
	return fields


def field_label(doctype: str, fieldname: str) -> str:
	if fieldname == "name":
		return _("ID")
	if fieldname in STANDARD_FIELDS:
		return _(fieldname.replace("_", " ").capitalize())
	return _(frappe.get_meta(doctype).get_label(fieldname))


def field_choices(fields: dict[str, Any]) -> list[str]:
	"""Fieldnames in the order a person would look for them: list columns and standard filters first."""
	first = [name for name, df in fields.items() if df.in_list_view or df.in_standard_filter]
	return [*first, *sorted(name for name in fields if name not in first)]


def resolve_field(doctype: str, name: str, fields: dict[str, Any]) -> str:
	"""A fieldname from what the model wrote: the fieldname itself or its label, in any case."""
	if name in fields or name in STANDARD_FIELDS:
		return name
	by_label = {df.label: fieldname for fieldname, df in fields.items() if df.label}
	choice = match_choice(name, [*fields, *STANDARD_FIELDS, *by_label])
	if choice is not None:
		return by_label.get(choice, choice)
	meta = frappe.get_meta(doctype)
	if meta.has_field(name) or meta.get_field(name):
		raise ToolError(
			f"The field {name!r} of {doctype} is restricted for this user. Leave it out.",
			summary=_("Could not read a restricted field of {0}").format(_(doctype)),
			refusal=PERMISSION,
		)
	raise ToolError(
		f"{doctype} has no field {name!r}. Valid fields: {choices_text(field_choices(fields))}.",
		summary=_("Could not read {0}: unknown field").format(_(doctype)),
	)


def select_options(df: Any) -> list[str]:
	return [option for option in (df.options or "").split("\n") if option.strip()]


def select_value(doctype: str, df: Any, value: Any) -> Any:
	"""A Select field's value as ERPNext stores it, matched in any case, or an error listing the options."""
	options = select_options(df)
	if not options or value is None:
		return value
	if isinstance(value, list):
		return [select_value(doctype, df, item) for item in value]
	choice = match_choice(str(value), options)
	if choice is None:
		label = df.label or df.fieldname
		raise ToolError(
			f"{value!r} is not a {label} of {doctype}. Use one of: {choices_text(options)}.",
			summary=_("Could not read {0}: unknown {1}").format(_(doctype), _(label)),
		)
	return choice


def find_record(doctype: str, text: str, fields: list[str] | None = None) -> dict[str, Any]:
	"""The record the model meant: its exact ID, or the one record whose ID or title contains the text.

	Both lookups go through `frappe.get_list`, so a record the user may not read gets the same answer
	as one that does not exist.
	"""
	columns = list(dict.fromkeys([*key_fields(doctype), *(fields or [])]))
	exact = frappe.get_list(doctype, filters={"name": text}, fields=columns, limit=1)
	if exact:
		return exact[0]
	pattern = like_pattern(text)
	title = title_field(doctype)
	or_filters = [["name", "like", pattern]]
	if title:
		or_filters.append([title, "like", pattern])
	matches = frappe.get_list(doctype, fields=columns, or_filters=or_filters, limit=CANDIDATES)
	if len(matches) == 1:
		return matches[0]
	if not matches:
		raise ToolError(
			f"No {doctype} has an ID or name containing {text!r}. Check it with the user, or use "
			f"search_records on {doctype}.",
			summary=_("Could not find {0} {1}").format(_(doctype), text),
		)
	options = "; ".join(
		f"{row['name']} ({row[title]})"
		if title and row.get(title) not in (None, row["name"])
		else str(row["name"])
		for row in matches
	)
	raise ToolError(
		f"Several {doctype} records match {text!r}: {options}. Ask the user which one they mean, or call "
		"again with one ID.",
		summary=_("Found several {0} matching {1}").format(_(doctype), text),
	)


def title_field(doctype: str) -> str | None:
	meta = frappe.get_meta(doctype)
	field = meta.title_field
	return field if field and field != "name" and meta.has_field(field) else None


def has_status(doctype: str) -> bool:
	return frappe.get_meta(doctype).has_field("status")


def key_fields(doctype: str) -> list[str]:
	"""ID, title and status: what identifies a record in any list."""
	fields = ["name"]
	if title := title_field(doctype):
		fields.append(title)
	if has_status(doctype):
		fields.append("status")
	if frappe.get_meta(doctype).is_submittable:
		fields.append("docstatus")
	return fields


def doc_ref(doctype: str, row: dict[str, Any]) -> DocRef:
	title = title_field(doctype)
	status, indicator = status_and_indicator(
		row.get("status"), row.get("docstatus"), bool(frappe.get_meta(doctype).is_submittable)
	)
	return DocRef(
		doctype=doctype,
		name=str(row["name"]),
		title=str(row[title]) if title and row.get(title) else None,
		status=status,
		indicator=indicator,
	)


def count(doctype: str, filters: list[list[Any]], or_filters: list[list[Any]] | None = None) -> int:
	rows = frappe.get_list(
		doctype, filters=filters, or_filters=or_filters, fields=[{"COUNT": "*", "as": "count"}]
	)
	return int(rows[0]["count"]) if rows else 0


def require(*doctypes: str) -> None:
	"""Refuse unless every record type an answer is built from is allowlisted and readable.

	Domain tools refuse outright rather than answer from part of that data.
	"""
	for doctype in doctypes:
		resolve_doctype(doctype)
	for doctype in doctypes:
		require_read(doctype)


NOT_ALLOWED = "not available to Foreman in its settings"
NO_PERMISSION = "the user has no permission in ERPNext"


def unreadable(doctype: str) -> str | None:
	"""Why a supplementary record type cannot be read, or None when it can. A domain tool leaves such
	a part out and names it in the result's `left_out` note, rather than refusing the whole answer."""
	if doctype not in readable_doctypes():
		return NOT_ALLOWED
	if not frappe.has_permission(doctype, "read"):
		return NO_PERMISSION
	return None


class LeftOut:
	"""The parts of an answer withheld, each with its record type and the reason."""

	def __init__(self) -> None:
		self.parts: list[str] = []

	def readable(self, doctype: str, what: str) -> bool:
		reason = unreadable(doctype)
		if reason:
			self.add(what, doctype, reason)
		return reason is None

	def add(self, what: str, doctype: str, reason: str) -> None:
		# Replay shows the note to the person word for word, so it speaks to them.
		because = (
			_("because Foreman's settings don't let it read {0}")
			if reason == NOT_ALLOWED
			else _("because you don't have permission to read {0} in ERPNext")
		)
		self.parts.append(f"{what}, {because.format(doctype)}")

	def note(self) -> str | None:
		return _("Left out: {0}.").format("; ".join(self.parts)) if self.parts else None


def site_today(now: datetime) -> date:
	"""Today where the site is, which is what ERPNext's due dates and end dates mean."""
	return now.astimezone(ZoneInfo(frappe.utils.get_system_timezone())).date()


# Items read to rank for one lookup; far more than any demo text matches.
ITEM_POOL = 50
ITEM_COLUMNS = ["name", "item_name", "stock_uom"]


@dataclass(frozen=True)
class ItemHints:
	"""What else the request says, for telling close items apart (foreman.tools.matching)."""

	page: PageContext | None = None
	supplier: str | None = None
	# A purchase order or purchase request: an item at or below its reorder level is the likelier one.
	buying: bool = False


def item_pool(text: str) -> list[dict[str, Any]]:
	"""Enabled items that could answer `text`: the exact code, items whose code or name contains it,
	and items whose name contains every word of it. The ranking decides between them."""
	exact = frappe.get_list("Item", filters={"name": text}, fields=ITEM_COLUMNS, limit=1)
	if exact:
		return exact
	rows = frappe.get_list(
		"Item",
		fields=ITEM_COLUMNS,
		filters={"disabled": 0},
		or_filters=[["name", "like", like_pattern(text)], ["item_name", "like", like_pattern(text)]],
		order_by="name asc",
		limit=ITEM_POOL,
	)
	words = [word.casefold().removesuffix("s") for word in text.replace(",", " ").split()]
	if words:
		rows += frappe.get_list(
			"Item",
			fields=ITEM_COLUMNS,
			filters=[["disabled", "=", 0], *[["item_name", "like", f"%{word}%"] for word in words]],
			order_by="name asc",
			limit=ITEM_POOL,
		)
	return list({row["name"]: row for row in rows}.values())


def page_items(page: PageContext | None) -> Callable[[list[str]], set[str]]:
	def pick(codes: list[str]) -> set[str]:
		if not page or not page.docname or page.view != "form":
			return set()
		if page.doctype == "Item":
			return {page.docname} & set(codes)
		# Readability first: the page's record type comes from the browser, and one Foreman may not
		# read (or that does not exist) is passed over without a lookup.
		if not page.doctype or unreadable(page.doctype):
			return set()
		try:
			meta = frappe.get_meta(page.doctype)
		except frappe.DoesNotExistError:
			frappe.clear_messages()
			return set()
		if not meta.has_field("items"):
			return set()
		rows = frappe.get_list(
			page.doctype,
			filters={"name": page.docname},
			fields=["items.item_code as item_code"],
			limit=200,
		)
		return {row["item_code"] for row in rows} & set(codes)

	return pick


def supplier_items(supplier: str) -> Callable[[list[str]], set[str]]:
	"""Items that name the supplier: as a supplier of the item, or as its default supplier."""

	def pick(codes: list[str]) -> set[str]:
		rows = frappe.get_list(
			"Item",
			filters={"name": ["in", codes]},
			fields=[
				"name",
				"supplier_items.supplier as listed",
				"item_defaults.default_supplier as default_supplier",
			],
			limit=len(codes) * 20,
		)
		return {row["name"] for row in rows if supplier in (row.get("listed"), row.get("default_supplier"))}

	return pick


def bought_from(supplier: str) -> Callable[[list[str]], set[str]]:
	def pick(codes: list[str]) -> set[str]:
		if unreadable("Purchase Order"):
			return set()
		rows = frappe.get_list(
			"Purchase Order",
			filters=[
				["docstatus", "=", 1],
				["supplier", "=", supplier],
				["Purchase Order Item", "item_code", "in", codes],
			],
			fields=["items.item_code as item_code"],
			limit=500,
		)
		return {row["item_code"] for row in rows} & set(codes)

	return pick


def low_on_stock(codes: list[str]) -> set[str]:
	"""Items whose projected quantity in a reorder warehouse is at or below that rule's level."""
	if unreadable("Bin"):
		return set()
	rules = frappe.get_list(
		"Item",
		filters=[["name", "in", codes], ["Item Reorder", "warehouse", "is", "set"]],
		fields=[
			"name",
			"reorder_levels.warehouse as warehouse",
			"reorder_levels.warehouse_reorder_level as level",
		],
		limit=len(codes) * 10,
	)
	bins = frappe.get_list(
		"Bin",
		filters={"item_code": ["in", codes]},
		fields=["item_code", "warehouse", "projected_qty"],
		limit=len(codes) * 50,
	)
	projected = {(row["item_code"], row["warehouse"]): float(row["projected_qty"] or 0) for row in bins}
	return {
		rule["name"]
		for rule in rules
		if rule.get("warehouse")
		and projected.get((rule["name"], rule["warehouse"]), 0.0) <= float(rule["level"] or 0)
	}


def tie_breakers(hints: ItemHints | None) -> list[TieBreaker]:
	hints = hints or ItemHints()
	breakers = [TieBreaker(page_items(hints.page), "the item on this page")]
	if hints.supplier:
		breakers.append(TieBreaker(supplier_items(hints.supplier), f"an item {hints.supplier} supplies"))
		breakers.append(TieBreaker(bought_from(hints.supplier), f"bought from {hints.supplier} before"))
	if hints.buying:
		breakers.append(TieBreaker(low_on_stock, "the one at or below its reorder level"))
	return breakers


def choose_item(text: str, hints: ItemHints | None = None) -> Choice:
	return choose(text, item_pool(text), tie_breakers(hints))


def match_items(text: str, hints: ItemHints | None = None) -> list[dict[str, Any]]:
	"""Items the model meant by `text`, best first. When one stands out it is the only one;
	otherwise every item that answers the text, so a question about several can cover them all."""
	choice = choose_item(text, hints)
	return [choice.best] if choice.best else choice.ranked


def one_item(text: str, hints: ItemHints | None = None) -> dict[str, Any]:
	"""Exactly one item for `text`, or an error that names the closest few to ask about."""
	return resolve_item(text, hints)[0]


def resolve_item(text: str, hints: ItemHints | None = None) -> tuple[dict[str, Any], str | None]:
	"""One item for `text` and, when it was taken from loose words, the sentence that says which."""
	choice = choose_item(text, hints)
	if choice.best:
		return choice.best, choice.assumption()
	if not choice.ranked:
		raise ToolError(
			f"No item has a code or name containing {text!r}. Check it with the user, or use "
			"search_records on Item.",
			summary=_("Could not find item {0}").format(text),
		)
	offered = choice.offered()
	options = "; ".join(f"{row['item_name']} ({row['name']})" for row in offered)
	more = len(choice.close) - len(offered)
	raise ToolError(
		f"{len(choice.close)} items fit {text!r} equally well: {options}"
		+ (f", and {more} more" if more > 0 else "")
		+ ". Ask the user which one they mean, naming these by their names, or call again with one "
		"item code.",
		summary=_("Found several items matching {0}").format(text),
	)
