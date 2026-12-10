"""Suggested first questions for an empty panel (docs/contracts.md section 5, `get_starter_prompts`).

Role prompts follow the job the user's ERPNext roles describe; page prompts follow the record type
open on their page. Each is a question Foreman's tools can answer, or a request it can prepare for the
user's sign-off.
"""

from collections.abc import Callable, Iterable

from foreman.translate import _

MAX_ROLE_PROMPTS = 3
MAX_PAGE_PROMPTS = 2


def _director() -> list[str]:
	return [
		_("Which projects are over budget or running late?"),
		_("Who owes us money more than 30 days overdue?"),
		_("Quote Coastal Developments for 12 PF-18 frames plus delivery, valid 30 days."),
	]


def _project_manager() -> list[str]:
	return [
		_("Which projects are over budget or running late?"),
		_("Can we build 20 PF-18 portal frames this week? What are we short of?"),
		_("Quote Coastal Developments for 12 PF-18 frames plus delivery, valid 30 days."),
	]


def _purchasing() -> list[str]:
	return [
		_("What do we need to reorder?"),
		_("Have bolt prices from Pacific Fasteners gone up?"),
		_("Order 2,000 M20 bolts from our usual supplier at the last price."),
	]


def _shop_floor() -> list[str]:
	return [
		_("How much 310UB40 do we have and where?"),
		_("Can we build 20 PF-18 portal frames this week? What are we short of?"),
		_("Which purchase orders are late?"),
	]


def _anyone() -> list[str]:
	return [
		_("How much 310UB40 do we have and where?"),
		_("What is arriving this week?"),
		_("Which work orders are in progress?"),
	]


# First match wins, so the broadest job comes first.
_BY_ROLE: tuple[tuple[frozenset[str], Callable[[], list[str]]], ...] = (
	(frozenset({"System Manager", "Accounts Manager"}), _director),
	(frozenset({"Projects Manager"}), _project_manager),
	(frozenset({"Purchase Manager", "Purchase User"}), _purchasing),
	(frozenset({"Manufacturing User", "Manufacturing Manager", "Stock User"}), _shop_floor),
)


def _item() -> list[str]:
	return [
		_("How much of this item do we have and where?"),
		_("Have purchase prices for this item gone up?"),
	]


def _project() -> list[str]:
	return [
		_("How is this project tracking against its budget?"),
		_("Which tasks on this project are overdue?"),
	]


def _sales_invoice() -> list[str]:
	return [_("Has this invoice been paid?"), _("What else does this customer owe us?")]


def _work_order() -> list[str]:
	return [
		_("Do we have the materials for this work order?"),
		_("What is holding this work order up?"),
	]


# A Batch of a section is one heat of steel (foreman.demo.data.heats).
def _batch() -> list[str]:
	return [_("Where did this heat go?"), _("Which mill certificate covers this heat?")]


_BY_PAGE: dict[str, Callable[[], list[str]]] = {
	"Batch": _batch,
	"Item": _item,
	"Project": _project,
	"Sales Invoice": _sales_invoice,
	"Work Order": _work_order,
}


def role_prompts(roles: Iterable[str]) -> list[str]:
	held = set(roles)
	for wanted, prompts in _BY_ROLE:
		if held & wanted:
			return prompts()[:MAX_ROLE_PROMPTS]
	return _anyone()[:MAX_ROLE_PROMPTS]


def page_prompts(doctype: str | None, view: str | None = "form") -> list[str]:
	"""Prompts about the record open on the page. Only a form names one record."""
	if view != "form" or not doctype or doctype not in _BY_PAGE:
		return []
	return _BY_PAGE[doctype]()[:MAX_PAGE_PROMPTS]


def select_prompts(roles: Iterable[str], page: dict | None = None) -> list[dict[str, str]]:
	"""Page prompts first, as they are about what the user is looking at, then role prompts."""
	page = page or {}
	chosen = [{"text": text, "kind": "page"} for text in page_prompts(page.get("doctype"), page.get("view"))]
	seen = {prompt["text"] for prompt in chosen}
	chosen += [{"text": text, "kind": "role"} for text in role_prompts(roles) if text not in seen]
	return chosen
