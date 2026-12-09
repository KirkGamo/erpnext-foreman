import frappe
from frappe import _
from frappe.model.document import Document

from foreman.defaults import NEVER_ALLOWED, OPENAI_COMPATIBLE


class ForemanSettings(Document):
	def validate(self) -> None:
		if self.provider == OPENAI_COMPATIBLE and not (self.base_url and self.model):
			frappe.throw(_("The openai_compatible provider needs a base URL and a model."))
		for row in self.allowed_doctypes:
			if row.document_type in NEVER_ALLOWED:
				frappe.throw(
					_("Foreman never reads or writes {0} records, so it cannot be allowed.").format(
						_(row.document_type)
					)
				)
		for fieldname in (
			"max_tool_rounds",
			"turn_timeout_seconds",
			"max_turn_tokens",
			"messages_per_hour",
			"action_expiry_minutes",
		):
			if frappe.utils.cint(self.get(fieldname)) < 1:
				frappe.throw(_("{0} must be at least 1.").format(_(self.meta.get_label(fieldname))))
