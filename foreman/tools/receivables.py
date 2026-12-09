"""get_overdue_receivables: unpaid sales invoices past due, grouped by customer.

An invoice is overdue by the days from its `due_date` to today in the site's time zone; a payment
schedule's separate instalment dates are not considered. Credit notes (returns) are left out.
Built from Sales Invoice, which the user must be able to read; anyone who cannot is refused, exactly
as the generic tools refuse them.
"""

from datetime import timedelta
from typing import Any

import frappe
from frappe import _

from foreman.agent.tooling import MAX_ROWS, ToolContext, ToolResult, Trace
from foreman.tools import domain
from foreman.tools.base import doc_ref, expected_failures, find_record, require, site_today
from foreman.tools.inputs import OverdueReceivablesInput
from foreman.tools.shaping import list_route, render_condition


def get_overdue_receivables(tool_input: OverdueReceivablesInput, ctx: ToolContext) -> ToolResult:
	today = site_today(ctx.now)
	cutoff = today - timedelta(days=tool_input.min_days_overdue)
	filters: list[list[Any]] = [
		["docstatus", "=", 1],
		["is_return", "=", 0],
		["outstanding_amount", ">", 0],
		["due_date", "<=", cutoff.isoformat()],
	]
	conditions = [
		render_condition(_("Outstanding Amount"), ">", 0),
		render_condition(_("Due Date"), "<=", cutoff.isoformat()),
	]
	route: list[tuple[str, str, Any]] = [
		("docstatus", "=", 1),
		("outstanding_amount", ">", 0),
		("due_date", "<=", cutoff.isoformat()),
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
			fields=[
				"name",
				"customer",
				"customer_name",
				"due_date",
				"outstanding_amount",
				"currency",
				"status",
			],
			order_by="due_date asc",
			limit=2000,
		)

	invoices = [
		domain.Invoice(
			name=row["name"],
			customer=row["customer_name"] or row["customer"],
			due_date=domain.as_date(row["due_date"]),
			outstanding=float(row["outstanding_amount"] or 0),
			currency=row["currency"] or ctx.user.currency,
		)
		for row in rows
	]
	grouped = domain.overdue_by_customer(invoices, today, tool_input.min_days_overdue, MAX_ROWS)
	currencies = grouped.pop("currencies")
	content: dict[str, Any] = {
		"today": today.isoformat(),
		"min_days_overdue": tool_input.min_days_overdue,
		"currency": currencies[0] if currencies else ctx.user.currency,
		"customer_count": grouped["customer_count"],
		"invoice_count": grouped["invoice_count"],
		"total_overdue": grouped["total_overdue"],
		"oldest_days_overdue": grouped["oldest_days_overdue"],
		"customers": grouped["customers"],
	}
	if grouped["customers"]:
		currency = content.get("currency", ctx.user.currency)
		content["display"] = domain.display(
			["Customer", "Overdue", "Oldest", "Invoices"],
			[
				[
					group["customer"],
					domain.show_money(group["total_overdue"], currency),
					domain.show_days(group["oldest_days_overdue"]),
					_invoice_list(group),
				]
				for group in grouped["customers"]
			],
		)
	notes = []
	if len(currencies) > 1:
		content.pop("currency")
		notes.append(
			"Invoices are in more than one currency: each invoice shows its own, and the totals mix "
			"currencies, so quote amounts per invoice."
		)
	if grouped["invoices_listed"] < grouped["invoice_count"]:
		notes.append(
			f"Only {grouped['invoices_listed']} of {grouped['invoice_count']} invoices are listed; the "
			"totals cover them all."
		)
	if not rows:
		notes.append(f"No unpaid invoice is {tool_input.min_days_overdue} or more days past due.")
	if notes:
		content["note"] = " ".join(notes)
	ids = {row["customer_name"] or row["customer"]: row["customer"] for row in rows}
	listed = [invoice["invoice"] for group in grouped["customers"] for invoice in group["invoices"]]
	return ToolResult(
		content=content,
		summary=_("Found {0} invoices overdue {1}+ days from {2} customers").format(
			grouped["invoice_count"], tool_input.min_days_overdue, grouped["customer_count"]
		),
		trace=Trace(
			doctype="Sales Invoice",
			report=None,
			filters=tuple(conditions),
			row_count=len(listed),
			total_count=grouped["invoice_count"],
			list_route=list_route("Sales Invoice", route),
		),
		# The customers the answer is about, largest debt first.
		refs=tuple(
			doc_ref("Customer", {"name": ids[group["customer"]], "customer_name": group["customer"]})
			for group in grouped["customers"][: domain.MAX_REFS]
		),
	)


def _invoice_list(group: dict[str, Any]) -> str:
	names = [invoice["invoice"] for invoice in group["invoices"]]
	shown = ", ".join(names[:2])
	more = group["invoice_count"] - min(len(names), 2)
	return f"{shown} and {more} more" if more else shown
