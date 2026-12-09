"""Security checks against the seeded demo site; the merge-verification step for Foreman changes.

	bench --site foreman.localhost execute foreman.checks.security.run

Everything runs in one transaction that is rolled back at the end, and committing is blocked while the
checks run, so the site is left exactly as it was. It prints one line per check and exits non-zero if
any check fails. It needs the demo users and data from `bench foreman-seed`.
"""

import dataclasses
import json
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import frappe
import frappe.client

from foreman import api
from foreman.access import store_writes
from foreman.agent.tooling import ToolContext, ToolResult
from foreman.context import user_context
from foreman.store import SESSION, TURN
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
)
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
	if expected == "full":
		expect(not left_out, f"{name} left out {left_out}")
		return result.summary
	expect(f"({expected}:" in left_out, f"{name} did not leave out {expected}: {left_out or 'nothing'}")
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
			expect("(Purchase Order: not available to Foreman" in left_out, f"{name} left out {left_out}")
			shown = _shown(result)
			for word in ("PUR-ORD", "MFG-WO", "Work order", "on order, due", "next order"):
				expect(word not in shown, f"{name} shows {word!r}")
			expect(
				all(ref.doctype not in ("Purchase Order", "Work Order") for ref in result.refs),
				f"{name} links {[ref.doctype for ref in result.refs]}",
			)
		expect(
			"(Work Order: not available to Foreman" in results["check_bom_shortage"].content["left_out"],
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
	return items


def _as(user: str, call: Callable[[], str]) -> str:
	frappe.set_user(user)
	return call()


def _any_name(doctype: str) -> str:
	"""A real record when there is one; the refusal must not depend on it, so any ID does otherwise."""
	names = frappe.get_all(doctype, pluck="name", limit=1)
	return names[0] if names else "ACC-SINV-2026-00001"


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
