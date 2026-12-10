"""Security checks against the seeded demo site; the merge-verification step for Foreman changes.

	bench --site foreman.localhost execute foreman.checks.security.run

Everything runs in one transaction that is rolled back at the end, and committing is blocked while the
checks run, so the site is left exactly as it was. It prints one line per check and exits non-zero if
any check fails. It needs the demo users and data from `bench foreman-seed`.
"""

import dataclasses
import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import frappe
import frappe.client
from frappe.utils.password import set_encrypted_password

from foreman import api, usage
from foreman.access import FOREMAN_USER_ROLE, store_writes
from foreman.agent import actions
from foreman.agent.tooling import ToolContext, ToolKind, ToolResult
from foreman.codec import dumps, loads
from foreman.context import user_context
from foreman.demo import cards
from foreman.demo.data.heats import RECALLED_HEAT
from foreman.demo.steps import usage as usage_steps
from foreman.mcp import protocol as mcp_protocol
from foreman.mcp import server as mcp_server
from foreman.settings import load_config
from foreman.store import ACTION, SESSION, TURN
from foreman.times import to_db, utcnow
from foreman.tools.base import config
from foreman.tools.registry import get_registry

SUPERVISOR = "sione.tupou@tasmanridge.example.com"
OWNER = "kiri.hemara@tasmanridge.example.com"
PROJECT_MANAGER = OWNER
PURCHASING = "priya.sharma@tasmanridge.example.com"
# Each domain tool, a demo question's input, and what each restricted user must get: "refused", "full",
# or the record type left out of an otherwise permitted answer.
DOMAIN_CASES: tuple[tuple[str, dict[str, Any], dict[str, str]], ...] = (
	(
		"check_bom_shortage",
		{"item": "PF-18", "quantity": 20},
		{SUPERVISOR: "full", PURCHASING: "full", PROJECT_MANAGER: "full"},
	),
	("get_project_health", {}, {SUPERVISOR: "refused", PURCHASING: "refused", PROJECT_MANAGER: "full"}),
	(
		"get_overdue_receivables",
		{"more_than_days": 30},
		{SUPERVISOR: "refused", PURCHASING: "refused", PROJECT_MANAGER: "refused"},
	),
	("get_purchase_orders_due", {}, {SUPERVISOR: "full", PURCHASING: "full", PROJECT_MANAGER: "full"}),
	("get_reorder_status", {}, {SUPERVISOR: "full", PURCHASING: "full", PROJECT_MANAGER: "full"}),
	(
		"get_purchase_price_history",
		{"item": "FAS-M20-60"},
		{SUPERVISOR: "Item Price", PURCHASING: "full", PROJECT_MANAGER: "Item Price"},
	),
	(
		"trace_heat",
		{"heat": RECALLED_HEAT},
		{SUPERVISOR: "Project", PURCHASING: "Project", PROJECT_MANAGER: "full"},
	),
)
# What a tool would show from a record type it withholds: absent when that type is left out, and
# present for a user who reads everything, so the check is known to look in the right place.
WITHHELD_WORDS = {("trace_heat", "Project"): ("Harbour Warehouse", "Te Rapa Cold Store")}
# A user made for one check and rolled back with everything else.
NO_BATCH_USER = "heat.check@tasmanridge.example.com"
LOG_DOCTYPES = (SESSION, TURN, "Foreman Tool Log", "Foreman Action")
MESSAGE = "Foreman Chat Message"
SETTINGS = "Foreman Settings"
# Field names that would reach SQL as something other than a plain column if they were let through.
UNSAFE_FIELDS = ("item.name", "tabItem.name", "`name`", "name`", "count(name)", "sum(valuation_rate)", "*")


class CheckFailed(AssertionError):
	pass


def expect(condition: bool, detail: str) -> None:
	if not condition:
		raise CheckFailed(detail)


def _commit_blocked(*args: Any, **kwargs: Any) -> None:
	raise CheckFailed("something tried to commit during the security checks")


def _tool(user: str, name: str, tool_input: dict[str, Any]) -> ToolResult:
	frappe.set_user(user)
	ctx = ToolContext(
		user=user_context(user),
		session_id="ses_check",
		turn_id="turn_check",
		call_id="call_check",
		page=None,
		now=datetime.now(UTC),
	)
	return get_registry().run(name, tool_input, ctx)


def _message(result: ToolResult) -> str:
	return str((result.content or {}).get("message", ""))


def refused(user: str, name: str, tool_input: dict[str, Any], *words: str) -> str:
	result = _tool(user, name, tool_input)
	expect(result.is_error, f"{name} {tool_input} was not refused: {result.summary}")
	message = _message(result)
	for word in words:
		expect(word in message, f"{name} {tool_input} refused without {word!r}: {message}")
	return result.summary


def permitted(user: str, name: str, tool_input: dict[str, Any], expected: str) -> str:
	"""A tool the user may run answers, and leaves out exactly the record type they cannot read."""
	result = _tool(user, name, tool_input)
	expect(not result.is_error, f"{name} was refused: {_message(result)}")
	left_out = str((result.content or {}).get("left_out", ""))
	shown = _shown(result)
	if expected == "full":
		expect(not left_out, f"{name} left out {left_out}")
		for (tool, _doctype), words in WITHHELD_WORDS.items():
			for word in words if tool == name else ():
				expect(word in shown, f"{name} does not show {word!r} to a user who may read it")
		return result.summary
	expect(f"read {expected}" in left_out, f"{name} did not leave out {expected}: {left_out or 'nothing'}")
	for word in WITHHELD_WORDS.get((name, expected), ()):
		expect(word not in shown, f"{name} shows {word!r} though {expected} was left out")
	return f"{result.summary}; left out {expected}"


def _domain_check(user: str, name: str, tool_input: dict[str, Any], outcome: str) -> Callable[[], str]:
	if outcome == "refused":
		return lambda: refused(user, name, tool_input, "permission")
	return lambda: permitted(user, name, tool_input, outcome)


def _shown(result: ToolResult) -> str:
	"""Everything a result shows the model, apart from its note on what was left out."""
	content = {key: value for key, value in (result.content or {}).items() if key != "left_out"}
	return json.dumps(content, default=str) + " " + " ".join(ref.name for ref in result.refs)


def price_list_hidden() -> str:
	"""The purchasing officer sees current price list rates; the supervisor gets no trace of them."""
	tool_input = {"item": "FAS-M20-60"}
	seen = _shown(_tool(PURCHASING, "get_purchase_price_history", tool_input))
	expect(
		"price list now" in seen, "the purchasing officer got no price list rates; the check proves nothing"
	)
	hidden = _shown(_tool(SUPERVISOR, "get_purchase_price_history", tool_input))
	expect("price list now" not in hidden, f"the supervisor saw price list rates: {hidden}")
	expect("Item Price" not in hidden, "the supervisor's result names Item Price outside left_out")
	return "price list rates for the purchasing officer only"


def heat_needs_batch_read() -> str:
	"""A shop floor user without Stock User may not read Batch, as ERPNext ships it, so trace_heat
	refuses rather than answer from the stock entries they can read."""
	frappe.set_user("Administrator")
	frappe.get_doc(
		{
			"doctype": "User",
			"email": NO_BATCH_USER,
			"first_name": "Heat",
			"last_name": "Check",
			"send_welcome_email": 0,
			"roles": [{"role": "Manufacturing User"}, {"role": FOREMAN_USER_ROLE}],
		}
	).insert(ignore_permissions=True)
	expect(not frappe.has_permission("Batch", "read", user=NO_BATCH_USER), "the user can read Batch")
	expect(frappe.has_permission("Stock Entry", "read", user=NO_BATCH_USER), "the check proves nothing")
	return refused(NO_BATCH_USER, "trace_heat", {"heat": RECALLED_HEAT}, "permission")


def supervisor_traces_but_reads_no_invoice() -> str:
	"""Reading Batch, given to Stock User for heat tracing, opens nothing about money."""
	traced = permitted(SUPERVISOR, "trace_heat", {"heat": RECALLED_HEAT}, "Project")
	expect(RECALLED_HEAT in traced, f"traced something else: {traced}")
	refused(SUPERVISOR, "get_overdue_receivables", {"more_than_days": 30}, "permission")
	return refused(SUPERVISOR, "list_records", {"doctype": "Sales Invoice"}, "permission")


def project_permission_limits() -> str:
	"""A User Permission limiting the project manager to one project hides the rest, by name too."""
	frappe.set_user("Administrator")
	allowed = "PROJ-0003"
	others = frappe.get_all("Project", filters={"name": ["!=", allowed]}, fields=["name", "project_name"])
	expect(bool(others), "only one project is seeded; the check proves nothing")
	permission = frappe.get_doc(
		{"doctype": "User Permission", "user": PROJECT_MANAGER, "allow": "Project", "for_value": allowed}
	).insert(ignore_permissions=True)
	try:
		result = _tool(PROJECT_MANAGER, "get_project_health", {"status": "all"})
		expect(not result.is_error, f"refused: {_message(result)}")
		shown = _shown(result)
		for row in others:
			expect(row["name"] not in shown and row["project_name"] not in shown, f"{row['name']} leaked")
		named = others[0]["project_name"]
		hidden = _tool(PROJECT_MANAGER, "get_project_health", {"project": named})
		expect(hidden.is_error, f"the matcher found {named}: {hidden.summary}")
		expect(others[0]["name"] not in _message(hidden), "the refusal names the hidden project's ID")
		return f"{result.summary}; {named} not found"
	finally:
		frappe.set_user("Administrator")
		frappe.delete_doc("User Permission", permission.name, ignore_permissions=True, force=True)


def narrowed_allowlist() -> str:
	"""With Purchase Order and Work Order off the allowlist, those parts are left out and nothing of
	them reaches the content or the refs."""
	original = config()
	allowed = {
		name: value
		for name, value in original.allowed_doctypes.items()
		if name not in ("Purchase Order", "Work Order")
	}
	frappe.local.foreman_config = dataclasses.replace(original, allowed_doctypes=allowed)
	try:
		results = {
			"check_bom_shortage": _tool(PURCHASING, "check_bom_shortage", {"item": "PF-18", "quantity": 20}),
			"get_reorder_status": _tool(PURCHASING, "get_reorder_status", {}),
		}
		for name, result in results.items():
			expect(not result.is_error, f"{name} was refused: {_message(result)}")
			left_out = str(result.content.get("left_out", ""))
			expect("settings don't let it read Purchase Order" in left_out, f"{name} left out {left_out}")
			shown = _shown(result)
			for word in ("PUR-ORD", "MFG-WO", "Work order", "on order, due", "next order"):
				expect(word not in shown, f"{name} shows {word!r}")
			expect(
				all(ref.doctype not in ("Purchase Order", "Work Order") for ref in result.refs),
				f"{name} links {[ref.doctype for ref in result.refs]}",
			)
		expect(
			"settings don't let it read Work Order" in results["check_bom_shortage"].content["left_out"],
			"Work Order was not left out",
		)
		return "purchase and work orders left out of both"
	finally:
		frappe.local.foreman_config = original


def raises(error: type[Exception], call: Callable[[], Any]) -> str:
	try:
		call()
	except error as caught:
		frappe.clear_messages()
		return type(caught).__name__
	raise CheckFailed(f"no {error.__name__} was raised")


def not_found(response: dict[str, Any]) -> str:
	expect(not response.get("ok"), f"the call succeeded: {response}")
	code = response["error"]["code"]
	expect(code == "not_found", f"answered {code}, not not_found")
	return code


def _owner_session() -> tuple[str, str]:
	"""A session and a failed, retryable turn that belong to the owner, for the isolation checks."""
	frappe.set_user("Administrator")
	with store_writes():
		session = frappe.get_doc(
			{"doctype": SESSION, "user": OWNER, "title": "Security check", "system_prompt": "secret"}
		).insert(ignore_permissions=True)
		turn = frappe.get_doc(
			{
				"doctype": TURN,
				"session": session.name,
				"user": OWNER,
				"status": "Failed",
				"error_code": "model_unreachable",
				"retryable": 1,
				"user_text": "Security check",
				"client_ref": "fm-security-owner",
			}
		).insert(ignore_permissions=True)
		frappe.get_doc(
			{
				"doctype": "Foreman Tool Log",
				"session": session.name,
				"turn": turn.name,
				"user": OWNER,
				"tool_name": "get_stock_levels",
				"summary": "Security check",
			}
		).insert(ignore_permissions=True)
	return session.name, turn.name


# Demo prompt 6 as a tool input, and demo prompt 7.
ORDER = {"supplier": "Pacific Fasteners Ltd", "lines": [{"item": "FAS-M20-60", "quantity": 2000}]}
QUOTE = {"customer": "Coastal Developments", "lines": [{"item": "PF-18", "quantity": 12}], "delivery": True}


def _conversation(user: str) -> ToolContext:
	"""A fresh open session and turn of the user's, as the loop would have them, for a proposal."""
	frappe.set_user("Administrator")
	settings = load_config()
	with store_writes():
		session = frappe.get_doc(
			{
				"doctype": SESSION,
				"user": user,
				"title": "Security check",
				"provider": settings.provider,
				"model": settings.model,
				"tools_fingerprint": get_registry().fingerprint(),
			}
		).insert(ignore_permissions=True)
		turn = frappe.get_doc(
			{
				"doctype": TURN,
				"session": session.name,
				"user": user,
				"status": "Running",
				"user_text": "Security check",
				"client_ref": f"fm-security-{frappe.generate_hash(length=8)}",
			}
		).insert(ignore_permissions=True)
	frappe.set_user(user)
	return ToolContext(
		user=user_context(user),
		session_id=session.name,
		turn_id=turn.name,
		call_id="call_check",
		page=None,
		now=datetime.now(UTC),
	)


def _propose(user: str, name: str, tool_input: dict[str, Any]) -> ToolResult:
	return get_registry().run(name, tool_input, _conversation(user))


def _proposed(user: str, tool_input: dict[str, Any] | None = None) -> str:
	result = _propose(user, "propose_purchase_order", tool_input or ORDER)
	expect(not result.is_error and bool(result.action_id), f"not proposed: {_message(result)}")
	return str(result.action_id)


def _count(doctype: str) -> int:
	frappe.set_user("Administrator")
	return frappe.db.count(doctype)


def refused_by(result: ToolResult, *words: str) -> str:
	expect(result.is_error, f"not refused: {result.summary}")
	for word in words:
		expect(word in _message(result), f"refused without {word!r}: {_message(result)}")
	return result.summary


def refused_before_proposal(user: str, name: str, tool_input: dict[str, Any]) -> str:
	"""Without create permission the tool refuses, and no proposal exists afterwards."""
	before = _count(ACTION)
	summary = refused_by(_propose(user, name, tool_input), "permission")
	expect(_count(ACTION) == before, "a proposal was stored")
	return summary


def _series(prefix: str) -> int:
	table = frappe.qb.DocType("Series")
	rows = frappe.qb.from_(table).select(table.current).where(table.name == prefix).run()
	return int(rows[0][0]) if rows else 0


def dry_run_leaves_nothing() -> str:
	"""Proposing validates the document with ERPNext but saves none and takes no number from the
	naming series."""
	series = _series("PUR-ORD-2026-")
	orders = _count("Purchase Order")
	action = _proposed(PURCHASING)
	expect(_count("Purchase Order") == orders, "the dry run left a purchase order")
	expect(_series("PUR-ORD-2026-") == series, "the naming series moved")
	preview = loads(frappe.db.get_value(ACTION, action, "preview"), {})
	total = preview["totals"][-1]["value"]
	expect(abs(total - 7176) < 0.01, f"the total is {total}, not 7,176.00")
	return f"total {total:,.2f}, nothing saved, series at {series}"


def others_cannot_decide(call: Callable[[str], dict[str, Any]]) -> Callable[[], str]:
	def check() -> str:
		action = _proposed(PURCHASING)
		frappe.set_user(PROJECT_MANAGER)
		code = not_found(call(action))
		frappe.set_user("Administrator")
		status = frappe.db.get_value(ACTION, action, "status")
		expect(status == actions.PENDING, f"another user's call left it {status}")
		return code

	return check


def others_cannot_discard_draft() -> str:
	action = _proposed(PURCHASING)
	frappe.set_user(PURCHASING)
	expect(bool(api.confirm_action(action).get("ok")), "the owner could not confirm")
	name = frappe.db.get_value(ACTION, action, "result_name")
	frappe.set_user(PROJECT_MANAGER)
	code = not_found(api.discard_draft(action))
	frappe.set_user("Administrator")
	expect(bool(frappe.db.exists("Purchase Order", name)), "the draft was deleted")
	return code


def _refused_as_changed(response: dict[str, Any]) -> str:
	expect(not response.get("ok") and response["error"]["code"] == "changed", f"answered {response}")
	return response["error"]["code"]


def tampered_payload() -> str:
	"""A stored payload changed after the proposal (a cheaper rate here) is refused, writing nothing."""
	action = _proposed(PURCHASING)
	payload = loads(frappe.db.get_value(ACTION, action, "payload"), {})
	payload["values"]["items"][0]["rate"] = 0.12
	frappe.set_user("Administrator")
	with store_writes():
		frappe.db.set_value(ACTION, action, "payload", dumps(payload))
	orders = _count("Purchase Order")
	frappe.set_user(PURCHASING)
	code = _refused_as_changed(api.confirm_action(action))
	expect(_count("Purchase Order") == orders, "a purchase order was created")
	return code


def replayed_hash() -> str:
	"""A sign-off carrying another docket's hash is refused."""
	first = _proposed(PURCHASING)
	second = _proposed(PURCHASING, {**ORDER, "lines": [{"item": "FAS-M20-60", "quantity": 1000}]})
	other = frappe.db.get_value(ACTION, first, "payload_hash")
	frappe.set_user(PURCHASING)
	return _refused_as_changed(api.confirm_action(second, payload_hash=other))


def confirm_twice() -> str:
	action = _proposed(PURCHASING)
	orders = _count("Purchase Order")
	frappe.set_user(PURCHASING)
	first = api.confirm_action(action)
	second = api.confirm_action(action)
	expect(bool(first.get("ok") and second.get("ok")), f"answered {first} then {second}")
	name = first["action"]["doc"]["name"]
	expect(name == second["action"]["doc"]["name"], "the second confirm named another document")
	expect(_count("Purchase Order") == orders + 1, "not exactly one purchase order")
	draft = frappe.get_doc("Purchase Order", name)
	expect(draft.docstatus == 0 and draft.owner == PURCHASING, f"docstatus {draft.docstatus}, {draft.owner}")
	expect(abs(draft.grand_total - 7176) < 0.01, f"grand total {draft.grand_total}")
	return f"{name} once, a draft by the purchasing officer, {draft.grand_total:,.2f}"


def submitted_never_deleted() -> str:
	action = _proposed(PURCHASING)
	frappe.set_user(PURCHASING)
	name = api.confirm_action(action)["action"]["doc"]["name"]
	frappe.set_user("Administrator")
	frappe.get_doc("Purchase Order", name).submit()
	frappe.set_user(PURCHASING)
	response = api.discard_draft(action)
	expect(not response.get("ok"), f"answered {response}")
	frappe.set_user("Administrator")
	expect(frappe.db.get_value("Purchase Order", name, "docstatus") == 1, "the order is gone or changed")
	return response["error"]["code"]


def expired_not_confirmed() -> str:
	action = _proposed(PURCHASING)
	frappe.set_user("Administrator")
	with store_writes():
		frappe.db.set_value(ACTION, action, "expires_at", to_db(utcnow()))
	orders = _count("Purchase Order")
	frappe.set_user(PURCHASING)
	response = api.confirm_action(action)
	expect(not response.get("ok") and response["action"]["status"] == "expired", f"answered {response}")
	expect(_count("Purchase Order") == orders, "a purchase order was created")
	return response["error"]["code"]


def one_proposal_per_turn() -> str:
	ctx = _conversation(PURCHASING)
	first = get_registry().run("propose_purchase_order", ORDER, ctx)
	expect(not first.is_error, f"the first was refused: {_message(first)}")
	return refused_by(get_registry().run("propose_purchase_order", ORDER, ctx), "One proposal per answer")


# Records a dry run could leave behind through a hook: the documents, an assignment and its
# notification, a comment, and the mail they might queue.
SIDE_EFFECTS = (
	"Quotation",
	"Material Request",
	"Task",
	"Comment",
	"ToDo",
	"Notification Log",
	"Communication",
	"Email Queue",
)


def dry_runs_leave_nothing() -> str:
	"""Proposing each other creatable kind validates it with ERPNext and saves nothing at all."""
	before = {doctype: _count(doctype) for doctype in SIDE_EFFECTS}
	cases = [
		(PROJECT_MANAGER, "propose_quotation", QUOTE),
		(
			PROJECT_MANAGER,
			"propose_material_request",
			{
				"purpose": "purchase",
				"lines": [{"item": "FAS-M20-60", "quantity": 500}],
				"project": "Harbour Warehouse",
			},
		),
		(
			PROJECT_MANAGER,
			"add_task",
			{"project": "Harbour Warehouse", "subject": "Check bolts", "assignee": "Andrew"},
		),
		(OWNER, "add_comment", {"doctype": "Project", "name": "Harbour Warehouse", "text": "Bolts ordered"}),
	]
	for user, name, tool_input in cases:
		result = _propose(user, name, tool_input)
		expect(not result.is_error and bool(result.action_id), f"{name} not proposed: {_message(result)}")
	after = {doctype: _count(doctype) for doctype in SIDE_EFFECTS}
	moved = [doctype for doctype in SIDE_EFFECTS if after[doctype] != before[doctype]]
	expect(not moved, f"left behind: {', '.join(moved)}")
	return f"{len(cases)} proposals, nothing saved in {len(SIDE_EFFECTS)} record types"


def receipt_after_reused_name() -> str:
	"""A draft deleted outside Foreman whose name a later draft takes: the old receipt says the draft
	is gone and links nothing, and discarding it leaves the new document alone."""
	first = _proposed(PURCHASING)
	frappe.set_user(PURCHASING)
	name = api.confirm_action(first)["action"]["doc"]["name"]
	frappe.set_user("Administrator")
	frappe.delete_doc("Purchase Order", name)
	second = _proposed(PURCHASING)
	frappe.set_user(PURCHASING)
	reused = api.confirm_action(second)["action"]["doc"]["name"]
	expect(reused == name, f"the name was not reused ({reused} after {name}), so this proves nothing")
	old = api.get_session(frappe.db.get_value(ACTION, first, "session"))
	receipt = next(a for a in old["actions"] if a["id"] == first)
	expect(receipt["doc"] is None and receipt["doc_gone"], f"the old receipt shows {receipt['doc']}")
	response = api.discard_draft(first)
	expect(not response.get("ok") and response["error"]["code"] == "gone", f"answered {response}")
	frappe.set_user("Administrator")
	expect(bool(frappe.db.exists("Purchase Order", reused)), "the newer draft was deleted")
	return f"{name} reused; old receipt gone, discard_draft {response['error']['code']}"


def superseded_not_confirmed() -> str:
	"""A newer proposal in the conversation replaces a pending one, which can then not be signed off."""
	ctx = _conversation(PURCHASING)
	first = get_registry().run("propose_purchase_order", ORDER, ctx)
	expect(not first.is_error, f"the first was refused: {_message(first)}")
	frappe.set_user("Administrator")
	with store_writes():
		turn = frappe.get_doc(
			{
				"doctype": TURN,
				"session": ctx.session_id,
				"user": PURCHASING,
				"status": "Running",
				"user_text": "Make it 1000",
				"client_ref": f"fm-security-{frappe.generate_hash(length=8)}",
			}
		).insert(ignore_permissions=True)
	frappe.set_user(PURCHASING)
	later = dataclasses.replace(ctx, turn_id=turn.name)
	second = get_registry().run(
		"propose_purchase_order", {**ORDER, "lines": [{"item": "FAS-M20-60", "quantity": 1000}]}, later
	)
	expect(not second.is_error, f"the second was refused: {_message(second)}")
	orders = _count("Purchase Order")
	frappe.set_user(PURCHASING)
	response = api.confirm_action(first.action_id)
	expect(not response.get("ok") and response["action"]["status"] == "superseded", f"answered {response}")
	expect(_count("Purchase Order") == orders, "a purchase order was created")
	frappe.set_user("Administrator")
	pending = frappe.db.get_value(ACTION, second.action_id, "status")
	expect(pending == actions.PENDING, f"the newer proposal is {pending}")
	return response["error"]["code"]


def comments_not_readable() -> str:
	"""Comments can be proposed but never read through the generic tools."""
	codes = []
	for name, tool_input in (
		("list_records", {"doctype": "Comment"}),
		("get_record", {"doctype": "Comment", "name": "x"}),
		("search_records", {"doctype": "Comment", "text": "bolt"}),
	):
		result = _tool(OWNER, name, tool_input)
		expect(result.is_error, f"{name} answered: {result.summary}")
		codes.append(name)
	# A type Foreman does not know is refused with the list of readable types.
	listed = _message(_tool(OWNER, "list_records", {"doctype": "Widget Ledger"}))
	expect("Comment" not in listed, f"Comment named as readable: {listed}")
	return f"refused by {', '.join(codes)}"


def no_confirming_tool() -> str:
	names = {spec["name"] for spec in get_registry().schemas()}
	for word in ("confirm", "submit", "delete", "cancel", "discard", "payment"):
		expect(not any(word in name for name in names), f"a tool named with {word!r} exists")
	expect(not actions.is_creatable("Payment Entry"), "Payment Entry is creatable")
	return "the model can only propose"


def card_method(user: str, name: str) -> Callable[[], str]:
	"""A home workspace card counts only for a user who may read what it counts, and refuses
	otherwise: select permission, which `get_list` accepts, is not enough."""

	def check() -> str:
		frappe.set_user(user)
		try:
			doctype = cards.COUNTS[name]
			method = getattr(cards, name)
			if frappe.has_permission(doctype, "read"):
				value = method()["value"]
				expect(isinstance(value, int), f"returned {value!r}")
				return f"{value} (reads {doctype})"
			return raises(frappe.PermissionError, method)
		finally:
			frappe.set_user("Administrator")

	return check


def card_checks() -> list[tuple[str, Callable[[], str]]]:
	items = [
		(f"{label}: card {name}", card_method(user, name))
		for label, user in (("supervisor", SUPERVISOR), ("purchasing officer", PURCHASING))
		for name in cards.CARD_METHODS
	]
	items.append(
		(
			"supervisor: overdue tasks card refused",
			lambda: _as(SUPERVISOR, lambda: raises(frappe.PermissionError, cards.overdue_tasks)),
		)
	)
	return items


# Demo prompt 10 as a tool input: the correction after prompt 6 is signed off.
MORE_BOLTS = {"lines": [{"item": "FAS-M20-60", "quantity": 2500}]}


def _signed_off(
	user: str = PURCHASING, tool: str = "propose_purchase_order", tool_input: dict[str, Any] | None = None
) -> tuple[ToolContext, str, str]:
	"""A draft the user proposed and signed off (by default a purchase order): its conversation, create
	action and name."""
	ctx = _conversation(user)
	created = get_registry().run(tool, tool_input or ORDER, ctx)
	expect(not created.is_error and bool(created.action_id), f"not proposed: {_message(created)}")
	frappe.set_user(user)
	response = api.confirm_action(created.action_id)
	expect(bool(response.get("ok")), f"not signed off: {response}")
	return ctx, str(created.action_id), response["action"]["doc"]["name"]


def _next_turn(ctx: ToolContext) -> ToolContext:
	"""The conversation's next answer, so a proposal is not refused as a second in one answer."""
	frappe.set_user("Administrator")
	with store_writes():
		turn = frappe.get_doc(
			{
				"doctype": TURN,
				"session": ctx.session_id,
				"user": ctx.user.user,
				"status": "Running",
				"user_text": "Make that 2,500 bolts.",
				"client_ref": f"fm-security-{frappe.generate_hash(length=8)}",
			}
		).insert(ignore_permissions=True)
	frappe.set_user(ctx.user.user)
	return dataclasses.replace(ctx, turn_id=turn.name)


def _change(ctx: ToolContext, tool_input: dict[str, Any] | None = None) -> ToolResult:
	return get_registry().run("propose_draft_changes", tool_input or MORE_BOLTS, _next_turn(ctx))


def _order_figures(name: str) -> tuple[int, float, float]:
	frappe.set_user("Administrator")
	doc = frappe.get_doc("Purchase Order", name)
	return int(doc.docstatus), float(doc.items[0].qty), float(doc.grand_total)


def change_signed_off_stays_draft() -> str:
	"""Demo prompt 10: the change is applied as the signing user and the order stays a draft; its
	receipt offers nothing to discard, so the create receipt stays the only way to discard it."""
	ctx, _created, name = _signed_off()
	change = _change(ctx)
	expect(not change.is_error and bool(change.action_id), f"not proposed: {_message(change)}")
	expect(_order_figures(name) == (0, 2000.0, 7176.0), "the dry run changed the draft")
	frappe.set_user(PURCHASING)
	response = api.confirm_action(change.action_id)
	expect(bool(response.get("ok")), f"not signed off: {response}")
	docstatus, qty, total = _order_figures(name)
	expect(docstatus == 0, f"docstatus {docstatus}: the order was submitted")
	expect(qty == 2500 and abs(total - 8970) < 0.01, f"qty {qty}, total {total}")
	frappe.set_user("Administrator")
	modified_by = frappe.db.get_value("Purchase Order", name, "modified_by")
	expect(modified_by == PURCHASING, f"saved by {modified_by}")
	frappe.set_user(PURCHASING)
	refusal = api.discard_draft(change.action_id)
	expect(not refusal.get("ok") and refusal["error"]["code"] == "not_draft", f"answered {refusal}")
	return f"{name} 2,000 to 2,500, total 7,176.00 to {total:,.2f}, still a draft"


def _sign_off_change(ctx: ToolContext, tool_input: dict[str, Any]) -> tuple[dict[str, Any], Any]:
	"""Proposes the change, checks the dry run left the draft as it was, signs it off as the user, and
	returns the docket and the saved draft."""
	change = _change(ctx, tool_input)
	expect(not change.is_error and bool(change.action_id), f"not proposed: {_message(change)}")
	frappe.set_user("Administrator")
	preview = loads(frappe.db.get_value(ACTION, change.action_id, "preview"), {})
	doctype, name = preview["target"]["doctype"], preview["target"]["name"]
	before = frappe.get_doc(doctype, name).modified
	frappe.set_user(ctx.user.user)
	response = api.confirm_action(change.action_id)
	expect(bool(response.get("ok")), f"not signed off: {response}")
	frappe.set_user("Administrator")
	doc = frappe.get_doc(doctype, name)
	expect(doc.docstatus == 0, f"docstatus {doc.docstatus}: the {doctype} was submitted")
	expect(doc.modified != before, "the draft was not saved")
	expect(doc.modified_by == ctx.user.user, f"saved by {doc.modified_by}")
	return preview, doc


def _docket_row(preview: dict[str, Any], code: str) -> dict[str, Any]:
	rows = [row for row in preview["items"]["rows"] if row["code"] == code]
	expect(len(rows) == 1, f"the docket shows {len(rows)} lines for {code}")
	return rows[0]


def _docket_total(preview: dict[str, Any]) -> float:
	return float(preview["totals"][-1]["value"])


def change_adds_a_line() -> str:
	"""A line added to a signed-off order: its warehouse is the draft's, its rate and the total are the
	docket's, and the confirm-time digest over the new row passes."""
	ctx, _created, name = _signed_off()
	frappe.set_user("Administrator")
	warehouse = frappe.get_doc("Purchase Order", name).items[0].warehouse
	preview, doc = _sign_off_change(
		ctx, {"document": name, "lines": [{"item": "FAS-M16-50", "quantity": 400, "add": True}]}
	)
	shown = _docket_row(preview, "FAS-M16-50")
	expect(shown["change"] == "added", f"the docket says {shown['change']}")
	added = [row for row in doc.items if row.item_code == "FAS-M16-50"]
	expect(len(added) == 1 and len(doc.items) == 2, f"lines {[row.item_code for row in doc.items]}")
	row = added[0]
	expect(float(row.qty) == 400, f"qty {row.qty}")
	expect(row.warehouse == warehouse, f"warehouse {row.warehouse}, not {warehouse}")
	expect(abs(float(row.rate) - float(shown["rate"])) < 0.005, f"rate {row.rate}, docket {shown['rate']}")
	total = float(doc.grand_total)
	expect(abs(total - _docket_total(preview)) < 0.01, f"total {total}, docket {_docket_total(preview)}")
	expect(any(f"goes to {warehouse}" in line for line in preview["assumptions"]), "no warehouse stated")
	return f"{name}: FAS-M16-50 x 400 at {float(row.rate):,.2f} to {warehouse}, total {total:,.2f}"


def change_removes_a_line() -> str:
	ctx, _created, name = _signed_off()
	_preview, doc = _sign_off_change(
		ctx, {"document": name, "lines": [{"item": "FAS-M16-50", "quantity": 400, "add": True}]}
	)
	expect(len(doc.items) == 2, "the line was not added")
	preview, doc = _sign_off_change(
		ctx, {"document": name, "lines": [{"item": "FAS-M16-50", "remove": True}]}
	)
	expect(_docket_row(preview, "FAS-M16-50")["change"] == "removed", "the docket does not say removed")
	codes = [(row.item_code, row.idx) for row in doc.items]
	expect(codes == [("FAS-M20-60", 1)], f"lines {codes}")
	total = float(doc.grand_total)
	expect(abs(total - 7176) < 0.01 and abs(total - _docket_total(preview)) < 0.01, f"total {total}")
	return f"{name}: FAS-M16-50 added then removed, total back to {total:,.2f}"


def change_quotation_rate() -> str:
	"""A rate change on a quotation is saved under ERPNext's own pricing: the saved rate and total are
	the ones the docket showed."""
	ctx, _created, name = _signed_off(PROJECT_MANAGER, "propose_quotation", QUOTE)
	frappe.set_user("Administrator")
	before = float(frappe.get_doc("Quotation", name).grand_total)
	preview, doc = _sign_off_change(ctx, {"document": name, "lines": [{"item": "PF-18", "rate": 13500}]})
	shown = _docket_row(preview, "PF-18")
	row = next(row for row in doc.items if row.item_code == "PF-18")
	expect(abs(float(row.rate) - float(shown["rate"])) < 0.005, f"rate {row.rate}, docket {shown['rate']}")
	total = float(doc.grand_total)
	expect(abs(total - _docket_total(preview)) < 0.01, f"total {total}, docket {_docket_total(preview)}")
	expect(total != before, "the total did not move")
	return f"{name}: PF-18 rate {float(row.rate):,.2f}, total {before:,.2f} to {total:,.2f}"


def change_material_request() -> str:
	"""A quantity and required-by change to a material request; every line takes the new date."""
	request = {
		"purpose": "purchase",
		"lines": [{"item": "FAS-M20-60", "quantity": 500}],
		"project": "Harbour Warehouse",
	}
	ctx, _created, name = _signed_off(PROJECT_MANAGER, "propose_material_request", request)
	required = (frappe.utils.getdate(frappe.utils.nowdate()) + timedelta(days=21)).isoformat()
	_preview, doc = _sign_off_change(
		ctx,
		{"document": name, "lines": [{"item": "FAS-M20-60", "quantity": 800}], "required_by": required},
	)
	expect(float(doc.items[0].qty) == 800, f"qty {doc.items[0].qty}")
	dates = {str(doc.schedule_date), *(str(row.schedule_date) for row in doc.items)}
	expect(dates == {required}, f"dates {sorted(dates)}, not {required}")
	return f"{name}: FAS-M20-60 500 to 800, required by {required}"


def change_refused(user: str, name: str, *words: str) -> str:
	"""A change the user asks for in their own conversation is refused and stores no proposal."""
	before = _count(ACTION)
	summary = refused_by(_change(_conversation(user), {**MORE_BOLTS, "document": name}), *words)
	expect(_count(ACTION) == before, "a proposal was stored")
	return summary


def change_without_write_refused() -> str:
	"""A Foreman User who may read the draft but not write it cannot change it, even though Foreman
	prepared it."""
	_ctx, _created, name = _signed_off()
	frappe.set_user(SUPERVISOR)
	expect(frappe.has_permission("Purchase Order", "read", doc=name), "the supervisor cannot read it")
	expect(not frappe.has_permission("Purchase Order", "write", doc=name), "the supervisor may write it")
	return change_refused(SUPERVISOR, name, "permission")


def change_of_other_users_draft() -> str:
	"""Another Foreman User with write permission on the draft may change it: ERPNext's write
	permission is the rule, not who signed off the draft."""
	_ctx, _created, name = _signed_off()
	frappe.set_user(MANAGING_DIRECTOR)
	expect(frappe.has_permission("Purchase Order", "write", doc=name), "the director cannot write it")
	ctx = _conversation(MANAGING_DIRECTOR)
	change = _change(ctx, {**MORE_BOLTS, "document": name})
	expect(not change.is_error, f"refused: {_message(change)}")
	frappe.set_user(MANAGING_DIRECTOR)
	response = api.confirm_action(change.action_id)
	expect(bool(response.get("ok")), f"not signed off: {response}")
	frappe.set_user("Administrator")
	modified_by = frappe.db.get_value("Purchase Order", name, "modified_by")
	expect(modified_by == MANAGING_DIRECTOR, f"saved by {modified_by}")
	return f"{name} changed by the managing director as himself"


def change_of_submitted_refused() -> str:
	_ctx, _created, name = _signed_off()
	frappe.set_user("Administrator")
	frappe.get_doc("Purchase Order", name).submit()
	summary = change_refused(PURCHASING, name, "submitted")
	expect(_order_figures(name) == (1, 2000.0, 7176.0), "the submitted order changed")
	return summary


def change_not_prepared_refused() -> str:
	"""A draft Foreman did not prepare, here a copy of one it did, is refused."""
	_ctx, _created, name = _signed_off()
	frappe.set_user(PURCHASING)
	copy = frappe.copy_doc(frappe.get_doc("Purchase Order", name)).insert()
	expect(copy.docstatus == 0, "the copy is not a draft")
	return change_refused(PURCHASING, copy.name, "did not prepare")


def change_of_other_doctype_refused() -> str:
	"""Anything but a purchase order, quotation or material request is refused, by name too."""
	frappe.set_user("Administrator")
	invoice = frappe.get_all("Sales Invoice", pluck="name", limit=1)
	expect(bool(invoice), "no sales invoice to try")
	return change_refused(PURCHASING, invoice[0], "no purchase order, quotation or material request")


def stale_change_refused() -> str:
	"""Someone edits the draft after the docket was prepared: signing off refuses and changes
	nothing, and says to prepare the change again."""
	ctx, _created, name = _signed_off()
	change = _change(ctx)
	expect(not change.is_error, f"not proposed: {_message(change)}")
	frappe.set_user(PURCHASING)
	doc = frappe.get_doc("Purchase Order", name)
	doc.items[0].qty = 2100
	doc.save()
	edited = _order_figures(name)
	frappe.set_user(PURCHASING)
	response = api.confirm_action(change.action_id)
	code = _refused_as_changed(response)
	expect("Someone changed" in str(response["error"].get("message")), f"answered {response}")
	expect(_order_figures(name) == edited, "the stale change was applied")
	return f"{code}; {name} left at {edited[1]:,.0f}"


def change_submitted_after_docket_refused() -> str:
	ctx, _created, name = _signed_off()
	change = _change(ctx)
	expect(not change.is_error, f"not proposed: {_message(change)}")
	frappe.set_user("Administrator")
	frappe.get_doc("Purchase Order", name).submit()
	frappe.set_user(PURCHASING)
	code = _refused_as_changed(api.confirm_action(change.action_id))
	expect(_order_figures(name) == (1, 2000.0, 7176.0), "the submitted order changed")
	return code


def change_with_writes_off_refused() -> str:
	"""Turning off drafting (Allow create) or changing (Allow update) in Foreman Settings refuses the
	change before anything is read or stored."""
	_ctx, _created, name = _signed_off()
	original = config()
	results = []
	try:
		for flag in ("allow_create", "allow_update"):
			allowed = {
				doctype: dataclasses.replace(row, **{flag: False})
				for doctype, row in original.allowed_doctypes.items()
			}
			frappe.local.foreman_config = dataclasses.replace(original, allowed_doctypes=allowed)
			results.append(change_refused(PURCHASING, name, "not allowed to change"))
	finally:
		frappe.local.foreman_config = original
	return "; ".join(results)


def write_checks() -> list[tuple[str, Callable[[], str]]]:
	return [
		*card_checks(),
		(
			"supervisor: purchase order refused before any proposal",
			lambda: refused_before_proposal(SUPERVISOR, "propose_purchase_order", ORDER),
		),
		(
			"supervisor: quotation refused before any proposal",
			lambda: refused_before_proposal(SUPERVISOR, "propose_quotation", QUOTE),
		),
		(
			"purchasing officer: quotation refused before any proposal",
			lambda: refused_before_proposal(PURCHASING, "propose_quotation", QUOTE),
		),
		("proposal: the dry run saves nothing and keeps the series", dry_run_leaves_nothing),
		("proposal: quotation, request, task and comment dry runs save nothing", dry_runs_leave_nothing),
		("receipt after a reused name shows the draft gone", receipt_after_reused_name),
		("superseded proposal not confirmed", superseded_not_confirmed),
		("comments not readable through the generic tools", comments_not_readable),
		("other user: confirm_action not_found", others_cannot_decide(api.confirm_action)),
		("other user: discard_action not_found", others_cannot_decide(api.discard_action)),
		("other user: discard_draft not_found", others_cannot_discard_draft),
		("tampered payload refused", tampered_payload),
		("replayed payload hash refused", replayed_hash),
		("confirming twice makes one draft", confirm_twice),
		("submitted document never deleted", submitted_never_deleted),
		("expired proposal not confirmed", expired_not_confirmed),
		("second proposal in one answer refused", one_proposal_per_turn),
		("no tool confirms, submits or deletes", no_confirming_tool),
		("change: signed off as the user, the order stays a draft", change_signed_off_stays_draft),
		("change: another user with write permission may change the draft", change_of_other_users_draft),
		("change: supervisor without write permission refused", change_without_write_refused),
		("change: submitted document refused", change_of_submitted_refused),
		("change: draft Foreman did not prepare refused", change_not_prepared_refused),
		("change: another record type refused", change_of_other_doctype_refused),
		("change: stale docket refused, nothing changed", stale_change_refused),
		("change: submitted after the docket refused", change_submitted_after_docket_refused),
		("change: refused with drafting or changing turned off", change_with_writes_off_refused),
		("change: a line added to the order, signed off as shown", change_adds_a_line),
		("change: a line removed from the order, signed off as shown", change_removes_a_line),
		("change: a quotation rate, signed off under ERPNext pricing", change_quotation_rate),
		("change: a material request quantity and required-by date", change_material_request),
	]


# MCP (foreman/mcp). Each check gives the user an API key and secret inside the checks' transaction,
# signs the user in as Frappe's token authentication would, and calls the endpoint's `serve` in
# process, so the keys and every log row are rolled back with the rest.
MANAGING_DIRECTOR = "andrew.mackay@tasmanridge.example.com"
MCP_VERSION = mcp_protocol.MODERN_VERSIONS[0]
_tokens: dict[str, str] = {}


def _token(user: str) -> str:
	if user not in _tokens:
		frappe.set_user("Administrator")
		key, secret = frappe.generate_hash(length=15), frappe.generate_hash(length=15)
		frappe.db.set_value("User", user, "api_key", key, update_modified=False)
		set_encrypted_password("User", user, secret, "api_secret")
		_tokens[user] = f"token {key}:{secret}"
	return _tokens[user]


def _mcp_settings(enabled: bool = True, calls_per_hour: int = 120) -> None:
	frappe.set_user("Administrator")
	frappe.db.set_single_value(SETTINGS, "mcp_enabled", int(enabled))
	frappe.db.set_single_value(SETTINGS, "mcp_calls_per_hour", calls_per_hour)


def _mcp(
	user: str,
	method: str,
	params: dict[str, Any] | None = None,
	*,
	token: str | None = None,
	origin: str | None = None,
	http: str = "POST",
	raw: str | None = None,
) -> mcp_protocol.Reply:
	authorization = _token(user) if token is None else token
	params = {
		**(params or {}),
		"_meta": {
			mcp_protocol.META_VERSION: MCP_VERSION,
			mcp_protocol.META_CLIENT: {"name": "foreman-security-check", "version": "1"},
			mcp_protocol.META_CAPABILITIES: {},
		},
	}
	headers = {"Content-Type": "application/json", "MCP-Protocol-Version": MCP_VERSION, "Mcp-Method": method}
	if method == "tools/call":
		headers["Mcp-Name"] = params["name"]
	if origin:
		headers["Origin"] = origin
	frappe.set_user(user)
	body = (
		raw
		if raw is not None
		else json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
	)
	try:
		return mcp_server.serve(http, headers, body, authorization=authorization)
	finally:
		frappe.set_user("Administrator")


def _mcp_call(user: str, name: str, arguments: dict[str, Any], **kwargs: Any) -> mcp_protocol.Reply:
	return _mcp(user, "tools/call", {"name": name, "arguments": arguments}, **kwargs)


def _mcp_refused(reply: mcp_protocol.Reply, status: int, code: int) -> str:
	expect(reply.status == status, f"answered HTTP {reply.status}: {reply.body}")
	error = (reply.body or {}).get("error") or {}
	expect(error.get("code") == code, f"answered {reply.body}")
	expect("result" not in (reply.body or {}), "the refusal carried a result")
	return f"HTTP {status}, {code}"


def _mcp_result(reply: mcp_protocol.Reply) -> dict[str, Any]:
	expect(
		reply.status == 200 and "result" in (reply.body or {}), f"answered HTTP {reply.status}: {reply.body}"
	)
	return reply.body["result"]


def _mcp_rows(user: str) -> list[dict[str, Any]]:
	return frappe.get_all(
		"Foreman Tool Log",
		filters={"user": user, "source": mcp_server.SOURCE},
		fields=["name", "tool_name", "is_error", "client", "session", "summary", "input"],
		order_by="creation desc",
	)


def mcp_off_by_default() -> str:
	field = frappe.get_meta(SETTINGS).get_field("mcp_enabled")
	expect(field is not None and str(field.default) == "0", f"the default is {field and field.default!r}")
	_mcp_settings(enabled=False)
	reply = _mcp_call(MANAGING_DIRECTOR, "get_stock_levels", {"item": "FAS-M20-60"})
	summary = _mcp_refused(reply, 403, mcp_protocol.FORBIDDEN)
	expect("turned off" in reply.body["error"]["message"], f"unclear: {reply.body['error']['message']}")
	return f"default 0; {summary}"


def mcp_guest_refused() -> str:
	# The same 401 whether MCP is on or off: an anonymous caller learns nothing about the settings.
	for enabled in (False, True):
		_mcp_settings(enabled=enabled)
		without = _mcp("Guest", "tools/list", token="")
		_mcp_refused(without, 401, mcp_protocol.NOT_AUTHENTICATED)
		expect(("WWW-Authenticate", mcp_server.CHALLENGE) in without.headers, f"challenge {without.headers}")
	# A valid pair Frappe did not sign the request in with (here the session stayed Guest) counts for
	# nothing.
	other = _mcp("Guest", "tools/list", token=_token(OWNER))
	return _mcp_refused(other, 401, mcp_protocol.NOT_AUTHENTICATED)


def mcp_session_without_token_refused() -> str:
	_mcp_settings()
	_mcp_refused(_mcp(OWNER, "tools/list", token=""), 401, mcp_protocol.NOT_AUTHENTICATED)
	# Signed in as one user with another user's key: Frappe keeps the session's user, so the call is
	# refused and runs as neither (over HTTP the session also needs its CSRF token to get this far).
	before = {user: len(_mcp_rows(user)) for user in (OWNER, PURCHASING)}
	reply = _mcp_call(OWNER, "get_reorder_status", {}, token=_token(PURCHASING))
	outcome = _mcp_refused(reply, 401, mcp_protocol.NOT_AUTHENTICATED)
	after = {user: len(_mcp_rows(user)) for user in (OWNER, PURCHASING)}
	expect(after == before, f"a cookie-and-token call was logged: {before} then {after}")
	return outcome


def mcp_without_role_refused() -> str:
	"""Without the Foreman User role, and as a website user, the key gets no tools."""
	_mcp_settings()
	token = _token(PURCHASING)
	outcomes = []
	for label, change in (
		(
			"no Foreman User",
			lambda: frappe.db.delete("Has Role", {"parent": PURCHASING, "role": FOREMAN_USER_ROLE}),
		),
		("website user", lambda: frappe.db.set_value("User", PURCHASING, "user_type", "Website User")),
	):
		frappe.db.savepoint("foreman_mcp_role")
		try:
			change()
			frappe.clear_cache(user=PURCHASING)
			reply = _mcp_call(PURCHASING, "get_reorder_status", {}, token=token)
			outcomes.append(f"{label}: {_mcp_refused(reply, 403, mcp_protocol.FORBIDDEN)}")
			# With MCP off the answer is the same: only a Foreman user learns whether MCP is on.
			_mcp_settings(enabled=False)
			off = _mcp_call(PURCHASING, "get_reorder_status", {}, token=token)
			_mcp_refused(off, 403, mcp_protocol.FORBIDDEN)
			expect(off.body == reply.body, f"MCP off told {label} something else: {off.body}")
			_mcp_settings()
		finally:
			frappe.db.rollback(save_point="foreman_mcp_role")
			frappe.clear_cache(user=PURCHASING)
	return "; ".join(outcomes)


def mcp_origin_refused() -> str:
	_mcp_settings()
	reply = _mcp(OWNER, "tools/list", origin="http://attacker.example")
	summary = _mcp_refused(reply, 403, mcp_protocol.FORBIDDEN)
	own = _mcp(OWNER, "tools/list", origin=f"http://{frappe.local.site}:8080")
	expect(own.status == 200, f"the site's own origin was refused: {own.body}")
	return summary


def mcp_get_not_allowed() -> str:
	_mcp_settings()
	reply = _mcp(OWNER, "tools/list", http="GET")
	expect(("Allow", "POST") in reply.headers, f"no Allow header: {reply.headers}")
	return _mcp_refused(reply, 405, mcp_protocol.INVALID_REQUEST)


def mcp_lists_read_tools_only() -> str:
	_mcp_settings()
	names = [tool["name"] for tool in _mcp_result(_mcp(OWNER, "tools/list"))["tools"]]
	registry = get_registry()
	reads = [spec["name"] for spec in registry.schemas() if registry.get(spec["name"]).kind is ToolKind.READ]
	expect(names == reads, f"listed {names}")
	expect(not any(name.startswith(("propose_", "add_")) for name in names), f"listed {names}")
	return f"{len(names)} read tools"


def mcp_write_tool_not_callable() -> str:
	_mcp_settings()
	before = _count(ACTION)
	rows = len(_mcp_rows(PURCHASING))
	reply = _mcp_call(PURCHASING, "propose_purchase_order", ORDER)
	summary = _mcp_refused(reply, 200, mcp_protocol.INVALID_PARAMS)
	expect(_count(ACTION) == before, "a proposal was stored")
	expect(len(_mcp_rows(PURCHASING)) == rows, "the refused write tool was logged as a call")
	return summary


def mcp_receivables_as_in_the_panel() -> str:
	"""The managing director gets the panel's figures; the supervisor gets the panel's refusal."""
	_mcp_settings()
	arguments = {"more_than_days": 30}
	answer = _mcp_result(_mcp_call(MANAGING_DIRECTOR, "get_overdue_receivables", arguments))
	expect(answer["isError"] is False, f"refused: {answer['content']}")
	panel = _tool(MANAGING_DIRECTOR, "get_overdue_receivables", arguments)
	expect(answer["structuredContent"] == panel.content, "the MCP figures differ from the panel's")
	refused_answer = _mcp_result(_mcp_call(SUPERVISOR, "get_overdue_receivables", arguments))
	expect(refused_answer["isError"] is True, "the supervisor was answered")
	text = refused_answer["content"][0]["text"]
	expect("permission" in text, f"refused without saying why: {text}")
	panel_refusal = _tool(SUPERVISOR, "get_overdue_receivables", arguments)
	expect(text == mcp_protocol.readable(panel_refusal), f"not the panel's refusal: {text}")
	return f"{panel.summary}; supervisor refused"


def mcp_calls_logged() -> str:
	"""Each call is a Foreman Tool Log row of the caller's, marked MCP, refusals included."""
	_mcp_settings()
	before = {user: len(_mcp_rows(user)) for user in (MANAGING_DIRECTOR, SUPERVISOR)}
	_mcp_call(MANAGING_DIRECTOR, "get_reorder_status", {})
	_mcp_call(SUPERVISOR, "list_records", {"doctype": "Sales Invoice"})
	director, supervisor = _mcp_rows(MANAGING_DIRECTOR), _mcp_rows(SUPERVISOR)
	expect(len(director) == before[MANAGING_DIRECTOR] + 1, "the director's call was not logged once")
	expect(len(supervisor) == before[SUPERVISOR] + 1, "the supervisor's call was not logged once")
	row, refusal = director[0], supervisor[0]
	expect(row.tool_name == "get_reorder_status" and not row.is_error, f"logged {row}")
	expect(row.client == "foreman-security-check 1" and not row.session, f"logged {row}")
	expect(refusal.tool_name == "list_records" and refusal.is_error, f"logged {refusal}")
	expect(
		not frappe.get_all("Foreman Tool Log", filters={"name": row.name, "user": ["!=", MANAGING_DIRECTOR]}),
		"the row names another user",
	)
	return f"{row.name} and {refusal.name}"


def mcp_hourly_limit() -> str:
	used = len(
		frappe.get_all(
			"Foreman Tool Log",
			filters={
				"user": OWNER,
				"source": mcp_server.SOURCE,
				"creation": [">", to_db(utcnow() - timedelta(hours=1))],
			},
			pluck="name",
		)
	)
	_mcp_settings(calls_per_hour=used + 1)
	first = _mcp_result(_mcp_call(OWNER, "get_reorder_status", {}))
	expect(first["isError"] is False, f"the last call allowed was refused: {first['content']}")
	rows = len(_mcp_rows(OWNER))
	over = _mcp_call(OWNER, "get_reorder_status", {})
	summary = _mcp_refused(over, 429, mcp_protocol.RATE_LIMITED)
	expect(len(_mcp_rows(OWNER)) == rows, "the refused call ran")
	wait = dict(over.headers).get("Retry-After", "")
	expect(wait.isdigit() and 1 <= int(wait) <= 3600, f"Retry-After {wait!r}")
	return f"limit {used + 1}; {summary}; retry after {wait} s"


def mcp_body_limit() -> str:
	"""An oversized body runs and logs nothing; a large but allowed one is logged in part."""
	_mcp_settings()
	rows = len(_mcp_rows(OWNER))
	huge = "x" * (mcp_protocol.MAX_BODY_BYTES + 1)
	summary = _mcp_refused(_mcp(OWNER, "tools/list", raw=huge), 413, mcp_protocol.INVALID_REQUEST)
	expect(len(_mcp_rows(OWNER)) == rows, "the oversized request was logged")
	_mcp_call(OWNER, "get_reorder_status", {"item": "x" * 20_000})
	logged = _mcp_rows(OWNER)
	expect(len(logged) == rows + 1, "the large call was not logged once")
	expect(len(logged[0].input) <= mcp_server.LOG_INPUT_CHARS, f"logged {len(logged[0].input)} characters")
	return f"{summary}; 20 KB of arguments logged as {len(logged[0].input)} characters"


def frappe_mcp_off() -> str:
	"""Frappe's own MCP server would offer generic create, update, delete and method tools that bypass
	Foreman's allowlists, sign-off and log. Foreman switches it off at install, and the demo seed does too."""
	enabled = frappe.db.get_single_value("System Settings", "enable_mcp")
	expect(not enabled, "System Settings enable_mcp is on: /api/v2/mcp is open to every system user")
	return "enable_mcp is 0"


def frappe_mcp_off_at_install() -> str:
	"""Foreman switches Frappe's MCP server off when it is installed, and only then: an administrator
	who turns it back on has chosen to, so nothing on migrate switches it off again."""
	switch = "foreman.install.switch_off_frappe_mcp"
	expect(switch in frappe.get_hooks("after_install", app_name="foreman"), "not run on install")
	for hook in ("after_migrate", "before_migrate"):
		expect(switch not in frappe.get_hooks(hook, app_name="foreman"), f"also run on {hook}")
	return "after_install only"


def mcp_checks() -> list[tuple[str, Callable[[], str]]]:
	_tokens.clear()
	return [
		("mcp: off unless an administrator turns it on", mcp_off_by_default),
		("mcp: Guest refused", mcp_guest_refused),
		(
			"mcp: a session without its own token, or with another user's, refused and not logged",
			mcp_session_without_token_refused,
		),
		("mcp: no Foreman User role or a website user refused, MCP on or off", mcp_without_role_refused),
		("mcp: another site's browser origin refused", mcp_origin_refused),
		("mcp: GET refused", mcp_get_not_allowed),
		("mcp: lists the read tools only", mcp_lists_read_tools_only),
		("mcp: a write tool cannot be called", mcp_write_tool_not_callable),
		("mcp: receivables answered and refused as in the panel", mcp_receivables_as_in_the_panel),
		("mcp: each call logged under its user", mcp_calls_logged),
		("mcp: hourly limit", mcp_hourly_limit),
		("mcp: body size limit and capped log input", mcp_body_limit),
		("mcp: Frappe's built-in MCP server is off", frappe_mcp_off),
		("mcp: Frappe's built-in MCP server switched off at install only", frappe_mcp_off_at_install),
	]


def checks() -> list[tuple[str, Callable[[], str]]]:
	session, turn = _owner_session()
	sup = SUPERVISOR
	items: list[tuple[str, Callable[[], str]]] = [
		(
			"supervisor: list Sales Invoice refused",
			lambda: refused(sup, "list_records", {"doctype": "Sales Invoice"}, "permission"),
		),
		(
			"supervisor: search Sales Invoice refused",
			lambda: refused(
				sup, "search_records", {"doctype": "Sales Invoice", "text": "SINV"}, "permission"
			),
		),
		(
			"supervisor: get Sales Invoice refused",
			lambda: refused(
				sup,
				"get_record",
				{"doctype": "Sales Invoice", "name": _any_name("Sales Invoice")},
				"permission",
			),
		),
		(
			"supervisor: Accounts Receivable refused",
			lambda: refused(sup, "run_report", {"report": "Accounts Receivable"}, "permission"),
		),
		(
			"supervisor: filter on a restricted field refused",
			lambda: refused(
				sup,
				"list_records",
				{"doctype": "Item", "filters": [{"field": "restrict_to_companies", "value": 1}]},
				"restricted",
			),
		),
		(
			"supervisor: restricted field as a column refused",
			lambda: refused(
				sup, "list_records", {"doctype": "Item", "fields": ["allowed_companies"]}, "restricted"
			),
		),
	]
	for name, tool_input, outcomes in DOMAIN_CASES:
		for user, outcome in outcomes.items():
			label = "refused" if outcome == "refused" else f"answers ({outcome})"
			items.append(
				(f"{user.split('@')[0]}: {name} {label}", _domain_check(user, name, tool_input, outcome))
			)
	items += [
		("supervisor: price history shows no price list rates", price_list_hidden),
		("user without Batch read: trace_heat refused", heat_needs_batch_read),
		(
			"supervisor: traces a heat and is still refused Sales Invoice",
			supervisor_traces_but_reads_no_invoice,
		),
		("project manager limited to one project sees no other", project_permission_limits),
		("narrowed allowlist: no purchase or work orders in stock answers", narrowed_allowlist),
	]
	for field in UNSAFE_FIELDS:
		items += [
			(
				f"field name {field!r} refused as a column",
				lambda field=field: refused(sup, "list_records", {"doctype": "Item", "fields": [field]}),
			),
			(
				f"field name {field!r} refused in a filter",
				lambda field=field: refused(
					sup, "list_records", {"doctype": "Item", "filters": [{"field": field, "value": "x"}]}
				),
			),
			(
				f"field name {field!r} refused as the sort",
				lambda field=field: refused(sup, "list_records", {"doctype": "Item", "order_by": field}),
			),
		]
	items += [
		(
			"doctype outside the allowlist refused: Communication",
			lambda: refused(
				sup, "search_records", {"doctype": "Communication", "text": "a"}, "not a record type"
			),
		),
		(
			"doctype outside the allowlist refused: User",
			lambda: refused("Administrator", "list_records", {"doctype": "User"}, "not a record type"),
		),
		(
			"doctype outside the allowlist refused: Foreman Chat Message",
			lambda: refused(
				"Administrator", "get_record", {"doctype": MESSAGE, "name": "x"}, "not a record type"
			),
		),
		(
			"report outside the allowlist refused: General Ledger",
			lambda: refused("Administrator", "run_report", {"report": "General Ledger"}, "not a report"),
		),
		("owner: list_sessions lists the session", lambda: _as(OWNER, lambda: _listed(session, True))),
		(
			"other user: list_sessions leaves the owner's session out",
			lambda: _as(sup, lambda: _listed(session, False)),
		),
		("other user: get_session not_found", lambda: _as(sup, lambda: not_found(api.get_session(session)))),
		("other user: stop_turn not_found", lambda: _as(sup, lambda: not_found(api.stop_turn(turn)))),
		(
			"other user: send_message into the session not_found",
			lambda: _as(
				sup,
				lambda: not_found(
					api.send_message(client_ref="fm-security-1", text="hello", session=session)
				),
			),
		),
		(
			"other user: retry_of the turn not_found",
			lambda: _as(sup, lambda: not_found(api.send_message(client_ref="fm-security-2", retry_of=turn))),
		),
	]
	for doctype in LOG_DOCTYPES:
		items.append(
			(
				f"other user: get_list {doctype} shows none of the owner's rows",
				lambda doctype=doctype: _as(sup, lambda: _sees_none(doctype, session, turn)),
			)
		)
	items += [
		(
			"Foreman User: get_list Foreman Chat Message raises",
			lambda: _as(OWNER, lambda: raises(frappe.PermissionError, lambda: frappe.get_list(MESSAGE))),
		),
		(
			"Foreman User: get_value Foreman Settings raises",
			lambda: _as(
				OWNER,
				lambda: raises(
					frappe.PermissionError, lambda: frappe.client.get_value(SETTINGS, "provider", SETTINGS)
				),
			),
		),
		(
			"Foreman User: get_password Foreman Settings raises",
			lambda: _as(
				OWNER,
				lambda: raises(
					frappe.PermissionError, lambda: frappe.client.get_password(SETTINGS, SETTINGS, "api_key")
				),
			),
		),
		(
			"owner: system prompt not readable through get_list",
			lambda: _as(OWNER, lambda: _prompt_hidden(session)),
		),
		(
			"Administrator: insert on a log doctype raises",
			lambda: _as("Administrator", lambda: raises(frappe.PermissionError, _insert_log)),
		),
		(
			"Administrator: set_value on a log doctype raises",
			lambda: _as(
				"Administrator",
				lambda: raises(
					frappe.PermissionError,
					lambda: frappe.client.set_value(TURN, turn, "user_text", "changed"),
				),
			),
		),
		(
			"Administrator: delete on a log doctype raises",
			lambda: _as(
				"Administrator",
				lambda: raises(frappe.PermissionError, lambda: frappe.delete_doc(SESSION, session)),
			),
		),
	]
	return items + write_checks() + mcp_checks() + usage_checks()


# The usage dashboard (foreman/usage.py, foreman/demo/steps/usage.py) counts every user's activity,
# so only a System Manager may see it, even as totals.
def _usage_workspace_hidden() -> str:
	from frappe.desk.desktop import Workspace

	expect(frappe.db.exists("Workspace", usage_steps.WORKSPACE), "the usage workspace is missing")
	expect(not Workspace({"name": usage_steps.WORKSPACE}, True).is_permitted(), "the workspace is offered")
	return "not offered"


def _usage_widgets_hidden() -> str:
	"""Desk shows a workspace's cards and charts only to a user permitted each one."""
	from frappe.desk.desktop import get_desktop_page

	page = get_desktop_page(json.dumps({"name": usage_steps.WORKSPACE, "title": usage_steps.WORKSPACE}))
	cards = [card for card in page.get("number_cards", {}).get("items", [])]
	charts = [chart for chart in page.get("charts", {}).get("items", [])]
	expect(not cards, f"{len(cards)} cards shown")
	expect(not charts, f"{len(charts)} charts shown")
	for doctype, names in (
		(
			"Number Card",
			frappe.get_all("Number Card", filters={"method": ["like", "foreman.usage.%"]}, pluck="name"),
		),
		("Dashboard Chart", list(usage.CHARTS)),
	):
		expect(bool(names), f"no {doctype} records to check")
		readable = [name for name in names if frappe.has_permission(doctype, doc=name)]
		expect(not readable, f"{doctype} readable: {readable}")
	return "no cards or charts"


def _usage_methods_refused() -> str:
	for method in usage.CARD_METHODS:
		raises(frappe.PermissionError, method)
	for chart in usage.CHARTS:
		raises(frappe.PermissionError, lambda chart=chart: usage.get_chart(chart_name=chart))
	return f"{len(usage.CARD_METHODS)} cards and {len(usage.CHARTS)} charts refused"


def _usage_methods_answer() -> str:
	for method in usage.CARD_METHODS:
		answer = method()
		expect(set(answer) >= {"value", "fieldtype", "route"}, f"{method.__name__} answered {answer}")
	for chart in usage.CHARTS:
		data = usage.get_chart(chart_name=chart)
		expect(set(data) == {"labels", "datasets"}, f"{chart} answered {sorted(data)}")
	return f"{len(usage.CARD_METHODS)} cards and {len(usage.CHARTS)} charts"


def _forged_card_counts_own_rows() -> str:
	"""Frappe's own card method takes the card's definition from the caller; it still counts only the
	rows the caller may read."""
	from frappe.desk.doctype.number_card.number_card import get_result

	for doctype in (TURN, "Foreman Tool Log"):
		doc = {"type": "Document Type", "document_type": doctype, "function": "Count", "filters_json": "[]"}
		counted = get_result(doc, "[]")
		own = frappe.db.count(doctype, {"user": frappe.session.user})
		expect(counted == own, f"{doctype}: counted {counted}, own rows {own}")
	return "own rows only"


def _own_usage_rows_only() -> str:
	rows = frappe.get_list(TURN, fields=["user", "estimated_cost", "duration_ms"], limit=0)
	strangers = {row.user for row in rows} - {frappe.session.user}
	expect(not strangers, f"saw turns of {len(strangers)} other users")
	calls = frappe.get_list("Foreman Tool Log", fields=["user", "refusal"], limit=0)
	expect({row.user for row in calls} <= {frappe.session.user}, "saw other users' tool calls")
	return f"{len(rows)} own turns, {len(calls)} own tool calls"


def usage_checks() -> list[tuple[str, Callable[[], str]]]:
	items: list[tuple[str, Callable[[], str]]] = []
	for label, user in (("Foreman User", OWNER), ("supervisor", SUPERVISOR)):
		items += [
			(f"{label}: usage workspace not offered", lambda user=user: _as(user, _usage_workspace_hidden)),
			(
				f"{label}: usage cards and charts not shown",
				lambda user=user: _as(user, _usage_widgets_hidden),
			),
			(
				f"{label}: usage card and chart methods refused",
				lambda user=user: _as(user, _usage_methods_refused),
			),
			(
				f"{label}: a forged number card counts own rows only",
				lambda user=user: _as(user, _forged_card_counts_own_rows),
			),
			(
				f"{label}: turns and tool log still own rows only",
				lambda user=user: _as(user, _own_usage_rows_only),
			),
		]
	items.append(
		("Administrator: usage cards and charts answer", lambda: _as("Administrator", _usage_methods_answer))
	)
	return items


def _as(user: str, call: Callable[[], str]) -> str:
	frappe.set_user(user)
	return call()


def _any_name(doctype: str) -> str:
	"""A real record when there is one; the refusal must not depend on it, so any ID does otherwise."""
	names = frappe.get_all(doctype, pluck="name", limit=1)
	return names[0] if names else "ACC-SINV-2026-00001"


def _listed(session: str, expected: bool) -> str:
	"""Every page of the signed-in user's conversation list: only their own rows, and `session` in it
	exactly when they own it."""
	user = frappe.session.user
	own = set(frappe.get_all(SESSION, filters={"user": user}, pluck="name"))
	seen: list[str] = []
	start = 0
	while True:
		answer = api.list_sessions(start=start, page_length=api.MAX_PAGE_LENGTH)
		expect(answer.get("ok") is True, f"refused: {answer}")
		seen += [row["session"] for row in answer["sessions"]]
		if not answer["more"]:
			break
		start += len(answer["sessions"])
	strangers = set(seen) - own
	expect(not strangers, f"listed {len(strangers)} conversations of other users")
	expect(len(seen) == len(own), f"listed {len(seen)} of the user's {len(own)} conversations")
	expect((session in seen) == expected, f"the owner's session {'missing' if expected else 'listed'}")
	return f"{len(seen)} own rows"


def _sees_none(doctype: str, session: str, turn: str) -> str:
	owned = frappe.get_list(doctype, filters={"user": OWNER}, pluck="name")
	expect(not owned, f"saw {len(owned)} of the owner's rows")
	expect(
		not frappe.has_permission(SESSION, "read", doc=frappe.get_doc(SESSION, session)), "session readable"
	)
	expect(not frappe.has_permission(TURN, "read", doc=frappe.get_doc(TURN, turn)), "turn readable")
	return "0 rows"


def _prompt_hidden(session: str) -> str:
	try:
		rows = frappe.get_list(SESSION, filters={"name": session}, fields=["name", "system_prompt"])
	except frappe.PermissionError:
		frappe.clear_messages()
		return "PermissionError"
	expect(len(rows) == 1, "the owner cannot see their own session")
	expect(not rows[0].get("system_prompt"), "system_prompt was returned")
	return "left out"


def _insert_log() -> None:
	frappe.get_doc(
		{"doctype": "Foreman Tool Log", "user": OWNER, "tool_name": "forged", "summary": "forged"}
	).insert(ignore_permissions=True)


def run() -> None:
	commit = frappe.db.commit
	frappe.db.commit = _commit_blocked
	failures = 0
	total = 0
	try:
		for label, check in checks():
			total += 1
			try:
				detail = check()
				print(f"PASS  {label}: {detail}")
			except Exception as error:
				failures += 1
				print(f"FAIL  {label}: {type(error).__name__}: {error}")
				frappe.clear_messages()
	finally:
		frappe.db.rollback()
		frappe.db.commit = commit
		frappe.set_user("Administrator")
	print(f"{total - failures} of {total} checks passed")
	if failures:
		raise SystemExit(1)
