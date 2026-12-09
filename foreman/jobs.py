"""Background jobs. A turn runs here, on a worker, as the user who sent the message."""

import time
from datetime import UTC, datetime
from typing import Any

import frappe

from foreman.agent.echo import chunk_text
from foreman.realtime import Emitter

# Long enough for streaming to be visible in the panel, short enough not to drag.
ECHO_PAUSE_SECONDS = 0.15


def run_echo_turn(
	*,
	session: str,
	turn: str,
	client_ref: str,
	user_text: str,
	page: dict[str, Any] | None,
	started_at: str,
) -> None:
	"""Stand-in for the agent loop: stream the user's text back, then complete the turn."""
	emit = Emitter(session, turn, frappe.session.user)
	emit.turn_started(
		client_ref=client_ref,
		user_text=user_text,
		page=page,
		started_at=datetime.fromisoformat(started_at),
		server_now=datetime.now(UTC),
	)
	for piece in chunk_text(user_text):
		time.sleep(ECHO_PAUSE_SECONDS)
		emit.text_delta(piece)
	emit.turn_completed(text=user_text, ended_at=datetime.now(UTC))
	frappe.logger("foreman").info(f"echo turn {turn} of session {session} sent {emit.events.last_seq} events")
