"""Post six months of trading: the documents `foreman.demo.plan` lays out, in date order.

Every document is created through ERPNext's own mapping functions where a person would use them
(sales order to delivery note to invoice, purchase order to receipt to invoice), with the posting
date and time set, so the ledgers build forwards and nothing needs reposting. The whole history is
one step: it is skipped once any sales order exists, and a failure rolls all of it back.
"""

from datetime import date, datetime, time, timedelta

import frappe
from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
from erpnext.accounts.utils import get_balance_on
from erpnext.buying.doctype.purchase_order.purchase_order import make_purchase_invoice as invoice_from_order
from erpnext.buying.doctype.purchase_order.purchase_order import make_purchase_receipt
from erpnext.manufacturing.doctype.work_order.work_order import make_stock_entry
from erpnext.selling.doctype.sales_order.sales_order import make_delivery_note
from erpnext.selling.doctype.sales_order.sales_order import make_sales_invoice as sales_invoice_from_order
from erpnext.stock.doctype.delivery_note.delivery_note import make_sales_invoice as invoice_from_delivery
from erpnext.stock.doctype.purchase_receipt.purchase_receipt import (
	make_purchase_invoice as invoice_from_receipt,
)

from foreman.demo import plan as P
from foreman.demo.context import SeedContext
from foreman.demo.data import company as company_data
from foreman.demo.data import items as item_data
from foreman.demo.heats import HeatPlan, plan_heats
from foreman.demo.records import require
from foreman.demo.runner import Tally
from foreman.demo.steps import heats as heat_steps
from foreman.demo.steps.masters import BUYING_PRICE_LIST
from foreman.demo.steps.projects import project_name, task_name

FIRST_POSTING = time(7, 30)
ITEMS = item_data.ITEMS_BY_CODE


def post_history(ctx: SeedContext, tally: Tally) -> None:
	if frappe.db.exists("Sales Order", {"company": ctx.company}):
		return
	plan = P.build_plan(ctx.today)
	Poster(ctx, tally, plan_heats(plan)).post_all(plan.events)


class Poster:
	def __init__(self, ctx: SeedContext, tally: Tally, heats: HeatPlan | None = None):
		self.ctx = ctx
		self.tally = tally
		# Which heat each movement of a tracked section carries; only the history posts such movements.
		self.heats = heats or HeatPlan()
		self.names: dict[str, str] = {}
		self.posted_today: dict[date, int] = {}
		self.tax_template = require("Sales Taxes and Charges Template", ctx.named(company_data.GST_TEMPLATE))
		self.bank = frappe.db.get_value("Company", ctx.company, "default_bank_account")
		self.cost_of_goods = frappe.db.get_value("Company", ctx.company, "default_expense_account")
		self.projects: dict[str, str] = {}
		self.accounts: dict[str, str] = {}

	def post_all(self, events: list[P.Event]) -> None:
		for event in events:
			handler = getattr(self, f"post_{type(event).__name__}")
			try:
				name = handler(event)
			except Exception as error:
				raise RuntimeError(f"posting {event.key} dated {event.day}: {error}") from error
			if name:
				self.names[event.key] = name

	# Shared

	def project(self, name: str | None) -> str | None:
		if not name:
			return None
		if name not in self.projects:
			self.projects[name] = project_name(name)
		return self.projects[name]

	def account(self, account_name: str) -> str:
		if account_name not in self.accounts:
			self.accounts[account_name] = require(
				"Account", {"company": self.ctx.company, "account_name": account_name, "is_group": 0}
			)
		return self.accounts[account_name]

	def posting(self, day: date) -> dict:
		"""Posting fields for the next document of the day, a minute after the one before it."""
		count = self.posted_today.get(day, 0)
		self.posted_today[day] = count + 1
		moment = datetime.combine(day, FIRST_POSTING) + timedelta(minutes=count)
		return {"set_posting_time": 1, "posting_date": day, "posting_time": moment.time().isoformat()}

	def save(self, doc, *, submit: bool = True) -> str:
		doc.insert()
		if submit:
			doc.submit()
		self.tally.create(doc.doctype)
		return doc.name

	def add_taxes(self, doc, template_doctype: str) -> None:
		doc.taxes_and_charges = self.ctx.named(company_data.GST_TEMPLATE)
		doc.set("taxes", [])
		doc.append_taxes_from_master(template_doctype)

	@staticmethod
	def fresh_terms(doc) -> None:
		"""Drop terms copied from the source document, so they are worked out from this one's date."""
		doc.due_date = None
		doc.set("payment_schedule", [])

	def keep_lines(self, doc, lines: tuple[tuple[str, float], ...]) -> None:
		"""Keep only the given items on a mapped document, at the given quantities."""
		wanted = dict(lines)
		rows = []
		for row in doc.items:
			if row.item_code in wanted and wanted[row.item_code] > 0:
				row.qty = wanted.pop(row.item_code)
				rows.append(row)
		if wanted:
			raise ValueError(f"{doc.doctype} has no lines left for {sorted(wanted)}")
		doc.set("items", rows)

	# Selling

	def post_Quotation(self, event: P.Quotation) -> str:
		doc = frappe.get_doc(
			{
				"doctype": "Quotation",
				"company": self.ctx.company,
				"quotation_to": "Customer",
				"party_name": event.customer,
				"transaction_date": event.day,
				"valid_till": event.valid_till,
				"items": [
					{"item_code": line.item, "qty": line.qty, "rate": line.rate} for line in event.lines
				],
			}
		)
		self.add_taxes(doc, "Sales Taxes and Charges Template")
		name = self.save(doc)
		if event.lost_reason:
			doc.declare_enquiry_lost([{"lost_reason": event.lost_reason}], [])
		return name

	def post_SalesOrder(self, event: P.SalesOrder) -> str:
		quotation = self.names.get(event.quotation) if event.quotation else None
		quoted_rows = {}
		if quotation:
			quoted_rows = {
				row.item_code: row.name
				for row in frappe.get_all(
					"Quotation Item", filters={"parent": quotation}, fields=["name", "item_code"]
				)
			}
		project = self.project(event.project)
		doc = frappe.get_doc(
			{
				"doctype": "Sales Order",
				"company": self.ctx.company,
				"customer": event.customer,
				"transaction_date": event.day,
				"delivery_date": event.delivery_date,
				"po_no": event.po_no,
				"po_date": event.day,
				"project": project,
				"items": [
					{
						"item_code": line.item,
						"qty": line.qty,
						"rate": line.rate,
						"delivery_date": event.delivery_date,
						"warehouse": self.ctx.named(
							P.FINISHED_GOODS if line.item in P.BOMS else ITEMS[line.item].warehouse
						)
						if ITEMS[line.item].is_stock_item
						else None,
						"prevdoc_docname": quotation,
						"quotation_item": quoted_rows.get(line.item),
					}
					for line in event.lines
				],
			}
		)
		self.add_taxes(doc, "Sales Taxes and Charges Template")
		return self.save(doc)

	def post_DeliveryNote(self, event: P.DeliveryNote) -> str:
		doc = make_delivery_note(self.names[event.sales_order])
		doc.update(self.posting(event.day))
		self.keep_lines(doc, event.lines)
		return self.save(doc)

	def post_SalesInvoice(self, event: P.SalesInvoice) -> str:
		source = self.names[event.source]
		if event.source == event.sales_order:
			doc = sales_invoice_from_order(source)
		else:
			doc = invoice_from_delivery(source)
		doc.update(self.posting(event.day))
		self.keep_lines(doc, event.lines)
		self.fresh_terms(doc)
		if event.remarks:
			doc.remarks = event.remarks
		return self.save(doc)

	def post_PaymentReceived(self, event: P.PaymentReceived) -> str:
		return self.payment("Sales Invoice", event)

	def payment(self, doctype: str, event: P.Event) -> str:
		invoice = self.names[event.invoice]
		doc = get_payment_entry(doctype, invoice, bank_account=None, reference_date=event.day)
		doc.posting_date = event.day
		doc.reference_no = f"{'DC' if doctype == 'Sales Invoice' else 'DD'}-{invoice}"
		doc.reference_date = event.day
		doc.mode_of_payment = "Wire Transfer"
		return self.save(doc)

	# Manufacturing

	def post_WorkOrder(self, event: P.WorkOrder) -> str:
		bom = require("BOM", {"item": event.item, "is_default": 1, "is_active": 1, "docstatus": 1})
		sales_order = self.names[event.sales_order]
		doc = frappe.get_doc(
			{
				"doctype": "Work Order",
				"company": self.ctx.company,
				"production_item": event.item,
				"bom_no": bom,
				"qty": event.qty,
				"sales_order": sales_order,
				"project": self.project(event.project),
				"planned_start_date": datetime.combine(event.day, time(7, 0)),
				"wip_warehouse": self.ctx.named(P.WIP),
				"fg_warehouse": self.ctx.named(P.FINISHED_GOODS),
			}
		)
		return self.save(doc)

	def stock_entry(self, event: P.Event, work_order: str, purpose: str) -> str:
		doc = frappe.get_doc(make_stock_entry(self.names[work_order], purpose))
		doc.update(self.posting(event.day))
		heat_steps.split_by_heat(self.heats, doc, event.key)
		return self.save(doc)

	def post_MaterialTransfer(self, event: P.MaterialTransfer) -> str:
		return self.stock_entry(event, event.work_order, "Material Transfer for Manufacture")

	def post_Manufacture(self, event: P.Manufacture) -> str:
		return self.stock_entry(event, event.work_order, "Manufacture")

	def post_JobCards(self, event: P.JobCards) -> None:
		work_order = self.names[event.work_order]
		qty = frappe.db.get_value("Work Order", work_order, "qty")
		for operation, _workstation, logs in event.operations:
			card = frappe.get_doc(
				"Job Card",
				require("Job Card", {"work_order": work_order, "operation": operation, "docstatus": 0}),
			)
			card.set("time_logs", [])
			for number, (start, end) in enumerate(logs, start=1):
				card.append(
					"time_logs",
					{
						"from_time": start,
						"to_time": end,
						"time_in_mins": (end - start).total_seconds() / 60,
						"completed_qty": qty if number == len(logs) else 0,
					},
				)
			card.save()
			card.submit()
			self.tally.update("Job Card")

	# Buying

	def post_PriceChange(self, event: P.PriceChange) -> None:
		price = require(
			"Item Price",
			{"item_code": event.item, "price_list": BUYING_PRICE_LIST, "supplier": event.supplier},
		)
		frappe.db.set_value("Item Price", price, "price_list_rate", event.rate)
		self.tally.update("Item Price")

	def post_PurchaseOrder(self, event: P.PurchaseOrder) -> str:
		project = self.project(event.project)
		cost_centre = self.ctx.named(event.cost_centre)
		doc = frappe.get_doc(
			{
				"doctype": "Purchase Order",
				"company": self.ctx.company,
				"supplier": event.supplier,
				"transaction_date": event.day,
				"schedule_date": event.schedule_date,
				"project": project,
				"cost_center": cost_centre,
				"buying_price_list": BUYING_PRICE_LIST,
				"items": [
					{
						"item_code": line.item,
						"qty": line.qty,
						"rate": line.rate,
						"schedule_date": event.schedule_date,
						"warehouse": self.ctx.named(ITEMS[line.item].warehouse)
						if ITEMS[line.item].is_stock_item
						else None,
						"project": project,
						"cost_center": cost_centre,
					}
					for line in event.lines
				],
			}
		)
		self.add_taxes(doc, "Purchase Taxes and Charges Template")
		return self.save(doc)

	def post_PurchaseReceipt(self, event: P.PurchaseReceipt) -> str:
		doc = make_purchase_receipt(self.names[event.order])
		doc.update(self.posting(event.day))
		received = heat_steps.set_receipt_heats(self.tally, self.heats, doc, event.key)
		name = self.save(doc, submit=False)
		heat_steps.mark_received(received, name)
		doc.submit()
		return name

	def post_PurchaseInvoice(self, event: P.PurchaseInvoice) -> str:
		source = self.names[event.source]
		if event.source == event.order:
			doc = invoice_from_order(source)
		else:
			doc = invoice_from_receipt(source)
		doc.update(self.posting(event.day))
		doc.bill_no = event.bill_no
		doc.bill_date = event.day
		self.fresh_terms(doc)
		return self.save(doc)

	def post_PaymentMade(self, event: P.PaymentMade) -> str:
		return self.payment("Purchase Invoice", event)

	# Projects

	def post_SiteTransfer(self, event: P.SiteTransfer) -> str:
		project = self.project(event.project)
		store = P.site_store(event.project)
		rows = []
		for code, qty in event.lines:
			home = self.ctx.named(ITEMS[code].warehouse)
			row = {"item_code": code, "qty": qty, "project": project}
			if event.kind == "send":
				row.update(s_warehouse=home, t_warehouse=self.ctx.named(store))
			else:
				row.update(
					s_warehouse=self.ctx.named(store) if store else home,
					cost_center=self.ctx.named("Construction"),
					# Used on the job, so a cost of the goods sold, not a stock adjustment.
					expense_account=self.cost_of_goods,
				)
			rows.append(row)
		doc = frappe.get_doc(
			{
				"doctype": "Stock Entry",
				"company": self.ctx.company,
				"stock_entry_type": "Material Transfer" if event.kind == "send" else "Material Issue",
				"project": project,
				"items": rows,
				**self.posting(event.day),
			}
		)
		return self.save(doc)

	def post_Timesheet(self, event: P.Timesheet) -> str:
		project = self.project(event.project)
		task = task_name(event.project, event.task)
		logs = []
		for day, hours in event.logs:
			start = datetime.combine(day, time(7, 0))
			logs.append(
				{
					"activity_type": event.activity,
					"from_time": start,
					"hours": hours,
					"to_time": start + timedelta(hours=hours),
					"project": project,
					"task": task,
					"is_billable": 0,
				}
			)
		doc = frappe.get_doc(
			{
				"doctype": "Timesheet",
				"company": self.ctx.company,
				"parent_project": project,
				"note": event.note,
				"time_logs": logs,
			}
		)
		return self.save(doc)

	# Running costs and tax

	def journal(
		self, day: date, title: str, reference: str, rows: list[dict], *, opening: bool = False
	) -> str:
		"""A journal whose rows the bank balances. Positive amounts are debits."""
		accounts = []
		balance = 0.0
		for row in rows:
			amount = round(row["amount"], 2)
			balance += amount
			accounts.append(
				{
					"account": row["account"],
					"cost_center": row.get("cost_center"),
					"debit_in_account_currency": max(amount, 0),
					"credit_in_account_currency": max(-amount, 0),
				}
			)
		balance = round(balance, 2)
		accounts.append(
			{
				"account": self.bank,
				"debit_in_account_currency": max(-balance, 0),
				"credit_in_account_currency": max(balance, 0),
			}
		)
		doc = frappe.get_doc(
			{
				"doctype": "Journal Entry",
				"company": self.ctx.company,
				"voucher_type": "Opening Entry" if opening else "Bank Entry",
				"is_opening": "Yes" if opening else "No",
				"posting_date": day,
				"cheque_no": reference,
				"cheque_date": day,
				"title": title,
				"user_remark": title,
				"accounts": accounts,
			}
		)
		return self.save(doc)

	def post_Journal(self, event: P.Journal) -> str:
		rows = [
			{
				"account": self.account(account),
				"cost_center": self.ctx.named(centre) if centre else None,
				"amount": amount,
			}
			for account, centre, amount in event.lines
		]
		return self.journal(event.day, event.title, event.reference, rows, opening=event.opening)

	def post_GstReturn(self, event: P.GstReturn) -> str:
		"""Clear the GST owed and claimable at the period end, as the ledger has it, to the bank."""
		rows = []
		for account_name in (company_data.GST_SALES_ACCOUNT, company_data.GST_PURCHASE_ACCOUNT):
			account = self.account(account_name)
			# Debit balance positive: clearing it is a credit of the same amount.
			balance = get_balance_on(account=account, date=event.period_end, company=self.ctx.company)
			if balance:
				rows.append({"account": account, "amount": -balance})
		period = f"{event.period_end - timedelta(days=45):%B} to {event.period_end:%B %Y}"
		return self.journal(event.day, f"GST return, {period}", f"GST-{event.period_end:%Y-%m}", rows)
