import dataclasses
import re
from datetime import date, timedelta

import pytest

from foreman.demo import plan as P
from foreman.demo.data import heats as data
from foreman.demo.data import items
from foreman.demo.heats import plan_heats

TODAY = date(2026, 12, 10)
# Seed days across more than a year: the heat a receipt brings in must not depend on the day.
SEED_DAYS = [date(2026, 11, 1) + timedelta(days=offset) for offset in range(0, 400, 11)]


@pytest.fixture(scope="module")
def heats():
	return plan_heats(P.build_plan(TODAY))


@pytest.mark.parametrize("today", SEED_DAYS)
def test_the_recalled_heat_tells_the_same_story_on_any_seed_day(today: date) -> None:
	plan = plan_heats(P.build_plan(today))
	heat = plan.heats[data.RECALLED_HEAT]
	assert heat.item == data.RECALLED_ITEM
	assert heat.qty == 240
	assert heat.receipt is not None
	assert heat.supplier == P.MAIN_SUPPLIER[data.RECALLED_ITEM] == "Kaimai Steel Distributors Ltd"
	assert plan.on_hand(data.RECALLED_HEAT) == {"Raw Steel Yard": 119.2}
	assert plan.used_by_project(data.RECALLED_HEAT) == {"Te Rapa Cold Store": 8, "Harbour Warehouse": 112.8}
	# What is left of it is all the 360UB45 in the yard, the stock the Harbour job is short against.
	assert (
		plan.on_hand(data.RECALLED_HEAT)["Raw Steel Yard"]
		== P.build_plan(today).stock[(data.RECALLED_ITEM, "Raw Steel Yard")]
	)


def test_received_equals_used_plus_in_stock_for_every_heat(heats) -> None:
	for heat in heats.heats.values():
		used = sum(heats.used.get(heat.heat, {}).values())
		in_stock = sum(heats.on_hand(heat.heat).values())
		assert used + in_stock == pytest.approx(heat.qty), heat.heat


def test_heat_numbers_and_certificates_are_unique_and_read_like_a_mill_s(heats) -> None:
	names = list(heats.heats)
	assert len(set(names)) == len(names)
	assert all(re.fullmatch(r"(KP|HR)\d{5}", name) for name in names)
	certificates = [heat.certificate for heat in heats.heats.values()]
	assert len(set(certificates)) == len(certificates)
	assert all(heat.grade == data.GRADE for heat in heats.heats.values())
	assert all(heat.cast_on < heat.received_on for heat in heats.heats.values())


def test_only_the_portal_frame_beams_are_tracked_and_at_the_grade_the_items_have() -> None:
	assert set(data.TRACKED) == set(data.MILL_FOR)
	for code in data.TRACKED:
		assert "grade 300" in items.ITEMS_BY_CODE[code].description
	assert {mill.code for mill in data.MILLS} == {"KP", "HR"}


def test_each_receipt_line_and_opening_row_is_one_heat(heats) -> None:
	for (key, item), picks in heats.picks.items():
		if "/" not in key:
			assert len(picks) == 1, (key, item)
	opening = [heat for heat in heats.heats.values() if heat.receipt is None]
	assert {(heat.item, heat.warehouse) for heat in opening} == {
		("310UB40", "Raw Steel Yard"),
		("310UB40", "Fabrication WIP"),
		("360UB45", "Raw Steel Yard"),
		("410UB54", "Raw Steel Yard"),
	}


def test_a_work_order_consumes_exactly_the_heats_moved_to_the_workshop_for_it(heats) -> None:
	for (key, item), picks in heats.picks.items():
		if key.endswith("/manufacture"):
			assert heats.picks[(key.replace("/manufacture", "/transfer"), item)] == picks


def test_heat_balances_match_the_plan_s_stock(heats) -> None:
	plan = P.build_plan(TODAY)
	for item in data.TRACKED:
		for (code, warehouse), qty in plan.stock.items():
			if code == item:
				held = sum(
					amount
					for (heat, place), amount in heats.stock.items()
					if place == warehouse and heats.heats[heat].item == item
				)
				assert held == pytest.approx(qty)


def test_a_tracked_section_delivered_as_it_is_is_refused() -> None:
	plan = P.build_plan(TODAY)
	delivery = P.DeliveryNote(day=TODAY, key="DN-RAW", sales_order="SO-X", lines=(("360UB45", 6.0),))
	with pytest.raises(P.PlanError, match="tracked by heat"):
		plan_heats(dataclasses.replace(plan, events=[*plan.events, delivery]))
