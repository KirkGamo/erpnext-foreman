"""The loop's `Store` on Frappe (docs/contracts.md section 3).

Only Foreman's own code writes these doctypes, so this module sets aside doctype permissions for
them alone (section 7). Every method that records something the panel can see commits before it
returns: an event never refers to a row `get_session` cannot read yet, and a worker that dies
leaves a turn still marked Running, which the dead-turn rule closes later.
"""

from datetime import datetime
from typing import Any

import frappe

from foreman import cost
from foreman.access import store_writes
from foreman.agent import actions
from foreman.agent.events import iso_utc
from foreman.agent.llm import Message
from foreman.agent.loop import ActionOutcome, MessageMeta, ToolLogEntry, TurnResult
from foreman.codec import decode_message, dumps, encode_message, loads
from foreman.failures import failure_message
from foreman.realtime import TurnLive, stop_requested
from foreman.settings import prices
from foreman.times import from_db, to_db, utcnow
from foreman.tools.shaping import status_and_indicator

SESSION = "Foreman Chat Session"
TURN = "Foreman Chat Turn"
MESSAGE = "Foreman Chat Message"
ACTION = "Foreman Action"
TOOL_LOG = "Foreman Tool Log"

# Doctype option to wire value (section "Conventions": sentence case on the doctype, snake case on
# the wire).
ACTION_STATUS = {
	"Pending": "pending",
	"Executed": "executed",
	"Discarded": "discarded",
	"Expired": "expired",
	"Failed": "failed",
	"Draft discarded": "draft_discarded",
	"Superseded": "superseded",
}
# A tool call's refusal (`ToolResult.refusal`) as the Foreman Tool Log option.
REFUSALS = {"permission": "Permission", "allowlist": "Allowlist"}
REPORTED_STATUSES = ("Executed", "Discarded", "Failed", "Draft discarded", "Expired", "Superseded")


def completed_turns(session_id: str) -> list[str]:
	return frappe.get_all(
		TURN,
		filters={"session": session_id, "status": "Completed", "superseded": 0},
		order_by="started_at asc",
		pluck="name",
	)


def action_status(status: str, expires_at: datetime | None, now: datetime | None = None) -> str:
	"""A pending action past its expiry is expired whenever it is read (section 4.1)."""
	if status == "Pending" and expires_at is not None and expires_at <= (now or utcnow()):
		return "expired"
	return ACTION_STATUS.get(status, status.lower().replace(" ", "_"))


def draft_state(doc: Any) -> actions.DraftState | None:
	"""What `discard_draft` needs to know about the record an executed action created."""
	if not (doc.result_doctype and doc.result_name):
		return None
	row = _result_row(doc)
	if not row:
		return actions.DraftState(False, 0, None, None, "", False, None, from_db(doc.result_creation))
	return actions.DraftState(
		exists=True,
		docstatus=int(row.docstatus or 0),
		modified=from_db(row.modified),
		created_modified=_last_written(doc),
		owner=row.owner,
		may_delete=bool(
			frappe.has_permission(doc.result_doctype, "delete", doc=doc.result_name, user=doc.user)
		),
		creation=from_db(row.creation),
		created_at=from_db(doc.result_creation),
	)


def _last_written(doc: Any) -> datetime | None:
	"""When Foreman last wrote the draft for the user it was proposed to: the create, or a later change
	that user signed off. A change someone else signed off does not count, so their work is never
	deleted from this receipt."""
	created = from_db(doc.result_creation)
	rows = frappe.get_all(
		ACTION,
		filters={
			"status": actions.EXECUTED,
			"result_doctype": doc.result_doctype,
			"result_name": doc.result_name,
			"decided_by": doc.user,
		},
		fields=["result_creation", "result_modified"],
		order_by="decided_at desc, creation desc",
	)
	latest = next((row for row in rows if from_db(row.result_creation) == created), None)
	return from_db(latest.result_modified if latest else doc.result_modified)


def _result_row(doc: Any) -> Any:
	meta = frappe.get_meta(doc.result_doctype)
	fields = ["docstatus", "modified", "owner", "creation"]
	if meta.has_field("status"):
		fields.append("status")
	return frappe.db.get_value(doc.result_doctype, doc.result_name, fields, as_dict=True)


def _result_ref(doc: Any, preview: dict[str, Any]) -> tuple[dict[str, Any] | None, bool]:
	"""The record the receipt links to, read live, and whether the draft is gone.

	A comment links to the record it is on. A draft is shown with its status and colour now, read
	with the user's permission; when it was deleted, or its name now belongs to another document,
	there is nothing to link to (docs/contracts.md section 4.1)."""
	if not (doc.result_doctype and doc.result_name) or doc.status == actions.DRAFT_DISCARDED:
		return None, False
	if doc.result_doctype == "Comment":
		target = next((f["value"] for f in preview.get("fields") or [] if f.get("type") == "doc"), None)
		if not frappe.db.exists("Comment", doc.result_name):
			return None, True
		return ({**target, "status": None, "indicator": None} if isinstance(target, dict) else None), False
	row = _result_row(doc)
	if not row or from_db(row.creation) != from_db(doc.result_creation):
		return None, True
	status = indicator = None
	if frappe.has_permission(doc.result_doctype, "read", doc=doc.result_name, user=doc.user):
		status, indicator = status_and_indicator(
			row.get("status"), row.docstatus, bool(frappe.get_meta(doc.result_doctype).is_submittable)
		)
	return {
		"doctype": doc.result_doctype,
		"name": doc.result_name,
		"title": None,
		"status": status,
		"indicator": indicator,
	}, False


def action_dict(doc: Any, *, with_draft_state: bool = True) -> dict[str, Any]:
	"""A Foreman Action row in the shape of section 4.1."""
	preview = loads(doc.preview, {}) or {}
	expires_at = from_db(doc.expires_at)
	decided_at = from_db(doc.decided_at)
	status = action_status(doc.status, expires_at)
	can_discard_draft = False
	if status == "executed" and with_draft_state:
		can_discard_draft = (
			actions.draft_refusal(doc.status, doc.user, draft_state(doc), doc.kind or "Create") is None
		)
	result, gone = _result_ref(doc, preview) if with_draft_state else (None, False)
	doctype = doc.reference_doctype or preview.get("doctype")
	discarded_at = from_db(doc.get("draft_discarded_at"))
	return {
		"notes": [],
		"assumptions": [],
		"warnings": [],
		**preview,
		"id": doc.name,
		"turn": doc.turn,
		"call_id": doc.call_id,
		"status": status,
		"kind": (doc.kind or preview.get("kind") or "").lower() or None,
		"doctype": doctype,
		"expires_at": iso_utc(expires_at) if expires_at else None,
		"decided_at": iso_utc(decided_at) if decided_at else None,
		"decided_by": doc.decided_by or None,
		# An update or submit acts on an existing document; a create has none (section 4.1).
		"target": preview.get("target"),
		"doc": result,
		# Whether what is written is a draft that still needs submitting in ERPNext, and its name,
		# kept after the draft is discarded so the panel can still say which one it was.
		"draft": bool(doctype and doctype != "Comment" and frappe.get_meta(doctype).is_submittable),
		"draft_name": doc.result_name or None,
		# The draft was deleted in ERPNext, or its name now belongs to another document.
		"doc_gone": gone,
		"draft_discarded_by": doc.get("draft_discarded_by") or None,
		"draft_discarded_at": iso_utc(discarded_at) if discarded_at else None,
		"can_discard_draft": can_discard_draft,
		"message": doc.error if status == "failed" else None,
	}


def _outcome_line(row: Any) -> str:
	"""How the context block tells the model what became of a proposal. Not translated: the model
	reads it, not the user."""
	target = f"{row.result_doctype} {row.result_name}" if row.result_name else row.reference_doctype
	draft = bool(row.result_doctype) and bool(frappe.get_meta(row.result_doctype).is_submittable)
	match row.status:
		case "Executed":
			if row.result_doctype == "Comment":
				return "approved: the comment was added"
			if row.kind == "Update":
				return (
					f"approved: changed {target}, which is still a draft"
					if draft
					else f"approved: changed {target}"
				)
			verb = {"Submit": "submitted"}.get(row.kind, "created")
			suffix = " as a draft" if draft and row.kind != "Submit" else ""
			return f"approved: {verb} {target}{suffix}"
		case "Discarded":
			return "discarded by the user"
		case "Expired":
			return "expired before the user decided"
		case "Failed":
			return f"failed: {row.error or 'the document no longer matched the proposal'}"
		case "Draft discarded":
			return f"approved, then the user deleted the draft {target}"
		case "Superseded":
			return "replaced by a newer proposal before the user decided"
	return row.status.lower()


class FrappeStore:
	def __init__(self, live: TurnLive) -> None:
		self.live = live

	def load_history(self, session_id: str) -> list[Message]:
		turns = completed_turns(session_id)
		if not turns:
			return []
		payloads = frappe.get_all(
			MESSAGE,
			filters={"session": session_id, "turn": ["in", turns]},
			order_by="position asc",
			pluck="payload",
		)
		return [decode_message(payload) for payload in payloads]

	def append_message(self, session_id: str, turn_id: str, message: Message, meta: MessageMeta) -> str:
		last = frappe.get_all(
			MESSAGE, filters={"session": session_id}, order_by="position desc", limit=1, pluck="position"
		)
		with store_writes():
			doc = frappe.get_doc(
				{
					"doctype": MESSAGE,
					"session": session_id,
					"turn": turn_id,
					"position": (last[0] if last else 0) + 1,
					"role": message.role,
					"payload": encode_message(message),
					"stop_reason": meta.stop_reason,
					"model": meta.model,
					"input_tokens": meta.usage.input_tokens,
					"output_tokens": meta.usage.output_tokens,
				}
			).insert(ignore_permissions=True)
		frappe.db.commit()
		return doc.name

	def finish_turn(self, turn_id: str, result: TurnResult) -> bool:
		session_id = frappe.db.get_value(TURN, turn_id, "session")
		if not session_id:
			return False
		# The session's row lock serialises this with `send_message` and the dead-turn rule.
		session = frappe.db.get_value(
			SESSION,
			session_id,
			[
				"running_turn",
				"turn_count",
				"input_tokens",
				"output_tokens",
				"cache_read_tokens",
				"cache_write_tokens",
			],
			as_dict=True,
			for_update=True,
		)
		row = frappe.db.get_value(
			TURN, turn_id, ["status", "started_at", "answered_by"], as_dict=True, for_update=True
		)
		if not row or row.status != "Running":
			frappe.db.commit()
			return False
		completed = result.status == "completed"
		# The terminal event is worded by the emitter, which sees only the event.
		self.live.retry_after = result.retry_after
		# Priced once, now, with today's prices: a later price change applies to later turns only.
		usage = result.usage
		rates = prices()
		frappe.db.set_value(
			TURN,
			turn_id,
			{
				"status": "Completed" if completed else "Failed",
				"answer_text": result.text,
				"activity": dumps(list(result.activity)),
				"refs": dumps(list(result.refs)),
				"error_code": result.error_code,
				"error_message": None
				if completed
				else failure_message(result.error_code, result.retry_after),
				"retryable": int(result.retryable),
				"ended_at": to_db(result.ended_at),
				"input_tokens": usage.input_tokens,
				"output_tokens": usage.output_tokens,
				"cache_read_tokens": usage.cache_read_tokens,
				"cache_write_tokens": usage.cache_write_tokens,
				# A turn accepted before `answered_by` existed was a model turn or a replay; only
				# a model turn has tokens to price, so either way the estimate is right.
				"estimated_cost": cost.estimate(usage, rates, row.answered_by or cost.MODEL),
				"cost_currency": rates.currency,
				"duration_ms": cost.duration_ms(from_db(row.started_at), result.ended_at),
				# The terminal event goes out next, with the following number.
				"last_seq": self.live.snapshot["last_seq"] + 1,
			},
		)
		updates: dict[str, Any] = {
			"last_message_at": to_db(result.ended_at),
			"input_tokens": (session.input_tokens or 0) + usage.input_tokens,
			"output_tokens": (session.output_tokens or 0) + usage.output_tokens,
			"cache_read_tokens": (session.cache_read_tokens or 0) + usage.cache_read_tokens,
			"cache_write_tokens": (session.cache_write_tokens or 0) + usage.cache_write_tokens,
		}
		if session.running_turn == turn_id:
			updates["running_turn"] = None
		if completed:
			updates["turn_count"] = (session.turn_count or 0) + 1
		frappe.db.set_value(SESSION, session_id, updates)
		frappe.db.commit()
		return True

	def take_action_outcomes(self, session_id: str, turn_id: str) -> list[ActionOutcome]:
		rows = frappe.get_all(
			ACTION,
			filters={"session": session_id},
			fields=[
				"name",
				"status",
				"kind",
				"expires_at",
				"reported_in_turn",
				"reference_doctype",
				"result_doctype",
				"result_name",
				"error",
			],
			order_by="creation asc",
		)
		if not rows:
			return []
		completed = set(completed_turns(session_id))
		now = utcnow()
		outcomes = []
		for row in rows:
			if row.status == actions.PENDING:
				expires_at = from_db(row.expires_at)
				if expires_at is None or expires_at > now:
					continue
				# A sign-off may be holding the row: wait for it, then expire only what is still
				# pending, so a draft just created is never marked expired.
				current = frappe.db.get_value(ACTION, row.name, "status", for_update=True)
				if current == actions.PENDING:
					frappe.db.set_value(ACTION, row.name, "status", actions.EXPIRED)
					current = actions.EXPIRED
				row.status = current
				if current == actions.EXECUTED:
					# A locking read again: a plain read would see this transaction's older snapshot.
					row.update(
						frappe.db.get_value(
							ACTION, row.name, ["result_doctype", "result_name"], as_dict=True, for_update=True
						)
					)
			if row.status not in REPORTED_STATUSES or row.reported_in_turn in completed:
				continue
			frappe.db.set_value(ACTION, row.name, "reported_in_turn", turn_id)
			outcomes.append(ActionOutcome(row.name, ACTION_STATUS[row.status], _outcome_line(row)))
		frappe.db.commit()
		return outcomes

	def log_tool_call(self, entry: ToolLogEntry) -> None:
		with store_writes():
			frappe.get_doc(
				{
					"doctype": TOOL_LOG,
					"source": "Panel",
					"session": entry.session_id,
					"turn": entry.turn_id,
					"call_id": entry.call_id,
					"user": entry.user,
					"tool_name": entry.tool_name,
					"input": dumps(entry.input),
					"summary": entry.summary,
					"outcome": entry.outcome,
					"row_count": entry.row_count,
					"is_error": int(entry.is_error),
					"refusal": REFUSALS.get(entry.refusal or ""),
					"duration_ms": entry.duration_ms,
				}
			).insert(ignore_permissions=True)
		frappe.db.commit()

	def log_error(self, title: str, detail: str) -> None:
		frappe.log_error(title=title[:140], message=detail)
		frappe.db.commit()

	def is_stop_requested(self, turn_id: str) -> bool:
		return stop_requested(turn_id)

	def get_action(self, action_id: str) -> dict[str, Any]:
		return action_dict(frappe.get_doc(ACTION, action_id), with_draft_state=False)
