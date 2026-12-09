"""Publishes a turn's events to the user who sent it, and keeps the running turn's snapshot in the
cache (docs/contracts.md section 4)."""

from dataclasses import dataclass, field
from typing import Any

import frappe

from foreman.agent.events import EVENT_NAME, TURN_COMPLETED, TURN_FAILED
from foreman.codec import apply_event, new_snapshot
from foreman.failures import failure_message

SNAPSHOT_KEY = "foreman:turn:{}"
STOP_KEY = "foreman:stop:{}"
# Cache entries outlive the turn's deadline by this much, so a dead turn's leftovers expire.
CACHE_GRACE_SECONDS = 600


@dataclass
class TurnLive:
	"""What the store and the emitter of one running turn share."""

	session: str
	turn: str
	user: str
	ttl: int
	snapshot: dict[str, Any] = field(default_factory=new_snapshot)
	# The wait a provider rate limit asked for, when the turn hit one.
	retry_after: float | None = None


class Emitter:
	"""The loop's `emit`: fills in the user-facing failure message, updates the snapshot, then sends.

	The loop builds every event, with its envelope and `seq`; this only adds what needs Frappe.
	"""

	def __init__(self, live: TurnLive) -> None:
		self.live = live

	def __call__(self, event: dict[str, Any]) -> None:
		if event.get("type") == TURN_FAILED and not event.get("message"):
			event = {**event, "message": failure_message(event.get("code"), self.live.retry_after)}
		apply_event(self.live.snapshot, event)
		key = SNAPSHOT_KEY.format(self.live.turn)
		if event.get("type") in (TURN_COMPLETED, TURN_FAILED):
			# The turn row holds the final state now.
			frappe.cache.delete_value(key)
		else:
			frappe.cache.set_value(key, self.live.snapshot, expires_in_sec=self.live.ttl)
		# Sent at once rather than on commit: a turn streams while its job is still running.
		frappe.publish_realtime(EVENT_NAME, event, user=self.live.user, after_commit=False)


def read_snapshot(turn: str) -> dict[str, Any] | None:
	# Never from this process's local copy: the worker writes it from another process.
	return frappe.cache.get_value(SNAPSHOT_KEY.format(turn), use_local_cache=False)


def request_stop(turn: str, ttl: int) -> None:
	frappe.cache.set_value(STOP_KEY.format(turn), 1, expires_in_sec=ttl)


def stop_requested(turn: str) -> bool:
	return bool(frappe.cache.get_value(STOP_KEY.format(turn), use_local_cache=False))
