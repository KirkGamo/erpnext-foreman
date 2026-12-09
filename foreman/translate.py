"""`_` for modules that also run under plain pytest, where Frappe is not installed.

Strings stay wrapped in `_()` so Frappe's extractor finds them. Under Frappe they are translated
into the current user's language when called, so call `_` inside functions, never at import time.
"""

try:
	from frappe import _
except ImportError:  # unit tests run without Frappe

	def _(msg: str, lang: str | None = None, context: str | None = None) -> str:
		return msg


__all__ = ["_"]
