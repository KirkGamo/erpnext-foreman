"""The Frappe-side tool helpers against a stand-in `frappe`: field resolution, filters and reports."""

import importlib
import sys
import types
from collections.abc import Iterator
from types import SimpleNamespace

import pytest

from foreman.agent.tooling import ToolError
from foreman.tools.report_filters import (
	REPORT_FILTERS,
	FilterError,
	accepted_text,
	as_list,
	columns_of,
	parse_check,
	parse_date,
	split_result,
)

MODULES = (
	"foreman.tools.base",
	"foreman.tools.records",
	"foreman.tools.reports",
	"foreman.tools.stock",
	"foreman.settings",
)


def df(fieldname: str, label: str, fieldtype: str = "Data", **extra: object) -> SimpleNamespace:
	values = {"in_list_view": 0, "in_standard_filter": 0, "options": None, "permlevel": 0}
	values.update(extra)
	return SimpleNamespace(fieldname=fieldname, label=label, fieldtype=fieldtype, **values)


READABLE = {
	"item_name": df("item_name", "Item Name", in_list_view=1),
	"zeta_code": df("zeta_code", "Zeta Code"),
	"alpha_note": df("alpha_note", "Alpha Note"),
	"item_group": df("item_group", "Item Group", "Link", in_standard_filter=1),
	"status": df("status", "Status", "Select", options="\nOpen\nTo Deliver and Bill\nCompleted"),
}
# On the doctype but not readable by this user.
RESTRICTED = {"restrict_to_companies"}


class FakeMeta:
	def has_field(self, name: str) -> bool:
		return name in READABLE or name in RESTRICTED

	def get_field(self, name: str) -> object:
		return READABLE.get(name)


@pytest.fixture
def stub(monkeypatch: pytest.MonkeyPatch) -> Iterator[types.ModuleType]:
	fake = types.ModuleType("frappe")
	fake._ = lambda text, *args, **kwargs: text
	fake.local = SimpleNamespace()
	fake.session = SimpleNamespace(user="someone@example.com")
	fake.get_meta = lambda doctype: FakeMeta()
	fake.PermissionError = type("PermissionError", (Exception,), {})
	fake.DoesNotExistError = type("DoesNotExistError", (Exception,), {})
	fake.ValidationError = type("ValidationError", (Exception,), {})
	fake.unscrub = lambda text: text.replace("_", " ").title()
	model = types.ModuleType("frappe.model")
	model.default_fields = ("doctype", "name", "owner", "creation", "modified", "docstatus", "idx")
	model.no_value_fields = ("Section Break", "Column Break", "Tab Break", "HTML", "Button")
	model.display_fieldtypes = ("Section Break", "Column Break", "Tab Break", "HTML", "Button", "Heading")
	model.table_fields = ("Table", "Table MultiSelect")
	utils = types.ModuleType("frappe.utils")
	utils.add_months = lambda date, months: "2025-12-10"
	utils.today = lambda: "2026-12-10"
	utils.strip_html = lambda text: text
	fake.model, fake.utils = model, utils
	for name, module in (("frappe", fake), ("frappe.model", model), ("frappe.utils", utils)):
		monkeypatch.setitem(sys.modules, name, module)
	for name in MODULES:
		monkeypatch.delitem(sys.modules, name, raising=False)
	yield fake
	for name in MODULES:
		sys.modules.pop(name, None)


# resolve_field


def test_a_fieldname_or_its_label_in_any_case_resolves(stub: types.ModuleType) -> None:
	base = importlib.import_module("foreman.tools.base")
	assert base.resolve_field("Item", "item_name", READABLE) == "item_name"
	assert base.resolve_field("Item", "ITEM GROUP", READABLE) == "item_group"
	assert base.resolve_field("Item", "Item Names", READABLE) == "item_name"
	assert base.resolve_field("Item", "modified", READABLE) == "modified"


def test_a_restricted_field_says_so_rather_than_unknown(stub: types.ModuleType) -> None:
	base = importlib.import_module("foreman.tools.base")
	with pytest.raises(ToolError, match="restricted for this user") as refused:
		base.resolve_field("Item", "restrict_to_companies", READABLE)
	assert refused.value.refusal == base.PERMISSION


@pytest.mark.parametrize(
	"name", ["item.name", "tabItem.item_name", "`item_name`", "item_name`", "count(name)", "sum(qty)", "*"]
)
def test_names_that_are_not_plain_fields_are_refused(stub: types.ModuleType, name: str) -> None:
	base = importlib.import_module("foreman.tools.base")
	with pytest.raises(ToolError, match="has no field"):
		base.resolve_field("Item", name, READABLE)


def test_the_unknown_field_error_lists_list_and_filter_fields_first(stub: types.ModuleType) -> None:
	base = importlib.import_module("foreman.tools.base")
	with pytest.raises(ToolError) as caught:
		base.resolve_field("Item", "nonsense", READABLE)
	listed = caught.value.message.split("Valid fields: ")[1]
	assert listed.startswith("item_name, item_group, alpha_note")


# Select values


def test_a_select_value_is_matched_in_any_case(stub: types.ModuleType) -> None:
	base = importlib.import_module("foreman.tools.base")
	status = READABLE["status"]
	assert base.select_value("Sales Order", status, "to deliver and bill") == "To Deliver and Bill"
	assert base.select_value("Sales Order", status, ["open", "Completed"]) == ["Open", "Completed"]


def test_an_unknown_select_value_lists_the_options(stub: types.ModuleType) -> None:
	base = importlib.import_module("foreman.tools.base")
	with pytest.raises(ToolError) as caught:
		base.select_value("Sales Order", READABLE["status"], "Overdue")
	assert "Use one of: Open, To Deliver and Bill, Completed" in caught.value.message


# The list_records filter builder


def test_filters_become_get_list_conditions(stub: types.ModuleType) -> None:
	records = importlib.import_module("foreman.tools.records")
	assert records._filter("status", "=", "Open") == (["status", "=", "Open"], "Open")
	assert records._filter("status", "is set", None) == (["status", "is", "set"], None)
	assert records._filter("status", "is not set", None) == (["status", "is", "not set"], None)
	assert records._filter("customer", "like", "coastal") == (["customer", "like", "%coastal%"], "coastal")
	assert records._filter("status", "in", "Open") == (["status", "in", ["Open"]], ["Open"])


def test_a_list_with_a_single_value_operator_is_refused(stub: types.ModuleType) -> None:
	records = importlib.import_module("foreman.tools.records")
	with pytest.raises(ToolError, match="Use 'in'"):
		records._filter("status", "=", ["Open", "Completed"])


# run_report filters


@pytest.fixture
def reports(stub: types.ModuleType, monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
	module = importlib.import_module("foreman.tools.reports")
	monkeypatch.setattr(module, "_link", lambda doctype, value: f"{value} - TRS")
	return module


CTX = SimpleNamespace(user=SimpleNamespace(company="Tasman Ridge Structures Ltd"))


def test_a_scalar_for_a_multi_select_filter_becomes_a_list(reports: types.ModuleType) -> None:
	filters = reports.normalise_filters("Stock Balance", {"warehouse": "Raw Steel Yard"}, CTX)
	assert filters["warehouse"] == ["Raw Steel Yard - TRS"]
	assert filters["company"] == "Tasman Ridge Structures Ltd"
	assert (filters["from_date"], filters["to_date"]) == ("2025-12-10", "2026-12-10")


def test_an_undeclared_filter_is_refused_with_the_accepted_ones(reports: types.ModuleType) -> None:
	with pytest.raises(ToolError) as caught:
		reports.normalise_filters("Stock Balance", {"customer": "x"}, CTX)
	assert "Stock Balance has no filter 'customer'" in caught.value.message
	assert "item_code (one or more Item IDs" in caught.value.message


def test_a_date_that_is_not_iso_is_refused(reports: types.ModuleType) -> None:
	with pytest.raises(ToolError, match="YYYY-MM-DD"):
		reports.normalise_filters("Stock Balance", {"from_date": "tomorrow"}, CTX)


def test_defaults_are_only_the_ones_the_report_declares(reports: types.ModuleType) -> None:
	filters = reports.normalise_filters("BOM Stock Analysis", {"bom": "BOM-1", "qty_to_make": "20"}, CTX)
	assert filters == {"bom": "BOM-1 - TRS", "qty_to_make": 20.0}


def test_a_party_sets_its_party_type(reports: types.ModuleType) -> None:
	filters = reports.normalise_filters("Accounts Receivable", {"party": "Coastal"}, CTX)
	assert filters["party"] == ["Coastal - TRS"]
	assert filters["party_type"] == "Customer"


def test_status_choices_are_matched_and_listed(reports: types.ModuleType) -> None:
	filters = reports.normalise_filters("Sales Order Analysis", {"status": "to deliver"}, CTX)
	assert filters["status"] == ["To Deliver"]
	with pytest.raises(ToolError, match="any of To Pay"):
		reports.normalise_filters("Sales Order Analysis", {"status": "Overdue"}, CTX)


def test_a_missing_required_filter_is_named(reports: types.ModuleType) -> None:
	with pytest.raises(ToolError, match="BOM Stock Analysis needs bom"):
		reports.normalise_filters("BOM Stock Analysis", {"qty_to_make": 20}, CTX)


@pytest.fixture
def runnable(reports: types.ModuleType, stub: types.ModuleType, monkeypatch: pytest.MonkeyPatch):
	stub.local.foreman_config = SimpleNamespace(allowed_reports={"Stock Balance"}, allowed_doctypes=set())
	stub.db = SimpleNamespace(
		get_value=lambda *args, **kwargs: SimpleNamespace(
			is_standard="Yes", report_type="Script Report", disabled=0
		)
	)
	stub.clear_messages = lambda: None
	query_report = types.ModuleType("frappe.desk.query_report")
	desk = types.ModuleType("frappe.desk")
	desk.query_report = query_report
	monkeypatch.setitem(sys.modules, "frappe.desk", desk)
	monkeypatch.setitem(sys.modules, "frappe.desk.query_report", query_report)
	return query_report


def test_a_report_that_crashes_on_its_filters_becomes_a_correctable_error(
	reports: types.ModuleType, runnable: types.ModuleType
) -> None:
	def crash(*args: object, **kwargs: object) -> None:
		raise AttributeError("'str' object has no attribute 'get'")

	runnable.run = crash
	ctx = SimpleNamespace(user=SimpleNamespace(company="TRS", currency="NZD"))
	tool_input = reports.RunReportInput(report="stock balance", filters={"item_code": "310UB40"})
	with pytest.raises(ToolError) as caught:
		reports.run_report(tool_input, ctx)
	assert "could not run with these filters (AttributeError)" in caught.value.message
	assert "It accepts: company" in caught.value.message


def test_a_custom_report_is_not_run(reports: types.ModuleType, runnable: types.ModuleType, stub) -> None:
	stub.db.get_value = lambda *args, **kwargs: SimpleNamespace(
		is_standard="No", report_type="Report Builder", disabled=0
	)
	ctx = SimpleNamespace(user=SimpleNamespace(company="TRS", currency="NZD"))
	with pytest.raises(ToolError, match="custom report"):
		reports.run_report(reports.RunReportInput(report="Stock Balance"), ctx)


def test_an_unlisted_report_still_checks_dates(reports: types.ModuleType) -> None:
	assert reports.normalise_filters("Custom Thing", {"x": 1}, CTX) == {"x": 1}
	with pytest.raises(ToolError, match="YYYY-MM-DD"):
		reports.normalise_filters("Custom Thing", {"posting_date": "10/12/2026"}, CTX)


# Pure report helpers


def test_every_default_report_has_declared_filters() -> None:
	from foreman.defaults import DEFAULT_REPORTS

	assert set(DEFAULT_REPORTS) == set(REPORT_FILTERS)
	for specs in REPORT_FILTERS.values():
		assert accepted_text(specs)


@pytest.mark.parametrize("value", ["2026-02-30", "tomorrow", "10/12/2026", "2026-12-1", ""])
def test_bad_dates_are_refused(value: str) -> None:
	with pytest.raises(FilterError, match="YYYY-MM-DD"):
		parse_date("from_date", value)


def test_checks_and_lists() -> None:
	assert parse_check("x", True) == 1
	assert parse_check("x", "no") == 0
	with pytest.raises(FilterError):
		parse_check("x", "maybe")
	assert as_list("A, B") == ["A", "B"]
	assert as_list("A") == ["A"]
	assert as_list(["A", "", None]) == ["A"]


def test_the_total_row_is_split_off_and_empty_rows_dropped() -> None:
	columns = columns_of(
		[
			{"fieldname": "item_code", "label": "Item", "fieldtype": "Link"},
			{"label": "Balance Qty", "fieldtype": "Float"},
			"Warehouse:Link/Warehouse:120",
		]
	)
	assert [column["fieldname"] for column in columns] == ["item_code", "balance_qty", "warehouse"]
	data, totals = split_result(
		[
			{"item_code": "310UB40", "balance_qty": 78.0, "warehouse": "Raw Steel Yard - TRS"},
			{"item_code": "", "balance_qty": None},
			{"item_code": "  "},
			["Total", 96.0, None],
		],
		columns,
	)
	assert data == [{"item_code": "310UB40", "balance_qty": 78.0, "warehouse": "Raw Steel Yard - TRS"}]
	assert totals == {"item_code": "Total", "balance_qty": 96.0}


def test_no_total_row_gives_none() -> None:
	data, totals = split_result([{"a": 1}], columns_of([{"fieldname": "a"}]))
	assert data == [{"a": 1}]
	assert totals is None


# What the domain tools may read


@pytest.fixture
def allowlist(stub: types.ModuleType) -> types.ModuleType:
	stub.local.foreman_config = SimpleNamespace(
		allowed_doctypes={"Project": None, "Task": None, "Sales Invoice": None}, allowed_reports=set()
	)
	stub.readable = {"Project", "Sales Invoice"}
	stub.has_permission = lambda doctype, ptype="read", **kwargs: doctype in stub.readable
	return stub


def test_a_core_record_type_the_user_cannot_read_refuses_the_call(allowlist: types.ModuleType) -> None:
	base = importlib.import_module("foreman.tools.base")
	base.require("Project")
	allowlist.readable = {"Project"}
	with pytest.raises(ToolError, match="does not have permission to read Sales Invoice") as raised:
		base.require("Project", "Sales Invoice")
	assert raised.value.refusal == "permission"


def test_a_core_record_type_off_the_allowlist_refuses_the_call(allowlist: types.ModuleType) -> None:
	base = importlib.import_module("foreman.tools.base")
	with pytest.raises(ToolError, match="not a record type Foreman can read") as raised:
		base.require("Purchase Order")
	assert raised.value.refusal == "allowlist"


def test_a_supplementary_record_type_is_left_out_when_unreadable(allowlist: types.ModuleType) -> None:
	base = importlib.import_module("foreman.tools.base")
	assert base.unreadable("Project") is None
	assert base.unreadable("Task") == base.NO_PERMISSION
	assert base.unreadable("Purchase Order") == base.NOT_ALLOWED
	left_out = base.LeftOut()
	assert left_out.readable("Project", "projects")
	assert not left_out.readable("Task", "overdue tasks")
	assert not left_out.readable("Purchase Order", "open purchase orders")
	assert left_out.note() == (
		"Left out: overdue tasks, because you don't have permission to read Task in ERPNext; open "
		"purchase orders, because Foreman's settings don't let it read Purchase Order."
	)
	assert base.LeftOut().note() is None


def test_today_is_the_site_date_not_utc(stub: types.ModuleType) -> None:
	from datetime import UTC, datetime

	stub.utils.get_system_timezone = lambda: "Pacific/Auckland"
	base = importlib.import_module("foreman.tools.base")
	# 11:30 UTC on 9 December is 00:30 on 10 December in Auckland.
	assert base.site_today(datetime(2026, 12, 9, 11, 30, tzinfo=UTC)).isoformat() == "2026-12-10"


def test_stock_levels_show_quantities_with_their_short_unit(stub: types.ModuleType) -> None:
	stock = importlib.import_module("foreman.tools.stock")
	rows = [
		{"warehouse": "Raw Steel Yard - TRS", "actual_qty": 56.4, "projected_qty": 56.4},
		{"warehouse": "Fabrication WIP - TRS", "actual_qty": 0, "ordered_qty": 24, "projected_qty": 24},
	]
	assert stock._display(rows, "Metre") == {
		"columns": ["Warehouse", "On hand", "On order", "Projected"],
		"rows": [
			["Raw Steel Yard - TRS", "56.4 m", "0 m", "56.4 m"],
			["Fabrication WIP - TRS", "0 m", "24 m", "24 m"],
		],
	}
	assert stock._display(rows[:1], "Nos")["columns"] == ["Warehouse", "On hand", "Projected"]
