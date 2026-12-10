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
	assert figures.over_budget_by == 18737.08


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


def _invoice(
	name: str, customer: str, due: date, amount: float, currency: str = "NZD", title: str = ""
) -> domain.Invoice:
	return domain.Invoice(name, customer, title or customer, due, amount, currency)


INVOICES = [
	_invoice("SINV-11", "Pukeko", date(2026, 9, 20), 30762.5),
	_invoice("SINV-13", "Coastal", date(2026, 10, 20), 140300),
	_invoice("SINV-14", "Northbank", date(2026, 10, 20), 14732.97),
	_invoice("SINV-26", "Coastal", date(2026, 12, 9), 50174.5),
	_invoice("SINV-27", "Northbank", date(2026, 12, 20), 4550.41),
]


def test_overdue_invoices_group_by_customer_largest_first() -> None:
	result = domain.overdue_by_customer(INVOICES, TODAY, 30)
	assert [group["customer"] for group in result["customers"]] == ["Coastal", "Pukeko", "Northbank"]
	assert domain.money(result["total"]) == 185795.47
	oldest, days = result["oldest"]
	assert (oldest.name, days) == ("SINV-11", 81)
	assert result["invoice_count"] == 3


def test_more_than_is_strict() -> None:
	# SINV-26 is exactly one day overdue: in for "overdue", out for "more than 1 day".
	assert domain.overdue_by_customer(INVOICES, TODAY, 0)["invoice_count"] == 4
	assert domain.overdue_by_customer(INVOICES, TODAY, 1)["invoice_count"] == 3
	# Due today is not overdue at all.
	assert domain.overdue_by_customer([_invoice("A", "X", TODAY, 5)], TODAY, 0)["invoice_count"] == 0


def test_oldest_first_within_a_customer() -> None:
	coastal = domain.overdue_by_customer(INVOICES, TODAY, 0)["customers"][0]
	assert [invoice.name for invoice, _days in coastal["invoices"]] == ["SINV-13", "SINV-26"]
	assert coastal["total"] == 190474.5


def test_customers_group_by_id_not_name() -> None:
	same_name = [
		_invoice("A", "CUST-1", date(2026, 11, 1), 10, title="Smith Ltd"),
		_invoice("B", "CUST-2", date(2026, 11, 1), 5, title="Smith Ltd"),
	]
	result = domain.overdue_by_customer(same_name, TODAY, 0)
	assert [(group["customer"], group["name"]) for group in result["customers"]] == [
		("CUST-1", "Smith Ltd"),
		("CUST-2", "Smith Ltd"),
	]


def test_what_a_customer_owes_is_written_out_for_a_reminder() -> None:
	groups = domain.overdue_by_customer(INVOICES, TODAY, 0)["customers"]
	coastal, pukeko = groups[0], groups[1]
	assert domain.owed_sentence(pukeko["invoices"], TODAY) == (
		"Invoice SINV-11 for $30,763 was due on 20 Sep and is 81 days overdue."
	)
	assert domain.owed_sentence(coastal["invoices"], TODAY) == (
		"Invoices SINV-13 ($140,300, due 20 Oct, 51 days overdue) and SINV-26 ($50,175, due 9 Dec, "
		"1 day overdue) are overdue, $190,475 in total."
	)


def test_a_long_list_of_invoices_names_the_oldest_and_counts_the_rest() -> None:
	many = [_invoice(f"SINV-{n}", "X", date(2026, 11, n), 100) for n in range(1, 6)]
	group = domain.overdue_by_customer(many, TODAY, 0)["customers"][0]
	assert domain.owed_sentence(group["invoices"], TODAY) == (
		"Invoices SINV-1 ($100.00, due 1 Nov, 39 days overdue), SINV-2 ($100.00, due 2 Nov, 38 days "
		"overdue), SINV-3 ($100.00, due 3 Nov, 37 days overdue) and 2 more are overdue, $500.00 in total."
	)


def test_a_customer_billed_in_another_currency_is_totalled_in_it() -> None:
	invoices = [
		_invoice("A", "X", date(2026, 11, 1), 100, "GBP"),
		_invoice("B", "X", date(2026, 11, 2), 50, "GBP"),
		_invoice("C", "Y", date(2026, 11, 1), 70),
	]
	x, y = domain.overdue_by_customer(invoices, TODAY, 0)["customers"]
	assert domain.owed_sentence(x["invoices"], TODAY) == (
		"Invoices A (GBP 100.00, due 1 Nov, 39 days overdue) and B (GBP 50.00, due 2 Nov, 38 days "
		"overdue) are overdue, GBP 150.00 in total."
	)
	assert domain.owed_sentence(x["invoices"][:1], TODAY) == (
		"Invoice A for GBP 100.00 was due on 1 Nov and is 39 days overdue."
	)
	assert domain.owed_sentence(y["invoices"], TODAY) == (
		"Invoice C for $70.00 was due on 1 Nov and is 39 days overdue."
	)


def test_a_customer_billed_in_several_currencies_gets_no_total() -> None:
	invoices = [
		_invoice("A", "X", date(2026, 11, 1), 100, "GBP"),
		_invoice("B", "X", date(2026, 11, 2), 50, "EUR"),
	]
	[x] = domain.overdue_by_customer(invoices, TODAY, 0)["customers"]
	assert domain.owed_sentence(x["invoices"], TODAY) == (
		"Invoices A (GBP 100.00, due 1 Nov, 39 days overdue) and B (EUR 50.00, due 2 Nov, 38 days "
		"overdue) are overdue."
	)


def test_mixed_currencies_are_reported() -> None:
	result = domain.overdue_by_customer(
		[_invoice("A", "X", date(2026, 11, 1), 10), _invoice("B", "Y", date(2026, 11, 1), 5, "AUD")], TODAY, 0
	)
	assert result["currencies"] == ["AUD", "NZD"]


# Purchasing


def test_outstanding_and_timing() -> None:
	assert domain.outstanding_qty(96, 0) == 96
	assert domain.outstanding_qty(96, 96) == 0
	assert domain.outstanding_qty(10, 12) == 0
	assert domain.timing(date(2026, 12, 11), TODAY) == {"timing": "due", "days_until": 1}
	assert domain.timing(TODAY, TODAY) == {"timing": "due today"}
	assert domain.timing(date(2026, 12, 1), TODAY) == {"timing": "overdue", "days_overdue": 9}
	assert domain.timing(None, TODAY) == {"timing": "no date"}
	assert domain.show_timing(date(2026, 12, 11), TODAY) == "11 Dec (in 1 day)"
	assert domain.show_timing(date(2026, 12, 1), TODAY) == "1 Dec (9 days late)"
	assert domain.show_timing(TODAY, TODAY) == "10 Dec (today)"


def test_on_order_converts_to_the_stock_unit() -> None:
	lines = [
		{
			"name": "PO-1",
			"item_code": "BOLT",
			"qty": 10,
			"received_qty": 4,
			"conversion_factor": 100,
			"expected_delivery_date": date(2026, 12, 15),
		},
		{
			"name": "PO-2",
			"item_code": "BOLT",
			"qty": 50,
			"received_qty": 0,
			"conversion_factor": 1,
			"schedule_date": date(2026, 12, 12),
		},
		{"name": "PO-3", "item_code": "BOLT", "qty": 5, "received_qty": 5, "conversion_factor": 1},
	]
	result = domain.on_order_by_item(lines)["BOLT"]
	assert result["qty"] == 650
	assert result["next_due"] == date(2026, 12, 12)
	assert result["orders"] == ["PO-1", "PO-2"]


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


def test_price_change_is_written_out() -> None:
	assert domain.show_change(domain.price_change(2.85, 3.12)) == "Up $0.27 (+9.5%)"
	assert domain.show_change(domain.price_change(3.12, 2.85)) == "Down $0.27 (-8.7%)"
	assert domain.show_change(domain.price_change(4.9, 4.9)) == "Unchanged"


def _line(order: str, day: int, qty: float, rate: float, factor: float = 1, month: int = 11) -> dict:
	return {
		"name": order,
		"supplier": "Pacific",
		"transaction_date": date(2026, month, day),
		"qty": qty,
		"stock_qty": qty * factor,
		"conversion_factor": factor,
		"rate": rate,
		"amount": qty * rate,
	}


def test_order_prices_are_one_row_per_order_weighted_by_quantity() -> None:
	lines = [
		_line("PO-32", 13, 300, 3.10),
		_line("PO-32", 13, 100, 3.18),
		_line("PO-18", 7, 700, 2.85, month=8),
	]
	prices = domain.order_prices(lines, 5)
	assert [price.order for price in prices] == ["PO-32", "PO-18"]
	assert prices[0].stock_qty == 400
	assert round(prices[0].rate, 4) == 3.12
	# The change compares the two orders, never two lines of one order.
	change = domain.price_change(prices[1].rate, prices[0].rate)
	assert (change["direction"], change["amount"]) == ("up", 0.27)


def test_order_prices_are_per_stock_unit() -> None:
	# A box of 100 at $300 is $3 a bolt, the same as 100 loose bolts at $3.
	prices = domain.order_prices([_line("PO-2", 2, 1, 300, factor=100), _line("PO-1", 1, 100, 3)], 5)
	assert [price.rate for price in prices] == [3, 3]
	assert [
		price.order for price in domain.order_prices([_line("PO-2", 2, 1, 3), _line("PO-1", 1, 1, 3)], 1)
	] == ["PO-2"]


def test_rates_show_the_stock_unit() -> None:
	assert domain.show_rate(3.12, "Nos") == "$3.12"
	assert domain.show_rate(147.46, "Metre") == "$147.46 per m"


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


def _bin(warehouse: str = "Store", **quantities: float) -> dict:
	projected = sum(quantities.get(key, 0) for key in domain.PROJECTED_ADDITIONS) - sum(
		quantities.get(key, 0) for key in domain.PROJECTED_DEDUCTIONS
	)
	return {"item_code": "FAS-M12-40", "warehouse": warehouse, "projected_qty": projected, **quantities}


def test_reorder_fact_explains_itself_from_the_bin() -> None:
	quantities = domain.sum_bins([_bin(actual_qty=1380, reserved_qty_for_production=560)])
	assert quantities["projected_qty"] == 820
	state = domain.reorder_state(1000, 5000, quantities["actual_qty"], quantities["projected_qty"])
	fact = domain.reorder_fact(
		label="M12 x 40 purlin bolt (FAS-M12-40)",
		unit="Nos",
		quantities=quantities,
		level=1000,
		state=state,
		supplier="Pacific Fasteners Ltd",
	)
	assert fact == (
		"M12 x 40 purlin bolt (FAS-M12-40): 1,380 on hand, 560 reserved for work orders, 0 on order, so "
		"projected stock is 820, below the reorder level of 1,000. Suggested order 5,000 from Pacific "
		"Fasteners Ltd."
	)


def test_reorder_fact_when_on_hand_is_already_low() -> None:
	quantities = domain.sum_bins([_bin(actual_qty=306, reserved_qty_for_production=480)])
	state = domain.reorder_state(500, 2000, 306, quantities["projected_qty"])
	fact = domain.reorder_fact(
		label="Bolt (B)", unit="Nos", quantities=quantities, level=500, state=state, supplier=None
	)
	assert "projected stock is -174, below the reorder level of 500. On hand alone is at or below" in fact
	assert fact.endswith("Suggested order 2,000.")


def test_the_table_row_says_why_an_item_with_stock_on_hand_needs_ordering() -> None:
	quantities = domain.sum_bins([_bin(actual_qty=1380, reserved_qty_for_production=560)])
	state = domain.reorder_state(1000, 5000, 1380, quantities["projected_qty"])
	why = domain.reorder_why(unit="Nos", quantities=quantities, level=1000, state=state)
	assert why == "Projected 820 after 560 reserved for work orders; level 1,000"


def test_the_table_row_says_when_on_hand_alone_is_low() -> None:
	quantities = domain.sum_bins([_bin(actual_qty=306, reserved_qty_for_production=480)])
	state = domain.reorder_state(500, 2000, 306, quantities["projected_qty"])
	why = domain.reorder_why(unit="Nos", quantities=quantities, level=500, state=state)
	assert why == "On hand at or below the level of 500"


def test_warehouse_group_sums_its_bins() -> None:
	totals = domain.sum_bins([_bin("A", actual_qty=10, ordered_qty=5), _bin("B", actual_qty=7)])
	assert (totals["actual_qty"], totals["ordered_qty"], totals["projected_qty"]) == (17, 5, 22)


# Stock available to a build


def test_work_order_reservation_follows_erpnext() -> None:
	reserved = domain.work_order_reserved
	assert reserved(required=248, transferred=0, consumed=0, subcontracted=0, skip_transfer=False) == 248
	assert reserved(required=248, transferred=100, consumed=0, subcontracted=0, skip_transfer=False) == 148
	assert reserved(required=248, transferred=300, consumed=0, subcontracted=0, skip_transfer=False) == 0
	assert reserved(required=248, transferred=0, consumed=48, subcontracted=0, skip_transfer=True) == 200
	assert reserved(required=248, transferred=0, consumed=0, subcontracted=200, skip_transfer=False) == 48
	assert reserved(required=248, transferred=0, consumed=0, subcontracted=248, skip_transfer=False) == 0


def test_available_stock_takes_off_other_reservations_only() -> None:
	bins = [
		{"item_code": "UB", "warehouse": "Yard", "actual_qty": 176.4, "reserved_qty_for_production": 248},
		{
			"item_code": "BOLT",
			"warehouse": "Store",
			"actual_qty": 306,
			"reserved_qty_for_production": 480,
			"reserved_qty": 6,
		},
		{"item_code": "BOLT", "warehouse": "Site", "actual_qty": 20},
	]
	sources = {"UB": "Yard", "BOLT": "Store"}
	# Another product's work order holds all the beams.
	free, others, elsewhere = domain.available_stock(bins, sources, {})
	assert free == {"UB": 0, "BOLT": 0}
	assert others == {"UB": 248, "BOLT": 486}
	assert elsewhere == {"BOLT": 20}
	# This product's own work order holds them: they count, but a sales order's six bolts do not.
	free, others, _elsewhere = domain.available_stock(
		bins, sources, {("UB", "Yard"): 248, ("BOLT", "Store"): 480}
	)
	assert free == {"UB": 176.4, "BOLT": 300}
	assert others == {"UB": 0, "BOLT": 6}


def test_items_without_a_source_count_every_warehouse() -> None:
	bins = [
		{"item_code": "P", "warehouse": "A", "actual_qty": 2},
		{"item_code": "P", "warehouse": "B", "actual_qty": 3},
	]
	free, _others, elsewhere = domain.available_stock(bins, {"P": None}, {})
	assert (free, elsewhere) == ({"P": 5}, {})


# Sentences


def test_plurals() -> None:
	assert domain.plural(1, "project") == "1 project"
	assert domain.plural(3, "invoice") == "3 invoices"
	assert domain.plural(1200, "line") == "1,200 lines"


def test_project_fact_says_status_and_figures() -> None:
	fact = domain.project_fact(
		label="Coastal DC",
		status="Open",
		figures=_project(),
		expected_end=date(2026, 11, 26),
		overdue_tasks=2,
		oldest_task=("Roof sheeting", date(2026, 11, 20)),
		billed=None,
		today=TODAY,
	)
	assert fact == (
		"Coastal DC is open; over budget by $18,737, cost $244,737 of $226,000 (108%); 14 days late "
		"(due 26 Nov); 95.5% complete; 2 overdue tasks, oldest Roof sheeting due 20 Nov."
	)


def test_project_fact_for_a_finished_project() -> None:
	figures = _project(is_open=False, percent_complete=100, estimate=300000)
	fact = domain.project_fact(
		label="Te Rapa",
		status="Completed",
		figures=figures,
		expected_end=date(2026, 6, 30),
		overdue_tasks=0,
		oldest_task=None,
		billed=320000,
		today=TODAY,
	)
	assert fact == (
		"Te Rapa is completed; within budget, cost $244,737 of $300,000 (82%); 100% complete; billed $320,000."
	)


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
	assert OverdueReceivablesInput.model_validate({}).more_than_days == 0
	due = PurchaseOrdersDueInput.model_validate({})
	assert (due.days_ahead, due.include_overdue, due.only_overdue) == (7, True, False)
	assert ReorderStatusInput.model_validate({}).item is None
	assert PurchasePriceHistoryInput.model_validate({"item": "bolt"}).orders == 5


@pytest.mark.parametrize(
	("model", "value"),
	[
		(CheckBomShortageInput, {"item": "PF-18", "quantity": 0}),
		(CheckBomShortageInput, {"item": ""}),
		(ProjectHealthInput, {"status": "late"}),
		(OverdueReceivablesInput, {"more_than_days": -1}),
		(OverdueReceivablesInput, {"min_days_overdue": 30}),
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
	assert "recalls" in descriptions["trace_heat"] and "where did this steel go" in descriptions["trace_heat"]
	assert "no other tool" in descriptions["list_records"]
