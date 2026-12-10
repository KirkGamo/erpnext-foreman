"""What Foreman does once, when it is installed on a site."""

import frappe
from frappe.core.doctype.system_settings.system_settings import clear_system_settings_cache

SYSTEM_SETTINGS = "System Settings"
FRAPPE_MCP_FIELD = "enable_mcp"
FRAPPE_MCP_OFF_MESSAGE = (
	"Foreman switched off Frappe's own MCP server (System Settings, Enable MCP); "
	"docs/mcp.md in the Foreman repository explains why and what turning it back on exposes."
)


def switch_off_frappe_mcp() -> None:
	"""Switch off Frappe's generic MCP server (`/api/v2/mcp`), once, at install.

	It offers every system user create, update, delete and call-method tools outside Foreman's
	allowlists, sign-off and log (docs/adr/0011-read-tools-as-an-mcp-server.md). This runs only on
	install, never on migrate: an administrator who turns it back on has chosen to.

	The value is written directly rather than by saving System Settings, because on a new site the
	setup wizard has not yet filled the fields that saving the doc insists on. Only a stored 0 counts
	as off: with no stored row, a later save of the settings can write the field's default, which is on.
	"""
	if not frappe.get_meta(SYSTEM_SETTINGS).has_field(FRAPPE_MCP_FIELD):
		return
	stored = frappe.db.get_singles_dict(SYSTEM_SETTINGS).get(FRAPPE_MCP_FIELD)
	if stored is not None and str(stored) == "0":
		return
	frappe.db.set_single_value(SYSTEM_SETTINGS, FRAPPE_MCP_FIELD, 0)
	clear_system_settings_cache()
	print(FRAPPE_MCP_OFF_MESSAGE)
