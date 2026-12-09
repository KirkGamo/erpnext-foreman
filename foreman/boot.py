"""Boot data for Desk, so the panel needs no request before it is opened (docs/contracts.md 5.1)."""

import os

import frappe

from foreman.access import can_use_foreman


def extend_bootinfo(bootinfo: dict) -> None:
	"""Add `foreman` for users who may use it. Its absence tells the browser to show nothing."""
	if not can_use_foreman():
		return
	bootinfo["foreman"] = {
		# Foreman Settings does not exist yet; until it does, Foreman is on and the key comes from
		# the environment only.
		"enabled": True,
		"configured": bool(os.environ.get("ANTHROPIC_API_KEY")),
		"user_name": frappe.utils.get_fullname(frappe.session.user),
	}
