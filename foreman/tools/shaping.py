"""Pure helpers the read tools share: readable filters, Desk routes, names, values and indicators.

Nothing here imports Frappe, so it is unit-tested on its own.
"""

import datetime as dt
import json
import re
from collections.abc import Iterable, Sequence
from decimal import Decimal
from typing import Any
from urllib.parse import quote

from foreman.translate import _

MAX_TEXT = 300
MAX_CHOICES = 40


def operator_words(op: str) -> str:
	words = {
		"=": _("is"),
		"!=": _("is not"),
		">": _("is more than"),
		">=": _("is at least"),
		"<": _("is less than"),
		"<=": _("is at most"),
		"like": _("contains"),
		"in": _("is one of"),
		"not in": _("is not one of"),
		"is set": _("is set"),
		"is not set": _("is not set"),
	}
	return words.get(op, op)


def display_value(value: Any) -> str:
	if isinstance(value, bool):
		return _("Yes") if value else _("No")
	if isinstance(value, list | tuple):
		return ", ".join(display_value(item) for item in value)
	if isinstance(value, float) and value.is_integer():
		return str(int(value))
	return str(value).strip("%") if isinstance(value, str) else str(value)


def render_condition(label: str, op: str, value: Any = None) -> str:
	"""A filter as a short readable condition for the trace, e.g. "Status is Overdue"."""
	if op in ("is set", "is not set"):
		return f"{label} {operator_words(op)}"
	return f"{label} {operator_words(op)} {display_value(value)}"


def like_pattern(value: Any) -> str:
	text = str(value)
	return text if "%" in text else f"%{text}%"


def doctype_slug(doctype: str) -> str:
	return doctype.lower().replace(" ", "-")


def list_route(doctype: str, conditions: Iterable[tuple[str, str, Any]] = ()) -> str:
	"""The Desk list that shows the same records. Desk reads a plain value as "equals" and a JSON
	`[operator, value]` as any other comparison."""
	params = []
	for fieldname, op, value in conditions:
		if op == "=":
			text = str(int(value)) if isinstance(value, bool) else str(value)
		elif op == "is set":
			text = json.dumps(["is", "set"])
		elif op == "is not set":
			text = json.dumps(["is", "not set"])
		else:
			text = json.dumps([op, value], default=str)
		params.append(f"{quote(fieldname, safe='')}={quote(text, safe='')}")
	route = f"/desk/{quote(doctype_slug(doctype))}"
	return route + ("?" + "&".join(params) if params else "")


def report_route(report: str, filters: dict[str, Any] | None = None) -> str:
	params = []
	for key, value in (filters or {}).items():
		text = json.dumps(value) if isinstance(value, list) else str(value)
		params.append(f"{quote(key, safe='')}={quote(text, safe='')}")
	route = f"/desk/query-report/{quote(report, safe='')}"
	return route + ("?" + "&".join(params) if params else "")


def _normalise(text: str) -> str:
	return re.sub(r"[\s_\-]+", " ", text).strip().casefold()


def match_choice(value: str, choices: Iterable[str]) -> str | None:
	"""Find `value` among `choices` the way a person would mean it: any case, spaces or underscores,
	and a trailing plural "s" ("sales invoices" finds "Sales Invoice")."""
	options = list(choices)
	wanted = _normalise(value)
	for candidate in (wanted, wanted.removesuffix("s"), wanted.removesuffix("es")):
		for option in options:
			if _normalise(option) == candidate:
				return option
	return None


def choices_text(choices: Sequence[str]) -> str:
	shown = list(choices)[:MAX_CHOICES]
	more = len(choices) - len(shown)
	return ", ".join(shown) + (f" and {more} more" if more > 0 else "")


def json_value(value: Any) -> Any:
	"""A raw value as JSON: dates in ISO form, decimals as numbers, nothing pre-formatted."""
	if isinstance(value, dt.datetime | dt.date | dt.time):
		return value.isoformat()
	if isinstance(value, dt.timedelta):
		return str(value)
	if isinstance(value, Decimal):
		return float(value)
	if isinstance(value, str) and len(value) > MAX_TEXT:
		return value[: MAX_TEXT - 1] + "…"
	if isinstance(value, list | tuple):
		return [json_value(item) for item in value]
	if isinstance(value, dict):
		return {key: json_value(item) for key, item in value.items()}
	return value


def is_empty(value: Any) -> bool:
	return value is None or value == "" or value == [] or value == {}


def compact_row(row: dict[str, Any]) -> dict[str, Any]:
	"""A row without empty values, so a wide result costs fewer tokens."""
	return {key: json_value(value) for key, value in row.items() if not is_empty(value)}


# ERPNext sets these colours for these status words in its list views (`*_list.js`).
_INDICATORS = {
	"green": {
		"Paid",
		"Completed",
		"Closed",
		"Delivered",
		"Received",
		"Ordered",
		"Transferred",
		"Issued",
		"Enabled",
		"Active",
		"Converted",
		"Manufactured",
	},
	"red": {
		"Overdue",
		"Overdue and Discounted",
		"Draft",
		"Cancelled",
		"Stopped",
		"Not Started",
		"Expired",
		"Lost",
		"Disabled",
		"Material Transferred",
	},
	"orange": {
		"Unpaid",
		"Unpaid and Discounted",
		"Partly Paid",
		"Partially Paid",
		"To Deliver and Bill",
		"To Deliver",
		"To Bill",
		"To Receive and Bill",
		"To Receive",
		"In Process",
		"Work In Progress",
		"Pending",
		"Partially Ordered",
		"Partially Received",
		"Partly Delivered",
		"On Hold",
		"Open",
		"Working",
		"Not Paid",
		"Stock Partially Reserved",
		"Stock Reserved",
	},
	"blue": {"Submitted", "Return", "Credit Note Issued", "Debit Note Issued", "Template", "Replied"},
	"gray": {"Internal Transfer"},
}
_INDICATOR_BY_STATUS = {status: colour for colour, statuses in _INDICATORS.items() for status in statuses}
_DOCSTATUS = {0: ("Draft", "red"), 1: ("Submitted", "blue"), 2: ("Cancelled", "red")}


def status_and_indicator(
	status: str | None, docstatus: int | None, submittable: bool
) -> tuple[str | None, str | None]:
	"""A document's own status wording and the colour ERPNext shows it in.

	Documents without a status field are described by their docstatus when they are submittable.
	"""
	if status:
		return status, _INDICATOR_BY_STATUS.get(status, "gray")
	if submittable and docstatus in _DOCSTATUS:
		return _DOCSTATUS[docstatus]
	return None, None
