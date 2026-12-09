"""Generic record tools: search_records, list_records and get_record."""

from typing import Any

import frappe
from frappe import _

from foreman.agent.tooling import MAX_ROWS, ToolContext, ToolError, ToolResult, Trace
from foreman.tools.base import (
	count,
	doc_ref,
	expected_failures,
	field_label,
	find_record,
	has_status,
	key_fields,
	readable_fields,
	require_read,
	resolve_doctype,
	resolve_field,
	select_value,
	title_field,
)
from foreman.tools.inputs import GetRecordInput, ListRecordsInput, SearchRecordsInput
from foreman.tools.shaping import (
	compact_row,
	is_empty,
	json_value,
	like_pattern,
	list_route,
	render_condition,
)

SEARCH_LIMIT = 20
TABLE_ROWS = 20
MAX_TABLES = 5
DEFAULT_COLUMNS = 6
SEARCHABLE_TYPES = frozenset({"Data", "Link", "Dynamic Link", "Select", "Small Text", "Text", "Read Only"})
# Child-table columns worth showing even when the child doctype does not list them.
CHILD_KEYS = (
	"item_code",
	"item_name",
	"qty",
	"uom",
	"stock_uom",
	"rate",
	"amount",
	"warehouse",
	"subject",
	"status",
)
NUMERIC_TYPES = frozenset({"Int", "Float", "Currency", "Percent"})


def _search_fields(doctype: str, readable: dict[str, Any]) -> list[str]:
	meta = frappe.get_meta(doctype)
	names = ["name"]
	if title := title_field(doctype):
		names.append(title)
	names += [field for field in meta.get_search_fields() if field not in names]
	return [
		field
		for field in names
		if field == "name" or (field in readable and readable[field].fieldtype in SEARCHABLE_TYPES)
	]


def search_records(tool_input: SearchRecordsInput, ctx: ToolContext) -> ToolResult:
	doctype = resolve_doctype(tool_input.doctype)
	with expected_failures(doctype):
		require_read(doctype)
		readable = readable_fields(doctype)
		pattern = like_pattern(tool_input.text)
		or_filters = [[field, "like", pattern] for field in _search_fields(doctype, readable)]
		filters: list[list[Any]] = []
		conditions = [render_condition(_("ID or name"), "like", tool_input.text)]
		if tool_input.status:
			if not has_status(doctype):
				raise ToolError(
					f"{doctype} has no status. Call search_records again without one.",
					summary=_("Could not search {0}: it has no status").format(_(doctype)),
				)
			status = tool_input.status
			if "status" in readable and readable["status"].fieldtype == "Select":
				status = select_value(doctype, readable["status"], status)
			filters.append(["status", "=", status])
			conditions.append(render_condition(_("Status"), "=", status))
		rows = frappe.get_list(
			doctype,
			fields=key_fields(doctype),
			filters=filters,
			or_filters=or_filters,
			order_by="modified desc",
			limit=SEARCH_LIMIT,
		)
		total = count(doctype, filters, or_filters) if len(rows) == SEARCH_LIMIT else len(rows)
	refs = tuple(doc_ref(doctype, row) for row in rows)
	matches = [{"name": ref.name, "title": ref.title, "status": ref.status} for ref in refs]
	return ToolResult(
		content={
			"doctype": doctype,
			"matches": [
				{key: value for key, value in match.items() if value is not None} for match in matches
			],
			"total_count": total,
		},
		summary=_("Searched {0} for {1}: {2} found").format(_(doctype), tool_input.text, total),
		trace=Trace(
			doctype=doctype,
			report=None,
			filters=tuple(conditions),
			row_count=len(rows),
			total_count=total,
			# Desk cannot show an "ID or name contains" search across fields as a list.
			list_route=None,
		),
		refs=refs,
	)


def _filter(fieldname: str, op: str, value: Any) -> tuple[list[Any], Any]:
	"""The `get_list` filter for one condition, and the value as the trace should show it."""
	if op in ("is set", "is not set"):
		return [fieldname, "is", op.removeprefix("is ")], None
	if op in ("in", "not in"):
		values = value if isinstance(value, list) else [value]
		return [fieldname, op, values], values
	if isinstance(value, list):
		raise ToolError(
			f"The filter on {fieldname} uses {op!r} with a list. Use 'in' for a list of values.",
			summary=_("Could not list records: a filter was not valid"),
		)
	if op == "like":
		return [fieldname, "like", like_pattern(value)], value
	return [fieldname, op, value], value


def list_records(tool_input: ListRecordsInput, ctx: ToolContext) -> ToolResult:
	doctype = resolve_doctype(tool_input.doctype)
	with expected_failures(doctype):
		require_read(doctype)
		readable = readable_fields(doctype)
		filters, conditions, route_conditions = [], [], []
		for condition in tool_input.filters:
			fieldname = resolve_field(doctype, condition.field, readable)
			if condition.value is None and condition.op not in ("is set", "is not set"):
				raise ToolError(
					f"The filter on {fieldname} has no value. Give a value, or use 'is set'.",
					summary=_("Could not list {0}: a filter was not valid").format(_(doctype)),
				)
			value = condition.value
			df = readable.get(fieldname)
			if (
				df is not None
				and df.fieldtype == "Select"
				and condition.op not in ("like", "is set", "is not set")
			):
				value = select_value(doctype, df, value)
			applied, shown = _filter(fieldname, condition.op, value)
			filters.append(applied)
			conditions.append(render_condition(field_label(doctype, fieldname), condition.op, shown))
			route_conditions.append((fieldname, condition.op, shown))

		chosen = [resolve_field(doctype, name, readable) for name in tool_input.fields]
		if not chosen:
			chosen = [name for name, df in readable.items() if df.in_list_view][:DEFAULT_COLUMNS]
		fields = list(dict.fromkeys([*key_fields(doctype), *chosen]))
		currency_fields = [
			name for name in fields if name in readable and readable[name].fieldtype == "Currency"
		]
		if currency_fields and "currency" in readable and "currency" not in fields:
			fields.append("currency")

		order_field = (
			resolve_field(doctype, tool_input.order_by, readable) if tool_input.order_by else "modified"
		)
		rows = frappe.get_list(
			doctype,
			fields=fields,
			filters=filters,
			order_by=f"{order_field} {'desc' if tool_input.descending else 'asc'}",
			limit=tool_input.limit,
		)
		total = count(doctype, filters) if len(rows) >= tool_input.limit else len(rows)

	content: dict[str, Any] = {
		"doctype": doctype,
		"rows": [_plain_row(row, readable) for row in rows],
		"row_count": len(rows),
		"total_count": total,
	}
	if currency_fields and "currency" not in fields:
		content["currency"] = ctx.user.currency
	if total > len(rows):
		content["note"] = (
			f"Only the first {len(rows)} of {total} are shown. Narrow the filters to see others."
		)
	return ToolResult(
		content=content,
		summary=_("Listed {0} of {1} {2}").format(len(rows), total, _(doctype)),
		trace=Trace(
			doctype=doctype,
			report=None,
			filters=tuple(conditions),
			row_count=len(rows),
			total_count=total,
			list_route=list_route(doctype, route_conditions),
		),
		refs=tuple(doc_ref(doctype, row) for row in rows),
	)


def child_fields(child_meta: Any) -> dict[str, Any]:
	return {df.fieldname: df for df in child_meta.fields}


def _plain_row(row: dict[str, Any], readable: dict[str, Any]) -> dict[str, Any]:
	return compact_row(
		{key: _plain(readable[key], value) if key in readable else value for key, value in row.items()}
	)


def _keep(df: Any, value: Any) -> bool:
	if is_empty(value):
		return False
	if df.fieldtype == "Check":
		return bool(value)
	if df.fieldtype in NUMERIC_TYPES and not value:
		# A zero matters only where ERPNext itself shows the field.
		return bool(df.in_list_view or df.bold or df.reqd)
	return not df.hidden or df.fieldname == "status"


def _plain(df: Any, value: Any) -> Any:
	if df.fieldtype in ("Text Editor", "HTML Editor", "Markdown Editor"):
		value = frappe.utils.strip_html(value or "")
	return json_value(value)


def get_record(tool_input: GetRecordInput, ctx: ToolContext) -> ToolResult:
	doctype = resolve_doctype(tool_input.doctype)
	with expected_failures(doctype):
		require_read(doctype)
		name = find_record(doctype, tool_input.name.strip())["name"]
		doc = frappe.get_doc(doctype, name)
		if not frappe.has_permission(doctype, "read", doc=doc):
			raise frappe.PermissionError
		doc.apply_fieldlevel_read_permissions()
		readable = readable_fields(doctype)
		fields = {
			fieldname: _plain(df, doc.get(fieldname))
			for fieldname, df in readable.items()
			if _keep(df, doc.get(fieldname))
		}
		tables, left_out = {}, []
		rows_left = MAX_ROWS
		meta = frappe.get_meta(doctype)
		levels = set(meta.get_permlevel_access("read"))
		for table in meta.get_table_fields():
			rows = doc.get(table.fieldname) or []
			if not rows or (table.permlevel and table.permlevel not in levels):
				continue
			label = table.label or frappe.unscrub(table.fieldname)
			if len(tables) >= MAX_TABLES or rows_left <= 0:
				left_out.append(f"{label} ({len(rows)} rows)")
				continue
			child_meta = frappe.get_meta(table.options)
			columns = [df.fieldname for df in child_meta.fields if df.in_list_view]
			columns += [key for key in CHILD_KEYS if child_meta.has_field(key) and key not in columns]
			shown = rows[: min(TABLE_ROWS, rows_left)]
			rows_left -= len(shown)
			tables[table.fieldname] = {
				"label": label,
				"rows": [
					_plain_row({column: row.get(column) for column in columns}, child_fields(child_meta))
					for row in shown
				],
				"row_count": len(rows),
			}
			if len(rows) > len(shown):
				tables[table.fieldname]["note"] = (
					f"Only the first {len(shown)} of {len(rows)} rows are shown."
				)

	content: dict[str, Any] = {"doctype": doctype, "name": doc.name, "fields": fields}
	if tables:
		content["tables"] = tables
	if left_out:
		content["note"] = (
			f"Left out to keep the result short: {', '.join(left_out)}. Use list_records on the "
			"related records if the user needs them."
		)
	if "currency" not in fields and any(
		df.fieldtype == "Currency" for fieldname, df in readable.items() if fieldname in fields
	):
		content["currency"] = ctx.user.currency
	ref = doc_ref(doctype, {"name": doc.name, **{key: doc.get(key) for key in key_fields(doctype)}})
	return ToolResult(
		content=content,
		summary=_("Read {0} {1}").format(_(doctype), doc.name),
		trace=Trace(
			doctype=doctype,
			report=None,
			filters=(render_condition(_("ID"), "=", doc.name),),
			row_count=1,
			total_count=1,
			list_route=list_route(doctype, [("name", "=", doc.name)]),
		),
		refs=(ref,),
	)
