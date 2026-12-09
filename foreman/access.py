"""Who may use Foreman (docs/contracts.md section 7)."""

import frappe

FOREMAN_USER_ROLE = "Foreman User"
# System Managers run the site and edit Foreman Settings, so they can always use the panel
# without being given the role as well. Administrator holds every role.
IMPLIED_BY = ("System Manager",)


def can_use_foreman(user: str | None = None) -> bool:
	user = user or frappe.session.user
	if user == "Guest":
		return False
	roles = set(frappe.get_roles(user))
	return FOREMAN_USER_ROLE in roles or not roles.isdisjoint(IMPLIED_BY)
