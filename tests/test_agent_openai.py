"""`OpenAICompatibleClient` against hand-written streams in Gemini's shape, served by a fake transport."""

import json
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
from pydantic import BaseModel, ConfigDict, Field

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
from foreman.agent.openai_client import (
	GEMINI,
	GENERIC,
	OpenAICompatibleClient,
	Provider,
	ProviderError,
	strip_keywords,
	to_api_messages,
)
from foreman.agent.tooling import ToolContext, ToolKind, ToolRegistry, ToolResult, ToolSpec, UserContext
from tests.fakes.openai_server import KEY, MODEL, chunk, failure, sse, streamed

URL = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
# 10:00 in Los Angeles, so Gemini's daily quota resets fourteen hours later.
NOW = datetime(2026, 12, 10, 18, 0, tzinfo=UTC)
USAGE = {"completion_tokens": 20, "prompt_tokens": 330, "total_tokens": 350}
SIGNATURE = {"google": {"thought_signature": "EqMBCqABAVjVB3tW"}}


class StockInput(BaseModel):
	model_config = ConfigDict(extra="forbid")
	item_code: str = Field(..., max_length=40)


def stock(tool_input: StockInput, ctx: ToolContext) -> ToolResult:
	return ToolResult(content={"qty": 12}, summary="Checked stock")


REGISTRY = ToolRegistry()
REGISTRY.register(ToolSpec("get_stock", "Stock on hand.", StockInput, ToolKind.READ, "Checking stock", stock))
TOOLS = REGISTRY.schemas()
QUESTION = Message("user", (TextBlock("<foreman_context>\n</foreman_context>"), TextBlock("How many M20?")))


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


class FakeAPI:
	"""Serves the queued responses in order and keeps every request."""

	def __init__(self, *responses: httpx.Response | Callable[[httpx.Request], httpx.Response]) -> None:
		self.responses = list(responses)
		self.requests: list[httpx.Request] = []

	def __call__(self, request: httpx.Request) -> httpx.Response:
		self.requests.append(request)
		response = self.responses.pop(0)
		return response(request) if callable(response) else response

	def body(self, i: int = -1) -> dict[str, Any]:
		return json.loads(self.requests[i].content)


def make_client(api: FakeAPI, clock: FakeTime | None = None, **kwargs: Any) -> OpenAICompatibleClient:
	clock = clock or FakeTime()
	return OpenAICompatibleClient(
		api_key=KEY,
		transport=httpx.MockTransport(api),
		sleep=clock.sleep,
		monotonic=clock.monotonic,
		now=lambda: NOW,
		**kwargs,
	)


class Calls:
	"""Records streamed text. `should_stop` turns true after `stop_after_checks` checks, or once
	`stop_after_pieces` pieces of text were shown."""

	def __init__(self, stop_after_checks: int | None = None, stop_after_pieces: int | None = None) -> None:
		self.text: list[str] = []
		self.resets = 0
		self.checks = 0
		self.stop_after_checks = stop_after_checks
		self.stop_after_pieces = stop_after_pieces

	def on_text(self, text: str) -> None:
		self.text.append(text)

	def on_reset(self) -> None:
		self.resets += 1

	def should_stop(self) -> bool:
		self.checks += 1
		if self.stop_after_pieces is not None:
			return len(self.text) >= self.stop_after_pieces
		return self.stop_after_checks is not None and self.checks > self.stop_after_checks


def run(
	client: OpenAICompatibleClient,
	calls: Calls | None = None,
	messages: tuple[Message, ...] = (QUESTION,),
	timeout: float | None = 90.0,
) -> AssistantTurn:
	calls = calls or Calls()
	return client.stream_turn(
		system="You are Foreman.",
		messages=messages,
		tools=TOOLS,
		on_text=calls.on_text,
		on_reset=calls.on_reset,
		should_stop=calls.should_stop,
		timeout=timeout,
	)


def call_entry(call_id: str, item: str, *, signed: bool = False) -> dict[str, Any]:
	"""A tool call as Gemini streams it: whole, without `index`."""
	entry: dict[str, Any] = {"extra_content": SIGNATURE} if signed else {}
	entry["function"] = {"arguments": json.dumps({"item_code": item}), "name": "get_stock"}
	entry["id"] = call_id
	entry["type"] = "function"
	return entry


def tool_stream(*entries: dict[str, Any]) -> bytes:
	return sse(*(chunk({"tool_calls": [e]}, usage=USAGE) for e in entries), chunk(finish="stop", usage=USAGE))


# Requests


def test_request_body_headers_and_url() -> None:
	api = FakeAPI(streamed(sse(chunk({"content": "Hi"}, finish="stop", usage=USAGE))))
	run(make_client(api))
	request = api.requests[0]
	assert str(request.url) == URL
	assert request.headers["authorization"] == f"Bearer {KEY}"
	assert KEY not in str(request.url)
	body = api.body()
	assert list(body) == [
		"model",
		"messages",
		"stream",
		"stream_options",
		"tools",
		"reasoning_effort",
		"max_tokens",
	]
	assert body["model"] == "gemini-3.5-flash-lite"
	assert body["messages"] == [
		{"role": "system", "content": "You are Foreman."},
		{"role": "user", "content": "<foreman_context>\n</foreman_context>\n\nHow many M20?"},
	]
	assert body["stream"] is True
	assert body["stream_options"] == {"include_usage": True}
	assert body["reasoning_effort"] == "low"
	assert body["max_tokens"] == 65_536
	# Gemini takes pydantic's schema as it is.
	assert body["tools"] == [
		{
			"type": "function",
			"function": {
				"name": "get_stock",
				"description": "Stock on hand.",
				"parameters": TOOLS[0]["input_schema"],
			},
		}
	]


def test_time_left_becomes_the_request_timeout() -> None:
	api = FakeAPI(streamed(sse(chunk({"content": "Hi"}, finish="stop", usage=USAGE))))
	run(make_client(api), timeout=42.0)
	assert api.requests[0].extensions["timeout"]["read"] == 42.0


def test_generic_provider_sends_no_provider_fields() -> None:
	api = FakeAPI(streamed(sse(chunk({"content": "Hi"}, finish="stop"))))
	client = OpenAICompatibleClient(
		api_key="",
		model="llama3.3",
		base_url="http://ollama.localhost:11434/v1/",
		provider=GENERIC,
		transport=httpx.MockTransport(api),
	)
	turn = run(client)
	assert str(api.requests[0].url) == "http://ollama.localhost:11434/v1/chat/completions"
	assert "authorization" not in api.requests[0].headers
	assert "reasoning_effort" not in api.body() and "max_tokens" not in api.body()
	assert turn.usage == Usage()


@pytest.mark.parametrize(
	("kwargs", "problem"),
	[
		({"effort": "max"}, "effort"),
		({"provider": GENERIC, "model": "llama3.3"}, "base_url"),
		({"provider": GENERIC}, "model"),
	],
)
def test_constructor_refuses_settings_that_cannot_work(kwargs: dict[str, Any], problem: str) -> None:
	with pytest.raises(ValueError, match=problem):
		OpenAICompatibleClient(api_key=KEY, **kwargs)


# Replies


def test_plain_answer_streams_text_and_keeps_the_signature() -> None:
	final = {"extra_content": SIGNATURE}
	api = FakeAPI(
		streamed(
			sse(
				chunk({"content": "You"}, usage=USAGE),
				chunk({"content": " have 12."}, usage=USAGE),
				chunk(final, finish="stop", usage=USAGE),
			)
		)
	)
	calls = Calls()
	turn = run(make_client(api), calls)
	assert calls.text == ["You", " have 12."]
	assert calls.resets == 0
	assert (turn.text, turn.tool_calls, turn.stop_reason, turn.model) == (
		"You have 12.",
		(),
		"end_turn",
		MODEL,
	)
	assert turn.raw == {"role": "assistant", "content": "You have 12.", "extra_content": SIGNATURE}
	assert turn.usage == Usage(input_tokens=330, output_tokens=20)


def test_one_tool_call_without_index_and_with_finish_reason_stop() -> None:
	entry = call_entry("call_1", "M20", signed=True)
	api = FakeAPI(streamed(tool_stream(entry)))
	turn = run(make_client(api))
	assert turn.stop_reason == "tool_use"
	assert turn.tool_calls == (ToolCallBlock("call_1", "get_stock", {"item_code": "M20"}),)
	assert turn.raw == {"role": "assistant", "tool_calls": [entry]}
	assert list(turn.raw["tool_calls"][0]) == ["extra_content", "function", "id", "type"]


def test_parallel_calls_keep_the_signature_on_the_first_only() -> None:
	first, second = call_entry("call_1", "M20", signed=True), call_entry("call_2", "M24")
	api = FakeAPI(streamed(tool_stream(first, second)))
	turn = run(make_client(api))
	assert [call.id for call in turn.tool_calls] == ["call_1", "call_2"]
	assert [call.input for call in turn.tool_calls] == [{"item_code": "M20"}, {"item_code": "M24"}]
	assert turn.raw["tool_calls"] == [first, second]
	assert "extra_content" not in turn.raw["tool_calls"][1]


def test_arguments_split_across_chunks_with_index() -> None:
	# OpenAI's shape: the id and name come once, then pieces of the arguments by index.
	api = FakeAPI(
		streamed(
			sse(
				chunk({"content": "Checking."}),
				chunk(
					{
						"tool_calls": [
							{
								"index": 0,
								"id": "a",
								"type": "function",
								"function": {"name": "get_stock", "arguments": ""},
							}
						]
					}
				),
				chunk({"tool_calls": [{"index": 0, "function": {"arguments": '{"item_'}}]}),
				chunk(
					{
						"tool_calls": [
							{
								"index": 1,
								"id": "b",
								"type": "function",
								"function": {"name": "get_stock", "arguments": ""},
							}
						]
					}
				),
				chunk({"tool_calls": [{"index": 0, "function": {"arguments": 'code": "M20"}'}}]}),
				chunk({"tool_calls": [{"index": 1, "function": {"arguments": '{"item_code": "M24"}'}}]}),
				chunk(finish="tool_calls"),
			)
		)
	)
	turn = run(make_client(api))
	assert turn.stop_reason == "tool_use"
	assert turn.text == "Checking."
	assert turn.tool_calls == (
		ToolCallBlock("a", "get_stock", {"item_code": "M20"}),
		ToolCallBlock("b", "get_stock", {"item_code": "M24"}),
	)
	assert turn.raw["tool_calls"][0] == {
		"id": "a",
		"type": "function",
		"function": {"name": "get_stock", "arguments": '{"item_code": "M20"}'},
	}


def test_pieces_without_index_or_id_continue_the_last_call() -> None:
	api = FakeAPI(
		streamed(
			sse(
				chunk(
					{"tool_calls": [{"id": "a", "function": {"name": "get_stock", "arguments": '{"item'}}]}
				),
				chunk({"tool_calls": [{"function": {"arguments": '_code": "M20"}'}}]}),
				chunk(finish="tool_calls"),
			)
		)
	)
	turn = run(make_client(api))
	assert turn.tool_calls == (ToolCallBlock("a", "get_stock", {"item_code": "M20"}),)


def test_unparseable_arguments_reach_the_registry_as_invalid_input() -> None:
	entry = {
		"function": {"arguments": '{"item_code": "M2', "name": "get_stock"},
		"id": "a",
		"type": "function",
	}
	api = FakeAPI(streamed(tool_stream(entry)))
	turn = run(make_client(api))
	(call,) = turn.tool_calls
	assert call.input == '{"item_code": "M2'
	user = UserContext("jo@example.com", "Jo", (), "Tasman Ridge", "NZD", "Pacific/Auckland")
	ctx = ToolContext(user=user, session_id="s", turn_id="t", call_id="a", page=None, now=NOW)
	result = REGISTRY.run(call.name, call.input, ctx)
	assert result.is_error
	assert result.content["error"] == "invalid_input"
	# The arguments go back exactly as the model wrote them.
	assert turn.raw["tool_calls"][0]["function"]["arguments"] == '{"item_code": "M2'


def test_empty_arguments_are_an_empty_input() -> None:
	entry = {"function": {"arguments": "", "name": "get_stock"}, "id": "a", "type": "function"}
	turn = run(make_client(FakeAPI(streamed(tool_stream(entry)))))
	assert turn.tool_calls[0].input == {}


def test_usage_chunk_after_the_finish_counts_cache_reads_and_thinking() -> None:
	usage = {
		"prompt_tokens": 1000,
		"completion_tokens": 36,
		# Gemini counts thinking in the total only.
		"total_tokens": 1386,
		"prompt_tokens_details": {"cached_tokens": 400},
	}
	api = FakeAPI(
		streamed(
			sse(
				chunk({"content": "Hi"}),
				chunk(finish="stop"),
				{
					"id": "resp-1",
					"object": "chat.completion.chunk",
					"model": MODEL,
					"choices": [],
					"usage": usage,
				},
			)
		)
	)
	turn = run(make_client(api))
	assert turn.usage == Usage(
		input_tokens=600, output_tokens=386, cache_read_tokens=400, cache_write_tokens=0
	)


@pytest.mark.parametrize(
	("finish", "stop_reason"),
	[
		("stop", "end_turn"),
		("tool_calls", "tool_use"),
		("length", "max_tokens"),
		("content_filter", "refusal"),
		("SAFETY", "refusal"),
		("something_new", "other"),
	],
)
def test_finish_reasons(finish: str, stop_reason: str) -> None:
	api = FakeAPI(streamed(sse(chunk({"content": "Text"}), chunk(finish=finish, usage=USAGE))))
	assert run(make_client(api)).stop_reason == stop_reason


def test_a_stream_without_done_after_the_finish_is_complete() -> None:
	api = FakeAPI(streamed(sse(chunk({"content": "Hi"}, finish="stop", usage=USAGE), done=False)))
	assert run(make_client(api)).text == "Hi"


def test_reply_with_no_text_has_no_content_in_raw() -> None:
	api = FakeAPI(streamed(sse(chunk(finish="stop", usage=USAGE))))
	turn = run(make_client(api))
	assert (turn.text, turn.stop_reason, turn.raw) == ("", "end_turn", {"role": "assistant"})


# Replaying the conversation


def test_second_request_replays_raw_byte_for_byte_after_storage() -> None:
	first, second = call_entry("call_1", "M20", signed=True), call_entry("call_2", "M24")
	api = FakeAPI(
		streamed(tool_stream(first, second)),
		streamed(sse(chunk({"content": "12 of each."}, finish="stop", usage=USAGE))),
	)
	client = make_client(api)
	turn = run(client)
	assistant = Message("assistant", (*turn.tool_calls,), raw=turn.raw)
	# As a store keeps it: JSON text, read back later.
	stored = Message.from_dict(json.loads(json.dumps(assistant.to_dict())))
	results = Message(
		"user",
		(ToolResultBlock("call_1", {"qty": 12}), ToolResultBlock("call_2", {"qty": 12}, is_error=True)),
	)
	run(client, messages=(QUESTION, stored, results))
	sent = api.requests[1].content.decode("utf-8")
	replayed = json.dumps(turn.raw, ensure_ascii=False, separators=(",", ":"))
	assert replayed in sent
	messages = api.body(1)["messages"]
	assert messages[2] == turn.raw
	assert messages[2]["tool_calls"][0]["extra_content"] == SIGNATURE
	assert messages[3:] == [
		{"role": "tool", "tool_call_id": "call_1", "content": '{"qty":12}'},
		{"role": "tool", "tool_call_id": "call_2", "content": '{"qty":12}'},
	]


def test_messages_from_another_provider_are_rebuilt_from_blocks() -> None:
	anthropic_raw = [{"type": "thinking", "thinking": "", "signature": "x"}, {"type": "tool_use", "id": "t1"}]
	messages = (
		QUESTION,
		Message(
			"assistant",
			(TextBlock("Checking."), ToolCallBlock("t1", "get_stock", {"item_code": "M20"})),
			raw=anthropic_raw,
		),
		Message("user", (ToolResultBlock("t1", "plain text"),)),
		Message("assistant", (TextBlock("Done."),)),
	)
	assert to_api_messages(messages)[1:] == [
		{
			"role": "assistant",
			"content": "Checking.",
			"tool_calls": [
				{
					"id": "t1",
					"type": "function",
					"function": {"name": "get_stock", "arguments": '{"item_code":"M20"}'},
				}
			],
		},
		{"role": "tool", "tool_call_id": "t1", "content": "plain text"},
		{"role": "assistant", "content": "Done."},
	]


def test_tool_results_come_before_any_text_in_the_same_message() -> None:
	message = Message(
		"user", (TextBlock("And M24?"), ToolResultBlock("a", {"qty": 1}), ToolResultBlock("b", {}))
	)
	assert [m["role"] for m in to_api_messages((message,))] == ["tool", "tool", "user"]
	assert [m.get("tool_call_id") for m in to_api_messages((message,))] == ["a", "b", None]


@pytest.mark.parametrize(
	"message",
	[Message("user", (TextBlock("  "),)), Message("assistant", (TextBlock(" "),)), Message("assistant", ())],
)
def test_empty_messages_are_never_sent(message: Message) -> None:
	with pytest.raises(ValueError, match="empty"):
		to_api_messages((message,))


def test_schema_keywords_are_stripped_for_providers_that_reject_them() -> None:
	schema = {
		"$defs": {"Window": {"title": "Window", "type": "object", "additionalProperties": False}},
		"additionalProperties": False,
		"properties": {
			"title": {"title": "Title", "type": "string"},
			"window": {"anyOf": [{"$ref": "#/$defs/Window"}, {"type": "null"}]},
		},
		"title": "Input",
		"type": "object",
	}
	original = json.dumps(schema)
	cleaned = strip_keywords(schema, frozenset({"title", "additionalProperties"}))
	assert cleaned == {
		"$defs": {"Window": {"type": "object"}},
		"properties": {
			"title": {"type": "string"},
			"window": {"anyOf": [{"$ref": "#/$defs/Window"}, {"type": "null"}]},
		},
		"type": "object",
	}
	assert json.dumps(schema) == original
	assert strip_keywords(schema, frozenset()) is schema


def test_provider_profile_strips_keywords_from_tool_parameters() -> None:
	strict = Provider(
		name="strict", base_url="https://llm.example.test/v1", strip_schema_keywords=frozenset({"title"})
	)
	api = FakeAPI(streamed(sse(chunk({"content": "Hi"}, finish="stop"))))
	run(make_client(api, provider=strict, model="m"))
	parameters = api.body()["tools"][0]["function"]["parameters"]
	assert "title" not in parameters and "title" not in parameters["properties"]["item_code"]
	assert TOOLS[0]["input_schema"]["title"] == "StockInput"


# Errors and retries


def test_per_minute_rate_limit_is_retried_within_the_deadline() -> None:
	limited = failure(
		429,
		{
			"message": "Resource has been exhausted",
			"status": "RESOURCE_EXHAUSTED",
			"details": [
				{
					"@type": "type.googleapis.com/google.rpc.QuotaFailure",
					"violations": [{"quotaId": "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"}],
				},
				{"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "2s"},
			],
		},
	)
	api = FakeAPI(limited, streamed(sse(chunk({"content": "Hi"}, finish="stop"))))
	clock = FakeTime()
	turn = run(make_client(api, clock), timeout=90.0)
	assert turn.text == "Hi"
	assert len(api.requests) == 2
	assert sum(clock.slept) == pytest.approx(2.0)


def test_retry_after_header_is_honoured() -> None:
	limited = failure(429, {"message": "slow down"}, headers={"retry-after": "3"})
	api = FakeAPI(limited, streamed(sse(chunk({"content": "Hi"}, finish="stop"))))
	clock = FakeTime()
	run(make_client(api, clock))
	assert sum(clock.slept) == pytest.approx(3.0)


def test_rate_limit_wait_past_the_deadline_fails_at_once() -> None:
	limited = failure(
		429,
		{
			"message": "slow",
			"details": [{"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "34s"}],
		},
	)
	api = FakeAPI(limited)
	clock = FakeTime()
	with pytest.raises(LLMRateLimited) as raised:
		run(make_client(api, clock), timeout=20.0)
	assert raised.value.retry_after == 34.0
	assert clock.slept == []


def test_daily_quota_is_not_retried() -> None:
	exhausted = failure(
		429,
		{
			"message": "You exceeded your current quota",
			"status": "RESOURCE_EXHAUSTED",
			"details": [
				{
					"@type": "type.googleapis.com/google.rpc.QuotaFailure",
					"violations": [
						{
							"quotaMetric": "generativelanguage.googleapis.com/generate_content_free_tier_requests",
							"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier",
						}
					],
				},
				# Google still suggests a short delay, which would not help.
				{"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "16s"},
			],
		},
	)
	api = FakeAPI(exhausted)
	clock = FakeTime()
	with pytest.raises(LLMRateLimited) as raised:
		run(make_client(api, clock), timeout=None)
	assert len(api.requests) == 1
	assert clock.slept == []
	# Until midnight in Los Angeles.
	assert raised.value.retry_after == 14 * 3600


@pytest.mark.parametrize(
	("status", "error"),
	[
		(400, {"message": "Please pass a valid API key", "status": "INVALID_ARGUMENT"}),
		(
			400,
			{
				"message": "API key not valid.",
				"status": "INVALID_ARGUMENT",
				"details": [
					{"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": "API_KEY_INVALID"}
				],
			},
		),
		(401, {"message": "Unauthenticated", "status": "UNAUTHENTICATED"}),
		(403, {"message": "Permission denied", "status": "PERMISSION_DENIED"}),
		(404, {"message": "models/gemini-9 is not found", "status": "NOT_FOUND"}),
	],
)
def test_configuration_errors_are_not_configured_and_not_retried(status: int, error: dict[str, Any]) -> None:
	api = FakeAPI(failure(status, error))
	with pytest.raises(LLMNotConfigured) as raised:
		run(make_client(api))
	assert len(api.requests) == 1
	text = str(raised.value)
	assert f"HTTP {status}" in text
	assert KEY not in text and "Bearer" not in text
	assert raised.value.__cause__ is None and raised.value.__context__ is None


def test_a_key_echoed_by_the_provider_is_redacted() -> None:
	api = FakeAPI(failure(403, {"message": f"key {KEY} is blocked"}))
	with pytest.raises(LLMNotConfigured) as raised:
		run(make_client(api))
	assert KEY not in str(raised.value)
	assert "[key]" in str(raised.value)


def test_other_bad_requests_are_provider_errors_and_not_retried() -> None:
	message = "Function call is missing a thought_signature in functionCall parts."
	api = FakeAPI(failure(400, {"message": message, "status": "INVALID_ARGUMENT"}))
	with pytest.raises(ProviderError) as raised:
		run(make_client(api))
	assert len(api.requests) == 1
	assert "HTTP 400 INVALID_ARGUMENT: Function call is missing a thought_signature" in str(raised.value)


def test_server_error_is_retried() -> None:
	api = FakeAPI(
		failure(500, {"message": "Internal error", "status": "INTERNAL"}),
		failure(503, {"message": "Overloaded", "status": "UNAVAILABLE"}),
		streamed(sse(chunk({"content": "Hi"}, finish="stop"))),
	)
	clock = FakeTime()
	assert run(make_client(api, clock)).text == "Hi"
	assert sum(clock.slept) == pytest.approx(1.5)


def test_retries_stop_after_three_attempts() -> None:
	api = FakeAPI(*(failure(503, {"message": "Overloaded"}) for _ in range(3)))
	with pytest.raises(LLMUnavailable, match="HTTP 503"):
		run(make_client(api))
	assert len(api.requests) == 3


def test_connection_error_is_retried() -> None:
	def refuse(request: httpx.Request) -> httpx.Response:
		raise httpx.ConnectError("connection refused", request=request)

	api = FakeAPI(refuse, streamed(sse(chunk({"content": "Hi"}, finish="stop"))))
	assert run(make_client(api)).text == "Hi"
	assert len(api.requests) == 2


def test_error_in_the_middle_of_the_stream_is_mapped() -> None:
	error = {"error": {"code": 503, "message": "The model is overloaded.", "status": "UNAVAILABLE"}}
	api = FakeAPI(streamed(sse(error, done=False)), streamed(sse(chunk({"content": "Hi"}, finish="stop"))))
	assert run(make_client(api)).text == "Hi"
	assert len(api.requests) == 2


def test_no_retry_once_text_was_shown() -> None:
	api = FakeAPI(streamed(sse(chunk({"content": "Half"}), done=False)))
	calls = Calls()
	with pytest.raises(LLMUnavailable, match="ended before"):
		run(make_client(api), calls)
	assert calls.text == ["Half"]
	assert len(api.requests) == 1


def test_chunk_that_is_not_json_is_unavailable() -> None:
	api = FakeAPI(*(streamed(sse("{not json", done=False)) for _ in range(3)))
	with pytest.raises(LLMUnavailable, match="not JSON"):
		run(make_client(api))


# Stop and the deadline


def test_stop_mid_stream_keeps_only_the_text_already_shown() -> None:
	api = FakeAPI(
		streamed(
			sse(
				chunk({"content": "one "}),
				chunk({"content": "two "}),
				chunk({"content": "three"}, finish="stop"),
			)
		)
	)
	calls = Calls(stop_after_pieces=2)
	turn = run(make_client(api), calls)
	assert turn.stop_reason == "stopped"
	assert turn.text == "one two "
	assert turn.raw is None
	assert calls.text == ["one ", "two "]


def test_stop_is_noticed_while_nothing_arrives() -> None:
	release = threading.Event()

	def thinking() -> Iterator[bytes]:
		# The model is thinking: nothing comes until the test lets it.
		release.wait(10)
		yield sse(chunk({"content": "late"}, finish="stop"))

	api = FakeAPI(streamed(thinking()))
	calls = Calls(stop_after_checks=2)
	started = time.monotonic()
	try:
		turn = run(make_client(api), calls)
	finally:
		release.set()
	assert turn.stop_reason == "stopped"
	assert turn.text == ""
	assert calls.text == []
	assert time.monotonic() - started < 5


def test_stop_during_a_retry_wait() -> None:
	api = FakeAPI(failure(503, {"message": "Overloaded"}))
	calls = Calls(stop_after_checks=0)
	turn = run(make_client(api), calls)
	assert turn.stop_reason == "stopped"
	assert len(api.requests) == 1


def test_gemini_profile_is_the_default() -> None:
	client = OpenAICompatibleClient(api_key=KEY)
	assert (client.provider, client.model, client.effort) == (GEMINI, "gemini-3.5-flash-lite", "low")
	assert client.url == URL


# Calls without ids, odd chunks and dropped connections


def unnamed(item: str, call_id: str | None) -> dict[str, Any]:
	entry: dict[str, Any] = {"function": {"arguments": json.dumps({"item_code": item}), "name": "get_stock"}}
	if call_id is not None:
		entry["id"] = call_id
	entry["type"] = "function"
	return entry


@pytest.mark.parametrize("call_id", [None, ""], ids=["no id", "empty id"])
@pytest.mark.parametrize("together", [True, False], ids=["one chunk", "two chunks"])
def test_calls_without_ids_stay_apart_and_get_ids(call_id: str | None, together: bool) -> None:
	first, second = unnamed("M20", call_id), unnamed("M24", call_id)
	pieces = (
		[chunk({"tool_calls": [first, second]})]
		if together
		else [
			chunk({"tool_calls": [first]}),
			chunk({"tool_calls": [second]}),
		]
	)
	api = FakeAPI(streamed(sse(*pieces, chunk(finish="stop", usage=USAGE))))
	turn = run(make_client(api))
	assert [(c.id, c.input) for c in turn.tool_calls] == [
		("call_1", {"item_code": "M20"}),
		("call_2", {"item_code": "M24"}),
	]
	assert [c["id"] for c in turn.raw["tool_calls"]] == ["call_1", "call_2"]
	results = Message("user", tuple(ToolResultBlock(c.id, {"qty": 1}) for c in turn.tool_calls))
	replayed = to_api_messages((Message("assistant", turn.tool_calls, raw=turn.raw), results))
	assert [m.get("tool_call_id") for m in replayed[1:]] == ["call_1", "call_2"]
	assert [c["id"] for c in replayed[0]["tool_calls"]] == ["call_1", "call_2"]


@pytest.mark.parametrize(
	("error", "expected"),
	[
		({"code": 503, "message": "Overloaded", "status": "UNAVAILABLE"}, LLMUnavailable),
		(
			{"code": 429, "message": "Resource has been exhausted", "status": "RESOURCE_EXHAUSTED"},
			LLMRateLimited,
		),
		(
			{"code": 400, "message": "Please pass a valid API key", "status": "INVALID_ARGUMENT"},
			LLMNotConfigured,
		),
	],
)
def test_list_wrapped_error_chunk_is_mapped_like_an_error_answer(
	error: dict[str, Any], expected: type
) -> None:
	api = FakeAPI(*(streamed(sse([{"error": error}], done=False)) for _ in range(3)))
	with pytest.raises(expected):
		run(make_client(api))


def test_chunk_that_is_not_an_object_is_unavailable() -> None:
	api = FakeAPI(*(streamed(sse("42", done=False)) for _ in range(3)))
	with pytest.raises(LLMUnavailable, match="not an object"):
		run(make_client(api))


def test_connection_lost_after_the_finish_reason_keeps_the_reply() -> None:
	def finished_then_dropped() -> Iterator[bytes]:
		yield sse(chunk({"content": "Hi"}, finish="stop", usage=USAGE), done=False)
		raise httpx.ReadError("connection reset")

	api = FakeAPI(streamed(finished_then_dropped()))
	turn = run(make_client(api))
	assert (turn.text, turn.stop_reason) == ("Hi", "end_turn")
	assert len(api.requests) == 1


def test_error_body_with_status_200_is_mapped() -> None:
	body = [
		{"error": {"code": 429, "message": "Resource has been exhausted", "status": "RESOURCE_EXHAUSTED"}}
	]
	limited = httpx.Response(200, headers={"content-type": "application/json"}, json=body)
	api = FakeAPI(limited, limited, limited)
	with pytest.raises(LLMRateLimited, match="HTTP 429 RESOURCE_EXHAUSTED"):
		run(make_client(api))


def test_answer_that_is_not_a_stream_is_unavailable() -> None:
	plain = httpx.Response(200, headers={"content-type": "application/json"}, json={"choices": []})
	with pytest.raises(LLMUnavailable, match="without a stream"):
		run(make_client(FakeAPI(plain, plain, plain)))


def test_reasoning_pieces_are_joined_in_raw_and_never_shown() -> None:
	api = FakeAPI(
		streamed(
			sse(
				chunk({"reasoning_content": "Think "}),
				chunk({"reasoning_content": "hard."}),
				chunk({"content": "Done."}, finish="stop"),
			)
		)
	)
	calls = Calls()
	turn = run(make_client(api), calls)
	assert calls.text == ["Done."]
	assert turn.raw["reasoning_content"] == "Think hard."


def test_stop_closes_the_response_and_ends_the_reader() -> None:
	class Hanging(httpx.SyncByteStream):
		def __init__(self) -> None:
			self.closed = threading.Event()

		def __iter__(self) -> Iterator[bytes]:
			# Nothing arrives until the response is closed.
			self.closed.wait(10)
			yield b""

		def close(self) -> None:
			self.closed.set()

	stream = Hanging()
	api = FakeAPI(httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=stream))
	turn = run(make_client(api), Calls(stop_after_checks=2))
	assert turn.stop_reason == "stopped"
	assert stream.closed.is_set()
	readers = [t for t in threading.enumerate() if t.name == "foreman-llm-stream"]
	for reader in readers:
		reader.join(timeout=2)
	assert not any(reader.is_alive() for reader in readers)


# Daily reset and the key


def test_daily_reset_is_counted_in_real_time_when_the_clocks_change() -> None:
	# 00:30 on the morning US daylight saving ends: the next midnight is 24.5 hours away.
	now = datetime(2026, 11, 1, 0, 30, tzinfo=ZoneInfo("America/Los_Angeles"))
	exhausted = failure(
		429,
		{
			"message": "quota",
			"details": [
				{
					"@type": "type.googleapis.com/google.rpc.QuotaFailure",
					"violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}],
				}
			],
		},
	)
	client = OpenAICompatibleClient(
		api_key=KEY, transport=httpx.MockTransport(FakeAPI(exhausted)), now=lambda: now
	)
	with pytest.raises(LLMRateLimited) as raised:
		run(client)
	assert raised.value.retry_after == 24.5 * 3600


def test_key_is_stripped_of_surrounding_whitespace() -> None:
	api = FakeAPI(streamed(sse(chunk({"content": "Hi"}, finish="stop"))))
	client = OpenAICompatibleClient(api_key=f"  {KEY}\n", transport=httpx.MockTransport(api))
	run(client)
	assert api.requests[0].headers["authorization"] == f"Bearer {KEY}"


@pytest.mark.parametrize("key", ["kéy-5f1c9e", "key-5f1c\n9e", "key-5f1c\r9e"])
def test_key_a_header_cannot_carry_is_not_configured(key: str) -> None:
	with pytest.raises(LLMNotConfigured) as raised:
		OpenAICompatibleClient(api_key=key)
	assert "5f1c" not in str(raised.value)


def test_client_closes_its_connections() -> None:
	with OpenAICompatibleClient(api_key=KEY) as client:
		assert not client._http.is_closed
	assert client._http.is_closed
