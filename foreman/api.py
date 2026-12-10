"""Whitelisted endpoints called by the Foreman panel (docs/contracts.md section 5).

A user only ever reaches their own sessions and turns: every lookup here filters on the signed-in
user and answers `not_found` for anything else, so another user's ids cannot even be confirmed.
"""

from datetime import timedelta
from typing import Any

import frappe
from frappe import _

from foreman import cost
from foreman.access import can_use_foreman, store_writes
from foreman.agent import actions, messages
from foreman.agent.events import EVENT_NAME, action_updated, iso_utc
from foreman.agent.tooling import ToolContext
from foreman.codec import dumps, loads
from foreman.context import system_prompt, user_context
from foreman.failures import failure_message
from foreman.realtime import CACHE_GRACE_SECONDS, read_snapshot, request_stop
from foreman.settings import Config, load_config
from foreman.starter_prompts import select_prompts
from foreman.store import ACTION, SESSION, TURN, action_dict, draft_state
from foreman.times import from_db, to_db, utcnow
from foreman.tools import changes, writes
from foreman.tools.registry import get_registry

# A running turn older than its timeout plus this is dead: its worker is gone (section 5.1).
DEAD_TURN_GRACE_SECONDS = 60
# The worker kills a turn's job at its timeout plus this, before the turn can be called dead, so a
# dead turn never has a live job still writing to it.
JOB_GRACE_SECONDS = 45
TURN_QUEUE = "foreman"
# A send repeated with the same client_ref within this window is the same message, not a new one.
REPLAY_WINDOW = timedelta(minutes=5)
TITLE_LENGTH = 80
MAX_PAGE_LENGTH = 50


def _reject(code: str, message: str) -> dict[str, Any]:
	return {"ok": False, "error": {"code": code, "message": message}}


def _require_foreman_user() -> None:
	if not can_use_foreman():
		frappe.throw(
			_("You don't have access to Foreman. Ask an administrator for the Foreman User role."),
			frappe.PermissionError,
		)


def _not_found_session() -> dict[str, Any]:
	return _reject("not_found", _("That conversation no longer exists. Start a new one."))


def _own(doctype: str, name: str | None, fields: list[str], *, for_update: bool = False) -> Any:
	"""The row if it exists and belongs to the signed-in user, else None."""
	if not name or not messages.is_token(name):
		return None
	row = frappe.db.get_value(doctype, name, ["name", "user", *fields], as_dict=True, for_update=for_update)
	if not row or row.user != frappe.session.user:
		return None
	return row


def closed_reason(session: Any, config: Config, fingerprint: str) -> str | None:
	if (session.provider, session.model, session.tools_fingerprint) != (
		config.provider,
		config.model,
		fingerprint,
	):
		return "session_closed"
	if (session.turn_count or 0) >= config.limits.max_session_turns:
		return "session_full"
	return None


def _is_dead(started_at: Any, config: Config) -> bool:
	started = from_db(started_at)
	limit = timedelta(seconds=config.limits.turn_timeout_seconds + DEAD_TURN_GRACE_SECONDS)
	return started is None or utcnow() - started > limit


def _close_dead_turn(session: str, turn: str, config: Config) -> None:
	"""Mark a dead running turn failed so it no longer blocks its session. Caller holds the lock.

	A stop is requested as well, in case its job is only late rather than gone: the loop then ends
	without writing, and `finish_turn` refuses a turn that is no longer Running.
	"""
	request_stop(turn, config.limits.turn_timeout_seconds + CACHE_GRACE_SECONDS)
	now = to_db(utcnow())
	frappe.db.set_value(
		TURN,
		turn,
		{
			"status": "Failed",
			"error_code": "internal",
			"error_message": failure_message("internal"),
			"retryable": 1,
			"ended_at": now,
		},
	)
	frappe.db.set_value(SESSION, session, "running_turn", None)


def _messages_in_last_hour(user: str) -> int:
	"""Turns the user started in the last hour.

	Counted without a lock: two sends from the same user in the same instant can both pass at the
	limit, so the limit can be exceeded by one. It guards cost, not security, so that is accepted.
	"""
	since = to_db(utcnow() - timedelta(hours=1))
	# A retry supersedes the turn it reruns, so it does not add to the count.
	return frappe.db.count(TURN, {"user": user, "superseded": 0, "creation": [">", since]})


def _replayed(user: str, client_ref: str) -> Any:
	"""The turn an earlier send with this client_ref started, if the panel sent the same POST again."""
	since = to_db(utcnow() - REPLAY_WINDOW)
	rows = frappe.get_all(
		TURN,
		filters={"user": user, "client_ref": client_ref, "creation": [">", since]},
		fields=["name", "session"],
		order_by="creation desc",
		limit=1,
	)
	return rows[0] if rows else None


def _latest_turn(session: str) -> Any:
	rows = frappe.get_all(
		TURN,
		filters={"session": session, "superseded": 0},
		fields=["name", "status", "error_code", "retryable", "user_text", "page"],
		order_by="creation desc",
		limit=1,
	)
	return rows[0] if rows else None


@frappe.whitelist(methods=["POST"])
def send_message(
	client_ref: str | None = None,
	text: str | None = None,
	session: str | None = None,
	page: str | dict | None = None,
	retry_of: str | None = None,
) -> dict[str, Any]:
	"""Accept a message and queue its turn; the answer arrives as `foreman_event` realtime events."""
	_require_foreman_user()
	user = frappe.session.user

	if not messages.is_token(client_ref):
		frappe.throw(_("The panel sent an invalid client reference."), frappe.ValidationError)
	if replay := _replayed(user, client_ref):
		return {"ok": True, "session": replay.session, "turn": replay.name}

	config = load_config()
	if not config.enabled:
		return _reject(
			"disabled", _("Foreman is turned off. An administrator can turn it on in Foreman Settings.")
		)
	if not config.configured:
		return _reject(
			"not_configured",
			_("Foreman isn't set up yet. An administrator needs to set the model key in Foreman Settings."),
		)

	retried = None
	if retry_of:
		retried = _own(TURN, retry_of, ["session", "user_text", "page"])
		if retried is None:
			return _reject("not_found", _("That message no longer exists."))
		session = session or retried.session
		if session != retried.session:
			return _reject("not_found", _("That message no longer exists."))
		text = retried.user_text
		clean_page = loads(retried.page)
	else:
		text = messages.normalise_text(text)
		match messages.check_text(text):
			case messages.EMPTY:
				return _reject(messages.EMPTY, _("Type a message first."))
			case messages.TOO_LONG:
				return _reject(
					messages.TOO_LONG,
					_("That message is too long. Keep it to {0} characters or fewer.").format(
						f"{messages.MAX_TEXT_LENGTH:,}"
					),
				)
		clean_page = messages.clean_page(page)

	fingerprint = get_registry().fingerprint()
	previous_turn = None
	if session:
		# The session's row lock serialises this with a finishing turn and with another send.
		row = _own(
			SESSION,
			session,
			["provider", "model", "tools_fingerprint", "turn_count", "running_turn"],
			for_update=True,
		)
		if row is None:
			return _not_found_session()
		reason = closed_reason(row, config, fingerprint)
		if reason == "session_closed":
			return _reject(
				"session_closed",
				_(
					"Foreman's settings have changed since this conversation began. Start a new one to continue."
				),
			)
		if reason == "session_full":
			return _reject(
				"session_full",
				_(
					"This conversation has reached its limit of {0} answers. Start a new one to continue."
				).format(config.limits.max_session_turns),
			)
		if row.running_turn:
			running = frappe.db.get_value(TURN, row.running_turn, ["status", "started_at"], as_dict=True)
			if running and running.status == "Running":
				if not _is_dead(running.started_at, config):
					return _reject(
						"busy",
						_("Foreman is still working on your last message. Wait for it, or press Stop."),
					)
				with store_writes():
					_close_dead_turn(session, row.running_turn, config)
		latest = _latest_turn(session)
		if retried is not None:
			if (
				latest is None
				or latest.name != retried.name
				or latest.status != "Failed"
				or not latest.retryable
			):
				return _reject("not_retryable", _("That message can't be retried. Send it again instead."))
		elif latest is not None and latest.status == "Failed":
			previous_turn = latest.error_code or "internal"
	elif retried is not None:
		return _not_found_session()

	if retried is None and _messages_in_last_hour(user) >= config.messages_per_hour:
		return _reject(
			"hourly_limit",
			_("You've reached the limit of {0} messages an hour. Wait a little before sending more.").format(
				config.messages_per_hour
			),
		)

	now = utcnow()
	with store_writes():
		if not session:
			context = user_context(user)
			session = (
				frappe.get_doc(
					{
						"doctype": SESSION,
						"title": " ".join(text.split())[:TITLE_LENGTH],
						"user": user,
						"status": "Open",
						"provider": config.provider,
						"model": config.model,
						"system_prompt": system_prompt(context),
						"tools_fingerprint": fingerprint,
						"last_message_at": to_db(now),
					}
				)
				.insert(ignore_permissions=True)
				.name
			)
		if retried is not None:
			frappe.db.set_value(TURN, retried.name, "superseded", 1)
			writes.supersede_pending(session, retried.name)
		turn = (
			frappe.get_doc(
				{
					"doctype": TURN,
					"session": session,
					"user": user,
					"status": "Running",
					"client_ref": client_ref,
					"user_text": text,
					"page": dumps(clean_page) if clean_page else None,
					"started_at": to_db(now),
					# The session matches these, or it would be closed: the provider and model
					# decide whether this turn is model usage at all.
					"answered_by": cost.answered_by(config.provider, config.model),
				}
			)
			.insert(ignore_permissions=True)
			.name
		)
		frappe.db.set_value(SESSION, session, {"running_turn": turn, "last_message_at": to_db(now)})

	frappe.enqueue(
		"foreman.jobs.run_turn_job",
		queue=TURN_QUEUE,
		timeout=config.limits.turn_timeout_seconds + JOB_GRACE_SECONDS,
		# The job must not start before this request's transaction is committed.
		enqueue_after_commit=True,
		session=session,
		turn=turn,
		previous_turn=previous_turn,
		# Decided here, once: the session matched these when the message was accepted.
		provider=config.provider,
		model=config.model,
	)
	return {"ok": True, "session": session, "turn": turn}


@frappe.whitelist(methods=["POST"])
def stop_turn(turn: str | None = None) -> dict[str, Any]:
	_require_foreman_user()
	row = _own(TURN, turn, ["status"])
	if row is None:
		return _reject("not_found", _("That message no longer exists."))
	if row.status == "Running":
		config = load_config()
		request_stop(row.name, config.limits.turn_timeout_seconds + CACHE_GRACE_SECONDS)
	return {"ok": True, "turn": row.name}


def _turn_payload(row: Any, config: Config) -> dict[str, Any]:
	status = row.status.lower()
	text = row.answer_text or ""
	activity = loads(row.activity, []) or []
	error = None
	last_seq = row.last_seq or 0
	if row.status == "Running":
		if _is_dead(row.started_at, config):
			# Closed for real by the next send_message; shown as failed now so the panel moves on.
			status = "failed"
			error = {"code": "internal", "message": failure_message("internal"), "retryable": True}
		snapshot = read_snapshot(row.name)
		if snapshot:
			text, activity, last_seq = snapshot["text"], snapshot["activity"], snapshot["last_seq"]
	elif row.status == "Failed":
		error = {
			"code": row.error_code or "internal",
			"message": row.error_message or failure_message(row.error_code),
			"retryable": bool(row.retryable),
		}
	started_at, ended_at = from_db(row.started_at), from_db(row.ended_at)
	return {
		"turn": row.name,
		"status": status,
		"started_at": iso_utc(started_at) if started_at else None,
		"ended_at": iso_utc(ended_at) if ended_at else None,
		"user_text": row.user_text,
		"page": loads(row.page),
		"activity": activity,
		"text": text,
		"refs": loads(row.refs, []) or [],
		"error": error,
		"last_seq": last_seq,
	}


@frappe.whitelist(methods=["GET"])
def get_session(session: str | None = None) -> dict[str, Any]:
	_require_foreman_user()
	row = _own(SESSION, session, ["title", "status", "provider", "model", "tools_fingerprint", "turn_count"])
	if row is None:
		return _not_found_session()
	config = load_config()
	turns = frappe.get_all(
		TURN,
		filters={"session": row.name, "superseded": 0},
		fields=[
			"name",
			"status",
			"started_at",
			"ended_at",
			"user_text",
			"page",
			"activity",
			"answer_text",
			"refs",
			"error_code",
			"error_message",
			"retryable",
			"last_seq",
		],
		order_by="creation asc",
	)
	proposals = [
		action_dict(doc)
		for doc in frappe.get_all(
			ACTION, filters={"session": row.name}, fields=["*"], order_by="creation asc"
		)
	]
	return {
		"ok": True,
		"server_now": iso_utc(utcnow()),
		"session": {
			"session": row.name,
			"title": row.title,
			"status": (row.status or "Open").lower(),
			"closed_reason": closed_reason(row, config, get_registry().fingerprint()),
		},
		"turns": [_turn_payload(turn, config) for turn in turns],
		"actions": proposals,
	}


def _waiting_actions(user: str, sessions: list[str]) -> dict[str, int]:
	"""Per session, the proposals still waiting for the user's sign-off: pending and not expired."""
	if not sessions:
		return {}
	rows = frappe.get_all(
		ACTION,
		filters={"user": user, "session": ["in", sessions], "status": "Pending"},
		fields=["session", "expires_at"],
	)
	now = utcnow()
	waiting: dict[str, int] = {}
	for row in rows:
		expires = from_db(row.expires_at)
		if expires is None or expires > now:
			waiting[row.session] = waiting.get(row.session, 0) + 1
	return waiting


@frappe.whitelist(methods=["GET"])
def list_sessions(start: int = 0, page_length: int = 20) -> dict[str, Any]:
	"""The signed-in user's own conversations, most recently active first (contracts section 5.3)."""
	_require_foreman_user()
	user = frappe.session.user
	length = min(max(1, page_length), MAX_PAGE_LENGTH)
	# One row more than asked for says whether there is another page.
	rows = frappe.get_all(
		SESSION,
		filters={"user": user},
		fields=["name", "title", "last_message_at", "provider", "model", "tools_fingerprint", "turn_count"],
		order_by="last_message_at desc, name desc",
		limit_start=max(0, start),
		limit_page_length=length + 1,
	)
	more = len(rows) > length
	rows = rows[:length]
	config = load_config()
	fingerprint = get_registry().fingerprint()
	waiting = _waiting_actions(user, [row.name for row in rows])
	sessions = []
	for row in rows:
		last = from_db(row.last_message_at)
		reason = closed_reason(row, config, fingerprint)
		sessions.append(
			{
				"session": row.name,
				"title": row.title,
				"last_message_at": iso_utc(last) if last else None,
				"closed_reason": reason,
				# A closed conversation's proposals can no longer be signed off (confirm_action).
				"pending_actions": 0 if reason == "session_closed" else waiting.get(row.name, 0),
			}
		)
	return {"ok": True, "sessions": sessions, "more": more}


@frappe.whitelist(methods=["GET"])
def get_starter_prompts(page: str | dict | None = None) -> dict[str, Any]:
	_require_foreman_user()
	return {"ok": True, "prompts": select_prompts(frappe.get_roles(), messages.clean_page(page))}


def _locked(name: str) -> Any:
	"""The action row under its row lock. A locking read sees the latest committed row, not the
	transaction's earlier snapshot, so every answer below is built from what is true now."""
	return frappe.db.get_value(ACTION, name, "*", as_dict=True, for_update=True)


def _own_action(action: str | None) -> Any:
	"""The signed-in user's action, locked. The lock serialises two decisions on the same action,
	and a decision with the expiry sweep: the second waits, then finds the first one's outcome."""
	if not action or not messages.is_token(action):
		return None
	row = _locked(action)
	if not row or row.user != frappe.session.user:
		return None
	return row


def _transition(row: Any, expected: str, values: dict[str, Any]) -> Any:
	"""Move the action from `expected` to a new status, and return the row as it now is. The caller
	holds the row lock and has checked the status, so the move cannot race another one."""
	if row.status != expected:
		raise RuntimeError(f"action {row.name} is {row.status}, not {expected}")
	with store_writes():
		frappe.db.set_value(ACTION, row.name, values)
	return _locked(row.name)


def _publish_action(row: Any) -> dict[str, Any]:
	"""The action as the panel draws it, sent to its user once this request commits."""
	action = action_dict(row)
	frappe.publish_realtime(
		EVENT_NAME, action_updated(row.session, row.turn, action), user=row.user, after_commit=True
	)
	return action


def _action_not_found() -> dict[str, Any]:
	return _reject("not_found", _("That proposal could not be found."))


def _expired(row: Any) -> dict[str, Any]:
	if row.status == actions.PENDING:
		row = _transition(row, actions.PENDING, {"status": actions.EXPIRED})
		action = _publish_action(row)
	else:
		action = action_dict(row)
	return {
		**_reject("not_pending", _("This proposal expired. Ask Foreman again for a fresh one.")),
		"action": action,
	}


def _not_pending(row: Any, refusal: str) -> dict[str, Any]:
	message = (
		_("A newer proposal replaced this one, so it can't be signed off.")
		if refusal == "superseded"
		else _("This proposal has already been decided.")
	)
	return {**_reject("not_pending", message), "action": action_dict(row)}


def _session_closed(row: Any) -> bool:
	session = frappe.db.get_value(
		SESSION,
		row.session,
		["status", "provider", "model", "tools_fingerprint", "turn_count"],
		as_dict=True,
	)
	if not session or (session.status or "Open") != "Open":
		return True
	return closed_reason(session, load_config(), get_registry().fingerprint()) == "session_closed"


def _tool_context(row: Any, now: Any) -> ToolContext:
	return ToolContext(
		user=user_context(frappe.session.user),
		session_id=row.session,
		turn_id=row.turn,
		call_id=row.call_id or "",
		page=None,
		now=now,
	)


@frappe.whitelist(methods=["POST"])
def confirm_action(action: str | None = None, payload_hash: str | None = None) -> dict[str, Any]:
	"""Write the document a pending action proposed, once, as a draft, as the signed-in user: a new
	draft for a create, or the change to an existing draft for an update.

	`payload_hash` is the hash of the docket the panel shows; when given it must match the stored one.
	"""
	_require_foreman_user()
	row = _own_action(action)
	if row is None:
		return _action_not_found()
	now = utcnow()
	match actions.confirm_refusal(row.status, from_db(row.expires_at), now):
		case "executed":
			# A second click or a replayed request gets the first result.
			return {"ok": True, "action": action_dict(row)}
		case "expired":
			return _expired(row)
		case "not_pending" | "superseded" as refusal:
			return _not_pending(row, refusal)
	if _session_closed(row):
		return _reject(
			"session_closed",
			_("This conversation is closed, so its proposals can't be signed off. Ask again in a new one."),
		)
	failure = None
	code = "changed"
	if payload_hash is not None and payload_hash != row.payload_hash:
		failure = (
			_("This proposal is not the one shown in the panel, so nothing was changed.")
			if row.kind == "Update"
			else _("This proposal is not the one shown in the panel, so nothing was created.")
		)
	else:
		try:
			execute = changes.execute if row.kind == "Update" else writes.execute
			doc = execute(row, _tool_context(row, now), get_registry())
		except writes.Changed as error:
			failure = str(error)
		except writes.Denied as error:
			failure = str(error)
			code = "no_permission"
		except writes.Rejected as error:
			failure = _("ERPNext rejected this {0}: {1}").format(_(row.reference_doctype).lower(), str(error))
			code = "rejected"
	if failure is not None:
		row = _transition(
			row,
			actions.PENDING,
			{
				"status": actions.FAILED,
				"error": failure,
				"decided_at": to_db(now),
				"decided_by": frappe.session.user,
			},
		)
		return {**_reject(code, failure), "action": _publish_action(row)}
	created = frappe.db.get_value(doc.doctype, doc.name, ["creation", "modified"], as_dict=True)
	row = _transition(
		row,
		actions.PENDING,
		{
			"status": actions.EXECUTED,
			"decided_at": to_db(now),
			"decided_by": frappe.session.user,
			"result_doctype": doc.doctype,
			"result_name": doc.name,
			"result_creation": created.creation,
			"result_modified": created.modified,
			"error": None,
		},
	)
	return {"ok": True, "action": _publish_action(row)}


@frappe.whitelist(methods=["POST"])
def discard_action(action: str | None = None) -> dict[str, Any]:
	"""Turn a pending proposal down. Nothing was written, so nothing is undone."""
	_require_foreman_user()
	row = _own_action(action)
	if row is None:
		return _action_not_found()
	now = utcnow()
	match actions.discard_refusal(row.status, from_db(row.expires_at), now):
		case "discarded":
			return {"ok": True, "action": action_dict(row)}
		case "expired":
			return _expired(row)
		case "not_pending" | "superseded" as refusal:
			return _not_pending(row, refusal)
	row = _transition(
		row,
		actions.PENDING,
		{"status": actions.DISCARDED, "decided_at": to_db(now), "decided_by": frappe.session.user},
	)
	return {"ok": True, "action": _publish_action(row)}


def _draft_refusal_message(reason: str) -> str:
	match reason:
		case "not_executed":
			return _("There is no draft to discard: this proposal was not signed off.")
		case "not_created":
			return _(
				"This sign-off changed a draft rather than creating one, so it has no draft to discard. Discard "
				"the draft from the receipt that created it, or delete it in ERPNext."
			)
		case "gone":
			return _("This draft no longer exists.")
		case "not_draft":
			return _(
				"The document is no longer a draft, so Foreman won't delete it. Cancel it in ERPNext if it "
				"should not stand."
			)
		case "not_owner":
			return _("You didn't create this document, so Foreman won't delete it.")
		case "changed":
			return _(
				"The draft has been changed since Foreman created it, so Foreman won't delete it. Delete it "
				"in ERPNext if you no longer need it."
			)
		case "no_permission":
			return _("You don't have permission to delete it in ERPNext.")
	return _("The draft can't be discarded.")


@frappe.whitelist(methods=["POST"])
def discard_draft(action: str | None = None) -> dict[str, Any]:
	"""Delete the draft an action created, while it is still the untouched draft Foreman wrote.

	Refusals: `not_executed` (nothing was created), `gone` (the draft no longer exists, or its name
	is another document's now), `not_draft` (submitted, changed or someone else's) and
	`no_permission` (the user may not delete it in ERPNext)."""
	_require_foreman_user()
	row = _own_action(action)
	if row is None:
		return _action_not_found()
	if row.status == actions.DRAFT_DISCARDED:
		return {"ok": True, "action": action_dict(row)}
	reason = actions.draft_refusal(row.status, frappe.session.user, draft_state(row), row.kind or "Create")
	if reason is not None:
		return {
			**_reject(actions.DRAFT_REFUSAL_CODES.get(reason, "not_draft"), _draft_refusal_message(reason)),
			"action": action_dict(row),
		}
	try:
		# Deleted with the user's own delete permission, which ERPNext checks again.
		frappe.delete_doc(row.result_doctype, row.result_name)
	except frappe.PermissionError:
		frappe.clear_messages()
		return {
			**_reject("no_permission", _draft_refusal_message("no_permission")),
			"action": action_dict(row),
		}
	except frappe.ValidationError as error:
		frappe.clear_messages()
		message = frappe.utils.strip_html(str(error)) or _("ERPNext refused to delete it.")
		return {**_reject("not_draft", message), "action": action_dict(row)}
	row = _transition(
		row,
		actions.EXECUTED,
		{
			"status": actions.DRAFT_DISCARDED,
			"draft_discarded_at": to_db(utcnow()),
			"draft_discarded_by": frappe.session.user,
		},
	)
	return {"ok": True, "action": _publish_action(row)}
