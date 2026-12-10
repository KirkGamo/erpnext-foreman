"""Background jobs. A turn runs here, on a worker, as the user who sent the message."""

import traceback
from datetime import datetime

import frappe

from foreman.agent.events import TurnEvents
from foreman.agent.llm import Usage
from foreman.agent.loop import INTERNAL, TurnResult, run_turn
from foreman.agent.tooling import PageContext
from foreman.clients import build_client
from foreman.codec import loads
from foreman.context import user_context
from foreman.failures import failure_message
from foreman.realtime import CACHE_GRACE_SECONDS, Emitter, TurnLive
from foreman.settings import load_config
from foreman.store import SESSION, TURN, FrappeStore
from foreman.times import from_db, utcnow
from foreman.tools.registry import get_registry


def _page(data: object) -> PageContext | None:
	if not isinstance(data, dict):
		return None
	return PageContext(
		view=data.get("view") or "other",
		doctype=data.get("doctype"),
		docname=data.get("docname"),
		route=data.get("route") or "",
	)


def run_turn_job(
	*,
	session: str,
	turn: str,
	previous_turn: str | None = None,
	provider: str | None = None,
	model: str | None = None,
) -> None:
	"""Run one accepted turn with the provider and model `send_message` accepted it for. A job the
	queue delivers late, for a turn that is no longer the session's running turn, exits without calling
	the model (docs/contracts.md section 5.1)."""
	row = frappe.db.get_value(
		TURN, turn, ["status", "user", "user_text", "page", "client_ref", "started_at"], as_dict=True
	)
	session_row = frappe.db.get_value(
		SESSION, session, ["running_turn", "provider", "model", "system_prompt"], as_dict=True
	)
	if not row or not session_row or row.status != "Running" or session_row.running_turn != turn:
		return

	config = load_config()
	live = TurnLive(
		session=session,
		turn=turn,
		user=row.user,
		ttl=config.limits.turn_timeout_seconds + CACHE_GRACE_SECONDS,
	)
	store = FrappeStore(live)
	emit = Emitter(live)
	try:
		context = user_context(row.user)
		llm = build_client(provider or session_row.provider, model or session_row.model, config)
		registry = get_registry()
	except Exception:
		# Nothing has been sent yet: end the turn here so the panel is not left waiting.
		_fail_before_start(store, emit, turn, session, traceback.format_exc())
		return

	run_turn(
		session_id=session,
		turn_id=turn,
		user=context,
		system=session_row.system_prompt,
		user_text=row.user_text,
		page=_page(loads(row.page)),
		llm=llm,
		registry=registry,
		store=store,
		emit=emit,
		limits=config.limits,
		clock=utcnow,
		client_ref=row.client_ref or "",
		started_at=from_db(row.started_at),
		previous_turn=previous_turn,
	)


def _fail_before_start(store: FrappeStore, emit: Emitter, turn: str, session: str, detail: str) -> None:
	store.log_error(f"Foreman turn {turn} could not start", detail)
	ended: datetime = utcnow()
	result = TurnResult(
		status="failed",
		text="",
		refs=(),
		error_code=INTERNAL,
		retryable=True,
		usage=Usage(),
		ended_at=ended,
	)
	if store.finish_turn(turn, result):
		emit(
			TurnEvents(session, turn).turn_failed(
				code=INTERNAL, message=failure_message(INTERNAL), retryable=True, text="", ended_at=ended
			)
		)
