"""run_report: an allowlisted ERPNext report with the user's permissions."""

from typing import Any

import frappe
from frappe import _
from frappe.utils import add_months, today

from foreman.agent.tooling import MAX_ROWS, ToolContext, ToolError, ToolResult, Trace
from foreman.tools.base import expected_failures, resolve_report
from foreman.tools.inputs import RunReportInput
from foreman.tools.shaping import compact_row, is_empty, json_value, render_condition, report_route

# Filters most ERPNext reports need; filled in when the model leaves them out, and shown in the trace.
DEFAULT_MONTHS = 12


def _defaults(ctx: ToolContext) -> dict[str, Any]:
	return {
		"company": ctx.user.company,
		"from_date": add_months(today(), -DEFAULT_MONTHS),
		"to_date": today(),
		"report_date": today(),
	}


def _columns(raw: list[Any]) -> list[dict[str, Any]]:
	columns = []
	for column in raw:
		if isinstance(column, str):
			# Old-style "Label:Fieldtype/Options:Width".
			label, _sep, rest = column.partition(":")
			columns.append(
				{"fieldname": frappe.scrub(label), "label": label, "fieldtype": rest.split("/")[0] or "Data"}
			)
		else:
			columns.append(
				{
					"fieldname": column.get("fieldname") or frappe.scrub(column.get("label") or ""),
					"label": column.get("label") or column.get("fieldname"),
					"fieldtype": column.get("fieldtype") or "Data",
				}
			)
	return columns


def run_report(tool_input: RunReportInput, ctx: ToolContext) -> ToolResult:
	report = resolve_report(tool_input.report)
	filters = {**_defaults(ctx), **tool_input.filters}
	with expected_failures(report, report=True):
		from frappe.desk.query_report import run

		if not frappe.db.exists("Report", report):
			raise ToolError(
				f"The report {report!r} does not exist on this site.",
				summary=_("Could not run {0}: not found").format(_(report)),
			)
		# Runs the report now rather than queueing it, as Desk does for prepared reports.
		result = run(report, filters=filters, ignore_prepared_report=True)

	columns = _columns(result.get("columns") or [])
	data, totals = [], None
	for row in result.get("result") or []:
		if isinstance(row, dict):
			data.append(row)
		elif isinstance(row, list | tuple):
			# ERPNext appends its total row as a plain list.
			totals = {
				column["fieldname"]: json_value(value)
				for column, value in zip(columns, row, strict=False)
				if not is_empty(value)
			}
	rows = [compact_row(row) for row in data[:MAX_ROWS]]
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
