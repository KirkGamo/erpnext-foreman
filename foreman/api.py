"""Whitelisted endpoints called by the Foreman panel (docs/contracts.md section 5)."""

from datetime import UTC, datetime
from typing import Any

import frappe
from frappe import _

from foreman.access import can_use_foreman
from foreman.agent import messages


def _reject(code: str, message: str) -> dict[str, Any]:
	return {"ok": False, "error": {"code": code, "message": message}}


def _require_foreman_user() -> None:
	if not can_use_foreman():
		frappe.throw(
			_("You don't have access to Foreman. Ask an administrator for the Foreman User role."),
			frappe.PermissionError,
		)


def _new_id(prefix: str) -> str:
	return f"{prefix}_{frappe.generate_hash(length=16)}"


@frappe.whitelist(methods=["POST"])
def send_message(
	text: str | None = None,
	client_ref: str | None = None,
	session: str | None = None,
	page: str | dict | None = None,
) -> dict[str, Any]:
	"""Accept a message and queue its turn; the answer arrives as `foreman_event` realtime events."""
	_require_foreman_user()

	if not messages.is_valid_client_ref(client_ref):
		frappe.throw(_("The panel sent an invalid client reference."), frappe.ValidationError)

	text = messages.normalise_text(text)
	match messages.check_text(text):
		case messages.EMPTY:
			return _reject(messages.EMPTY, _("Type a message first."))
		case messages.TOO_LONG:
			return _reject(
				messages.TOO_LONG,
				_("That message is too long. Keep it under {0} characters.").format(
					f"{messages.MAX_TEXT_LENGTH:,}"
				),
			)

	# Sessions are not stored yet, so an unknown id cannot be told apart from a real one; only its
	# shape is checked. The session doctype will turn this into a lookup that can say `not_found`.
	# An empty value means no session, as form encoding cannot send a null.
	if session and not messages.is_token(session):
		return _reject("not_found", _("That conversation no longer exists. Start a new one."))

	session = session or _new_id("ses")
	turn = _new_id("turn")
	frappe.enqueue(
		"foreman.jobs.run_echo_turn",
		queue="long",
		timeout=300,
		# The job must not start before this request's transaction is committed.
		enqueue_after_commit=True,
		session=session,
		turn=turn,
		client_ref=client_ref,
		user_text=text,
		page=messages.clean_page(page),
		started_at=datetime.now(UTC).isoformat(),
	)
	return {"ok": True, "session": session, "turn": turn}
