"""The usage dashboard's figures (foreman/usage_figures.py) and how the dashboard is wired."""

import ast
import json
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from foreman import usage_figures as figures

ROOT = Path(__file__).resolve().parent.parent / "foreman"
NOW = datetime(2026, 12, 10, 12, 0)
TODAY = NOW.date()


def turn(**values):
	return {
		"user": "kiri@example.com",
		"answered_by": "Model",
		"input_tokens": 0,
		"output_tokens": 0,
		"estimated_cost": 0,
		"cost_currency": "USD",
		"duration_ms": None,
		"creation": NOW,
		**values,
	}


TURNS = [
	turn(input_tokens=1_000, output_tokens=100, estimated_cost=0.006, duration_ms=4_000),
	turn(
		user="andrew@example.com",
		input_tokens=2_000,
		output_tokens=200,
		estimated_cost=0.012,
		duration_ms=9_000,
	),
	turn(answered_by="Replay", input_tokens=500, output_tokens=50, duration_ms=1_000),
	turn(answered_by="Scripted", duration_ms=2_000),
	# Before `answered_by` existed: counted as the model's, with what the provider reported.
	turn(answered_by=None, input_tokens=10, output_tokens=1, estimated_cost=0.0001, duration_ms=None),
	# Priced before the currency changed: left out of the cost, not converted.
	turn(
		input_tokens=5,
		output_tokens=5,
		estimated_cost=7,
		cost_currency="NZD",
		creation=NOW - timedelta(days=3),
	),
]


def test_every_question_counts_and_each_person_once():
	assert figures.questions(TURNS) == 6
	assert figures.people(TURNS) == 2
	assert figures.questions([]) == figures.people([]) == 0


def test_tokens_count_the_models_answers_only():
	assert figures.tokens(TURNS, "input_tokens") == 3_015
	assert figures.tokens(TURNS, "output_tokens") == 306


def test_cost_sums_the_models_answers_in_the_price_currency():
	assert figures.estimated_cost(TURNS, "USD") == Decimal("0.0181")
	assert figures.estimated_cost(TURNS, "NZD") == Decimal(7)
	assert figures.estimated_cost([], "USD") == Decimal(0)


def test_answer_times_use_the_turns_that_have_one():
	assert figures.median_ms(TURNS) == 3_000
	assert figures.slowest_ms(TURNS) == 9_000
	assert figures.median_ms([]) is None
	assert figures.slowest_ms([turn()]) is None


CALLS = [
	{"tool_name": "get_stock", "source": "Panel", "refusal": None, "creation": NOW},
	{"tool_name": "get_stock", "source": "MCP", "refusal": None, "creation": NOW},
	{"tool_name": "run_report", "source": "Panel", "refusal": "Permission", "creation": NOW},
	{
		"tool_name": "list_records",
		"source": "Panel",
		"refusal": "Allowlist",
		"creation": NOW - timedelta(days=1),
	},
	{"tool_name": "get_record", "source": "MCP", "refusal": "", "creation": NOW},
]


def test_tool_calls_by_source_and_refusals_by_kind():
	assert figures.tool_calls(CALLS, "Panel") == 3
	assert figures.tool_calls(CALLS, "MCP") == 2
	assert figures.refusals(CALLS, "Permission") == 1
	assert figures.refusals(CALLS, "Allowlist") == 1


def test_most_used_tools_most_first_then_by_name():
	assert figures.most_used_tools(CALLS) == [
		("get_stock", 2),
		("get_record", 1),
		("list_records", 1),
		("run_report", 1),
	]
	assert figures.most_used_tools(CALLS, top=1) == [("get_stock", 2)]
	assert figures.most_used_tools([]) == []


ACTIONS = [
	{"status": "Executed", "expires_at": NOW},
	{"status": "Draft discarded", "expires_at": NOW},
	{"status": "Discarded", "expires_at": NOW},
	{"status": "Expired", "expires_at": NOW},
	{"status": "Pending", "expires_at": NOW - timedelta(minutes=1)},
	{"status": "Pending", "expires_at": NOW + timedelta(minutes=1)},
	{"status": "Failed", "expires_at": NOW},
]


@pytest.mark.parametrize(
	("kind", "expected"), [("prepared", 7), ("signed_off", 2), ("discarded", 1), ("expired", 2)]
)
def test_proposals(kind, expected):
	assert figures.proposals(ACTIONS, kind, NOW) == expected


def test_an_unknown_proposal_figure_is_an_error():
	with pytest.raises(ValueError):
		figures.proposals(ACTIONS, "lost", NOW)


def test_days_end_today_oldest_first():
	period = figures.days(TODAY, 3)
	assert period == [date(2026, 12, 8), date(2026, 12, 9), date(2026, 12, 10)]


def test_questions_per_day_split_model_from_replayed_and_scripted():
	period = figures.days(TODAY, 4)
	model, scripted = figures.questions_per_day(TURNS, period)
	assert model == [1, 0, 0, 3]
	assert scripted == [0, 0, 0, 2]


def test_tool_calls_and_tokens_per_day():
	period = figures.days(TODAY, 2)
	assert figures.tool_calls_per_day(CALLS, period, ("Panel", "MCP")) == [[1, 2], [0, 2]]
	assert figures.tokens_per_day(TURNS, period, ("input_tokens",)) == [[0, 3_010]]


def test_rows_outside_the_period_are_not_counted_per_day():
	old = [turn(creation=NOW - timedelta(days=40))]
	assert figures.per_day(old, figures.days(TODAY, 30)) == [0] * 30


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
		assert calls & {"require_manager", "_proposals"}, node.name
	assert "require_manager()" in ast.unparse(functions["_proposals"])


def test_the_cost_card_method_named_in_settings_exists():
	settings = (ROOT / "foreman" / "doctype" / "foreman_settings" / "foreman_settings.py").read_text(
		encoding="utf-8"
	)
	assert 'COST_CARD_METHOD = "foreman.usage.estimated_cost"' in settings
	assert _whitelisted(_functions(ROOT / "usage.py")["estimated_cost"])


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
