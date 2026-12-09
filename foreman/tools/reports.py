"""run_report: an allowlisted ERPNext report with the user's permissions."""

from typing import Any

import frappe
from frappe import _
from frappe.utils import add_months, today

from foreman.agent.tooling import MAX_ROWS, ToolContext, ToolError, ToolResult, Trace
from foreman.tools.base import expected_failures, find_record, readable_doctypes, resolve_report
from foreman.tools.inputs import RunReportInput
from foreman.tools.report_filters import (
	DATE_PATTERN,
	DEFAULT_MONTHS,
	REPORT_FILTERS,
	FilterError,
	ReportFilter,
	accepted_text,
	as_list,
	columns_of,
	parse_check,
	parse_choice,
	parse_date,
	parse_number,
	split_result,
)
from foreman.tools.shaping import is_empty, render_condition, report_route

# Only reports that ship with ERPNext run: a custom report can carry saved filters that would quietly
# replace the ones the model chose.
RUNNABLE_TYPES = ("Script Report", "Query Report")


def _defaults(specs: tuple[ReportFilter, ...], ctx: ToolContext) -> dict[str, Any]:
	values = {
		"company": ctx.user.company,
		"from_date": add_months(today(), -DEFAULT_MONTHS),
		"to_date": today(),
		"report_date": today(),
	}
	declared = {spec.fieldname for spec in specs}
	return {key: value for key, value in values.items() if key in declared and value}


def _link(doctype: str, value: Any) -> str:
	# A doctype Foreman may not read is passed through as written; the report checks it itself.
	if doctype not in readable_doctypes():
		return str(value)
	return find_record(doctype, str(value).strip())["name"]


def _parse(spec: ReportFilter, value: Any) -> Any:
	match spec.kind:
		case "date":
			return parse_date(spec.fieldname, value)
		case "check":
			return parse_check(spec.fieldname, value)
		case "number":
			return parse_number(spec.fieldname, value)
		case "choice":
			return parse_choice(spec, value)
		case "choices":
			return [parse_choice(spec, item) for item in as_list(value)]
		case "links":
			return [_link(spec.doctype, item) for item in as_list(value)]
		case _:
			if isinstance(value, list):
				if len(value) != 1:
					raise FilterError(f"{spec.fieldname} takes one value, not a list.")
				value = value[0]
			return _link(spec.doctype, value)


def normalise_filters(report: str, given: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
	"""The filters as the report expects them, or a ToolError saying which ones it accepts."""
	specs = REPORT_FILTERS.get(report)
	if specs is None:
		for key, value in given.items():
			if key.endswith("date") and not is_empty(value) and not DATE_PATTERN.match(str(value)):
				raise ToolError(
					f"{key} must be a date as YYYY-MM-DD, e.g. 2026-12-10.",
					summary=_("Could not run {0}: a filter was not valid").format(_(report)),
				)
		return dict(given)
	by_name = {spec.fieldname: spec for spec in specs}
	unknown = [key for key in given if key not in by_name]
	if unknown:
		raise ToolError(
			f"{report} has no filter {', '.join(map(repr, unknown))}. It accepts: {accepted_text(specs)}.",
			summary=_("Could not run {0}: unknown filter").format(_(report)),
		)
	filters = _defaults(specs, ctx)
	try:
		for key, value in given.items():
			if is_empty(value):
				continue
			parsed = _parse(by_name[key], value)
			if not is_empty(parsed):
				filters[key] = parsed
	except FilterError as error:
		raise ToolError(
			f"{error} {report} accepts: {accepted_text(specs)}.",
			summary=_("Could not run {0}: a filter was not valid").format(_(report)),
		) from error
	missing = [spec.fieldname for spec in specs if spec.required and is_empty(filters.get(spec.fieldname))]
	if missing:
		raise ToolError(
			f"{report} needs {', '.join(missing)}. It accepts: {accepted_text(specs)}.",
			summary=_("Could not run {0}: a filter is missing").format(_(report)),
		)
	if report in ("Accounts Receivable", "Accounts Payable") and filters.get("party"):
		filters["party_type"] = "Customer" if report == "Accounts Receivable" else "Supplier"
	return filters


def _runnable(report: str) -> None:
	row = frappe.db.get_value("Report", report, ["is_standard", "report_type", "disabled"], as_dict=True)
	if row is None:
		raise ToolError(
			f"The report {report!r} does not exist on this site.",
			summary=_("Could not run {0}: not found").format(_(report)),
		)
	if row.is_standard != "Yes" or row.report_type not in RUNNABLE_TYPES or row.disabled:
		raise ToolError(
			f"{report} is a custom report, which Foreman does not run. Use one of: "
			f"{', '.join(sorted(REPORT_FILTERS))}.",
			summary=_("Could not run {0}: not supported").format(_(report)),
		)


def run_report(tool_input: RunReportInput, ctx: ToolContext) -> ToolResult:
	report = resolve_report(tool_input.report)
	specs = REPORT_FILTERS.get(report, ())
	with expected_failures(report, report=True):
		_runnable(report)
		filters = normalise_filters(report, tool_input.filters, ctx)
		from frappe.desk.query_report import run

		try:
			# Runs the report now rather than queueing it, as Desk does for prepared reports.
			result = run(report, filters=filters, ignore_prepared_report=True)
		except frappe.PermissionError, frappe.ValidationError, ToolError:
			raise
		except Exception as error:
			# A report raises whatever its code meets on a filter it did not expect; that is the
			# model's mistake to correct, not a fault to log.
			frappe.clear_messages()
			accepted = f" It accepts: {accepted_text(specs)}." if specs else ""
			raise ToolError(
				f"{report} could not run with these filters ({type(error).__name__}).{accepted} Give "
				"dates as YYYY-MM-DD and names as they appear in ERPNext.",
				summary=_("Could not run {0}: the filters did not work").format(_(report)),
			) from error

	columns = columns_of(result.get("columns") or [])
	data, totals = split_result(result.get("result") or [], columns)
	rows = data[:MAX_ROWS]
	used = {key for row in rows for key in row} | set(totals or {})
	content: dict[str, Any] = {
		"report": report,
		"columns": [column for column in columns if column["fieldname"] in used],
		"rows": rows,
		"row_count": len(rows),
		"total_count": len(data),
		"currency": ctx.user.currency,
	}
	if totals:
		content["totals"] = totals
	if len(data) > len(rows):
		content["note"] = (
			f"Only the first {len(rows)} of {len(data)} rows are shown. Add filters to narrow it."
		)
	shown = {key: value for key, value in filters.items() if not is_empty(value)}
	return ToolResult(
		content=content,
		summary=_("Ran {0}: {1} rows").format(_(report), len(data)),
		trace=Trace(
			doctype=None,
			report=report,
			filters=tuple(
				render_condition(_(frappe.unscrub(key)), "=", value) for key, value in shown.items()
			),
			row_count=len(rows),
			total_count=len(data),
			list_route=report_route(report, shown),
		),
	)
