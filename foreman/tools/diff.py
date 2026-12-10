"""Changes to a draft Foreman prepared, worked out without Frappe (docs/contracts.md section 4.1).

Which line of the draft each requested change is about, what is refused and why, and what the
docket shows: each changed line before and after, added and removed lines, and the totals before
and after. The figures themselves always come from ERPNext (the draft as saved, and the draft as
ERPNext validates it with the change applied); nothing here adds them up.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from foreman.agent.actions import TOLERANCE
from foreman.agent.tooling import ToolError
from foreman.tools import domain
from foreman.tools.matching import choose
from foreman.translate import _


@dataclass(frozen=True)
class Line:
	"""One line of the draft: `row` is its child row's name, None for a line to add."""

	row: str | None
	item_code: str
	item_name: str
	qty: float
	unit: str
	rate: float | None = None
	amount: float | None = None


@dataclass(frozen=True)
class Request:
	"""One line of the tool input."""

	item: str
	quantity: float | None = None
	rate: float | None = None
	remove: bool = False
	# A new line, only when the person asked to add one: a line that is not on the draft is never
	# added just because nothing matched.
	add: bool = False


# What a refusal of an unsupported change tells the model to pass on, by the words that name it.
# The first matching group wins; anything else gets the general answer.
UNSUPPORTED: tuple[tuple[tuple[str, ...], str], ...] = (
	(
		("supplier", "vendor", "customer", "party", "client"),
		"Foreman cannot move a draft to another supplier or customer. The user can change it on the draft "
		"in ERPNext, or ask Foreman for a new draft for the other party and discard this one.",
	),
	(
		("tax", "gst"),
		"Foreman cannot change the taxes on a draft. The user can pick another tax template on the draft in "
		"ERPNext.",
	),
	(
		("currency", "exchange"),
		"Foreman cannot change a draft's currency. The user can change it on the draft in ERPNext.",
	),
	(
		("company",),
		"Foreman cannot move a draft to another company. The user can raise it again for that company in "
		"ERPNext.",
	),
	(
		("series", "naming", "rename", "number"),
		"Foreman cannot rename a draft or change its naming series. The user can do that in ERPNext.",
	),
	(
		("submit", "approv", "post", "cancel", "amend", "delet"),
		"Foreman never submits, cancels, amends or deletes a document. The user does that in ERPNext; the "
		"draft stays a draft until they do.",
	),
)
GENERAL = (
	"Foreman can change only the quantities, rates and lines of a draft it prepared, and its required-by "
	"date or validity. The user can make any other change on the draft in ERPNext."
)


def unsupported_message(asked: str) -> str:
	"""What to tell the user when they asked for a change Foreman will not make. A word counts when
	it starts with one of a group's stems, so "taxes" and "suppliers" are found too."""
	words = re.findall(r"[a-z]+", asked.casefold())
	for stems, message in UNSUPPORTED:
		if any(word.startswith(stem) for word in words for stem in stems):
			return message
	return GENERAL


def match_lines(text: str, lines: Sequence[Line]) -> list[Line]:
	"""The draft's lines `text` names: every line of the one item it picks out, or nothing when no
	line answers it. Several items that fit equally well are an error that names them."""
	items: dict[str, dict[str, Any]] = {}
	for line in lines:
		items.setdefault(line.item_code, {"name": line.item_code, "item_name": line.item_name})
	choice = choose(text.strip(), list(items.values()))
	if choice.best:
		return [line for line in lines if line.item_code == choice.best["name"]]
	if not choice.ranked:
		return []
	options = "; ".join(f"{row['item_name']} ({row['name']})" for row in choice.close)
	raise ToolError(
		f"Several lines of the draft fit {text!r}: {options}. Ask the user which line they mean, or call "
		"again with its item code.",
		summary=_("Several lines of the draft match {0}").format(text),
	)


def check_request(request: Request, found: Sequence[Line], *, priced: bool, noun: str) -> None:
	"""Refuse a requested line change Foreman will not make, with words the model can pass on."""
	if not request.remove and request.quantity is None and request.rate is None:
		raise ToolError(
			f"The change for {request.item!r} gives no new quantity or rate and does not remove it. Ask the "
			"user what to change on that line.",
			summary=_("Nothing to change on {0}").format(request.item),
		)
	if request.remove and (request.quantity is not None or request.rate is not None or request.add):
		raise ToolError(
			f"The change for {request.item!r} both removes the line and changes it. Ask the user which.",
			summary=_("Remove or change {0}?").format(request.item),
		)
	if request.rate is not None and not priced:
		raise ToolError(
			f"A {noun} has no rates, so the rate cannot be changed. Tell the user; prices are set on the "
			"purchase order.",
			summary=_("A {0} has no rates").format(noun),
		)
	if len(found) > 1:
		raise ToolError(
			f"{found[0].item_code} is on {len(found)} lines of the draft, so Foreman cannot tell which to "
			"change. The user can change that line on the draft in ERPNext.",
			summary=_("{0} is on several lines").format(found[0].item_code),
		)
	if not found and request.remove:
		raise ToolError(
			f"No line of the draft is for {request.item!r}, so there is nothing to remove. Tell the user "
			"what the draft holds.",
			summary=_("{0} is not on the draft").format(request.item),
		)
	if found and request.add:
		raise ToolError(
			f"{found[0].item_code} is already on the draft. To change how many, give the new quantity for "
			"that line without add.",
			summary=_("{0} is already on the draft").format(found[0].item_code),
		)
	if not found and not request.add:
		raise ToolError(
			f"No line of the draft is for {request.item!r}. If the user asked to add it, call again with add "
			"set on that line; otherwise ask which draft or line they mean.",
			summary=_("{0} is not on the draft").format(request.item),
		)
	if not found and request.quantity is None:
		raise ToolError(
			f"No line of the draft is for {request.item!r}. To add it, ask the user for a quantity.",
			summary=_("How many {0} to add?").format(request.item),
		)


def check_remaining(lines: Sequence[Line], removed: set[str], added: int, noun: str) -> None:
	"""A draft keeps at least one line: removing the last one would leave an empty document."""
	if added == 0 and all(line.row in removed for line in lines):
		raise ToolError(
			f"That would remove every line of the {noun}. Foreman never empties a draft: the user can "
			"discard the draft from its receipt, or delete it in ERPNext.",
			summary=_("Could not remove every line of the {0}").format(noun),
		)


def same(a: float | None, b: float | None) -> bool:
	if a is None or b is None:
		return a is b
	return abs(float(a) - float(b)) <= TOLERANCE


def line_rows(
	before: Sequence[Line], after: Sequence[Line], removed: set[str], *, priced: bool
) -> tuple[list[dict[str, Any]], int]:
	"""The docket's rows: each changed, added or removed line, in the draft's order, and how many
	lines are unchanged. A changed line carries `previous` with the figures that moved; a removed line
	shows the figures it had."""
	keys = ("qty", "rate", "amount") if priced else ("qty",)
	now = {line.row: line for line in after if line.row}
	known = {line.row for line in before}
	rows: list[dict[str, Any]] = []
	unchanged = 0
	for line in before:
		if line.row in removed:
			rows.append({**_row(line, keys), "change": "removed"})
			continue
		new = now.get(line.row)
		if new is None:
			continue
		previous = {
			key: getattr(line, key) for key in keys if not same(getattr(line, key), getattr(new, key))
		}
		if previous:
			rows.append({**_row(new, keys), "change": "changed", "previous": previous})
		else:
			unchanged += 1
	rows += [{**_row(line, keys), "change": "added"} for line in after if line.row not in known]
	return rows, unchanged


def _row(line: Line, keys: Sequence[str]) -> dict[str, Any]:
	return {
		"item": line.item_name or line.item_code,
		"code": line.item_code,
		"unit": line.unit,
		**{key: float(getattr(line, key) or 0) for key in keys},
	}


def total_rows(
	before: Sequence[tuple[str, float]], after: Sequence[tuple[str, float]]
) -> list[dict[str, Any]]:
	"""Totals before and after, paired by label, the grand total last. A tax line that only one side
	has is 0 on the other."""
	if not after:
		return []
	unused = list(before[:-1])
	rows = []
	for label, value in after[:-1]:
		previous = next((old for old in unused if old[0] == label), None)
		if previous is not None:
			unused.remove(previous)
		rows.append({"label": label, "value": value, "previous": previous[1] if previous else 0.0})
	rows += [{"label": label, "value": 0.0, "previous": value} for label, value in unused]
	grand = after[-1]
	rows.append({"label": grand[0], "value": grand[1], "previous": before[-1][1] if before else 0.0})
	for row in rows:
		row["type"] = "currency"
	rows[-1]["emphasis"] = True
	return rows


def describe(rows: Sequence[dict[str, Any]], currency: str) -> list[str]:
	"""Each line change in words for the model: "FAS-M20-60 from 2,000 to 2,500"."""
	words = []
	for row in rows:
		code, unit = row["code"], row.get("unit") or ""
		match row["change"]:
			case "added":
				words.append(f"{code} added, {domain.show_qty(row['qty'], unit)}")
			case "removed":
				words.append(f"{code} removed")
			case _:
				previous = row.get("previous") or {}
				if "qty" in previous:
					words.append(
						f"{code} from {domain.show_qty(previous['qty'], unit)} to "
						f"{domain.show_qty(row['qty'], unit)}"
					)
				if "rate" in previous:
					words.append(
						f"{code} rate from {domain.show_rate(previous['rate'], unit, currency)} to "
						f"{domain.show_rate(row['rate'], unit, currency)}"
					)
	return words
