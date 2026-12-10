"""The agent loop: one user message in, one finished or failed turn out (docs/contracts.md section 3).

Only a turn that completes becomes part of the conversation the model sees again. Every other ending
is a failed turn: its messages are stored for the audit trail but `Store.load_history` leaves them out,
so the next request is always well formed.
"""

import traceback
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any, Final, Literal, Protocol
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import JsonValue

from foreman.agent.events import TurnEvents
from foreman.agent.llm import (
	AssistantTurn,
	LLMClient,
	LLMNotConfigured,
	LLMRateLimited,
	LLMUnavailable,
	Message,
	TextBlock,
	ToolCallBlock,
	ToolResultBlock,
	Usage,
)
from foreman.agent.tooling import (
	DocRef,
	PageContext,
	ToolContext,
	ToolRegistry,
	ToolResult,
	ToolSchema,
	UserContext,
	canonical_json,
	to_json,
)

STOPPED: Final = "stopped"
TIMEOUT: Final = "timeout"
TOOL_LIMIT: Final = "tool_limit"
TOKEN_LIMIT: Final = "token_limit"
TRUNCATED: Final = "truncated"
REFUSED: Final = "refused"
MODEL_UNREACHABLE: Final = "model_unreachable"
RATE_LIMITED: Final = "rate_limited"
INTERNAL: Final = "internal"
NOT_CONFIGURED: Final = "not_configured"

FAILURE_CODES: Final = frozenset(
	{
		STOPPED,
		TIMEOUT,
		TOOL_LIMIT,
		TOKEN_LIMIT,
		TRUNCATED,
		REFUSED,
		MODEL_UNREACHABLE,
		RATE_LIMITED,
		INTERNAL,
		NOT_CONFIGURED,
	}
)
RETRYABLE: Final = frozenset({MODEL_UNREACHABLE, RATE_LIMITED, INTERNAL})
# A rate limit lifting this far ahead is a used-up daily quota, which pressing Retry will not fix.
LONG_RATE_LIMIT_SECONDS: Final = 3600.0

# How the `previous turn:` line of the context block describes each way a turn can end early.
PREVIOUS_TURN_ENDINGS: Final = {
	STOPPED: "stopped by the user before it finished",
	TIMEOUT: "ran out of time before it finished",
	TOOL_LIMIT: "reached the limit on tool calls before it finished",
	TOKEN_LIMIT: "reached the token limit before it finished",
	TRUNCATED: "was cut off before it finished",
	REFUSED: "was declined by the model",
	MODEL_UNREACHABLE: "could not reach the model",
	RATE_LIMITED: "was turned away by the model provider's rate limit",
	INTERNAL: "failed with an unexpected error",
	NOT_CONFIGURED: "could not reach the model because Foreman is not set up correctly",
}

Event = dict[str, Any]


@dataclass(frozen=True)
class Limits:
	max_tool_rounds: int = 12
	turn_timeout_seconds: int = 90
	# Input plus cache write plus output, summed over the rounds of one turn; reads from the cache are free.
	max_turn_tokens: int = 500_000
	# Completed turns. Enforced when a message is accepted, not by the loop.
	max_session_turns: int = 40


@dataclass(frozen=True)
class MessageMeta:
	stop_reason: str | None = None
	model: str | None = None
	usage: Usage = field(default_factory=Usage)


@dataclass(frozen=True)
class ActionOutcome:
	action_id: str
	status: str
	# What happened, worded to follow the action id: "approved: created Purchase Order PUR-ORD-2026-00042".
	description: str


@dataclass(frozen=True)
class ToolLogEntry:
	session_id: str
	turn_id: str
	call_id: str
	user: str
	tool_name: str
	input: JsonValue
	summary: str
	outcome: str | None
	row_count: int | None
	is_error: bool
	duration_ms: int
	# "permission" or "allowlist" when the call was refused (ToolResult.refusal).
	refusal: str | None = None


@dataclass(frozen=True)
class TurnResult:
	status: Literal["completed", "failed"]
	text: str
	refs: tuple[DocRef, ...]
	error_code: str | None
	retryable: bool
	usage: Usage
	ended_at: datetime
	# The final activity entries, in the shape of the `activity` event without its envelope.
	activity: tuple[dict[str, Any], ...] = ()
	# Seconds until the provider takes requests again, for a turn that ended `rate_limited` and when the
	# provider said; None otherwise.
	retry_after: float | None = None
	# False when the store did not record this ending because the turn was no longer running (or the
	# store failed); no terminal event was sent for it then.
	finished: bool = True


TurnOutcome = TurnResult


class Store(Protocol):
	def load_history(self, session_id: str) -> list[Message]: ...

	def append_message(self, session_id: str, turn_id: str, message: Message, meta: MessageMeta) -> str: ...

	def finish_turn(self, turn_id: str, result: TurnResult) -> bool:
		"""Record how the turn ended. Returns False, changing nothing, when it is no longer running."""
		...

	def take_action_outcomes(self, session_id: str, turn_id: str) -> list[ActionOutcome]: ...

	def log_tool_call(self, entry: ToolLogEntry) -> None: ...

	def log_error(self, title: str, detail: str) -> None: ...

	def is_stop_requested(self, turn_id: str) -> bool: ...

	def get_action(self, action_id: str) -> dict[str, Any]:
		"""The action in the shape of docs/contracts.md section 4.1, for the `action_proposed` event."""
		...


def clean_value(value: object) -> str:
	"""A value safe to write into the context block: no `<` or `>` to close the block early, and no
	line breaks to forge a line of its own."""
	text = "" if value is None else str(value)
	return " ".join(text.replace("<", "").replace(">", "").split())


def local_time(now: datetime, time_zone: str) -> tuple[datetime, str]:
	"""`now` in the user's time zone, falling back to UTC when the zone is unknown."""
	if now.tzinfo is None:
		raise ValueError("now must be timezone-aware")
	try:
		return now.astimezone(ZoneInfo(time_zone)), time_zone
	except ZoneInfoNotFoundError, ValueError:
		return now.astimezone(UTC), "UTC"


def build_context_block(
	*,
	now: datetime,
	time_zone: str,
	page: PageContext | None,
	previous_turn: str | None = None,
	outcomes: Sequence[ActionOutcome] = (),
) -> str:
	"""The `<foreman_context>` block that opens each turn's user message (section 3.2)."""
	moment, zone = local_time(now, time_zone)
	lines = ["<foreman_context>", f"now: {moment.isoformat(timespec='seconds')} ({clean_value(zone)})"]
	if page is None:
		lines.append("page: none")
	else:
		fields = (page.view, page.doctype, page.docname, page.route)
		lines.append("page: " + " | ".join(clean_value(value) or "-" for value in fields))
	if previous_turn is not None:
		ending = PREVIOUS_TURN_ENDINGS.get(previous_turn, "did not finish")
		lines.append(f"previous turn: {ending}; nothing from it is in this conversation")
	if outcomes:
		lines.append("actions since your last reply:")
		lines.extend(f"- {clean_value(o.action_id)} {clean_value(o.description)}" for o in outcomes)
	lines.append("</foreman_context>")
	return "\n".join(lines)


def run_turn(
	*,
	session_id: str,
	turn_id: str,
	user: UserContext,
	system: str,
	user_text: str,
	page: PageContext | None,
	llm: LLMClient,
	registry: ToolRegistry,
	store: Store,
	emit: Callable[[Event], None],
	limits: Limits,
	clock: Callable[[], datetime],
	client_ref: str = "",
	started_at: datetime | None = None,
	previous_turn: str | None = None,
) -> TurnOutcome:
	"""Run one turn to its end and report how it ended. Never raises for a failure of the turn itself.

	`started_at` is when the turn was accepted; the deadline runs from it, not from when this job began.
	`previous_turn` is the failure code of the session's latest turn when it did not complete and this
	is not a retry of it.
	"""
	return _Turn(
		session_id=session_id,
		turn_id=turn_id,
		user=user,
		system=system,
		user_text=user_text,
		page=page,
		llm=llm,
		registry=registry,
		store=store,
		emit=emit,
		limits=limits,
		clock=clock,
		client_ref=client_ref,
		started_at=started_at or clock(),
		previous_turn=previous_turn,
	).run()


class _EndTurn(Exception):
	def __init__(self, code: str) -> None:
		super().__init__(code)
		self.code = code


class _Turn:
	def __init__(
		self,
		*,
		session_id: str,
		turn_id: str,
		user: UserContext,
		system: str,
		user_text: str,
		page: PageContext | None,
		llm: LLMClient,
		registry: ToolRegistry,
		store: Store,
		emit: Callable[[Event], None],
		limits: Limits,
		clock: Callable[[], datetime],
		client_ref: str,
		started_at: datetime,
		previous_turn: str | None,
	) -> None:
		self.session_id = session_id
		self.turn_id = turn_id
		self.user = user
		self.system = system
		self.user_text = user_text
		self.page = page
		self.llm = llm
		self.registry = registry
		self.store = store
		self.emit = emit
		self.limits = limits
		self.clock = clock
		self.client_ref = client_ref
		self.started_at = started_at
		self.previous_turn = previous_turn
		self.deadline = started_at + timedelta(seconds=limits.turn_timeout_seconds)
		self.events = TurnEvents(session_id, turn_id)
		# Text of the finished rounds that produced any, and the pieces streamed in the current round.
		self.rounds_text: list[str] = []
		self.round_text: list[str] = []
		self.usage = Usage()
		self.refs: dict[tuple[str, str], DocRef] = {}
		self.activity: dict[str, dict[str, Any]] = {}
		self.tool_rounds = 0
		self.retry_after: float | None = None

	def run(self) -> TurnOutcome:
		code: str | None
		try:
			self._run()
			code = None
		except _EndTurn as end:
			code = end.code
		except LLMNotConfigured as error:
			self._log(f"Foreman could not use the model for turn {self.turn_id}", str(error))
			code = NOT_CONFIGURED
		except LLMUnavailable:
			# A provider timeout that runs into the turn's deadline is the turn running out of time.
			code = TIMEOUT if self._past_deadline() else MODEL_UNREACHABLE
		except LLMRateLimited as error:
			code = RATE_LIMITED
			self.retry_after = error.retry_after
		except Exception:
			self._log(f"Foreman turn {self.turn_id} failed", traceback.format_exc())
			code = INTERNAL
		return self._finish(code)

	def _run(self) -> None:
		if not self.user_text.strip():
			self._log(f"Foreman turn {self.turn_id} has no text", "The endpoint should have refused it.")
			raise _EndTurn(INTERNAL)
		history = self.store.load_history(self.session_id)
		outcomes = self.store.take_action_outcomes(self.session_id, self.turn_id)
		context = build_context_block(
			now=self.clock(),
			time_zone=self.user.time_zone,
			page=self.page,
			previous_turn=self.previous_turn,
			outcomes=outcomes,
		)
		user_message = Message("user", (TextBlock(context), TextBlock(self.user_text)))
		self.store.append_message(self.session_id, self.turn_id, user_message, MessageMeta())
		self.emit(
			self.events.turn_started(
				client_ref=self.client_ref,
				user_text=self.user_text,
				page=to_json(self.page),
				started_at=self.started_at,
				server_now=self.clock(),
			)
		)
		conversation = [*history, user_message]
		tools = self.registry.schemas()
		while True:
			self._check_stop()
			reply = self._call_model(conversation, tools)
			self.usage += reply.usage
			assistant = _assistant_message(reply)
			if reply.stop_reason != "tool_use":
				self._append(assistant, reply)
				self._end_round(reply)
				return
			if assistant is None or not reply.tool_calls:
				self._append(assistant, reply)
				raise _EndTurn(INTERNAL)
			if self.tool_rounds >= self.limits.max_tool_rounds:
				self._append(assistant, reply)
				raise _EndTurn(TOOL_LIMIT)
			if self.usage.counted_tokens > self.limits.max_turn_tokens:
				self._append(assistant, reply)
				raise _EndTurn(TOKEN_LIMIT)
			results: list[ToolResultBlock] = []
			try:
				for call in reply.tool_calls:
					self._check_stop()
					results.append(self._run_tool(call))
			except Exception:
				# Keep the audit trail whole: the tool log already names calls from this reply.
				self._append(assistant, reply)
				raise
			# All results for one reply travel back together, in the order the calls were made.
			tool_message = Message("user", tuple(results))
			self._append(assistant, reply)
			self.store.append_message(self.session_id, self.turn_id, tool_message, MessageMeta())
			conversation += [assistant, tool_message]
			self.tool_rounds += 1
			if reply.text.strip():
				self.rounds_text.append(reply.text)
			self.round_text = []

	def _call_model(self, conversation: list[Message], tools: list[ToolSchema]) -> AssistantTurn:
		self.round_text = []
		remaining = (self.deadline - self.clock()).total_seconds()
		return self.llm.stream_turn(
			system=self.system,
			messages=tuple(conversation),
			tools=tools,
			on_text=self._on_text,
			on_reset=self._on_reset,
			should_stop=self._should_stop,
			timeout=remaining,
		)

	def _on_text(self, chunk: str) -> None:
		if not chunk:
			return
		if not self.round_text and self.rounds_text:
			# The client only ever appends, so a new round's text starts on a new paragraph.
			self.emit(self.events.text_delta("\n\n"))
		self.round_text.append(chunk)
		self.emit(self.events.text_delta(chunk))

	def _on_reset(self) -> None:
		self.round_text = []
		self.emit(self.events.text_reset(self._earlier_text()))

	def _past_deadline(self) -> bool:
		return self.clock() >= self.deadline

	def _should_stop(self) -> bool:
		return self.store.is_stop_requested(self.turn_id) or self._past_deadline()

	def _check_stop(self) -> None:
		if self.store.is_stop_requested(self.turn_id):
			raise _EndTurn(STOPPED)
		if self._past_deadline():
			raise _EndTurn(TIMEOUT)

	def _earlier_text(self) -> str:
		return "\n\n".join(self.rounds_text)

	def _streamed_text(self) -> str:
		current = "".join(self.round_text)
		return "\n\n".join([*self.rounds_text, current] if current else self.rounds_text)

	def _append(self, message: Message | None, reply: AssistantTurn) -> None:
		# A reply with nothing in it is not stored: an empty assistant message can never be sent back.
		if message is None:
			return
		meta = MessageMeta(stop_reason=reply.stop_reason, model=reply.model, usage=reply.usage)
		self.store.append_message(self.session_id, self.turn_id, message, meta)

	def _log(self, title: str, detail: str) -> None:
		"""Record an error without letting a failing log stop the turn from being finished."""
		try:
			self.store.log_error(title, detail)
		except Exception:
			# Nowhere left to report it; finishing the turn matters more.
			return

	def _end_round(self, reply: AssistantTurn) -> None:
		"""A reply that asked for no tools ends the turn. Returns only when the turn completed."""
		if reply.stop_reason == "end_turn" and not reply.tool_calls:
			if not reply.text.strip():
				# Replaying an empty answer would make every later request in the session fail.
				self._log(f"Foreman turn {self.turn_id} ended with an empty reply", f"model: {reply.model}")
				raise _EndTurn(INTERNAL)
			self.rounds_text.append(reply.text)
			self.round_text = []
			return
		if reply.stop_reason == "stopped":
			raise _EndTurn(STOPPED if self.store.is_stop_requested(self.turn_id) else TIMEOUT)
		if reply.stop_reason == "max_tokens":
			raise _EndTurn(TRUNCATED)
		if reply.stop_reason == "refusal":
			raise _EndTurn(REFUSED)
		self._log(
			f"Foreman turn {self.turn_id} ended with stop reason {reply.stop_reason}",
			f"model: {reply.model}\ntool calls: {len(reply.tool_calls)}",
		)
		raise _EndTurn(INTERNAL)

	def _run_tool(self, call: ToolCallBlock) -> ToolResultBlock:
		label = self.registry.activity_label(call.name, call.input)
		running = self.events.activity(call_id=call.id, state="running", label=label)
		self.activity[call.id] = _activity_entry(running)
		self.emit(running)
		started = self.clock()
		ctx = ToolContext(
			user=self.user,
			session_id=self.session_id,
			turn_id=self.turn_id,
			call_id=call.id,
			page=self.page,
			now=started,
		)
		try:
			result = self.registry.run(call.name, call.input, ctx)
		except Exception:
			self._log(f"Foreman tool {call.name} failed", traceback.format_exc())
			result = ToolResult(
				content={
					"error": "internal",
					"message": "The tool failed with an unexpected error, which has been logged. "
					"Do not call it again in this turn; tell the user it failed.",
				},
				summary=self.registry.translate("Could not run {0}: unexpected error").format(call.name),
				is_error=True,
			)
		self.store.log_tool_call(
			ToolLogEntry(
				session_id=self.session_id,
				turn_id=self.turn_id,
				call_id=call.id,
				user=self.user.user,
				tool_name=call.name,
				input=call.input,
				summary=result.summary,
				outcome=_error_text(result.content) if result.is_error else None,
				row_count=result.trace.row_count if result.trace else None,
				is_error=result.is_error,
				duration_ms=max(0, int((self.clock() - started).total_seconds() * 1000)),
				refusal=result.refusal,
			)
		)
		finished = self.events.activity(
			call_id=call.id,
			state="error" if result.is_error else "done",
			label=label,
			summary=result.summary,
			trace=to_json(result.trace),
			refs=to_json(result.refs),
		)
		self.activity[call.id] = _activity_entry(finished)
		self.emit(finished)
		for ref in result.refs:
			self.refs.setdefault((ref.doctype, ref.name), ref)
		if result.action_id:
			self.emit(self.events.action_proposed(self.store.get_action(result.action_id)))
		return ToolResultBlock(call.id, result.content, result.is_error)

	def _finish(self, code: str | None) -> TurnOutcome:
		"""The one place a turn is finished: record it, then send the terminal event. Never raises."""
		if code is None:
			text = self._earlier_text()
		else:
			# A refusal's partial text is not an answer the user should keep.
			text = "" if code == REFUSED else self._streamed_text()
		result = TurnResult(
			status="failed" if code else "completed",
			text=text,
			refs=tuple(self.refs.values()),
			error_code=code,
			retryable=code in RETRYABLE and not _long_wait(self.retry_after),
			usage=self.usage,
			ended_at=self.clock(),
			activity=tuple(self.activity.values()),
			retry_after=self.retry_after,
		)
		try:
			applied = self.store.finish_turn(self.turn_id, result)
		except Exception:
			self._log(f"Foreman could not finish turn {self.turn_id}", traceback.format_exc())
			applied = False
		if not applied:
			# Someone else ended this turn, or the store is down: the recorded ending stands.
			return replace(result, finished=False)
		try:
			if code is None:
				event = self.events.turn_completed(
					text=result.text,
					refs=to_json(result.refs),
					usage=result.usage.as_dict(),
					ended_at=result.ended_at,
				)
			else:
				# The Frappe-side emitter fills in `message` from a translatable table keyed by `code`.
				event = self.events.turn_failed(
					code=code,
					message="",
					retryable=result.retryable,
					text=result.text,
					ended_at=result.ended_at,
				)
			self.emit(event)
		except Exception:
			self._log(f"Foreman could not report the end of turn {self.turn_id}", traceback.format_exc())
		return result


def _long_wait(retry_after: float | None) -> bool:
	return retry_after is not None and retry_after >= LONG_RATE_LIMIT_SECONDS


def _assistant_message(reply: AssistantTurn) -> Message | None:
	"""The reply in neutral form, or None when it holds neither visible text nor tool calls."""
	blocks: list[TextBlock | ToolCallBlock] = [TextBlock(reply.text)] if reply.text.strip() else []
	blocks.extend(reply.tool_calls)
	if not blocks:
		return None
	return Message("assistant", tuple(blocks), raw=reply.raw)


def _activity_entry(event: Event) -> dict[str, Any]:
	keys = ("call_id", "state", "label", "summary", "trace", "refs")
	return {key: event[key] for key in keys if key in event}


def _error_text(content: JsonValue) -> str:
	if isinstance(content, dict) and isinstance(content.get("message"), str):
		return content["message"]
	return content if isinstance(content, str) else canonical_json(content)
