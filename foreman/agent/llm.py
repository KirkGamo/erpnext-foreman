"""The provider-neutral LLM client contract and the scripted client (docs/contracts.md section 2).

The loop only sees these types, so it does not know which model is behind it. `AnthropicClient` lives
in `anthropic_client.py` to keep the SDK out of everything else.
"""

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, Literal, Protocol, get_args

from pydantic import JsonValue

from foreman.agent.tooling import ToolSchema

StopReason = Literal["end_turn", "tool_use", "max_tokens", "refusal", "stopped", "other"]
STOP_REASONS: Final = frozenset(get_args(StopReason))


@dataclass(frozen=True)
class TextBlock:
	text: str


@dataclass(frozen=True)
class ToolCallBlock:
	id: str
	name: str
	input: JsonValue


@dataclass(frozen=True)
class ToolResultBlock:
	call_id: str
	content: JsonValue
	is_error: bool = False


Block = TextBlock | ToolCallBlock | ToolResultBlock


@dataclass(frozen=True)
class Message:
	role: Literal["user", "assistant"]
	blocks: tuple[Block, ...]
	# The provider's own form of an assistant message, sent back exactly as it came.
	raw: JsonValue | None = None

	def to_dict(self) -> dict[str, Any]:
		"""The JSON form a store keeps; `from_dict` gives back an equal message."""
		return {
			"role": self.role,
			"blocks": [_block_to_dict(block) for block in self.blocks],
			"raw": self.raw,
		}

	@classmethod
	def from_dict(cls, data: Mapping[str, Any]) -> Message:
		return cls(
			role=data["role"],
			blocks=tuple(_block_from_dict(block) for block in data["blocks"]),
			raw=data.get("raw"),
		)

	@property
	def text(self) -> str:
		return "".join(block.text for block in self.blocks if isinstance(block, TextBlock))


def _block_to_dict(block: Block) -> dict[str, Any]:
	if isinstance(block, TextBlock):
		return {"type": "text", "text": block.text}
	if isinstance(block, ToolCallBlock):
		return {"type": "tool_call", "id": block.id, "name": block.name, "input": block.input}
	return {
		"type": "tool_result",
		"call_id": block.call_id,
		"content": block.content,
		"is_error": block.is_error,
	}


def _block_from_dict(data: Mapping[str, Any]) -> Block:
	kind = data["type"]
	if kind == "text":
		return TextBlock(data["text"])
	if kind == "tool_call":
		return ToolCallBlock(data["id"], data["name"], data["input"])
	if kind == "tool_result":
		return ToolResultBlock(data["call_id"], data["content"], bool(data.get("is_error")))
	raise ValueError(f"unknown block type: {kind}")


@dataclass(frozen=True)
class Usage:
	input_tokens: int = 0
	output_tokens: int = 0
	cache_read_tokens: int = 0
	cache_write_tokens: int = 0

	def __add__(self, other: Usage) -> Usage:
		return Usage(
			self.input_tokens + other.input_tokens,
			self.output_tokens + other.output_tokens,
			self.cache_read_tokens + other.cache_read_tokens,
			self.cache_write_tokens + other.cache_write_tokens,
		)

	@property
	def counted_tokens(self) -> int:
		"""What counts towards the turn's token ceiling: everything except reads from the prompt cache."""
		return self.input_tokens + self.cache_write_tokens + self.output_tokens

	def as_dict(self) -> dict[str, int]:
		return {
			"input_tokens": self.input_tokens,
			"output_tokens": self.output_tokens,
			"cache_read_tokens": self.cache_read_tokens,
			"cache_write_tokens": self.cache_write_tokens,
		}


@dataclass(frozen=True)
class AssistantTurn:
	text: str
	tool_calls: tuple[ToolCallBlock, ...]
	stop_reason: StopReason
	usage: Usage
	model: str
	raw: JsonValue


class LLMUnavailable(Exception):
	"""The provider could not be reached or failed after the client's own retries."""


class LLMNotConfigured(Exception):
	"""The provider turned the request away because of its configuration: the key, its permissions or
	the model name. Retrying will not help until someone changes the settings."""


class LLMRateLimited(Exception):
	"""The provider is rate limiting us. `retry_after` is in seconds, when the provider said."""

	def __init__(self, message: str = "rate limited", *, retry_after: float | None = None) -> None:
		super().__init__(message)
		self.retry_after = retry_after


class LLMClient(Protocol):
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
		"""Make one model call and stream its text. `timeout` is the time left before the turn's deadline."""
		...


@dataclass(frozen=True)
class ScriptedRequest:
	"""Exactly what a `ScriptedClient` was asked, so tests can assert on the request."""

	system: str
	messages: tuple[Message, ...]
	tools: tuple[ToolSchema, ...]
	timeout: float | None


RESET: Final = "reset"


@dataclass(frozen=True)
class ScriptedTurn:
	"""One scripted model reply.

	`chunks` are streamed in order. A chunk `{"reset": true}` withdraws the text streamed so far, as a
	provider replacing its reply would. `error` is raised after the chunks: `unavailable`,
	`rate_limited` or `crash` (an unexpected exception).
	"""

	chunks: tuple[str | dict[str, Any], ...] = ()
	tool_calls: tuple[ToolCallBlock, ...] = ()
	stop_reason: StopReason | None = None
	usage: Usage = field(default_factory=Usage)
	model: str = "scripted"
	error: Literal["unavailable", "rate_limited", "crash"] | None = None
	retry_after: float | None = None

	@classmethod
	def from_data(cls, data: Mapping[str, Any]) -> ScriptedTurn:
		stop_reason = data.get("stop_reason")
		if stop_reason is not None and stop_reason not in STOP_REASONS:
			raise ValueError(f"unknown stop reason: {stop_reason}")
		chunks = data.get("chunks")
		if chunks is None:
			chunks = [data["text"]] if data.get("text") else []
		return cls(
			chunks=tuple(chunks),
			tool_calls=tuple(
				ToolCallBlock(call["id"], call["name"], call.get("input", {}))
				for call in data.get("tool_calls", ())
			),
			stop_reason=stop_reason,
			usage=Usage(**data.get("usage", {})),
			model=data.get("model", "scripted"),
			error=data.get("error"),
			retry_after=data.get("retry_after"),
		)


@dataclass(frozen=True)
class Script:
	"""The replies for one user message. `match` is a case-insensitive phrase looked for in what the
	user typed; a script without one matches anything."""

	turns: tuple[ScriptedTurn, ...]
	match: str | None = None

	def matches(self, user_text: str) -> bool:
		return self.match is None or self.match.casefold() in user_text.casefold()


class ScriptExhausted(RuntimeError):
	"""The model was called more often than the script allows."""


class ScriptedClient:
	"""Plays scripted replies instead of calling a model. Used by the tests and by replay mode.

	Built from a plain list of turns, the replies are played in order across every call. Built from
	scripts, each new user message picks the first script whose `match` it contains and plays that
	script's turns for the rounds of the turn.
	"""

	def __init__(self, turns: Iterable[ScriptedTurn] = (), *, scripts: Iterable[Script] = ()) -> None:
		self.scripts = tuple(scripts)
		self._queue: list[ScriptedTurn] = list(turns)
		self.requests: list[ScriptedRequest] = []

	@classmethod
	def from_data(cls, data: Sequence[Mapping[str, Any]] | Mapping[str, Any]) -> ScriptedClient:
		"""Load from JSON-shaped data: a list of turns, or `{"scripts": [{"match", "turns"}]}`."""
		if isinstance(data, Mapping):
			return cls(
				scripts=[
					Script(
						turns=tuple(ScriptedTurn.from_data(turn) for turn in script["turns"]),
						match=script.get("match"),
					)
					for script in data["scripts"]
				]
			)
		return cls(ScriptedTurn.from_data(turn) for turn in data)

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
		turn = self._next(messages)
		text: list[str] = []
		for chunk in turn.chunks:
			if should_stop():
				return AssistantTurn("".join(text), (), "stopped", turn.usage, turn.model, None)
			if isinstance(chunk, Mapping):
				if chunk.get(RESET):
					text.clear()
					on_reset()
				continue
			text.append(chunk)
			on_text(chunk)
		if turn.error == "unavailable":
			raise LLMUnavailable("scripted outage")
		if turn.error == "rate_limited":
			raise LLMRateLimited(retry_after=turn.retry_after)
		if turn.error == "crash":
			raise RuntimeError("scripted crash")
		stop_reason = turn.stop_reason or ("tool_use" if turn.tool_calls else "end_turn")
		# No provider form to keep: the neutral blocks are the whole message.
		return AssistantTurn("".join(text), turn.tool_calls, stop_reason, turn.usage, turn.model, None)

	def _next(self, messages: Sequence[Message]) -> ScriptedTurn:
		if self.scripts and _starts_turn(messages):
			user_text = typed_text(messages[-1])
			script = next((s for s in self.scripts if s.matches(user_text)), None)
			if script is None:
				raise LLMUnavailable("no scripted reply matches this message")
			self._queue = list(script.turns)
		if not self._queue:
			raise ScriptExhausted("the script has no reply left for this call")
		return self._queue.pop(0)


def _starts_turn(messages: Sequence[Message]) -> bool:
	"""A request starts a turn when it ends with what the user typed rather than with tool results."""
	return (
		bool(messages)
		and messages[-1].role == "user"
		and not any(isinstance(block, ToolResultBlock) for block in messages[-1].blocks)
	)


def typed_text(message: Message) -> str:
	"""What the user typed in a message. The first text block is the context block; the user's own
	words come last."""
	texts = [block.text for block in message.blocks if isinstance(block, TextBlock)]
	return texts[-1] if texts else ""
