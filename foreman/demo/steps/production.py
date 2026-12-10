"""Opening stock, workstations, operations and bills of materials."""

import frappe

from foreman.demo.context import SeedContext
from foreman.demo.data import company as company_data
from foreman.demo.data import items as item_data
from foreman.demo.data import manufacturing as data
from foreman.demo.data import stock as stock_data
from foreman.demo.records import ensure, require, update_single
from foreman.demo.runner import Tally
from foreman.demo.steps.heats import heat_plan, opening_heat


def post_opening_stock(ctx: SeedContext, tally: Tally) -> None:
	opening_account = require(
		"Account", {"company": ctx.company, "account_name": company_data.OPENING_ACCOUNT}
	)
	# Checked here as well as by `ensure`, so a seeded site does not work out the heats for nothing.
	if frappe.db.exists(
		"Stock Reconciliation", {"company": ctx.company, "purpose": "Opening Stock", "docstatus": 1}
	):
		return
	heats = heat_plan(ctx)
	rows = []
	for code, qty in stock_data.OPENING_STOCK.items():
		item = item_data.ITEMS_BY_CODE[code]
		rows.append(
			{
				"item_code": code,
				"warehouse": ctx.named(item.warehouse),
				"qty": qty,
				"valuation_rate": item.buying_rate,
				**opening_heat(heats, code, item.warehouse),
			}
		)
	for code, qty in stock_data.OPENING_STOCK_ON_FLOOR.items():
		rows.append(
			{
				"item_code": code,
				"warehouse": ctx.named(stock_data.FLOOR_WAREHOUSE),
				"qty": qty,
				"valuation_rate": item_data.ITEMS_BY_CODE[code].buying_rate,
				**opening_heat(heats, code, stock_data.FLOOR_WAREHOUSE),
			}
		)
	ensure(
		tally,
		"Stock Reconciliation",
		{"company": ctx.company, "purpose": "Opening Stock", "docstatus": 1},
		{
			"company": ctx.company,
			"purpose": "Opening Stock",
			"set_posting_time": 1,
			"posting_date": ctx.opening_date,
			"posting_time": "07:00:00",
			"expense_account": opening_account,
			"cost_center": ctx.named("Overheads"),
			"items": rows,
		},
		submit=True,
	)


def create_workstations(ctx: SeedContext, tally: Tally) -> None:
	# Off by default in v16; BOMs with operations and job cards need it.
	update_single(tally, "Manufacturing Settings", {"enable_operations_and_job_cards": 1})
	for component in data.OPERATING_COMPONENTS:
		ensure(tally, "Workstation Operating Component", component, {"component_name": component})
	for workstation in data.WORKSTATIONS:
		ensure(
			tally,
			"Workstation",
			workstation.name,
			{
				"workstation_name": workstation.name,
				"description": workstation.description,
				"production_capacity": 1,
				"workstation_costs": [
					{"operating_component": component, "operating_cost": cost}
					for component, cost in workstation.costs
				],
				"working_hours": [{"start_time": data.SHIFT[0], "end_time": data.SHIFT[1]}],
				"holiday_list": company_data.HOLIDAY_LIST,
			},
		)
	for name, workstation, description in data.OPERATIONS:
		ensure(
			tally,
			"Operation",
			name,
			{"__newname": name, "workstation": workstation, "description": description},
		)


def create_boms(ctx: SeedContext, tally: Tally) -> None:
	for bom in data.BOMS:
		ensure(
			tally,
			"BOM",
			{"item": bom.item, "is_default": 1, "docstatus": 1},
			{
				"item": bom.item,
				"company": ctx.company,
				"quantity": 1,
				"is_active": 1,
				"is_default": 1,
				"currency": company_data.CURRENCY,
				"rm_cost_as_per": "Valuation Rate",
				"with_operations": 1,
				"items": [{"item_code": code, "qty": qty} for code, qty in bom.components],
				"operations": [
					{
						"operation": operation,
						"workstation": bom.workstation_for(operation),
						"time_in_mins": minutes,
					}
					for operation, minutes in bom.operations
				],
			},
			submit=True,
		)
