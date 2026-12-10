"""get_overdue_receivables: unpaid sales invoices past due, grouped by customer.

An invoice is overdue by the days from its `due_date` to today in the site's time zone; a payment
schedule's separate instalment dates are not considered. Credit notes (returns) are left out.
Invoices are grouped by customer ID and shown by customer name.

Built from Sales Invoice, which the user must be able to read; anyone who cannot is refused, exactly
as the generic tools refuse them.
"""

from datetime import timedelta
from typing import Any

import frappe
from frappe import _

from foreman.agent.tooling import ToolContext, ToolResult, Trace
from foreman.tools import domain
from foreman.tools.base import count, doc_ref, expected_failures, find_record, require, site_today, unreadable
from foreman.tools.inputs import OverdueReceivablesInput
from foreman.tools.shaping import list_route, render_condition

INVOICE_LIMIT = 500
NAMES_PER_CUSTOMER = 3


def get_overdue_receivables(tool_input: OverdueReceivablesInput, ctx: ToolContext) -> ToolResult:
	today = site_today(ctx.now)
	# More than N days past due means due before today less N days.
	cutoff = today - timedelta(days=tool_input.more_than_days)
	filters: list[list[Any]] = [
		["docstatus", "=", 1],
		["is_return", "=", 0],
		["outstanding_amount", ">", 0],
		["due_date", "<", cutoff.isoformat()],
	]
	conditions = [
		render_condition(_("Outstanding Amount"), ">", 0),
		render_condition(_("Due Date"), "<", cutoff.isoformat()),
	]
	route: list[tuple[str, str, Any]] = [
		("docstatus", "=", 1),
		("outstanding_amount", ">", 0),
		("due_date", "<", cutoff.isoformat()),
	]
	with expected_failures(_("sales invoices")):
		require("Sales Invoice")
		if tool_input.customer:
			require("Customer")
			customer = find_record("Customer", tool_input.customer.strip())["name"]
			filters.append(["customer", "=", customer])
			conditions.append(render_condition(_("Customer"), "=", customer))
			route.append(("customer", "=", customer))
		rows = frappe.get_list(
			"Sales Invoice",
			filters=filters,
			fields=["name", "customer", "customer_name", "due_date", "outstanding_amount", "currency"],
			order_by="due_date asc",
			limit=INVOICE_LIMIT,
		)
		total = count("Sales Invoice", filters) if len(rows) == INVOICE_LIMIT else len(rows)

	invoices = [
		domain.Invoice(
			name=row["name"],
			customer=row["customer"],
			customer_name=row["customer_name"] or row["customer"],
			due_date=domain.as_date(row["due_date"]),
			outstanding=float(row["outstanding_amount"] or 0),
			currency=row["currency"] or ctx.user.currency,
		)
		for row in rows
	]
	grouped = domain.overdue_by_customer(invoices, today, tool_input.more_than_days)
	currencies = grouped["currencies"]
	currency = currencies[0] if len(currencies) == 1 else ctx.user.currency
	beyond = f"more than {domain.show_days(tool_input.more_than_days)} " if tool_input.more_than_days else ""
	content: dict[str, Any] = {}
	facts: list[str] = []
	if grouped["invoice_count"]:
		oldest, days = grouped["oldest"]
		facts.append(
			f"{domain.plural(grouped['invoice_count'], 'invoice')} {beyond}overdue, "
			f"{domain.show_money(grouped['total'], currency)} in total, from "
			f"{domain.plural(len(grouped['customers']), 'customer')}."
		)
		facts.append(
			f"Oldest: {oldest.name} to {oldest.customer_name}, {domain.show_money(oldest.outstanding, oldest.currency)}, "
			f"due {domain.show_date(oldest.due_date, today)}, {domain.show_days(days)} overdue."
		)
		largest = grouped["customers"][0]
		facts.append(
			f"Largest: {largest['name']} owes {domain.show_money(largest['total'], currency)} on "
			f"{domain.plural(len(largest['invoices']), 'invoice')}."
		)
		content["display"] = domain.display(
			["Customer", "Overdue", "Oldest", "Invoices"],
			[
				[
					group["name"],
					domain.show_money(group["total"], currency),
					domain.show_days(group["oldest_days_overdue"]),
					str(len(group["invoices"])),
				]
				for group in grouped["customers"]
			],
		)
	else:
		facts.append(f"No unpaid invoice is {beyond}overdue.")
	if len(currencies) > 1:
		facts.append(
			"The invoices are in more than one currency ("
			+ ", ".join(currencies)
			+ "), so the totals mix currencies; quote amounts per invoice."
		)
	if total > len(rows):
		facts.append(
			f"Only the {len(rows)} oldest of {total} overdue invoices were added up; the totals cover those only."
		)
	content["key_facts"] = facts
	# `overdue` is what a reminder to the customer quotes: their invoices with amounts and days, so a
	# drafted reminder names real figures instead of a placeholder.
	content["customers"] = [
		{
			"customer": group["customer"],
			"name": group["name"],
			"invoices": [invoice.name for invoice, _days in group["invoices"][:NAMES_PER_CUSTOMER]],
			**(
				{"more_invoices": len(group["invoices"]) - NAMES_PER_CUSTOMER}
				if len(group["invoices"]) > NAMES_PER_CUSTOMER
				else {}
			),
			"overdue": domain.owed_sentence(
				group["invoices"], group["total"], currency, today, NAMES_PER_CUSTOMER
			),
		}
		for group in grouped["customers"][: domain.DISPLAY_ROWS]
	]
	# The customers the answer is about, largest debt first; their invoices when Customer is closed.
	if unreadable("Customer") is None:
		refs = [
			doc_ref("Customer", {"name": group["customer"], "customer_name": group["name"]})
			for group in grouped["customers"]
		]
	else:
		refs = [
			doc_ref("Sales Invoice", {"name": invoice.name, "status": "Overdue", "docstatus": 1})
			for group in grouped["customers"]
			for invoice, _days in group["invoices"][:1]
		]
	return ToolResult(
		content=content,
		summary=_("Found {0} overdue from {1}").format(
			domain.plural(grouped["invoice_count"], "invoice"),
			domain.plural(len(grouped["customers"]), "customer"),
		),
		trace=Trace(
			doctype="Sales Invoice",
			report=None,
			filters=tuple(conditions),
			row_count=len(rows),
			total_count=total,
			list_route=list_route("Sales Invoice", route),
		),
		refs=tuple(refs[: domain.MAX_REFS]),
	)
