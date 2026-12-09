import json

import pytest

from foreman.agent.echo import MAX_CHUNKS, chunk_text
from foreman.agent.messages import (
	EMPTY,
	MAX_PAGE_VALUE_LENGTH,
	MAX_TEXT_LENGTH,
	MAX_TOKEN_LENGTH,
	TOO_LONG,
	check_text,
	clean_page,
	is_token,
	normalise_text,
)

PAGE_FIELDS = ("view", "doctype", "docname", "route")
NOT_STRINGS = [["form"], {"view": "form"}, 7, None]


@pytest.mark.parametrize("raw", [None, "", "   ", "\n\t ", 42])
def test_blank_or_missing_text_is_empty(raw: object) -> None:
	assert check_text(normalise_text(raw)) == EMPTY


def test_text_at_the_limit_is_accepted() -> None:
	assert check_text("a" * MAX_TEXT_LENGTH) is None


def test_text_over_the_limit_is_too_long() -> None:
	assert check_text("a" * (MAX_TEXT_LENGTH + 1)) == TOO_LONG


def test_limit_applies_after_trimming() -> None:
	text = normalise_text("  " + "a" * MAX_TEXT_LENGTH + "  ")
	assert check_text(text) is None


def test_inner_line_breaks_are_kept() -> None:
	assert normalise_text("  first line\nsecond line \n") == "first line\nsecond line"


@pytest.mark.parametrize("value", ["c1", "fm-1734000000000-k3j2", "ses_0123abcd", "a" * MAX_TOKEN_LENGTH])
def test_valid_tokens(value: str) -> None:
	assert is_token(value)


@pytest.mark.parametrize("value", [None, "", "a" * (MAX_TOKEN_LENGTH + 1), "has space", "line\nbreak", 7])
def test_invalid_tokens(value: object) -> None:
	assert not is_token(value)


def test_page_keeps_only_page_context_fields() -> None:
	page = {
		"view": "form",
		"doctype": "Project",
		"docname": "PROJ-0003",
		"route": "/desk/project/PROJ-0003",
		"secret": "x",
	}
	assert clean_page(page) == {
		"view": "form",
		"doctype": "Project",
		"docname": "PROJ-0003",
		"route": "/desk/project/PROJ-0003",
	}


def test_page_accepts_json() -> None:
	assert clean_page('{"view": "list", "doctype": "Item", "route": "/desk/item"}') == {
		"view": "list",
		"doctype": "Item",
		"docname": None,
		"route": "/desk/item",
	}


@pytest.mark.parametrize("page", [None, "", "not json", "[1, 2]", 5])
def test_unusable_page_is_none(page: object) -> None:
	assert clean_page(page) is None


def test_unknown_view_becomes_other_and_long_values_are_cut() -> None:
	cleaned = clean_page({"view": "<script>", "doctype": "D" * 1000, "docname": 3})
	assert cleaned == {"view": "other", "doctype": "D" * MAX_PAGE_VALUE_LENGTH, "docname": None, "route": ""}


@pytest.mark.parametrize("field", PAGE_FIELDS)
@pytest.mark.parametrize("value", NOT_STRINGS, ids=["list", "dict", "int", "none"])
def test_non_string_values_never_raise(field: str, value: object) -> None:
	page = {"view": "form", "doctype": "Project", "docname": "PROJ-0003", "route": "/desk/project/PROJ-0003"}
	page[field] = value
	expected = {
		"view": "form",
		"doctype": "Project",
		"docname": "PROJ-0003",
		"route": "/desk/project/PROJ-0003",
	}
	expected[field] = {"view": "other", "route": ""}.get(field)
	assert clean_page(page) == expected
	# The endpoint receives the page as JSON.
	assert clean_page(json.dumps(page)) == expected


def test_chunks_join_back_to_the_text() -> None:
	text = "hello from the yard,\n  how much 310UB40 is left?"
	assert "".join(chunk_text(text)) == text


def test_chunks_hold_two_words_each_by_default() -> None:
	assert chunk_text("hello from the yard") == ["hello from ", "the yard"]


def test_chunk_size_can_change() -> None:
	assert chunk_text("a b c", words_per_chunk=1) == ["a ", "b ", "c"]


def test_single_word_is_one_chunk() -> None:
	assert chunk_text("hello") == ["hello"]


def test_empty_text_has_no_chunks() -> None:
	assert chunk_text("") == []


def test_long_text_is_capped_and_the_last_chunk_takes_the_rest() -> None:
	text = " ".join(f"w{i}" for i in range(500))
	chunks = chunk_text(text)
	assert len(chunks) == MAX_CHUNKS
	assert chunks[0] == "w0 w1 "
	assert chunks[-1].startswith("w78 ") and chunks[-1].endswith("w499")
	assert "".join(chunks) == text


def test_text_at_the_cap_is_not_merged() -> None:
	text = " ".join(f"w{i}" for i in range(MAX_CHUNKS * 2))
	assert chunk_text(text)[-1] == f"w{MAX_CHUNKS * 2 - 2} w{MAX_CHUNKS * 2 - 1}"


@pytest.mark.parametrize("kwargs", [{"words_per_chunk": 0}, {"max_chunks": 0}])
def test_chunk_limits_must_be_positive(kwargs: dict) -> None:
	with pytest.raises(ValueError):
		chunk_text("a", **kwargs)
