import json

import pytest

from foreman.agent.llm import (
	LLMRateLimited,
	LLMUnavailable,
	Message,
	ScriptedClient,
	ScriptedTurn,
	ScriptExhausted,
	TextBlock,
	ToolCallBlock,
	ToolResultBlock,
	Usage,
)

TOOLS = ({"name": "get_stock", "description": "Stock.", "input_schema": {"type": "object"}},)


def user(text: str) -> Message:
	return Message("user", (TextBlock("<foreman_context>\n</foreman_context>"), TextBlock(text)))


class Recorder:
	def __init__(self, stop_after: int | None = None) -> None:
		self.calls: list[object] = []
		self.stop_after = stop_after

	def on_text(self, text: str) -> None:
		self.calls.append(text)

	def on_reset(self) -> None:
		self.calls.append("<reset>")

	def should_stop(self) -> bool:
		return self.stop_after is not None and len(self.calls) >= self.stop_after


def play(client: ScriptedClient, messages: tuple[Message, ...], recorder: Recorder | None = None):
	recorder = recorder or Recorder()
	reply = client.stream_turn(
		system="sys",
		messages=messages,
		tools=TOOLS,
		on_text=recorder.on_text,
		on_reset=recorder.on_reset,
		should_stop=recorder.should_stop,
		timeout=30.0,
	)
	return reply, recorder


def test_message_round_trips_through_json() -> None:
	message = Message(
		"assistant",
		(TextBlock("Checking"), ToolCallBlock("c1", "get_stock", {"item_code": "M20"})),
		raw=[{"type": "thinking", "thinking": "", "signature": "s"}],
	)
	results = Message("user", (ToolResultBlock("c1", {"qty": 3}, False), ToolResultBlock("c2", "nope", True)))
	for original in (message, results):
		assert Message.from_dict(json.loads(json.dumps(original.to_dict()))) == original


def test_usage_adds_and_counts_everything_but_cache_reads() -> None:
	total = Usage(10, 5, 100, 7) + Usage(1, 2, 3, 4)
	assert total == Usage(11, 7, 103, 11)
	assert total.counted_tokens == 11 + 7 + 11
	assert total.as_dict() == {
		"input_tokens": 11,
		"output_tokens": 7,
		"cache_read_tokens": 103,
		"cache_write_tokens": 11,
	}


def test_plain_turns_stream_their_chunks_and_record_the_request() -> None:
	client = ScriptedClient([ScriptedTurn(chunks=("Hello ", "there"), usage=Usage(3, 2))])
	messages = (user("hi"),)
	reply, recorder = play(client, messages)
	assert recorder.calls == ["Hello ", "there"]
	assert reply.text == "Hello there"
	assert reply.stop_reason == "end_turn"
	assert reply.usage == Usage(3, 2)
	assert client.requests[0].system == "sys"
	assert client.requests[0].messages == messages
	assert client.requests[0].tools == TOOLS
	assert client.requests[0].timeout == 30.0


def test_tool_calls_default_to_tool_use() -> None:
	client = ScriptedClient([ScriptedTurn(tool_calls=(ToolCallBlock("c1", "get_stock", {}),))])
	reply, _ = play(client, (user("hi"),))
	assert reply.stop_reason == "tool_use"
	assert reply.tool_calls == (ToolCallBlock("c1", "get_stock", {}),)


def test_reset_withdraws_earlier_chunks() -> None:
	client = ScriptedClient([ScriptedTurn(chunks=("Sorry, I ", {"reset": True}, "Here it is"))])
	reply, recorder = play(client, (user("hi"),))
	assert recorder.calls == ["Sorry, I ", "<reset>", "Here it is"]
	assert reply.text == "Here it is"


def test_should_stop_is_honoured_between_chunks() -> None:
	client = ScriptedClient([ScriptedTurn(chunks=("one ", "two ", "three"))])
	reply, recorder = play(client, (user("hi"),), Recorder(stop_after=2))
	assert recorder.calls == ["one ", "two "]
	assert reply.stop_reason == "stopped"
	assert reply.text == "one two "


@pytest.mark.parametrize(
	("error", "expected"),
	[("unavailable", LLMUnavailable), ("rate_limited", LLMRateLimited), ("crash", RuntimeError)],
)
def test_scripted_errors_are_raised_after_the_chunks(error: str, expected: type[Exception]) -> None:
	client = ScriptedClient([ScriptedTurn(chunks=("partial",), error=error, retry_after=9)])
	recorder = Recorder()
	with pytest.raises(expected) as raised:
		play(client, (user("hi"),), recorder)
	assert recorder.calls == ["partial"]
	if error == "rate_limited":
		assert raised.value.retry_after == 9


def test_running_out_of_script_is_an_error() -> None:
	with pytest.raises(ScriptExhausted):
		play(ScriptedClient([]), (user("hi"),))


def test_loads_from_json_data_and_picks_a_script_by_the_typed_text() -> None:
	data = json.loads(
		json.dumps(
			{
				"scripts": [
					{
						"match": "portal frames",
						"turns": [
							{
								"tool_calls": [
									{"id": "c1", "name": "get_stock", "input": {"item_code": "PF-18"}}
								]
							},
							{
								"chunks": ["Yes, ", "you can."],
								"usage": {"input_tokens": 9, "output_tokens": 4},
							},
						],
					},
					{"turns": [{"text": "I can only answer the scripted questions."}]},
				]
			}
		)
	)
	client = ScriptedClient.from_data(data)
	first, _ = play(client, (user("Can we build 20 PORTAL FRAMES this week?"),))
	assert first.tool_calls[0].input == {"item_code": "PF-18"}
	follow_up = (
		user("Can we build 20 PORTAL FRAMES this week?"),
		Message("assistant", first.tool_calls),
		Message("user", (ToolResultBlock("c1", {"qty": 40}),)),
	)
	second, _ = play(client, follow_up)
	assert second.text == "Yes, you can."
	assert second.usage == Usage(9, 4)
	other, _ = play(client, (user("What is the weather?"),))
	assert other.text == "I can only answer the scripted questions."


def test_matching_is_on_what_the_user_typed_not_the_context_block() -> None:
	client = ScriptedClient.from_data({"scripts": [{"match": "foreman_context", "turns": [{"text": "x"}]}]})
	with pytest.raises(LLMUnavailable):
		play(client, (user("hello"),))


def test_unknown_stop_reason_in_data_is_refused() -> None:
	with pytest.raises(ValueError):
		ScriptedClient.from_data([{"text": "x", "stop_reason": "paused"}])
