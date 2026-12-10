"""The Foreman usage dashboard: a workspace of number cards and charts for System Managers.

The cards and charts call `foreman.usage`, which answers System Managers only. Each card's record
type is Foreman Chat Message, which only a System Manager may read, so Desk does not offer the cards
to anyone else either; each chart and the workspace list System Manager as their only role.
"""

import json

import frappe

from foreman import usage
from foreman.access import ADMIN_ROLE
from foreman.demo.context import SeedContext
from foreman.demo.runner import Tally
from foreman.demo.steps.site import INK, MODULE, USAGE_WORKSPACE, ensure_definition, same
from foreman.settings import prices

WORKSPACE = USAGE_WORKSPACE
# Read by System Managers only, so a card on it is offered to nobody else.
CARD_DOCTYPE = "Foreman Chat Message"
SETTINGS = "Foreman Settings"

# (group heading, [(card label, method, colour)]). The headings say what the cards count.
CARD_GROUPS = [
	(
		"Questions",
		[
			("Questions asked", usage.questions_asked, "blue"),
			("People using Foreman", usage.people_using_foreman, "blue"),
			("Median answer time (s)", usage.median_answer_time, "amber"),
			("Slowest answer time (s)", usage.slowest_answer_time, "amber"),
		],
	),
	(
		"Tool calls",
		[
			("Tool calls from the panel", usage.panel_tool_calls, "blue"),
			("Tool calls over MCP", usage.mcp_tool_calls, "blue"),
			("Refused: no permission", usage.permission_refusals, "red"),
			("Refused: not allowed in settings", usage.allowlist_refusals, "red"),
		],
	),
	(
		"Proposals",
		[
			("Proposals prepared", usage.proposals_prepared, "blue"),
			("Proposals signed off", usage.proposals_signed_off, "blue"),
			("Proposals discarded", usage.proposals_discarded, "orange"),
			("Proposals expired", usage.proposals_expired, "orange"),
		],
	),
	(
		"Model usage",
		[
			("Input tokens", usage.input_tokens, "blue"),
			("Output tokens", usage.output_tokens, "blue"),
			# Labelled with the price currency when the dashboard is made (`card_label`).
			("Estimated model cost", usage.estimated_cost, "amber"),
		],
	),
]

# (chart name, chart type, empty state message, custom options).
CHARTS = [
	(
		usage.QUESTIONS_CHART,
		"Bar",
		"No questions in the last 30 days.",
		{"barOptions": {"stacked": 1}},
	),
	(usage.TOOLS_CHART, "Bar", "No tool calls in the last 30 days.", {"barOptions": {"stacked": 1}}),
	(usage.TOKENS_CHART, "Line", "No tokens used by the model in the last 30 days.", {}),
	(usage.TOP_TOOLS_CHART, "Bar", "No tool calls in the last 30 days.", {}),
]

# (label, doctype): the records behind the figures, and where prices are set.
SHORTCUTS = [
	("Chat turns", "Foreman Chat Turn"),
	("Tool log", "Foreman Tool Log"),
	("Actions", "Foreman Action"),
	("Chat sessions", "Foreman Chat Session"),
	("Foreman settings", SETTINGS),
]

NOTE = (
	"Today and the 29 days before it, for every card and chart, refreshed at most once a minute. A "
	"question asked again with Retry counts once. People counts everyone who asked in the panel or "
	"called a tool over MCP. Answer times run from sending a question to the end of its answer, queue "
	"time included, over completed answers only (the median over the latest 5,000); an answer that "
	"failed or was closed as stuck is left out. Proposals count new drafts and changes to drafts alike; "
	"signed off includes "
	"proposals whose write then failed, and expired includes pending proposals past their expiry. "
	"Tokens and cost count the model's answers only: replayed and scripted answers call no model and "
	"cost nothing, and an answer from before this was recorded whose conversation names no provider "
	"counts as unknown. Costs are estimates to six decimal places, worked out when each answer "
	"finished from the prices in Foreman settings at the time; answers priced in another currency "
	"are left out. The provider's invoice is the record of what was charged."
)


def method_path(method) -> str:
	return f"{method.__module__}.{method.__name__}"


def card_label(label: str, method) -> str:
	if method_path(method) == usage.COST_CARD_METHOD:
		return usage.cost_card_label(prices().currency)
	return label


def card_values(label: str, method, colour: str) -> dict:
	path = method_path(method)
	return {
		"label": label,
		"is_public": 1,
		"module": MODULE,
		"type": "Custom",
		"method": path,
		"document_type": CARD_DOCTYPE,
		# A new card takes the user's default currency, and the widget then shows a count as money.
		# The cost card names its currency in its label instead: the widget formats a currency card
		# to two decimals, which would show a total under half a cent as nothing.
		"currency": "",
		"show_percentage_stats": 0,
		"color": INK[colour],
	}


def chart_values(name: str, kind: str, empty: str, options: dict) -> dict:
	return {
		"chart_name": name,
		"is_public": 1,
		"module": MODULE,
		"chart_type": "Custom",
		"source": usage.SOURCE,
		"type": kind,
		"timeseries": 0,
		# Mandatory on Dashboard Chart; these charts take no filters.
		"filters_json": "[]",
		"currency": "",
		"empty_state_message": empty,
		"custom_options": json.dumps(options) if options else "",
	}


def ensure_roles(tally: Tally, doctype: str, name: str, roles: list[str]) -> None:
	doc = frappe.get_doc(doctype, name)
	if [row.role for row in doc.roles] != roles:
		doc.set("roles", [{"role": role} for role in roles])
		doc.save()
		tally.update(doctype)


# A card as the workspace shows it: (Number Card name, label).
Card = tuple[str, str]


def workspace_content(groups: list[tuple[str, list[Card]]], charts: list[str]) -> list[dict]:
	content = [
		{"id": "head", "type": "header", "data": {"text": f"<b>{WORKSPACE}</b>", "col": 12}},
		{"id": "note", "type": "paragraph", "data": {"text": NOTE, "col": 12}},
	]
	for number, (heading, cards) in enumerate(groups):
		content.append({"id": f"group{number}", "type": "header", "data": {"text": heading, "col": 12}})
		content += [
			{
				"id": f"card{number}_{index}",
				"type": "number_card",
				"data": {"number_card_name": card, "col": 3},
			}
			for index, (card, _label) in enumerate(cards)
		]
	content += [
		{"id": f"chart{index}", "type": "chart", "data": {"chart_name": chart, "col": 6}}
		for index, chart in enumerate(charts)
	]
	content.append({"id": "shorthead", "type": "header", "data": {"text": "Records", "col": 12}})
	content += [
		{"id": f"short{index}", "type": "shortcut", "data": {"shortcut_name": label, "col": 3}}
		for index, (label, _doctype) in enumerate(SHORTCUTS)
	]
	return content


def shortcut_row(label: str, doctype: str) -> dict:
	# Foreman Settings is a single record, which opens as a form; the logs open as lists.
	return {
		"label": label,
		"type": "DocType",
		"link_to": doctype,
		"doc_view": "" if doctype == SETTINGS else "List",
	}


def workspace_values(groups: list[tuple[str, list[Card]]], charts: list[str]) -> dict:
	cards = [card for _heading, pairs in groups for card in pairs]
	return {
		"label": WORKSPACE,
		"title": WORKSPACE,
		"module": MODULE,
		"type": "Workspace",
		"public": 1,
		"icon": "dashboard",
		"sequence_id": 50,
		"content": json.dumps(workspace_content(groups, charts)),
		"number_cards": [{"number_card_name": card, "label": label} for card, label in cards],
		"charts": [{"chart_name": chart, "label": chart} for chart in charts],
		"shortcuts": [shortcut_row(label, doctype) for label, doctype in SHORTCUTS],
		"roles": [{"role": ADMIN_ROLE}],
	}


# The child rows the workspace keeps, and the fields that say what each row is.
TABLES = {
	"number_cards": ("number_card_name", "label"),
	"charts": ("chart_name", "label"),
	"shortcuts": ("label", "type", "link_to", "doc_view"),
	"roles": ("role",),
}


def workspace_differs(doc, values: dict) -> bool:
	if any(not same(doc.get(key), values[key]) for key in values if key not in TABLES):
		return True
	return any(
		[tuple(row.get(key) or "" for key in keys) for row in doc.get(table)]
		!= [tuple(row.get(key) or "" for key in keys) for row in values[table]]
		for table, keys in TABLES.items()
	)


def create_usage_dashboard(ctx: SeedContext, tally: Tally) -> None:
	groups = [
		(
			heading,
			[
				(
					ensure_definition(
						tally,
						"Number Card",
						{"method": method_path(method)},
						card_values(card_label(label, method), method, colour),
					),
					card_label(label, method),
				)
				for label, method, colour in cards
			],
		)
		for heading, cards in CARD_GROUPS
	]
	charts = []
	for name, kind, empty, options in CHARTS:
		chart = ensure_definition(tally, "Dashboard Chart", name, chart_values(name, kind, empty, options))
		ensure_roles(tally, "Dashboard Chart", chart, [ADMIN_ROLE])
		charts.append(chart)
	values = workspace_values(groups, charts)
	if not frappe.db.exists("Workspace", WORKSPACE):
		frappe.get_doc({"doctype": "Workspace", **values}).insert()
		tally.create("Workspace")
		return
	doc = frappe.get_doc("Workspace", WORKSPACE)
	if workspace_differs(doc, values):
		doc.update(values)
		doc.save()
		tally.update("Workspace")
