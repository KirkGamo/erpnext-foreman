"""Company setup: the setup wizard, site settings, fiscal years, cost centres, warehouses and GST."""

import frappe
from erpnext.accounts.utils import update_cost_center
from frappe.desk.page.setup_wizard.setup_wizard import setup_complete

from foreman.demo.context import SeedContext
from foreman.demo.data import company as data
from foreman.demo.helpers import (
	DAY_NAMES,
	fiscal_year_bounds,
	fiscal_year_name,
	fiscal_years_for_history,
	weekdays_between,
)
from foreman.demo.records import ensure, remove, require, update_doc, update_single
from foreman.demo.runner import Tally


def complete_setup_wizard(ctx: SeedContext, tally: Tally) -> None:
	"""Run ERPNext's own setup wizard stages, as the Desk wizard would on submit."""
	if frappe.is_setup_complete():
		return
	start, end = fiscal_year_bounds(ctx.today)
	setup_complete(
		{
			"language": data.LANGUAGE,
			"country": data.COUNTRY,
			"timezone": data.TIME_ZONE,
			"currency": data.CURRENCY,
			"company_name": ctx.company,
			"company_abbr": ctx.abbr,
			"chart_of_accounts": data.CHART_OF_ACCOUNTS,
			"fy_start_date": start.isoformat(),
			"fy_end_date": end.isoformat(),
			"enable_telemetry": 0,
		}
	)
	if not frappe.is_setup_complete():
		raise RuntimeError("the setup wizard finished without marking setup complete; see the Error Log")
	tally.create("Company")
	tally.create("Fiscal Year")


def configure_site(ctx: SeedContext, tally: Tally) -> None:
	# The wizard turns onboarding tours on and leaves the update pop-ups on; this turns them off and
	# makes sure the scheduler is on (a new site starts with it off).
	update_single(tally, "System Settings", data.SYSTEM_SETTINGS)
	update_doc(tally, "Currency", data.CURRENCY, {"enabled": 1, **data.CURRENCY_SETTINGS})
	update_single(tally, "Global Defaults", data.GLOBAL_DEFAULTS)
	# The demo story raises material requests through Foreman, so ERPNext must not raise its own
	# when an item drops below its reorder level.
	update_single(tally, "Stock Settings", {"auto_indent": 0})
	update_doc(
		tally,
		"Company",
		ctx.company,
		{
			**data.COMPANY_DETAILS,
			**{field: _account(ctx, name) for field, name in data.COMPANY_ACCOUNTS.items()},
		},
	)
	ensure(
		tally,
		"Address",
		{"address_title": data.COMPANY_ADDRESS["address_title"], "is_your_company_address": 1},
		{
			**data.COMPANY_ADDRESS,
			"address_type": "Office",
			"is_your_company_address": 1,
			"links": [{"link_doctype": "Company", "link_name": ctx.company}],
		},
	)


def create_fiscal_years(ctx: SeedContext, tally: Tally) -> None:
	for start, end in fiscal_years_for_history(ctx.today):
		if frappe.db.exists("Fiscal Year", {"year_start_date": start, "year_end_date": end}):
			continue
		ensure(
			tally,
			"Fiscal Year",
			fiscal_year_name(start, end),
			{
				"year": fiscal_year_name(start, end),
				"year_start_date": start,
				"year_end_date": end,
				"companies": [{"company": ctx.company}],
			},
		)


def create_workshop_calendar(ctx: SeedContext, tally: Tally) -> None:
	years = fiscal_years_for_history(ctx.today)
	start, end = years[0][0], years[-1][1]
	ensure(
		tally,
		"Holiday List",
		data.HOLIDAY_LIST,
		{
			"holiday_list_name": data.HOLIDAY_LIST,
			"from_date": start,
			"to_date": end,
			"holidays": [
				{"holiday_date": day, "description": DAY_NAMES[day.weekday()], "weekly_off": 1}
				for day in weekdays_between(start, end, data.WEEKEND)
			],
		},
	)
	update_doc(tally, "Company", ctx.company, {"default_holiday_list": data.HOLIDAY_LIST})


def create_cost_centres(ctx: SeedContext, tally: Tally) -> None:
	default = ctx.named(data.DEFAULT_COST_CENTRE)
	main = ctx.named(data.ERPNEXT_DEFAULT_COST_CENTRE)
	# Renaming moves every link (company defaults included) from Main to Overheads, leaving no Main.
	# Cost Center does not allow a plain rename; this is the helper behind Desk's own rename action.
	if frappe.db.exists("Cost Center", main) and not frappe.db.exists("Cost Center", default):
		update_cost_center(main, data.DEFAULT_COST_CENTRE, "", ctx.company, merge=False)
		tally.update("Cost Center")
	root = require(
		"Cost Center", {"company": ctx.company, "is_group": 1, "parent_cost_center": ("in", ("", None))}
	)
	for name in data.COST_CENTRES:
		ensure(
			tally,
			"Cost Center",
			ctx.named(name),
			{"cost_center_name": name, "parent_cost_center": root, "company": ctx.company, "is_group": 0},
		)
	update_doc(
		tally,
		"Company",
		ctx.company,
		{"cost_center": default, "round_off_cost_center": default, "depreciation_cost_center": default},
	)
	# A site seeded before the rename existed has both; Main must not stay usable.
	if frappe.db.exists("Cost Center", main):
		update_doc(tally, "Cost Center", main, {"disabled": 1})


def create_warehouses(ctx: SeedContext, tally: Tally) -> None:
	root = require(
		"Warehouse", {"company": ctx.company, "is_group": 1, "parent_warehouse": ("in", ("", None))}
	)
	for name in data.WAREHOUSES:
		ensure(
			tally,
			"Warehouse",
			ctx.named(name),
			{"warehouse_name": name, "parent_warehouse": root, "company": ctx.company, "is_group": 0},
		)
	for name, account in data.WAREHOUSE_ACCOUNTS.items():
		update_doc(tally, "Warehouse", ctx.named(name), {"account": _account(ctx, account)})
	# In v16 the default warehouses are company fields; Stock Settings no longer has one.
	update_doc(
		tally,
		"Company",
		ctx.company,
		{field: ctx.named(name) for field, name in data.DEFAULT_WAREHOUSES.items()},
	)
	for name in data.UNUSED_DEFAULT_WAREHOUSES:
		if frappe.db.exists("Warehouse", ctx.named(name)):
			update_doc(tally, "Warehouse", ctx.named(name), {"disabled": 1})


def _account(ctx: SeedContext, account_name: str) -> str:
	return require("Account", {"company": ctx.company, "account_name": account_name, "is_group": 0})


def create_gst_templates(ctx: SeedContext, tally: Tally) -> None:
	for doctype in (
		"Sales Taxes and Charges Template",
		"Purchase Taxes and Charges Template",
		"Item Tax Template",
	):
		remove(tally, doctype, ctx.named(data.GENERIC_TAX_TEMPLATE))
	for account in data.GENERIC_TAX_ACCOUNTS:
		remove(tally, "Account", ctx.named(account))

	sales_account = _account(ctx, data.GST_SALES_ACCOUNT)
	purchase_account = _account(ctx, data.GST_PURCHASE_ACCOUNT)
	description = f"GST {data.GST_RATE:g}%"
	cost_centre = require("Cost Center", ctx.named(data.DEFAULT_COST_CENTRE))
	ensure(
		tally,
		"Sales Taxes and Charges Template",
		ctx.named(data.GST_TEMPLATE),
		{
			"title": data.GST_TEMPLATE,
			"company": ctx.company,
			"is_default": 1,
			"taxes": [
				{
					"charge_type": "On Net Total",
					"account_head": sales_account,
					"description": description,
					"rate": data.GST_RATE,
					"cost_center": cost_centre,
				}
			],
		},
	)
	ensure(
		tally,
		"Purchase Taxes and Charges Template",
		ctx.named(data.GST_TEMPLATE),
		{
			"title": data.GST_TEMPLATE,
			"company": ctx.company,
			"is_default": 1,
			"taxes": [
				{
					"category": "Total",
					"add_deduct_tax": "Add",
					"charge_type": "On Net Total",
					"account_head": purchase_account,
					"description": description,
					"rate": data.GST_RATE,
					"cost_center": cost_centre,
				}
			],
		},
	)


def create_opening_account(ctx: SeedContext, tally: Tally) -> None:
	if frappe.db.exists("Account", {"company": ctx.company, "account_name": data.OPENING_ACCOUNT}):
		return
	equity = require(
		"Account",
		{"company": ctx.company, "root_type": "Equity", "is_group": 1, "parent_account": ("in", ("", None))},
	)
	ensure(
		tally,
		"Account",
		{"company": ctx.company, "account_name": data.OPENING_ACCOUNT},
		{
			"account_name": data.OPENING_ACCOUNT,
			"parent_account": equity,
			"company": ctx.company,
			"account_type": "Temporary",
			"is_group": 0,
		},
	)
