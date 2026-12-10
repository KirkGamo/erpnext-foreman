"""Replay mode: the loose matcher, the placeholders, the client and the committed script."""

import json
from pathlib import Path

import pytest

from foreman.agent.llm import Message, TextBlock, ToolCallBlock, ToolResultBlock
from foreman.agent.replay import (
	ReplayClient,
	ReplayScript,
	fill,
	identifiers,
	placeholders,
	similarity,
	words,
)
from foreman.starter_prompts import role_prompts
from foreman.tools.inputs import TOOL_DEFS

SCRIPT_PATH = Path(__file__).resolve().parent.parent / "foreman" / "demo" / "data" / "replay.json"
DATA = json.loads(SCRIPT_PATH.read_text(encoding="utf-8"))
SCRIPT = ReplayScript.from_data(DATA)
INPUTS = {tool.name: tool.input_model for tool in TOOL_DEFS}

# The demo prompts (PLAN.md section 8, docs/demo-script.md) and the entry each must play. Prompt 8 is prompt 3
# asked by the shop floor supervisor; the tool refuses it and the script says so. Prompt 9 is optional.
# Prompt 10 follows prompt 6 in the same conversation, once its draft is signed off.
DEMO = [
	("How much 310UB40 do we have and where?", "stock-310UB40"),
	("Which projects are over budget or running late?", "project-health"),
	("Who owes us money more than 30 days overdue? Draft reminders.", "overdue-receivables"),
	("Can we build 20 PF-18 portal frames this week? What are we short of?", "bom-shortage-PF-18"),
	("Raise a material request for those shortages against the Harbour project.", "material-request-harbour"),
	("Order 2,000 M20 bolts from our usual supplier at the last price.", "purchase-order-M20"),
	("Quote Coastal Developments for 12 PF-18 frames plus delivery, valid 30 days.", "quotation-coastal"),
	("The mill has recalled heat HR24117. Where did that steel go?", "trace-heat-recall"),
	("Make that 2,500 bolts.", "change-order-bolts"),
	# The wording in docs/demo-script.md.
	("Order 2,000 M20 x 60 bolts from our usual supplier at the last price.", "purchase-order-M20"),
	("Who owes us money more than 30 days overdue? Draft reminders.", "overdue-receivables"),
]


def test_words_drop_case_punctuation_and_thousands_separators() -> None:
	assert words("Order 2,000 M20 bolts?") == ["order", "2000", "m20", "bolts"]
	assert words("PF-18 frames.") == ["pf-18", "frames"]
	assert identifiers("Build 20 PF-18 frames in 7 days from 310UB40") == {"20", "pf-18", "7", "310ub40"}
	assert words("Don\u2019t order") == ["don't", "order"]


@pytest.mark.parametrize(("prompt", "key"), DEMO)
def test_every_demo_prompt_plays_its_entry(prompt: str, key: str) -> None:
	assert SCRIPT.match(prompt).key == key


@pytest.mark.parametrize(
	("asked", "key"),
	[
		("how much 310ub40 do we have, and where", "stock-310UB40"),
		("HOW MUCH 310UB40 DO WE HAVE AND WHERE", "stock-310UB40"),
		("Which of our projects are over budget or running late", "project-health"),
		("who owes us money more than 30 days overdue", "overdue-receivables"),
		("Can we build 20 PF-18 frames this week? What are we short of", "bom-shortage-PF-18"),
		("Please order 2000 M20 bolts from our usual supplier at the last price", "purchase-order-M20"),
		("quote coastal developments for 12 PF-18 frames plus delivery valid 30 days", "quotation-coastal"),
		("the mill recalled heat HR24117, where did it go", "trace-heat-recall"),
		("make that 2500 bolts", "change-order-bolts"),
		("Change it to 2,500 bolts please", "change-order-bolts"),
	],
)
def test_small_wording_changes_still_match(asked: str, key: str) -> None:
	assert SCRIPT.match(asked).key == key


@pytest.mark.parametrize(
	"asked",
	[
		"Order 500 M20 bolts from our usual supplier at the last price.",
		"Can we build 12 PF-18 portal frames this week?",
		"Who owes us money more than 60 days overdue?",
		# Different items, customers, projects or directions: the review's list.
		"How much 360UB45 do we have and where?",
		"Can we build 20 PF-24 portal frames this week? What are we short of?",
		"Order 2,000 M24 bolts from our usual supplier at the last price.",
		"Quote Pukeko Construction for 12 PF-18 frames plus delivery, valid 30 days.",
		"Raise a material request for those shortages against the Petone project.",
		"The mill has recalled heat HR24118. Where did that steel go?",
		"The mill has recalled heat KP41909. Where did that steel go?",
		"Who owes us money less than 30 days overdue?",
		"Who do we owe money more than 30 days overdue?",
		# A correction with another figure or another item is not prompt 10.
		"Make that 3,000 bolts.",
		"Make that 2,500 nuts.",
		# Saying not to do it, or to undo it.
		"Cancel the order for 2,000 M20 bolts from our usual supplier.",
		"Don't order 2,000 M20 bolts from our usual supplier at the last price.",
		"Do not order 2,000 M20 bolts from our usual supplier at the last price.",
		"Delete the quote for Coastal Developments for 12 PF-18 frames plus delivery, valid 30 days.",
		"Order 2,000 M20 bolts instead of the M24 bolts.",
		"What is arriving this week?",
		"Tell me a joke",
		"",
	],
)
def test_other_questions_and_other_numbers_get_the_fallback(asked: str) -> None:
	assert SCRIPT.match(asked) is None


def test_similarity_is_zero_when_numbers_or_codes_differ() -> None:
	assert similarity("order 2000 bolts", "order 2000 bolts") == 1
	assert similarity("order 500 bolts", "order 2000 bolts") == 0
	assert similarity("order 2000 m24 bolts", "order 2000 m20 bolts") == 0


def test_every_phrasing_matches_its_own_entry() -> None:
	for entry in SCRIPT.entries:
		for phrasing in entry.prompts:
			assert SCRIPT.match(phrasing).key == entry.key, phrasing


# A shortage check's `short` rows, as the tool returns them, for inputs taken from a result.
SHORT = [{"item": "410UB54", "short": 71.6, "unit": "m"}, {"item": "FAS-M20-60", "short": 174, "unit": ""}]


def test_every_scripted_tool_call_validates_against_the_current_schemas() -> None:
	steps = [step for entry in SCRIPT.entries for step in entry.steps if step.tool_calls]
	assert sum(len(step.tool_calls) for step in steps) == 9
	for step in steps:
		extra = {}
		if step.from_result:
			rows = [{field: row[key] for field, key in step.from_result.fields.items()} for row in SHORT]
			extra = {step.from_result.target: rows}
		for name, args in step.tool_calls:
			assert name in INPUTS, name
			INPUTS[name].model_validate({**args, **extra})


def test_every_tool_round_has_words_for_an_error() -> None:
	for entry in SCRIPT.entries:
		for before, after in zip(entry.steps, entry.steps[1:], strict=False):
			if before.tool_calls:
				assert after.if_error, entry.key
		assert not entry.steps[-1].tool_calls, entry.key


KNOWN = {"summary", "facts", "table", "assumed", "warnings", "error"}


def test_placeholders_are_ones_the_filler_knows() -> None:
	paths = {"totals.actual_qty", "totals.ordered_qty", "item_name", "item_code", "left_out"}
	for entry in SCRIPT.entries:
		for step in entry.steps:
			for name in placeholders(step.say) + placeholders(step.if_error or ""):
				assert name in KNOWN or name in paths or name.startswith(("fact ", "table ", "each ")), (
					f"{entry.key}: {name}"
				)


def test_the_script_never_names_replay_to_the_audience() -> None:
	text = json.dumps(DATA).casefold()
	for word in ("replay", "scripted", "recorded", "rehears"):
		assert word not in text.replace('"name"', "").replace("pause_ms", ""), word


RESULT = ToolResultBlock(
	"c1",
	{
		"summary": "4 open projects: 1 over budget.",
		"key_facts": ["First fact.", "Second fact."],
		"display": {"columns": ["Project", "Late"], "rows": [["Coastal", "15 days"], ["Harbour", "7 days"]]},
		"totals": {"actual_qty": 56.4, "stock_value": 8316.75},
		"warehouses": [
			{"warehouse": "Raw Steel Yard", "actual_qty": 38.4},
			{"warehouse": "WIP", "actual_qty": 18},
		],
		"warnings": ["Price is above the list price."],
	},
)


def test_fill_puts_the_tool_result_into_the_words() -> None:
	assert fill("{{summary}} {{fact 2}}", RESULT) == "4 open projects: 1 over budget. Second fact."
	assert fill("{{facts}}", RESULT) == "First fact. Second fact."
	assert fill("{{totals.actual_qty}} m worth ${{totals.stock_value}}", RESULT) == "56.4 m worth $8,316.75"
	assert (
		fill("{{table}}", RESULT)
		== "| Project | Late |\n|---|---|\n| Coastal | 15 days |\n| Harbour | 7 days |"
	)
	assert fill("{{table warehouses: warehouse=Warehouse, actual_qty=On hand}}", RESULT) == (
		"| Warehouse | On hand |\n|---|---|\n| Raw Steel Yard | 38.4 |\n| WIP | 18 |"
	)
	assert fill("{{warnings}}", RESULT) == "Price is above the list price."


def test_fill_leaves_a_missing_value_empty() -> None:
	assert fill("Done. {{assumed}}{{fact 9}}{{no.such.path}}", RESULT) == "Done."
	assert fill("{{table}}", None) == ""


def test_long_tables_are_cut_at_eight_rows() -> None:
	rows = [[str(n)] for n in range(11)]
	table = fill("{{table}}", ToolResultBlock("c", {"display": {"columns": ["N"], "rows": rows}}))
	assert table.count("\n| ") == 8
	assert table.endswith("3 more not shown.")


def test_each_repeats_its_words_for_every_row() -> None:
	result = ToolResultBlock(
		"c",
		{"rows": [{"name": "Alpha Ltd", "owed": {"total": 1250}}, {"name": "Beta Ltd"}, "not a row"]},
	)
	words = "Drafts:\n\n{{each rows: **[[name]]**\n> Kia ora [[ name ]], [[owed.total]]}}"
	assert fill(words, result) == (
		"Drafts:\n\n**Alpha Ltd**\n> Kia ora Alpha Ltd, 1,250\n\n**Beta Ltd**\n> Kia ora Beta Ltd,"
	)
	assert fill("{{each missing: [[name]]}}", result) == ""


def test_each_stops_at_five_rows_and_counts_the_rest() -> None:
	rows = [{"name": f"Customer {n}"} for n in range(7)]
	text = fill("{{each rows: [[name]]}}", ToolResultBlock("c", {"rows": rows}))
	assert text.split("\n\n") == [f"Customer {n}" for n in range(5)] + ["2 more not shown."]


OVERDUE = {
	"key_facts": [
		"3 invoices more than 30 days overdue, $185,795 in total, from 3 customers.",
		"Oldest: ACC-SINV-2026-00011 to Pukeko Construction Ltd, $30,763, due 20 Sep, 81 days overdue.",
		"Largest: Coastal Developments Ltd owes $140,300 on 1 invoice.",
	],
	"display": {
		"columns": ["Customer", "Overdue", "Oldest", "Invoices"],
		"rows": [
			["Coastal Developments Ltd", "$140,300", "51 days", "1"],
			["Pukeko Construction Ltd", "$30,763", "81 days", "1"],
			["Northbank Industrial Ltd", "$14,733", "51 days", "1"],
		],
	},
	"customers": [
		{
			"customer": "Coastal Developments Ltd",
			"name": "Coastal Developments Ltd",
			"invoices": ["ACC-SINV-2026-00013"],
			"overdue": "Invoice ACC-SINV-2026-00013 for $140,300 was due on 20 Oct and is 51 days overdue.",
		},
		{
			"customer": "Pukeko Construction Ltd",
			"name": "Pukeko Construction Ltd",
			"invoices": ["ACC-SINV-2026-00011"],
			"overdue": "Invoice ACC-SINV-2026-00011 for $30,763 was due on 20 Sep and is 81 days overdue.",
		},
		{
			"customer": "Northbank Industrial Ltd",
			"name": "Northbank Industrial Ltd",
			"invoices": ["ACC-SINV-2026-00014"],
			"overdue": "Invoice ACC-SINV-2026-00014 for $14,733 was due on 20 Oct and is 51 days overdue.",
		},
	],
}


def test_the_overdue_answer_drafts_a_named_reminder_for_each_customer() -> None:
	client = ReplayClient(SCRIPT)
	question = ask("Who owes us money more than 30 days overdue? Draft reminders.")
	first = play(client, [question])
	result = ToolResultBlock(first.tool_calls[0].id, OVERDUE)
	answer = play(client, [question, Message("assistant", first.tool_calls), Message("user", (result,))])
	text = answer.text
	for customer in OVERDUE["customers"]:
		name = customer["name"]
		assert f"**{name}**\n> Kia ora {name},\n> {customer['overdue']} Could you" in text
	assert text.count("> Ngā mihi, Tasman Ridge Structures Ltd") == 3
	assert "[" not in text and "<" not in text
	assert "nothing has been saved or sent" in text
	assert text.index("| Coastal Developments Ltd |") < text.index("**Coastal Developments Ltd**")


def ask(text: str) -> Message:
	return Message("user", (TextBlock("<foreman_context>page</foreman_context>"), TextBlock(text)))


def play(client: ReplayClient, messages: list[Message]):
	streamed: list[str] = []
	turn = client.stream_turn(
		system="s",
		messages=messages,
		tools=[],
		on_text=streamed.append,
		on_reset=lambda: None,
		should_stop=lambda: False,
	)
	assert "".join(streamed) == turn.text
	return turn


def test_the_client_calls_the_tool_then_quotes_its_result() -> None:
	heard: list[tuple[str, str | None]] = []
	client = ReplayClient(SCRIPT, on_play=lambda asked, key: heard.append((asked, key)))
	question = ask("Which projects are over budget or running late?")
	first = play(client, [question])
	assert first.stop_reason == "tool_use"
	assert [(call.name, call.input) for call in first.tool_calls] == [("get_project_health", {})]
	answer = play(
		client,
		[
			question,
			Message("assistant", first.tool_calls),
			Message("user", (ToolResultBlock(first.tool_calls[0].id, RESULT.content),)),
		],
	)
	assert answer.stop_reason == "end_turn"
	assert answer.text.startswith("4 open projects: 1 over budget.\n\n| Project | Late |")
	assert heard == [("Which projects are over budget or running late?", "project-health")]


def test_a_refused_tool_gets_the_scripted_refusal() -> None:
	client = ReplayClient(SCRIPT)
	question = ask("Who owes us money more than 30 days overdue? Draft reminders.")
	first = play(client, [question])
	refused = ToolResultBlock(first.tool_calls[0].id, {"error": "failed", "message": "No access."}, True)
	answer = play(client, [question, Message("assistant", first.tool_calls), Message("user", (refused,))])
	assert answer.text.startswith("You don't have access to sales invoices in ERPNext")
	assert answer.tool_calls == ()


def test_an_unknown_question_gets_the_fallback_without_a_tool_call() -> None:
	heard: list[tuple[str, str | None]] = []
	client = ReplayClient(SCRIPT, on_play=lambda asked, key: heard.append((asked, key)))
	turn = play(client, [ask("What's the weather like?")])
	assert turn.text == SCRIPT.fallback
	assert turn.tool_calls == ()
	assert heard == [("What's the weather like?", None)]


def test_each_tool_call_gets_its_own_id() -> None:
	client = ReplayClient(SCRIPT)
	ids = {play(client, [ask("How much 310UB40 do we have and where?")]).tool_calls[0].id for _ in range(3)}
	assert len(ids) == 3
	assert all(isinstance(call_id, str) for call_id in ids)


def test_a_stop_ends_the_reply_part_way() -> None:
	client = ReplayClient(ReplayScript.from_data({**DATA, "fallback": "one two three four five six seven"}))
	streamed: list[str] = []
	turn = client.stream_turn(
		system="s",
		messages=[ask("nothing like the script")],
		tools=[],
		on_text=streamed.append,
		on_reset=lambda: None,
		should_stop=lambda: len(streamed) >= 1,
	)
	assert turn.stop_reason == "stopped"
	assert turn.text == "one two three "


def test_tool_calls_are_neutral_blocks() -> None:
	client = ReplayClient(SCRIPT)
	call = play(client, [ask("Order 2,000 M20 bolts from our usual supplier at the last price.")]).tool_calls[
		0
	]
	assert isinstance(call, ToolCallBlock)
	assert call.input == {"lines": [{"item": "M20 bolts", "quantity": 2000}]}


def bom_turn(short: list[dict]) -> list[Message]:
	"""An earlier turn in the conversation: the shortage check and its result."""
	call = ToolCallBlock("b1", "check_bom_shortage", {"item": "PF-18", "quantity": 20})
	return [
		ask("Can we build 20 PF-18 portal frames this week? What are we short of?"),
		Message("assistant", (call,)),
		Message("user", (ToolResultBlock("b1", {"short": short}),)),
		Message("assistant", (TextBlock("Short of 2."),)),
	]


def test_the_material_request_takes_its_lines_from_the_shortage_check() -> None:
	client = ReplayClient(SCRIPT)
	question = ask("Raise a material request for those shortages against the Harbour project.")
	turn = play(client, [*bom_turn(SHORT), question])
	assert [(call.name, call.input) for call in turn.tool_calls] == [
		(
			"propose_material_request",
			{
				"purpose": "purchase",
				"project": "Harbour Warehouse",
				"lines": [{"item": "410UB54", "quantity": 71.6}, {"item": "FAS-M20-60", "quantity": 174}],
			},
		)
	]


def test_the_material_request_without_a_shortage_check_asks_for_one() -> None:
	client = ReplayClient(SCRIPT)
	turn = play(client, [ask("Raise a material request for those shortages against the Harbour project.")])
	assert turn.tool_calls == ()
	assert turn.text.startswith("I need the shortages first.")
	assert play(client, [ask("Raise a material request for those shortages against the Harbour project.")])


def test_table_cells_keep_pipes_and_line_breaks_inside_the_cell() -> None:
	result = ToolResultBlock("c", {"display": {"columns": ["A|B"], "rows": [["x | y\nz"]]}})
	assert fill("{{table}}", result) == "| A\\|B |\n|---|\n| x \\| y z |"


@pytest.mark.parametrize(
	("roles", "suggested"),
	[
		(
			["Purchase User"],
			"I can't answer that one just now. Try asking \"Order 2,000 M20 bolts from our usual supplier at "
			'the last price."',
		),
		(
			["System Manager"],
			'I can\'t answer that one just now. Try asking "Which projects are over budget or running late?", '
			'"Who owes us money more than 30 days overdue?" or "Quote Coastal Developments for 12 PF-18 '
			'frames plus delivery, valid 30 days."',
		),
	],
)
def test_the_fallback_suggests_only_the_askers_own_prompts_the_script_answers(
	roles: list[str], suggested: str
) -> None:
	client = ReplayClient(SCRIPT, suggestions=tuple(role_prompts(roles)))
	assert play(client, [ask("What's the weather like?")]).text == suggested


def test_the_fallback_without_answerable_prompts_suggests_nothing() -> None:
	assert SCRIPT.fallback_for(["What is arriving this week?"]) == "I can't answer that one just now."


def _heat_words() -> str:
	entry = next(entry for entry in DATA["entries"] if entry["name"] == "trace-heat-recall")
	return entry["steps"][1]["say"]


def test_the_heat_recall_says_what_was_left_out_and_nothing_when_all_was_read() -> None:
	content = {"summary": "Heat HR24117.", "key_facts": ["Fact."]}
	ending = "From the heat's batch and every stock movement that carried it."
	full = fill(_heat_words(), ToolResultBlock("c", content))
	assert f"Fact.\n\n{ending}" in full and "\n\n\n" not in full
	note = "Left out: project names, because you don't have permission to read Project in ERPNext."
	withheld = fill(_heat_words(), ToolResultBlock("c", {**content, "left_out": note}))
	assert f"Fact.\n\n{note}\n\n{ending}" in withheld
