"""An in-memory `Store` that keeps the rules of docs/contracts.md section 3 the real one must keep."""

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from foreman.agent.llm import Message
from foreman.agent.loop import ActionOutcome, MessageMeta, ToolLogEntry, TurnResult


class FakeClock:
	"""A clock the test moves by hand."""

	def __init__(self, start: datetime | None = None) -> None:
		self.now = start or datetime(2026, 12, 9, 20, 14, tzinfo=UTC)

	def __call__(self) -> datetime:
		return self.now

	def advance(self, seconds: float) -> None:
		self.now += timedelta(seconds=seconds)


@dataclass
class StoredMessage:
	session_id: str
	turn_id: str
	message: Message
	meta: MessageMeta


@dataclass
class StoredOutcome:
	session_id: str
	outcome: ActionOutcome
	reported_in: list[str] = field(default_factory=list)


class MemoryStore:
	def __init__(self) -> None:
		self.messages: list[StoredMessage] = []
		self.results: dict[str, TurnResult] = {}
		self.actions: dict[str, dict[str, Any]] = {}
		self.outcomes: list[StoredOutcome] = []
		self.tool_log: list[ToolLogEntry] = []
		self.errors: list[tuple[str, str]] = []
		self.stop_requested: set[str] = set()
		self.finish_calls: list[str] = []

	def load_history(self, session_id: str) -> list[Message]:
		return [
			stored.message
			for stored in self.messages
			if stored.session_id == session_id and self._completed(stored.turn_id)
		]

	def append_message(self, session_id: str, turn_id: str, message: Message, meta: MessageMeta) -> str:
		# Kept as JSON text and read back, as the real store does, so anything lost on the way shows.
		stored = Message.from_dict(json.loads(json.dumps(message.to_dict())))
		self.messages.append(StoredMessage(session_id, turn_id, stored, meta))
		return f"msg_{len(self.messages)}"

	def finish_turn(self, turn_id: str, result: TurnResult) -> bool:
		# A turn changes only from running; one already finished keeps its first ending.
		self.finish_calls.append(turn_id)
		if turn_id in self.results:
			return False
		self.results[turn_id] = result
		return True

	def take_action_outcomes(self, session_id: str, turn_id: str) -> list[ActionOutcome]:
		taken = []
		for stored in self.outcomes:
			if stored.session_id != session_id or any(self._completed(t) for t in stored.reported_in):
				continue
			stored.reported_in.append(turn_id)
			taken.append(stored.outcome)
		return taken

	def log_tool_call(self, entry: ToolLogEntry) -> None:
		self.tool_log.append(entry)

	def log_error(self, title: str, detail: str) -> None:
		self.errors.append((title, detail))

	def is_stop_requested(self, turn_id: str) -> bool:
		return turn_id in self.stop_requested

	def get_action(self, action_id: str) -> dict[str, Any]:
		return self.actions[action_id]

	def add_outcome(self, session_id: str, outcome: ActionOutcome) -> None:
		self.outcomes.append(StoredOutcome(session_id, outcome))

	def turn_messages(self, turn_id: str) -> list[Message]:
		return [stored.message for stored in self.messages if stored.turn_id == turn_id]

	def _completed(self, turn_id: str) -> bool:
		result = self.results.get(turn_id)
		return result is not None and result.status == "completed"
