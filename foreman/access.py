"""Who may use Foreman (docs/contracts.md sections 5 and 7)."""

import frappe

FOREMAN_USER_ROLE = "Foreman User"


def can_use_foreman(user: str | None = None) -> bool:
	"""Only the Foreman User role grants use. Administrator holds every role, so it passes too."""
	user = user or frappe.session.user
	if user == "Guest":
		return False
	return FOREMAN_USER_ROLE in frappe.get_roles(user)
