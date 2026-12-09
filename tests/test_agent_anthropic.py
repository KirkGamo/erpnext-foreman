"""`AnthropicClient` against the real SDK, served from a fake HTTP transport instead of the network."""

import json
from collections.abc import Callable
from typing import Any

import anthropic
import httpx2
import pytest

from foreman.agent.anthropic_client import FALLBACK_BETA, MAX_OUTPUT_TOKENS, AnthropicClient
from foreman.agent.llm import (
	AssistantTurn,
	LLMRateLimited,
	LLMUnavailable,
	Message,
	TextBlock,
	ToolCallBlock,
	ToolResultBlock,
	Usage,
)

TOOLS = [
	{
		"name": "get_stock",
		"description": "Stock on hand for one item.",
		"input_schema": {"type": "object", "properties": {"item_code": {"type": "string"}}},
	}
]
USER = Message(
	"user", (TextBlock("<foreman_context>\nnow: x\n</foreman_context>"), TextBlock("Stock of M20?"))
)


def sse(*events: dict[str, Any]) -> bytes:
	return "".join(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in events).encode()


def message_start(model: str = "claude-opus-5-5", **usage: int) -> dict[str, Any]:
	return {
		"type": "message_start",
		"message": {
			"id": "msg_1",
			"type": "message",
			"role": "assistant",
			"model": model,
			"content": [],
			"stop_reason": None,
			"stop_sequence": None,
			"usage": {"input_tokens": 0, "output_tokens": 0, **usage},
		},
	}


def block(index: int, content_block: dict[str, Any], *deltas: dict[str, Any]) -> list[dict[str, Any]]:
	return [
		{"type": "content_block_start", "index": index, "content_block": content_block},
		*({"type": "content_block_delta", "index": index, "delta": delta} for delta in deltas),
		{"type": "content_block_stop", "index": index},
	]


def text_block(index: int, *pieces: str) -> list[dict[str, Any]]:
	return block(index, {"type": "text", "text": ""}, *({"type": "text_delta", "text": p} for p in pieces))


def thinking_block(index: int, signature: str) -> list[dict[str, Any]]:
	return block(
		index,
		{"type": "thinking", "thinking": "", "signature": ""},
		{"type": "signature_delta", "signature": signature},
	)


def tool_block(index: int, call_id: str, name: str, tool_input: dict[str, Any]) -> list[dict[str, Any]]:
	return block(
		index,
		{"type": "tool_use", "id": call_id, "name": name, "input": {}},
		{"type": "input_json_delta", "partial_json": json.dumps(tool_input)},
	)


def ending(stop_reason: str, output_tokens: int = 0) -> list[dict[str, Any]]:
	return [
		{
			"type": "message_delta",
			"delta": {"stop_reason": stop_reason, "stop_sequence": None},
			"usage": {"output_tokens": output_tokens},
		},
		{"type": "message_stop"},
	]


class FakeAPI:
	"""Answers every request with the next prepared response and keeps what was sent."""

	def __init__(self, *responses: httpx2.Response | Callable[[], httpx2.Response]) -> None:
		self.responses = list(responses)
		self.requests: list[httpx2.Request] = []

	def __call__(self, request: httpx2.Request) -> httpx2.Response:
		self.requests.append(request)
		response = self.responses.pop(0)
		return response() if callable(response) else response

	@property
	def body(self) -> dict[str, Any]:
		return json.loads(self.requests[-1].content)


def stream_response(*events: dict[str, Any], error: dict[str, Any] | None = None) -> httpx2.Response:
	body = sse(*events)
	if error is not None:
		body += f"event: error\ndata: {json.dumps({'type': 'error', 'error': error})}\n\n".encode()
	return httpx2.Response(200, headers={"content-type": "text/event-stream"}, content=body)


def error_response(status: int, error_type: str, headers: dict[str, str] | None = None) -> httpx2.Response:
	return httpx2.Response(
		status, headers=headers or {}, json={"type": "error", "error": {"type": error_type, "message": "no"}}
	)


def make_client(api: FakeAPI, **kwargs: Any) -> AnthropicClient:
	http_client = anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(api))
	return AnthropicClient(api_key="test-key", max_retries=0, http_client=http_client, **kwargs)


class Calls:
	def __init__(self, stop_after_text: int | None = None) -> None:
		self.text: list[str] = []
		self.resets = 0
		self.stop_after_text = stop_after_text

	def on_text(self, text: str) -> None:
		self.text.append(text)

	def on_reset(self) -> None:
		self.resets += 1

	def should_stop(self) -> bool:
		return self.stop_after_text is not None and len(self.text) >= self.stop_after_text


def call(
	client: AnthropicClient,
	messages: tuple[Message, ...] = (USER,),
	calls: Calls | None = None,
	**kwargs: Any,
) -> tuple[AssistantTurn, Calls]:
	calls = calls or Calls()
	reply = client.stream_turn(
		system="You are Foreman.",
		messages=messages,
		tools=TOOLS,
		on_text=calls.on_text,
		on_reset=calls.on_reset,
		should_stop=calls.should_stop,
		**kwargs,
	)
	return reply, calls


def test_request_uses_adaptive_thinking_caching_and_fallbacks() -> None:
	api = FakeAPI(stream_response(message_start(), *text_block(0, "Hi"), *ending("end_turn")))
	call(make_client(api, model="claude-opus-5-5", effort="low"), timeout=42.0)
	body = api.body
	assert body["model"] == "claude-opus-5-5"
	assert body["max_tokens"] == MAX_OUTPUT_TOKENS
	assert body["stream"] is True
	assert body["system"] == [
		{"type": "text", "text": "You are Foreman.", "cache_control": {"type": "ephemeral"}}
	]
	assert body["tools"] == TOOLS
	assert body["thinking"] == {"type": "adaptive"}
	assert body["output_config"] == {"effort": "low"}
	assert body["cache_control"] == {"type": "ephemeral"}
	assert body["fallbacks"] == "default"
	assert body["messages"] == [
		{
			"role": "user",
			"content": [
				{"type": "text", "text": "<foreman_context>\nnow: x\n</foreman_context>"},
				{"type": "text", "text": "Stock of M20?"},
			],
		}
	]
	headers = api.requests[-1].headers
	assert headers["anthropic-beta"] == FALLBACK_BETA
	# The key passed to the constructor is what authenticates, whichever header the SDK puts it in.
	assert "test-key" in headers.get("x-api-key", "") + headers.get("authorization", "")
	assert headers["x-stainless-timeout"] == "42.0"


def test_fallbacks_can_be_turned_off() -> None:
	api = FakeAPI(stream_response(message_start(), *text_block(0, "Hi"), *ending("end_turn")))
	call(make_client(api, fallbacks=False))
	assert "fallbacks" not in api.body
	assert "anthropic-beta" not in api.requests[-1].headers


def test_request_is_the_same_bytes_for_the_same_conversation() -> None:
	reply = [{"type": "text", "text": "Hi"}]
	responses = [
		stream_response(message_start(), *text_block(0, "Hi"), *ending("end_turn")) for _ in range(2)
	]
	api = FakeAPI(*responses)
	client = make_client(api)
	history = (USER, Message("assistant", (TextBlock("Hi"),), raw=reply), USER)
	call(client, history)
	call(client, history)
	assert api.requests[0].content == api.requests[1].content


def test_streams_text_and_maps_the_final_message() -> None:
	api = FakeAPI(
		stream_response(
			message_start(input_tokens=120, cache_read_input_tokens=3000, cache_creation_input_tokens=40),
			*thinking_block(0, "sig-1"),
			*text_block(1, "Checking ", "stock."),
			*tool_block(2, "toolu_1", "get_stock", {"item_code": "M20"}),
			*ending("tool_use", output_tokens=55),
		)
	)
	reply, calls = call(make_client(api))
	assert calls.text == ["Checking ", "stock."]
	assert calls.resets == 0
	assert reply.text == "Checking stock."
	assert reply.tool_calls == (ToolCallBlock("toolu_1", "get_stock", {"item_code": "M20"}),)
	assert reply.stop_reason == "tool_use"
	assert reply.usage == Usage(
		input_tokens=120, output_tokens=55, cache_read_tokens=3000, cache_write_tokens=40
	)
	assert reply.model == "claude-opus-5-5"
	assert reply.raw == [
		{"type": "thinking", "thinking": "", "signature": "sig-1"},
		{"type": "text", "text": "Checking stock."},
		{"type": "tool_use", "id": "toolu_1", "name": "get_stock", "input": {"item_code": "M20"}},
	]


def test_raw_is_replayed_verbatim_and_tool_results_go_back_together() -> None:
	raw = [
		{"type": "thinking", "thinking": "", "signature": "sig-1"},
		{"type": "tool_use", "id": "toolu_1", "name": "get_stock", "input": {"item_code": "M20"}},
		{"type": "tool_use", "id": "toolu_2", "name": "get_stock", "input": {"item_code": "M24"}},
	]
	assistant = Message(
		"assistant",
		(ToolCallBlock("toolu_1", "get_stock", {"item_code": "M20"}),),
		raw=raw,
	)
	results = Message(
		"user",
		(
			ToolResultBlock("toolu_1", {"qty": 3, "uom": "Nos"}),
			ToolResultBlock("toolu_2", "No permission", True),
		),
	)
	api = FakeAPI(stream_response(message_start(), *text_block(0, "Done"), *ending("end_turn")))
	call(make_client(api), (USER, assistant, results))
	sent = api.body["messages"]
	assert sent[1] == {"role": "assistant", "content": raw}
	assert sent[2] == {
		"role": "user",
		"content": [
			{"type": "tool_result", "tool_use_id": "toolu_1", "content": '{"qty":3,"uom":"Nos"}'},
			{"type": "tool_result", "tool_use_id": "toolu_2", "content": "No permission", "is_error": True},
		],
	}


def test_assistant_message_without_raw_is_built_from_its_blocks() -> None:
	assistant = Message(
		"assistant", (TextBlock("Looking"), ToolCallBlock("c1", "get_stock", {"item_code": "M20"}))
	)
	results = Message("user", (ToolResultBlock("c1", {"qty": 1}),))
	api = FakeAPI(stream_response(message_start(), *text_block(0, "Done"), *ending("end_turn")))
	call(make_client(api), (USER, assistant, results))
	assert api.body["messages"][1]["content"] == [
		{"type": "text", "text": "Looking"},
		{"type": "tool_use", "id": "c1", "name": "get_stock", "input": {"item_code": "M20"}},
	]


@pytest.mark.parametrize(
	("api_reason", "expected"),
	[
		("end_turn", "end_turn"),
		("max_tokens", "max_tokens"),
		("refusal", "refusal"),
		("pause_turn", "other"),
		("stop_sequence", "other"),
		("model_context_window_exceeded", "other"),
	],
)
def test_stop_reasons_map_onto_the_contract(api_reason: str, expected: str) -> None:
	api = FakeAPI(stream_response(message_start(), *text_block(0, "Hi"), *ending(api_reason)))
	reply, _ = call(make_client(api))
	assert reply.stop_reason == expected


def test_should_stop_closes_the_stream_and_keeps_the_partial_text() -> None:
	api = FakeAPI(
		stream_response(
			message_start(input_tokens=10),
			*text_block(0, "one ", "two ", "three"),
			*ending("end_turn", output_tokens=9),
		)
	)
	reply, calls = call(make_client(api), calls=Calls(stop_after_text=1))
	assert calls.text == ["one "]
	assert reply.stop_reason == "stopped"
	assert reply.text == "one "
	assert reply.tool_calls == ()
	assert reply.usage.input_tokens == 10


def test_mid_reply_fallback_keeps_the_text_and_drops_the_declined_reasoning() -> None:
	api = FakeAPI(
		stream_response(
			message_start(),
			*thinking_block(0, "declined-sig"),
			*text_block(1, "The stock "),
			*block(
				2,
				{"type": "fallback", "from": {"model": "claude-opus-5-5"}, "to": {"model": "claude-opus-5"}},
			),
			*thinking_block(3, "fallback-sig"),
			*text_block(4, "is 12."),
			*ending("end_turn"),
		)
	)
	reply, calls = call(make_client(api))
	assert calls.resets == 0
	assert "".join(calls.text) == reply.text == "The stock is 12."
	assert reply.raw == [
		{"type": "text", "text": "The stock "},
		{"type": "fallback", "from": {"model": "claude-opus-5-5"}, "to": {"model": "claude-opus-5"}},
		{"type": "thinking", "thinking": "", "signature": "fallback-sig"},
		{"type": "text", "text": "is 12."},
	]


def test_rate_limit_is_raised_with_retry_after() -> None:
	api = FakeAPI(error_response(429, "rate_limit_error", {"retry-after": "7"}))
	with pytest.raises(LLMRateLimited) as raised:
		call(make_client(api))
	assert raised.value.retry_after == 7.0


@pytest.mark.parametrize(("status", "error_type"), [(500, "api_error"), (529, "overloaded_error")])
def test_server_errors_are_unavailable(status: int, error_type: str) -> None:
	with pytest.raises(LLMUnavailable):
		call(make_client(FakeAPI(error_response(status, error_type))))


def test_connection_failure_is_unavailable() -> None:
	def refuse() -> httpx2.Response:
		raise httpx2.ConnectError("no route to host")

	with pytest.raises(LLMUnavailable):
		call(make_client(FakeAPI(refuse)))


def test_error_in_the_middle_of_the_stream_is_unavailable() -> None:
	api = FakeAPI(
		stream_response(
			message_start(), *text_block(0, "Partial"), error={"type": "overloaded_error", "message": "busy"}
		)
	)
	calls = Calls()
	with pytest.raises(LLMUnavailable):
		call(make_client(api), calls=calls)
	assert calls.text == ["Partial"]


def test_a_bad_request_is_not_disguised_as_an_outage() -> None:
	with pytest.raises(anthropic.BadRequestError):
		call(make_client(FakeAPI(error_response(400, "invalid_request_error"))))


def test_api_key_is_required() -> None:
	with pytest.raises(ValueError):
		AnthropicClient(api_key="")
