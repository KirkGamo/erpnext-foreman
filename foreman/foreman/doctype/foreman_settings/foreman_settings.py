import frappe
from frappe import _
from frappe.model.document import Document

from foreman.defaults import NEVER_ALLOWED, OPENAI_COMPATIBLE

# The usage dashboard's cost card (foreman/usage.py), named here so saving the settings does not
# import the dashboard.
COST_CARD_METHOD = "foreman.usage.estimated_cost"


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

	def on_update(self) -> None:
		# The usage dashboard's cost card shows money in the card's own currency, so it follows the
		# price currency. Its value sums only turns priced in that currency (foreman/usage.py).
		for card in frappe.get_all("Number Card", filters={"method": COST_CARD_METHOD}, pluck="name"):
			frappe.db.set_value("Number Card", card, "currency", self.cost_currency or "")
