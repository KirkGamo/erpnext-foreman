"""The figures behind the Foreman usage dashboard: its number cards and charts.

Only a System Manager may see them. The dashboard counts every user's questions, so a Foreman User,
who may read only their own log rows, gets a permission error from every method here rather than a
count of their own rows that would read as the company's. The rows are still read through
`frappe.get_list`, so the log doctypes' own permission rules apply as well.

Every figure covers the last `PERIOD_DAYS` days. Token counts and costs cover the model's answers
only: replayed and scripted answers call no model.
"""

from datetime import datetime

import frappe
from frappe import _
from frappe.utils import add_to_date, formatdate, getdate, now_datetime

from foreman import cost
from foreman import usage_figures as figures
from foreman.access import sees_every_user
from foreman.settings import prices
from foreman.store import ACTION, TOOL_LOG, TURN

PERIOD_DAYS = 30
SOURCE = "Foreman usage"
PANEL = "Panel"
MCP = "MCP"
TURN_FIELDS = [
	"name",
	"user",
	"status",
	"answered_by",
	"input_tokens",
	"output_tokens",
	"estimated_cost",
	"cost_currency",
	"duration_ms",
	"creation",
]
TOOL_FIELDS = ["name", "tool_name", "source", "refusal", "creation"]
ACTION_FIELDS = ["name", "status", "expires_at", "creation"]

# The dashboard's charts, by Dashboard Chart name.
QUESTIONS_CHART = "Foreman questions per day"
TOOLS_CHART = "Foreman tool calls per day"
TOKENS_CHART = "Foreman tokens per day"
TOP_TOOLS_CHART = "Foreman's most used tools"


def require_manager() -> None:
	if not sees_every_user(frappe.session.user):
		raise frappe.PermissionError(_("Only a System Manager can see how Foreman is used."))


def since() -> datetime:
	"""The start of the period, in the system time zone the log's `creation` is stored in."""
	return add_to_date(now_datetime(), days=-PERIOD_DAYS)


def _rows(doctype: str, fields: list[str], extra: list | None = None) -> list[dict]:
	filters = [["creation", ">=", since()], *(extra or [])]
	return frappe.get_list(doctype, fields=fields, filters=filters, order_by="creation asc")


def turns() -> list[dict]:
	return _rows(TURN, TURN_FIELDS)


def finished_turns() -> list[dict]:
	return _rows(TURN, TURN_FIELDS, [["status", "!=", "Running"]])


def tool_calls() -> list[dict]:
	return _rows(TOOL_LOG, TOOL_FIELDS)


def actions() -> list[dict]:
	return _rows(ACTION, ACTION_FIELDS)


def _period_filter() -> dict:
	return {"creation": [">=", since().strftime("%Y-%m-%d %H:%M:%S")]}


def _card(value, doctype: str, fieldtype: str = "Int", precision: int | None = None, **options) -> dict:
	"""A custom number card's answer: the figure, how to show it, and the list it opens on click."""
	card = {
		"value": value,
		"fieldtype": fieldtype,
		"route": ["List", doctype],
		"route_options": {**_period_filter(), **options},
	}
	if precision is not None:
		card["precision"] = precision
	return card


@frappe.whitelist()
def questions_asked(filters: str | dict | None = None) -> dict:
	"""Every question in the period, replayed and scripted ones included."""
	require_manager()
	return _card(figures.questions(turns()), TURN)


@frappe.whitelist()
def people_using_foreman(filters: str | dict | None = None) -> dict:
	require_manager()
	return _card(figures.people(turns()), TURN)


@frappe.whitelist()
def panel_tool_calls(filters: str | dict | None = None) -> dict:
	require_manager()
	return _card(figures.tool_calls(tool_calls(), PANEL), TOOL_LOG, source=PANEL)


@frappe.whitelist()
def mcp_tool_calls(filters: str | dict | None = None) -> dict:
	require_manager()
	return _card(figures.tool_calls(tool_calls(), MCP), TOOL_LOG, source=MCP)


def _proposals(kind: str, statuses: tuple[str, ...] | None) -> dict:
	require_manager()
	options = {"status": ["in", list(statuses)]} if statuses else {}
	return _card(figures.proposals(actions(), kind, now_datetime()), ACTION, **options)


@frappe.whitelist()
def proposals_prepared(filters: str | dict | None = None) -> dict:
	return _proposals("prepared", None)


@frappe.whitelist()
def proposals_signed_off(filters: str | dict | None = None) -> dict:
	return _proposals("signed_off", figures.SIGNED_OFF)


@frappe.whitelist()
def proposals_discarded(filters: str | dict | None = None) -> dict:
	return _proposals("discarded", figures.DISCARDED)


@frappe.whitelist()
def proposals_expired(filters: str | dict | None = None) -> dict:
	# A pending proposal past its expiry counts too; the list opens on the ones marked expired.
	return _proposals("expired", (figures.EXPIRED,))


@frappe.whitelist()
def permission_refusals(filters: str | dict | None = None) -> dict:
	require_manager()
	return _card(figures.refusals(tool_calls(), figures.PERMISSION), TOOL_LOG, refusal=figures.PERMISSION)


@frappe.whitelist()
def allowlist_refusals(filters: str | dict | None = None) -> dict:
	require_manager()
	return _card(figures.refusals(tool_calls(), figures.ALLOWLIST), TOOL_LOG, refusal=figures.ALLOWLIST)


@frappe.whitelist()
def input_tokens(filters: str | dict | None = None) -> dict:
	require_manager()
	return _card(figures.tokens(turns(), "input_tokens"), TURN)


@frappe.whitelist()
def output_tokens(filters: str | dict | None = None) -> dict:
	require_manager()
	return _card(figures.tokens(turns(), "output_tokens"), TURN)


@frappe.whitelist()
def estimated_cost(filters: str | dict | None = None) -> dict:
	"""Shown in the card's currency, which Foreman Settings keeps the same as the price currency."""
	require_manager()
	currency = prices().currency
	total = figures.estimated_cost(turns(), currency)
	return _card(float(total), TURN, "Currency", answered_by=cost.MODEL)


@frappe.whitelist()
def median_answer_time(filters: str | dict | None = None) -> dict:
	"""Seconds, or none at all (the card shows N/A) when no question finished in the period."""
	require_manager()
	return _card(cost.seconds(figures.median_ms(finished_turns())), TURN, "Float", 1)


@frappe.whitelist()
def slowest_answer_time(filters: str | dict | None = None) -> dict:
	require_manager()
	return _card(cost.seconds(figures.slowest_ms(finished_turns())), TURN, "Float", 1)


# The methods the number cards call, for the seed and the security check.
CARD_METHODS = (
	questions_asked,
	people_using_foreman,
	panel_tool_calls,
	mcp_tool_calls,
	proposals_prepared,
	proposals_signed_off,
	proposals_discarded,
	proposals_expired,
	permission_refusals,
	allowlist_refusals,
	input_tokens,
	output_tokens,
	estimated_cost,
	median_answer_time,
	slowest_answer_time,
)


def _period() -> list:
	return figures.days(getdate(now_datetime()), PERIOD_DAYS)


def _labels(period: list) -> list[str]:
	return [formatdate(day, "d MMM") for day in period]


def _chart(labels: list[str], datasets: list[tuple[str, list]]) -> dict:
	"""A chart's data. Nothing at all is sent for an empty period, so the widget shows its empty state
	message instead of bare axes."""
	if not any(any(values) for _name, values in datasets):
		return {"labels": [], "datasets": []}
	return {"labels": labels, "datasets": [{"name": name, "values": values} for name, values in datasets]}


def questions_chart() -> dict:
	period = _period()
	model, scripted = figures.questions_per_day(turns(), period)
	return _chart(
		_labels(period), [(_("Answered by the model"), model), (_("Replayed or scripted"), scripted)]
	)


def tools_chart() -> dict:
	period = _period()
	panel, mcp = figures.tool_calls_per_day(tool_calls(), period, (PANEL, MCP))
	return _chart(_labels(period), [(_("Panel"), panel), (_("MCP"), mcp)])


def tokens_chart() -> dict:
	period = _period()
	given, written = figures.tokens_per_day(turns(), period, ("input_tokens", "output_tokens"))
	return _chart(_labels(period), [(_("Input tokens"), given), (_("Output tokens"), written)])


def top_tools_chart() -> dict:
	top = figures.most_used_tools(tool_calls())
	return _chart([name for name, _count in top], [(_("Calls"), [count for _name, count in top])])


CHARTS = {
	QUESTIONS_CHART: questions_chart,
	TOOLS_CHART: tools_chart,
	TOKENS_CHART: tokens_chart,
	TOP_TOOLS_CHART: top_tools_chart,
}


@frappe.whitelist()
def get_chart(
	chart_name: str | None = None,
	chart: str | None = None,
	no_cache: int | None = None,
	filters: str | dict | None = None,
	from_date: str | None = None,
	to_date: str | None = None,
	timespan: str | None = None,
	time_interval: str | None = None,
	heatmap_year: str | None = None,
	refresh: int | None = None,
) -> dict:
	"""The `Foreman usage` chart source: the data of the named chart. The other arguments are the
	ones Desk's chart widget sends to every source; these charts have no filters or time controls."""
	require_manager()
	if chart_name not in CHARTS:
		frappe.throw(_("Foreman has no usage chart called {0}.").format(chart_name))
	return CHARTS[chart_name]()
