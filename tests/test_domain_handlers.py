"""The domain tool handlers against a stand-in `frappe` holding a small copy of the demo data.

The stand-in's `get_list` applies plain filters, so each test changes the data or the permissions and
checks what the handler makes of them: verdicts, key facts, display rows, left-out notes and refs.
"""

import importlib
import sys
import types
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from foreman.agent.tooling import PageContext, ToolContext, ToolError, UserContext
from foreman.tools.inputs import (
	CheckBomShortageInput,
	OverdueReceivablesInput,
	ProjectHealthInput,
	PurchaseOrdersDueInput,
	PurchasePriceHistoryInput,
	ReorderStatusInput,
)

MODULES = (
	"foreman.settings",
	"foreman.tools.base",
	"foreman.tools.manufacturing",
	"foreman.tools.projects",
	"foreman.tools.receivables",
	"foreman.tools.purchasing",
)
YARD, STORE, SITE = "Raw Steel Yard - TRS", "Consumables Store - TRS", "Site Store - TRS"
ALL_DOCTYPES = (
	"BOM",
	"Bin",
	"Customer",
	"Item",
	"Item Price",
	"Project",
	"Purchase Order",
	"Sales Invoice",
	"Supplier",
	"Task",
	"Warehouse",
	"Work Order",
)
TITLES = {"Item": "item_name", "Project": "project_name", "Customer": "customer_name", "Task": "subject"}
SUBMITTABLE = {"BOM", "Purchase Order", "Sales Invoice", "Work Order"}


def _matches(row: dict[str, Any], condition: list[Any]) -> bool:
	field, op, value = condition[-3:]
	have = row.get(field)
	if isinstance(have, date) and isinstance(value, str):
		have = have.isoformat()
	match op:
		case "=":
			return have == value
		case "!=":
			return have != value
		case "in":
			return have in value
		case "not in":
			return have not in value
		case "<":
			return have is not None and have < value
		case "<=":
			return have is not None and have <= value
		case ">":
			return have is not None and have > value
		case ">=":
			return have is not None and have >= value
		case "like":
			return str(value).strip("%").casefold() in str(have or "").casefold()
		case "is":
			return bool(have) == (value == "set")
	raise AssertionError(f"unexpected operator {op}")


def _conditions(filters: Any) -> list[list[Any]]:
	if not filters:
		return []
	if isinstance(filters, dict):
		return [
			[key, *value] if isinstance(value, list) else [key, "=", value] for key, value in filters.items()
		]
	return filters


class Meta:
	def __init__(self, doctype: str) -> None:
		self.title_field = TITLES.get(doctype)
		self.is_submittable = doctype in SUBMITTABLE

	def has_field(self, name: str) -> bool:
		return True


def _data() -> dict[str, list[dict[str, Any]]]:
	return {
		"Item": [
			{"name": "PF-18", "item_name": "Portal frame 18 m", "stock_uom": "Nos", "item_group": "Products"},
			{"name": "PF-24", "item_name": "Portal frame 24 m", "stock_uom": "Nos", "item_group": "Products"},
			{"name": "UB-410", "item_name": "410UB54", "stock_uom": "Metre", "item_group": "Steel"},
			{
				"name": "FAS-M20-60",
				"item_name": "M20 x 60 bolt",
				"stock_uom": "Nos",
				"item_group": "Fasteners",
				"company": "TRS",
				"supplier": "Pacific Fasteners Ltd",
			},
		],
		"BOM": [
			{"name": "BOM-PF-18-001", "item": "PF-18", "is_active": 1, "is_default": 1, "docstatus": 1},
			{"name": "BOM-PF-24-001", "item": "PF-24", "is_active": 1, "is_default": 1, "docstatus": 1},
			{"name": "BOM-PF-24-DRAFT", "item": "PF-24", "is_active": 1, "is_default": 0, "docstatus": 0},
		],
		"Bin": [
			_bin("UB-410", YARD, actual_qty=176.4, reserved_qty_for_production=248),
			_bin("FAS-M20-60", STORE, actual_qty=306, reserved_qty_for_production=480),
			_bin("FAS-M20-60", SITE, actual_qty=20),
		],
		"Warehouse": [
			{"name": YARD, "lft": 2, "rgt": 3},
			{"name": STORE, "lft": 4, "rgt": 5},
			{"name": SITE, "lft": 6, "rgt": 7},
		],
		"Work Order": [
			_work_line("UB-410", YARD, 248),
			_work_line("FAS-M20-60", STORE, 480),
		],
		"Purchase Order": [],
		"Project": [
			_project("PROJ-0001", "Te Rapa Warehouse", "Completed", 300000, 280000, 100, date(2026, 6, 30)),
			_project("PROJ-0002", "Coastal DC", "Open", 226000, 244737.08, 95.5, date(2026, 11, 26)),
			_project("PROJ-0003", "Harbour Canopy", "Open", 330000, 59563.15, 27.25, date(2026, 12, 4)),
		],
		"Task": [
			{
				"name": "TASK-1",
				"subject": "Roof sheeting",
				"project": "PROJ-0002",
				"status": "Open",
				"exp_end_date": date(2026, 11, 20),
			}
		],
		"Sales Invoice": [
			_invoice("SINV-11", "CUST-PUK", "Pukeko Homes", date(2026, 9, 20), 30762.5),
			_invoice("SINV-13", "CUST-COA", "Coastal Logistics", date(2026, 10, 20), 140300),
			_invoice("SINV-14", "CUST-NOR", "Northbank", date(2026, 10, 20), 14732.97),
			_invoice("SINV-26", "CUST-COA", "Coastal Logistics", date(2026, 12, 9), 50174.5),
		],
		"Customer": [],
		"Supplier": [{"name": "Pacific Fasteners Ltd"}],
		"Item Price": [
			{
				"item_code": "FAS-M20-60",
				"price_list": "Standard Buying",
				"supplier": None,
				"price_list_rate": 2.85,
				"valid_from": None,
				"valid_upto": None,
				"buying": 1,
			}
		],
	}


def _bin(item: str, warehouse: str, **quantities: float) -> dict[str, Any]:
	row: dict[str, Any] = {"item_code": item, "warehouse": warehouse}
	for key in (
		"actual_qty",
		"ordered_qty",
		"indented_qty",
		"planned_qty",
		"reserved_qty",
		"reserved_qty_for_production",
		"reserved_qty_for_sub_contract",
		"reserved_qty_for_production_plan",
	):
		row[key] = quantities.get(key, 0)
	row["projected_qty"] = (
		row["actual_qty"] + row["ordered_qty"] + row["indented_qty"] + row["planned_qty"]
	) - (
		row["reserved_qty"]
		+ row["reserved_qty_for_production"]
		+ row["reserved_qty_for_sub_contract"]
		+ row["reserved_qty_for_production_plan"]
	)
	return row


def _work_line(item: str, warehouse: str, required: float, product: str = "PF-18") -> dict[str, Any]:
	return {
		"name": "MFG-WO-00018",
		"production_item": product,
		"qty": 20,
		"status": "Not Started",
		"project": "PROJ-0003",
		"skip_transfer": 0,
		"docstatus": 1,
		"item_code": item,
		"source_warehouse": warehouse,
		"required_qty": required,
		"transferred_qty": 0,
		"consumed_qty": 0,
		"subcontracted_qty": 0,
	}


def _project(
	name: str, title: str, status: str, estimate: float, materials: float, complete: float, end: date
) -> dict[str, Any]:
	return {
		"name": name,
		"project_name": title,
		"status": status,
		"estimated_costing": estimate,
		"total_costing_amount": 0,
		"total_purchase_cost": 0,
		"total_consumed_material_cost": materials,
		"percent_complete": complete,
		"expected_end_date": end,
		"total_billed_amount": 0,
	}


def _invoice(name: str, customer: str, title: str, due: date, amount: float) -> dict[str, Any]:
	return {
		"name": name,
		"customer": customer,
		"customer_name": title,
		"due_date": due,
		"outstanding_amount": amount,
		"currency": "NZD",
		"docstatus": 1,
		"is_return": 0,
	}


def _po_line(order: str, item: str, qty: float, **extra: Any) -> dict[str, Any]:
	row = {
		"name": order,
		"supplier": "Pacific Fasteners Ltd",
		"status": "To Receive and Bill",
		"docstatus": 1,
		"item_code": item,
		"item_name": item,
		"qty": qty,
		"received_qty": 0,
		"uom": "Nos",
		"conversion_factor": 1,
		"stock_qty": qty,
		"schedule_date": date(2026, 12, 15),
		"expected_delivery_date": None,
		"transaction_date": date(2026, 11, 1),
		"rate": 3,
		"amount": qty * 3,
	}
	row.update(extra)
	return row


BOMS = {
	"BOM-PF-18-001": (1, [("UB-410", 12.4, YARD), ("FAS-M20-60", 24, STORE)]),
	"BOM-PF-24-001": (1, [("UB-410", 14, YARD), ("FAS-M20-60", 24, STORE)]),
}


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> Iterator[types.ModuleType]:
	frappe = types.ModuleType("frappe")
	frappe.tables = _data()
	frappe.readable = set(ALL_DOCTYPES)
	frappe.whole_units = {"Nos"}
	frappe._ = lambda text, *args, **kwargs: text
	frappe.local = SimpleNamespace(
		foreman_config=SimpleNamespace(allowed_doctypes=dict.fromkeys(ALL_DOCTYPES), allowed_reports=set())
	)
	frappe.PermissionError = type("PermissionError", (Exception,), {})
	frappe.DoesNotExistError = type("DoesNotExistError", (Exception,), {})
	frappe.ValidationError = type("ValidationError", (Exception,), {})
	frappe.clear_messages = lambda: None
	frappe.get_meta = Meta
	frappe.has_permission = lambda doctype, ptype="read", doc=None, **kwargs: doctype in frappe.readable

	def get_list(
		doctype: str,
		filters: Any = None,
		or_filters: Any = None,
		fields: Any = None,
		pluck: str | None = None,
		limit: int | None = None,
		**kwargs: Any,
	) -> list[Any]:
		assert doctype in frappe.readable, f"read {doctype} without permission"
		rows = [row for row in frappe.tables[doctype] if all(_matches(row, c) for c in _conditions(filters))]
		if or_filters:
			rows = [row for row in rows if any(_matches(row, c) for c in or_filters)]
		if fields and isinstance(fields[0], dict):
			return [{"count": len(rows)}]
		if doctype == "Item":
			rows = [
				{
					**row,
					"default_company": row.get("company"),
					"default_warehouse": None,
				}
				for row in rows
			]
		rows = rows[:limit] if limit else rows
		return [row[pluck] for row in rows] if pluck else [dict(row) for row in rows]

	def get_doc(doctype: str, name: str) -> Any:
		quantity, lines = BOMS[name]
		items = [
			SimpleNamespace(
				item_code=code,
				stock_qty=qty,
				source_warehouse=source,
				bom_no=None,
				get=lambda key, default=None: default,
			)
			for code, qty, source in lines
		]
		return SimpleNamespace(items=items, quantity=quantity, get=lambda key, default=None: default)

	frappe.get_list = get_list
	frappe.get_doc = get_doc
	frappe.get_cached_value = lambda doctype, name, field: int(name in frappe.whole_units)
	utils = types.ModuleType("frappe.utils")
	utils.get_system_timezone = lambda: "Pacific/Auckland"
	utils.strip_html = lambda text: text
	frappe.utils = utils
	model = types.ModuleType("frappe.model")
	model.default_fields = ("name",)
	model.no_value_fields = ()
	model.display_fieldtypes = ()
	model.table_fields = ()
	frappe.model = model
	for name, module in (("frappe", frappe), ("frappe.utils", utils), ("frappe.model", model)):
		monkeypatch.setitem(sys.modules, name, module)
	for name in MODULES:
		monkeypatch.delitem(sys.modules, name, raising=False)
	yield frappe
	for name in MODULES:
		sys.modules.pop(name, None)


def _ctx() -> ToolContext:
	user = UserContext(
		user="kiri@example.com",
		full_name="Kiri",
		roles=("Foreman User",),
		company="TRS",
		currency="NZD",
		time_zone="Pacific/Auckland",
	)
	page = PageContext(view="other", doctype=None, docname=None, route="")
	# 23:00 UTC on 9 December is 12:00 on 10 December in Auckland.
	return ToolContext(
		user=user,
		session_id="s",
		turn_id="t",
		call_id="c",
		page=page,
		now=datetime(2026, 12, 9, 23, 0, tzinfo=UTC),
	)


def _run(module: str, handler: str) -> Callable[[Any], Any]:
	function = getattr(importlib.import_module(f"foreman.tools.{module}"), handler)
	return lambda tool_input: function(tool_input, _ctx())


# check_bom_shortage


def test_another_products_work_order_holds_the_stock(fake: types.ModuleType) -> None:
	result = _run("manufacturing", "check_bom_shortage")(CheckBomShortageInput(item="PF-24", quantity=5))
	content = result.content
	assert content["verdict"] == "short of 2 of 2 components"
	assert content["buildable_now"] == 0
	assert content["display"]["rows"][0] == ["410UB54 (UB-410)", "70 m", "0 m", "70 m"]
	facts = " ".join(content["key_facts"])
	assert "Work order MFG-WO-00018 (20 PF-18, Not Started) holds 248 m of UB-410, 480 of FAS-M20-60" in facts
	assert "4 could be built" not in facts
	assert [ref.name for ref in result.refs] == ["MFG-WO-00018", "BOM-PF-24-001"]


def test_the_products_own_work_order_counts_as_available(fake: types.ModuleType) -> None:
	result = _run("manufacturing", "check_bom_shortage")(CheckBomShortageInput(item="PF-18", quantity=20))
	content = result.content
	assert content["verdict"] == "short of 2 of 2 components"
	assert content["buildable_now"] == 12
	assert content["display"]["columns"] == ["Component", "Need", "Available", "Short"]
	assert content["display"]["rows"] == [
		["410UB54 (UB-410)", "248 m", "176.4 m", "71.6 m"],
		["M20 x 60 bolt (FAS-M20-60)", "480", "306", "174"],
	]
	facts = content["key_facts"]
	assert facts[0] == "20 PF-18: short of 2 of 2 components."
	assert (
		facts[1] == "12 could be built from available stock now; M20 x 60 bolt (FAS-M20-60) runs out first."
	)
	assert "Nothing is on order for the short components." in facts
	assert any(fact.startswith("Work order MFG-WO-00018 for 20 PF-18 is already open") for fact in facts)
	assert "20 more M20 x 60 bolt (FAS-M20-60) is in other warehouses and not counted." in facts
	assert content["short"] == [
		{"item": "UB-410", "short": 71.6, "unit": "m"},
		{"item": "FAS-M20-60", "short": 174, "unit": ""},
	]
	assert content["stock_counted_in"] == [STORE, YARD]
	assert "components" not in content


def test_a_sales_reservation_is_never_available(fake: types.ModuleType) -> None:
	fake.tables["Bin"][1]["reserved_qty"] = 6
	result = _run("manufacturing", "check_bom_shortage")(CheckBomShortageInput(item="PF-18", quantity=20))
	assert result.content["display"]["rows"][1] == ["M20 x 60 bolt (FAS-M20-60)", "480", "300", "180"]


def test_on_order_is_in_the_stock_unit_with_its_date(fake: types.ModuleType) -> None:
	fake.tables["Purchase Order"] = [
		_po_line("PUR-ORD-00040", "FAS-M20-60", 2, conversion_factor=100, uom="Box"),
	]
	result = _run("manufacturing", "check_bom_shortage")(CheckBomShortageInput(item="PF-18", quantity=20))
	assert "M20 x 60 bolt (FAS-M20-60): 200 on order, due 15 Dec." in result.content["key_facts"]
	assert result.refs[0].name == "PUR-ORD-00040"


def test_unreadable_work_orders_and_orders_are_left_out_with_the_reason(fake: types.ModuleType) -> None:
	fake.readable -= {"Work Order"}
	del fake.local.foreman_config.allowed_doctypes["Purchase Order"]
	result = _run("manufacturing", "check_bom_shortage")(CheckBomShortageInput(item="PF-18", quantity=20))
	content = result.content
	assert content["left_out"] == (
		"Left out: open purchase orders, because Foreman's settings don't let it read Purchase Order; which "
		"reservations belong to open work orders, because you don't have permission to read Work Order in ERPNext."
	)
	assert content["buildable_now"] == 0
	assert not any("MFG-WO" in fact or "on order" in fact for fact in content["key_facts"])
	assert [ref.doctype for ref in result.refs] == ["BOM"]


def test_a_warehouse_the_user_cannot_see_is_not_counted_or_named(fake: types.ModuleType) -> None:
	fake.tables["Warehouse"] = [row for row in fake.tables["Warehouse"] if row["name"] != STORE]
	result = _run("manufacturing", "check_bom_shortage")(CheckBomShortageInput(item="PF-18", quantity=1))
	content = result.content
	assert content["stock_counted_in"] == [YARD]
	assert (
		f"stock in {STORE}, because you don't have permission to read Warehouse in ERPNext"
		in content["left_out"]
	)
	assert content["display"]["rows"] == [["M20 x 60 bolt (FAS-M20-60)", "24", "0", "24"]]


def test_a_whole_unit_item_needs_a_whole_quantity(fake: types.ModuleType) -> None:
	with pytest.raises(ToolError, match="whole quantity"):
		_run("manufacturing", "check_bom_shortage")(CheckBomShortageInput(item="PF-18", quantity=2.5))


def test_only_a_submitted_active_bom_is_used(fake: types.ModuleType) -> None:
	with pytest.raises(ToolError, match="not submitted and active"):
		_run("manufacturing", "check_bom_shortage")(CheckBomShortageInput(item="BOM-PF-24-DRAFT"))


@pytest.mark.parametrize(
	("row", "expected"),
	[
		({"bom_no": None}, False),
		({"bom_no": "BOM-SUB", "do_not_explode": 0}, True),
		({"bom_no": "BOM-SUB", "do_not_explode": 1}, False),
		({"bom_no": "BOM-SUB", "do_not_explode": 1, "is_phantom_item": 1}, True),
	],
)
def test_phantoms_always_explode_and_do_not_explode_lines_never(
	fake: types.ModuleType, row: dict, expected: bool
) -> None:
	manufacturing = importlib.import_module("foreman.tools.manufacturing")
	assert manufacturing.explodes(row) is expected


# get_project_health


def test_a_named_project_is_found_whatever_its_status(fake: types.ModuleType) -> None:
	for text in ("Te Rapa", "PROJ-0001"):
		result = _run("projects", "get_project_health")(ProjectHealthInput(project=text))
		content = result.content
		assert content["summary"] == "1 project: 0 over budget, 0 late, 0 at risk."
		assert content["key_facts"][0].startswith("Te Rapa Warehouse is completed; within budget")
		assert "display" not in content
		assert [ref.name for ref in result.refs] == ["PROJ-0001"]


def test_open_projects_flagged_first_with_facts_and_table(fake: types.ModuleType) -> None:
	result = _run("projects", "get_project_health")(ProjectHealthInput())
	content = result.content
	assert content["summary"] == "2 open projects: 1 over budget, 2 late, 0 at risk."
	assert content["key_facts"][0] == (
		"Coastal DC is open; over budget by $18,737, cost $244,737 of $226,000 (108%); 14 days late "
		"(due 26 Nov); 95.5% complete; 1 overdue task, oldest Roof sheeting due 20 Nov."
	)
	assert content["display"]["rows"][1] == [
		"Harbour Canopy",
		"$59,563 of $330,000 (18%)",
		"6 days (due 4 Dec)",
		"0",
	]
	assert len(result.refs) == 2


def test_unreadable_tasks_are_left_out_with_the_reason(fake: types.ModuleType) -> None:
	fake.readable -= {"Task"}
	content = _run("projects", "get_project_health")(ProjectHealthInput()).content
	assert (
		content["left_out"]
		== "Left out: overdue tasks, because you don't have permission to read Task in ERPNext."
	)
	assert content["display"]["columns"][-1] == "Complete"
	assert "overdue task" not in content["key_facts"][0]


# get_overdue_receivables


def test_more_than_thirty_days_is_strict_and_grouped_by_customer(fake: types.ModuleType) -> None:
	result = _run("receivables", "get_overdue_receivables")(OverdueReceivablesInput(more_than_days=30))
	content = result.content
	assert (
		content["key_facts"][0]
		== "3 invoices more than 30 days overdue, $185,795 in total, from 3 customers."
	)
	assert content["key_facts"][1].startswith("Oldest: SINV-11 to Pukeko Homes, $30,763, due 20 Sep, 81 days")
	assert content["display"]["rows"][0] == ["Coastal Logistics", "$140,300", "51 days", "1"]
	assert content["customers"][0] == {
		"customer": "CUST-COA",
		"name": "Coastal Logistics",
		"invoices": ["SINV-13"],
		"overdue": "Invoice SINV-13 for $140,300 was due on 20 Oct and is 51 days overdue.",
	}
	assert [row["name"] for row in content["customers"]] == ["Coastal Logistics", "Pukeko Homes", "Northbank"]
	assert content["customers"][2]["overdue"] == (
		"Invoice SINV-14 for $14,733 was due on 20 Oct and is 51 days overdue."
	)
	assert [ref.name for ref in result.refs] == ["CUST-COA", "CUST-PUK", "CUST-NOR"]


def test_one_day_overdue_counts_for_plain_overdue(fake: types.ModuleType) -> None:
	content = _run("receivables", "get_overdue_receivables")(OverdueReceivablesInput()).content
	assert content["key_facts"][0] == "4 invoices overdue, $235,970 in total, from 3 customers."
	assert content["customers"][0]["invoices"] == ["SINV-13", "SINV-26"]
	assert content["customers"][0]["overdue"] == (
		"Invoices SINV-13 ($140,300, due 20 Oct, 51 days overdue) and SINV-26 ($50,175, due 9 Dec, "
		"1 day overdue) are overdue, $190,475 in total."
	)


def test_a_customer_in_another_currency_is_totalled_in_their_own(fake: types.ModuleType) -> None:
	# Mixed currencies make the result's currency the user's; a customer's total must not take it.
	for row in fake.tables["Sales Invoice"]:
		if row["customer"] == "CUST-COA":
			row["currency"] = "GBP"
	content = _run("receivables", "get_overdue_receivables")(OverdueReceivablesInput()).content
	assert any("mix currencies" in fact for fact in content["key_facts"])
	coastal = next(row for row in content["customers"] if row["customer"] == "CUST-COA")
	assert coastal["overdue"].endswith("are overdue, GBP 190,475 in total.")
	assert "GBP 140,300" in coastal["overdue"]


# get_purchase_orders_due


def test_only_overdue_lists_late_orders(fake: types.ModuleType) -> None:
	fake.tables["Purchase Order"] = [
		_po_line("PO-LATE", "FAS-M20-60", 100, schedule_date=date(2026, 12, 1)),
		_po_line("PO-SOON", "FAS-M20-60", 50, schedule_date=date(2026, 12, 11)),
	]
	result = _run("purchasing", "get_purchase_orders_due")(PurchaseOrdersDueInput(only_overdue=True))
	content = result.content
	assert content["key_facts"][0] == "1 purchase order with 1 line still to receive already late."
	assert (
		content["key_facts"][1] == "PO-LATE from Pacific Fasteners Ltd: 1 line, expected 1 Dec (9 days late)."
	)
	assert content["display"]["rows"] == [
		["Pacific Fasteners Ltd (PO-LATE)", "FAS-M20-60", "100", "1 Dec (9 days late)"]
	]
	assert "lines" not in content


def test_no_late_orders_is_said_plainly(fake: types.ModuleType) -> None:
	result = _run("purchasing", "get_purchase_orders_due")(PurchaseOrdersDueInput(only_overdue=True))
	assert result.content["key_facts"] == ["No open purchase order line is already late."]
	assert result.summary == "Found 0 purchase orders already late"
	assert result.refs == ()


def test_orders_due_this_week_count_late_ones(fake: types.ModuleType) -> None:
	fake.tables["Purchase Order"] = [
		_po_line("PO-LATE", "FAS-M20-60", 100, schedule_date=date(2026, 12, 1)),
		_po_line("PO-SOON", "FAS-M20-60", 50, received_qty=20, schedule_date=date(2026, 12, 11)),
	]
	content = _run("purchasing", "get_purchase_orders_due")(PurchaseOrdersDueInput()).content
	assert (
		content["key_facts"][0]
		== "2 purchase orders with 2 lines still to receive due by 17 Dec, 1 of them late."
	)
	assert content["display"]["rows"][1][2:] == ["30", "11 Dec (in 1 day)"]


# get_reorder_status


def _reorder_rule(**extra: Any) -> dict[str, Any]:
	return {
		"name": "FAS-M20-60",
		"item_name": "M20 x 60 bolt",
		"stock_uom": "Nos",
		"item_group": "Fasteners",
		"disabled": 0,
		"is_stock_item": 1,
		"warehouse": STORE,
		"warehouse_group": None,
		"level": 500,
		"reorder_qty": 2000,
		"company": "TRS",
		"supplier": "Pacific Fasteners Ltd",
		**extra,
	}


def test_reorder_fact_is_built_from_the_bin(fake: types.ModuleType) -> None:
	fake.tables["Item"] = [_reorder_rule()]
	content = _run("purchasing", "get_reorder_status")(ReorderStatusInput()).content
	assert content["key_facts"] == [
		"1 item of 1 reorder level checked needs ordering.",
		"M20 x 60 bolt (FAS-M20-60): 306 on hand, 480 reserved for work orders, 0 on order, so projected stock "
		"is -174, below the reorder level of 500. On hand alone is at or below the level. Suggested order "
		"2,000 from Pacific Fasteners Ltd.",
	]
	assert content["items"] == [
		{
			"item": "FAS-M20-60",
			"name": "M20 x 60 bolt",
			"suggested_qty": 2000,
			"supplier": "Pacific Fasteners Ltd",
		}
	]
	assert content["display"]["rows"] == [
		[
			"M20 x 60 bolt (FAS-M20-60)",
			"306",
			"On hand at or below the level of 500",
			"2,000 from Pacific Fasteners Ltd",
		]
	]


def test_a_warehouse_group_sums_the_warehouses_inside_it(fake: types.ModuleType) -> None:
	fake.tables["Warehouse"].append({"name": "All Stores - TRS", "lft": 1, "rgt": 8})
	fake.tables["Item"] = [_reorder_rule(warehouse_group="All Stores - TRS")]
	fact = _run("purchasing", "get_reorder_status")(ReorderStatusInput()).content["key_facts"][1]
	# 176.4 m of beams are not bolts: only the bolt bins count, 306 + 20 on hand.
	assert fact.startswith("M20 x 60 bolt (FAS-M20-60): 326 on hand, 480 reserved for work orders")


# get_purchase_price_history


def test_price_history_is_one_row_per_order(fake: types.ModuleType) -> None:
	fake.tables["Purchase Order"] = [
		_po_line("PO-32", "FAS-M20-60", 300, rate=3.10, amount=930, transaction_date=date(2026, 11, 13)),
		_po_line("PO-32", "FAS-M20-60", 70, rate=3.20, amount=224.4, transaction_date=date(2026, 11, 13)),
		_po_line("PO-18", "FAS-M20-60", 700, rate=2.85, amount=1995, transaction_date=date(2026, 8, 7)),
	]
	fake.readable -= {"Item Price"}
	result = _run("purchasing", "get_purchase_price_history")(PurchasePriceHistoryInput(item="FAS-M20-60"))
	content = result.content
	assert content["display"]["rows"] == [
		["13 Nov", "Pacific Fasteners Ltd", "370", "$3.12"],
		["7 Aug", "Pacific Fasteners Ltd", "700", "$2.85"],
	]
	assert content["key_facts"] == [
		"M20 x 60 bolt (FAS-M20-60): Up $0.27 (+9.5%) on the previous order, from $2.85 (7 Aug) to $3.12 (13 Nov)."
	]
	assert (
		content["left_out"]
		== "Left out: current price list rates, because you don't have permission to read Item Price in ERPNext."
	)
	assert "2.85" not in str(
		{key: value for key, value in content.items() if key != "key_facts" and key != "display"}
	)
	assert [ref.name for ref in result.refs] == ["PO-32", "PO-18"]


def test_price_list_rates_when_readable(fake: types.ModuleType) -> None:
	fake.tables["Purchase Order"] = [
		_po_line("PO-18", "FAS-M20-60", 700, rate=2.85, amount=1995, transaction_date=date(2026, 8, 7)),
	]
	content = _run("purchasing", "get_purchase_price_history")(
		PurchasePriceHistoryInput(item="FAS-M20-60")
	).content
	assert content["key_facts"] == [
		"M20 x 60 bolt (FAS-M20-60): only one order, at $2.85 (7 Aug); nothing to compare with.",
		"M20 x 60 bolt (FAS-M20-60) price list now: $2.85 standard.",
	]


# Item lookup shared by the tools


def test_loose_words_find_the_clear_item_and_close_ones_ask(fake: types.ModuleType) -> None:
	fake.tables["Item"].append(
		{"name": "FAS-HD-M20", "item_name": "M20 holding-down bolt set", "stock_uom": "Nos"}
	)
	for row in fake.tables["Item"]:
		row.setdefault("disabled", 0)
	base = importlib.import_module("foreman.tools.base")
	assert base.one_item("M20 bolts")["name"] == "FAS-M20-60"
	assert base.resolve_item("M20 bolts")[1] == "Item taken as M20 x 60 bolt (FAS-M20-60)."
	assert base.resolve_item("FAS-M20-60")[1] is None
	with pytest.raises(
		ToolError, match=r"2 items fit 'portal frame' equally well: Portal frame 18 m \(PF-18\)"
	):
		base.one_item("portal frame")
	page = PageContext(view="form", doctype="Item", docname="PF-24", route="/desk/item/PF-24")
	chosen, assumed = base.resolve_item("portal frame", base.ItemHints(page=page))
	assert chosen["name"] == "PF-24"
	assert assumed == "Item taken as Portal frame 24 m (PF-24), the item on this page."
