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

# Synced on install and on every migrate.
fixtures = [{"dt": "Role", "filters": [["name", "=", "Foreman User"]]}]
