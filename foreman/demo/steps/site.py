"""The site around the panel: the company's wordmark, a letter head, and a home workspace that
opens on the figures the demo is about.

Everything here is a record in the site database, so it is in the snapshot `foreman-reset`
restores and a fresh seed creates it again. The wordmark ships with the app as a static asset.
"""

import json
from pathlib import Path
from typing import Any

import frappe

from foreman.access import FOREMAN_USER_ROLE as FOREMAN_ROLE
from foreman.access import can_use_foreman
from foreman.agent.actions import CREATABLE, UPDATABLE
from foreman.demo.context import SeedContext
from foreman.demo.data import company as company_data
from foreman.demo.data.users import USERS
from foreman.demo.records import ensure, update_doc, update_single
from foreman.demo.runner import Tally
from foreman.settings import SETTINGS

LOGO = "/assets/foreman/images/tasman-ridge-wordmark.svg"
# The mark alone, square, for the splash screen, the company logo and the home tile.
MARK = "/assets/foreman/images/tasman-ridge-mark.svg"
# The browser tab shows Foreman's mark, as on any site with the app (`website_context` in hooks.py).
FAVICON = "/assets/foreman/images/foreman-mark.svg"
APP_NAME = "Tasman Ridge"
WORKSPACE = "Tasman Ridge"
MODULE = "Foreman"
LETTER_HEAD = "Tasman Ridge Structures"
# The letter heads ERPNext's installer creates (erpnext/setup/install.py).
ERPNEXT_LETTER_HEADS = ["Company Letterhead", "Company Letterhead - Grey"]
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
	"""Let Foreman propose every record type it can draft on the demo site, and changes to the drafts
	it prepared of the types it may change. Migrate never turns writes on, so a site that is not the
	demo keeps them off until an administrator allows them."""
	doc = frappe.get_single(SETTINGS)
	rows = {row.document_type: row for row in doc.allowed_doctypes}
	changed = 0
	for doctype in sorted(CREATABLE):
		wanted = {"allow_create": 1, **({"allow_update": 1} if doctype in UPDATABLE else {})}
		if doctype in rows:
			for flag, value in wanted.items():
				if not rows[doctype].get(flag):
					rows[doctype].set(flag, value)
					changed += 1
		else:
			doc.append("allowed_doctypes", {"document_type": doctype, **wanted})
			changed += 1
	if changed:
		doc.flags.ignore_permissions = True
		doc.save()
		tally.update(SETTINGS, changed)


def allow_mcp_clients(ctx: SeedContext, tally: Tally) -> None:
	"""Let MCP clients call Foreman's read tools on the demo site. Migrate leaves this off. No API key
	is created here: keys are secrets, so an administrator generates one per user in Desk.

	Frappe's own MCP server (`/api/v2/mcp`, on by default in Frappe 16) is turned off: it offers
	every system user generic create, update, delete and method tools that bypass Foreman's
	allowlists, sign-off and audit log (docs/adr/0011-read-tools-as-an-mcp-server.md)."""
	doc = frappe.get_single(SETTINGS)
	if not doc.mcp_enabled:
		doc.mcp_enabled = 1
		doc.flags.ignore_permissions = True
		doc.save()
		tally.update(SETTINGS)
	update_single(tally, "System Settings", {"enable_mcp": 0})


def set_branding(ctx: SeedContext, tally: Tally) -> None:
	update_single(tally, "Navbar Settings", {"app_logo": LOGO})
	update_single(
		tally,
		"Website Settings",
		{"app_name": APP_NAME, "app_logo": LOGO, "splash_image": MARK, "favicon": FAVICON},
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
	# ERPNext's print view asks for the company's phone and logo before printing its own formats,
	# and refuses users who cannot edit the company, so both are filled in.
	update_doc(
		tally,
		"Company",
		ctx.company,
		{"default_letter_head": LETTER_HEAD, "company_logo": MARK, "phone_no": company_data.PHONE},
	)
	move_to_letter_head(tally)


def move_to_letter_head(tally: Tally) -> None:
	"""Put the documents ERPNext stamped with its own default letter head on Tasman Ridge's.

	ERPNext's installer makes one of its letter heads the default, and the history is posted before
	this step, so every seeded transaction carries it and prints with ERPNext's grey header.
	"""
	doctypes = frappe.get_all(
		"DocField",
		filters={"fieldname": "letter_head", "fieldtype": "Link", "options": "Letter Head"},
		pluck="parent",
	)
	for doctype in sorted(set(doctypes)):
		meta = frappe.get_meta(doctype)
		if meta.issingle or meta.istable or meta.is_virtual:
			continue
		filters = {"letter_head": ["in", ERPNEXT_LETTER_HEADS]}
		count = frappe.db.count(doctype, filters)
		if count:
			# Submitted documents cannot be saved again; the letter head only affects printing.
			frappe.db.set_value(doctype, filters, "letter_head", LETTER_HEAD, update_modified=False)
			tally.update(doctype, count)


# Number card colours: Espresso's ink tokens, which follow the theme. Step 9 reads at 7:1 or more
# on the card in light and dark; the CSS colour names the widget would otherwise get ("Yellow" is
# #ffff00) are unreadable on white.
INK = {
	"blue": "var(--ink-blue-9)",
	"amber": "var(--ink-amber-9)",
	"orange": "var(--ink-orange-9)",
	"red": "var(--ink-red-9)",
}


# Number cards: (label, values). Document counts where a filter can say it, a method where not.
# Desk shows a card only to a user who can read its record type, so each role sees its own set:
# the supervisor work orders, purchase orders and reorder levels; the purchasing officer the same;
# the project manager also projects and tasks; the managing director everything.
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
				"color": INK["blue"],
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
				"color": INK["amber"],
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
				"color": INK["orange"],
			},
		),
		(
			"Overdue purchase orders",
			{
				"type": "Custom",
				"method": f"{CARDS_MODULE}.overdue_purchase_orders",
				"document_type": "Purchase Order",
				"currency": "",
				"color": INK["red"],
			},
		),
		(
			"Projects at risk",
			{
				"type": "Custom",
				"method": f"{CARDS_MODULE}.projects_at_risk",
				"document_type": "Project",
				"currency": "",
				"color": INK["red"],
			},
		),
		(
			"Open tasks overdue",
			{
				"type": "Custom",
				"method": f"{CARDS_MODULE}.overdue_tasks",
				"document_type": "Task",
				"currency": "",
				"color": INK["orange"],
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
				"color": INK["red"],
			},
		),
	]


# Charts, each from one record type, so every role has at least the first two to read.
def charts(ctx: SeedContext) -> list[tuple[str, dict]]:
	return [
		(
			"Work orders by status",
			{
				"chart_type": "Group By",
				"document_type": "Work Order",
				"group_by_type": "Count",
				"group_by_based_on": "status",
				"filters_json": json.dumps(
					[["Work Order", "docstatus", "=", 1], ["Work Order", "company", "=", ctx.company]]
				),
				"type": "Bar",
				"currency": "",
			},
		),
		(
			"Purchase orders by week",
			{
				"chart_type": "Count",
				"document_type": "Purchase Order",
				"based_on": "transaction_date",
				"timeseries": 1,
				"timespan": "Last Quarter",
				"time_interval": "Weekly",
				"filters_json": json.dumps(
					[["Purchase Order", "docstatus", "=", 1], ["Purchase Order", "company", "=", ctx.company]]
				),
				"type": "Bar",
				"currency": "",
			},
		),
		(
			"Open tasks by project",
			{
				"chart_type": "Group By",
				"document_type": "Task",
				"group_by_type": "Count",
				"group_by_based_on": "project",
				"filters_json": json.dumps(
					[
						["Task", "status", "in", ["Open", "Working", "Pending Review", "Overdue"]],
						["Task", "company", "=", ctx.company],
					]
				),
				"type": "Bar",
				"currency": "",
			},
		),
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


ASK_BLOCK = "Ask Foreman"
BLOCKS = Path(__file__).resolve().parent.parent / "blocks"


def ask_block_values() -> dict:
	"""The "Ask Foreman" block: the user's starter prompts and a button that opens the panel. A
	Custom HTML Block is a workspace feature of Frappe 16; it runs in its own shadow root and shows
	only to the roles listed, here Foreman User."""
	return {
		"name": ASK_BLOCK,
		"html": (BLOCKS / "ask_foreman.html").read_text(encoding="utf-8"),
		"style": (BLOCKS / "ask_foreman.css").read_text(encoding="utf-8"),
		"script": (BLOCKS / "ask_foreman.js").read_text(encoding="utf-8"),
		"private": 0,
	}


def ensure_ask_block(tally: Tally) -> str:
	values = ask_block_values()
	if not frappe.db.exists("Custom HTML Block", ASK_BLOCK):
		doc = frappe.get_doc({"doctype": "Custom HTML Block", **values, "roles": [{"role": FOREMAN_ROLE}]})
		doc.insert()
		tally.create("Custom HTML Block")
		return doc.name
	doc = frappe.get_doc("Custom HTML Block", ASK_BLOCK)
	changed = any(not same(doc.get(key), value) for key, value in values.items() if key != "name")
	changed |= [row.role for row in doc.roles] != [FOREMAN_ROLE]
	if changed:
		doc.update({key: value for key, value in values.items() if key != "name"})
		doc.set("roles", [{"role": FOREMAN_ROLE}])
		doc.save()
		tally.update("Custom HTML Block")
	return doc.name


def shortcuts() -> list[tuple[str, str, str, str | None]]:
	"""The workspace's shortcuts: the sidebar's daily links, so both lead to the same places."""
	return [
		(label, kind, target, "List" if kind == "DocType" else None) for label, kind, target in DAILY_LINKS
	]


def workspace_content(cards: list[str], chart_names: list[str], block: str) -> list[dict]:
	content = [{"id": "head", "type": "header", "data": {"text": f"<b>{APP_NAME}</b>", "col": 12}}]
	content += [
		{"id": f"card{index}", "type": "number_card", "data": {"number_card_name": card, "col": 3}}
		for index, card in enumerate(cards)
	]
	content.append({"id": "ask", "type": "custom_block", "data": {"custom_block_name": block, "col": 12}})
	content += [
		{"id": f"chart{index}", "type": "chart", "data": {"chart_name": chart, "col": 6}}
		for index, chart in enumerate(chart_names)
	]
	content.append({"id": "shorthead", "type": "header", "data": {"text": "<b>Go to</b>", "col": 12}})
	content += [
		{"id": f"short{index}", "type": "shortcut", "data": {"shortcut_name": label, "col": 3}}
		for index, (label, *_rest) in enumerate(shortcuts())
	]
	return content


def workspace_values(cards: list[str], chart_names: list[str], block: str) -> dict:
	return {
		"label": WORKSPACE,
		"title": WORKSPACE,
		"module": MODULE,
		"type": "Workspace",
		"public": 1,
		"icon": "home",
		"sequence_id": 0,
		"content": json.dumps(workspace_content(cards, chart_names, block)),
		"number_cards": [{"number_card_name": card, "label": card} for card in cards],
		"charts": [{"chart_name": chart, "label": chart} for chart in chart_names],
		"custom_blocks": [{"custom_block_name": block, "label": block}],
		"shortcuts": [
			{"label": label, "type": kind, "link_to": target, **({"doc_view": view} if view else {})}
			for label, kind, target, view in shortcuts()
		],
	}


# The child rows a workspace keeps, and the fields that say what each row is.
WORKSPACE_TABLES = {
	"number_cards": ("number_card_name", "label"),
	"charts": ("chart_name", "label"),
	"custom_blocks": ("custom_block_name", "label"),
	"shortcuts": ("label", "type", "link_to", "doc_view"),
}


def same(stored: Any, wanted: Any) -> bool:
	"""Whether a stored field already holds a value, as the database gives it back: numbers as
	floats or text, JSON re-encoded with its own escaping."""
	if isinstance(wanted, int | float):
		return float(stored or 0) == float(wanted)
	if isinstance(wanted, str) and wanted.startswith("["):
		try:
			return json.loads(stored or "null") == json.loads(wanted)
		except ValueError:
			return False
	return str(stored or "") == str(wanted or "")


def workspace_differs(doc, values: dict) -> bool:
	if any(not same(doc.get(key), values[key]) for key in values if key not in WORKSPACE_TABLES):
		return True
	for table, keys in WORKSPACE_TABLES.items():
		have = [tuple(row.get(key) or "" for key in keys) for row in doc.get(table)]
		want = [tuple(row.get(key) or "" for key in keys) for row in values[table]]
		if have != want:
			return True
	return False


def ensure_definition(tally: Tally, doctype: str, match: str | dict, values: dict) -> str:
	"""Create a card or chart, or bring one from an earlier seed up to the current definition."""
	name = ensure(tally, doctype, match, values)
	update_doc(tally, doctype, name, {key: value for key, value in values.items() if key != "chart_name"})
	return name


def create_home_workspace(ctx: SeedContext, tally: Tally) -> None:
	cards = [
		ensure_definition(
			tally,
			"Number Card",
			{"label": label},
			{"label": label, "is_public": 1, "module": MODULE, **values},
		)
		for label, values in number_cards(ctx)
	]
	chart_names = [
		ensure_definition(
			tally, "Dashboard Chart", name, {"chart_name": name, "is_public": 1, "module": MODULE, **values}
		)
		for name, values in charts(ctx)
	]
	block = ensure_ask_block(tally)
	values = workspace_values(cards, chart_names, block)
	if not frappe.db.exists("Workspace", WORKSPACE):
		frappe.get_doc({"doctype": "Workspace", **values}).insert()
		tally.create("Workspace")
	else:
		doc = frappe.get_doc("Workspace", WORKSPACE)
		if workspace_differs(doc, values):
			doc.update(values)
			doc.save()
			tally.update("Workspace")
	for user in ["Administrator", *(user.email for user in USERS)]:
		if frappe.db.exists("User", user):
			update_doc(tally, "User", user, {"default_workspace": WORKSPACE})
	# Sign-in lands on the default workspace, but the answer is cached per user.
	frappe.cache.delete_key("home_page")


def has_home_workspace() -> bool:
	"""Whether the apps screen offers the Foreman tile: to users who may use Foreman, on a seeded
	demo site whose home workspace they can open."""
	return (
		can_use_foreman()
		and bool(frappe.db.exists("Workspace", WORKSPACE))
		and frappe.has_permission("Workspace", doc=WORKSPACE)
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
# The assistant's own records and its usage dashboard, shown to System Managers only: (label, link
# type, target). The dashboard is a workspace of the Foreman module (foreman/demo/steps/usage.py),
# so the module's sidebar lists it unless a layer hides it.
ASSISTANT_RECORDS_LABEL = "Assistant records"
USAGE_WORKSPACE = "Foreman usage"
ASSISTANT_RECORDS = [
	("Usage dashboard", "Workspace", USAGE_WORKSPACE),
	("Chat sessions", "DocType", "Foreman Chat Session"),
	("Chat turns", "DocType", "Foreman Chat Turn"),
	("Chat messages", "DocType", "Foreman Chat Message"),
	("Actions", "DocType", "Foreman Action"),
	("Tool log", "DocType", "Foreman Tool Log"),
	("Assistant settings", "DocType", "Foreman Settings"),
]


# Foreman's full page (foreman/foreman/page/foreman), every past conversation of the user's. The
# sidebar band's "Foreman" row (Ctrl+J) still opens the drawer.
CONVERSATIONS = ("Conversations", "Page", "foreman")


def sidebar_rows(base: list[dict], *, with_records: bool) -> list[dict]:
	"""The whole arrangement for the Foreman module's sidebar, as the desk's editor saves one."""
	keys = {(item.get("link_type"), item.get("link_to")): item["key"] for item in base}
	rows = [{"key": keys[("Workspace", WORKSPACE)], "label": "Home", "hidden": 0, "child": 0}]
	label, kind, target = CONVERSATIONS
	# The module's own sidebar lists the page once the app ships it; a row is added otherwise.
	if (kind, target) in keys:
		rows.append({"key": keys[(kind, target)], "label": label, "hidden": 0, "child": 0})
	else:
		rows.append({"added": 1, "type": "Link", "label": label, "link_type": kind, "link_to": target})
	rows += [
		{"added": 1, "type": "Link", "label": label, "link_type": kind, "link_to": target}
		for label, kind, target in DAILY_LINKS
	]
	records = [
		(label, keys[(kind, target)]) for label, kind, target in ASSISTANT_RECORDS if (kind, target) in keys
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
	"""Put the home workspace and the daily links in the sidebar, and the assistant's records and
	usage dashboard only in front of System Managers.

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
