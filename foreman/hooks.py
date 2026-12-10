app_name = "foreman"
app_title = "Foreman"
app_publisher = "Kirk Gamo"
app_description = (
	"An assistant built into ERPNext Desk that answers questions and drafts documents "
	"from plain-language requests."
)
app_email = "kirkgamo@gmail.com"
app_license = "gpl-3.0"

required_apps = ["erpnext"]

# Desk: a small launcher on every page; the panel itself is loaded on first open.
app_include_js = "foreman.bundle.js"
app_include_css = "foreman.bundle.css"

extend_bootinfo = "foreman.boot.extend_bootinfo"

# The browser tab's icon on Desk and on the sign-in page, which both take it from the website
# context: the last installed app's hook wins over ERPNext's, and Website Settings' own favicon, when
# set, wins over both (the demo seed sets the Tasman Ridge mark). /favicon.ico redirects to whichever
# icon that is (foreman/favicon.py).
website_context = {"favicon": "/assets/foreman/images/foreman-mark.svg"}
page_renderer = ["foreman.favicon.FaviconRedirect"]

# Frappe 16 opens /desk on the apps screen and has no setting to skip it, so the demo's home
# workspace gets a tile there. It shows only on a site the demo seed has set up. The hook's title is
# also the app's name everywhere in Desk (the sidebar header shows it even where the tile is hidden),
# so it stays "Foreman". On a site the seed has set up, `extend_bootinfo` gives the app the
# company's mark and the title "Home" instead (`foreman.boot`).
add_to_apps_screen = [
	{
		"name": "foreman",
		"logo": "/assets/foreman/images/foreman-mark.svg",
		"title": "Foreman",
		"route": "/desk/tasman-ridge",
		"has_permission": "foreman.demo.steps.site.has_home_workspace",
	}
]

# Synced on install and on every migrate. The custom fields hold the D365 keys the import command
# matches on (foreman/demo/d365); the filter keeps export-fixtures from picking up anyone else's.
fixtures = [
	{"dt": "Role", "filters": [["name", "=", "Foreman User"]]},
	{
		"dt": "Custom Field",
		"filters": [
			[
				"name",
				"in",
				[
					"Customer-d365_customer_account",
					"Supplier-d365_vendor_account",
					"Item-d365_item_number",
				],
			]
		],
	},
]

# Settings defaults and the default allowlists, without overwriting an administrator's edits.
# Frappe's own MCP server is switched off once, at install only: turning it back on afterwards is
# the administrator's choice, so nothing switches it off again on migrate.
after_install = ["foreman.settings.ensure_defaults", "foreman.install.switch_off_frappe_mcp"]
after_migrate = "foreman.settings.ensure_defaults"

# A Foreman User reads only their own sessions, turns, actions and tool log entries
# (docs/contracts.md section 7).
has_permission = {
	"Foreman Chat Session": "foreman.access.has_permission",
	"Foreman Chat Turn": "foreman.access.has_permission",
	"Foreman Action": "foreman.access.has_permission",
	"Foreman Tool Log": "foreman.access.has_permission",
}
permission_query_conditions = {
	"Foreman Chat Session": "foreman.access.permission_query_conditions",
	"Foreman Chat Turn": "foreman.access.permission_query_conditions",
	"Foreman Action": "foreman.access.permission_query_conditions",
	"Foreman Tool Log": "foreman.access.permission_query_conditions",
}
