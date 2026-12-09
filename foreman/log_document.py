"""Base controller of the five log doctypes (docs/contracts.md sections 6 and 7)."""

import frappe
from frappe.model.document import Document

from foreman.access import guard_log_write


class LogDocument(Document):
	"""Opaque prefixed names, and writes from Foreman's own code only."""

	name_prefix = ""

	def autoname(self) -> None:
		self.name = f"{self.name_prefix}_{frappe.generate_hash(length=16)}"

	def validate(self) -> None:
		guard_log_write(self)

	def on_trash(self) -> None:
		guard_log_write(self)
