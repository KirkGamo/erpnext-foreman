"""Who a turn runs as: the user context and the system prompt of a session (contracts 1.1 and 3.1)."""

import frappe

from foreman.agent.prompts import build_system_prompt
from foreman.agent.tooling import UserContext

# Roles every user holds; listing them tells the model nothing.
AUTOMATIC_ROLES = frozenset({"All", "Guest", "Desk User"})


def _company(user: str) -> str:
	return (
		frappe.defaults.get_user_default("Company", user)
		or frappe.defaults.get_global_default("company")
		or frappe.db.get_value("Company", {}, "name")
		or ""
	)


def user_context(user: str) -> UserContext:
	company = _company(user)
	currency = frappe.db.get_value("Company", company, "default_currency") if company else None
	if user == "Administrator":
		# Administrator holds every role; the list would only bloat the prompt.
		roles: tuple[str, ...] = ("Administrator", "System Manager")
	else:
		roles = tuple(sorted(set(frappe.get_roles(user)) - AUTOMATIC_ROLES))
	return UserContext(
		user=user,
		full_name=frappe.utils.get_fullname(user),
		roles=roles,
		company=company,
		currency=currency or frappe.db.get_default("currency") or "",
		time_zone=frappe.db.get_value("User", user, "time_zone") or frappe.utils.get_system_timezone(),
	)


def company_profile(company: str) -> str:
	if not company:
		return ""
	description = frappe.db.get_value("Company", company, "company_description") or ""
	return frappe.utils.strip_html(description).strip()


def system_prompt(context: UserContext) -> str:
	return build_system_prompt(context, company_profile(context.company))
