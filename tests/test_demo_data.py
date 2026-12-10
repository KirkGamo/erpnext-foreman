"""Consistency checks on the demo data tables. They run without Frappe."""

import dataclasses
import re
from collections import Counter

from foreman.demo.data import company, items, manufacturing, parties, stock, users

ITEM_CODES = {item.code for item in items.ITEMS}
WORKSTATIONS = {workstation.name: workstation for workstation in manufacturing.WORKSTATIONS}
OPERATIONS = {name: workstation for name, workstation, _ in manufacturing.OPERATIONS}
BOMS = {bom.item: bom for bom in manufacturing.BOMS}
SUPPLIERS = {party.name for party in parties.SUPPLIERS}
CUSTOMERS = {party.name for party in parties.CUSTOMERS}


def test_counts_match_the_plan() -> None:
	# PLAN.md section 7: about 45 items, 8 suppliers, 8 customers, four named warehouses, three cost
	# centres and four users.
	assert 40 <= len(items.ITEMS) <= 50
	assert len(parties.SUPPLIERS) == 8
	assert len(parties.CUSTOMERS) == 8
	assert company.WAREHOUSES == ["Raw Steel Yard", "Fabrication WIP", "Finished Goods", "Consumables Store"]
	assert company.COST_CENTRES == ["Fabrication", "Construction", "Overheads"]
	assert [user.job_title for user in users.USERS] == [
		"Managing Director",
		"Project Manager",
		"Purchasing Officer",
		"Shop Floor Supervisor",
	]


def test_codes_and_names_are_unique() -> None:
	for values in (
		[item.code for item in items.ITEMS],
		[item.name for item in items.ITEMS],
		[party.name for party in parties.SUPPLIERS + parties.CUSTOMERS],
		[party.email for party in parties.SUPPLIERS + parties.CUSTOMERS],
		[user.email for user in users.USERS],
		[workstation.name for workstation in manufacturing.WORKSTATIONS],
		[name for name, _, _ in manufacturing.OPERATIONS],
		[bom.item for bom in manufacturing.BOMS],
	):
		duplicates = [value for value, count in Counter(values).items() if count > 1]
		assert duplicates == []


def test_the_demo_script_finds_what_it_asks_for() -> None:
	# PLAN.md section 8 names these.
	assert {"310UB40", "PF-18", "FAS-M20-60", "SVC-DELIVERY"} <= ITEM_CODES
	assert "Pacific Fasteners Ltd" in SUPPLIERS
	assert "Coastal Developments Ltd" in CUSTOMERS
	assert stock.OPENING_STOCK["310UB40"] > 0


def test_items_use_defined_groups_units_and_warehouses() -> None:
	units = set(items.ERPNEXT_UOMS) | set(items.NEW_UOMS)
	for item in items.ITEMS:
		assert item.group in items.ITEM_GROUPS, item.code
		assert item.uom in units, item.code
		assert item.weight_uom in {None, *units}, item.code
		if item.is_stock_item:
			assert item.warehouse in company.WAREHOUSES, item.code
		else:
			assert item.warehouse is None, item.code
		assert item.selling_cost_centre in company.COST_CENTRES, item.code
		assert item.is_purchase_item or item.is_sales_item, item.code


def test_every_assembly_has_a_bom_of_defined_stock_items() -> None:
	assemblies = {item.code for item in items.ITEMS if item.group == "Fabricated Assemblies"}
	assert set(BOMS) == assemblies
	for bom in manufacturing.BOMS:
		codes = [code for code, _ in bom.components]
		assert len(codes) == len(set(codes)), bom.item
		for code, qty in bom.components:
			assert code in ITEM_CODES, (bom.item, code)
			assert code not in assemblies, (bom.item, code)
			assert items.ITEMS_BY_CODE[code].is_stock_item, (bom.item, code)
			assert qty > 0
			# Whole-number units cannot take a fraction in a BOM row.
			if items.ITEMS_BY_CODE[code].uom == "Nos":
				assert float(qty).is_integer(), (bom.item, code)
		for operation, minutes in bom.operations:
			assert operation in OPERATIONS, (bom.item, operation)
			assert minutes > 0


def test_pf18_bom_is_big_enough_for_a_shortage_check() -> None:
	assert 12 <= len(BOMS["PF-18"].components) <= 16


def test_operations_and_workstations_are_defined() -> None:
	for workstation in OPERATIONS.values():
		assert workstation in WORKSTATIONS
	for workstation in manufacturing.WORKSTATIONS:
		assert {component for component, _ in workstation.costs} <= set(manufacturing.OPERATING_COMPONENTS)
		assert workstation.hour_rate > 0


def test_assemblies_sell_above_their_bom_cost() -> None:
	for bom in manufacturing.BOMS:
		materials = sum(items.ITEMS_BY_CODE[code].buying_rate * qty for code, qty in bom.components)
		operations = sum(
			WORKSTATIONS[bom.workstation_for(name)].hour_rate * minutes / 60
			for name, minutes in bom.operations
		)
		price = items.ITEMS_BY_CODE[bom.item].selling_rate
		assert price >= 1.2 * (materials + operations), bom.item


def test_parties_use_defined_groups_territories_and_terms() -> None:
	terms = {term.name for term in parties.PAYMENT_TERMS}
	for party in parties.SUPPLIERS:
		assert party.group in parties.SUPPLIER_GROUPS
	for party in parties.CUSTOMERS:
		assert party.group in parties.CUSTOMER_GROUPS
	for party in parties.SUPPLIERS + parties.CUSTOMERS:
		assert party.territory in parties.TERRITORIES
		assert party.payment_terms in terms
		assert re.fullmatch(r"\d{4}", party.address.postcode)


def test_every_purchased_item_has_a_supplier_and_every_supplier_supplies() -> None:
	linked = dict(parties.item_suppliers())
	purchased = {item.code for item in items.ITEMS if item.is_purchase_item}
	assert set(linked) == purchased
	assert {supplier for suppliers in linked.values() for supplier in suppliers} == SUPPLIERS
	assert set(parties.SUPPLIERS_BY_GROUP) <= set(items.ITEM_GROUPS)
	assert set(parties.SUPPLIERS_BY_ITEM) <= ITEM_CODES
	assert linked["FAS-M20-60"][0] == "Pacific Fasteners Ltd"


def test_supplier_prices_refer_to_real_items_and_suppliers() -> None:
	prices = parties.supplier_prices()
	assert len({(code, supplier) for code, supplier, _ in prices}) == len(prices)
	for code, supplier, rate in prices:
		assert code in ITEM_CODES
		assert supplier in SUPPLIERS
		assert rate >= items.ITEMS_BY_CODE[code].buying_rate > 0


def test_opening_stock_and_reorder_levels() -> None:
	for code, qty in stock.OPENING_STOCK.items():
		assert items.ITEMS_BY_CODE[code].is_stock_item, code
		assert qty > 0
	stocked = {
		item.code for item in items.ITEMS if item.is_stock_item and item.group != "Fabricated Assemblies"
	}
	assert set(stock.OPENING_STOCK) == stocked
	assert stock.REORDER_WAREHOUSE in company.WAREHOUSES
	for code, (level, qty) in stock.REORDER_LEVELS.items():
		assert items.ITEMS_BY_CODE[code].warehouse == stock.REORDER_WAREHOUSE
		# Above the level at the start; the transactions package takes the bolts below it.
		assert stock.OPENING_STOCK[code] > level > 0
		assert qty > 0
	assert stock.REORDER_LEVELS["FAS-M20-60"] == (500, 2000)


def test_310ub40_is_in_the_yard_and_on_the_floor() -> None:
	# Demo prompt 1 ("how much 310UB40 and where?") should have a two-row answer.
	assert items.ITEMS_BY_CODE["310UB40"].warehouse == "Raw Steel Yard"
	assert stock.FLOOR_WAREHOUSE == "Fabrication WIP"
	assert stock.OPENING_STOCK["310UB40"] > stock.OPENING_STOCK_ON_FLOOR["310UB40"] > 0
	for code, qty in stock.OPENING_STOCK_ON_FLOOR.items():
		assert items.ITEMS_BY_CODE[code].is_stock_item and qty > 0


def test_lead_times_by_group() -> None:
	expected = {
		"Steel Sections": range(5, 11),
		"Plate": range(5, 11),
		"Purlins and Girts": range(5, 6),
		"Fasteners": range(2, 3),
		"Paint and Coatings": range(3, 4),
		"Workshop Consumables": range(2, 3),
	}
	for item in items.ITEMS:
		if item.group in expected:
			assert item.lead_time_days in expected[item.group], item.code
	assert items.ITEMS_BY_CODE["GALV-HDG"].lead_time_days == 5


def test_only_the_nz_spelling_of_metre_is_used() -> None:
	assert "Meter" in items.DISABLED_UOMS
	used = {item.uom for item in items.ITEMS} | {item.weight_uom for item in items.ITEMS}
	assert not used & set(items.DISABLED_UOMS)


def _steel_mass(bom: manufacturing.Bom) -> float:
	mass = 0.0
	for code, qty in bom.components:
		item = items.ITEMS_BY_CODE[code]
		if item.group in ("Steel Sections", "Plate"):
			mass += qty if item.uom == "Kg" else qty * item.weight_per_unit
	return mass


def test_assembly_weights_match_their_steel() -> None:
	# Welds, bolts and paint add a few percent to the steel in the BOM, no more.
	for bom in manufacturing.BOMS:
		weight = items.ITEMS_BY_CODE[bom.item].weight_per_unit
		assert 1.0 <= weight / _steel_mass(bom) <= 1.06, bom.item


def test_both_weld_bays_are_used_and_stairs_have_chequer_plate_treads() -> None:
	assert {bom.workstation_for("Weld") for bom in manufacturing.BOMS} == {"Weld Bay 1", "Weld Bay 2"}
	for code in ("ST-3000", "ST-4200"):
		assert "PL-CHQ-6" in dict(BOMS[code].components)


def test_users_are_scoped_as_the_plan_says() -> None:
	for user in users.USERS:
		assert users.FOREMAN_ROLE in user.roles
		assert len(user.roles) == len(set(user.roles))
	supervisor = users.USERS[-1]
	assert set(supervisor.roles) == {"Manufacturing User", "Stock User", users.FOREMAN_ROLE}
	assert not any(role.startswith(("Accounts", "Sales")) for role in supervisor.roles)
	assert "System Manager" in users.USERS[0].roles


def _strings(value: object):
	if isinstance(value, str):
		yield value
	elif dataclasses.is_dataclass(value):
		for field in dataclasses.fields(value):
			yield from _strings(getattr(value, field.name))
	elif isinstance(value, dict):
		for key, item in value.items():
			yield from _strings(key)
			yield from _strings(item)
	elif isinstance(value, list | tuple | set):
		for item in value:
			yield from _strings(item)


def test_no_real_looking_contact_details() -> None:
	everything = list(
		_strings(
			[
				{name: value for name, value in vars(company).items() if name.isupper()},
				parties.SUPPLIERS,
				parties.CUSTOMERS,
				users.USERS,
				[user.email for user in users.USERS],
				[party.email for party in parties.SUPPLIERS + parties.CUSTOMERS],
			]
		)
	)
	emails = [text for text in everything if "@" in text]
	assert emails
	for email in emails:
		assert re.fullmatch(r"[a-z.]+@([a-z0-9-]+\.)*example\.com", email), email
	for text in everything:
		if text.startswith("https://"):
			assert text.endswith(".example.com"), text
		if text == company.PHONE:
			# The one exception, which ERPNext's print view requires; its local part starts with the
			# trunk prefix, so it cannot be dialled.
			assert re.fullmatch(r"\+64 \d 0[0 ]+", text), text
			continue
		# No phone numbers at all: nothing like +64 9 123 4567 or 021 123 4567.
		assert not re.search(r"\+\d{2}|\b0\d{1,2}[ -]?\d{3}[ -]?\d{3,4}\b", text), text
