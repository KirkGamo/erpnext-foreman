"""Read tool inputs and shaping helpers, without Frappe."""

import datetime as dt
from decimal import Decimal
from urllib.parse import unquote

import pytest
from pydantic import ValidationError

from foreman.agent.tooling import ToolKind, ToolRegistry, ToolResult, ToolSpec
from foreman.tools.inputs import (
	TOOL_DEFS,
	GetStockLevelsInput,
	ListRecordsInput,
	RunReportInput,
	SearchRecordsInput,
)
from foreman.tools.shaping import (
	choices_text,
	compact_row,
	json_value,
	like_pattern,
	list_route,
	match_choice,
	render_condition,
	report_route,
	status_and_indicator,
)


def registry() -> ToolRegistry:
	built = ToolRegistry()
	for tool in TOOL_DEFS:
		built.register(
			ToolSpec(
				tool.name,
				tool.description,
				tool.input_model,
				tool.kind,
				tool.activity,
				lambda tool_input, ctx: ToolResult(content={}, summary=""),
			)
		)
	return built


def test_the_tools_register_in_a_fixed_order() -> None:
	assert [schema["name"] for schema in registry().schemas()] == [
		"get_stock_levels",
		"check_bom_shortage",
		"get_project_health",
		"get_overdue_receivables",
		"get_purchase_orders_due",
		"get_reorder_status",
		"get_purchase_price_history",
		"trace_heat",
		"search_records",
		"list_records",
		"get_record",
		"run_report",
		"propose_purchase_order",
		"propose_quotation",
		"propose_material_request",
		"propose_draft_changes",
		"add_task",
		"add_comment",
	]


def test_only_the_proposing_tools_write_and_none_confirms() -> None:
	writers = {tool.name for tool in TOOL_DEFS if tool.kind is ToolKind.WRITE}
	assert writers == {
		"propose_purchase_order",
		"propose_quotation",
		"propose_material_request",
		"propose_draft_changes",
		"add_task",
		"add_comment",
	}
	names = {tool.name for tool in TOOL_DEFS}
	# Signing off is the user's alone: the model has no tool that confirms, submits or deletes.
	assert not any(
		word in name for name in names for word in ("confirm", "submit", "delete", "cancel", "discard")
	)


def test_fingerprint_is_stable() -> None:
	assert registry().fingerprint() == registry().fingerprint()


def test_descriptions_are_short_and_say_when_to_use_the_tool() -> None:
	for tool in TOOL_DEFS:
		assert len(tool.description) < 400
		assert "Use" in tool.description


def test_activity_labels_fill_in_from_the_input() -> None:
	assert registry().activity_label("get_stock_levels", {"item": "310UB40"}) == "Checking stock for 310UB40"


@pytest.mark.parametrize("model", [SearchRecordsInput, ListRecordsInput, RunReportInput, GetStockLevelsInput])
def test_inputs_refuse_unknown_fields(model: type) -> None:
	with pytest.raises(ValidationError):
		model.model_validate({"doctype": "Item", "text": "x", "item": "x", "report": "x", "surprise": 1})


def test_list_input_defaults_and_bounds() -> None:
	parsed = ListRecordsInput.model_validate({"doctype": "Sales Order"})
	assert (parsed.filters, parsed.fields, parsed.limit, parsed.descending) == ([], [], 20, True)
	with pytest.raises(ValidationError):
		ListRecordsInput.model_validate({"doctype": "Sales Order", "limit": 51})


def test_conditions_accept_a_list_and_known_operators_only() -> None:
	parsed = ListRecordsInput.model_validate(
		{
			"doctype": "Work Order",
			"filters": [{"field": "status", "op": "in", "value": ["Draft", "In Process"]}],
		}
	)
	assert parsed.filters[0].value == ["Draft", "In Process"]
	with pytest.raises(ValidationError):
		ListRecordsInput.model_validate(
			{"doctype": "Work Order", "filters": [{"field": "status", "op": "~"}]}
		)


def test_operator_is_an_enum_in_the_schema() -> None:
	schema = ListRecordsInput.model_json_schema()
	assert "like" in schema["$defs"]["Condition"]["properties"]["op"]["enum"]


def test_report_filters_take_scalars_and_lists() -> None:
	parsed = RunReportInput.model_validate(
		{"report": "Accounts Receivable", "filters": {"customer": "Coastal"}}
	)
	assert parsed.filters == {"customer": "Coastal"}


@pytest.mark.parametrize(
	("args", "expected"),
	[
		(("Status", "=", "Overdue"), "Status is Overdue"),
		(("Grand Total", ">", 1000.0), "Grand Total is more than 1000"),
		(("Customer", "like", "Coastal"), "Customer contains Coastal"),
		(("Status", "in", ["Draft", "In Process"]), "Status is one of Draft, In Process"),
		(("Project", "is set", None), "Project is set"),
		(("Disabled", "=", False), "Disabled is No"),
	],
)
def test_conditions_read_as_plain_words(args: tuple, expected: str) -> None:
	assert render_condition(*args) == expected


def test_like_pattern_wraps_only_bare_text() -> None:
	assert like_pattern("UB") == "%UB%"
	assert like_pattern("31%") == "31%"


def test_list_route_uses_desk_query_parameters() -> None:
	route = list_route("Sales Invoice", [("status", "=", "Overdue"), ("grand_total", ">", 1000)])
	path, query = route.split("?")
	assert path == "/desk/sales-invoice"
	assert unquote(query) == 'status=Overdue&grand_total=[">", 1000]'
	assert list_route("Work Order") == "/desk/work-order"
	assert unquote(list_route("Item", [("disabled", "=", False)])) == "/desk/item?disabled=0"


def test_report_route() -> None:
	assert (
		unquote(report_route("Accounts Receivable", {"company": "Tasman Ridge Structures Ltd"}))
		== "/desk/query-report/Accounts Receivable?company=Tasman Ridge Structures Ltd"
	)


@pytest.mark.parametrize(
	("value", "expected"),
	[
		("Sales Invoice", "Sales Invoice"),
		("sales invoices", "Sales Invoice"),
		("sales_invoice", "Sales Invoice"),
		("work-order", "Work Order"),
		("Boxes", None),
	],
)
def test_match_choice_is_forgiving(value: str, expected: str | None) -> None:
	assert match_choice(value, ["Sales Invoice", "Work Order", "Item"]) == expected


def test_choices_text_caps_the_list() -> None:
	assert choices_text([str(i) for i in range(45)]).endswith("and 5 more")


def test_values_stay_raw() -> None:
	assert json_value(dt.date(2026, 12, 10)) == "2026-12-10"
	assert json_value(Decimal("12.50")) == 12.5
	assert json_value(1932.0) == 1932.0
	assert json_value("x" * 400).endswith("…")
	assert len(json_value("x" * 400)) == 300


def test_compact_row_drops_empty_values_and_keeps_zero() -> None:
	assert compact_row({"a": None, "b": "", "c": 0, "d": "x"}) == {"c": 0, "d": "x"}


@pytest.mark.parametrize(
	("status", "docstatus", "submittable", "expected"),
	[
		("Overdue", 1, True, ("Overdue", "red")),
		("Paid", 1, True, ("Paid", "green")),
		("To Deliver and Bill", 1, True, ("To Deliver and Bill", "orange")),
		("Something New", 1, True, ("Something New", "gray")),
		(None, 0, True, ("Draft", "red")),
		(None, 1, True, ("Submitted", "blue")),
		(None, 0, False, (None, None)),
	],
)
def test_status_and_indicator(status: str | None, docstatus: int, submittable: bool, expected: tuple) -> None:
	assert status_and_indicator(status, docstatus, submittable) == expected
