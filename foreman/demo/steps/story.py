"""Check, on the seeded site itself, every fact the demo prompts rely on. Fails the seed loudly.

The plan's unit tests check the same facts on paper; this step checks what ERPNext made of them,
so a change in how ERPNext costs, ages or values something shows up at seed time, not mid-demo.
"""

from datetime import timedelta

import frappe
from frappe.utils import flt, getdate

from foreman.demo import plan as P
from foreman.demo.context import SeedContext
from foreman.demo.data import history as history_data
from foreman.demo.data import projects as project_data
from foreman.demo.data import stock as stock_data
from foreman.demo.runner import Tally
from foreman.demo.steps.masters import BUYING_PRICE_LIST
from foreman.demo.steps.projects import project_name

TAXED_DOCTYPES = ("Quotation", "Sales Order", "Sales Invoice", "Purchase Order", "Purchase Invoice")


class StoryError(AssertionError):
	"""The seeded site does not tell the story the demo needs."""


def check_story(ctx: SeedContext, tally: Tally) -> None:
	failures = []
	for check in (
		check_projects,
		check_receivables,
		check_bolts,
		check_work_orders,
		check_bolt_prices,
		check_orders_due,
		check_bank,
		check_310ub40,
		check_taxes,
		check_letter_head,
		check_prompt_drafts,
	):
		failures += [f"{check.__name__}: {problem}" for problem in check(ctx)]
	if failures:
		raise StoryError("the demo story is broken:\n" + "\n".join(failures))


def project_cost(name: str) -> float:
	from erpnext.projects.doctype.project.costing.queries import ProjectCostQueries

	costs = ProjectCostQueries(name)
	return flt(costs.labour_cost()) + flt(costs.purchase_cost()) + flt(costs.material_cost())


def check_projects(ctx: SeedContext) -> list[str]:
	problems = []
	for title, over in ((project_data.COASTAL, True), (project_data.HARBOUR, False)):
		name = project_name(title)
		project = frappe.get_doc("Project", name)
		cost = project_cost(name)
		if (cost > flt(project.estimated_costing)) != over:
			problems.append(f"{title} cost {cost:,.0f} against estimate {project.estimated_costing:,.0f}")
		if getdate(project.expected_end_date) >= ctx.today:
			problems.append(f"{title} is not past its expected end date")
		if not frappe.db.count("Task", {"project": name, "status": "Overdue"}):
			problems.append(f"{title} has no overdue tasks")
	for title in (project_data.TE_RAPA, project_data.LIBRARY, project_data.PETONE):
		name = project_name(title)
		if project_cost(name) > flt(frappe.db.get_value("Project", name, "estimated_costing")):
			problems.append(f"{title} is over its estimate")
	return problems


def check_receivables(ctx: SeedContext) -> list[str]:
	open_invoices = frappe.get_all(
		"Sales Invoice",
		filters={"company": ctx.company, "docstatus": 1, "outstanding_amount": (">", 0)},
		fields=["name", "customer", "due_date"],
	)
	cutoff = ctx.today - timedelta(days=P.OVERDUE_DAYS)
	overdue = [row for row in open_invoices if getdate(row.due_date) < cutoff]
	problems = []
	if len(overdue) != 3:
		problems.append(f"{len(overdue)} invoices are more than 30 days overdue, not 3")
	if not 2 <= len({row.customer for row in overdue}) <= 3:
		problems.append("the long-overdue invoices are not spread over 2 or 3 customers")
	if not any(getdate(row.due_date) >= ctx.today for row in open_invoices):
		problems.append("no open invoice is still within its terms")
	if not frappe.db.count("Sales Invoice", {"company": ctx.company, "status": "Paid"}):
		problems.append("no invoice is paid")
	problems += check_ageing(ctx, {row.name for row in overdue})
	return problems


def check_ageing(ctx: SeedContext, overdue: set[str]) -> list[str]:
	"""The receivables report puts the long-overdue invoices past its first 30-day bucket."""
	from erpnext.accounts.report.accounts_receivable.accounts_receivable import execute

	filters = frappe._dict(
		company=ctx.company,
		report_date=ctx.today,
		ageing_based_on="Due Date",
		range="30, 60, 90, 120",
	)
	rows = execute(filters)[1]
	problems = []
	for row in rows:
		if row.get("voucher_no") in overdue:
			if flt(row.get("range1")) or not flt(row.get("outstanding")):
				problems.append(f"{row['voucher_no']} is aged in the 0-30 bucket")
			overdue = overdue - {row["voucher_no"]}
	if overdue:
		problems.append(f"the receivables report leaves out {sorted(overdue)}")
	return problems


def bin_qty(ctx: SeedContext, item: str, warehouse: str) -> float:
	return flt(
		frappe.db.get_value("Bin", {"item_code": item, "warehouse": ctx.named(warehouse)}, "actual_qty")
	)


def check_bolts(ctx: SeedContext) -> list[str]:
	on_hand = bin_qty(ctx, history_data.M20, stock_data.REORDER_WAREHOUSE)
	level = stock_data.REORDER_LEVELS[history_data.M20][0]
	if not (250 <= on_hand <= 350 and on_hand < level):
		return [f"{history_data.M20} holds {on_hand:g}, not about 300 against a reorder level of {level}"]
	return []


def check_work_orders(ctx: SeedContext) -> list[str]:
	problems = []
	harbour = project_name(project_data.HARBOUR)
	waiting = frappe.get_all(
		"Work Order",
		filters={
			"project": harbour,
			"production_item": "PF-18",
			"qty": history_data.HARBOUR_FRAMES,
			"docstatus": 1,
		},
		pluck="status",
	)
	if waiting != ["Not Started"]:
		problems.append(f"the Harbour order for {history_data.HARBOUR_FRAMES} PF-18 is {waiting}")
	for status in ("Completed", "In Process"):
		if not frappe.db.count("Work Order", {"company": ctx.company, "status": status}):
			problems.append(f"no work order is {status}")
	short = set()
	for code, qty in P.BOMS["PF-18"].components:
		if bin_qty(ctx, code, P.ITEMS[code].warehouse) < qty * history_data.HARBOUR_FRAMES:
			short.add(code)
	if short != set(history_data.SHORT_FOR_HARBOUR):
		problems.append(f"{history_data.HARBOUR_FRAMES} PF-18 frames are short of {sorted(short)}")
	return problems


def check_bolt_prices(ctx: SeedContext) -> list[str]:
	orders = frappe.get_all(
		"Purchase Order",
		filters=[
			["Purchase Order", "docstatus", "=", 1],
			["Purchase Order", "company", "=", ctx.company],
			["Purchase Order Item", "item_code", "=", history_data.M20],
		],
		fields=["name", "supplier"],
		order_by="transaction_date desc, creation desc",
		distinct=True,
		limit=2,
	)
	rates = [
		flt(
			frappe.db.get_value(
				"Purchase Order Item", {"parent": order.name, "item_code": history_data.M20}, "rate"
			)
		)
		for order in orders
	]
	problems = []
	if rates != [history_data.M20_NEW_RATE, history_data.M20_OLD_RATE]:
		problems.append(f"the last two orders for {history_data.M20} are at {rates}")
	suppliers = {order.supplier for order in orders}
	if suppliers != {history_data.M20_SUPPLIER}:
		problems.append(f"the last two orders are from {sorted(suppliers)}")
	supplier_price = frappe.db.get_value(
		"Item Price",
		{
			"item_code": history_data.M20,
			"price_list": BUYING_PRICE_LIST,
			"supplier": history_data.M20_SUPPLIER,
		},
		"price_list_rate",
	)
	standard = frappe.db.get_value(
		"Item Price",
		{"item_code": history_data.M20, "price_list": BUYING_PRICE_LIST, "supplier": ("is", "not set")},
		"price_list_rate",
	)
	if flt(supplier_price) != history_data.M20_NEW_RATE or flt(standard) == flt(supplier_price):
		problems.append(
			f"supplier price {supplier_price} and standard price {standard} do not tell the story"
		)
	return problems


def check_orders_due(ctx: SeedContext) -> list[str]:
	# "This week" as the Foreman tools read it: today through the next seven days.
	due = frappe.get_all(
		"Purchase Order",
		filters={
			"company": ctx.company,
			"docstatus": 1,
			"per_received": ("<", 100),
			"schedule_date": ("between", (ctx.today, ctx.today + timedelta(days=7))),
		},
		pluck="name",
	)
	if not 3 <= len(due) <= 4:
		return [f"{len(due)} purchase orders are due this week and not received, not 3 or 4"]
	return []


def check_bank(ctx: SeedContext) -> list[str]:
	from erpnext.accounts.utils import get_balance_on

	bank = frappe.db.get_value("Company", ctx.company, "default_bank_account")
	balance = flt(get_balance_on(account=bank, date=ctx.today, company=ctx.company))
	if balance <= 0:
		return [f"the bank is overdrawn at {balance:,.2f}"]
	return []


def check_310ub40(ctx: SeedContext) -> list[str]:
	held = frappe.get_all("Bin", filters={"item_code": "310UB40", "actual_qty": (">", 0)}, pluck="warehouse")
	if len(held) < 2:
		return [f"310UB40 is held in {held}, not two warehouses"]
	return []


def check_taxes(ctx: SeedContext) -> list[str]:
	problems = []
	for doctype in TAXED_DOCTYPES:
		untaxed = frappe.db.count(
			doctype, {"company": ctx.company, "docstatus": 1, "total_taxes_and_charges": 0}
		)
		if untaxed:
			problems.append(f"{untaxed} {doctype} records carry no GST")
	return problems


def check_letter_head(ctx: SeedContext) -> list[str]:
	"""Printed documents carry the Tasman Ridge letter head, and ERPNext's print view has the company
	details it asks for before printing its own formats."""
	from foreman.demo.steps.site import LETTER_HEAD

	problems = []
	if frappe.db.get_value("Letter Head", {"is_default": 1}) != LETTER_HEAD:
		problems.append(f"the default letter head is not {LETTER_HEAD}")
	for doctype in TAXED_DOCTYPES:
		other = frappe.db.count(
			doctype, {"company": ctx.company, "docstatus": 1, "letter_head": ("!=", LETTER_HEAD)}
		)
		if other:
			problems.append(f"{other} {doctype} records print with another letter head")
	company = frappe.db.get_value("Company", ctx.company, ["phone_no", "email", "company_logo"], as_dict=True)
	missing = [field for field, value in company.items() if not value]
	if missing:
		problems.append(f"the company has no {', '.join(missing)}, so the print view asks for them")
	return problems


def check_prompt_drafts(ctx: SeedContext) -> list[str]:
	"""The documents the demo prompts ask Foreman to draft pass ERPNext's validation today."""
	from foreman.demo.steps.history import Poster

	poster = Poster(ctx, Tally())
	drafts = {
		"quote Coastal for 12 PF-18 with delivery": {
			"doctype": "Quotation",
			"company": ctx.company,
			"quotation_to": "Customer",
			"party_name": "Coastal Developments Ltd",
			"transaction_date": ctx.today,
			"items": [
				{"item_code": "PF-18", "qty": 12, "rate": P.ITEMS["PF-18"].selling_rate},
				{"item_code": "SVC-DELIVERY", "qty": 1, "rate": P.ITEMS["SVC-DELIVERY"].selling_rate},
			],
		},
		"order 2,000 M20 bolts from the usual supplier": {
			"doctype": "Purchase Order",
			"company": ctx.company,
			"supplier": history_data.M20_SUPPLIER,
			"transaction_date": ctx.today,
			"schedule_date": ctx.today + timedelta(days=7),
			"items": [
				{
					"item_code": history_data.M20,
					"qty": 2000,
					"rate": history_data.M20_NEW_RATE,
					"schedule_date": ctx.today + timedelta(days=7),
					"warehouse": ctx.named(stock_data.REORDER_WAREHOUSE),
				}
			],
		},
	}
	problems = []
	for label, values in drafts.items():
		frappe.db.savepoint("foreman_story_draft")
		try:
			doc = frappe.get_doc(values)
			template = "Sales" if doc.doctype == "Quotation" else "Purchase"
			poster.add_taxes(doc, f"{template} Taxes and Charges Template")
			doc.insert()
			if not flt(doc.total_taxes_and_charges):
				problems.append(f"{label}: no GST")
		except Exception as error:
			problems.append(f"{label}: {error}")
		finally:
			frappe.db.rollback(save_point="foreman_story_draft")
	return problems
