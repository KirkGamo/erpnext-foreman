"""Demo users with their roles. The password is read from the environment and never printed."""

import os

import frappe
from frappe.utils.password import update_password

from foreman.demo.context import SeedContext
from foreman.demo.data.users import PASSWORD_ENV, USERS
from foreman.demo.records import require
from foreman.demo.runner import Tally


def missing_users() -> list[str]:
	return [user.email for user in USERS if not frappe.db.exists("User", user.email)]


def demo_password() -> str:
	password = os.environ.get(PASSWORD_ENV, "")
	if not password:
		raise RuntimeError(
			f"{PASSWORD_ENV} is not set. Compose passes it to the backend and create-site services; "
			"see docker/.env.example"
		)
	return password


def create_users(ctx: SeedContext, tally: Tally) -> None:
	if not missing_users():
		return
	password = demo_password()
	for user in USERS:
		if frappe.db.exists("User", user.email):
			continue
		for role in user.roles:
			require("Role", role)
		for module in user.blocked_modules:
			require("Module Def", module)
		doc = frappe.get_doc(
			{
				"doctype": "User",
				"email": user.email,
				"first_name": user.first_name,
				"last_name": user.last_name,
				"user_type": "System User",
				"send_welcome_email": 0,
				"roles": [{"role": role} for role in user.roles],
				"block_modules": [{"module": module} for module in user.blocked_modules],
			}
		)
		doc.flags.no_welcome_mail = True
		doc.insert()
		update_password(user.email, password)
		tally.create("User")
