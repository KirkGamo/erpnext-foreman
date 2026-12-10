"""Set `answered_by` on turns from before it was recorded, from their conversation's pinned provider
and model (a conversation keeps both for life). Turns of a conversation with no provider stored stay
empty, and the usage dashboard counts them as unknown."""

import frappe

from foreman.access import store_writes
from foreman.cost import sessions_by_answerer
from foreman.store import SESSION, TURN

CHUNK = 500


def execute() -> None:
	sessions = frappe.get_all(SESSION, fields=["name", "provider", "model"])
	with store_writes():
		for kind, names in sessions_by_answerer(sessions).items():
			for start in range(0, len(names), CHUNK):
				frappe.db.set_value(
					TURN,
					{"session": ["in", names[start : start + CHUNK]], "answered_by": ["is", "not set"]},
					"answered_by",
					kind,
					update_modified=False,
				)
