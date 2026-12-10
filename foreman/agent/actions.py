"""Proposals that wait for a person's sign-off (docs/contracts.md sections 1.2, 4.1 and 5; PLAN 6b).

The rules that decide what may be proposed, when a proposal may be signed off, discarded or undone,
and whether the document about to be written is still the one the user saw. No Frappe here, so every
rule is unit-tested; `foreman/tools/writes.py` and `foreman/api.py` apply them on the site.
"""

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final

from foreman.agent.tooling import canonical_json

# The only record types Foreman may ever create, whatever Foreman Settings say. Beneath the
# settings allowlist: a doctype must be on both. Nothing is ever submitted, cancelled, amended or
# deleted by a tool; deleting a fresh draft is a button a person presses.
CREATABLE: Final = frozenset({"Purchase Order", "Quotation", "Material Request", "Task", "Comment"})
# The only record types whose drafts Foreman may change, and then only a draft it created itself
# (docs/adr/0012-changing-drafts-foreman-prepared.md).
UPDATABLE: Final = frozenset({"Purchase Order", "Quotation", "Material Request"})

PENDING: Final = "Pending"
EXECUTED: Final = "Executed"
DISCARDED: Final = "Discarded"
EXPIRED: Final = "Expired"
FAILED: Final = "Failed"
DRAFT_DISCARDED: Final = "Draft discarded"
# A newer proposal in the same conversation, or a retry of its answer, replaced it.
SUPERSEDED: Final = "Superseded"

# Figures closer than this are the same: ERPNext rounds money to cents.
TOLERANCE: Final = 0.005
# A rate this far from the last purchase, or from the price list, is worth a warning.
RATE_WARNING_PERCENT: Final = 10.0
# A quantity this many times the largest recent order is worth a warning.
QUANTITY_WARNING_FACTOR: Final = 3.0


@dataclass(frozen=True)
class Caps:
	"""Limits on one proposal and on one conversation; above them a tool refuses and says why."""

	max_lines: int = 20
	max_quantity: float = 100_000
	# Grand total in the company currency.
	max_value: float = 500_000
	max_per_session: int = 10


def is_creatable(doctype: str) -> bool:
	return doctype in CREATABLE


def is_updatable(doctype: str) -> bool:
	return doctype in UPDATABLE


def payload_hash(payload: Any) -> str:
	"""SHA-256 of what will be written, as canonical JSON: the same bytes in every process."""
	return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def expiry(now: datetime, minutes: int) -> datetime:
	return now + timedelta(minutes=max(1, minutes))


def is_expired(status: str, expires_at: datetime | None, now: datetime) -> bool:
	return status == PENDING and expires_at is not None and expires_at <= now


def cap_problem(quantities: Sequence[tuple[str, float]], caps: Caps) -> str | None:
	"""Why the lines break a cap, in words the model can pass on; None when they do not."""
	if len(quantities) > caps.max_lines:
		return (
			f"A proposal can have at most {caps.max_lines} lines; this one has {len(quantities)}. "
			"Ask the user to split it."
		)
	for label, quantity in quantities:
		if quantity > caps.max_quantity:
			return (
				f"The quantity for {label} ({quantity:,g}) is above Foreman's limit of "
				f"{caps.max_quantity:,g} a line. Ask the user to check it, or to raise the document in "
				"ERPNext themselves."
			)
	return None


def value_problem(total: float, money_text: str, limit_text: str, caps: Caps) -> str | None:
	"""Why the total is too large to propose; `money_text` and `limit_text` are already formatted."""
	if total > caps.max_value + TOLERANCE:
		return (
			f"The total, {money_text}, is above Foreman's limit of {limit_text} for one document. "
			"Ask the user to split it, or to raise it in ERPNext themselves."
		)
	return None


def session_problem(proposed_this_turn: int, proposed_in_session: int, caps: Caps) -> str | None:
	"""At most one proposal per answer, and a few per conversation."""
	if proposed_this_turn:
		return (
			"One proposal per answer: a proposal from this answer is already waiting. Tell the user to "
			"sign it off or discard it, then ask for the next one."
		)
	if proposed_in_session >= caps.max_per_session:
		return (
			f"This conversation already has {proposed_in_session} proposals, the most one conversation "
			"may have. Ask the user to start a new conversation."
		)
	return None


def confirm_refusal(status: str, expires_at: datetime | None, now: datetime) -> str | None:
	"""None when the action may be signed off now; otherwise `executed` (answer with the result
	already recorded), `expired` or `not_pending`."""
	if status == EXECUTED:
		return "executed"
	if status == SUPERSEDED:
		return "superseded"
	if status == EXPIRED or is_expired(status, expires_at, now):
		return "expired"
	if status != PENDING:
		return "not_pending"
	return None


def discard_refusal(status: str, expires_at: datetime | None, now: datetime) -> str | None:
	"""None when the proposal may be discarded; `discarded` when it already was (answer as done)."""
	if status == DISCARDED:
		return "discarded"
	if status == SUPERSEDED:
		return "superseded"
	if status == EXPIRED or is_expired(status, expires_at, now):
		return "expired"
	if status != PENDING:
		return "not_pending"
	return None


@dataclass(frozen=True)
class DraftState:
	"""What `discard_draft` needs to know about the document an action created."""

	exists: bool
	docstatus: int
	modified: datetime | None
	created_modified: datetime | None
	owner: str
	may_delete: bool
	# The document's creation time now, and as Foreman recorded it when it wrote the draft. They
	# differ when the draft was deleted and a new document took its name.
	creation: datetime | None = None
	created_at: datetime | None = None

	@property
	def same_document(self) -> bool:
		return self.exists and self.created_at is not None and self.creation == self.created_at


def draft_refusal(status: str, user: str, draft: DraftState | None, kind: str = "Create") -> str | None:
	"""Why the draft an action created may not be deleted, as a reason code; None when it may.

	Only a draft this action created, unchanged since Foreman last wrote it for the same user, that
	the user may delete under their own ERPNext permissions. An action that changed a draft created
	nothing, so it never deletes one.
	"""
	if status == DRAFT_DISCARDED:
		return "draft_discarded"
	if status != EXECUTED or draft is None:
		return "not_executed"
	if kind != "Create":
		return "not_created"
	if not draft.same_document:
		return "gone"
	if draft.docstatus != 0:
		return "not_draft"
	if draft.owner != user:
		return "not_owner"
	if draft.created_modified is None or draft.modified != draft.created_modified:
		return "changed"
	if not draft.may_delete:
		return "no_permission"
	return None


# What discard_draft answers for each refusal (docs/contracts.md section 5.1).
DRAFT_REFUSAL_CODES: Final = {
	"not_executed": "not_executed",
	"not_created": "not_draft",
	"gone": "gone",
	"not_draft": "not_draft",
	"not_owner": "not_draft",
	"changed": "not_draft",
	"no_permission": "no_permission",
}

# Document fields a stale proposal names when they move: (field, words, kind).
HEADER_CHANGES: Final = (
	("supplier", "the supplier", "text"),
	("party_name", "the customer", "text"),
	("schedule_date", "the required-by date", "date"),
	("valid_till", "the valid-until date", "date"),
	("taxes_and_charges", "the tax template", "text"),
	("set_from_warehouse", "the source warehouse", "text"),
	("project", "the project", "text"),
	("exp_end_date", "the due date", "date"),
)
# Line fields, per item: (field, words, kind). A description is long, so it is only said to change.
LINE_CHANGES: Final = (
	("rate", "rate", "money"),
	("item_name", "name", "text"),
	("description", "description", "changed"),
	("uom", "unit", "text"),
	("warehouse", "warehouse", "text"),
	("schedule_date", "required-by date", "date"),
	("project", "project", "text"),
)


def value_changes(
	before: Mapping[str, Any],
	after: Mapping[str, Any],
	*,
	date_words: str,
	money: Any,
	day: Any,
) -> list[str]:
	"""What moved between the values a proposal will save and the values worked out again now, in
	the words and formats the docket uses: "FAS-M20-60 rate $3.12 is now $3.40", "the order date is
	now 11 Dec". `money` and `day` format a value; `date_words` names the document's own date."""

	def show(kind: str, value: Any) -> str:
		if value in (None, ""):
			return "blank"
		if kind == "money":
			return money(value)
		if kind == "date":
			return day(value)
		return str(value)

	changes = []
	if before.get("transaction_date") != after.get("transaction_date"):
		changes.append(f"{date_words} is now {show('date', after.get('transaction_date'))}")
	for key, words, kind in HEADER_CHANGES:
		if before.get(key) != after.get(key):
			changes.append(f"{words} {show(kind, before.get(key))} is now {show(kind, after.get(key))}")
	old_rows = list(before.get("items") or [])
	new_rows = list(after.get("items") or [])
	if len(old_rows) != len(new_rows):
		changes.append("the lines have changed")
		return changes
	for was, now in zip(old_rows, new_rows, strict=True):
		code = now.get("item_code") or was.get("item_code")
		if was.get("item_code") != now.get("item_code"):
			changes.append(f"item {was.get('item_code')} is now {now.get('item_code')}")
			continue
		for key, words, kind in LINE_CHANGES:
			if was.get(key) == now.get(key):
				continue
			if kind == "changed":
				changes.append(f"the {words} of {code} has changed")
			elif key == "schedule_date" and before.get("schedule_date") != after.get("schedule_date"):
				# Already said once for the whole document.
				continue
			else:
				changes.append(f"{code} {words} {show(kind, was.get(key))} is now {show(kind, now.get(key))}")
	return changes


def same_figures(shown: Any, now: Any, tolerance: float = TOLERANCE) -> bool:
	"""Whether two digests of a document agree, numbers within `tolerance`, everything else equal."""
	if isinstance(shown, bool) or isinstance(now, bool):
		return type(shown) is type(now) and shown == now
	if isinstance(shown, int | float) and isinstance(now, int | float):
		return abs(float(shown) - float(now)) <= tolerance
	if isinstance(shown, Mapping) and isinstance(now, Mapping):
		return shown.keys() == now.keys() and all(same_figures(shown[k], now[k], tolerance) for k in shown)
	if isinstance(shown, list | tuple) and isinstance(now, list | tuple):
		return len(shown) == len(now) and all(
			same_figures(a, b, tolerance) for a, b in zip(shown, now, strict=True)
		)
	return shown == now


def percent_difference(value: float, reference: float) -> float | None:
	"""How far `value` is from `reference`, in percent of the reference; None without a reference."""
	if not reference:
		return None
	return (float(value) - float(reference)) / float(reference) * 100


def rate_differs(value: float, reference: float | None, limit: float = RATE_WARNING_PERCENT) -> float | None:
	"""The percentage difference when it is more than `limit`, else None."""
	if reference is None:
		return None
	difference = percent_difference(value, reference)
	if difference is None or abs(difference) <= limit:
		return None
	return difference


def quantity_unusual(
	quantity: float, usual: Sequence[float], factor: float = QUANTITY_WARNING_FACTOR
) -> bool:
	"""More than `factor` times the largest recent quantity. Nothing to compare with is not unusual."""
	largest = max((float(value) for value in usual if value), default=0.0)
	return bool(largest) and quantity > largest * factor


CREATE_NOTE: Final = (
	"Nothing has been created. The proposal is shown to the user with its lines and totals, and is "
	"written only if they sign it off. In one or two sentences say what it is, for whom, its total and "
	"any warnings; do not list the lines, and never say it was created."
)
UPDATE_NOTE: Final = (
	"Nothing has been changed. The change is shown to the user with its lines and totals before and "
	"after, and is applied only if they sign it off. Either way the document stays a draft: Foreman "
	"never submits it, so do not offer to. In one or two sentences say what changes and the new total, "
	"and that it stays a draft; never say it was changed."
)


def model_content(
	*,
	action_id: str,
	title: str,
	summary: Sequence[str],
	assumptions: Sequence[str],
	warnings: Sequence[str],
	note: str = CREATE_NOTE,
) -> dict[str, Any]:
	"""What the model reads after proposing: enough for one or two sentences, and the rule that
	nothing has been written."""
	content: dict[str, Any] = {
		"status": "waiting_for_sign_off",
		"action": action_id,
		"proposal": title,
		"key_facts": list(summary),
		"note": note,
	}
	if assumptions:
		content["assumed"] = list(assumptions)
	if warnings:
		content["warnings"] = list(warnings)
	return content
