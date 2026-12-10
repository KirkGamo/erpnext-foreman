"""The figures behind the Foreman usage dashboard: its number cards and charts.

Only a System Manager may see them. The dashboard counts every user's questions, so a Foreman User,
who may read only their own log rows, gets a permission error from every method here rather than a
count of their own rows that would read as the company's. The rows are still read through
`frappe.get_list`, so the log doctypes' own permission rules and any User Permissions apply as well;
that is why each manager's figures are cached apart (`figures.summary_key`).

Every figure covers the same window: today and the 29 days before it, in the site's time zone.
Token counts and costs cover the model's answers only: replayed and scripted answers call no model.

The cards come from a few grouped counts and sums (`summary`), shared by every card for a minute so a
page load does not repeat them per card. Only the answer times read rows: `duration_ms` of the latest
`ANSWER_TIME_ROWS` completed answers for the median, and a MAX for the slowest.
"""

from datetime import datetime
from decimal import Decimal

import frappe
from frappe import _
from frappe.utils import add_days, formatdate, get_datetime, getdate, now_datetime

from foreman import cost
from foreman import usage_figures as figures
from foreman.access import sees_every_user
from foreman.settings import prices
from foreman.store import ACTION, TOOL_LOG, TURN

PERIOD_DAYS = 30
SOURCE = "Foreman usage"
PANEL = "Panel"
MCP = "MCP"
# The median answer time is taken over at most this many of the latest completed answers.
ANSWER_TIME_ROWS = 5000
SUMMARY_SECONDS = 60
COMPLETED = "Completed"

# The dashboard's charts, by Dashboard Chart name.
QUESTIONS_CHART = "Foreman questions per day"
TOOLS_CHART = "Foreman tool calls per day"
TOKENS_CHART = "Foreman tokens per day"
TOP_TOOLS_CHART = "Foreman's most used tools"
COUNT = {"COUNT": "*", "as": "n"}


def require_manager() -> None:
	if not sees_every_user(frappe.session.user):
		raise frappe.PermissionError(_("Only a System Manager can see how Foreman is used."))


def today() -> datetime:
	return getdate(now_datetime())


def since() -> datetime:
	"""The start of the window: midnight `PERIOD_DAYS - 1` days ago, in the system time zone the
	log's `creation` is stored in. Cards and charts share it."""
	return get_datetime(add_days(today(), -(PERIOD_DAYS - 1)))


def _since_text() -> str:
	return since().strftime("%Y-%m-%d %H:%M:%S")


def _filters(extra: dict | None = None) -> list:
	"""The window, and `extra` as `{field: value}` or `{field: [operator, value]}`."""
	return [
		["creation", ">=", _since_text()],
		*(
			[key, *value] if isinstance(value, list) else [key, "=", value]
			for key, value in (extra or {}).items()
		),
	]


# The filters each card counts with, which are also the list its click opens on.
def _questions_filters() -> dict:
	return {"superseded": 0}


def _completed_filters() -> dict:
	return {"superseded": 0, "status": COMPLETED}


def _expired_filters() -> dict:
	return {
		"status": ["in", list(figures.EXPIRED)],
		"expires_at": ["<", now_datetime().strftime("%Y-%m-%d %H:%M:%S")],
	}


def _grouped(
	doctype: str, keys: list[str], sums: dict[str, str] | None = None, filters: dict | None = None
) -> list[dict]:
	fields = [*keys, dict(COUNT), *({"SUM": field, "as": alias} for alias, field in (sums or {}).items())]
	return frappe.get_list(
		doctype,
		fields=fields,
		filters=_filters(filters),
		group_by=", ".join(keys) if keys else None,
		order_by=None,
	)


def _count(doctype: str, filters: dict) -> int:
	rows = _grouped(doctype, [], filters=filters)
	return int(rows[0]["n"] or 0) if rows else 0


def _compute_summary() -> dict:
	turns = _grouped(
		TURN,
		["answered_by", "cost_currency", "user"],
		{"input": "input_tokens", "output": "output_tokens", "cost": "estimated_cost"},
		_questions_filters(),
	)
	calls = _grouped(TOOL_LOG, ["source", "refusal", "user"])
	proposals = _grouped(ACTION, ["status"])
	currency = prices().currency
	slowest = frappe.get_list(
		TURN,
		fields=[{"MAX": "duration_ms", "as": "slowest"}],
		filters=_filters(_completed_filters()),
		order_by=None,
	)
	durations = frappe.get_list(
		TURN,
		fields=["duration_ms"],
		filters=_filters({**_completed_filters(), "duration_ms": ["is", "set"]}),
		order_by="creation desc",
		limit=ANSWER_TIME_ROWS,
		pluck="duration_ms",
	)
	return {
		"questions": figures.questions(turns),
		"people": figures.people(turns, calls),
		"panel": figures.tool_calls(calls, PANEL),
		"mcp": figures.tool_calls(calls, MCP),
		"permission": figures.refusals(calls, figures.PERMISSION),
		"allowlist": figures.refusals(calls, figures.ALLOWLIST),
		"prepared": figures.proposals(proposals),
		"signed_off": figures.proposals(proposals, figures.SIGNED_OFF),
		"discarded": figures.proposals(proposals, figures.DISCARDED),
		"expired": _count(ACTION, _expired_filters()),
		"input": figures.tokens(turns, "input"),
		"output": figures.tokens(turns, "output"),
		"currency": currency,
		"cost": float(figures.estimated_cost(turns, currency).quantize(Decimal("0.000001"))),
		"median_ms": cost.median(durations),
		# Frappe reads an aggregate over no values as 0, so with no timed answer there is no slowest.
		"slowest_ms": (slowest[0].get("slowest") if slowest and durations else None),
	}


def summary() -> dict:
	"""Every card's figure for the signed-in manager, worked out once a minute at most and shared
	by all the cards. Kept per user: what `frappe.get_list` returns depends on who asks."""
	key = figures.summary_key(frappe.session.user)
	cached = frappe.cache.get_value(key, expires=True)
	if cached and cached.get("since") == _since_text():
		return cached
	result = {**_compute_summary(), "since": _since_text()}
	frappe.cache.set_value(key, result, expires_in_sec=SUMMARY_SECONDS)
	return result


def _card(key: str, doctype: str, fieldtype: str = "Int", precision: int | None = None, **options) -> dict:
	"""A custom number card's answer: the figure, how to show it, and the list it opens on click,
	filtered as the figure was counted."""
	require_manager()
	value = summary()[key]
	if key in ("median_ms", "slowest_ms"):
		value = cost.seconds(value)
	card = {
		"value": value,
		"fieldtype": fieldtype,
		"route": ["List", doctype],
		"route_options": {"creation": [">=", _since_text()], **options},
	}
	if precision is not None:
		card["precision"] = precision
	return card


@frappe.whitelist()
def questions_asked(filters: str | dict | None = None) -> dict:
	"""Every question in the window, replayed and scripted ones included; a question asked again
	with Retry counts once."""
	return _card("questions", TURN, **_questions_filters())


@frappe.whitelist()
def people_using_foreman(filters: str | dict | None = None) -> dict:
	"""Everyone who asked in the panel or called a tool over MCP. The list opens on the turns."""
	return _card("people", TURN)


@frappe.whitelist()
def panel_tool_calls(filters: str | dict | None = None) -> dict:
	return _card("panel", TOOL_LOG, source=PANEL)


@frappe.whitelist()
def mcp_tool_calls(filters: str | dict | None = None) -> dict:
	return _card("mcp", TOOL_LOG, source=MCP)


@frappe.whitelist()
def proposals_prepared(filters: str | dict | None = None) -> dict:
	"""Proposals of every kind: new drafts and changes to drafts alike."""
	return _card("prepared", ACTION)


@frappe.whitelist()
def proposals_signed_off(filters: str | dict | None = None) -> dict:
	"""Proposals the user signed off, including those whose write then failed."""
	return _card("signed_off", ACTION, status=["in", list(figures.SIGNED_OFF)])


@frappe.whitelist()
def proposals_discarded(filters: str | dict | None = None) -> dict:
	return _card("discarded", ACTION, status=["in", list(figures.DISCARDED)])


@frappe.whitelist()
def proposals_expired(filters: str | dict | None = None) -> dict:
	"""Proposals marked expired, and pending ones past their expiry that nothing has marked yet."""
	return _card("expired", ACTION, **_expired_filters())


@frappe.whitelist()
def permission_refusals(filters: str | dict | None = None) -> dict:
	return _card("permission", TOOL_LOG, refusal=figures.PERMISSION)


@frappe.whitelist()
def allowlist_refusals(filters: str | dict | None = None) -> dict:
	return _card("allowlist", TOOL_LOG, refusal=figures.ALLOWLIST)


@frappe.whitelist()
def input_tokens(filters: str | dict | None = None) -> dict:
	return _card("input", TURN, answered_by=cost.MODEL, **_questions_filters())


@frappe.whitelist()
def output_tokens(filters: str | dict | None = None) -> dict:
	return _card("output", TURN, answered_by=cost.MODEL, **_questions_filters())


@frappe.whitelist()
def estimated_cost(filters: str | dict | None = None) -> dict:
	"""In the price currency, which the card's label names, to six places: a currency card would
	round a total under half a cent to nothing."""
	card = _card("cost", TURN, "Float", 6, answered_by=cost.MODEL, **_questions_filters())
	card["route_options"]["cost_currency"] = summary()["currency"]
	return card


@frappe.whitelist()
def median_answer_time(filters: str | dict | None = None) -> dict:
	"""Seconds, over completed answers only; N/A when none finished in the window."""
	return _card("median_ms", TURN, "Float", 1, **_completed_filters())


@frappe.whitelist()
def slowest_answer_time(filters: str | dict | None = None) -> dict:
	return _card("slowest_ms", TURN, "Float", 1, **_completed_filters())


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
COST_CARD_METHOD = "foreman.usage.estimated_cost"


def cost_card_label(currency: str | None) -> str:
	"""The cost card names its currency: several currencies share the same symbol."""
	return f"Cost estimate ({currency or cost.Prices.currency})"


def relabel_cost_card(currency: str | None) -> None:
	"""Name the price currency on the cost card, on the workspace's row for it and on the block that
	shows the row. Called when Foreman Settings is saved."""
	from frappe.model.document import clear_document_cache

	label = cost_card_label(currency)
	for card in frappe.get_all("Number Card", filters={"method": COST_CARD_METHOD}, pluck="name"):
		frappe.db.set_value("Number Card", card, {"label": label, "currency": "", "show_full_number": 1})
		for row in frappe.get_all(
			"Workspace Number Card", filters={"number_card_name": card}, fields=["name", "parent", "label"]
		):
			frappe.db.set_value("Workspace Number Card", row.name, "label", label)
			content = frappe.db.get_value("Workspace", row.parent, "content")
			frappe.db.set_value(
				"Workspace", row.parent, "content", figures.relabel_content(content, row.label, label)
			)
			clear_document_cache("Workspace", row.parent)
	# Every manager's figures: `delete_keys` removes the keys that start with the prefix.
	frappe.cache.delete_keys(figures.SUMMARY_PREFIX)


def _period() -> list:
	return figures.days(today(), PERIOD_DAYS)


def _labels(period: list) -> list[str]:
	return [formatdate(day, "d MMM") for day in period]


def _chart(labels: list[str], datasets: list[tuple[str, list]]) -> dict:
	"""A chart's data. Nothing at all is sent for an empty window, so the widget shows its empty
	state message instead of bare axes. A series that is zero throughout is left out."""
	shown = [(name, values) for name, values in datasets if any(values)]
	if not shown:
		return {"labels": [], "datasets": []}
	return {"labels": labels, "datasets": [{"name": name, "values": values} for name, values in shown]}


def _turn_rows(fields: list[str]) -> list[dict]:
	return frappe.get_list(
		TURN,
		fields=["creation", *fields],
		filters=_filters(_questions_filters()),
		order_by=None,
	)


def questions_chart() -> dict:
	period = _period()
	series = figures.questions_per_day(_turn_rows(["answered_by"]), period)
	return _chart(
		_labels(period),
		[
			(_("Answered by the model"), series[cost.MODEL]),
			(_("Replayed or scripted"), series[cost.SCRIPT]),
			(_("Unknown"), series[cost.UNKNOWN]),
		],
	)


def tools_chart() -> dict:
	period = _period()
	rows = frappe.get_list(TOOL_LOG, fields=["creation", "source"], filters=_filters(), order_by=None)
	panel, mcp = figures.tool_calls_per_day(rows, period, (PANEL, MCP))
	return _chart(_labels(period), [(_("Panel"), panel), (_("MCP"), mcp)])


def tokens_chart() -> dict:
	period = _period()
	rows = _turn_rows(["answered_by", "input_tokens", "output_tokens"])
	given, written = figures.tokens_per_day(rows, period, ("input_tokens", "output_tokens"))
	return _chart(_labels(period), [(_("Input tokens"), given), (_("Output tokens"), written)])


def top_tools_chart() -> dict:
	top = figures.most_used_tools(_grouped(TOOL_LOG, ["tool_name"]))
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
	ones Desk's chart widget sends to every source; these charts have no filters or time controls.
	The per-day charts read the creation time and the one or two columns they plot of each row in
	the window, as Frappe's own time-series charts do: the query builder has no function that
	truncates a time to its day."""
	require_manager()
	if chart_name not in CHARTS:
		frappe.throw(_("Foreman has no usage chart called {0}.").format(chart_name))
	return CHARTS[chart_name]()
