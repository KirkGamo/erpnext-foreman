"""The site around the panel: the company's wordmark, a letter head, and a home workspace that
opens on the figures the demo is about.

Everything here is a record in the site database, so it is in the snapshot `foreman-reset`
restores and a fresh seed creates it again. The wordmark ships with the app as a static asset.
"""

import json

import frappe

from foreman.demo.context import SeedContext
from foreman.demo.data import company as company_data
from foreman.demo.data.users import USERS
from foreman.demo.records import ensure, update_doc, update_single
from foreman.demo.runner import Tally

LOGO = "/assets/foreman/images/tasman-ridge-wordmark.svg"
# The mark alone, square, for the favicon and the splash screen.
MARK = "/assets/foreman/images/tasman-ridge-mark.svg"
APP_NAME = "Tasman Ridge"
WORKSPACE = "Tasman Ridge"
MODULE = "Foreman"
LETTER_HEAD = "Tasman Ridge Structures"
MILL_SCALE = "#27313B"
CARDS_MODULE = "foreman.demo.cards"


def letter_head_html() -> str:
	address = company_data.COMPANY_ADDRESS
	return (
		'<div style="display:flex;justify-content:space-between;align-items:center;'
		f'border-bottom:3px solid {MILL_SCALE};padding-bottom:8px">'
		f'<img src="{LOGO}" alt="{company_data.COMPANY}" style="height:44px">'
		'<div style="text-align:right;font-size:11px;line-height:1.4">'
		f"{company_data.COMPANY}<br>{address['address_line1']}, {address['address_line2']}<br>"
		f"{address['city']} {address['pincode']}<br>{address['email_id']}"
		"</div></div>"
	)


def set_branding(ctx: SeedContext, tally: Tally) -> None:
	update_single(tally, "Navbar Settings", {"app_logo": LOGO})
	update_single(
		tally,
		"Website Settings",
		{"app_name": APP_NAME, "app_logo": LOGO, "splash_image": MARK, "favicon": MARK},
	)
	ensure(
		tally,
		"Letter Head",
		LETTER_HEAD,
		{
			"letter_head_name": LETTER_HEAD,
			"source": "HTML",
			"content": letter_head_html(),
			"is_default": 1,
		},
	)
	update_doc(tally, "Company", ctx.company, {"default_letter_head": LETTER_HEAD})


# Number cards: (label, values). Document counts where a filter can say it, a method where not.
def number_cards(ctx: SeedContext) -> list[tuple[str, dict]]:
	company = ["company", "=", ctx.company]
	return [
		(
			"Work orders to finish",
			{
				"type": "Document Type",
				"document_type": "Work Order",
				"function": "Count",
				"filters_json": json.dumps(
					[["Work Order", "status", "in", ["Not Started", "In Process"]], ["Work Order", *company]]
				),
				"color": "Blue",
			},
		),
		(
			"Purchase orders awaiting goods",
			{
				"type": "Document Type",
				"document_type": "Purchase Order",
				"function": "Count",
				"filters_json": json.dumps(
					[
						["Purchase Order", "status", "in", ["To Receive and Bill", "To Receive"]],
						["Purchase Order", *company],
					]
				),
				"color": "Orange",
			},
		),
		(
			"Overdue receivables",
			{
				"type": "Document Type",
				"document_type": "Sales Invoice",
				"function": "Sum",
				"aggregate_function_based_on": "outstanding_amount",
				"filters_json": json.dumps(
					[["Sales Invoice", "status", "=", "Overdue"], ["Sales Invoice", *company]]
				),
				"currency": company_data.CURRENCY,
				"color": "Red",
			},
		),
		(
			"Items below reorder level",
			# Frappe shows a custom card to a user who is not a System Manager only if they can
			# read its document type.
			{
				"type": "Custom",
				"method": f"{CARDS_MODULE}.items_below_reorder",
				"document_type": "Bin",
				"color": "Yellow",
			},
		),
		(
			"Projects at risk",
			{
				"type": "Custom",
				"method": f"{CARDS_MODULE}.projects_at_risk",
				"document_type": "Project",
				"color": "Red",
			},
		),
	]


def charts(ctx: SeedContext) -> list[tuple[str, dict]]:
	return [
		(
			"Overdue receivables by customer",
			{
				"chart_type": "Group By",
				"document_type": "Sales Invoice",
				"group_by_type": "Sum",
				"group_by_based_on": "customer",
				"aggregate_function_based_on": "outstanding_amount",
				"filters_json": json.dumps(
					[
						["Sales Invoice", "status", "=", "Overdue"],
						["Sales Invoice", "company", "=", ctx.company],
					]
				),
				"type": "Bar",
				"currency": company_data.CURRENCY,
			},
		),
		(
			"Monthly sales",
			{
				"chart_type": "Sum",
				"document_type": "Sales Invoice",
				"based_on": "posting_date",
				"value_based_on": "base_net_total",
				"timeseries": 1,
				"timespan": "Last Year",
				"time_interval": "Monthly",
				"filters_json": json.dumps(
					[["Sales Invoice", "docstatus", "=", 1], ["Sales Invoice", "company", "=", ctx.company]]
				),
				"type": "Bar",
				"currency": company_data.CURRENCY,
			},
		),
	]


SHORTCUTS = [
	("Projects", "DocType", "Project", "List"),
	("Work orders", "DocType", "Work Order", "List"),
	("Purchase orders", "DocType", "Purchase Order", "List"),
	("Sales invoices", "DocType", "Sales Invoice", "List"),
	("Stock balance", "Report", "Stock Balance", None),
	("Accounts receivable", "Report", "Accounts Receivable", None),
]


def create_home_workspace(ctx: SeedContext, tally: Tally) -> None:
	cards = []
	for label, values in number_cards(ctx):
		values = {"label": label, "is_public": 1, "module": MODULE, **values}
		card = ensure(tally, "Number Card", {"label": label}, values)
		# A card from an earlier seed takes the current definition.
		update_doc(tally, "Number Card", card, values)
		cards.append(card)
	chart_names = []
	for name, values in charts(ctx):
		chart_names.append(
			ensure(
				tally,
				"Dashboard Chart",
				name,
				{"chart_name": name, "is_public": 1, "module": MODULE, **values},
			)
		)
	content = [{"id": "head", "type": "header", "data": {"text": f"<b>{APP_NAME}</b>", "col": 12}}]
	content += [
		{"id": f"card{index}", "type": "number_card", "data": {"number_card_name": card, "col": 4}}
		for index, card in enumerate(cards)
	]
	content += [
		{"id": f"chart{index}", "type": "chart", "data": {"chart_name": chart, "col": 6}}
		for index, chart in enumerate(chart_names)
	]
	content += [
		{"id": f"short{index}", "type": "shortcut", "data": {"shortcut_name": label, "col": 4}}
		for index, (label, *_rest) in enumerate(SHORTCUTS)
	]
	ensure(
		tally,
		"Workspace",
		WORKSPACE,
		{
			"label": WORKSPACE,
			"title": WORKSPACE,
			"module": MODULE,
			"type": "Workspace",
			"public": 1,
			"icon": "home",
			"sequence_id": 0,
			"content": json.dumps(content),
			"number_cards": [{"number_card_name": card, "label": card} for card in cards],
			"charts": [{"chart_name": chart, "label": chart} for chart in chart_names],
			"shortcuts": [
				{"label": label, "type": kind, "link_to": target, **({"doc_view": view} if view else {})}
				for label, kind, target, view in SHORTCUTS
			],
		},
	)
	for user in ["Administrator", *(user.email for user in USERS)]:
		if frappe.db.exists("User", user):
			update_doc(tally, "User", user, {"default_workspace": WORKSPACE})
