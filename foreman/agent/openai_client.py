"""`LLMClient` for chat-completions endpoints in the OpenAI style, over plain HTTP.

Google's Gemini API is the first provider; another hosted provider or a local server needs only a
different `Provider`. Plain `httpx` rather than an SDK keeps every provider-specific field of a reply
exactly as it arrived: Gemini rejects the next request if a tool call comes back without the thought
signature it was given.
"""

import copy
import json
import queue
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Final
from zoneinfo import ZoneInfo

import httpx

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
from foreman.agent.retry import WAIT_SLICE_SECONDS, with_retries
from foreman.agent.tooling import ToolSchema, canonical_json

# Used when the provider names no reset time for a daily quota.
DAILY_QUOTA_RETRY_AFTER: Final = 3600.0
# How long a request may take when the caller sets no deadline.
NO_DEADLINE_TIMEOUT: Final = 600.0


@dataclass(frozen=True)
class Provider:
	"""What differs between chat-completions providers.

	`efforts` are the values the provider accepts for `reasoning_effort`; empty means any value is
	passed through. `strip_schema_keywords` are JSON Schema keywords removed from tool parameters
	because the provider rejects them. `daily_reset_zone` is the time zone whose midnight resets a
	daily quota.
	"""

	name: str
	base_url: str = ""
	default_model: str = ""
	default_effort: str | None = None
	efforts: frozenset[str] = frozenset()
	max_tokens: int | None = None
	strip_schema_keywords: frozenset[str] = frozenset()
	refusal_reasons: frozenset[str] = frozenset({"content_filter"})
	daily_reset_zone: str | None = None


# Checked against gemini-3.5-flash-lite: a pydantic schema with $defs, $ref, anyOf, const, format,
# bounds and additionalProperties is accepted as it is, so no keyword is stripped.
GEMINI: Final = Provider(
	name="gemini",
	base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
	default_model="gemini-3.5-flash-lite",
	default_effort="low",
	# `xhigh` is accepted by the Gemini 4 models only; the others answer 400.
	efforts=frozenset({"minimal", "low", "medium", "high", "xhigh"}),
	max_tokens=65_536,
	refusal_reasons=frozenset({"content_filter", "safety", "prohibited_content", "blocklist", "spii"}),
	daily_reset_zone="America/Los_Angeles",
)
# Any other OpenAI-style endpoint, such as a local Ollama server; the caller gives the base URL.
GENERIC: Final = Provider(name="openai-compatible")

_END: Final = object()
_DONE: Final = object()
# Delta fields that stream in pieces and are joined; every other field is merged as it arrives. The
# reasoning fields some servers send (Ollama, DeepSeek) are kept whole in `raw` like the rest.
_STREAMED_TEXT: Final = frozenset({"content", "refusal", "reasoning", "reasoning_content"})


class ProviderError(RuntimeError):
	"""The provider turned the request down for a reason retrying will not fix, such as a malformed
	history. The message carries the provider's own explanation, never the key."""


class OpenAICompatibleClient:
	"""Calls a chat-completions endpoint with streaming.

	Nothing is read from the environment or from Frappe. Build it inside the job, never at import time,
	and reuse one instance per worker: it holds a connection pool, which `close()` (or leaving a `with`
	block) releases. `transport`, `sleep`, `monotonic` and `now` exist so tests can serve the API from a
	fake transport, never wait and fix the time of day.
	"""

	def __init__(
		self,
		*,
		api_key: str,
		model: str | None = None,
		base_url: str | None = None,
		effort: str | None = None,
		provider: Provider = GEMINI,
		transport: httpx.BaseTransport | None = None,
		sleep: Callable[[float], None] = time.sleep,
		monotonic: Callable[[], float] = time.monotonic,
		now: Callable[[], datetime] = lambda: datetime.now(UTC),
	) -> None:
		self.provider = provider
		self.model = model or provider.default_model
		if not self.model:
			raise ValueError("model is required")
		base = base_url or provider.base_url
		if not base:
			raise ValueError("base_url is required")
		self.effort = effort if effort is not None else provider.default_effort
		if self.effort is not None and provider.efforts and self.effort not in provider.efforts:
			raise ValueError(f"{provider.name} does not accept the effort {self.effort!r}")
		self.url = base.rstrip("/") + "/chat/completions"
		api_key = api_key.strip()
		if not api_key.isascii() or any(c in api_key for c in "\r\n"):
			# Said without the key: it must not reach a log, and httpx would fail on it with the key quoted.
			raise LLMNotConfigured("the API key has characters an HTTP header cannot carry")
		self._api_key = api_key
		self._sleep = sleep
		self._monotonic = monotonic
		self._now = now
		headers = {"Content-Type": "application/json", "Accept": "text/event-stream"}
		if api_key:
			headers["Authorization"] = f"Bearer {api_key}"
		# httpx does not retry on its own; `with_retries` does, within the deadline.
		self._http = httpx.Client(transport=transport, headers=headers)

	def close(self) -> None:
		self._http.close()

	def __enter__(self) -> OpenAICompatibleClient:
		return self

	def __exit__(self, *exc_info: object) -> None:
		self.close()

	def request_body(
		self, *, system: str, messages: Sequence[Message], tools: Sequence[ToolSchema]
	) -> dict[str, Any]:
		"""The JSON body. Built the same way on every call, so earlier messages keep the same bytes and
		any prefix cache on the provider's side stays valid."""
		body: dict[str, Any] = {
			"model": self.model,
			"messages": [{"role": "system", "content": system}, *to_api_messages(messages)],
			"stream": True,
			"stream_options": {"include_usage": True},
		}
		if tools:
			body["tools"] = [
				{
					"type": "function",
					"function": {
						"name": tool["name"],
						"description": tool["description"],
						"parameters": strip_keywords(
							tool["input_schema"], self.provider.strip_schema_keywords
						),
					},
				}
				for tool in tools
			]
		if self.effort is not None:
			body["reasoning_effort"] = self.effort
		if self.provider.max_tokens:
			body["max_tokens"] = self.provider.max_tokens
		return body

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
		# `on_reset` is never needed: these endpoints only ever append to a reply.
		body = json.dumps(
			self.request_body(system=system, messages=messages, tools=tools),
			ensure_ascii=False,
			separators=(",", ":"),
		).encode("utf-8")
		forwarded: list[str] = []
		turn = with_retries(
			lambda left: self._stream_once(body, left, forwarded, on_text, should_stop),
			timeout=timeout,
			has_output=lambda: bool(forwarded),
			should_stop=should_stop,
			sleep=self._sleep,
			monotonic=self._monotonic,
		)
		return turn or AssistantTurn("", (), "stopped", Usage(), self.model, None)

	def _stream_once(
		self,
		body: bytes,
		left: float | None,
		forwarded: list[str],
		on_text: Callable[[str], None],
		should_stop: Callable[[], bool],
	) -> AssistantTurn:
		# The response is read on its own thread so Stop and the deadline are noticed even while the
		# model is thinking and nothing arrives. That thread never calls back into the caller.
		items: queue.SimpleQueue[Any] = queue.SimpleQueue()
		link = _Link()
		reader = threading.Thread(
			target=self._read, args=(body, left, items, link), name="foreman-llm-stream", daemon=True
		)
		reader.start()
		reply = _Reply(self)
		try:
			while True:
				try:
					item = items.get(timeout=WAIT_SLICE_SECONDS)
				except queue.Empty:
					if should_stop():
						return reply.stopped("".join(forwarded))
					continue
				if item is _DONE:
					break
				if item is _END or isinstance(item, LLMUnavailable):
					# A connection that drops after the finish reason has lost nothing of the reply.
					if reply.finished:
						break
					if item is _END:
						raise LLMUnavailable("the stream ended before the reply was finished")
				if isinstance(item, BaseException):
					raise item
				if should_stop():
					return reply.stopped("".join(forwarded))
				text = reply.add(item)
				if text:
					forwarded.append(text)
					on_text(text)
		finally:
			# Closing the response ends a read still waiting on the network; the reader absorbs that.
			link.close()
		return reply.turn()

	def _read(self, body: bytes, left: float | None, items: queue.SimpleQueue[Any], link: _Link) -> None:
		"""Runs on the reader thread: puts each parsed chunk, a mapped error or an end marker on `items`."""
		seconds = NO_DEADLINE_TIMEOUT if left is None else max(left, 1.0)
		try:
			with self._http.stream("POST", self.url, content=body, timeout=seconds) as response:
				if not link.attach(response):
					return
				content_type = response.headers.get("content-type", "text/event-stream")
				if response.status_code >= 400 or "text/event-stream" not in content_type:
					response.read()
					items.put(self._answer_error(response))
					return
				for data in _sse_data(link.lines(response)):
					if data == "[DONE]":
						items.put(_DONE)
						return
					try:
						items.put(json.loads(data))
					except ValueError:
						items.put(LLMUnavailable("the provider sent a chunk that is not JSON"))
						return
		except httpx.TransportError as error:
			# Covers timeouts and dropped connections; the name is enough and carries no request data.
			items.put(LLMUnavailable(type(error).__name__))
		except Exception as error:
			items.put(error)
		finally:
			items.put(_END)

	def _answer_error(self, response: httpx.Response) -> Exception:
		"""The exception for an answer that is not a stream: an error status, or a 200 carrying an error."""
		body = _json(response.content)
		status = response.status_code
		if status < 400:
			error = _error_object(body)
			if not error:
				return LLMUnavailable(f"{self.provider.name} answered without a stream")
			status = _status_of(error)
		return self.status_error(status, response.headers, body)

	def status_error(self, status: int, headers: Mapping[str, str], body: Any) -> Exception:
		"""The exception for an error answer, from its HTTP status and the provider's error body."""
		error = _error_object(body)
		code = str(error.get("status") or error.get("type") or "")
		message = self._redact(str(error.get("message") or ""))[:500]
		detail = f"{self.provider.name} answered HTTP {status}" + (f" {code}" if code else "")
		if message:
			detail += f": {message}"
		if status == 429:
			if _is_daily_quota(error):
				return LLMRateLimited(detail, retry_after=self._until_daily_reset())
			return LLMRateLimited(detail, retry_after=_retry_delay(error, headers))
		if status in (401, 403, 404) or (status == 400 and _is_key_error(error, message)):
			return LLMNotConfigured(detail)
		if status == 408 or status >= 500:
			return LLMUnavailable(detail)
		return ProviderError(detail)

	def _until_daily_reset(self) -> float:
		zone = self.provider.daily_reset_zone
		if zone is None:
			return DAILY_QUOTA_RETRY_AFTER
		now = self._now().astimezone(UTC)
		local = now.astimezone(ZoneInfo(zone))
		midnight = datetime.combine(
			local.date() + timedelta(days=1), datetime.min.time(), tzinfo=local.tzinfo
		)
		# Subtracted in UTC: on the day the clocks change, local wall time is an hour off.
		return max((midnight.astimezone(UTC) - now).total_seconds(), 1.0)

	def _redact(self, text: str) -> str:
		return text.replace(self._api_key, "[key]") if self._api_key else text


class _Link:
	"""What the caller and the reader thread share: the open response, and whether to give up."""

	def __init__(self) -> None:
		self._lock = threading.Lock()
		self._closed = False
		self._response: httpx.Response | None = None

	def attach(self, response: httpx.Response) -> bool:
		"""Called by the reader once the response is open. False when the caller has already left."""
		with self._lock:
			self._response = response
			return not self._closed

	def lines(self, response: httpx.Response) -> Iterator[str]:
		for line in response.iter_lines():
			if self._closed:
				return
			yield line

	def close(self) -> None:
		with self._lock:
			self._closed = True
			response = self._response
		if response is not None:
			response.close()


@dataclass
class _ToolCall:
	"""One tool call being assembled, kept as the provider's own dict so unknown fields survive."""

	data: dict[str, Any]
	index: int | None


@dataclass
class _Reply:
	"""The reply being assembled from chunks."""

	client: OpenAICompatibleClient
	message: dict[str, Any] = field(default_factory=lambda: {"role": "assistant"})
	calls: list[_ToolCall] = field(default_factory=list)
	finish_reason: str | None = None
	usage: Mapping[str, Any] | None = None
	model: str | None = None

	@property
	def finished(self) -> bool:
		return self.finish_reason is not None

	def add(self, chunk: Any) -> str:
		"""Take one chunk in and return the text it adds."""
		error = _error_object(chunk)
		if error or (isinstance(chunk, Mapping) and "error" in chunk):
			# An error after the response started arrives as a chunk of its own, list-wrapped by Gemini.
			raise self.client.status_error(_status_of(error), {}, chunk)
		if not isinstance(chunk, Mapping):
			raise LLMUnavailable("the provider sent a chunk that is not an object")
		self.model = chunk.get("model") or self.model
		if chunk.get("usage"):
			# Providers repeat the running total; the last one counts.
			self.usage = chunk["usage"]
		text = ""
		for choice in chunk.get("choices") or ():
			delta = choice.get("delta") or {}
			for key, value in delta.items():
				if key == "role" or value is None:
					continue
				if key == "tool_calls":
					for call in value:
						self._add_call(call)
				elif key in _STREAMED_TEXT and isinstance(value, str):
					self.message[key] = self.message.get(key, "") + value
					if key == "content":
						text += value
				else:
					_merge(self.message, key, value)
			if choice.get("finish_reason"):
				self.finish_reason = choice["finish_reason"]
		return text

	def _add_call(self, delta: Mapping[str, Any]) -> None:
		index = delta.get("index")
		function = delta.get("function")
		named = isinstance(function, Mapping) and bool(function.get("name"))
		call = self._find_call(delta.get("id") or None, index, named)
		new = call is None
		if call is None:
			# Gemini sends each call whole, with an id and without `index`; OpenAI sends `index` and
			# puts the id only on a call's first piece.
			call = _ToolCall({}, index)
			self.calls.append(call)
			self.message.setdefault("tool_calls", []).append(call.data)
		for key, value in delta.items():
			if key == "index" or value is None:
				continue
			if key == "function" and isinstance(value, Mapping):
				function = call.data.setdefault("function", {})
				for part, piece in value.items():
					if part == "arguments" and isinstance(piece, str):
						function["arguments"] = function.get("arguments", "") + piece
					elif piece is not None:
						function.setdefault(part, piece)
			elif key in ("id", "type"):
				if value != "":
					call.data.setdefault(key, value)
			else:
				_merge(call.data, key, value)
		if new and not call.data.get("id"):
			# The tool result must name the call, so a call without an id gets one, written into `raw`
			# so the replayed call and its result still match.
			taken = {other.data.get("id") for other in self.calls}
			number = len(self.calls)
			while f"call_{number}" in taken:
				number += 1
			call.data["id"] = f"call_{number}"

	def _find_call(self, call_id: str | None, index: int | None, named: bool) -> _ToolCall | None:
		"""The call a piece continues, or None when it starts a new one."""
		if call_id is not None:
			return next((call for call in self.calls if call.data.get("id") == call_id), None)
		if index is not None:
			return next((call for call in reversed(self.calls) if call.index == index), None)
		if named:
			return None
		return self.calls[-1] if self.calls else None

	def turn(self) -> AssistantTurn:
		text = self.message.get("content", "")
		tool_calls = tuple(_tool_call_block(call.data) for call in self.calls)
		return AssistantTurn(
			text=text,
			tool_calls=tool_calls,
			stop_reason=self._stop_reason(bool(tool_calls)),
			usage=_usage(self.usage),
			model=self.model or self.client.model,
			raw=self.message,
		)

	def stopped(self, text: str) -> AssistantTurn:
		return AssistantTurn(text, (), "stopped", _usage(self.usage), self.model or self.client.model, None)

	def _stop_reason(self, has_calls: bool) -> StopReason:
		reason = (self.finish_reason or "").lower()
		if reason in ("tool_calls", "function_call"):
			return "tool_use"
		if reason == "stop":
			# Gemini reports `stop` for a reply that ends in tool calls.
			return "tool_use" if has_calls else "end_turn"
		if reason == "length":
			return "max_tokens"
		if reason in self.client.provider.refusal_reasons:
			return "refusal"
		return "other"


def to_api_messages(messages: Sequence[Message]) -> list[dict[str, Any]]:
	"""The conversation in chat-completions form. An assistant message this kind of client produced is
	sent back exactly as it came; tool results become one `tool` message each, in order."""
	converted: list[dict[str, Any]] = []
	for message in messages:
		if message.role == "assistant":
			converted.append(_assistant_message(message))
			continue
		results = [block for block in message.blocks if isinstance(block, ToolResultBlock)]
		for result in results:
			converted.append(
				{
					"role": "tool",
					"tool_call_id": result.call_id,
					"content": result.content
					if isinstance(result.content, str)
					else canonical_json(result.content),
				}
			)
		texts = [
			block.text for block in message.blocks if isinstance(block, TextBlock) and block.text.strip()
		]
		if texts:
			converted.append({"role": "user", "content": "\n\n".join(texts)})
		elif not results:
			raise ValueError("refusing to send an empty user message")
	return converted


def _assistant_message(message: Message) -> dict[str, Any]:
	raw = message.raw
	if isinstance(raw, Mapping) and raw.get("role") == "assistant":
		return dict(raw)
	# A message from another provider, or none: rebuilt from the neutral blocks.
	converted: dict[str, Any] = {"role": "assistant"}
	text = message.text
	if text.strip():
		converted["content"] = text
	calls = [block for block in message.blocks if isinstance(block, ToolCallBlock)]
	if calls:
		converted["tool_calls"] = [
			{
				"id": call.id,
				"type": "function",
				"function": {
					"name": call.name,
					"arguments": call.input if isinstance(call.input, str) else canonical_json(call.input),
				},
			}
			for call in calls
		]
	if len(converted) == 1:
		raise ValueError("refusing to send an empty assistant message")
	return converted


def strip_keywords(schema: Any, keywords: frozenset[str]) -> Any:
	"""A copy of `schema` without the given keywords at any depth. Property names are left alone."""
	if not keywords:
		return schema
	if isinstance(schema, list):
		return [strip_keywords(item, keywords) for item in schema]
	if not isinstance(schema, Mapping):
		return schema
	cleaned: dict[str, Any] = {}
	for key, value in schema.items():
		if key in keywords:
			continue
		if key in ("properties", "$defs", "definitions") and isinstance(value, Mapping):
			cleaned[key] = {name: strip_keywords(sub, keywords) for name, sub in value.items()}
		else:
			cleaned[key] = strip_keywords(value, keywords)
	return cleaned


def _tool_call_block(data: Mapping[str, Any]) -> ToolCallBlock:
	function = data.get("function") or {}
	arguments = function.get("arguments") or ""
	if not arguments.strip():
		tool_input: Any = {}
	else:
		try:
			tool_input = json.loads(arguments)
		except ValueError:
			# Passed on as the text it is: the registry refuses it as invalid input and the model can
			# send the call again, as it would after any other invalid input.
			tool_input = arguments
	return ToolCallBlock(str(data.get("id") or ""), str(function.get("name") or ""), tool_input)


def _usage(usage: Mapping[str, Any] | None) -> Usage:
	"""Tokens in the loop's terms. `prompt_tokens` includes cached tokens, which are counted apart.
	Gemini leaves thinking out of `completion_tokens` but not out of `total_tokens`."""
	if not usage:
		return Usage()
	prompt = usage.get("prompt_tokens") or 0
	cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
	completion = usage.get("completion_tokens") or 0
	total = usage.get("total_tokens") or 0
	return Usage(
		input_tokens=max(prompt - cached, 0),
		output_tokens=max(completion, total - prompt),
		cache_read_tokens=cached,
		cache_write_tokens=0,
	)


def _merge(target: dict[str, Any], key: str, value: Any) -> None:
	"""Keep a field the client does not know, as it came. Objects sent in parts are merged."""
	current = target.get(key)
	if isinstance(current, dict) and isinstance(value, Mapping):
		for sub_key, sub_value in value.items():
			_merge(current, sub_key, sub_value)
	else:
		target[key] = copy.deepcopy(value)


def _sse_data(lines: Iterator[str]) -> Iterator[str]:
	"""The `data` payloads of a server-sent event stream, one per event."""
	parts: list[str] = []
	for line in lines:
		if not line:
			if parts:
				yield "\n".join(parts)
				parts = []
		elif line.startswith("data:"):
			parts.append(line[5:].removeprefix(" "))
	if parts:
		yield "\n".join(parts)


def _json(content: bytes) -> Any:
	try:
		return json.loads(content)
	except ValueError:
		return None


def _error_object(body: Any) -> Mapping[str, Any]:
	"""The `error` object of an error body. Gemini wraps it in a list; OpenAI-style servers do not."""
	if isinstance(body, list) and body:
		body = body[0]
	if isinstance(body, Mapping):
		error = body.get("error")
		if isinstance(error, Mapping):
			return error
		if isinstance(error, str):
			return {"message": error}
	return {}


def _status_of(error: Mapping[str, Any]) -> int:
	code = error.get("code")
	if isinstance(code, int):
		return code
	status = str(error.get("status") or error.get("type") or "").upper()
	if status == "RESOURCE_EXHAUSTED" or "RATE_LIMIT" in status:
		return 429
	return 500 if status in ("", "INTERNAL", "UNAVAILABLE", "SERVER_ERROR") else 400


def _details(error: Mapping[str, Any], kind: str) -> list[Mapping[str, Any]]:
	details = error.get("details")
	if not isinstance(details, list):
		return []
	return [d for d in details if isinstance(d, Mapping) and str(d.get("@type", "")).endswith(kind)]


def _is_daily_quota(error: Mapping[str, Any]) -> bool:
	"""Google names the quota that was hit, such as `GenerateRequestsPerDayPerProjectPerModel-FreeTier`."""
	for failure in _details(error, "QuotaFailure"):
		for violation in failure.get("violations") or ():
			if isinstance(violation, Mapping) and "perday" in str(violation.get("quotaId", "")).lower():
				return True
	return False


def _is_key_error(error: Mapping[str, Any], message: str) -> bool:
	# Gemini answers a bad key with 400 INVALID_ARGUMENT, "Please pass a valid API key".
	reasons = {str(info.get("reason", "")) for info in _details(error, "ErrorInfo")}
	return "API_KEY_INVALID" in reasons or "api key" in message.lower()


def _retry_delay(error: Mapping[str, Any], headers: Mapping[str, str]) -> float | None:
	for info in _details(error, "RetryInfo"):
		delay = str(info.get("retryDelay", ""))
		try:
			return float(delay.removesuffix("s"))
		except ValueError:
			continue
	value = headers.get("retry-after")
	try:
		return float(value) if value is not None else None
	except ValueError:
		return None
