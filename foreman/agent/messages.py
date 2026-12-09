"""Checks on what a user sends, shared by the endpoint and the tests (docs/contracts.md 5.1)."""

from typing import Final

MAX_TEXT_LENGTH: Final = 4000
MAX_CLIENT_REF_LENGTH: Final = 64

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


def is_valid_client_ref(client_ref: object) -> bool:
	"""A client reference is a short printable token the panel generated; it is echoed back verbatim."""
	return (
		isinstance(client_ref, str)
		and 0 < len(client_ref) <= MAX_CLIENT_REF_LENGTH
		and client_ref.isprintable()
		and not any(ch.isspace() for ch in client_ref)
	)
