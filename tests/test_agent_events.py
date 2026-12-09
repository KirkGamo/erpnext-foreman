import pytest

from foreman.agent.events import ENVELOPE_KEYS, TurnEvents, action_updated


def test_action_updated_carries_the_whole_action_and_no_sequence() -> None:
	action = {"id": "act_1", "status": "executed"}
	event = action_updated("ses_1", "turn_1", action)
	assert event["type"] == "action_updated"
	assert event["seq"] is None
	assert (event["session"], event["turn"], event["action"]) == ("ses_1", "turn_1", action)
	with pytest.raises(ValueError):
		action_updated("", "turn_1", action)


def fields(event: dict) -> dict:
	return {key: value for key, value in event.items() if key not in ENVELOPE_KEYS}


def test_running_activity_has_no_result_fields() -> None:
	event = TurnEvents("s", "t").activity(call_id="c1", state="running", label="Checking stock for M20")
	assert event["type"] == "activity"
	assert fields(event) == {"call_id": "c1", "state": "running", "label": "Checking stock for M20"}


def test_finished_activity_carries_summary_trace_and_refs() -> None:
	trace = {
		"doctype": "Bin",
		"report": None,
		"filters": [],
		"row_count": 1,
		"total_count": 1,
		"list_route": None,
	}
	event = TurnEvents("s", "t").activity(
		call_id="c1", state="done", label="Checking stock", summary="Checked stock for M20", trace=trace
	)
	assert fields(event) == {
		"call_id": "c1",
		"state": "done",
		"label": "Checking stock",
		"summary": "Checked stock for M20",
		"trace": trace,
		"refs": [],
	}


def test_unknown_activity_state_is_refused() -> None:
	with pytest.raises(ValueError):
		TurnEvents("s", "t").activity(call_id="c1", state="paused", label="x")


def test_text_reset_and_action_proposed() -> None:
	turn = TurnEvents("s", "t")
	reset = turn.text_reset("Earlier text")
	proposed = turn.action_proposed({"id": "act_1", "status": "pending"})
	assert (reset["type"], reset["seq"], fields(reset)) == ("text_reset", 1, {"text": "Earlier text"})
	assert (proposed["type"], proposed["seq"]) == ("action_proposed", 2)
	assert fields(proposed) == {"action": {"id": "act_1", "status": "pending"}}
