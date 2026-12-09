from datetime import UTC, datetime, timedelta, timezone

import pytest

from foreman.agent import events
from foreman.agent.events import TurnEvents, iso_utc

STARTED = datetime(2026, 12, 10, 3, 14, 0, tzinfo=UTC)


def make_turn() -> TurnEvents:
	return TurnEvents("ses_1", "turn_1")


def test_envelope_carries_version_session_turn_seq_and_type() -> None:
	event = make_turn().text_delta("hello ")
	assert {key: event[key] for key in events.ENVELOPE_KEYS} == {
		"v": 1,
		"session": "ses_1",
		"turn": "turn_1",
		"seq": 1,
		"type": "text_delta",
	}
	assert event["text"] == "hello "


def test_seq_starts_at_one_and_rises_by_one_across_event_types() -> None:
	turn = make_turn()
	sequence = [
		turn.turn_started(client_ref="c1", user_text="hi", page=None, started_at=STARTED, server_now=STARTED),
		turn.text_delta("h"),
		turn.text_delta("i"),
		turn.turn_completed(text="hi", ended_at=STARTED),
	]
	assert [event["seq"] for event in sequence] == [1, 2, 3, 4]
	assert turn.last_seq == 4


def test_each_turn_numbers_its_own_events() -> None:
	first, second = TurnEvents("s", "t1"), TurnEvents("s", "t2")
	first.text_delta("a")
	first.text_delta("b")
	assert second.text_delta("c")["seq"] == 1


def test_turn_started_fields() -> None:
	page = {"view": "form", "doctype": "Project", "docname": "PROJ-0003", "route": "/app/project/PROJ-0003"}
	event = make_turn().turn_started(
		client_ref="c1",
		user_text="hello from the yard",
		page=page,
		started_at=STARTED,
		server_now=STARTED + timedelta(seconds=1),
	)
	assert event["type"] == "turn_started"
	assert event["client_ref"] == "c1"
	assert event["user_text"] == "hello from the yard"
	assert event["page"] == page
	assert event["started_at"] == "2026-12-10T03:14:00.000Z"
	assert event["server_now"] == "2026-12-10T03:14:01.000Z"


def test_turn_completed_defaults_to_no_refs_and_zero_usage() -> None:
	event = make_turn().turn_completed(text="done", ended_at=STARTED)
	assert event["type"] == "turn_completed"
	assert event["text"] == "done"
	assert event["refs"] == []
	assert event["usage"] == {
		"input_tokens": 0,
		"output_tokens": 0,
		"cache_read_tokens": 0,
		"cache_write_tokens": 0,
	}
	assert event["ended_at"] == "2026-12-10T03:14:00.000Z"


def test_turn_failed_carries_the_contract_fields() -> None:
	turn = make_turn()
	turn.text_delta("hello ")
	event = turn.turn_failed(
		code="internal",
		message="Foreman hit an unexpected error and stopped. Try again.",
		retryable=True,
		text="hello ",
		ended_at=STARTED,
	)
	fields = {key: value for key, value in event.items() if key not in events.ENVELOPE_KEYS}
	assert event["type"] == "turn_failed"
	assert event["seq"] == 2
	assert fields == {
		"code": "internal",
		"message": "Foreman hit an unexpected error and stopped. Try again.",
		"retryable": True,
		"text": "hello ",
		"ended_at": "2026-12-10T03:14:00.000Z",
	}


def test_unknown_event_type_is_refused_without_using_a_seq() -> None:
	turn = make_turn()
	with pytest.raises(ValueError):
		turn.build("turn_exploded")
	assert turn.text_delta("x")["seq"] == 1


def test_fields_cannot_overwrite_the_envelope() -> None:
	with pytest.raises(ValueError):
		make_turn().build("text_delta", seq=99, text="x")


def test_session_and_turn_are_required() -> None:
	with pytest.raises(ValueError):
		TurnEvents("", "turn_1")


def test_times_are_converted_to_utc() -> None:
	auckland = timezone(timedelta(hours=13))
	assert iso_utc(datetime(2026, 12, 10, 16, 14, tzinfo=auckland)) == "2026-12-10T03:14:00.000Z"


def test_naive_times_are_refused() -> None:
	with pytest.raises(ValueError):
		iso_utc(datetime(2026, 12, 10, 3, 14))
