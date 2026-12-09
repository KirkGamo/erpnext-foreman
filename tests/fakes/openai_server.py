"""A fake chat-completions server that answers in Gemini's streaming shape, for the HTTP client tests."""

import json
from collections.abc import Callable, Iterable, Iterator, Sequence
from typing import Any

import httpx

from foreman.agent.llm import AssistantTurn, Message, ScriptedRequest, ScriptedTurn
from foreman.agent.openai_client import OpenAICompatibleClient
from foreman.agent.tooling import ToolSchema

MODEL = "gemini-3.5-flash-lite"
KEY = "test-key-5f1c9e"
_FINISH = {
	"end_turn": "stop",
	"tool_use": "tool_calls",
	"max_tokens": "length",
	"refusal": "content_filter",
	"other": "unexpected_reason",
}


def chunk(
	delta: dict[str, Any] | None = None,
	*,
	finish: str | None = None,
	usage: dict[str, Any] | None = None,
	model: str = MODEL,
) -> dict[str, Any]:
	"""One streamed chunk, keyed the way Gemini sends it."""
	choice: dict[str, Any] = {"delta": {"role": "assistant", **(delta or {})}}
	if finish:
		choice["finish_reason"] = finish
	choice["index"] = 0
	data: dict[str, Any] = {
		"choices": [choice],
		"created": 1796842237,
		"id": "resp-1",
		"model": model,
		"object": "chat.completion.chunk",
	}
	if usage is not None:
		data["usage"] = usage
	return data


def sse(*chunks: dict[str, Any] | str, done: bool = True) -> bytes:
	"""Server-sent events for the chunks; a string is sent as the data line as it is."""
	lines = [f"data: {c if isinstance(c, str) else json.dumps(c)}\n\n" for c in chunks]
	if done:
		lines.append("data: [DONE]\n\n")
	return "".join(lines).encode("utf-8")


def streamed(body: bytes | Iterable[bytes]) -> httpx.Response:
	if isinstance(body, bytes):
		return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body)
	return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=_Stream(body))


def failure(status: int, error: dict[str, Any], *, headers: dict[str, str] | None = None) -> httpx.Response:
	"""An error answer the way Gemini sends it: the error object wrapped in a list."""
	return httpx.Response(status, headers=headers, json=[{"error": {"code": status, **error}}])


class _Stream(httpx.SyncByteStream):
	def __init__(self, parts: Iterable[bytes]) -> None:
		self.parts = parts

	def __iter__(self) -> Iterator[bytes]:
		yield from self.parts


def usage_of(turn: ScriptedTurn) -> dict[str, Any]:
	used = turn.usage
	prompt = used.input_tokens + used.cache_read_tokens
	data: dict[str, Any] = {
		"completion_tokens": used.output_tokens,
		"prompt_tokens": prompt,
		"total_tokens": prompt + used.output_tokens,
	}
	if used.cache_read_tokens:
		data["prompt_tokens_details"] = {"cached_tokens": used.cache_read_tokens}
	return data


def scripted_stream(turn: ScriptedTurn) -> bytes:
	"""A scripted reply as Gemini would stream it: text, then each tool call whole with the thought
	signature on the first, then the finish reason, with the usage on every chunk. Like Gemini it
	reports `stop` for a reply that ends in tool calls. `unavailable` cuts the stream off instead."""
	usage = usage_of(turn)
	chunks = [chunk({"content": text}, usage=usage) for text in turn.chunks if isinstance(text, str)]
	for i, call in enumerate(turn.tool_calls):
		entry: dict[str, Any] = {}
		if i == 0:
			entry["extra_content"] = {"google": {"thought_signature": f"sig-{call.id}"}}
		entry["function"] = {"arguments": json.dumps(call.input), "name": call.name}
		entry["id"] = call.id
		entry["type"] = "function"
		chunks.append(chunk({"tool_calls": [entry]}, usage=usage))
	if turn.error == "unavailable":
		return sse(*chunks, done=False)
	stop_reason = turn.stop_reason or ("tool_use" if turn.tool_calls else "end_turn")
	finish = "stop" if stop_reason == "tool_use" and turn.tool_calls else _FINISH[stop_reason]
	chunks.append(chunk(finish=finish, usage=usage, model=turn.model))
	return sse(*chunks)


class OpenAIScripted:
	"""Plays scripted replies through `OpenAICompatibleClient` over a fake transport, recording what the
	loop asked for the way `ScriptedClient` does, and the bytes that went over the wire."""

	def __init__(self, turns: Iterable[ScriptedTurn] = ()) -> None:
		self.turns = list(turns)
		self.requests: list[ScriptedRequest] = []
		self.bodies: list[bytes] = []
		self.client = OpenAICompatibleClient(
			api_key=KEY, transport=httpx.MockTransport(self._serve), sleep=lambda seconds: None
		)

	def stream_turn(
		self,
		*,
		system: str,
		messages: Sequence[Message],
		tools: Sequence[ToolSchema],
		on_text: Callable[[str], None],
		on_reset: Callable[[], None],
		should_stop: Callable[[], bool],
		timeout: float | None = None,
	) -> AssistantTurn:
		self.requests.append(ScriptedRequest(system, tuple(messages), tuple(tools), timeout))
		return self.client.stream_turn(
			system=system,
			messages=messages,
			tools=tools,
			on_text=on_text,
			on_reset=on_reset,
			should_stop=should_stop,
			timeout=timeout,
		)

	def _serve(self, request: httpx.Request) -> httpx.Response:
		self.bodies.append(request.content)
		return streamed(scripted_stream(self.turns.pop(0)))
