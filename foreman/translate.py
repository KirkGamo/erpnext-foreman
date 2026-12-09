"""`_` and `N_` for modules that also run under plain pytest, where Frappe is not installed.

Strings stay wrapped in `_()` so Frappe's extractor finds them. Under Frappe they are translated
into the current user's language when called, so call `_` inside functions, never at import time.
`N_()` marks a string for extraction without translating it, for text defined at import time and
translated later where it is used.
"""

try:
	from frappe import _
	from frappe.utils.translations import N_
except ImportError:  # unit tests run without Frappe

	def _(msg: str, lang: str | None = None, context: str | None = None) -> str:
		return msg

	def N_(msg: str, context: str | None = None) -> str:
		return msg


__all__ = ["N_", "_"]
