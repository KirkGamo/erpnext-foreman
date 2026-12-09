"""What every read tool shares on the Frappe side: allowlists, permissions, fields and references.

Handlers run as the user of the turn (docs/contracts.md section 1.2). Reads go through
`frappe.get_list` and permission-checked documents; nothing here sets `ignore_permissions`.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import frappe
from frappe import _
from frappe.model import default_fields, display_fieldtypes, no_value_fields, table_fields

from foreman.agent.tooling import DocRef, ToolError
from foreman.settings import Config, load_config
from foreman.tools.shaping import choices_text, match_choice, status_and_indicator

# Standard columns a tool may return or filter on besides the doctype's own fields.
STANDARD_FIELDS = ("name", "creation", "modified", "docstatus")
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


def resolve_doctype(name: str) -> str:
	"""The allowlisted doctype the model meant, or an error listing the ones it can use."""
	allowed = sorted(config().allowed_doctypes)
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
		f"{doctype} has no field {name!r}. Valid fields: {choices_text(sorted(fields))}.",
		summary=_("Could not read {0}: unknown field").format(_(doctype)),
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


def count(doctype: str, filters: list[list[Any]]) -> int:
	rows = frappe.get_list(doctype, filters=filters, fields=[{"COUNT": "*", "as": "count"}])
	return int(rows[0]["count"]) if rows else 0
