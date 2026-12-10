"""Item ranking against the demo's own item master: what wins outright and what must still ask."""

import pytest

from foreman.demo.data.items import ITEMS
from foreman.tools.matching import (
	ALL_WORDS,
	EXACT_CODE,
	EXACT_NAME,
	STARTS_WITH,
	TieBreaker,
	choose,
	extra_words,
	rank,
)

ROWS = [{"name": item.code, "item_name": item.name, "stock_uom": item.uom} for item in ITEMS]


def best(text: str, breakers: list[TieBreaker] | None = None) -> str | None:
	choice = choose(text, ROWS, breakers or [])
	return choice.best["name"] if choice.best else None


def close(text: str) -> list[str]:
	return [row["name"] for row in choose(text, ROWS).close]


@pytest.mark.parametrize(
	("text", "code"),
	[
		("M20 bolts", "FAS-M20-60"),
		("M20 bolt", "FAS-M20-60"),
		("m20 BOLTS", "FAS-M20-60"),
		("M20", "FAS-M20-60"),
		("M20 x 60 bolts", "FAS-M20-60"),
		("holding-down bolts", "FAS-HD-M20"),
		("M20 holding down bolt", "FAS-HD-M20"),
		("310UB40", "310UB40"),
		("310ub40", "310UB40"),
		("PF-18", "PF-18"),
		("PF-18 portal frames", "PF-18"),
		("portal frame, 18 m span", "PF-18"),
		("M12 bolts", "FAS-M12-40"),
		("purlin bolts", "FAS-M12-40"),
		("chequer plate", "PL-CHQ-6"),
		("primer", "PNT-ZP-PRIMER"),
		("welding wire", "CON-WELD-WIRE"),
		("delivery", "SVC-DELIVERY"),
		("galvanising", "GALV-HDG"),
	],
)
def test_the_clearly_best_item_wins(text: str, code: str) -> None:
	assert best(text) == code


@pytest.mark.parametrize(
	("text", "expected"),
	[
		# A bare word: every bolt is as good an answer as any other.
		("bolts", ["FAS-HD-M20", "FAS-M12-40", "FAS-M16-50", "FAS-M20-60", "FAS-M24-80"]),
		("coat", ["PNT-EPOXY-MIO", "PNT-PU-TOPCOAT"]),
		("18", ["PF-18", "Z250-18"]),
		("portal frame", ["PF-12", "PF-18", "PF-24"]),
		("roof truss", ["TR-12", "TR-15"]),
		("stair", ["ST-3000", "ST-4200"]),
		("crane hire", ["SVC-CRANE-25T", "SVC-CRANE-55T"]),
		("universal column", ["200UC46", "250UC73"]),
	],
)
def test_near_ties_still_ask(text: str, expected: list[str]) -> None:
	assert best(text) is None
	assert sorted(close(text)) == expected


@pytest.mark.parametrize(
	("text", "code"),
	[
		# The only 6 mm plate, not the 16 mm one.
		("6 plate", "PL-CHQ-6"),
		("16 mm plate", "PL-16"),
		("M16 bolts", "FAS-M16-50"),
		("310", "310UB40"),
	],
)
def test_numbers_and_codes_match_whole_words(text: str, code: str) -> None:
	assert best(text) == code


@pytest.mark.parametrize("text", ["M1 bolts", "M20 x 6 bolt", "20 bolts", "40 beam"])
def test_a_number_inside_a_longer_number_or_code_does_not_match(text: str) -> None:
	assert close(text) == []


def test_a_bare_word_offers_the_fewest_extra_words_first() -> None:
	assert close("bolts")[:3] == ["FAS-M16-50", "FAS-M20-60", "FAS-M24-80"]


def test_asking_offers_at_most_three_by_name() -> None:
	choice = choose("plate", ROWS)
	assert choice.best is None
	assert len(choice.close) > 3
	assert len(choice.offered()) == 3
	assert all(row["item_name"] for row in choice.offered())


def test_ranks_follow_exact_code_name_start_then_words() -> None:
	assert rank("FAS-M20-60", "FAS-M20-60", "M20 x 60 bolt, grade 8.8") == (EXACT_CODE, 0)
	assert rank("m20 x 60 bolt, grade 8.8", "FAS-M20-60", "M20 x 60 bolt, grade 8.8") == (EXACT_NAME, 0)
	assert rank("M20 x 60", "FAS-M20-60", "M20 x 60 bolt, grade 8.8") == (STARTS_WITH, 1)
	assert rank("M20 bolts", "FAS-M20-60", "M20 x 60 bolt, grade 8.8") == (ALL_WORDS, 0)
	assert rank("M20 bolts", "FAS-HD-M20", "M20 holding-down bolt set") == (ALL_WORDS, 3)
	assert rank("M20 nuts", "FAS-M20-60", "M20 x 60 bolt, grade 8.8") is None


def test_sizes_and_grades_are_not_extra_words() -> None:
	assert extra_words("M20 x 60 bolt, grade 8.8", ["m20", "bolt"]) == 0
	assert extra_words("Portal frame, 18 m span", ["portal", "frame"]) == 1
	assert extra_words("M20 holding-down bolt set", ["m20", "bolt"]) == 3


def test_a_tie_breaker_singles_out_one_and_says_why() -> None:
	low = TieBreaker(lambda codes: {"FAS-M20-60"}, "the one at or below its reorder level")
	choice = choose("bolts", ROWS, [low])
	assert choice.best["name"] == "FAS-M20-60"
	assert choice.assumption() == (
		"Item taken as M20 x 60 bolt, grade 8.8 (FAS-M20-60), the one at or below its reorder level."
	)


def test_tie_breakers_apply_in_order_and_skip_those_that_say_nothing() -> None:
	everyone = TieBreaker(lambda codes: set(codes), "everyone")
	nobody = TieBreaker(lambda codes: set(), "nobody")
	two = TieBreaker(lambda codes: {"FAS-M16-50", "FAS-M24-80"}, "the supplier's own")
	one = TieBreaker(lambda codes: {"FAS-M24-80", "FAS-M20-60"}, "bought before")
	choice = choose("bolts", ROWS, [everyone, nobody, two, one])
	assert choice.best["name"] == "FAS-M24-80"
	assert choice.reason == "bought before"


def test_tie_breakers_are_not_asked_when_one_item_already_wins() -> None:
	def fail(codes: list[str]) -> set[str]:
		raise AssertionError("not needed")

	assert best("M20 bolts", [TieBreaker(fail, "never")]) == "FAS-M20-60"


def test_an_exact_code_needs_no_assumed_line_and_loose_words_do() -> None:
	assert choose("FAS-M20-60", ROWS).assumption() is None
	assert choose("M20 bolts", ROWS).assumption() == "Item taken as M20 x 60 bolt, grade 8.8 (FAS-M20-60)."


def test_nothing_matches_gives_no_candidates() -> None:
	choice = choose("titanium rivets", ROWS)
	assert choice.best is None
	assert choice.ranked == []
