"""What every read tool shares on the Frappe side: allowlists, permissions, fields and references.

Handlers run as the user of the turn (docs/contracts.md section 1.2). Reads go through
`frappe.get_list` and permission-checked documents; nothing here sets `ignore_permissions`.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import frappe
from frappe import _
from frappe.model import default_fields, display_fieldtypes, no_value_fields, table_fields

from foreman.agent.tooling import DocRef, ToolError
from foreman.defaults import WRITE_ONLY
from foreman.settings import Config, load_config
from foreman.tools.shaping import choices_text, like_pattern, match_choice, status_and_indicator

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
		)
	return choice


def resolve_report(name: str) -> str:
	allowed = sorted(config().allowed_reports)
	choice = match_choice(name, allowed)
	if choice is None:
		raise ToolError(
			f"{name!r} is not a report Foreman can run. Use one of: {choices_text(allowed)}.",
			summary=_("Could not run {0}: not available to Foreman").format(name),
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
		self.parts.append(f"{what} ({doctype}: {reason})")

	def note(self) -> str | None:
		return ("Left out: " + "; ".join(self.parts) + ".") if self.parts else None


def site_today(now: datetime) -> date:
	"""Today where the site is, which is what ERPNext's due dates and end dates mean."""
	return now.astimezone(ZoneInfo(frappe.utils.get_system_timezone())).date()


def match_items(text: str) -> list[dict[str, Any]]:
	"""Items the model meant by `text`: the exact code, else items whose code or name contains it,
	else items whose name contains every word of it ("M20 bolts" finds "M20 x 60 bolt")."""
	columns = ["name", "item_name", "stock_uom"]
	exact = frappe.get_list("Item", filters={"name": text}, fields=columns, limit=1)
	if exact:
		return exact
	pattern = like_pattern(text)
	rows = frappe.get_list(
		"Item",
		fields=columns,
		filters={"disabled": 0},
		or_filters=[["name", "like", pattern], ["item_name", "like", pattern]],
		order_by="name asc",
		limit=CANDIDATES + 1,
	)
	if rows:
		return rows
	words = [word.casefold().removesuffix("s") for word in text.replace(",", " ").split()]
	if not words:
		return []
	return frappe.get_list(
		"Item",
		fields=columns,
		filters=[["disabled", "=", 0], *[["item_name", "like", f"%{word}%"] for word in words]],
		order_by="name asc",
		limit=CANDIDATES + 1,
	)


def one_item(text: str) -> dict[str, Any]:
	"""Exactly one item for `text`, or an error that lists the candidates."""
	rows = match_items(text)
	if len(rows) == 1:
		return rows[0]
	if not rows:
		raise ToolError(
			f"No item has a code or name containing {text!r}. Check it with the user, or use "
			"search_records on Item.",
			summary=_("Could not find item {0}").format(text),
		)
	options = "; ".join(f"{row['name']} ({row['item_name']})" for row in rows[:CANDIDATES])
	raise ToolError(
		f"Several items match {text!r}: {options}. Ask the user which one they mean, or call again with "
		"one item code.",
		summary=_("Found several items matching {0}").format(text),
	)
