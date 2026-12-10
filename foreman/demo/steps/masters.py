"""Master data: units, groups, territories, payment terms, parties, items and price lists."""

import frappe

from foreman.demo.context import SeedContext
from foreman.demo.data import company as company_data
from foreman.demo.data import heats as heat_data
from foreman.demo.data import items as item_data
from foreman.demo.data import parties as party_data
from foreman.demo.data import stock as stock_data
from foreman.demo.data.parties import Party
from foreman.demo.records import ensure, require, update_doc
from foreman.demo.runner import Tally

BUYING_PRICE_LIST = "Standard Buying"
SELLING_PRICE_LIST = "Standard Selling"


def create_groups(ctx: SeedContext, tally: Tally) -> None:
	for uom in item_data.ERPNEXT_UOMS:
		require("UOM", uom)
	for uom in item_data.NEW_UOMS:
		ensure(tally, "UOM", uom, {"uom_name": uom, "must_be_whole_number": 0})
	for uom in item_data.DISABLED_UOMS:
		if frappe.db.exists("UOM", uom):
			update_doc(tally, "UOM", uom, {"enabled": 0})

	item_root = require("Item Group", {"is_group": 1, "parent_item_group": ("in", ("", None))})
	for name in item_data.ITEM_GROUPS:
		ensure(
			tally,
			"Item Group",
			name,
			{"item_group_name": name, "parent_item_group": item_root, "is_group": 0},
		)

	supplier_root = require("Supplier Group", {"is_group": 1, "parent_supplier_group": ("in", ("", None))})
	for name in party_data.SUPPLIER_GROUPS:
		ensure(
			tally,
			"Supplier Group",
			name,
			{"supplier_group_name": name, "parent_supplier_group": supplier_root, "is_group": 0},
		)

	customer_root = require("Customer Group", {"is_group": 1, "parent_customer_group": ("in", ("", None))})
	for name in party_data.CUSTOMER_GROUPS:
		ensure(
			tally,
			"Customer Group",
			name,
			{"customer_group_name": name, "parent_customer_group": customer_root, "is_group": 0},
		)

	country = require("Territory", company_data.COUNTRY)
	if not frappe.db.get_value("Territory", country, "is_group"):
		update_doc(tally, "Territory", country, {"is_group": 1})
	for name in party_data.TERRITORIES:
		ensure(tally, "Territory", name, {"territory_name": name, "parent_territory": country, "is_group": 0})


def create_payment_terms(ctx: SeedContext, tally: Tally) -> None:
	for terms in party_data.PAYMENT_TERMS:
		ensure(
			tally,
			"Payment Terms Template",
			terms.name,
			{
				"template_name": terms.name,
				"terms": [
					{
						"description": terms.description,
						"invoice_portion": 100,
						"due_date_based_on": terms.due_date_based_on,
						"credit_days": terms.credit_days,
					}
				],
			},
		)


def _address_and_contact(tally: Tally, link_doctype: str, party: Party) -> tuple[str, str]:
	link = [{"link_doctype": link_doctype, "link_name": party.name}]
	address = ensure(
		tally,
		"Address",
		{"address_title": party.name, "address_type": "Billing"},
		{
			"address_title": party.name,
			"address_type": "Billing",
			"address_line1": party.address.line1,
			"address_line2": party.address.line2,
			"city": party.address.city,
			"pincode": party.address.postcode,
			"country": company_data.COUNTRY,
			"is_primary_address": 1,
			"is_shipping_address": 1,
			"links": link,
		},
	)
	contact = ensure(
		tally,
		"Contact",
		{"email_id": party.email},
		{
			"first_name": party.contact.first_name,
			"last_name": party.contact.last_name,
			"designation": party.contact.designation,
			"company_name": party.name,
			"email_ids": [{"email_id": party.email, "is_primary": 1}],
			"is_primary_contact": 1,
			"links": link,
		},
	)
	return address, contact


def create_suppliers(ctx: SeedContext, tally: Tally) -> None:
	for party in party_data.SUPPLIERS:
		ensure(
			tally,
			"Supplier",
			party.name,
			{
				"supplier_name": party.name,
				"supplier_type": "Company",
				"supplier_group": party.group,
				"country": company_data.COUNTRY,
				"payment_terms": party.payment_terms,
			},
		)
		address, contact = _address_and_contact(tally, "Supplier", party)
		update_doc(
			tally,
			"Supplier",
			party.name,
			{"supplier_primary_address": address, "supplier_primary_contact": contact},
		)


def create_customers(ctx: SeedContext, tally: Tally) -> None:
	for party in party_data.CUSTOMERS:
		ensure(
			tally,
			"Customer",
			party.name,
			{
				"customer_name": party.name,
				"customer_type": "Company",
				"customer_group": party.group,
				"territory": party.territory,
				"payment_terms": party.payment_terms,
				"default_currency": company_data.CURRENCY,
			},
		)
		address, contact = _address_and_contact(tally, "Customer", party)
		update_doc(
			tally,
			"Customer",
			party.name,
			{"customer_primary_address": address, "customer_primary_contact": contact},
		)


def create_items(ctx: SeedContext, tally: Tally) -> None:
	suppliers = dict(party_data.item_suppliers())
	for item in item_data.ITEMS:
		item_suppliers = suppliers.get(item.code, ())
		defaults = {
			"company": ctx.company,
			"default_warehouse": ctx.named(item.warehouse) if item.warehouse else None,
			"default_supplier": item_suppliers[0] if item_suppliers else None,
			"buying_cost_center": ctx.named("Fabrication") if item.is_purchase_item else None,
			"selling_cost_center": ctx.named(item.selling_cost_centre) if item.is_sales_item else None,
		}
		reorder = stock_data.REORDER_LEVELS.get(item.code)
		ensure(
			tally,
			"Item",
			item.code,
			{
				"item_code": item.code,
				"item_name": item.name,
				"item_group": item.group,
				"stock_uom": item.uom,
				"description": item.description,
				"is_stock_item": int(item.is_stock_item),
				# One batch per heat, named by the seed; ERPNext must not invent batch IDs.
				"has_batch_no": int(item.code in heat_data.TRACKED),
				"create_new_batch": 0,
				"include_item_in_manufacturing": int(item.is_stock_item),
				"is_purchase_item": int(item.is_purchase_item),
				"is_sales_item": int(item.is_sales_item),
				"valuation_rate": item.buying_rate or 0,
				"lead_time_days": item.lead_time_days,
				"weight_per_unit": item.weight_per_unit or 0,
				"weight_uom": item.weight_uom,
				"item_defaults": [{key: value for key, value in defaults.items() if value}],
				"supplier_items": [{"supplier": supplier} for supplier in item_suppliers],
				"reorder_levels": [
					{
						"warehouse": ctx.named(stock_data.REORDER_WAREHOUSE),
						"warehouse_reorder_level": reorder[0],
						"warehouse_reorder_qty": reorder[1],
						"material_request_type": "Purchase",
					}
				]
				if reorder
				else [],
			},
		)


def _ensure_price(
	tally: Tally, ctx: SeedContext, price_list: str, code: str, rate: float, supplier: str | None
) -> None:
	ensure(
		tally,
		"Item Price",
		{"item_code": code, "price_list": price_list, "supplier": supplier or ("is", "not set")},
		{
			"item_code": code,
			"price_list": price_list,
			"uom": item_data.ITEMS_BY_CODE[code].uom,
			"price_list_rate": rate,
			"supplier": supplier,
			# Prices hold for the whole history, so back-dated documents pick them up.
			"valid_from": ctx.opening_date,
		},
	)


def set_purchase_lengths(ctx: SeedContext, tally: Tally) -> None:
	"""Make each section's purchase unit a 12 m stock length. Updates items on an existing site too."""
	ensure(tally, "UOM", item_data.LENGTH_UOM, {"uom_name": item_data.LENGTH_UOM, "must_be_whole_number": 1})
	for code, metres in item_data.PURCHASE_LENGTHS.items():
		doc = frappe.get_doc("Item", code)
		rows = [row for row in doc.uoms if row.uom == item_data.LENGTH_UOM]
		if doc.purchase_uom == item_data.LENGTH_UOM and rows and float(rows[0].conversion_factor) == metres:
			continue
		if rows:
			rows[0].conversion_factor = metres
		else:
			doc.append("uoms", {"uom": item_data.LENGTH_UOM, "conversion_factor": metres})
		doc.purchase_uom = item_data.LENGTH_UOM
		doc.save()
		tally.update("Item")


def create_prices(ctx: SeedContext, tally: Tally) -> None:
	require("Price List", BUYING_PRICE_LIST)
	require("Price List", SELLING_PRICE_LIST)
	for item in item_data.ITEMS:
		if item.is_purchase_item:
			_ensure_price(tally, ctx, BUYING_PRICE_LIST, item.code, item.buying_rate, None)
		if item.is_sales_item:
			_ensure_price(tally, ctx, SELLING_PRICE_LIST, item.code, item.selling_rate, None)
	for code, supplier, rate in party_data.supplier_prices():
		_ensure_price(tally, ctx, BUYING_PRICE_LIST, code, rate, supplier)
