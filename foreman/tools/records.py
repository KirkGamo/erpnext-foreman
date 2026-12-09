"""Generic record tools: search_records, list_records and get_record."""

from typing import Any

import frappe
from frappe import _

from foreman.agent.tooling import ToolContext, ToolError, ToolResult, Trace
from foreman.tools.base import (
	count,
	doc_ref,
	expected_failures,
	field_label,
	has_status,
	key_fields,
	readable_fields,
	require_read,
	resolve_doctype,
	resolve_field,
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


def _row_ref_fields(doctype: str) -> list[str]:
	return key_fields(doctype)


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
			filters.append(["status", "=", tool_input.status])
			conditions.append(render_condition(_("Status"), "=", tool_input.status))
		fields = _row_ref_fields(doctype)
		rows = frappe.get_list(
			doctype,
			fields=fields,
			filters=filters,
			or_filters=or_filters,
			order_by="modified desc",
			limit=SEARCH_LIMIT,
		)
		total = len(rows)
		if total == SEARCH_LIMIT:
			total = len(
				frappe.get_list(doctype, fields=["name"], filters=filters, or_filters=or_filters, limit=1000)
			)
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
			applied, shown = _filter(fieldname, condition.op, condition.value)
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
		"rows": [compact_row(row) for row in rows],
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


def _resolve_name(doctype: str, name: str) -> str:
	"""The record the model meant: its exact ID, or the one record whose ID or title contains it."""
	if frappe.db.exists(doctype, name):
		return name
	or_filters = [["name", "like", like_pattern(name)]]
	if title := title_field(doctype):
		or_filters.append([title, "like", like_pattern(name)])
	candidates = frappe.get_list(doctype, fields=key_fields(doctype), or_filters=or_filters, limit=6)
	if len(candidates) == 1:
		return candidates[0]["name"]
	if not candidates:
		raise ToolError(
			f"No {doctype} has the ID {name!r}. Use search_records to find it.",
			summary=_("Could not find {0} {1}").format(_(doctype), name),
		)
	options = ", ".join(str(row["name"]) for row in candidates[:5])
	raise ToolError(
		f"Several {doctype} records match {name!r}: {options}. Call get_record again with one ID, "
		"or ask the user which one they mean.",
		summary=_("Found several {0} matching {1}").format(_(doctype), name),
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
		name = _resolve_name(doctype, tool_input.name.strip())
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
		tables = {}
		meta = frappe.get_meta(doctype)
		for table in meta.get_table_fields():
			rows = doc.get(table.fieldname) or []
			if (
				not rows
				or table.fieldname not in {df.fieldname for df in meta.fields}
				or (table.permlevel and table.permlevel not in meta.get_permlevel_access("read"))
			):
				continue
			child_meta = frappe.get_meta(table.options)
			columns = [df.fieldname for df in child_meta.fields if df.in_list_view]
			columns += [key for key in CHILD_KEYS if child_meta.has_field(key) and key not in columns]
			tables[table.fieldname] = {
				"label": table.label or frappe.unscrub(table.fieldname),
				"rows": [
					compact_row({column: row.get(column) for column in columns}) for row in rows[:TABLE_ROWS]
				],
				"row_count": len(rows),
			}
			if len(rows) > TABLE_ROWS:
				tables[table.fieldname]["note"] = (
					f"Only the first {TABLE_ROWS} of {len(rows)} rows are shown."
				)

	content = {"doctype": doctype, "name": doc.name, "fields": fields}
	if tables:
		content["tables"] = tables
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
