"""Where a material request sends each line and how much it asks for, without Frappe."""

import pytest

from foreman.demo.data import items as item_data
from foreman.tools import domain

YARD, STORE, SITE = "Raw Steel Yard - TRS", "Consumables Store - TRS", "Harbour Site Store - TRS"


@pytest.mark.parametrize(
	("quantity", "pack", "minimum", "expected"),
	[
		(71.6, 12, None, 72),
		(256.8, 12, None, 264),
		(72, 12, None, 72),
		(72.0000001, 12, None, 72),
		(0.5, 12, None, 12),
		(174, None, None, 174),
		(174, None, 200, 200),
		(30, 12, 50, 60),
		(71.6, None, None, 71.6),
	],
)
def test_round_up_to_whole_packs_and_the_minimum(quantity, pack, minimum, expected) -> None:
	assert domain.round_up_to_pack(quantity, pack, minimum) == expected


def test_the_rounding_says_how_many_lengths() -> None:
	assert (
		domain.pack_assumption("410UB54", 71.6, 72, "Metre", 12, "Length")
		== "410UB54 rounded up from 71.6 m to 72 m: 6 lengths of 12 m."
	)
	assert (
		domain.pack_assumption("360UB45", 256.8, 264, "Metre", 12, "Length")
		== "360UB45 rounded up from 256.8 m to 264 m: 22 lengths of 12 m."
	)
	assert (
		domain.pack_assumption("FAS-M20-60", 174, 200, "Nos", None, None)
		== "FAS-M20-60 rounded up from 174 to 200, the minimum order quantity."
	)


def test_a_named_warehouse_wins_and_needs_no_assumption() -> None:
	place = domain.choose_place(
		target=SITE, work_order=("MFG-WO-1", YARD), bom_source=YARD, site_store=None, default=YARD
	)
	assert place == domain.Place(SITE, None)
	assert domain.place_assumptions([("410UB54", place)]) == []


def test_work_order_materials_go_where_the_order_takes_them_not_to_site() -> None:
	place = domain.choose_place(
		target=None,
		work_order=("MFG-WO-2026-00018", YARD),
		bom_source=YARD,
		site_store=(SITE, "Harbour Warehouse"),
		default=YARD,
	)
	assert place.warehouse == YARD
	assert place.reason == "the source warehouse of work order MFG-WO-2026-00018"


def test_bom_components_without_a_work_order_use_the_bill_not_the_site_store() -> None:
	place = domain.choose_place(
		target=None, work_order=None, bom_source=YARD, site_store=(SITE, "Harbour Warehouse"), default=YARD
	)
	assert place.warehouse == YARD


def test_a_bom_line_without_a_source_uses_the_default_and_says_so() -> None:
	place = domain.choose_place(
		target=None,
		work_order=None,
		bom_source=None,
		site_store=(SITE, "Harbour Warehouse"),
		default=STORE,
		in_bom=True,
	)
	assert place == domain.Place(
		STORE, "the item's default warehouse, as its bill of materials names no source warehouse"
	)


def test_the_site_store_is_for_what_the_project_uses_on_site() -> None:
	place = domain.choose_place(
		target=None, work_order=None, bom_source=None, site_store=(SITE, "Harbour Warehouse"), default=STORE
	)
	assert place == domain.Place(SITE, "the site store of Harbour Warehouse, where its stock transfers go")
	assert (
		domain.choose_place(target=None, work_order=None, bom_source=None, site_store=None, default=None)
		is None
	)


def test_one_place_is_one_assumption_and_several_name_their_items() -> None:
	order = domain.Place(YARD, "the source warehouse of work order MFG-WO-2026-00018")
	assert domain.place_assumptions([("410UB54", order), ("360UB45", order)]) == [
		"For Raw Steel Yard - TRS, the source warehouse of work order MFG-WO-2026-00018."
	]
	bolts = domain.Place(STORE, "the source warehouse of work order MFG-WO-2026-00018")
	assert domain.place_assumptions([("410UB54", order), ("360UB45", order), ("FAS-M20-60", bolts)]) == [
		"For Raw Steel Yard - TRS, the source warehouse of work order MFG-WO-2026-00018: 410UB54, 360UB45.",
		"For Consumables Store - TRS, the source warehouse of work order MFG-WO-2026-00018: FAS-M20-60.",
	]


def test_the_seeded_sections_are_bought_in_12_m_lengths() -> None:
	assert item_data.PURCHASE_LENGTHS == {
		"310UB40": 12.0,
		"360UB45": 12.0,
		"410UB54": 12.0,
		"200UB25": 12.0,
		"250UC73": 12.0,
		"200UC46": 12.0,
	}
	for code in item_data.PURCHASE_LENGTHS:
		assert item_data.ITEMS_BY_CODE[code].uom == "Metre"
