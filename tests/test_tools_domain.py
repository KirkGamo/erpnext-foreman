"""The arithmetic behind the domain tools, and their inputs, without Frappe."""

from datetime import date, datetime

import pytest
from pydantic import ValidationError

from foreman.tools import domain
from foreman.tools.inputs import (
	TOOL_DEFS,
	CheckBomShortageInput,
	OverdueReceivablesInput,
	ProjectHealthInput,
	PurchaseOrdersDueInput,
	PurchasePriceHistoryInput,
	ReorderStatusInput,
)

TODAY = date(2026, 12, 10)

# Rounding


@pytest.mark.parametrize(
	("value", "places", "expected"),
	[
		(248.00000000000003, 3, 248),
		(71.60000000000001, 3, 71.6),
		(0.0005, 3, 0.001),
		(2.675, 2, 2.68),
		(9.473684, 1, 9.5),
		(-0.00001, 3, 0),
		(None, 2, 0),
	],
)
def test_rounding_is_half_up_and_whole_numbers_are_ints(value: float, places: int, expected: float) -> None:
	result = domain.rounded(value, places)
	assert result == expected
	if float(expected).is_integer():
		assert isinstance(result, int)


def test_percent_needs_a_whole() -> None:
	assert domain.percent(244737.08, 226000) == 108.3
	assert domain.percent(5, 0) is None


def test_days_after_accepts_dates_datetimes_and_text() -> None:
	assert domain.days_after(TODAY, date(2026, 11, 26)) == 14
	assert domain.days_after(TODAY, datetime(2026, 9, 9, 15, 30)) == 92
	assert domain.days_after("2026-12-11", TODAY) == 1
	assert domain.days_after(TODAY, None) is None


# Display hints


@pytest.mark.parametrize(
	("amount", "expected"),
	[(244737.08, "$244,737"), (1000, "$1,000"), (999.5, "$999.50"), (3.12, "$3.12"), (-0.27, "-$0.27")],
)
def test_money_drops_cents_from_a_thousand_up(amount: float, expected: str) -> None:
	assert domain.show_money(amount) == expected


def test_money_in_another_currency_names_it() -> None:
	assert domain.show_money(1500, "EUR") == "EUR 1,500"


def test_dates_and_quantities_read_short() -> None:
	assert domain.show_date("2026-11-26", TODAY) == "26 Nov"
	assert domain.show_date(date(2027, 1, 14), TODAY) == "14 Jan 2027"
	assert domain.show_date(None) == ""
	assert domain.show_qty(71.60000000000001, "Metre") == "71.6 m"
	assert domain.show_qty(1500, "Kg") == "1,500 kg"
	assert domain.show_qty(174, "Nos") == "174"
	assert domain.show_days(1) == "1 day"


def test_a_display_table_is_four_columns_and_eight_rows_at_most() -> None:
	hint = domain.display(["A", "B"], [["1", "2"]] * 10)
	assert len(hint["rows"]) == 8
	assert hint["more_rows_not_shown"] == 2
	with pytest.raises(ValueError):
		domain.display(["A", "B", "C", "D", "E"], [])
	with pytest.raises(ValueError):
		domain.display(["A", "B"], [["1"]])


# Shortages

PF18 = domain.Bom(
	"BOM-PF-18",
	1,
	(
		domain.BomLine("410UB54", 12.4),
		domain.BomLine("360UB45", 18.8),
		domain.BomLine("FAS-M20-60", 24),
		domain.BomLine("PL-20", 62),
	),
)
STOCK = {"410UB54": 176.4, "360UB45": 119.2, "FAS-M20-60": 306, "PL-20": 1688}


def test_the_seeded_portal_frame_shortages() -> None:
	boms = {PF18.name: PF18}
	needs = domain.explode(PF18.name, 20, boms, STOCK)
	short = {item: domain.qty(needs.short(item, STOCK)) for item in needs.order}
	assert short == {"410UB54": 71.6, "360UB45": 256.8, "FAS-M20-60": 174, "PL-20": 0}
	assert domain.max_buildable(PF18.name, boms, STOCK) == 6
	assert domain.limiting_items(PF18.name, 6, boms, STOCK) == ["360UB45"]
	assert domain.verdict(3, 4) == "short of 3 of 4 components"
	assert domain.verdict(0, 4) == "can build"


def test_a_bom_for_several_units_scales_per_unit() -> None:
	batch = domain.Bom("BOM-BATCH", 4, (domain.BomLine("BOLT", 10),))
	needs = domain.explode("BOM-BATCH", 2, {"BOM-BATCH": batch}, {"BOLT": 4})
	assert needs.need["BOLT"] == 5
	assert needs.short("BOLT", {"BOLT": 4}) == 1


def test_exact_cover_is_not_short_despite_float_noise() -> None:
	boms = {PF18.name: PF18}
	stock = {"410UB54": 248, "360UB45": 376, "FAS-M20-60": 480, "PL-20": 1240}
	assert domain.can_build(PF18.name, 20, boms, stock)
	assert domain.max_buildable(PF18.name, boms, stock) == 20


def test_nothing_in_stock_builds_nothing() -> None:
	boms = {PF18.name: PF18}
	assert domain.max_buildable(PF18.name, boms, {}) == 0
	assert domain.limiting_items(PF18.name, 0, boms, {}) == ["PL-20", "FAS-M20-60", "360UB45", "410UB54"]


FRAME = domain.Bom("BOM-FRAME", 1, (domain.BomLine("RAFTER", 2, "BOM-RAFTER"), domain.BomLine("BOLT", 8)))
RAFTER = domain.Bom("BOM-RAFTER", 1, (domain.BomLine("BEAM", 6), domain.BomLine("BOLT", 4)))
MULTI = {FRAME.name: FRAME, RAFTER.name: RAFTER}


def test_a_sub_assembly_in_stock_is_used_before_it_is_built() -> None:
	stock = {"RAFTER": 3, "BEAM": 100, "BOLT": 100}
	needs = domain.explode("BOM-FRAME", 5, MULTI, stock)
	# 10 rafters needed, 3 on hand, 7 to make from 42 m of beam and 28 bolts, plus 40 for the frames.
	assert needs.need == {"RAFTER": 10, "BOLT": 68, "BEAM": 42}
	assert needs.make == {"RAFTER": 7}
	assert needs.short("RAFTER", stock) == 0
	assert needs.short("BEAM", stock) == 0


def test_partial_cover_of_a_sub_assembly_explodes_only_the_rest() -> None:
	stock = {"RAFTER": 1, "BEAM": 12, "BOLT": 20}
	needs = domain.explode("BOM-FRAME", 2, MULTI, stock)
	assert needs.make == {"RAFTER": 3}
	assert needs.short("BEAM", stock) == 6
	assert needs.short("BOLT", stock) == 8
	assert domain.max_buildable("BOM-FRAME", MULTI, stock) == 1
	assert domain.limiting_items("BOM-FRAME", 1, MULTI, stock) == ["BOLT", "BEAM"]


def test_a_sub_assembly_without_a_loaded_bom_is_a_plain_component() -> None:
	needs = domain.explode("BOM-FRAME", 1, {FRAME.name: FRAME}, {"RAFTER": 0, "BOLT": 8})
	assert needs.short("RAFTER", {"RAFTER": 0}) == 2
	assert needs.make == {}


def test_a_bom_that_contains_itself_is_refused() -> None:
	loop = domain.Bom("BOM-LOOP", 1, (domain.BomLine("LOOP", 1, "BOM-LOOP"),))
	with pytest.raises(domain.BomCycleError):
		domain.explode("BOM-LOOP", 1, {"BOM-LOOP": loop}, {})


# Projects


def _project(**overrides: object) -> domain.ProjectFigures:
	values = {
		"estimate": 226000,
		"labour": 73130,
		"purchases": 26970,
		"materials": 144637.08,
		"percent_complete": 95.5,
		"expected_end": date(2026, 11, 26),
		"today": TODAY,
		"is_open": True,
	}
	values.update(overrides)
	return domain.project_figures(**values)


def test_cost_is_the_three_cost_fields_and_flags_follow() -> None:
	figures = _project()
	assert figures.cost == 244737.08
	assert figures.cost_percent == 108.3
	assert figures.over_budget is True
	assert (figures.late, figures.days_late) == (True, 14)
	# 108.3 - 95.5 = 12.8 points, inside the 15-point margin.
	assert figures.at_risk is False


def test_late_but_on_budget() -> None:
	figures = _project(
		estimate=330000,
		labour=7565,
		purchases=1282.5,
		materials=50715.65,
		percent_complete=27.25,
		expected_end=date(2026, 12, 4),
	)
	assert (figures.over_budget, figures.late, figures.days_late, figures.at_risk) == (False, True, 6, False)
	assert figures.percent_complete == 27.3


def test_at_risk_when_cost_runs_ahead_of_progress() -> None:
	figures = _project(estimate=100, labour=50, purchases=0, materials=0, percent_complete=30)
	assert figures.at_risk is True
	assert _project(estimate=100, labour=45, purchases=0, materials=0, percent_complete=30).at_risk is False


def test_finished_or_closed_projects_are_not_late() -> None:
	assert _project(percent_complete=100).late is False
	assert _project(is_open=False).days_late == 0
	assert _project(expected_end=TODAY).late is False
	assert _project(expected_end=None).late is False


def test_no_estimate_cannot_be_over_budget() -> None:
	figures = _project(estimate=0)
	assert figures.over_budget is None
	assert figures.cost_percent is None
	assert figures.at_risk is False


# Receivables


def _invoice(name: str, customer: str, due: date, amount: float, currency: str = "NZD") -> domain.Invoice:
	return domain.Invoice(name, customer, due, amount, currency)


INVOICES = [
	_invoice("SINV-11", "Pukeko", date(2026, 9, 20), 30762.5),
	_invoice("SINV-13", "Coastal", date(2026, 10, 20), 140300),
	_invoice("SINV-14", "Northbank", date(2026, 10, 20), 14732.97),
	_invoice("SINV-26", "Coastal", date(2026, 12, 9), 50174.5),
	_invoice("SINV-27", "Northbank", date(2026, 12, 20), 4550.41),
]


def test_overdue_invoices_group_by_customer_largest_first() -> None:
	result = domain.overdue_by_customer(INVOICES, TODAY, 31, 50)
	assert [group["customer"] for group in result["customers"]] == ["Coastal", "Pukeko", "Northbank"]
	assert result["total_overdue"] == 185795.47
	assert result["oldest_days_overdue"] == 81
	assert (result["invoice_count"], result["customer_count"]) == (3, 3)
	assert result["customers"][1]["invoices"] == [
		{"invoice": "SINV-11", "due": "2026-09-20", "days_overdue": 81, "outstanding": 30762.5}
	]


def test_ageing_from_one_day_and_oldest_first_within_a_customer() -> None:
	result = domain.overdue_by_customer(INVOICES, TODAY, 1, 50)
	coastal = result["customers"][0]
	assert coastal["total_overdue"] == 190474.5
	assert [row["days_overdue"] for row in coastal["invoices"]] == [51, 1]
	assert result["invoice_count"] == 4


def test_the_row_cap_keeps_honest_totals() -> None:
	result = domain.overdue_by_customer(INVOICES, TODAY, 1, 2)
	assert result["invoices_listed"] == 2
	assert result["invoice_count"] == 4
	assert result["total_overdue"] == 235969.97
	assert result["customers"][-1]["invoice_count"] == 1
	assert result["customers"][-1]["invoices"] == []


def test_mixed_currencies_are_marked_per_invoice() -> None:
	result = domain.overdue_by_customer(
		[_invoice("A", "X", date(2026, 11, 1), 10), _invoice("B", "Y", date(2026, 11, 1), 5, "AUD")],
		TODAY,
		1,
		50,
	)
	assert result["currencies"] == ["AUD", "NZD"]
	assert result["customers"][0]["invoices"][0]["currency"] == "NZD"


# Purchasing


def test_outstanding_and_timing() -> None:
	assert domain.outstanding_qty(96, 0) == 96
	assert domain.outstanding_qty(96, 96) == 0
	assert domain.outstanding_qty(10, 12) == 0
	assert domain.timing(date(2026, 12, 11), TODAY) == {"timing": "due", "days_until": 1}
	assert domain.timing(TODAY, TODAY) == {"timing": "due today"}
	assert domain.timing(date(2026, 12, 1), TODAY) == {"timing": "overdue", "days_overdue": 9}
	assert domain.timing(None, TODAY) == {"timing": "no date"}


@pytest.mark.parametrize(
	("previous", "latest", "expected"),
	[
		(2.85, 3.12, {"direction": "up", "amount": 0.27, "percent": 9.5}),
		(3.12, 2.85, {"direction": "down", "amount": -0.27, "percent": -8.7}),
		(4.9, 4.9, {"direction": "unchanged", "amount": 0, "percent": 0}),
	],
)
def test_price_change(previous: float, latest: float, expected: dict) -> None:
	assert domain.price_change(previous, latest) == expected


def test_price_change_needs_two_prices() -> None:
	assert domain.price_change(None, 3.12) is None


def test_reorder_follows_erpnext() -> None:
	# The seeded bolts: 306 on hand, 480 reserved for a work order, level 500, reorder 2000.
	assert domain.reorder_state(500, 2000, 306, -174) == {
		"on_hand_at_or_below_level": True,
		"reorder_now": True,
		"suggested_order_qty": 2000,
	}
	# Projected so low that the reorder quantity alone would not get back to the level.
	assert domain.reorder_state(500, 100, 0, 0)["suggested_order_qty"] == 600
	assert domain.reorder_state(40, 120, 313, 393) == {
		"on_hand_at_or_below_level": False,
		"reorder_now": False,
		"suggested_order_qty": 0,
	}


# Inputs

DOMAIN_INPUTS = (
	CheckBomShortageInput,
	ProjectHealthInput,
	OverdueReceivablesInput,
	PurchaseOrdersDueInput,
	ReorderStatusInput,
	PurchasePriceHistoryInput,
)


@pytest.mark.parametrize("model", DOMAIN_INPUTS)
def test_domain_inputs_refuse_unknown_fields(model: type) -> None:
	with pytest.raises(ValidationError):
		model.model_validate({"item": "PF-18", "surprise": 1})


def test_defaults_need_only_what_cannot_be_guessed() -> None:
	assert CheckBomShortageInput.model_validate({"item": "PF-18"}).quantity == 1
	assert ProjectHealthInput.model_validate({}).status == "open"
	assert OverdueReceivablesInput.model_validate({}).min_days_overdue == 1
	due = PurchaseOrdersDueInput.model_validate({})
	assert (due.days_ahead, due.include_overdue) == (7, True)
	assert ReorderStatusInput.model_validate({}).item is None
	assert PurchasePriceHistoryInput.model_validate({"item": "bolt"}).orders == 5


@pytest.mark.parametrize(
	("model", "value"),
	[
		(CheckBomShortageInput, {"item": "PF-18", "quantity": 0}),
		(CheckBomShortageInput, {"item": ""}),
		(ProjectHealthInput, {"status": "late"}),
		(OverdueReceivablesInput, {"min_days_overdue": 0}),
		(PurchaseOrdersDueInput, {"days_ahead": -1}),
		(PurchasePriceHistoryInput, {"item": "bolt", "orders": 1}),
		(PurchasePriceHistoryInput, {}),
	],
)
def test_out_of_range_inputs_are_refused(model: type, value: dict) -> None:
	with pytest.raises(ValidationError):
		model.model_validate(value)


def test_domain_descriptions_claim_the_demo_questions() -> None:
	descriptions = {tool.name: tool.description for tool in TOOL_DEFS}
	assert "can we build" in descriptions["check_bom_shortage"]
	assert "over budget" in descriptions["get_project_health"]
	assert "who owes us money" in descriptions["get_overdue_receivables"]
	assert "arriving" in descriptions["get_purchase_orders_due"]
	assert "reorder" in descriptions["get_reorder_status"]
	assert "price rises" in descriptions["get_purchase_price_history"]
	assert "no other tool" in descriptions["list_records"]
