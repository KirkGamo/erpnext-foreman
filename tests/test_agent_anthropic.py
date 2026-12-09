"""`AnthropicClient` against the real SDK, served from a fake HTTP transport instead of the network."""

import json
from collections.abc import Callable
from typing import Any

import anthropic
import httpx2
import pytest

from foreman.agent.anthropic_client import (
	FALLBACK_BETA,
	MAX_OUTPUT_TOKENS,
	AnthropicClient,
	to_api_message,
)
from foreman.agent.llm import (
	AssistantTurn,
	LLMNotConfigured,
	LLMRateLimited,
	LLMUnavailable,
	Message,
	TextBlock,
	ToolCallBlock,
	ToolResultBlock,
	Usage,
)
from foreman.agent.loop import Limits, run_turn
from foreman.agent.retry import WAIT_SLICE_SECONDS
from foreman.agent.tooling import ToolRegistry, UserContext
from tests.fakes.store import FakeClock, MemoryStore

LOOP_USER = UserContext(
	"jo@example.com", "Jo Bloggs", ("Stock User",), "Tasman Ridge", "NZD", "Pacific/Auckland"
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


class FakeTime:
	"""`sleep` moves `monotonic` on instead of waiting."""

	def __init__(self) -> None:
		self.now = 0.0
		self.slept: list[float] = []

	def monotonic(self) -> float:
		return self.now

	def sleep(self, seconds: float) -> None:
		self.slept.append(seconds)
		self.now += seconds


def make_client(api: FakeAPI, clock: FakeTime | None = None, **kwargs: Any) -> AnthropicClient:
	clock = clock or FakeTime()
	http_client = anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(api))
	return AnthropicClient(
		api_key="test-key", http_client=http_client, sleep=clock.sleep, monotonic=clock.monotonic, **kwargs
	)


class Calls:
	def __init__(self, stop_after_text: int | None = None, stop_after_checks: int | None = None) -> None:
		self.text: list[str] = []
		self.resets = 0
		self.checks = 0
		self.stop_after_text = stop_after_text
		self.stop_after_checks = stop_after_checks

	def on_text(self, text: str) -> None:
		self.text.append(text)

	def on_reset(self) -> None:
		self.resets += 1

	def should_stop(self) -> bool:
		self.checks += 1
		if self.stop_after_checks is not None and self.checks > self.stop_after_checks:
			return True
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
	assert body["thinking"] == {"type": "adaptive", "display": "summarized"}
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


@pytest.mark.parametrize(
	("kwargs", "sent"),
	[
		({}, True),
		({"fallbacks": False}, False),
		({"base_url": "https://api.anthropic.com/"}, True),
		({"base_url": "https://llm-proxy.example.test"}, False),
		({"base_url": "https://llm-proxy.example.test", "fallbacks": True}, True),
	],
)
def test_fallbacks_follow_the_setting_and_the_host(kwargs: dict[str, Any], sent: bool) -> None:
	api = FakeAPI(stream_response(message_start(), *text_block(0, "Hi"), *ending("end_turn")))
	call(make_client(api, **kwargs))
	assert ("fallbacks" in api.body) is sent
	assert (api.requests[-1].headers.get("anthropic-beta") == FALLBACK_BETA) is sent
	if "base_url" in kwargs:
		assert api.requests[-1].url.host == httpx2.URL(kwargs["base_url"]).host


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


def ok() -> httpx2.Response:
	return stream_response(message_start(), *text_block(0, "Hi"), *ending("end_turn"))


def run_loop(client: AnthropicClient, store: MemoryStore, turn_id: str):
	return run_turn(
		session_id="ses_1",
		turn_id=turn_id,
		user=LOOP_USER,
		system="You are Foreman.",
		user_text="Stock of M20?",
		page=None,
		llm=client,
		registry=ToolRegistry(),
		store=store,
		emit=lambda event: None,
		limits=Limits(),
		clock=FakeClock(),
	)


# Errors and retries


def test_rate_limit_then_success_retries_after_the_wait() -> None:
	clock = FakeTime()
	api = FakeAPI(error_response(429, "rate_limit_error", {"retry-after": "1"}), ok())
	reply, _ = call(make_client(api, clock), timeout=30.0)
	assert reply.text == "Hi"
	assert len(api.requests) == 2
	assert sum(clock.slept) == pytest.approx(1.0)
	assert max(clock.slept) <= WAIT_SLICE_SECONDS


def test_rate_limit_longer_than_the_time_left_fails_at_once() -> None:
	clock = FakeTime()
	api = FakeAPI(error_response(429, "rate_limit_error", {"retry-after": "120"}), ok())
	with pytest.raises(LLMRateLimited) as raised:
		call(make_client(api, clock), timeout=30.0)
	assert raised.value.retry_after == 120.0
	assert clock.slept == []
	assert len(api.requests) == 1


def test_backoff_longer_than_the_time_left_fails_at_once() -> None:
	clock = FakeTime()
	api = FakeAPI(error_response(529, "overloaded_error"), ok())
	with pytest.raises(LLMUnavailable):
		call(make_client(api, clock), timeout=0.4)
	assert clock.slept == []


@pytest.mark.parametrize(("status", "error_type"), [(500, "api_error"), (529, "overloaded_error")])
def test_server_errors_are_retried(status: int, error_type: str) -> None:
	api = FakeAPI(error_response(status, error_type), ok())
	reply, _ = call(make_client(api))
	assert reply.text == "Hi"
	assert len(api.requests) == 2


def test_retries_are_bounded() -> None:
	clock = FakeTime()
	api = FakeAPI(*(error_response(529, "overloaded_error") for _ in range(3)))
	with pytest.raises(LLMUnavailable):
		call(make_client(api, clock))
	assert len(api.requests) == 3
	assert sum(clock.slept) == pytest.approx(0.5 + 1.0)


def test_stop_during_the_wait_ends_as_stopped() -> None:
	clock = FakeTime()
	api = FakeAPI(error_response(529, "overloaded_error"), ok())
	reply, _ = call(make_client(api, clock), calls=Calls(stop_after_checks=1))
	assert reply.stop_reason == "stopped"
	assert reply.text == ""
	assert len(api.requests) == 1
	assert clock.slept == [WAIT_SLICE_SECONDS]


def test_no_retry_after_text_was_forwarded() -> None:
	api = FakeAPI(
		stream_response(
			message_start(), *text_block(0, "Partial"), error={"type": "overloaded_error", "message": "busy"}
		),
		ok(),
	)
	calls = Calls()
	with pytest.raises(LLMUnavailable):
		call(make_client(api), calls=calls)
	assert calls.text == ["Partial"]
	assert len(api.requests) == 1


def test_connection_failure_is_unavailable() -> None:
	def refuse() -> httpx2.Response:
		raise httpx2.ConnectError("no route to host")

	api = FakeAPI(refuse, refuse, refuse)
	with pytest.raises(LLMUnavailable):
		call(make_client(api))
	assert len(api.requests) == 3


@pytest.mark.parametrize(
	("status", "error_type"),
	[(401, "authentication_error"), (403, "permission_error"), (404, "not_found_error")],
)
def test_configuration_errors_are_not_configured(status: int, error_type: str) -> None:
	api = FakeAPI(error_response(status, error_type), ok())
	with pytest.raises(LLMNotConfigured) as raised:
		call(make_client(api))
	assert len(api.requests) == 1
	assert "test-key" not in str(raised.value)
	assert raised.value.__suppress_context__


def test_not_configured_ends_the_turn_without_logging_the_key() -> None:
	store = MemoryStore()
	outcome = run_loop(make_client(FakeAPI(error_response(401, "authentication_error"))), store, "turn_1")
	assert (outcome.error_code, outcome.retryable) == ("not_configured", False)
	assert store.errors
	assert all("test-key" not in title + detail for title, detail in store.errors)


def test_a_bad_request_is_not_disguised_as_an_outage() -> None:
	api = FakeAPI(error_response(400, "invalid_request_error"), ok())
	with pytest.raises(anthropic.BadRequestError):
		call(make_client(api))
	assert len(api.requests) == 1


def test_api_key_is_required() -> None:
	with pytest.raises(ValueError):
		AnthropicClient(api_key="")


# Thinking


def summarised_thinking(index: int, *pieces: str) -> list[dict[str, Any]]:
	deltas = [{"type": "thinking_delta", "thinking": piece} for piece in pieces]
	return block(
		index,
		{"type": "thinking", "thinking": "", "signature": ""},
		*deltas,
		{"type": "signature_delta", "signature": "sig-t"},
	)


def test_thinking_is_never_forwarded_and_stays_in_raw() -> None:
	api = FakeAPI(
		stream_response(
			message_start(),
			*summarised_thinking(0, "Looking at ", "stock."),
			*text_block(1, "12."),
			*ending("end_turn"),
		)
	)
	reply, calls = call(make_client(api))
	assert calls.text == ["12."]
	assert reply.raw[0] == {"type": "thinking", "thinking": "Looking at stock.", "signature": "sig-t"}


def test_stop_is_checked_while_the_model_thinks() -> None:
	api = FakeAPI(
		stream_response(
			message_start(),
			*summarised_thinking(0, "one", "two", "three", "four"),
			*text_block(1, "never"),
			*ending("end_turn"),
		)
	)
	reply, calls = call(make_client(api), calls=Calls(stop_after_checks=4))
	assert reply.stop_reason == "stopped"
	assert calls.text == []


# Empty replies


@pytest.mark.parametrize("content", [[], thinking_block(0, "sig-only")], ids=["no blocks", "thinking only"])
def test_reply_with_no_text_maps_to_an_empty_turn(content: list[dict[str, Any]]) -> None:
	api = FakeAPI(stream_response(message_start(), *content, *ending("end_turn")))
	reply, _ = call(make_client(api))
	assert reply.text == ""
	assert reply.tool_calls == ()
	assert reply.stop_reason == "end_turn"


@pytest.mark.parametrize("content", [[], thinking_block(0, "sig-only")], ids=["no blocks", "thinking only"])
def test_empty_final_reply_fails_the_turn_and_is_never_replayed(content: list[dict[str, Any]]) -> None:
	api = FakeAPI(stream_response(message_start(), *content, *ending("end_turn")), ok())
	client = make_client(api)
	store = MemoryStore()
	first = run_loop(client, store, "turn_1")
	assert (first.status, first.error_code) == ("failed", "internal")
	assert any("empty reply" in title for title, _ in store.errors)
	assert [m.role for m in store.turn_messages("turn_1")] == ["user"]
	second = run_loop(client, store, "turn_2")
	assert second.status == "completed"
	sent = api.body["messages"]
	assert [m["role"] for m in sent] == ["user"]
	assert all(m["content"] for m in sent)


@pytest.mark.parametrize(
	"message",
	[
		Message("assistant", ()),
		Message("assistant", (), raw=[]),
		Message("assistant", (TextBlock("  "),)),
		Message("user", (TextBlock(""),)),
	],
)
def test_empty_messages_are_never_sent(message: Message) -> None:
	with pytest.raises(ValueError):
		to_api_message(message)


# Fallbacks and usage


def test_fallback_before_any_output() -> None:
	api = FakeAPI(
		stream_response(
			message_start(model="claude-opus-5"),
			*block(
				0,
				{"type": "fallback", "from": {"model": "claude-opus-5-5"}, "to": {"model": "claude-opus-5"}},
			),
			*text_block(1, "Hello"),
			*ending("end_turn"),
		)
	)
	reply, calls = call(make_client(api))
	assert calls.text == ["Hello"]
	assert calls.resets == 0
	assert reply.model == "claude-opus-5"
	assert reply.raw == [
		{"type": "fallback", "from": {"model": "claude-opus-5-5"}, "to": {"model": "claude-opus-5"}},
		{"type": "text", "text": "Hello"},
	]


def test_usage_after_a_fallback_sums_every_attempt() -> None:
	iterations = [
		{"type": "message", "model": "claude-opus-5-5", "input_tokens": 100, "output_tokens": 7},
		{
			"type": "fallback_message",
			"model": "claude-opus-5",
			"input_tokens": 120,
			"output_tokens": 30,
			"cache_read_input_tokens": 4,
			"cache_creation_input_tokens": 9,
		},
	]
	delta = {
		"type": "message_delta",
		"delta": {"stop_reason": "end_turn", "stop_sequence": None},
		"usage": {"output_tokens": 30, "iterations": iterations},
	}
	api = FakeAPI(stream_response(message_start(), *text_block(0, "Hi"), delta, {"type": "message_stop"}))
	reply, _ = call(make_client(api))
	assert reply.usage == Usage(input_tokens=220, output_tokens=37, cache_read_tokens=4, cache_write_tokens=9)


# Tool input the model got wrong


def test_tool_input_that_cannot_be_parsed_raises() -> None:
	api = FakeAPI(
		stream_response(
			message_start(),
			*block(
				0,
				{"type": "tool_use", "id": "t1", "name": "get_stock", "input": {}},
				{"type": "input_json_delta", "partial_json": "{]]nonsense"},
			),
			*ending("tool_use"),
		)
	)
	with pytest.raises(ValueError):
		call(make_client(api))


def test_unparseable_tool_input_ends_the_turn_as_internal() -> None:
	bad = block(
		0,
		{"type": "tool_use", "id": "t1", "name": "get_stock", "input": {}},
		{"type": "input_json_delta", "partial_json": "{]]nonsense"},
	)
	store = MemoryStore()
	outcome = run_loop(
		make_client(FakeAPI(stream_response(message_start(), *bad, *ending("tool_use")))), store, "t"
	)
	assert (outcome.error_code, outcome.retryable) == ("internal", True)
	assert "ValueError" in store.errors[0][1]
	assert store.tool_log == []


def test_cut_off_tool_input_reaches_the_tools_as_an_empty_object() -> None:
	api = FakeAPI(
		stream_response(
			message_start(),
			*block(
				0,
				{"type": "tool_use", "id": "t1", "name": "get_stock", "input": {}},
				{"type": "input_json_delta", "partial_json": '{"item_code": "M2'},
			),
			*ending("tool_use"),
		)
	)
	reply, _ = call(make_client(api))
	# The registry's validation turns this into an error result the model can correct.
	assert reply.tool_calls == (ToolCallBlock("t1", "get_stock", {}),)
