"""Which item a person meant by a few words: ranking, tie-breaking and when to ask.

Nothing here imports Frappe, so the ranking is unit-tested against the demo's own item names.

An item is ranked by how its code and name answer the text, best first:

1. the exact code;
2. the exact name;
3. a code or name that starts with the text;
4. every word of the text somewhere in the code or name.

Within a rank, fewer extra words in the name is better. A word counts as extra when it changes what
the thing is ("holding-down", "set", "purlin"), not when it only states a size or grade ("x 60",
"grade 8.8", "12 m"). So "M20 bolts" finds "M20 x 60 bolt, grade 8.8" with no extra words and
"M20 holding-down bolt set" with three, and the first is the clear answer.

Items that share the best rank and the same count of extra words are close. Tie-breakers, in order,
may then single one out: the item on the user's page, the supplier's own items, items bought from
that supplier before, and items at or below their reorder level when something is being bought.
A tie-breaker that all or none of the close items meet says nothing and is skipped. If several are
still close after all of them, the person is asked, with at most three named.
"""

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

EXACT_CODE, EXACT_NAME, STARTS_WITH, ALL_WORDS = range(4)
# Names offered when the person has to choose.
OFFERED = 3
# Words that state a size, a unit or a grade rather than what the item is.
SPEC_WORDS = frozenset({"x", "mm", "m", "kg", "t", "grade", "gr", "nos", "per"})
_TOKEN = re.compile(r"[0-9a-z]+(?:\.[0-9]+)*")


def normalise(text: str) -> str:
	return " ".join(str(text).casefold().split())


def tokens(text: str) -> list[str]:
	"""Lower-case words and numbers; "holding-down" is two words, "8.8" stays one number."""
	return _TOKEN.findall(str(text).casefold())


def query_words(text: str) -> list[str]:
	return list(dict.fromkeys(tokens(text)))


def _present(word: str, haystack: str) -> str | None:
	"""The form of `word` found in `haystack`, allowing a plural "s" or "es"; None when absent."""
	for form in (word, word.removesuffix("es"), word.removesuffix("s")):
		if form and (len(form) > 1 or form == word) and form in haystack:
			return form
	return None


def is_substantive(token: str) -> bool:
	"""A word that says what the item is: no digits, not a unit or grade, longer than one letter."""
	return len(token) > 1 and not any(ch.isdigit() for ch in token) and token not in SPEC_WORDS


def extra_words(name: str, found: Iterable[str]) -> int:
	"""Words of the name that say what the item is and that the text did not ask for."""
	asked = [word for word in found if word]
	extras = {
		token
		for token in tokens(name)
		if is_substantive(token) and not any(word in token or token in word for word in asked)
	}
	return len(extras)


def rank(text: str, code: str, name: str) -> tuple[int, int] | None:
	"""(rank, extra words) for one item, lower is better; None when the item does not answer the text."""
	wanted = normalise(text)
	if not wanted:
		return None
	code_n, name_n = normalise(code), normalise(name or "")
	if code_n == wanted:
		return (EXACT_CODE, 0)
	if name_n == wanted:
		return (EXACT_NAME, 0)
	words = query_words(text)
	haystack = f"{code_n} {name_n}"
	found = [_present(word, haystack) for word in words]
	extras = extra_words(name or "", [form for form in found if form])
	if code_n.startswith(wanted) or name_n.startswith(wanted):
		return (STARTS_WITH, extras)
	if words and all(found):
		return (ALL_WORDS, extras)
	return None


@dataclass(frozen=True)
class TieBreaker:
	"""One way to single out an item among close ones. `pick` gets the close item codes and returns
	those that meet it. `reason` finishes the sentence "Item taken as X, ...": "the one on this page"."""

	pick: Callable[[list[str]], set[str]]
	reason: str


@dataclass
class Choice:
	"""What the ranking made of a text: one item, or the close ones to ask about."""

	text: str
	ranked: list[dict[str, Any]] = field(default_factory=list)
	best: dict[str, Any] | None = None
	close: list[dict[str, Any]] = field(default_factory=list)
	# How the best was chosen: its rank, and the tie-breaker reason when one decided it.
	rank: int | None = None
	reason: str | None = None

	@property
	def exact(self) -> bool:
		return self.best is not None and self.rank in (EXACT_CODE, EXACT_NAME)

	def assumption(self) -> str | None:
		"""The docket's "Assumed" line when the item was taken from loose words, else None."""
		if self.best is None or self.exact:
			return None
		line = f"Item taken as {self.best['item_name']} ({self.best['name']})"
		return line + (f", {self.reason}." if self.reason else ".")

	def offered(self) -> list[dict[str, Any]]:
		return self.close[:OFFERED]


def choose(text: str, rows: Sequence[Mapping[str, Any]], breakers: Sequence[TieBreaker] = ()) -> Choice:
	"""Rank `rows` (each with `name` and `item_name`) for `text` and settle on one when it stands out."""
	scored = []
	for row in rows:
		key = rank(text, str(row["name"]), str(row.get("item_name") or ""))
		if key is not None:
			scored.append((key, str(row["name"]), dict(row)))
	scored.sort(key=lambda entry: (entry[0], len(entry[2].get("item_name") or ""), entry[1]))
	choice = Choice(text=text, ranked=[row for _key, _code, row in scored])
	if not scored:
		return choice
	top = scored[0][0]
	close = [row for key, _code, row in scored if key == top]
	choice.rank = top[0]
	reason = None
	for breaker in breakers if len(close) > 1 else ():
		codes = [row["name"] for row in close]
		met = breaker.pick(codes) & set(codes)
		if met and len(met) < len(codes):
			close = [row for row in close if row["name"] in met]
			reason = breaker.reason
			if len(close) == 1:
				break
	choice.close = close
	if len(close) == 1:
		choice.best = close[0]
		choice.reason = reason
	return choice
