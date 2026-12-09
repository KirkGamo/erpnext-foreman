"""`LLMClient` over the official Anthropic SDK: streaming, adaptive thinking and prompt caching.

The SDK surface used is kept to `Anthropic(...)`, `client.beta.messages.stream(...)`, iterating the
stream, `get_final_message()`, `current_message_snapshot` and the SDK's error classes, so the tests can
drive the real SDK over a fake HTTP transport.
"""

import time
from collections.abc import Callable, Sequence
from typing import Any, Final

import anthropic

from foreman.agent.llm import (
	AssistantTurn,
	LLMNotConfigured,
	LLMRateLimited,
	LLMUnavailable,
	Message,
	StopReason,
	TextBlock,
	ToolCallBlock,
	ToolResultBlock,
	Usage,
)
from foreman.agent.tooling import ToolSchema, canonical_json

DEFAULT_MODEL: Final = "claude-opus-5-5"
DEFAULT_EFFORT: Final = "medium"
# Passed explicitly so the SDK does not take a base URL from the environment.
DEFAULT_BASE_URL: Final = "https://api.anthropic.com"
# Streaming makes a generous limit safe from HTTP timeouts, so a cut-off reply is rare.
MAX_OUTPUT_TOKENS: Final = 64_000
# On a policy decline the API reruns the request on a fallback model it picks for the decline's category.
FALLBACK_BETA: Final = "server-side-fallback-2026-07-01"
MAX_RETRIES: Final = 2
RETRY_BACKOFF_SECONDS: Final = (0.5, 1.0)
# Waits are cut into slices this long so a Stop press is noticed quickly.
WAIT_SLICE_SECONDS: Final = 0.25

_STOP_REASONS: Final[dict[str, StopReason]] = {
	"end_turn": "end_turn",
	"tool_use": "tool_use",
	"max_tokens": "max_tokens",
	"refusal": "refusal",
}
# Error types the API can send in the middle of a stream that mean "try again later".
_TRANSIENT_STREAM_ERRORS: Final = frozenset({"api_error", "overloaded_error", "timeout_error"})
# Blocks from a declined attempt that must not be sent back once a fallback model has taken over.
_DECLINED_ATTEMPT_BLOCKS: Final = frozenset({"thinking", "redacted_thinking", "tool_use", "server_tool_use"})


class AnthropicClient:
	"""Calls Claude through the Messages API.

	Nothing is read from the environment or from Frappe: the caller passes the key, model, effort and
	base URL. Refusal fallbacks are on by default against Anthropic's own API and off against any other
	host unless `fallbacks=True`. `http_client`, `sleep` and `monotonic` exist so tests can serve the
	API from a fake transport and never wait.
	"""

	def __init__(
		self,
		*,
		api_key: str,
		model: str = DEFAULT_MODEL,
		effort: str = DEFAULT_EFFORT,
		base_url: str | None = None,
		fallbacks: bool | None = None,
		http_client: anthropic.DefaultHttpxClient | None = None,
		sleep: Callable[[float], None] = time.sleep,
		monotonic: Callable[[], float] = time.monotonic,
	) -> None:
		if not api_key:
			raise ValueError("api_key is required")
		host = (base_url or DEFAULT_BASE_URL).rstrip("/")
		self.model = model
		self.effort = effort
		self.fallbacks = fallbacks if fallbacks is not None else host == DEFAULT_BASE_URL
		self._sleep = sleep
		self._monotonic = monotonic
		# The SDK's own retries would ignore the turn's deadline and Stop, so this client retries itself.
		self._client = anthropic.Anthropic(
			api_key=api_key, base_url=host, max_retries=0, http_client=http_client
		)

	def request_params(
		self, *, system: str, messages: Sequence[Message], tools: Sequence[ToolSchema]
	) -> dict[str, Any]:
		"""The keyword arguments for `client.beta.messages.stream`. Built the same way on every call, so
		the tools and system prompt are the same bytes and stay in the prompt cache."""
		params: dict[str, Any] = {
			"model": self.model,
			"max_tokens": MAX_OUTPUT_TOKENS,
			# Tools render before the system prompt, so this one breakpoint caches both.
			"system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
			"messages": [to_api_message(message) for message in messages],
			# Summarised thinking streams events while the model thinks, so Stop and the deadline are
			# checked then too. The summaries are never shown; they only travel back in `raw`.
			"thinking": {"type": "adaptive", "display": "summarized"},
			"output_config": {"effort": self.effort},
			# Caches the conversation up to its last block, so each round reads the rounds before it.
			"cache_control": {"type": "ephemeral"},
		}
		if tools:
			params["tools"] = [
				{
					"name": tool["name"],
					"description": tool["description"],
					"input_schema": tool["input_schema"],
				}
				for tool in tools
			]
		if self.fallbacks:
			params["betas"] = [FALLBACK_BETA]
			params["fallbacks"] = "default"
		return params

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
		# `on_reset` is never needed here: the API never withdraws content it has streamed. A fallback
		# model taking over mid-reply continues from the partial text, which stays part of the answer.
		params = self.request_params(system=system, messages=messages, tools=tools)
		deadline = None if timeout is None else self._monotonic() + timeout
		forwarded: list[str] = []
		retries = 0
		while True:
			left = None if deadline is None else deadline - self._monotonic()
			try:
				return self._stream_once(params, left, forwarded, on_text, should_stop)
			except (LLMUnavailable, LLMRateLimited) as error:
				# Text already on the user's screen cannot be taken back, so no retry after it.
				if forwarded or retries >= MAX_RETRIES:
					raise
				wait = getattr(error, "retry_after", None) or RETRY_BACKOFF_SECONDS[retries]
				if deadline is not None and wait >= deadline - self._monotonic():
					raise
				if not self._wait(wait, should_stop):
					return AssistantTurn("", (), "stopped", Usage(), self.model, None)
				retries += 1

	def _wait(self, seconds: float, should_stop: Callable[[], bool]) -> bool:
		"""Sleep in short slices. Returns False when Stop was pressed or the deadline passed meanwhile."""
		end = self._monotonic() + seconds
		while (left := end - self._monotonic()) > 0:
			if should_stop():
				return False
			self._sleep(min(WAIT_SLICE_SECONDS, left))
		return not should_stop()

	def _stream_once(
		self,
		params: dict[str, Any],
		left: float | None,
		forwarded: list[str],
		on_text: Callable[[str], None],
		should_stop: Callable[[], bool],
	) -> AssistantTurn:
		request = dict(params)
		if left is not None:
			request["timeout"] = max(left, 1.0)
		try:
			with self._client.beta.messages.stream(**request) as stream:
				for event in stream:
					if should_stop():
						# Leaving the `with` block closes the response and releases the connection.
						return _stopped_turn("".join(forwarded), stream.current_message_snapshot, self.model)
					if event.type == "text" and event.text:
						# The SDK's snapshot runs ahead of the events already handled, so a stopped reply
						# keeps only the text that was actually forwarded.
						forwarded.append(event.text)
						on_text(event.text)
				final = stream.get_final_message()
		except anthropic.RateLimitError as error:
			raise LLMRateLimited(_describe(error), retry_after=_retry_after(error)) from None
		except (
			anthropic.AuthenticationError,
			anthropic.PermissionDeniedError,
			anthropic.NotFoundError,
		) as error:
			# Only the class and status: the error must never carry the key or request headers into a log.
			raise LLMNotConfigured(_describe(error)) from None
		except anthropic.APIConnectionError as error:
			raise LLMUnavailable(type(error).__name__) from None
		except anthropic.APIStatusError as error:
			if error.status_code >= 500 or getattr(error, "type", None) in _TRANSIENT_STREAM_ERRORS:
				raise LLMUnavailable(_describe(error)) from None
			if getattr(error, "type", None) == "rate_limit_error":
				raise LLMRateLimited(_describe(error)) from None
			raise
		return _assistant_turn(final)


def to_api_message(message: Message) -> dict[str, Any]:
	"""One message in the API's shape. An assistant message with `raw` goes back exactly as it came."""
	if message.role == "assistant" and message.raw is not None:
		content = message.raw
	else:
		content = []
		for block in message.blocks:
			if isinstance(block, TextBlock):
				# The API refuses blank text blocks.
				if block.text.strip():
					content.append({"type": "text", "text": block.text})
			elif isinstance(block, ToolCallBlock):
				content.append({"type": "tool_use", "id": block.id, "name": block.name, "input": block.input})
			elif isinstance(block, ToolResultBlock):
				result: dict[str, Any] = {
					"type": "tool_result",
					"tool_use_id": block.call_id,
					"content": block.content
					if isinstance(block.content, str)
					else canonical_json(block.content),
				}
				if block.is_error:
					result["is_error"] = True
				content.append(result)
	if not content:
		# The API rejects an empty message, and one in the history would end the session for good.
		raise ValueError(f"refusing to send an empty {message.role} message")
	return {"role": message.role, "content": content}


def _replayable(content: list[dict[str, Any]]) -> list[dict[str, Any]]:
	"""The reply as it must be sent back. After a mid-reply fallback the declined attempt's reasoning
	and tool calls are dropped; the `fallback` block stays where it was."""
	boundary = max((i for i, block in enumerate(content) if block.get("type") == "fallback"), default=-1)
	return [
		block
		for i, block in enumerate(content)
		if i > boundary or block.get("type") not in _DECLINED_ATTEMPT_BLOCKS
	]


def _tokens(usage: Any) -> Usage:
	return Usage(
		input_tokens=getattr(usage, "input_tokens", None) or 0,
		output_tokens=getattr(usage, "output_tokens", None) or 0,
		cache_read_tokens=getattr(usage, "cache_read_input_tokens", None) or 0,
		cache_write_tokens=getattr(usage, "cache_creation_input_tokens", None) or 0,
	)


def _usage(usage: Any) -> Usage:
	"""Tokens for the whole call. After a fallback the top-level usage covers only the attempt that
	answered; `iterations` lists every attempt, declined ones included."""
	if usage is None:
		return Usage()
	iterations = getattr(usage, "iterations", None)
	if not iterations:
		return _tokens(usage)
	total = Usage()
	for iteration in iterations:
		total += _tokens(iteration)
	return total


def _assistant_turn(final: Any) -> AssistantTurn:
	raw = _replayable([block.to_dict() for block in final.content])
	text = "".join(block["text"] for block in raw if block["type"] == "text")
	tool_calls = tuple(
		ToolCallBlock(block["id"], block["name"], block.get("input", {}))
		for block in raw
		if block["type"] == "tool_use"
	)
	return AssistantTurn(
		text=text,
		tool_calls=tool_calls,
		stop_reason=_STOP_REASONS.get(final.stop_reason or "", "other"),
		usage=_usage(final.usage),
		model=final.model,
		raw=raw,
	)


def _stopped_turn(text: str, snapshot: Any, model: str) -> AssistantTurn:
	if snapshot is None:
		return AssistantTurn(text, (), "stopped", Usage(), model, None)
	return AssistantTurn(text, (), "stopped", _usage(snapshot.usage), snapshot.model or model, None)


def _describe(error: anthropic.APIStatusError) -> str:
	return f"{type(error).__name__} (HTTP {error.status_code}, {getattr(error, 'type', None) or 'no type'})"


def _retry_after(error: anthropic.APIStatusError) -> float | None:
	value = error.response.headers.get("retry-after")
	try:
		return float(value) if value is not None else None
	except ValueError:
		return None
