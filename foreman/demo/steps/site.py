"""The site around the panel: the company's wordmark, a letter head, and a home workspace that
opens on the figures the demo is about.

Everything here is a record in the site database, so it is in the snapshot `foreman-reset`
restores and a fresh seed creates it again. The wordmark ships with the app as a static asset.
"""

import json

import frappe

from foreman.agent.actions import CREATABLE
from foreman.demo.context import SeedContext
from foreman.demo.data import company as company_data
from foreman.demo.data.users import USERS
from foreman.demo.records import ensure, update_doc, update_single
from foreman.demo.runner import Tally
from foreman.settings import SETTINGS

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


def allow_foreman_writes(ctx: SeedContext, tally: Tally) -> None:
	"""Let Foreman propose every record type it can draft on the demo site. Migrate never turns
	writes on, so a site that is not the demo keeps them off until an administrator allows them."""
	doc = frappe.get_single(SETTINGS)
	rows = {row.document_type: row for row in doc.allowed_doctypes}
	changed = 0
	for doctype in sorted(CREATABLE):
		if doctype in rows:
			if not rows[doctype].allow_create:
				rows[doctype].allow_create = 1
				changed += 1
		else:
			doc.append("allowed_doctypes", {"document_type": doctype, "allow_create": 1})
			changed += 1
	if changed:
		doc.flags.ignore_permissions = True
		doc.save()
		tally.update(SETTINGS, changed)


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
			# read its document type. The currency is cleared because a new card takes the
			# user's default currency, and the widget then shows a count as money.
			{
				"type": "Custom",
				"method": f"{CARDS_MODULE}.items_below_reorder",
				"document_type": "Bin",
				"currency": "",
				"color": "Yellow",
			},
		),
		(
			"Projects at risk",
			{
				"type": "Custom",
				"method": f"{CARDS_MODULE}.projects_at_risk",
				"document_type": "Project",
				"currency": "",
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
	# Sign-in lands on the default workspace, but the answer is cached per user.
	frappe.cache.delete_key("home_page")


def has_home_workspace() -> bool:
	"""Whether the apps screen offers the Tasman Ridge tile: only on a seeded demo site."""
	return bool(frappe.db.exists("Workspace", WORKSPACE)) and frappe.has_permission(
		"Workspace", doc=WORKSPACE
	)


# Links a fabrication business opens every day: (label, link type, target). The desk drops any
# a user cannot read.
DAILY_LINKS = [
	("Projects", "DocType", "Project"),
	("Quotations", "DocType", "Quotation"),
	("Sales orders", "DocType", "Sales Order"),
	("Work orders", "DocType", "Work Order"),
	("Purchase orders", "DocType", "Purchase Order"),
	("Stock balance", "Report", "Stock Balance"),
	("Items", "DocType", "Item"),
]
# The assistant's own records, shown to System Managers only: (label, doctype).
ASSISTANT_RECORDS_LABEL = "Assistant records"
ASSISTANT_RECORDS = [
	("Chat sessions", "Foreman Chat Session"),
	("Chat turns", "Foreman Chat Turn"),
	("Chat messages", "Foreman Chat Message"),
	("Actions", "Foreman Action"),
	("Tool log", "Foreman Tool Log"),
	("Assistant settings", "Foreman Settings"),
]


def sidebar_rows(base: list[dict], *, with_records: bool) -> list[dict]:
	"""The whole arrangement for the Foreman module's sidebar, as the desk's editor saves one."""
	keys = {(item.get("link_type"), item.get("link_to")): item["key"] for item in base}
	rows = [{"key": keys[("Workspace", WORKSPACE)], "label": "Home", "hidden": 0, "child": 0}]
	rows += [
		{"added": 1, "type": "Link", "label": label, "link_type": kind, "link_to": target}
		for label, kind, target in DAILY_LINKS
	]
	records = [
		(label, keys[("DocType", doctype)])
		for label, doctype in ASSISTANT_RECORDS
		if ("DocType", doctype) in keys
	]
	if with_records:
		rows.append(
			{
				"added": 1,
				"type": "Section Break",
				"label": ASSISTANT_RECORDS_LABEL,
				"collapsible": 1,
				"keep_closed": 1,
			}
		)
	rows += [
		{"key": key, "label": label, "hidden": 0 if with_records else 1, "child": 1 if with_records else 0}
		for label, key in records
	]
	return rows


def shown_as(items: list[dict]) -> list[tuple]:
	"""What a stored arrangement says, in a form two arrangements can be compared by."""
	from frappe.desk.doctype.sidebar.sidebar import item_key

	return [
		(item_key(item), item.get("label") or "", int(item.get("hidden") or 0), int(item.get("child") or 0))
		for item in items
	]


def arrange_sidebar(ctx: SeedContext, tally: Tally) -> None:
	"""Put the home workspace and the daily links in the sidebar, and the assistant's records
	only in front of System Managers.

	A site arranges a module's sidebar through a `Custom Sidebar` layer: the site's layer for
	everyone, a user's own on top. The desk drops any link a user cannot read, so the daily links
	need no roles of their own. The assistant's records are readable by every Foreman User (each
	sees only their own), so the site's layer hides them and each System Manager's layer brings
	them back under a section of their own.
	"""
	from frappe.desk.doctype.custom_sidebar.address import SidebarAddress
	from frappe.desk.doctype.custom_sidebar.arrangement import arranged_by, as_sent
	from frappe.desk.doctype.custom_sidebar.custom_sidebar import arrangement_of, write_layer
	from frappe.desk.doctype.sidebar.sidebar import item_key

	address = SidebarAddress.of(module=MODULE)
	base = arrangement_of(address, None, include_own=False)
	managers = [
		user
		for user in ["Administrator", *(user.email for user in USERS)]
		if frappe.db.exists("User", user) and "System Manager" in frappe.get_roles(user)
	]
	for user in [None, *managers]:
		rows = sidebar_rows(base, with_records=bool(user))
		below = arrangement_of(address, user, include_own=False)
		below_hidden = {item_key(item): bool(item.get("hidden")) for item in below}
		wanted, hidden = arranged_by(below, below_hidden, [as_sent(row) for row in rows])
		wanted = [{**item, "hidden": int(hidden.get(item_key(item), 0))} for item in wanted]
		current = address.layer(user)
		label = APP_NAME if user is None else None
		if (
			current is not None
			and shown_as(arrangement_of(address, user)) == shown_as(wanted)
			and (label is None or current.label == label)
		):
			continue
		write_layer(address, user, rows, label=label)
		if current is None:
			tally.create("Custom Sidebar")
		else:
			tally.update("Custom Sidebar")
