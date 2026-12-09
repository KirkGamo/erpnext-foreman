"""The filters each default report accepts, and the pure parts of reading a report's result.

ERPNext declares report filters in each report's JavaScript, which the server cannot read, so the ones
worth offering the model are written out here next to the allowlist defaults. A report an
administrator adds without an entry here runs with the filters the model gives, checked only for
dates. Nothing here imports Frappe.
"""

import datetime as dt
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

from foreman.tools.shaping import is_empty, json_value, match_choice

Kind = Literal["company", "date", "link", "links", "choice", "choices", "check", "number"]


@dataclass(frozen=True)
class ReportFilter:
	fieldname: str
	kind: Kind
	# The doctype a link or links filter names, or the fixed values of a choice filter.
	doctype: str | None = None
	options: tuple[str, ...] = ()
	example: str = ""
	required: bool = False


def _company() -> ReportFilter:
	return ReportFilter("company", "company", "Company")


def _date(fieldname: str) -> ReportFilter:
	return ReportFilter(fieldname, "date", example="2026-12-10")


REPORT_FILTERS: dict[str, tuple[ReportFilter, ...]] = {
	"Accounts Receivable": (
		_company(),
		_date("report_date"),
		ReportFilter("party", "links", "Customer"),
		ReportFilter("customer_group", "links", "Customer Group"),
		ReportFilter("territory", "links", "Territory"),
		ReportFilter("project", "links", "Project"),
		ReportFilter("ageing_based_on", "choice", options=("Due Date", "Posting Date")),
		ReportFilter("group_by_party", "check"),
	),
	"Accounts Payable": (
		_company(),
		_date("report_date"),
		ReportFilter("party", "links", "Supplier"),
		ReportFilter("supplier_group", "links", "Supplier Group"),
		ReportFilter("project", "links", "Project"),
		ReportFilter("ageing_based_on", "choice", options=("Due Date", "Posting Date")),
		ReportFilter("group_by_party", "check"),
	),
	"Stock Balance": (
		_company(),
		_date("from_date"),
		_date("to_date"),
		ReportFilter("item_code", "links", "Item", example="310UB40"),
		ReportFilter("warehouse", "links", "Warehouse", example="Raw Steel Yard"),
		ReportFilter("item_group", "link", "Item Group"),
		ReportFilter("include_zero_stock_items", "check"),
	),
	"Stock Projected Qty": (
		_company(),
		ReportFilter("item_code", "link", "Item", example="310UB40"),
		ReportFilter("warehouse", "link", "Warehouse", example="Raw Steel Yard"),
		ReportFilter("item_group", "link", "Item Group"),
	),
	"BOM Stock Analysis": (
		ReportFilter("bom", "link", "BOM", required=True),
		ReportFilter("warehouse", "link", "Warehouse", example="Raw Steel Yard"),
		ReportFilter("qty_to_make", "number", example="20"),
		ReportFilter("show_exploded_view", "check"),
	),
	"Purchase Order Analysis": (
		_company(),
		_date("from_date"),
		_date("to_date"),
		ReportFilter("project", "link", "Project"),
		ReportFilter("name", "links", "Purchase Order"),
		ReportFilter(
			"status",
			"choices",
			options=("To Pay", "To Bill", "To Receive", "To Receive and Bill", "Completed", "Closed"),
		),
		ReportFilter("group_by_po", "check"),
	),
	"Sales Order Analysis": (
		_company(),
		_date("from_date"),
		_date("to_date"),
		ReportFilter("sales_order", "links", "Sales Order"),
		ReportFilter("warehouse", "link", "Warehouse"),
		ReportFilter(
			"status",
			"choices",
			options=("To Pay", "To Bill", "To Deliver", "To Deliver and Bill", "Completed", "Closed"),
		),
		ReportFilter("group_by_so", "check"),
	),
}

# Filled in when the report declares them and the model leaves them out.
DEFAULT_MONTHS = 12


class FilterError(ValueError):
	"""A filter value the report cannot take; the message is written for the model."""


def describe(spec: ReportFilter) -> str:
	match spec.kind:
		case "company":
			kind = "company name, default the user's company"
		case "date":
			kind = "date as YYYY-MM-DD"
		case "link":
			kind = f"one {spec.doctype} ID or part of its name"
		case "links":
			kind = f"one or more {spec.doctype} IDs or parts of names"
		case "choice":
			kind = "one of " + ", ".join(spec.options)
		case "choices":
			kind = "any of " + ", ".join(spec.options)
		case "check":
			kind = "true or false"
		case _:
			kind = "a number"
	example = f", e.g. {spec.example}" if spec.example else ""
	required = ", required" if spec.required else ""
	return f"{spec.fieldname} ({kind}{example}{required})"


def accepted_text(specs: Sequence[ReportFilter]) -> str:
	return "; ".join(describe(spec) for spec in specs)


DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def parse_date(fieldname: str, value: Any) -> str:
	text = str(value).strip()
	try:
		if not DATE_PATTERN.match(text):
			raise ValueError
		dt.date.fromisoformat(text)
	except ValueError:
		raise FilterError(
			f"{fieldname} must be a date as YYYY-MM-DD, e.g. 2026-12-10, not {value!r}. Work out the "
			"date from today's date in the context."
		) from None
	return text


def parse_check(fieldname: str, value: Any) -> int:
	if isinstance(value, bool):
		return int(value)
	text = str(value).strip().casefold()
	if text in ("1", "true", "yes"):
		return 1
	if text in ("0", "false", "no", ""):
		return 0
	raise FilterError(f"{fieldname} must be true or false, not {value!r}.")


def parse_number(fieldname: str, value: Any) -> float:
	if isinstance(value, bool):
		raise FilterError(f"{fieldname} must be a number, not {value!r}.")
	try:
		return float(value)
	except TypeError, ValueError:
		raise FilterError(f"{fieldname} must be a number, not {value!r}.") from None


def as_list(value: Any) -> list[Any]:
	if isinstance(value, list | tuple):
		return [item for item in value if not is_empty(item)]
	if is_empty(value):
		return []
	if isinstance(value, str) and "," in value:
		return [part.strip() for part in value.split(",") if part.strip()]
	return [value]


def parse_choice(spec: ReportFilter, value: Any) -> str:
	choice = match_choice(str(value), spec.options)
	if choice is None:
		raise FilterError(f"{spec.fieldname} must be one of {', '.join(spec.options)}, not {value!r}.")
	return choice


def scrub(text: str) -> str:
	"""Frappe's fieldname form of a label."""
	return text.replace(" ", "_").replace("-", "_").lower()


def columns_of(raw: list[Any]) -> list[dict[str, Any]]:
	columns = []
	for column in raw:
		if isinstance(column, str):
			# Old-style "Label:Fieldtype/Options:Width".
			label, _sep, rest = column.partition(":")
			columns.append(
				{"fieldname": scrub(label), "label": label, "fieldtype": rest.split("/")[0] or "Data"}
			)
		else:
			columns.append(
				{
					"fieldname": column.get("fieldname") or scrub(column.get("label") or ""),
					"label": column.get("label") or column.get("fieldname"),
					"fieldtype": column.get("fieldtype") or "Data",
				}
			)
	return columns


def split_result(
	rows: list[Any], columns: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
	"""Data rows without empty ones, and ERPNext's total row, which it appends as a plain list."""
	data, totals = [], None
	for row in rows:
		if isinstance(row, dict):
			compact = {key: json_value(value) for key, value in row.items() if not is_empty(value)}
			# Group headings and spacer rows carry no values worth a token.
			if any(not isinstance(value, str) or value.strip() for value in compact.values()):
				data.append(compact)
		elif isinstance(row, list | tuple):
			totals = {
				column["fieldname"]: json_value(value)
				for column, value in zip(columns, row, strict=False)
				if not is_empty(value) and column["fieldname"]
			} or None
	return data, totals
