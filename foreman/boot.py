"""Boot data for Desk, so the panel needs no request before it is opened (docs/contracts.md 5.1)."""

import frappe

from foreman.access import can_use_foreman
from foreman.settings import load_config


def extend_bootinfo(bootinfo: dict) -> None:
	"""Add `foreman` for users who may use it. Its absence tells the browser to show nothing."""
	if not can_use_foreman():
		return
	config = load_config()
	bootinfo["foreman"] = {
		"enabled": config.enabled,
		"configured": config.configured,
		"user_name": frappe.utils.get_fullname(frappe.session.user),
	}
