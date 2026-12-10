"""trace_heat: the arithmetic in `foreman.tools.tracing`, and the handler against a stand-in `frappe`
holding the recalled heat's movements as the demo seeds them."""

import importlib
import sys
import types
from collections.abc import Iterator
from datetime import date
from types import SimpleNamespace
from typing import Any

import pytest

from foreman.agent.tooling import ToolError
from foreman.tools import tracing
from foreman.tools.inputs import TraceHeatInput
from tests.test_domain_handlers import Meta, _conditions, _ctx, _matches

YARD, WIP = "Raw Steel Yard - TRS", "Fabrication WIP - TRS"
HEAT, OTHER = "HR24117", "KP41902"
TRANSFER = "Material Transfer for Manufacture"


def _move(voucher: str, warehouse: str, qty: float, day: date, heat: str = HEAT, kind: str = "Stock Entry"):
	return tracing.Movement(heat, "360UB45", kind, voucher, warehouse, qty, day)


def _story() -> tuple[list[tracing.Movement], dict[str, tracing.EntryInfo]]:
	"""240 m received; 8 m to the Te Rapa job and 112.8 m to the Harbour job; 119.2 m left in the yard."""
	moves = [
		_move("MAT-PRE-6", YARD, 240, date(2026, 7, 10), kind="Purchase Receipt"),
		_move("STE-1", YARD, -8, date(2026, 7, 13)),
		_move("STE-1", WIP, 8, date(2026, 7, 13)),
		_move("STE-2", WIP, -8, date(2026, 7, 24)),
		_move("STE-3", YARD, -112.8, date(2026, 9, 16)),
		_move("STE-3", WIP, 112.8, date(2026, 9, 16)),
		_move("STE-4", WIP, -112.8, date(2026, 10, 1)),
	]
	entries = {
		"STE-1": tracing.EntryInfo(TRANSFER, "WO-2", "PROJ-0001", date(2026, 7, 13)),
		"STE-2": tracing.EntryInfo("Manufacture", "WO-2", "PROJ-0001", date(2026, 7, 24)),
		"STE-3": tracing.EntryInfo(TRANSFER, "WO-12", "PROJ-0003", date(2026, 9, 16)),
		"STE-4": tracing.EntryInfo("Manufacture", "WO-12", "PROJ-0003", date(2026, 10, 1)),
	}
	return moves, entries


INFO = tracing.HeatInfo(
	heat=HEAT,
	item="360UB45",
	item_name="360UB45 universal beam",
	unit="Metre",
	supplier="Kaimai Steel Distributors Ltd",
	cast_on=date(2026, 6, 14),
	mill="Hokianga Rolling Mills Ltd",
	certificate="HR-MTC-58202",
	grade="AS/NZS 3679.1 grade 300",
)


@pytest.mark.parametrize(
	("text", "expected"), [("hr-24117", "HR24117"), (" HR 24117 ", "HR24117"), ("24117", "24117"), ("--", "")]
)
def test_heat_numbers_are_matched_loosely(text: str, expected: str) -> None:
	assert tracing.normalise_heat(text) == expected


def test_a_movement_takes_its_sign_from_the_bundle_direction() -> None:
	row = {"batch_no": HEAT, "voucher_type": "Stock Entry", "voucher_no": "STE-1", "warehouse": YARD}
	assert tracing.movement({**row, "qty": 8, "type_of_transaction": "Outward"}).qty == -8
	assert tracing.movement({**row, "qty": -8, "type_of_transaction": "Outward"}).qty == -8
	assert (
		tracing.movement({**row, "qty": 8, "type_of_transaction": "Inward", "entry_warehouse": WIP}).warehouse
		== WIP
	)


def test_received_is_used_plus_in_stock_and_transfers_cancel_out() -> None:
	result = tracing.trace(*_story())
	assert [(a.voucher_no, a.qty) for a in result.received] == [("MAT-PRE-6", 240)]
	assert [(u.work_order, u.project, round(u.qty, 3), u.finished) for u in result.used] == [
		("WO-12", "PROJ-0003", 112.8, date(2026, 10, 1)),
		("WO-2", "PROJ-0001", 8, date(2026, 7, 24)),
	]
	assert {place: round(qty, 3) for place, qty in result.on_hand.items()} == {YARD: 119.2}
	assert not result.other
	assert (
		tracing.balance_fact(result, "Metre")
		== "240 m received = 120.8 m used in 2 work orders + 119.2 m in stock."
	)


def test_a_stock_entry_the_user_cannot_see_is_never_counted_as_used() -> None:
	moves, entries = _story()
	del entries["STE-4"]
	result = tracing.trace(moves, entries)
	assert [use.work_order for use in result.used] == ["WO-2"]
	assert [(out.voucher_no, round(out.qty, 3)) for out in result.other] == [("STE-4", 112.8)]
	assert tracing.balance_fact(result, "Metre").endswith("+ 112.8 m out other ways.")


def test_heats_used_and_left_are_worked_out_per_heat() -> None:
	moves, entries = _story()
	moves.append(_move("STE-4", WIP, -74.4, date(2026, 10, 1), heat=OTHER))
	moves.append(_move("MAT-PRE-9", YARD, 180, date(2026, 11, 6), heat=OTHER, kind="Purchase Receipt"))
	used = tracing.heats_used(moves, entries)
	assert {wo: {h: round(q, 3) for h, q in heats.items()} for wo, heats in used.items()} == {
		"WO-12": {HEAT: 112.8, OTHER: 74.4},
		"WO-2": {HEAT: 8},
	}
	stock = tracing.on_hand_by_heat(moves)
	assert {h: {p: round(q, 3) for p, q in places.items()} for h, places in stock.items()} == {
		HEAT: {YARD: 119.2},
		# A warehouse a heat has gone below nothing in (its receipt was not read) is not stock.
		OTHER: {YARD: 180},
	}


def test_the_sentences_carry_every_figure_written_out() -> None:
	result = tracing.trace(*_story())
	today = date(2026, 12, 10)
	assert tracing.describe_heat(INFO, today) == (
		"Heat HR24117 is 360UB45 (360UB45 universal beam), cast by Hokianga Rolling Mills Ltd on 14 Jun, "
		"mill certificate HR-MTC-58202, AS/NZS 3679.1 grade 300."
	)
	assert tracing.arrival_fact(result.received[0], INFO, today) == (
		"240 m received from Kaimai Steel Distributors Ltd on purchase receipt MAT-PRE-6 on 10 Jul."
	)
	assert tracing.stock_fact(result, "Metre") == "Still in stock: 119.2 m in Raw Steel Yard - TRS."
	work = tracing.WorkOrderInfo(
		"PF-18",
		6,
		"Harbour Warehouse (PROJ-0003)",
		(("MAT-DN-9", "Harbourview Properties Ltd", date(2026, 10, 5)),),
	)
	assert tracing.use_fact(result.used[0], INFO, work, today) == (
		"112.8 m used in work order WO-12 to make 6 PF-18 for project Harbour Warehouse (PROJ-0003), "
		"finished 1 Oct; delivered to Harbourview Properties Ltd on MAT-DN-9 (5 Oct)."
	)
	assert tracing.use_fact(result.used[1], INFO, None, today) == (
		"8 m used in work order WO-2 for project PROJ-0001, finished 24 Jul."
	)


def test_a_stock_count_is_opening_stock_only_as_the_first_movement() -> None:
	moves = [
		_move("RECO-1", YARD, 100, date(2026, 4, 25), kind="Stock Reconciliation"),
		_move("STE-9", YARD, -30, date(2026, 5, 2)),
		_move("RECO-2", YARD, 5, date(2026, 8, 31), kind="Stock Reconciliation"),
	]
	result = tracing.trace(moves, {})
	today = date(2026, 12, 10)
	assert [(arrival.voucher_no, arrival.opening) for arrival in result.received] == [
		("RECO-1", True),
		("RECO-2", False),
	]
	assert tracing.arrival_fact(result.received[0], INFO, today) == (
		"100 m came in as opening stock (RECO-1) on 25 Apr."
	)
	assert tracing.arrival_fact(result.received[1], INFO, today) == (
		"5 m added by stock count adjustment RECO-2 on 31 Aug."
	)
	rows = tracing.forward_display(result, INFO, {}, today)["rows"]
	assert [row[0] for row in rows[:2]] == ["Opening stock", "Stock count adjustment"]
	# A count after a receipt is never opening stock.
	later = tracing.trace(
		[_move("MAT-PRE-6", YARD, 240, date(2026, 7, 10), kind="Purchase Receipt"), *moves[2:]], {}
	)
	assert [arrival.opening for arrival in later.received] == [False, False]


def test_the_tables_fit_the_panel() -> None:
	result = tracing.trace(*_story())
	display = tracing.forward_display(result, INFO, {}, date(2026, 12, 10))
	assert display["columns"] == ["Where", "Quantity", "Record", "Date"]
	assert display["rows"][0] == [
		"Received from Kaimai Steel Distributors Ltd",
		"240 m",
		"MAT-PRE-6",
		"10 Jul",
	]
	assert display["rows"][1] == ["In stock, Raw Steel Yard - TRS", "119.2 m", "", ""]
	assert display["rows"][2] == ["Used, PROJ-0003", "112.8 m", "WO-12", "1 Oct"]
	backward = tracing.backward_display({"WO-12": {HEAT: 112.8, OTHER: 74.4}}, {HEAT: INFO})
	assert backward["columns"] == ["Heat", "Section", "Used", "Mill certificate"]
	assert backward["rows"] == [[HEAT, "360UB45", "112.8 m", "HR-MTC-58202"], [OTHER, "", "74.4", ""]]


# The handler


def _bundle(
	name: str, voucher: str, kind: str, direction: str, warehouse: str, qty: float, day: str, heat: str = HEAT
):
	return {
		"name": name,
		"voucher_type": kind,
		"voucher_no": voucher,
		"type_of_transaction": direction,
		"posting_datetime": f"{day} 10:00:00",
		"warehouse": warehouse,
		"item_code": "360UB45" if heat == HEAT else "410UB54",
		"entry": f"{name}-1",
		"batch_no": heat,
		"qty": qty if direction == "Inward" else -qty,
		"entry_warehouse": warehouse,
		"docstatus": 1,
		"is_cancelled": 0,
	}


def _tables() -> dict[str, list[dict[str, Any]]]:
	return {
		"Batch": [
			{
				"name": HEAT,
				"item": "360UB45",
				"item_name": "360UB45",
				"stock_uom": "Metre",
				"supplier": "Kaimai Steel Distributors Ltd",
				"manufacturing_date": date(2026, 6, 14),
				"mill": "Hokianga Rolling Mills Ltd",
				"mill_certificate": "HR-MTC-58202",
				"steel_grade": "AS/NZS 3679.1 grade 300",
				"batch_qty": 119.2,
			},
			{
				"name": OTHER,
				"item": "410UB54",
				"item_name": "410UB54",
				"stock_uom": "Metre",
				"supplier": "Kaimai Steel Distributors Ltd",
				"manufacturing_date": date(2026, 7, 17),
				"mill": "Kauri Point Steelworks Ltd",
				"mill_certificate": "KP-MTC-30518",
				"steel_grade": "AS/NZS 3679.1 grade 300",
				"batch_qty": 0,
			},
		],
		"Serial and Batch Bundle": [
			_bundle("SABB-1", "MAT-PRE-6", "Purchase Receipt", "Inward", YARD, 240, "2026-07-10"),
			_bundle("SABB-2", "STE-1", "Stock Entry", "Outward", YARD, 8, "2026-07-13"),
			_bundle("SABB-3", "STE-1", "Stock Entry", "Inward", WIP, 8, "2026-07-13"),
			_bundle("SABB-4", "STE-2", "Stock Entry", "Outward", WIP, 8, "2026-07-24"),
			_bundle("SABB-5", "STE-3", "Stock Entry", "Outward", YARD, 112.8, "2026-09-16"),
			_bundle("SABB-6", "STE-3", "Stock Entry", "Inward", WIP, 112.8, "2026-09-16"),
			_bundle("SABB-7", "STE-4", "Stock Entry", "Outward", WIP, 112.8, "2026-10-01"),
			_bundle("SABB-8", "STE-4", "Stock Entry", "Outward", WIP, 74.4, "2026-10-01", heat=OTHER),
		],
		"Stock Entry": [
			_entry("STE-1", TRANSFER, "WO-2", "PROJ-0001", "2026-07-13"),
			_entry("STE-2", "Manufacture", "WO-2", "PROJ-0001", "2026-07-24", made="PF-18"),
			_entry("STE-3", TRANSFER, "WO-12", "PROJ-0003", "2026-09-16"),
			_entry("STE-4", "Manufacture", "WO-12", "PROJ-0003", "2026-10-01", made="PF-18"),
		],
		"Work Order": [
			_order("WO-2", 5, "PROJ-0001", "SO-TE-RAPA"),
			_order("WO-12", 6, "PROJ-0003", "SO-HARBOUR"),
		],
		"Project": [
			{"name": "PROJ-0001", "project_name": "Te Rapa Cold Store"},
			{"name": "PROJ-0003", "project_name": "Harbour Warehouse"},
		],
		"Delivery Note": [
			_delivery("DN-1", "Kowhai Construction Ltd", "SO-TE-RAPA", "2026-07-15"),
			_delivery("DN-2", "Kowhai Construction Ltd", "SO-TE-RAPA", "2026-07-27"),
			_delivery("DN-3", "Harbourview Properties Ltd", "SO-HARBOUR", "2026-10-05"),
		],
		"Item": [
			{
				"name": "360UB45",
				"item_name": "360UB45",
				"stock_uom": "Metre",
				"has_batch_no": 1,
				"disabled": 0,
			},
			{
				"name": "PF-18",
				"item_name": "Portal frame 18 m",
				"stock_uom": "Nos",
				"has_batch_no": 0,
				"disabled": 0,
			},
			{
				"name": "PF-24",
				"item_name": "Portal frame 24 m",
				"stock_uom": "Nos",
				"has_batch_no": 0,
				"disabled": 0,
			},
		],
	}


def _entry(
	name: str, purpose: str, order: str, project: str, day: str, made: str | None = None
) -> dict[str, Any]:
	return {
		"name": name,
		"purpose": purpose,
		"work_order": order,
		"project": project,
		"posting_date": day,
		"docstatus": 1,
		"item_code": made,
		"is_finished_item": 1 if made else 0,
	}


def _order(name: str, qty: int, project: str, sales_order: str) -> dict[str, Any]:
	return {
		"name": name,
		"production_item": "PF-18",
		"qty": qty,
		"project": project,
		"sales_order": sales_order,
		"status": "Completed",
		"docstatus": 1,
	}


def _delivery(name: str, customer: str, sales_order: str, day: str) -> dict[str, Any]:
	return {
		"name": name,
		"customer_name": customer,
		"against_sales_order": sales_order,
		"item_code": "PF-18",
		"posting_date": day,
		"docstatus": 1,
	}


ALL = ("Batch", "Serial and Batch Bundle", "Stock Entry", "Work Order", "Project", "Delivery Note", "Item")


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> Iterator[types.ModuleType]:
	frappe = types.ModuleType("frappe")
	frappe.tables = _tables()
	frappe.readable = set(ALL)
	frappe._ = lambda text, *args, **kwargs: text
	frappe.local = SimpleNamespace(
		foreman_config=SimpleNamespace(allowed_doctypes=dict.fromkeys(ALL), allowed_reports=set())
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
		limit: int | None = None,
		**kwargs: Any,
	):
		assert doctype in frappe.readable, f"read {doctype} without permission"
		rows = [row for row in frappe.tables[doctype] if all(_matches(row, c) for c in _conditions(filters))]
		if or_filters:
			rows = [row for row in rows if any(_matches(row, c) for c in or_filters)]
		return [dict(row) for row in (rows[:limit] if limit else rows)]

	frappe.get_list = get_list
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
	modules = ("foreman.settings", "foreman.tools.base", "foreman.tools.heats")
	for name in modules:
		monkeypatch.delitem(sys.modules, name, raising=False)
	yield frappe
	for name in modules:
		sys.modules.pop(name, None)


def _trace(**given: str):
	handler = importlib.import_module("foreman.tools.heats").trace_heat
	return handler(TraceHeatInput(**given), _ctx())


def test_a_recalled_heat_is_traced_to_the_jobs_and_the_yard(fake: types.ModuleType) -> None:
	result = _trace(heat="hr 24117")
	content = result.content
	facts = content["key_facts"]
	assert facts[0].startswith("Heat HR24117 is 360UB45, cast by Hokianga Rolling Mills Ltd")
	assert "mill certificate HR-MTC-58202" in facts[0]
	assert (
		facts[1]
		== "240 m received from Kaimai Steel Distributors Ltd on purchase receipt MAT-PRE-6 on 10 Jul."
	)
	assert facts[2] == "Still in stock: 119.2 m in Raw Steel Yard - TRS."
	assert facts[3] == (
		"112.8 m used in work order WO-12 to make 6 PF-18 for project Harbour Warehouse (PROJ-0003), "
		"finished 1 Oct; delivered to Harbourview Properties Ltd on DN-3 (5 Oct)."
	)
	# Only deliveries on or after the work order finished count.
	assert "DN-2 (27 Jul)" in facts[4] and "DN-1" not in facts[4]
	assert facts[-1] == "240 m received = 120.8 m used in 2 work orders + 119.2 m in stock."
	assert len(facts) <= 8
	assert (
		content["summary"]
		== "Heat HR24117 (360UB45): 240 m received, 120.8 m used in 2 work orders, 119.2 m in stock."
	)
	assert content["display"]["columns"] == ["Where", "Quantity", "Record", "Date"]
	assert "deliveries_note" in content and "left_out" not in content
	assert [ref.name for ref in result.refs] == [HEAT, "WO-12", "WO-2"]
	assert result.trace.doctype == "Batch" and result.trace.row_count == 7


def test_without_project_read_the_project_id_stays_and_the_name_is_left_out(fake: types.ModuleType) -> None:
	fake.readable.discard("Project")
	content = _trace(heat=HEAT).content
	assert "for project PROJ-0003, finished 1 Oct" in content["key_facts"][3]
	assert "Harbour Warehouse" not in str(content)
	assert (
		content["left_out"]
		== "Left out: project names, because you don't have permission to read Project in ERPNext."
	)


def test_without_work_order_read_the_figures_stand_and_the_outputs_are_left_out(
	fake: types.ModuleType,
) -> None:
	fake.readable.discard("Work Order")
	result = _trace(heat=HEAT)
	assert (
		result.content["key_facts"][-1]
		== "240 m received = 120.8 m used in 2 work orders + 119.2 m in stock."
	)
	assert "PF-18" not in str(result.content["key_facts"])
	assert "permission to read Work Order in ERPNext" in result.content["left_out"]
	assert [ref.doctype for ref in result.refs] == ["Batch"]


def test_a_user_without_batch_read_is_refused(fake: types.ModuleType) -> None:
	fake.readable.discard("Batch")
	with pytest.raises(ToolError, match="permission"):
		_trace(heat=HEAT)


def test_batch_off_the_allowlist_is_refused(fake: types.ModuleType) -> None:
	del fake.local.foreman_config.allowed_doctypes["Batch"]
	with pytest.raises(ToolError, match="not a record type Foreman can read"):
		_trace(heat=HEAT)


def test_an_unknown_heat_is_refused_with_what_to_check(fake: types.ModuleType) -> None:
	with pytest.raises(ToolError, match="No heat has a number containing 'XY99999'"):
		_trace(heat="XY99999")


def test_exactly_one_input_is_needed(fake: types.ModuleType) -> None:
	with pytest.raises(ToolError, match="exactly one"):
		_trace(heat=HEAT, work_order="WO-12")
	with pytest.raises(ToolError, match="exactly one"):
		_trace()


def test_a_work_order_lists_the_heats_it_used_with_certificates(fake: types.ModuleType) -> None:
	content = _trace(work_order="WO-12").content
	assert content["summary"] == "2 heats went into work order WO-12: 360UB45 112.8 m, 410UB54 74.4 m."
	assert content["display"]["rows"] == [
		[HEAT, "360UB45", "112.8 m", "HR-MTC-58202"],
		[OTHER, "410UB54", "74.4 m", "KP-MTC-30518"],
	]
	assert "heat HR24117 of 360UB45, 112.8 m, certificate HR-MTC-58202" in content["key_facts"][1]


def test_a_project_lists_the_heats_its_work_orders_used(fake: types.ModuleType) -> None:
	content = _trace(project="Harbour").content
	assert content["summary"].startswith("2 heats went into project Harbour Warehouse (PROJ-0003)")


def test_a_made_item_lists_its_heats_and_an_untracked_item_is_refused(fake: types.ModuleType) -> None:
	content = _trace(item="PF-18").content
	assert content["summary"].startswith("2 heats went into item PF-18, in 2 work orders")
	with pytest.raises(ToolError, match="PF-24 is not tracked by heat"):
		_trace(item="PF-24")


def test_a_section_lists_its_heats_in_stock(fake: types.ModuleType) -> None:
	content = _trace(item="360UB45").content
	assert content["summary"] == "1 heat of 360UB45 in stock, 119.2 m in all."
	assert content["display"]["rows"] == [[HEAT, YARD, "119.2 m", "HR-MTC-58202"]]


def test_without_delivery_note_read_the_deliveries_are_left_out_and_said_so(fake: types.ModuleType) -> None:
	fake.readable.discard("Delivery Note")
	content = _trace(heat=HEAT).content
	assert "delivered to" not in str(content["key_facts"])
	assert "Harbourview" not in str(content) and "Kowhai" not in str(content)
	assert "deliveries_note" not in content
	assert content["left_out"] == (
		"Left out: where the finished items went, because you don't have permission to read Delivery Note in ERPNext."
	)
	assert content["key_facts"][-1] == "240 m received = 120.8 m used in 2 work orders + 119.2 m in stock."


def _heats_module() -> types.ModuleType:
	return importlib.import_module("foreman.tools.heats")


def test_a_heat_with_too_many_movements_takes_its_stock_from_the_batch(
	fake: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
	# Read oldest first, the cap keeps the receipt and the first transfer and drops every later use.
	monkeypatch.setattr(_heats_module(), "MOVEMENT_LIMIT", 3)
	content = _trace(heat=HEAT).content
	assert content["summary"].endswith("119.2 m in stock.")
	assert "Still in stock: 119.2 m in all warehouses." in content["key_facts"]
	assert not any(" received = " in fact for fact in content["key_facts"])
	assert "only the oldest 3 were read" in content["not_counted"]
	assert "later receipts and uses are not counted" in content["not_counted"]


def test_a_section_with_too_many_movements_lists_its_batch_balances(
	fake: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
	monkeypatch.setattr(_heats_module(), "MOVEMENT_LIMIT", 3)
	content = _trace(item="360UB45").content
	assert content["display"]["rows"] == [[HEAT, "all warehouses", "119.2 m", "HR-MTC-58202"]]
	assert "batch balance across all warehouses" in content["not_counted"]


def test_too_many_manufacture_entries_says_later_ones_are_not_counted(
	fake: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
	monkeypatch.setattr(_heats_module(), "ENTRY_LIMIT", 1)
	content = _trace(item="PF-18").content
	assert "Only the oldest 1 manufacture entries" in content["not_counted"]
	assert "later manufacture entries are not counted" in content["not_counted"]
