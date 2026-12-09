"""Checks on what a user sends, shared by the endpoint and the tests (docs/contracts.md 5.1)."""

import json
from typing import Any, Final

MAX_TEXT_LENGTH: Final = 4000
MAX_TOKEN_LENGTH: Final = 64
MAX_PAGE_VALUE_LENGTH: Final = 240

PAGE_VIEWS: Final = frozenset({"form", "list", "workspace", "other"})

EMPTY: Final = "empty"
TOO_LONG: Final = "too_long"


def normalise_text(text: object) -> str:
	"""Return the message text with surrounding whitespace removed; anything not a string is empty."""
	return text.strip() if isinstance(text, str) else ""


def check_text(text: str) -> str | None:
	"""Return the rejection code for a normalised message, or None when it may be sent."""
	if not text:
		return EMPTY
	if len(text) > MAX_TEXT_LENGTH:
		return TOO_LONG
	return None


def is_token(value: object) -> bool:
	"""A short printable identifier with no whitespace, such as a client reference or a session id."""
	return (
		isinstance(value, str)
		and 0 < len(value) <= MAX_TOKEN_LENGTH
		and value.isprintable()
		and not any(ch.isspace() for ch in value)
	)


def clean_page(page: object) -> dict[str, Any] | None:
	"""Reduce a page context (a dict or its JSON) to the PageContext fields, or None if it is unusable.

	The page comes from the browser, so only known keys survive, `view` is one of the known views,
	and every other value is a bounded string or None.
	"""
	if isinstance(page, str):
		if not page.strip():
			return None
		try:
			page = json.loads(page)
		except ValueError:
			return None
	if not isinstance(page, dict):
		return None

	def text(key: str) -> str | None:
		value = page.get(key)
		if not isinstance(value, str) or not value:
			return None
		return value[:MAX_PAGE_VALUE_LENGTH]

	view = page.get("view")
	return {
		"view": view if isinstance(view, str) and view in PAGE_VIEWS else "other",
		"doctype": text("doctype"),
		"docname": text("docname"),
		"route": text("route") or "",
	}
