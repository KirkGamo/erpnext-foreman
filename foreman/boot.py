"""Boot data for Desk, so the panel needs no request before it is opened (docs/contracts.md 5.1)."""

import frappe

from foreman.access import can_use_foreman
from foreman.settings import load_config

# The app's name in `add_to_apps_screen`, which is how Desk's `app_data` names it.
APP = "foreman"
# What the app is called on a seeded demo site: the apps-screen tile and the app switcher.
HOME_TITLE = "Home"


def extend_bootinfo(bootinfo: dict) -> None:
	"""Add `foreman` for users who may use it. Its absence tells the browser to show nothing."""
	show_demo_home_as_the_company(bootinfo)
	if not can_use_foreman():
		return
	config = load_config()
	bootinfo["foreman"] = {
		"enabled": config.enabled,
		"configured": config.configured,
		"user_name": frappe.utils.get_fullname(frappe.session.user),
	}


def show_demo_home_as_the_company(bootinfo: dict) -> None:
	"""On a site the demo seed has set up, present Foreman's Desk app as the company's home.

	The app's sidebar is the company's ("Tasman Ridge", a label the seed sets), and its apps-screen
	tile opens the company's workspace, whose first sidebar row is "Home". Desk draws a dock-less
	app's logo beside that sidebar title (`SidebarHeader.get_header_logo`) and puts the app's logo
	and title on the tile and in the header's app switcher, all from `app_data`. Left alone they
	would show Foreman's mark beside the company's name, directly above the assistant's own row with
	the same mark. So the app takes the company's mark and the title "Home": the tile is too narrow
	for "Tasman Ridge", and the sidebar header keeps the company's name from the sidebar's label.
	The hook keeps Foreman's name and mark, so a site without the demo data is unchanged.

	The override is lost after a Workspace Manager saves a workspace, until the next reload: Desk
	then replaces `frappe.boot.app_data` with Frappe's `workspace_payload`, which does not run
	`extend_bootinfo`.
	"""
	from foreman.demo.steps.site import MARK, WORKSPACE

	if not frappe.db.exists("Workspace", WORKSPACE):
		return
	for app in bootinfo.get("app_data") or []:
		if app.get("app_name") == APP:
			app["app_logo_url"] = MARK
			app["app_title"] = HOME_TITLE
