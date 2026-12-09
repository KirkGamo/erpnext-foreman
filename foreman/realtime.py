"""Publishes a turn's events to the user who sent it (docs/contracts.md section 4)."""

from typing import Any

import frappe

from foreman.agent.events import EVENT_NAME, TurnEvents


class Emitter:
	"""Owns one turn's envelope and `seq`; every event of the turn goes out through it."""

	def __init__(self, session: str, turn: str, user: str) -> None:
		self.events = TurnEvents(session, turn)
		self.user = user

	def publish(self, event: dict[str, Any]) -> None:
		# Sent at once rather than on commit: a turn streams while its job is still running.
		frappe.publish_realtime(EVENT_NAME, event, user=self.user, after_commit=False)

	def turn_started(self, **fields: Any) -> None:
		self.publish(self.events.turn_started(**fields))

	def text_delta(self, text: str) -> None:
		self.publish(self.events.text_delta(text))

	def turn_completed(self, **fields: Any) -> None:
		self.publish(self.events.turn_completed(**fields))

	def turn_failed(self, **fields: Any) -> None:
		self.publish(self.events.turn_failed(**fields))
