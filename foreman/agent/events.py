"""Realtime events pushed to the panel (docs/contracts.md section 4).

Builds event payloads only. Publishing them belongs to the Frappe side, so this module stays
importable without Frappe.
"""

from datetime import UTC, datetime
from typing import Any, Final

EVENT_NAME: Final = "foreman_event"
EVENT_VERSION: Final = 1

TURN_STARTED: Final = "turn_started"
ACTIVITY: Final = "activity"
TEXT_DELTA: Final = "text_delta"
TEXT_RESET: Final = "text_reset"
ACTION_PROPOSED: Final = "action_proposed"
TURN_COMPLETED: Final = "turn_completed"
TURN_FAILED: Final = "turn_failed"
# Not numbered: it can come long after its turn ended (docs/contracts.md section 4).
ACTION_UPDATED: Final = "action_updated"

EVENT_TYPES: Final = frozenset(
	{TURN_STARTED, ACTIVITY, TEXT_DELTA, TEXT_RESET, ACTION_PROPOSED, TURN_COMPLETED, TURN_FAILED}
)

ACTIVITY_STATES: Final = frozenset({"running", "done", "error"})

ENVELOPE_KEYS: Final = ("v", "session", "turn", "seq", "type")


def iso_utc(moment: datetime) -> str:
	"""Format a time as ISO 8601 in UTC with millisecond precision, e.g. `2026-12-10T03:14:00.000Z`."""
	if moment.tzinfo is None:
		raise ValueError("moment must be timezone-aware")
	return moment.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def empty_usage() -> dict[str, int]:
	return {"input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 0, "cache_write_tokens": 0}


def action_updated(session: str, turn: str, action: dict[str, Any]) -> dict[str, Any]:
	"""An action was signed off, discarded, failed or had its draft discarded. `seq` is null and the
	whole action is carried, so applying the event twice is harmless."""
	if not session or not turn:
		raise ValueError("session and turn are required")
	return {
		"v": EVENT_VERSION,
		"session": session,
		"turn": turn,
		"seq": None,
		"type": ACTION_UPDATED,
		"action": action,
	}


class TurnEvents:
	"""Numbers the events of one turn and wraps each in the contract envelope.

	`seq` starts at 1 and rises by 1 for every event built, so a client can spot a gap.
	"""

	def __init__(self, session: str, turn: str) -> None:
		if not session or not turn:
			raise ValueError("session and turn are required")
		self.session = session
		self.turn = turn
		self.last_seq = 0

	def build(self, event_type: str, **fields: Any) -> dict[str, Any]:
		if event_type not in EVENT_TYPES:
			raise ValueError(f"unknown event type: {event_type}")
		clash = set(fields) & set(ENVELOPE_KEYS)
		if clash:
			raise ValueError(f"fields overwrite the envelope: {sorted(clash)}")
		self.last_seq += 1
		return {
			"v": EVENT_VERSION,
			"session": self.session,
			"turn": self.turn,
			"seq": self.last_seq,
			"type": event_type,
			**fields,
		}

	def turn_started(
		self,
		*,
		client_ref: str,
		user_text: str,
		page: dict[str, Any] | None,
		started_at: datetime,
		server_now: datetime,
	) -> dict[str, Any]:
		return self.build(
			TURN_STARTED,
			client_ref=client_ref,
			user_text=user_text,
			page=page,
			started_at=iso_utc(started_at),
			server_now=iso_utc(server_now),
		)

	def activity(
		self,
		*,
		call_id: str,
		state: str,
		label: str,
		summary: str | None = None,
		trace: dict[str, Any] | None = None,
		refs: list[dict[str, Any]] | None = None,
	) -> dict[str, Any]:
		"""A tool started (`running`) or finished (`done` or `error`).

		`summary`, `trace` and `refs` belong to a finished tool only, so a running entry leaves them out.
		"""
		if state not in ACTIVITY_STATES:
			raise ValueError(f"unknown activity state: {state}")
		if state == "running":
			return self.build(ACTIVITY, call_id=call_id, state=state, label=label)
		return self.build(
			ACTIVITY,
			call_id=call_id,
			state=state,
			label=label,
			summary=summary or "",
			trace=trace,
			refs=refs or [],
		)

	def text_delta(self, text: str) -> dict[str, Any]:
		return self.build(TEXT_DELTA, text=text)

	def text_reset(self, text: str) -> dict[str, Any]:
		"""`text` replaces the answer shown so far: the text of the earlier rounds, often empty."""
		return self.build(TEXT_RESET, text=text)

	def action_proposed(self, action: dict[str, Any]) -> dict[str, Any]:
		"""`action` is the docket in the shape of docs/contracts.md section 4.1."""
		return self.build(ACTION_PROPOSED, action=action)

	def turn_completed(
		self,
		*,
		text: str,
		ended_at: datetime,
		refs: list[dict[str, Any]] | None = None,
		usage: dict[str, int] | None = None,
	) -> dict[str, Any]:
		return self.build(
			TURN_COMPLETED,
			text=text,
			refs=refs or [],
			usage=usage or empty_usage(),
			ended_at=iso_utc(ended_at),
		)

	def turn_failed(
		self,
		*,
		code: str,
		message: str,
		retryable: bool,
		text: str,
		ended_at: datetime,
	) -> dict[str, Any]:
		"""`text` is what the panel keeps of the streamed answer; `message` is ready to show."""
		return self.build(
			TURN_FAILED,
			code=code,
			message=message,
			retryable=retryable,
			text=text,
			ended_at=iso_utc(ended_at),
		)
