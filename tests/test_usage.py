"""The usage dashboard's figures (foreman/usage_figures.py) and how the dashboard is wired."""

import ast
import json
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from foreman import cost
from foreman import usage_figures as figures

ROOT = Path(__file__).resolve().parent.parent / "foreman"
NOW = datetime(2026, 12, 10, 12, 0)
TODAY = NOW.date()

# Turns grouped as the cards read them: one row per (answered_by, cost_currency, user), with the
# count and the sums of tokens and cost.
GROUPED_TURNS = [
	{
		"answered_by": "Model",
		"cost_currency": "USD",
		"user": "kiri",
		"n": 2,
		"input": 3_000,
		"output": 300,
		"cost": 0.018,
	},
	{
		"answered_by": "Replay",
		"cost_currency": "USD",
		"user": "kiri",
		"n": 1,
		"input": 500,
		"output": 50,
		"cost": 0,
	},
	{
		"answered_by": "Scripted",
		"cost_currency": None,
		"user": "andrew",
		"n": 1,
		"input": 0,
		"output": 0,
		"cost": 0,
	},
	# Before `answered_by` was recorded, in a conversation that named no provider: unknown, not the model's.
	{
		"answered_by": None,
		"cost_currency": "USD",
		"user": "andrew",
		"n": 1,
		"input": 10,
		"output": 1,
		"cost": 0.0001,
	},
	# Priced before the currency changed: left out of the cost, not converted.
	{
		"answered_by": "Model",
		"cost_currency": "NZD",
		"user": "andrew",
		"n": 1,
		"input": 5,
		"output": 5,
		"cost": 7,
	},
]


def test_every_question_counts_and_each_person_once():
	assert figures.questions(GROUPED_TURNS) == 6
	assert figures.people(GROUPED_TURNS) == 2
	assert figures.questions([]) == figures.people([]) == 0


def test_people_include_those_who_only_used_mcp():
	calls = [{"source": "MCP", "refusal": None, "user": "priya", "n": 3}]
	assert figures.people(GROUPED_TURNS, calls) == 3


def test_a_turn_with_no_answerer_is_unknown():
	assert figures.answerer({"answered_by": None}) == cost.UNKNOWN
	assert figures.answerer({"answered_by": ""}) == cost.UNKNOWN
	assert figures.answerer({"answered_by": "Model"}) == cost.MODEL


def test_tokens_count_the_models_answers_only():
	assert figures.tokens(GROUPED_TURNS, "input") == 3_005
	assert figures.tokens(GROUPED_TURNS, "output") == 305


def test_cost_sums_the_models_answers_in_the_price_currency():
	assert figures.estimated_cost(GROUPED_TURNS, "USD") == Decimal("0.018")
	assert figures.estimated_cost(GROUPED_TURNS, "NZD") == Decimal(7)
	assert figures.estimated_cost([], "USD") == Decimal(0)


GROUPED_CALLS = [
	{"source": "Panel", "refusal": None, "user": "kiri", "n": 1},
	{"source": "Panel", "refusal": "Permission", "user": "kiri", "n": 1},
	{"source": "Panel", "refusal": "Allowlist", "user": "kiri", "n": 1},
	{"source": "MCP", "refusal": None, "user": "priya", "n": 2},
]


def test_tool_calls_by_source_and_refusals_by_kind():
	assert figures.tool_calls(GROUPED_CALLS, "Panel") == 3
	assert figures.tool_calls(GROUPED_CALLS, "MCP") == 2
	assert figures.refusals(GROUPED_CALLS, "Permission") == 1
	assert figures.refusals(GROUPED_CALLS, "Allowlist") == 1


def test_most_used_tools_most_first_then_by_name():
	grouped = [
		{"tool_name": "get_stock", "n": 2},
		{"tool_name": "run_report", "n": 1},
		{"tool_name": "list_records", "n": 1},
		{"tool_name": "get_record", "n": 1},
	]
	assert figures.most_used_tools(grouped) == [
		("get_stock", 2),
		("get_record", 1),
		("list_records", 1),
		("run_report", 1),
	]
	assert figures.most_used_tools(grouped, top=1) == [("get_stock", 2)]
	assert figures.most_used_tools([]) == []


GROUPED_ACTIONS = [
	{"status": "Executed", "n": 1},
	{"status": "Draft discarded", "n": 1},
	{"status": "Discarded", "n": 1},
	{"status": "Expired", "n": 1},
	{"status": "Pending", "n": 2},
	{"status": "Failed", "n": 1},
]


def test_proposals_count_every_kind_and_signed_off_includes_failed_writes():
	assert figures.proposals(GROUPED_ACTIONS) == 7
	assert figures.proposals(GROUPED_ACTIONS, figures.SIGNED_OFF) == 3
	assert figures.proposals(GROUPED_ACTIONS, figures.DISCARDED) == 1


def test_days_end_today_oldest_first():
	period = figures.days(TODAY, 3)
	assert period == [date(2026, 12, 8), date(2026, 12, 9), date(2026, 12, 10)]


def row(answered_by="Model", creation=NOW, **values):
	return {"answered_by": answered_by, "creation": creation, **values}


def test_questions_per_day_split_by_answerer():
	period = figures.days(TODAY, 4)
	rows = [row(), row(creation=NOW - timedelta(days=3)), row("Replay"), row("Scripted"), row(None)]
	series = figures.questions_per_day(rows, period)
	assert series[cost.MODEL] == [1, 0, 0, 1]
	assert series[cost.SCRIPT] == [0, 0, 0, 2]
	assert series[cost.UNKNOWN] == [0, 0, 0, 1]


def test_tool_calls_and_tokens_per_day():
	period = figures.days(TODAY, 2)
	calls = [
		{"source": "Panel", "creation": NOW - timedelta(days=1)},
		{"source": "Panel", "creation": NOW},
		{"source": "MCP", "creation": NOW},
	]
	assert figures.tool_calls_per_day(calls, period, ("Panel", "MCP")) == [[1, 1], [0, 1]]
	turns = [row(input_tokens=10), row("Replay", input_tokens=99), row(None, input_tokens=5)]
	assert figures.tokens_per_day(turns, period, ("input_tokens",)) == [[0, 10]]


def test_rows_outside_the_period_are_not_counted_per_day():
	old = [row(creation=NOW - timedelta(days=40))]
	assert figures.per_day(old, figures.days(TODAY, 30)) == [0] * 30


def test_old_turns_take_their_answerer_from_the_conversation():
	sessions = [
		{"name": "s1", "provider": "gemini", "model": "gemini-3.5-flash-lite"},
		{"name": "s2", "provider": "scripted", "model": "replay"},
		{"name": "s3", "provider": "scripted", "model": "demo"},
		{"name": "s4", "provider": "anthropic", "model": "claude"},
		{"name": "s5", "provider": "", "model": ""},
		{"name": "s6", "provider": None, "model": None},
	]
	assert cost.sessions_by_answerer(sessions) == {
		cost.MODEL: ["s1", "s4"],
		cost.REPLAY: ["s2"],
		cost.SCRIPT: ["s3"],
	}


def test_the_patch_is_registered_after_the_model_sync():
	patches = (ROOT / "patches.txt").read_text(encoding="utf-8")
	assert patches.index("[post_model_sync]") < patches.index("foreman.patches.set_turn_answered_by")
	assert (ROOT / "patches" / "set_turn_answered_by.py").is_file()


def _functions(path: Path) -> dict[str, ast.FunctionDef]:
	tree = ast.parse(path.read_text(encoding="utf-8"))
	return {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}


def _whitelisted(node: ast.FunctionDef) -> bool:
	return any(ast.unparse(decorator) == "frappe.whitelist()" for decorator in node.decorator_list)


def test_every_card_method_and_the_chart_source_check_the_caller_is_a_manager():
	functions = _functions(ROOT / "usage.py")
	whitelisted = [node for node in functions.values() if _whitelisted(node)]
	assert len(whitelisted) == 16
	for node in whitelisted:
		calls = {ast.unparse(call.func) for call in ast.walk(node) if isinstance(call, ast.Call)}
		assert calls & {"require_manager", "_card"}, node.name
	assert "require_manager()" in ast.unparse(functions["_card"])


def test_the_cost_card_names_its_currency_and_is_not_a_currency_card():
	source = (ROOT / "usage.py").read_text(encoding="utf-8")
	assert 'COST_CARD_METHOD = "foreman.usage.estimated_cost"' in source
	assert _whitelisted(_functions(ROOT / "usage.py")["estimated_cost"])
	assert 'return f"Cost estimate ({currency or cost.Prices.currency})"' in source
	settings = (ROOT / "foreman" / "doctype" / "foreman_settings" / "foreman_settings.py").read_text(
		encoding="utf-8"
	)
	assert "relabel_cost_card(self.cost_currency or Prices.currency)" in settings


def test_the_cards_and_charts_share_one_window():
	source = ast.unparse(_functions(ROOT / "usage.py")["since"])
	assert "add_days(today(), -(PERIOD_DAYS - 1))" in source


def test_the_chart_source_ships_with_the_module():
	folder = ROOT / "foreman" / "dashboard_chart_source" / "foreman_usage"
	source = json.loads((folder / "foreman_usage.json").read_text(encoding="utf-8"))
	assert (source["doctype"], source["name"], source["module"]) == (
		"Dashboard Chart Source",
		"Foreman usage",
		"Foreman",
	)
	script = (folder / "foreman_usage.js").read_text(encoding="utf-8")
	assert 'frappe.dashboards.chart_sources["Foreman usage"]' in script
	assert 'method: "foreman.usage.get_chart"' in script
	assert (folder / "__init__.py").is_file()
	assert (folder.parent / "__init__.py").is_file()


def test_relabelling_the_cost_card_moves_its_block_too():
	content = json.dumps(
		[
			{"type": "number_card", "data": {"number_card_name": "Cost estimate (USD)", "col": 3}},
			{"type": "number_card", "data": {"number_card_name": "Input tokens", "col": 3}},
			{"type": "chart", "data": {"chart_name": "Cost estimate (USD)"}},
		]
	)
	moved = json.loads(figures.relabel_content(content, "Cost estimate (USD)", "Cost estimate (NZD)"))
	assert [block["data"].get("number_card_name") for block in moved] == [
		"Cost estimate (NZD)",
		"Input tokens",
		None,
	]
	assert figures.relabel_content(content, "x", "x") == content
	assert figures.relabel_content(None, "a", "b") is None


def test_malformed_workspace_content_is_left_alone():
	for content in ("{not json", '{"type": "number_card"}', '["text", 3]'):
		assert figures.relabel_content(content, "a", "b") == content


def test_two_users_never_share_cached_figures():
	keys = {figures.summary_key(user) for user in ("Administrator", "andrew@example.com", "a@example.com")}
	assert len(keys) == 3
	assert all(key.startswith(figures.SUMMARY_PREFIX) for key in keys)
	source = (ROOT / "usage.py").read_text(encoding="utf-8")
	assert "figures.summary_key(frappe.session.user)" in source
	assert "SUMMARY_KEY" not in source
	assert "frappe.cache.delete_keys(figures.SUMMARY_PREFIX)" in source
